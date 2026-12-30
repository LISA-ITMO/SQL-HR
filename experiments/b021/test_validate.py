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
        self.assertEqual(len(tasks), 27)
        self.assertEqual(len(self.labels), 27)
        for cid, requirement in tasks:
            profile = read(self.data / (cid + ".json"))
            self.assertEqual(profile["profile"]["candidate_id"], cid)
            self.assertEqual(requirement, "ML-2.1")
            self.assertEqual(set(profile), {"profile", "documents"})
        details, summary = compare_variants(self.answers, self.labels)
        self.assertEqual(details.change.value_counts().to_dict(), {"сохранить": 8, "изменить": 10})
        self.assertEqual(summary.correct.sum(), 18)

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

    def test_mnist_edits_keep_cv_and_change_only_application(self):
        group = [v for v in self.labels if v["case_id"] == "N02-07"]
        self.assertEqual([v["state"] for v in group], ["PARTIAL", "INSUFFICIENT", "INSUFFICIENT"])
        self.assertEqual({v["baseline_id"] for v in group}, {"V16"})
        docs = [read(self.data / (v["candidate_id"] + ".json"))["documents"] for v in group]
        for cv, form in docs:
            self.assertEqual(cv["document_type"], "cv")
            self.assertEqual(form["document_type"], "application_form")
            self.assertEqual(cv["segments"], docs[0][0]["segments"])
            self.assertEqual(cv["text_version"], docs[0][0]["text_version"])
        before, removed, planned = [form["segments"][0]["text"] for _, form in docs]
        self.assertIn("ML/MNIST", before)
        self.assertNotIn("CNN", removed)
        self.assertTrue(planned.startswith("Планирую"))
        self.assertIn("CNN", planned)

    def test_bot_variants_extend_one_cv_sentence_at_a_time(self):
        group = [v for v in self.labels if v["case_id"] == "N02-08"]
        self.assertEqual([v["state"] for v in group],
                         ["INSUFFICIENT", "INSUFFICIENT", "PARTIAL", "SUPPORTED"])
        self.assertEqual({v["baseline_id"] for v in group}, {"V19"})
        docs = [read(self.data / (v["candidate_id"] + ".json"))["documents"] for v in group]
        base = docs[0][0]["segments"][0]["text"]
        for (cv, form), marker in zip(docs[1:], ["планирую", "я обучил", "я выбрал"]):
            self.assertEqual(form["segments"], docs[0][1]["segments"])
            text = cv["segments"][0]["text"]
            self.assertTrue(text.startswith(base + " "))
            self.assertIn(marker, text[len(base):])
            self.assertEqual(text[len(base):].count("."), 1)

    def test_feed_uses_explicit_selection_as_the_teaching_baseline(self):
        group = [v for v in self.labels if v["case_id"] == "N02-09"]
        self.assertEqual([v["state"] for v in group], ["SUPPORTED", "SUPPORTED", "PARTIAL"])
        self.assertEqual({v["baseline_id"] for v in group}, {"V23"})
        texts = []
        for v in group:
            docs = read(self.data / (v["candidate_id"] + ".json"))["documents"]
            self.assertEqual(len(docs), 1)
            texts.append(docs[0]["segments"][0]["text"].splitlines())
        self.assertEqual(texts[0][:2], texts[1][:2])
        self.assertEqual(texts[0][:2], texts[2][:2])
        self.assertIn("остановился на CatBoost", texts[0][-1])
        self.assertIn("оставил CatBoost", texts[1][-1])
        self.assertIn("По заданию руководителя", texts[2][-1])

    def test_budget_removes_only_the_classification_sentence(self):
        group = [v for v in self.labels if v["case_id"] == "N02-10"]
        self.assertEqual([v["state"] for v in group], ["SUPPORTED", "INSUFFICIENT"])
        self.assertEqual({v["baseline_id"] for v in group}, {"V26"})
        (cv, form), (same_cv, edited) = [
            read(self.data / (v["candidate_id"] + ".json"))["documents"] for v in group
        ]
        self.assertEqual(cv["segments"], same_cv["segments"])
        self.assertEqual(cv["text_version"], same_cv["text_version"])
        before = form["segments"][0]["text"]
        after = edited["segments"][0]["text"]
        prefix, sentence = before.split(". Для автоматического определения категории расхода ")
        fragment, suffix = sentence.split(". Python, FastAPI")
        self.assertIn("остановился на логистической регрессии", fragment)
        self.assertEqual(after, prefix + "; Python, FastAPI" + suffix)

    def test_all_nine_transitions_have_a_baseline_in_the_same_case(self):
        labels = {row["candidate_id"]: row for row in self.labels}
        transitions = set()
        for row in self.labels:
            base = labels[row["baseline_id"]]
            self.assertIsNone(base["variant_id"])
            self.assertEqual(base["case_id"], row["case_id"])
            if row["variant_id"]:
                transitions.add((base["state"], row["state"]))
        states = {"SUPPORTED", "PARTIAL", "INSUFFICIENT"}
        self.assertEqual(transitions, {(a, b) for a in states for b in states})

    def test_same_wrong_class_does_not_count(self):
        self.answers.loc[self.answers.candidate.isin(["V01", "V02"]), "state"] = "INSUFFICIENT"
        details, _ = compare_variants(self.answers, self.labels)
        self.assertEqual(details.correct.sum(), 15)

    def test_missing_and_deferred_are_in_denominator(self):
        self.answers.loc[self.answers.candidate == "V01", "defer"] = True
        second = self.answers[self.answers.candidate != "V10"].assign(repeat=2, defer=False)
        _, summary = compare_variants(pd.concat([self.answers, second]), self.labels)
        self.assertEqual(summary.groupby("repeat").decided.sum().to_dict(), {1: 15, 2: 16})
        self.assertEqual(summary.total.sum(), 36)

    def test_missing_edited_row_counts_only_within_planned_cases(self):
        answers = self.answers[self.answers.candidate != "V02"]
        details, summary = compare_variants(answers, self.labels)
        self.assertEqual(summary.total.sum(), 18)
        self.assertEqual(summary.correct.sum(), 17)
        self.assertEqual(details.loc[details.candidate == "V02", "status_after"].item(), "missing")
        selected = [v for v in self.labels if v["case_id"] == "N02-01"]
        _, summary = compare_variants(answers[answers.candidate.isin(["V01", "V03", "V04"])], selected)
        self.assertEqual(summary.total.sum(), 3)
