# Design: three plugins for the LiteLLM proxy

Based on reading LiteLLM's source at commit `85f89d7` and on published work, both on 2026-12-02.
LiteLLM changes quickly, so re-check each fact below against the pinned version before relying on it.

"Private API" below means internal LiteLLM code the plugin calls but LiteLLM does not
promise to keep stable. Each one needs its own test so an upgrade that breaks it fails loudly.

## Overall assessment

- **All three plugins can be built without forking LiteLLM.**
- **Nobody has published the KServe v2 `/infer` plugin or an AuthZEN/Cerbos policy plugin for LiteLLM.**
  Two small OPA-only projects exist (mint-litellm, Microsoft agent-governance-toolkit).
- **One team built the OAuth `custom_auth` plugin and then replaced it with a sidecar** that trades
  a JWT for a short-lived LiteLLM key (aegisx9 issue #86, 2026-10).
- **The main risks are not technical difficulty. They are:**
  1. reliance on fast-moving private APIs while LiteLLM is being rewritten in Rust;
  2. safety defaults that are easy to get wrong;
  3. one licensing point operators should check (see "Licensing note").

## Facts checked in the code that shape the design

1. `custom_auth` runs before the Rust auth step.
   - If it returns a `UserAPIKeyAuth`, the database key lookup and the enterprise JWT gate never run.
   - If it returns a string, that string is treated as a normal LiteLLM key.
2. When `custom_auth` is set, LiteLLM skips its model-access, budget and team checks for every
   request, unless `general_settings.custom_auth_run_common_checks: true` is set.
3. LiteLLM always installs the bundled `litellm-enterprise` package (a required dependency), and
   every `custom_auth` call passes through its wrapper `enterprise_custom_auth`.
   - That wrapper has no license check; it just calls your function.
   - Only this wrapper accepts a string return value.
   - The package's license requires a paid license for production use.
4. A 403 raised inside the router is treated as a deliberate block, so the request does not
   fall back to another model.
5. `async_filter_deployments` runs once for each model group the router tries, so it also runs
   for fallback groups.
6. Routes a plugin adds through `CustomLogger.async_setup_proxy()` sit behind key auth, with these gaps:
   - non-admin keys need `allowed_passthrough_routes` in their metadata;
   - model access and budgets are not checked, because the model is not in the request body.
7. Authentication on pass-through routes is now free.
   - The code comment says it "used to be enterprise-only".
   - The documentation is out of date and still calls it enterprise.
8. Making `/v2/health/ready` reachable without a key needs `public_routes`, which is a premium
   feature. So health checks will need a key.

## Plugin A: OAuth/OIDC identity (`oidc_auth`)

**Shape:** an `async` function set as `general_settings.custom_auth`.

**How it handles each token:**
- **`sk-` keys and the master key:** returns the key string unchanged, so LiteLLM handles them
  normally. The admin UI needs this, because it uses `sk-` session keys.
- **JWTs (signed tokens):**
  - Checks the signature against the identity provider's published keys (JWKS). Accepts only
    asymmetric algorithms such as RS256 or ES256.
  - Requires `iss`, `aud`, `exp`, `iat`, and `typ=at+jwt` where the provider sets it (the RFC 9068
    profile for JWT access tokens).
  - Allows a small clock-skew margin.
  - Caches the key set and fetches it again, rate-limited, when it sees an unknown key ID (`kid`).
    This handles key rotation.
- **Opaque tokens, as an option:** asks the provider's introspection endpoint (RFC 7662) and caches
  the answer by a hash of the whole token until it expires.

**What it maps:**
- **Claims to a `UserAPIKeyAuth`:**
  - `user_id` from `iss|sub`, `team_id`, `org_id`, `end_user_id`;
  - `user_role`, which is never `PROXY_ADMIN` unless an explicit allow list says so;
  - `jwt_claims` (the whole claim set);
  - `token` set to a stable value, `sha256(iss|sub)`, so per-key rate limits group requests correctly.
- **Optionally, users and teams created on first sight**, using LiteLLM's upsert helpers
  (`get_user_object(..., user_id_upsert=True)`, `get_team_object(..., team_id_upsert=True)`).
  - These are private APIs.
  - The 5-user cap does not apply on this path; it applies only to admin UI SSO sign-in.
- **Access groups:** handled by the built-in `access_group_rules`, for example
  `jwt_claims.groups contains X` → access group `gpt4`. No new code is needed.

**Required settings:**
- `custom_auth_run_common_checks: true`
- `enable_post_custom_auth_checks: true`

**What then works without extra code:**
- model access (key, team and access group);
- spend logs that include the user and team IDs;
- logging metadata, including the claims;
- rate limits.

**What needs the user and team rows to exist (so turn on first-use creation):**
- budgets;
- the spend counters per user and team;
- admin UI visibility.

**JWT library:** PyJWT and `cryptography`, both already LiteLLM dependencies. Fetch keys with
LiteLLM's async HTTP client, not `PyJWKClient`, which blocks.

**Alternative for operators who cannot use the bundled enterprise package:** a sidecar in front of LiteLLM that
checks the JWT and swaps it for a short-lived LiteLLM key through the admin API (the aegisx9
design). It uses only LiteLLM's public API, but it is a separate service with its own state.

## Plugin B: external policy decision point (`pdp_authz`)

**Shape:** one `CustomLogger` subclass, listed first in `litellm_settings.callbacks`. It has three hooks.

**1. `async_pre_call_hook`** runs once per request, after login and before a server is picked.
- **Subject:** the token claims, the user, the team.
- **Action:** chat, embeddings or infer.
- **Resource:** the requested model name and its resolved group name, the group's `model_info` and
  tags, and the provider.
- **On deny:** raises a 403.
- **On allow:** the request continues unchanged. Conditions attached to an allow are out of scope
  for now, so the plugin treats every answer as plain allow or deny.

**2. `async_filter_deployments`** runs for each model group the router tries, including fallback groups.
- Evaluates each candidate deployment: provider, region taken from `api_base`, `model_info.id`, tags.
- Returns only the allowed ones.
- This means a denied model cannot be reached through a fallback, and an allowed model cannot fall
  back to a denied one.

**3. `async_pre_call_deployment_hook`** (optional) re-checks the cached decision for the deployment
actually chosen. It also covers SDK-level calls that skip the proxy pre-call hook.

**Talking to the decision service:**
- **One interface, AuthZEN 1.0** (a Final specification since 2026-01), with adapters for OPA and Cerbos.
- **Timeouts:** about 300 ms, using LiteLLM's shared async HTTP client.
- **Refuse when unsure:** if the service is down, slow, or returns an unclear answer, deny.
- **Caching:**
  - Decisions are cached in memory, keyed by a hash of the claims, action, model group,
    deployment and policy version.
  - A cached decision never outlives the token's `exp`.
  - Errors are never cached.

**Audit:** each decision (allow or deny, reason, policy version, decision ID) is written into
`spend_logs_metadata`, so it reaches spend logs and every logging callback.

**Routes it does not cover (each needs a test and an explicit decision):**
- **No pre-call hook today:**
  - assistants and threads;
  - `/rag/*`;
  - provider pass-throughs (`/azure/*`, `/vllm/*`);
  - realtime WebSocket turns, which also skip the router filter;
  - `/health/test_connection`.
- **No model in the request** (needs a resource scheme of its own): files, batches and vector stores.
- **Reported bypass:** LiteLLM issue #31118 (open) says a caller can put `model` inside
  `extra_body` and avoid model checks. Plugin B should reject or normalize that.

**What not to use:**
- `CustomLoggerV2`: still a feature in progress.
- `GenericGuardrailAPI`: guardrails can be skipped per request.
- `policy_engine`: it only chooses guardrails; it does not decide access.

## Plugin C: KServe v2 `/infer` (`kserve_litellm`)

**C1. Clients send native v2 `/infer` requests. This is the main deliverable.**

The routes are added by a `CustomLogger.async_setup_proxy()`:
- `POST /v2/models/{name}[/versions/{v}]/infer`
- `GET /v2/models/{name}`
- `GET /v2/models/{name}/ready`
- `GET /v2/health/{live,ready}`

**How an infer request is handled:**
- Treats `{name}` as a LiteLLM model group.
- Runs a small auth helper (`auth_shim.py`, the only module that touches private auth code). It
  re-runs LiteLLM's model-access and budget checks with `{"model": name}`, the same way LiteLLM's
  own Anthropic pass-through does.
- Calls `ProxyBaseLLMRequestProcessing.base_passthrough_process_llm_request` with
  `route_type=allm_passthrough_route`, plus a `KServeV2PassthroughConfig`.
- **Comes from LiteLLM without extra code:**
  - key auth;
  - the pre-call hooks, including plugin B;
  - load balancing across deployments, per-deployment rpm, and cooldowns;
  - logging callbacks;
  - spend attribution.
- **Cost:** a per-request and per-input price, read from `model_info`, is added through
  `additional_response_cost` in `async_pre_call_deployment_hook`.

**Limits to accept or fix:**
- **Not available:** token-based limits (tpm) and caching, because tensors carry no token usage.
- **Text guardrails** only see the request if text tensors are turned into messages for logging.
- **Not yet confirmed (spike first):**
  - whether retries and fallbacks fire on upstream 5xx responses;
  - whether `provider_config` survives the router.
- **Binary tensor extension:** postpone it. The `Inference-Header-Content-Length` header is dropped
  today, so start with JSON-only requests.
- **Keys:** each key needs `metadata.allowed_passthrough_routes: ["/v2/"]`.
- **Group names:** do not name a model group `v2`, `models`, `infer` or `versions`.

**C2 (OpenAI chat over KServe) is out of scope.** OpenAI-style backends are added as normal
LiteLLM models; no plugin is needed.

## Engineering approach

- **Packaging:** ship one installable Python package, not files next to `config.yaml`. Loading
  from a file can create duplicate module copies.
- **Pin LiteLLM** to an exact version and image digest. LiteLLM had two supply-chain compromises in
  2026 (1.82.7/1.82.8 and 1.107.0).
- **Startup self-check:** fail on start if any hook or private API the plugins rely on is missing
  or has changed signature (the mint-litellm pattern).
- **Tests:** copy the patterns in `tests/unit/llms/test_custom_llm.py`,
  `tests/unit/passthrough/test_passthrough_main.py`, and
  `tests/integration/authorization/test_bedrock_passthrough_model_access.py`.
  - Use fake KServe, identity provider (JWKS) and decision-service servers.
  - Cover: deny returns 403; a deny on A cannot be reached through fallback to B; a slow decision
    service means deny; budget exceeded; spend row written; retry on 503.
  - Include a test that the `extra_body.model` bypass is blocked.
  - Include one test per private API.
- **Upgrades:** run the whole suite against each new LiteLLM release before moving the pin.

## Phases

0. **Spikes, a few days each:**
   - Can a key reach `async_setup_proxy` routes, and does the access shim work?
   - Do retries and fallbacks fire on upstream 5xx through `allm_passthrough_route`?
   - Does `provider_config` survive the router?
   - Does returning `[]` from `async_filter_deployments` fall back cleanly?
1. **Plugin A, OIDC identity**, including creating users and teams automatically.
   Plugins B and C depend on its claims.
2. **Plugin B, the policy plugin**, on chat, embeddings and responses first, then the route
   gaps. Includes the decision audit log and hiding disallowed models from `/v1/models`.
3. **Plugin C1, native `/infer`**, JSON only.
4. **Token exchange to KServe backends**, so they see the real user.
5. **Later, only if needed:** binary tensors.

## Design decisions

1. **KServe direction:** native v2 `/infer` only (C1). OpenAI-style backends are configured as
   normal LiteLLM models.
2. **Decision service unavailable:** deny everything.
3. **Users and teams:** created automatically from token claims.
4. **`sk-` keys:** Plugin A returns them as strings for LiteLLM to check normally (see
   "Licensing note").

## Scope

- **In scope, beyond the three plugins:**
  - token exchange to backends (RFC 8693, on-behalf-of);
  - hiding disallowed models from `/v1/models` (`async_filter_listed_models`, backed by plugin B);
  - an append-only decision audit log.
- **Out of scope:** MCP. Plugin B does not handle `call_mcp_tool`, and MCP routes should stay
  disabled.
- **Out of scope for now:**
  - data-classification labels and "allow with conditions" answers (obligations) from the
    decision service. Plugin B treats every answer as plain allow or deny.
  - a separate edge gateway (Envoy Gateway or agentgateway) in front of LiteLLM.

## Licensing note

LiteLLM is MIT-licensed except `litellm/enterprise/`, which needs a paid license for production
use. LiteLLM installs that package by default, and every `custom_auth` call, including Plugin A's,
passes through its small `enterprise_custom_auth` wrapper. The wrapper has no license check and is
what lets a string return value be checked as a normal LiteLLM key. Plugin A contains no code from
`litellm/enterprise/`. Operators should decide for themselves whether this suits their license
situation; this is not legal advice. The sidecar alternative under Plugin A avoids the question.
