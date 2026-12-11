#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -n "$(git status --porcelain --untracked-files=normal)" ]]; then
  echo 'Commit or stash changes first so the image identifies its exact source.' >&2
  exit 1
fi
revision=$(git rev-parse HEAD)
image="search-api:${revision}"
kubectl --context kind-poc-opensearch -n catalog-search get service opensearch >/dev/null
docker build --build-arg "APP_VERSION=${revision}" -t "$image" .
kind load docker-image --name poc-opensearch "$image"
# Render before applying: never deploy the placeholder image.
sed "s|image: search-api:local|image: ${image}|" k8s/search-api.yaml |
  kubectl --context kind-poc-opensearch -n catalog-search apply -f -
kubectl --context kind-poc-opensearch -n catalog-search rollout status deployment/search-api --timeout=180s
