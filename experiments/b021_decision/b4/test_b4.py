import json
import unittest
from pathlib import Path

from run_b4 import assess, load_json

ROOT = Path(__file__).resolve().parents[1]
FACTS = ROOT / "artem" / "experiments_track_b_examples_p001_ml21_facts.json"
RUBRIC = ROOT / "artem" / "experiments_track_b_examples_ml21_rubric.json"
DASHA = ROOT / "dasha-pr66" / "criteria.json"


def case(requirement, facts, applicability=None):
    document = {
        "candidate_id": "CASE",
        "requirement_id": requirement,
        "evidence": [],
        "extracted_facts": [],
    }
    for index, fact in enumerate(facts, start=1):
        evidence_id = f"E{index:02d}"
        quote = fact.get("quote", f"фрагмент {index}")
        document["evidence"].append({
            "evidence_id": evidence_id,
            "source": {"document_id": "DOC", "document_type": "cv", "text_version": "v1", "page": 1, "field": None, "start": 0, "end": len(quote)},
            "quote": quote,
        })
        document["extracted_facts"].append({
            "fact_id": f"F{index:02d}",
            "evidence_ids": [evidence_id],
            "actor": fact.get("actor", "candidate"),
            "action": fact.get("action", ""),
            "project_id": fact.get("project_id", "A"),
            "project": fact.get("project_id", "A"),
            "technologies": [],
            "result": None,
            "attribution": "self_reported_individual",
            "supported_criteria": fact.get("supports", []),
            "conflict": fact.get("conflict", False),
            "conflict_affects_requirement": fact.get("conflict_affects_requirement", False),
        })
    if applicability is not None:
        document["applicability"] = applicability
    return document


class B4Tests(unittest.TestCase):
    def test_unrelated_conflict_does_not_override_complete_event(self):
        data = case("ML-2.1", [
            {"supports": ["C1", "C2", "C3"], "project_id": "A"},
            {"supports": ["C1"], "project_id": "B", "conflict": True,
             "conflict_affects_requirement": True},
        ])
        result = assess(data, load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "SUPPORTED")
        self.assertFalse(result["assessment"]["defer_to_human"])
        self.assertEqual(result["assessment"]["evidence_ids"], ["E01"])

    def test_unknown_balance_alone_is_not_evidence(self):
        result = assess(case("ML-2.3", []), load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "INSUFFICIENT")

    def test_p001_matches_artem_and_dasha_r01(self):
        result = assess(load_json(FACTS), load_json(RUBRIC))
        same = assess(load_json(FACTS), load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "PARTIAL")
        self.assertEqual(result["assessment"]["covered_criteria"], ["C1", "C2"])
        self.assertEqual(result["assessment"]["missing_criteria"], ["C3"])
        self.assertFalse(result["assessment"]["defer_to_human"])
        self.assertEqual(same["assessment"]["state"], "PARTIAL")

    def test_r02_same_project_is_supported(self):
        result = assess(case("ML-2.1", [
            {"supports": ["C1", "C2"], "action": "обучил CatBoost"},
            {"supports": ["C3"], "action": "выбрал CatBoost"},
        ]), load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "SUPPORTED")

    def test_r03_choice_in_another_project_stays_partial(self):
        result = assess(case("ML-2.1", [
            {"project_id": "A", "supports": ["C1", "C2"]},
            {"project_id": "B", "supports": ["C3"]},
        ]), load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "PARTIAL")
        self.assertIn("C3", result["assessment"]["missing_criteria"])

    def test_r04_skill_list_is_insufficient(self):
        result = assess(case("ML-2.1", [
            {"supports": [], "action": "знаю CatBoost"},
            {"supports": [], "action": "планирую освоить"},
        ]), load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "INSUFFICIENT")

    def test_r05_balanced_classes_skip_imbalance_criterion(self):
        result = assess(case("ML-2.3", [
            {"supports": ["C1", "C2"], "action": "выбрал и измерил ROC-AUC"},
        ], applicability={"C3": False}), load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "SUPPORTED")
        statuses = {row["criterion_id"]: row["status"] for row in result["criteria"]}
        self.assertEqual(statuses["C3"], "NOT_APPLICABLE")

    def test_r06_metric_choice_from_another_project_is_partial(self):
        result = assess(case("ML-2.3", [
            {"project_id": "A", "supports": ["C2"]},
            {"project_id": "B", "supports": ["C1"]},
        ], applicability={"C3": False}), load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "PARTIAL")

    def test_r10_conflict_that_changes_the_result_goes_to_a_person(self):
        result = assess(case("ML-2.1", [
            {"supports": ["C1", "C2"], "action": "обучил CatBoost"},
            {"supports": ["C3"], "conflict": True, "conflict_affects_requirement": True, "action": "кто выбрал метод"},
        ]), load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "PARTIAL")
        self.assertTrue(result["assessment"]["defer_to_human"])

    def test_r18_unknown_imbalance_blocks_full_support(self):
        result = assess(case("ML-2.3", [
            {"supports": ["C1", "C2"]},
        ], applicability={"C3": None}), load_json(DASHA))
        self.assertEqual(result["assessment"]["state"], "PARTIAL")
        self.assertFalse(result["assessment"]["defer_to_human"])


if __name__ == "__main__":
    unittest.main()
