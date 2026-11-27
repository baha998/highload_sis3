#!/usr/bin/env python3
"""Summarize the final SIS #3 raw measurements and draw two cross-experiment charts."""
import argparse
import csv
import json
import re
import statistics
from pathlib import Path

from phase1_report import memory_mib

MIB = 1024**2
LAYOUTS = ("ordinary","daily","weekly")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def median(values):
    numbers=[x for x in values if x is not None]
    return statistics.median(numbers) if numbers else None


def med_fields(rows, fields):
    return {name:median(row.get(name) for row in rows) for name in fields}


def tails(stats, mode="pgbench"):
    fields=("p50_ms","p95_ms","p99_ms") if mode=="pgbench" else ("med","p(95)","p(99)")
    return {f"p{p}":stats.get(key) for p,key in zip((50,95,99), fields)}


def aggregate_tails(rows):
    return {**med_fields(rows,("p50","p95","p99")), "samples":[r.get("n",0) for r in rows]}


def samples(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def resources(path):
    rows=samples(path)
    use={}
    for role in ("primary","standby","pgbouncer","bench","api"):
        part=[item for row in rows for item in row.get("containers",[]) if f"-{role}-" in item["Name"]]
        if part:
            use[role+"_cpu"]=statistics.mean(float(p["CPUPerc"].rstrip("%")) for p in part)
            use[role+"_peak_mib"]=max(memory_mib(p["MemUsage"]) for p in part)
    use["db_peak_conns"]=max((row["db"]["connections"] for row in rows if "db" in row),default=None)
    use["sampler_errors"]=sum("sampler_error" in row for row in rows)
    return use


def interval_ms(raw):
    if raw is None:
        return None
    hours,minutes,seconds=raw.split(":")
    return 3_600_000*int(hours)+60_000*int(minutes)+1000*float(seconds)


def plan_nodes(node):
    yield node
    for child in node.get("Plans",[]):
        yield from plan_nodes(child)


def plan_meta(path):
    doc=read(path)[0]
    all_nodes=list(plan_nodes(doc["Plan"]))
    return {"planning_ms":doc["Planning Time"],"execution_ms":doc["Execution Time"],
            "relation_scans":len({n["Relation Name"] for n in all_nodes if "Relation Name" in n}),
            "node_types":[n["Node Type"] for n in all_nodes],
            "scan_output_rows":sum(n.get("Actual Rows",0)*n.get("Actual Loops",0)
                for n in all_nodes if "Relation Name" in n)}


def layout_data(raw):
    layouts={}
    for layout in LAYOUTS:
        base=raw/"partitioning"/layout
        runs=[read(p) for p in sorted(base.glob("rep-*/summary.json"))]
        info={"fixture":read(base/"fixture.json"),
              "plans":{q:plan_meta(base/f"plan-{q}.json") for q in ("pending","range")},
              "tps":median(x["pgbench_successful_tps"] for x in runs),
              "errors":sum(sum(r["failed_or_dropped"].values())-r["failed_or_dropped"].get("skipped",0) for r in runs),
              "skips":sum(r["failed_or_dropped"].get("skipped",0) for r in runs)}
        for name in ("pending","range","partition_insert"):
            info[name]=aggregate_tails([{**tails(r["samples"][name]),"n":r["samples"][name]["n"]} for r in runs])
        layouts[layout]=info
    return layouts


def retention_data(raw):
    output={}
    for layout in ("ordinary","weekly"):
        base=raw/"retention"/layout
        by_kind={}
        for context,key in (("isolated","isolated-cleanup"),("concurrent","cleanup")):
            rows=[read(p) for p in sorted(base.glob(f"rep-*/{key}.json"))]
            same={(r["eligible_fingerprint"],r["rows_removed"],r["remaining_expired"]) for r in rows}
            if len(rows)!=2 or len(same)!=1:
                raise ValueError("retention fixtures or repetitions differ")
            by_kind[context]=med_fields(rows,("seconds","window_cluster_wal_bytes","estimated_dead_tuples",
                "storage_reclaimed_bytes","rows_removed","partitions_removed"))
            by_kind["eligible_fingerprint"]=rows[0]["eligible_fingerprint"]
        summaries=[read(p) for p in sorted(base.glob("rep-*/summary.json"))]
        by_kind["tps"]=median(s["pgbench_successful_tps"] for s in summaries)
        by_kind["all"]=aggregate_tails([{**tails(x["samples"]["all"]),"n":x["samples"]["all"]["n"]} for x in summaries])
        by_kind["overlap"]=[{name:data for name,data in s["samples"].items() if name.endswith("_overlapping_cleanup")} for s in summaries]
        by_kind["errors"]=sum(sum(r["failed_or_dropped"].values())-r["failed_or_dropped"].get("skipped",0) for r in summaries)
        by_kind["skips"]=sum(r["failed_or_dropped"].get("skipped",0) for r in summaries)
        output[layout]=by_kind
    if output["ordinary"]["eligible_fingerprint"]!=output["weekly"]["eligible_fingerprint"]:
        raise ValueError("retention methods removed different data")
    return output


def pooling_data(raw):
    output={}
    for mode in ("new","direct","bouncer"):
        rows=[]
        for p in sorted(raw.glob(f"{mode}-*/summary.json")):
            j=read(p)
            rows.append({**j,**tails(j["latency_us"]),**resources(p.parent/"resources.jsonl")})
        output[mode]={**med_fields(rows,("p50","p95","p99","successful_tps","primary_cpu",
                         "primary_peak_mib","pgbouncer_cpu","pgbouncer_peak_mib")),
                     "db_peak_conns":[r["db_peak_conns"] for r in rows],
                     "errors":sum(r["errors"] for r in rows),"drops":sum(r["dropped"] for r in rows),
                     "completed":sum(r["completed"] for r in rows),
                     "per_run_p99":[r["p99"] for r in rows]}
    return output


def replica_data(raw):
    output={}
    for case in ("primary","replica"):
        rows=[]
        delays=[]
        lag=[]
        for p in sorted((raw/case).glob("*/k6.json")):
            j=read(p)
            folder=p.parent
            measure_file=folder/"resources.jsonl"
            fetched=[s for r in samples(measure_file) for s in r.get("replication",[])]
            lag.extend(fetched)
            metrics=(folder/"metrics.txt").read_text(encoding="utf-8")
            matches=re.findall(r'^catalog_db_query_duration_seconds_count\{outcome="ok",pool="replica"\}\s+(\S+)', metrics, re.M)
            fallbacks=re.findall(r"^catalog_replica_fallback_total (\S+)", metrics, re.M)
            rows.append({**resources(measure_file),
                "read":{**tails(j["read_duration"],"k6"),"n":j["read_duration"]["count"]},
                "write":{**tails(j["patch_duration"],"k6"),"n":j["patch_duration"]["count"]},
                "all_http_tps":j["http_reqs"]["rate"],"errors":j["http_req_failed"]["passes"],
                "dropped":j.get("dropped_iterations",{}).get("count",0),
                "replica_queries":int(float(matches[0])) if matches else 0,
                "fallback":int(float(fallbacks[0])) if fallbacks else 0})
            if (folder/"visibility.json").exists():
                delays.append(read(folder/"visibility.json"))
        active_lag=[interval_ms(item["replay_lag"]) for item in lag if item["replay_lag"] is not None]
        output[case]={**med_fields(rows,("all_http_tps","primary_cpu","primary_peak_mib","standby_cpu","standby_peak_mib")),
                      "read":aggregate_tails([row["read"] for row in rows]),
                      "write":aggregate_tails([row["write"] for row in rows]),
                      "errors":sum(r["errors"] for r in rows),
                      "dropped":sum(r["dropped"] for r in rows),
                      "replica_queries":sum(r["replica_queries"] for r in rows),
                      "fallbacks":sum(r["fallback"] for r in rows),
                      "lag_ms_max":max(active_lag,default=None),"lag_samples":len(active_lag),
                      "lag_bytes_max":max((x["lag_bytes"] for x in lag if x["lag_bytes"] is not None),default=None),
                      "visibility":delays}
    return output


def sync_data(raw):
    output={"fixture":read(raw/"fixture.json")}
    for case,plan in (("full_sync","full"),("flag","flag"),("watermark","watermark")):
        rows=[]
        for p in sorted((raw/case).glob("rep-*/summary.json")):
            stats=read(p)
            peer=read(p.parent/"work.json")
            group=stats["samples"]["all"]
            rows.append({**stats,**peer,**tails(group),"n":group["n"]})
        output[case]={**med_fields(rows,("pgbench_elapsed_seconds","rows_serialized","acknowledged",
                       "remaining_pending","rows_per_second","cluster_wal_bytes")),
                       "latency":aggregate_tails(rows),"plan":plan_meta(raw/f"plan-{plan}.json"),
                       "rows_per_transaction":median(r["rows_serialized"]/r["n"] for r in rows),
                       "wal_per_row":median(r["cluster_wal_bytes"]/r["rows_serialized"] for r in rows)}
    return output


def figures(root, result, phase_one):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    dest=root/"charts"
    dest.mkdir(exist_ok=True)
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":11,"axes.spines.top":False,
                         "axes.spines.right":False,"axes.edgecolor":"#BCCAD8","text.color":"#223148"})
    p=result["partitioning"]
    r=result["replicas"]
    c=result["pooling"]
    e=result["retention"]
    def formal(variant,operation,column):
        with (phase_one/f"{variant}.csv").open(newline="",encoding="utf-8") as f:
            return median(float(row[column]) for row in csv.DictReader(f)
                          if row["scenario"]=="formal-fixed" and row["operation"]==operation)
    latency=[
        ("Index bundle · read p99",formal("baseline","reads","p99_ms"),formal("optimized","reads","p99_ms")),
        ("Outbox · ordinary → weekly range p99",p["ordinary"]["range"]["p99"],p["weekly"]["range"]["p99"]),
        ("Connections · new → pgxpool p99",c["new"]["p99"],c["direct"]["p99"]),
        ("API · primary → replica read p99",r["primary"]["read"]["p99"],r["replica"]["read"]["p99"]),
    ]
    costs=[
        ("Index storage · optimized vs baseline",formal("optimized","all","total_index_bytes_before")/
         formal("baseline","all","total_index_bytes_before")),
        ("Cleanup WAL · DROP vs DELETE",e["weekly"]["isolated"]["window_cluster_wal_bytes"]/e["ordinary"]["isolated"]["window_cluster_wal_bytes"]),
        ("Primary CPU · pgxpool vs new",c["direct"]["primary_cpu"]/c["new"]["primary_cpu"]),
        ("Primary CPU · replica vs primary only",r["replica"]["primary_cpu"]/r["primary"]["primary_cpu"]),
    ]
    fig,ax=plt.subplots(figsize=(10.5,4.9))
    for i,(label,before,after) in enumerate(latency):
        ax.plot([before,after],[i,i],color="#ABBACC",linewidth=2,zorder=1)
        ax.scatter(before,i,color="#50627A",s=52,label="Reference" if i==0 else None,zorder=2)
        ax.scatter(after,i,color="#037C71",s=52,marker="D",label="Compared layout" if i==0 else None,zorder=3)
    ax.set_yticks(range(len(latency)),[x[0] for x in latency])
    ax.invert_yaxis()
    ax.set_xscale("log")
    ax.set_xlabel("p99 latency (ms, log scale)")
    ax.grid(axis="x",alpha=.26)
    ax.legend(loc="upper left",bbox_to_anchor=(0,1.19),ncols=2,frameon=False)
    fig.suptitle("Representative latency comparisons",x=.03,ha="left",y=.97,fontsize=17,fontweight="bold")
    fig.text(.03,.025,"Each row compares its own workload. Phase 1 used one million products. Final probes used 500,000.",fontsize=9)
    fig.tight_layout(rect=(.03,.08,.98,.87))
    fig.savefig(dest/"latency-comparisons.png",dpi=160)
    plt.close(fig)

    fig,ax=plt.subplots(figsize=(10.4,4.8))
    ax.axvline(1,color="#718297",linestyle="--")
    for i,(label,value) in enumerate(costs):
        ax.plot([1,value],[i,i],color="#ABBACC",linewidth=2)
        ax.scatter(value,i,color="#037C71" if value<1 else "#AD512E",s=62,zorder=3)
        digits=3 if value<.1 else 2
        ax.annotate(f"{value:.{digits}f}×",(value,i),xytext=(8,7),textcoords="offset points",fontsize=10)
    ax.set_yticks(range(len(costs)),[x[0] for x in costs])
    ax.invert_yaxis()
    ax.set_xscale("log")
    ax.set_xlim(min(value for _,value in costs)*.65,max([1]+[value for _,value in costs])*1.4)
    ax.set_xlabel("Multiple of that row’s reference (log scale)")
    ax.grid(axis="x",alpha=.26)
    fig.suptitle("Cost trade-offs",x=.03,ha="left",y=.97,fontsize=17,fontweight="bold")
    fig.text(.03,.025,"1× marks the reference. Values below 1× indicate less storage, WAL or CPU for that row.",fontsize=9)
    fig.tight_layout(rect=(.03,.08,.98,.87))
    fig.savefig(dest/"cost-tradeoffs.png",dpi=160)
    plt.close(fig)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=Path("benchmarks/results/final"))
    parser.add_argument("--phase-one",type=Path,default=Path("benchmarks/results/phase-1"))
    a=parser.parse_args()
    raw=a.out/"raw"
    data={"partitioning":layout_data(raw/"sql"),
          "retention":retention_data(raw/"sql"),
          "pooling":pooling_data(raw/"pooling"),
          "replicas":replica_data(raw/"replicas"),
          "sync":sync_data(raw/"sql"/"sync")}
    with (a.phase_one/"raw"/"formal-pooled.csv").open(newline="",encoding="utf-8") as evidence:
        assert {row["variant"] for row in csv.DictReader(evidence)}=={"baseline","optimized","over-indexed"}
    (a.out/"measurements.json").write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    figures(a.out,data,a.phase_one)


if __name__=="__main__":
    main()
