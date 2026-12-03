"""Evidence boundary and cumulative-accounting checks for the ACS audit."""
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest

from workbench.core.acs_audit import audit_archive, inspect_source, coordinate_scale_check


class ACSArchiveTests(unittest.TestCase):
    def archive(self,**updates):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        path=Path(directory.name)/'summaries.tar.gz'
        summary=dict(algorithm='repository_ACS_configured_proposal',seed=1,
            pfail_estimate=1e-8,original_estimate=dict(pfail=1e-8),log10_pfail=-8.,
            phase_samples=dict(initialization=4,recheck=1,estimation=3),
            algorithm_requested_samples=8,simulator_submitted_samples=8,simulator_returned_samples=8,
            diagnostics=dict(estimation_draws_evaluated=3,numeric_status='representable'))
        summary.update(updates)
        data=json.dumps(summary).encode()
        with tarfile.open(path,'w:gz') as stream:
            member=tarfile.TarInfo('seed/acs/run_summary.json');member.size=len(data)
            stream.addfile(member,io.BytesIO(data))
        return path

    def test_summary_is_not_raw_replay(self):
        report=audit_archive(self.archive())
        self.assertEqual(report['raw_replay_status'],'insufficient_evidence')
        self.assertTrue(report['summary_arithmetic_agrees'])

    def test_wrong_denominator_is_detected(self):
        report=audit_archive(self.archive(diagnostics=dict(estimation_draws_evaluated=4)))
        self.assertFalse(report['accounting_agrees'])

    def test_log_density_summary_disagreement(self):
        report=audit_archive(self.archive(log10_pfail=-7.))
        self.assertFalse(report['summary_arithmetic_agrees'])

    def test_no_matching_algorithm_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'No native ACS'):
            audit_archive(self.archive(algorithm='repository_AIS_configured_proposal'))

    def test_actual_native_source_does_not_execute_clustering(self):
        result=inspect_source()
        self.assertFalse(result['clustering_executed'])
        self.assertEqual(result['cluster_call_lines'],[])

    def test_physical_diagonal_mapping_preserves_weight_ratio(self):
        archive=self.archive(nominal_parameters=[.4,.02,-.13]*6,relative_std=.05,
            bitcell_parameter_order=['parameter-'+str(i) for i in range(18)],
            research={'estimator':{'proposal':{'legacy_variance':1e-5}}})
        initialization=archive.parent/'initialization.json'
        initialization.write_text(json.dumps({'selected':[1.5]*18}))
        result=coordinate_scale_check(archive,initialization)
        self.assertLess(result['diagonal_coordinate_log_weight_error'],1e-12)
        self.assertGreater(max(x['legacy_relative_width'] for x in result['dimensions']),3)
        self.assertEqual(result['evidence_scope'],'deterministic_coordinate_check_no_oracle')

    def test_coordinate_shape_mismatch_is_rejected(self):
        archive=self.archive(nominal_parameters=[.4,.02,-.13]*6,relative_std=.05,
            bitcell_parameter_order=['parameter-'+str(i) for i in range(18)],
            research={'estimator':{'proposal':{'legacy_variance':1e-5}}})
        initialization=archive.parent/'initialization.json'
        initialization.write_text(json.dumps({'selected':[1.5]*17}))
        with self.assertRaisesRegex(ValueError,'dimensions'):
            coordinate_scale_check(archive,initialization)


@unittest.skipUnless(os.environ.get('OPENYIELD_NUMERICAL_TESTS') == '1',
                     'Numerical checks require the existing project NumPy/PyTorch environment')
class ACSNumericalTests(unittest.TestCase):
    def test_density_sums_both_gaussian_components(self):
        import numpy as np
        from yield_estimation.model_lib.ACS import ACS
        algorithm=object.__new__(ACS)
        centers=np.zeros((2,18));centers[1,0]=4.
        points=np.zeros((3,18));points[:,0]=[0.,1.,4.]
        weights=np.array([.25,.75])
        proposal=algorithm._construct_mixture_norm(weights,centers,np.ones(18),None)
        components=-.5*(18*np.log(2*np.pi)+((points[:,None,:]-centers[None,:,:])**2).sum(axis=2))+np.log(weights)
        expected=np.logaddexp(components[:,0],components[:,1])
        np.testing.assert_allclose(proposal.log_pdf(points).ravel(),expected,rtol=0,atol=1e-12)

    def test_fixed_size_batches_match_pooled_estimate(self):
        import numpy as np
        from yield_estimation.model_lib.ACS import ACS
        algorithm=object.__new__(ACS)
        first=algorithm._calculate_fail_rate_this_round(np.log([1.,2.]),np.zeros(2),np.array([True,False]))
        second=algorithm._calculate_fail_rate_this_round(np.log([3.,4.]),np.zeros(2),np.array([True,True]))
        self.assertAlmostEqual(algorithm._calculate_fail_rate(second,[first]),(1.+3.+4.)/4)

    def test_native_one_row_target_requires_batch_vector_adapter(self):
        import numpy as np
        from yield_estimation.model_lib.ACS import ACS
        from yield_estimation.tool.Distribution.normal_v1 import norm_dist
        algorithm=object.__new__(ACS)
        target=norm_dist(np.zeros(18),np.eye(18))
        self.assertEqual(np.asarray(target.log_pdf(np.zeros((1,18)))).shape,())
        with self.assertRaises(AttributeError):
            algorithm._calculate_weight(target,np.zeros((1,18)))


if __name__=='__main__':unittest.main()
