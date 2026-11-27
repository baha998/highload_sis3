#!/usr/bin/env python3
"""Run catalog experiments in an isolated Compose project and record raw evidence."""
import argparse
import collections
import contextlib
import csv
import datetime as dt
import gzip
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[2]
SQL = "/benchmarks/sql"
CUTOFF = "2026-01-05 00:00:00+00"
MIX = ("lookup@60", "list@25", "brand@15")
id_pattern = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
PLANS = {
    "lookup": "SELECT * FROM products WHERE id=17",
    "category": "SELECT * FROM products WHERE category_id=9 AND (price,id)>(2500,100) ORDER BY price,id LIMIT 21",
    "stock": "SELECT * FROM products WHERE category_id=9 AND in_stock AND price>=2500 ORDER BY price,id LIMIT 21",
    "brand": "SELECT * FROM products WHERE category_id=9 AND brand_id=2 AND in_stock AND price BETWEEN 500 AND 100000 ORDER BY price,id LIMIT 21",
    "covering": "SELECT category_id,price,id FROM products WHERE category_id=9 ORDER BY price,id LIMIT 21",
    "bitmap_candidate": "SELECT * FROM products WHERE category_id BETWEEN 9 AND 12 AND price BETWEEN 25000 AND 70000",
    "pending": "SELECT id,product_id,payload FROM outbox WHERE processed_at IS NULL AND available_at<=statement_timestamp() AND (leased_until IS NULL OR leased_until<=statement_timestamp()) ORDER BY id LIMIT 100",
}
PARTITION_PLANS = {
    "range": "SELECT count(*) FROM outbox_lab.events WHERE created_at>='2026-01-30 00:00:00+00' AND created_at<'2026-02-01 00:00:00+00'",
    "pending": PLANS["pending"].replace("FROM outbox ", "FROM outbox_lab.events "),
}


def command(args, **kwargs):
    return subprocess.run(args, cwd=ROOT, check=True, text=True, encoding="utf-8", **kwargs)


def capture(args, **kwargs):
    return command(args, stdout=subprocess.PIPE, **kwargs).stdout


def dump(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def percentile(counts, percent):
    n = sum(counts.values())
    threshold = math.ceil(n * percent)
    for value in sorted(counts):
        threshold -= counts[value]
        if threshold <= 0:
            return value / 1000
    return None


def summarize(counts):
    return {f"p{p}_ms": percentile(counts, p / 100) for p in (50, 95, 99)}


class Lab:
    def __init__(self, args):
        self.a = args
        self.compose = ["docker", "compose", "-p", args.project]
        if args.command != "seed":
            self.out = ROOT / args.out
            self.out.mkdir(parents=True, exist_ok=False)

    def bench_cmd(self, *args):
        return self.compose + ["exec", "-T", "-e", "PGPASSWORD=catalog", "bench", *args]

    def psql(self, db, sql=None, file=None, values=(), host="primary", terse=False):
        port = "6432" if host == "pgbouncer" else "5432"
        cmd = self.bench_cmd("psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", host, "-p", port, "-U", "catalog", "-d", db)
        if terse:
            cmd += ["-At"]
        for value in values:
            cmd += ["-v", value]
        if file:
            cmd += ["-f", file]
        return capture(cmd, input=sql)

    def create_database(self, db, template=None):
        assert id_pattern.fullmatch(db)
        stmt = f"CREATE DATABASE {db}"
        if template:
            assert id_pattern.fullmatch(template)
            stmt += f" TEMPLATE {template} STRATEGY FILE_COPY"
        self.psql("postgres", sql="SET statement_timeout='120s';\n"+stmt)

    @contextlib.contextmanager
    def database(self, template=None):
        db = "sis3_" + uuid.uuid4().hex[:16]
        self.create_database(db, template)
        try:
            yield db
        finally:
            self.psql("postgres", sql=f"SET statement_timeout='120s';\nDROP DATABASE {db} WITH (FORCE)")

    def seed(self, db, variant="optimized", index_seed=False):
        self.psql(db, sql="CREATE EXTENSION IF NOT EXISTS pg_stat_statements;")
        self.psql(db, file="/migrations/001_catalog.sql")
        if variant != "baseline":
            self.psql(db, file="/migrations/002_workload_indexes.sql")
        if variant == "over":
            self.psql(db, file=f"{SQL}/over_index.sql")
        self.psql(db, file=f"{SQL}/seed.sql",
                  values=(f"products={self.a.products}", f"index_seed={str(index_seed).lower()}"))

    def snapshot(self, folder, db, label, partition=False):
        out = self.psql(db, file=f"{SQL}/stats.sql")
        if partition:
            out += self.psql(db, file=f"{SQL}/partition_stats.sql")
        (folder / f"{label}.txt").write_text(out, encoding="utf-8")

    def lsn(self, db):
        return self.psql(db, sql="SELECT pg_current_wal_insert_lsn()", terse=True).strip()

    def wal_difference(self, db, start, end):
        return int(self.psql(db, sql=f"SELECT pg_wal_lsn_diff('{end}','{start}')", terse=True))

    def plans(self, folder, db, queries):
        for name, query in queries.items():
            raw = self.psql(db, sql="SET statement_timeout='5min'; EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON) " + query, terse=True)
            json.loads(raw)
            (folder / f"plan-{name}.json").write_text(raw, encoding="utf-8")

    @contextlib.contextmanager
    def sampler(self, folder, db, services=("primary",)):
        ids = capture(self.compose + ["ps", "-q", *services]).split()
        stop = threading.Event()

        def collect():
            with (folder / "resources.jsonl").open("w", encoding="utf-8") as log:
                while not stop.is_set():
                    record = {"epoch": time.time()}
                    try:
                        if ids:
                            stats = capture(["docker", "stats", "--no-stream", "--format", "{{json .}}", *ids])
                            record["containers"] = [json.loads(line) for line in stats.splitlines()]
                        activity = self.psql("postgres", sql=f"""
                          SELECT json_build_object('connections',count(*),
                             'active',count(*) FILTER(WHERE state='active'),
                             'waiting',count(*) FILTER(WHERE state='active' AND wait_event IS NOT NULL),
                             'locks',count(*) FILTER(WHERE wait_event_type='Lock'))
                          FROM pg_stat_activity WHERE datname='{db}';""", terse=True)
                        record["db"] = json.loads(activity)
                        if "standby" in services:
                            record["replication"] = json.loads(self.psql("postgres", sql="""
                               SELECT coalesce(json_agg(r),'[]') FROM (
                                SELECT application_name,state,write_lag,flush_lag,replay_lag,
                                       pg_wal_lsn_diff(pg_current_wal_lsn(),replay_lsn) AS lag_bytes
                                FROM pg_stat_replication) r;
                            """,terse=True))
                    except (subprocess.CalledProcessError, ValueError) as exc:
                        record["sampler_error"] = str(exc)
                    log.write(json.dumps(record) + "\n")
                    log.flush()
                    stop.wait(2)

        worker = threading.Thread(target=collect)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            worker.join()

    def pgbench_command(self, db, workloads, duration, clients, rate, seed, prefix=None):
        entry = ["pgbench"]
        if workloads == ("full_sync",):
            entry = ["env", "PGOPTIONS=-c statement_timeout=120s", "pgbench"]
        cmd = self.bench_cmd(*entry, "-n", "-M", "extended", "-h", "primary", "-U", "catalog",
                             "-c", str(clients), "-j", str(min(clients, 8)), "-T", str(duration),
                             "-D", f"products={self.a.products}", "-D", "checkpoint=0", f"--random-seed={seed}")
        if rate:
            cmd += ["-R", str(rate), "-L", "1000"]
        if prefix:
            cmd += ["-l", f"--log-prefix={prefix}", "--failures-detailed"]
        for spec in workloads:
            name, _, weight = spec.partition("@")
            cmd += ["-f", f"{SQL}/workloads/{name}.sql" + (f"@{weight}" if weight else "")]
        return cmd + [db]

    def parse_pgbench(self, folder, prefix, workloads, cleanup_times=None):
        groups = collections.defaultdict(collections.Counter)
        failures = collections.Counter()
        schedules = collections.Counter()
        piped = self.bench_cmd("sh", "-c", 'cat "$1".*', "log", prefix)
        with subprocess.Popen(piped, cwd=ROOT, stdout=subprocess.PIPE, text=True, encoding="utf-8") as p:
            with gzip.open(folder / "samples.log.gz", "wt", encoding="utf-8") as raw:
                for line in p.stdout:
                    raw.write(line)
                    fields = line.split()
                    if len(fields) < 6:
                        continue
                    latency, script = fields[2:4]
                    name = workloads[int(script)].split("@")[0]
                    if not latency.isdigit():
                        failures[latency] += 1
                        continue
                    value = int(latency)
                    groups["all"][value] += 1
                    groups[name][value] += 1
                    if len(fields) > 6:
                        schedules[int(fields[6])] += 1
                    if cleanup_times:
                        end = float(fields[4]) + int(fields[5])/1_000_000
                        if end >= cleanup_times[0] and end-value/1_000_000 <= cleanup_times[1]:
                            groups[f"{name}_overlapping_cleanup"][value] += 1
            if p.wait():
                raise RuntimeError("could not read pgbench logs")
        self.clean_log(prefix)
        successes = sum(groups["all"].values())
        dropped = failures["skipped"]
        errors = sum(failures.values()) - dropped
        total = successes + errors + dropped
        return {
            "samples": {name: {"n": sum(counts.values()), **summarize(counts)} for name, counts in groups.items()},
            "schedule_lag": summarize(schedules),
            "failed_or_dropped": failures,
            "error_rate": errors / total if total else None,
            "drop_rate": dropped / total if total else None,
            "successful_tps_per_configured_second": successes / self.a.duration,
        }

    def clean_log(self, prefix):
        command(self.bench_cmd("sh", "-c", 'rm -f "$1".*', "log", prefix))

    def time_cleanup(self, db, kind):
        before = self.lsn(db)
        start = time.time()
        if kind == "ordinary":
            statement = (f"WITH removed AS (DELETE FROM outbox_lab.events WHERE created_at<'{CUTOFF}' "
                         "AND processed_at IS NOT NULL RETURNING 1) SELECT count(*) FROM removed")
        else:
            statement = (
                f"SELECT outbox_lab.drop_expired(name,'{CUTOFF}') "
                f"FROM outbox_lab.bounds WHERE upper_bound<='{CUTOFF}' ORDER BY upper_bound"
            )
        result = self.psql(db, sql="SET statement_timeout=0; SET lock_timeout='15s'; " + statement, terse=True)
        finish = time.time()
        end = self.lsn(db)
        if kind != "ordinary" and "f" in result.split():
            raise RuntimeError("the cleanup fixture contains a guarded partition")
        left = self.psql(db, sql=f"SELECT count(*) FROM outbox_lab.events WHERE created_at<'{CUTOFF}'", terse=True)
        if int(left):
            raise RuntimeError("some eligible rows remain")
        return {"start_epoch": start, "end_epoch": finish, "seconds": finish-start,
                "window_cluster_wal_bytes": self.wal_difference(db, before, end), "result": result.strip()}

    def run_sql(self, template, prefix_label, workloads, write=False, partition=None, cleanup=False):
        for clients in self.a.clients:
            for rate in self.a.rates:
                for rep in range(1, self.a.repeats+1):
                    folder = self.out / f"{prefix_label}-c{clients}-r{rate}-rep{rep}"
                    folder.mkdir()
                    if write and self.a.warmup:
                        with self.database(template) as warm:
                            command(self.pgbench_command(warm, workloads, self.a.warmup, clients, rate, 981), stdout=subprocess.DEVNULL)
                    with self.database(template) as db:
                        if not write and self.a.warmup:
                            command(self.pgbench_command(db, workloads, self.a.warmup, clients, rate, 981), stdout=subprocess.DEVNULL)
                        self.snapshot(folder, db, "before", partition is not None)
                        pending_before = None
                        if workloads == ("flag",):
                            pending_before = int(self.psql(db,sql="SELECT count(*) FROM outbox WHERE processed_at IS NULL",terse=True))
                        start = self.lsn(db)
                        prefix = "/tmp/sis3-" + uuid.uuid4().hex
                        details = None
                        with self.sampler(folder, db):
                            cmd = self.pgbench_command(db, workloads, self.a.duration, clients, rate, 1000+rep, prefix)
                            with (folder/"pgbench.txt").open("w", encoding="utf-8") as log:
                                with subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT) as process:
                                    if cleanup:
                                        time.sleep(min(5, self.a.duration/3))
                                        details = self.time_cleanup(db, partition)
                                        dump(folder/"cleanup.json", details)
                                    if process.wait():
                                        raise RuntimeError(f"pgbench failed, see {folder / 'pgbench.txt'}")
                        end = self.lsn(db)
                        self.snapshot(folder, db, "after", partition is not None)
                        stats = self.parse_pgbench(folder, prefix, workloads,
                            (details["start_epoch"], details["end_epoch"]) if details else None)
                        stats["cluster_wal_bytes"] = self.wal_difference(db, start, end)
                        if pending_before is not None:
                            pending_after = int(self.psql(db,sql="SELECT count(*) FROM outbox WHERE processed_at IS NULL",terse=True))
                            stats["events_acknowledged"] = pending_before - pending_after
                            stats["events_per_configured_second"] = (pending_before-pending_after)/self.a.duration
                        dump(folder / "summary.json", stats)
                        (folder / "diagnostics.txt").write_text(self.psql(db, file=f"{SQL}/diagnostics.sql"), encoding="utf-8")

    def indexes(self):
        for variant in self.a.variants:
            with self.database() as template:
                self.seed(template, variant)
                folder = self.out / variant
                folder.mkdir()
                self.snapshot(folder, template, "fixture")
                self.plans(folder, template, PLANS)
                for workload in self.a.workloads:
                    files = MIX if workload == "mix" else (workload,)
                    self.run_sql(template, f"{variant}-{workload}", files, workload.startswith(("insert", "update")))

    def partitions(self):
        for kind in self.a.layouts:
            with self.database() as template:
                self.seed(template)
                self.psql(template, file=f"{SQL}/partitions.sql")
                self.psql(template, file=f"{SQL}/partition_fixture.sql",
                          values=(f"partitioned={str(kind != 'ordinary').lower()}", f"grain={kind}"))
                folder = self.out / kind
                folder.mkdir()
                self.snapshot(folder, template, "fixture", True)
                self.plans(folder, template, PARTITION_PLANS)
                if self.a.command == "cleanup":
                    for rep in range(1, self.a.repeats+1):
                        with self.database(template) as db:
                            isolated = folder / f"isolated-{rep}"
                            isolated.mkdir()
                            self.snapshot(isolated, db, "before", True)
                            dump(isolated/"cleanup.json", self.time_cleanup(db, kind))
                            self.snapshot(isolated, db, "after", True)
                    self.run_sql(template, f"{kind}-cleanup", ("lookup@60", "range@25", "partition_insert@15"),
                                 write=True, partition=kind, cleanup=True)
                else:
                    for workload in ("range","pending","partition_insert","partition_update"):
                        self.run_sql(template, f"{kind}-{workload}", (workload,),
                                     write=workload.startswith("partition_"), partition=kind)

    def sync(self):
        with self.database() as template:
            self.seed(template)
            self.plans(self.out, template, {
                "full_sync":"SELECT count(*),sum(octet_length(to_jsonb(p)::text)) FROM products p",
                "flag": PLANS["pending"],
                "unsafe_watermark":"SELECT id,product_id,product_version,payload FROM outbox WHERE id>0 ORDER BY id LIMIT 100",
            })
            for mode in ("full_sync", "flag", "watermark"):
                self.run_sql(template, mode, (mode,), write=mode=="flag")

    def pooling(self):
        exe = self.out / ("poolbench.exe" if os.name == "nt" else "poolbench")
        command(["go", "build", "-o", str(exe), "./cmd/poolbench"])
        for mode in self.a.modes:
            for size in (self.a.pool_sizes if mode != "new" else [self.a.pool_sizes[0]]):
                if mode == "bouncer":
                    # Apply a runtime server-pool size and retain the client-pool size independently.
                    self.psql("pgbouncer", sql=f"SET default_pool_size={size}", host="pgbouncer")
                    self.psql("pgbouncer", sql="RECONNECT", host="pgbouncer")
                port = self.a.bouncer_port if mode=="bouncer" else self.a.primary_port
                dsn = f"postgres://catalog:catalog@127.0.0.1:{port}/catalog?sslmode=disable"
                for clients in self.a.clients:
                    for rate in self.a.rates:
                        for rep in range(1,self.a.repeats+1):
                            folder=self.out/f"{mode}-p{size}-c{clients}-r{rate}-rep{rep}"
                            folder.mkdir()
                            cmd=[str(exe), "-mode",mode,"-dsn",dsn,"-clients",str(clients),"-pool",str(self.a.app_pool),
                                "-rate",str(rate),"-products",str(self.a.products)]
                            if mode=="direct":
                                cmd[cmd.index("-pool")+1]=str(size)
                            if self.a.warmup:
                                command(cmd+["-duration",f"{self.a.warmup}s","-out",str(folder/"warmup.csv")],stdout=subprocess.DEVNULL)
                            def sessions():
                                return int(self.psql("postgres",sql="SELECT sessions FROM pg_stat_database WHERE datname='catalog'",terse=True))
                            opened_before=sessions()
                            with self.sampler(folder,"catalog",("primary","pgbouncer") if mode=="bouncer" else ("primary",)):
                                raw=capture(cmd+["-duration",f"{self.a.duration}s","-out",str(folder/"samples.csv")])
                            stats=json.loads(raw)
                            stats["postgres_sessions_opened"]=sessions()-opened_before
                            for col in ("latency_us","acquire_us"):
                                with (folder/"samples.csv").open(newline="", encoding="utf-8") as f:
                                    counts=collections.Counter(int(line[col]) for line in csv.DictReader(f) if line["error"]=="false")
                                stats[col]=summarize(counts)
                            stats["successful_tps"]=(stats["completed"]-stats["errors"])/stats["elapsed_seconds"]
                            dump(folder/"summary.json",stats)
                            if mode=="bouncer":
                                (folder/"pgbouncer.txt").write_text(self.psql("pgbouncer",sql="SHOW STATS",host="pgbouncer"),encoding="utf-8")

    def api_request(self, path, data=None):
        url = f"http://127.0.0.1:{self.a.api_port}{path}"
        request = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json"}, method="PATCH" if data is not None else "GET")
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.read()

    def wait_for(self, condition, seconds=60):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                if condition():
                    return
            except (subprocess.CalledProcessError, urllib.error.URLError):
                pass
            time.sleep(0.2)
        raise RuntimeError("condition did not become ready within the configured limit")

    def k6_command(self, case, rate, clients, writes, duration, seed):
        env = {
            "CASE":case,"DURATION":f"{duration}s","READ_RPS":rate,"WRITE_RPS":writes,
            "PRODUCTS":self.a.products,"LOAD_MODE":"arrival" if rate else "closed",
            "PREALLOCATED_VUS":clients,"MAX_VUS":max(clients,self.a.max_vus),
            "SEARCH":"true" if case.startswith("cache") else "false","SEED":seed,
        }
        cmd = self.compose + ["run","--rm","-T"]
        for key,val in env.items():
            cmd += ["-e",f"{key}={val}"]
        return cmd + ["k6","run","--quiet","/benchmarks/catalog.js"]

    def visibility(self, db):
        self.psql(db, sql="SELECT pg_wal_replay_pause()", host="standby")
        try:
            self.wait_for(lambda: self.psql(db,sql="SELECT pg_get_wal_replay_pause_state()",
                                           host="standby",terse=True).strip()=="paused")
            original=json.loads(self.api_request("/v1/products/1?fresh=true"))
            new=json.loads(self.api_request("/v1/products/1",{"version":original["version"],"price":original["price"]+1}))
            committed=time.monotonic()
            def replica_version():
                return int(self.psql(db,sql="SELECT version FROM products WHERE id=1",host="standby",terse=True))
            paused_version=replica_version()
            fresh_version=json.loads(self.api_request("/v1/products/1?fresh=true"))["version"]
            time.sleep(self.a.pause_seconds)
        finally:
            self.psql(db,sql="SELECT pg_wal_replay_resume()",host="standby")
        resumed=time.monotonic()
        self.wait_for(lambda: replica_version()==new["version"])
        visible=time.monotonic()
        if paused_version>=new["version"] or fresh_version!=new["version"]:
            raise RuntimeError("fresh or stale routing did not match the controlled replay pause")
        return {"paused_replica_version":paused_version,"primary_version":fresh_version,
                "seconds_from_patch_ack_to_observation":visible-committed,
                "seconds_from_resume_to_observation":visible-resumed,
                "notes":"Polling uses psql through Docker and includes transport overhead."}

    def api(self):
        # Recreate the API/indexer with per-run DB URLs. Use a dedicated Compose project.
        if self.a.project == "sis3-catalog":
            raise ValueError("API benchmark requires a dedicated Compose project")
        for case in self.a.cases:
            with self.database() as template:
                search=case.startswith("cache")
                replica=case=="replica"
                self.seed(template, index_seed=search)
                for clients in self.a.clients:
                    for rate in self.a.rates:
                        for rep in range(1,self.a.repeats+1):
                            with self.database(template) as db:
                                folder=self.out/f"{case}-c{clients}-r{rate}-rep{rep}"
                                folder.mkdir()
                                idx="sis3-"+uuid.uuid4().hex[:16]
                                env=os.environ.copy()
                                env.update({
                                    "COMPOSE_PRIMARY_DATABASE_URL":f"postgres://catalog:catalog@primary:5432/{db}?sslmode=disable",
                                    "COMPOSE_REPLICA_DATABASE_URL":f"postgres://catalog:catalog@standby:5432/{db}?sslmode=disable" if replica else "",
                                    "COMPOSE_REDIS_URL":"redis://redis:6379/0" if search else "",
                                    "COMPOSE_ELASTICSEARCH_URL":"http://elasticsearch:9200" if search else "",
                                    "ELASTICSEARCH_INDEX":idx,
                                    "CACHE_KEY_NAMESPACE":idx,
                                    "DB_POOL_SIZE":str(self.a.app_pool),
                                })
                                profiles=(["--profile","search"] if search else []) + (["--profile","replica"] if replica else [])
                                stack=self.compose+profiles
                                if search:
                                    command(stack+["up","-d","--wait","redis","elasticsearch"],env=env)
                                services=["api","indexer"] if search else ["api"]
                                try:
                                    command(stack+["up","-d","--no-deps","--force-recreate",*services],env=env)
                                    self.wait_for(lambda: self.api_request("/readyz"))
                                    if replica:
                                        self.wait_for(lambda: b"catalog_replica_healthy 1" in self.api_request("/metrics"))
                                    if search:
                                        self.wait_for(lambda: self.psql(db,sql="SELECT NOT EXISTS(SELECT FROM outbox WHERE processed_at IS NULL)",terse=True).strip()=="t",
                                                      seconds=self.a.index_wait)
                                        command(stack+["exec","-T","elasticsearch","curl","-fsS","-X","POST",f"http://localhost:9200/{idx}/_refresh"],stdout=subprocess.DEVNULL)
                                    if self.a.warmup:
                                        command(self.k6_command(case,rate,clients,0,self.a.warmup,981),stdout=subprocess.DEVNULL)
                                    if case=="cache-outage":
                                        command(stack+["stop","redis"])
                                    sources=("primary","api") + (("standby",) if replica else ()) + (("redis","elasticsearch","indexer") if search else ())
                                    self.snapshot(folder,db,"before")
                                    start=self.lsn(db)
                                    with self.sampler(folder,db,sources):
                                        raw=capture(self.k6_command(case,rate,clients,self.a.write_rps,self.a.duration,1000+rep))
                                    json.loads(raw)
                                    (folder/"k6.json").write_text(raw,encoding="utf-8")
                                    end=self.lsn(db)
                                    dump(folder/"wal.json",{"cluster_wal_bytes":self.wal_difference(db,start,end)})
                                    self.snapshot(folder,db,"after")
                                    (folder/"metrics.txt").write_bytes(self.api_request("/metrics"))
                                    if replica:
                                        dump(folder/"visibility.json",self.visibility(db))
                                finally:
                                    command(stack+["stop",*services])
                                    if search:
                                        command(stack+["exec","-T","elasticsearch","curl","-fsS","-X","DELETE",f"http://localhost:9200/{idx}"],stdout=subprocess.DEVNULL)

    def metadata(self):
        settings = self.psql("catalog",sql="""SELECT version();
            SELECT name,setting,unit,source FROM pg_settings WHERE name IN
              ('max_connections','shared_buffers','work_mem','effective_cache_size','random_page_cost',
               'synchronous_commit','shared_preload_libraries','wal_level','autovacuum','track_io_timing','checkpoint_timeout');""")
        infos=capture(["docker","info","--format","{{json .}}"])
        docker=json.loads(infos)
        ids=capture(self.compose+["ps","-aq"]).split()
        images=[]
        if ids:
            containers=json.loads(capture(["docker","inspect",*ids]))
            images=[{"service":item["Config"]["Labels"].get("com.docker.compose.service"),
                     "reference":item["Config"]["Image"],"image_id":item["Image"],
                     "cpu_nanos":item["HostConfig"]["NanoCpus"],"memory_bytes":item["HostConfig"]["Memory"]}
                    for item in containers]
        dump(self.out/"metadata.json",{
            "utc":dt.datetime.now(dt.timezone.utc).isoformat(),"platform":platform.platform(),
            "host_cpu_logical":os.cpu_count(),"docker":{key:docker.get(key) for key in ("ServerVersion","OperatingSystem","Architecture","NCPU","MemTotal")},
            "parameters":vars(self.a),"pg_settings":settings,
            "containers_at_start":images,
        })


def arguments():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=("seed","indexes","partitions","cleanup","pooling","sync","api"))
    p.add_argument("--project",default="sis3-lab",help="must use a separate Compose project and free ports")
    p.add_argument("--out",default="benchmarks/results/"+dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    p.add_argument("--products",type=int,default=1_000_000)
    p.add_argument("--warmup",type=int,default=30)
    p.add_argument("--duration",type=int,default=120)
    p.add_argument("--repeats",type=int,default=3)
    p.add_argument("--clients",type=int,nargs="+",default=[20])
    p.add_argument("--rates",type=int,nargs="+",default=[0],help="0 for closed loop; other values are fixed starts/s")
    p.add_argument("--variants",choices=("baseline","optimized","over"),nargs="+",default=["baseline","optimized","over"])
    p.add_argument("--workloads",choices=("lookup","list","brand","stock","mix","insert","update_price","update_description"),
                   nargs="+",default=["lookup","list","brand","stock","mix","insert","update_price","update_description"])
    p.add_argument("--layouts",choices=("ordinary","daily","weekly"),nargs="+",default=["ordinary","daily","weekly"])
    p.add_argument("--modes",choices=("new","direct","bouncer"),nargs="+",default=["new","direct","bouncer"])
    p.add_argument("--pool-sizes",type=int,nargs="+",default=[10,20,40,80])
    p.add_argument("--app-pool",type=int,default=80)
    p.add_argument("--primary-port",type=int,default=int(os.getenv("PG_PRIMARY_PORT", "55432")))
    p.add_argument("--bouncer-port",type=int,default=int(os.getenv("PGBOUNCER_PORT", "56432")))
    p.add_argument("--index-seed",action="store_true")
    p.add_argument("--cases",choices=("primary","replica","cache","cache-outage"),nargs="+",default=["primary","replica","cache","cache-outage"])
    p.add_argument("--api-port",type=int,default=int(os.getenv("CATALOG_PORT","8080")))
    p.add_argument("--write-rps",type=int,default=20)
    p.add_argument("--max-vus",type=int,default=1500)
    p.add_argument("--index-wait",type=int,default=7200)
    p.add_argument("--pause-seconds",type=float,default=2.0)
    a=p.parse_args()
    if a.products<8 or a.warmup<0 or min(a.duration,a.repeats,*a.clients,*a.pool_sizes,a.app_pool)<1 or min(a.rates)<0:
        p.error("use at least eight products and positive duration, repetitions, clients and pools")
    return a


def main():
    a=arguments()
    lab=Lab(a)
    if a.command=="seed":
        lab.psql("catalog", file=f"{SQL}/seed.sql", values=(f"products={a.products}", f"index_seed={str(a.index_seed).lower()}"))
        return
    lab.metadata()
    if a.command=="indexes":
        lab.indexes()
    elif a.command in ("partitions","cleanup"):
        lab.partitions()
    elif a.command=="pooling":
        lab.pooling()
    elif a.command=="api":
        lab.api()
    else:
        lab.sync()


if __name__=="__main__":
    main()
