#!/usr/bin/env bash
set -euo pipefail

IMAGE="${IMAGE:-echo-api:local}"
KIND_CLUSTER="${KIND_CLUSTER:-local}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cd "$ROOT/api"
go mod tidy
docker build -t "$IMAGE" -f Dockerfile .
kind load docker-image "$IMAGE" --name "$KIND_CLUSTER"
echo "Loaded $IMAGE into kind cluster '$KIND_CLUSTER'"
