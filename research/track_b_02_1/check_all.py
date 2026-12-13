"""B021 offline regression check. All command output stays in memory."""
import argparse
import ast
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata
import zipfile

ROOT = Path(__file__).resolve().parent
PY = [sys.executable, "-B", "-X", "utf8"]
EXPECTED = {
    "e01": "e01.py test_e01.py README.md SUMMARY.md",
    "e02": "audit.py build_ocr.py check_e04.cjs extract.py LocalOcr.cs prepare.py README.md requirements.txt SUMMARY.md test_e02.py",
    "e03": "audit.py e03.py example.json README.md schema.json test_e03.py",
    "e04": "p001.json expected.json README.md schema.json test.cjs validate.cjs",
    "e05": "e05.py overlap.py privacy.py quotes.cjs README.md SUMMARY.md test_e05.py verify.py",
}
stage = "setup"


def check(ok):
    if not ok:
        raise ValueError("check failed")


def begin(name):
    global stage
    stage = name
    print(name, flush=True)


def local(p):
    p = Path(p)
    check(not str(p).startswith(("//", "\\\\")))
    check(not (getattr(p.lstat(), "st_file_attributes", 0) & 1024) and not p.is_symlink())
    path = p.resolve(strict=True)
    check(not str(path).startswith(("//", "\\\\")))
    return path


def closed(p):
    path = local(p)
    check(not path.is_relative_to(ROOT.parents[1]))
    check(not any((q / ".git").exists() for q in (path, *path.parents)))
    return path


def read(p):
    return local(p).read_text(encoding="utf-8-sig")


def data(p):
    return json.loads(read(p))


def table(p):
    with local(p).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def run(folder, *command, tests=False):
    begin(folder + " " + ("tests" if tests else next(str(x) for x in command if str(x).endswith((".py", ".cjs")))))
    env = os.environ.copy()
    for key in ("PYTHONOPTIMIZE", "PYTHONPATH", "NODE_OPTIONS", "NODE_PATH"):
        env.pop(key, None)
    result = subprocess.run(command, cwd=ROOT / folder, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=300, check=False)
    check(result.returncode == 0)
    if tests:
        count = re.search(rb"(?:Ran |OK: )([1-9]\d*) tests", result.stdout + result.stderr)
        check(count and b"skipped=" not in result.stderr)
        print("passed", int(count[1]))


def norm(s):
    return " ".join(unicodedata.normalize("NFKC", str(s)).casefold().replace("ё", "е").split())


def inventory():
    begin("inventory")
    public = []
    top = {"check_all.py", "CHECKS.md", "run_all.py", "START.cmd", "README.md", "demo_inputs.py"}
    check({p.name for p in ROOT.iterdir()} == set(EXPECTED) | top)
    for folder, names in EXPECTED.items():
        path = local(ROOT / folder)
        check({p.name for p in path.iterdir()} == set(names.split()))
        for name in names.split():
            f = local(path / name)
            check(f.is_file() and f.stat().st_nlink == 1)
            text = read(f)
            if f.suffix == ".py":
                ast.parse(text)
            if f.suffix == ".json":
                json.loads(text)
            public.append(text)
    public.extend(read(ROOT / name) for name in sorted(top))
    text = "\n".join(public)
    check(str(Path.home()).casefold() not in text.casefold())
    check(not re.search(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:drive|docs)\.google\.com/[\w/?=.-]{12,}", text, re.I))
    return norm(text)


def only(items):
    items = list(items)
    check(len(items) == 1)
    return items[0]


def locate(base, inputs):
    begin("private inputs")
    reg = closed(only(base.glob("B021-E01/*/applications.csv")).parent)
    cv = closed(base / "B021-E02/run01")
    krm = closed(base / "B021-E03/v1")
    pack = closed(base / "B021-E05/v2")
    refs = data(reg / "sources.json")
    check([s["cohort_id"] for s in refs] == ["2025/26", "2026/27"])
    books = [closed(only(p for p in inputs.rglob("*.xlsx") if p.name == s["file"]
                         and sha(closed(p).read_bytes()) == s["sha256"])) for s in refs]
    bundle = data(krm / "bundle.json")
    book = closed(only(p for p in inputs.rglob("*.xlsx") if "КРМ" in p.name.upper()
                       and sha(closed(p).read_bytes()) == bundle["workbook_sha256"]))
    rules = closed(only(p for p in inputs.rglob("criteria.json")
                        if sha(closed(p).read_bytes()) == bundle["d01_sha256"]))
    archives = {}
    entries = data(cv / "inventory.json")
    for p in inputs.rglob("*.zip"):
        if "File responses" not in p.name:
            continue
        with zipfile.ZipFile(closed(p)) as z:
            files = [(i, f.filename) for i, f in enumerate(z.infolist()) if not f.is_dir()]
            season = only(s["cohort_id"] for s in refs if files ==
                          [(e["index"], e["name"]) for e in entries if e["season"] == s["cohort_id"]])
            check(season not in archives)
            archives[season] = p
    return reg, cv, krm, pack, books, book, rules, [archives[s["cohort_id"]] for s in refs]


def registry(reg, books, public):
    begin("e01 source and selection")
    sys.path.insert(0, str(ROOT / "e01"))
    import e01
    key = closed(reg.parent / "secret.key").read_bytes()
    check(len(key) == 32 and key.hex() not in public)
    refs, seasons = zip(*(e01.read(path, i, key) for i, path in enumerate(books)))
    check(list(refs) == data(reg / "sources.json"))
    records = table(reg / "applications.csv")
    raw = seasons[0] + seasons[1]
    check(len(records) == len(raw) == len({r["application_id"] for r in raw}))
    expected = []
    last, cut = {}, {}
    people = {}
    for src, row in zip(raw, records, strict=True):
        for k in ("cohort_id", "submitted", "application_id", "source_row", "candidate_id",
                  "isu", "role_count", "ml", "exp", "work", "cv"):
            check(row[k] == str(src[k]))
        check(int(row["url_count"]) == len(src["urls"]) and row["review_isu"] == str(not src["isu"]))
        for url in src["urls"]:
            expected.append((src["application_id"], url, e01.token(key, "cv", url)))
        if src["isu"]:
            group = (src["cohort_id"], src["isu"])
            people.setdefault(src["isu"], set()).add(src["cohort_id"])
            for view in (last, cut) if src["submitted"] < "2026-12-03" else (last,):
                view[group] = max(view.get(group, ()), (src["submitted"], src["source_row"], src["application_id"]))
    for row in records:
        group = row["cohort_id"], row["isu"]
        for view, flag in ((last, "selected"), (cut, "selected_dec02")):
            check(row[flag] == str(group in view and view[group][-1] == row["application_id"]))
        check(row["cross_season"] == str(len(people.get(row["isu"], ())) > 1))
    links = table(reg / "links_50.csv")
    check(expected == [(r["application_id"], r["url"], r["document_id"]) for r in links])
    check(all(r["status"] == "unchecked" for r in links))
    check(read(reg / "SUMMARY.md") == e01.report(*seasons) == read(ROOT / "e01/SUMMARY.md"))
    begin("registry isolation")
    for r in records + links:
        for k in ("candidate_id", "application_id", "document_id", "isu", "url"):
            if r.get(k):
                check(norm(r[k]) not in public)


def isolation(books, cv, pack, krm, public):
    from openpyxl import load_workbook
    begin("forms isolation")
    for book in books:
        wb = load_workbook(book, read_only=True, keep_links=False, data_only=True)
        try:
            for row in wb.worksheets[0].iter_rows(min_row=2, values_only=True):
                for i, v in enumerate(row):
                    if v is None:
                        continue
                    s = norm(v)
                    if len(s) >= (5 if i in (1, 9, 10, 11) else 32):
                        check(s not in public)
        finally:
            wb.close()
    begin("CV isolation")
    for entry in data(cv / "inventory.json"):
        check(norm(Path(entry["name"]).name) not in public)
    for f in (cv / "texts").glob("*.json"):
        for seg in data(f)["segments"]:
            for line in seg["text"].splitlines():
                if len(norm(line)) >= 40:
                    check(norm(line) not in public)
    begin("KRM isolation and rubric version")
    def check_strings(o):
        if isinstance(o, str) and len(norm(o)) >= 35:
            check(norm(o) not in public)
        if isinstance(o, (dict, list)):
            for child in (o.values() if isinstance(o, dict) else o):
                check_strings(child)
    bundle = data(krm / "bundle.json")
    check_strings(bundle)
    begin("e05 masked text")
    profiles = list((pack / "edition").glob("P[0-9][0-9][0-9].json"))
    check(len(profiles) == 30)
    for profile in profiles:
        for doc in data(profile)["documents"]:
            for segment in doc["segments"]:
                check(not re.search(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|https?://|t\.me/|github\.com/|"
                                    r"(?:\+7|8)[\s()-]*\d{3}[\s()-]*\d{3}[\s()-]*\d{2}[\s()-]*\d{2}",
                                    segment["text"], re.I))
    reqs = data(pack / "edition/criteria.json")["requirements"]
    check({r["requirement_id"] for r in reqs} == {r["requirement_id"] for r in bundle["pilot"]["requirements"]})
    if any(r["target_level"] is None for r in reqs):
        print("DRAFT: target_level unset, no final E04 assessment")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--private", action="store_true")
    parser.add_argument("--inputs", type=Path, default=Path.home() / "Downloads")
    parser.add_argument("--node", type=Path)
    opt = parser.parse_args()
    check(__debug__ and sys.version_info >= (3, 10))
    sys.dont_write_bytecode = True
    node = local(opt.node or Path(shutil.which("node") or Path(sys.executable).parents[1] / "node/bin/node.exe"))
    public = inventory()
    for folder in EXPECTED:
        if folder == "e04":
            run(folder, node, "test.cjs", tests=True)
            run(folder, node, "validate.cjs", "p001.json")
        else:
            run(folder, *PY, "-m", "unittest", "discover", tests=True)
    run("e01", *PY, "e01.py", "--demo")
    run("e03", *PY, "e03.py", "one", "example.json", "ZX-8.1")
    if opt.private:
        root = closed(Path(os.environ["LOCALAPPDATA"]) / "LISA-private")
        reg, cv, krm, pack, books, book, rules, archives = locate(root, closed(opt.inputs))
        registry(reg, books, public)
        isolation(books, cv, pack, krm, public)
        run("e02", *PY, "audit.py", cv, reg, *archives, *books)
        run("e02", node, "check_e04.cjs", cv)
        run("e03", *PY, "e03.py", "verify", krm, book, rules)
        run("e03", *PY, "audit.py", krm, book, rules)
        run("e05", *PY, "verify.py", reg, cv, *books, rules, pack)
        run("e05", node, "quotes.cjs", pack)
    print("PASS private" if opt.private else "PASS demo")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("FAIL", stage, type(exc).__name__)
        sys.exit(1)
