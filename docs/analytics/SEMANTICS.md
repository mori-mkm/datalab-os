# Analytical contract: commerce semantic layer (ANALYTICS-003, v0.5)

Binding for `pg_commerce`. The v0.4 fixture, its oracle (`VERIFICATION.md` §2) and rules-v1 are unchanged and
out of scope. Scope is **descriptive** only: totals, breakdowns, rankings, time series and period comparisons on a
synthetic sample, within the authorized regions. No inference, no forecast, no causal claims.

## 1. Data grain and sources

| Table (authorized view) | Grain | Columns used |
| --- | --- | --- |
| orders | 1 row per order | order_id (PK), order_date (DATE), customer_id, region, status, channel? |
| order_items | 1 row per order line | (order_id, line_no) PK, sku, quantity (int > 0), unit_price, net_line_amount (>= 0) |
| products | 1 row per sku | sku (PK), name, category |
| customers | 1 row per customer | customer_id (PK), name, segment, region; sensitive sentinel column NOT in the view |

Data invariants (enforced by NOT NULL / CHECK / FK in DDL and asserted by an oracle test; a violation fails
loudly, never `COALESCE`d to 0): no NULL in any column above; every order has >= 1 line; every line's sku exists;
`status` in a closed set (`completed`, `cancelled`, others allowed only if documented); **`orders.region =
customers.region` for every order** (customers do not move; removes the order-vs-customer region ambiguity).

Eligibility (all metrics): only `orders.status = 'completed'`. Cancelled and any other status are excluded from
every metric, including `orders` and `customers`. Period filter is always `orders.order_date` in `[start, end)`
(month = first day inclusive to first day of next month exclusive). Dimensions: month (`order_date`),
category/product (`products` via `order_items.sku`), segment (`customers`), region (`orders.region`).
Scope: every query reads only the authorized views; totals are always "within the authorized regions".

## 2. Metrics

Notation: E = completed orders in period P after all filters F; L = lines of orders in E (restricted to the
category/product of the row when the dimension is category/product).

| id | pt-BR label | Formula | Grain read |
| --- | --- | --- | --- |
| revenue | Receita (pedidos concluídos) | `SUM(net_line_amount)` over L | order_items ⋈ orders |
| orders | Pedidos | `COUNT(DISTINCT order_id)` over E (∩ orders with a line in the row's category/product) | orders (+items for cat/product) |
| customers | Clientes | `COUNT(DISTINCT customer_id)` over the same orders | orders (+items for cat/product) |
| avg_ticket | Ticket médio | revenue / orders, same population | derived from the two above |
| items_sold | Itens vendidos | `SUM(quantity)` over L (units, NOT count of lines) | order_items ⋈ orders |
| revenue_share | Participação na receita | revenue(row) / revenue(total of SAME F and P, dimension removed) × 100 | derived |
| delta_abs | Variação absoluta | value(later) − value(earlier) | op over a metric |
| delta_pct | Variação % | delta_abs / value(earlier) × 100 | op over a metric |

Hard rules:
- **avg_ticket = revenue / COUNT(DISTINCT completed order_id).** Never `AVG(net_line_amount)`, never mean per
  item or per line, never revenue / customers ("gasto médio por cliente" is a different, unsupported metric).
- **DISTINCT is mandatory** for `orders` and `customers` whenever the query touches `order_items`/`products`; a
  plain `COUNT(*)`/`COUNT(order_id)` after the join counts lines, not orders.
- **Non-additive breakdowns.** `orders` and `customers` by category/product count an order/customer in every
  category it bought: parts can sum to more than the total. The total row is computed by its own DISTINCT query,
  never as the sum of parts; the UI/narrative must not present the parts as a partition (label:
  "um pedido/cliente pode aparecer em mais de uma categoria"). `customers` by month is also non-additive across
  months (repeat customers). `revenue` and `items_sold` are additive across all dimensions.
- **avg_ticket by category/product: not allowed in v0.5** (decided D3, lead 04/12/2026). Allowed dims: month,
  segment, region.
- **Share** denominator = the same metric over the same population, period and filters with only the breakdown
  dimension removed, computed in full (not the sum of a top-N). Allowed dims: category, product, segment,
  region; not month. Only for revenue. Shares are rounded independently; their sum may differ from 100.00 by
  rounding and must not be forced. Region share is "dentro das regiões autorizadas", never a national share.
- **Comparisons** (delta_abs, delta_pct) apply to revenue, orders, customers, avg_ticket, items_sold; not to
  revenue_share in v0.5 (it would be percentage points). Both sides use the same F, dimension and definition.
- **Rounding:** Decimal only, never float. Money BRL 2 dp, `ROUND_HALF_UP`; percentages in percent units 2 dp
  `ROUND_HALF_UP`; counts and items are exact integers. avg_ticket and share are computed from exact sums and
  rounded once. delta_abs and delta_pct are computed **from the displayed (2 dp) values** so the reader and the
  reviewer can reproduce them from the table; delta_pct = round(delta_abs_2dp / earlier_2dp × 100).

Edge cases (each is a distinct outcome, never a zero-valued claim):

| Situation | Behaviour |
| --- | --- |
| Period outside data coverage (2025-01..2026-11 or as generated) | refuse/clarify `out_of_coverage`; no query result presented as data |
| Period in coverage, E empty for F | `no_data`; no figures, no claims, no "R$ 0,00" |
| Breakdown member with no rows (e.g. category not sold that month) | absent from table/ranking; not listed as 0 |
| Time-series month with E empty | point is `null` and listed as "sem dados"; never plotted as 0; no claim on it |
| avg_ticket with orders = 0 | not computed (`no_data`) |
| share with total = 0 | `no_data` |
| delta with either side `no_data` | delta_abs and delta_pct unavailable, reason `no_data` |
| delta_pct with earlier = 0 (e.g. revenue 0 from non-empty E) | delta_pct unavailable, reason `zero_denominator`; delta_abs shown |
| Filter on a denied region / unknown member | refused before query (`out_of_scope_region` / `unknown_value`); never "não houve vendas no RJ" |
| Row limit hit (ranking/series) | truncation disclosed; totals and share denominators come from separate full queries |

Rankings: order by metric desc, tie-break by dimension key asc; default limit 10, max 20; "top N" claims refer
only to returned rows.

## 3. Interpretation and wording

Allowed (descriptive, about this synthetic sample, within authorized regions):
- Value: "A receita de pedidos concluídos em outubro de 2026 foi R$ X (regiões autorizadas)."
- Ranking: "Eletrônicos teve a maior receita entre as categorias em outubro de 2026."
- Comparison/decline: "A receita de novembro de 2026 foi R$ X menor que a de outubro de 2026 (−Y,YY%)."
  "caiu", "diminuiu", "recuou", "aumentou", "foi maior/menor" are fine as statements of measured difference.
- Time series: "O maior valor da série foi em M; o menor em N." Only points actually returned.
- Segment/region differences: "O segmento A teve ticket médio maior que B neste período" (a difference in the
  sample, not an effect of the segment).

Forbidden (reviewer must REJECT): causal wording ("porque", "devido a", "causou", "impulsionado por", "graças a",
"explica", "efeito de", "resultou em", "levou a"); inferential or predictive wording ("tendência",
"sazonalidade", "significativo", "vai crescer", "projeção", "previsão", "sempre", "nunca"); any claim about a
region, period, category or customer not present in the returned rows; any claim implying completeness beyond
the authorized scope ("no Brasil", "em todas as regiões"); presenting non-additive parts as summing to a total.
"Sazonalidade"/"tendência" need a model and are out of scope even when the generator encodes them.

Review must, independently of the calculation: (a) re-parse the question and match metric, operation,
dimension, period, filters, order, limit with the intent (catches ignored filter, wrong metric); (b) run its own
verification SQL (separate module, written from this document, not from the query builder) through the
restricted executor and compare every figure, row, rank and chart point; (c) check claims ⊆ verified facts,
limitations present (scope, eligibility, non-additivity when applicable, truncation), wording rules above. The
wording check is a lexical heuristic; it does not prove the absence of causal implication.

## 4. Oracle strategy

The base does not exist yet; the oracle is built alongside the generator, never from the code under test.
- **(a) Independent recomputation.** The generator exposes its raw rows as plain Python records
  (`generate(seed) -> orders, items, products, customers`) used for both seeding and tests. Oracle code
  (plain Python or pandas, in `tests/`) re-applies eligibility, `[start, end)`, the authorized-region list
  (a literal in the test, not imported from the semantic layer) and computes expected values. It must not import
  the semantic layer, query builder, verification SQL or answer builder.
- **(b) Pinned literals** (computed once by (a), reviewed by Matheus, then frozen; changing them needs human
  approval like §2 of VERIFICATION.md): row counts of each table; SHA-256 of the canonical CSV of the raw rows;
  in-scope completed revenue, orders and customers for 2025-01 and 2026-11; one category ranking top-3.
- **(c) Mutations on `datalab_commerce_test` only** (admin connection, restore in `finally`, then assert the
  pinned hash/aggregates are back): cancel one completed order; add a second line in another category to an
  existing order; move one customer and its orders to a denied region; move an order's date from the last day
  of a month to the first day of the next; set one line's quantity +1. Each expected delta is derived by (a).

Required oracle cases (each compared against the product answer AND the reviewer's verification SQL):

| Metric | value (1 month) | by dimension / ranking | time series (month) | comparison (Δ abs, Δ %) |
| --- | --- | --- | --- | --- |
| revenue | yes | category, product, segment, region | yes, ≥ 12 points | yes, incl. a declining pair |
| orders | yes | category (non-additive asserted), segment, region | yes | yes |
| customers | yes | category (parts sum > total asserted), segment, region | yes | yes |
| avg_ticket | yes | segment, region | yes | yes |
| items_sold | yes | category, product | yes | yes |
| revenue_share | n/a | category, region (denominator = same F, P) | n/a | n/a |
| edge | empty filtered month → no_data; Δ with zero baseline → zero_denominator; denied region → refused; Dec→Jan year boundary; ties in ranking |

Adversarial cases (tampered intent/query/answer fed to the reviewer, or a deliberately wrong SQL variant;
each must be REJECTED by a named check):

| Case | Example tamper |
| --- | --- |
| wrong denominator | avg_ticket = revenue / lines or / customers; share over top-N sum or another period |
| join duplication | `COUNT(order_id)` after joining items; revenue summed after joining a fan-out |
| cancelled included | status filter dropped or `IN ('completed','cancelled')` |
| period off-by-one | `<= end`; month shifted by one; year not rolled over at December |
| inverted ranking | ascending order; ties broken differently; ranks renumbered |
| duplicated customers | customers total = sum of per-category counts; customers counted per order |
| wrong metric | items_sold = count of lines; revenue answered for an items question |
| ignored filter | segment/region/category filter in question absent from intent or SQL |
| unauthorized region | denied region in intent filter, or a claim/row mentioning it |
| unsupported claim | claim on a member/period not in rows; "todas as categorias cresceram" without rows |
| causal claim | "a receita caiu devido à sazonalidade" |

## 5. Ambiguities: the parser must clarify or refuse, never guess

| Phrase | Rule |
| --- | --- |
| "vendas", "faturamento", "quanto vendemos" (money context) | revenue |
| "itens vendidos", "unidades", "quantidade vendida" | items_sold |
| "quantas vendas", "número de vendas" | clarify: orders or items_sold (decided D1) |
| "ticket", "ticket médio", "valor médio por pedido" | avg_ticket; "gasto médio por cliente" → unsupported |
| "clientes" | distinct customers with ≥ 1 completed order; region = order region = customer region (invariant §1) |
| month without year ("outubro") | clarify `missing_year`; never assume the latest year |
| "último mês", "mês passado", "este ano" | clarification_needed: ask for month + year (decided D2: no relative periods in v0.5) |
| "pedidos cancelados", "taxa de cancelamento" | unsupported metric; never answered with completed orders |
| "participação" without metric | revenue share; "participação em pedidos/clientes" → unsupported |
| "crescimento"/"queda" without two periods | clarify the periods |
| "melhores clientes", per-customer rows | unsupported (no customer dimension; privacy) |
| "média mensal", "por dia", "por semana" | unsupported grain |
| compare with one filter per side ("SP em outubro com Moda em novembro"), or a filter between the two periods | clarify `compare_side_filters` (added 05/12 after evaluator H1): compare filters apply to both periods, so they must be written all before the first period or all after the second; `intent_rederived` re-checks this independently |
| macro regions ("Sudeste", "Brasil") or unknown members | refuse; regions are the generator's closed code list |
| name matching both a category and a product | clarify which dimension |
