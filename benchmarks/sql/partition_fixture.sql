\set ON_ERROR_STOP on
SET statement_timeout=0;
SET lock_timeout='10s';
SET TIME ZONE 'UTC';
\if :partitioned
CREATE TABLE outbox_lab.events (
    LIKE outbox INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING IDENTITY,
    PRIMARY KEY (id,created_at),
    UNIQUE (product_id,product_version,created_at),
    FOREIGN KEY (product_id) REFERENCES products(id)
) PARTITION BY RANGE (created_at);
SELECT outbox_lab.ensure_partitions('2025-11-24','2026-02-10',:'grain');
\else
CREATE TABLE outbox_lab.events (
    LIKE outbox INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING IDENTITY,
    PRIMARY KEY (id),
    UNIQUE (product_id,product_version),
    FOREIGN KEY (product_id) REFERENCES products(id)
);
\endif
CREATE INDEX events_pending ON outbox_lab.events(id,created_at) WHERE processed_at IS NULL;
INSERT INTO outbox_lab.events(id,product_id,product_version,event_type,payload,created_at,processed_at)
OVERRIDING SYSTEM VALUE
SELECT id,product_id,product_version,event_type,payload,created_at,
       CASE WHEN created_at < '2026-01-05 00:00:00+00' THEN '2026-02-02 00:00:00+00' ELSE processed_at END
FROM outbox;
SELECT setval(pg_get_serial_sequence('outbox_lab.events','id'),coalesce(max(id),1),max(id) IS NOT NULL) FROM outbox_lab.events;
VACUUM (ANALYZE) outbox_lab.events;
