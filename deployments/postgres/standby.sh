#!/bin/sh
set -eu
export PGPASSWORD=catalog-replication
if [ ! -s "$PGDATA/PG_VERSION" ]; then
    stage="$(mktemp -d /var/lib/postgresql/catalog/data-copy.XXXXXX)"
    trap 'rm -rf "$stage"' EXIT
    chown postgres:postgres "$stage"
    gosu postgres pg_basebackup -h primary -U replicator -D "$stage" -X stream
    touch "$stage/standby.signal"
    mv -T "$stage" "$PGDATA"
fi
printf '%s\n' 'primary:5432:replication:replicator:catalog-replication' > "$PGDATA/replication.pass"
chmod 0600 "$PGDATA/replication.pass"
chown -R postgres:postgres "$PGDATA"
exec gosu postgres postgres -c hot_standby=on -c max_connections=120 -c timezone=UTC -c shared_preload_libraries=pg_stat_statements \
    -c "primary_conninfo=host=primary port=5432 user=replicator application_name=catalog_standby passfile=$PGDATA/replication.pass"
