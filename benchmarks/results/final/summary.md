# SIS #3 final exploratory comparison

The formal [Phase 1 million-product evidence](../phase-1/summary.md) remains separate. The remaining experiments used an isolated 500,000-product fixture, two short repetitions per layout or mode, and no application feature changes. The [compact protocol](method.md) describes the fixtures, rates, SQL and HTTP timings, and measurement limits.

## Partitioning

All layouts started with 75,846 identical events, including 2,405 pending events. They achieved 149.71–149.76 successful transactions/s against 150 offered, with zero errors or skips. All three layouts had an index on time and a partial pending index. Latencies are medians of the two runs' p95 and p99, in milliseconds. Planning times and leaf counts come from one captured EXPLAIN per query and layout.

| Layout | Pending p95/p99 | Two-day range p95/p99 | Insert p95/p99 | Pending / range planning | Pending / range relations in plan |
|---|---:|---:|---:|---:|---:|
| Regular | 4.85 / 8.47 | 4.33 / 8.10 | 9.48 / 17.94 | 0.395 / 0.328 ms | 1 / 1 |
| Daily | 52.69 / 147.81 | 24.38 / 118.82 | 33.90 / 135.38 | 18.361 / 1.636 ms | 79 / 2 |
| Weekly | 7.48 / 12.85 | 4.34 / 9.17 | 11.19 / 27.34 | 2.930 / 0.743 ms | 12 / 1 |

Range pruning worked, and all three selected the same 2,529 rows. The regular indexed table already had a cheap time-range path. Pending retrieval has no time bound and used a merge over the partition indexes. Daily partitioning added planning work and worsened tails throughout the shared mixed workload. Weekly kept planning and storage overhead smaller than daily. Pre-run outbox relation sizes were 59.49 MiB, 67.70 MiB and 61.75 MiB, respectively. **Keep the regular table.** Prefer weekly to daily if retention requirements merit partitioning. [Raw partition runs and plans](raw/sql/partitioning/) · [PostgreSQL partition pruning](https://www.postgresql.org/docs/17/ddl-partitioning.html#DDL-PARTITION-PRUNING)

## Data retention

Each strategy removed **40,450** processed rows with matching eligible fingerprints. The weekly operation removed six whole partitions and rejected none. Both verified zero expired rows remaining. Immediate sizes include PostgreSQL table and index allocations.

| Metric | Row DELETE | Weekly DROP |
|---|---:|---:|
| Isolated cleanup and commit | 188.17 ms | 31.43 ms |
| Isolated cluster WAL | 54,731,284 bytes | 418,856 bytes |
| Concurrent cleanup and commit | 361.18 ms | 28.77 ms |
| Estimated dead tuples immediately after | 40,450 | 0 |
| Immediate relation space reclaimed | 0 | 34,455,552 bytes |
| Concurrent all-transaction p95/p99 | 11.60 / 23.68 ms | 9.44 / 36.77 ms |
| Concurrent successes/s | 149.76 | 149.76 |

DELETE leaves dead versions for vacuum and leaves allocated space available for reuse. DROP removed files and avoided per-row WAL. It takes exclusive locks and checks pending rows under the lock. There were 109 transactions overlapping DELETE and nine overlapping DROP across the two runs. Those windows are too sparse for a stable overlap p99 and the whole-window comparison also includes layout effects. Neither run recorded errors or skips. **Use bounded processed-row deletes on the regular table.** Use guarded weekly DROP for a partitioned deployment if retention dominates, with a lock budget. The integration test also verified a partition containing a pending event is preserved. [Raw cleanup runs](raw/sql/retention/) · [Correctness tests](raw/correctness.log)

## Connection pooling

The same point lookup was offered at 250 operations/s. CPU is percent of one core. Memory is the median of the peak sampled database container working set. Peaks in the final column are the two PostgreSQL connection observations, one peak per run.

| Mode | p95/p99 | Successful ops/s | Primary CPU | Primary memory | Sampled peak DB connections |
|---|---:|---:|---:|---:|---:|
| New connection per lookup | 133.98 / 233.22 ms | 228.97 | 151.6% | 457.6 MiB | 2, 17 |
| Direct pgxpool | 1.91 / 6.50 ms | 250.03 | 11.2% | 442.5 MiB | 8, 5 |
| Transaction-mode PgBouncer | 1.20 / 4.60 ms | 250.04 | 9.3% | 441.3 MiB | 5, 7 |

All modes logged zero operation errors. The fresh-connection mode skipped 818 of 10,000 scheduled operations, ten in the first run and 808 in the second. Each successful fresh lookup incurred a connection, so its short-lived sessions are undercounted by sampling. Both pooled modes completed all scheduled work. Direct pgxpool and PgBouncer achieved comparable throughput, and their two run-level p99 ranges overlapped. The pooler consumed a separate 6.8% CPU and about 10.7 MiB. **Use direct pgxpool by default.** PgBouncer remains useful as a shared backend cap for multiple application processes, a scenario this single-client benchmark did not measure. [Raw pooling samples](raw/pooling/) · [PgBouncer transaction-mode constraints](https://www.pgbouncer.org/features.html)

## Read replicas

Both profiles offered 400 read flows/s and 15 write flows/s. Each write used a fresh GET followed by an optimistic PATCH, so the HTTP request rate includes both. Each case recorded 602 PATCH samples across two runs. Both ran without failed HTTP requests or dropped iterations.

| Routing | Read p95/p99 | PATCH p95/p99 | HTTP requests/s | Primary CPU | Standby CPU |
|---|---:|---:|---:|---:|---:|
| Primary only | 3.72 / 6.47 ms | 14.13 / 25.90 ms | 430.04 | 24.0% | — |
| Primary plus asynchronous standby | 2.09 / 3.20 ms | 18.69 / 28.21 ms | 429.94 | 5.8% | 16.3% |

The API reported 20,065 successful replica SQL queries across the two processes, including warm-up and health probes, and no fallback reads. Primary sampled peak working set was 1,063 MiB without the standby and 956 MiB with it. The additional standby peak was 642 MiB. Maximum observed replay lag was 11.285 ms across ten non-null samples. The byte gap was zero at sampling points. In both pause tests the replica showed version 1 and the primary version 2. With a controlled two-second replay pause, the update was observed on the replica 2.71–2.73 seconds after PATCH acknowledgement and about 0.23 seconds after resume, including poll overhead.

The standby moved read work off the primary and shortened the read tail at comparable offered and achieved load. The PATCH tail rose slightly in this short comparison. Both servers shared a host and storage, so placement, I/O isolation and sustained write effects need separate evidence. The stale standby startup also required a fresh base backup after the needed WAL was recycled. **Keep the standby optional and route only lag-tolerant reads to it.** Writes and fresh reads use the primary, and an unhealthy standby falls back to the primary. Asynchronous replay allows stale reads and potential data loss on promotion. [Raw API runs and replay probes](raw/replicas/) · [Recovery notes](raw/setup-notes.md) · [PostgreSQL replication monitoring](https://www.postgresql.org/docs/17/monitoring-stats.html#MONITORING-PG-STAT-REPLICATION-VIEW)

## Incremental synchronization

The fixture had 500,000 products and a contiguous tail of 12,000 changed snapshots after 75,846 older outbox events. The full scan aggregated the size of every serialized product. The two incremental strategies fetched 120 batches of 100 event payloads. Reported throughput is the median of the run-level rates. A row in the scan and an acknowledged event have different work semantics.

| Strategy | Rows processed per run | p95/p99 per scan or batch | Measured elapsed | Rows/s | Cluster WAL | Durable ack |
|---|---:|---:|---:|---:|---:|---:|
| Repeat full snapshot | 4,500,000 across nine scans | 3.192 / 3.192 s | 22.132 s | 203,385 | 56 bytes | 0 |
| Pending flag with lease and ack | 12,000 | 18.79 / 21.58 ms | 1.453 s | 8,340 | 68,851,728 bytes | 12,000 |
| Naive sequence watermark | 12,000 | 1.67 / 2.10 ms | 0.118 s | 121,299 | 0 bytes | 0 |

The snapshot plan traversed the product heap and serializes exactly 500,000 products per scan. Only nine scans completed per run, so its displayed p95 and p99 both select that run's maximum. Both incremental plans produced 100 selected rows per probe from an index. Full scan repeats unchanged work. The flag strategy also claims and acknowledges every event, generating WAL averaging about 5,738 cluster bytes per acknowledged event in this fresh-clone test. The watermark only advanced a client variable. Its timing and WAL exclude both durable progress and external sink I/O.

A lower sequence ID can commit after a higher one has already advanced the checkpoint. The integration test reproduced that late commit and showed that the pending scan still finds the event. **Keep transactional outbox snapshots and leased flag polling with idempotent version-aware writes.** A full snapshot can bootstrap or rebuild the index. A future CDC alternative needs durable replay progress ordered by commit. [Raw synchronization runs and plans](raw/sql/sync/) · [Correctness log](raw/correctness.log) · [PostgreSQL sequence behavior](https://www.postgresql.org/docs/17/functions-sequence.html)

## Final design

Keep the ordered category and brand indexes and the regular PostgreSQL outbox. Retain the pending partial index for the flag worker and keep the stock partial under review. Use direct pgxpool, with optional PgBouncer for a demonstrated shared connection-limit problem. Use the optional asynchronous replica for lag-tolerant reads, the primary for fresh reads and writes, Redis for optional cache-aside, and Elasticsearch for eventual search. Keep replay-safe outbox leasing, retry, and acknowledgement. The production migrations remain the same.

The formal index test and these exploratory results use different fixtures and offered load. The controlled API comparison sustained about 430 HTTP requests/s in its selected profile. The 10,000 API reads/s target, the 80 ms latency target at peak, and 99.95% availability remain unverified. [Consolidated latency chart](charts/latency-comparisons.png) · [Cost chart](charts/cost-tradeoffs.png) · [Replicate-derived metrics](measurements.json) · [Excalidraw board](../../../docs/EXCALIDRAW-FINAL.md)
