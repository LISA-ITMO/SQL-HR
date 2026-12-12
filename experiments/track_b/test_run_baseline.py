import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run_baseline


FIXTURE = Path(__file__).with_name("examples") / "p001_ml21_input.json"


class B1Test(unittest.TestCase):
    def setUp(self):
        self.profile = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.answer = {
            "evidence": [
                {"evidence_id": "E01", "document_id": "DOC001", "page": 2, "field": None, "quote": "CatBoost"}
            ],
            "extracted_facts": [],
            "criteria": [
                {
                    "criterion_id": f"C{i}", "applicable": True,
                    "status": "NOT_SUPPORTED" if i == 3 else "SUPPORTED",
                    "evidence_ids": ["E01"], "fact_ids": [], "reason": "Учебное основание",
                }
                for i in range(1, 4)
            ],
            "assessment": {
                "state": "PARTIAL", "evidence_ids": ["E01"], "conflict_status": "none_detected",
                "conflicts": [], "counterevidence": [], "defer_to_human": False, "defer_reason": None,
                "reason_codes": [], "reason": "Учебное основание",
            },
        }

    def run_b1(self, output_dir):
        completion = {
            "model": "mock-model", "usage": {"total_tokens": 10},
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(self.answer)}}],
        }
        args = ["run_baseline.py", "--method", "b1", "--input", str(FIXTURE), "--output-dir", str(output_dir),
                "--model", "mock-model", "--base-url", "http://localhost/v1"]
        with patch("sys.argv", args), patch.object(run_baseline, "urlopen") as request:
            request.return_value = io.StringIO(json.dumps(completion))
            run_baseline.main()
            payload = json.loads(request.call_args.args[0].data)
            return json.loads(payload["messages"][1]["content"])

    def test_b1_validates_unicode_quotes_and_keeps_expected_answer_out_of_input(self):
        with tempfile.TemporaryDirectory() as path:
            output_dir = Path(path) / "run"
            payload = self.run_b1(output_dir)
            result = json.loads((output_dir / "assessment.json").read_text(encoding="utf-8"))
            log = json.loads((output_dir / "run.json").read_text(encoding="utf-8"))
        self.assertNotIn("assessment", payload)
        self.assertNotIn("extracted_facts", payload)
        self.assertEqual(payload["documents"], self.profile["documents"])
        source = result["evidence"][0]["source"]
        self.assertEqual(payload["documents"][0]["text"][source["start"]:source["end"]], "CatBoost")
        self.assertEqual(result["assessment"]["missing_criteria"], ["C3"])
        self.assertEqual(log["run_status"], "success")
        self.assertEqual(log["tokens"], {"total_tokens": 10})

    def test_fabricated_quote_is_a_run_error(self):
        self.answer["evidence"][0]["quote"] = "XGBoost"
        with tempfile.TemporaryDirectory() as path:
            output_dir = Path(path) / "run"
            with self.assertRaises(SystemExit) as error:
                self.run_b1(output_dir)
            self.assertEqual(error.exception.code, 1)
            self.assertFalse((output_dir / "assessment.json").exists())
            log = json.loads((output_dir / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(log["run_status"], "invalid_response")

    def test_insufficient_and_manual_review_can_be_recorded(self):
        self.answer["evidence"] = []
        for criterion in self.answer["criteria"]:
            criterion.update(status="NOT_SUPPORTED", evidence_ids=[])
        self.answer["assessment"].update(state="INSUFFICIENT", evidence_ids=[], defer_to_human=True,
                                         defer_reason="Учебная проверка передачи человеку")
        result = run_baseline.build_output(self.profile, self.answer)
        self.assertEqual(result["assessment"]["state"], "INSUFFICIENT")
        self.assertTrue(result["assessment"]["defer_to_human"])
