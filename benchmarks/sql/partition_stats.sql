SELECT count(*) AS events,
       count(*) FILTER (WHERE created_at<'2026-01-05 00:00:00+00') AS expired,
       count(*) FILTER (WHERE created_at<'2026-01-05 00:00:00+00' AND processed_at IS NULL) AS expired_pending
FROM outbox_lab.events;
SELECT count(*) FILTER (WHERE c.relkind='r') AS physical_tables,
       coalesce(sum(pg_total_relation_size(c.oid)) FILTER (WHERE c.relkind='r'),0) AS total_bytes,
       coalesce(sum(pg_indexes_size(c.oid)) FILTER (WHERE c.relkind='r'),0) AS index_bytes,
       coalesce(sum(s.n_dead_tup),0) AS dead_tuples
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
LEFT JOIN pg_stat_user_tables s ON s.relid=c.oid
WHERE n.nspname='outbox_lab' AND c.relname LIKE 'events%';
