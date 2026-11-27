#!/usr/bin/env python3
"""Compact SQL experiments for outbox layouts, retention and synchronization."""
import argparse
import json
import re
import subprocess
import uuid

from bench import Lab, ROOT, SQL, command, dump

MIX = ("range@40", "pending@45", "partition_insert@15")
READ = MIX[:2]
LAYOUTS = ("ordinary", "daily", "weekly")
CUTOFF = "2026-01-05 00:00:00+00"
RANGE = (ROOT/"benchmarks/sql/workloads/range.sql").read_text().strip().rstrip(";")
PENDING = (ROOT/"benchmarks/sql/workloads/pending.sql").read_text().strip().rstrip(";")
FULL = (ROOT/"benchmarks/sql/workloads/full_sync.sql").read_text().strip().rstrip(";")


class FinalLab(Lab):
    def create_database(self, db, template=None):
        if not template or not re.fullmatch(r"[a-z0-9_]+", db) or not re.fullmatch(r"[a-z0-9_]+", template):
            raise ValueError("expected a safe benchmark clone and template")
        self.psql("postgres", sql=f"SET statement_timeout=0;\nCREATE DATABASE {db} TEMPLATE {template} STRATEGY FILE_COPY")

    def outbox_state(self, db):
        return json.loads(self.psql(db, sql=f"""
            SELECT json_build_object('events',count(*),'pending',count(*) FILTER(WHERE processed_at IS NULL),
              'expired',count(*) FILTER(WHERE created_at<'{CUTOFF}'),
              'expired_pending',count(*) FILTER(WHERE created_at<'{CUTOFF}' AND processed_at IS NULL),
              'expired_fingerprint',sum(hashtextextended(events::text,0)) FILTER(WHERE created_at<'{CUTOFF}'),
              'fingerprint',sum(hashtextextended(events::text,0))::text,
              'leaf_tables',(SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='outbox_lab' AND c.relname LIKE 'events%' AND c.relkind='r'),
              'bytes',(SELECT sum(pg_total_relation_size(c.oid)) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='outbox_lab' AND c.relname LIKE 'events%' AND c.relkind='r'))
            FROM outbox_lab.events;""", terse=True))

    def pgbench_window(self, db, folder, workloads, rep, *, warm, rate, clients, cleanup=None, transactions=None, checkpoint=None):
        folder.mkdir(parents=True)
        prefix="/tmp/sis3-final-"+uuid.uuid4().hex
        seed=3721+rep
        def args(mix, seconds, log=None, limit=None):
            values=self.pgbench_command(db,mix,seconds,clients,rate,seed,log)
            if limit is not None:
                ix=values.index("-T",values.index("pgbench"))
                values[ix:ix+2]=["-t",str(limit)]
            if checkpoint is not None:
                values[values.index("checkpoint=0")]=f"checkpoint={checkpoint}"
            return values
        if warm:
            with (folder/"warmup.txt").open("w",encoding="utf-8") as log:
                command(args(warm,self.a.warmup),stdout=log,stderr=subprocess.STDOUT)
        start=self.lsn("postgres")
        detail=None
        with self.sampler(folder,db,("primary","bench")):
            with (folder/"pgbench.txt").open("w",encoding="utf-8") as log:
                with subprocess.Popen(args(workloads,self.a.duration,prefix,transactions),cwd=ROOT,
                                      stdout=log,stderr=subprocess.STDOUT) as process:
                    if cleanup:
                        # Wait for a pgbench connection before timing the operation.
                        self.wait_for(lambda: bool(self.psql("postgres",sql=f"SELECT 1 FROM pg_stat_activity WHERE datname='{db}' AND application_name='pgbench' LIMIT 1",terse=True).strip()),
                                      seconds=8)
                        try:
                            detail=cleanup()
                        except Exception:
                            process.wait()
                            raise
                        dump(folder/"cleanup.json",detail)
                    code=process.wait()
        end=self.lsn("postgres")
        times=(detail["start_epoch"],detail["end_epoch"]) if detail else None
        stats=self.parse_pgbench(folder,prefix,workloads,times)
        pgbench=(folder/"pgbench.txt").read_text(encoding="utf-8")
        match=re.search(r"^tps = ([0-9.]+)",pgbench,re.M)
        count=stats["samples"].get("all",{}).get("n",0)
        stats["pgbench_successful_tps"]=float(match[1]) if match else None
        stats["pgbench_elapsed_seconds"]=count/float(match[1]) if match and float(match[1]) else None
        stats["cluster_wal_bytes"]=self.wal_difference("postgres",start,end)
        stats["pgbench_exit_code"]=code
        stats["status"]="completed" if code==0 and match and (transactions is None or count==transactions) else "incomplete"
        stats["clients"]=clients
        stats["offered_tps"]=rate
        dump(folder/"summary.json",stats)
        if stats["status"]!="completed":
            raise RuntimeError(f"pgbench failed or incomplete, see {folder}")

    def layout_run(self, template, layout, rep, before, retention):
        key="retention" if retention else "partitioning"
        folder=self.out/key/layout/f"rep-{rep}"
        print(f"{key} {layout} repetition {rep}",flush=True)
        with self.database(template) as db:
            if retention:
                self.disable_lab_autovacuum(db)
            self.pgbench_window(db,folder,MIX,rep,warm=READ,rate=self.a.rate,clients=self.a.clients,
                                cleanup=(lambda: self.purge(db,layout,before)) if retention else None)
            dump(folder/"fixture.json",before)
            dump(folder/"after.json",self.outbox_state(db))
        if retention:
            with self.database(template) as db:
                self.disable_lab_autovacuum(db)
                dump(folder/"isolated-cleanup.json",self.purge(db,layout,before))

    def disable_lab_autovacuum(self, db):
        self.psql(db,sql=r"""SELECT format('ALTER TABLE %I.%I SET (autovacuum_enabled=false)',n.nspname,c.relname)
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='outbox_lab' AND c.relname LIKE 'events%' AND c.relkind='r' \gexec""")

    def purge(self, db, layout, fixture):
        start=self.outbox_state(db)
        report=json.loads(self.psql(db,file=f"{SQL}/final_retention.sql",terse=True,values=(
            f"is_delete={str(layout=='ordinary').lower()}",f"eligible={start['expired']}")))
        report["eligible_before"]=start["expired"]
        report["eligible_fingerprint"]=start["expired_fingerprint"]
        report["total_bytes_before"]=start["bytes"]
        report["storage_reclaimed_bytes"]=start["bytes"]-report["total_bytes_after"]
        if (start["expired_pending"] or report["rejected"] or report["remaining_expired"]
                or report["rows_removed"]!=fixture["expired"] or start["expired_fingerprint"]!=fixture["expired_fingerprint"]):
            raise RuntimeError(f"retention eligibility or removal mismatch: {report}")
        return report

    def layouts(self):
        reference=None
        for layout in LAYOUTS:
            with self.database("catalog") as template:
                self.psql(template,file=f"{SQL}/partitions.sql")
                self.psql(template,file=f"{SQL}/partition_fixture.sql",values=(
                    f"partitioned={str(layout!='ordinary').lower()}",f"grain={layout}"))
                self.psql(template,sql="SET statement_timeout=0;\nCREATE INDEX events_created_at_idx ON outbox_lab.events(created_at);\nANALYZE outbox_lab.events;")
                fixture=self.outbox_state(template)
                if reference and any(fixture[key]!=reference[key] for key in ("events","expired","pending","fingerprint","expired_fingerprint")):
                    raise RuntimeError("outbox fixtures are not equivalent")
                reference=fixture
                folder=self.out/"partitioning"/layout
                folder.mkdir(parents=True)
                dump(folder/"fixture.json",fixture)
                self.plans(folder,template,{"range":RANGE,"pending":PENDING})
                for rep in range(1,self.a.repeats+1):
                    self.layout_run(template,layout,rep,fixture,False)
                    if layout!="daily":
                        self.layout_run(template,layout,rep,fixture,True)

    def sync_state(self, db):
        return json.loads(self.psql(db,sql="""SELECT json_build_object(
            'products',(SELECT count(*) FROM products),'outbox',count(*),
            'pending',count(*) FILTER(WHERE processed_at IS NULL),
            'checkpoint',min(id) FILTER(WHERE processed_at IS NULL)-1)
            FROM outbox""",terse=True))

    def synchronize(self):
        with self.database("catalog") as template:
            self.psql(template,file=f"{SQL}/final_sync_fixture.sql",values=(f"changed={self.a.changed}",))
            folder=self.out/"sync"
            folder.mkdir()
            state=self.sync_state(template)
            if state["pending"]!=self.a.changed:
                raise RuntimeError("synchronization fixture pending count mismatch")
            dump(folder/"fixture.json",state)
            check=state["checkpoint"]
            self.plans(folder,template,{
                "full":FULL,
                "flag":"SELECT id,product_id,product_version,payload FROM outbox WHERE processed_at IS NULL "
                       "AND available_at<=statement_timestamp() AND (leased_until IS NULL OR leased_until<=statement_timestamp()) ORDER BY id LIMIT 100",
                "watermark":f"SELECT id,product_id,product_version,payload FROM outbox WHERE id>{check} ORDER BY id LIMIT 100"})
            for mode in self.a.sync_modes:
                for rep in range(1,self.a.repeats+1):
                    dest=folder/mode/f"rep-{rep}"
                    print(f"sync {mode} repetition {rep}",flush=True)
                    with self.database(template) as db:
                        batches=self.a.changed//100 if mode!="full_sync" else None
                        with self.database(template) as warm:
                            args=self.pgbench_command(warm,(mode,),self.a.warmup,1,0,771)
                            args[args.index("checkpoint=0")]=f"checkpoint={check}"
                            dest.parent.mkdir(parents=True,exist_ok=True)
                            with (dest.parent/f"warmup-{rep}.txt").open("w",encoding="utf-8") as log:
                                command(args,stdout=log,stderr=subprocess.STDOUT)
                        self.pgbench_window(db,dest,(mode,),rep,warm=(),rate=0,clients=1,
                                            transactions=batches,checkpoint=check)
                        after=self.sync_state(db)
                        stats=json.loads((dest/"summary.json").read_text())
                        scans=stats["samples"]["all"]["n"]
                        rows=scans*state["products"] if mode=="full_sync" else scans*100
                        acked=state["pending"]-after["pending"]
                        if mode=="flag" and acked!=state["pending"]:
                            raise RuntimeError("flag drain failed to acknowledge all expected rows")
                        dump(dest/"work.json",{"rows_serialized":rows,"acknowledged":acked,
                            "rows_per_second":rows/stats["pgbench_elapsed_seconds"],"remaining_pending":after["pending"]})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",default="sis3-final")
    p.add_argument("--out",default="benchmarks/results/final/raw/sql")
    p.add_argument("--command",default="compact")
    p.add_argument("--warmup",type=int,default=5)
    p.add_argument("--duration",type=int,default=20)
    p.add_argument("--repeats",type=int,default=2)
    p.add_argument("--products",type=int,default=500000)
    p.add_argument("--changed",type=int,default=12000)
    p.add_argument("--clients",type=int,default=4)
    p.add_argument("--rate",type=int,default=150)
    p.add_argument("--stages",choices=("layouts","sync"),nargs="+",default=("layouts","sync"))
    p.add_argument("--sync-modes",choices=("full_sync","flag","watermark"),nargs="+",
                   default=("full_sync","flag","watermark"))
    args=p.parse_args()
    if args.project!="sis3-final" or min(args.warmup,args.duration,args.repeats,args.clients,args.rate,args.changed)<1 or args.changed%100:
        p.error("use the dedicated sis3-final project and positive parameters with changed rows divisible by 100")
    lab=FinalLab(args)
    count=int(lab.psql("catalog",sql="SELECT count(*) FROM products",terse=True))
    if count!=args.products or args.changed>count:
        raise ValueError("catalog fixture count does not match the configured experiment")
    lab.metadata()
    if "layouts" in args.stages:
        lab.layouts()
    if "sync" in args.stages:
        lab.synchronize()


if __name__=="__main__":
    main()
