"""Real frozen fixtures, mathematical edge cases, and single-fault copies."""
import csv
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import Mock

from workbench.fusion.studies.api import route
from workbench.fusion.studies.sources import ROOT, EFIAL, THRESHOLD, Source
from workbench.fusion.studies.comparison import comparison
from workbench.fusion.studies.report import render
from workbench.fusion.studies.statistics_core import (EvidenceError, analyze_pairs, compare_conditions,
                                                      errors, intervals, metrics)


class PairedTests(unittest.TestCase):
    def test_efial_totals_and_stages(self):
        for g,n in zip('ABC',[17,15,19]):
            r=comparison('efial',g)
            p=r['comparison']
            self.assertEqual((p['valid'],p['improved'],p['worse']),(20,n,20-n))
            self.assertEqual(r['costs']['query_change'],0)
            self.assertEqual([s['cost'] for s in r['stages']],[40000,50000,100000])
            self.assertFalse(r['sensitivity']['reverses'])
            self.assertTrue(all(x['baseline']['pairing']['pilot_parameters_identical'] for x in p['pairs']))
        self.assertAlmostEqual(p['baseline']['mre_pct'],15.211,3)
        self.assertAlmostEqual(p['candidate']['mre_pct'],4.229,3)

    def test_units_zero_missing_and_outliers(self):
        self.assertAlmostEqual(errors(.0012,.001)['absolute_pp'],.02)
        self.assertAlmostEqual(errors(.0012,.001)['relative_pct'],20)
        self.assertEqual(metrics([0.0],.1)['mae_pp'],10)
        self.assertIsNone(metrics([.2],0)['mre_pct'])
        self.assertIsNone(metrics([.2],.1)['sd_pp'])
        self.assertEqual(metrics([1.5],.1)['above_one'],1)
        self.assertAlmostEqual(metrics([.1,.3],.2)['mae_pp'],10)
        self.assertIsNone(metrics([.1],None)['mae_pp'])
        with self.assertRaises(EvidenceError):metrics([float('nan')],.1)
        a={1:dict(estimate=.1),2:dict(estimate=0)}
        r=analyze_pairs(a,{1:dict(estimate=.1)},[1,2],.1,'absolute_pp')
        self.assertEqual((r['valid'],r['worse'],r['tied'],len(r['unmatched'])),(1,0,1,1))

    def test_crossing_touch_and_tie(self):
        self.assertEqual(intervals([.1],[.3],[0,.4],.2)['zeroes'],[.2])
        self.assertTrue(intervals([.1],[.3],[0,.4],.2)['reverses'])
        self.assertEqual(intervals([0,.2],[.2,0],[0,.4],.1)['ties'],[[0,.4]])
        self.assertEqual(intervals([0],[0],[0,0],0)['zeroes'],[0])
        self.assertIsNone(intervals([0],[0],[0,0],0)['selected']['candidate']['mre_pct'])
        with self.assertRaises(EvidenceError):intervals([], [.1],[0,.4],.1)

    def test_exports_and_endpoint(self):
        r=comparison()
        data=list(csv.DictReader(io.StringIO(render(r,'csv').lstrip('\ufeff'))))
        self.assertEqual(len(data),20)
        self.assertEqual(float(data[0]['gain_old_minus_new']),r['comparison']['pairs'][0]['gain'])
        self.assertIn('15.211%',render(r,'html'))
        self.assertIn('4.229%',render(r,'md'))
        ET.fromstring(render(r,'svg'))
        http=Mock()
        route(http,'/api/studies/efial/evidence/2026112801',{})
        self.assertEqual(http.send_data.call_args[0][0]['pair']['seed'],2026112801)
        route(http,'/api/studies/efial/comparison',{'group':['C','B']})
        self.assertEqual(http.send_data.call_args[0][1],400)
        route(http,'/api/studies/efial/export',{'format':['../../local']})
        self.assertEqual(http.send_data.call_args[0][1],400)


class CorruptionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for f in ['study_manifest_v1.json',*json.loads((ROOT/'study_manifest_v1.json').read_text(encoding='utf8'))['sources']]:
            (self.root/f).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/f,self.root/f)

    def test_mutations(self):
        def mutate(name, action, code):
            f=self.root/name
            lines=f.read_text(encoding='utf-8-sig').splitlines()
            f.write_text('\n'.join(action(lines))+'\n',encoding='utf8')
            with self.assertRaises(EvidenceError) as caught:comparison('efial','A',root=self.root)
            self.assertEqual(caught.exception.issue['code'],code)
            shutil.copyfile(ROOT/name,f)
        mutate(EFIAL+'runs.csv',lambda a:a[:1]+a[2:],'missing_or_unexpected')
        mutate(EFIAL+'runs.csv',lambda a:a+[a[1]],'duplicate_key')
        mutate(EFIAL+'runs.csv',lambda a:[v.replace('bounded256','unknown') for v in a],'wrong_identity')
        mutate(EFIAL+'stages.csv',lambda a:[v.replace('0.151525','0.19999') for v in a],'inconsistent_value')
        mutate(EFIAL+'paired_integrity.csv',lambda a:[v.replace('True','False') for v in a],'unverified_pair')
        mutate(THRESHOLD+'plan.json',lambda a:[v.replace('9b358d5','0b358d5') for v in a],'wrong_model')
        mutate(THRESHOLD+'references.json',lambda a:[v.replace('327.65','0.32765') for v in a],'inconsistent_value')
        mutate(EFIAL+'runs.csv',lambda a:[v.replace('30.533028','80.533028') for v in a],'source_changed')
