# Phase 1 environment

The benchmark ran on 27 November 2026 in the dedicated `sis3-phase1` Docker Compose project. Only PostgreSQL and the pgbench client ran in that project. The existing demo project remained separate and shares the Docker VM and host disk. This is a local Windows/WSL2 measurement.

| Item | Observed |
|---|---|
| CPU | Intel Core i5-10500H at 2.50 GHz, 6 physical cores, 12 logical processors |
| Host RAM | 17,041,244,160 bytes, 15.87 GiB |
| Host OS | Windows 10 Pro, build 19045 |
| WSL | 3.0.5.0. Docker-reported kernel 6.18.58.1-microsoft-standard-WSL2 |
| WSL2 resources | Docker saw 12 logical CPUs and 8,257,298,432 bytes of RAM, 7.69 GiB. No user `.wslconfig` was present. |
| Host disk | 53,146,501,120 bytes free on C:, 49.50 GiB, before formal measurements |
| Docker data filesystem | 978,190,405,632 bytes free in the guest at formal start. This is the virtual filesystem capacity. Host free space is the tighter constraint. |
| Versions | Docker Desktop 4.88.0, Engine 29.7.2, Compose 5.4.0, Go 1.26.11, PostgreSQL and pgbench 17.12 |
| PostgreSQL container | 2 CPU cores, 2 GiB memory limit, 256 MiB /dev/shm, named volume `sis3-phase1_primary` |
| pgbench container | 2 CPU cores, 1 GiB memory limit, 64 MiB /dev/shm |
| Image | Both used `postgres:17` with observed image identifier `sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9`. |

PostgreSQL used 128 MiB shared buffers, 4 MiB work memory, 64 MiB maintenance work memory, 4 GiB effective cache estimate, 120 max connections and 8 KiB pages. Parallel planning was enabled with up to 2 workers per gather. Sequential, ordered index, bitmap and index-only scan options were enabled. Autovacuum, fsync, synchronous commit, full-page writes, query IDs and I/O timing were enabled. Checkpoint timeout was 5 minutes, max WAL was 1 GiB and retained WAL setting was 512 MiB. All benchmark clients used a 15-second statement timeout after the overloaded pilot. The server role default remained 2 seconds with a 1-second lock timeout.

The baseline database is 547 MiB and the largest formal fixture is 723 MiB. A baseline seed, three variant templates, and two copies used by the most involved exploratory case fit within about 4 GiB before WAL. Allow about 2 GiB for retained WAL, peak transient growth and filesystem overhead, for a 6 GiB working allowance. Logs and charts are budgeted separately at 100 MiB. Formal duration and the data volume were held constant. Disk usage was kept down by copying databases through PostgreSQL's `FILE_COPY` strategy and serializing measurement runs.

The raw [host snapshot](raw/host.json) and [formal environment](raw/environment-formal.json) preserve the effective container quotas, image metadata, selected PostgreSQL settings and benchmark source hashes.
