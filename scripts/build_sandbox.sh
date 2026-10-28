#!/bin/bash
# Build the sandbox image used for running generated tests (preinstalls pytest + FastAPI stack)
set -euo pipefail
cd "$(dirname "$0")/.."
docker build -t agent-sandbox:py3.11 -f docker/sandbox.Dockerfile .
echo "Built agent-sandbox:py3.11"
