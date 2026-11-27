# Architecture

```mermaid
flowchart LR
  C[HTTP clients] --> API[Go catalog API]
  API --> R[(Redis cards)]
  API --> E[(Elasticsearch)]
  API -->|writes and fresh reads| P[(PostgreSQL primary)]
  API -->|eligible eventual reads| S[(Hot standby)]
  P -->|physical WAL| S
  P -->|leased outbox rows| W[Go indexer]
  W -->|external versions| E
  W -->|token-guarded ack or retry| P
  API -. metrics .-> M[Prometheus]
  W -. metrics .-> M
  M --> G[Grafana]
```

`cmd/api` injects the service, PostgreSQL repository, and optional cache and search adapters into the standard-library HTTP handlers. Handlers validate transport concerns and map errors. The catalog service validates product fields and merges a PATCH against the current product. The repository executes the compare-and-set and outbox insert in the same database transaction. `cmd/indexer` only needs a write pool and Elasticsearch. The API uses bounded request and database deadlines, limits concurrent catalog traffic, and drains in-flight work on shutdown. The worker bounds claims and uses cancelable external calls. An interrupted claim can be recovered after lease expiry.

## Read routing and failure behavior

A fresh lookup bypasses Redis and the standby. Default lookups, category trees and listings tolerate replica lag. When configured, the API probes standby streaming and replay state once per second. It routes eventual reads to a healthy standby, falling back on probe or read failure if enabled. Replica misses can be legitimate stale answers. The probe uses replay age only while received WAL is behind. It cannot measure unsent WAL independently, and polling delays detection. The lab also records lag from the primary's WAL sender. A severely delayed replica may require a new base backup after retained WAL is gone.

PgBouncer is optional between the application and primary. Services use pgx extended execution without named prepared statements. Migrations connect directly. The lab uses role-level command timeouts because transaction pooling does not preserve per-client session state. A process restart or a replica outage remains an API availability concern if the primary lacks headroom to absorb fallback traffic.

[pgx execution modes and PgBouncer](https://pkg.go.dev/github.com/jackc/pgx/v5#hdr-PgBouncer)

An asynchronous standby can lose acknowledged data on primary failure. The repository doesn't automate promotion, failover, fencing or client discovery. Availability and recovery objectives require additional operational infrastructure and failure drills.

## Cache behavior

Lookup uses Redis cache-aside. A cache call has a 50 ms deadline, and errors fall through to PostgreSQL. Cached cards have a configurable TTL with per-product expiry spread. The two Redis keys for one product share a hash slot. After commit, an atomic Lua operation advances the version fence and removes superseded cards. A read fill refuses to overwrite a newer card or cross that fence. Padded version strings preserve integer comparisons in Lua.

Redis eviction or outage, failure between commit and invalidation, and standby lag longer than the fence lifetime can still produce stale ordinary reads. TTL and fresh routing bound the impact and preserve a current-price path. The API does not coalesce cache misses across instances. The cache outage experiment measures the load absorbed by PostgreSQL.

## Outbox behavior

Each event is a full immutable product snapshot. The worker claims pending events ordered by ID using a short `FOR UPDATE SKIP LOCKED` statement. Each claim generates a UUID and a lease expiry. Indexed and acknowledged events become processed. Failed attempts use capped exponential backoff with jitter. Lost leases are recoverable. A stale worker cannot acknowledge a replacement lease. The worker holds no database transaction during Elasticsearch I/O.

Elasticsearch strict external versions reject duplicate and older snapshots. The worker accepts the explicit version-conflict response as successful delivery. The resulting projection converges under reordering. Persistent bad events remain inspectable with attempts and last error. Outbox retention must keep every unprocessed event.

When Elasticsearch is disabled or unavailable, search returns a dependency error while PostgreSQL paths keep serving. Search orders on `price,id,_shard_doc`, uses `search_after` with a point in time, and releases the snapshot on the final page. Expiry handles abandoned cursors.

[Elasticsearch pagination reference](https://www.elastic.co/docs/reference/elasticsearch/rest-apis/paginate-search-results)

## Search rebuild

For a new seeded stack use `seed --index-seed`. To repopulate from an existing catalog, run the bounded `catalogctl enqueue-backfill` operation on the primary. Use a fresh index name for a deliberate rebuild and coordinate switching the API and indexer with a refresh and backlog verification. The bundled stack uses one configured index name and has no alias-cutover automation.

```sh
docker compose run --rm migrate /app/catalogctl enqueue-backfill
```

A production deployment needs environment-specific secrets, network controls at ingress, backups, failover orchestration, and capacity measurements. The supplied topology provides a local engineering and measurement environment.
