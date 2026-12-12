# Milestone 1: search contract and CI validation

This records the first testing milestone. Container packaging and Kubernetes
probes were subsequently completed; see [the deployment guide](API-KUBERNETES.md).
The filename is retained to preserve existing links.

## Reproduce

From the repository root with Python 3.13:

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pytest -q -m 'not integration'
```

For local integration, inspect the cluster and open an administrative tunnel in
another terminal if port 19200 is not already forwarded:

```bash
kubectl --context kind-poc-opensearch -n catalog-search get pods,svc
kubectl --context kind-poc-opensearch -n catalog-search port-forward --address 127.0.0.1 service/opensearch 19200:9200
```

```bash
OPENSEARCH_TEST_URL=http://127.0.0.1:19200 .venv/bin/python -m pytest -q
```

Without `OPENSEARCH_TEST_URL`, integration is explicitly skipped. When set, a
connection failure fails the test rather than silently skipping it. No dataset
download is required. Synthetic products use a unique `test-search-<uuid>` index
and their own alias. Cleanup removes only that index. A forcibly interrupted run
may leave its test index behind: inspect and remove only its exact name.

## What each layer proves

- `test_search_api.py`: query DSL construction, not HTTP behavior or real analysis.
- `test_search_http.py`: inputs, filters, pagination, responses, timeouts,
  connection failures, partial results, and probes with a controlled backend.
  A missing product returns 404; an unavailable index returns 503.
- `test_index_products.py`: deterministic projection, exclusions, sample validation,
  and prevention of alias promotion after Bulk, count, or refresh failures.
- `test_search_integration.py`: real mapping, analysis, aliases, text and exact-code
  search, filters, and HTTP pagination against OpenSearch.

Liveness is independent of OpenSearch. Readiness checks the product alias.
Both are now connected to Kubernetes probes; that validation happened after this
initial milestone.

## Reversible regression exercise

Predict the outcome: if the publisher ignores a Bulk error, what prevents
publishing an incomplete snapshot when the simulated count still matches?

The following changes only the function in process memory. It should exit with
code 1 and a failing test (`DID NOT RAISE`):

```bash
.venv/bin/python - <<'PY'
import pytest
from scripts import index_products
index_products.check_bulk = lambda result, expected: None
raise SystemExit(pytest.main(['-q', 'tests/test_index_products.py', '-k', 'bulk']))
PY
```

Recover by running the normal suite in a new process. No files or Kubernetes
resources need restoring:

```bash
.venv/bin/python -m pytest -q -m 'not integration'
```

Explain why Bulk HTTP 200 does not guarantee every item succeeded, what a count
check proves, and what the real-backend test covers that a mock cannot.

## Recorded evidence and remaining limits

On 2026-12-11, milestone 1 recorded 67 passing tests and a TestClient/httpx
deprecation warning. Later deployment and search-quality work recorded 80 and
84 passing tests respectively; these are dated results, not a fresh run.

`.github/workflows/ci.yml` defines unit/HTTP checks and isolated OpenSearch
integration. A remote GitHub Actions run has not been verified. The current
workflow does not build the API image or deploy to the local cluster. Image
building and deployment use the manual script documented in the deployment guide.
