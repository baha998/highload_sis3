#!/usr/bin/env python3
"""Independently reconcile published benchmark rows with pgbench samples."""
import argparse
import collections
import csv
import gzip
import json
import math
from pathlib import Path

from phase1 import FORMAL, WRITES


def json_at(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def verify_run(root, rows):
    reference=rows[0]
    measurement=root/reference["source"]
    folder=measurement.parent
    params=json_at(folder/"parameters.json")
    assert (params["warmup_seconds"],params["configured_seconds"])==(30,120), folder
    expected=collections.defaultdict(list)
    outcomes=collections.defaultdict(collections.Counter)
    with gzip.open(folder/"samples.log.gz","rt",encoding="utf-8") as raw:
        for line in raw:
            fields=line.split()
            key=params["workloads"][int(fields[3])].split("@")[0]
            for op in ("all","writes" if key in WRITES else "reads",key):
                token=fields[2]
                if token.isdecimal():
                    expected[op].append(int(token))
                else:
                    outcomes[op][token]+=1
    for row in rows:
        name=row["operation"]
        elapsed=sorted(expected[name])
        n=len(elapsed)
        assert int(row["successes"])==n,(folder,name,"success count")
        assert int(row["dropped"])==outcomes[name]["skipped"],(folder,name,"skips")
        assert int(row["errors"])==sum(outcomes[name].values())-outcomes[name]["skipped"],(folder,name,"errors")
        if n:
            for q in (50,95,99):
                rank=math.ceil(n*q/100)-1
                assert float(row[f"p{q}_ms"])==elapsed[rank]/1000,(folder,name,q)
    state=json_at(folder/"after.json")
    product=next(x for x in state["relations"] if x["name"]=="products")
    outbox=next(x for x in state["relations"] if x["name"]=="outbox")
    totals={r["operation"]:int(r["successes"]) for r in rows}
    assert product["n_tup_ins"]==totals.get("insert",0), folder
    assert product["n_tup_upd"]==totals.get("update_price",0)+totals.get("update_description",0), folder
    assert outbox["n_tup_ins"]==totals.get("writes",0), folder
    return outcomes["all"]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=Path("benchmarks/results/phase-1"))
    a=p.parse_args()
    dataset=json_at(a.out/"raw"/"dataset.json")
    assert dataset["products"]==1_000_000
    assert sum(row["products"] for row in dataset["category_distribution"])==dataset["products"]
    assert sum(row["products"] for row in dataset["brand_distribution"])==dataset["products"]
    assert dataset["in_stock"]+dataset["out_of_stock"]==dataset["products"]
    expected=None
    failed=0
    dropped=0
    rates=set()
    for variant in FORMAL:
        hashes=json_at(a.out/"query-plans"/variant/"result-fingerprints.json")
        if expected is None:
            expected=hashes
        assert hashes==expected,f"{variant} SELECT result fingerprints differ"
        groups=collections.defaultdict(list)
        with (a.out/f"{variant}.csv").open(newline="",encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row["scenario"]=="formal-fixed":
                    assert row["status"]=="completed", row["source"]
                    groups[int(row["repetition"])].append(row)
                    rates.add(int(row["offered_tps"]))
        assert set(groups)=={1,2,3},(variant,"repetition count")
        for rows in groups.values():
            outcomes=verify_run(a.out,rows)
            dropped+=outcomes["skipped"]
            failed+=sum(outcomes.values())-outcomes["skipped"]
    assert len(rates)==1 and min(rates)>0
    for number in range(1,7):
        assert any((a.out/"charts").glob(f"0{number}-*.png")),(number,"missing chart")
    print(f"Verified 9 formal runs, per-script nearest-rank tails and write/outbox accounting. Errors: {failed}. Skips: {dropped}.")


if __name__=="__main__":
    main()
