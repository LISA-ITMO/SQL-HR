"""Score a JSON mapping of document names to texts via ProxyAPI."""
import argparse
import json
import os
from pathlib import Path

from compact import select
from events import RUBRIC, decide, extract, segments


def gate(result, verify):
    if result.get("review_required") or result.get("defer"):
        return "review"
    if result["actual"] != "SUPPORTED":
        return result["actual"]
    second = verify()
    if second["actual"] != "SUPPORTED" or second["conflict"] != result["conflict"] or second["defer"]:
        return "review"
    return "SUPPORTED"


def score(req, docs, rows, key):
    trace = []
    output = {"requirement_id": req, "verification_trace": trace}
    try:
        first = select(req, docs, rows, key, model="openai/gpt-4.1")
        output["proposal"] = first

        def verify():
            ev = first["evidence"]
            draft, _, _ = extract(req, ev, False, trace, key)
            output["verification"] = dict(draft, **decide(req, ev, draft["events"]))
            return output["verification"]

        output["decision"] = gate(first, verify)
    except Exception as exc:
        output.update(decision="review", error=type(exc).__name__)
    return output


def run(docs, key, requirement=None):
    if not isinstance(docs, dict) or not all(isinstance(v, str) for v in docs.values()):
        raise ValueError("Expected a JSON object with text values")
    rows = segments(docs)
    search = None
    if len(rows) > 8:
        from hybrid import Search
        search = Search()
    for req in RUBRIC["requirements"]:
        name = req["requirement_id"]
        if requirement and requirement != name:
            continue
        candidates = rows
        if search:
            pool = {}
            for criterion in req["criteria"]:
                query = criterion["description"] + " " + (criterion.get("example") or "")
                for row in search.rank(query, rows):
                    pool[row["id"]] = row
            candidates = list(pool.values())
        yield score(name, docs, candidates, key)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("documents", type=Path)
    parser.add_argument("--requirement", choices=[r["requirement_id"] for r in RUBRIC["requirements"]])
    args = parser.parse_args()
    docs = json.loads(args.documents.read_text(encoding="utf-8-sig"))
    print(json.dumps(list(run(docs, os.environ["PROXYAPI_KEY"], args.requirement)), ensure_ascii=False, indent=2))
