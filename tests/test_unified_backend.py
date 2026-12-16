"""Public platform only accepts real circuit evaluation; prediction stays research-only."""
import json,unittest
from pathlib import Path
from yield_estimation.evaluation import experiment
from yield_estimation.evaluation.common import normalize_config

class PlatformBoundaryTests(unittest.TestCase):
    def test_public_experiment_rejects_prediction_backend(self):
        raw=json.loads(Path('docs/research/algorithm_configuration/comparison.json').read_text())
        raw['backend']={'kind':'predicted_snm','model_id':'private'}
        with self.assertRaises(ValueError):experiment.normalize_experiment(raw)

    def test_direct_task_rejects_prediction_backend(self):
        raw=json.loads(Path('docs/research/algorithm_configuration/comparison.json').read_text())['experiment']
        raw.update(seed=1,budget=2,backend={'kind':'predicted_snm'})
        with self.assertRaises(ValueError):normalize_config(raw)

    def test_task_commands_use_single_runtime(self):
        for name in ['mc','mnis','ais','acs','hscs']:
            command=experiment.task_command(Path('c'),Path('o'),name,{})
            self.assertIn('yield_estimation.evaluation.run',command)
