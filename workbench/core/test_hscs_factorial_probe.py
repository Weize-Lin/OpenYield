import importlib.util
import json
import math
from pathlib import Path
import tempfile
import unittest
import sys
from unittest.mock import patch

import numpy as np

spec=importlib.util.spec_from_file_location("factorial",Path(__file__).with_name("hscs_factorial_probe.py"))
probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)


class FrozenRequestTests(unittest.TestCase):
    def test_exact_frozen_configuration_passes(self):
        self.assertEqual(probe.validate_config(probe.frozen_config())["budget"],256)

    def test_bool_budget_seed_and_numeric_string_rejected(self):
        cases=[("budget",True),("seeds",[False,1,2,3,4,5,6,7]),("variance","1e-5"),
               ("outer_fractions",[False,.5]),("center_check",[0,1])]
        for key,value in cases:
            config=probe.frozen_config();config[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):probe.validate_config(config)

    def test_changed_factors_extra_fields_and_nan_rejected(self):
        cases=[("variance",1.),("budget",512),("seeds",[0]),("native_nominal_ratio",.5),
               ("outer_fractions",[0,.55]),("variance",float("nan")),("new_parameter",1)]
        for key,value in cases:
            config=probe.frozen_config();config[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):probe.validate_config(config)

    def test_duplicate_reused_seed_and_bool_seed_are_rejected(self):
        for bad in ([dict(seed=0),dict(seed=0)],[dict(seed=False)]):
            with self.assertRaises(ValueError):probe._selection(bad)

    def test_explicit_null_config_is_rejected_before_run(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/"null.json";source.write_text("null")
            args=["factorial", "--baseline-root", "/missing", "--center-root", "/missing2", "--output", "/unused", "--config", str(source)]
            with patch.object(probe,"run_study") as run, patch.object(sys,"argv",args):
                with self.assertRaises(ValueError):probe.main()
                run.assert_not_called()


class WeightBoundTests(unittest.TestCase):
    def test_weight_two_and_roundoff_tolerance_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)
            np.savez(path/"estimation.npz",log_p=np.array([0.,0.]),log_q=np.array([-math.log(2),-math.log(2)-1e-12]))
            self.assertTrue(probe.weight_bound(path)["passed"])

    def test_real_weight_exceedance_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)
            np.savez(path/"estimation.npz",log_p=np.array([0.]),log_q=np.array([-math.log(3)]))
            self.assertFalse(probe.weight_bound(path)["passed"])

    def test_missing_or_nonfinite_weights_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)
            for values in (np.array([]),np.array([float("nan")])):
                np.savez(path/"estimation.npz",log_p=values,log_q=np.zeros_like(values))
                with self.assertRaises(ValueError):probe.weight_bound(path)


if __name__=="__main__":unittest.main()
