"""Independent offline reconciliation. Print aggregate counts only."""
import csv
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path
from collections import Counter
from extract import private, open_resumes
from openpyxl import load_workbook
from pypdf import PdfReader
import io


def read(p):
    return json.loads(p.read_bytes())


def table(p):
    with p.open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))


def verify(out,reg,archives,books,reference=True):
    if not __debug__:
        raise RuntimeError("Enable assertions")
    root=Path(__file__).resolve().parent
    allowed={"audit.py","prepare.py","extract.py","build_ocr.py","test_e02.py",
             "LocalOcr.cs","README.md","SUMMARY.md","check_e04.cjs","requirements.txt"}
    assert all(p.name in allowed and p.is_file() and not p.is_symlink() for p in root.iterdir())
    public="\n".join(p.read_text(encoding="utf8") for p in root.iterdir())
    summary=(out/"SUMMARY.md").read_text(encoding="utf8")
    public+="\n"+summary
    # The one XML namespace is a tag identifier, never fetched.
    xml_ns="http"+"://schemas.openxmlformats.org/wordprocessingml/2006/main"
    assert not re.search(r"https?://|[\w.+-]+@[\w.-]+\.[a-z]{2,}|[0-9a-f]{32}",public.replace(xml_ns,""),re.I)
    links=table(reg/"links_50.csv")
    apps=table(reg/"applications.csv")
    records=read(out/"journal.json")
    files=read(out/"files.json")
    keys=("application_id","candidate_id","document_id","cohort_id","source_row")
    key=lambda r:tuple(r[k] for k in keys)
    assert Counter(map(key,links))==Counter(map(key,records))
    assert all(r["remote"]=="unchecked" for r in records)
    for r in links:
        assert r["url"] not in public
    for r in apps:
        assert not r["isu"] or r["isu"] not in public
    manifest=read(out/"E05/extended_30.json")
    first=read(out/"E05/first_12.json")
    assert len(first)==12 and len(manifest)==30 and first==manifest[:12]
    for k in ("candidate_id","application_id","document_id","file_hash","text_version"):
        assert len({r[k] for r in manifest})==30
    lookup={(r["season"],r["index"]):r for r in files}
    matched=[(r["cohort_id"],r["index"]) for r in records if "index" in r]
    assert len(matched)==len(set(matched))
    hashes=set()
    seen=checked=0
    for season,z,b in zip(("2025/26","2026/27"),archives,books,strict=True):
        book=load_workbook(b,read_only=True,data_only=True)
        data=list(book["Ответы на форму (1)"].values)
        book.close()
        for row in data[1:]:
            for j in (1,9,10,11):
                val=str(row[j] or "").strip()
                if len(val)>=7:
                    assert val.casefold() not in public.casefold()
        with open_resumes(z) as archive:
            for i,f in enumerate(archive.infolist()):
                if f.is_dir():
                    continue
                seen+=1
                raw=archive.read(f)
                h=hashlib.sha256(raw).hexdigest()
                rec=lookup[season,i]
                assert rec["file_hash"]==h and rec["duplicate"]==(h in hashes)
                hashes.add(h)
                assert Path(f.filename).name not in public
                p=out/"ocr"/(h+".json")
                d=read(p if p.exists() else out/"texts"/p.name)
                assert d["file_hash"]==h
                payload=json.dumps(d["segments"],sort_keys=True,ensure_ascii=False).encode()
                assert hashlib.sha256(payload).hexdigest()==rec["text_version"]
                for n,seg in enumerate(d["segments"],1):
                    assert seg["page"]==n and seg["field"] is None
                    if len(seg["text"].strip())>=40:
                        assert seg["text"].strip() not in public
                for m in manifest:
                    if m["cohort_id"]!=season or m["index"]!=i:
                        continue
                    checked+=1
                    assert m["file_hash"]==h and rec["status"]=="ok"
                    assert len(PdfReader(io.BytesIO(raw)).pages)==len(d["segments"])
                    r=next(x for x in records if x["application_id"]==m["application_id"])
                    assert r["eligible"] and r["index"]==i and r["contact_count"]>=1
                    assert r["match"]=="corroborated" and abs(r["delta"])<=10
                    assert r["cross_season"]=="False" and r["selected"]==r["ml"]=="True"
                    pkg=read(out/"E05"/(m["application_id"]+".json"))
                    assert all(pkg["application"][k]==m[k] for k in ("candidate_id","cohort_id","application_id"))
                    cv,form=pkg["documents"]
                    assert cv["segments"]==d["segments"] and cv["document_id"]==r["document_id"]
                    assert cv["text_version"]==m["text_version"]==rec["text_version"]
                    row=data[int(m["source_row"])-1]
                    for s in form["segments"]:
                        assert str(row[data[0].index(s["field"])])==s["text"]
                    # Separate contact check on the extracted pages.
                    body="\n".join(s["text"] for s in cv["segments"]).lower()
                    phone=re.sub(r"\D","",str(row[11] or ""))[-10:]
                    email=str(row[9] or "").strip().lower()
                    assert ("@" in email and email in body) or (len(phone)==10 and phone in re.sub(r"\D","",body))
    assert seen==len(files)==len(lookup) and checked==len(manifest)
    print("PASS files, hashes, registry, packs:",seen,len(hashes),len(records),checked)
    if reference and (root/"SUMMARY.md").exists():
        assert (root/"SUMMARY.md").read_text(encoding="utf8")==summary


if __name__=="__main__":
    try:
        verify(private(Path(sys.argv[1])),Path(sys.argv[2]),sys.argv[3:5],sys.argv[5:7],
               reference=sys.argv[7:] != ["--new-run"])
    except Exception as exc:
        import traceback
        print("Audit stopped",type(exc).__name__,traceback.extract_tb(exc.__traceback__)[-1].lineno)
        sys.exit(1)
