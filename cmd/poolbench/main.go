// poolbench measures only the database connection path for a single lookup.
package main

import (
	"context"
	"encoding/csv"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"math/rand"
	"os"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"product-catalog/internal/storage/postgres"
)

type sample struct {
	total, acquire time.Duration
	err            bool
}

func run() error {
	mode := flag.String("mode", "direct", "new, direct, or bouncer")
	dsn := flag.String("dsn", os.Getenv("POOLBENCH_DSN"), "PostgreSQL DSN")
	clients := flag.Int("clients", 40, "load workers")
	size := flag.Int("pool", 20, "application pool limit")
	products := flag.Int64("products", 1000000, "seeded product count")
	duration := flag.Duration("duration", 120*time.Second, "run duration")
	rate := flag.Int("rate", 0, "fixed arrivals per second; zero uses closed-loop load")
	output := flag.String("out", "pool-samples.csv", "raw CSV output")
	flag.Parse()
	if *clients < 1 || *size < 1 || *products < 2 || *duration <= 0 || *rate < 0 || *rate > 1000000 || *dsn == "" {
		return errors.New("invalid benchmark options")
	}
	if *mode != "new" && *mode != "direct" && *mode != "bouncer" {
		return errors.New("unknown connection mode")
	}
	cfg, err := pgx.ParseConfig(*dsn)
	if err != nil {
		return err
	}
	cfg.DefaultQueryExecMode = pgx.QueryExecModeExec
	var pool *pgxpool.Pool
	if *mode != "new" {
		pool, err = postgres.OpenPool(context.Background(), *dsn, "bench", int32(*size), nil)
		if err != nil {
			return err
		}
		defer pool.Close()
	}
	const query = "SELECT id,price,title FROM products WHERE id=$1"
	operation := func(id int64) sample {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		start := time.Now()
		var found, price int64
		var title string
		var acquire time.Duration
		var err error
		if pool != nil {
			conn, e := pool.Acquire(ctx)
			acquire = time.Since(start)
			err = e
			if err == nil {
				err = conn.QueryRow(ctx, query, id).Scan(&found, &price, &title)
				conn.Release()
			}
		} else {
			conn, e := pgx.ConnectConfig(ctx, cfg.Copy())
			acquire = time.Since(start)
			err = e
			if err == nil {
				err = conn.QueryRow(ctx, query, id).Scan(&found, &price, &title)
				closeCtx, closeCancel := context.WithTimeout(context.Background(), time.Second)
				_ = conn.Close(closeCtx)
				closeCancel()
			}
		}
		return sample{time.Since(start), acquire, err != nil}
	}
	file, err := os.Create(*output)
	if err != nil {
		return err
	}
	defer file.Close()
	w := csv.NewWriter(file)
	_ = w.Write([]string{"latency_us", "acquire_us", "error"})
	queue := make(chan struct{})
	samples := make(chan sample, 8192)
	var dropped atomic.Int64
	var workers sync.WaitGroup
	start := time.Now()
	deadline := start.Add(*duration)
	for worker := range *clients {
		workers.Go(func() {
			random := rand.New(rand.NewSource(9917 + int64(worker)))
			zipf := rand.NewZipf(random, 1.15, 1, uint64(*products-1))
			for time.Now().Before(deadline) {
				if *rate > 0 {
					if _, ok := <-queue; !ok {
						return
					}
				}
				samples <- operation(int64(zipf.Uint64()) + 1)
			}
		})
	}
	go func() {
		if *rate > 0 {
			for i := int64(0); ; i++ {
				at := start.Add(time.Duration(i * int64(time.Second) / int64(*rate)))
				if !at.Before(deadline) {
					break
				}
				if delay := time.Until(at); delay > 0 {
					time.Sleep(delay)
				}
				select {
				case queue <- struct{}{}:
				default:
					dropped.Add(1)
				}
			}
		}
		close(queue)
		workers.Wait()
		close(samples)
	}()
	var count, failures int64
	for item := range samples {
		count++
		if item.err {
			failures++
		}
		_ = w.Write([]string{strconv.FormatInt(item.total.Microseconds(), 10), strconv.FormatInt(item.acquire.Microseconds(), 10), strconv.FormatBool(item.err)})
	}
	w.Flush()
	if err := w.Error(); err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{"mode": *mode, "elapsed_seconds": time.Since(start).Seconds(), "completed": count, "errors": failures, "dropped": dropped.Load()})
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
