"""Проверки набора N02 и сравнения переходов без API."""
import unittest

import pandas as pd

from batch import dataset_paths, pairs, read
from metrics import compare_variants


class ValidateTest(unittest.TestCase):
    def setUp(self):
        self.data, self.rubric = dataset_paths("validate")
        self.labels = read(self.data / "expected.json")
        self.answers = pd.DataFrame([
            dict(model="test/model", method="B4", repeat=1, candidate=v["candidate_id"],
                 requirement=v["requirement_id"], state=v["state"], status="success", defer=False)
            for v in self.labels
        ])

    def test_release(self):
        tasks = pairs(self.data, self.rubric)
        self.assertEqual(len(tasks), 15)
        self.assertEqual(len(self.labels), 15)
        for cid, requirement in tasks:
            profile = read(self.data / (cid + ".json"))
            self.assertEqual(profile["profile"]["candidate_id"], cid)
            self.assertEqual(requirement, "ML-2.1")
            self.assertEqual(set(profile), {"profile", "documents"})
        details, summary = compare_variants(self.answers, self.labels)
        self.assertEqual(details.change.value_counts().to_dict(), {"сохранить": 6, "изменить": 4})
        self.assertEqual(summary.correct.sum(), 10)

    def test_skills_intent_and_participation(self):
        group = [v for v in self.labels if v["case_id"] == "N02-06"]
        self.assertEqual([v["state"] for v in group], ["INSUFFICIENT", "INSUFFICIENT", "PARTIAL"])
        self.assertEqual({v["baseline_id"] for v in group}, {"V13"})
        texts = []
        for v in group:
            docs = read(self.data / (v["candidate_id"] + ".json"))["documents"]
            self.assertEqual(len(docs), 1)
            texts.append(docs[0]["segments"][0]["text"])
        self.assertTrue(texts[1].startswith(texts[0] + " Планирую"))
        self.assertTrue(texts[2].startswith(texts[0] + " Участвовал"))

    def test_same_wrong_class_does_not_count(self):
        self.answers.loc[self.answers.candidate.isin(["V01", "V02"]), "state"] = "INSUFFICIENT"
        details, _ = compare_variants(self.answers, self.labels)
        self.assertEqual(details.correct.sum(), 7)

    def test_missing_and_deferred_are_in_denominator(self):
        self.answers.loc[self.answers.candidate == "V01", "defer"] = True
        second = self.answers[self.answers.candidate != "V10"].assign(repeat=2, defer=False)
        _, summary = compare_variants(pd.concat([self.answers, second]), self.labels)
        self.assertEqual(summary.groupby("repeat").decided.sum().to_dict(), {1: 7, 2: 8})
        self.assertEqual(summary.total.sum(), 20)

    def test_missing_edited_row_counts_only_within_planned_cases(self):
        answers = self.answers[self.answers.candidate != "V02"]
        details, summary = compare_variants(answers, self.labels)
        self.assertEqual(summary.total.sum(), 10)
        self.assertEqual(summary.correct.sum(), 9)
        self.assertEqual(details.loc[details.candidate == "V02", "status_after"].item(), "missing")
        selected = [v for v in self.labels if v["case_id"] == "N02-01"]
        _, summary = compare_variants(answers[answers.candidate.isin(["V01", "V03", "V04"])], selected)
        self.assertEqual(summary.total.sum(), 3)
