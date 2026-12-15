import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

import run_baseline as baseline


REVIEW_STATES = ("JUSTIFIED", "UNJUSTIFIED", "UNCERTAIN")
ASSESSMENT_STATES = ("SUPPORTED", "PARTIAL", "INSUFFICIENT")


def prepare_documents(source, rubric):
    profile = baseline.prepare_profile(source, rubric)
    document_fields = ("document_id", "filename", "document_type", "text_version", "page", "field", "text")
    criterion_fields = ("criterion_id", "description", "required", "applicable_when", "actor", "all_of", "any_of")
    profile["documents"] = [{k: v for k, v in doc.items() if k in document_fields} for doc in profile["documents"]]
    profile["requirement"]["criteria"] = [
        {k: v for k, v in criterion.items() if k in criterion_fields} for criterion in profile["requirement"]["criteria"]
    ]
    return profile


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


def compare_b1(judge_log, b1_log):
    if b1_log is None:
        return {"status": "not_compared"}
    model_field = "model_reported" if all(log.get("model_reported") for log in (judge_log, b1_log)) else "model_requested"
    match = {}
    for label, key in (("same_model", model_field), ("same_prompt", "prompt_sha256")):
        left, right = judge_log.get(key), b1_log.get(key)
        match[label] = left == right if left and right else None
    if False in match.values():
        status = "different_configuration"
    elif None in match.values():
        status = "insufficient_metadata"
    else:
        status = "repeat_of_b1"
    return {"status": status, "b1_run_id": b1_log.get("run_id"), **match}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main():
    parser = argparse.ArgumentParser(description="Run an independent assessment or verify a saved Track B answer.")
    parser.add_argument("--mode", choices=("independent", "verify"), required=True)
    parser.add_argument("--input", type=Path, required=True, help="Candidate documents and requirement as in B1.")
    parser.add_argument("--rubric", type=Path, help="Optional shared rubric. Otherwise use the rubric in --input.")
    parser.add_argument("--answer", type=Path, help="Saved assessment.json to verify.")
    parser.add_argument("--baseline-run", type=Path, help="B1 run.json for comparing model and prompt metadata.")
    parser.add_argument("--output-dir", type=Path, help="Defaults to results/track_b/judge/<mode>/<timestamp>.")
    baseline.add_model_arguments(parser)
    args = parser.parse_args()
    if (args.mode == "verify") != (args.answer is not None):
        parser.error("Pass --answer in verify mode only.")
    if args.mode == "verify" and args.baseline_run is not None:
        parser.error("Pass --baseline-run in independent mode only.")
    api_key = baseline.configure_model(parser, args)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output_dir = (args.output_dir or baseline.RESULTS_PATH / "judge" / args.mode / run_id).resolve()
    try:
        output_dir.mkdir(parents=True)
    except OSError as error:
        parser.exit(1, f"Cannot create run directory: {error}\n")

    started = perf_counter()
    prompt_path = baseline.PROMPTS_DIR / f"judge_{args.mode}_v1.txt"
    result_path = output_dir / ("assessment.json" if args.mode == "independent" else "verification.json")
    log_path = output_dir / "run.json"
    log = {
        "run_id": output_dir.name, "pipeline": "A03", "mode": args.mode, "model_requested": args.model,
        "prompt_version": prompt_path.stem, "run_status": "input_error", "calls": 0, "tokens": None,
        "parameters": {"temperature": 0, "max_tokens": args.max_tokens, "timeout_seconds": args.timeout},
    }
    try:
        rubric = None
        if args.rubric is not None:
            rubric_bytes = args.rubric.read_bytes()
            log["rubric_sha256"] = sha256(rubric_bytes).hexdigest()
            rubric = json.loads(rubric_bytes.decode("utf-8-sig"))
        profile = prepare_documents(read_json(args.input), rubric)
        candidate_id, requirement_id = profile["candidate_id"], profile["requirement"]["requirement_id"]
        prompt = prompt_path.read_text(encoding="utf-8")
        log.update(candidate_id=candidate_id, requirement_id=requirement_id, rubric_version=profile["rubric_version"],
                   prompt_sha256=sha256(prompt.encode()).hexdigest())
        if args.mode == "independent":
            b1_log = read_json(args.baseline_run) if args.baseline_run is not None else None
            if b1_log is not None and (
                b1_log["pipeline"], b1_log["candidate_id"], b1_log["requirement_id"]
            ) != ("B1", candidate_id, requirement_id):
                raise ValueError("Compare with a B1 run for the same candidate and requirement")
            result = baseline.build_output(profile, baseline.call_model(args, api_key, prompt, profile, log))
            log["b1_comparison"] = compare_b1(log, b1_log)
        else:
            answer_bytes = args.answer.read_bytes()
            log["reviewed_answer_sha256"] = sha256(answer_bytes).hexdigest()
            answer = json.loads(answer_bytes.decode("utf-8-sig"))
            model_input = prepare_review(profile, answer)
            log["quote_checks"] = model_input["quote_checks"]
            verdict = baseline.call_model(args, api_key, prompt, model_input, log)
            validate_verification(model_input, verdict)
            result = {"candidate_id": candidate_id, "requirement_id": requirement_id, **model_input,
                      **{key: verdict[key] for key in ("fact_checks", "criterion_checks", "conclusion")}}
        log["run_status"] = "write_error"
        result["metadata"] = {**log, "run_status": "success"}
        baseline.write_json(result_path, result)
        log["run_status"] = "success"
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        baseline.record_failure(log, error)
    log["elapsed_seconds"] = round(perf_counter() - started, 3)
    baseline.write_json(log_path, log)
    if log["run_status"] != "success":
        parser.exit(1, f"A03 {args.mode} failed ({log['run_status']}). Log: {log_path}\n")
    state = result["assessment"]["state"] if args.mode == "independent" else result["conclusion"]["status"]
    print(f"A03 {args.mode}: {state}")
    print(f"Подробный ответ: {result_path}")
    print(f"Журнал запуска: {log_path}")


if __name__ == "__main__":
    main()
