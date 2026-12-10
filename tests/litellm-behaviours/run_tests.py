"""Runs the four behaviour tests from issue #2 against a running stack and prints what happened.

It records behaviour rather than asserting it, because the point is to learn what LiteLLM does.
Each section prints the observations and whether they match what the design expects.
"""

import json
import os
import urllib.error
import urllib.request

LITELLM = "http://litellm:4000"
MOCK = "http://good:8080"
MASTER = os.environ["LITELLM_MASTER_KEY"]
RESULTS: dict[str, object] = {}


def call(method: str, url: str, key: str | None = None, body: object = None, headers: dict[str, str] | None = None) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("content-type", "application/json")
    if key:
        request.add_header("authorization", f"Bearer {key}")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw.decode(errors="replace")[:300]


def upstream_log() -> list[dict[str, object]]:
    return must(call("GET", f"{MOCK}/_log"), "reading the upstream log")  # type: ignore[return-value]


def must(result: tuple[int, object], what: str) -> object:
    status, body = result
    if status != 200:
        raise SystemExit(f"{what} failed with {status}: {body}")
    return body


def reset() -> None:
    must(call("POST", f"{MOCK}/_reset"), "resetting the upstream log")
    must(call("POST", f"{LITELLM}/probe/log/reset", MASTER), "resetting the plug-in log")


def deny(*models: str) -> None:
    must(call("POST", f"{LITELLM}/probe/deny", MASTER, {"models": list(models)}), f"setting the deny list to {models}")


def plugin_log() -> list[dict[str, object]]:
    return must(call("GET", f"{LITELLM}/probe/log", MASTER), "reading the plug-in log")  # type: ignore[return-value]


def events(kind: str) -> list[dict[str, object]]:
    return [{k: v for k, v in e.items() if k != "event"} for e in plugin_log() if e["event"] == kind]


def infer(model: str, key: str = MASTER, headers: dict[str, str] | None = None) -> tuple[int, object]:
    return call("POST", f"{LITELLM}/v2/models/{model}/infer", key, {"inputs": [{"name": "x", "shape": [1], "datatype": "FP32", "data": [1.0]}]}, headers)


def chat(model: str) -> tuple[int, object]:
    return call("POST", f"{LITELLM}/v1/chat/completions", MASTER, {"model": model, "messages": [{"role": "user", "content": "hi"}]})


def hosts(records: list[dict[str, object]]) -> list[str]:
    return [str(r["host"]) for r in records]


def new_key(**fields: object) -> str:
    status, body = call("POST", f"{LITELLM}/key/generate", MASTER, fields)
    if status != 200:
        raise SystemExit(f"key generation failed for {fields}: {status} {body}")
    return body["key"]  # type: ignore[index]


def q1() -> None:
    v2 = {"metadata": {"allowed_passthrough_routes": ["/v2/"]}}
    keys = {
        "plain key, no route setting": new_key(models=["kserve-ok"]),
        "allowed_passthrough_routes ['/v2/'] in key metadata": new_key(models=["kserve-ok"], **v2),
        "allowed_routes ['/v2/']": new_key(models=["kserve-ok"], allowed_routes=["/v2/"]),
        "allowed_routes ['/v2/*']": new_key(models=["kserve-ok", "chat-b"], allowed_routes=["/v2/*"]),
        "allowed_routes ['llm_api_routes', '/v2/*']": new_key(models=["kserve-ok", "chat-b"], allowed_routes=["llm_api_routes", "/v2/*"]),
        "allowed_routes ['llm_api_routes', '/v2/*'], no access to kserve-ok": new_key(models=["chat-b"], allowed_routes=["llm_api_routes", "/v2/*"]),
        "allowed_routes ['llm_api_routes', '/v2/*'], over budget": new_key(models=["kserve-ok", "chat-b"], allowed_routes=["llm_api_routes", "/v2/*"], max_budget=0.0001, spend=1.0),
    }
    rows = []
    for label, key in keys.items():
        plain = infer("kserve-ok", key)
        checked = infer("kserve-ok", key, {"x-run-checks": "1"})
        chat_status = call("POST", f"{LITELLM}/v1/chat/completions", key, {"model": "chat-b", "messages": [{"role": "user", "content": "hi"}]})[0]
        rows.append(
            {
                "key": label,
                "infer_without_extra_checks": plain[0],
                "infer_with_extra_checks": checked[0],
                "chat_completions": chat_status,
                "detail": str(checked[1])[:160] if checked[0] != 200 else None,
            }
        )
    RESULTS["q1"] = rows


def q2() -> None:
    rows = []
    for status in (503, 400, 404):
        group = f"kserve-{status}"
        reset()
        first = infer(group)
        first_hosts = hosts(upstream_log())
        first_failures = events("attempt_failed")
        reset()
        follow_up = [infer(group)[0] for _ in range(4)]
        later_hosts = hosts(upstream_log())
        rows.append(
            {
                "group": group,
                "first_request_status": first[0],
                "first_request_upstreams": first_hosts,
                "first_request_error": first[1] if first[0] != 200 else None,
                "first_request_failed_attempts": first_failures,
                "next_4_statuses": follow_up,
                "next_4_hits_on_failing_server": later_hosts.count(f"bad{status}"),
                "next_4_hits_on_good_server": later_hosts.count("good"),
            }
        )
    reset()
    fallback = infer("kserve-all-503")
    rows.append({"group": "kserve-all-503 (fallback: kserve-fallback)", "status": fallback[0], "upstreams": hosts(upstream_log()), "failed_attempts": events("attempt_failed"), "error": fallback[1] if fallback[0] != 200 else None})
    RESULTS["q2"] = rows


def q3() -> None:
    reset()
    default = infer("kserve-ok")
    default_marker = [r["marker"] for r in upstream_log()]
    reset()
    marked = infer("kserve-ok", headers={"x-use-marker": "1"})
    marked_marker = [r["marker"] for r in upstream_log()]
    RESULTS["q3"] = {
        "without_provider_config": {"status": default[0], "markers_seen_upstream": default_marker},
        "with_provider_config": {"status": marked[0], "markers_seen_upstream": marked_marker},
    }


def q4() -> None:
    out: dict[str, object] = {}
    deny("chat-a")
    reset()
    status, body = chat("chat-a")
    out["chat-a denied, fallback chat-b allowed"] = {"status": status, "served_model": body.get("model") if isinstance(body, dict) else body, "filter_calls": events("filter")}
    deny("chat-c", "chat-d")
    reset()
    status, body = chat("chat-c")
    out["chat-c and fallback chat-d both denied"] = {"status": status, "error": str(body)[:300], "filter_calls": events("filter")}
    deny("chat-e")
    denied_statuses = [chat("chat-e")[0] for _ in range(3)]
    reset()
    by_id = chat("chat-e-server-id")
    by_id_filter_calls = events("filter")
    by_id_upstream_hits = len(upstream_log())
    deny()
    after = chat("chat-e")
    out["chat-e denied 3 times, then allowed again"] = {"denied_statuses": denied_statuses, "status_right_after_allowing": after[0], "error_after": str(after[1])[:200] if after[0] != 200 else None}
    out["chat-e denied, requested by its server ID"] = {"status": by_id[0], "filter_calls": by_id_filter_calls, "upstream_hits": by_id_upstream_hits, "note": "200 with no filter call and an upstream hit means naming the server by ID skips the policy filter"}
    deny("kserve-ok")
    reset()
    status, body = infer("kserve-ok")
    out["KServe pass-through to a denied group"] = {"status": status, "error": body if status != 200 else None, "filter_calls": events("filter"), "upstream_hits": len(upstream_log())}
    deny()
    RESULTS["q4"] = out


q1()
q2()
q3()
q4()
print(json.dumps(RESULTS, indent=2))
