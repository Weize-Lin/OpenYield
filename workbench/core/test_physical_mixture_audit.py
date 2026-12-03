"""Portable saved-data fixtures; no model, solver or live simulation required."""
import copy
import importlib.util
import json
import math
import hashlib
from pathlib import Path
import tempfile
import tarfile
import io
import unittest

import numpy as np

spec=importlib.util.spec_from_file_location("physical_mixture",Path(__file__).with_name("physical_mixture_audit.py"))
audit=importlib.util.module_from_spec(spec);spec.loader.exec_module(audit)


def write(path,value):
    path.write_text(json.dumps(value,indent=2))


def fixture(root):
    from workbench.fusion.tools.analyze_research_study import target_logpdf,proposal_logpdf
    root=Path(root);root.mkdir()
    shared=dict(case="software_fixture_hold",corner="TT",vdd=1,temperature_c=27,relative_std=.05,
                u0_positive=True,batch_size=1,threshold_mv=327.65,circuit=dict(operation="hold_snm",target=[0,0]))
    profiles=[];trials=[];mu=np.array([.4,.04,-.1]);sigma=np.abs(mu)*.05
    for fraction,name in [(0.,"custom_acs_zero"),(.5,"custom_acs_half")]:
        profile=dict(id=name,algorithm="acs",mode="variant",initialization=dict(method="uniform_box"),
                     initial_pool=dict(rule="nearest_standardized",count=1),proposal=dict(target_fraction=fraction,covariance="legacy",legacy_variance=1e-5))
        profiles.append(profile);parent=root/name/"seed_1";folder=parent/"acs";folder.mkdir(parents=True)
        config=dict(shared,budget=4,seed=1,research=dict(budget_unit="xyce_samples",max_algorithm_draws=4,estimator=profile))
        write(parent/"config.json",config)
        proposal=dict(kind="diagonal_gaussian_mixture",weights=[1.],means=[mu.tolist()],variances=[(sigma**2).tolist()])
        if fraction:
            proposal=dict(kind="defensive_mixture",target_fraction=fraction,target=dict(kind="independent_gaussian_positive_u0",means=mu.tolist(),sigma=sigma.tolist()),proposal=proposal)
        phases=["initialization","recheck","estimation","estimation"];measurements=[.3,.3,.35,.3]
        for i,(phase,value) in enumerate(zip(phases,measurements)):
            x=mu.reshape(1,-1)
            np.savez(folder/("request_%04d.npz"%i),samples=x,delays=np.array([value]),status="returned",phase=phase)
            if phase=="estimation":
                p=target_logpdf(x,mu,sigma);q=proposal_logpdf(x,proposal)
                np.savez(folder/("estimation_%04d.npz"%(i-2)),samples=x,delays=np.array([value]),
                         status="evaluated",log_f=p,log_g=q,indicator=np.array([value<.32765],dtype=bool),proposal_json=json.dumps(proposal))
        (folder/"samples.csv").write_text("sample,batch,xyce_run,hold_snm_v,outcome\n"+"\n".join(
            "%d,batch_%04d,0,%.17g,%s"%(i+1,i,v,"margin_failure" if v<.32765 else "pass") for i,v in enumerate(measurements))+"\n")
        ledger={phase:dict(algorithm_charged_draws=n,xyce_submitted=n,xyce_returned=n) for phase,n in dict(initialization=1,recheck=1,estimation=2).items()}
        summary=dict(config,status="budget_stopped",operation="hold_snm",failure_operator="<",threshold_field="threshold_mv",measurement_column="hold_snm_v",
                     git_revision="a"*40,git_tracked_files_modified=False,nominal_parameters=mu.tolist(),
                     model_sha256="b"*64,xyce_sha256="c"*64,xyce_version="software fixture only",sampling_source="numpy_independent_positive_u0",
                     bitcell_parameter_order=["fixture.vth0","fixture.u0","fixture.voff"],
                     dimensions=3,nominal_parameters_per_cell=mu.tolist(),resolved_circuit=shared["circuit"],
                     driver_sizes=dict(fixture=True),timing=dict(fixture=True),interconnect=dict(fixture=True),equivalent=dict(mode=0),
                     measurement="hold_snm",outcome_rule_version="snm_outcomes_v1",
                     phase_samples=dict(initialization=1,recheck=1,estimation=2),research_cost=dict(phases=ledger),
                     simulator_submitted_samples=4,simulator_returned_samples=4,algorithm_requested_samples=4,
                     diagnostics=dict(estimation_draws_evaluated=2),unclassified_samples=0,margin_failures=3,pfail_estimate=.5)
        write(folder/"run_summary.json",summary)
        initial=dict(candidates=[dict(id="sample-1",parameters=mu.tolist(),measurement=.3,failed=True,standardized_radius=0.)],selection=dict(selected_ids=["sample-1"]))
        write(folder/"initialization.json",initial)
        trials.append(dict(estimator_id=name,algorithm="acs",seed=1,status="budget_stopped",exit_code=0,xyce_submitted=4,xyce_returned=4,
                           charged_draws=4,estimation_draws=2,run=str(folder.relative_to(root))))
    write(root/"experiment.json",dict(schema_version=1,experiment=shared,estimators=profiles,seeds=[1],budget_per_algorithm=4))
    write(root/"experiment_summary.json",dict(git_revision="a"*40,git_tracked_files_modified=False,trials=trials))
    return root


class ReplayTests(unittest.TestCase):
    def test_valid_generic_pair_passes_with_exact_phase_and_density_counts(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            report=audit.audit(root,Path(d)/"audit")
            self.assertEqual(report["overall"],"pass")
            self.assertEqual((report["actual"],report["returned"],report["formal"]),(8,8,4))
            self.assertTrue(report["pairs"][0]["only_target_fraction_and_id_changed"])
            self.assertTrue(report["observed_files_unchanged"])

    def test_unknown_or_running_state_never_passes(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            manifest=json.loads((root/"experiment_summary.json").read_text());manifest["trials"][1]["status"]="running"
            write(root/"experiment_summary.json",manifest)
            report=audit.audit(root,Path(d)/"audit")
            self.assertEqual(report["overall"],"incomplete")
            self.assertFalse(report["rows"][1]["passed"])

    def test_bad_formal_label_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            path=root/"custom_acs_half/seed_1/acs/estimation_0001.npz"
            with np.load(path) as data:record={key:data[key].copy() for key in data.files}
            record["indicator"]=np.array([False]);np.savez(path,**record)
            report=audit.audit(root,Path(d)/"audit")
            self.assertEqual(report["overall"],"fail")

    def test_denominator_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            path=root/"custom_acs_zero/seed_1/acs/run_summary.json";summary=json.loads(path.read_text())
            summary["diagnostics"]["estimation_draws_evaluated"]=1;write(path,summary)
            self.assertEqual(audit.audit(root,Path(d)/"audit")["overall"],"fail")

    def test_shared_condition_change_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            path=root/"custom_acs_half/seed_1/config.json";config=json.loads(path.read_text());config["relative_std"]=.06;write(path,config)
            self.assertEqual(audit.audit(root,Path(d)/"audit")["overall"],"fail")

    def test_initial_candidate_table_must_match_actual_requests(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            path=root/"custom_acs_half/seed_1/acs/initialization.json";initial=json.loads(path.read_text());initial["candidates"][0]["measurement"]=.31;write(path,initial)
            self.assertEqual(audit.audit(root,Path(d)/"audit")["overall"],"fail")

    def test_unknown_solver_identity_cannot_pass(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            path=root/"custom_acs_half/seed_1/acs/run_summary.json";summary=json.loads(path.read_text());summary.pop("xyce_sha256");write(path,summary)
            self.assertEqual(audit.audit(root,Path(d)/"audit")["overall"],"fail")

    def test_budget_change_from_frozen_plan_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            path=root/"experiment.json";plan=json.loads(path.read_text());plan["budget_per_algorithm"]=8;write(path,plan)
            self.assertEqual(audit.audit(root,Path(d)/"audit")["overall"],"fail")

    def test_output_inside_input_is_rejected_without_writing(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            with self.assertRaises(ValueError):audit.audit(root,root/"bad_audit")
            self.assertFalse((root/"bad_audit").exists())

    def test_read_hash_detects_source_change(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"evidence.json";path.write_text("{}")
            reader=audit.Reader();reader.json(path);path.write_text('{"changed":true}')
            self.assertFalse(reader.unchanged())

    def test_single_cell_reference_nominal_is_explicitly_reconstructed(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input")
            reference=json.loads((root/"custom_acs_zero/seed_1/acs/run_summary.json").read_text())
            nominal=reference.pop("nominal_parameters")
            reference.update(status="complete",algorithm="repository_MC",returned_rows=10000,failure_count=1422,
                             pfail_estimate=.1422,rows=1,cols=1,dimensions=3,nominal_parameters_per_cell=nominal,
                             git_revision="d"*40)
            archive=Path(d)/"reference.tar.gz";raw=json.dumps(reference).encode()
            with tarfile.open(archive,"w:gz") as stream:
                member=tarfile.TarInfo("run_summary.json");member.size=len(raw);stream.addfile(member,io.BytesIO(raw))
            report=audit.audit(root,Path(d)/"audit",archive)
            context=report["reference"]
            self.assertFalse(context["scoring_enabled"])
            self.assertIn("nominal_parameters",context["explicitly_derived_reference_fields"])
            self.assertTrue(all("nominal_parameters" not in c["condition_differences"] for c in context["comparisons"]))
            self.assertTrue(all("nominal_parameters" not in c["unverified_missing_fields"] for c in context["comparisons"]))
            self.assertTrue(all(not c["source_revision_same"] for c in context["comparisons"]))
            self.assertTrue(context["declared_conditions_compatible"])

    def test_uncertain_label_sensitivity_keeps_original_and_charges_no_new_solver(self):
        with tempfile.TemporaryDirectory() as d:
            root=fixture(Path(d)/"input");run=root/"custom_acs_zero/seed_1/acs"
            batch=run/"batch_0002";batch.mkdir();matrix=batch/"samples.npy";np.save(matrix,np.array([[.4,.04,-.1]]))
            feedback=Path(d)/"verification.json"
            v=dict(checks=[dict(id="sample.3",status="missing_evidence",observed=dict(
                original=dict(metric_value=.35,source=dict(sha256=hashlib.sha256((run/"samples.csv").read_bytes()).hexdigest())),
                evidence=dict(mapping=dict(sample_sha256=hashlib.sha256(matrix.read_bytes()).hexdigest()),
                              margin=dict(geometry=dict(saved_point_sensitivity_interval_v=[.3,.4])))))])
            write(feedback,v)
            original=(run/"samples.csv").read_bytes()
            report=audit.label_sensitivity(run,feedback,3,Path(d)/"sensitivity.json")
            self.assertEqual(report["overall"],"evidence_incomplete")
            self.assertAlmostEqual(report["hypothetical_estimate"],1.)
            self.assertEqual(report["new_solver_calls"],0)
            self.assertEqual((run/"samples.csv").read_bytes(),original)


class DensityContractTests(unittest.TestCase):
    def test_half_target_weight_bound_and_violation(self):
        self.assertEqual(audit.check_weight_bound([math.log(2)],.5)["status"],"pass")
        self.assertEqual(audit.check_weight_bound([math.log(3)],.5)["status"],"fail")
        with self.assertRaises(ValueError):audit.check_weight_bound([], .5)

    def test_mismatched_snapshot_target_rejected(self):
        mu=np.array([.4,.04,-.1]);sigma=np.abs(mu)*.05
        snapshot=dict(kind="defensive_mixture",target_fraction=.5,target=dict(kind="independent_gaussian_positive_u0",means=[1,1,1],sigma=sigma.tolist()),proposal={})
        with self.assertRaises(ValueError):audit.validate_snapshot(snapshot,3,mu,sigma)

    def test_gaussian_mixture_component_shape_rejected(self):
        with self.assertRaises(ValueError):audit.validate_snapshot(dict(kind="diagonal_gaussian_mixture",weights=[1,0],means=[[0,0,0]],variances=[[1,1,1]]),3,np.zeros(3),np.ones(3))


if __name__=="__main__":unittest.main()
