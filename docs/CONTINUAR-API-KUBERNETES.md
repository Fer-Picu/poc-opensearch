# Project handoff: search API, Kubernetes, and business analytics

Updated 2026-12-12. This is a continuation guide and evidence register. Its original
filename is retained for existing links. Dated validations describe past runs;
inspect live state before claiming that services or datasets are currently available.

## Objective and portfolio scope

Build a small, testable search API on local Kubernetes and explain a request end
to end: deployment, search, dependency failure, diagnosis, and recovery. The lab
also demonstrates historical retail analytics with explicit metric definitions.

The project was inspired by a Senior Search Backend role involving Python,
FastAPI, OpenSearch, event indexing, Kubernetes, and delivery practices. It is
personal engineering evidence, not a claim of production operations, high
availability, or million-document scale.

The current priority is understanding meaningful business metrics. Centralized
logs/OpenTelemetry are deferred. RabbitMQ is a documented future design, not an
installed service: [event indexing proposal](RABBITMQ-EVENT-INDEXING.md).

## Boundaries

- Repository: https://github.com/Fer-Picu/poc-opensearch.
- Kubernetes context: `kind-poc-opensearch`; kind cluster: `poc-opensearch`.
- Namespace: `catalog-search`.
- Use short-lived feature branches and preserve unrelated working-tree changes.
- Verify Git remote and identity before publishing; do not modify the portfolio site as part of this lab.
- Keep datasets, credentials, kubeconfig, logs, and runtime artifacts out of Git.
- Preserve the existing cluster, namespace, PVCs, indices, and previous snapshots.
- Complete one milestone with evidence and explanation before adding components.

## Implemented architecture

```mermaid
flowchart LR
    user[Swagger / curl] -->|Loopback port-forward| svc[API Service]
    subgraph cluster[Local kind / catalog-search]
        svc --> api[FastAPI Deployment]
        api -->|Internal Service DNS| osservice[OpenSearch Service]
        osservice --> os[OpenSearch StatefulSet + PVC]
        dash[Business and evaluation dashboards] --> osservice
        moto[Moto S3]
    end
    files[Validated host samples] --> builder[Host snapshot builder]
    builder -->|Administrative port-forward| osservice
```

Batch ingestion and snapshot publishing run on the host. API requests use
`http://opensearch:9200` inside Kubernetes and do not depend on a host OpenSearch
tunnel. Dashboards query transactions; the API queries the product alias.

| Component | Implementation | Remaining limitation |
| --- | --- | --- |
| Ingestion | `scripts/ingest_retail.py`, validation and emulated S3 round-trip | Host process; historical input |
| Transactions | `online-retail-transactions-v1` | Not a current commercial catalog |
| Product projection | `scripts/index_products.py`, versioned snapshots and alias | Batch rebuild, no event updates |
| API | `search_api/main.py`, Dockerfile, `k8s/search-api.yaml` | Local-only deployment |
| Search | v2 analyzer, weighted `multi_match`, code boosts, exact filters | Small developer-proposed evaluation set |
| Pagination | Bounded offset/limit, maximum 50 items and 1,000-result window | No PIT; index changes can affect pagination |
| Health | Independent liveness and backend-dependent readiness | No production availability claim |
| Dashboard | `scripts/business_dashboard.py` | Historical amounts, no margin/conversion data |
| CI | `.github/workflows/ci.yml`, unit/HTTP and real-backend integration | Remote run unverified; no image build or CD job |
| Events | Design document only | No RabbitMQ producer, broker, or worker |

Manifest versions: OpenSearch 3.10.1, Dashboards 3.10.0, Moto 5.2.7. The kind node
image is digest-pinned. OpenSearch uses a 5 GiB PVC. Single-node HTTP without
authentication/TLS is only appropriate for this isolated local lab.

Product fields describe observed historical sales: code, description variants,
countries, dates, sale-line count, and inferred title color tokens. They do not
prove stock, current prices, brands, or shipping availability. Description ties
use date and row ID deterministically, not reconstructed intraday chronology.

## Milestones and dated evidence

### 1. Search contracts and continuous integration — 2026-12-11

Initial baseline commit `fa5ad2e` had a host-only API and 34 passing tests. The
first milestone recorded 67 passing tests covering HTTP contracts, projection,
publisher guarantees, and synthetic integration with real OpenSearch.

Integration used unique test indices and aliases and cleaned them up. The
existing alias and dataset were retained: 3,360 products, 203,422 transactions.
An in-memory mutation that ignored Bulk errors made the expected test fail with
`DID NOT RAISE`, demonstrating the regression guard. Production code was not
modified for that experiment.

The workflow was prepared but no remote Actions execution was verified. A
TestClient/httpx deprecation warning was observed with the locked dependencies.
Reproduction and the failure exercise: [milestone validation](HITO-1-VALIDACION.md).

### 2. Image packaging and Kubernetes deployment — 2026-12-11

Image commit `5d227483cc53bfc79e0c9bc89b9adfa5d7b739a7` was built, loaded into
kind, and deployed. The API ran as UID 10001 with a read-only filesystem. API
runtime dependencies were separated from XLSX/S3 ingestion, while importers
retained loopback restrictions. Backend: `http://opensearch:9200`.

Swagger returned HTTP 200 through the Service; `tea` returned 52 products. The
host Uvicorn process was stopped, and `/version` identified the image commit.
The OpenSearch administrative tunnel was not part of API query execution.

A controlled rollout pointed a new replica at `http://127.0.0.1:1`: liveness
returned 200, readiness 503, and the previous replica kept serving. `rollout undo`
restored the healthy template. OpenSearch and its indices were untouched.

The stage recorded 80 passing tests including integration. A single container
sample measured 65,683,456 bytes in `memory.current` (about 62.6 MiB) and cumulative
CPU 3,108,229 microseconds, without throttling in that sample. This is not a
capacity benchmark. Metrics Server was not installed at verification.

Runbook and proposed AWS mapping: [API on Kubernetes](API-KUBERNETES.md).
Pod replacement, defective-image rollback, and load testing remain separate
exercises; a successful configuration rollback does not prove all three.

### 3. Search quality — 2026-12-11

Mapping/analyzer v2, catalog fields, `multi_match`, and evaluation were added.
The recorded deployed API image is
`3d56981c2dba950c0a8911e770d05069d588a202`.

The delivery recorded 84 passing tests. All 13 evaluation cases were repeated
through the Kubernetes Service and matched the direct candidate IDs/order.
Swagger and readiness returned 200. Counts remained 3,360 products and 203,422
transactions; previous indices and dashboards were retained.

Four queries improved, one regressed in ranking, and eight were unchanged.
Expected products appeared in the top 10 for 11/11 positive queries. This is a
small offline evaluation, not proof of general relevance or commercial conversion.
See [search quality](SEARCH-QUALITY.md) for scores, limitations, and rollback.

### 4. Business dashboard — 2026-12-12

The main view now shows sales, cancellations, units, monthly evolution, and
leading products/countries. Technical search evaluation remains separate.
The dashboard queries real transaction aggregations and follows the selected
period. Full-period totals and a June-only filter were verified. After a host
restart, 203,422 transaction documents remained and local access was restored.

Definitions and reproduction: [business dashboard](BUSINESS-DASHBOARD.md).
The FEE/COFFEE category heuristic is still incorrect; category breakdowns are
excluded. Neither API search nor the dashboard fixes that source classification.

## Resume safely

Read the relevant guide, then inspect state before making changes:

```bash
git status --short
git log -1 --oneline
git remote -v
kubectl --context kind-poc-opensearch -n catalog-search get pods,svc,pvc
```

Check active tunnels before starting duplicates. With the administrative
OpenSearch tunnel available:

```bash
curl -fsS http://127.0.0.1:19200/_alias/online-retail-products
curl -fsS http://127.0.0.1:19200/online-retail-products/_count
curl -fsS http://127.0.0.1:19200/online-retail-transactions-v1/_count
```

Do not recreate a healthy cluster or redownload validated samples. API image
rollback and alias rollback are distinct; preserve both recovery paths. Build
from committed changes using `scripts/deploy_api.sh` when API changes require it.
Documentation changes alone require no deployment.

## Next learning milestones

First explain the current path: image versus container versus Pod, Service DNS,
readiness versus liveness, persistent indices, and business metric definitions.
Then consider the bounded [RabbitMQ demo](RABBITMQ-EVENT-INDEXING.md): synthetic
product events, idempotent writes, version ordering, bounded retries, and recovery.
Resolve batch/event coexistence before allowing events to change the live alias.

MySQL, Redis, Airflow, Go, vector search, a custom frontend, and real AWS deployment
are outside the immediate scope. Add them only for a demonstrated requirement.
For each milestone: predict a failure, reproduce it, gather evidence, restore the
system, and explain what the evidence does and does not prove.
