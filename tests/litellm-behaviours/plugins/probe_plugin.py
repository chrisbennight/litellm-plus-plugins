"""Test plug-in for the LiteLLM behaviour tests. Not for production.

It adds the routes the tests call, all behind LiteLLM's key check:

- ``POST /v2/models/{name}/infer`` forwards the body to the named model group with
  ``allm_passthrough_route``. With ``x-run-checks: 1`` it first re-runs LiteLLM's model-access
  check and compares the key's spend with its budget. With ``x-use-marker: 1`` it passes a
  ``provider_config`` that adds the header ``x-provider-config-marker``. If the call fails, it
  answers 502 and describes the exception, so the tests can see how LiteLLM classified it.
- ``POST /probe/deny`` replaces the set of model groups the policy filter removes.
- ``GET /probe/log`` returns what the filter and the route recorded.

The policy filter (``async_filter_deployments``) removes every server of a denied model group.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from litellm.integrations.custom_logger import CustomLogger
from litellm.llms.vllm.passthrough.transformation import VLLMPassthroughConfig
from litellm.proxy._types import UserAPIKeyAuth
from litellm.proxy.auth.user_api_key_auth import user_api_key_auth

DENIED: set[str] = set()
EVENTS: list[dict[str, object]] = []


class MarkerConfig(VLLMPassthroughConfig):
    """LiteLLM's vLLM pass-through behaviour plus one marker header, to show the object arrived."""

    def validate_environment(self, headers, model, messages, optional_params, litellm_params, api_key=None, api_base=None):  # noqa: ANN001, ANN201, D102 # LiteLLM's signature
        result = super().validate_environment(
            headers=headers,
            model=model,
            messages=messages,
            optional_params=optional_params,
            litellm_params=litellm_params,
            api_key=api_key,
            api_base=api_base,
        )
        combined = dict(result or {})
        combined["x-provider-config-marker"] = "from-plugin"
        return combined


class ProbePlugin(CustomLogger):
    async def async_setup_proxy(self) -> APIRouter:
        router = APIRouter()

        @router.post("/v2/models/{name}/infer")
        async def infer(name: str, request: Request, user: UserAPIKeyAuth = Depends(user_api_key_auth)) -> Response:
            from litellm.proxy import proxy_server

            if request.headers.get("x-run-checks") == "1":
                from litellm.proxy.auth.auth_checks import can_key_call_model

                try:
                    await can_key_call_model(
                        model=name,
                        llm_model_list=proxy_server.llm_model_list,
                        valid_token=user,
                        llm_router=proxy_server.llm_router,
                    )
                except Exception as error:  # noqa: BLE001 # any refusal is reported to the test
                    # The error type tells a real refusal apart from a broken call after an upgrade.
                    return JSONResponse({"refused": "model_access", "error_type": type(error).__name__, "error": str(error)[:200]}, status_code=403)
                if user.max_budget is not None and (user.spend or 0) >= user.max_budget:
                    return JSONResponse({"refused": "budget"}, status_code=400)
            extra: dict[str, object] = {}
            if request.headers.get("x-use-marker") == "1":
                extra["provider_config"] = MarkerConfig()
            body = await request.body()
            try:
                upstream = await proxy_server.llm_router.allm_passthrough_route(
                    model=name,
                    method="POST",
                    endpoint=f"/v2/models/{name}/infer",
                    content=body,
                    request_headers={"content-type": "application/json"},
                    **extra,
                )
            except Exception as error:  # noqa: BLE001 # the test needs the exception's shape, not a crash
                response = getattr(error, "response", None)
                described = {
                    "error_type": type(error).__name__,
                    "status_code_attribute": getattr(error, "status_code", None),
                    # The status on the exception's response: the server's for a pass-through
                    # error, or the one LiteLLM gave its own error.
                    "error_response_status": getattr(response, "status_code", None),
                    "message": str(error)[:300],
                }
                EVENTS.append({"event": "infer_error", "model": name, **described})
                return JSONResponse(described, status_code=502)
            return Response(
                content=upstream.content,
                status_code=upstream.status_code,
                media_type=upstream.headers.get("content-type"),
            )

        @router.post("/probe/deny")
        async def deny(request: Request) -> JSONResponse:
            DENIED.clear()
            DENIED.update((await request.json()).get("models", []))
            return JSONResponse({"denied": sorted(DENIED)})

        @router.get("/probe/log")
        async def log() -> JSONResponse:
            return JSONResponse(EVENTS)

        @router.post("/probe/log/reset")
        async def reset_log() -> JSONResponse:
            EVENTS.clear()
            return JSONResponse({"reset": True})

        return router

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):  # noqa: ANN001, ANN201, D102 # LiteLLM's signature
        error = kwargs.get("exception")
        response = getattr(error, "response", None)
        model_info = (kwargs.get("litellm_params") or {}).get("model_info") or {}
        EVENTS.append(
            {
                "event": "attempt_failed",
                "model": kwargs.get("model"),
                "server_id": model_info.get("id"),
                "error_type": type(error).__name__ if error is not None else None,
                "status_code_attribute": getattr(error, "status_code", None),
                "upstream_status": getattr(response, "status_code", None),
            }
        )

    async def async_filter_deployments(self, model, healthy_deployments, messages, request_kwargs=None, parent_otel_span=None):  # noqa: ANN001, ANN201, D102 # LiteLLM's signature
        kept = [] if model in DENIED else healthy_deployments
        EVENTS.append({"event": "filter", "model": model, "servers_in": len(healthy_deployments), "servers_out": len(kept)})
        return kept


probe = ProbePlugin()
