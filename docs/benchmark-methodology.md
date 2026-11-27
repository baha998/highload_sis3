# Benchmark methodology

## Start a dedicated lab

Stop other workloads on the test host. Start a separate Compose project with its own volumes. If the application stack is already running, use unused ports for the lab. These examples assume standard ports and `sis3-lab`. Use the same ports in the shell when running the commands that follow.

```sh
docker compose -p sis3-lab --profile bench --profile replica --profile pooler up -d --build --wait primary standby pgbouncer bench migrate
python benchmarks/scripts/bench.py seed
```

On Bash use `export PG_PRIMARY_PORT=55442 PG_STANDBY_PORT=55443 PGBOUNCER_PORT=56442 CATALOG_PORT=8081 ELASTICSEARCH_PORT=59201` if needed. In PowerShell use `$env:PG_PRIMARY_PORT='55442'` and the same form for the other variables. For fixed resource limits, set `COMPOSE_FILE=docker-compose.yml:deployments/benchmark-limits.yml` on Bash or use `$env:COMPOSE_FILE='docker-compose.yml;deployments/benchmark-limits.yml'` on Windows. Apply settings to every invocation.

The SQL harness creates and removes its own uniquely named databases. It seeds fresh templates from the versioned baseline and then applies the selected index variant. The application baseline can also be provisioned in an empty project with `MIGRATION_TARGET=1`; a previously upgraded database is rejected at that target. The Python harness uses `pgbench` from the PostgreSQL 17 image. k6 runs as its own container and the connection-pool driver runs with the pinned Go toolchain on the host.

## Measurement design

The default fixture has 1,000,000 products, 120 leaf categories plus eight departments, 100 brands, stock variation and fixed UTC historical events. Category popularity and product lookup popularity intentionally differ. The SQL mix is 60% product lookup, 25% category listing and 15% supported brand filtering. A Redis-disabled HTTP run substitutes a PostgreSQL category filter for the search share. A full-stack run uses Elasticsearch for that share. k6 independently runs the write workflow with a fresh GET and PATCH, so a 20-write/s workload adds up to 20 fresh GET/s on top of the read mix.

Warm up for 30 seconds and measure for 120 seconds, at least three times per configuration. Write warm-up runs on a throwaway clone so comparable measurement runs start from equivalent data. Database read benchmarks warm their measurement clone. API runs warm with reads only. Record host CPU model, RAM, storage, Docker/WSL limits, versions, image digests and other traffic. Docker sampling and load generators consume resources. For formal runs record injector utilization, avoid shared-host noise, and keep topology and settings constant.

Compare both closed-loop concurrency sweeps and fixed arrival rates. Start below expected capacity and increase clients or offered rate until a bottleneck, errors, or dropped arrivals appear. For a clean comparison hold all other parameters fixed. Hardware rates may differ. High-scale k6 runs may require more injector capacity than one local machine provides.

## Commands

### Phase 1 measured index comparison

Start a PostgreSQL-only project on a free port, using the benchmark limits. The baseline is migration 001 applied to the empty database. Keep the volume after the experiment if you want to repeat it without reseeding.

```sh
export PG_PRIMARY_PORT=55462
export COMPOSE_FILE=docker-compose.yml:deployments/benchmark-limits.yml
docker compose -p sis3-phase1 --profile bench up -d --wait primary bench
docker compose -p sis3-phase1 exec -T -e PGPASSWORD=catalog bench psql -X -v ON_ERROR_STOP=1 -h primary -U catalog -d catalog -f /migrations/001_catalog.sql
python benchmarks/scripts/bench.py seed --project sis3-phase1 --products 1000000
python benchmarks/scripts/phase1.py pilot --out .local/index-rate-pilot --pilot-rates 8 12 16
python benchmarks/scripts/phase1.py formal --out .local/index-review --rate 8
python benchmarks/scripts/phase1.py exploratory --out .local/index-review --rate 8
python benchmarks/scripts/phase1.py planner-probe --out .local/index-review
python benchmarks/scripts/phase1_report.py --out .local/index-review
python benchmarks/scripts/verify_phase1.py --out .local/index-review
```

On PowerShell, set the variables with `$env:PG_PRIMARY_PORT='55462'` and `$env:COMPOSE_FILE='docker-compose.yml;deployments/benchmark-limits.yml'`. The report script uses Matplotlib to write PNGs. The fixed-rate command uses eight clients, 30 seconds of read-only warm-up on the measurement clone and 120 seconds of measurement, with three repetitions. It rotates variant order across repetitions. The exploratory command adds closed-loop and single-index checks. Review the rate pilot before carrying the observed rate to another environment.

See the [Phase 1 audit](../benchmarks/results/phase-1/audit.md) for weighting, controls and caveats. The process creates and removes only its own temporary clones.

### Final exploratory pass

See the [compact protocol](../benchmarks/results/final/method.md) for the measured parameters and [final comparison](../benchmarks/results/final/summary.md) for the results. The project is `sis3-final`, with local ports 55472 (primary), 55473 (standby), 56472 (PgBouncer), and 8087 (API). Set these as `PG_PRIMARY_PORT`, `PG_STANDBY_PORT`, `PGBOUNCER_PORT`, and `CATALOG_PORT` in the shell and use the same resource-limit override as Phase 1.

```sh
docker compose -p sis3-final --profile bench --profile pooler up -d --build --wait primary bench pgbouncer
# For a new empty project only
docker compose -p sis3-final exec -T -e PGPASSWORD=catalog bench psql -X -v ON_ERROR_STOP=1 -h primary -U catalog -d catalog -f /migrations/001_catalog.sql -f /migrations/002_workload_indexes.sql
python benchmarks/scripts/bench.py seed --project sis3-final --products 500000

python benchmarks/scripts/bench.py pooling --project sis3-final --out .local/final-review/raw/pooling --products 500000 --clients 32 --rates 250 --pool-sizes 8 --app-pool 32 --warmup 5 --duration 20 --repeats 2
docker compose -p sis3-final --profile pooler --profile replica stop pgbouncer standby
python benchmarks/scripts/final_experiments.py --out .local/final-review/raw/sql
docker compose -p sis3-final build api
python benchmarks/scripts/bench.py api --project sis3-final --out .local/final-review/raw/replicas/primary --cases primary --products 500000 --clients 40 --rates 400 --write-rps 15 --max-vus 80 --app-pool 20 --warmup 5 --duration 20 --repeats 2
docker compose -p sis3-final --profile replica up -d --wait standby
python benchmarks/scripts/bench.py api --project sis3-final --out .local/final-review/raw/replicas/replica --cases replica --products 500000 --clients 40 --rates 400 --write-rps 15 --max-vus 80 --app-pool 20 --warmup 5 --duration 20 --repeats 2
python benchmarks/scripts/final_results.py --out .local/final-review
```

Keep the default output directories from the original pass intact. Use a new output path for a repeat. The preserved `sis3-final` primary volume already contains the seed, so skip the migration and seed commands when reusing it.

When reusing a standby, verify streaming before benchmarking. If PostgreSQL has removed a required WAL segment, provision a fresh standby named volume using a Compose override for `volumes.standby.name`. The benchmark retry kept the previous volume and bootstrapped the new one from the primary.

### Other harness commands

```sh
python benchmarks/scripts/bench.py indexes --clients 10 20 40 80 --rates 0 500
python benchmarks/scripts/bench.py partitions --clients 20 --rates 0 100
python benchmarks/scripts/bench.py cleanup --clients 20 --rates 100
python benchmarks/scripts/bench.py pooling --clients 40 80 --pool-sizes 10 20 40 80 --rates 0 500
python benchmarks/scripts/bench.py sync --clients 1 4 --rates 0
python benchmarks/scripts/bench.py api --cases primary replica --clients 100 --rates 200 500
python benchmarks/scripts/bench.py api --cases cache cache-outage --clients 200 --rates 1000 3000 10000
python benchmarks/scripts/bench.py api --cases primary --clients 10 30 60 120 --rates 0
```

The API harness builds or reuses the images prepared by the lab setup, uses a new database clone for each repeat, and stops the test API after each run. The cache scenarios use a fresh Redis namespace, rebuild Elasticsearch and wait for the outbox and refresh before warm-up. The outage scenario stops Redis after warm-up while Elasticsearch stays available. The replica scenario waits for a healthy standby and records stale visibility in a separate pause-and-resume probe after load.

Use `--products 1000 --warmup 0 --duration 2 --repeats 1 --clients 2 --rates 0` to exercise these generic commands cheaply. SQL write, partition and API experiments use separate initial clones. `--out` must be a new result directory. Supply `--cases`, `--workloads`, `--layouts` or `--variants` to restrict comparisons. Generic benchmark outputs are ignored by Git. The Phase 1 evidence is preserved under `benchmarks/results/phase-1/`.

## Interpret the outputs

- pgbench logs preserve per-transaction latency in microseconds and completion timestamps. Reports derive nearest-rank p50/p95/p99 from actual successful samples, with failed or dropped work counted separately. SQL samples include the client protocol and network. Fixed-rate samples include scheduling delay.
- k6 handles its raw observations internally and reports percentiles, throughput, error rate, checks, and dropped iterations. Use route names and scenario tags to separate read operations and the write workflow. Check load-generator resource limits before interpreting dropped work.
- CPU, memory, database activity and optional lag are sampled periodically. PostgreSQL sizes and row counts come from before/after snapshots. Short lock waits may fall between samples. The cleanup run also correlates pgbench completion timestamps to the cleanup time window.
- Cluster WAL deltas come from insert LSN positions. Quiesce unrelated workloads; concurrent replication, checkpoints or maintenance can contribute. Preserve query-level WAL counters from pg_stat_statements and raw plans.
- Record each repetition. Report observed ranges or median-of-run summaries with that method labeled. Keep sample-weighted percentile pooling distinct from a median of run percentiles. Do not use averages as substitutes for percentiles.

See [pgbench per-transaction logging](https://www.postgresql.org/docs/17/pgbench.html#PGBENCH-LOG) and [experiment interpretation](experiments.md).
