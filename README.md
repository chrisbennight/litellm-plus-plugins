# litellm-plus-plugins

An opinionated configuration of the [LiteLLM](https://github.com/BerriAI/litellm) proxy, with
plug-ins for three features it does not provide in its open-source build:

- **OAuth identity.** Callers sign in with an OAuth 2.0 / OpenID Connect access token. The plug-in
  checks the token itself and maps its claims to LiteLLM users, teams and roles, creating users
  and teams on first sight so budgets and spend tracking work per person and per team.
- **External policy decisions.** Before each model call, the plug-in asks an outside policy
  service (AuthZEN, with adapters for OPA and Cerbos) whether this caller may use this model,
  sending the token's claims and the model's details. It denies the call when the answer is no,
  and also when the service is slow or unreachable. Each decision is recorded for audit.
- **KServe v2 inference.** Clients call `POST /v2/models/{name}/infer` (the KServe Open Inference
  Protocol) on LiteLLM itself, and get LiteLLM's keys, load balancing, retries, logging and spend
  tracking for non-chat models such as classifiers.

All three are ordinary LiteLLM plug-ins: no fork of LiteLLM is needed.

## Status

Design stage; the Python package exists but has no plug-ins yet. [docs/design.md](docs/design.md)
describes how each plug-in works, what LiteLLM provides already, the gaps each plug-in has to
close, and the order of work.

## Planned order of work

1. Short experiments to confirm four LiteLLM behaviours the design depends on.
2. OAuth identity.
3. External policy decisions, including the audit log and hiding models a caller may not use
   from `/v1/models`.
4. KServe v2 `/infer`, JSON requests first.
5. Passing the caller's identity on to KServe backends (OAuth token exchange).

## Not in scope

MCP, OpenAI-style requests to KServe (LiteLLM handles those as normal models), conditions
attached to an "allow" decision, and a separate gateway in front of LiteLLM.

## Contributing, security, and license

- [CONTRIBUTING.md](CONTRIBUTING.md) explains how to set up a development environment, run the
  checks, and propose a change.
- [SECURITY.md](SECURITY.md) explains how to report a vulnerability privately.
- The code is available under the [MIT License](LICENSE).
