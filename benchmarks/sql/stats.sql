SELECT current_database(), version(), pg_database_size(current_database()) AS database_bytes;
SELECT relname, n_live_tup, n_dead_tup, n_tup_upd, n_tup_hot_upd,
       round(100.0*n_tup_hot_upd/nullif(n_tup_upd,0),2) AS hot_pct,
       pg_relation_size(relid) AS heap_bytes, pg_indexes_size(relid) AS index_bytes,
       pg_total_relation_size(relid) AS total_bytes
FROM pg_stat_user_tables ORDER BY schemaname,relname;
SELECT count(*) AS products FROM products;
SELECT count(*) AS categories FROM categories;
SELECT count(*) AS brands FROM brands;
SELECT count(*) AS outbox_rows, count(*) FILTER (WHERE processed_at IS NULL) AS pending FROM outbox;
SELECT schemaname,relname,indexrelname,idx_scan,pg_relation_size(indexrelid) AS bytes FROM pg_stat_user_indexes ORDER BY 1,2,3;
SELECT pg_current_wal_insert_lsn(), wal_records,wal_fpi,wal_bytes FROM pg_stat_wal;
