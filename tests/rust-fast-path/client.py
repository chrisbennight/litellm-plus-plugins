"""Sends the fast-path test requests and prints, as JSON, each status and which gateway served it."""

import json
import os
import urllib.error
import urllib.request

MASTER = os.environ["LITELLM_MASTER_KEY"]


def call(path: str, credential: str, model: str, header: str = "authorization") -> dict[str, object]:
    body = {"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]}
    request = urllib.request.Request(f"http://litellm:4000{path}", data=json.dumps(body).encode(), method="POST")
    request.add_header("content-type", "application/json")
    request.add_header(header, f"Bearer {credential}" if header == "authorization" else credential)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            status, headers = response.status, response.headers
    except urllib.error.HTTPError as error:
        status, headers = error.code, error.headers
    return {"status": status, "gateway": headers.get("x-litellm-gateway")}


results = {}
for path in ("/v1/messages", "/v1/chat/completions"):
    results[f"{path} master key, allowed model"] = call(path, MASTER, "claude-sonnet")
    results[f"{path} master key, blocked model"] = call(path, MASTER, "blocked-model")
    results[f"{path} good token, allowed model"] = call(path, "good-token", "claude-sonnet")
    # A signed-in caller asking for the blocked model: the case where both plug-ins must act.
    results[f"{path} good token, blocked model"] = call(path, "good-token", "blocked-model")
    results[f"{path} bad token, allowed model"] = call(path, "bad-token", "claude-sonnet")
results["/v1/messages bad token in x-api-key"] = call("/v1/messages", "bad-token", "claude-sonnet", header="x-api-key")
print(json.dumps(results))
