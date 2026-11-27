# Benchmark output

The harness writes one unique result directory per invocation. Keep raw plans, pgbench logs, k6 summaries, run parameters, and resource snapshots together. Versioned evidence can be copied into a dedicated report appendix when publishing results.

Phase 1 uses the [dated hardware and dataset evidence](phase-1/environment.md), [audit](phase-1/audit.md), and [engineering summary](phase-1/summary.md) under `phase-1`. Generic harness runs remain local by default. Use a fresh output path when repeating Phase 1 to preserve the original evidence.

The [final exploratory pass](final/summary.md) covers partitioning, retention, connection pooling, replicas and synchronization. Its [raw samples](final/raw/) and [compact protocol](final/method.md) are separate from the formal index comparison.

| Configuration and repetition | Workload | p50 ms | p95 ms | p99 ms | Throughput | Error or drop rate | CPU and memory | WAL bytes | Storage and indexes | HOT ratio, lag or locks |
|---|---|---:|---:|---:|---:|---|---|---:|---|---|
| Full matrix | Pending | — | — | — | — | — | — | — | — | NOT RUN |
