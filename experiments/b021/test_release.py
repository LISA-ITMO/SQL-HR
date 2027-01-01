import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import batch
import metrics


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.rubric = self.data / "external.json"
        self.rubric.write_bytes(batch.RUBRIC.read_bytes())
        self.settings = batch.Settings(data=self.data, rubric=self.rubric, output=self.data / "out")
        rubric = batch.read(self.rubric)
        digest = hashlib.sha256(self.rubric.read_bytes()).hexdigest()
        self.requirements = {
            r["requirement_id"]: dict(d01_sha256=digest, pilot=dict(rubric_version=rubric["rubric_version"]))
            for r in rubric["requirements"]
        }
        ids = [f"P{i:03}" for i in range(1, 13)]
        self.files = {"first_12.json": ids, "pairs_48.json": [
            dict(candidate_id=i, requirement_id=r) for i in ids for r in self.requirements
        ], "requirements.json": self.requirements}
        self.publish()

    def publish(self):
        files = {}
        for name, value in self.files.items():
            raw = json.dumps(value).encode()
            (self.data / name).write_bytes(raw)
            files[name] = hashlib.sha256(raw).hexdigest()
        (self.data / "manifest.json").write_text(json.dumps(dict(files=files, edition_id="test")))

    def test_matching_release(self):
        self.assertEqual(len(batch.select_tasks(self.settings)), 48)
        self.assertEqual(len(batch.pairs(*batch.dataset_paths("synthetic"))), 20)

    def pilot68(self):
        ids = [f"P{i:03}" for i in range(1, 18)]
        del self.files["first_12.json"], self.files["pairs_48.json"]
        self.files["profiles.json"] = ids
        self.files["pairs_68.json"] = [
            dict(candidate_id=i, requirement_id=r) for i in ids for r in self.requirements
        ]
        for i in ids:
            self.files[f"{i}.json"] = {"profile": {"candidate_id": i}}
        self.publish()

    def test_pilot68_without_model_labels(self):
        self.pilot68()
        tasks = batch.select_tasks(self.settings)
        self.assertEqual(len(tasks), 68)
        self.assertEqual(len(batch.select_tasks(self.settings, candidates=["P017"])), 4)
        self.assertFalse((self.data / "expected.json").exists())

    def test_pilot68_rejects_duplicate_pair(self):
        self.pilot68()
        rows = self.files["pairs_68.json"]
        rows[-1] = rows[0]
        self.publish()
        with self.assertRaises(ValueError):
            batch.select_tasks(self.settings, limit=1)

    def test_pilot68_rejects_missing_profile(self):
        self.pilot68()
        del self.files["P017.json"]
        self.publish()
        with self.assertRaises(ValueError):
            batch.select_tasks(self.settings)

    def test_consensus_bound_to_release_and_complete(self):
        self.pilot68()
        csv = self.data / "consensus.csv"
        header = "candidate_id;requirement_id;state;edition_id\n"
        rows = [f"{i};{r};PARTIAL;test\n" for i, r in batch.pairs(self.data, self.rubric)]
        csv.write_text(header + "".join(rows))
        self.assertEqual(len(metrics.references(self.data, [csv])["consensus"]), 68)
        for bad in (rows[:-1], [rows[1], *rows[1:]],
                    [rows[0].replace("P001", "P099"), *rows[1:]],
                    [rows[0].replace("PARTIAL", ""), *rows[1:]],
                    [rows[0].replace("test", "other"), *rows[1:]]):
            csv.write_text(header + "".join(bad))
            with self.assertRaises(ValueError):
                metrics.references(self.data, [csv])

    def test_one_mismatched_requirement_even_with_limit(self):
        self.requirements["ML-2.3"]["d01_sha256"] = "0" * 64
        self.publish()
        with self.assertRaisesRegex(ValueError, "ML-2.3"):
            batch.select_tasks(self.settings, limit=1)

    def test_version_mismatch(self):
        self.requirements["ML-2.1"]["pilot"]["rubric_version"] = "0.1"
        self.publish()
        with self.assertRaisesRegex(ValueError, "ML-2.1"):
            batch.select_tasks(self.settings)

    def test_default_matches_approved_rubric(self):
        approved = batch.ROOT.parents[1] / "docs/track-b/paper_02.1/method/rubric/criteria.json"
        self.assertEqual(batch.RUBRIC.read_bytes(), approved.read_bytes())

    def test_missing_hash(self):
        del self.requirements["BD-2.1"]["d01_sha256"]
        self.publish()
        with self.assertRaisesRegex(ValueError, "BD-2.1"):
            batch.select_tasks(self.settings)

    def test_rubric_changed_after_planning(self):
        tasks = batch.select_tasks(self.settings)
        self.rubric.write_bytes(self.rubric.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            batch.run(tasks, ["test/model"], enabled=False, settings=self.settings)
        self.assertFalse(self.settings.output.exists())
