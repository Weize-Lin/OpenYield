from pathlib import Path
import copy,hashlib,json,tempfile,unittest
import audit_saved_hold as a

class LocalResumeTests(unittest.TestCase):
    def fixture(self,root):
        raw=root/'run/curve.prn';raw.parent.mkdir();raw.write_bytes(b'fixed saved observation')
        repo=Path(a.__file__).resolve().parents[1]
        names=['tools/hold_polyline_geometry.py','tools/verify_saved_6t_read.py','tools/verify_saved_operation.py','tools/sample_audit.py','tools/check_saved_read_control.py','workbench/fusion/sample_verification.py']
        config=root/'workflow.json';config.write_text(json.dumps(dict(tool_hashes={x:a.sha(repo/x) for x in names})))
        r=dict(id='1',run='run',method='mc',seed=1,sample='1',batch='batch_0000',row=0,phase='estimation',original_label='pass',original_v=.34,threshold_v=.32765,curve_checked=True,comparison='支持原判断')
        original=dict(sample='1',hold_snm_v='.34',outcome='pass')
        e=dict(original_record=original,verifier_result=dict(sources=dict(waveform=dict(file=str(raw),sha256=a.sha(raw)))))
        p=root/'prior.jsonl';p.write_text(json.dumps(dict(record=r,evidence=e))+'\n')
        return r,original,p,config,raw
    def test_matching_completed_record_is_reused(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);r,o,p,c,raw=self.fixture(root);reader=a.ResumeRecords(p,root,c)
            self.assertEqual(reader.next(r,o)['record'],r);self.assertIsNone(reader.next(r,o));reader.finish();self.assertEqual(reader.count,1)
    def test_changed_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);r,o,p,c,raw=self.fixture(root);raw.write_bytes(b'changed');reader=a.ResumeRecords(p,root,c)
            try:
                with self.assertRaisesRegex(ValueError,'Prior source changed'):reader.next(r,o)
            finally:reader.stream.close()
    def test_original_label_or_order_change_is_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);r,o,p,c,raw=self.fixture(root);reader=a.ResumeRecords(p,root,c);changed=dict(r,original_label='margin_failure')
            try:
                with self.assertRaisesRegex(ValueError,'identity differs'):reader.next(changed,o)
            finally:reader.stream.close()
    def test_previous_rule_hash_change_is_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);r,o,p,c,raw=self.fixture(root);data=json.loads(c.read_text());data['tool_hashes']['tools/hold_polyline_geometry.py']='0'*64;c.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,'dependency changed'):a.ResumeRecords(p,root,c)

if __name__=='__main__':unittest.main(verbosity=2)
