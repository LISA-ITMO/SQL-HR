"""Fictional 30-person end-to-end fixture. Nothing is downloaded."""
from datetime import datetime, timedelta
from pathlib import Path
import json

import random
import string



def create(root):
    from openpyxl import Workbook
    from reportlab.pdfgen.canvas import Canvas
    from applications import COMMON, EXP, SHEET
    from e03.e03 import MAP, SHEET as PROFESSIONAL
    root.mkdir()
    rng = random.Random(135)
    def word():
        return "".join(rng.choices(string.ascii_lowercase, k=8))
    books, resumes = [], {}
    for season, count in enumerate([18, 12]):
        wb = Workbook()
        ws = wb.active
        ws.title = SHEET
        head = [f"Field {n}" for n in range(22)]
        for col, field in [(0, "time"), (2, "isu"), (16, "work"), (20, "cv"), (21, "role")]:
            head[col] = COMMON[field]
        head[17] = EXP[season]
        head[1], head[9], head[12] = "ФИО", "E-mail", "Область научного интереса"
        head[13], head[14], head[19] = "Hard Skills (знаю)", "Hard Skills (хочу изучить)", "Информация о своих достижениях"
        head[18] = "Ссылка на репозиторий"
        head.append("Мотивационное письмо")
        ws.append(head)
        for i in range(count):
            stamp = datetime(2025 + season, 9, 10, 12) + timedelta(minutes=i)
            name = word().title() + " " + word().title()
            mail = word() + chr(64) + "example.invalid"
            row = [None] * len(head)
            row[0:3] = [stamp, name, 900000 + 100 * season + i]
            row[9] = mail
            row[12] = "Training exercise " + word()
            row[17] = [None, "нет", "I tested " + word() + " with simulated examples."][i % 3]
            file_id = "fictional_" + word()
            row[20] = "https://drive.google.com/open?id=" + file_id
            row[13], row[14], row[22] = "Python", "SQL", "Motivation " + word()
            row[21] = "ML Engineer"
            ws.append(row)
            file = root / "example.pdf"
            pdf = Canvas(str(file), invariant=1)
            pdf.drawString(40, 800, name)
            pdf.drawString(40, 780, mail)
            for j in range(10 + i):
                pdf.drawString(40, 750 - 18*j, " ".join(rng.sample(
                    "trained validated evaluated sampled measured scored compared generated split estimated".split(), 3))
                    + " on " + word() + " and " + word() + ".")
            pdf.save()
            resumes[file_id] = file.read_bytes()
        book = root / f"forms {season}.xlsx"
        wb.save(book)
        books.append(book)
    wb = Workbook()
    matrix = wb.active
    matrix.title = "Роли-компетенции наглядно"
    wb.create_sheet("Роли - определения и функции")["A8"] = "ML Engineer"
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
    return [b.read_bytes() for b in books], resumes, krm, criteria


import io
import unittest
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import applications
import resumes
import run
import selection
from overlap import Graph


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_release(self):
        books, files, krm, criteria = create(self.root / "demo")
        with patch("resumes.HTTPSConnection", side_effect=AssertionError):
            out = run.pipeline(self.root, books, files.__getitem__, krm, criteria)
        first = json.loads((out / "development/first_12.json").read_bytes())
        self.assertEqual(len(first), 12)
        self.assertEqual(len(list((out / "development").glob("P[0-9]*.json"))), 12)
        self.assertEqual(len(json.loads((out / "edition/pairs_120.json").read_bytes())), 120)
        self.assertEqual(len(json.loads((out / "development/pairs_48.json").read_bytes())), 48)
        self.assertNotIn("example.invalid", (out / "development/P001.json").read_text(encoding="utf8"))
        (out / "development/P001.json").write_bytes(b"{}")
        self.assertRaises(ValueError, run.check_release, out)

    def test_isu(self):
        for value in (" 001234 ", "001234.0"):
            self.assertEqual(applications.normalize(value), "001234")
        for value in ("-", None, "нет", "123", "001234.1", "A001234"):
            self.assertEqual(applications.normalize(value), "")

    def test_multiselect(self):
        for value in ("QA, ML Engineer", "ML ENGINEER;QA", "QA\nML Engineer"):
            self.assertIn("ml engineer", applications.roles(value))
        self.assertNotIn("ml engineer", applications.roles("Senior ML Engineer, ML Engineering"))

    def test_formal(self):
        for value in ("—", " Нет! ", "опыта нет", "0", "n/a"):
            self.assertEqual(applications.classify(value), "formal")
        self.assertEqual(applications.classify(" "), "missing")
        self.assertEqual(applications.classify("Нет опыта в Java, но писал на Python"), "other")

    def test_runners(self):
        """Настоящие prepare/build из A02 и подготовка A03, без API и чужих данных."""
        runners = run.HERE.parents[1] / "experiments/track_b"
        if not (runners / "run_baseline.py").exists():
            self.skipTest("Нужны локальные PR #68 и #69")
        sys.path.insert(0, str(runners))
        self.addCleanup(sys.path.remove, str(runners))
        import run_baseline as baseline
        import run_judge as judge
        node = shutil.which("node") or Path(sys.executable).parents[1] / "node/bin/node.exe"
        fixture = run.HERE / "e04/p001.json"
        adapter = [node, fixture.with_name("adapter.cjs")]
        flat, raw, checked = (self.root / n for n in ("in.json", "raw.json", "checked.json"))
        subprocess.run([*adapter, "input", fixture, flat], check=True)
        source = json.loads(flat.read_bytes())
        profile = baseline.prepare_profile(source)
        self.assertEqual(judge.prepare_documents(source, source)["candidate_id"], source["candidate_id"])
        original = json.loads(fixture.read_bytes())["answer"]
        answer = {k: original[k] for k in ("criteria", "assessment", "extracted_facts")}
        answer["evidence"] = [dict(evidence_id=e["evidence_id"], quote=e["quote"],
                                   **{k: e["source"][k] for k in ("document_id", "page", "field")})
                              for e in original["evidence"]]
        result = baseline.build_output(profile, answer)
        self.assertEqual(original["evidence"], result["evidence"])
        result["metadata"] = dict(run_id="offline", pipeline="B1", run_status="success",
                                  rubric_version=source["rubric_version"])
        judge.prepare_review(profile, result)
        raw.write_text(json.dumps(result), encoding="utf8")
        subprocess.run([*adapter, "result", fixture, raw, checked], check=True)
        self.assertEqual(json.loads(checked.read_bytes())["answer"]["assessment"]["state"], "PARTIAL")

    def test_all_links(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = applications.SHEET
        ws.append([*applications.COMMON.values(), applications.EXP[0]])
        a, b = ["https://drive.google.com/open?id=synthetic_" + s for s in "ab"]
        ws.append([datetime(2026, 12, 20), " 900001 ", "Developer; ML Engineer", a + ", " + b, "", "нет"])
        ws.append([datetime(2026, 12, 22), "900001", "Developer", a, "", ""])
        ws.append([None, "?", "", b, "", ""])
        ws.append([datetime(2025, 1, 1), "bad", "", "label", "", ""])
        ws["D5"].hyperlink = a
        buf = io.BytesIO()
        wb.save(buf)
        _, rows = applications.read(buf.getvalue(), 0, bytes(32))
        self.assertEqual(len(rows), 4)
        self.assertTrue(rows[0]["ml"])
        self.assertEqual(rows[0]["exp"], "formal")
        self.assertEqual(applications.selected(rows), {rows[1]["application_id"]})
        self.assertEqual(len(applications.ids(rows, "raw_id")), 3)
        seen = []
        def fetch(key):
            seen.append(key)
            if key.endswith("b"):
                raise resumes.Unavailable("access_denied")
            return b"%PDF-broken"
        journal = resumes.process(rows, fetch, self.root)
        self.assertEqual(len(journal), 5)
        self.assertEqual(len(seen), 2)
        self.assertEqual(journal[0]["status"], "read_error")
        self.assertEqual(journal[1]["access"], "access_denied")
        self.assertTrue(journal[2]["duplicate"])

    def test_docx(self):
        from docx import Document
        doc = Document()
        doc.add_paragraph("Я")
        doc.add_page_break()
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "SQL"
        raw = io.BytesIO()
        doc.save(raw)
        cv = resumes.extract(raw.getvalue())
        self.assertEqual([x["text"].strip() for x in cv["segments"]], ["Я", "SQL"])
        self.assertEqual(cv["status"], "ok")

    def test_single_character(self):
        from reportlab.pdfgen.canvas import Canvas
        buf = io.BytesIO()
        pdf = Canvas(buf)
        pdf.drawString(30, 30, "!")
        pdf.showPage()
        pdf.showPage()
        pdf.save()
        cv = resumes.extract(buf.getvalue())
        self.assertEqual(cv["status"], "ok")
        self.assertEqual(cv["segments"][0]["text"].strip(), "!")
        self.assertEqual(len(cv["segments"]), 2)

    def test_graph(self):
        graph = Graph()
        graph.content("a", "https://github.com/example/demo", "form")
        graph.content("b", "github.com/example/demo", "cv")
        graph.link("b", "c", "project")
        graph.finish()
        self.assertEqual(graph.find("a"), graph.find("c"))

    def test_scanned_page(self):
        from PIL import Image
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen.canvas import Canvas
        buf = io.BytesIO()
        pdf = Canvas(buf)
        pdf.drawImage(ImageReader(Image.new("RGB", (10, 10))), 0, 0, 500, 500)
        pdf.save()
        self.assertEqual(resumes.extract(buf.getvalue())["status"], "scan_candidate")

    def test_encrypted(self):
        from pypdf import PdfWriter
        pdf = PdfWriter()
        pdf.add_blank_page(width=100, height=100)
        pdf.encrypt("demo")
        buf = io.BytesIO()
        pdf.write(buf)
        self.assertEqual(resumes.extract(buf.getvalue())["status"], "encrypted")

    def test_redaction(self):
        text, marks = selection.clean("Name — Python, SQL, user@example.invalid", {"name"})
        self.assertIn("Python, SQL", text)
        self.assertNotIn("@", text)
        self.assertEqual(len(marks), 2)

    def test_drive(self):
        self.assertIsNone(resumes.drive_id("https://drive.google.com.evil.invalid/open?id=synthetic_1"))
        with patch("resumes.HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 302
            self.assertRaises(resumes.Unavailable, resumes.download, "synthetic_1", "demo")
            conn.return_value.request.assert_called_once()
            response.status = 200
            response.read.return_value = b"xlsx"
            self.assertEqual(resumes.download("sample", "demo", sheet=True), b"xlsx")

    def test_shortage(self):
        books, files, krm, criteria = create(self.root / "demo")
        def fetch(key):
            raise resumes.Unavailable("access_denied")
        out = run.pipeline(self.root, books, fetch, krm, criteria)
        self.assertTrue((out / "development/first_0.json").exists())
        self.assertFalse((out / "development/first_12.json").exists())


if __name__ == "__main__":
    unittest.main()
