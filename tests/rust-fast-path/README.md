# Rust fast-path test

With `LITELLM_RUST_FIRST=true`, LiteLLM's Rust gateway answers some requests itself (today
`POST /v1/messages` for Claude models) and forwards the rest to Python. Our plug-ins are Python
(`custom_auth` and `CustomLogger` callbacks), so a request answered in Rust could skip sign-in and
policy checks. This test checks that it does not (issue #2, question 5). Run it on every LiteLLM
upgrade, because the Rust gateway takes on more requests over time.

## Running it

```sh
./tests/rust-fast-path/run.sh
```

Needs Docker. For each configuration in `plugins/`, the script starts LiteLLM (pinned by digest in
`run.sh`) with `LITELLM_RUST_FIRST=true` and a fake Anthropic server on a Docker network with no
internet access, sends test requests, and records which gateway answered (the `x-litellm-gateway`
header) and how often each plug-in hook ran. It prints JSON on standard output and progress on
standard error, uses its own container names, and removes everything it created. To try another
LiteLLM image, set `LITELLM_IMAGE` to its digest.

The configurations:

- `cfg_none.yaml`: no plug-ins, to show the Rust gateway is active.
- `cfg_auth.yaml`: a `custom_auth` that accepts only the token `good-token`.
- `cfg_callback.yaml`: a callback whose pre-call hook refuses the model `blocked-model` with 403.
- `cfg_both.yaml`: both, as the planned plug-ins use.

## Results on LiteLLM 1.112.2 (2026-12-10)

Image `ghcr.io/berriai/litellm@sha256:3c608333c550304e7fbfa2bcfc0cb9d6a901bba99d9b797d0ea1e3dcb268ed6f`.
`results/1.112.2.json` holds one run's output, with the image digest, version and date added by
hand at the top.

| Configuration | `/v1/messages` answered by | Hooks ran | Outcome |
|---|---|---|---|
| No plug-ins | `rust` for the master key | none | Both models answered 200 to the master key; other tokens 401 |
| `custom_auth` only | `python; reason=settings` | sign-in on every request | `good-token` 200 for both models (no policy hook); master key and other tokens 401 |
| Callback only | `python; reason=settings` | pre-call hook on every model call | Master key: allowed model 200, `blocked-model` 403; other tokens 401 |
| Both | `python; reason=settings` | sign-in and pre-call hook | `good-token`: allowed model 200, `blocked-model` 403; master key and other tokens 401 |

The same holds for `/v1/chat/completions`, which Rust never serves (`python; reason=route` without
plug-ins).

**The Rust gateway did not skip the plug-ins.** For the requests tested (`/v1/messages` and
`/v1/chat/completions` with the master key and the test tokens), configuring `custom_auth` or a
custom callback sent every request to Python. `custom_auth` also received the master key, so a
sign-in plug-in that refuses unknown tokens locks out the master key unless it passes it through.
Virtual `sk-` keys and other routes were not tested here.
