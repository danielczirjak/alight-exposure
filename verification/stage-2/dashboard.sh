#!/bin/sh
# Runs dashboard_checks.py with Chromium from a small Docker image, on the host network.
#   BASE_URL=http://127.0.0.1:8080 ./dashboard.sh [-k substring]
set -e
here=$(cd "$(dirname "$0")" && pwd)
image=verifier-playwright-chromium:2
if ! docker image inspect "$image" >/dev/null 2>&1; then
  printf '%s\n' \
    'FROM python:3.12-slim-bookworm' \
    'RUN apt-get update && apt-get install -y --no-install-recommends chromium fonts-dejavu-core libatomic1 && rm -rf /var/lib/apt/lists/*' \
    'RUN pip install --no-cache-dir playwright' \
    'ENV CHROMIUM_PATH=/usr/bin/chromium PYTHONDONTWRITEBYTECODE=1' \
    | docker build -q -t "$image" - >/dev/null
fi
exec docker run --rm --init --network host -v "$here:/checks:ro" -e "BASE_URL=${BASE_URL:?set BASE_URL}" "$image" python -B /checks/dashboard_checks.py "$@"
