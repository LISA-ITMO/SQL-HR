"""Independent check of stored cells, pilot metadata and criteria against local inputs."""
import argparse
import hashlib
import json
from e03 import load, local, check


def cells(node):
    if isinstance(node, dict):
        if "address" in node:
            yield node
        else:
            for child in node.values():
                yield from cells(child)
    elif isinstance(node, list):
        for child in node:
            yield from cells(child)


def audit(folder, book, criteria):
    from openpyxl import load_workbook
    book, criteria = local(book), local(criteria)
    data = load(folder)
    for key, path in (("workbook_sha256", book), ("d01_sha256", criteria)):
        check(hashlib.sha256(path.read_bytes()).hexdigest() == data[key])
    src = data["source"]
    refs = list(cells(src))
    wb = load_workbook(book, read_only=True, data_only=True, keep_links=False)
    try:
        sheets = {name: {c.coordinate: c.value for row in wb[name].iter_rows(max_col=10)
                         for c in row if c.value is not None} for name in {r["sheet"] for r in refs}}
        for r in refs:
            check(sheets[r["sheet"]][r["address"]] == r["text"], "cell mismatch")
        matrix = sheets[src["role"]["sheet"]]
        check({row["level"]["address"] for row in src["matrix"]} ==
              {a for a in matrix if a.startswith("I") and int(a[1:]) >= 3})
    finally:
        wb.close()
    d01 = json.loads(criteria.read_text(encoding="utf-8-sig"))
    check(d01.pop("role") == src["role"]["text"] and d01.pop("krm_version") == src["krm_version"])
    pilot = data["pilot"]
    for row in pilot["requirements"]:
        rid = row["requirement_id"]
        item = next(i for i in src["indicators"] if i["requirement_id"] == rid)
        cid = item["competency_id"]
        parent = next(m for m in src["matrix"] if m["competency_id"] == cid)
        original = next(o for o in d01["requirements"] if o["requirement_id"] == rid)
        ref = original.pop("source")
        check(original.pop("competency_id") == cid and ref["parent_level"] == parent["level"]["text"])
        value = item["indicator"]
        check((value["address"], value["sheet"]) == (ref["cell"], ref["sheet"]))
        check(value["text"].split() == [rid + "."] + ref["indicator"].split())
        for criterion in row["criteria"]:
            check(criterion.pop("requirement_id") == rid)
            check(criterion.pop("uid") == rid + "/" + criterion["criterion_id"])
    check(pilot == d01, "D01 mismatch")
    return len({(r["sheet"], r["address"]) for r in refs})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("folder", "book", "criteria"):
        parser.add_argument(arg)
    try:
        print("OK cells", audit(**vars(parser.parse_args())))
    except Exception as error:
        raise SystemExit("Audit failed: " + type(error).__name__) from None
