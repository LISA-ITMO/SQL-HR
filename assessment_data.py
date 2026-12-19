"""Общие входные данные B1–B4, проверка ответа и преобразования формата E04."""

FACT_METHODS = ("b3", "b4")


# ── Идентификаторы и ссылки ───────────────────────────────────────────────
# Идентификаторы связывают цитаты, факты и критерии. Дубликат сделал бы ссылку неоднозначной.
def index_by(items, key):
    if not isinstance(items, list):
        raise ValueError(f"Expected an array of {key} entries")

    index = {}
    for item in items:
        value = item[key]
        if not isinstance(value, str) or not value or value in index:
            raise ValueError(f"Invalid or repeated {key}")
        index[value] = item

    return index


# Проверяем, что каждая ссылка встречается один раз и ведёт к существующей записи.
def check_references(ids, index, label):
    if not isinstance(ids, list) or any(not isinstance(item, str) or item not in index for item in ids):
        raise ValueError(f"Unknown or invalid {label}")

    if len(ids) != len(set(ids)):
        raise ValueError(f"Repeated {label}")


# ── Проверка цитат и фактов ───────────────────────────────────────────────
# B1. Модель возвращает цитату и источник. Позицию цитаты в тексте вычисляем сами.
def resolve_document_evidence(profile, citations):
    # Для резюме фрагмент задаёт номер страницы, для анкеты — имя поля.
    documents = {
        (doc["document_id"], doc["page"], doc["field"]): doc for doc in profile["documents"]
    }

    evidence = []
    for citation in index_by(citations, "evidence_id").values():
        source = documents[(citation["document_id"], citation["page"], citation["field"])]
        quote = citation["quote"]
        if not isinstance(quote, str) or not quote.strip():
            raise ValueError("Empty or invalid quote")

        # При двух совпадениях нельзя однозначно восстановить границы цитаты.
        # Смещения считаем в символах от начала фрагмента, правая граница исключается.
        start = source["text"].find(quote)
        if start < 0 or source["text"].find(quote, start + 1) >= 0:
            raise ValueError("Quote must occur exactly once in its source")

        # В результат переносим координаты и версию источника. Полный текст остаётся во входном файле.
        location = {key: value for key, value in source.items() if key != "text"}
        location.update(start=start, end=start + len(quote))
        evidence.append({"evidence_id": citation["evidence_id"], "source": location, "quote": quote})

    return evidence


# Проверяем цепочку ссылок от факта к цитатам и критериям.
# Смысловую связь между текстом цитаты и утверждением эта проверка не устанавливает.
def index_facts(evidence, facts, rubric):
    evidence_index = index_by(evidence, "evidence_id")
    fact_index = index_by(facts, "fact_id")

    # У каждого факта должна быть хотя бы одна цитата. Список подтверждённых критериев может быть пустым.
    for fact in fact_index.values():
        check_references(fact["evidence_ids"], evidence_index, "fact evidence_ids")
        check_references(fact["supported_criteria"], rubric, "fact supported_criteria")
        if not fact["evidence_ids"]:
            raise ValueError("Every fact must have evidence")

    return evidence_index, fact_index


# ── Подготовка входа для B1–B4 ────────────────────────────────────────────
# E04 — формат обмена данными между подготовкой документов и оцениванием.
# Исходный пакет хранит страницы и поля внутри documents[].segments.
# B1 ожидает плоский список, поэтому каждому сегменту добавляем сведения о документе.
# Из учебного пакета берём только входные данные. Готовый ответ в запрос не попадает.
def flatten_documents(package):
    documents = []

    for document in package["documents"]:
        metadata = {key: document[key] for key in ("document_id", "filename", "document_type", "text_version")}
        for segment in document["segments"]:
            documents.append({**metadata, **{key: segment[key] for key in ("page", "field", "text")}})

    return documents


def adapt_e04_documents(package):
    requirement = package["requirement"]
    documents = flatten_documents(package)
    return {
        **{key: requirement[key] for key in ("role", "krm_version", "rubric_version")},
        "candidate_id": package["profile"]["candidate_id"],
        "projects": package["profile"]["projects"],
        "requirement": requirement,
        "documents": documents,
    }


# Здесь определяем, какие сведения получит каждый метод. Это важно для сравнения B1–B4.
def prepare_profile(source, rubric_source=None, *, method="b1"):
    if method == "b1" and is_e04_package(source):
        source = adapt_e04_documents(source)

    # Если отдельную рубрику не передали, ищем её поля в самом профиле.
    shared_fields = ("role", "krm_version", "rubric_version")
    rubric_data = source if rubric_source is None else rubric_source
    source_id = source.get("requirement_id") or source.get("requirement", {}).get("requirement_id")

    # Рубрика может содержать одно требование или весь каталог criteria.json.
    # Во втором случае выбираем индикатор по requirement_id из входного профиля.
    if "requirement" in rubric_data:
        requirement = rubric_data["requirement"]
    else:
        requirements = index_by(rubric_data["requirements"], "requirement_id")
        if source_id not in requirements:
            raise ValueError("No matching requirement_id in the rubric")
        requirement = requirements[source_id]

    # Даже при единственном требовании в рубрике проверяем, что оно относится к этой паре.
    if source_id != requirement["requirement_id"] and (source_id is not None or method != "b1"):
        raise ValueError("The input and rubric must refer to the same requirement")

    profile = {key: rubric_data[key] for key in shared_fields}
    profile["candidate_id"] = source["candidate_id"]

    # В B1 модель сама ищет цитаты в документах. Для остальных методов цитаты уже выбраны.
    if method == "b1":
        profile["documents"] = source["documents"]
        if "projects" in source:
            profile["projects"] = source["projects"]
    else:
        # Защита от утечки готовой оценки в B2–B4.
        if "assessment" in source or "decision" in source:
            raise ValueError(f"{method.upper()} takes evidence before the final assessment")

        # В B2–B4 полного документа может не быть. Проверяем длину цитаты по смещениям.
        # Дословность по оригиналу здесь проверить нельзя.
        evidence = source["evidence"]
        index_by(evidence, "evidence_id")

        for citation in evidence:
            quote = citation["quote"]
            start, end = (citation["source"][key] for key in ("start", "end"))
            if not isinstance(quote, str) or not quote.strip() or type(start) is not int or type(end) is not int:
                raise ValueError("Invalid saved quote or offsets")
            if start < 0 or end - start != len(quote):
                raise ValueError("Saved quote length disagrees with its offsets")

        profile["evidence"] = evidence

        # B2 получает только цитаты, даже если исходный JSON содержит факты для B3 и B4.
        if method in FACT_METHODS:
            facts = source["extracted_facts"]
            index_facts(evidence, facts, index_by(requirement["criteria"], "criterion_id"))
            profile["extracted_facts"] = facts
            for key in ("applicability", "project_applicability"):
                if key in source:
                    profile[key] = source[key]

    # Передаём только выбранный индикатор, чтобы соседние требования не влияли на оценку.
    profile["requirement"] = {
        key: requirement[key] for key in ("requirement_id", "competency_id", "target_level", "criteria")
    }

    return profile


# В E04 идентификатор кандидата вложен в profile. В упрощённом формате он на верхнем уровне.
def is_e04_package(source):
    return "profile" in source and "candidate_id" not in source


# ── Проверка ответа и сборка оценки ───────────────────────────────────────
# Каждое противоречие и каждое свидетельство против вывода должны иметь источник и объяснение.
def check_objections(assessment, evidence):
    for key in ("conflicts", "counterevidence"):
        if not isinstance(assessment[key], list):
            raise ValueError(f"{key} must be an array")

        for item in assessment[key]:
            if not isinstance(item, dict) or item.keys() != {"evidence_ids", "reason"}:
                raise ValueError(f"Each {key} entry must contain only evidence_ids and reason")
            check_references(item["evidence_ids"], evidence, f"{key} evidence_ids")
            if not item["evidence_ids"] or not isinstance(item["reason"], str) or not item["reason"].strip():
                raise ValueError(f"Each {key} entry needs evidence and a reason")


# Общая проверка ответа B1–B4 перед записью. Здесь же восстанавливаем связи по ID.
def build_output(profile, answer):
    requirement = profile["requirement"]
    rubric = index_by(requirement["criteria"], "criterion_id")
    uses_saved_facts = "extracted_facts" in profile

    # Только в B1 ответ модели содержит новые цитаты и факты. Проверяем их по исходным документам.
    if "documents" in profile:
        evidence = resolve_document_evidence(profile, answer["evidence"])
        facts = answer["extracted_facts"]
    else:
        # Для B2–B4 источники фиксированы заранее. Ответ может только ссылаться на их ID.
        if "evidence" in answer or "extracted_facts" in answer:
            raise ValueError("The answer must reference saved sources without replacing them")
        evidence = profile["evidence"]
        facts = profile.get("extracted_facts", [])

    evidence_index, facts = index_facts(evidence, facts, rubric)

    # Состав критериев задаёт рубрика. Пропущенный или добавленный критерий меняет условия оценки.
    criteria = index_by(answer["criteria"], "criterion_id")
    if criteria.keys() != rubric.keys():
        raise ValueError("The answer must assess exactly the criteria in the rubric")

    for criterion_id, criterion in criteria.items():
        check_references(criterion["evidence_ids"], evidence_index, "criterion evidence_ids")
        check_references(criterion["fact_ids"], facts, "criterion fact_ids")

        # Критерий можно пометить NOT_APPLICABLE только при явном applicable=False.
        status = criterion["status"]
        applicable = criterion["applicable"]
        if status not in ("SUPPORTED", "NOT_SUPPORTED", "NOT_APPLICABLE"):
            raise ValueError("Invalid criterion status")
        if applicable is not None and not isinstance(applicable, bool):
            raise ValueError("Invalid criterion applicability")
        if (applicable is False) != (status == "NOT_APPLICABLE"):
            raise ValueError("Criterion status disagrees with applicability")
        if rubric[criterion_id].get("applicable_when") == "always" and applicable is not True:
            raise ValueError("An unconditional criterion must be applicable")

        # Для подтверждения нужна цитата. Если метод получил готовые факты, нужна и ссылка на факт.
        if status == "SUPPORTED" and not criterion["evidence_ids"]:
            raise ValueError("A supported criterion must cite evidence")
        if uses_saved_facts and status == "SUPPORTED" and not criterion["fact_ids"]:
            raise ValueError("A supported criterion must cite saved facts")
        if not isinstance(criterion["reason"], str) or not criterion["reason"].strip():
            raise ValueError("Every criterion must have a reason")

        # Описание и обязательность критерия берём из исходной рубрики.
        criterion.update(description=rubric[criterion_id]["description"], required=rubric[criterion_id]["required"])

    # После проверки отдельных критериев проверяем итог по требованию.
    assessment = answer["assessment"]
    check_references(assessment["evidence_ids"], evidence_index, "assessment evidence_ids")
    if assessment["state"] not in ("SUPPORTED", "PARTIAL", "INSUFFICIENT"):
        raise ValueError("Invalid assessment state")

    # При передаче человеку нужна причина. В остальных случаях ожидаем null.
    if not isinstance(assessment["defer_to_human"], bool):
        raise ValueError("defer_to_human must be a boolean")
    defer_reason = assessment["defer_reason"]
    if assessment["defer_to_human"]:
        if not isinstance(defer_reason, str) or not defer_reason.strip():
            raise ValueError("Manual review requires a reason")
    elif defer_reason is not None:
        raise ValueError("defer_reason must be null if no review is required")

    # Проверяем статус конфликта и ссылки на свидетельства, которые ставят вывод под сомнение.
    if assessment["conflict_status"] not in ("none_detected", "resolved", "unresolved"):
        raise ValueError("Invalid conflict status")
    check_objections(assessment, evidence_index)

    codes = assessment["reason_codes"]
    if (not isinstance(codes, list) or any(not isinstance(code, str) or not code.strip() for code in codes)
            or len(set(codes)) != len(codes)):
        raise ValueError("reason_codes must be an array of unique nonblank strings")
    if not isinstance(assessment["reason"], str) or not assessment["reason"].strip():
        raise ValueError("Assessment must have a reason")

    # Списки подтверждённых и недостающих критериев пересчитываем по проверенным строкам.
    assessment["covered_criteria"] = [key for key, row in criteria.items() if row["status"] == "SUPPORTED"]
    assessment["missing_criteria"] = [
        key for key, row in criteria.items() if row["required"] and row["status"] == "NOT_SUPPORTED"
    ]

    return {
        **{key: profile[key] for key in ("candidate_id", "role", "krm_version")},
        **{key: requirement[key] for key in ("competency_id", "requirement_id", "target_level")},
        "evidence": evidence,
        "extracted_facts": list(facts.values()),
        "criteria": list(criteria.values()),
        "assessment": assessment,
    }


# ── Экспорт результата B1 в E04 ───────────────────────────────────────────
# Для B1 с входом E04 собираем дополнительный файл e04.json с исходными документами
# и новой оценкой. Проверяем ограничения формата, включая роль, уровень и связи фактов.
def build_e04_package(source, profile, output):
    requirement = {**source["requirement"], **profile["requirement"]}
    requirement.update(role=profile["role"], krm_version=profile["krm_version"], rubric_version=profile["rubric_version"])
    requirement["criteria"] = [
        {key: row[key] for key in ("criterion_id", "description", "required")} for row in requirement["criteria"]
    ]

    # В E04 уровень должен быть задан, а роль должна присутствовать в анкете.
    if not isinstance(requirement["target_level"], str) or not requirement["target_level"].strip():
        raise ValueError("E04 requires a nonblank target_level")
    if requirement["role"] not in source["application"]["roles"]:
        raise ValueError("The E04 application does not include the rubric role")

    criteria = []
    for row in output["criteria"]:
        criterion = {key: row[key] for key in
                     ("criterion_id", "description", "required", "applicable", "status", "fact_ids", "evidence_ids", "reason")}
        if criterion["applicable"] is None:
            if criterion["status"] == "SUPPORTED":
                raise ValueError("E04 cannot record support for a criterion with unknown applicability")
            # E04 требует булево поле applicable. Статус UNKNOWN сохраняет отличие от NOT_APPLICABLE.
            criterion.update(applicable=True, status="UNKNOWN")
        criteria.append(criterion)

    # По этим индексам сверяем ссылки между проектами, фактами и критериями.
    criteria_by_id = index_by(criteria, "criterion_id")
    facts = index_by(output["extracted_facts"], "fact_id")
    projects = index_by(source["profile"]["projects"], "project_id")
    fact_fields = {"fact_id", "evidence_ids", "actor", "action", "project_id", "project",
                   "technologies", "result", "attribution", "supported_criteria"}

    for fact_id, fact in facts.items():
        if fact.keys() != fact_fields:
            raise ValueError("Invalid E04 fact fields")
        if any(not isinstance(fact[key], str) or not fact[key].strip() for key in ("actor", "action", "attribution")):
            raise ValueError("E04 facts require actor, action and attribution")

        # Если указан ID проекта, название в факте должно совпадать с названием в профиле.
        if fact["project_id"] is not None:
            project = projects.get(fact["project_id"])
            if project is None or project["project"] != fact["project"]:
                raise ValueError("Unknown or inconsistent E04 fact project")

        # Если факт подтверждает критерий, этот критерий должен содержать обратную ссылку на факт.
        for criterion_id in fact["supported_criteria"]:
            if fact_id not in criteria_by_id[criterion_id]["fact_ids"]:
                raise ValueError("E04 supporting fact is missing from its criterion")

    # Критерий должен ссылаться на все цитаты, на которых основаны его факты.
    for criterion in criteria:
        for fact_id in criterion["fact_ids"]:
            if not set(facts[fact_id]["evidence_ids"]).issubset(criterion["evidence_ids"]):
                raise ValueError("E04 criterion is missing its fact's evidence")

    # Пересчитываем списки критериев после преобразования статусов в формат E04.
    fields = ("state", "evidence_ids", "conflict_status", "conflicts", "counterevidence",
              "defer_to_human", "defer_reason", "reason_codes", "reason")
    assessment = {key: output["assessment"][key] for key in fields}
    assessment["covered_criteria"] = [row["criterion_id"] for row in criteria if row["status"] == "SUPPORTED"]
    assessment["missing_criteria"] = [
        row["criterion_id"] for row in criteria if row["required"] and row["applicable"] and row["status"] != "SUPPORTED"
    ]

    return {
        **{key: source[key] for key in ("profile", "application", "documents")},
        "requirement": requirement,
        "answer": {**output, "criteria": criteria, "assessment": assessment},
    }
