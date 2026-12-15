import json,gzip,hashlib,sys,tempfile,unittest
from pathlib import Path
import numpy as np
from yield_estimation.evaluation.storage import finalize_storage,normalize_storage
from tools.saved_files import SavedPath
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import sample_audit
from verify_saved_6t_read import path_for

class FullStorageTests(unittest.TestCase):
    def test_full_waveform_bytes_hash_and_segments_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'batch_0000';p.mkdir();wave=p/'deck.sp.prn'
            raw=b'Index TIME V(Q)\n0 0 1\n1 1 0\n0 0 0\n1 1 1\nEnd of Xyce(TM) Simulation\n'
            wave.write_bytes(raw);before=sample_audit.parse_prn(wave)
            index=finalize_storage(root,dict(mode='full'))
            self.assertFalse(wave.exists());self.assertTrue(Path(str(wave)+'.gz').is_file())
            logical=path_for(root,'batch_0000/deck.sp.prn')
            self.assertTrue(logical.is_file());self.assertEqual(logical.read_bytes(),raw)
            self.assertEqual(sample_audit.sha(logical),hashlib.sha256(raw).hexdigest())
            header,blocks=sample_audit.parse_prn(logical)
            self.assertEqual(header,before[0]);self.assertEqual(len(blocks),2)
            for a,b in zip(blocks,before[1]):np.testing.assert_array_equal(a,b)
            self.assertEqual(index['errors'],[])
            second=finalize_storage(root,dict(mode='full'))
            self.assertEqual(second['files'],index['files'])  # no re-compression or synthesized rows

    def test_existing_archive_error_preserves_original_and_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as d,tempfile.TemporaryDirectory() as other:
            r=Path(d);p=r/'wave.prn';p.write_text('original');(r/'wave.prn.gz').write_bytes(b'prior')
            result=finalize_storage(r,{})
            self.assertEqual(p.read_text(),'original');self.assertEqual(len(result['errors']),1)
            external=Path(other)/'private';external.write_text('secret')
            (r/'escape.prn.gz').symlink_to(external)
            with self.assertRaisesRegex(ValueError,'symlink'):SavedPath(r/'escape.prn').read_text()
            with self.assertRaises(ValueError):path_for(r,'../other')

    def test_invalid_policy_and_uncompressed_full(self):
        for p in [dict(mode='other'),dict(compress_waveforms=1),dict(other=True)]:
            with self.assertRaises(ValueError):normalize_storage(p)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'wave.prn';p.write_bytes(b'raw')
            self.assertEqual(finalize_storage(Path(d),dict(compress_waveforms=False))['files'],[])
            self.assertEqual(p.read_bytes(),b'raw')

    def test_compact_retains_first_failure_boundary_and_all_numerics(self):
        from yield_estimation.evaluation.outcomes import MeasurementRule
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);config=dict(circuit=dict(operation='read'),threshold_ns=1.)
            rule=MeasurementRule('read',config)
            (root/'run_config.json').write_text(json.dumps(config))
            labels='sample,batch,xyce_run,'+rule.column+',outcome\n'
            for i,(value,label) in enumerate([(0.5e-9,'pass'),(.6e-9,'pass'),(1.1e-9,'timing_failure'),(.995e-9,'pass')]):
                folder=root/f'batch_{i:04d}';folder.mkdir();(folder/'wave.prn').write_bytes(b'raw waveform')
                labels+=f'{i+1},{folder.name},0,{value},{label}\n'
            p=root/'samples.csv';p.write_text(labels)
            index=finalize_storage(root,dict(mode='compact'))
            self.assertEqual(p.read_text(),labels)
            self.assertEqual(len(index['files']),3);self.assertEqual(len(index['omitted_waveforms']),1)
            self.assertEqual(index['omitted_waveforms'][0]['original'],'batch_0001/wave.prn')
