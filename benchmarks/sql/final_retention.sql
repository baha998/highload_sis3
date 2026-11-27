\set ON_ERROR_STOP on
SET statement_timeout=0;
SET lock_timeout='15s';
SELECT clock_timestamp() AS started, pg_current_wal_insert_lsn() AS start_lsn \gset
BEGIN;
\if :is_delete
WITH removed AS (
    DELETE FROM outbox_lab.events
    WHERE created_at<'2026-01-05 00:00:00+00' AND processed_at IS NOT NULL
    RETURNING 1
)
SELECT count(*) AS rows_removed, 0 AS partitions_removed, 0 AS rejected FROM removed \gset
\else
WITH removed AS MATERIALIZED (
    SELECT outbox_lab.drop_expired(name,'2026-01-05 00:00:00+00') AS dropped
    FROM outbox_lab.bounds WHERE upper_bound<='2026-01-05 00:00:00+00' ORDER BY upper_bound
)
SELECT (:eligible)::bigint AS rows_removed, count(*) FILTER(WHERE dropped) AS partitions_removed,
       count(*) FILTER(WHERE NOT dropped) AS rejected FROM removed \gset
\endif
COMMIT;
SELECT clock_timestamp() AS finished, pg_current_wal_insert_lsn() AS end_lsn \gset
SELECT pg_stat_force_next_flush() \gset
SELECT json_build_object(
    'start_epoch',extract(epoch FROM :'started'::timestamptz),
    'end_epoch',extract(epoch FROM :'finished'::timestamptz),
    'seconds',extract(epoch FROM :'finished'::timestamptz-:'started'::timestamptz),
    'window_cluster_wal_bytes',pg_wal_lsn_diff(:'end_lsn',:'start_lsn'),
    'rows_removed',:rows_removed,'partitions_removed',:partitions_removed,'rejected',:rejected,
    'remaining_expired',(SELECT count(*) FROM outbox_lab.events WHERE created_at<'2026-01-05 00:00:00+00'),
    'total_bytes_after',coalesce(sum(pg_total_relation_size(c.oid)),0),
    'estimated_dead_tuples',coalesce(sum(s.n_dead_tup),0)
)
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
LEFT JOIN pg_stat_user_tables s ON s.relid=c.oid
WHERE n.nspname='outbox_lab' AND c.relname LIKE 'events%' AND c.relkind='r';
