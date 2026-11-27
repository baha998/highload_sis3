#!/usr/bin/env python3
"""Run isolated SIS #3 index measurements from one seeded baseline database."""
import argparse
import collections
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import uuid

from bench import Lab, ROOT, SQL, capture, command, dump, id_pattern, summarize

FORMAL = ("baseline", "optimized", "over-indexed")
MIX = ("lookup@48", "list@8", "stock@5", "cursor@7", "brand@12", "outbox_pending@5",
       "insert@5", "update_price@5", "update_description@5")
READ = MIX[:6]
COVERED_MIX = tuple("covering_card@8" if key == "list@8" else key for key in MIX)
WRITES = ("insert", "update_price", "update_description")
CANDIDATES = {
    "category-only": "CREATE INDEX products_category_price_idx ON products(category_id,price,id)",
    "without-stock": "DROP INDEX products_category_stock_price_idx",
    "without-brand": "DROP INDEX products_category_brand_price_idx",
    "without-pending": "DROP INDEX outbox_pending_idx",
    "covering-card": "CREATE INDEX products_covering_card_idx ON products(category_id,price,id) INCLUDE(title,brand_id,in_stock)",
}
PLANS = {
    "lookup": "SELECT * FROM products WHERE id=823119",
    "category-hot": "SELECT * FROM products WHERE category_id=9 ORDER BY price,id LIMIT 21",
    "category-cold": "SELECT * FROM products WHERE category_id=33 ORDER BY price,id LIMIT 21",
    "stock": "SELECT * FROM products WHERE category_id=9 AND in_stock ORDER BY price,id LIMIT 21",
    "brand": "SELECT * FROM products WHERE category_id=9 AND brand_id=2 AND in_stock AND price BETWEEN 500 AND 100000 ORDER BY price,id LIMIT 21",
    "cursor": "SELECT * FROM products WHERE category_id=9 AND (price,id)>(75000,500000) ORDER BY price,id LIMIT 21",
    "covering-key": "SELECT category_id,price,id FROM products WHERE category_id=9 ORDER BY price,id LIMIT 21",
    "covering-card": "SELECT id,price,title,brand_id,in_stock FROM products WHERE category_id=9 ORDER BY price,id LIMIT 21",
    "bitmap": "SELECT * FROM products WHERE category_id BETWEEN 9 AND 12 AND price BETWEEN 25000 AND 70000",
    "pending": (ROOT/"benchmarks/sql/workloads/outbox_pending.sql").read_text().strip().rstrip(";"),
}
WORKLOAD_PATH = ROOT/"benchmarks/sql/workloads"


def sql_write_plan(name):
    text = (WORKLOAD_PATH/f"{name}.sql").read_text()
    dml = text[text.index("WITH p AS"):text.index("COMMIT;")].strip().rstrip(";")
    return dml.replace("id=:id", "id=823119")


class Phase1(Lab):
    def __init__(self, args):
        self.a = args
        self.out = (ROOT / args.out).resolve()
        if not self.out.is_relative_to(ROOT):
            raise ValueError("output directory must be in the workspace")
        self.raw = self.out/"raw"
        self.plan_dir = self.out/"query-plans"
        self.compose = ["docker", "compose", "-p", args.project]
        self.raw.mkdir(parents=True, exist_ok=True)
        self.plan_dir.mkdir(exist_ok=True)

    def safety_check(self):
        if self.a.project in ("sis3-catalog", "sis3-api-smoke"):
            raise ValueError("use a dedicated Phase 1 Compose project")
        if set(capture(self.compose+["ps","--services","--status","running"]).split()) != {"bench","primary"}:
            raise ValueError("Phase 1 requires exactly the running bench and primary services")
        isolated=self.psql("catalog",sql="SELECT NOT pg_is_in_recovery() AND NOT EXISTS(SELECT 1 FROM pg_stat_replication)",terse=True).strip()
        if isolated!="t":
            raise ValueError("expected an independent primary")

    def create_database(self, db, template=None):
        assert id_pattern.fullmatch(db)
        assert template and id_pattern.fullmatch(template)
        self.psql("postgres",sql=f"SET statement_timeout=0;\nCREATE DATABASE {db} TEMPLATE {template} STRATEGY FILE_COPY")

    def pgbench_command(self, db, workloads, duration, clients, rate, seed, prefix=None):
        args=super().pgbench_command(db,workloads,duration,clients,rate,seed,prefix)
        start=args.index("pgbench")
        args[start:start]=["env","PGOPTIONS=-c statement_timeout=15s"]
        return args

    def collect_environment(self):
        settings = """SELECT name,setting,unit,source FROM pg_settings WHERE name IN (
           'autovacuum','autovacuum_analyze_scale_factor','autovacuum_vacuum_scale_factor','block_size',
           'checkpoint_timeout','checkpoint_completion_target','compute_query_id','default_statistics_target',
           'default_table_access_method','effective_cache_size','enable_bitmapscan','enable_indexscan',
           'enable_indexonlyscan','enable_seqscan','fsync','full_page_writes','jit','lock_timeout',
           'maintenance_work_mem','max_connections','max_parallel_workers','max_parallel_workers_per_gather',
           'max_wal_size','random_page_cost','seq_page_cost','shared_buffers','shared_preload_libraries',
           'statement_timeout','synchronous_commit','temp_buffers','timezone','track_io_timing','wal_compression',
           'wal_level','wal_keep_size','work_mem') ORDER BY name"""
        info = json.loads(capture(["docker","info","--format","{{json .}}"]))
        ids = capture(self.compose+["ps","-q","bench","primary"]).split()
        containers = json.loads(capture(["docker","inspect",*ids]))
        version = capture(["docker","version","--format","{{json .Server}}"])
        dump(self.raw/f"environment-{self.a.mode}.json", {
            "utc_epoch":time.time(), "arguments":vars(self.a), "workloads":MIX, "read_warmup":READ,
            "pgbench_statement_timeout_seconds":15,
            "go":capture(["go","version"]).strip(),
            "postgres":self.psql("catalog",sql="SELECT version()",terse=True).strip(),
            "pgbench":capture(self.bench_cmd("pgbench","--version")).strip(),
            "compose":capture(["docker","compose","version"]).strip(),
            "docker_engine":json.loads(version), "docker_info":{
                k:info.get(k) for k in ("NCPU","MemTotal","KernelVersion","OperatingSystem","Architecture")
            },
            "limits":[{
                "service":x["Config"]["Labels"]["com.docker.compose.service"],"image_id":x["Image"],
                "image":x["Config"]["Image"],"cpu_nanos":x["HostConfig"]["NanoCpus"],
                "memory_bytes":x["HostConfig"]["Memory"],"shm_bytes":x["HostConfig"]["ShmSize"],
                "mounts":[{"name":m.get("Name"),"destination":m["Destination"]} for m in x["Mounts"]],
            } for x in containers if x["State"]["Running"]],
            "postgres_settings":self.psql("catalog",sql=settings),
            "storage":capture(self.compose+["exec","-T","primary","df","-B1","/var/lib/postgresql/data"]),
            "cpu":capture(self.compose+["exec","-T","primary","sh","-c","grep -m1 'model name' /proc/cpuinfo"]).strip(),
            "source_sha256":{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in sorted((ROOT/"migrations").glob("*.sql"))
                             + sorted(WORKLOAD_PATH.glob("*.sql"))
                             + [ROOT/"benchmarks/sql/seed.sql",ROOT/"benchmarks/sql/over_index.sql",Path(__file__)]},
        })

    def fixture(self):
        profile=json.loads(self.psql("catalog",file=f"{SQL}/phase1_dataset.sql",terse=True))
        if (profile["products"],profile["first_id"],profile["last_id"]) != (self.a.products,1,self.a.products):
            raise ValueError("seeded baseline does not contain the requested contiguous product IDs")
        profile_path=self.raw/"dataset.json"
        if profile_path.exists() and json.loads(profile_path.read_text(encoding="utf-8"))!=profile:
            raise ValueError("this output directory already contains a different dataset profile")
        if not profile_path.exists():
            dump(profile_path,profile)
        for metric in ("category_distribution","brand_distribution"):
            rows=profile[metric]
            with (self.raw/f"{metric}.csv").open("w",newline="",encoding="utf-8") as f:
                writer=csv.DictWriter(f,fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
        fixture=self.raw/"baseline-fixture.json"
        return self.snapshot_json("catalog",None if fixture.exists() else fixture)

    def snapshot_json(self, db, path=None):
        snapshot=json.loads(self.psql(db,file=f"{SQL}/phase1_snapshot.sql",terse=True))
        if path:
            dump(path,snapshot)
        return snapshot

    def apply_variant(self, db, variant):
        if variant in ("optimized","over-indexed"):
            self.psql(db,sql="SET statement_timeout=0;\n"+(ROOT/"migrations/002_workload_indexes.sql").read_text())
        if variant == "over-indexed":
            self.psql(db,sql="SET statement_timeout=0;\n"+(ROOT/"benchmarks/sql/over_index.sql").read_text())
        if variant in CANDIDATES:
            self.psql(db,sql="SET statement_timeout=0; "+CANDIDATES[variant])

    def fingerprints(self, db):
        return self.psql(db,sql="""SET statement_timeout=0;
          SELECT concat_ws(':',(SELECT count(*) FROM products),
           (SELECT sum(hashtextextended(p::text,0)) FROM products p),(SELECT count(*) FROM outbox),
           (SELECT sum(hashtextextended(o::text,0)) FROM outbox o));""",terse=True).strip()

    def plans_phase1(self, template, variant):
        folder=self.plan_dir/variant
        folder.mkdir()
        with self.database(template) as db:
            queries=PLANS | {name:sql_write_plan(name) for name in WRITES}
            hashes={}
            for name, query in queries.items():
                plan=self.psql(db,sql="SET statement_timeout='5min'; BEGIN; EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON) "+
                               query+"; ROLLBACK;",terse=True)
                json.loads(plan)
                (folder/f"{name}.json").write_text(plan,encoding="utf-8")
                if name not in WRITES:
                    hashes[name]=self.psql(db,sql="SET statement_timeout='5min'; SELECT md5(coalesce(string_agg(q::text,"
                        "'|' ORDER BY hashtextextended(q::text,0),q::text),'')) FROM ("+query+") q",terse=True).strip()
            if variant=="covering-card":
                plan=self.psql(db,sql="""SET statement_timeout='5min';
                    BEGIN;
                    UPDATE products SET description=description||'.' WHERE id IN (
                        SELECT id FROM products WHERE category_id=9 ORDER BY price,id LIMIT 21
                    );
                    EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON) """+PLANS["covering-card"]+"; ROLLBACK;",terse=True)
                json.loads(plan)
                (folder/"covering-card-after-mvcc.json").write_text(plan,encoding="utf-8")
            dump(folder/"result-fingerprints.json",hashes)
            return hashes

    def collect_samples(self, folder, prefix, workloads, rate):
        by_script=collections.defaultdict(collections.Counter)
        active=collections.defaultdict(collections.Counter)
        lag=collections.defaultdict(collections.Counter)
        status=collections.defaultdict(collections.Counter)
        read_group=tuple(name.split("@")[0] for name in workloads if name.split("@")[0] not in WRITES)
        cmd=self.bench_cmd("sh","-c",'cat "$1".*',"log",prefix)
        with subprocess.Popen(cmd,cwd=ROOT,stdout=subprocess.PIPE,text=True,encoding="utf-8") as proc:
            with gzip.open(folder/"samples.log.gz","wt",encoding="utf-8") as raw:
                for line in proc.stdout:
                    raw.write(line)
                    fields=line.split()
                    if len(fields)<6:
                        raise ValueError(f"unrecognized pgbench log line {line!r}")
                    label=workloads[int(fields[3])].split("@")[0]
                    groups=("all","reads" if label in read_group else "writes",label)
                    latency=fields[2]
                    for key in groups:
                        status[key]["success" if latency.isdigit() else latency]+=1
                        if latency.isdigit():
                            us=int(latency)
                            delay=int(fields[6]) if rate else 0
                            by_script[key][us]+=1
                            lag[key][delay]+=1
                            active[key][max(us-delay,0)]+=1
            if proc.wait():
                raise RuntimeError("could not retrieve benchmark samples")
        self.clean_log(prefix)
        return {name:{"status":counts,"scheduled_ms":summarize(by_script[name]),
                      "active_ms":summarize(active[name]),"schedule_lag_ms":summarize(lag[name])}
                for name, counts in status.items()}

    def workload_run(self, template, variant, scenario, rep, rate, clients, warmup, duration, workloads):
        folder=self.raw/"runs"/scenario/variant/f"rep-{rep}"
        folder.mkdir(parents=True)
        print(f"{scenario} {variant} repetition {rep} ({warmup}+{duration}s, rate={rate}, clients={clients})",flush=True)
        seed=43190+rep
        warm_mix=tuple(w for w in workloads if w.split("@")[0] not in WRITES)
        with self.database(template) as db:
            before=self.snapshot_json(db,folder/"before.json")
            with (folder/"warmup.txt").open("w",encoding="utf-8") as log:
                if warmup:
                    command(self.pgbench_command(db,warm_mix,warmup,clients,rate,seed-10),stdout=log,stderr=subprocess.STDOUT)
            self.psql(db,sql="""SELECT pg_stat_reset();
              SELECT pg_stat_statements_reset(0,oid,0) FROM pg_database WHERE datname=current_database()""")
            prefix="/tmp/sis3-phase1-"+uuid.uuid4().hex
            cmd=self.pgbench_command(db,workloads,duration,clients,rate,seed,prefix)
            cmd[-1:-1]=["--exit-on-abort","--progress=10","--report-per-command","--max-tries=1"]
            dump(folder/"parameters.json",{"variant":variant,"scenario":scenario,"rep":rep,"rate":rate,
                 "warmup_seconds":warmup,"configured_seconds":duration,"clients":clients,"seed":seed,"workloads":workloads,
                 "db":db,"before_bytes":before["database_bytes"]})
            with self.sampler(folder,db,("primary","bench")):
                start=self.lsn("postgres")
                wall=time.monotonic()
                with (folder/"pgbench.txt").open("w",encoding="utf-8") as log:
                    proc=subprocess.run(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
                elapsed=time.monotonic()-wall
                end=self.lsn("postgres")
            counters=self.collect_samples(folder,prefix,workloads,rate)
            text=(folder/"pgbench.txt").read_text(encoding="utf-8")
            match=re.search(r"^tps = ([0-9.]+) \(without initial connection time\)",text,re.M)
            reported_tps=float(match[1]) if match else None
            observed=counters.get("all",{}).get("status",{})
            successes=observed.get("success",0)
            processed=re.search(r"^number of transactions actually processed: (\d+)",text,re.M)
            skipped=re.search(r"^number of transactions skipped: (\d+)",text,re.M)
            failed=re.search(r"^number of failed transactions: (\d+)",text,re.M)
            skip_count=observed.get("skipped",0)
            failed_count=sum(observed.values())-successes-skip_count
            complete=bool(proc.returncode==0 and match and processed and int(processed[1])==successes
                          and (int(skipped[1]) if skipped else 0)==skip_count
                          and (int(failed[1]) if failed else 0)==failed_count)
            statements=json.loads(self.psql(db,file=f"{SQL}/phase1_statements.sql",terse=True))
            dump(folder/"statements.json",statements)
            self.snapshot_json(db,folder/"after.json")
            wal=self.wal_difference("postgres",start,end)
            dump(folder/"measurement.json",{"counters":counters,"status":"completed" if complete else "incomplete",
                 "pgbench_exit_code":proc.returncode,"elapsed_with_docker_seconds":elapsed,
                 "pgbench_successful_tps":reported_tps,"cluster_wal_bytes":wal,"lsn_start":start,"lsn_end":end,
                 "pgss_wal_bytes":sum(x["wal_bytes"] for x in statements)})
            if not complete:
                print(f"Incomplete run, preserved evidence in {folder}",flush=True)

    def planner_probe(self):
        folder=self.raw/"planner-probe"
        folder.mkdir()
        with self.database("catalog") as db:
            self.apply_variant(db,"over-indexed")
            self.psql(db,sql="SELECT pg_stat_reset()")
            self.snapshot_json(db,folder/"before.json")
            plan="EXPLAIN (FORMAT JSON) "+PLANS["brand"]+";\n"
            with (folder/"plan-only-output.txt").open("w",encoding="utf-8") as output:
                output.write(self.psql(db,sql=plan*10+"SELECT pg_stat_force_next_flush();",terse=True))
            self.snapshot_json(db,folder/"after.json")

    def run(self):
        import contextlib
        self.safety_check()
        if self.a.mode=="planner-probe":
            self.planner_probe()
            return
        self.collect_environment()
        baseline=self.fixture()
        required={"brands_pkey","brands_name_key","categories_pkey","categories_parent_id_name_key",
                  "products_pkey","products_sku_key","outbox_pkey","outbox_product_id_product_version_key"}
        if {i["name"] for i in baseline["indexes"]}!=required or not all(i["unique"] for i in baseline["indexes"]):
            raise ValueError("baseline catalogs contain unexpected indexes")
        if self.a.mode=="profile":
            return
        with contextlib.ExitStack() as stack:
            templates={}
            fingerprint=self.fingerprints("catalog")
            fixture_fingerprints={"seed":fingerprint}
            hashes=None
            if self.a.mode=="pilot":
                for rate in self.a.pilot_rates:
                    self.workload_run("catalog","baseline",f"pilot-rate-{rate}",1,rate,
                                      self.a.clients,3,self.a.pilot_seconds,MIX)
                return
            for variant in FORMAL:
                db=stack.enter_context(self.database("catalog"))
                templates[variant]=db
                self.apply_variant(db,variant)
                fixture=self.raw/f"{variant}-fixture.json"
                self.snapshot_json(db,None if fixture.exists() else fixture)
                fixture_fingerprints[variant]=self.fingerprints(db)
                if fixture_fingerprints[variant]!=fingerprint:
                    raise ValueError(f"{variant} fixture differs from baseline")
                if self.a.mode=="formal":
                    answers=self.plans_phase1(db,variant)
                    if hashes is not None and answers!=hashes:
                        raise ValueError(f"{variant} query results differ from baseline")
                    hashes=answers
            dump(self.raw/f"template-fingerprints-{self.a.mode}.json",fixture_fingerprints)
            if self.a.mode=="formal":
                for rep in range(1,self.a.repeats+1):
                    for position in range(len(FORMAL)):
                        variant=FORMAL[(position+rep-1)%len(FORMAL)]
                        self.workload_run(templates[variant],variant,"formal-fixed",rep,self.a.rate,self.a.clients,
                                          self.a.warmup,self.a.duration,MIX)
                return
            for variant in FORMAL:
                self.workload_run(templates[variant],variant,"exploratory-closed",1,0,self.a.closed_clients,
                                  self.a.exploratory_warmup,self.a.exploratory_duration,MIX)
            self.workload_run(templates["optimized"],"optimized","covering-projection",1,self.a.candidate_rate,self.a.clients,
                              self.a.exploratory_warmup,self.a.exploratory_duration,COVERED_MIX)
            for variant in CANDIDATES:
                source=templates["baseline" if variant=="category-only" else "optimized"]
                with self.database(source) as db:
                    self.apply_variant(db,variant)
                    self.snapshot_json(db,self.raw/f"{variant}-fixture.json")
                    if self.a.mode=="exploratory":
                        self.plans_phase1(db,variant)
                    scenario=("covering-projection" if variant=="covering-card" else
                              "candidate-fixed" if variant=="category-only" else "candidate-high-fixed")
                    rate=self.a.rate if variant=="category-only" else self.a.candidate_rate
                    self.workload_run(db,variant,scenario,1,rate,self.a.clients,
                                      self.a.exploratory_warmup,self.a.exploratory_duration,
                                      COVERED_MIX if variant=="covering-card" else MIX)
            self.workload_run(templates["optimized"],"optimized","candidate-high-fixed",1,self.a.candidate_rate,self.a.clients,
                              self.a.exploratory_warmup,self.a.exploratory_duration,MIX)
            self.workload_run(templates["baseline"],"baseline","candidate-fixed",1,self.a.rate,self.a.clients,
                              self.a.exploratory_warmup,self.a.exploratory_duration,MIX)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("profile","pilot","formal","exploratory","planner-probe"))
    p.add_argument("--project",default="sis3-phase1")
    p.add_argument("--out",default="benchmarks/results/phase-1")
    p.add_argument("--products",type=int,default=1_000_000)
    p.add_argument("--rate",type=int,default=50)
    p.add_argument("--clients",type=int,default=8)
    p.add_argument("--warmup",type=int,default=30)
    p.add_argument("--duration",type=int,default=120)
    p.add_argument("--repeats",type=int,default=3)
    p.add_argument("--pilot-rates",nargs="+",type=int,default=[35,50,75])
    p.add_argument("--pilot-seconds",type=int,default=7)
    p.add_argument("--closed-clients",type=int,default=4)
    p.add_argument("--candidate-rate",type=int,default=100)
    p.add_argument("--exploratory-warmup",type=int,default=5)
    p.add_argument("--exploratory-duration",type=int,default=18)
    args=p.parse_args()
    if min(args.products,args.rate,args.clients,args.duration,args.repeats,args.closed_clients,args.candidate_rate,
           args.pilot_seconds,args.exploratory_duration,*args.pilot_rates)<1 or min(args.warmup,args.exploratory_warmup)<0:
        p.error("durations, rate, clients, and rows must be positive; warm-up may be zero")
    Phase1(args).run()


if __name__=="__main__":
    main()
