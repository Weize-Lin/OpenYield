"""Cross-table acceptance checks on the released model and analytic cases."""
import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from workbench.fusion.studies.comparison import comparison
from workbench.fusion.studies.math_cases import math_summary
from workbench.fusion.studies.model_cases import seven, sensitivity, cost_grid
from workbench.fusion.studies.sources import Source, ROOT, MATH, THRESHOLD, GROUPS, FIVE
from workbench.fusion.studies.statistics_core import EvidenceError, compare_conditions


class ModelTests(unittest.TestCase):
    def test_finite_reference_rules(self):
        from workbench.fusion.studies.decision_probe import experiment, masses
        self.assertEqual(masses(2,.5),[.25,.5,.25])
        data=experiment(Source())
        for result in data['summaries']:
            for stats in result['policies'].values():
                self.assertAlmostEqual(stats['coverage']+stats['defer'],1.)
                self.assertAlmostEqual(stats['wrong']+stats['correct'],stats['coverage'])
        r=data['summaries'][-1]
        self.assertAlmostEqual(r['policies']['point']['wrong'],.3531244187,8)
        self.assertAlmostEqual(r['policies']['interval']['coverage'],.0643482789,8)
        self.assertLess(r['policies']['interval']['wrong'],r['policies']['interval']['point_wrong_at_equal_coverage'])

    def test_crossings(self):
        b=sensitivity(Source(),'B')
        root=b['interval']['zeroes'][0]
        self.assertAlmostEqual(root*100,1.011224,6)
        self.assertEqual([pt['lower_error'] for pt in b['checkpoints']],['baseline','candidate','candidate'])
        self.assertEqual(sensitivity(Source(),'B',point=root)['selected']['lower_error'],'tie')
        a=sensitivity(Source(),'A','hscs','cumulative')
        self.assertAlmostEqual(a['interval']['zeroes'][0]*100,14.791834,6)
        c=sensitivity(Source(),'C')
        self.assertLess(c['interval']['max_pp'],0)
        self.assertEqual(c['interval']['zeroes'],[])
        with self.assertRaises(EvidenceError):sensitivity(Source(),'C',point=.1)
        with self.assertRaises(EvidenceError):sensitivity(Source(),'B','mc','opt')

    def test_all_published_cost_targets(self):
        src=Source()
        saved={(r['group'], r['algorithm'], int(r['target_mean_relative_error_percent'])):r
               for r,_ in src.rows(THRESHOLD+'达到相同误差的成本.csv')}
        self.assertEqual(len(saved),30)
        for g in GROUPS:
            for t in (10,20):
                result=cost_grid(Source(),g,t)
                for m in result['methods']:
                    ref=saved[g,m['id'],t]
                    self.assertEqual(str(m['earliest'] or ''),ref['earliest_grid_cost'])
                    self.assertEqual(m['trailing_points'],int(ref['subsequent_grid_points']))

    def test_coverage_and_costs(self):
        table=seven(Source())
        self.assertEqual((table['planned'],table['available'],len(table['cells'])),(420,420,21))
        self.assertIn('fusis',table['missing'])
        self.assertEqual(sum(c['scope']=='endpoint_check' for c in table['cells']),18)
        for t,ac,mc in [(10,50000,100000),(5,100000,None)]:
            ms={m['id']:m for m in cost_grid(Source(),'C',target=t)['methods']}
            self.assertEqual(ms['acs']['earliest'],ac)
            self.assertEqual(ms['mc']['earliest'],mc)
            self.assertEqual(ms['acs']['points'][0]['available'],0)
            self.assertIsNone(ms['acs']['points'][0]['mre_pct'])
            self.assertEqual(ms['mnis']['points'][0]['phase'],'pilot')
            point=ms['acs']['points'][2]
            self.assertEqual((point['lo'],point['hi']),(49664,49920))
            self.assertAlmostEqual(point['mre_pct'],5.111,3)
        self.assertIsNone(cost_grid(Source(),'C',consecutive=2)['methods'][0]['earliest'])

    def test_analytic_contributions_and_leave_one_out(self):
        for case, wins in [('one_side',(10,12)),('two_sides',(8,9))]:
            for candidate,n in zip(('ais_target60','ais_width1'),wins):
                out=comparison('ais',case,candidate)
                c=out['comparison']
                self.assertEqual((c['valid'],c['improved']),(16,n))
                self.assertEqual(out['recommendation']['automatic_adoption'],False)
                self.assertNotIn('model_sha',out['conditions'])
        c=comparison('ais','two_sides')['comparison']
        self.assertEqual(c['influential'],[2026121707])
        self.assertAlmostEqual(c['pairs'][6]['without'],-.0200552,6)
        self.assertAlmostEqual(c['mean_gain'],.0848626,6)
        self.assertAlmostEqual(c['pairs'][6]['gain'],1.659,3)
        base=math_summary(Source(),'one_side','base')
        mnis=next(m for m in base['rows'] if m['id']=='mnis')
        self.assertTrue(all((r['pilot'],r['formal'],r['denominator'])==(4000,6000,10000) for r in mnis['runs']))

    def test_incompatible_conditions(self):
        cond=comparison()['conditions']
        for k,v in dict(vdd=0.8,target=[1,0],unit='V',model_sha='new',operator='>',reference='xyce').items():
            self.assertEqual(compare_conditions(cond,dict(cond,**{k:v})),[dict(field=k,baseline=cond[k],candidate=v)])

    def test_reject_ambiguous_or_corrupt_math(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            for path in ('study_manifest_v1.json','independent_diagnostics_20261217.json'):
                shutil.copyfile(ROOT/path,root/path)
            for mutation in ['drop','duplicate','foreign','nonfinite','wrong_cap']:
                doc=json.loads((ROOT/MATH).read_text(encoding='utf8'))
                batch=doc['math']['confirm']
                runs=batch['groups'][1]['runs']
                if mutation=='drop':runs.pop()
                if mutation=='duplicate':runs.append(runs[0])
                if mutation=='foreign':runs[0][0]=0
                if mutation=='nonfinite':runs[0][1]=float('nan')
                if mutation=='wrong_cap':batch['cap']=100
                (root/MATH).write_text(json.dumps(doc),encoding='utf8')
                with self.assertRaises(EvidenceError):comparison('ais','one_side',root=root)
