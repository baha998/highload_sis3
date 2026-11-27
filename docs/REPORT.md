# SIS #3 report

## Final exploratory pass

The remaining experiments completed on **500,000 products** in a dedicated Compose project. Most comparisons used a 5-second warm-up, 20 seconds of measurement and two repetitions. The incremental workers drained the same finite 12,000-event backlog twice. The [formal Phase 1 evidence](../benchmarks/results/phase-1/summary.md) was preserved.

| Decision | Representative measurements | Final selection |
|---|---|---|
| Outbox layout | Pending p99 was 8.47 ms regular, 147.81 ms daily and 12.85 ms weekly at matched load. The weekly date query pruned to one leaf. | Regular outbox. Weekly is the candidate if expiry dominates. |
| Retention | Removing the same 40,450 rows took 188.17 ms with isolated DELETE and 31.43 ms with weekly DROP. DROP reclaimed 32.86 MiB immediately. Concurrent p99 was 23.68 versus 36.77 ms. | Bounded processed-row deletes and vacuum on regular storage. Guarded DROP with a lock budget if partitioned. |
| Pooling | Lookup p99 was 233.22 ms with fresh connections, 6.50 ms with direct pgxpool and 4.60 ms via PgBouncer. Fresh connections dropped 818 attempts. Both pooled paths achieved about 250 successful ops/s. | Direct pgxpool by default. PgBouncer is optional for a shared backend cap. |
| Replica routing | Read p99 moved from 6.47 to 3.20 ms at roughly 430 HTTP requests/s, and primary CPU moved from 24.0% to 5.8%. PATCH p99 moved from 25.90 to 28.21 ms. | Optional asynchronous standby for ordinary reads. Writes, fresh reads and fallback use the primary. |
| Incremental synchronization | Flags acknowledged 12,000 events in 1.453 s. A client-only watermark fetched them in 0.118 s but can miss a late commit, reproduced by the integration test. | Leased pending flags, retry, durable acknowledgement and idempotent version-aware sink writes. |

The [engineering summary](../benchmarks/results/final/summary.md) gives per-case p95/p99, plans, resource observations, costs, and setup failures recovered before measurement. [Raw evidence](../benchmarks/results/final/raw/) · [Compact protocol](../benchmarks/results/final/method.md) · [Final Excalidraw board](EXCALIDRAW-FINAL.md)

The shorter comparisons are exploratory. They do not establish the 10,000 API reads/s target, the latency target at peak, or availability. The production schema and application behavior were kept unchanged for review.

## Phase 1 million-product evidence

Phase 1 measured the mandatory-only, workload-index and over-indexed layouts with 1,000,000 products. Every layout had three repetitions with 30 seconds of warm-up and 120 seconds of measurement. At eight offered SQL transactions/s, median read p99 was **696.336 ms**, **18.222 ms** and **8.732 ms**, respectively. Median achieved SQL throughput was **7.659**, **7.701** and **7.701 transactions/s**. The baseline skipped five transactions. All variants logged zero failures.

Workload indexes added **116.23 MiB** of catalog index storage and raised cluster WAL per successful write from **17,213 to 27,639 bytes**. The over-indexed layout used **38,289 bytes per successful write**, and its measured HOT update ratio was **0%**. The million-row category plan switched from a parallel scan and sort to an ordered index scan. The same primary-key index served product lookup in all layouts.

The controlled single-index probes support keeping the category and brand keys. They showed little stock-partial benefit and no measured benefit from the wider covering index. The default schema is unchanged for review. The brief closed-loop observations and their limits are in the detailed review.

See the [engineering review](../benchmarks/results/phase-1/summary.md), [environment](../benchmarks/results/phase-1/environment.md), [dataset profile](../benchmarks/results/phase-1/dataset.md) and [raw plan analysis](../benchmarks/results/phase-1/query-plans/analysis.md). This is a direct SQL index experiment. The 10,000 RPS target and API latency and availability objectives remain unverified.

## Verification

The implementation covers the catalog API and standalone indexer, deterministic baseline and optimized fixtures, three outbox layouts, guarded retention, connection pooling, physical replication, optional search and cache, and observability. The supplied course material is mapped by lecture and slide in the [course mapping](course-mapping.md).

Verification took place on Windows with Docker Desktop Linux containers, Go 1.26.11, and PostgreSQL 17.12. Real-database tests exercise optimistic concurrency and rollback, late sequence commits, leases and retry fencing, partition retention against a concurrent writer, read routing under paused replay, and PgBouncer transaction mode. Unit and handler tests cover validation, cursor binding and HTTP errors. The live search smoke covers attribute filters and cursor pagination after asynchronous indexing.

| Check | Smoke result |
|---|---|
| Go formatting, vet, test and race test | Passed, with PostgreSQL, standby and PgBouncer enabled for integration tests. |
| Live API, Redis and Elasticsearch | Product writes, version conflict, cache reads and search pagination passed. Ordinary lookup and listing continued during a Redis and Elasticsearch outage. |
| Prometheus and Grafana | Both scrape targets reported up, and Grafana loaded the provisioned Catalog dashboard. |
| pgbench | Completed the index and write scenarios, three partition layouts, DELETE/DROP under load, and three synchronization modes at 1,000 rows. |
| Pool benchmark | Completed the new-connection, direct pgxpool, and PgBouncer paths in a short run. |
| k6 | Exercised primary-only, replica, cache, and cache-outage cases at 100 rows and 20 offered reads/s. No HTTP failures were reported. The cache-outage run recorded one dropped iteration. |
| GitHub Actions | Workflow configured. Remote CI has not run from this checkout. |

## Smoke query plans

The [smoke plans](../benchmarks/results/smoke-plans) used 1,000 products, 128 categories, 100 brands, and 151 outbox events, including 10 pending. These are small-fixture observations from a single iteration.

| Observation | Baseline | Workload indexes |
|---|---|---|
| Product lookup | Primary-key index scan | Primary-key index scan |
| Category listing | Sequential scan and sort | Bitmap heap scan and sort |
| Brand listing | Sequential scan and sort | Ordered index scan |
| Covered category projection | Sequential scan and sort | Index-only scan |
| Pending events | Sequential scan and sort | Partial-index scan |
| Product index bytes | 90,112 | 311,296 |
| Outbox index bytes | 32,768 | 49,152 |

The bitmap plan groups matching heap pages, then sorts the fetched rows. The brand index uses category and brand equality before the price range and can emit ordered matches directly. The covered projection can be satisfied from the category key. The small fixture also produced 524,288 product index bytes and 65,536 outbox index bytes in the over-indexed variant. Larger fixtures, sustained writes and real cache conditions can change the planner's choice and the relative costs.

## Benchmark completion

| Experiment | Status | Evidence to attach |
|---|---|---|
| A. Baseline | Measured in Phase 1 at 1,000,000 products | Exact counts and sizes, SQL percentiles and throughput |
| B. Index design | Measured in Phase 1 at 1,000,000 products | Per-operation p50/p95/p99, WAL, HOT, index storage and throughput |
| C. Plans | Captured in Phase 1 at 1,000,000 products | JSON plans and pg_stat_statements diagnostics |
| D. Partitioning | Completed, exploratory | Regular, daily and weekly plans and mixed latency |
| E. Cleanup | Completed, exploratory | Equal eligible rows, server time, WAL, size, dead tuples and concurrent latency |
| F. Pooling | Completed, exploratory | Three modes at one representative fixed rate and backend cap |
| G. Replicas | Completed, exploratory | Matched API load, read/write tails, CPU, replay lag and visibility |
| H. Synchronization | Completed, exploratory | Full scans, two finite drains, WAL, and a late-commit correctness test |

See the [runbook](benchmark-methodology.md) and [results index](../benchmarks/results/README.md).
