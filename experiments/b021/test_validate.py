"""Проверки набора N02 и сравнения переходов без API."""
import hashlib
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
                 requirement=v["requirement_id"], state=v["state"], status="success",
                 defer=v["defer_to_human"], conflict_status=v["conflict_status"])
            for v in self.labels
        ])

    def test_release(self):
        tasks = pairs(self.data, self.rubric)
        self.assertEqual(len(tasks), 29)
        self.assertEqual(len(self.labels), 29)
        for cid, requirement in tasks:
            profile = read(self.data / (cid + ".json"))
            self.assertEqual(profile["profile"]["candidate_id"], cid)
            self.assertEqual(requirement, "ML-2.1")
            self.assertEqual(set(profile), {"profile", "documents"})
        details, summary = compare_variants(self.answers, self.labels)
        self.assertEqual(details.change.value_counts().to_dict(), {"сохранить": 8, "изменить": 12})
        self.assertEqual(summary.correct.sum(), 20)

    def test_only_one_source_changes_and_text_versions_match(self):
        def sources(cid):
            docs = read(self.data / (cid + ".json"))["documents"]
            for doc in docs:
                self.assertTrue(doc["document_id"].startswith(cid + "-"))
                text = doc["segments"][0]["text"]
                self.assertEqual(doc["text_version"], hashlib.sha256(text.encode()).hexdigest())
            return {doc["document_type"]: doc["segments"] for doc in docs}

        for v in self.labels:
            if v["variant_id"]:
                before = sources(v["baseline_id"])
                after = sources(v["candidate_id"])
                self.assertEqual(before.keys(), after.keys())
                self.assertEqual(sum(before[k] != after[k] for k in before), 1, v["variant_id"])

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
        self.assertEqual([v["state"] for v in group], ["SUPPORTED", "SUPPORTED", "PARTIAL", "PARTIAL"])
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
        self.assertEqual(texts[2][-1], "Обучил дерево решений и CatBoost, сравнил их по ROC-AUC на более позднем периоде.")
        self.assertEqual(texts[0][-1], texts[2][-1] + " По результатам сравнения остановился на CatBoost.")
        self.assertEqual(texts[3][:2], texts[0][:2])
        self.assertTrue(texts[3][-1].startswith(texts[2][-1] + " В другом учебном проекте"))
        self.assertFalse(group[3]["defer_to_human"])

    def test_budget_removes_only_the_classification_sentence(self):
        group = [v for v in self.labels if v["case_id"] == "N02-10"]
        self.assertEqual([v["state"] for v in group], ["SUPPORTED", "INSUFFICIENT", "PARTIAL"])
        self.assertEqual({v["baseline_id"] for v in group}, {"V26"})
        (cv, form), (same_cv, edited), (conflict, same_form) = [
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

        self.assertEqual(form["segments"], same_form["segments"])
        self.assertIn("в её выборе я не участвовал", conflict["segments"][0]["text"])
        self.assertEqual(group[2]["conflict_status"], "unresolved")
        self.assertTrue(group[2]["defer_to_human"])

    def test_expected_deferral_counts_as_correct_but_not_automatic(self):
        details, summary = compare_variants(self.answers, self.labels)
        self.assertTrue(details.correct.all())
        self.assertEqual(summary.decided.sum(), 19)
        self.assertFalse(details.loc[details.candidate == "V29", "decided"].item())
        for column, value, metric in [("defer", False, "defer_correct"),
                                      ("conflict_status", "resolved", "conflict_correct")]:
            answers = self.answers.copy()
            answers.loc[answers.candidate == "V29", column] = value
            details, _ = compare_variants(answers, self.labels)
            row = details.loc[details.candidate == "V29"].iloc[0]
            self.assertTrue(row.state_correct)
            self.assertFalse(row[metric])
            self.assertFalse(row.correct)

    def test_arbitr_authorship_is_explicit_only_in_supported_versions(self):
        for cid, phrase in [("V10", "Разработал подход"), ("V11", "Проверил на"),
                            ("V12", "Предложил метод")]:
            form = read(self.data / (cid + ".json"))["documents"][1]
            self.assertTrue(form["segments"][0]["text"].startswith(phrase))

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
        self.assertEqual(details.correct.sum(), 17)

    def test_missing_and_deferred_are_in_denominator(self):
        second = self.answers[self.answers.candidate != "V10"].assign(repeat=2)
        self.answers.loc[self.answers.candidate == "V01", "defer"] = True
        _, summary = compare_variants(pd.concat([self.answers, second]), self.labels)
        self.assertEqual(summary.groupby("repeat").decided.sum().to_dict(), {1: 16, 2: 17})
        self.assertEqual(summary.total.sum(), 40)

    def test_missing_edited_row_counts_only_within_planned_cases(self):
        answers = self.answers[self.answers.candidate != "V02"]
        details, summary = compare_variants(answers, self.labels)
        self.assertEqual(summary.total.sum(), 20)
        self.assertEqual(summary.correct.sum(), 19)
        self.assertEqual(details.loc[details.candidate == "V02", "status_after"].item(), "missing")
        selected = [v for v in self.labels if v["case_id"] == "N02-01"]
        _, summary = compare_variants(answers[answers.candidate.isin(["V01", "V03", "V04"])], selected)
        self.assertEqual(summary.total.sum(), 3)
