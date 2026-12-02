import importlib.util
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np

spec = importlib.util.spec_from_file_location("hscs_audit", Path(__file__).with_name("hscs_audit.py"))
audit = importlib.util.module_from_spec(spec);spec.loader.exec_module(audit)


class DensityTests(unittest.TestCase):
    def test_independent_standard_normal_density(self):
        snapshot = dict(means=[[0., 0.]], variances=[[1., 1.]], weights=[1.], target_fraction=0.)
        actual = audit.diagonal_log_density(np.array([[0., 0.], [1., 2.]]), snapshot)
        np.testing.assert_allclose(actual, [-math.log(2*math.pi), -math.log(2*math.pi)-2.5], atol=1e-14)

    def test_target_mixture_uses_full_vector_density(self):
        snapshot = dict(means=[[2., 0.]], variances=[[1., 1.]], weights=[1.], target_fraction=.5)
        actual = audit.diagonal_log_density(np.array([[0., 0.]]), snapshot)[0]
        expected = np.logaddexp(-math.log(2*math.pi)-math.log(2), -math.log(2*math.pi)-2-math.log(2))
        self.assertAlmostEqual(actual, expected)

    def test_hscs_native_nominal_ratio_changes_effective_target_mass(self):
        meanings = audit.proposal_semantics()
        self.assertEqual([row["effective_exact_target_fraction"] for row in meanings], [0., .1, .55])

    def test_invalid_probability_weights_are_rejected(self):
        with self.assertRaises(ValueError):
            audit.diagonal_log_density([[0.]], dict(means=[[0.]], variances=[[1.]], weights=[.8], target_fraction=0.))


class NativeGeometryTests(unittest.TestCase):
    def algorithm(self):
        from yield_estimation.model_lib.HSCS import HSCS
        from yield_estimation.tool.Distribution.normal_v1 import norm_dist
        return HSCS(norm_dist(np.zeros(18), np.eye(18)), None, np.zeros(18), 18,
                    initialization_bounds=np.vstack([3*np.ones(18), -3*np.ones(18)]),
                    search_origin="nominal", IS_bound_on=False)

    def test_directed_native_sampler_is_neighbourhood_not_exact_sphere(self):
        algorithm = self.algorithm()
        direction = np.zeros(18);direction[0]=1.
        sample = algorithm.sample_on_sphere(50, 18, 2., 1, np.zeros(18), direction, True)
        radii = np.linalg.norm(sample, axis=1)
        self.assertGreater(np.ptp(radii), .01)
        self.assertTrue(np.all(sample >= -3) and np.all(sample <= 3))

    def test_nominal_component_does_not_gain_target_variance_automatically(self):
        algorithm = self.algorithm()
        proposal = algorithm._construct_mixture_norm(np.ones((1,18)), np.ones(1), .1, 1e-5)
        self.assertAlmostEqual(float(proposal.model.var[0,0,0]), 1e-5, places=10)
        self.assertAlmostEqual(float(proposal.model.pi[0,0,0]), .1)

    def test_fixed_equal_batches_original_denominator(self):
        algorithm = self.algorithm()
        self.assertAlmostEqual(algorithm._calculate_fail_rate(.3, [.1, .2]), .2)

    def test_native_raw_geometry_changes_relative_order_under_unequal_scales(self):
        probe = audit.coordinate_probe()
        self.assertTrue(probe["ordering_changes"])
        self.assertEqual(probe["standardized_closest_index"], 0)
        self.assertEqual(probe["native_closest_index"], 1)
        np.testing.assert_allclose(probe["raw_radii"], [.02053, .0045], atol=1e-14)

    def test_neighbourhood_failure_does_not_ensure_returned_center_failed(self):
        algorithm = self.algorithm()
        algorithm.operation = "hold_snm"
        algorithm.indicator = lambda values: np.asarray(values) > 1
        algorithm._simulate = lambda samples, **kwargs: samples[:, :1]
        direction = np.zeros((1, 18));direction[0, 0] = 1.
        def neighbourhood(**kwargs):
            point = kwargs["radius"] * kwargs["direction"]
            point = np.asarray(point).reshape(1, -1).copy()
            point[0, 0] += .6
            return point
        algorithm.sample_on_sphere = neighbourhood
        center, cost = algorithm.find_min_norm(2*direction, direction, 1, np.zeros(18), find_MN_sam_num=1)
        self.assertGreater(cost, 0)
        self.assertLessEqual(center[0, 0], 1.)
        self.assertGreater(center[0, 0] + .6, 1.)

    def test_unequal_batch_reweighting_would_require_a_different_accumulator(self):
        algorithm = self.algorithm()
        native = algorithm._calculate_fail_rate(.4, [.1])
        pooled = (.1*1 + .4*3)/4
        self.assertAlmostEqual(native, .25)
        self.assertNotAlmostEqual(native, pooled)


if __name__ == "__main__":
    unittest.main()
