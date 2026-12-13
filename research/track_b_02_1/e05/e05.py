"""Create one immutable local E05 edition. Python 3.10+."""
from privacy import read, rows, private, digest, encoded, save, clean, personal, norm
from overlap import Graph
from collections import Counter, defaultdict
from pathlib import Path
from openpyxl import load_workbook
import argparse
import re
import shutil

CELLS={"BD-2.1":"G31","ML-2.1":"G42","ML-2.2":"G43","ML-2.3":"G44"}
FIELDS=(12,13,14,15,16,17,19)


def rubric(path):
    d=read(path)
    req=d["requirements"]
    if d["role"]!="ML Engineer" or len(req)!=4 or {r["requirement_id"]:r["source"]["cell"] for r in req}!=CELLS:
        raise ValueError("Check rubric version")
    return d


def pairs(ids):
    result=[dict(candidate_id=p,requirement_id=r) for p in ids for r in CELLS]
    if len(set((x["candidate_id"],x["requirement_id"]) for x in result))!=len(ids)*4:
        raise ValueError("Duplicate pairs")
    return result


def gather(reg,run,books):
    graph=Graph()
    allrows={}
    people=defaultdict(set)
    apps=rows(reg/"applications.csv")
    lookup={r["application_id"]:r for r in apps}
    for ref,b in zip(read(reg/"sources.json"),books,strict=True):
        if digest(b.read_bytes())!=ref["sha256"]:
            raise ValueError("Wrong E01 source version")
        wb=load_workbook(b,read_only=True,data_only=True,keep_links=False)
        sheet=list(wb[ref["sheet"]].values)
        wb.close()
        for app in apps:
            if app["cohort_id"]!=ref["cohort_id"]:
                continue
            aid=app["application_id"]
            row=sheet[int(app["source_row"])-1]
            if row[0].isoformat()!=app["submitted"]:
                raise ValueError("Timestamp mismatch")
            allrows[aid]=(row,sheet[0])
            who=app["candidate_id"] or "unlinked-"+aid
            graph.identity(who,row)
            people[who].update(personal(row))
            # Compare the same questionnaire fields across versions, never concatenate answers for annotation.
            for j in (16,17,18,19):
                if row[j]:
                    graph.content(who,str(row[j]),"form")
    journal=read(run/"journal.json")
    docs={}
    for rec in journal:
        if "file_hash" not in rec:
            continue
        aid=rec["application_id"]
        who=lookup[aid]["candidate_id"] or "unlinked-"+aid
        h=rec["file_hash"]
        path=run/"ocr"/(h+".json")
        d=read(path if path.exists() else run/"texts"/path.name)
        if d["file_hash"]!=h or (d["segments"] and digest(encoded(d["segments"]))!=rec["text_version"]):
            raise ValueError("Document version mismatch")
        graph.put(who,"file",h)
        graph.put(who,"same_text",d.get("text_version"))
        if (who,h) not in graph.seen:
            graph.seen.add((who,h))
            graph.content(who,"\n".join(s["text"] for s in d["segments"]),"cv")
        if rec["eligible"]:
            if not (lookup[aid]["selected"]==lookup[aid]["ml"]=="True" and
                    rec["match"]=="corroborated" and rec["cross_season"]=="False"
                    and d["status"]=="ok" and d["format"]=="pdf" and rec["candidate_id"]):
                raise ValueError("Inconsistent E02 flag")
            docs[aid]=(rec,d)
    reasons=graph.finish()
    return graph,people,allrows,lookup,docs,reasons


def make_profile(code,source,row,headers,names):
    aid="A"+code[1:]
    def doc(kind,segments):
        cv=kind=="cv"
        return dict(document_id=("CV-" if cv else "FORM-")+code,application_id=aid,
                    document_type=kind,filename=kind+(".pdf" if cv else ".xlsx"),
                    text_version=digest(encoded(segments)),segments=segments)
    masks=[]
    pages=[]
    for s in source["segments"]:
        text,marks=clean(s["text"],names,s["page"]==1)
        masks.extend(("cv",s["page"],*m) for m in marks)
        pages.append(dict(s,text=text))
    form=[]
    for j in FIELDS:
        if row[j] is None or not str(row[j]).strip():
            continue
        text,marks=clean(str(row[j]),names)
        masks.extend(("form",j,*m) for m in marks)
        form.append(dict(field=headers[j],page=None,text=text))
    if not form:
        raise ValueError("Empty form")
    application=dict(candidate_id=code,application_id=aid,roles=["ML Engineer"])
    return application,[doc("cv",pages),doc("application_form",form)],masks


RESULT_README = """# E05 · Как пользоваться выборкой

**Для разметки — `edition/`.** Откройте `first_12.json` и `pairs_48.json` для первых 12 профилей.
Для всех 30 используйте `extended_30.json` и `pairs_120.json`. Первые 12 уже входят в эти 30.
По ID из списка откройте одноимённый JSON с резюме и ответами анкеты. Используйте одну версию из `manifest.json`.

**Для разработки — `development/`.** Работайте только с этими 18 профилями и `pairs_72.json`.
Это часть той же выборки. Остальные 12 оставьте для независимой проверки.

**Для внутренней сверки — `control/`.** Здесь можно проверить связи с исходными заявками,
причины исключений и совпадения людей, документов и проектов. Не передавайте эту папку разметчикам.

Все три папки конфиденциальны. Храните их локально вне Git. Результаты разметки сохраняйте отдельно.
"""


def build(reg,run,books,criteria,dest):
    dest=private(dest)
    if dest.exists():
        raise FileExistsError("New edition required")
    rub=rubric(criteria)
    graph,people,source,apps,docs,reasons=gather(reg,run,books)
    original=read(run/"E05/extended_30.json")
    first=read(run/"E05/first_12.json")
    if len(first)!=12 or first!=original[:12] or len(original)!=30:
        raise ValueError("Check E02 selection")
    priority=[x["application_id"] for x in original]
    chosen=[]
    groups={}
    taken=set()
    dev=set()
    hard={"email","handle","name","phone","file","same_text","near_document"}
    excluded={}
    mapping={}
    packages={}
    counts=Counter()
    for season,limit in [("2025/26",18),("2026/27",12)]:
        for aid in priority+sorted(set(docs)-set(priority)):
            if apps[aid]["cohort_id"]!=season:
                continue
            if aid not in docs:
                raise ValueError("Missing selected profile")
            r,d=docs[aid]
            who=r["candidate_id"]
            group=graph.find(who)
            if who in taken or any(graph.edges.get(tuple(sorted((who,t))),set()) & hard for t in taken):
                excluded[aid]="identity_or_document"
                continue
            if group in groups and groups[group]!=season:
                excluded[aid]="linked_component"
                continue
            if season=="2026/27" and graph.weak[who] & dev:
                excluded[aid]="possible_shared_title"
                continue
            if counts[season]>=limit:
                excluded[aid]="quota"
                continue
            code=f"P{len(chosen)+1:03}"
            row,headers=source[aid]
            app,documents,masks=make_profile(code,d,row,headers,people[who])
            app["cohort_id"]=season
            if any(not s["text"].replace("[скрыто]","").strip() for s in documents[0]["segments"]):
                excluded[aid]="empty_after_mask"
                continue
            counts[season]+=1
            groups[group]=season
            taken.add(who)
            if season=="2025/26":
                dev.add(who)
            pkg=dict(application=app,documents=documents)
            packages[code]=pkg
            mapping[code]=dict(application_id=aid,candidate_id=who,document_id=r["document_id"],
                               source_row=r["source_row"],source_date=r["submitted"],file_hash=r["file_hash"],
                               source_version=r["text_version"],component=group,project_id=None,masks=masks)
            chosen.append(dict(candidate_id=code,application_id=app["application_id"],cohort_id=season,
                               split="development" if season=="2025/26" else "reserve",
                               role_id="ML Engineer",profile_sha256=digest(encoded(pkg)),
                               versions=[x["text_version"] for x in documents]))
    print("eligible",len(docs),"components",len({graph.find(r["candidate_id"]) for r,d in docs.values()}),
          "evidence",dict(reasons),"selection",dict(counts),"excluded",dict(Counter(excluded.values())))
    if len(chosen)!=30 or any(mapping[x["candidate_id"]]["application_id"]!=priority[i] for i,x in enumerate(chosen[:12])):
        raise ValueError("Review initial selection")
    ids=[x["candidate_id"] for x in chosen]
    secret=dest/"control"
    edition=dest/"edition"
    secret.mkdir(parents=True,mode=0o700)
    edition.mkdir()
    save(secret/"crosswalk.json",mapping)
    save(secret/"exclusions.json",excluded)
    save(secret/"edges.json",[[a,b,sorted(tags)] for (a,b),tags in graph.edges.items()])
    save(secret/"possible_titles.json",[[a,b] for a,others in graph.weak.items() for b in sorted(others) if a<b])
    save(secret/"components.json",{k:graph.find(k) for k in graph.parent})
    for code,pkg in packages.items():
        save(edition/(code+".json"),pkg)
    save(edition/"criteria.json",rub)
    save(edition/"pairs_48.json",pairs(ids[:12]))
    save(edition/"pairs_120.json",pairs(ids))
    save(edition/"first_12.json",ids[:12])
    save(edition/"extended_30.json",ids)
    manifest=dict(profiles=chosen,rubric_version=rub["rubric_version"],status=rub["status"],
                  files={f.name:digest(f.read_bytes()) for f in sorted(edition.iterdir())})
    manifest["edition_id"]=digest(encoded(manifest))
    save(edition/"manifest.json",manifest)
    # Pin a development-only view. Do not copy holdout materials to it.
    view=dest/"development"
    view.mkdir()
    for name in [x+".json" for x in ids[:18]]+["criteria.json","pairs_48.json","first_12.json"]:
        shutil.copyfile(edition/name,view/name)
    save(view/"pairs_72.json",pairs(ids[:18]))
    save(view/"manifest.json",dict(edition_id=manifest["edition_id"],profiles=chosen[:18],
                                  files={p.name:digest(p.read_bytes()) for p in sorted(view.iterdir())}))
    old=sum(m["application_id"] in priority for m in mapping.values())
    (dest / "README.md").write_text(RESULT_README, encoding="utf-8")
    print("retained",old,"packs",len(ids),"pairs",len(pairs(ids[:12])),len(pairs(ids)))


def args():
    p=argparse.ArgumentParser()
    for name in ("registry","run","book25","book26","criteria","dest"):
        p.add_argument(name,type=Path)
    a=p.parse_args()
    return a.registry,a.run,[a.book25,a.book26],a.criteria,a.dest


if __name__=="__main__":
    build(*args())
