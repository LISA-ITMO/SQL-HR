import csv
import hashlib
import hmac
import io
import json
import re
from collections import Counter
from datetime import datetime
from urllib.parse import urlsplit

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

SHEET = "Ответы на форму (1)"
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


EXTRA = {
    "name": ("Фамилия Имя Отчество", "ФИО"), "email": ("E-mail",),
    "handle": ("Telegram",), "phone": ("Контактный телефон",),
    "interest": ("Область научного",), "skills": ("Hard Skills (знаю)",),
    "learn": ("Hard Skills (хочу",), "avoid": ("Чем вы точно НЕ",),
    "project": ("Ссылка на репозиторий",), "achievements": ("Информация о своих достижениях",),
    "topic": ("Выберите тематику",), "priority": ("Приоритет выбранной темы",),
    "motivation": ("Мотивационное письмо",),
}
CONTACTS = ("name", "email", "handle", "phone")


def read(raw, season, key):
    version = hashlib.sha256(raw).hexdigest()
    book = load_workbook(io.BytesIO(raw), data_only=True, keep_links=False)
    try:
        sheet = book[SHEET]
        rows = sheet.iter_rows()
        headers = [" ".join(text(h.value).split()) for h in next(rows)]
        fields = dict(COMMON, exp=EXP[season])
        cols = {}
        for name, title in fields.items():
            if headers.count(title) != 1:
                raise ValueError(f"{SEASONS[season]}: требуется одна колонка {title}")
            cols[name] = headers.index(title)
        for name, prefixes in EXTRA.items():
            found = [i for i, h in enumerate(headers) if h.startswith(prefixes)]
            if len(found) > 1:
                raise ValueError(f"Неоднозначная колонка {name}")
            if found:
                cols[name] = found[0]
        source = dict(cohort_id=SEASONS[season], sha256=version,
                      headers={k: headers[j] for k, j in cols.items()},
                      sheet=SHEET, columns={k: get_column_letter(j+1) for k,j in cols.items()})
        data = []
        seen = Counter()
        for n, row in enumerate(rows, 2):
            val = {k: row[j].value for k,j in cols.items()}
            cv = row[cols["cv"]]
            urls = list(links(val["cv"]))
            if cv.hyperlink and cv.hyperlink.target and cv.hyperlink.target not in urls:
                urls.append(cv.hyperlink.target)
            stamp = val["time"]
            if not text(stamp) and not (urls or text(val["cv"])):
                continue
            if isinstance(stamp, str):
                for fmt in ("%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
                    try:
                        stamp = datetime.strptime(stamp.strip(), fmt)
                        break
                    except ValueError:
                        pass
            ts = stamp.isoformat() if isinstance(stamp, datetime) else text(stamp)
            fields = {headers[j]: text(val[k]) for k, j in cols.items()
                      if k not in (*CONTACTS, "time", "isu", "cv")}
            identity = {k: text(val.get(k)) for k in CONTACTS}
            raw_id = text(val["isu"])
            isu = normalize(raw_id)
            cid = token(key, "candidate", isu) if isu else ""
            base = (SEASONS[season], ts, isu or raw_id)
            seen[base] += 1
            r = roles(val["role"])
            data.append(dict(cohort_id=SEASONS[season], source_row=n, submitted=ts,
                             application_id=token(key, "application", *base, seen[base]),
                             candidate_id=cid, isu=isu, raw_id=raw_id, ml="ml engineer" in r,
                             role_count=len(r), cv=bool(text(val["cv"]) or urls), urls=urls,
                             fields=fields, contacts=identity, roles=sorted(r),
                             role_id="ml_engineer" if "ml engineer" in r else None,
                             project_id=None, source_version=version, dated=isinstance(stamp, datetime),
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
        if r["candidate_id"] and r["dated"]:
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


def save_csv(path, columns, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def report(a, b):
    x, y = metrics(a), metrics(b)
    lines = ["# E01 · Полные формы", "", "| Показатель | 2025/26 | 2026/27 |", "|---|---:|---:|"]
    lines += [f"| {k} | {x[k]} | {y[k]} |" for k in x]
    x, y = groups(a), groups(b)
    lines += ["", "| Группа | В обоих сезонах | Всего разных |", "|---|---:|---:|"]
    lines += [f"| {k} | {len(x[k] & y[k])} | {len(x[k] | y[k])} |" for k in x]
    lines += ["", "Ключи — непустой текст ИСУ. Люди — проверенные ИСУ. Условия с плюсом относятся к одной заявке.",
              "Строки без отметки времени со ссылкой поступают в E02 отдельно и не входят в число заявок."]
    return "\n".join(lines) + "\n"


def process(books, key, out):
    if len(books) != 2:
        raise ValueError("Ожидаются две формы LISA")
    sources, (a, b) = zip(*(read(raw, i, key) for i, raw in enumerate(books)))
    rows = a + b
    main = selected(rows)
    for r in rows:
        r["selected"] = r["application_id"] in main
    (out / "sources.json").write_text(json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf8")
    (out / "applications.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
    columns = ["cohort_id", "source_row", "application_id", "candidate_id"]
    queue = [dict({k: r[k] for k in columns}, url=url, status="unchecked")
             for r in rows for url in r["urls"]]
    save_csv(out / "links_50.csv", columns + ["url", "status"], queue)
    summary = report(*([r for r in season if r["submitted"]] for season in (a, b)))
    (out / "E01.md").write_text(summary, encoding="utf8")
    return rows
