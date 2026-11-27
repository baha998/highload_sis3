# Benchmark audit

## Schema and query scope

The seven baseline indexes enforce mandatory keys and uniqueness across brands, categories, products and outbox. The baseline was checked against that exact inventory. `pg_stat_statements` supplies instrumentation in all variants. Optimized and over-indexed templates were created from the same prepared data snapshot, then checked using row fingerprints. No planner scan type was disabled. The independent PostgreSQL cluster had no active replica, PgBouncer or API dependency.

Product IDs, prices and versions use integers. Foreign keys connect products to their category and brand, and outbox rows to products. Product writes and their outbox entries are atomic in the application. The API uses one query per ID lookup and category-tree read. Category listing uses one page query plus one existence check only when the page is empty. Product PATCH uses a primary read and an optimistic compare-and-set write transaction. No N+1 query pattern was found in these paths.

The timed SQL retrieves the same product columns and order as the main read paths. For the write test, each transaction makes the product change and inserts its outbox snapshot through a single CTE. This exercises index and WAL maintenance without including API JSON work, an initial read or lock-conflict handling. Pending retrieval isolates the production predicate, order and batch size. Claim, acknowledgement and retry state changes are outside this phase.

## Corrections before the formal comparison

| Finding | Correction |
|---|---|
| The original listing workload already included a cursor, so it could not distinguish the first page. | Split first-page and keyset scripts. The measured cursor contains a nonzero ID and a price threshold. |
| Zipf hot IDs followed insertion order and disproportionately reused nearby pages. | Deterministically permuted the lookup and update IDs. Lookup and update use different fixed permutations. |
| Repeated description writes could set the same string after the first update and shrink the description. | Toggle the final character while preserving fixture row width. |
| Building indexes before each independent seed could confound physical build and statistics. | Seed and VACUUM once, use clones for variants, and apply only index changes. Verify baseline inventory, matching fingerprints and matching results. |
| Write warm-up used a different clone, leaving measured relation pages cold. | Warm the measurement clone for 30 seconds with only read scripts, then clear per-database counters before the mixed run. |
| Cluster WAL included background traffic and was not attributable to individual SQL statements. | Capture LSN deltas just around measurement on an isolated cluster. Also record statement WAL and calls for each write CTE. |
| The previous parser aggregated errors globally and could discard useful evidence from an aborted process. | Retain raw logs, distinguish failures and queue skips by script, reconcile against pgbench totals, report exit status and preserve overload evidence. |
| Injector resource use was absent from the SQL comparison. | Sample both client and server and record connection activity. Monitor schedule delay independently of active transaction elapsed time. |

The first baseline pilot at 50 offered transactions/s hit the default 2-second statement timeout during warm-up. That aborted pilot is retained. Subsequent 9-second baseline pilots used the final 15-second pgbench-only timeout. At 8 offered transactions/s the pilot achieved 8.80 transactions/s with zero skips and 0.515 ms p95 scheduling delay. At 12 it achieved 12.89 transactions/s with 540.663 ms p95 delay, and at 16 it achieved 16.08 transactions/s with eight skips and 411.438 ms p95 delay. Eight was the highest completed pilot with no more than one skip, p95 scheduling delay below 250 ms, and achieved throughput at least 78% of the offered rate. The extended timeout is common to all variants and does not change application configuration. [Rate pilots](raw/rate-pilot/) · [Aborted overload pilot](raw/overload-pilot/)

The formal weight mix is 48% ID lookup, 20% category reads split among first page, availability and cursor, 12% brand and price filter, 5% pending outbox retrieval and 15% writes split equally among INSERT and the two UPDATE types. The catalog read subset preserves the original 60/25/15 proportions. The lab deliberately oversamples writes and includes pending reads to expose index maintenance and give each workload samples. Even with oversampling, individual write p99 values at eight total transactions/s may be maximum-order statistics. See the exported per-repetition counts.

For PostgreSQL planner, index and workload reasoning, see Lecture 6 slides 6–11, 15 and 17–22 and Lecture 7 slides 3 and 19–23 in the [course mapping](../../../docs/course-mapping.md). The later experimental matrices remain outside Phase 1.
