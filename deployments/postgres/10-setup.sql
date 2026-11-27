CREATE EXTENSION pg_stat_statements;
CREATE ROLE replicator WITH LOGIN REPLICATION PASSWORD 'catalog-replication';
ALTER ROLE catalog SET statement_timeout = '2s';
ALTER ROLE catalog SET lock_timeout = '1s';
ALTER ROLE catalog SET idle_in_transaction_session_timeout = '5s';
