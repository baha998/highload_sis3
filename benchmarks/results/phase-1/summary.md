# Phase 1 engineering review

On one million products, the workload indexes reduced median read p99 from **696.336 ms to 18.222 ms** at the same offered SQL load, a **97.4% reduction**. Median achieved throughput across all transactions was **7.66 versus 7.70 transactions/s**. The index bundle added **116.23 MiB** of index storage and increased cluster WAL per successful write in the mixed workload from **17,213 to 27,639 bytes**.

The regular database, index candidates, and SQL workloads were benchmarked. Application throughput, replica behavior, pooling, partitioning, cleanup, and synchronization were outside Phase 1. These measurements do not establish peak API capacity or availability.

## Method and accounting

The formal comparison used eight pgbench clients and eight offered transactions/s. Each of the three variants ran three times, with a 30-second read-only warm-up and a 120-second measurement. Each run began on a fresh copy from a common one-million-product snapshot. Variant order rotated. The system ran PostgreSQL and pgbench in two separate capped containers. [Audit](audit.md) · [Environment](environment.md) · [Dataset](dataset.md)

The 50 transactions/s pilot hit the original statement timeout. With the 15-second benchmark-only timeout, the 12 and 16 transactions/s pilots showed material queueing, and the 16 transactions/s pilot skipped eight requests. The controlled comparison used eight. The dataset size and formal durations were preserved.

| Formal outcome | Mandatory only | Workload indexes | Over-indexed |
|---|---:|---:|---:|
| Median successful transactions/s | 7.659 | 7.701 | 7.701 |
| Median successful reads/s, including pending reads | 6.558 | 6.600 | 6.600 |
| Median successful writes/s | 1.151 | 1.152 | 1.152 |
| Successful transactions across 3 runs | 2,785 | 2,790 | 2,790 |
| Logged failures across 3 runs | 0 | 0 | 0 |
| Skipped across 3 runs | 5 | 0 | 0 |
| Median mean database CPU, % of one core | 68.8% | 5.4% | 5.1% |
| Median peak database container memory, MiB | 1,588 | 1,569 | 1,292 |
| Median mean pgbench CPU, % of one core | 0.90% | 0.71% | 1.09% |
| Median peak pgbench container memory, MiB | 5.28 | 5.32 | 5.28 |

The five baseline skips occurred in repetition 3. They are excluded from the successful-latency quantiles and counted as 0.18% of that variant's total attempts across its three formal runs. The client CPU figures give no indication that pgbench limited the fixed-rate measurements. The matched throughput and much lower database CPU point to work eliminated inside PostgreSQL. Container CPU is a sampled measure, and the memory comparison includes differences in working set and cache residency.

## Latency by operation

Values are **p50 / p95 / p99 in milliseconds**, each the median of three per-run nearest-rank percentiles. Fixed-rate latency starts at the scheduled arrival time. CSVs also contain latency from actual execution start and scheduling delay. The read p99 measured from actual start was 671.617 ms baseline, 17.979 ms optimized and 8.388 ms over-indexed. The optimized read gain therefore extends beyond client queueing.

| SQL operation | Mandatory only | Workload indexes | Over-indexed |
|---|---:|---:|---:|
| All reads | 1.983 / 301.533 / 696.336 | 1.708 / 10.526 / 18.222 | 1.687 / 5.520 / 8.732 |
| ID lookup | 1.159 / 47.763 / 473.778 | 1.100 / 3.659 / 6.561 | 1.353 / 4.227 / 5.630 |
| Category page | 115.567 / 657.956 / 1,343.426 | 1.927 / 9.440 / 22.637 | 1.004 / 2.958 / 7.780 |
| In-stock page | 128.708 / 419.619 / 943.368 | 3.160 / 14.331 / 20.388 | 2.314 / 6.656 / 23.061 |
| Brand and price page | 122.497 / 641.989 / 928.847 | 5.497 / 14.781 / 18.048 | 3.669 / 8.734 / 16.936 |
| Cursor page | 115.474 / 635.250 / 1,169.380 | 4.334 / 15.541 / 25.024 | 1.293 / 4.684 / 7.773 |
| Pending outbox | 0.899 / 83.458 / 403.546 | 0.844 / 2.158 / 4.735 | 0.893 / 2.317 / 2.962 |
| INSERT | 4.396 / 54.447 / 204.990 | 3.765 / 11.444 / 32.031 | 5.170 / 10.926 / 17.744 |
| Price UPDATE | 6.402 / 104.273 / 410.938 | 5.282 / 13.601 / 19.763 | 6.466 / 16.412 / 23.479 |
| Description UPDATE | 5.457 / 141.971 / 382.417 | 5.602 / 15.170 / 20.468 | 6.435 / 18.631 / 24.076 |

ID lookup used the same primary key throughout. The improvement in its mixed-workload tail accompanies the reduction in competing scans and queueing. The same effect helps writes complete sooner, even though indexed writes generate more WAL. Individual write p99s have few tail observations at the selected rate. [Per-run baseline](baseline.csv) · [Optimized](optimized.csv) · [Over-indexed](over-indexed.csv) · [Percentiles recomputed from pooled samples](raw/formal-pooled.csv)

## Index storage and writes

| Metric | Mandatory only | Workload indexes | Over-indexed |
|---|---:|---:|---:|
| Catalog indexes before writes, MiB | 59.46 | 175.69 | 235.51 |
| Additional indexes versus baseline, MiB | 0 | 116.23 | 176.05 |
| Cluster WAL bytes per successful transaction | 2,636 | 4,233 | 5,840 |
| Cluster WAL bytes per successful write, whole run | 17,213 | 27,639 | 38,289 |
| INSERT statement WAL bytes per successful INSERT | 5,723 | 7,613 | 9,949 |
| Price UPDATE statement WAL bytes per successful UPDATE | 23,466 | 39,133 | 55,587 |
| Description UPDATE statement WAL bytes per successful UPDATE | 24,388 | 40,501 | 56,081 |
| Product HOT updates, median ratio | 23.26% | 9.30% | 0.00% |

Cluster WAL is the measured change in insert LSN divided by the indicated count. It includes commit, page images and any background WAL from the isolated cluster. Statement WAL comes from the product/outbox CTE entries in `pg_stat_statements`. It also includes statement-attributed page images and excludes commit WAL outside the CTE. The workload bundle increased cluster WAL per successful write by 60.6%. The over-indexed bundle added another 38.5% versus optimized. The price key affects HOT eligibility in the tuned layout. The over-indexed `updated_at` index references a column changed by every update, and no HOT updates were observed there in any formal repetition. [Index cost and usage](index-cost.csv) · [Per-index counters](raw/index-usage.csv)

## Expensive queries

| Ranking across the 3 repetitions | Mandatory only | Workload indexes |
|---|---|---|
| Highest total SQL execution time | Brand and price, 67,605 ms across 348 calls | Brand and price, 1,569 ms across 349 calls |
| Highest mean SQL execution time | In-stock page, 200.05 ms/call | Cursor page, 5.18 ms/call |
| Most frequent | ID lookup, 1,337 calls at 0.54 ms mean | ID lookup, 1,339 calls at 0.63 ms mean |
| Most shared block reads | Brand and price, 11,167,720 blocks | Brand and price, 8,536 blocks |

Lookups were far more frequent than the brand query, yet they consumed far less total PostgreSQL execution time. The expensive category scans explain the primary CPU reduction. The plans show the physical change from scanning and sorting to reading already ordered keys. [PostgreSQL statement rankings](raw/pg-stat-rankings.csv) · [Plan analysis](query-plans/analysis.md) · [pg_stat_statements definitions](https://www.postgresql.org/docs/17/pgstatstatements.html)

## Closed-loop throughput probe

These are one-off, four-client probes with 5 seconds of warm-up and 18 seconds of measurement. Throughput varies substantially by layout. Latency comparisons in this review use the matched fixed-rate runs instead.

| Layout | Successful transactions/s | Reads/s | Writes/s | Mean database CPU |
|---|---:|---:|---:|---:|
| Mandatory only | 17.03 | 14.45 | 2.57 | 188.8% |
| Workload indexes | 3,784.71 | 3,209.90 | 574.81 | 162.8% |
| Over-indexed | 1,868.96 | 1,586.38 | 282.58 | 149.6% |

None of the probes logged an error. With closed-loop load a client submits its next transaction after the previous one finishes, so there were no independently scheduled arrivals to drop. The extra indexes coincided with roughly half the optimized throughput under this probe and increased measured WAL. More repetitions and a fixed-rate saturation sweep would be needed to estimate steady-state capacity. The workload and environment were database-only.

## Index decisions

Each candidate below changed one index and used a matched control. These checks ran once with 5 seconds of warm-up and 18 seconds of measurement. The category-only check offered eight transactions/s and achieved 8.49 on both layouts. The other checks offered 100 transactions/s and achieved about 98.26. These checks logged no errors or skips. Their tails are directional evidence, especially with small counts.

| Index decision | Observed gain or cost | Engineering judgment |
|---|---|---|
| Category/price/ID B-tree | First-page p99 moved from 231.542 to 2.749 ms in the category-only check, with nine first-page samples on each side. The million-row plan read 24 shared blocks instead of 47,612 and avoided sorting. The single index adds 38.70 MiB and increased mixed cluster WAL/write from 22,023 to 26,546 bytes. | **Retain.** It supports both ordinary pages and keyset pages in an ordered, bounded scan. |
| Category/brand/price/ID B-tree | Removing it moved brand p99 from 5.975 to 34.962 ms over 220 brand samples per run. The fallback scanned through the stock index, filtered 2,526 rows and read 2,539 blocks in the captured plan, compared with 6 filtered rows and 30 blocks with the brand index. The index uses 47.39 MiB. Removing it lowered mixed cluster WAL/write from 27,146 to 23,426 bytes. | **Retain** for the measured brand-filter query. |
| In-stock partial B-tree | With and without it, stock p99 was 8.265 and 8.892 ms across 86 stock samples per run. The ordinary ordered category index remained usable and rejected nine unavailable rows in the captured fallback. The duplicate key uses 29.89 MiB. Removing it lowered mixed WAL/write from 27,146 to 24,042 bytes. | **Weak case for retention.** Test a lean layout without it over repeated representative stock mixes. The existing migration is unchanged in Phase 1. |
| Pending outbox partial B-tree | With and without it, pending p99 was 3.238 and 2.095 ms in the single probe. The seed's primary key can find four pending events after filtering 55 rows. The partial B-tree avoids filtering those rows and costs about 0.24 MiB. Mixed WAL/write moved only from 27,146 to 27,077 bytes when removed. | **Retain provisionally.** The current fixture shows no clear latency win. Validate a long processed prefix and the real claim path in the later outbox experiment. |
| Covering card index | The same compact card projection moved from 2.382 to 6.093 ms p99 when the INCLUDE index was added, over 145 samples per run. It used zero heap fetches on the vacuumed fixture and 42 after updating the top 21 products. The index added 84.47 MiB and increased mixed WAL/write from 27,146 to 30,957 bytes. | **Omit.** The existing key-only projection already supports index-only scans, and the compact card probe showed no gain from carrying extra columns. |
| Extra single-column and low-selectivity indexes | The bundle added 59.82 MiB over optimized, raised the formal cluster WAL/write by 38.5%, removed observed HOT updates, and coincided with a throughput decline in the short closed-loop probe. The extra category, brand, stock, title, updated-at and processed-at indexes had zero formal scans. | **Reject the bundle.** Mandatory integrity indexes stay even when they show zero workload scans. |
| JSONB GIN | The SQL workload did not filter or order on product JSON attributes. Those filters are served by search. | **Omit from the test matrix and implementation.** Revisit with a demonstrated PostgreSQL predicate. |

The over-indexed layout had a lower scheduled read tail in the formal runs. Its captured read access paths and brand buffer counts matched the optimized layout. This evidence does not isolate a read execution benefit from adding the redundant indexes. [Candidate runs](raw/candidate-runs.csv) · [Index costs](index-cost.csv) · [Candidate plans](query-plans/)

The standalone price index recorded 351 formal scans, one index tuple per scan and zero heap tuples fetched. A separate ten-query `EXPLAIN` invocation without `ANALYZE` produced ten price-index scans and zero heap tuples while every selected execution plan used the brand index. This confirms that the counter can reflect planning-time index use. It does not establish a read execution benefit from the extra price index. [Plan-only evidence](raw/planner-probe/) · [PostgreSQL selectivity estimator source](https://github.com/postgres/postgres/blob/REL_17_STABLE/src/backend/utils/adt/selfuncs.c)

The review package includes six charts, the original pgbench transaction logs, PostgreSQL statement and index counters, plans, environment settings and workload hashes. The auditor independently reconciled successful, failed and skipped transactions, verified the nearest-rank quantiles against raw samples and matched successful writes to PostgreSQL product/outbox counters. [Charts](charts/) · [Raw evidence](raw/) · [Excalidraw board text](../../../docs/excalidraw-phase-1.md)
