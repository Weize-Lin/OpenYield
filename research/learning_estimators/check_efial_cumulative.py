"""Targeted checks for cumulative EFIAL; no Xyce or v3 experiment."""
import unittest,tempfile,json,types,subprocess,importlib
from pathlib import Path
from unittest.mock import patch
import numpy as np
from scipy.stats import norm
from scipy.special import logsumexp
from research.surrogate.common import MEANS
from research.surrogate import threshold_expanded as E
from yield_estimation.evaluation.algorithm_config import current_profile
from yield_estimation.evaluation.common import IndependentProcess
from yield_estimation.evaluation.check_learning_estimators import AnalyticModel
M=importlib.import_module('yield_estimation.model_lib.EFIAL')
R=Path(__file__).resolve().parents[2]
class Checks(unittest.TestCase):
    def test_curve_csv_bom_and_plain(self):
        from research.learning_estimators.compare_efial_history import read_curve
        with tempfile.TemporaryDirectory() as tmp:
            expected=[{'cost':'40100','estimate':'0.1514648063135878'}]
            for encoding in ('utf-8-sig','utf-8'):
                path=Path(tmp)/'curve.csv'
                path.write_text('cost,estimate\n40100,0.1514648063135878\n',encoding=encoding)
                self.assertEqual(read_curve(path),expected)
    def test_blocked_density_matches_independent_formula(self):
        self.assertEqual(M.normalize_parameters({})['max_anchor_history'],0)
        self.assertEqual(M.normalize_parameters({'max_anchor_history':256})['max_anchor_history'],256)
        with self.assertRaises(ValueError):M.normalize_parameters({'max_anchor_history':-1})
        target=IndependentProcess(np.array(MEANS),.05,3);centers=np.random.default_rng(2).normal(size=(777,18))
        weights=np.exp(-np.sum(centers**2,axis=1)/2);weights/=weights.sum()
        q=M._CumulativeQuota(target,centers,weights,90,10);q.std_scale=1.3
        x=target.sample(259);z=(x-target.means)/target.sigma
        lq=logsumexp(norm.logpdf(z[:,None,:],loc=centers[None],scale=1.3).sum(2)+np.log(weights)[None],axis=1)-np.log(target.sigma).sum()
        lf=norm.logpdf(x,loc=target.means,scale=target.sigma).sum(1)
        expected=np.logaddexp(np.log(.9)+lq,np.log(.1)+lf)
        np.testing.assert_allclose(q.log_pdf(x),expected,rtol=1e-12,atol=1e-11)
        snap=q.snapshot();self.assertNotIn('centers_z',snap);self.assertEqual(snap['center_count'],777)
    def test_cumulative_and_bounded_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);p=current_profile(dict(id='all',algorithm='efial',parameters={}),2000)
            row=E.one(AnalyticModel('one'),p,17,.32765,tmp/'all',2000)
            self.assertEqual(row['status'],'complete');self.assertEqual(row['total_queries'],2000)
            meta=json.loads((tmp/'all/efial_failure_pool.json').read_text());self.assertEqual(meta['used_count'],2000)
            pool=np.load(tmp/'all/efial_failure_pool.npy',mmap_mode='r')
            with np.load(tmp/'all/queries.npz') as data:np.testing.assert_array_equal(pool[:2000],data['parameters'])
            import gzip
            with gzip.open(tmp/'all/contribution_index.json.gz','rt') as stream:records=json.load(stream)
            counts=[json.loads(x['proposal_json'])['center_count'] for x in records if x['stage']!='pilot']
            self.assertEqual(counts,list(range(800,2000,100)))
            self.assertLess((tmp/'all/contribution_index.json.gz').stat().st_size,10000)
            p=current_profile(dict(id='bounded',algorithm='efial',parameters={'max_anchor_history':256}),2000)
            E.one(AnalyticModel('one'),p,17,.32765,tmp/'new_bounded',2000)
            module=types.ModuleType('_historical_efial');module.__package__='yield_estimation.model_lib'
            data=subprocess.check_output(['git','show','9c14207932d2c5747f4b43f3592fcad2a8dab380:yield_estimation/model_lib/EFIAL.py'],cwd=R)
            exec(compile(data,'frozen_EFIAL.py','exec'),module.__dict__)
            with patch.object(M,'EFIAL',module.EFIAL):E.one(AnalyticModel('one'),p,17,.32765,tmp/'historical',2000)
            for name in ('queries.npz','contributions.npz'):
                a=np.load(tmp/'new_bounded'/name);b=np.load(tmp/'historical'/name)
                for key in a.files:np.testing.assert_array_equal(a[key],b[key])
    def test_partial_failure_preserves_pool(self):
        class Broken:
            count=0
            def predict(self,x):
                self.count+=len(x)
                if self.count>900:raise RuntimeError('software injected failure')
                return np.full(len(x),300.)
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);p=current_profile(dict(id='partial',algorithm='efial',parameters={}),2000)
            row=E.one(Broken(),p,17,.32765,tmp/'partial',2000)
            self.assertEqual(row['status'],'error');self.assertIsNone(row['estimate'])
            self.assertEqual(json.loads((tmp/'partial/efial_failure_pool.json').read_text())['used_count'],900)
if __name__=='__main__':unittest.main()

