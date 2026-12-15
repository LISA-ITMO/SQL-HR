"""Offline E03. Do not log workbook or rubric contents."""
import argparse
import hashlib
import json
import re
from io import BytesIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHEET = "Профессиональные"
ROLE = "ML Engineer"
VERSION = "ITMO 3.0"
# Indicator row, competency anchor, matrix row, number of criteria in D01 v0.1
MAP = {"BD-2.1": (31, 31, 10, 2), "ML-2.1": (42, 42, 14, 3),
       "ML-2.2": (43, 42, 14, 2), "ML-2.3": (44, 42, 14, 3)}


def check(condition, message="E03 invariant failed"):
    if not condition:
        raise ValueError(message)


def unique(items):
    result = dict(items)
    check(len(result) == len(items), "duplicate key")
    return result


def read(raw):
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)


def local(path):
    path = Path(path)
    check(not str(path).startswith(("//", "\\\\")), "local path required")
    path = path.resolve()
    check(not str(path).startswith(("//", "\\\\")), "local path required")
    return path


def shape(value, spec, defs):
    """Check the subset of JSON Schema used in schema.json, without imports or URLs."""
    if "$ref" in spec:
        return shape(value, defs[spec["$ref"].split("/")[-1]], defs)
    if "const" in spec:
        check(value == spec["const"])
    if "enum" in spec:
        check(value in spec["enum"])
    if "type" in spec:
        types = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
        names = spec["type"]
        check(type(value) in [types[n] for n in (names if isinstance(names, list) else [names])])
    if isinstance(value, dict):
        props = spec["properties"]
        check(set(spec["required"]) <= value.keys() <= props.keys(), "fields")
        for key, child in value.items():
            shape(child, props[key], defs)
    elif isinstance(value, list):
        check(len(value) >= spec["minItems"])
        for child in value:
            shape(child, spec["items"], defs)
    elif isinstance(value, str):
        check(bool(value.strip()) and len(value) >= spec.get("minLength", 0))
        if "pattern" in spec:
            check(re.fullmatch(spec["pattern"], value))


def index(rows, key):
    return unique([(row[key], row) for row in rows])


def validate(data):
    schema = read((HERE / "schema.json").read_bytes())
    shape(data, schema, schema["$defs"])
    src, pilot = data["source"], data["pilot"]
    matrix = index(src["matrix"], "competency_id")
    role = src["role"]
    private = data["kind"] == "private"
    for cid, row in matrix.items():
        check(row["level"]["sheet"] == role["sheet"])
        if row.get("local_id"):
            check("code" not in row and "label" in row and cid == "local:" + row["label"]["address"])
        else:
            check("code" in row and row["code"]["text"].strip() == cid)
    indicators = index(src["indicators"], "requirement_id")
    rules = index(pilot["requirements"], "requirement_id")
    check(indicators.keys() == rules.keys(), "source/pilot mismatch")
    if private:
        check(set(rules) == set(MAP) and role["text"] == ROLE and role["address"] == "I1")
        check(src["role_id"] == "ml_engineer" and src["krm_version"] == VERSION)
    if private:
        check(src["role_cells"] and all(c["sheet"] == "Роли - определения и функции"
              and re.fullmatch(r"[A-Z]+8", c["address"]) for c in src["role_cells"]), "role source")
    seen = set()
    for rid, item in indicators.items():
        cid = item["competency_id"]
        check(cid in matrix and cid == rid.rsplit(".", 1)[0] == item["code"]["text"].strip())
        check(" ".join(item["indicator"]["text"].split()).startswith(rid + (". " if private else " ")))
        rule = rules[rid]
        if private:
            i, anchor, m, count = MAP[rid]
            check(len(rule["criteria"]) == count, "D01: проверьте согласованное число критериев")
            for key, address in zip(("code", "name", "description", "indicator"),
                                    (f"C{anchor}", f"D{anchor}", f"E{anchor}", f"G{i}")):
                check(item[key]["address"] == address and item[key]["sheet"] == SHEET)
            check(matrix[cid]["level"]["address"] == f"I{m}" and matrix[cid]["code"]["address"] == f"C{m}")
            check(len(item["levels"]) == 3)
            for col, level in zip("HIJ", item["levels"]):
                for key, addr in (("header", col+"2"), ("statement", col+str(i))):
                    check(level[key]["address"] == addr and level[key]["sheet"] == SHEET)
        for n, c in enumerate(rule["criteria"], 1):
            check(c["requirement_id"] == rid and c["criterion_id"] == f"C{n}", "criterion owner/order")
            check(c["uid"] == f"{rid}/C{n}" and c["uid"] not in seen, "criterion ID")
            seen.add(c["uid"])
            check("all_of" in c or "any_of" in c, "empty condition")
    return data


def cell(sheet, address):
    value = sheet[address].value
    check(isinstance(value, str) and value.strip(), "empty or nontext cell " + address)
    return dict(sheet=sheet.title, address=address, text=value)


def build(book, criteria):
    from openpyxl import load_workbook
    raw, d01 = local(book).read_bytes(), local(criteria).read_bytes()
    rubric = read(d01)
    check(rubric.pop("role") == ROLE and rubric.pop("krm_version") == VERSION)
    rules = index(rubric["requirements"], "requirement_id")
    check(set(rules) == set(MAP))
    wb = load_workbook(BytesIO(raw), data_only=True, keep_links=False)
    m, s = wb["Роли-компетенции наглядно"], wb[SHEET]
    definitions = wb["Роли - определения и функции"]
    role_cells = [cell(definitions, c.coordinate) for c in definitions[8]
                  if isinstance(c.value, str) and c.value.strip()]
    check(any("ML Engineer" in c["text"] for c in role_cells), "role row")
    role = cell(m, "I1")
    matrix, indicators = [], []
    for i in range(3, m.max_row + 1):
        if not m[f"I{i}"].value:
            continue
        row = dict(level=cell(m, f"I{i}"))
        for col, key in zip("BCD", ("label", "code", "description")):
            if m[f"{col}{i}"].value:
                row[key] = cell(m, f"{col}{i}")
        row["local_id"] = "code" not in row
        row["competency_id"] = row["code"]["text"].strip() if "code" in row else f"local:B{i}"
        matrix.append(row)
    for rid, (i, anchor, mr, _) in MAP.items():
        rule = rules[rid]
        ref, cid = rule.pop("source"), rule.pop("competency_id")
        check(ref["sheet"] == SHEET and ref["cell"] == f"G{i}")
        check(m[f"C{mr}"].value == cid and m[f"I{mr}"].value == ref["parent_level"], "parent")
        if i != anchor:
            check(any(g.start_cell.coordinate == f"C{anchor}" and f"C{i}" in g
                      for g in s.merged_cells.ranges), "merged parent")
        indicator = cell(s, f"G{i}")
        check(indicator["text"].split() == (rid + ". " + ref["indicator"]).split(), "wording")
        indicators.append(dict(requirement_id=rid, competency_id=cid, indicator=indicator,
                               code=cell(s, f"C{anchor}"), name=cell(s, f"D{anchor}"),
                               description=cell(s, f"E{anchor}"),
                               levels=[dict(header=cell(s, col+"2"), statement=cell(s, col+str(i)))
                                       for col in "HIJ"]))
        for c in rule["criteria"]:
            check("uid" not in c and "requirement_id" not in c)
            c.update(requirement_id=rid, uid=rid + "/" + c["criterion_id"])
    wb.close()
    return validate(dict(format="e03/1", kind="private", workbook_sha256=hashlib.sha256(raw).hexdigest(),
                         d01_sha256=hashlib.sha256(d01).hexdigest(), pilot=rubric,
                         source=dict(krm_version=VERSION, role_id="ml_engineer", role=role,
                                     role_cells=role_cells, matrix=matrix, indicators=indicators)))


def load(path):
    path = local(path)
    if path.is_dir():
        raw = local(path / "bundle.json").read_bytes()
        check(hashlib.sha256(raw).hexdigest() == local(path / "sha256.txt").read_text().strip(), "checksum")
        data = validate(read(raw))
        check(data["kind"] == "private")
        return data
    data = validate(read(path.read_bytes()))
    check(data["kind"] == "demo", "use release directory")
    return data


def load_requirement(path, requirement_id):
    data = load(path)
    src, pilot = data["source"], data["pilot"]
    item = index(src["indicators"], "requirement_id")[requirement_id]
    parent = index(src["matrix"], "competency_id")[item["competency_id"]]
    return dict(requirement_id=requirement_id, workbook_sha256=data["workbook_sha256"],
                d01_sha256=data["d01_sha256"],
                source={**{k: src[k] for k in ("role_id", "role", "krm_version")},
                        "parent": parent, **item},
                pilot={**{k: v for k, v in pilot.items() if k != "requirements"},
                       **index(pilot["requirements"], "requirement_id")[requirement_id]})


def verify(path, book, criteria):
    data = load(path)
    check(data == build(book, criteria), "source or D01 changed")
    for rid in MAP:
        load_requirement(path, rid)
    return data


def export(path, book, criteria):
    dest = local(path)
    check(HERE not in dest.parents and not any((p / ".git").exists() for p in (dest, *dest.parents)),
          "outside git only")
    raw = json.dumps(build(book, criteria), ensure_ascii=False, indent=2).encode()
    dest.mkdir(parents=True, exist_ok=False, mode=0o700)
    (dest / "bundle.json").write_bytes(raw)
    (dest / "sha256.txt").write_text(hashlib.sha256(raw).hexdigest(), encoding="ascii")
    return verify(dest, book, criteria)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("export", "verify", "one"):
        cmd = commands.add_parser(action)
        cmd.add_argument("path")
        if action == "one":
            cmd.add_argument("id")
        else:
            cmd.add_argument("book")
            cmd.add_argument("criteria")
    args = parser.parse_args()
    if args.action == "one":
        item = load_requirement(args.path, args.id)
        print("OK", item["requirement_id"], len(item["pilot"]["criteria"]))
    else:
        data = (export if args.action == "export" else verify)(args.path, args.book, args.criteria)
        print("OK", len(data["source"]["matrix"]), len(data["source"]["indicators"]),
              sum(len(r["criteria"]) for r in data["pilot"]["requirements"]))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit("E03 failed: " + type(error).__name__) from None
