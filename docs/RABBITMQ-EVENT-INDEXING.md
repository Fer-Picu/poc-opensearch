# Proposed extension: RabbitMQ-driven catalog indexing

**Status: design only.** No RabbitMQ broker, producer, worker, or event-based update
path is implemented in this repository. The current API is read-only and the
product projection is rebuilt in batches. This document defines a small future
exercise and the evidence required before presenting it as an implemented skill.

## Business problem and architectural role

A changing catalog should become searchable without rebuilding every product
for each change. An indexing outage should not force the catalog producer to
wait for OpenSearch. The proposed queue buffers accepted updates while a worker
builds the search projection; search continues to serve the last indexed state.
The tradeoff is eventual consistency: accepting an event does not mean a search
can already see it. A queue absorbs bounded bursts, not unlimited load.

The historical retail dataset provides no live update stream. Start with explicitly
synthetic product changes in an isolated demo index. Keep sales analytics and the
current product alias untouched until the update and rebuild contracts are proven.

```mermaid
flowchart LR
    P[Synthetic catalog producer] -->|Publish + confirm| E[RabbitMQ catalog.events exchange]
    E -->|catalog.product.upserted.v1| Q[Catalog indexing queue]
    Q -->|Manual delivery acknowledgment| W[Indexing worker]
    W -->|Version-checked projection write| I[Isolated OpenSearch demo index]
    W -->|Bounded delayed retry| R[Retry path]
    R --> Q
    W -->|Permanent failure / retry limit| D[Quarantine queue]
    A[Existing read API] --> C[Existing product alias: unchanged]
```

RabbitMQ is in the update path, not between FastAPI and OpenSearch during a user
search. Producer, worker, and API are independently deployable processes. The
worker can scale separately, subject to OpenSearch capacity and ordering controls.

## Proposed event contract

Use full product state for the first upsert-only demo, rather than a patch whose
meaning depends on receiving every earlier event. This illustrative payload is
not an existing API or schema:

```json
{
  "event_id": "5e1c468d-6319-48e0-a346-bd7ef417c11b",
  "event_type": "catalog.product.upserted.v1",
  "schema_version": 1,
  "product_id": "DEMO-001",
  "product_version": 2,
  "occurred_at": "2026-12-12T10:00:00Z",
  "correlation_id": "catalog-demo-001",
  "data": {
    "title": "Blue ceramic mug",
    "description": "Synthetic catalog item for the indexing exercise"
  }
}
```

The producer owns a monotonically increasing version per product. `event_id`
remains stable on retries. `schema_version` governs payload compatibility;
`product_version` governs ordering. Timestamps support tracing and freshness
measurement, not conflict resolution. Unsupported schemas and conflicting payloads
with the same product/version go to quarantine with a reason.

## Proposed processing contract

| Concern | Design choice | Evidence to collect |
| --- | --- | --- |
| Publishing | Durable topology, persistent messages, publisher confirms, and handling of unroutable returns | Accepted event survives a broker process restart with storage retained |
| Indexing | Manual acknowledgment only after a successful per-item write or a verified duplicate/stale no-op | Crash before acknowledgment causes safe redelivery |
| Duplicates | Stable product document ID and an atomic monotonic-version guard | Repeated event changes neither document count nor final state |
| Ordering | Reject older versions atomically at the destination; do not rely on queue order | Deliver version 3 before 2; version 3 remains |
| Temporary errors | Bounded retries with delay, persisted attempt metadata, and a confirmed handoff before acknowledging the original | Recover from a brief OpenSearch outage without a hot requeue loop |
| Permanent errors | Quarantine invalid payloads or exhausted retries, retaining event ID and failure reason | Poison message does not block valid messages |
| Backpressure | Bounded prefetch, worker concurrency, queue capacity, and explicit publisher rejection handling | A slow destination does not create unlimited in-flight work |

Publisher confirms establish broker acceptance, not consumer completion. Consumer
acknowledgments are a separate step. Re-publishing after an uncertain result can
produce duplicates, so consumers must tolerate repeated delivery. See
[RabbitMQ acknowledgments and confirms](https://www.rabbitmq.com/docs/confirms)
and the [reliability guide](https://www.rabbitmq.com/docs/reliability).

For this proposed demo, implement the version check in the same atomic destination
operation as the product update. A read-then-write check or in-memory set is
insufficient when workers race or restart. Select and test the OpenSearch write
mechanism before implementation. This is an at-least-once processing design with
idempotent effects, not an exactly-once transaction across RabbitMQ and OpenSearch.
A successful write acknowledgment is also distinct from search refresh visibility;
verify the new version through search with a bounded wait.

Retry/quarantine transfers are part of the reliability boundary. Do not acknowledge
the original before a replacement has been safely accepted and routed. A crash
between transfer and acknowledgment can still duplicate work. If using TTL/DLX
retry queues, verify the selected broker version and queue policies: default
dead-lettering is not automatically a lossless handoff. Quorum queues support
at-least-once dead-lettering under specific settings, with duplicates still possible.
See [quorum queue dead-lettering](https://www.rabbitmq.com/docs/quorum-queues).
A single local broker does not demonstrate high availability.

## Keep batch rebuilds and events consistent

The current snapshot builder reads historical files. Rebuilding those files after
an event update would overwrite newer state if promoted without coordination.
RabbitMQ work queues are not the durable event history needed for arbitrary replay.

For the first exercise, isolate the event index and prohibit batch promotion into
it. A later shared-catalog design needs an authoritative catalog state or durable
change log plus a snapshot checkpoint. Build a new index from a consistent
snapshot, replay changes after that checkpoint, catch up under a coordinated
cutover, validate, and only then switch the read alias. Preserve the old index
for rollback and define how it catches up before switching back.

If a future database-backed catalog must update state and publish an event, design
a transactional outbox to avoid a database/broker dual-write gap. The current lab
has no such database; adding one is not necessary for the initial synthetic demo.
Deletion events, tombstones, retention, and schema migration are later extensions;
the first contract supports upserts only.

## Demonstration plan and acceptance evidence

| Exercise | Expected observable result | Skill demonstrated |
| --- | --- | --- |
| Publish one product change | Version appears in the demo search index within a measured interval | Asynchronous indexing and eventual consistency |
| Publish the same event repeatedly | One product document and unchanged final version | Idempotent processing |
| Deliver version 3, then version 2 | Version 3 remains searchable | Ordering independent of delivery sequence |
| Kill the worker after writing but before acknowledgment | Redelivery completes without corrupting state | Crash-window reasoning |
| Make OpenSearch temporarily unavailable to the demo worker | Retries are bounded and delayed; processing recovers | Dependency isolation and recovery |
| Send an invalid schema | Event is quarantined with a reason; later valid work completes | Poison-message handling |
| Remove a routing binding | Producer detects an unroutable event rather than reporting success | Publishing correctness |
| Restart the broker with its storage retained | Confirmed queued work remains available | Persistence within the tested failure boundary |

Keep evidence reproducible: commit, broker version and topology, input events,
expected document IDs/versions, failure trigger, recovery action, and final counts.
Test duplicate and out-of-order delivery with more than one worker before claiming
concurrent processing correctness. Use an isolated environment for fault injection.

Useful measurements for this future stage are accepted-to-searchable delay,
oldest pending event age, completed updates, retry count, and quarantined events.
They describe catalog freshness and pipeline health, not sales or conversion.
OpenTelemetry may later connect publisher/worker traces through correlation
metadata; it is not required for the first correctness demo. The current business
dashboard remains focused on transaction metrics.

## Containers, Kubernetes, and a possible AWS path

The proposed worker would have its own image and Deployment, resource limits,
graceful shutdown, and bounded in-flight work. RabbitMQ would need persistent
storage, credentials supplied outside Git, restricted networking, and explicit
queue policies. Start locally with one broker for learning and state the failure
limits; multiple replicas require an intentional broker topology and quorum design.

On AWS, images could live in ECR, while API and worker run on EKS or ECS. Evaluate
[Amazon MQ for RabbitMQ](https://docs.aws.amazon.com/amazon-mq/latest/developer-guide/working-with-rabbitmq.html)
as a managed broker option instead of automatically operating a broker cluster
inside Kubernetes. Verify supported versions, policies, networking, costs, and
service constraints before choosing it. No AWS resources are provisioned by this
proposal, and changing a URL alone does not establish a production migration.

## Honest portfolio wording

**Supported today:** “Built a local FastAPI/OpenSearch lab on Kubernetes with
validated batch indexing, offline relevance evaluation, and historical business
analytics. Designed a RabbitMQ extension covering idempotency, ordering, retries,
and batch/event consistency.”

**Only after the exercises pass:** “Implemented and failure-tested asynchronous
catalog indexing with RabbitMQ, version-aware idempotent workers, bounded retries,
and quarantine handling.” Attach the execution evidence and its scale limits.
Do not claim production traffic, exactly-once delivery, high availability, or
measured throughput from an architecture diagram alone.
