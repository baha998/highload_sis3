GO ?= go
PYTHON ?= python
PRODUCTS ?= 1000000
PROJECT ?= sis3-catalog

.PHONY: fmt vet test race up seed lab
fmt:
	gofmt -w cmd internal migrations tests
vet:
	$(GO) vet ./...
test:
	$(GO) test ./...
race:
	$(GO) test -race ./...
up:
	docker compose -p $(PROJECT) --profile bench up -d --build --wait api bench
seed:
	$(PYTHON) benchmarks/scripts/bench.py seed --project $(PROJECT) --products $(PRODUCTS)
lab:
	docker compose -p $(PROJECT) --profile bench --profile pooler --profile replica up -d --build --wait api bench pgbouncer standby
