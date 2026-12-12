# Business dashboard

Open: http://127.0.0.1:15601/app/dashboards#/view/online-retail-weekly-sales-category

The dashboard answers how much was sold, how sales changed over time, and which
products and countries contributed most. Source: `online-retail-transactions-v1`,
January–June 2011. It does not represent current activity, collected cash, or profit.
Existing UI labels remain Spanish; this change translates repository documentation.

## Definitions and validation

Direct OpenSearch verification on 2026-12-12, full six-month period:

| Metric | Calculation | Result |
| --- | --- | ---: |
| Sales amount | Sum `line_amount_gbp`, `line_type=sale` | GBP 3,868,017.820 |
| Cancellations | Same sum, `line_type=cancellation`, retaining sign | GBP -353,726.610 |
| Adjustments | Same sum, `line_type=adjustment`, shown separately | GBP 134,702.531 |
| Units on sale lines | Sum `quantity`, `line_type=sale` | 2,140,449 |

Headline amounts round to two decimals; the source supports three. Cancellation
amount is neither an order cancellation rate nor proof of a refund. Costs,
payments, and browsing events are unavailable, so margin, cash collection, and
conversion are not reported. Categories are excluded because of the known
FEE/COFFEE classification error.

Charts query the index and respond to the dashboard period and filters. The saved
initial period covers the six months in UTC; a browser may display boundaries in
local time. Compare full months: partial ranges truncate amounts. The monthly
sales tooltip compares each month with the previous visible month.
Rankings include sales only. Products retain their code and a recent description
within the selected period. Countries do not indicate current stock or shipping
availability.

The June filter was visually verified: sales GBP 738,751.87, cancellations
GBP -70,616.78, and 389,826 units. These checks are recorded evidence, not a claim
that the service is permanently running.

## Reproduce

With Dashboards available on port 15601 and transactions already loaded:

```bash
.venv/bin/python -m scripts.business_dashboard
```

The installer exports the previous dashboard to `local/dashboard-backups/`
(ignored by Git), preserves the previous quality view as `search-quality-archive`,
and reuses the main URL. It changes no transaction data, products, or API code.
Technical evaluation remains at `search-quality-technical`; logs and
OpenTelemetry are deferred.

After restarting the computer, wait for Pods and restore local access:

```bash
kubectl --context kind-poc-opensearch -n catalog-search rollout status deployment/dashboards
kubectl --context kind-poc-opensearch -n catalog-search port-forward svc/dashboards 15601:5601 --address=127.0.0.1
```

Open the main URL without old time parameters: `now-15m` cannot find 2011
transactions. The saved dashboard restores the historical range.
