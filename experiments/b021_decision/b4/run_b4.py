"""B4: the same facts file as Artem's B3, decided by Dasha's combination rules.

The input is experiments/track_b/examples/p001_ml21_facts.json (or the same shape):
candidate_id, requirement_id, evidence, extracted_facts. There is no assessment.
Each fact already lists supported_criteria. This script does not call a model.
It only combines those marks inside one project, then writes the shared answer shape.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

RULES_VERSION = "b4-v0.2"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def rubric_for(data: dict, requirement_id: str) -> dict:
    if "requirement" in data:
        requirement = data["requirement"]
        if requirement["requirement_id"] != requirement_id:
            raise ValueError("The facts file and the rubric name different requirements")
        return data
    matches = [item for item in data["requirements"] if item["requirement_id"] == requirement_id]
    if len(matches) != 1:
        raise ValueError(f"Rubric has no single requirement {requirement_id}")
    requirement = matches[0]
    return {
        "role": data["role"],
        "krm_version": data["krm_version"],
        "rubric_version": data["rubric_version"],
        "unknown_applicability": data.get("unknown_applicability", "block_supported"),
        "requirement": {
            "requirement_id": requirement["requirement_id"],
            "competency_id": requirement["competency_id"],
            "target_level": requirement.get("target_level"),
            "criteria": requirement["criteria"],
        },
    }


def check_evidence(evidence: list) -> None:
    seen = set()
    for item in evidence:
        evidence_id = item["evidence_id"]
        if evidence_id in seen:
            raise ValueError(f"Repeated evidence id {evidence_id}")
        seen.add(evidence_id)
        quote = item["quote"]
        start = item["source"]["start"]
        end = item["source"]["end"]
        if not isinstance(quote, str) or not quote.strip():
            raise ValueError(f"{evidence_id} has an empty quote")
        if type(start) is not int or type(end) is not int or start < 0 or end - start != len(quote):
            raise ValueError(f"{evidence_id} offsets do not match the quote")


def applicability_of(criterion: dict, overrides: dict) -> bool | None:
    criterion_id = criterion["criterion_id"]
    if criterion_id in overrides:
        return overrides[criterion_id]
    if criterion.get("applicable_when", "always") == "always":
        return True
    return None


def assess(facts_doc: dict, rubric_doc: dict) -> dict:
    requirement_id = facts_doc["requirement_id"]
    rubric = rubric_for(rubric_doc, requirement_id)
    requirement = rubric["requirement"]
    criteria = requirement["criteria"]
    known_ids = {item["criterion_id"] for item in criteria}
    evidence = facts_doc["evidence"]
    check_evidence(evidence)
    evidence_ids = {item["evidence_id"] for item in evidence}

    groups: dict[str, list] = defaultdict(list)
    conflicts = []
    for fact in facts_doc["extracted_facts"]:
        if not fact["evidence_ids"] or any(item not in evidence_ids for item in fact["evidence_ids"]):
            raise ValueError(f"{fact['fact_id']} cites missing evidence")
        unknown = [item for item in fact.get("supported_criteria", []) if item not in known_ids]
        if unknown:
            raise ValueError(f"{fact['fact_id']} cites unknown criteria {unknown}")
        groups[fact.get("project_id") or fact["fact_id"]].append(fact)
        if fact.get("conflict"):
            conflicts.append(fact["fact_id"])

    overrides = facts_doc.get("applicability", {})
    applicable = {item["criterion_id"]: applicability_of(item, overrides) for item in criteria}

    def supported_by(group: list) -> set[str]:
        found = set()
        for fact in group:
            if fact.get("conflict") and fact.get("conflict_affects_requirement", True):
                continue
            found.update(fact.get("supported_criteria", []))
        return {item for item in found if applicable[item] is True}

    ranked = [(supported_by(group), key) for key, group in groups.items()]
    def blocked(key):
        return any(f.get("conflict") and f.get("conflict_affects_requirement", True)
                   for f in groups[key])

    ranked.sort(key=lambda item: (-len(item[0]), blocked(item[1]), item[1]))
    best_support, best_key = ranked[0] if ranked else (set(), None)
    tied = [key for support, key in ranked if support == best_support]
    required_applicable = [item["criterion_id"] for item in criteria if item.get("required", True) and applicable[item["criterion_id"]] is True]
    unknown_required = [item["criterion_id"] for item in criteria if item.get("required", True) and applicable[item["criterion_id"]] is None]
    complete = set(required_applicable) <= best_support and not unknown_required
    anywhere = set()
    for support, _key in ranked:
        anywhere |= support

    blocks_full = any(
        fact.get("conflict") and fact.get("conflict_affects_requirement", True)
        for fact in facts_doc["extracted_facts"]
    )
    if complete and best_key is not None and not blocked(best_key):
        blocks_full = False
    split = len(tied) > 1 and not complete
    if complete and not blocks_full and not split:
        state = "SUPPORTED"
        chosen = best_support
    elif anywhere:
        state = "PARTIAL"
        chosen = set() if split else best_support
    else:
        state = "INSUFFICIENT"
        chosen = set()

    defer = blocks_full
    rows = []
    for item in criteria:
        criterion_id = item["criterion_id"]
        is_applicable = applicable[criterion_id]
        if is_applicable is False:
            status = "NOT_APPLICABLE"
            reason = "Условие к этой задаче не применяется."
        elif is_applicable is None:
            status = "NOT_SUPPORTED"
            reason = "Неизвестно, применяется ли условие. Полное подтверждение заблокировано."
        elif criterion_id in chosen:
            status = "SUPPORTED"
            reason = f"Условие закрыто фактами одного проекта ({best_key})."
        elif criterion_id in anywhere and split:
            status = "NOT_SUPPORTED"
            reason = "Условие есть в документах, но не вместе с остальными в одном проекте."
        else:
            status = "NOT_SUPPORTED"
            reason = "В фактах одного проекта нет отметки, что условие выполнено."
        used = [
            fact for fact in groups[best_key]
            if criterion_id in fact.get("supported_criteria", [])
            and not (fact.get("conflict") and fact.get("conflict_affects_requirement", True))
        ] if status == "SUPPORTED" else []
        rows.append({
            "criterion_id": criterion_id,
            "description": item["description"],
            "required": item.get("required", True),
            "applicable": is_applicable is True,
            "status": status,
            "fact_ids": [fact["fact_id"] for fact in used],
            "evidence_ids": sorted({evidence_id for fact in used for evidence_id in fact["evidence_ids"]}),
            "reason": reason,
        })

    covered = [row["criterion_id"] for row in rows if row["status"] == "SUPPORTED"]
    missing = [row["criterion_id"] for row in rows if row["required"] and row["status"] == "NOT_SUPPORTED"]
    reason_codes = []
    if missing:
        reason_codes.append("INCOMPLETE_CRITERIA")
    if unknown_required:
        reason_codes.append("UNKNOWN_APPLICABILITY")
    if split:
        reason_codes.append("SPLIT_ACROSS_PROJECTS")
    if conflicts:
        reason_codes.append("CONFLICT")
    if "C3" in missing and requirement_id == "ML-2.1":
        reason_codes.append("MISSING_INDIVIDUAL_ATTRIBUTION")

    return {
        "candidate_id": facts_doc["candidate_id"],
        "role": rubric["role"],
        "krm_version": rubric["krm_version"],
        "competency_id": requirement["competency_id"],
        "requirement_id": requirement_id,
        "target_level": requirement.get("target_level"),
        "evidence": evidence,
        "extracted_facts": facts_doc["extracted_facts"],
        "criteria": rows,
        "assessment": {
            "state": state,
            "covered_criteria": covered,
            "missing_criteria": missing,
            "evidence_ids": sorted({evidence_id for row in rows for evidence_id in row["evidence_ids"]}),
            "conflict_status": "unresolved" if conflicts else "none_detected",
            "conflicts": conflicts,
            "counterevidence": [],
            "defer_to_human": defer,
            "defer_reason": "Источники расходятся так, что это меняет итог." if defer else None,
            "reason_codes": reason_codes,
            "reason": {
                "SUPPORTED": "Все применимые условия закрыты фактами одного проекта.",
                "PARTIAL": "Часть условий подтверждена. Полного согласованного набора нет.",
                "INSUFFICIENT": "Ни одно условие по документам не подтверждено.",
            }[state],
        },
        "metadata": {
            "pipeline": "B4",
            "rules_version": RULES_VERSION,
            "rubric_version": rubric["rubric_version"],
            "run_status": "success",
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Decide one requirement from a saved facts file.")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--rubric", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    raw = args.input.read_bytes()
    facts = json.loads(raw.decode("utf-8-sig"))
    result = assess(facts, load_json(args.rubric))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "assessment.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    run = {
        "pipeline": "B4",
        "rules_version": RULES_VERSION,
        "facts_sha256": hashlib.sha256(raw).hexdigest(),
        "rubric_sha256": hashlib.sha256(args.rubric.read_bytes()).hexdigest(),
        "run_status": "success",
        "state": result["assessment"]["state"],
    }
    (args.output_dir / "run.json").write_text(
        json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"B4 выполнен. Оценка правил: {result['assessment']['state']}")
    print(f"SHA-256 фактов: {run['facts_sha256']}")


if __name__ == "__main__":
    main()
