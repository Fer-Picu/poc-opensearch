# Search quality: mapping v2, evaluation, and archived dashboards

## Recorded state and current entry point

Validation on 2026-12-11 recorded 3,360 products in
`online-retail-products-v2-94985c896cd64007912ccb660810166e`, behind the
`online-retail-products` alias. The v1 snapshot
`online-retail-products-v1-8c60e155e7bf471a8d25a2e5ad87c6df` was retained.
Transactions and their categories were not modified.

The main dashboard now presents [business metrics](BUSINESS-DASHBOARD.md).
Search-quality views remain separately accessible:

- [Readable evaluation summary](http://127.0.0.1:15601/app/dashboards#/view/search-quality-archive).
- [Technical metrics](http://127.0.0.1:15601/app/dashboards#/view/search-quality-technical).
- The original sales view remains at `online-retail-sales-archive`.

Saved-object exports with references are kept under the ignored
`local/dashboard-backups/` directory. Existing dashboard labels are Spanish;
this documentation translation does not change application UI or saved objects.

## Mapping and search contract

`opensearch/online-retail-products-v2.json` keeps strict mapping and adds:

| Field | Source and purpose |
| --- | --- |
| `title` | Latest valid description by date and row ID; primary search field |
| `title.literal` | Same text with the standard analyzer, preserving literal terms |
| `title.raw` | Keyword for exact aggregation |
| `description_variants` | Valid descriptions observed across source months; may be historical names |
| `description_variant_count` | Number of distinct variants |
| `colors` | Recognized title tokens, not verified commercial attributes |
| `colors_source` | Extraction rule `title_tokens_v1` |
| `catalog_source` | `historical_sales_projection` |
| `product_id.folded` | Normalized code for case-insensitive discovery |

Descriptions, observed countries, dates, and sale-line counts are retained.
The projection does not invent brands, stock, current prices, or commercial
categories. `catalog_text` uses the standard tokenizer, lowercase, asciifolding,
and `minimal_english` stemming: `CAFÉ Cups bowls bags` becomes `cafe cup bowl bag`.
An earlier `light_english` candidate did not resolve bowls/bags in this engine;
evaluation blocked promotion. That failed snapshot remains without the alias.

`multi_match` uses `best_fields` with AND and weights `title^4`, `title.literal^2`,
`description_variants^2`, and `colors.text`. Terms must match within a field;
this is not an AND distributed across fields. Exact product codes receive boost
20; normalized codes receive 10. A secondary description query preserves v1
rollback compatibility. Country and code filters remain exact. Fuzziness and
synonyms are not added without evaluation.

References: [multi_match](https://docs.opensearch.org/3.10/query-dsl/full-text/multi-match/)
and [stemmer](https://docs.opensearch.org/3.10/analyzers/token-filters/stemmer/).

## Evaluation scope and results

`evaluation/queries.json` contains 13 cases: 11 with expected products checked
against their descriptions, and two negative controls. These developer-proposed
judgments still require domain review. They are neither real traffic nor an
exhaustively labeled relevance set; global precision/recall is not reported.

| Metric | Baseline v1 | Candidate v2 |
| --- | ---: | ---: |
| Passing cases, including negatives | 9/13 | 13/13 |
| MRR@10, 11 target-bearing cases only | 0.636 | 0.955 |
| Target-bearing queries with zero results | 4/11 | 0/11 |

MRR averages the reciprocal rank of the first expected result, or zero when it
is absent from the top 10. Negative controls are excluded from MRR and the
zero-result fraction; they pass when total results are zero. Positive cases pass
when at least one expected ID appears in the top 10, not necessarily first.

**Visible tradeoff:** `85123a` also exists as an exact ID distinct from `85123A`.
The new query prioritizes the typed code, moving expected `85123A` from rank 1
to 2. The original judgment remains unchanged and RR=0.5 is reported. IDs were
not merged or relabeled to improve the score.

Reported run: `20261211T200355Z-22f63783`. Results are stored in
`search-quality-evaluations-v1`; local reports are ignored by Git. Technical
panels select a run ID to avoid mixing executions. Timing samples are not
production latency percentiles or capacity evidence.

## Reproduce

```bash
# Real local integration; each test cleans up only its own index.
OPENSEARCH_TEST_URL=http://127.0.0.1:19200 .venv/bin/python -m pytest -q

# Build from validated samples and evaluate before alias promotion.
.venv/bin/python -m scripts.index_products --data-dir /path/to/data/online-retail --evaluate

# After committing API changes, build and deploy the image when needed.
./scripts/deploy_api.sh
```

The evaluation compares the frozen v1 query on the previous snapshot with the
current query on the candidate. If the previous snapshot is already v2, this is
not a v1-versus-v2 mapping comparison. To repeat the recorded comparison, use
explicit indices:

```bash
.venv/bin/python -m scripts.evaluate_search \
  --baseline online-retail-products-v1-8c60e155e7bf471a8d25a2e5ad87c6df \
  --candidate online-retail-products-v2-94985c896cd64007912ccb660810166e \
  --store > local/search-evaluation-repeat.json
```

The legacy quality installer **overwrites the main dashboard**. Run it only when
intentionally changing the main view, or restore the business view afterward:

```bash
.venv/bin/python -m scripts.search_quality_dashboard local/search-evaluation-RUN_ID.json
.venv/bin/python -m scripts.business_dashboard
```

The business installer preserves an existing `search-quality-archive`; rerunning
it does not refresh that archive to a newer evaluation. Review saved objects when
publishing a new archived report rather than assuming it was updated.

For index rollback, inspect `GET /_alias/online-retail-products` and the target
count first. Use one `_aliases` operation removing only the current v2 target
and adding the retained v1 index. Do not delete indices. The API accepts v1
documents with empty new fields. Restore dashboards by importing the appropriate
saved-object export and its references.

## Read the archived views

The readable summary reports four improved queries, one ranking regression,
and eight unchanged cases. Expected products appear in the top 10 for 11/11
positive queries, compared with 7/11 before. A 13/13 pass count does not mean
all results are first-ranked or relevant.

Before/after tables resolve product names from the evaluated snapshots. Query
links repeat a search against the current API; the tables remain a saved report.
Narrative cards do not respond to global filters. Technical panels show MRR and
timing details; their query bar filters stored evaluation records rather than
running catalog searches. The evaluation index pattern has no time field, so
the time picker does not select new runs. Use [Swagger](http://127.0.0.1:18000/docs)
for new searches.

`scripts/search_quality_story.py` interprets comparisons. Installing the report
requires OpenSearch port 19200, Dashboards port 15601, and the evaluated snapshots.
It does not change the analyzer, API, ranking, or product data.

## Recorded delivery evidence

The 2026-12-11 delivery recorded 84 passing tests including real integration,
browser inspection, and all 13 cases repeated through the Kubernetes Service
with the same IDs and order as direct candidate evaluation. Readiness and Swagger
returned 200. Deployed image commit: `3d56981c2dba950c0a8911e770d05069d588a202`.
Counts remained 3,360 products and 203,422 transactions. These are historical
verification results, not a new test run. Centralized logs and telemetry remain
separate future work.
