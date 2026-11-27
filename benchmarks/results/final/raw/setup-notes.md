# Recovered setup failures

- The first compact SQL attempt was rejected before measurement because seven PgBouncer sessions were still connected to the seeded template database. PostgreSQL requires the source to have no other connected sessions to clone it. The retry stopped the dedicated PgBouncer instance after completing pooling.
- The first primary and replica API attempts timed out before k6 could start. The default two-second role timeout applied to the 500,000-row database clone. The retry used PostgreSQL file-copy clones with a 120-second setup-only statement timeout. Timed queries kept the original application and PostgreSQL settings.
- The directories ending in `setup-attempt` contain the metadata from the failed attempts. They provide no latency or throughput samples.
- The PostgreSQL integration correctness check completed against the isolated project and is preserved in `correctness.log`.
- The first finite flag run failed before measurement. Both Docker Compose and pgbench use `-T`. The runner was fixed to replace only pgbench's duration flag. The retry retained the original valid full scans and reran only the finite flag and watermark cases.
- The existing standby missed a required WAL segment while stopped for the isolated SQL phase. The API correctly refused to count it as healthy. The retry used a fresh base backup in a new named standby volume and preserved the old volume. The failed startup emitted no k6 measurements. See [the WAL gap log](replica-wal-gap.log).
