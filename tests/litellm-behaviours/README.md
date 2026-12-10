# LiteLLM behaviour tests

These tests check the LiteLLM behaviours the design depends on (issue #2). Run them before moving
the LiteLLM pin, because the router now lives in Rust and changes between releases.

## Running them

```sh
./tests/litellm-behaviours/run.sh
```

Needs Docker. The script starts LiteLLM (pinned by digest in `run.sh`), Postgres and a fake
upstream server on a Docker network with no internet access, runs `run_tests.py`, prints the
results as JSON on standard output (progress goes to standard error), and removes everything it
created. Each run uses its own container names, so runs do not interfere. Files are copied into the containers, so it
also works where Docker cannot bind-mount local folders. To try another LiteLLM image, set
`LITELLM_IMAGE` to its digest.

The tests record what LiteLLM does rather than asserting it, because the goal is to learn the
behaviour. Compare the output with the results below after each upgrade. `results/1.112.2.json` is
one run's output with the image digest, version and date added by hand at the top.

What is here:

- `mock_upstream.py`: one fake server that plays a chat model, a healthy KServe server, and KServe
  servers that always answer 503, 400 or 404. The hostname used to reach it decides which.
- `plugins/probe_plugin.py`: a test plug-in, not for production. It adds `POST /v2/models/{name}/infer`
  through `async_setup_proxy()`, can pass its own `provider_config`, and has a policy filter
  (`async_filter_deployments`) whose deny list the tests change.
- `plugins/config.yaml`: the LiteLLM configuration for the tests.

## Results on LiteLLM 1.112.2 (2026-12-09)

Image `ghcr.io/berriai/litellm@sha256:3c608333c550304e7fbfa2bcfc0cb9d6a901bba99d9b797d0ea1e3dcb268ed6f`.

**Q1. Can an ordinary key reach a route added by a plug-in?** Only with the right `allowed_routes`.

| Key | `/v2/.../infer` | Same, with our access and budget checks | Chat |
|---|---|---|---|
| No route setting | 401 (admin only) | 401 | 403 (no chat model allowed) |
| `metadata.allowed_passthrough_routes: ["/v2/"]` | 401 | 401 | 403 |
| `allowed_routes: ["/v2/"]` | 403 (exact match only) | 403 | 403 |
| `allowed_routes: ["/v2/*"]` | 200 | 200 | 403 (lost chat) |
| `allowed_routes: ["llm_api_routes", "/v2/*"]` | 200 | 200 | 200 |
| Same, but no access to the model | **200** | 403 | 200 |
| Same, but over budget | **200** | 400 | refused |

LiteLLM does not check model access or budgets on plug-in routes. The test plug-in's re-check
refuses both: model access through LiteLLM's `can_key_call_model`, and the budget by comparing the
key's spend with its budget itself. Which LiteLLM budget check the real KServe plug-in calls is
still to be decided. `allowed_passthrough_routes` applies only to `pass_through_endpoints` in the
configuration.

**Q2. Do retries and fallbacks work for KServe pass-through calls?** Yes, but every upstream error
is treated the same.

- 503, 400 and 404 were all retried: the failing server (`order: 1`) got 3 attempts, then the
  healthy server (`order: 2`) answered 200.
- The failing server was never put into cooldown (`allowed_fails: 1`): the next 4 requests sent it
  12 more attempts.
- A group whose only server answers 503 fell back to its fallback group, which answered 200.
- Cause, recorded for every failed attempt: the error is `httpx.HTTPStatusError` with no
  `status_code` (the upstream status is only on its response), so the router cannot tell a 400
  from a 503.

**Q3. Does our `provider_config` reach the code that sends the request?** Yes. The fake server
received the marker header only when the plug-in passed its own `provider_config`.

**Q4. What happens when the policy filter rejects every server?**

- The filter ran on every retry and on the fallback group. Rejecting `chat-a` sent the request to
  its fallback `chat-b`, which answered 200.
- Rejecting both groups gave **429 "No deployments available… try again in 60 seconds"**, not 403.
- Rejecting a KServe group made `allm_passthrough_route` raise a `BadRequestError` (400, "LLM
  Provider NOT provided"), which the test plug-in answered as 502. Nothing reached the server.
- Rejections did not put the server into cooldown: once allowed again, it answered 200 at once.
- **Asking for a server by its ID (`chat-e-server-id`) was served while its group was rejected.**
  The filter was not called for that request and the upstream server received it, so naming a
  server by ID skips the policy filter.
