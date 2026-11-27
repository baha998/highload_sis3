# Excalidraw board text for SIS #3 Phase 1

## Frame 1 — Question and fixture

**Which PostgreSQL indexes reduce read tails, and what do they cost on writes?**

1,000,000 products · 128 categories · 100 brands · 151,694 outbox events · 77.23% in stock

Draw one **Seed, VACUUM, verify** box branching into three **identical data** boxes.

- A, gray. Mandatory indexes only.
- B, teal. Ordered category, in-stock partial, category/brand and pending outbox indexes.
- C, rust. B plus redundant single-column indexes.

Label the environment **PostgreSQL 17.12 · Docker/WSL2 · 2 CPU cores and 2 GiB for PostgreSQL**.

## Frame 2 — Comparable before and after

**8 offered SQL transactions/s · 8 clients · 30 s warm-up · 120 s measurement · 3 repetitions per layout**

| Result | A | B | C |
|---|---:|---:|---:|
| Achieved transactions/s, median | 7.659 | 7.701 | 7.701 |
| Read p95, ms | 301.53 | 10.53 | 5.52 |
| Read p99, ms | 696.34 | 18.22 | 8.73 |
| Category page p99, ms | 1,343.43 | 22.64 | 7.78 |
| Errors / skips across runs | 0 / 5 | 0 / 0 | 0 / 0 |

Draw grouped dots on a log scale, or import [read latency](../benchmarks/results/phase-1/charts/01-query-latency.png). Use separate axes if adding the [throughput probe](../benchmarks/results/phase-1/charts/02-read-throughput.png). That probe yielded 17.03, 3,784.71 and 1,868.96 SQL transactions/s in short closed-loop runs. Keep the fixed-rate comparison above as the basis for latency conclusions.

## Frame 3 — Explain the plan change

Draw two left-to-right paths for category 9.

- **A** → Parallel heap scan → Top-N sort and merge → Return 21.
- **B** → Seek category/price/ID in B-tree → Follow ordered keys → Stop at 21.

Add **47,612 shared blocks read → 24** under the paths. In the smoke fixture the bitmap path found 22 matches to return 21. It grouped heap visits by page and then sorted because bitmap order is physical.

Add a small side panel **Index-only scan and MVCC**. The key-only projection fetched zero heap tuples after vacuum. The covering-card probe rose from 0 to 42 heap fetches after an update cleared visibility. See Lecture 6 slides 6–10 and 17–18.

## Frame 4 — Write and storage trade-off

| Result | A | B | C |
|---|---:|---:|---:|
| Index storage, MiB | 59.46 | 175.69 | 235.51 |
| Cluster WAL bytes / successful write | 17,213 | 27,639 | 38,289 |
| HOT updates | 23.26% | 9.30% | 0.00% |

Import the [storage](../benchmarks/results/phase-1/charts/04-index-storage.png), [WAL](../benchmarks/results/phase-1/charts/05-wal.png) and [HOT](../benchmarks/results/phase-1/charts/06-hot-ratio.png) charts. Add an arrow from **price and updated-at indexes** to **fewer updates eligible for HOT**. The WAL chart uses statement WAL; the table uses cluster WAL per successful write.

## Frame 5 — Decisions and limits

- **Keep the category and brand keys.** Removing the brand index moved the brand tail from 5.98 to 34.96 ms in the short matched probe.
- **Re-test the stock partial index.** Removing it saved 29.89 MiB, with an 8.27 to 8.89 ms stock p99 change in one run.
- **Keep the pending partial index provisional.** It costs 0.24 MiB. Its latency benefit on the seeded pending pattern was inconclusive.
- **Omit the covering card index and the redundant bundle.** The covering candidate added 84.47 MiB without improving card p99.
- **Direct SQL evidence only.** The 10,000 RPS API goal remains unverified. Later tuning matrices are outside Phase 1.

At the bottom include **Lecture 6, slides 6–11 and 21–22** for planner and index evidence, and **Lecture 7, slides 3 and 19–22** for resource ceilings and concurrency. Link the [engineering review](../benchmarks/results/phase-1/summary.md), [raw plans](../benchmarks/results/phase-1/query-plans/), and [course mapping](course-mapping.md).
