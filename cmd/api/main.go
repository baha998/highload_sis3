package main

import (
	"context"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"product-catalog/internal/cache"
	"product-catalog/internal/catalog"
	"product-catalog/internal/config"
	"product-catalog/internal/httpapi"
	"product-catalog/internal/observability"
	"product-catalog/internal/search"
	"product-catalog/internal/storage/postgres"
)

func run(ctx context.Context, log *slog.Logger) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	m := observability.New()
	primary, err := postgres.OpenPool(ctx, cfg.Primary, "primary", cfg.PoolSize, m)
	if err != nil {
		return err
	}
	defer primary.Close()
	var replica *pgxpool.Pool
	if cfg.Replica != "" {
		replica, err = postgres.OpenPool(ctx, cfg.Replica, "replica", cfg.PoolSize, m)
		if err != nil {
			return err
		}
		defer replica.Close()
	}
	repo := postgres.New(primary, replica, cfg.DBTimeout, cfg.ReplicaFallback, m)
	var cards catalog.Cache
	if cfg.Redis != "" {
		client, err := cache.Open(cfg.Redis, cfg.CacheNamespace, cfg.CacheTTL, m)
		if err != nil {
			return err
		}
		defer client.Close()
		cards = client
	}
	var searcher catalog.Searcher
	if cfg.Elasticsearch != "" {
		backend, err := search.Open(cfg.Elasticsearch, cfg.Index)
		if err != nil {
			return err
		}
		searcher = backend
	}
	monitorCtx, stopMonitor := context.WithCancel(ctx)
	done := make(chan struct{})
	defer func() { stopMonitor(); <-done }()
	go func() {
		defer close(done)
		ticker := time.NewTicker(time.Second)
		defer ticker.Stop()
		previouslyHealthy := true
		for {
			repo.SamplePools()
			err := repo.ProbeReplica(monitorCtx, cfg.ReplicaMaxLag)
			if err != nil && previouslyHealthy && monitorCtx.Err() == nil {
				log.Warn("replica unavailable", "error", err)
			}
			previouslyHealthy = err == nil
			select {
			case <-monitorCtx.Done():
				return
			case <-ticker.C:
			}
		}
	}()
	handler := httpapi.New(catalog.New(repo, cards, searcher), repo.Ping, log, m, cfg.RequestTimeout, cfg.MaxInFlight)
	log.Info("catalog API listening", "addr", cfg.Addr)
	return httpapi.Serve(ctx, cfg.Addr, handler, cfg.RequestTimeout)
}

func main() {
	log := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, log); err != nil {
		log.Error("API stopped", "error", err)
		os.Exit(1)
	}
}
