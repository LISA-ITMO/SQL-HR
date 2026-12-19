import argparse
from collections import Counter
import math
from pathlib import Path

from run_baseline import adapt_e04_documents, is_e04_package, write_json
from run_judge import ASSESSMENT_STATES, check_quote, read_json


OUTCOMES = (*ASSESSMENT_STATES, "DEFER", "REFUSAL", "INVALID_FORMAT", "RUN_ERROR", "MISSING")
SPAN_FIELDS = ("document_id", "text_version", "page", "field", "start", "end")
TELEMETRY = ("elapsed_seconds", "calls", "prompt_tokens", "completion_tokens", "total_tokens", "cost_usd")


def pair_id(row):
    pair = (row["candidate_id"], row["requirement_id"])
    if any(not isinstance(item, str) or not item.strip() for item in pair):
        raise ValueError("Pair IDs must be nonblank strings")
    return pair


def index_pairs(rows):
    result = {}
    for row in rows:
        key = pair_id(row)
        if key in result:
            raise ValueError(f"Duplicate pair: {key}")
        result[key] = row
    return result


def span_key(span):
    key = tuple(span[field] for field in SPAN_FIELDS)
    doc, version, page, field, start, end = key
    if (not isinstance(doc, str) or not doc.strip() or not isinstance(version, str) or not version.strip()
            or not ((type(page) is int and page >= 1 and field is None)
                    or (page is None and isinstance(field, str) and field.strip()))
            or type(start) is not int or type(end) is not int or not 0 <= start < end):
        raise ValueError("Invalid citation coordinates")
    return key


def read_object(path):
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError(f"Expected an object in {path}")
    return value


def extract_telemetry(log):
    tokens = log.get("tokens")
    tokens = tokens if isinstance(tokens, dict) else {}
    values = {}
    for key in TELEMETRY:
        value = tokens.get(key) if key.endswith("_tokens") else log.get(key)
        if type(value) in (int, float) and math.isfinite(value) and value >= 0:
            values[key] = value
    return values


def read_prediction(row, root):
    artifacts = {}
    for field in ("answer", "log"):
        if field not in row:
            continue
        value = row[field]
        if isinstance(value, dict):
            artifacts[field] = value
            continue
        try:
            artifacts[field] = read_object(root / value)
        except FileNotFoundError:
            artifacts[field] = None
        except (UnicodeError, ValueError):
            artifacts[field] = {}
    log = artifacts.get("log") or {}
    result = {
        "outcome": "MISSING", "quotes": Counter(), "telemetry": extract_telemetry(log),
        "ranking": [span_key(span) for span in row["ranked_citations"]] if "ranked_citations" in row else None,
    }
    for artifact in (log, artifacts.get("answer") or {}):
        answer = artifact.get("answer", artifact)
        if (isinstance(answer, dict) and all(key in answer for key in ("candidate_id", "requirement_id"))
                and pair_id(answer) != pair_id(row)):
            raise ValueError(f"Artifact pair does not match manifest: {pair_id(row)}")

    status = log.get("run_status")
    if status in ("refusal", "refused") or log.get("finish_reason") == "content_filter":
        result["outcome"] = "REFUSAL"
        return result
    if status == "invalid_response" or artifacts.get("log") == {}:
        result["outcome"] = "INVALID_FORMAT"
        return result
    if status and status != "success":
        result["outcome"] = "RUN_ERROR"
        return result

    artifact = artifacts.get("answer")
    if artifact is None:
        return result
    try:
        answer = artifact.get("answer", artifact)
        assessment = answer["assessment"]
        state, defer = assessment["state"], assessment["defer_to_human"]
        evidence = answer["evidence"]
        if (pair_id(answer) != pair_id(row) or state not in ASSESSMENT_STATES
                or type(defer) is not bool or not isinstance(evidence, list)):
            raise ValueError("Invalid assessment")
        for citation in evidence:
            if not isinstance(citation["quote"], str) or not citation["quote"].strip():
                raise ValueError("Invalid citation text")
            # A bad offset still counts as a citation error when the source is checked.
            if not all(field in citation["source"] for field in SPAN_FIELDS):
                raise ValueError("Incomplete citation source")
    except (KeyError, TypeError, ValueError):
        result["outcome"] = "INVALID_FORMAT"
        return result

    result["outcome"] = "DEFER" if defer else state
    if "source" not in row:
        result["quotes"]["UNVERIFIED"] = len(evidence)
        return result
    source = read_object(root / row["source"])
    if is_e04_package(source):
        source = adapt_e04_documents(source)
        source["requirement_id"] = source["requirement"]["requirement_id"]
    requirement_id = source.get("requirement_id", source.get("requirement", {}).get("requirement_id"))
    if (source["candidate_id"], requirement_id) != pair_id(row):
        raise ValueError(f"Citation source does not match manifest: {pair_id(row)}")
    documents = {(doc["document_id"], doc["page"], doc["field"]): doc for doc in source["documents"]}
    for citation in evidence:
        try:
            result["quotes"][check_quote(documents, citation)] += 1
        except TypeError:
            result["quotes"]["INVALID_SPAN"] += 1
    return result


def ratio(numerator, denominator):
    return {
        "numerator": numerator, "denominator": denominator,
        "value": numerator / denominator if denominator else None,
    }


def score_source(annotations, predictions, k):
    matrix = {label: dict.fromkeys(OUTCOMES, 0) for label in ASSESSMENT_STATES}
    quotes = Counter()
    measurements = {key: [] for key in TELEMETRY}
    excluded = gold_pairs = ranked_pairs = hits = gold_spans = 0
    rows = []
    for key, annotation in annotations.items():
        applicable = annotation.get("applicable", True)
        if type(applicable) is not bool:
            raise ValueError(f"applicable must be boolean: {key}")
        if not applicable:
            excluded += 1
            continue
        gold = annotation["state"]
        if gold not in ASSESSMENT_STATES:
            raise ValueError(f"Invalid reference state for {key}: {gold}")
        prediction = predictions.get(key)
        outcome = "MISSING" if prediction is None else prediction["outcome"]
        matrix[gold][outcome] += 1
        rows.append(dict(candidate_id=key[0], requirement_id=key[1], reference=gold, outcome=outcome))
        if prediction is not None:
            quotes.update(prediction["quotes"])
            for name, value in prediction["telemetry"].items():
                measurements[name].append(value)
        gold_citations = {span_key(span) for span in annotation.get("gold_citations", [])}
        if gold_citations:
            gold_pairs += 1
            ranking = None if prediction is None else prediction["ranking"]
            if ranking is not None:
                ranked_pairs += 1
                gold_spans += len(gold_citations)
                hits += len(set(ranking[:k]) & gold_citations)

    totals = {outcome: sum(row[outcome] for row in matrix.values()) for outcome in OUTCOMES}
    reference_totals = {label: sum(row.values()) for label, row in matrix.items()}
    total = sum(reference_totals.values())
    decided = sum(totals[label] for label in ASSESSMENT_STATES)
    correct = sum(matrix[label][label] for label in ASSESSMENT_STATES)
    supported = "SUPPORTED"
    false_support = totals[supported] - matrix[supported][supported]
    per_class = {}
    for label in ASSESSMENT_STATES:
        tp = matrix[label][label]
        per_class[label] = {
            "precision": ratio(tp, totals[label]),
            "recall": ratio(tp, reference_totals[label]),
            "f1": ratio(2 * tp, totals[label] + reference_totals[label]),
        }
    f1 = [row["f1"]["value"] for row in per_class.values() if row["f1"]["value"] is not None]
    checked_quotes = sum(quotes.values()) - quotes["UNVERIFIED"]
    return {
        "pairs": total, "excluded_not_applicable": excluded, "outcomes": totals,
        "metrics": {
            "ucr": ratio(false_support, totals[supported]),
            "fsr": ratio(false_support, total - reference_totals[supported]),
            "ucr_all": ratio(false_support, total),
            "positive_coverage": ratio(totals[supported], total),
            "supported_precision": per_class[supported]["precision"],
            "supported_recall": per_class[supported]["recall"],
            "decision_coverage": ratio(decided, total),
            "selective_risk": ratio(decided - correct, decided),
            "macro_f1": ratio(sum(f1), len(f1)),
        },
        "per_class": per_class, "confusion_matrix": matrix,
        "citations": {
            "accuracy": ratio(quotes["MATCH"], checked_quotes), "statuses": dict(quotes),
            "recall_at_k": {**ratio(hits, gold_spans), "k": k, "pairs_with_gold": gold_pairs,
                            "pairs_with_gold_and_ranking": ranked_pairs},
        },
        "efficiency": {
            key: {"observations": len(values), "total": sum(values) if values else None,
                  "mean": ratio(sum(values), len(values))["value"]}
            for key, values in measurements.items()
        },
        "pair_outcomes": rows,
    }


def score_manifest(path, k):
    manifest = read_object(path)
    grouped = {source: index_pairs(rows) for source, rows in manifest["annotations"].items()}
    if not grouped:
        raise ValueError("At least one annotation source is required")
    declared = index_pairs(manifest["predictions"])
    if declared.keys() - {key for rows in grouped.values() for key in rows}:
        raise ValueError("A prediction pair is absent from all annotation sources")
    predictions = {key: read_prediction(row, path.parent) for key, row in declared.items()}
    return {
        "method": manifest["method"], "undefined": "null means NA",
        "sources": {name: score_source(rows, predictions, k) for name, rows in grouped.items()},
    }


def main():
    parser = argparse.ArgumentParser(description="Score one Track B method against each reference source.")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    if args.k < 1:
        parser.error("--k must be positive")
    try:
        result = score_manifest(args.manifest, args.k)
        write_json(args.output, result)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"Cannot score metrics: {error}\n")


if __name__ == "__main__":
    main()
