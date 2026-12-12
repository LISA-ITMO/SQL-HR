import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import run_baseline
import run_judge


EXAMPLES = Path(__file__).with_name("examples")
PROFILE_PATH = EXAMPLES / "p001_ml21_input.json"
REVIEWED_PATH = EXAMPLES / "p001_ml21_b2_answer.json"


class JudgeTest(unittest.TestCase):
    def run_judge(self, mode, output, answer, *, input_path=PROFILE_PATH, extra=()):
        completion = {"model": "mock-model", "usage": {"total_tokens": 10}, "choices": [
            {"finish_reason": "stop", "message": {"content": json.dumps(answer)}}
        ]}
        args = ["run_judge.py", "--mode", mode, "--input", str(input_path), "--output-dir", str(output),
                "--model", "mock-model", "--base-url", "http://localhost/v1", *extra]
        with (patch("sys.argv", args), patch.dict("os.environ", {}, clear=True),
              patch.object(run_baseline, "ENV_PATH", output.parent / ".env"),
              patch.object(run_baseline, "urlopen", return_value=io.StringIO(json.dumps(completion))) as call):
            run_judge.main()
            request = json.loads(call.call_args.args[0].data)
        return json.loads(request["messages"][1]["content"])

    def test_independent_uses_only_documents_and_rubric_and_compares_with_b1(self):
        profile = run_judge.read_json(PROFILE_PATH)
        reviewed = run_judge.read_json(REVIEWED_PATH)
        profile["assessment"] = reviewed["assessment"]
        profile["documents"][0]["student_answer"] = "Do not send"
        profile["requirement"]["criteria"][0]["status"] = "Do not send"
        evidence = [
            {"evidence_id": row["evidence_id"], "quote": row["quote"],
             **{key: row["source"][key] for key in ("document_id", "page", "field")}}
            for row in reviewed["evidence"]
        ]
        reviewed["criteria"][2]["status"] = "NOT_SUPPORTED"
        reviewed["assessment"]["state"] = "PARTIAL"
        answer = {"evidence": evidence, "extracted_facts": [], "criteria": reviewed["criteria"],
                  "assessment": reviewed["assessment"]}
        with TemporaryDirectory() as temp:
            root = Path(temp)
            input_path = root / "profile.json"
            b1 = root / "b1_run.json"
            output = root / "independent"
            run_baseline.write_json(input_path, profile)
            run_baseline.write_json(b1, {"pipeline": "B1", "candidate_id": "P001", "requirement_id": "ML-2.1",
                                         "run_id": "b1", "model_reported": "mock-model", "prompt_sha256": "baseline"})
            payload = self.run_judge("independent", output, answer, input_path=input_path,
                                     extra=("--baseline-run", str(b1)))
            result = run_judge.read_json(output / "assessment.json")
            log = run_judge.read_json(output / "run.json")
        self.assertNotIn("assessment", payload)
        self.assertNotIn("reviewed_answer", payload)
        self.assertNotIn("student_answer", payload["documents"][0])
        self.assertNotIn("status", payload["requirement"]["criteria"][0])
        self.assertEqual(result["assessment"]["missing_criteria"], ["C3"])
        self.assertEqual(log["mode"], "independent")
        self.assertEqual(log["b1_comparison"], {"status": "different_configuration", "b1_run_id": "b1",
                                                "same_model": True, "same_prompt": False})

    def test_verify_keeps_original_answer_and_does_not_confuse_exact_quotes_with_support(self):
        verdict = {
            "fact_checks": [],
            "criterion_checks": [
                {"criterion_id": criterion_id, "status": status, "evidence_ids": ["E01", "E02"], "reason": reason}
                for criterion_id, status, reason in (
                    ("C1", "JUSTIFIED", "Указана задача."),
                    ("C2", "JUSTIFIED", "Команда применила CatBoost."),
                    ("C3", "UNJUSTIFIED", "Подготовка данных не доказывает выбор и применение метода."),
                )
            ],
            "conclusion": {"status": "UNJUSTIFIED", "expected_state": "PARTIAL", "reason": "C3 не подтверждён."},
        }
        with TemporaryDirectory() as temp:
            output = Path(temp) / "verify"
            payload = self.run_judge("verify", output, verdict, extra=("--answer", str(REVIEWED_PATH)))
            result = run_judge.read_json(output / "verification.json")
            log = run_judge.read_json(output / "run.json")
        self.assertNotIn("documents", payload)
        self.assertEqual(payload["quote_checks"], [{"evidence_id": eid, "status": "MATCH"} for eid in ("E01", "E02")])
        self.assertEqual(result["reviewed_answer"]["assessment"]["state"], "SUPPORTED")
        self.assertEqual(result["conclusion"], verdict["conclusion"])
        self.assertEqual(log["mode"], "verify")

    def test_verification_reports_quote_errors(self):
        profile = run_judge.read_json(PROFILE_PATH)
        answer = run_judge.read_json(REVIEWED_PATH)
        answer["evidence"][0]["quote"] = "Этой цитаты в источнике нет"
        answer["evidence"][1]["source"]["start"] = 1
        checks = run_judge.prepare_review(profile, answer)["quote_checks"]
        self.assertEqual([row["status"] for row in checks], ["QUOTE_MISMATCH", "QUOTE_MISMATCH"])
        answer["evidence"][1]["source"]["end"] += 1
        checks = run_judge.prepare_review(profile, answer)["quote_checks"]
        self.assertEqual(checks[1]["status"], "INVALID_SPAN")

    def test_same_prompt_and_model_are_marked_as_repeat(self):
        metadata = {"model_reported": "model", "prompt_sha256": "same"}
        self.assertEqual(run_judge.compare_b1(metadata, metadata)["status"], "repeat_of_b1")
