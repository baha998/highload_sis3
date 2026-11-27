# SIS #3 — Product Catalog Database Tuning

Board layout. Use fourteen labeled rectangles. Place blocks 1–6 on the first row, 7–13 below them, and use a wide rectangle for the single high-level diagram. SQL and API measurements use different protocols, rates and fixture sizes. Read comparisons within each experiment.

## 1. Workload and Requirements

- **Problem.** Serve a read-heavy product catalog with price-sensitive reads and durable writes.
- **Experiment.** Compare PostgreSQL index layouts on 1,000,000 products, then run short outbox, connection and routing probes with 500,000 products.
- **Measured result.** The formal SQL mix achieved 7.66–7.70 transactions/s at eight offered. The workload-index read p99 was 18.22 ms.
- **Explanation.** Design mix is 60% product lookup, 25% category listing and 15% filtered search. The SQL experiment used a brand/price filter and oversampled writes.
- **Trade-off.** Cached catalog reads and search can be eventual. A current price and a write need primary consistency.
- **Final decision.** Target 10,000 API reads/s, 20 writes/s, API p99 below 80 ms and 99.95% availability. Those targets remain unverified.

## 2. Database Schema

- **Problem.** Preserve integrity and capture every committed change for asynchronous indexing.
- **Experiment.** Use the same schema and seed across index layouts. Verify optimistic locking and rollback against PostgreSQL.
- **Measured result.** The formal fixture held 1,000,000 products, 128 categories, 100 brands and 151,694 outbox events. Mandatory indexes used 59.46 MiB.
- **Explanation.** Products reference brands and leaf categories. Categories reference their parent. Product ID and SKU are unique, price uses integer minor units, and product version guards updates.
- **Trade-off.** A transaction writes the product and an outbox snapshot together. The outbox adds storage and WAL but closes the product/event commit gap.
- **Final decision.** Keep PostgreSQL as source of truth and give the outbox a unique product/version key.

## 3. Query Patterns

- **Problem.** Keep page work bounded and price ordering stable as the catalog grows.
- **Experiment.** Measure primary-key lookup, first-page listing, stock and brand/price filters, and keyset pagination.
- **Measured result.** At matched SQL load, category-page p99 fell from 1,343.43 to 22.64 ms and cursor-page p99 fell from 1,169.38 to 25.02 ms.
- **Explanation.** A category page uses equality on category and orders by `(price, id)`. Later pages seek from the last price and ID. The ID is a tie-breaker.
- **Trade-off.** A price change can move an item across pages. A fresh lookup uses the primary. Attribute and text filters use Elasticsearch.
- **Final decision.** Keep keyset pagination and bounded page sizes. Use the primary key for lookups.

## 4. Index Design

- **Problem.** Mandatory indexes do not help the dominant category-ordering and selective brand-filter queries.
- **Experiment.** Compare mandatory-only, workload-specific and over-indexed layouts. Remove candidates one at a time in short follow-ups.
- **Measured result.** Formal read p95/p99 was 301.53/696.34 ms baseline and 10.53/18.22 ms optimized. Removing the brand index increased brand-query p99 from 5.98 to 34.96 ms in a matched short probe.
- **Explanation.** In `(category_id, price, id)`, the equality key precedes the range/order keys. The brand index adds `brand_id` before price.
- **Trade-off.** The stock partial index costs 29.89 MiB. Removing it moved stock p99 from 8.27 to 8.89 ms in one exploratory run.
- **Final decision.** Retain the category and brand keys. Treat the stock partial index as provisional. Skip the extra covering and redundant indexes.

## 5. EXPLAIN ANALYZE

- **Problem.** Identify the physical work behind a slow category page and verify the planner’s choice.
- **Experiment.** Use `EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON)` on equivalent queries and a one-million-product fixture.
- **Measured result.** One hot-category plan went from 47,612 shared blocks read and 54.666 ms execution to 24 blocks and 2.145 ms.
- **Explanation.** The baseline ran a parallel scan, top-N sort and merge. The ordered B-tree sought the category and returned the first 21 rows without a sort.
- **Trade-off.** At 1,000 rows, the optimizer chose a bitmap scan for 22 matches and sorted them. At large scale an unbounded bitmap range can still be slower than a sequential scan.
- **Final decision.** Judge plans by filter selectivity, early stops, heap fetches and buffers. Compare repeat latency separately from an individual plan.

## 6. Index Cost and Trade-offs

- **Problem.** Every additional index increases allocated space and can add update work.
- **Experiment.** Compare storage, WAL per successful write and HOT updates on the matched formal workload.

| Layout | Index MiB | Cluster WAL bytes/write | HOT updates |
|---|---:|---:|---:|
| Mandatory | 59.46 | 17,213 | 23.26% |
| Workload | 175.69 | 27,639 | 9.30% |
| Over-indexed | 235.51 | 38,289 | 0.00% |

- **Measured result.** Workload indexes added 116.23 MiB. The wider card-covering candidate separately added 84.47 MiB and did not improve the measured card p99.
- **Explanation.** HOT requires unchanged indexed columns and free space on the heap page. The extra updated-at index was changed by every tested update.
- **Trade-off.** Faster mixed read tails cost space and WAL. An index-only scan can require heap fetches after updates clear visibility.
- **Final decision.** Keep only indexes tied to a measured access path. Keep mandatory constraints regardless of scan counters.

## 7. Table Partitioning

- **Problem.** Choose an outbox layout that balances pending polling, date queries and expiry.
- **Experiment.** Compare 75,846 equal events on a regular table, 79 daily partitions and 12 weekly partitions at 150 offered SQL transactions/s.

| Layout | Pending p95/p99 ms | Date range p95/p99 ms | Insert p95/p99 ms |
|---|---:|---:|---:|
| Regular | 4.85 / 8.47 | 4.33 / 8.10 | 9.48 / 17.94 |
| Daily | 52.69 / 147.81 | 24.38 / 118.82 | 33.90 / 135.38 |
| Weekly | 7.48 / 12.85 | 4.34 / 9.17 | 11.19 / 27.34 |

- **Measured result.** Pending planning took 0.395, 18.361 and 2.930 ms in the three captured plans.
- **Explanation.** The dated query pruned to two daily leaves or one weekly leaf. Pending retrieval had no date bound and considered every leaf.
- **Trade-off.** Partitioning enables time-window removal, adds relations and requires including the partition key in unique constraints.
- **Final decision.** Keep the regular outbox for the current polling workload. If retention becomes the bottleneck, prefer weekly over daily.

## 8. Data Retention: DELETE vs DROP PARTITION

- **Problem.** Expire history without discarding pending events or stalling active traffic.
- **Experiment.** Verify the same eligible-row fingerprint and remove 40,450 processed events by DELETE or guarded DROP of six weekly partitions.

| Metric | DELETE | Weekly DROP |
|---|---:|---:|
| Isolated cleanup | 188.17 ms | 31.43 ms |
| Isolated WAL | 52.20 MiB | 0.40 MiB |
| Estimated dead tuples | 40,450 | 0 |
| Immediate relation space reclaimed | 0 MiB | 32.86 MiB |
| Concurrent mixed p95/p99 | 11.60 / 23.68 ms | 9.44 / 36.77 ms |

- **Measured result.** DROP finished faster and reclaimed space immediately. Only nine transactions overlapped its two cleanup windows.
- **Explanation.** DELETE creates dead row versions. DROP removes relation files after eligibility checks.
- **Trade-off.** DROP takes exclusive locks. The higher whole-window p99 includes weekly-layout effects and cannot be attributed to the lock alone.
- **Final decision.** Use bounded processed-row deletes and vacuum on the regular outbox. Reserve guarded weekly DROP for partitioned retention at scale.

## 9. Connection Pooling: PgBouncer

- **Problem.** Pay less per query for authentication and backend creation.
- **Experiment.** Offer 250 identical ID lookups/s to fresh connections, direct pgxpool and pgxpool through transaction-mode PgBouncer.

| Mode | p95/p99 ms | Successful ops/s | Primary CPU | Drops |
|---|---:|---:|---:|---:|
| Fresh connection | 133.98 / 233.22 | 228.97 | 151.6% | 818 |
| Direct pgxpool | 1.91 / 6.50 | 250.03 | 11.2% | 0 |
| Via PgBouncer | 1.20 / 4.60 | 250.04 | 9.3% | 0 |

- **Measured result.** Sampled peak database sessions by repetition were 2/17, 8/5 and 5/7. PgBouncer itself used about 10.7 MiB and 6.8% CPU.
- **Explanation.** Reused connections remove most open/close work. Transaction pooling shares backend slots across client connections.
- **Trade-off.** The pooled tails overlapped across the two runs. PgBouncer adds a hop and restricts session state.
- **Final decision.** Use direct pgxpool by default. Enable PgBouncer for multi-instance backend limits when measured pressure justifies it.

## 10. Read Replicas

- **Problem.** Offload ordinary reads while keeping writes and current-price requests consistent.
- **Experiment.** Offer 400 read flows/s and 15 write flows/s to both API profiles. Writes use a fresh GET plus a PATCH.

| Routing | Read p95/p99 ms | PATCH p95/p99 ms | HTTP requests/s | Primary CPU |
|---|---:|---:|---:|---:|
| Primary only | 3.72 / 6.47 | 14.13 / 25.90 | 430.04 | 24.0% |
| With standby | 2.09 / 3.20 | 18.69 / 28.21 | 429.94 | 5.8% |

- **Measured result.** Zero errors or drops. Sampled replay lag peaked at 11.285 ms. Paused replay showed stale version 1 while the primary returned version 2.
- **Explanation.** The standby serves committed data once it replays WAL. The API routes current-price reads to the primary.
- **Trade-off.** The standby used 16.3% CPU on the same host and shares storage. PATCH tails rose. Missing retained WAL forced a fresh base backup in the lab.
- **Final decision.** Keep the standby optional for eventual reads. Fall back on loss of health and preserve primary routing for fresh data.

## 11. Slow Query: Flag vs Watermark

- **Problem.** Index changes without rescanning all products or losing a late-committing event.
- **Experiment.** Compare a full scan of 500,000 products per pass with two 12,000-event incremental drains.

| Strategy | p95/p99 per scan or batch | Measured work | Elapsed |
|---|---:|---|---:|
| Full snapshot | 3.192 / 3.192 s | 9 × 500,000 rows per run | 22.132 s |
| Flag and lease | 18.79 / 21.58 ms | 12,000 durably acknowledged | 1.453 s |
| Sequence watermark | 1.67 / 2.10 ms | 12,000 fetched | 0.118 s |

- **Measured result.** Flag processing generated 68.85 MB of cluster WAL, about 5,738 bytes per acknowledged event. The client-only watermark generated zero in the probe.
- **Explanation.** A higher ID can commit first. A later lower-ID commit is skipped once the checkpoint passes it. PostgreSQL integration testing reproduced this.
- **Trade-off.** Flags cost claim and acknowledgement writes. A single scan p99 here rests on nine scans per run. Sink I/O was outside the benchmark.
- **Final decision.** Lease pending rows using a partial index and `SKIP LOCKED`. Acknowledge after success and make sink updates idempotent. Use full snapshots for rebuilds.

## 12. Before/After Benchmark

- **Problem.** Summarize outcomes at comparable load and separate the formal run from the exploratory checks.
- **Experiment.** Formal indexes used 1,000,000 products, three repetitions and 120 seconds each. Final probes used 500,000 products and two short repetitions.

| Change | Before | After |
|---|---:|---:|
| Formal read p99 at about 7.7 SQL transactions/s | 696.34 ms | 18.22 ms with workload indexes |
| Isolated expiry of 40,450 rows | 188.17 ms DELETE | 31.43 ms weekly DROP |
| Point lookup p99 in the 250 ops/s probe | 233.22 ms fresh connections | 6.50 ms direct pgxpool |
| HTTP read p99 at about 430 HTTP requests/s | 6.47 ms primary only | 3.20 ms with standby |

- **Measured result.** Formal SQL logged zero errors and five baseline skips. Fresh connections dropped 818 attempts. Both pooled modes and the API runs recorded zero errors or drops.
- **Explanation.** Ordered scans save page work, pooling reuses backends, and an async standby moves ordinary reads off the primary.
- **Trade-off.** The fresh-connection case achieved only 228.97 ops/s, while direct pgxpool achieved 250.03. Cheap isolated retention does not imply a lower concurrent tail.
- **Final decision.** Use these results to choose index, retention and routing defaults. The 10,000 API reads/s target remains unverified.

## 13. Final Design Decisions

- **Problem.** Choose a maintainable design whose trade-offs can be explained from measured evidence.
- **Experiment.** Compare index bundles, outbox layouts, retention paths, pooling modes, primary/replica routing and three synchronization strategies.
- **Measured result.** The category index reduced a captured plan from 47,612 shared reads to 24. The workload index bundle added 116.23 MiB. Weekly DROP reclaimed 32.86 MiB but weekly partitioning increased the pending-query tail.
- **Explanation.** A narrow ordered index removes heap and sort work. Pending polling benefits from a small partial index and a regular relation. Correct synchronization needs durable per-event progress.
- **Trade-off.** Indexes add write WAL. Replica and search views can lag. PgBouncer and partitioning add operational work.
- **Final decision.** Keep the optimized category and brand paths, regular PostgreSQL outbox, direct pgxpool and flag-based indexer. Keep the standby and PgBouncer optional. Retest the stock partial index.

## 14. High-Level Design

- **Problem.** Route each operation to the store that provides its required consistency and access path.
- **Experiment.** Measure the SQL index path, pooled connections, optional replica routing, and incremental outbox work.
- **Measured result.** Direct pgxpool sustained about 250 point lookups/s in the probe. The formal workload-index read p99 was 18.22 ms at eight offered SQL transactions/s.
- **Explanation.** A product transaction commits the new version plus a pending outbox row. The indexer leases, retries and acknowledges events. Elasticsearch accepts version-aware updates.
- **Trade-off.** Redis and Elasticsearch improve access patterns while allowing stale results. The standby can lag. The primary can serve fresh or fallback reads.
- **Final decision.** Draw this one diagram. Put the API in the center, PostgreSQL below it and the asynchronous indexer to its right. Label the solid routes and use a dashed line for optional PgBouncer.

```mermaid
flowchart LR
    Client[Storefront and admin clients] --> API[Go catalog API]
    API <-->|cache-aside lookup and post-commit invalidation| Cache[(Redis product cards)]
    API -->|text search and attribute filters| Search[(Elasticsearch)]
    API -->|pgxpool writes, fresh reads and fallback| Primary[(PostgreSQL primary<br/>products, categories, brands, outbox)]
    API -->|lag-tolerant reads when healthy| Standby[(Optional asynchronous hot standby)]
    API -.->|optional shared backend cap| Proxy[PgBouncer]
    Proxy -.-> Primary
    Primary -->|physical WAL stream| Standby
    Primary -->|lease committed pending events| Worker[Go outbox indexer]
    Worker -->|version-aware idempotent upsert| Search
    Worker -->|acknowledge success or retry| Primary
    API --> Observability[Prometheus and Grafana]
    Worker --> Observability
```
