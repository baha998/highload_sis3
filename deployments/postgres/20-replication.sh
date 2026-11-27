#!/bin/sh
printf '\nhost replication replicator all scram-sha-256\n' >> "$PGDATA/pg_hba.conf"
