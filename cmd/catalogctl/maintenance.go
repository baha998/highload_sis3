package main

import (
	"context"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
)

func backfill(ctx context.Context, conn *pgx.Conn) error {
	var upper, cursor, total int64
	if err := conn.QueryRow(ctx, "SELECT coalesce(max(id),0) FROM products").Scan(&upper); err != nil {
		return err
	}
	for cursor < upper {
		var affected int64
		err := conn.QueryRow(ctx, `WITH batch AS (
			SELECT * FROM products WHERE id>$1 AND id<=$2 ORDER BY id LIMIT 1000
		), queued AS (
			INSERT INTO outbox(product_id,product_version,event_type,payload)
			SELECT id,version,'product.upserted',to_jsonb(batch) FROM batch
			ON CONFLICT(product_id,product_version) DO UPDATE SET
				processed_at=NULL, available_at='-infinity', attempts=0, last_error=NULL
			WHERE outbox.processed_at IS NOT NULL
			RETURNING 1
		)
		SELECT coalesce(max(id),$2),(SELECT count(*) FROM queued) FROM batch`, cursor, upper).Scan(&cursor, &affected)
		if err != nil {
			return err
		}
		total += affected
	}
	fmt.Printf("Queued %d snapshots for indexing\n", total)
	return nil
}

func prune(ctx context.Context, conn *pgx.Conn) error {
	cutoff := time.Now().UTC().Add(-28 * 24 * time.Hour)
	var total int64
	for {
		tag, err := conn.Exec(ctx, `WITH batch AS (
			SELECT id FROM outbox WHERE processed_at IS NOT NULL AND created_at<$1
			ORDER BY id LIMIT 1000 FOR UPDATE SKIP LOCKED
		)
		DELETE FROM outbox USING batch WHERE outbox.id=batch.id`, cutoff)
		if err != nil {
			return err
		}
		total += tag.RowsAffected()
		if tag.RowsAffected() == 0 {
			break
		}
	}
	fmt.Printf("Pruned %d processed outbox rows\n", total)
	return nil
}
