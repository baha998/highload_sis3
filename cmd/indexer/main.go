package main

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
	"time"

	"product-catalog/internal/config"
	"product-catalog/internal/httpapi"
	"product-catalog/internal/observability"
	"product-catalog/internal/outbox"
	"product-catalog/internal/search"
	"product-catalog/internal/storage/postgres"
)

func run(ctx context.Context, log *slog.Logger) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	if cfg.Elasticsearch == "" {
		return errors.New("ELASTICSEARCH_URL is required")
	}
	elastic, err := search.Open(cfg.Elasticsearch, cfg.Index)
	if err != nil {
		return err
	}
	m := observability.New()
	primary, err := postgres.OpenPool(ctx, cfg.Primary, "primary", cfg.PoolSize, m)
	if err != nil {
		return err
	}
	defer primary.Close()
	repo := postgres.New(primary, nil, cfg.DBTimeout, false, m)
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	serve := make(chan error, 1)
	go func() { serve <- httpapi.Serve(ctx, cfg.MetricsAddr, m.Handler(), 2*time.Second) }()
	done := make(chan struct{})
	go func() {
		defer close(done)
		ticker := time.NewTicker(10 * time.Second)
		defer ticker.Stop()
		for {
			repo.SamplePools()
			if err := repo.SampleBacklog(ctx); err != nil && ctx.Err() == nil {
				log.Warn("sample outbox backlog", "error", err)
			}
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
			}
		}
	}()
	workerDone := make(chan struct{})
	go func() {
		defer close(workerDone)
		ticker := time.NewTicker(2 * time.Second)
		defer ticker.Stop()
		for ctx.Err() == nil {
			if err := elastic.Ensure(ctx); err == nil {
				log.Info("indexer running", "workers", cfg.Workers)
				outbox.Worker{Queue: repo, Sink: elastic, Logger: log, Metrics: m, Concurrency: cfg.Workers}.Run(ctx)
				return
			} else {
				log.Warn("Elasticsearch initialization failed", "error", err)
			}
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
			}
		}
	}()
	err = <-serve
	cancel()
	<-workerDone
	<-done
	return err
}

func main() {
	log := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, log); err != nil {
		log.Error("indexer stopped", "error", err)
		os.Exit(1)
	}
}
