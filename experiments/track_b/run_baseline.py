import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROMPTS_DIR = Path(__file__).with_name("prompts")
ENV_PATH = PROJECT_ROOT / ".env"
RESULTS_PATH = PROJECT_ROOT / "results" / "track_b"
ENV_KEYS = {"MODEL", "BASE_URL", "API_KEY", "OPENAI_API_KEY", "LLM_MAX_TOKENS"}


def read_project_env(path):
    try:
        contents = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    values = {}
    for line in contents.splitlines():
        key, separator, value = line.strip().removeprefix("export ").partition("=")
        key = key.strip()
        if not separator or key not in ENV_KEYS:
            continue
        match = re.fullmatch(r'''(?:"([^"]*)"|'([^']*)'|([^\s#]+))\s*(?:#.*)?''', value.strip())
        if match:
            values[key] = next(group for group in match.groups() if group is not None)
    return values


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


def check_references(ids, index, label):
    if not isinstance(ids, list) or any(not isinstance(item, str) or item not in index for item in ids):
        raise ValueError(f"Unknown or invalid {label}")
    if len(ids) != len(set(ids)):
        raise ValueError(f"Repeated {label}")


def resolve_document_evidence(profile, citations):
    documents = {
        (doc["document_id"], doc["page"], doc["field"]): doc for doc in profile["documents"]
    }
    evidence = []
    for citation in index_by(citations, "evidence_id").values():
        source = documents[(citation["document_id"], citation["page"], citation["field"])]
        quote = citation["quote"]
        if not isinstance(quote, str) or not quote.strip():
            raise ValueError("Empty or invalid quote")
        start = source["text"].find(quote)
        if start < 0 or source["text"].find(quote, start + 1) >= 0:
            raise ValueError("Quote must occur exactly once in its source")
        location = {key: value for key, value in source.items() if key != "text"}
        location.update(start=start, end=start + len(quote))
        evidence.append({"evidence_id": citation["evidence_id"], "source": location, "quote": quote})
    return evidence


def index_facts(evidence, facts, rubric):
    evidence_index = index_by(evidence, "evidence_id")
    fact_index = index_by(facts, "fact_id")
    for fact in fact_index.values():
        check_references(fact["evidence_ids"], evidence_index, "fact evidence_ids")
        check_references(fact["supported_criteria"], rubric, "fact supported_criteria")
        if not fact["evidence_ids"]:
            raise ValueError("Every fact must have evidence")
    return evidence_index, fact_index


def adapt_e04_documents(package):
    requirement = package["requirement"]
    documents = []
    for document in package["documents"]:
        metadata = {key: document[key] for key in ("document_id", "filename", "document_type", "text_version")}
        for segment in document["segments"]:
            documents.append({**metadata, **{key: segment[key] for key in ("page", "field", "text")}})
    return {
        **{key: requirement[key] for key in ("role", "krm_version", "rubric_version")},
        "candidate_id": package["profile"]["candidate_id"],
        "projects": package["profile"]["projects"],
        "requirement": requirement,
        "documents": documents,
    }


def prepare_profile(source, rubric_source=None, *, method="b1"):
    if method == "b1" and is_e04_package(source):
        source = adapt_e04_documents(source)
    shared_fields = ("role", "krm_version", "rubric_version")
    rubric_data = source if rubric_source is None else rubric_source
    requirement = rubric_data["requirement"]
    profile = {key: rubric_data[key] for key in shared_fields}
    profile["candidate_id"] = source["candidate_id"]
    if method == "b1":
        source_requirement_id = source.get("requirement_id") or source.get("requirement", {}).get("requirement_id")
        if source_requirement_id and source_requirement_id != requirement["requirement_id"]:
            raise ValueError("The documents and rubric must refer to the same requirement")
        profile["documents"] = source["documents"]
        if "projects" in source:
            profile["projects"] = source["projects"]
    else:
        if "assessment" in source or "decision" in source:
            raise ValueError(f"{method.upper()} takes evidence before the final assessment")
        if source["requirement_id"] != requirement["requirement_id"]:
            raise ValueError("The saved evidence and rubric must refer to the same requirement")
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
        if method == "b3":
            facts = source["extracted_facts"]
            index_facts(evidence, facts, index_by(requirement["criteria"], "criterion_id"))
            profile["extracted_facts"] = facts
    profile["requirement"] = {
        key: requirement[key] for key in ("requirement_id", "competency_id", "target_level", "criteria")
    }
    return profile


def is_e04_package(source):
    return "profile" in source and "candidate_id" not in source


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


def build_output(profile, answer):
    requirement = profile["requirement"]
    rubric = index_by(requirement["criteria"], "criterion_id")
    uses_saved_facts = "extracted_facts" in profile
    if "documents" in profile:
        evidence = resolve_document_evidence(profile, answer["evidence"])
        facts = answer["extracted_facts"]
    else:
        if "evidence" in answer or "extracted_facts" in answer:
            raise ValueError("The answer must reference saved sources without replacing them")
        evidence = profile["evidence"]
        facts = profile.get("extracted_facts", [])
    evidence_index, facts = index_facts(evidence, facts, rubric)

    criteria = index_by(answer["criteria"], "criterion_id")
    if criteria.keys() != rubric.keys():
        raise ValueError("The answer must assess exactly the criteria in the rubric")
    for criterion_id, criterion in criteria.items():
        check_references(criterion["evidence_ids"], evidence_index, "criterion evidence_ids")
        check_references(criterion["fact_ids"], facts, "criterion fact_ids")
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
        if status == "SUPPORTED" and not criterion["evidence_ids"]:
            raise ValueError("A supported criterion must cite evidence")
        if uses_saved_facts and status == "SUPPORTED" and not criterion["fact_ids"]:
            raise ValueError("A supported B3 criterion must cite saved facts")
        if not isinstance(criterion["reason"], str) or not criterion["reason"].strip():
            raise ValueError("Every criterion must have a reason")
        criterion.update(description=rubric[criterion_id]["description"], required=rubric[criterion_id]["required"])

    assessment = answer["assessment"]
    check_references(assessment["evidence_ids"], evidence_index, "assessment evidence_ids")
    if assessment["state"] not in ("SUPPORTED", "PARTIAL", "INSUFFICIENT"):
        raise ValueError("Invalid assessment state")
    if not isinstance(assessment["defer_to_human"], bool):
        raise ValueError("defer_to_human must be a boolean")
    defer_reason = assessment["defer_reason"]
    if assessment["defer_to_human"]:
        if not isinstance(defer_reason, str) or not defer_reason.strip():
            raise ValueError("Manual review requires a reason")
    elif defer_reason is not None:
        raise ValueError("defer_reason must be null if no review is required")
    if assessment["conflict_status"] not in ("none_detected", "resolved", "unresolved"):
        raise ValueError("Invalid conflict status")
    check_objections(assessment, evidence_index)
    codes = assessment["reason_codes"]
    if (not isinstance(codes, list) or any(not isinstance(code, str) or not code.strip() for code in codes)
            or len(set(codes)) != len(codes)):
        raise ValueError("reason_codes must be an array of unique nonblank strings")
    if not isinstance(assessment["reason"], str) or not assessment["reason"].strip():
        raise ValueError("Assessment must have a reason")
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


def assessment_metadata(log):
    return {
        "run_id": log["run_id"], "pipeline": log["pipeline"], "rubric_version": log["rubric_version"],
        "rules_version": "not_applicable", "run_status": "success",
    }


def build_e04_package(source, profile, output):
    requirement = {**source["requirement"], **profile["requirement"]}
    requirement.update(role=profile["role"], krm_version=profile["krm_version"], rubric_version=profile["rubric_version"])
    requirement["criteria"] = [
        {key: row[key] for key in ("criterion_id", "description", "required")} for row in requirement["criteria"]
    ]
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
            # E04 requires a boolean. UNKNOWN keeps uncertainty distinct from NOT_APPLICABLE.
            criterion.update(applicable=True, status="UNKNOWN")
        criteria.append(criterion)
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
        if fact["project_id"] is not None:
            project = projects.get(fact["project_id"])
            if project is None or project["project"] != fact["project"]:
                raise ValueError("Unknown or inconsistent E04 fact project")
        for criterion_id in fact["supported_criteria"]:
            if fact_id not in criteria_by_id[criterion_id]["fact_ids"]:
                raise ValueError("E04 supporting fact is missing from its criterion")
    for criterion in criteria:
        for fact_id in criterion["fact_ids"]:
            if not set(facts[fact_id]["evidence_ids"]).issubset(criterion["evidence_ids"]):
                raise ValueError("E04 criterion is missing its fact's evidence")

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


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def add_model_arguments(parser):
    parser.add_argument("--model")
    parser.add_argument("--base-url")
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--timeout", type=float, default=60)


def configure_model(parser, args):
    try:
        project_env = read_project_env(ENV_PATH)
    except (OSError, UnicodeError):
        parser.error("Cannot read the project .env file.")
    args.model = args.model or os.environ.get("MODEL") or project_env.get("MODEL")
    args.base_url = args.base_url or os.environ.get("BASE_URL") or project_env.get("BASE_URL")
    if args.max_tokens is None:
        try:
            args.max_tokens = int(os.environ.get("LLM_MAX_TOKENS") or project_env.get("LLM_MAX_TOKENS") or "2048")
        except ValueError:
            parser.error("LLM_MAX_TOKENS must be an integer.")
    if not args.model or not args.base_url:
        parser.error("Set MODEL and BASE_URL in the project .env or environment, or pass --model and --base-url.")
    if args.max_tokens < 1 or args.timeout <= 0:
        parser.error("The token limit and timeout must be positive.")
    api_key = os.environ.get("API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not api_key and args.base_url.rstrip("/") == project_env.get("BASE_URL", "").rstrip("/"):
        api_key = project_env.get("API_KEY") or project_env.get("OPENAI_API_KEY")
    return api_key


def call_model(args, api_key, prompt, model_input, log):
    payload = {
        "model": args.model,
        "temperature": 0,
        "max_tokens": args.max_tokens,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(model_input, ensure_ascii=False)},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    log["run_status"] = "request_error"
    request = Request(f"{args.base_url.rstrip('/')}/chat/completions", json.dumps(payload).encode(), headers)
    log["calls"] = 1
    with urlopen(request, timeout=args.timeout) as response:
        log["run_status"] = "invalid_response"
        completion = json.load(response)
    log["model_reported"] = completion.get("model")
    log["tokens"] = completion.get("usage")
    choice = completion["choices"][0]
    log["finish_reason"] = choice.get("finish_reason")
    message = choice["message"]
    if message.get("refusal") or log["finish_reason"] == "content_filter":
        log["run_status"] = "refusal"
        raise ValueError("The model refused the assessment")
    content = message["content"]
    if not isinstance(content, str):
        raise ValueError("The model did not return text")
    return json.loads(content)


def record_failure(log, error):
    if isinstance(error, HTTPError):
        log.update(error_type="http_error", http_status=error.code)
    elif isinstance(error, (TimeoutError, URLError)):
        cause = getattr(error, "reason", error)
        log["error_type"] = "timeout" if isinstance(cause, TimeoutError) else "connection_error"
    else:
        log["error_type"] = type(error).__name__
        if log["run_status"] in ("input_error", "invalid_response") and type(error) is ValueError:
            log["error_detail"] = str(error)


def main():
    parser = argparse.ArgumentParser(description="Run a Track B method on one candidate and requirement.")
    parser.add_argument("--method", choices=("b1", "b2", "b3"), required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--rubric", type=Path, help="Shared rubric JSON. Required for B2 and B3, optional for B1.")
    parser.add_argument("--output-dir", type=Path, help="Defaults to results/track_b/<method>/<timestamp>.")
    add_model_arguments(parser)
    args = parser.parse_args()
    if args.method in ("b2", "b3") and args.rubric is None:
        parser.error(f"Pass --rubric with {args.method.upper()}.")
    api_key = configure_model(parser, args)
    if args.output_dir is None:
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        args.output_dir = RESULTS_PATH / args.method / run_id
    args.output_dir = args.output_dir.resolve()
    try:
        args.output_dir.mkdir(parents=True)
    except OSError as error:
        parser.exit(1, f"Cannot create run directory: {error}\n")

    started = perf_counter()
    prompt_path = PROMPTS_DIR / f"{args.method}_v1.txt"
    assessment_path = args.output_dir / "assessment.json"
    log_path = args.output_dir / "run.json"
    log = {
        "run_id": args.output_dir.name,
        "pipeline": args.method.upper(),
        "model_requested": args.model,
        "prompt_version": prompt_path.stem,
        "parameters": {"temperature": 0, "max_tokens": args.max_tokens, "timeout_seconds": args.timeout},
        "tokens": None,
        "calls": 0,
        "run_status": "input_error",
    }
    try:
        input_bytes = args.input.read_bytes()
        source = json.loads(input_bytes.decode("utf-8-sig"))
        rubric_source = None
        if args.method == "b3":
            log["facts_sha256"] = hashlib.sha256(input_bytes).hexdigest()
        if args.rubric is not None:
            rubric_bytes = args.rubric.read_bytes()
            log["rubric_sha256"] = hashlib.sha256(rubric_bytes).hexdigest()
            rubric_source = json.loads(rubric_bytes.decode("utf-8-sig"))
        profile = prepare_profile(source, rubric_source, method=args.method)
        prompt = prompt_path.read_text(encoding="utf-8")
        log.update(candidate_id=profile["candidate_id"], requirement_id=profile["requirement"]["requirement_id"],
                   rubric_version=profile["rubric_version"], prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())
        output = build_output(profile, call_model(args, api_key, prompt, profile, log))
        output["metadata"] = assessment_metadata(log)
        package = build_e04_package(source, profile, output) if args.method == "b1" and is_e04_package(source) else None
        if package is not None:
            output = package["answer"]
        log["run_status"] = "write_error"
        write_json(assessment_path, output)
        if package is not None:
            write_json(args.output_dir / "e04.json", package)
        log["run_status"] = "success"
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        record_failure(log, error)
    log["elapsed_seconds"] = round(perf_counter() - started, 3)
    write_json(log_path, log)
    if log["run_status"] != "success":
        parser.exit(1, f"{log['pipeline']} failed ({log['run_status']}). Log: {log_path}\n")
    print(f"{log['pipeline']} выполнен. Оценка модели: {output['assessment']['state']}")
    print(f"Подробный ответ: {assessment_path}")
    print(f"Журнал запуска: {log_path}")


if __name__ == "__main__":
    main()
