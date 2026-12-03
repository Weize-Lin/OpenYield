"""No simulation: export limits, evidence boundaries and path protections."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from workbench.core import pack_algorithm_evidence as packet


class AlgorithmPacketTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.source = self.base/'source'
        self.source.mkdir()
        self.output = self.base/'packet'

    def complete_fixture(self):
        values = {
            'run_summary.json': dict(algorithm='repository_ACS', status='budget_stopped', git_revision='frozen'),
            'run_config.json': dict(seed=1,budget=8),
            'initialization.json': dict(candidates=[],selection={}),
        }
        for name,value in values.items():
            (self.source/name).write_text(json.dumps(value))
        (self.source/'estimation_draws.csv').write_text('round,draw,log_target_density,log_proposal_density\n')
        (self.source/'samples.csv').write_text('sample,outcome\n')
        for name,keys in [
            ('estimation_0000.npz', ['samples','log_f','log_g','indicator','proposal_json']),
            ('request_0000.npz',['samples']),
        ]:
            with zipfile.ZipFile(self.source/name,'w') as archive:
                for key in keys:
                    # Presence-only inspection: arrays are deliberately not loaded.
                    archive.writestr(key+'.npy',b'not deserialized by the exporter')

    def test_whitelist_and_each_file_hash_are_preserved(self):
        self.complete_fixture()
        (self.source/'waveform.prn').write_text('large-waveform')
        (self.source/'circuit.sp').write_text('netlist')
        (self.source/'models_TT.spice').write_text('model')
        (self.source/'batch_0000').mkdir()
        (self.source/'batch_0000'/'samples.npy').write_bytes(b'not selected')
        original={p.name:p.read_bytes() for p in self.source.iterdir() if p.is_file()}
        result=packet.pack_evidence(self.source,self.output)
        self.assertEqual(result['status'],'packed')
        self.assertEqual(result['evidence_status'],'raw_files_present_not_validated')
        manifest=json.loads((self.output/'manifest.json').read_text())
        self.assertFalse(manifest['evidence']['array_deserialization_performed'])
        with zipfile.ZipFile(self.output/'algorithm_evidence.zip') as archive:
            self.assertNotIn('circuit.sp',archive.namelist())
            self.assertNotIn('waveform.prn',archive.namelist())
            self.assertNotIn('models_TT.spice',archive.namelist())
            self.assertFalse(any('batch_' in n for n in archive.namelist()))
            for entry in manifest['files']:
                data=archive.read(entry['path'])
                self.assertEqual(entry['bytes'],len(data))
                self.assertEqual(entry['sha256'],hashlib.sha256(data).hexdigest())
                self.assertEqual(data,original[entry['path']])
        self.assertTrue((self.output/'READY').is_file())
        self.assertEqual(original,{p.name:p.read_bytes() for p in self.source.iterdir() if p.is_file()})

    def test_summary_only_explicitly_reports_missing_evidence(self):
        (self.source/'run_summary.json').write_text('{}')
        result=packet.pack_evidence(self.source,self.output)
        self.assertEqual(result['evidence_status'],'evidence_incomplete')
        self.assertIn('initialization.json',result['missing_files'])
        self.assertIn('estimation_*.npz',result['missing_files'])
        self.assertIn('algorithm',result['missing_fields']['run_summary.json'])

    def test_raw_size_limit_never_publishes_partial_zip(self):
        (self.source/'run_summary.json').write_bytes(b'x'*4096)
        result=packet.pack_evidence(self.source,self.output,max_mib=.001)
        self.assertEqual(result['status'],'rejected')
        self.assertEqual(result['code'],'size_limit')
        self.assertFalse((self.output/'algorithm_evidence.zip').exists())
        self.assertFalse((self.output/'READY').exists())
        self.assertEqual(json.loads((self.output/'feedback.json').read_text())['status'],'rejected')
        self.assertEqual(sorted(p.name for p in self.output.iterdir()),['feedback.json'])

    def test_archive_overhead_limit_also_rejects(self):
        (self.source/'samples.csv').write_text('a\n')
        result=packet.pack_evidence(self.source,self.output,max_mib=100/1048576)
        self.assertEqual(result['code'],'archive_size_limit')
        self.assertFalse((self.output/'algorithm_evidence.zip').exists())

    def test_whitelisted_symlink_is_rejected_without_copy(self):
        outside=self.base/'outside.json';outside.write_text('outside secret')
        (self.source/'run_summary.json').symlink_to(outside)
        result=packet.pack_evidence(self.source,self.output)
        self.assertEqual(result['code'],'source_symlink')
        self.assertFalse((self.output/'READY').exists())
        self.assertFalse((self.output/'algorithm_evidence.zip').exists())

    def test_symlinked_source_parent_is_rejected(self):
        link=self.base/'source-link';link.symlink_to(self.source,target_is_directory=True)
        with self.assertRaises(packet.PacketError):
            packet.pack_evidence(link,self.output)
        self.assertFalse(self.output.exists())

    def test_symlinked_output_parent_is_rejected(self):
        target=self.base/'elsewhere';target.mkdir()
        link=self.base/'link';link.symlink_to(target,target_is_directory=True)
        with self.assertRaises(packet.PacketError):
            packet.pack_evidence(self.source,link/'packet')
        self.assertEqual(list(target.iterdir()),[])

    def test_input_output_overlap_is_rejected_in_both_directions(self):
        for output in [self.source,self.source/'packet',self.base]:
            with self.subTest(output=output),self.assertRaises(packet.PacketError):
                packet.pack_evidence(self.source,output)

    def test_existing_output_is_never_overwritten(self):
        self.output.mkdir();(self.output/'keep.txt').write_text('keep')
        with self.assertRaises(packet.PacketError):
            packet.pack_evidence(self.source,self.output)
        self.assertEqual((self.output/'keep.txt').read_text(),'keep')

    def test_directory_with_allowed_file_name_is_rejected(self):
        (self.source/'request_0000.npz').mkdir()
        result=packet.pack_evidence(self.source,self.output)
        self.assertEqual(result['code'],'source_not_regular')

    def test_changed_file_after_copy_is_rejected(self):
        (self.source/'run_summary.json').write_text('{}')
        original=packet._copy_member
        def mutate(root_fd,entry,archive):
            original(root_fd,entry,archive)
            (self.source/'run_summary.json').write_text('{"changed":true}')
        with mock.patch.object(packet,'_copy_member',side_effect=mutate):
            result=packet.pack_evidence(self.source,self.output)
        self.assertEqual(result['code'],'source_changed')
        self.assertFalse((self.output/'READY').exists())
        self.assertFalse((self.output/'algorithm_evidence.zip').exists())

    def test_npz_missing_density_is_reported(self):
        self.complete_fixture()
        with zipfile.ZipFile(self.source/'estimation_0000.npz','w') as archive:
            archive.writestr('samples.npy',b'data')
        result=packet.pack_evidence(self.source,self.output)
        self.assertIn('log_g',result['missing_fields']['estimation_0000.npz'])
        self.assertEqual(result['evidence_status'],'evidence_incomplete')

    def test_invalid_limit_is_rejected_without_output(self):
        for value in [0,-1,float('inf'),float('nan'),True]:
            with self.subTest(value=value),self.assertRaises(packet.PacketError):
                packet.pack_evidence(self.source,self.output,value)
        self.assertFalse(self.output.exists())


if __name__=='__main__':unittest.main()
