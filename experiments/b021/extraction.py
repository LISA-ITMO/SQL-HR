"""Извлечение событий по схеме track_b/decision/events.py для B2–B4."""

import re

FIELDS = {
    "ML-2.1": dict(task="Названа конкретная задача машинного обучения",
                   applied="Метод действительно применили к задаче",
                   selected="Сам кандидат участвовал в выборе метода",
                   trained="Сам кандидат обучил или применил метод"),
    "ML-2.2": dict(prep="Кандидат выполнил предобработку данных",
                   features="Кандидат создал, изменил или отобрал признаки"),
    "ML-2.3": dict(choice="Кандидат выбрал метрику для модели",
                   evaluation="Кандидат измерил качество на тесте или кросс-валидации",
                   balance="Указано распределение классов или тип задачи",
                   adjustment="Кандидат явно учёл дисбаланс в решении"),
    "BD-2.1": dict(condition="Названо проверяемое требование к данным",
                   checked="Кандидат лично проверил или обеспечил выполнение требования"),
}
RULES = {
    "ML-2.1": "Нужны задача, применение метода, личное участие и в выборе, и в применении того же метода. Применение командой подтверждает только применение. Обучение не доказывает выбор.",
    "ML-2.2": "Нужны личная предобработка и работа с признаками на тех же данных.",
    "ML-2.3": "Нужны личный выбор метрики и измерение той же метрики на тесте или кросс-валидации. При дисбалансе нужен его явный учёт. При неизвестном балансе полное подтверждение невозможно. При регрессии или сбалансированных классах учёт не нужен.",
    "BD-2.1": "Нужны проверяемое требование к данным и личная проверка этого условия.",
}

# ── 1. Разбиение по предложениям с сохранением страницы или поля анкеты ──
def split_documents(documents):
    sources = {}
    for doc in documents:
        for match in re.finditer(r"\S[^\n]*?(?=[.!?…](?:\s|$)|\n|$)[.!?…]?", doc["text"]):
            quote = match[0].rstrip()
            key = f"E{len(sources) + 1}"
            location = {k: v for k, v in doc.items() if k != "text"}
            location.update(start=match.start(), end=match.start() + len(quote))
            sources[key] = {"evidence_id": key, "quote": quote, "source": location}
    return sources


# ── 2. Модель выбирает ID. Текст и координаты всегда берём из оригинала ──
def validate_events(result, req, sources):
    events = result["events"]
    if not isinstance(events, list):
        raise ValueError("Expected an array of events")
    for event in events:
        fields = event["fields"]
        if not isinstance(fields, dict) or fields.keys() != FIELDS[req].keys():
            raise ValueError("Unexpected event fields")
        for name in ("event", "object"):
            if event[name] is not None and not isinstance(event[name], str):
                raise ValueError("Invalid event or object")
        for ids in [*fields.values(), event["conflicting_ids"]]:
            if not isinstance(ids, list) or not set(ids) <= sources.keys():
                raise ValueError("Unknown evidence reference")
        if event["balance_status"] not in ("unknown", "balanced", "imbalanced", "regression"):
            raise ValueError("Invalid balance status")
        if event["dispute"] not in ("none", "material", "incidental"):
            raise ValueError("Invalid dispute")
        if event["dispute"] != "none" and len(set(event["conflicting_ids"])) < 2:
            raise ValueError("A conflict needs two distinct citations")
    return events


# ── 3. Привязка действий к критериям внутри одного события ───────────────
def compile_facts(profile, sources, events):
    req = profile["requirement"]["requirement_id"]
    selected, facts, applicability = set(), [], {}

    for i, event in enumerate(events, 1):
        group = f"G{i}"
        fields = event["fields"]
        material = event["dispute"] == "material"
        selected.update(key for ids in fields.values() for key in ids)

        if req == "ML-2.1":
            # Личный выбор и применение должны относиться к одному методу.
            personal = fields["selected"] and fields["trained"] and event["object"] and not material
            marks = [fields["task"], fields["applied"],
                     fields["selected"] + fields["trained"] if personal else []]
        elif req == "ML-2.3":
            # У разных проектов может быть разный баланс классов.
            balance = event["balance_status"] if fields["balance"] else "unknown"
            applicability[group] = {"C3": {"balanced": False, "regression": False,
                                           "imbalanced": True}.get(balance)}
            marks = [fields["choice"], fields["evaluation"], fields["adjustment"]]
        else:
            marks = [fields[name] for name in FIELDS[req]]

        # Сохраняем действия с исходными ссылками, в том числе частичные основания.
        context = dict(project_id=group, project=event["event"], object=event["object"])
        actions = {FIELDS[req][name]: ids for name, ids in fields.items() if ids}
        if actions:
            facts.append(dict(context, fact_id=f"A{i}", actions=actions,
                              evidence_ids=sorted({key for ids in actions.values() for key in ids}),
                              supported_criteria=[], conflict=False))
        for j, ids in enumerate(marks, 1):
            if ids:
                facts.append(dict(context, fact_id=f"F{i}_{j}", evidence_ids=sorted(set(ids)),
                                  supported_criteria=[f"C{j}"], conflict=False))

        if event["dispute"] != "none":
            ids = sorted(set(event["conflicting_ids"]))
            selected.update(ids)
            facts.append(dict(context, fact_id=f"D{i}", evidence_ids=ids, supported_criteria=[],
                              conflict=True, conflict_affects_requirement=material))

    # B2 получит только evidence. B3 и B4 используют этот же файл целиком.
    result = dict(candidate_id=profile["candidate_id"], requirement_id=req,
                  evidence=[row for key, row in sources.items() if key in selected],
                  extracted_facts=facts)
    if applicability:
        result["project_applicability"] = applicability
    return result


def extract_facts(profile, predict):
    req = profile["requirement"]["requirement_id"]
    if req not in FIELDS:
        raise ValueError("Unsupported requirement for extraction")
    sources = split_documents(profile["documents"])
    if not sources:
        raise ValueError("No readable document text")

    payload = dict(rule=RULES[req], fields=FIELDS[req], requirement=profile["requirement"],
                   scope="Объединяй только явно связанные свидетельства.",
                   dispute="material, если противоречие меняет итог, иначе incidental.",
                   sources={key: row["quote"] for key, row in sources.items()})
    # В рубрике 0.2 личное действие может подтвердить C2 отдельно от правила C1.
    if req == "BD-2.1" and profile["rubric_version"] == "0.2":
        payload["fields"] = dict(
            condition="Правило качества названо или однозначно следует из проверки",
            checked="Кандидат сам проверил данные, выполнил разметку или сформировал выборки",
        )
        payload["rule"] = (
            "Разбиение и разметка сами по себе не доказывают правило качества. "
            "Объединяй C1 и C2, только если действие проверяет или обеспечивает это правило."
        )

    draft = predict("extract", payload)
    validate_events(draft, req, sources)
    checked = predict("verify", dict(payload, proposal=draft))
    return compile_facts(profile, sources, validate_events(checked, req, sources))
