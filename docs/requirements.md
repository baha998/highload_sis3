# Requirements and implementation plan

The catalog supports product lookup, category tree and listing, text and attribute search, product creation, compare-and-set updates, and asynchronous indexing. Authentication, cart, checkout, payments, reviews and recommendations are outside the assignment.

| Target | Design input |
|---|---|
| Products | 1,000,000 |
| Peak reads | 10,000 requests/s |
| Writes | 20 requests/s |
| Read mix | 60% lookup, 25% category, 15% filtered search |
| End-to-end p99 | Below 80 ms |
| Availability | 99.95% |

All numbers are targets. PostgreSQL traffic depends on Redis hits and which requests Elasticsearch serves. Writes and fresh product reads use the primary. The API can serve regular catalog reads when Elasticsearch is unavailable.

| Phase | Deliverable |
|---|---|
| 0 | Course mapping, requirements and repository rules |
| 1–2 | Schema, seed, Go service, API and database tests |
| 3–4 | Baseline, index variants, plans and SQL harness |
| 5–7 | Outbox leases, partition and cleanup scenarios, pooling and replication |
| 8–9 | Redis, Elasticsearch, observability, CI and documentation |
| 10 | Smoke verification and recorded measurement status |

See the [engineering report](REPORT.md) for verification and remaining measurement work.
