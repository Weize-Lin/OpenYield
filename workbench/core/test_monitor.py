import json
import os
from pathlib import Path
import tempfile
import unittest
from workbench.core.monitor import observe, watch

class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'job'
        self.root.mkdir()
    def test_empty_is_unknown(self):
        self.assertEqual(observe(self.root)['overall'],'waiting_for_evidence')
    def test_nested_completion_does_not_close_suite(self):
        p=self.root/'trial';p.mkdir();(p/'state.json').write_text('{"state":"complete"}')
        self.assertEqual(observe(self.root)['overall'],'waiting_for_evidence')
    def test_root_completion_separate_from_physics(self):
        (self.root/'state.json').write_text('{"state":"complete"}')
        r=observe(self.root)
        self.assertEqual(r['overall'],'reported_finished')
        self.assertEqual(r['physical_verification'],'not_performed_by_monitor')
    def test_failure_has_reason(self):
        (self.root/'state.json').write_text('{"state":"failed","error":"bad density"}')
        r=observe(self.root)
        self.assertEqual(r['overall'],'reported_failure')
        self.assertIn('bad density',r['reported_errors'][0]['value'])
    def test_partial_and_wrong_json_types(self):
        for raw in ['{"state":','{"state":[]}','{"state":"complete","x":NaN}']:
            (self.root/'state.json').write_text(raw)
            self.assertTrue(observe(self.root)['incomplete_json'])
    def test_stale_and_bounded(self):
        (self.root/'a').write_text('x');os.utime(self.root/'a',(100,100))
        self.assertEqual(observe(self.root,now=1000)['overall'],'no_recent_output')
        (self.root/'b').write_text('x')
        self.assertTrue(observe(self.root,max_files=1)['scan_truncated'])
    def test_fresh_heartbeat_does_not_hide_stalled_output(self):
        (self.root/'data.csv').write_text('value')
        os.utime(self.root/'data.csv',(100,100))
        (self.root/'state.json').write_text('{"state":"running"}')
        os.utime(self.root/'state.json',(1000,1000))
        r=observe(self.root,now=1000)
        self.assertEqual(r['overall'],'no_recent_output')
        self.assertEqual(r['seconds_since_heartbeat'],0)
        self.assertEqual(r['seconds_since_output'],900)
    def test_observer_writes_separate_context(self):
        (self.root/'a').write_text('unchanged')
        out=Path(self.temp.name)/'observer'
        r=watch(self.root,out,pid=os.getpid(),duration=0)
        self.assertEqual(r['overall'],'process_alive_recent_output')
        self.assertTrue((out/'ai_context.json').exists())
        self.assertEqual((self.root/'a').read_text(),'unchanged')
    def test_reject_output_overlap(self):
        for out in [self.root,self.root/'observer',self.root.parent]:
            with self.assertRaises(ValueError):watch(self.root,out)
if __name__=='__main__':unittest.main()
