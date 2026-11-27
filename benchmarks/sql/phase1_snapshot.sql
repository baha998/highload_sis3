SET statement_timeout=0;
SELECT json_build_object(
  'database_bytes',pg_database_size(current_database()),
  'relations',(SELECT json_agg(t ORDER BY name) FROM (
    SELECT relname AS name, pg_relation_size(relid) AS heap_bytes,
           pg_table_size(relid) AS table_bytes, pg_indexes_size(relid) AS index_bytes,
           pg_total_relation_size(relid) AS total_bytes,
           n_tup_ins,n_tup_upd,n_tup_hot_upd,n_dead_tup
    FROM pg_stat_user_tables WHERE schemaname='public'
  ) t),
  'indexes',(SELECT json_agg(i ORDER BY name) FROM (
    SELECT indexrelname AS name, relname AS relation, idx_scan,idx_tup_read,idx_tup_fetch,
           pg_relation_size(pg_stat_user_indexes.indexrelid) AS bytes,pg_get_indexdef(pg_stat_user_indexes.indexrelid) AS definition,
           indisprimary AS primary,indisunique AS unique
    FROM pg_stat_user_indexes JOIN pg_index x ON x.indexrelid=pg_stat_user_indexes.indexrelid WHERE schemaname='public'
  ) i),
  'pages',(SELECT json_agg(p ORDER BY name) FROM (
    SELECT relname AS name, relpages,relallvisible,reltuples
    FROM pg_class WHERE oid IN (SELECT relid FROM pg_stat_user_tables)
  ) p)
);
