# Product catalog — OpenSearch PoC

## Architecture at a glance

The diagram shows the target local architecture. Status labels distinguish the
running infrastructure from configured services and proposed components.

```mermaid
flowchart TB
    dataset["Amazon Reviews 2023 / McAuley Lab<br/>Product metadata sample — not downloaded"]

    subgraph machine["Your computer"]
        browser["Browser<br/>127.0.0.1:15601"]
        cli["kubectl — installed<br/>Context: kind-poc-opensearch"]
        loader["Import script — proposed<br/>Validate fields and deduplicate by parent_asin"]

        subgraph docker["Docker"]
            subgraph cluster["kind: poc-opensearch — running / one node"]
                api["Kubernetes API — running<br/>Manages workloads and storage"]
                subgraph ns["Namespace: catalog-search — created"]
                    s3[("S3 API emulator — pending selection<br/>Raw dataset files")]
                    search["OpenSearch — running<br/>Search and aggregations / port 9200"]
                    dashboards["OpenSearch Dashboards — running<br/>Explore products and reports / port 5601"]
                    pvc[("OpenSearch PVC — bound<br/>5 GiB / local-path storage")]
                end
            end
        end
    end

    cli -->|"Manage through local API endpoint"| api
    dataset -.->|"Download a small sample"| loader
    loader -.->|"1. Save original files via S3 API"| s3
    s3 -.->|"2. Read original files"| loader
    loader -.->|"3. Index documents via Bulk API / local port-forward 19200"| search
    browser -.->|"Local port-forward 15601 to 5601"| dashboards
    dashboards -.->|"Queries and aggregations via internal Service"| search
    search -.->|"Index data and saved dashboard objects"| pvc

    classDef running fill:#dcfce7,stroke:#15803d,color:#14532d
    classDef configured fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef proposed fill:#fef3c7,stroke:#b45309,color:#78350f
    class cli,api,search,dashboards,pvc running
    class dataset,loader,s3 proposed
```

**Legend:** green = installed/running; blue = configuration prepared; amber =
pending/proposed. Dashed arrows describe data and access paths; dataset ingestion is still pending.
The S3 emulator placement inside the cluster and the local import script are
proposals; neither has been implemented.

1. **S3 stores the original files.** It provides an AWS-compatible API for the
   ingestion experiment; OpenSearch does not automatically ingest an S3 bucket.
2. **The importer prepares searchable documents.** It reads the stored sample,
   validates and normalizes fields, then sends documents to OpenSearch.
3. **OpenSearch indexes; Dashboards visualizes.** Dashboards queries OpenSearch
   for price distributions, ratings and missing-field reports. It does not read
   the original dataset directly from S3.

Kubernetes runs and connects the containers; Docker hosts the kind node. This
lab runs locally and makes no AWS deployment. Its OpenSearch data survives pod
replacement, but deleting the kind cluster deletes its local storage. ELK remains
outside this architecture until a second stage.

## Step 1: minimal local Kubernetes configuration

One OpenSearch node and OpenSearch Dashboards, using official images
pinned to OpenSearch 3.10.1 and Dashboards 3.10.0. No Elasticsearch, Logstash, Kibana, application backend, or AWS
emulator in this stage. This is a local development configuration, not an AWS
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
be allocated on a single node; the future sample index should use one primary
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
S3 and product ingestion remain pending.

### Browser access and query console

With the port-forward above running, open http://127.0.0.1:15601/app/dev_tools
for the query console (no login in this local configuration). Run
`GET _cluster/health` or `GET _cat/indices?v` with Ctrl+Enter. Product data has
not been loaded yet. Restart the port-forward if its terminal/process stops.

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

## Step 2 proposal: inspect a small Amazon product sample

Use **Amazon Reviews 2023, McAuley Lab**, starting with metadata from one category
(e.g. Appliances), capped at 1,000 products for a pipeline smoke test. These are
historical Amazon product data published by researchers, not a live Amazon feed.
Do not download the full corpus yet. Verify access, dataset terms, actual field
coverage and missing values before ingesting or redistributing it.

Candidate fields: parent_asin (document ID), title, main_category, categories,
store, price, average_rating, rating_number. Inspect actual values before deciding
mappings. Prices reflect the crawl date; missing prices must not become zero.
Deduplicate by parent_asin. A first-N sample is biased and cannot represent Amazon.

Initial dashboard questions:

| Question | Report | Caveat |
| --- | --- | --- |
| What does our sample contain? | Unique products by category/store | Store is not automatically a brand |
| How complete is the catalog? | Percent missing price, title, category | Report denominators |
| What price ranges appear? | Price histogram and median | USD at crawl time; not today's prices |
| How are products rated? | Rating distribution and rating counts | Ratings are not sales |
| Which products merit review? | High rating with a minimum rating count | Agree on threshold after inspection |

Sales, revenue, margin, conversion and stock cannot be inferred from these fields.
Time trends require review timestamps or repeated catalog snapshots; leave those
for a subsequent step. No importer, mapping, data download or dashboard objects
have been implemented yet.

## Next implementation steps: make product data queryable

This is the agreed direction, not an implemented ingestion pipeline:

1. Select and deploy a local S3 API emulator. Create a private lab bucket and
   verify upload/download with a synthetic file. Use only disposable local
   credentials, never real AWS credentials; keep credentials outside Git.
2. Inspect a small product-metadata sample from one category and verify source
   terms. Start with up to 1,000 products, not customer reviews. Inspect for
   personal information before storing or indexing the sample. Keep only the
   approved product fields; exclude reviewer identities, review text and contact
   details. Public availability alone does not establish that data is nonsensitive.
3. Store the approved sample in S3, retaining source URL, retrieval date, record
   count and checksum for reproducibility. Exclude dataset contents from Git.
4. Create `amazon-products-v1` with explicit field mappings: product identifier
   and categories as keywords, title as searchable text, price/rating as numeric
   values and rating count as an integer. Use one primary shard and zero replicas
   for this single-node lab. Keep missing prices null rather than converting to zero.
5. Implement a small importer: S3 read, field allowlist, validation, deduplication
   by `parent_asin`, and batched Bulk API writes using that ID. Check each item's
   response, report accepted/rejected counts without logging raw records, and
   verify that reruns update products instead of duplicating them.
6. Validate document counts and sample queries in Dev Tools. Create an index
   pattern for `amazon-products-v1` without a time field: this catalog snapshot
   is not a time series. Use Discover to inspect products, then build the first
   three panels: product count, price distribution and missing-price percentage.

Completion means the approved sample is retrievable from S3, indexed counts match
accepted unique records, queries return products, and the three dashboard panels
show those records. The importer must not claim success when bulk items fail.

Repository policy: commit code, manifests and documentation only. `.gitignore`
excludes common credential files, local data folders and dataset formats; it is
not a secret scanner. Review staged content before every commit. Do not commit
kubeconfig, real credentials, downloaded datasets or raw execution logs.

## AWS scope: local API emulation confirmed

The containers exercise the OpenSearch engine and dashboards. They do not emulate
Amazon OpenSearch Service's control plane, IAM/SigV4, networking, backups or HA.
The user confirmed that local AWS API emulation is required. The first
service is S3 for the raw dataset, confirmed by the user.
Next, evaluate an emulator and its current capabilities/licensing before adding
its image. This requirement is not implemented by the current manifests.
A future EKS deployment and Amazon OpenSearch Service are distinct architectures.
Confirm the target service's supported engine version before claiming compatibility.

## Sources

- https://kind.sigs.k8s.io/docs/user/quick-start/
- https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0
- https://kubernetes.io/docs/tasks/tools/install-kubectl-linux/

- https://docs.opensearch.org/latest/install-and-configure/install-opensearch/docker/
- https://github.com/opensearch-project/opensearch-build/blob/main/docker/release/README.md
- https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023

Next discussion: select the S3 emulator;
then inspect the sample and implement the ingestion steps above. ELK stays
out of scope until the second stage.
