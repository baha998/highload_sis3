package postgres

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"

	"product-catalog/internal/catalog"
	"product-catalog/internal/observability"
)

const productColumns = "id, sku, title, description, price, category_id, brand_id, attributes, images, in_stock, version, created_at, updated_at"

type Repository struct {
	primary, replica *pgxpool.Pool
	timeout          time.Duration
	fallback         bool
	healthy          atomic.Bool
	metrics          *observability.Metrics
}

func OpenPool(ctx context.Context, uri, label string, size int32, metrics *observability.Metrics) (*pgxpool.Pool, error) {
	conf, err := pgxpool.ParseConfig(uri)
	if err != nil {
		return nil, err
	}
	conf.MaxConns = size
	conf.ConnConfig.DefaultQueryExecMode = pgx.QueryExecModeExec
	conf.ConnConfig.ConnectTimeout = 2 * time.Second
	conf.MaxConnLifetimeJitter = time.Minute
	if metrics != nil {
		conf.ConnConfig.Tracer = observability.Trace{Metrics: metrics, Pool: label}
	}
	return pgxpool.NewWithConfig(ctx, conf)
}

func New(primary, replica *pgxpool.Pool, timeout time.Duration, fallback bool, metrics *observability.Metrics) *Repository {
	return &Repository{primary: primary, replica: replica, timeout: timeout, fallback: fallback, metrics: metrics}
}

func (r *Repository) Ping(ctx context.Context) error {
	ctx, cancel := context.WithTimeout(ctx, r.timeout)
	defer cancel()
	return r.primary.Ping(ctx)
}

// ProbeReplica checks that streaming is active and uses replay age only while WAL is behind.
func (r *Repository) ProbeReplica(ctx context.Context, maxLag time.Duration) error {
	if r.replica == nil {
		return nil
	}
	ctx, cancel := context.WithTimeout(ctx, r.timeout)
	defer cancel()
	var streaming bool
	var receivedBytes int64
	var age float64
	err := r.replica.QueryRow(ctx, `SELECT pg_is_in_recovery() AND EXISTS (
		SELECT 1 FROM pg_stat_wal_receiver WHERE status='streaming'),
		coalesce(pg_wal_lsn_diff(pg_last_wal_receive_lsn(),pg_last_wal_replay_lsn()),0)::bigint,
		coalesce(greatest(extract(epoch from clock_timestamp()-pg_last_xact_replay_timestamp()),0),0)::float8`).Scan(&streaming, &receivedBytes, &age)
	if receivedBytes <= 0 {
		age = 0
	}
	healthy := err == nil && streaming && age <= maxLag.Seconds()
	r.healthy.Store(healthy)
	if r.metrics != nil {
		r.metrics.ReplicaLag.Set(age)
		r.metrics.ReplicaBytes.Set(float64(receivedBytes))
		if healthy {
			r.metrics.ReplicaHealthy.Set(1)
		} else {
			r.metrics.ReplicaHealthy.Set(0)
		}
	}
	if err != nil {
		return err
	}
	if !healthy {
		return fmt.Errorf("%w: replica not streaming or behind", catalog.ErrUnavailable)
	}
	return nil
}

func (r *Repository) SamplePools() {
	if r.metrics != nil {
		r.metrics.ObservePool(r.primary, "primary")
		if r.replica != nil {
			r.metrics.ObservePool(r.replica, "replica")
		}
	}
}

func read[T any](ctx context.Context, r *Repository, fresh bool, fn func(context.Context, *pgxpool.Pool) (T, error)) (T, error) {
	run := func(pool *pgxpool.Pool) (T, error) {
		query, cancel := context.WithTimeout(ctx, r.timeout)
		defer cancel()
		return fn(query, pool)
	}
	if fresh || r.replica == nil {
		return run(r.primary)
	}
	if r.healthy.Load() {
		value, err := run(r.replica)
		if err == nil || errors.Is(err, catalog.ErrNotFound) {
			return value, err
		}
		if !r.fallback || ctx.Err() != nil {
			return value, err
		}
	} else if !r.fallback {
		var zero T
		return zero, catalog.ErrUnavailable
	}
	if r.metrics != nil {
		r.metrics.Fallback.Inc()
	}
	return run(r.primary)
}

func scanProduct(row pgx.Row) (catalog.Product, error) {
	var p catalog.Product
	err := row.Scan(&p.ID, &p.SKU, &p.Title, &p.Description, &p.Price, &p.CategoryID, &p.BrandID, &p.Attributes, &p.Images, &p.InStock, &p.Version, &p.CreatedAt, &p.UpdatedAt)
	if err == nil {
		p.CreatedAt = p.CreatedAt.UTC()
		p.UpdatedAt = p.UpdatedAt.UTC()
	}
	return p, err
}

func (r *Repository) Get(ctx context.Context, id int64, fresh bool) (catalog.Product, error) {
	return read(ctx, r, fresh, func(ctx context.Context, pool *pgxpool.Pool) (catalog.Product, error) {
		p, err := scanProduct(pool.QueryRow(ctx, "SELECT "+productColumns+" FROM products WHERE id=$1", id))
		if errors.Is(err, pgx.ErrNoRows) {
			err = catalog.ErrNotFound
		}
		return p, err
	})
}

func (r *Repository) Categories(ctx context.Context) ([]catalog.Category, error) {
	return read(ctx, r, false, func(ctx context.Context, pool *pgxpool.Pool) ([]catalog.Category, error) {
		rows, err := pool.Query(ctx, "SELECT id,parent_id,name FROM categories ORDER BY id")
		if err != nil {
			return nil, err
		}
		return pgx.CollectRows(rows, func(row pgx.CollectableRow) (catalog.Category, error) {
			var c catalog.Category
			err := row.Scan(&c.ID, &c.ParentID, &c.Name)
			return c, err
		})
	})
}

func (r *Repository) List(ctx context.Context, f catalog.Filter, after *catalog.Position) ([]catalog.Product, error) {
	var sql strings.Builder
	sql.WriteString("SELECT " + productColumns + " FROM products WHERE category_id=$1")
	args := []any{f.CategoryID}
	param := func(v any) string {
		args = append(args, v)
		return "$" + strconv.Itoa(len(args))
	}
	if f.BrandID > 0 {
		sql.WriteString(" AND brand_id=" + param(f.BrandID))
	}
	if f.MinPrice != nil {
		sql.WriteString(" AND price>=" + param(*f.MinPrice))
	}
	if f.MaxPrice != nil {
		sql.WriteString(" AND price<=" + param(*f.MaxPrice))
	}
	if f.InStock != nil {
		if *f.InStock {
			sql.WriteString(" AND in_stock")
		} else {
			sql.WriteString(" AND NOT in_stock")
		}
	}
	direction, comparison := "ASC", ">"
	if f.Desc {
		direction, comparison = "DESC", "<"
	}
	if after != nil {
		sql.WriteString(" AND (price,id)" + comparison + "(" + param(after.Price) + "," + param(after.ID) + ")")
	}
	sql.WriteString(" ORDER BY price " + direction + ",id " + direction + " LIMIT " + param(f.Limit+1))
	return read(ctx, r, false, func(ctx context.Context, pool *pgxpool.Pool) ([]catalog.Product, error) {
		rows, err := pool.Query(ctx, sql.String(), args...)
		if err != nil {
			return nil, err
		}
		items, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (catalog.Product, error) { return scanProduct(row) })
		if err != nil {
			return nil, err
		}
		if len(items) == 0 {
			var exists bool
			err = pool.QueryRow(ctx, "SELECT EXISTS (SELECT 1 FROM categories WHERE id=$1)", f.CategoryID).Scan(&exists)
			if err == nil && !exists {
				err = catalog.ErrNotFound
			}
			if err != nil {
				return nil, err
			}
		}
		return items, nil
	})
}

func (r *Repository) Create(ctx context.Context, f catalog.Fields) (catalog.Product, error) {
	return r.write(ctx, `INSERT INTO products(sku,title,description,price,category_id,brand_id,attributes,images,in_stock)
		VALUES($1,$2,$3,$4,$5,$6,$7::jsonb,$8::text[],$9) RETURNING `+productColumns, fieldsArgs(f)...)
}

func (r *Repository) Update(ctx context.Context, id, version int64, f catalog.Fields) (catalog.Product, error) {
	return r.write(ctx, `UPDATE products SET sku=$1,title=$2,description=$3,price=$4,category_id=$5,brand_id=$6,
		attributes=$7::jsonb,images=$8::text[],in_stock=$9,version=version+1,updated_at=statement_timestamp()
		WHERE id=$10 AND version=$11 RETURNING `+productColumns, append(fieldsArgs(f), id, version)...)
}

func fieldsArgs(f catalog.Fields) []any {
	attributes, _ := json.Marshal(f.Attributes)
	return []any{f.SKU, f.Title, f.Description, f.Price, f.CategoryID, f.BrandID, string(attributes), f.Images, f.InStock}
}

func (r *Repository) write(ctx context.Context, sql string, args ...any) (catalog.Product, error) {
	ctx, cancel := context.WithTimeout(ctx, r.timeout)
	defer cancel()
	var p catalog.Product
	err := pgx.BeginFunc(ctx, r.primary, func(tx pgx.Tx) error {
		var err error
		p, err = scanProduct(tx.QueryRow(ctx, sql, args...))
		if errors.Is(err, pgx.ErrNoRows) {
			return catalog.ErrConflict
		}
		if err != nil {
			return err
		}
		payload, err := json.Marshal(p)
		if err != nil {
			return err
		}
		_, err = tx.Exec(ctx, `INSERT INTO outbox(product_id,product_version,event_type,payload)
			VALUES($1,$2,'product.upserted',$3::jsonb)`, p.ID, p.Version, string(payload))
		return err
	})
	if err != nil {
		var pgErr *pgconn.PgError
		if errors.As(err, &pgErr) {
			switch pgErr.ConstraintName {
			case "products_sku_key":
				return catalog.Product{}, fmt.Errorf("%w: SKU already exists", catalog.ErrConflict)
			case "products_category_id_fkey", "products_brand_id_fkey":
				return catalog.Product{}, fmt.Errorf("%w: category or brand does not exist", catalog.ErrInvalid)
			}
		}
		return catalog.Product{}, err
	}
	return p, nil
}
