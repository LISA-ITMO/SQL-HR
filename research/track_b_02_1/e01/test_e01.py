import csv
import tempfile
import unittest
from pathlib import Path
from openpyxl import load_workbook
import e01 as e


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class Check(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.paths = e.demo(self.root)
        self.private = self.root / "private"

    def test_isu(self):
        for v in (" 001234 ", "001234.0"):
            self.assertEqual(e.normalize(v), "001234")
        self.assertEqual(e.normalize(100001.0), "100001")
        for v in ("-", None, "нет", "123", "001234.1", "A001234"):
            self.assertEqual(e.normalize(v), "")

    def test_multiselect(self):
        for v in ("QA, ML Engineer", "ML ENGINEER;QA", "QA\nML   Engineer"):
            self.assertIn("ml engineer", e.roles(v))
        self.assertNotIn("ml engineer", e.roles("Senior ML Engineer, ML Engineering"))

    def test_formal(self):
        for v in ("—", " Нет! ", "опыта нет", "0", "n/a"):
            self.assertEqual(e.classify(v), "formal")
        self.assertEqual(e.classify(" "), "missing")
        self.assertEqual(e.classify("Нет опыта в Java, но писал на Python"), "other")

    def test_urls(self):
        self.assertEqual(list(e.links("https://a.invalid/f, https://b.invalid/g")),
                         ["https://a.invalid/f", "https://b.invalid/g"])
        self.assertFalse(list(e.links("нет")))

    def test_repeats_and_cutoff(self):
        dest = e.process(self.paths, self.private)
        apps = table(dest/"applications.csv")
        queue = table(dest/"links_50.csv")
        self.assertEqual(len(apps), 6)
        self.assertEqual(len({r["application_id"] for r in apps}), 6)
        self.assertEqual([i for i,r in enumerate(apps) if r["selected"]=="True"], [1,3,5])
        self.assertEqual([i for i,r in enumerate(apps) if r["selected_dec02"]=="True"], [1,3,4])
        self.assertEqual(apps[2]["candidate_id"], "")
        self.assertEqual(apps[0]["candidate_id"], apps[3]["candidate_id"])
        self.assertEqual(len(queue), 4)
        self.assertEqual(queue[0]["document_id"], queue[1]["document_id"])
        self.assertEqual(queue[0]["selected"], "False")
        self.assertEqual(queue[0]["ml"], "True")
        self.assertEqual(apps[1]["ml"], "False")
        repeat = e.process(self.paths, self.private)
        self.assertEqual(apps, table(repeat/"applications.csv"))
        summary = (dest/"SUMMARY.md").read_text(encoding="utf8")
        self.assertIn("| Заявки | 3 | 2 | 3 |", summary)
        self.assertIn("| Люди по ИСУ | 1 | 2 | 1 | 2 |", summary)
        for value in ("100001", "example.invalid", "Модель прогноза", apps[0]["candidate_id"]):
            self.assertNotIn(value, summary)

    def test_wrong_form(self):
        with self.assertRaises(ValueError):
            e.read(self.paths[1], 0, b"x")

    def test_no_git(self):
        (self.root/".git").mkdir()
        with self.assertRaises(ValueError):
            e.process(self.paths, self.private)
        self.assertFalse(self.private.exists())

    def test_time_and_tie(self):
        book = load_workbook(self.paths[0])
        ws = book.active
        ws["A2"] = ws["A3"].value
        book.save(self.paths[0])
        _, rows = e.read(self.paths[0], 0, b"x")
        self.assertEqual(e.selected(rows[::-1]), {rows[1]["application_id"]})


if __name__ == "__main__":
    unittest.main()
