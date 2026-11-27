#!/usr/bin/env python3
"""Build the Phase 1 review CSVs and PNG charts from preserved raw outputs."""
import argparse
import collections
import csv
import gzip
import json
import math
from pathlib import Path
import re
import statistics

from phase1 import CANDIDATES, FORMAL, WRITES
from bench import summarize

LABELS = {
    "lookup":"ID lookup", "list":"Category page", "stock":"In-stock page", "cursor":"Cursor page",
    "brand":"Brand / price page", "outbox_pending":"Pending outbox", "covering_card":"Card projection",
    "insert":"INSERT", "update_price":"Price UPDATE", "update_description":"Description UPDATE",
}
COLORS = {"baseline":"#58677E", "optimized":"#007F73", "over-indexed":"#B65535"}
READS = tuple(LABELS)[:6]
RESULT_NAMES = ("all", "reads", "writes", *READS, *WRITES, "covering_card")
MIB = 1024**2
CHANGED_INDEX = {
    "category-only":"add products_category_price_idx",
    "without-stock":"remove products_category_stock_price_idx",
    "without-brand":"remove products_category_brand_price_idx",
    "without-pending":"remove outbox_pending_idx",
    "covering-card":"add products_covering_card_idx",
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def csv_file(path, rows):
    if not rows:
        return
    with path.open("w",newline="",encoding="utf-8") as dest:
        writer=csv.DictWriter(dest,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def med(values):
    numbers=[v for v in values if v is not None]
    return statistics.median(numbers) if numbers else None


def div(x,y):
    return x/y if y else None


def memory_mib(label):
    value=re.match(r"([\d.]+)\s*(B|KiB|MiB|GiB|TiB)\b",label)
    return (float(value[1])*1024**(("B","KiB","MiB","GiB","TiB").index(value[2]))/MIB
            if value else None)


def resource_stats(path):
    samples=collections.defaultdict(list)
    connects=[]
    sampler_errors=0
    for text in path.read_text(encoding="utf-8").splitlines():
        line=json.loads(text)
        if "sampler_error" in line:
            sampler_errors+=1
        if "db" in line:
            connects.append(line["db"]["active"])
        for service in line.get("containers",[]):
            name=service["Name"]
            for role in ("bench","primary"):
                if f"-{role}-" in name:
                    samples[role].append((float(service["CPUPerc"].rstrip("%")),memory_mib(service["MemUsage"])))
    output={"sampler_errors":sampler_errors,"peak_pg_active":max(connects,default=None)}
    for role in ("primary","bench"):
        cpu,mem=zip(*samples[role]) if samples[role] else ([],[])
        output[f"{role}_samples"]=len(cpu)
        output[f"{role}_cpu_pct_mean"]=statistics.mean(cpu) if cpu else None
        output[f"{role}_cpu_pct_max"]=max(cpu,default=None)
        output[f"{role}_memory_mib_max"]=max((m for m in mem if m is not None),default=None)
    return output


def write_statement(query):
    q=" ".join(query.upper().split())
    if q.startswith("WITH P AS ( INSERT INTO PRODUCTS"):
        return "insert"
    if q.startswith("WITH P AS ( UPDATE PRODUCTS SET PRICE"):
        return "update_price"
    if q.startswith("WITH P AS ( UPDATE PRODUCTS SET DESCRIPTION"):
        return "update_description"
    return None


def relation(snapshot, table):
    return next(t for t in snapshot["relations"] if t["name"]==table)


def load_runs(root):
    rows=[]
    diagnostic_rows=[]
    usage_rows=[]
    for path in sorted((root/"raw"/"runs").glob("*/*/*/measurement.json")):
        folder=path.parent
        p=read(folder/"parameters.json")
        m=read(path)
        before=read(folder/"before.json")
        after=read(folder/"after.json")
        all_count=m["counters"].get("all",{}).get("status",{}).get("success",0)
        resource=resource_stats(folder/"resources.jsonl")
        successful_tps=m["pgbench_successful_tps"]
        run_time=div(all_count,successful_tps) if successful_tps else None
        statements=read(folder/"statements.json")
        wal_by_type=collections.Counter()
        calls_by_type=collections.Counter()
        for statement in statements:
            kind=write_statement(statement["query"])
            if kind:
                wal_by_type[kind]+=statement["wal_bytes"]
                calls_by_type[kind]+=statement["calls"]
        writes=m["counters"].get("writes",{}).get("status",{}).get("success",0)
        product=relation(after,"products")
        base_index_bytes=sum(table["index_bytes"] for table in before["relations"])
        common={
            "variant":p["variant"],"scenario":p["scenario"],"repetition":p["rep"],
            "status":m["status"],"pgbench_exit_code":m["pgbench_exit_code"],
            "clients":p["clients"],"offered_tps":p["rate"],
            "warmup_seconds":p["warmup_seconds"],"measurement_seconds":p["configured_seconds"],
            "pgbench_elapsed_seconds":run_time,"random_seed":p["seed"],
        }
        for name in RESULT_NAMES:
            record=m["counters"].get(name)
            if record is None:
                continue
            outcomes=record["status"]
            success=outcomes.get("success",0)
            dropped=outcomes.get("skipped",0)
            errors=sum(outcomes.values())-success-dropped
            rows.append({**common,
                "operation":name,"successes":success,"errors":errors,"dropped":dropped,
                "error_pct":div(100*errors,sum(outcomes.values())),"drop_pct":div(100*dropped,sum(outcomes.values())),
                "successful_ops_per_second":div(success,run_time),
                **{key:value for key,value in record["scheduled_ms"].items()},
                **{"active_"+key:value for key,value in record["active_ms"].items()},
                **{"schedule_lag_"+key:value for key,value in record["schedule_lag_ms"].items()},
                "db_bytes_before":before["database_bytes"],"db_bytes_after":after["database_bytes"],
                "total_index_bytes_before":base_index_bytes,
                "product_index_bytes_before":relation(before,"products")["index_bytes"],
                "outbox_index_bytes_before":relation(before,"outbox")["index_bytes"],
                "product_updates":product["n_tup_upd"],"product_hot_updates":product["n_tup_hot_upd"],
                "product_hot_pct":div(100*product["n_tup_hot_upd"],product["n_tup_upd"]),
                "cluster_wal_bytes_run":m["cluster_wal_bytes"],
                "cluster_wal_bytes_per_success_run":div(m["cluster_wal_bytes"],all_count),
                "cluster_wal_bytes_per_successful_write_run":div(m["cluster_wal_bytes"],writes),
                "statement_wal_bytes":(sum(wal_by_type.values()) if name=="writes" else wal_by_type[name] if name in WRITES else None),
                "statement_calls":(sum(calls_by_type.values()) if name=="writes" else calls_by_type[name] if name in WRITES else None),
                "statement_wal_bytes_per_success":(div(sum(wal_by_type.values()),success) if name=="writes" else
                                                    div(wal_by_type[name],success) if name in WRITES else None),
                **resource,"source":path.relative_to(root).as_posix(),
            })
        for item in statements:
            diagnostic_rows.append({**common,**item,"source":(folder/"statements.json").relative_to(root).as_posix()})
        for item in after["indexes"]:
            usage_rows.append({**common,**item,"source":(folder/"after.json").relative_to(root).as_posix()})
    return rows,diagnostic_rows,usage_rows


def plan_nodes(node,path="0"):
    yield path,node
    for i, child in enumerate(node.get("Plans",[])):
        yield from plan_nodes(child,f"{path}.{i+1}")


def plan_report(root):
    nodes=[]
    rows=[]
    for path in sorted((root/"query-plans").glob("*/*.json")):
        if path.name=="result-fingerprints.json":
            continue
        doc=read(path)[0]
        root_node=doc["Plan"]
        common={"variant":path.parent.name,"query":path.stem,"planning_ms":doc["Planning Time"],
                "execution_ms":doc["Execution Time"],"source":path.relative_to(root).as_posix()}
        all_nodes=list(plan_nodes(root_node))
        for pos,node in all_nodes:
            nodes.append({**common,"node_path":pos,"node_type":node["Node Type"],"relation":node.get("Relation Name"),
                "index":node.get("Index Name"),"estimated_rows_per_loop":node.get("Plan Rows"),
                "actual_rows_per_loop":node.get("Actual Rows"),"loops":node.get("Actual Loops"),
                "rows_removed_by_filter_per_loop":node.get("Rows Removed by Filter"),
                "rows_removed_by_index_recheck_per_loop":node.get("Rows Removed by Index Recheck"),
                "shared_hits_including_children":node.get("Shared Hit Blocks",0),
                "shared_reads_including_children":node.get("Shared Read Blocks",0),
                "heap_fetches":node.get("Heap Fetches"),"sort_method":node.get("Sort Method"),
                "wal_bytes_including_children":node.get("WAL Bytes",0)})
        rows.append({**common,"shape":" / ".join(n["Node Type"] for _,n in all_nodes),
            "indexes":", ".join(n["Index Name"] for _,n in all_nodes if n.get("Index Name")),
            "root_actual_rows":root_node.get("Actual Rows"),"root_estimated_rows":root_node.get("Plan Rows"),
            "shared_hits":root_node.get("Shared Hit Blocks",0),"shared_reads":root_node.get("Shared Read Blocks",0),
            "heap_fetches":sum(n.get("Heap Fetches",0) for _,n in all_nodes),
            "wal_bytes":root_node.get("WAL Bytes",0)})
    csv_file(root/"query-plans"/"plan-nodes.csv",nodes)
    csv_file(root/"query-plans"/"plan-summary.csv",rows)
    return rows


def index_cost_reports(root, rows):
    costs=[]
    for fp in sorted((root/"raw").glob("*-fixture.json")):
        variant=fp.name.removesuffix("-fixture.json")
        snapshot=read(fp)
        index_bytes=sum(t["index_bytes"] for t in snapshot["relations"])
        formal=[r for r in rows if r["scenario"]=="formal-fixed" and r["variant"]==variant and r["status"]=="completed"]
        scenario=("formal-fixed" if formal else "covering-projection" if variant=="covering-card" else
                  "candidate-fixed" if variant=="category-only" else "candidate-high-fixed")
        runs=formal or [r for r in rows if r["scenario"]==scenario and r["variant"]==variant and r["status"]=="completed"]
        def metric(operation,key):
            return med(r[key] for r in runs if r["operation"]==operation)
        costs.append({"variant":variant,"source_scenario":scenario,"fixture_database_bytes":snapshot["database_bytes"],
          "product_index_bytes":relation(snapshot,"products")["index_bytes"],
          "outbox_index_bytes":relation(snapshot,"outbox")["index_bytes"],
          "all_index_bytes":index_bytes,"measured_runs":sum(r["operation"]=="all" for r in runs),
          "successful_ops_per_second":metric("all","successful_ops_per_second"),
          "cluster_wal_bytes_per_successful_write":metric("all","cluster_wal_bytes_per_successful_write_run"),
          "product_hot_pct":metric("all","product_hot_pct"),
          **{f"{kind}_statement_wal_bytes_per_success":metric(kind,"statement_wal_bytes_per_success") for kind in WRITES},
          **{f"{kind}_p99_ms":metric(kind,"p99_ms") for kind in RESULT_NAMES if kind not in ("all","reads","writes")},
        })
    baseline=next(r["all_index_bytes"] for r in costs if r["variant"]=="baseline")
    snapshots={p.name.removesuffix("-fixture.json"):read(p) for p in (root/"raw").glob("*-fixture.json")}
    for row in costs:
        variant=row["variant"]
        control=("baseline" if variant in ("optimized","category-only") else
                 "optimized" if variant in ("over-indexed",*CANDIDATES) else None)
        row["relative_variant"]=control
        row["index_change"]=CHANGED_INDEX.get(variant)
        control_runs=[r for r in rows if r["variant"]==control and r["scenario"]==row["source_scenario"]
                      and r["operation"]=="all" and r["status"]=="completed"]
        control_wal=med(r["cluster_wal_bytes_per_successful_write_run"] for r in control_runs)
        candidate_wal=row["cluster_wal_bytes_per_successful_write"]
        row["matched_control_median_cluster_wal_bytes_per_successful_write"]=control_wal
        row["cluster_wal_bytes_per_successful_write_delta"]=(candidate_wal-control_wal
            if control_wal is not None and candidate_wal is not None else None)
        control_bytes=sum(x["index_bytes"] for x in snapshots[control]["relations"]) if control else None
        row["extra_index_bytes_vs_control"]=(row["all_index_bytes"]-control_bytes if control_bytes is not None else None)
        row["extra_index_bytes_vs_baseline"]=row["all_index_bytes"]-baseline
    csv_file(root/"index-cost.csv",costs)
    return costs


def pooled_formal(root):
    result=[]
    for variant in FORMAL:
        latencies=collections.defaultdict(collections.Counter)
        active=collections.defaultdict(collections.Counter)
        outcomes=collections.defaultdict(collections.Counter)
        repetitions=0
        pgbench_seconds=0
        for folder in sorted((root/"raw"/"runs"/"formal-fixed"/variant).glob("rep-*")):
            measurement=folder/"measurement.json"
            if not measurement.exists():
                continue
            m=read(measurement)
            if m["status"]!="completed":
                continue
            p=read(folder/"parameters.json")
            repetitions+=1
            pgbench_seconds+=m["counters"]["all"]["status"]["success"]/m["pgbench_successful_tps"]
            with gzip.open(folder/"samples.log.gz","rt",encoding="utf-8") as source:
                for line in source:
                    fields=line.split()
                    op=p["workloads"][int(fields[3])].split("@")[0]
                    elapsed=fields[2]
                    for group in ("all","writes" if op in WRITES else "reads",op):
                        outcomes[group]["success" if elapsed.isdigit() else elapsed]+=1
                        if elapsed.isdigit():
                            duration=int(elapsed)
                            latencies[group][duration]+=1
                            active[group][max(duration-int(fields[6]),0)]+=1
        for op in RESULT_NAMES:
            counts=outcomes[op]
            if not counts:
                continue
            successes=counts["success"]
            drops=counts["skipped"]
            result.append({"variant":variant,"operation":op,"contributing_repetitions":repetitions,
              "successes":successes,"errors":sum(counts.values())-successes-drops,"dropped":drops,
              "pooled_ops_per_second":div(successes,pgbench_seconds),
              **summarize(latencies[op]),
              **{"active_"+key:value for key,value in summarize(active[op]).items()}})
    csv_file(root/"raw"/"formal-pooled.csv",result)


def rank_statements(root, records):
    reports=[]
    for variant in FORMAL:
        grouped=collections.defaultdict(collections.Counter)
        for item in records:
            if item["variant"]!=variant or item["scenario"]!="formal-fixed" or item["status"]!="completed":
                continue
            stats=grouped[" ".join(item["query"].split())]
            for key in ("calls","total_exec_time","shared_blks_hit","shared_blks_read","shared_blk_read_time","wal_bytes"):
                stats[key]+=item[key]
        for stats in grouped.values():
            stats["mean_exec_time"]=stats["total_exec_time"]/stats["calls"]
        for metric in ("total_exec_time","mean_exec_time","calls","shared_blks_read"):
            items=sorted(grouped.items(),key=lambda pair:pair[1][metric],reverse=True)
            for rank,(query,stats) in enumerate(items[:10],1):
                reports.append({"variant":variant,"ranked_by":metric,"rank":rank,"query":query,
                                **{key:stats[key] for key in ("calls","total_exec_time","mean_exec_time",
                                "shared_blks_hit","shared_blks_read","shared_blk_read_time","wal_bytes")}})
    csv_file(root/"raw"/"pg-stat-rankings.csv",reports)


def chart_reports(root, rows, costs):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator

    out=root/"charts"
    out.mkdir(exist_ok=True)
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":11,"axes.labelcolor":"#253247",
        "axes.edgecolor":"#C8D3DC","axes.titlecolor":"#182538","text.color":"#253247",
        "xtick.color":"#253247","ytick.color":"#253247","axes.spines.top":False,"axes.spines.right":False,
        "figure.facecolor":"#FFFFFF","axes.facecolor":"#FFFFFF","axes.axisbelow":True})
    formal=[r for r in rows if r["scenario"]=="formal-fixed" and r["status"]=="completed"]
    closed=[r for r in rows if r["scenario"]=="exploratory-closed" and r["status"]=="completed"]
    if not formal:
        return
    rate=next(iter(formal))["offered_tps"]
    reps=min(sum(r["variant"]==v and r["operation"]=="all" for r in formal) for v in FORMAL)
    products=read(root/"raw"/"dataset.json")["products"]
    foot=f"{products:,} products  |  {rate} offered transactions/s  |  Median of {reps} run-level measurements"
    labels={"baseline":"Mandatory only","optimized":"Workload indexes","over-indexed":"Over-indexed"}

    def metric(data,variant,operation,field):
        return med(r[field] for r in data if r["variant"]==variant and r["operation"]==operation)

    def save(fig, name, title, note):
        fig.suptitle(title,fontsize=18,fontweight="bold",x=0.05,ha="left",y=.97)
        fig.text(.05,.025,note,fontsize=9,color="#45576D")
        fig.tight_layout(rect=(.03,.07,.98,.87))
        dest=out/f"{name}.png"
        fig.savefig(dest,dpi=150)
        plt.close(fig)

    def bars(ax, data, metrics, field, horizontal=False, log=False):
        width=.23
        positions=list(range(len(metrics)))
        for ordinal,variant in enumerate(FORMAL):
            values=[metric(data,variant,name,field) for name in metrics]
            locations=[i+(ordinal-1)*width for i in positions]
            for k,value in enumerate(values):
                if value is None or (log and value<=0):
                    values[k]=float("nan")
            kwargs={"color":COLORS[variant],"label":labels[variant]}
            if horizontal and log:
                ax.scatter(values,locations,s=39,marker=("o","s","D")[ordinal],zorder=3,**kwargs)
            elif horizontal:
                ax.barh(locations,values,width,**kwargs)
            else:
                ax.bar(locations,values,width,**kwargs)
        if horizontal:
            ax.set_yticks(positions,[LABELS.get(k,k) for k in metrics])
            ax.invert_yaxis()
            if log:
                ax.set_xscale("log")
            ax.grid(axis="x",color="#E5ECF1")
        else:
            ax.set_xticks(positions,[LABELS.get(k,k) for k in metrics])
            if log:
                ax.set_yscale("log")
            ax.grid(axis="y",color="#E5ECF1")

    def legend(fig, ax):
        handles,labels_here=ax.get_legend_handles_labels()
        fig.legend(handles,labels_here,loc="upper left",bbox_to_anchor=(.045,.906),ncols=3,frameon=False)

    fig,axes=plt.subplots(1,2,figsize=(13,5.3),sharey=True)
    for ax,p in zip(axes,("p95","p99")):
        bars(ax,formal,READS,f"{p}_ms",horizontal=True,log=True)
        ax.set_xlabel(f"{p} latency (ms, log scale)")
    axes[0].set_ylim(len(READS)-.5,-.5)
    legend(fig,axes[0])
    save(fig,"01-query-latency","Read query latency",foot)

    fig,axes=plt.subplots(1,2,figsize=(11,4.8))
    for ax,label,data in zip(axes,("Fixed arrivals","Closed-loop probe"),(formal,closed)):
        bars(ax,data,("reads",),"successful_ops_per_second")
        ax.set_title(label)
        ax.set_ylabel("Successful read transactions / s")
        ax.set_xticks([])
        for container in ax.containers:
            ax.bar_label(container,fmt="%.2f",padding=4,fontsize=9)
        ax.margins(y=.14)
    legend(fig,axes[0])
    save(fig,"02-read-throughput","Read throughput",foot+"  |  Closed loop uses one short run")

    fig,axes=plt.subplots(1,2,figsize=(12,5.2),sharey=True)
    for ax,p in zip(axes,("p95","p99")):
        bars(ax,formal,WRITES,f"{p}_ms",horizontal=True,log=True)
        ax.set_xlabel(f"{p} latency (ms, log scale)")
    axes[0].set_ylim(len(WRITES)-.5,-.5)
    legend(fig,axes[0])
    save(fig,"03-write-latency","Product write latency",foot)

    fig,ax=plt.subplots(figsize=(8.6,4.8))
    reference=[next(r for r in costs if r["variant"]==v) for v in FORMAL]
    pos=list(range(len(FORMAL)))
    product=[r["product_index_bytes"]/MIB for r in reference]
    outbox=[r["outbox_index_bytes"]/MIB for r in reference]
    totals=[r["all_index_bytes"]/MIB for r in reference]
    ax.bar(pos,product,color="#007F73",width=.48,label="Product indexes")
    ax.bar(pos,outbox,bottom=product,color="#AABBCB",width=.48,label="Outbox indexes")
    ax.bar(pos,[total-p-o for total,p,o in zip(totals,product,outbox)],
           bottom=[p+o for p,o in zip(product,outbox)],color="#50617A",width=.48,label="Brand and category")
    for i,total in enumerate(totals):
        ax.text(i,total+max(totals)*.025,f"{total:.2f}",ha="center")
    ax.set_ylim(0,max(totals)*1.17)
    ax.set_xticks(pos,[labels[v] for v in FORMAL])
    ax.set_ylabel("Allocated index storage (MiB)")
    ax.grid(axis="y",color="#E5ECF1")
    legend(fig,ax)
    save(fig,"04-index-storage","Index storage before writes",f"Catalog indexes on the initial {products:,}-product fixture")

    fig,ax=plt.subplots(figsize=(9.5,4.9))
    bars(ax,formal,WRITES,"statement_wal_bytes_per_success")
    ax.set_ylabel("Statement WAL bytes / successful write")
    ax.yaxis.set_major_locator(MaxNLocator(5))
    legend(fig,ax)
    save(fig,"05-wal","WAL generated by write statements",foot)

    fig,ax=plt.subplots(figsize=(8.7,4.9))
    hot=[metric(formal,v,"all","product_hot_pct") for v in FORMAL]
    upper=max([1]+[value for value in hot if value is not None])
    ax.bar(pos,[value if value is not None else float("nan") for value in hot],
           color=[COLORS[v] for v in FORMAL],width=.48)
    for i,value in enumerate(hot):
        ax.text(i,(value or 0)+upper*.035,f"{value:.1f}%" if value is not None else "N/A",ha="center")
    ax.set_ylim(0,upper*1.23)
    ax.set_xticks(pos,[labels[v] for v in FORMAL])
    ax.set_ylabel("HOT / all product updates (%)")
    ax.grid(axis="y",color="#E5ECF1")
    save(fig,"06-hot-ratio","Heap-only update ratio",foot+"  |  Price and description updates combined")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=Path("benchmarks/results/phase-1"))
    a=parser.parse_args()
    rows,statements,usage=load_runs(a.out)
    for variant in FORMAL:
        csv_file(a.out/f"{variant}.csv",[r for r in rows if r["variant"]==variant])
    csv_file(a.out/"raw"/"candidate-runs.csv",[r for r in rows if r["variant"] not in FORMAL])
    csv_file(a.out/"raw"/"pg-stat-statements.csv",statements)
    csv_file(a.out/"raw"/"index-usage.csv",usage)
    pooled_formal(a.out)
    rank_statements(a.out,statements)
    costs=index_cost_reports(a.out,rows)
    plan_report(a.out)
    chart_reports(a.out,rows,costs)


if __name__=="__main__":
    main()
