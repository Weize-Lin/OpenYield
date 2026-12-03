import importlib.util
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

spec=importlib.util.spec_from_file_location("campaign_feedback",Path(__file__).with_name("campaign_feedback.py"))
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


def write(path,value):path.write_text(json.dumps(value))


def fixture(root):
    campaign=root/"campaign";(campaign/"experiment").mkdir(parents=True)
    write(campaign/"state.json",dict(state="finished",exit_code=0))
    plan=campaign/"experiment/experiment.json";summary=campaign/"experiment/experiment_summary.json"
    write(plan,dict(seeds=[1],estimators=[dict(id="method")]))
    write(summary,dict(git_revision="a"*40,trials=[dict(estimator_id="method",seed=1,status="budget_stopped",exit_code=0,
          xyce_submitted=4,xyce_returned=4,estimation_draws=2,run="method/seed_1/acs")]))
    run=campaign/"experiment/method/seed_1/acs";run.mkdir(parents=True)
    write(run/"run_summary.json",dict(git_revision="a"*40,seed=1))
    stats=root/"stats.json";physical=root/"physical.json";packets=root/"packets.json"
    pinned={str(p.resolve()):hashlib.sha256(p.read_bytes()).hexdigest() for p in (plan,summary,run/"run_summary.json")}
    write(stats,dict(overall="pass",passed_runs=1,actual=4,returned=4,formal=2,observed_files_unchanged=True,new_solver_calls=0,
                    input=str((campaign/"experiment").resolve()),source_revision="a"*40,source_sha256=pinned,
                    rows=[dict(estimator="method",seed=1,passed=True,source=str(run.resolve()))]))
    write(physical,[dict(trial="method_seed1",overall="evidence_incomplete",counts={"支持原判断":3,"证据不足":1},evidence_unchanged=True)])
    write(packets,dict(expected_trials=1,packed=1,rejected=0,actual_submitted=4,actual_returned=4,formal_draws=2,
          source_plan_sha256=hashlib.sha256(plan.read_bytes()).hexdigest(),
          source_experiment_summary_sha256=hashlib.sha256(summary.read_bytes()).hexdigest(),expected_revision="a"*40))
    return campaign,stats,physical,packets


class ReceiptTests(unittest.TestCase):
    def test_statistics_and_packaging_pass_cannot_hide_uncertain_physical_label(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=fixture(root/"inputs")
            report=module.build_receipt(*paths,root/"receipt")
            self.assertEqual(report["overall"],"evidence_incomplete")
            self.assertEqual(report["statistics_replay_status"],"pass")
            self.assertEqual(report["totals"]["physical_uncertain"],1)
            self.assertEqual(next(c for c in report["checks"] if c["id"]=="artifacts.packaged")["status"],"pass")
            self.assertFalse(report["archive_status_is_physical_validation"])

    def test_missing_physical_stage_remains_incomplete(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=fixture(root/"inputs");paths[2].unlink()
            report=module.build_receipt(*paths,root/"receipt")
            self.assertEqual(report["overall"],"evidence_incomplete")
            self.assertTrue(report["unavailable_inputs"])

    def test_missing_finished_state_is_not_inferred_from_other_stages(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=fixture(root/"inputs");(paths[0]/"state.json").unlink()
            report=module.build_receipt(*paths,root/"receipt")
            self.assertEqual(report["overall"],"evidence_incomplete")
            self.assertEqual(next(c for c in report["checks"] if c["id"]=="execution.completed")["status"],"missing_evidence")

    def test_fully_supported_fixture_can_pass_without_running_anything(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=fixture(root/"inputs")
            write(paths[2],[dict(trial="method_seed1",overall="pass",counts={"支持原判断":4},evidence_unchanged=True)])
            report=module.build_receipt(*paths,root/"receipt")
            self.assertEqual(report["overall"],"pass")
            self.assertEqual(report["new_solver_calls"],0)

    def test_null_trials_produces_incomplete_receipt_instead_of_crashing(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=fixture(root/"inputs")
            write(paths[0]/"experiment/experiment_summary.json",dict(git_revision="a"*40,trials=None))
            report=module.build_receipt(*paths,root/"receipt")
            self.assertEqual(report["overall"],"evidence_incomplete")
            self.assertTrue((root/"receipt/feedback.json").is_file())

    def test_unrelated_same_count_statistics_report_cannot_pass(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=fixture(root/"inputs")
            stats=json.loads(paths[1].read_text());stats["input"]="/another/experiment";write(paths[1],stats)
            report=module.build_receipt(*paths,root/"receipt")
            self.assertEqual(next(c for c in report["checks"] if c["id"]=="statistics.replay")["status"],"missing_evidence")

    def test_changed_run_summary_breaks_statistics_binding(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=fixture(root/"inputs")
            write(paths[0]/"experiment/method/seed_1/acs/run_summary.json",dict(git_revision="a"*40,seed=1,changed=True))
            report=module.build_receipt(*paths,root/"receipt")
            self.assertEqual(next(c for c in report["checks"] if c["id"]=="statistics.replay")["status"],"missing_evidence")

    def test_execution_revision_binding_is_independent_of_final_checkout_revision(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=fixture(root/"inputs")
            write(paths[2],[dict(trial="method_seed1",overall="pass",counts={"支持原判断":4},evidence_unchanged=True)])
            report=module.build_receipt(*paths,root/"receipt")
            self.assertEqual(report["source_revision"],"a"*40)
            self.assertEqual(report["overall"],"pass")


if __name__=="__main__":unittest.main()
