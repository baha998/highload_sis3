# Query plan analysis

Every JSON file is PostgreSQL 17.12 output from `EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON)` on a clone of the million-product fixture. The write examples ran inside rollback-only transactions on plan clones. These are single executions. The formal transaction counts and latency percentiles are a separate source of evidence.

## Before and after

| Query | Baseline access path | Optimized access path | Baseline to optimized shared blocks, hits / reads | Planning time, ms | Execution time, ms |
|---|---|---|---|---|---|
| ID lookup | Primary-key index | Same primary-key index | 3 / 4 → 3 / 4 | 0.460 → 2.283 | 0.088 → 0.938 |
| Hot category | Parallel sequential scan, top-N sort and gather merge | Ordered category index | 75 / 47,612 → 3 / 24 | 0.254 → 0.361 | 54.666 → 2.145 |
| Cold category | Parallel sequential scan and sort | Ordered category index | 267 / 47,420 → 4 / 23 | 0.320 → 0.370 | 55.133 → 2.484 |
| In stock | Parallel sequential scan and sort | Ordered partial product index | 459 / 47,228 → 18 / 9 | 0.293 → 0.997 | 45.863 → 0.493 |
| Brand and price | Parallel sequential scan and sort | Ordered category-brand index | 651 / 47,036 → 3 / 30 | 0.302 → 1.575 | 52.537 → 1.891 |
| Keyset page | Parallel sequential scan and sort | Ordered category index with row-comparison bound | 785 / 46,844 → 2 / 22 | 0.300 → 0.386 | 46.412 → 1.305 |
| Covered key projection | Parallel sequential scan and sort | Index-only scan, 0 heap fetches | 1,035 / 46,652 → 12 / 2 | 0.248 → 0.335 | 43.915 → 0.076 |
| Card projection | Parallel sequential scan and sort | Ordered category index with heap visits | 1,227 / 46,460 → 27 / 0 | 0.267 → 0.384 | 54.606 → 0.087 |
| Pending outbox | Ordered primary-key scan, 55 filtered rows | Ordered partial outbox index, 0 filtered rows | 0 / 8 → 0 / 6 | 0.387 → 2.342 | 0.082 → 0.089 |
| Unbounded category/price range | Parallel sequential scan | Bitmap index and heap scan | 1,345 / 46,268 → 58 / 25,567 | 0.269 → 0.466 | 49.725 → 372.716 |

The mandatory primary key gives selectivity of one product in one million. It used the same blocks in both plans. The isolated timing varied even when the access path and blocks were identical, so the point lookup provides a useful control.

The hot category contains about 25,000 products (2.5% of the catalog); the cold category has about 4,167 (0.42%). The baseline hot parallel sequential scan reported 8,333 matches and 325,000 discarded rows per loop, across three loops. The scan estimate was 11,070 matches per loop. The optimized hot index estimate of 26,567 is for a complete scan of the predicate; its actual 21 rows reflect the early stopping limit. The keyset plan seeks to `(price,id)>(75000,500000)` before doing ordered fetches. Neither ordered page needs a sort. The brand query pushes category, brand and price into the index; it filtered six unavailable rows before finding its 21 results. Its full index scan estimate was 131 rows, again with early termination in the sample.

The wider range returned 30,094 rows spread across about 25,000 heap blocks. The optimized bitmap estimate was 31,181. An unordered query with this many matching heap pages can favor a sequential scan because of read-ahead and parallelism. The bitmap batches heap visits in physical page order and lost the index's logical order. It required fewer shared block reads here but took longer in the single observed run. Different cache states and parallelism during the standalone runs limit the timing comparison. Shared buffer reads represent pages read into PostgreSQL buffers and can be satisfied by the OS cache. [Using EXPLAIN](https://www.postgresql.org/docs/17/using-explain.html)

## Why the smoke fixture sorted

The earlier 1,000-row smoke query used category 9 with a shallower keyset cutoff and a 21-row limit. For the tuned version PostgreSQL estimated 23 matching rows and found 22 on 22 exact heap pages. Finding essentially the whole matching set before emitting 21 rows made a bitmap scan followed by quicksort cheap. The bitmap tracks heap locations and cannot satisfy the requested price/ID order. At one million products, direct ordered traversal can skip almost all matching keys after the first 21. The optimizer selected that path with scan options left enabled. [Smoke plan](../../smoke-plans/optimized/plan-category.json)

## Read and write amplification

The key-only projection is satisfied by the ordered index because it only requests indexed fields. On the freshly vacuumed fixture all referenced heap pages were visible, so the actual index-only node required zero heap fetches. An update clears visibility for affected pages until vacuum can mark them again. Including more fields increases index size and can create maintenance even for columns used only in projections. The full product query uses a regular index scan. [Index-only scans](https://www.postgresql.org/docs/17/indexes-index-only-scans.html)

The product and outbox insert CTE generated 47,308, 71,048 and 116,483 WAL bytes in the three standalone executions. The price-update examples generated 45,870, 68,341 and 108,671 bytes. These samples include full page images on freshly cloned relations, so use the repeated measurement's per-statement WAL for average costs. HOT requires unchanged indexed values and space on the same heap page. Price is part of the optimized indexes, and the intentionally added `updated_at` index makes every price or description update modify an indexed value. [Heap-only tuples](https://www.postgresql.org/docs/17/storage-hot.html)

See [plan nodes](plan-nodes.csv) for estimated and actual rows per loop, filters, heap fetches and sort methods. [Plan summaries](plan-summary.csv) expose root-level buffer counts without summing nested counts twice.
