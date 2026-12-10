#!/bin/bash
# Checks whether LiteLLM's Rust fast path (LITELLM_RUST_FIRST=true) skips the plug-ins. For each
# configuration in plugins/, it starts LiteLLM and a fake Anthropic server on a Docker network with
# no internet access, sends test requests, and records which gateway answered (the
# x-litellm-gateway header) and which plug-in hooks ran. Prints JSON on standard output and
# progress on standard error, and removes everything it created.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
LITELLM_IMAGE="${LITELLM_IMAGE:-ghcr.io/berriai/litellm@sha256:3c608333c550304e7fbfa2bcfc0cb9d6a901bba99d9b797d0ea1e3dcb268ed6f}" # v1.112.2
PYTHON_IMAGE="python@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e" # 3.13-alpine
PREFIX="rustfp-$$-${RANDOM}" # unique per run, so runs never remove each other's containers
NET="${PREFIX}-net"
# Test-only value for a throwaway stack with no internet access.
MASTER_KEY="sk-fast-path-test-master"

stop_containers() {
  # -v also removes the containers' anonymous volumes.
  docker rm -f -v "${PREFIX}-litellm" "${PREFIX}-mock" >/dev/null 2>&1 || true
}
cleanup() {
  stop_containers
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT
docker network create --internal "$NET" >/dev/null

run_config() {
  local config="$1"
  stop_containers
  docker create --name "${PREFIX}-mock" --network "$NET" --network-alias mock \
    -e LITELLM_MASTER_KEY="$MASTER_KEY" "$PYTHON_IMAGE" python -u /w/mock_anthropic.py >/dev/null
  docker cp "$HERE/." "${PREFIX}-mock:/w" >/dev/null
  docker start "${PREFIX}-mock" >/dev/null
  docker create --name "${PREFIX}-litellm" --network "$NET" --network-alias litellm \
    -e LITELLM_MASTER_KEY="$MASTER_KEY" -e LITELLM_RUST_FIRST=true -e PYTHONUNBUFFERED=1 \
    -e LITELLM_LOCAL_MODEL_COST_MAP=True \
    "$LITELLM_IMAGE" --config "/app/plugins/$config" --port 4000 --num_workers 1 >/dev/null
  docker cp "$HERE/plugins" "${PREFIX}-litellm:/app/plugins" >/dev/null
  docker start "${PREFIX}-litellm" >/dev/null

  # The limit is measured in elapsed time, so slow readiness replies cannot stretch it.
  local ready=0 deadline=$((SECONDS + 180))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if docker exec "${PREFIX}-mock" python -c \
      "import urllib.request; urllib.request.urlopen('http://litellm:4000/health/readiness', timeout=2)" >/dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 2
  done
  if [ "$ready" -ne 1 ]; then
    echo "LiteLLM did not become ready within 3 minutes for $config; its last log lines:" >&2
    docker logs --tail 40 "${PREFIX}-litellm" >&2 || true
    exit 1
  fi

  echo "running $config" >&2
  local requests upstream markers
  requests="$(docker exec "${PREFIX}-mock" python -u /w/client.py)"
  upstream="$(docker exec "${PREFIX}-mock" python -c \
    "import urllib.request; print(urllib.request.urlopen('http://localhost:8080/_count', timeout=5).read().decode())")"
  # A configuration without plug-ins prints no markers; that is a result, not an error.
  markers="$(docker logs "${PREFIX}-litellm" 2>&1 | { grep -oE 'PROBE_MARKER [a-z_]+ [^ ]+' || true; } | sort | uniq -c | \
    awk '{printf "%s\"%s %s\": %s", (NR>1?", ":""), $3, $4, $1}')"
  printf '"%s": {"requests": %s, "upstream": %s, "hook_calls": {%s}}' "$config" "$requests" "$upstream" "$markers"
}

echo "LiteLLM image: $LITELLM_IMAGE" >&2
printf '{'
first=1
for config in cfg_none.yaml cfg_auth.yaml cfg_callback.yaml cfg_both.yaml; do
  [ "$first" -eq 1 ] || printf ', '
  first=0
  run_config "$config"
done
printf '}\n'
