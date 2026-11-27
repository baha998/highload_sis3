package config

import (
	"fmt"
	"os"
	"strconv"
	"time"
)

type Config struct {
	Addr, MetricsAddr, Primary, Replica, Redis, Elasticsearch, Index string
	CacheNamespace                                                   string
	PoolSize                                                         int32
	ReplicaFallback                                                  bool
	ReplicaMaxLag                                                    time.Duration
	DBTimeout, RequestTimeout, CacheTTL                              time.Duration
	MaxInFlight                                                      int
	Workers                                                          int
}

func env(name, defaultValue string) string {
	if value, ok := os.LookupEnv(name); ok {
		return value
	}
	return defaultValue
}

func Load() (Config, error) {
	c := Config{
		Addr:        env("HTTP_ADDR", ":8080"),
		MetricsAddr: env("WORKER_METRICS_ADDR", ":9091"),
		Primary:     env("PRIMARY_DATABASE_URL", "postgres://catalog:catalog@localhost:5432/catalog?sslmode=disable"),
		Replica:     os.Getenv("REPLICA_DATABASE_URL"), Redis: os.Getenv("REDIS_URL"),
		Elasticsearch: os.Getenv("ELASTICSEARCH_URL"), Index: env("ELASTICSEARCH_INDEX", "catalog-products-v1"),
		CacheNamespace: env("CACHE_KEY_NAMESPACE", "catalog"),
	}
	var err error
	c.ReplicaFallback, err = strconv.ParseBool(env("REPLICA_FALLBACK", "true"))
	if err != nil {
		return c, fmt.Errorf("REPLICA_FALLBACK: %w", err)
	}
	for _, setting := range []struct {
		name, defaultValue string
		target             *time.Duration
	}{
		{"DB_TIMEOUT", "800ms", &c.DBTimeout}, {"REQUEST_TIMEOUT", "3s", &c.RequestTimeout},
		{"REPLICA_MAX_LAG", "2s", &c.ReplicaMaxLag}, {"CACHE_TTL", "30s", &c.CacheTTL},
	} {
		d, err := time.ParseDuration(env(setting.name, setting.defaultValue))
		if err != nil || d <= 0 {
			return c, fmt.Errorf("%s must be a positive duration", setting.name)
		}
		*setting.target = d
	}
	var poolSize int
	for _, setting := range []struct {
		name, defaultValue string
		max                int
		target             *int
	}{
		{"DB_POOL_SIZE", "20", 1000, &poolSize}, {"MAX_IN_FLIGHT", "512", 50000, &c.MaxInFlight}, {"INDEXER_WORKERS", "4", 64, &c.Workers},
	} {
		n, err := strconv.Atoi(env(setting.name, setting.defaultValue))
		if err != nil || n < 1 || n > setting.max {
			return c, fmt.Errorf("%s must be between 1 and %d", setting.name, setting.max)
		}
		*setting.target = n
	}
	c.PoolSize = int32(poolSize)
	if c.Primary == "" || c.CacheTTL > time.Hour || c.RequestTimeout > time.Minute {
		return c, fmt.Errorf("primary URL is required, cache TTL must be at most one hour and request timeout at most one minute")
	}
	return c, nil
}
