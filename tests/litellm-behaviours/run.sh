#!/bin/bash
# Starts LiteLLM, Postgres and the fake upstream servers on a Docker network with no internet
# access, runs the behaviour tests from issue #2, prints the results, and removes everything.
# Files go into containers with `docker cp`, so it also works where bind mounts are unavailable.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
LITELLM_IMAGE="${LITELLM_IMAGE:-ghcr.io/berriai/litellm@sha256:3c608333c550304e7fbfa2bcfc0cb9d6a901bba99d9b797d0ea1e3dcb268ed6f}" # v1.112.2
POSTGRES_IMAGE="postgres@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d" # 16.16-alpine
PYTHON_IMAGE="python@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e" # 3.13-alpine
PREFIX="llmbt-$$-${RANDOM}" # unique per run, so runs never remove each other's containers
NET="${PREFIX}-net"
# Test-only values for a throwaway stack with no internet access.
MASTER_KEY="sk-behaviour-test-master"
DB_PASSWORD="behaviour-test-only"

cleanup() {
  # -v also removes the containers' anonymous volumes, such as Postgres's data.
  docker rm -f -v "${PREFIX}-litellm" "${PREFIX}-mock" "${PREFIX}-pg" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup
docker network create --internal "$NET" >/dev/null

docker run -d --name "${PREFIX}-pg" --network "$NET" --network-alias pg \
  -e POSTGRES_PASSWORD="$DB_PASSWORD" -e POSTGRES_USER=litellm -e POSTGRES_DB=litellm "$POSTGRES_IMAGE" >/dev/null

docker create --name "${PREFIX}-mock" --network "$NET" \
  --network-alias mock-openai --network-alias good --network-alias bad503 \
  --network-alias bad400 --network-alias bad404 \
  -e LITELLM_MASTER_KEY="$MASTER_KEY" "$PYTHON_IMAGE" python -u /w/mock_upstream.py >/dev/null
docker cp "$HERE/." "${PREFIX}-mock:/w" >/dev/null
docker start "${PREFIX}-mock" >/dev/null

for attempt in $(seq 1 60); do
  # Check over TCP, as LiteLLM connects: during first start Postgres briefly listens on its socket only.
  docker exec "${PREFIX}-pg" pg_isready -h 127.0.0.1 -U litellm >/dev/null 2>&1 && break
  if [ "$attempt" -eq 60 ]; then echo "Postgres did not become ready within 60 seconds" >&2; exit 1; fi
  sleep 1
done

docker create --name "${PREFIX}-litellm" --network "$NET" --network-alias litellm \
  -e LITELLM_MASTER_KEY="$MASTER_KEY" \
  -e LITELLM_SALT_KEY="sk-behaviour-test-salt" \
  -e DATABASE_URL="postgresql://litellm:${DB_PASSWORD}@pg:5432/litellm" \
  -e LITELLM_LOCAL_MODEL_COST_MAP=True -e LITELLM_LOG=ERROR \
  "$LITELLM_IMAGE" --config /app/plugins/config.yaml --port 4000 --num_workers 1 >/dev/null
docker cp "$HERE/plugins" "${PREFIX}-litellm:/app/plugins" >/dev/null
docker start "${PREFIX}-litellm" >/dev/null

ready=0
for _ in $(seq 1 120); do
  if docker exec "${PREFIX}-mock" python -c \
    "import urllib.request; urllib.request.urlopen('http://litellm:4000/health/readiness', timeout=2)" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [ "$ready" -ne 1 ]; then
  echo "LiteLLM did not become ready within 4 minutes; its last log lines:" >&2
  docker logs --tail 40 "${PREFIX}-litellm" >&2 || true
  exit 1
fi

echo "LiteLLM image: $LITELLM_IMAGE" >&2
docker exec "${PREFIX}-mock" python -u /w/run_tests.py
