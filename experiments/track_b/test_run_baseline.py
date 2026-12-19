from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import run_baseline
import score_metrics


FIXTURE = Path(__file__).with_name("examples") / "p001_ml21_input.json"
FACTS_FIXTURE = FIXTURE.with_name("p001_ml21_facts.json")
RUBRIC_FIXTURE = FIXTURE.with_name("ml21_rubric.json")
E04_DIR = Path(os.environ.get("TRACK_B_E04_DIR", run_baseline.PROJECT_ROOT / "research/track_b_02_1/e04"))


class BaselineTest(unittest.TestCase):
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

    def run_baseline(self, output_dir, *, method="b1", input_path=FIXTURE, rubric_path=None, env_file=None,
                     cli=None, environ=None, use_default_output=False):
        completion = {
            "model": "mock-model", "usage": {"total_tokens": 10},
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(self.answer)}}],
        }
        args = ["run_baseline.py", "--method", method, "--input", str(input_path)]
        if rubric_path is None and method in ("b2", "b3"):
            rubric_path = RUBRIC_FIXTURE
        if rubric_path is not None:
            args.extend(["--rubric", str(rubric_path)])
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
            request = json.loads(self.run_baseline(output_dir).data)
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

    def test_b1_accepts_external_rubric_with_document_only_input(self):
        documents = {key: self.profile[key] for key in ("candidate_id", "documents")}
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            input_path = root / "documents.json"
            input_path.write_text(json.dumps(documents), encoding="utf-8")
            output_dir = root / "run"
            request = self.run_baseline(output_dir, input_path=input_path, rubric_path=RUBRIC_FIXTURE)
            payload = json.loads(json.loads(request.data)["messages"][1]["content"])
            log = json.loads((output_dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["documents"], documents["documents"])
        self.assertEqual(payload["requirement"], self.profile["requirement"])
        self.assertEqual(log["rubric_sha256"], sha256(RUBRIC_FIXTURE.read_bytes()).hexdigest())

    def test_b1_round_trips_e04_with_official_validator(self):
        self.check_e04_round_trip("PARTIAL")

    def test_e04_rejects_unsupported_conclusion_but_metrics_keep_prediction(self):
        self.check_e04_round_trip("SUPPORTED")

    def check_e04_round_trip(self, state):
        node = shutil.which("node")
        if node is None or not all((E04_DIR / name).is_file() for name in ("p001.json", "schema.json", "validate.cjs")):
            self.skipTest("Requires Node.js and the E04 files from PR #70 (set TRACK_B_E04_DIR)")
        package_path = E04_DIR / "p001.json"
        package = json.loads(package_path.read_text(encoding="utf-8"))
        original = package["answer"]
        self.answer = {
            **original,
            "evidence": [
                {**{key: row[key] for key in ("evidence_id", "quote")},
                 **{key: row["source"][key] for key in ("document_id", "page", "field")}}
                for row in original["evidence"]
            ],
        }
        # A model can return a formally valid but wrong decision. Keep it for scoring.
        self.answer["assessment"]["state"] = state
        self.answer["criteria"][2]["applicable"] = None
        with tempfile.TemporaryDirectory() as path:
            output_dir = Path(path) / "run"
            request = self.run_baseline(output_dir, input_path=package_path)
            payload = json.loads(json.loads(request.data)["messages"][1]["content"])
            result = json.loads((output_dir / "assessment.json").read_text(encoding="utf-8"))
            generated_path = output_dir / "e04.json"
            generated = json.loads(generated_path.read_text(encoding="utf-8"))
            log = json.loads((output_dir / "run.json").read_text(encoding="utf-8"))
            validation = subprocess.run(
                [node, str(E04_DIR / "validate.cjs"), str(generated_path)],
                capture_output=True, text=True, check=False,
            )
            prediction = score_metrics.read_prediction(
                dict(candidate_id=result["candidate_id"], requirement_id=result["requirement_id"],
                     answer="assessment.json", log="run.json"), output_dir)
        self.assertEqual(prediction["outcome"], state)
        if state == "PARTIAL":
            self.assertEqual(validation.returncode, 0, validation.stderr)
        else:
            self.assertNotEqual(validation.returncode, 0)
            self.assertIn("answer.assessment: unsupported conclusion", validation.stderr)
        self.assertNotIn("answer", payload)
        self.assertEqual(generated["answer"], result)
        self.assertEqual(result["evidence"], original["evidence"])
        self.assertEqual(result["assessment"]["state"], state)
        self.assertEqual(result["criteria"][2]["status"], "UNKNOWN")
        self.assertEqual(result["assessment"]["missing_criteria"], ["C3"])
        self.assertEqual(result["metadata"]["rules_version"], "not_applicable")
        self.assertNotIn("prompt_sha256", result["metadata"])
        self.assertIn("prompt_sha256", log)

    def test_b1_rejects_objections_with_unknown_or_malformed_references(self):
        profile = run_baseline.prepare_profile(self.profile)
        for field, invalid, message in (
            ("conflicts", [{"evidence_ids": ["E99"], "reason": "Конфликт."}], "Unknown or invalid conflicts"),
            ("counterevidence", [{"evidence_ids": ["E99"], "reason": "Контраргумент."}], "Unknown or invalid counterevidence"),
            ("conflicts", ["K99"], "Each conflicts entry"),
        ):
            with self.subTest(field=field, invalid=invalid):
                self.answer["assessment"][field] = invalid
                with self.assertRaisesRegex(ValueError, message):
                    run_baseline.build_output(profile, self.answer)
                self.answer["assessment"][field] = []

    def test_b1_saves_to_default_results_directory_and_prints_summary(self):
        with tempfile.TemporaryDirectory() as path:
            results = Path(path) / "results" / "track_b"
            display = io.StringIO()
            with redirect_stdout(display):
                self.run_baseline(results, use_default_output=True)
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
            request = self.run_baseline(root / "from-file", env_file=env_file, cli=[])
            overridden = self.run_baseline(root / "override", env_file=env_file,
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
                self.run_baseline(output_dir)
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

    def test_b2_sends_same_citations_as_b3_without_sending_facts(self):
        self.answer.pop("evidence")
        self.answer.pop("extracted_facts")
        for criterion in self.answer["criteria"]:
            criterion.update(evidence_ids=["E01"])
        self.answer["assessment"]["evidence_ids"] = ["E01"]
        source = json.loads(FACTS_FIXTURE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as path:
            output_dir = Path(path) / "run"
            request = self.run_baseline(output_dir, method="b2", input_path=FACTS_FIXTURE)
            payload = json.loads(json.loads(request.data)["messages"][1]["content"])
            result = json.loads((output_dir / "assessment.json").read_text(encoding="utf-8"))
            log = json.loads((output_dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["evidence"], source["evidence"])
        self.assertEqual(payload["requirement"], self.profile["requirement"])
        self.assertTrue({"documents", "extracted_facts", "assessment"}.isdisjoint(payload))
        self.assertEqual(result["evidence"], source["evidence"])
        self.assertEqual(result["extracted_facts"], [])
        self.assertEqual(result["assessment"]["state"], "PARTIAL")
        self.assertEqual(log["prompt_version"], "b2_v1")

    def test_b2_rejects_citation_ids_missing_from_input(self):
        self.answer.pop("evidence")
        self.answer.pop("extracted_facts")
        self.answer["criteria"][0]["evidence_ids"] = ["E99"]
        with tempfile.TemporaryDirectory() as path:
            output_dir = Path(path) / "run"
            with self.assertRaises(SystemExit) as error:
                self.run_baseline(output_dir, method="b2", input_path=FACTS_FIXTURE)
            self.assertEqual(error.exception.code, 1)
            log = json.loads((output_dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(log["run_status"], "invalid_response")
        self.assertIn("criterion evidence_ids", log["error_detail"])

    def test_b3_sends_saved_facts_and_records_hash_of_original_file_bytes(self):
        self.answer.pop("evidence")
        self.answer.pop("extracted_facts")
        for criterion in self.answer["criteria"]:
            criterion.update(evidence_ids=["E01"], fact_ids=["F01"])
        self.answer["assessment"]["evidence_ids"] = ["E01"]
        source = json.loads(FACTS_FIXTURE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            facts_path = root / "facts.json"
            facts_bytes = json.dumps(source, ensure_ascii=False, indent=2).replace("\n", "\r\n").encode("utf-8-sig")
            facts_path.write_bytes(facts_bytes)
            output_dir = root / "run"
            request = self.run_baseline(output_dir, method="b3", input_path=facts_path)
            payload = json.loads(json.loads(request.data)["messages"][1]["content"])
            result = json.loads((output_dir / "assessment.json").read_text(encoding="utf-8"))
            log = json.loads((output_dir / "run.json").read_text(encoding="utf-8"))
        for output in (payload, result):
            self.assertEqual(output["evidence"], source["evidence"])
            self.assertEqual(output["extracted_facts"], source["extracted_facts"])
        self.assertNotIn("documents", payload)
        self.assertNotIn("assessment", payload)
        self.assertEqual(log["facts_sha256"], sha256(facts_bytes).hexdigest())
        self.assertEqual(log["prompt_version"], "b3_v1")
        self.assertEqual(result["assessment"]["state"], "PARTIAL")

    def test_b3_rejects_precomputed_decision_before_calling_model(self):
        source = json.loads(FACTS_FIXTURE.read_text(encoding="utf-8"))
        source["assessment"] = {"state": "PARTIAL"}
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            facts_path = root / "facts.json"
            facts_path.write_text(json.dumps(source), encoding="utf-8")
            output_dir = root / "run"
            with self.assertRaises(SystemExit) as error:
                self.run_baseline(output_dir, method="b3", input_path=facts_path)
            self.assertEqual(error.exception.code, 1)
            log = json.loads((output_dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(log["run_status"], "input_error")
        self.assertEqual(log["calls"], 0)
