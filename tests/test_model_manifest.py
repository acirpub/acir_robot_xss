import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "src" / "models_manifest.json"


class ModelManifestTests(unittest.TestCase):
    def test_manifest_groups_all_files_from_src_root(self):
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 1)
        self.assertGreater(len(data["models"]), 0)
        model_ids = set()
        paths = set()
        total = 0
        for model in data["models"]:
            self.assertNotIn(model["id"], model_ids)
            model_ids.add(model["id"])
            self.assertTrue(model["capability"])
            self.assertTrue(model["role"])
            self.assertIs(type(model["required"]), bool)
            self.assertGreater(len(model["files"]), 0)
            for entry in model["files"]:
                self.assertTrue(entry["path"].startswith(("capabilities/", "intelligence/")))
                self.assertNotIn(entry["path"], paths)
                paths.add(entry["path"])
                path = (MANIFEST.parent / entry["path"]).resolve()
                self.assertTrue(path.is_relative_to(MANIFEST.parent.resolve()))
                self.assertTrue(path.is_file(), entry["path"])
                self.assertEqual(path.stat().st_size, entry["size"])
                self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
                total += 1
        self.assertEqual(total, 38)

    def test_old_capability_level_manifest_was_removed(self):
        self.assertFalse((ROOT / "src" / "capabilities" / "models_manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
