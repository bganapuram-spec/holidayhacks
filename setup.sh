#!/bin/sh
# Prepares PatchGate and checks it. Needs uv, npm, git and a running Docker engine. No keys needed.
set -eu
cd "$(dirname "$0")"
for tool in uv npm git docker; do command -v "$tool" >/dev/null || { echo "Please install $tool first."; exit 1; }; done
docker info >/dev/null 2>&1 || { echo "Docker isn't running. On a Mac: colima start --cpu 2 --memory 2 --disk 10 --mount none"; exit 1; }
npm ci --silent
uv sync --quiet
uv run pytest -q -n 4
