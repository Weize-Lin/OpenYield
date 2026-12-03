"""Existing isolated sampler contracts, included in the headless integration suite."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from yield_estimation.evaluation.uploaded import checked_source, register_source, sandbox, validate_response


class UploadContractTest(unittest.TestCase):
    def test_valid_response_and_invalid_rows(self):
        self.assertEqual(validate_response({"samples": [[.1, .2, .3]], "log_q": [0]}, 1, 3)[1], [0])
        for bad in ([[.1, 0, .3]], [[.1, .2]], [[True, .2, .3]], [[.1, .2, float("nan")]], []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_response({"samples": bad, "log_q": [0]}, 1, 3)

    def test_isolated_runtime_and_integrity(self):
        import shutil
        if not shutil.which("bwrap"):
            self.skipTest("Linux Bubblewrap is unavailable")
        with TemporaryDirectory() as temp:
            registry = Path(temp)
            with self.assertRaisesRegex(ValueError, "Define sample_batch"):
                register_source(registry, "x = 5")
            source = """import os
def sample_batch(request):
    return {'home_visible': os.path.exists(request['path']), 'host_env': bool(os.environ.get('HOME')),
            'network_interfaces': os.listdir('/sys/class/net') if os.path.isdir('/sys/class/net') else []}
"""
            digest = register_source(registry, source)
            path = checked_source(registry, digest)
            result = sandbox(path, {"path": str(registry)})
            self.assertEqual(result, {"home_visible": False, "host_env": False, "network_interfaces": []})
            path.write_text("changed")
            with self.assertRaisesRegex(ValueError, "content changed"):
                checked_source(registry, digest)

    def test_incompatible_upload_values(self):
        from yield_estimation.evaluation.experiment import normalize_experiment
        fixture = Path("docs/research/hold_workflow_cases/comparison.json")
        config = json.loads(fixture.read_text())
        config.update(estimators=[dict(id="uploaded", algorithm="upload", mode="uploaded", plugin_sha256="1"*64)],
                      budget_unit="xyce_samples", budget_per_algorithm=4, max_algorithm_draws=4, seeds=[9101])
        config["experiment"]["batch_size"] = 4
        self.assertEqual(normalize_experiment(config)["estimators"][0]["algorithm"], "upload")
        config["max_algorithm_draws"] = 5
        with self.assertRaisesRegex(ValueError, "equal sample and draw limits"):
            normalize_experiment(config)
