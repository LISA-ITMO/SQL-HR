import json
from events import HERE, FIELDS
from cases import CASES
from profile_events import gate

gold={c["id"]:c for c in CASES}
def read(name):
    rows=list(map(json.loads,(HERE/(name+".jsonl")).read_text(encoding="utf8").splitlines()))
    assert len(rows)==len(gold) and {r["id"] for r in rows}==set(gold)
    return rows

def metrics(rows,initial=False):
    result=dict(correct=0,strict=0,true_supported=[],false_supported=[],errors=[],wrong=[],conflicts=[],deferred=[])
    for row in rows:
        i=row["id"]
        c=gold[i]
        if "error" in row:
            result["errors"].append(i)
            continue
        r=row["initial"] if initial else row
        conflict=r["conflict"] not in (False,"none_detected")
        ok=r["actual"]==c["state"]
        result["correct"]+=ok
        result["strict"]+=ok and conflict==c["conflict"] and r["defer"]==c["defer"]
        if not ok: result["wrong"].append(i)
        if conflict: result["conflicts"].append(i)
        if r["defer"]: result["deferred"].append(i)
        if r["actual"]=="SUPPORTED": result["true_supported" if ok else "false_supported"].append(i)
    return result

if __name__=="__main__":
    rows=read("events")
    summary={k:metrics(read(k)) for k in ["hybrid_cases","hybrid_utf8_cases"]}
    summary.update(draft=metrics(rows,True),verified=metrics(rows))
    summary["calls"]=sum(len(r.get("trace",[])) for r in rows)
    summary["rub_by_stage"]=[round(sum(r["trace"][i]["usage"]["cost_rub"] for r in rows if "trace" in r),4) for i in (0,1)]
    for name in ("compact","compact_full"):
        batch=read(name)
        summary[name]=dict(metrics(batch),rub=sum(r["usage"]["cost_rub"] for r in batch))
    lookup={r["id"]:r for r in rows}
    checked=[]
    def verify():
        checked.append(item["id"])
        return lookup[item["id"]].get("initial",{"actual":None})
    decisions={}
    for item in batch:
        if "error" not in lookup[item["id"]]:
            assert item["evidence"]==lookup[item["id"]]["evidence"]
        decisions[item["id"]]=gate(item,verify)
    summary["replay"]=dict(decisions=decisions,checked=checked,
        correct=sum(v==gold[k]["state"] for k,v in decisions.items()),
        known_extra_rub=sum(lookup[k]["trace"][0]["usage"]["cost_rub"] for k in checked if "trace" in lookup[k]))
    for r in rows+batch+read("compact"):
        if "error" in r: continue
        c=gold[r["id"]]
        for e in r["evidence"]:
            s=e["source"]
            assert c[{"cv":"cv","form":"application"}[s["document_id"]]][s["start"]:s["end"]]==e["quote"]
    (HERE/"events_metrics.json").write_text(json.dumps(summary,indent=2),encoding="utf8")
    print(summary)
