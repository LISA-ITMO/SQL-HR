from argparse import Namespace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import run_baseline
from score_metrics import index_pairs, read_prediction, score_manifest, score_source


EXAMPLE = Path(__file__).with_name("examples") / "metrics_manifest.json"


class ScoreMetricsTest(unittest.TestCase):
    def test_manual_example_and_annotation_sources(self):
        sources = score_manifest(EXAMPLE, 1)["sources"]
        first, second = sources["reviewer_a"], sources["reviewer_b"]
        expected = {
            "ucr": (1, 2), "fsr": (1, 4), "supported_precision": (1, 2),
            "supported_recall": (1, 2), "decision_coverage": (3, 6), "selective_risk": (1, 3),
        }
        for metric, (n, d) in expected.items():
            with self.subTest(metric=metric):
                self.assertEqual(first["metrics"][metric], {"numerator": n, "denominator": d, "value": n / d})
        self.assertAlmostEqual(first["metrics"]["macro_f1"]["value"], 7 / 18)
        self.assertEqual(first["confusion_matrix"]["SUPPORTED"]["DEFER"], 1)
        self.assertEqual(first["confusion_matrix"]["PARTIAL"]["INVALID_FORMAT"], 1)
        self.assertEqual(first["confusion_matrix"]["INSUFFICIENT"]["INSUFFICIENT"], 1)
        self.assertEqual(first["confusion_matrix"]["INSUFFICIENT"]["REFUSAL"], 1)
        self.assertEqual(second["metrics"]["ucr"]["value"], 0)
        self.assertEqual(second["excluded_not_applicable"], 1)
        self.assertEqual(first["efficiency"]["elapsed_seconds"]["mean"], 2)
        self.assertEqual(first["efficiency"]["total_tokens"], {"observations": 2, "total": 200, "mean": 100})
        self.assertIsNone(first["efficiency"]["cost_usd"]["total"])

    def test_zero_denominator_and_absent_class(self):
        annotations = index_pairs([{"candidate_id": "P", "requirement_id": "R", "state": "INSUFFICIENT"}])
        report = score_source(annotations, {}, 1)
        for metric in ("ucr", "supported_precision", "supported_recall", "selective_risk"):
            self.assertIsNone(report["metrics"][metric]["value"])
        self.assertEqual(report["metrics"]["decision_coverage"]["value"], 0)
        self.assertEqual(report["metrics"]["macro_f1"], {"numerator": 0, "denominator": 1, "value": 0})
        self.assertIsNone(report["per_class"]["PARTIAL"]["f1"]["value"])
        self.assertEqual(report["outcomes"]["MISSING"], 1)
        false_positive = {"outcome": "SUPPORTED", "quotes": {}, "telemetry": {}, "ranking": None}
        report = score_source(annotations, {("P", "R"): false_positive}, 1)
        self.assertEqual(report["per_class"]["SUPPORTED"]["f1"]["value"], 0)
        self.assertEqual(report["metrics"]["macro_f1"]["denominator"], 2)

    def test_citations_and_recall_at_k(self):
        at_one = score_manifest(EXAMPLE, 1)["sources"]
        at_two = score_manifest(EXAMPLE, 2)["sources"]["reviewer_a"]
        self.assertEqual(at_one["reviewer_a"]["citations"]["accuracy"],
                         {"numerator": 2, "denominator": 2, "value": 1})
        self.assertEqual(at_one["reviewer_a"]["citations"]["recall_at_k"]["value"], 0)
        self.assertEqual(at_two["citations"]["recall_at_k"]["value"], 1)
        self.assertIsNone(at_one["reviewer_b"]["citations"]["recall_at_k"]["value"])

    def test_malformed_json_and_e04_answer(self):
        pair = {"candidate_id": "P", "requirement_id": "R"}
        answer = {**pair, "assessment": {"state": "PARTIAL", "defer_to_human": False}, "evidence": []}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "assessment.json"
            row = {**pair, "answer": path.name}
            path.write_text("{", encoding="utf-8")
            self.assertEqual(read_prediction(row, root)["outcome"], "INVALID_FORMAT")
            path.write_text(json.dumps({"answer": answer}), encoding="utf-8")
            self.assertEqual(read_prediction(row, root)["outcome"], "PARTIAL")
            row["log"] = {"run_status": "invalid_response"}
            self.assertEqual(read_prediction(row, root)["outcome"], "INVALID_FORMAT")
            row["log"] = {"run_status": "request_error"}
            self.assertEqual(read_prediction(row, root)["outcome"], "RUN_ERROR")
            row["log"] = {"run_status": "refusal"}
            self.assertEqual(read_prediction(row, root)["outcome"], "REFUSAL")

    def test_rejects_duplicate_and_mismatched_pairs(self):
        pair = {"candidate_id": "P", "requirement_id": "R"}
        with self.assertRaisesRegex(ValueError, "Duplicate pair"):
            index_pairs([pair, pair])
        with self.assertRaisesRegex(ValueError, "does not match manifest"):
            read_prediction({**pair, "answer": {**pair, "candidate_id": "Q"}}, Path())

    def test_runner_records_provider_refusal_before_parsing_answer(self):
        args = Namespace(model="demo", base_url="http://localhost", max_tokens=50, timeout=1)
        completion = {"choices": [{"finish_reason": "stop", "message": {"refusal": "Refused", "content": None}}]}
        log = {}
        with patch.object(run_baseline, "urlopen", return_value=StringIO(json.dumps(completion))):
            with self.assertRaisesRegex(ValueError, "refused"):
                run_baseline.call_model(args, None, "Demo", {}, log)
        self.assertEqual(log["run_status"], "refusal")
