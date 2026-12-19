"""Проверка отдельной оценки по её основаниям. Адаптация SQL-HR #69 и #72."""

import assessment_data as baseline

REVIEW_STATES = ("JUSTIFIED", "UNJUSTIFIED", "UNCERTAIN")
ASSESSMENT_STATES = ("SUPPORTED", "PARTIAL", "INSUFFICIENT")


def check_quote(documents, citation):
    source = citation["source"]
    location = (source["document_id"], source["page"], source["field"])
    document = documents.get(location)
    if document is None:
        return "SOURCE_NOT_FOUND"
    if source["text_version"] != document["text_version"]:
        return "SOURCE_VERSION_MISMATCH"
    start, end = source["start"], source["end"]
    text = document["text"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
        return "INVALID_SPAN"
    return "MATCH" if text[start:end] == citation["quote"] else "QUOTE_MISMATCH"


def prepare_review(profile, answer):
    if (answer["candidate_id"], answer["requirement_id"]) != (
        profile["candidate_id"], profile["requirement"]["requirement_id"]
    ):
        raise ValueError("The reviewed answer must refer to the same candidate and requirement")
    if answer["assessment"]["state"] not in ASSESSMENT_STATES:
        raise ValueError("Invalid state in the reviewed answer")
    documents = {
        (source["document_id"], source["page"], source["field"]): source for source in profile["documents"]
    }
    evidence = baseline.index_by(answer["evidence"], "evidence_id")
    quote_checks = [
        {"evidence_id": evidence_id, "status": check_quote(documents, citation)}
        for evidence_id, citation in evidence.items()
    ]
    return {
        "requirement": profile["requirement"],
        "reviewed_answer": {key: answer[key] for key in ("evidence", "extracted_facts", "criteria", "assessment")},
        "quote_checks": quote_checks,
    }


def validate_verification(model_input, verdict):
    valid_evidence = {row["evidence_id"] for row in model_input["quote_checks"] if row["status"] == "MATCH"}
    reviewed = model_input["reviewed_answer"]
    facts = baseline.index_by(reviewed["extracted_facts"], "fact_id")
    criteria = baseline.index_by(reviewed["criteria"], "criterion_id")
    supported_criteria = {key for key, row in criteria.items() if row["status"] == "SUPPORTED"}
    justified_criteria = set()
    sections = (
        ("fact_checks", "fact_id", facts, facts),
        ("criterion_checks", "criterion_id", baseline.index_by(model_input["requirement"]["criteria"], "criterion_id"),
         criteria),
    )
    for section, key, expected, originals in sections:
        rows = baseline.index_by(verdict[section], key)
        if rows.keys() != expected.keys():
            raise ValueError(f"{section} must check every {key} exactly once")
        for row_id, row in rows.items():
            validate_finding(row)
            evidence_ids = row["evidence_ids"]
            baseline.check_references(evidence_ids, valid_evidence, f"{section} evidence_ids")
            if row["status"] != "JUSTIFIED":
                continue
            original = originals.get(row_id)
            if original is None:
                raise ValueError(f"Cannot justify missing {key} {row_id}")
            if key == "criterion_id" and row_id not in supported_criteria:
                continue
            linked_evidence = set(original["evidence_ids"])
            for fact_id in original.get("fact_ids", []):
                linked_evidence.update(facts.get(fact_id, {}).get("evidence_ids", []))
            if not evidence_ids or not linked_evidence.issuperset(evidence_ids):
                raise ValueError(f"Justified {key} {row_id} must cite linked matching evidence")
            if key == "criterion_id":
                justified_criteria.add(row_id)
    conclusion = verdict["conclusion"]
    validate_finding(conclusion)
    state = conclusion["expected_state"]
    if state not in (*ASSESSMENT_STATES, None):
        raise ValueError("Invalid expected assessment state")
    if conclusion["status"] != "JUSTIFIED":
        return
    if state != reviewed["assessment"]["state"]:
        raise ValueError("A justified assessment must match the expected assessment state")
    if state in ("SUPPORTED", "PARTIAL") and (
        not supported_criteria or justified_criteria != supported_criteria
    ):
        raise ValueError("A positive assessment must rely on justified supported criteria")
    if state == "SUPPORTED":
        checks = baseline.index_by(verdict["criterion_checks"], "criterion_id")
        for definition in model_input["requirement"]["criteria"]:
            if not definition["required"]:
                continue
            criterion_id = definition["criterion_id"]
            original = criteria.get(criterion_id, {})
            supported = original.get("applicable") is True and criterion_id in justified_criteria
            not_applicable = (
                original.get("applicable") is False
                and original.get("status") == "NOT_APPLICABLE"
                and checks[criterion_id]["status"] == "JUSTIFIED"
                and definition.get("applicable_when") != "always"
            )
            if not (supported or not_applicable):
                raise ValueError("A fully supported assessment must justify all required criteria")


def validate_finding(finding):
    if finding["status"] not in REVIEW_STATES:
        raise ValueError("Invalid verification status")
    if not isinstance(finding["reason"], str) or not finding["reason"].strip():
        raise ValueError("Every verification finding must have a reason")
