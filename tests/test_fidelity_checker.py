"""Offline tests: python -m unittest discover -s tests -v"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fidelity_checker.cli import ManifestError, load_manifest, run
from fidelity_checker.core import colour_name, delta_e, score_pair

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"


class SampleDecisionsTest(unittest.TestCase):
    """Pass/flag decisions must be correct on the included sample set."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.report = run(SAMPLES / "manifest.json", cls.tmp.name)
        cls.by_id = {p["id"]: p for p in cls.report["pairs"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_same_product_different_pose_passes(self):
        self.assertEqual(self.by_id["same_pose_change"]["verdict"], "pass")

    def test_wrong_colour_flagged(self):
        self.assertEqual(self.by_id["wrong_colour"]["verdict"], "flag")

    def test_wrong_pattern_flagged(self):
        self.assertEqual(self.by_id["wrong_pattern"]["verdict"], "flag")

    def test_extra_part_flagged(self):
        self.assertEqual(self.by_id["extra_part"]["verdict"], "flag")

    def test_no_false_pass_on_sample_set(self):
        for pair in self.report["pairs"]:
            self.assertTrue(pair["correct"], pair)

    def test_sub_scores_present_and_in_range(self):
        for pair in self.report["pairs"]:
            self.assertEqual(
                set(pair["sub_scores"]),
                {"dominant_colour", "pattern_texture", "shape_proportion"})
            for value in [pair["score"], *pair["sub_scores"].values()]:
                self.assertGreaterEqual(value, 0)
                self.assertLessEqual(value, 100)
            self.assertTrue(pair["notes"])

    def test_wrong_colour_note_names_the_shift(self):
        notes = " ".join(self.by_id["wrong_colour"]["notes"])
        self.assertIn("blue -> red", notes)

    def test_diff_images_written(self):
        for pair in self.report["pairs"]:
            diff = Path(self.tmp.name) / pair["diff_image"]
            self.assertTrue(diff.is_file() and diff.stat().st_size > 1000)

    def test_report_files_written(self):
        for name in ("report.json", "report.csv", "summary.txt"):
            self.assertTrue((Path(self.tmp.name) / name).is_file())


class ManifestTest(unittest.TestCase):
    def _write(self, text, suffix=".json"):
        tmp = tempfile.NamedTemporaryFile(
            "w", suffix=suffix, delete=False, encoding="utf-8")
        tmp.write(text)
        tmp.close()
        self.addCleanup(Path(tmp.name).unlink)
        return tmp.name

    def test_csv_manifest_loads(self):
        pairs = load_manifest(SAMPLES / "manifest.csv")
        self.assertEqual(len(pairs), 4)
        self.assertEqual(pairs[0]["expected"], "pass")

    def test_malformed_json_clear_error(self):
        with self.assertRaises(ManifestError) as ctx:
            load_manifest(self._write("{not json"))
        self.assertIn("not valid JSON", str(ctx.exception))

    def test_missing_frame_field_clear_error(self):
        path = self._write(json.dumps([{"id": "x", "reference": "a.png"}]))
        with self.assertRaises(ManifestError) as ctx:
            load_manifest(path)
        self.assertIn("row 1", str(ctx.exception))
        self.assertIn("frame", str(ctx.exception))

    def test_empty_manifest_clear_error(self):
        with self.assertRaises(ManifestError):
            load_manifest(self._write("[]"))

    def test_missing_image_clear_error(self):
        path = self._write(json.dumps(
            [{"id": "x", "reference": "nope.png", "frame": "also-nope.png"}]))
        with tempfile.TemporaryDirectory() as out:
            with self.assertRaises(ManifestError) as ctx:
                run(path, out)
        self.assertIn("not found", str(ctx.exception))

    def test_bad_expected_value_clear_error(self):
        path = self._write(json.dumps([{
            "reference": "a.png", "frame": "b.png", "expected": "maybe"}]))
        with self.assertRaises(ManifestError):
            load_manifest(path)


class ScoringTest(unittest.TestCase):
    def test_identical_image_scores_high(self):
        result, _, _ = score_pair(SAMPLES / "reference.png",
                                  SAMPLES / "reference.png", "identical")
        self.assertEqual(result.verdict, "pass")
        self.assertGreater(result.score, 95)

    def test_threshold_is_configurable(self):
        # the pose-change pair scores in the 80s: pass at 70, flag at 95
        result, _, _ = score_pair(SAMPLES / "reference.png",
                                  SAMPLES / "same_pose_change.png",
                                  "pose", threshold=95)
        self.assertEqual(result.verdict, "flag")

    def test_colour_helpers(self):
        self.assertEqual(colour_name((30, 80, 220)), "blue")
        self.assertEqual(colour_name((0, 150, 150)), "teal")
        self.assertLess(delta_e((40, 80, 220), (50, 90, 210)), 15)
        self.assertGreater(delta_e((40, 80, 220), (220, 40, 40)), 50)


if __name__ == "__main__":
    unittest.main()
