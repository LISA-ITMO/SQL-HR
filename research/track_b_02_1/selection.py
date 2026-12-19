"""E05. Сначала связи по всем материалам, затем разделение и выпуск."""
import json
import re
from collections import Counter, defaultdict, deque

from overlap import Graph, norm, latin
from resumes import digest, encoded, formatted, save

CONTACT = re.compile(
    r"https?://\S+|www\.\S+|[\w.+-]+@[\w.-]+|@\w+|(?:t\.me|github\.com)/\S+"
    r"|(?<!\w)\+?\d(?:[ ()-]*\d){9,}(?!\w)|\b\d{6}\b"
    r"|\b(?:паспорт|снилс|дата рождения|домашний адрес|адрес проживания|гражданство|"
    r"полис|место жительства|зарплата|диагноз|инвалидность|дата рожд\.|birth date)\s*[:—-]?[^\n;]*",
    re.I)
IDENTITY = {"email", "handle", "name", "phone", "file", "same_text", "near_document"}


def personal(row):
    contacts = row["contacts"]
    names = set(re.findall(r"[a-zа-я]+", norm(contacts["name"])))
    names.update(latin(t) for t in list(names))
    names.update(norm(v).strip() for v in contacts.values())
    names.add(row["raw_id"])
    names.add(row["isu"])
    return names - {""}


def clean(text, names):
    """Метки относятся к исходному тексту. В журнале нет удалённых фрагментов."""
    tokens = sorted(names, key=len, reverse=True)
    pattern = CONTACT.pattern
    if tokens:
        variants = [re.escape(t).replace("е", "[её]") for t in tokens]
        pattern += r"|(?<!\w)(?:" + "|".join(variants) + r")(?!\w)"
    masks = []

    def hide(match):
        masks.append([match.start(), match.end()])
        return "[скрыто]"

    pattern += r"|\b[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+(?:ович|евич|овна|евна|ична)\b"
    return re.sub(pattern, hide, text, flags=re.I), masks


def gather(rows, journal, folder):
    graph = Graph()
    people, docs = defaultdict(set), defaultdict(dict)
    owners = {}
    for row in rows:
        aid = row["application_id"]
        who = row["candidate_id"] or "unlinked-" + aid
        owners[aid] = who
        people[who].update(personal(row))
        graph.identity(who, row["contacts"])
        if row.get("project_id"):
            graph.put(who, "project", row["project_id"])
        for field, value in row["fields"].items():
            if field.startswith(("Желаемая роль", "Выберите тематику", "Приоритет")):
                continue
            graph.content(who, value, "form")
    for rec in journal:
        aid = rec["application_id"]
        who = owners[aid]
        if "document_id" in rec:
            graph.put(who, "drive", rec["document_id"])
        if "file_hash" not in rec:
            continue
        sha = rec["file_hash"]
        doc = json.loads((folder / "texts" / (sha + ".json")).read_bytes())
        if doc["file_hash"] != sha:
            raise ValueError("Нарушена связь E02 с документом")
        graph.put(who, "file", sha)
        if not any(s["text"].strip() for s in doc["segments"]):
            continue
        if digest(encoded(doc["segments"])) != rec["text_version"]:
            raise ValueError("Изменился текст E02")
        graph.put(who, "same_text", rec["text_version"])
        if (who, sha) not in graph.seen:
            graph.seen.add((who, sha))
            graph.content(who, "\n".join(s["text"] for s in doc["segments"]), "cv")
        if rec["status"] == "ok":
            docs[aid][sha] = doc
    graph.finish()
    return graph, people, docs


def make_profile(code, row, docs, names):
    aid = "A" + code[1:]
    masks, documents = [], []

    def add(kind, filename, segments):
        did = f"{code}-D{len(documents)+1}"
        cleaned = []
        for s in segments:
            text, spans = clean(s["text"], names)
            if spans:
                masks.append(dict(document_id=did, page=s["page"], field=s["field"], spans=spans))
            cleaned.append(dict(s, text=text))
        documents.append(dict(document_id=did, application_id=aid, document_type=kind,
                              filename=filename, text_version=digest(encoded(cleaned)), segments=cleaned))

    for i, doc in enumerate(docs.values(), 1):
        add("cv", f"cv{i}." + doc["format"], doc["segments"])
    add("application_form", "form.xlsx", [dict(field=k, page=None, text=v)
                                         for k, v in row["fields"].items() if v])
    application = dict(candidate_id=code, application_id=aid, cohort_id=row["cohort_id"],
                       roles=["ML Engineer"])
    return dict(profile=dict(candidate_id=code, projects=[]), application=application,
                documents=documents), masks


def varied(rows):
    groups = defaultdict(deque)
    for r in sorted(rows, key=lambda x: x["source_row"]):
        groups[r["exp"], r["work"]].append(r)
    while any(groups.values()):
        for group in groups.values():
            if group:
                yield group.popleft()


QUESTIONS = {
    "BD-2.1": "Как кандидат проверял качество данных или разметки?",
    "ML-2.1": "Какую задачу решал кандидат и как участвовал в выборе и применении метода?",
    "ML-2.2": "Как кандидат обрабатывал пропуски и создавал признаки?",
    "ML-2.3": "Как кандидат оценивал модель и учитывал дисбаланс классов, если он был?",
}


def pairs(ids, requirements):
    result = [dict(candidate_id=p, requirement_id=r, description=QUESTIONS[r])
              for p in ids for r in requirements]
    if len({(x["candidate_id"], x["requirement_id"]) for x in result}) != len(ids) * 4:
        raise ValueError("Нарушена уникальность пар")
    return result


def annotator_guide(ids):
    count = len(ids)
    links = " · ".join(f"[{code}]({code}.json)" for code in ids)
    return f"""# ML Engineer · первый раунд разметки

В этом наборе {count} профилей. Для каждого проверьте четыре требования.
Всего заданий — {4 * count}. Все материалы уже в этой папке. Запускать программу и открывать исходные таблицы не нужно.

## Как разобрать одну пару

1. Откройте [список заданий](pairs_{4 * count}.json). Одна запись — один кандидат (`candidate_id`) и одно требование (`requirement_id`). В `description` указан вопрос.
2. Откройте профиль по его ID ниже. В разделе `documents` найдите резюме (`cv`) и ответы анкеты (`application_form`). Текст находится в `segments` в поле `text`.
3. В [требованиях](requirements.json) найдите код из пары. В `source` приведена формулировка КРМ, в `pilot` — критерии разметки. Проверяйте личный вклад кандидата отдельно от действий команды.
4. В согласованной форме разметки укажите ID пары (кандидат и требование), критерий и дословную цитату для каждого подтверждения. Сохраните `document_id`, `text_version` и номер страницы `page` для CV или имя поля `field` для анкеты. Смещения считайте от начала текста страницы или поля с нуля, правую границу исключайте.

Если текст скрыт или страница не читается, отметьте это в разметке. Не восстанавливайте пропущенные сведения по догадке.

## Профили

{links or 'В этом выпуске нет профилей для разметки.'}

[Список ID](first_{count}.json) задаёт порядок профилей. [Версия выпуска](manifest.json) нужна для сверки одинакового набора у разметчиков.
Сохраняйте ответы отдельно от исходных JSON. Материалы предназначены только для участников разметки.
"""


def release_guide(first, total, release_id):
    count = len(first)
    links = " · ".join(f"[{code}](development/{code}.json)" for code in first)
    return f"""# ML Engineer · выпуск v2

[Итоги E01–E05](SUMMARY.md) · [Состав выборки](dataset_manifest.csv) · [Правила отбора](E05.md)

## Первый прогон · {count} комплектов в development/

{links or 'Профили для первого прогона отсутствуют.'}

Откройте любой ID выше. Один файл профиля объединяет анкету и резюме после маскирования.
В `documents` найдите документ типа `cv`. Текст каждого фрагмента лежит в `segments → text`.

| Файл | Как использовать |
|---|---|
| [Список ID](development/first_{count}.json) | Определяет порядок профилей первого прогона. Для каждого ID откройте одноимённый JSON. |
| [Задания](development/pairs_{4*count}.json) | Каждая из {4*count} пар связывает профиль с одним требованием. |
| [Требования](development/requirements.json) | Найдите требование по ID из пары и проверьте его критерии. |
| [Версия](development/manifest.json) | Сверьте идентификатор выпуска и контрольные суммы файлов. |

Перед выдачей Антон выборочно сверяет анкеты с CV, общие проекты и сохранность свидетельств после маскирования.
После проверки обоим разметчикам и Артёму нужен один и тот же каталог `development/` целиком.

## Как найти исходный текст CV · только для внутренней сверки

1. В [control/crosswalk.json](control/crosswalk.json) найдите ID профиля. Поле `masks` показывает замены, `source_row` — строку таблицы.
2. По `application_id` откройте [анкету](private/applications.json) и найдите все её записи в [журнале CV](private/journal.json). Для любой заявки вне выборки начните с анкеты.
3. Возьмите `file_hash` из журнала и откройте в [private/texts/](private/texts/) файл с этим именем и расширением .json. Внутри — текст до маскирования, версия и фрагменты. Если хеша нет, проверьте `access` и `status` в журнале.

## Что остаётся закрытым

| Папка | Содержимое |
|---|---|
| [private/](private/) | [Статистика анкет](private/E01.md), [результаты извлечения](private/E02.md), источники, тексты и [выгрузка КРМ](private/krm/). |
| [control/](control/) | Связь с исходными заявками, причины исключений в `exclusions.json`, совпадения в `edges.json` и группы в `components.json`. |
| [edition/](edition/) | Полные {total} профилей, включая первый набор и резерв для независимой проверки. Итоговый состав v2 закреплён в [manifest.json](edition/manifest.json). |

Идентификатор выпуска — `{release_id}`.
"""


def build(rows, journal, out, requirements):
    graph, people, docs = gather(rows, journal, out / "private")
    control, edition, dev = (out / n for n in ("control", "edition", "development"))
    for folder in (control, edition, dev):
        folder.mkdir(mode=0o700)
    excluded, packages, mapping, groups, versions = {}, {}, {}, {}, {}
    pool = defaultdict(list)
    for row in rows:
        aid = row["application_id"]
        if not row["candidate_id"] or not row["dated"]:
            excluded[aid] = "review_identity_or_time"
        elif not row["selected"]:
            excluded[aid] = "earlier_application"
        elif not row["ml"]:
            excluded[aid] = "other_role"
        elif not docs[aid]:
            excluded[aid] = "no_readable_cv"
        else:
            pool[row["cohort_id"]].append(row)

    chosen, taken = [], set()
    for season, limit in [("2025/26", 18), ("2026/27", 12)]:
        count = 0
        for row in varied(pool[season]):
            aid, who = row["application_id"], row["candidate_id"]
            group = graph.find(who)
            if who in taken or any(graph.edges.get(tuple(sorted((who, t))), set()) & IDENTITY for t in taken):
                excluded[aid] = "identity_or_document"
            elif groups.get(group, season) != season:
                excluded[aid] = "linked_component"
            elif count >= limit:
                excluded[aid] = "quota"
            else:
                code = f"P{len(chosen)+1:03}"
                package, masks = make_profile(code, row, docs[aid], people[who])
                if not any(s["text"].replace("[скрыто]", "").strip()
                           for d in package["documents"] if d["document_type"] == "cv" for s in d["segments"]):
                    excluded[aid] = "no_text_after_mask"
                    continue
                count += 1
                taken.add(who)
                groups[group] = season
                packages[code] = package
                versions[code] = digest(formatted(package))
                mapping[code] = dict(candidate_id=who, application_id=aid, component=group,
                                     source_row=row["source_row"], source_version=row["source_version"],
                                     files=list(docs[aid]), masks=masks,
                                     review_pages=[i for i, d in enumerate(docs[aid].values(), 1)
                                                   if d["pagination"] == "pagination_unverified"
                                                   or any(f != "ok" for f in d["flags"])])
                chosen.append(dict(candidate_id=code, cohort_id=season, evidence_set_version=versions[code],
                                   split="development" if season == "2025/26" else "reserve",
                                   experience=row["exp"], work=row["work"]))

    save(control / "crosswalk.json", mapping)
    save(control / "components.json", {p: graph.find(p) for p in graph.parent})
    save(control / "exclusions.json", excluded)
    save(control / "edges.json", [[a, b, sorted(tags)] for (a, b), tags in graph.edges.items()])
    ids = list(packages)
    development = [x["candidate_id"] for x in chosen if x["split"] == "development"]
    first = development[:12]
    release = dict(version="v2", profiles=chosen, requirements_sha256=digest(encoded(requirements)))
    release_id = digest(encoded(release))
    for folder, subset in ((edition, ids), (dev, first)):
        for code in subset:
            save(folder / (code + ".json"), packages[code])
        save(folder / "requirements.json", requirements)
        label = "first" if folder == dev else "extended"
        save(folder / f"{label}_{len(subset)}.json", subset)
        save(folder / f"pairs_{4*len(subset)}.json", pairs(subset, requirements))
        if folder == dev:
            (folder / "README.md").write_text(annotator_guide(subset), encoding="utf8")
        manifest = dict(release, edition_id=release_id, profiles=[x for x in chosen if x["candidate_id"] in subset],
                        files={p.name: digest(p.read_bytes()) for p in folder.iterdir()})
        save(folder / "manifest.json", manifest)
    instructions = release_guide(first, len(ids), release_id)
    if len(first) < 12:
        instructions += "\nПервый набор неполный. Не выдавать как готовые 48 пар.\n"
    (out / "README.md").write_text(instructions, encoding="utf8")
    reasons = Counter(excluded.values())
    summary = [f"# E05 · v2 · {len(ids)}/30, первый прогон {len(first)}/12",
               "Чередование по наличию и формальности опыта и коммерческого опыта.",
               "Проверка графа всех заявок до отбора. Все совпавшие участники связаны внутри одной части.",
               f"Резерв {len(ids)-len(development)}. Групп в выпуске {len(groups)}.",
               f"Профилей с заменами {sum(bool(v['masks']) for v in mapping.values())}. Проверка человеком ожидается.",
               f"Профилей для сверки страниц {sum(bool(v['review_pages']) for v in mapping.values())}.",
               "Исключения по заявкам (одна основная причина)"]
    summary += [f"- {k} — {v}" for k, v in sorted(reasons.items())]
    summary += ["\nСовпадения по всем формам (число пар на признак)"]
    summary += [f"- {k} — {v}" for k, v in Counter(t for tags in graph.edges.values() for t in tags).items()]
    (out / "E05.md").write_text("\n".join(summary) + "\n", encoding="utf8")
    return len(first), len(ids)
