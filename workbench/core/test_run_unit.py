"""Meaningful contract/error/known-answer checks; no new circuit runs."""
import copy
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("run_unit", Path(__file__).with_name("run_unit.py"))
unit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(unit)


def request():
    return dict(schema_version=1, backend="analytic", algorithm="MC", budget=200, seed=42,
                model=dict(kind="standard_normal_first_coordinate", dimension=3,
                           threshold=1., failure_direction="greater"), algo_params=dict(batch_size=20))


class ContractTests(unittest.TestCase):
    def test_shared_task_settings_and_exact_answer(self):
        value = unit.validate_request(request())
        self.assertEqual(value["model"]["threshold"], 1.)
        self.assertEqual(value["model"]["dimension"], 3)
        self.assertEqual(value["timeout_seconds"], 120)

    def test_bad_budget_seed_and_shape_are_rejected(self):
        for key, bad in [("budget", True), ("budget", 0), ("seed", -1), ("seed", True)]:
            value = request()
            value[key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                unit.validate_request(value)

    def test_nonfinite_threshold_and_unknown_fields_are_rejected(self):
        for bad in [float("nan"), float("inf"), True]:
            value = request()
            value["model"]["threshold"] = bad
            with self.assertRaises(ValueError):
                unit.validate_request(value)
        value = request()
        value["algo_params"]["unknown_magic"] = 1
        with self.assertRaises(ValueError):
            unit.validate_request(value)

    def test_unsupported_circuit_and_multicondition_are_explicit(self):
        for field, bad in [("backend", "xyce"), ("algorithm", "BIBD")]:
            value = request()
            value[field] = bad
            with self.assertRaises(ValueError):
                unit.validate_request(value)

    def test_invalid_json_still_has_feedback_and_final_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "bad.json"
            source.write_text('{"broken":')
            result = unit.run_request(source, root / "output", root / "missing_backend")
            self.assertEqual(result["overall"], "fail")
            self.assertTrue((root / "output/feedback.json").is_file())
            self.assertEqual(unit.read_json(root / "output/state.json")["state"], "finished")

    def test_nonfinite_json_rejected_before_backend(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "bad.json"
            source.write_text('{"number": NaN}')
            result = unit.run_request(source, root / "output", root / "missing_backend")
            self.assertEqual(result["overall"], "fail")
            self.assertFalse((root / "output/backend").exists())

    def test_interrupt_generates_feedback_and_cleans_child(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "request.json"
            source.write_text(json.dumps(request()))
            class Child:
                pid = 123456789
                returncode = None
                waits = 0
                def poll(self):
                    return None if self.waits < 2 else 0
                def wait(self, timeout=None):
                    self.waits += 1
                    if self.waits == 1:
                        raise KeyboardInterrupt()
                    self.returncode = -9
                    return -9
            identity = dict(root="test", git_revision="a"*40, tracked_files_modified=False)
            with patch.object(unit, "_backend_identity", return_value=identity), \
                    patch.object(unit.subprocess, "Popen", return_value=Child()), \
                    patch.object(unit.os, "killpg") as kill_group:
                result = unit.run_request(source, root / "output", root)
            self.assertEqual(result["overall"], "fail")
            self.assertTrue(any(c["id"] == "execution.interrupted" for c in result["checks"]))
            self.assertEqual(kill_group.call_count, 1)
            self.assertEqual(unit.read_json(root / "output/state.json")["state"], "finished")


class ResultTests(unittest.TestCase):
    def result(self, samples=200, probability=.16, status="ok"):
        return dict(samples_used=samples, charged_calls=200, failure_probability=probability,
                    standard_error=.02, status=status)

    def make_records(self, root, invalid=False, count=200):
        folder = root / "sim/00000_mc"
        folder.mkdir(parents=True)
        with (folder / "samples.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["sample_id", "status", "value", "error"])
            for index in range(count):
                writer.writerow([index, "simulator_error" if invalid else "ok", "NaN" if invalid else 1.1, "bad" if invalid else ""])

    def test_zero_formal_samples_never_promotes_backend_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_records(root, invalid=True)
            checks, metrics = unit.assess_backend(request(), root, self.result(0, 0, "simulator_failure"))
            self.assertEqual(unit._overall(checks), "fail")
            self.assertIsNone(metrics["failure_probability"])

    def test_one_sample_standard_error_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_records(root, count=1)
            checks, metrics = unit.assess_backend(request(), root, self.result(1, 0))
            self.assertIsNone(metrics["standard_error"])
            self.assertTrue(any(c["id"] == "estimate.standard_error" for c in checks))

    def test_budget_overrun_flagged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_records(root)
            result = self.result()
            result["charged_calls"] = 201
            checks, _ = unit.assess_backend(request(), root, result)
            self.assertEqual(next(c for c in checks if c["id"] == "budget.charged")["status"], "fail")

    def test_mathematical_answer_checks_and_density_is_not_invented(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_records(root)
            value = request()
            value["algorithm"] = "AIS"
            checks, metrics = unit.assess_backend(value, root, self.result())
            self.assertAlmostEqual(metrics["exact_probability"], .15865525393145707)
            self.assertEqual(next(c for c in checks if c["id"] == "evidence.importance_density")["status"], "missing_evidence")
            self.assertEqual(next(c for c in checks if c["id"] == "evidence.physical")["status"], "not_applicable")

    def test_nonfinite_observation_fails_even_with_ok_status(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_records(root, invalid=True)
            checks, metrics = unit.assess_backend(request(), root, self.result())
            self.assertIsNone(metrics["failure_probability"])
            self.assertEqual(unit._overall(checks), "fail")

    def test_summary_claiming_unrecorded_samples_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_records(root, count=1)
            checks, metrics = unit.assess_backend(request(), root, self.result(200, .16))
            self.assertIsNone(metrics["failure_probability"])
            self.assertEqual(next(c for c in checks if c["id"] == "estimate.formal_samples")["status"], "fail")


if __name__ == "__main__":
    unittest.main()
