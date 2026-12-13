import json
import unittest
from copy import deepcopy
from tempfile import TemporaryDirectory
from pathlib import Path

from e03 import HERE, load, load_requirement, read, validate


class TestE03(unittest.TestCase):
    def setUp(self):
        self.path = HERE / "example.json"
        self.data = load(self.path)
        self.rules = self.data["pilot"]["requirements"]
        self.item = self.data["source"]["indicators"][0]
        self.conditions = self.rules[0]["criteria"]

    def test_one(self):
        r = load_requirement(self.path, "ZX-8.1")
        self.assertEqual(r["source"]["parent"]["competency_id"], "ZX-8")
        self.assertEqual(r["pilot"]["criteria"][0]["uid"], "ZX-8.1/C1")
        self.assertIsNone(r["pilot"]["target_level"])
        with self.assertRaises(KeyError):
            load_requirement(self.path, "ZX-8.2")

    def test_duplicate(self):
        self.rules.append(deepcopy(self.rules[0]))
        self.assertRaises(ValueError, validate, self.data)

    def test_missing(self):
        self.rules.clear()
        self.assertRaises(ValueError, validate, self.data)

    def test_wrong_owner(self):
        self.conditions[0]["requirement_id"] = "ZX-8.2"
        self.assertRaises(ValueError, validate, self.data)

    def test_duplicate_condition(self):
        self.conditions.append(deepcopy(self.conditions[0]))
        self.assertRaises(ValueError, validate, self.data)

    def test_parent(self):
        self.item["competency_id"] = "ZX-9"
        self.assertRaises(ValueError, validate, self.data)

    def test_layers(self):
        self.item["pilot_threshold"] = "demo"
        self.assertRaises(ValueError, validate, self.data)

    def test_address(self):
        self.item["indicator"]["address"] = "G0"
        self.assertRaises(ValueError, validate, self.data)

    def test_duplicate_json_keys(self):
        self.assertRaises(ValueError, read, b'{"a":1,"a":2}')

    def test_checksum(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "bundle.json").write_text(json.dumps(self.data))
            (directory / "sha256.txt").write_text("0"*64)
            self.assertRaisesRegex(ValueError, "checksum", load, directory)


if __name__ == "__main__":
    unittest.main()
