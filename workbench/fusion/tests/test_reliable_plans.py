"""No solver: inspect reservations, negative fixtures and read-only evidence."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server
from workbench.fusion.history_review import cost_coverage,review_group


class ReliablePlans(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.jobs=server.LocalJobs(self.base)
        self.addCleanup(self.jobs.close)
        self.small=server.presets()[1][1]['config']
        self.req=dict(config=self.small, references=[])
        for name,result in [('_check_runnable',{}),('_execute',None),('_execute_suite',None)]:
            scope=patch.object(self.jobs,name,return_value=result)
            scope.start()
            self.addCleanup(scope.stop)

    def test_requests_cannot_evade_validation(self):
        for key,value in [('seeds',[3,3]),('seeds',[.5]),('seeds',[]),('seeds',list(range(201))),
                          ('unsupported',2),('budget_per_algorithm',0)]:
            req=dict(config=dict(self.small,**{key:value}))
            for method in (self.jobs.prepare,self.jobs.start):
                with self.subTest(key=key,method=method.__name__),self.assertRaises(ValueError):
                    method(req)
        for req in [dict(self.req,time_limit_seconds=0),dict(self.req,references=['./missing']),
                    dict(self.req,unknown=1),dict(config='/untrusted/path')]:
            with self.assertRaises(ValueError):self.jobs.prepare(req)
            with self.assertRaises(ValueError):self.jobs.start(req)
        for req in [{'experiments':[dict(config=dict(self.small,budget_per_algorithm=401,max_algorithm_draws=401))]},
                    {'experiments':[self.req],'time_limit_seconds':3601}]:
            with self.assertRaises(ValueError):self.jobs.prepare(req,suite=True)
            with self.assertRaises(ValueError):self.jobs.start_suite(req)
        with patch.object(server,'missing_dependencies',return_value=['OPT 缺少 nflows']):
            self.assertFalse(self.jobs.prepare(self.req)['runnable'])
            with self.assertRaisesRegex(ValueError,'nflows'):self.jobs.start(self.req)
            with self.assertRaisesRegex(ValueError,'nflows'):self.jobs.start_suite(dict(experiments=[self.req]))
        self.assertFalse(self.jobs.jobs)

    def signed(self, req, suite=False):
        plan=self.jobs.prepare(req,suite)
        return dict(req,plan_id=plan['plan_id'],request_id=plan['request_id'])

    def test_plan_is_bound_and_retry_persists(self):
        req=self.signed(self.req)
        self.assertRaises(ValueError,self.jobs.start,self.req,require_plan=True)
        self.assertRaises(ValueError,self.jobs.start,dict(req,time_limit_seconds=45))
        self.assertRaises(ValueError,self.jobs.start,dict(req,config=dict(self.small,seeds=[253])))
        with patch.object(server,'current_revision',return_value='new_revision'):
            self.assertRaises(ValueError,self.jobs.start,req)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=list(pool.map(self.jobs.start,[req,req]))
        self.assertEqual(jobs[0]['id'],jobs[1]['id'])
        self.jobs.threads[jobs[0]['id']].join(10)
        self.jobs._execute.assert_called_once()
        other=server.LocalJobs(self.base)
        with patch.object(other,'_check_runnable',return_value={}):
            self.assertEqual(other.start(req)['id'],jobs[0]['id'])
        self.assertFalse(other.processes)
        other.close()
        clash=self.signed(dict(self.req,time_limit_seconds=20))
        clash['request_id']=req['request_id']
        self.assertRaises(ValueError,self.jobs.start,clash)
        later=self.jobs.start(self.signed(self.req))
        self.assertNotEqual(later['id'],jobs[0]['id'])
        self.jobs.threads[later['id']].join(10)

    def test_reference_content_change_and_suite_retries(self):
        ref=self.base/'ref'
        ref.mkdir()
        server.write_json(ref/'run_summary.json',dict(seed=42))
        req=self.signed(dict(self.req,references=[str(ref)]))
        server.write_json(ref/'run_summary.json',dict(seed=42,changed=True))
        with self.assertRaisesRegex(ValueError,'失效'):self.jobs.start(req)
        suite=self.signed(dict(experiments=[self.req]),True)
        first=self.jobs.start_suite(suite)
        self.jobs.threads[first['id']].join(10)
        self.assertEqual(first['id'],self.jobs.start_suite(suite)['id'])
        self.jobs._execute_suite.assert_called_once()

    def test_cost_subtotals(self):
        rows=[dict(cost=dict(algorithm_requests=i,xyce_submitted=1,xyce_returned=1)) for i in range(1,7)]
        del rows[-1]['cost']['algorithm_requests']
        result=cost_coverage(rows,6)
        req=result['algorithm_requests']
        self.assertEqual((req['value'],req['covered'],req['planned'],req['complete']),(15,5,6,False))
        self.assertTrue(result['xyce_returned']['complete'])
        self.assertIsNone(cost_coverage([{}],1)['algorithm_requests']['value'])
        self.assertEqual(cost_coverage([dict(cost=dict(algorithm_requests=0))],1)['algorithm_requests']['value'],0)
        flags=review_group(dict(runs=[dict(estimate_available=True,cost={})]),'complete')['status']
        self.assertEqual(flags['execution'],'complete')
        self.assertEqual(flags['circuit_verification'],'see_separate_check')
        self.assertFalse(flags['ranking_eligible'])

    def test_complete_history_changed_id_and_partial_copy(self):
        root=self.base/'archive'
        good=root/'jobs/job1'
        data=good/'analysis/analysis.json'
        data.parent.mkdir(parents=True)
        server.write_json(good/'job.json',dict(id='job1',name='first',created_at='2026',status='complete'))
        server.write_json(data,dict(groups=[dict(id='g',runs=[],methods=[])]))
        half=root/'jobs/job2'
        half.mkdir()
        server.write_json(half/'job.json',dict(id='job2'))
        current=server.LocalJobs(self.base/'live',history_root=root)
        self.addCleanup(current.close)
        self.assertEqual(len(current.listing()),1)
        self.assertEqual(current.history_issues[0]['code'],'incomplete_copy')
        server.write_json(data,dict(groups=[dict(id='modified',runs=[],methods=[])]))
        current.listing()
        self.assertIn("changed_or_missing",{i['code'] for i in current.history_issues})
        self.assertEqual(current.snapshot('job1')['analysis']['groups'][0]['id'],'g')
        with self.assertRaisesRegex(ValueError,'已变化'):
            current._check_history(current.snapshot('job1'))

    def test_no_phantom_job_on_failed_write(self):
        with patch.object(self.jobs,'_save',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):self.jobs.start(self.req)
        self.assertFalse(self.jobs.jobs)
        self.jobs._execute.assert_not_called()
