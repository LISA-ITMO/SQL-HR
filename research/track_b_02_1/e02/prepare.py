"""Join E01 to local archive contents. No requests to the URLs."""
import argparse
import csv
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from extract import load, write, private, sha, version, quality
from openpyxl import load_workbook


def rows(p):
    with p.open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))


def words(s):
    return set(re.findall(r"[a-zа-я]{2,}", str(s).casefold().replace("ё","е")))


def digits(s):
    return re.sub(r"\D","",str(s))


def contacts(row):
    phone = digits(row[11] or "")
    email = str(row[9] or "").strip().casefold()
    return (email if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email) else "",
            phone[-10:] if 10 <= len(phone) <= 11 else "")


def inputs(reg,books):
    sources = load(reg/"sources.json")
    apps = {a["application_id"]:a for a in rows(reg/"applications.csv")}
    data = {}
    for src,path in zip(sources,books,strict=True):
        if sha(path.read_bytes()) != src["sha256"]:
            raise ValueError("Book version")
        book = load_workbook(path,read_only=True,data_only=True)
        data[src["cohort_id"]] = list(book[src["sheet"]].values)
        book.close()
    items = []
    for r in rows(reg/"links_50.csv"):
        app = apps[r["application_id"]]
        sheet = data[r["cohort_id"]]
        row = sheet[int(r["source_row"])-1]
        assert r["url"] in row[20] and row[0].isoformat()==r["submitted"]
        assert all(app[k]==r[k] for k in app.keys() & r.keys())
        items.append((r,row,sheet[0],app))
    return items


def documents(out):
    files = load(out/"inventory.json")
    docs = {}
    for f in files:
        h = f["file_hash"]
        if not h or h in docs:
            continue
        d = load(out/"texts"/(h+".json"))
        docs[h] = d
        if not d["segments"]:
            continue
        for i,s in enumerate(d["segments"]):
            variants = list((out/"ocr").glob(f"{h}_{i+1}.png.*.txt"))
            if not variants:
                continue
            opts = [p.read_text(encoding="utf8") for p in sorted(variants)]
            best = max(opts,key=lambda x:sum(len(w) for w in words(x) if len(w)>3))
            if quality(best)=="ok":
                s["text"] = best
                d["methods"][i] = "windows_ocr"
                d["status"] = "ocr_review"
        d["text_version"] = version(d["segments"])
        if d["status"]=="ocr_review":
            write(out/"ocr"/(h+".json"),d)
    return files,docs


def candidates(items,files,docs):
    corpus = {}
    for h,d in docs.items():
        t = "\n".join(s["text"] for s in d["segments"]).casefold()
        emails=set(re.findall(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}",t))
        phones={digits(m)[-10:] for m in re.findall(r"(?<!\d)(?:[78][ ()-]*)?(?:\d[ ()-]*){9}\d(?!\d)",t)}
        corpus[h] = (emails,phones,words(t))
    matches = []
    for r,row,_,app in items:
        email,phone = contacts(row)
        name = words(row[1])
        offered = []
        for f in files:
            h = f["file_hash"]
            if f["season"]!=r["cohort_id"] or not h:
                continue
            emails,phones,body = corpus[h]
            fn = words(Path(f["name"]).stem)
            strong = int(email in emails)+int(phone in phones)
            body_match = len(name & body)>=2
            filename = len(name & fn)>=2
            if strong or body_match or filename:
                delta = (row[0]-datetime(*f["stamp"])).total_seconds()
                offered.append((f,strong,body_match,filename,delta))
        matches.append(offered)
    return matches


def inspect(items,matches):
    for season in ("2025/26","2026/27"):
        histogram=Counter()
        unique=Counter()
        for (r,*_),options in zip(items,matches):
            if r["cohort_id"]!=season:
                continue
            good=[m for m in options if m[1] and (m[2] or m[3] or m[1]==2)]
            unique[len({m[0]["file_hash"] for m in good})]+=1
            if len(good)==1:
                histogram[round(good[0][4]/1800)] += 1
        print(season,unique,histogram.most_common(5))


def arguments():
    parser=argparse.ArgumentParser()
    parser.add_argument("out",type=Path)
    parser.add_argument("registry",type=Path)
    parser.add_argument("books",type=Path,nargs=2)
    return parser.parse_args()


def resolve(items, matches):
    """Match only reciprocal unique pairs. The time offset is estimated per export."""
    offsets = {}
    for season in sorted({i[0]["cohort_id"] for i in items}):
        votes = Counter(round(m[4]/3600) for i,g in zip(items,matches)
                        if i[0]["cohort_id"]==season for m in g if m[1] and (m[2] or m[3]))
        if votes and votes.most_common(1)[0][1] >= 10:
            offsets[season] = votes.most_common(1)[0][0]*3600
    feasible = []
    for (r,*_),opts in zip(items,matches,strict=True):
        offset = offsets.get(r["cohort_id"])
        feasible.append([m for m in opts if offset is not None and abs(m[4]-offset)<=10])
    claims = Counter((m[0]["season"],m[0]["index"]) for g in feasible for m in g)
    journal = []
    for (r,row,headers,app),opts,g in zip(items,matches,feasible,strict=True):
        rec = {k:v for k,v in r.items() if k not in {"url","status"}}
        rec.update(remote="unchecked",match="unresolved" if not g else "ambiguous",
                   candidates=len(g), possible_indices=[m[0]["index"] for m in opts],
                   extraction="not_assigned")
        if len(g)==1:
            f,contact,body,fn,delta = g[0]
            if claims[f["season"],f["index"]]==1:
                rec.update(match="corroborated" if contact and (fn or body or contact==2) else "provisional",
                           index=f["index"],file_hash=f["file_hash"],contact_count=contact,
                           name_in_text=body,name_in_filename=fn,delta=delta-offsets[f["season"]])
        journal.append(rec)
    return journal,offsets


def package(rec, row, titles, doc):
    appid=rec["application_id"]
    k=titles.index("Желаемая роль в команде")
    segments = [dict(page=None,field=titles[j],text=str(row[j])) for j in
                (12,13,14,15,16,17,18,19,k) if row[j] is not None and str(row[j]).strip()]
    application=dict(application_id=appid,candidate_id=rec["candidate_id"],
                     cohort_id=rec["cohort_id"],roles=list(dict.fromkeys(
                     t.strip() for t in re.split(r"[,;|\n]",row[k]) if t.strip())))
    form=dict(document_id="form-"+appid,application_id=appid,document_type="application_form",
              filename="form.xlsx",text_version=version(segments),segments=segments)
    cv=dict(document_id=rec["document_id"],application_id=appid,document_type="cv",
            filename="cv."+doc["format"],text_version=doc["text_version"],segments=doc["segments"])
    return dict(application=application,documents=[cv,form])


def choose(pool, target):
    # Balance the three E01 response categories, then alternate shorter and longer CVs.
    bins=defaultdict(list)
    for length,cat,rec in sorted(pool,key=lambda x:(x[0],x[2]["application_id"])):
        bins[cat].append(rec)
    chosen=[]
    while len(chosen)<target and any(bins.values()):
        for cat in sorted(bins):
            if bins[cat] and len(chosen)<target:
                chosen.append(bins[cat].pop(0 if len(chosen)%2==0 else -1))
    return chosen


def prepare(out,reg,books):
    out=private(out)
    items=inputs(reg,books)
    files,docs=documents(out)
    journal,offsets=resolve(items,candidates(items,files,docs))
    write(out/"offsets.json",offsets)
    hashes=defaultdict(set)
    pool=defaultdict(list)
    for rec in journal:
        if "file_hash" in rec:
            hashes[rec["file_hash"]].add(rec["candidate_id"])
    count=Counter(f["file_hash"] for f in files)
    for rec,(_,row,headers,app) in zip(journal,items,strict=True):
        rec["eligible"]=False
        if "file_hash" not in rec:
            continue
        h=rec["file_hash"]
        doc=docs[h]
        rec.update(extraction=doc["status"],format=doc["format"],copies=count[h],
                   text_version=doc.get("text_version"),pages=len(doc["segments"]))
        if (rec["match"]=="corroborated" and rec["candidate_id"] and
            rec["selected"]==rec["ml"]=="True" and rec["cross_season"]=="False"
            and len(hashes[h])==1 and doc["status"]=="ok" and doc["format"]=="pdf"
            and sum(c.isalpha() for s in doc["segments"] for c in s["text"])>=250):
            rec["eligible"]=True
            pool[rec["cohort_id"]].append((sum(len(s["text"]) for s in doc["segments"]),app["exp"],rec))
    write(out/"journal.json",journal)
    index={(r["cohort_id"],r["index"]):r for r in journal if "index" in r}
    inventory=[]
    for f in files:
        d=docs.get(f["file_hash"],{})
        r=index.get((f["season"],f["index"]),{})
        inventory.append(dict(season=f["season"],index=f["index"],file_hash=f["file_hash"],
                              duplicate=f.get("duplicate"),status=d.get("status",f["status"]),
                              format=d.get("format","unknown"),flags=d.get("flags",[]),
                              methods=d.get("methods",[]),text_version=d.get("text_version"),
                              pagination=d.get("pagination"),match=r.get("match","unassigned"),
                              application_id=r.get("application_id")))
    write(out/"files.json",inventory)
    dest=out/"E05"
    dest.mkdir(exist_ok=True)
    byapp={r["application_id"]:(row,head,app) for r,row,head,app in items}
    chosen=[]
    used=set()
    for season in ("2025/26","2026/27"):
        for r in choose(pool[season],len(pool[season])):
            if len(chosen)>=(18 if season=="2025/26" else 30):
                break
            row,headers,app=byapp[r["application_id"]]
            doc=docs[r["file_hash"]]
            keys={r["candidate_id"],r["file_hash"],r["text_version"]}
            if keys & used:
                continue
            used.update(keys)
            pkg=package(r,row,headers,doc)
            write(dest/(r["application_id"]+".json"),pkg)
            chosen.append({k:r[k] for k in ("candidate_id","application_id","document_id","cohort_id",
                                             "file_hash","text_version","source_row","index")} |
                          dict(experience=app["exp"],split="development" if season=="2025/26" else "reserve"))
    write(dest/"first_12.json",[r for r in chosen if r["split"]=="development"][:12])
    write(dest/"extended_30.json",chosen)
    summary(inventory,journal,chosen,docs,out)


def summary(files,links,chosen,docs,out):
    lines=["# E02 · Локальная обработка резюме", "",
           "Сетевые запросы отключены. Для всех записей E01 статус доступа по URL — unchecked. "
           "Количество отказов и удалённых файлов неизвестно. В таблице приведены результаты сверки локальных копий.",
           "", "| Показатель | 2025/26 | 2026/27 | Всего |","|---|---:|---:|---:|"]
    def add(label, rows, test=lambda r:True):
        nums=[sum(1 for r in rows if r.get("season",r.get("cohort_id"))==s and test(r))
              for s in ("2025/26","2026/27")]
        lines.append(f"| {label} | {nums[0]} | {nums[1]} | {sum(nums)} |")
    add("Ссылки E01",links)
    for k,label in [("corroborated","С подтверждающими признаками"),("provisional","Предварительные"),
                    ("ambiguous","Неоднозначные"),("unresolved","Без уверенной пары")]:
        add(label,links,lambda r:r["match"]==k)
    add("Файлы в архивах",files)
    for k in ("pdf","docx","unknown"):
        add(k.upper(),files,lambda r:r["format"]==k)
    add("Повторные экземпляры по SHA-256",files,lambda r:r["duplicate"])
    add("Файлы без закреплённой заявки",files,lambda r:r["match"]=="unassigned")
    add("Кандидаты на скан, включая смешанные PDF",files,lambda r:"scan_candidate" in r["flags"])
    add("Файлы с применённым OCR",files,lambda r:"windows_ocr" in r["methods"])
    add("Пустые страницы без распознанного изображения, файлов",files,lambda r:"empty" in r["flags"])
    add("DOCX без подтверждённых границ страниц",files,lambda r:r["pagination"]=="pagination_unverified")
    for k in ("ok","review","ocr_review","locked","read_error","archive_error","unsupported","size_limit"):
        add("Статус "+k,files,lambda r:r["status"]==k)
    add("Файлы с ошибкой отдельной страницы",files,lambda r:bool({"page_error","render_error"}&set(r["flags"])))
    add("Прошли технический фильтр E05",links,lambda r:r["eligible"])
    add("Первые комплекты", [r for r in chosen if r["split"]=="development"][:12])
    add("Расширенный набор, включая первые",chosen)
    for k in ("missing","formal","other"):
        add("Опыт по E01 в наборе · "+k,chosen,lambda r:r["experience"]==k)
    lines += ["",f"Разных файлов по содержимому — {len(docs)}. "
              f"Страниц с распознаванием по уникальным файлам — {sum(d['methods'].count('windows_ocr') for d in docs.values())}.",
              "", "Строки о сканах, повторах и качестве могут пересекаться. "
              "Критерии сопоставления и ограничения описаны в [README](README.md)."]
    (out/"SUMMARY.md").write_text("\n".join(lines)+"\n",encoding="utf8")
    print(Counter(r["match"] for r in links),Counter(r["split"] for r in chosen))


if __name__=="__main__":
    args=arguments()
    prepare(args.out,args.registry,args.books)
