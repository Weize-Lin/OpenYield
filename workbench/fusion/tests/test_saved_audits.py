"""Negative controls for release policies and the read-only replay adapter."""
import json
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from research.surrogate.region_review import review_regions,check_region_record
from research.surrogate.blind_score import INPUT,V3,score,no_dupes
from workbench.fusion.replay_service import SavedMath

ROOT=Path(__file__).resolve().parents[3]


class SavedAudits(unittest.TestCase):
    def test_region_matrix(self):
        policy=json.loads((ROOT/'docs/research/snm_surrogate/acceptance_policy.json').read_text(encoding='utf8'))
        rows=[dict(algorithm=a,phase=p,n=32,independent_real_data=True,passed=True,
                   checks=dict(mae_mv=True,p95_mv=True,p99_mv=True,observed_label_flips=True),
                   metrics=dict(n=32,mae_mv=.1,p95_mv=.2,p99_mv=.3,discordance_count=0))
              for a,phases in policy['required_query_regions'].items() for p in phases]
        audit=dict(groups=rows,passed=True,missing_regions=[],source_evidence={'type':'software fixture'},
                   policy_sha256='test-policy')
        self.assertEqual(len(rows),9)
        self.assertTrue(check_region_record(audit,policy,'test-policy'))
        for code in ('missing_region','duplicate_region','policy_mismatch','flip_limit_exceeded',
                     'invalid_sample_size','invalid_or_exceeded_error','independence_unconfirmed','unchecked_metric'):
            x=deepcopy(audit)
            row=x['groups'][1]
            if code=='missing_region':x['groups'].pop()
            if code=='duplicate_region':x['groups'].append(row)
            if code=='policy_mismatch':x['policy_sha256']='stale'
            if code=='flip_limit_exceeded':row['metrics']['discordance_count']=1
            if code=='invalid_sample_size':row['n']=31
            if code=='invalid_or_exceeded_error':row['metrics']['p95_mv']=float('nan')
            if code=='independence_unconfirmed':row['independent_real_data']=False
            if code=='unchecked_metric':row['checks']='passed'
            issues=review_regions(x,policy,'test-policy')
            with self.subTest(code=code):
                self.assertIn(code,{i['code'] for i in issues})
                if code=='flip_limit_exceeded':
                    self.assertEqual(issues[0]['region'],'mnis/estimation')
                    self.assertEqual(issues[0]['observed'],1/32)

    def test_blind_fixtures_have_no_real_predictions(self):
        truth=dict(input_sha256=INPUT,labels={str(i):dict(snm_mv=326. if i%2 else 330.,failed=bool(i%2))
                                               for i in range(1024)})
        base=dict(schema=1,model_sha256=V3,input_sha256=INPUT,unit='mV',overlap=None,inventory=None,
                  predicted={k:r['snm_mv'] for k,r in truth['labels'].items()})
        base['predicted']['0']=327.64
        base['predicted']['1']=327.65
        r=score(base,truth)
        self.assertEqual((r['all']['false_alarm'],r['all']['missed'],r['overlap']),(1,1,'unknown'))
        self.assertFalse(r['physical_acceptance'])
        known=dict(base,overlap=['0'],inventory=dict(unique=1,sha256='1'*64))
        self.assertEqual(score(known,truth)['all']['n'],1023)
        for key,bad in [('unit','V'),('model_sha256','other'),('overlap',['1','1']),
                        ('input_sha256','other'),('predicted',{}),
                        ('predicted',dict(base['predicted'],extra=0)),
                        ('predicted',dict(base['predicted'],**{'0':float('nan')}))]:
            with self.assertRaises(ValueError):score(dict(base,**{key:bad}),truth)
        with self.assertRaises(ValueError):json.loads('{"k":0,"k":1}',object_pairs_hook=no_dupes)

    def test_unavailable_raw_or_wrong_selector(self):
        with tempfile.TemporaryDirectory() as tmp:
            service=SavedMath(None,Path(tmp))
            self.assertFalse(service.options()['batches']['confirm']['ready'])
            for bad in [dict(batch='base',case='one_side',method='mc',seed=2026121601),
                        dict(batch='../',case='one_side',method='mc',seed=2026121601),
                        dict(batch='base',case='one_side',method='mc',seed=True),dict(path='/unknown')]:
                self.assertRaises(ValueError,service.check,bad)
            self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_zero_contributions_and_tied_shares(self):
        from workbench.core.five_replay import contributions_view
        import numpy as np
        inputs=np.array([[1],[2],[3]])
        seq=[('a',1),('a',2),('b',1)]
        def run(c):
            return contributions_view(np.array(c,dtype=float),np.array([True,False,False]),seq,inputs,[.2,.3,.4])
        self.assertIsNone(run([0,0,0])['dispersion'])
        report=run([1.,1.,0])
        self.assertEqual(report['dispersion'],2.)
        self.assertEqual(report['top'][0]['row'],1)
        self.assertEqual(report['top'][0]['share'],.5)
