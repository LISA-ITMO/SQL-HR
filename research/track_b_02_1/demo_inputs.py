"""Fictional 30-person end-to-end fixture. Nothing is downloaded."""
from datetime import datetime, timedelta
from pathlib import Path
import json
import os
import random
import string
import zipfile


def create(root):
    from openpyxl import Workbook
    from reportlab.pdfgen.canvas import Canvas
    from e01.e01 import COMMON, EXP, SHEET
    from e03.e03 import MAP, SHEET as PROFESSIONAL
    root.mkdir()
    rng = random.Random(135)
    def word():
        return "".join(rng.choices(string.ascii_lowercase, k=8))
    books, resumes = [], []
    for season, count in enumerate([18, 12]):
        wb = Workbook()
        ws = wb.active
        ws.title = SHEET
        head = [f"Field {n}" for n in range(22)]
        for col, field in [(0, "time"), (2, "isu"), (16, "work"), (20, "cv"), (21, "role")]:
            head[col] = COMMON[field]
        head[17] = EXP[season]
        ws.append(head)
        folder = root / f"cv {season}"
        sub = folder / "examples"
        sub.mkdir(parents=True)
        for i in range(count):
            stamp = datetime(2025 + season, 9, 10, 12) + timedelta(minutes=i)
            name = word().title() + " " + word().title()
            mail = word() + chr(64) + "example.invalid"
            row = [None] * len(head)
            row[0:3] = [stamp, name, 900000 + 100 * season + i]
            row[9] = mail
            row[12] = "Training exercise " + word()
            row[17] = [None, "нет", "I tested " + word() + " with simulated examples."][i % 3]
            row[20] = "https://example.invalid/" + word()
            row[21] = "ML Engineer"
            ws.append(row)
            file = sub / (name + ".pdf")
            pdf = Canvas(str(file), invariant=1)
            pdf.drawString(40, 800, name)
            pdf.drawString(40, 780, mail)
            for j in range(10 + i):
                pdf.drawString(40, 750 - 18*j, " ".join(rng.sample(
                    "trained validated evaluated sampled measured scored compared generated split estimated".split(), 3))
                    + " on " + word() + " and " + word() + ".")
            pdf.save()
            os.utime(file, (stamp.timestamp(), stamp.timestamp()))
        book = root / f"forms {season}.xlsx"
        wb.save(book)
        books.append(book)
        if season == 0:
            with zipfile.ZipFile(folder.with_suffix(".zip"), "w") as archive:
                for p in sorted(sub.iterdir()):
                    archive.write(p, p.relative_to(folder).as_posix())
            folder = folder.with_suffix(".zip")
        resumes.append(folder)

    wb = Workbook()
    matrix = wb.active
    matrix.title = "Demo"
    matrix["I1"] = "ML Engineer"
    sheet = wb.create_sheet(PROFESSIONAL)
    sheet.merge_cells("C42:C44")
    rules = []
    for rid, (i, anchor, m, n) in MAP.items():
        cid = rid.split(".")[0]
        matrix[f"C{m}"] = sheet[f"C{anchor}"] = cid
        matrix[f"D{m}"] = sheet[f"D{anchor}"] = "Training skill " + cid
        matrix[f"I{m}"] = "Demo"
        sheet[f"E{anchor}"] = "Simulated competency " + cid
        phrase = f"Training activity {i}"
        sheet[f"G{i}"] = rid + ". " + phrase
        for c in "HIJ":
            sheet[c+"2"] = "Stage " + c
            sheet[c+str(i)] = "Training step " + c + str(i)
        rules.append(dict(requirement_id=rid, competency_id=cid,
                          source=dict(sheet=PROFESSIONAL, cell=f"G{i}", parent_level="Demo", indicator=phrase),
                          target_level=None, pilot_threshold="Demo", criteria_operator="AND",
                          criteria=[dict(criterion_id=f"C{j+1}", description=f"Exercise {j+1}", required=True,
                                         actor="self", applicable_when="always", example="Simulated action",
                                         all_of=["practice"]) for j in range(n)]))
    krm = root / "training.xlsx"
    wb.save(krm)
    criteria = root / "training.json"
    criteria.write_text(json.dumps(dict(role="ML Engineer", krm_version="ITMO 3.0", rubric_version="demo",
                                        status="draft", source_notes="Synthetic", scope="same_event",
                                        unknown_applicability="block_supported", requirements=rules)), encoding="utf8")
    return [*books, *resumes, krm, criteria]
