import importlib.util
import importlib
from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np

spec = importlib.util.spec_from_file_location("center_probe", Path(__file__).with_name("hscs_verified_center_probe.py"))
probe = importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)


class FakeBudgetStop(RuntimeError):
    pass


class NativeFixture:
    """A recorder fixture to prove accounting and observed-label use."""
    def __init__(self, center=.5, remaining=5, initial_value=2.):
        self.center = center
        self.phase = "failure_region_search"
        self.submitted_samples = 10
        self.remaining = remaining
        self.x_samples = np.array([[2., 0.]])
        self.y_samples = np.array([[initial_value]])
        self.calls = []

    def find_min_norm(self):
        return np.array([[self.center, 0.]]), 5

    def indicator(self, values):
        return np.asarray(values) > 1

    def _simulate(self, samples):
        if len(samples) > self.remaining:
            raise FakeBudgetStop("no remaining budget")
        self.submitted_samples += len(samples)
        self.remaining -= len(samples)
        self.calls.append((self.phase, samples.copy()))
        return samples[:, :1]


class CandidateTests(unittest.TestCase):
    def candidate(self, **kwargs):
        created = []
        candidate = probe.make_verified_class(NativeFixture, created)(**kwargs)
        self.assertEqual(created, [candidate])
        return candidate

    def test_nonfailed_center_falls_back_to_observed_failed_point_and_is_charged(self):
        algorithm = self.candidate(center=.5)
        center, spend = algorithm.find_min_norm()
        np.testing.assert_array_equal(center, [[2., 0.]])
        self.assertEqual(algorithm.submitted_samples, 11)
        self.assertEqual(spend, 6)
        self.assertEqual(algorithm.calls[0][0], "center_verification")
        self.assertEqual(algorithm.center_verification_records[0]["fallback_indices"], [0])
        self.assertEqual(algorithm.phase, "failure_region_search")

    def test_failed_center_stays_but_still_pays_for_verification(self):
        algorithm = self.candidate(center=1.5)
        center, spend = algorithm.find_min_norm()
        self.assertEqual(center[0, 0], 1.5)
        self.assertEqual(spend, 6)
        self.assertEqual(algorithm.submitted_samples, 11)
        self.assertEqual(algorithm.center_verification_records[0]["fallback_indices"], [])

    def test_no_budget_stops_before_free_verification_or_fallback(self):
        algorithm = self.candidate(center=.5, remaining=0)
        with self.assertRaises(FakeBudgetStop):
            algorithm.find_min_norm()
        self.assertEqual(algorithm.submitted_samples, 10)
        self.assertEqual(algorithm.calls, [])
        self.assertEqual(algorithm.center_verification_records[0]["status"], "verification_not_completed")
        self.assertNotIn("returned_centers", algorithm.center_verification_records[0])

    def test_cannot_fall_back_to_an_initial_point_not_observed_failed(self):
        algorithm = self.candidate(center=.5, initial_value=.2)
        with self.assertRaisesRegex(ValueError, "already observed failed"):
            algorithm.find_min_norm()
        self.assertEqual(algorithm.submitted_samples, 11)

    def test_uses_observed_response_not_free_mathematical_predicate(self):
        algorithm = self.candidate(center=1.5)
        def measured_differently(samples):
            algorithm.submitted_samples += len(samples)
            return np.zeros((len(samples), 1))
        algorithm._simulate = measured_differently
        center, _ = algorithm.find_min_norm()
        self.assertEqual(center[0, 0], 2.)
        self.assertEqual(algorithm.center_verification_records[0]["center_failed"], [False])

    def test_auditor_import_injection_preserves_native_explicit_super_binding(self):
        module = importlib.import_module("yield_estimation.model_lib.HSCS")
        native = module.HSCS
        created = []
        candidate = probe.make_verified_class(native, created)
        def importing_run():
            from yield_estimation.model_lib.HSCS import HSCS
            return HSCS
        supplied = probe.call_auditor_with_candidate(SimpleNamespace(one_run=importing_run), candidate)
        self.assertIs(supplied, candidate)
        self.assertIs(module.HSCS, native)
        from yield_estimation.tool.Distribution.normal_v1 import norm_dist
        instance = supplied(norm_dist(np.zeros(18), np.eye(18)), None, np.zeros(18), 18,
                            initialization_bounds=np.vstack([3*np.ones(18), -3*np.ones(18)]),
                            search_origin="nominal", IS_bound_on=False)
        self.assertIsInstance(instance, native)
        self.assertIs(module.HSCS, native)


if __name__ == "__main__":
    unittest.main()
