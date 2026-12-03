"""Shared-branch integration contracts; synthetic answers only, never Xyce."""
import hashlib
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

NUMERICAL = os.environ.get("OPENYIELD_NUMERICAL_TESTS") == "1"

@skipUnless(NUMERICAL, "enable the existing numerical environment")
class SharedBranchContracts(TestCase):
    def test_removed_hscs_write_search_stays_rejected_with_upload_support(self):
        from yield_estimation.evaluation.research_settings import normalize_estimator
        profile = dict(id="hscs", algorithm="hscs", mode="legacy", allow_hscs_mixed_search=True)
        with self.assertRaisesRegex(ValueError, "removed"):
            normalize_estimator(profile, Path.cwd(), 8)
        profile["allow_hscs_mixed_search"] = False
        self.assertNotIn("allow_hscs_mixed_search", normalize_estimator(profile, Path.cwd(), 8))
        self.assertEqual(normalize_estimator(dict(id="custom", algorithm="upload", mode="uploaded", plugin_sha256="a"*64), Path.cwd(), 4)["algorithm"], "upload")

    def test_density_replay_preserves_positive_process_support_and_mixture(self):
        import numpy as np
        from workbench.core.density_replay import target_logpdf, proposal_logpdf
        means=np.array([.4,.05,-.1]);sigma=.05*abs(means)
        x=np.array([means, [.4,-.05,-.1]])
        values=target_logpdf(x,means,sigma)
        self.assertTrue(np.isfinite(values[0]));self.assertEqual(values[1],-np.inf)
        q=dict(kind="gaussian",means=means.tolist(),covariance=np.diag(sigma*sigma).tolist())
        mix=dict(kind="defensive_mixture",target=dict(means=means.tolist(),sigma=sigma.tolist()),target_fraction=.5,proposal=q)
        self.assertAlmostEqual(proposal_logpdf(x[:1],mix)[0], values[0])

    def test_upload_dispatch_keeps_target_batch_evidence_recording(self):
        import numpy as np
        from yield_estimation.evaluation import run, uploaded
        from workbench.core.upload_unit import bind_source
        from yield_estimation.evaluation.run import IndependentProcess
        config=json.loads((Path(__file__).parent/"examples/physical_hold4.json").read_text())
        config["batch_size"]=2
        raw=b"def sample_batch(request):\n return {}\n"
        digest=hashlib.sha256(raw).hexdigest()
        config=run.normalize_config(bind_source(config,digest))
        process=IndependentProcess(np.tile([.4,.05,-.1],6),.05,0)
        calls=[]
        class Native:
            def run_mc_simulation(self, **kwargs):
                calls.append(kwargs)
                return np.array([.3,.34])[:kwargs["mc_runs"]]
        def build(config,options,output,summary):
            summary.update(bitcell_parameter_order=["p"+str(i) for i in range(18)],model_sha256="a"*64,sampling_source="synthetic_integration_fixture")
            return process.means,process,Native()
        def respond(path,request=None):
            n=request["count"];points=np.tile(process.means,(n,1))
            return dict(samples=points.tolist(),log_q=process.log_pdf(points).tolist())
        with TemporaryDirectory() as name:
            root=Path(name);registry=root/"registry";registry.mkdir();(registry/(digest+".py")).write_bytes(raw)
            with patch.dict(os.environ,OPENYIELD_PLUGIN_DIR=str(registry)), patch.object(uploaded,"sandbox",side_effect=respond), patch.object(run.shutil,"which",return_value="synthetic-Xyce"), patch.object(run,"xyce_fingerprint",return_value={}), patch.object(run,"build_evaluation_case",side_effect=build), patch.object(run,"write_batch_evidence",return_value={}) as evidence:
                self.assertEqual(run.run_evaluation(config,root/"result"),0)
            summary=json.loads((root/"result/run_summary.json").read_text())
            self.assertEqual((summary["requested_samples"],summary["returned_rows"]),(4,4))
            self.assertAlmostEqual(summary["pfail_estimate"],.5)
            self.assertEqual(summary["plugin_sha256"],digest)
            self.assertEqual(len(calls),2)
            self.assertEqual([c.kwargs.get("state") for c in evidence.call_args_list], ["submitted","return_prepared","submitted","return_prepared"])
