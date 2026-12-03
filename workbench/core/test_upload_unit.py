import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("upload_unit", Path(__file__).with_name("upload_unit.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class UploadTests(unittest.TestCase):
    def config(self):
        return dict(budget=4, batch_size=4, threshold_mv=327.65, relative_std=.05,
                    circuit=dict(cell_type="SRAM_6T_CELL", array=[1, 1, False]), seed=0)

    def test_bad_syntax_and_missing_entry_rejected(self):
        for raw in (b"def broken(\n", b"print('no entry')", b"", b"a" * (48*1024+1)):
            with self.subTest(raw=raw[:20]), self.assertRaises((ValueError, SyntaxError)):
                module.check_source(raw)

    def test_source_not_executed_in_parent(self):
        source = b"raise RuntimeError('do not execute')\ndef sample_batch(request):\n return {}\n"
        self.assertEqual(len(module.check_source(source)), 64)

    def test_budget_never_silently_clamped(self):
        for bad in (True, 0, 5):
            raw = self.config()
            raw["budget"] = bad
            with self.assertRaises(ValueError):
                module.bind_source(raw, "a"*64)

    def test_physical_fields_unchanged_and_input_not_mutated(self):
        raw = self.config()
        frozen = json.loads(json.dumps(raw))
        bound = module.bind_source(raw, "a"*64)
        self.assertEqual(raw, frozen)
        self.assertEqual({k: v for k, v in bound.items() if k != "research"}, frozen)
        self.assertEqual(bound["research"]["estimator"]["algorithm"], "upload")

    def test_mismatched_research_budget_rejected(self):
        raw = self.config()
        raw["research"] = dict(budget_unit="algorithm_draws", max_algorithm_draws=9)
        with self.assertRaises(ValueError):
            module.bind_source(raw, "a"*64)

    def test_overlap_with_inputs_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with self.assertRaises(ValueError):
                module._reject_overlap(root / "source.py", root / "config.json", root / "output")

    def test_bad_source_still_generates_feedback_without_backend(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "inputs").mkdir()
            source = root / "inputs/source.py"
            source.write_text("def invalid(\n")
            config = root / "inputs/config.json"
            config.write_text(json.dumps(self.config()))
            output = root / "results"
            report = module.run_upload(source, config, output)
            self.assertEqual(report["overall"], "fail")
            self.assertTrue((output / "feedback.json").is_file())
            self.assertEqual((output / "submitted-algorithm.py").read_bytes(), source.read_bytes())
            self.assertEqual((output / "config.original.json").read_bytes(), config.read_bytes())
            self.assertFalse((output / "run").exists())

    def test_bad_budget_feedback_without_backend(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "inputs").mkdir()
            source = root / "inputs/source.py"
            source.write_text("def sample_batch(request):\n return {}\n")
            config = root / "inputs/config.json"
            raw = self.config()
            raw["budget"] = 999
            config.write_text(json.dumps(raw))
            output = root / "results"
            report = module.run_upload(source, config, output)
            self.assertEqual(report["overall"], "fail")
            self.assertFalse((output / "run.pid").exists())


if __name__ == "__main__":
    unittest.main()
