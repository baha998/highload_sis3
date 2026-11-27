package migrations

import (
	"context"
	"embed"
	"fmt"
	"io/fs"
	"strconv"
	"strings"

	"github.com/jackc/pgx/v5"
)

//go:embed *.sql
var files embed.FS

// Apply serializes migration runners. Use a direct primary connection.
func Apply(ctx context.Context, conn *pgx.Conn, target int) error {
	return pgx.BeginFunc(ctx, conn, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(183578305)"); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, "CREATE TABLE IF NOT EXISTS schema_migrations (version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"); err != nil {
			return err
		}
		names, err := fs.Glob(files, "*.sql")
		if err != nil {
			return err
		}
		if target < 1 || target > len(names) {
			return fmt.Errorf("migration target must be between 1 and %d", len(names))
		}
		var current int
		if err := tx.QueryRow(ctx, "SELECT coalesce(max(version),0) FROM schema_migrations").Scan(&current); err != nil {
			return err
		}
		if current > target {
			return fmt.Errorf("database is already beyond migration %d; use a fresh database", target)
		}
		for _, name := range names {
			prefix, _, _ := strings.Cut(name, "_")
			version, err := strconv.Atoi(prefix)
			if err != nil {
				return err
			}
			if version <= current || version > target {
				continue
			}
			sql, err := files.ReadFile(name)
			if err != nil {
				return err
			}
			if _, err := tx.Exec(ctx, string(sql), pgx.QueryExecModeSimpleProtocol); err != nil {
				return fmt.Errorf("%s: %w", name, err)
			}
			if _, err := tx.Exec(ctx, "INSERT INTO schema_migrations(version) VALUES ($1)", version); err != nil {
				return err
			}
		}
		return nil
	})
}
