# Search API on Kubernetes: run, diagnose, and grow

## Follow a search request

```mermaid
flowchart LR
    U[Swagger or curl on the host] -->|port-forward 18000 to 8000| S[Service search-api]
    subgraph K[Local kind / catalog-search]
      S --> P[Pod: FastAPI container]
      D[Deployment: maintains one replica] -.-> P
      C[ConfigMap: OPENSEARCH_URL] -.-> P
      P -->|Internal HTTP opensearch:9200| O[OpenSearch Service]
      O --> E[OpenSearch StatefulSet]
      E --> V[PVC: persistent indices]
    end
```

The image packages Python, query dependencies, and `search_api`. A container runs
that image; Uvicorn listens on port 8000 inside it. A Pod hosts the container. The
Deployment manages replicas and replacements, and the Service routes to available
Pods. The API resolves OpenSearch through internal DNS. The host port-forward is
only an access tunnel; it is not part of the API-to-OpenSearch connection.

The API has no persistent application data of its own. Products and transactions
live in OpenSearch. Its PVC survives Pod replacement, but deleting this kind
cluster destroys its local storage.

## Build and deploy

From the repository root, with changes committed to Git:

```bash
./scripts/deploy_api.sh
```

The script tags the image with the full commit, loads it into kind, applies the
ConfigMap/Service/Deployment, and waits for rollout. It targets context
`kind-poc-opensearch`, namespace `catalog-search`. It does not recreate
infrastructure or load datasets. `imagePullPolicy: Never` requires preloading the
image; this is a local lab choice, not a policy for an AWS registry.

Open a tunnel in another terminal unless the port is already forwarded:

```bash
kubectl --context kind-poc-opensearch -n catalog-search port-forward --address 127.0.0.1 service/search-api 18000:8000
```

Open http://127.0.0.1:18000/docs and run `GET /products` with `q=tea`.

```bash
curl -fsS http://127.0.0.1:18000/version
curl -fsS 'http://127.0.0.1:18000/products?q=tea&limit=3'
kubectl --context kind-poc-opensearch -n catalog-search get pods,svc
kubectl --context kind-poc-opensearch -n catalog-search logs deployment/search-api --tail=20
```

`/version` identifies the image commit. Request logs include route templates,
status, and duration, without full queries or product codes. OpenSearch `took_ms`
is backend-reported execution time, not end-to-end HTTP latency.
Dependencies are pinned in `requirements-api.lock`; the `python:3.13-slim` base
tag is mutable. Pinning its digest remains a reproducibility improvement.

## Diagnose and recover

Predict the outcome before each exercise; run one at a time.

**Process replacement.** Obtain the exact API Pod name with
`get pods -l app=search-api` and delete only that Pod. The Deployment replaces it;
the index is unaffected. A port-forward attached to the previous Pod may stop
and need reopening. This is a proposed exercise, not a recorded validation.

**Unavailable dependency without stopping OpenSearch.** Point a new API replica
at a closed port inside its own Pod:

```bash
kubectl --context kind-poc-opensearch -n catalog-search set env deployment/search-api OPENSEARCH_URL=http://127.0.0.1:1
kubectl --context kind-poc-opensearch -n catalog-search get pods -l app=search-api
kubectl --context kind-poc-opensearch -n catalog-search describe deployment/search-api
kubectl --context kind-poc-opensearch -n catalog-search logs deployment/search-api --all-pods=true --tail=20
kubectl --context kind-poc-opensearch -n catalog-search get events --sort-by=.lastTimestamp
```

Liveness checks `/health/live`; readiness checks the product alias. Replace
`FAILED_POD` with the exact failing replica name:

```bash
kubectl --context kind-poc-opensearch -n catalog-search exec FAILED_POD -- python -c 'import httpx; print([(p, httpx.get("http://127.0.0.1:8000"+p).status_code) for p in ["/health/live", "/health/ready"]])'
```

Expected: 200 and 503, without repeated process restarts. The previous healthy
replica remains available during the rollout. Restore immediately:

```bash
kubectl --context kind-poc-opensearch -n catalog-search rollout undo deployment/search-api
kubectl --context kind-poc-opensearch -n catalog-search rollout status deployment/search-api --timeout=180s
```

This configuration-failure exercise was verified on 2026-12-11. `undo` restores
the Deployment template, not an independently edited ConfigMap. After correcting
a ConfigMap, use `rollout restart deployment/search-api`: environment variables
are read at Pod startup. Rolling back a defective image also requires the old
revision and image to remain available. Image-failure testing is still pending.
API rollback and OpenSearch alias rollback are separate operations.

## Map the responsibilities to AWS

This is a proposed migration, with no AWS resources deployed.

| Responsibility | Current lab | Possible AWS destination |
| --- | --- | --- |
| Store images | Local Docker and kind image loading | ECR |
| Orchestrate the API | kind Deployment and Service | EKS to retain Kubernetes |
| Run containers | kind node inside Docker | EC2 or Fargate, depending on platform and requirements |
| Alternative orchestration | Kubernetes | ECS task definitions and services |
| Search engine | OpenSearch with local PVC | Private Amazon OpenSearch Service, after compatibility checks |
| Dataset objects | Moto S3 emulation | S3 with real persistence and access policies |

ECR stores images, EKS provides Kubernetes, and ECS offers another orchestration
model. Fargate supplies compute without managing servers; it is not a registry
or a synonym for Kubernetes. See [AWS containers](https://aws.amazon.com/containers/)
and [Fargate FAQ](https://aws.amazon.com/fargate/faqs/).

For Kubernetes learning, understand this Deployment before evaluating EKS. For
hosting an API without a Kubernetes requirement, evaluate ECS with Fargate.
There is no need to implement both. A real migration still needs private
networking, identity, TLS, ingress, secrets where required, monitoring, backups,
and a cost estimate. The current client does not sign SigV4 requests: changing
the URL alone is insufficient for an IAM-authorized endpoint. Validate supported
engine versions and mappings against [OpenSearch Service](https://docs.aws.amazon.com/opensearch-service/latest/developerguide/what-is.html)
and its [VPC guidance](https://docs.aws.amazon.com/opensearch-service/latest/developerguide/vpc.html).

A separate indexing worker is the proposed functional extension. Reads stay in
FastAPI; RabbitMQ buffers updates; workers own indexing. See the
[RabbitMQ design and failure demonstrations](RABBITMQ-EVENT-INDEXING.md).

## Understand the business dashboard boundary

The [business dashboard](BUSINESS-DASHBOARD.md) queries transactions directly from
OpenSearch. Swagger queries the product projection through FastAPI. Searching for
`tea` does not generate a sale or change historical sales totals.

Recorded totals for January–June 2011:

| Line classification | Lines | Signed amount, GBP |
| --- | ---: | ---: |
| sale | 197,408 | 3,868,017.820 |
| cancellation | 3,766 | -353,726.610 |
| adjustment | 2,248 | 134,702.531 |
| Total | 203,422 | 3,648,993.741 |

These are historical source amounts, not collected revenue or profit.
Cancellation lines are not complete canceled orders. Categories are excluded
from the current dashboard: 1,623 sale lines containing COFFEE were incorrectly
classified as `fees` by the FEE substring heuristic. Monetary totals are unchanged;
category correction requires a controlled data migration.

A single recorded request returned HTTP 200, 52 matches, and 3 items: client
65.5 ms, FastAPI middleware 15.6 ms, OpenSearch `took_ms=6`. These are historical
samples, not a latency percentile or capacity benchmark. Client time includes
transport and the tunnel; middleware time does not measure complete delivery to
the client. Logs exist, but centralized telemetry and OpenTelemetry are deferred.
