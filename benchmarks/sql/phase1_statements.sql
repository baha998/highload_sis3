SELECT coalesce(json_agg(s ORDER BY total_exec_time DESC),'[]')
FROM (
    SELECT queryid,query,calls,rows,total_exec_time,mean_exec_time,max_exec_time,
           shared_blks_hit,shared_blks_read,shared_blk_read_time,
           temp_blks_read,temp_blks_written,wal_records,wal_fpi,wal_bytes
    FROM pg_stat_statements
    WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database())
      AND query NOT ILIKE '%pg_stat_%'
      AND query NOT ILIKE 'SET %'
) s;
