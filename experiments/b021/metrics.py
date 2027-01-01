"""Метрики SQL-HR #74 по каждому источнику разметки, методу, модели и повтору."""
from collections import Counter
import json
import math
from pathlib import Path

import pandas as pd

from assessment_data import flatten_documents
from verification import ASSESSMENT_STATES, check_quote
from batch import read, pairs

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
    value = read(path)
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
    if source["profile"]["candidate_id"] != row["candidate_id"]:
        raise ValueError("Wrong candidate in source")
    documents = {(doc["document_id"], doc["page"], doc["field"]): doc
                 for doc in flatten_documents(source)}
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



def references(data, files):
    """Каждый файл — отдельный источник. Пустые строки не являются отрицательными ответами."""
    if data.name in ("synthetic", "validate"):
        return {"expected": index_pairs(read(data / "expected.json"))}
    manifest = read(data / "manifest.json")
    pilot = "pairs_68.json" in manifest["files"]
    sources = {}
    for file in files:
        file = Path(file)
        frame = pd.read_csv(file, sep=None, engine="python", encoding="utf-8-sig",
                            dtype=str, keep_default_na=False)
        if file.stem in sources:
            raise ValueError(f"Повтор имени источника {file.stem}")
        selected = frame[["candidate_id", "requirement_id", "state"]].copy()
        selected["state"] = selected.state.str.strip().str.upper()
        rows = selected[selected.state != ""].to_dict("records")
        if any(row["state"] not in ASSESSMENT_STATES for row in rows):
            raise ValueError(f"Неизвестный класс в {file.name}")
        indexed = index_pairs(rows)
        if pilot and file.stem == "consensus":
            if "edition_id" not in frame or not frame["edition_id"].eq(manifest["edition_id"]).all():
                raise ValueError("Выпуск consensus.csv не совпадает с манифестом пилота")
            expected = index_pairs(read(data / "pairs_68.json"))
            if len(frame) != 68 or len(indexed) != 68 or indexed.keys() != expected.keys():
                raise ValueError("В consensus.csv нужны все 68 пар с заполненными статусами")
        if indexed:
            sources[file.stem] = indexed
    return sources


def evaluate(csv_path, data, rubric, labels, output):
    """Разделяем источники и не засчитываем отказ или пропуск как INSUFFICIENT."""
    config = read(csv_path.parent / "settings.json")
    if config.get("edition_id") != read(data / "manifest.json")["edition_id"]:
        raise ValueError("Отчёт не соответствует версии данных. Проверьте DATASET и settings.json")
    valid = set(pairs(data, rubric))
    planned = {tuple(pair) for pair in config["tasks"]}
    if not planned or not planned <= valid:
        raise ValueError("Задания отчёта не совпадают с набором")
    for source, gold in labels.items():
        if not set(gold) <= valid:
            raise ValueError(f"Посторонние пары в разметке {source}")

    df = pd.read_csv(csv_path, encoding="utf-8-sig", keep_default_na=False)
    keys = ["model", "method", "repeat", "candidate", "requirement"]
    if df.duplicated(keys).any():
        raise ValueError("Повтор результата для одной пары, модели, метода и повтора")
    summaries, matrices, details = [], [], []
    methods = ["B1", "B4"] if config["judging"] else ["B1", "B2", "B3", "B4"]
    for model in config["models"]:
        for repeat in range(1, config["repeats"] + 1):
            for method in methods:
                part = df[(df.model == model) & (df.method == method) & (df.repeat == repeat)]
                predictions = {}
                for row in part.to_dict("records"):
                    cid, req = row["candidate"], row["requirement"]
                    if (cid, req) not in planned:
                        raise ValueError("Незапланированная пара в отчёте")
                    entry = dict(candidate_id=cid, requirement_id=req, source=f"{cid}.json")
                    if row.get("path"):
                        directory = Path(row["path"])
                        if not (directory / "run.json").is_file():
                            raise FileNotFoundError(f"Нет журнала в {directory}")
                        entry.update(log=directory / "run.json", answer=directory / "assessment.json")
                    elif row["status"] not in ("pending", "blocked"):
                        raise ValueError("Для завершённой попытки нужен путь к журналу")
                    predictions[cid, req] = read_prediction(entry, data)

                for source, gold in labels.items():
                    subset = {key: value for key, value in gold.items() if key in planned}
                    if not subset:
                        continue
                    result = score_source(subset, predictions, k=5)
                    tag = dict(source=source, model=model, method=method, repeat=repeat)
                    summaries.append(dict(**tag, pairs=result["pairs"], planned=len(planned),
                        **{k: v["value"] for k, v in result["metrics"].items()},
                        **{k: v for k, v in result["outcomes"].items()},
                        quote_match=result["citations"]["accuracy"]["value"],
                        **{k: v["total"] for k, v in result["efficiency"].items()}))
                    for state, counts in result["confusion_matrix"].items():
                        matrices.append(dict(**tag, expected=state, **counts))
                    details.append(dict(**tag, **result))
    if not summaries:
        raise ValueError("Нет общих пар между выбранной разметкой и отчётом")
    output.mkdir(parents=True, exist_ok=True)
    scores, matrix = pd.DataFrame(summaries), pd.DataFrame(matrices)
    scores.to_csv(output / "metrics.csv", index=False, encoding="utf-8-sig")
    matrix.to_csv(output / "confusion.csv", index=False, encoding="utf-8-sig")
    (output / "details.json").write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding="utf8")
    return scores, matrix


def compare_variants(table, expected):
    """Каждая правка сравнивается с исходником той же модели, метода и повтора."""
    labels = index_pairs(expected)
    variants = [v for v in expected if v["variant_id"]]
    rows = []
    for (model, method, repeat), group in table.groupby(["model", "method", "repeat"]):
        answers = group.set_index(["candidate", "requirement"]).to_dict("index")
        for variant in variants:
            req = variant["requirement_id"]
            base = (variant["baseline_id"], req)
            edited = (variant["candidate_id"], req)
            # Count every planned transition, even if either prediction is missing.
            original, changed = answers.get(base, {}), answers.get(edited, {})
            before, after = labels[base]["state"], variant["state"]
            # Передача человеку может быть верным ответом, но не автоматическим решением.
            pair = (original, changed)
            targets = (labels[base], variant)
            valid = all(a.get("status") == "success" and a.get("state") in ASSESSMENT_STATES
                        for a in pair)
            ready = valid and all(a.get("defer") is False for a in pair)
            actual = original.get("state"), changed.get("state")
            state_ok = valid and actual == (before, after)
            conflict_ok = valid and all(a.get("conflict_status") == t["conflict_status"]
                                        for a, t in zip(pair, targets))
            defer_ok = valid and all(a.get("defer") is t["defer_to_human"]
                                     for a, t in zip(pair, targets))
            rows.append(dict(model=model, method=method, repeat=repeat,
                             baseline=base[0], candidate=edited[0], variant=variant["variant_id"],
                             change="сохранить" if before == after else "изменить",
                             expected_before=before, expected_after=after,
                             actual_before=actual[0], actual_after=actual[1],
                             status_before=original.get("status", "missing"),
                             status_after=changed.get("status", "missing"), defer_before=original.get("defer"),
                             defer_after=changed.get("defer"), decided=ready,
                             expected_defer_before=targets[0]["defer_to_human"],
                             expected_defer_after=variant["defer_to_human"],
                             expected_conflict_before=targets[0]["conflict_status"],
                             expected_conflict_after=variant["conflict_status"],
                             conflict_before=original.get("conflict_status"),
                             conflict_after=changed.get("conflict_status"),
                             state_correct=state_ok, conflict_correct=conflict_ok,
                             defer_correct=defer_ok, correct=state_ok and conflict_ok and defer_ok))
    if not rows:
        raise ValueError("Выберите хотя бы один изменённый случай")
    details = pd.DataFrame(rows)
    summary = (details.groupby(["model", "method", "repeat", "change"], as_index=False)
               .agg(total=("variant", "size"), decided=("decided", "sum"), correct=("correct", "sum"),
                    state_accuracy=("state_correct", "mean"),
                    conflict_accuracy=("conflict_correct", "mean"),
                    defer_accuracy=("defer_correct", "mean")))
    summary["coverage"] = summary.decided / summary.total
    summary["accuracy"] = summary.correct / summary.total
    return details, summary
