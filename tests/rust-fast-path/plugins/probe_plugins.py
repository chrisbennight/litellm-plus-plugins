"""Test plug-ins for the Rust fast-path test. Not for production.

- ``probe_auth``: a ``custom_auth`` that accepts only the token ``good-token``.
- ``probe_policy``: a callback whose pre-call hook refuses the model ``blocked-model`` with 403.

Each hook prints a marker line, which ``run.sh`` counts in LiteLLM's log to see whether it ran.
"""

from fastapi import HTTPException, Request

from litellm.integrations.custom_logger import CustomLogger
from litellm.proxy._types import UserAPIKeyAuth


async def probe_auth(request: Request, api_key: str) -> UserAPIKeyAuth:
    print(f"PROBE_MARKER custom_auth {request.url.path}", flush=True)
    if api_key == "good-token":
        return UserAPIKeyAuth(api_key="good-token", user_id="probe-user")
    raise HTTPException(status_code=401, detail="probe custom_auth refused")


class ProbePolicy(CustomLogger):
    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):  # noqa: ANN001, ANN201, D102 # LiteLLM's signature
        print(f"PROBE_MARKER pre_call_hook {data.get('model')}", flush=True)
        if data.get("model") == "blocked-model":
            raise HTTPException(status_code=403, detail="probe policy denied")
        return data


probe_policy = ProbePolicy()
