"""Строгие схемы ответов модели для Chat Completions и локальной проверки."""

TEXT = {"type": "string"}
OPTIONAL_TEXT = {"type": ["string", "null"]}


def obj(**fields):
    # В strict-режиме ключи обязательны. Неизвестное значение передаётся как null.
    return {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}


def array(item, **limits):
    return {"type": "array", "items": item, **limits}


def enum(*values):
    return {"type": "string", "enum": list(values)}


def references(definitions, name, ids):
    # Один перечень ID на всю схему, даже когда на него ссылаются десятки полей.
    ids = list(dict.fromkeys(ids))
    if not ids:
        return array(TEXT, maxItems=0)
    definitions[name] = enum(*ids)
    return array({"$ref": f"#/$defs/{name}"})


# ── Извлечение и перепроверка событий ─────────────────────────────────────
def event_schema(data):
    definitions = {}
    refs = references(definitions, "source_id", data["sources"])
    event = obj(
        event=OPTIONAL_TEXT,
        object=OPTIONAL_TEXT,
        fields=obj(**{key: refs for key in data["fields"]}),
        balance_status=enum("unknown", "balanced", "imbalanced", "regression"),
        dispute=enum("none", "material", "incidental"),
        conflicting_ids=refs,
    )
    return {**obj(events=array(event)), "$defs": definitions}


# ── Оценка по документам, цитатам или фактам ──────────────────────────────
def assessment_schema(method, profile):
    definitions = {}
    criteria = profile["requirement"]["criteria"]
    criterion_id = enum(*(row["criterion_id"] for row in criteria))
    fields = {}

    if method == "b1":
        # В B1 модель создаёт ID фактов и цитат. Связи проверяет build_output.
        evidence_ids = fact_ids = array(TEXT)
        documents = dict.fromkeys(doc["document_id"] for doc in profile["documents"])
        fields["evidence"] = array(obj(
            evidence_id=TEXT, document_id=enum(*documents) if documents else TEXT,
            page={"type": ["integer", "null"]}, field=OPTIONAL_TEXT, quote=TEXT,
        ))
        fields["extracted_facts"] = array(obj(
            fact_id=TEXT, evidence_ids=array(TEXT, minItems=1), actor=TEXT, action=TEXT,
            project_id=OPTIONAL_TEXT, project=OPTIONAL_TEXT, technologies=array(TEXT),
            result=OPTIONAL_TEXT, attribution=TEXT, supported_criteria=array(criterion_id),
        ))
    else:
        # B2 и B3 могут ссылаться только на входные данные. У B2 fact_ids всегда пуст.
        evidence_ids = references(definitions, "evidence_id",
                                  (row["evidence_id"] for row in profile["evidence"]))
        facts = profile["extracted_facts"] if method == "b3" else []
        fact_ids = references(definitions, "fact_id", (row["fact_id"] for row in facts))

    row = obj(criterion_id=criterion_id, applicable={"type": ["boolean", "null"]},
              status=enum("SUPPORTED", "NOT_SUPPORTED", "NOT_APPLICABLE"),
              evidence_ids=evidence_ids, fact_ids=fact_ids, reason=TEXT)
    fields["criteria"] = array(row, minItems=len(criteria), maxItems=len(criteria))

    objection = obj(evidence_ids=evidence_ids, reason=TEXT)
    fields["assessment"] = obj(
        state=enum("SUPPORTED", "PARTIAL", "INSUFFICIENT"),
        evidence_ids=evidence_ids,
        conflict_status=enum("none_detected", "resolved", "unresolved"),
        conflicts=array(objection), counterevidence=array(objection),
        defer_to_human={"type": "boolean"}, defer_reason=OPTIONAL_TEXT,
        reason_codes=array(TEXT), reason=TEXT,
    )
    schema = obj(**fields)
    if definitions:
        schema["$defs"] = definitions
    return schema


def verification_schema(data):
    # Отдельная проверка каждого факта и критерия, затем обоснованности вывода.
    answer = data["reviewed_answer"]
    definitions = {}
    refs = references(definitions, "citation", (row["evidence_id"] for row in answer["evidence"]))
    status = enum("JUSTIFIED", "UNJUSTIFIED", "UNCERTAIN")

    def checks(items, key):
        if not items:
            return array(TEXT, maxItems=0)
        ids = enum(*(row[key] for row in items))
        finding = obj(**{key: ids}, status=status, evidence_ids=refs, reason=TEXT)
        return array(finding, minItems=len(items), maxItems=len(items))

    schema = obj(
        fact_checks=checks(answer["extracted_facts"], "fact_id"),
        criterion_checks=checks(data["requirement"]["criteria"], "criterion_id"),
        conclusion=obj(status=status, reason=TEXT, expected_state={
            "type": ["string", "null"], "enum": ["SUPPORTED", "PARTIAL", "INSUFFICIENT", None]}),
    )
    if definitions:
        schema["$defs"] = definitions
    return schema


def response_format(stage, method, data):
    if stage == "verify_answer":
        schema = verification_schema(data)
        name = "verify_answer"
    elif stage == "judge":
        # Судья видит две анонимные оценки и исходный профиль.
        verdict = obj(verdict=enum("ACCEPT", "REJECT", "UNCERTAIN"), reason=TEXT)
        schema = obj(state=enum("SUPPORTED", "PARTIAL", "INSUFFICIENT"),
                     A=verdict, B=verdict, reason=TEXT)
        name = "blind_review"
    elif stage in ("extract", "verify"):
        schema = event_schema(data)
        name = f"{stage}_events"
    elif stage == "assessment" and method in ("b1", "b2", "b3"):
        schema = assessment_schema(method, data)
        name = f"{method}_assessment"
    else:
        raise ValueError("Unexpected model stage")

    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}


def response_validator(schema):
    # Проверяем зависимость до отправки платного запроса. Для локального B4 она не нужна.
    try:
        from jsonschema import Draft202012Validator
    except ImportError as error:
        raise ValueError("Install jsonschema from requirements.txt before using the model") from error

    return Draft202012Validator(schema)


def validate_response(answer, validator):
    # В журнал попадают путь и нарушенное правило, без текста цитат и документов.
    error = next(validator.iter_errors(answer), None)
    if error:
        path = error.json_path
        label = "criterion evidence_ids" if path.startswith("$.criteria[") and ".evidence_ids" in path else "response"
        raise ValueError(f"Invalid {label} at {path} ({error.validator})")
