package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5"
	"product-catalog/internal/config"
	"product-catalog/migrations"
)

func run(ctx context.Context) error {
	if len(os.Args) != 2 {
		return errors.New("usage: catalogctl migrate | enqueue-backfill | prune")
	}
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	conn, err := pgx.Connect(ctx, cfg.Primary)
	if err != nil {
		return err
	}
	defer conn.Close(context.Background())
	if _, err := conn.Exec(ctx, "SET statement_timeout='2min'; SET lock_timeout='10s'", pgx.QueryExecModeSimpleProtocol); err != nil {
		return err
	}
	switch os.Args[1] {
	case "migrate":
		target := 2
		if value := os.Getenv("MIGRATION_TARGET"); value != "" {
			target, err = strconv.Atoi(value)
			if err != nil {
				return err
			}
		}
		return migrations.Apply(ctx, conn, target)
	case "enqueue-backfill":
		return backfill(ctx, conn)
	case "prune":
		return prune(ctx, conn)
	default:
		return errors.New("usage: catalogctl migrate | enqueue-backfill | prune")
	}
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	ctx, cancel := context.WithTimeout(ctx, 10*time.Minute)
	defer cancel()
	if err := run(ctx); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
