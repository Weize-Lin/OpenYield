import contextlib,hashlib,io,json,os,socket,tarfile,tempfile,unittest
from pathlib import Path
from audit_saved_hold import classify_record
from complete_hold_transfer import install_archive
from pack_saved_hold_transfer import pack

class WorkflowTests(unittest.TestCase):
    def test_missing_and_boundary_are_distinct(self):
        self.assertEqual(classify_record(dict(comparison='证据不足',missing_files=['a.prn'])),'缺材料未核验')
        r=dict(timing_observation='boundary_unresolved',evidence=dict(simulation=dict(state='completed_by_saved_evidence'),threshold_binding=dict(state='bound')))
        self.assertEqual(classify_record(dict(comparison='证据不足'),r),'材料齐全但边界无法确定')
    def test_incomplete_solver_is_other_insufficient(self):
        r=dict(timing_observation='boundary_unresolved',evidence=dict(simulation=dict(state='not_confirmed'),threshold_binding=dict(state='bound')))
        self.assertEqual(classify_record(dict(comparison='证据不足'),r),'其他证据不足')
    def test_conflict_not_relabelled_as_missing(self):
        self.assertEqual(classify_record(dict(comparison='存在冲突',missing_files=['a.prn'])),'存在冲突')
    def test_real_file_pack_verify_install_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);source=root/'source';source.mkdir();destination=root/'dest';destination.mkdir()
            p=source/'batch_0000/a.prn';p.parent.mkdir();p.write_bytes(b'fixed software fixture\n'*32)
            spec=dict(bytes=p.stat().st_size,mtime_ns=p.stat().st_mtime_ns,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
            plan=dict(project=str(source),expected_host=socket.gethostname().split('.')[0],files={'batch_0000/a.prn':spec})
            before=p.read_bytes()
            with contextlib.redirect_stdout(io.StringIO()) as output:
                receipt=pack(plan,root/'pack');r=install_archive(root/'pack/hold_missing.tar.gz',plan,destination)
                duplicate=install_archive(root/'pack/hold_missing.tar.gz',plan,destination)
            self.assertEqual(receipt['new_solver_calls'],0);self.assertEqual(r['installed'],1);self.assertEqual(duplicate['already_identical'],1)
            self.assertEqual(p.read_bytes(),before);self.assertEqual((destination/'batch_0000/a.prn').read_bytes(),before)
            self.assertIn('SERVER PACK',output.getvalue());self.assertIn('LOCAL VERIFY',output.getvalue())
            (destination/'batch_0000/a.prn').write_bytes(b'other existing original')
            with contextlib.redirect_stdout(io.StringIO()),self.assertRaisesRegex(ValueError,'refusing overwrite'):
                install_archive(root/'pack/hold_missing.tar.gz',plan,destination)
    def test_source_hash_mismatch_stops_pack(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=root/'a.prn';p.write_bytes(b'fixture')
            plan=dict(project=str(root),expected_host=socket.gethostname().split('.')[0],files={'a.prn':dict(bytes=p.stat().st_size,mtime_ns=p.stat().st_mtime_ns,sha256='0'*64)})
            with contextlib.redirect_stdout(io.StringIO()),self.assertRaisesRegex(RuntimeError,'Historical source SHA mismatch'):pack(plan,root/'pack')

if __name__=='__main__':unittest.main(verbosity=2)
