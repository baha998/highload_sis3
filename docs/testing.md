# Testing

The default Go suite runs pure-Go unit and HTTP handler tests. The integration package creates uniquely named test databases from the configured PostgreSQL cluster and tears down those databases. Use the disposable Compose cluster with the expected privileges.

```sh
docker compose --profile replica --profile pooler up -d --build --wait api standby pgbouncer
export TEST_DATABASE_URL='postgres://catalog:catalog@127.0.0.1:55432/catalog?sslmode=disable'
export TEST_REPLICA_URL='postgres://catalog:catalog@127.0.0.1:55433/catalog?sslmode=disable'
export TEST_PGBOUNCER_URL='postgres://catalog:catalog@127.0.0.1:56432/catalog?sslmode=disable'
go test -count=1 -v ./tests/integration
go test -race -count=1 ./...
```

In PowerShell use `$env:TEST_DATABASE_URL = '...'` and the same form for the other two variables. The replica test pauses replay briefly and resumes it during cleanup. Run it in the catalog lab without other workloads. The PgBouncer test inserts unique fixture rows and deletes only those rows.

When search is enabled and the dataset is seeded, run the live HTTP verification.

```sh
python benchmarks/scripts/smoke.py --search
```

The smoke script creates disposable products with unique SKUs. It verifies product and version paging behavior through the live API. With search enabled it waits for the asynchronous event projection. Use the Go integration tests to verify database rollback and concurrent writes.
