SELECT calls, round(total_exec_time::numeric,2) AS total_ms,
       round(mean_exec_time::numeric,3) AS mean_ms, rows, shared_blks_hit, shared_blks_read, wal_bytes, query
FROM pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database())
ORDER BY total_exec_time DESC LIMIT 20;
SELECT calls, round(mean_exec_time::numeric,3) AS mean_ms, rows, shared_blks_read, query
FROM pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) AND calls>=5
ORDER BY mean_exec_time DESC LIMIT 20;
SELECT application_name,state,sent_lsn,replay_lsn,write_lag,flush_lag,replay_lag,
       pg_wal_lsn_diff(pg_current_wal_lsn(),replay_lsn) AS lag_bytes FROM pg_stat_replication;
