"""Independent local audit of a frozen edition. Do not log any source values."""
from collections import Counter,defaultdict
from pathlib import Path
from itertools import product,combinations
import re
from openpyxl import load_workbook
from privacy import digest,encoded,read,rows,norm,private
from e05 import args

IDS=("BD-2.1","ML-2.1","ML-2.2","ML-2.3")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def verify(reg,run,books,criteria,dest,reference=True):
    dest=private(dest)
    edition=dest/"edition"
    control=dest/"control"
    dev=dest/"development"
    manifest=read(edition/"manifest.json")
    stamp=manifest.pop("edition_id")
    check(stamp==digest(encoded(manifest)),"edition")
    for folder in (dev,edition):
        info=read(folder/"manifest.json")
        check(info["edition_id"]==stamp,"release")
        check({p.name for p in folder.iterdir()}==set(info["files"])|{"manifest.json"},"unexpected file")
        for f,h in info["files"].items():
            check(digest((folder/f).read_bytes())==h,"version")
            if folder==dev and f!="pairs_72.json":
                check((folder/f).read_bytes()==(edition/f).read_bytes(),"different copies")
    check(read(edition/"criteria.json")==read(criteria),"criteria")
    cross=read(control/"crosswalk.json")
    meta=manifest["profiles"]
    ids=[r["candidate_id"] for r in meta]
    check(len(ids)==len(set(ids))==30 and set(ids)==set(cross),"unique profiles")
    check(read(edition/"first_12.json")==ids[:12] and read(edition/"extended_30.json")==ids,"lists")
    check([cross[k]["application_id"] for k in ids[:12]]==
          [a["application_id"] for a in read(run/"E05/first_12.json")],"initial cohort")
    for n,folder in [(12,edition),(18,dev),(30,edition)]:
        pairs=read(folder/f"pairs_{4*n}.json")
        check(len(pairs)==4*n and {(p["candidate_id"],p["requirement_id"]) for p in pairs}
              ==set(product(ids[:n],IDS)),"matrix")
    for k in ("candidate_id","application_id","document_id","file_hash","source_version"):
        check(len({x[k] for x in cross.values()})==30,"duplicate")
    raw={x["application_id"]:x for x in rows(reg/"applications.csv")}
    original=read(run/"journal.json")
    eligible={r["application_id"]:r for r in original if r["eligible"]}
    skipped=read(control/"exclusions.json")
    retained={v["application_id"] for v in cross.values()}
    check(not retained.intersection(skipped) and retained|set(skipped)==set(eligible),"exclusions")
    parts={cross[k]["candidate_id"]:int(i>=18) for i,k in enumerate(ids)}
    adj=defaultdict(set)
    edges=read(control/"edges.json")
    weak=read(control/"possible_titles.json")
    for a,b,tags in edges:
        adj[a].add(b)
        adj[b].add(a)
    reached={k for k in parts if parts[k]==0}
    todo=list(reached)
    while todo:
        for x in adj[todo.pop()]-reached:
            reached.add(x)
            todo.append(x)
    check(not any(parts.get(x)==1 for x in reached),"component crosses split")
    check(not any(a in parts and b in parts and parts[a]!=parts[b] for a,b in weak),"title crosses split")
    sheets={}
    for s,path in zip(read(reg/"sources.json"),books,strict=True):
        check(digest(path.read_bytes())==s["sha256"],"source")
        wb=load_workbook(path,read_only=True,data_only=True,keep_links=False)
        sheets[s["cohort_id"]]=list(wb[s["sheet"]].values)
        wb.close()
    num=Counter()
    masks=Counter()
    lengths=[]
    rawtexts=[]
    identities=[set(),set()]
    person_contacts=[set(),set()]
    for i,k in enumerate(ids):
        side=int(i>=18)
        origin=cross[k]
        aid=origin["application_id"]
        rec=raw[aid]
        check(rec["selected"]==rec["ml"]=="True" and rec["cross_season"]=="False","E01 selection")
        check(rec["candidate_id"]==origin["candidate_id"] and rec["cohort_id"]==("2026/27" if side else "2025/26"),"cohort")
        check(meta[i]["split"]==("reserve" if side else "development"),"split")
        link=eligible[aid]
        check(link["file_hash"]==origin["file_hash"] and link["match"]=="corroborated","CV match")
        src=read(run/"texts"/(origin["file_hash"]+".json"))
        check(src["text_version"]==origin["source_version"]==digest(encoded(src["segments"])),"source text")
        sheet=sheets[rec["cohort_id"]]
        row=sheet[int(rec["source_row"])-1]
        identities[side].add(rec["isu"])
        for j in (9,10,11):
            contact=norm(row[j]).strip()
            if len(contact)>6:
                person_contacts[side].add(contact)
        pkg=read(edition/(k+".json"))
        check(digest(encoded(pkg))==meta[i]["profile_sha256"],"profile")
        check(pkg["application"]["candidate_id"]==k and pkg["application"]["roles"]==["ML Engineer"],"role")
        cv,form=pkg["documents"]
        check(len(cv["segments"])==len(src["segments"]),"pages")
        for idx,d in enumerate((cv,form)):
            check(digest(encoded(d["segments"]))==d["text_version"]==meta[i]["versions"][idx],"text version")
            for n,s in enumerate(d["segments"],1):
                check((s["page"]==n and s["field"] is None) if not idx else s["page"] is None,"location")
                original_text=str(row[sheet[0].index(s["field"])]) if idx else src["segments"][n-1]["text"]
                lines=original_text.splitlines()
                changed=s["text"].splitlines()
                check(len(lines)==len(changed) and all(y==x or y=="[скрыто]" for x,y in zip(lines,changed)),"masked text")
        plain="\n".join(s["text"] for d in (cv,form) for s in d["segments"])
        check(not re.search(r"@|https?://|www\.|\d{6,}|(?:\d[ ()+.-]*){10,}",plain,re.I),"contact pattern")
        for j in (1,2,9,10,11):
            v=norm(row[j]).strip().removesuffix(".0")
            if len(v)>=5:
                check(v not in norm(plain),"source identifier")
        rawtext="\n".join(s["text"] for s in src["segments"])+"\n"+str(row[17] or "")
        rawtexts.append(norm(rawtext))
        masks.update(t[-1] for t in origin["masks"])
        num[side,rec["exp"]]+=1
        if i<12:
            num[2,rec["exp"]]+=1
            lengths.append(len(str(row[17] or "").strip()))
    check(not identities[0]&identities[1] and not person_contacts[0]&person_contacts[1],"contact overlap")
    root=Path(__file__).resolve().parent
    files=list(root.iterdir())
    allowed={"privacy.py","verify.py","e05.py","overlap.py","test_e05.py","quotes.cjs","README.md","SUMMARY.md"}
    check(all(f.name in allowed and f.is_file() and not f.is_symlink() for f in files),"unexpected project files")
    public=norm("\n".join(f.read_text(encoding="utf8") for f in files))
    check(not re.search(r"https?://|[\w.+-]+@[\w.-]+\.[a-z]{2,}|[0-9a-f]{32}",public),"public identifiers")
    for r in rows(reg/"links_50.csv"):
        check(norm(r["url"]) not in public,"personal URL")
    for r in raw.values():
        check(not r["isu"] or r["isu"] not in public,"number in project")
    for data in sheets.values():
        for row in data[1:]:
            if not row[0]:
                continue
            for col in (1,9,10,11,16,17):
                val=norm(row[col]).strip()
                if len(val)>=(7 if col<12 else 45):
                    check(val not in public,"source data in project")
    for f in (run/"texts").glob("*.json"):
        for seg in read(f)["segments"]:
            value=norm(seg["text"]).strip()
            if len(value)>=40:
                check(value not in public,"CV text in project")
    for entry in read(run/"inventory.json"):
        check(norm(Path(entry["name"]).name) not in public,"CV filename")
    if reference:
        check(len({x["component"] for x in cross.values()})==27,"component count")
        check(all(r["application_id"] in retained for r in read(run/"E05/extended_30.json")[:18]),"development retained")
        check(len(set(x["application_id"] for x in read(run/"E05/extended_30.json"))&retained)==23,"retained")
    # Independent character-shingle check on the unmasked source texts.
    chars=[re.sub(r"\s+"," ",s) for s in rawtexts]
    shingles=[{s[i:i+35] for i in range(len(s)-34)} for s in chars]
    high=max(len(x&y)/max(1,min(len(x),len(y))) for x in shingles[:18] for y in shingles[18:])
    check(high<.55,"close texts")
    print("verified",len(ids),"max similarity",round(high,3),"counts",dict(num),
          "inside",sum(a in parts and b in parts for a,b,t in edges),
          "same side titles",sum(a in parts and b in parts for a,b in weak),
          "length bins",Counter(0 if not n else 1 if n<100 else 2 if n<500 else 3 for n in lengths))
    return num,high


if __name__=="__main__":
    import sys
    fresh = sys.argv[-1:] == ["--new-run"]
    if fresh:
        sys.argv.pop()
    verify(*args(), reference=not fresh)
