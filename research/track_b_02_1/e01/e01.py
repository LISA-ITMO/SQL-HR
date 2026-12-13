"""Offline B021-E01. Only aggregate Markdown may leave the private directory."""
import argparse
import csv
import hashlib
import hmac
import io
import json
import re
import secrets
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter

SHEET = "Ответы на форму (1)"
CUT = "2026-12-03"
SEASONS = ("2025/26", "2026/27")
COMMON = {
    "time": "Отметка времени",
    "isu": "Номер ИСУ",
    "role": "Желаемая роль в команде",
    "cv": "Резюме (CV, в формате .pdf)",
    "work": "Коммерческий опыт (компании/фриланс/ИП), при наличии",
}
EXP = ("Некоммерческий/академический опыт (лаборатории/НИИ/open-source), при наличии",
       "Учебный, исследовательский и проектный опыт (при наличии)")
FORMAL = {"нет", "нет опыта", "опыта нет", "без опыта", "пока нет", "не было",
          "не имеется", "нету", "отсутствует", "не имею", "нет данных",
          "не работал", "не работала", "не было опыта", "не имею опыта",
          "нет коммерческого опыта", "коммерческого опыта нет", "n/a", "none",
          "нет такого опыта", "0", "no", "да"}


def text(v):
    return "" if v is None else str(v).strip()


def normalize(v):
    match = re.fullmatch(r"([0-9]{6})(?:\.0+)?", text(v))
    return match[1] if match else ""


def classify(v):
    if not text(v):
        return "missing"
    s = " ".join(text(v).lower().split()).strip(" .!?,:;")
    if s in FORMAL or not any(c.isalnum() for c in s):
        return "formal"
    return "other"


def roles(v):
    return {" ".join(t.split()).casefold() for t in re.split(r"[,;|\n]", text(v)) if t.strip()}


def links(v):
    for url in re.findall(r'https?://[^\s<>"，]+', re.sub(r"[,;](?=https?://)", " ", text(v), flags=re.I), re.I):
        url = url.rstrip(",;")
        try:
            if urlsplit(url).hostname:
                yield url
        except ValueError:
            continue


def token(key, *parts):
    return hmac.new(key, json.dumps(parts).encode(), "sha256").hexdigest()[:32]


def read(path, season, key):
    raw = path.read_bytes()
    version = hashlib.sha256(raw).hexdigest()
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        sheet = book[SHEET]
        rows = sheet.values
        headers = [" ".join(text(h).split()) for h in next(rows)]
        fields = dict(COMMON, exp=EXP[season])
        cols = {}
        for name, title in fields.items():
            if headers.count(title) != 1:
                raise ValueError(f"{SEASONS[season]}: требуется одна колонка {title}")
            cols[name] = headers.index(title)
        source = dict(cohort_id=SEASONS[season], file=path.name, sha256=version,
                      sheet=SHEET, columns={k: get_column_letter(j+1) for k,j in cols.items()})
        data = []
        seen = Counter()
        for n, row in enumerate(rows, 2):
            val = {k: row[j] if j < len(row) else None for k,j in cols.items()}
            if not text(val["time"]):
                continue
            if not isinstance(val["time"], datetime):
                raise ValueError(f"{SEASONS[season]}: проверьте дату в строке {n}")
            ts = val["time"].isoformat()
            raw_id = text(val["isu"])
            isu = normalize(raw_id)
            cid = token(key, "candidate", isu) if isu else ""
            base = (SEASONS[season], ts, isu or raw_id)
            seen[base] += 1
            r = roles(val["role"])
            data.append(dict(cohort_id=SEASONS[season], source_row=n, submitted=ts,
                             application_id=token(key, "application", *base, seen[base]),
                             candidate_id=cid, isu=isu, raw_id=raw_id, ml="ml engineer" in r,
                             role_count=len(r), cv=bool(text(val["cv"])), urls=list(links(val["cv"])),
                             exp=classify(val["exp"]), work=classify(val["work"])))
        if not data:
            raise ValueError("Нет заявок с датой")
        return source, data
    finally:
        book.close()


def ids(rows, field="candidate_id"):
    return {r[field] for r in rows if r[field]}


def selected(rows):
    latest = {}
    for r in sorted(rows, key=lambda a: (a["submitted"], a["source_row"])):
        if r["candidate_id"]:
            latest[r["cohort_id"], r["candidate_id"]] = r["application_id"]
    return set(latest.values())


def ml_rows(rows):
    return [r for r in rows if r["ml"]]


def metrics(rows):
    ml = ml_rows(rows)
    cv = [r for r in ml if r["cv"]]
    both = [r for r in cv if r["exp"] != "missing"]
    count = Counter(r["candidate_id"] for r in rows if r["candidate_id"])
    picked = selected(rows)
    active = [r for r in ml if r["application_id"] in picked]
    urls = [u for r in rows for u in r["urls"]]
    out = {
        "Заявки": len(rows),
        "Непустые ключи ИСУ, уникальные": len(ids(rows, "raw_id")),
        "Заявки с заполненным CV": sum(r["cv"] for r in rows),
        "Заявки ML Engineer": len(ml),
        "Ключи ML": len(ids(ml, "raw_id")),
        "Ключи ML + CV": len(ids(cv, "raw_id")),
        "Ключи ML + CV + опыт": len(ids(both, "raw_id")),
        "Пустой ИСУ": sum(not r["raw_id"] for r in rows),
        "Непустой ИСУ вне формата": sum(bool(r["raw_id"]) and not r["isu"] for r in rows),
        "Люди по нормализованному ИСУ": len(count),
        "Люди с несколькими заявками": sum(v > 1 for v in count.values()),
        "Повторные заявки сверх первой": sum(count.values()) - len(count),
        "Роль не указана": sum(not r["role_count"] for r in rows),
        "Выбрано несколько ролей": sum(r["role_count"] > 1 for r in rows),
        "Пустое поле CV": sum(not r["cv"] for r in rows),
        "Непустое CV без распознанной ссылки": sum(r["cv"] and not r["urls"] for r in rows),
        "Ссылки на CV с повторами": len(urls),
        "Различные URL в сезоне": len(set(urls)),
        "Заявки ML со ссылкой": sum(bool(r["urls"]) for r in ml),
        "Заявки ML без ссылки": sum(not r["urls"] for r in ml),
        "Люди с выбором ML хотя бы раз": len(ids(ml)),
        "Люди с ML + ссылкой + непустым опытом": len(ids(r for r in both if r["urls"])),
        "Последние заявки с ML": len(active),
        "Из них со ссылкой и опытом без явной заглушки": sum(
            bool(r["urls"]) and r["exp"] == "other" for r in active),
    }
    for k, label in [("exp", "Опыт"), ("work", "Коммерческий опыт")]:
        for group, items in [("", rows), (" (ML)", ml)]:
            c = Counter(r[k] for r in items)
            for name, value in [("заполнено", len(items)-c["missing"]), ("пусто", c["missing"]),
                                ("формальные", c["formal"]), ("прочие", c["other"])]:
                out[label + group + " — " + name] = value
    return out


def groups(rows):
    m = ml_rows(rows)
    both = [r for r in m if r["cv"] and r["exp"] != "missing"]
    chosen = selected(rows)
    return {
        "Уникальные исходные значения ИСУ": ids(rows, "raw_id"),
        "Ключи ML": ids(m, "raw_id"),
        "Ключи ML + CV + опыт": ids(both, "raw_id"),
        "Люди по ИСУ": ids(rows),
        "Люди с выбором ML": ids(m),
        "Люди с ML + ссылкой + непустым опытом": ids(r for r in both if r["urls"]),
        "Люди с ML в последней заявке": ids(r for r in m if r["application_id"] in chosen),
        "URL резюме": {u for r in rows for u in r["urls"]},
    }


def report(a, b):
    old = [r for r in b if r["submitted"] < CUT]
    lines = ["# B021-E01 · Сводка заявок LISA", "",
             "Учитываются строки с датой. Срез на 02.12.2026 включает весь день по времени формы. "
             "Два столбца 2026/27 пересекаются, их нельзя складывать.", "",
             "| Показатель | 2025/26 | 2026/27 до 02.12 вкл. | 2026/27 полностью |",
             "|---|---:|---:|---:|"]
    x,y,z = map(metrics, (a,old,b))
    lines += [f"| {k} | {x[k]} | {y[k]} | {z[k]} |" for k in x]
    lines += ["", "## Совпадения между сезонами", "",
              "В каждой паре столбцов первый показатель считает совпадения, второй — разные значения за два сезона вместе.", "",
              "| Группа | В обоих до 02.12 | Всего до 02.12 | В обоих полностью | Всего полностью |",
              "|---|---:|---:|---:|---:|"]
    x,y,z = map(groups, (a,old,b))
    lines += [f"| {k} | {len(x[k]&y[k])} | {len(x[k]|y[k])} | {len(x[k]&z[k])} | {len(x[k]|z[k])} |" for k in x]
    lines += ["", "Все условия с плюсом проверяются в одной заявке. Формальные ответы входят в заполненные. "
              "Доступность файлов не проверялась. См. [методику](README.md)."]
    return "\n".join(lines) + "\n"


def save_csv(path, columns, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def process(paths, out):
    out = out.resolve()
    if any((p / ".git").exists() for p in (out, *out.parents)) or out.is_relative_to(Path(__file__).resolve().parent):
        raise ValueError("Для закрытых данных нужен каталог вне проекта и Git")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    keyfile = out / "secret.key"
    if not keyfile.exists():
        with keyfile.open("xb") as f:
            f.write(secrets.token_bytes(32))
    key = keyfile.read_bytes()
    if len(key) != 32:
        raise ValueError("Проверьте закрытый ключ")
    sources, (a,b) = zip(*(read(p, i, key) for i,p in enumerate(paths)))
    rows = a+b
    latest = selected(rows)
    historical = selected([r for r in rows if r["submitted"] < CUT])
    shared = ids(a) & ids(b)
    version = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = out / version
    dest.mkdir(mode=0o700)
    (dest/"sources.json").write_text(json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf8")
    applications, queue = [], []
    for r in rows:
        meta = {k:r[k] for k in ("cohort_id","source_row","submitted","application_id","candidate_id","ml")}
        meta.update(selected=r["application_id"] in latest, selected_dec02=r["application_id"] in historical,
                    cross_season=r["candidate_id"] in shared)
        applications.append(dict(meta, isu=r["isu"], review_isu=not r["isu"], role_count=r["role_count"],
                                 cv=r["cv"], url_count=len(r["urls"]), exp=r["exp"], work=r["work"]))
        for url in r["urls"]:
            queue.append(dict(meta, document_id=token(key,"cv",url), url=url, status="unchecked"))
    save_csv(dest/"applications.csv", list(applications[0]), applications)
    save_csv(dest/"links_50.csv", list(meta)+["document_id","url","status"], queue)
    (dest/"SUMMARY.md").write_text(report(a,b), encoding="utf8")
    return dest


def demo(root):
    paths = []
    for i, sample in enumerate([
        [(1, 100001, "QA, ML Engineer", "a", "Модель прогноза"),
         (2, 100001, "QA", "", "Нет"), (3, None, "ML Engineer", "", "-")],
        [(1, " 100001 ", "ML Engineer", "a", "нет опыта"),
         (2, "000002", "ML Engineer; QA", "b", "Анализ ошибок"),
         (4, "000002", "QA", "c", "")],
    ]):
        book = Workbook()
        ws = book.active
        ws.title = SHEET
        ws.append([*COMMON.values(), EXP[i]])
        for day, number, role, doc, exp in sample:
            ws.append([datetime(2025+i,12,day), number, role,
                       f"https://example.invalid/{doc}" if doc else "", None, exp])
        path = root / f"demo{i}.xlsx"
        book.save(path)
        paths.append(path)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--books", type=Path, nargs=2, metavar=("LISA25", "LISA26"))
    parser.add_argument("--private", type=Path)
    args = parser.parse_args()
    if args.demo and not (args.books or args.private):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            print((process(demo(root), root/"private")/"SUMMARY.md").read_text(encoding="utf8"))
    elif args.books and args.private and not args.demo:
        try:
            process(args.books, args.private)
        except Exception as error:
            raise SystemExit("E01 failed: " + type(error).__name__) from None
        print("E01 OK")
    else:
        parser.error("Укажите --demo либо --books FILE25 FILE26 --private DIR")


if __name__ == "__main__":
    main()
