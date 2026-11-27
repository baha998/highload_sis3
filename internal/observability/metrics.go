package observability

import (
	"context"
	"net/http"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/collectors"
	"github.com/prometheus/client_golang/prometheus/promhttp"
)

type Metrics struct {
	Registry       *prometheus.Registry
	HTTP           *prometheus.CounterVec
	HTTPErrors     *prometheus.CounterVec
	HTTPLatency    *prometheus.HistogramVec
	Query          *prometheus.HistogramVec
	Acquire        *prometheus.HistogramVec
	Pool           *prometheus.GaugeVec
	Backlog        prometheus.Gauge
	Delivery       prometheus.Histogram
	Retries        prometheus.Counter
	Cache          *prometheus.CounterVec
	ReplicaLag     prometheus.Gauge
	ReplicaBytes   prometheus.Gauge
	ReplicaHealthy prometheus.Gauge
	Fallback       prometheus.Counter
}

func New() *Metrics {
	r := prometheus.NewRegistry()
	buckets := []float64{.00025, .0005, .001, .0025, .005, .01, .02, .04, .08, .15, .3, .6, 1, 2, 5}
	counter := func(name, help string, labels ...string) *prometheus.CounterVec {
		return prometheus.NewCounterVec(prometheus.CounterOpts{Name: name, Help: help}, labels)
	}
	histogram := func(name, help string, labels ...string) *prometheus.HistogramVec {
		return prometheus.NewHistogramVec(prometheus.HistogramOpts{Name: name, Help: help, Buckets: buckets}, labels)
	}
	gauge := func(name, help string) prometheus.Gauge {
		return prometheus.NewGauge(prometheus.GaugeOpts{Name: name, Help: help})
	}
	m := &Metrics{
		Registry:       r,
		HTTP:           counter("catalog_http_requests_total", "HTTP requests by matched route, method and status.", "route", "method", "status"),
		HTTPErrors:     counter("catalog_http_errors_total", "HTTP request errors.", "route", "status"),
		HTTPLatency:    histogram("catalog_http_duration_seconds", "End-to-end server request duration.", "route", "method"),
		Query:          histogram("catalog_db_query_duration_seconds", "pgx query duration by pool and outcome.", "pool", "outcome"),
		Acquire:        histogram("catalog_db_acquire_duration_seconds", "pgx pool acquisition duration.", "pool", "outcome"),
		Pool:           prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "catalog_db_pool_connections", Help: "Pool connection counts."}, []string{"pool", "state"}),
		Backlog:        gauge("catalog_outbox_pending", "Events without a successful acknowledgement."),
		Delivery:       prometheus.NewHistogram(prometheus.HistogramOpts{Name: "catalog_outbox_process_duration_seconds", Help: "One outbox processing attempt.", Buckets: buckets}),
		Retries:        prometheus.NewCounter(prometheus.CounterOpts{Name: "catalog_outbox_retries_total", Help: "Failed index attempts scheduled for retry."}),
		Cache:          counter("catalog_cache_requests_total", "Product cache reads by outcome.", "outcome"),
		ReplicaLag:     gauge("catalog_replication_lag_seconds", "Time since last replay while received WAL is outstanding."),
		ReplicaBytes:   gauge("catalog_replication_backlog_bytes", "WAL bytes received but not yet replayed."),
		ReplicaHealthy: gauge("catalog_replica_healthy", "Replica accepted for eventual reads."),
		Fallback:       prometheus.NewCounter(prometheus.CounterOpts{Name: "catalog_replica_fallback_total", Help: "Reads routed to primary due to replica health or an error."}),
	}
	r.MustRegister(m.HTTP, m.HTTPErrors, m.HTTPLatency, m.Query, m.Acquire, m.Pool, m.Backlog, m.Delivery, m.Retries, m.Cache, m.ReplicaLag, m.ReplicaBytes, m.ReplicaHealthy, m.Fallback, collectors.NewGoCollector(), collectors.NewProcessCollector(collectors.ProcessCollectorOpts{}))
	return m
}

func (m *Metrics) Handler() http.Handler {
	return promhttp.HandlerFor(m.Registry, promhttp.HandlerOpts{})
}

func (m *Metrics) ObservePool(pool *pgxpool.Pool, label string) {
	stat := pool.Stat()
	m.Pool.WithLabelValues(label, "acquired").Set(float64(stat.AcquiredConns()))
	m.Pool.WithLabelValues(label, "idle").Set(float64(stat.IdleConns()))
	m.Pool.WithLabelValues(label, "max").Set(float64(stat.MaxConns()))
	m.Pool.WithLabelValues(label, "total").Set(float64(stat.TotalConns()))
}

type Trace struct {
	Metrics *Metrics
	Pool    string
}

type traceKey int

const (
	queryStart traceKey = iota
	acquireStart
)

func (t Trace) TraceQueryStart(ctx context.Context, _ *pgx.Conn, _ pgx.TraceQueryStartData) context.Context {
	return context.WithValue(ctx, queryStart, time.Now())
}

func (t Trace) TraceQueryEnd(ctx context.Context, _ *pgx.Conn, d pgx.TraceQueryEndData) {
	observe(ctx, queryStart, t.Metrics.Query, t.Pool, d.Err)
}

func (t Trace) TraceAcquireStart(ctx context.Context, _ *pgxpool.Pool, _ pgxpool.TraceAcquireStartData) context.Context {
	return context.WithValue(ctx, acquireStart, time.Now())
}

func (t Trace) TraceAcquireEnd(ctx context.Context, _ *pgxpool.Pool, d pgxpool.TraceAcquireEndData) {
	observe(ctx, acquireStart, t.Metrics.Acquire, t.Pool, d.Err)
}

func observe(ctx context.Context, key traceKey, metric *prometheus.HistogramVec, pool string, err error) {
	if start, ok := ctx.Value(key).(time.Time); ok {
		outcome := "ok"
		if err != nil {
			outcome = "error"
		}
		metric.WithLabelValues(pool, outcome).Observe(time.Since(start).Seconds())
	}
}
