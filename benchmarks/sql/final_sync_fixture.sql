\set ON_ERROR_STOP on
SET statement_timeout=0;
BEGIN;
UPDATE outbox SET processed_at=timestamptz '2026-02-02 00:00:00+00' WHERE processed_at IS NULL;
WITH changed AS (
    UPDATE products SET version=version+1,updated_at=timestamptz '2026-02-03 00:00:00+00'
    WHERE id BETWEEN 1 AND :changed
    RETURNING *
)
INSERT INTO outbox(product_id,product_version,event_type,payload,created_at)
SELECT id,version,'product.upserted',to_jsonb(changed),timestamptz '2026-02-03 00:00:00+00'
FROM changed ORDER BY id;
COMMIT;
VACUUM (ANALYZE) products;
VACUUM (ANALYZE) outbox;
