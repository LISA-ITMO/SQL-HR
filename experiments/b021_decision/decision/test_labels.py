import json
import unittest

from run import FIELDS, HERE, segments
from cases import CASES


class LabelTest(unittest.TestCase):
    def test_field_references(self):
        labels = json.loads((HERE / "field_labels.json").read_text(encoding="utf8"))["labels"]
        self.assertEqual(set(labels), {case["id"] for case in CASES})
        for case in CASES:
            with self.subTest(case=case["id"]):
                rows = segments({"cv": case["cv"], "form": case["application"]})
                fields = labels[case["id"]]
                self.assertEqual(len(fields), len(FIELDS[case["requirement_id"]]))
                for refs in fields:
                    self.assertTrue(all(1 <= ref <= len(rows) for ref in refs))
