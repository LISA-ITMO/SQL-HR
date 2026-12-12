from contextlib import redirect_stdout
import io
import json
import os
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

    def run_b1(self, output_dir, *, env_file=None, cli=None, environ=None, use_default_output=False):
        completion = {
            "model": "mock-model", "usage": {"total_tokens": 10},
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(self.answer)}}],
        }
        args = ["run_baseline.py", "--method", "b1", "--input", str(FIXTURE)]
        if not use_default_output:
            args.extend(["--output-dir", str(output_dir)])
        if cli is None:
            cli = ["--model", "mock-model", "--base-url", "http://localhost/v1"]
        with (patch("sys.argv", args + cli), patch.dict(os.environ, environ or {}, clear=True),
              patch.object(run_baseline, "ENV_PATH", env_file or output_dir.parent / ".env"),
              patch.object(run_baseline, "RESULTS_PATH", output_dir),
              patch.object(run_baseline, "urlopen") as request):
            request.return_value = io.StringIO(json.dumps(completion))
            run_baseline.main()
            return request.call_args.args[0]

    def test_b1_validates_unicode_quotes_and_keeps_expected_answer_out_of_input(self):
        with tempfile.TemporaryDirectory() as path:
            output_dir = Path(path) / "run"
            request = json.loads(self.run_b1(output_dir).data)
            payload = json.loads(request["messages"][1]["content"])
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

    def test_b1_saves_to_default_results_directory_and_prints_summary(self):
        with tempfile.TemporaryDirectory() as path:
            results = Path(path) / "results" / "track_b"
            display = io.StringIO()
            with redirect_stdout(display):
                self.run_b1(results, use_default_output=True)
            (run_dir,) = (results / "b1").iterdir()
            self.assertTrue((run_dir / "assessment.json").is_file())
            self.assertTrue((run_dir / "run.json").is_file())
            messages = display.getvalue()
            self.assertIn("PARTIAL", messages)
            self.assertIn(str(run_dir / "assessment.json"), messages)
            self.assertIn(str(run_dir / "run.json"), messages)

    def test_b1_loads_project_env_without_requiring_exported_variables(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            env_file = root / ".env"
            env_file.write_text('MODEL="file-model"\nBASE_URL=http://localhost/v1\n'
                                'API_KEY=file-token\nLLM_MAX_TOKENS=700 # budget\n', encoding="utf-8")
            request = self.run_b1(root / "from-file", env_file=env_file, cli=[])
            overridden = self.run_b1(root / "override", env_file=env_file,
                                     cli=["--base-url", "http://localhost:9000/v1", "--max-tokens", "500"],
                                     environ={"MODEL": "environment-model", "LLM_MAX_TOKENS": "600"})
        self.assertEqual(request.full_url, "http://localhost/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer file-token")
        self.assertEqual(json.loads(request.data)["model"], "file-model")
        self.assertEqual(json.loads(request.data)["max_tokens"], 700)
        self.assertEqual(overridden.full_url, "http://localhost:9000/v1/chat/completions")
        self.assertIsNone(overridden.get_header("Authorization"))
        self.assertEqual(json.loads(overridden.data)["model"], "environment-model")
        self.assertEqual(json.loads(overridden.data)["max_tokens"], 500)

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
