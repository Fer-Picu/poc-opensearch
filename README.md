# Catalog search and retail analytics — OpenSearch lab

A Python/FastAPI search API deployed on local Kubernetes, backed by a validated
historical product projection and OpenSearch business dashboards. The project
focuses on correctness, explainable search behavior, and recoverable deployment.
It is a local portfolio lab, not a publicly hosted or production service.

Portfolio: https://fer-picu.github.io/#portfolio

## Engineering evidence

| Capability | Implemented evidence | Scope limit |
| --- | --- | --- |
| Data integrity | Pinned source, stable document IDs, per-item Bulk validation, field and total reconciliation | Historical January–June 2011 sample: 203,422 invoice lines |
| Search | 3,360-product projection, strict mapping, custom analyzer, weighted `multi_match`, versioned alias promotion | 13 offline evaluation cases; no production relevance claim |
| API and containers | FastAPI contracts, non-root image, Service DNS, probes, commit identification, tested configuration rollback | One local kind node; no HA or public endpoint |
| Business analytics | Defined sales/cancellation metrics, monthly trends, product/country rankings | No margin, cash collection, or conversion data |
| CI | Workflow for unit/HTTP and isolated OpenSearch integration | Remote execution unverified; deployment remains manual |
| Event architecture | RabbitMQ proposal with failure scenarios and acceptance criteria | Not implemented or deployed |

Recorded verification results are dated in the guides; they are not continuous
health checks. Existing dashboard UI labels remain Spanish; repository documentation
is in English.

## Documentation

- [Run the API, diagnose failures, and map responsibilities to AWS](docs/API-KUBERNETES.md).
- [Business metrics: definitions, limitations, and reproduction](docs/BUSINESS-DASHBOARD.md).
- [Search mapping, evaluation, and archived quality dashboards](docs/SEARCH-QUALITY.md).
- [Tests, CI scope, and a reversible regression exercise](docs/HITO-1-VALIDACION.md).
- [RabbitMQ: proposed event indexing and failure demonstrations](docs/RABBITMQ-EVENT-INDEXING.md).
- [Project handoff and dated delivery evidence](docs/CONTINUAR-API-KUBERNETES.md).

## Business dashboard

The main OpenSearch dashboard shows historical sales, cancellations, monthly trends,
and leading products/countries. Figures query the transaction index and follow the
selected time range. See [definitions and reproduction](docs/BUSINESS-DASHBOARD.md).
Search quality remains in separate archived views:
[runbook, mapping and evaluation](docs/SEARCH-QUALITY.md). Product snapshot v2 adds
an analyzer, catalog fields and multi_match queries. Logs/telemetry are deferred.

## Search API in Kubernetes

The API now runs as a non-root container in the local kind cluster. Start here:
[run, diagnose and understand the AWS path](docs/API-KUBERNETES.md).
Build and deploy with `./scripts/deploy_api.sh`, then access Swagger through
`kubectl --context kind-poc-opensearch -n catalog-search port-forward --address 127.0.0.1 service/search-api 18000:8000`.
The API uses `http://opensearch:9200` inside Kubernetes; no host OpenSearch tunnel
is needed for its queries. CI is separate from this manual deployment.

## Architecture at a glance

The active dataset is UCI Online Retail, distributed through Hugging Face.
The pipeline selects a full calendar month and stores one document per invoice line.

```mermaid
flowchart TB
    dataset["UCI Online Retail / Hugging Face<br/>January–June 2011 invoice lines"]

    subgraph machine["Your computer"]
        browser["Browser<br/>127.0.0.1:15601"]
        cli["kubectl — installed<br/>Context: kind-poc-opensearch"]
        loader["Import script — implemented<br/>Project safe fields / stable source-row IDs"]

        subgraph docker["Docker"]
            subgraph cluster["kind: poc-opensearch — running / one node"]
                api["Kubernetes API — running<br/>Manages workloads and storage"]
                subgraph ns["Namespace: catalog-search — created"]
                    queryapi["FastAPI search API — Deployment / port 8000"]
                    s3[("Moto S3 emulator — running<br/>Filtered sample / temporary storage")]
                    search["OpenSearch — running<br/>Search and aggregations / port 9200"]
                    dashboards["OpenSearch Dashboards — running<br/>Explore products and reports / port 5601"]
                    pvc[("OpenSearch PVC — bound<br/>5 GiB / local-path storage")]
                end
            end
        end
    end

    browser -->|"API port-forward 18000"| queryapi
    queryapi -->|"Internal Service / product alias"| search
    cli -->|"Manage through local API endpoint"| api
    dataset -.->|"Read pinned XLSX in memory / select month"| loader
    loader -.->|"1. Save filtered sample via S3 API"| s3
    s3 -.->|"2. Read filtered sample"| loader
    loader -.->|"3. Index documents via Bulk API / local port-forward 19200"| search
    browser -.->|"Local port-forward 15601 to 5601"| dashboards
    dashboards -.->|"Queries and aggregations via internal Service"| search
    search -.->|"Index data and saved dashboard objects"| pvc

    classDef running fill:#dcfce7,stroke:#15803d,color:#14532d
    classDef configured fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef proposed fill:#fef3c7,stroke:#b45309,color:#78350f
    class cli,api,search,dashboards,pvc,s3,loader,dataset running
```

**Legend:** green = implemented/running. Arrows show the local data flow.
The importer runs on the host through loopback port-forwards, not as a Kubernetes Job.

1. **S3 stores filtered invoice lines.** Source records are filtered in memory;
   the unfiltered original is never saved. Moto emulates S3 APIs but does not
   reproduce AWS durability or enforce production-grade isolation.
2. **The importer validates and indexes documents.** It checks the S3 round-trip
   checksum, uses stable source-row document IDs and inspects every Bulk API result.
3. **OpenSearch indexes; Dashboards queries.** Transactions are available in Dev Tools.
   The business dashboard is provisioned by `scripts/business_dashboard.py`;
   search evaluation has separate report installers.

Kubernetes runs and connects the containers; Docker hosts the kind node. This
lab runs locally and makes no AWS deployment. Its OpenSearch data survives pod
replacement, but deleting the kind cluster deletes its local storage. ELK remains
outside the current scope.

## Step 1: minimal local Kubernetes configuration

One OpenSearch node and OpenSearch Dashboards, using official images
pinned to OpenSearch 3.10.1 and Dashboards 3.10.0. Moto Server 5.2.7 provides
local S3 API emulation. The search API is deployed separately with `k8s/search-api.yaml`. No Elasticsearch, Logstash or Kibana. This is a local development configuration, not an AWS
managed-service replica or production deployment.

### Prerequisites

- A dedicated local Kubernetes cluster and `kubectl` (see local cluster setup below).
- A default StorageClass capable of provisioning a 5 GiB ReadWriteOnce PVC.
- `vm.max_map_count >= 262144` on the Kubernetes node host.
- Budget approximately 4 GiB available RAM for this small lab plus cluster overhead.
- The stack uses HTTP without authentication, only on internal services. Any pod
  with network access can reach it. Use only a trusted, isolated local cluster;
  do not expose it with an Ingress, NodePort, or public LoadBalancer.

### Local cluster setup

Installed user-local tools in `~/.local/bin`: kubectl v1.37.0 and kind v0.33.0.
Both downloaded binaries were verified against their official SHA-256 files.
The node image is pinned by digest in `k8s/kind.yaml`.

```sh
kind create cluster --config k8s/kind.yaml --wait 120s
kubectl --context kind-poc-opensearch get nodes
kubectl --context kind-poc-opensearch get pods -A
kubectl --context kind-poc-opensearch get storageclass
```

Run the create command only when the cluster does not exist (`kind get clusters`).
The API server binds to loopback. kind writes credentials to your kubeconfig and
selects `kind-poc-opensearch` as the current context. Use explicit `--context` when
working with other clusters. Do not commit kubeconfig or credentials.

The local-path StorageClass stores data inside the kind node container. It survives
pod replacement, but deleting the cluster destroys that local storage.

### Deploy and inspect

Run from this directory after checking that the current context is your local cluster:

```sh
kubectl config current-context
kubectl get storageclass
kubectl apply --dry-run=client -f k8s/local.yaml
kubectl apply -f k8s/local.yaml
kubectl -n catalog-search rollout status statefulset/opensearch --timeout=600s
kubectl -n catalog-search rollout status deployment/dashboards --timeout=600s
kubectl -n catalog-search get pods,pvc,svc
```

Open two terminals, keeping the forwards running. Alternate local ports avoid
collisions with the neighboring Elasticsearch project:

```sh
kubectl -n catalog-search port-forward svc/opensearch 19200:9200 --address=127.0.0.1
```

```sh
kubectl -n catalog-search port-forward svc/dashboards 15601:5601 --address=127.0.0.1
```

Visit http://127.0.0.1:15601 and verify the backend:

```sh
curl --fail 'http://127.0.0.1:19200/_cluster/health?pretty'
```

Expected: one node, status green or yellow, no red status. Index replicas cannot
be allocated on a single node; the lab indices use one primary
shard and zero replicas. Dashboard objects persist in OpenSearch's PVC.

Troubleshoot with `kubectl -n catalog-search describe pod opensearch-0`,
`kubectl -n catalog-search logs opensearch-0` and
`kubectl -n catalog-search get events --sort-by=.lastTimestamp`.
A pending PVC usually indicates a missing/default StorageClass problem.

Deleting the StatefulSet normally retains its PVC. Deleting the namespace deletes
its PVCs and may destroy the stored data, depending on storage reclaim policy.

### Validation status

Validated on 2026-12-08: kind cluster `poc-opensearch` created successfully,
Kubernetes v1.37.0 node Ready, all nine system pods Running and ready, API `/readyz`
returned `ok`, and default `standard` StorageClass is available. Node
vm.max_map_count is 262144. kubectl client dry-run accepted all five application
resources. OpenSearch 3.10.1 and Dashboards 3.10.0 are now deployed with both pods 1/1 Ready.
OpenSearch cluster health and Dashboards `/api/status` both report green.
`/app/dev_tools` returns HTTP 200 through the local port-forward. The PVC is Bound.
Moto S3 is deployed. See the Online Retail validation below for the active dataset.
The earlier Amazon index is retained as a separate experiment.

### Browser access and query console

With the port-forward above running, open http://127.0.0.1:15601/app/dev_tools
for the query console (no login in this local configuration). Run
`GET _cluster/health` or `GET _cat/indices?v` with Ctrl+Enter. The active index is `online-retail-transactions-v1`. Restart the port-forward if its terminal/process stops.

### Image pull troubleshooting

On 2026-12-08, the Dashboards `3.10.1` tag returned `not found` from Docker Hub
and Amazon ECR. Kubernetes reported `ErrImagePull` / `ImagePullBackOff`, leaving
`rollout status` waiting for a ready replica. The published Dashboards `3.10.0`
image was verified through its registry manifest and selected instead. The
OpenSearch engine remains at `3.10.1`; its existing volume is preserved.

To distinguish download failures from application failures:

```sh
kubectl -n catalog-search get pods
kubectl -n catalog-search get events --sort-by=.lastTimestamp
kubectl -n catalog-search logs deployment/dashboards --tail=50
```

A container that has never started has no application logs; inspect events first.

## Online Retail ingestion

Entry point: `scripts/ingest_retail.py`; index definition:
`opensearch/online-retail-transactions-v1.json`. The importer adds a provenance `_meta`
contract to the base mapping when creating the index. Let the importer create it.

Source: Chen, D. (2015), **Online Retail**, UCI, CC BY 4.0,
https://doi.org/10.24432/C5BW33. The Hugging Face mirror is
https://huggingface.co/datasets/michaelmallari/online-retail.
The script pins revision `b897d2684782baeffe51df8a1036fdce75c8ea45` and verifies the
full XLSX SHA-256 before parsing. It reads the 23.7 MB workbook in memory and
scans all source rows, selecting one complete month per run. The current lab
covers January–June 2011 (`2011-01-01 <= date < 2011-07-01`).
The source's first transaction that month is January 4; January 1–3 are not
silently removed by a row limit. Historical data is not current sales activity.

### Reproduce

Run from the repository root with the cluster and OpenSearch running:

```sh
# Create .venv only if it does not exist.
uv venv .venv
uv pip sync --python .venv/bin/python requirements.lock
kubectl --context kind-poc-opensearch apply -f k8s/s3.yaml
kubectl --context kind-poc-opensearch -n catalog-search rollout status deployment/s3 --timeout=300s
```

Keep the S3 forward in a separate terminal, alongside the OpenSearch/Dashboards
forwards above. Skip any forward already running on its local port.

```sh
kubectl --context kind-poc-opensearch -n catalog-search port-forward svc/s3 15000:5000 --address=127.0.0.1
```

```sh
# Run sequentially; stop if any preparation or load fails.
for month in 2011-01 2011-02 2011-03 2011-04 2011-05 2011-06; do
  .venv/bin/python -m scripts.ingest_retail prepare --month "$month" &&
  .venv/bin/python -m scripts.ingest_retail load --month "$month" || break
done
# Replaying the same sample replaces the same document IDs.
.venv/bin/python -m scripts.ingest_retail load --month 2011-01
.venv/bin/python -m pytest -q
```

Prepared files live under `data/online-retail/<month>/` (ignored by Git).
S3 uses bucket `catalog-lab`, key
`samples/online-retail/2011-01/transactions.jsonl`, plus a companion manifest.
Each JSONL entry has an `id` and `document`; only `document` becomes OpenSearch
`_source`. The manifest records source revision/checksum, transform version,
month, counts, rejection reasons, quality flags and exact signed totals.

### Minimum index and decisions

One strict index, `online-retail-transactions-v1`, with one primary shard and no replicas.
A separate product snapshot and alias support the search API; transaction analytics continue using this index.

| Field | Mapping | Meaning |
| --- | --- | --- |
| `invoice_id` | keyword | SHA-256 of a namespaced invoice number, for grouping lines |
| `invoice_date` | date, strict_date | Source calendar date; time-of-day intentionally omitted |
| `product_id` | keyword | Original stock code, including administrative codes |
| `product_category` | keyword | Conservative analytical family derived from code/description; not native source data |
| `description` | text | Product description; null when missing or contact-like |
| `country` | keyword | Source country, for coarse grouping |
| `quantity` | integer | Signed quantity as recorded |
| `unit_price_gbp` | scaled_float, factor 1000 | Original price in GBP |
| `line_amount_gbp` | scaled_float, factor 1000 | Quantity × unit price, calculated with Decimal |
| `line_type` | keyword | Derived sale / cancellation / adjustment classification |
| `quality_flags` | keyword array | Missing description, zero price, repeated line, etc. |

Amounts retain up to three decimal places, without silently rounding to pennies.
The original January sample has prices with at most two decimals. The source does not
specify a timezone: dates are retained for daily/monthly analysis, with no claim
that the omitted transaction time was UTC. Use UTC for date-histogram boundaries
and Dashboards display to avoid shifting date-only values to a previous day.

Classification rules (an explicit lab convention, not an audited accounting model):

- An invoice beginning with `C` is a `cancellation`, as documented by UCI.
- Otherwise, a nonpositive quantity/price, an `A` invoice prefix, or a stock code
  outside five digits plus up to two letters is an `adjustment`.
- Other rows are `sale` lines. Codes such as POST, DOT and BANK CHARGES remain
  visible as adjustments; this heuristic may also include legitimate special products.
- Missing/contact-like descriptions become null and receive flags; valid numeric
  lines are retained. Invalid required fields are rejected with reason counts.
- Repeated projected business lines are flagged, not automatically deleted: the
  source has no line identifier proving they are accidental duplicates. The
  comparison uses retained fields/date, not CustomerID or time-of-day.

Each `_id` hashes the fixed source checksum, worksheet name and source row number.
Two identical-looking rows remain two documents; rerunning the same source does
not append copies. Invoice hashes are pseudonymous grouping keys, not secure
anonymization. A cancellation invoice is a separate document group; it is not
linked automatically to the original purchase.

`CustomerID` is excluded from the processing projection and all saved/indexed data.
The original XLSX is never saved or uploaded. Only filtered rows reach disk/S3;
real AWS credentials are never read. Text pattern checks cannot certify that all
free text is free of personal information. Samples and logs stay out of Git.

### Failure handling and scope

The loader validates fields, monetary arithmetic, IDs, checksum and counts before
uploading, then validates the S3 round-trip. It checks every Bulk item and compares
every indexed ID/field through `_mget`, plus counts and aggregate signed totals.
An HTTP 200 response alone is not considered ingestion success.

The index's `_meta` pins dataset, transformation version and source checksum,
plus a `months` registry of sample checksums. New months extend this registry;
a changed sample for an existing month or an incompatible mapping is refused.
The original January-only metadata is migrated in place without deleting data.
`prepare --month` supports complete source months December 2010–November 2011.
Run loads sequentially: the registry is not a distributed concurrency lock.
Each month is reserved before Bulk writes; registry membership alone does not
prove completion. A successful `load-report.json` records verification of every
source document, month-filtered count and signed totals by line type.
Bulk failures may leave partial writes; replaying the same validated sample repairs
those IDs. The loader does not remove extra records or delete indices.

Moto stores S3 state in memory; pod restarts lose buckets. Rerun `load` using the
saved filtered sample to restore S3 and verify OpenSearch. OpenSearch uses its own
PVC. Its contents survive pod restarts, not deletion of the kind cluster.

### Verified result (2026-12-08)

| Month | Indexed invoice lines |
| --- | ---: |
| January 2011 | 35,147 |
| February 2011 | 27,707 |
| March 2011 | 36,748 |
| April 2011 | 29,916 |
| May 2011 | 37,030 |
| June 2011 | 36,874 |
| **Total** | **203,422** |

- All selected rows retained; no rejected rows in these six months.
- S3 checksums verified; every indexed document compared field-for-field, with
  monthly count, quantity and signed GBP amount reconciled by line type.
- Replaying January after loading all six months retained the same monthly counts.
- Index green, one primary and zero replicas; approximately 58 MB at verification
  (segment merges and replayed documents can change the physical size).
- 32 tests passed, including legacy metadata migration, multiple-month contracts,
  changed-sample rejection, month boundaries and privacy-field exclusion.
- The earlier Amazon index still contains 1,000 documents.

### Query the loaded invoice lines

Open http://127.0.0.1:15601/app/dev_tools and run each request with Ctrl+Enter:

```http
GET online-retail-transactions-v1/_count

GET online-retail-transactions-v1/_search
{
  "size": 5,
  "sort": [{"invoice_date": "asc"}],
  "query": {"term": {"line_type": "sale"}}
}

GET online-retail-transactions-v1/_search
{
  "size": 0,
  "aggs": {
    "by_type": {
      "terms": {"field": "line_type"},
      "aggs": {"signed_amount_gbp": {"sum": {"field": "line_amount_gbp"}}}
    },
    "by_month": {
      "date_histogram": {"field": "invoice_date", "calendar_interval": "month", "time_zone": "UTC"},
      "aggs": {"signed_amount_gbp": {"sum": {"field": "line_amount_gbp"}}}
    }
  }
}
```

Counts are **invoice lines**, not orders or customers. Distinct `invoice_id` counts
provide invoice groups; OpenSearch cardinality is approximate. Signed sums include
adjustments/cancellations and are not proof of settled revenue or profit. For a
sales-only view filter `line_type: sale` and review `quality_flags`; do not equate
cancellation line percentage with an order cancellation rate.

The saved index pattern `online-retail-transactions` and
the original weekly-sales view were created manually in the initial lab.
The current replacement is installed with `python -m scripts.business_dashboard`;
see [the business dashboard guide](docs/BUSINESS-DASHBOARD.md). To explore your own load, use
`invoice_date` as the time field and an absolute January–June 2011 range; the
default recent-time filter would show no data.

### Earlier Amazon experiment

`amazon-products-v1` and `scripts/ingest.py` are retained. That experiment holds
1,000 filtered product records, not transactions. Do not combine its USD prices
with Online Retail's GBP amounts. It can still be replayed independently with
`.venv/bin/python scripts/ingest.py load`; its local data is under `data/appliances/`.

Repository policy: commit code, manifests and documentation only. `.gitignore`
excludes common credential files and data folders; it is not a secret scanner.
Do not commit kubeconfig, real credentials, datasets or raw execution logs.

## AWS scope: local API emulation confirmed

The containers exercise the OpenSearch engine and dashboards. They do not emulate
Amazon OpenSearch Service's control plane, IAM/SigV4, networking, backups or HA.

## Product search API

The transaction index is useful for analytics, but it repeats a product once per
invoice line. The search demo builds a separate product projection: one document
per product code, with its description, observed countries and first/last dates
in the six loaded months. Countries mean that a sale was observed in the sample;
they do not mean stock, shipping or current availability.

Build and publish the projection after loading the monthly samples:

```sh
.venv/bin/python -m scripts.index_products
```

The writer creates a versioned index and switches the `online-retail-products`
alias only after bulk writes, refresh and document count verification succeed.
Previous snapshots are retained for rollback. It refuses to replace an alias it
does not own and does not delete the transaction index.

For optional host-only development (stop the API port-forward first if using the same port):

```sh
.venv/bin/uvicorn search_api.main:app --host 127.0.0.1 --port 18000
```

Open http://127.0.0.1:18000/docs. Examples:

```sh
curl 'http://127.0.0.1:18000/products?q=tea&country=United%20Kingdom&limit=5'
curl 'http://127.0.0.1:18000/products/47580'
```

`q` searches the v2 title, description variants, and inferred color fields,
with description fallback for v1 compatibility. Exact and normalized product-code
matches receive explicit boosts. `country` and `product_id` are exact filters. `offset` and `limit` are
bounded for the demo; the API does not expose unbounded deep pagination. The
service returns generic 503 errors when the backend is unavailable and exposes
`/health/live` and `/health/ready` for health checks, plus `/version` for the image commit. It is a local demo,
without authentication, TLS or public hosting.

This projection demonstrates mappings, query construction, filters, deterministic ordering,
versioned reindexing and a small REST boundary. It does not claim production
relevance tuning, RabbitMQ-driven updates, observability or high availability.
Local AWS API emulation is limited to S3 for filtered dataset samples.
Moto Server (Apache-2.0) implements the S3 lab in `k8s/s3.yaml`. It is a test
emulator, not a full AWS replica.
A future EKS deployment and Amazon OpenSearch Service are distinct architectures.
Confirm the target service's supported engine version before claiming compatibility.

## RabbitMQ extension: proposed, not implemented

RabbitMQ could decouple catalog changes from indexing: a producer publishes an
update, a worker applies it to OpenSearch, and the API continues serving searches.
The portfolio value would come from proving duplicate handling, out-of-order
updates, crash recovery, bounded retries, and safe coexistence with batch rebuilds.

The [design and demonstration plan](docs/RABBITMQ-EVENT-INDEXING.md) includes an
event example, architecture diagram, failure scenarios, acceptance evidence, and
an AWS mapping. Start with synthetic updates in an isolated index. No broker or
worker is deployed, and the current dataset is not a live change stream.

## Sources

- https://archive.ics.uci.edu/dataset/352/online+retail
- https://huggingface.co/datasets/michaelmallari/online-retail

- https://docs.getmoto.org/en/latest/docs/server_mode.html
- https://github.com/getmoto/moto
- https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023/discussions/1

- https://kind.sigs.k8s.io/docs/user/quick-start/
- https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0
- https://kubernetes.io/docs/tasks/tools/install-kubectl-linux/

- https://docs.opensearch.org/latest/install-and-configure/install-opensearch/docker/
- https://github.com/opensearch-project/opensearch-build/blob/main/docker/release/README.md
- https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023

Next learning step: follow a search through the API Service and internal OpenSearch Service, then practice rollback using `docs/API-KUBERNETES.md`. AWS deployment and event-driven indexing remain future stages.
