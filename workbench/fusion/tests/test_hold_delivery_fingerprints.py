"""Focused offline rule-identity tests; public fixtures, never a solver."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import test_sample_verification as fixtures
import sample_verification as web

ROOT=Path(__file__).resolve().parents[3]

class FingerprintTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.SampleWebTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root
        self.verifier=web.verifier(ROOT)

    def start(self):
        with patch.object(self.fixture.jobs,'verification_source',return_value={'git_revision':'software-fixture'}), patch('subprocess.Popen',side_effect=AssertionError('no external process')):
            return self.fixture.start(['replay-point-38'])

    def folder(self,data):
        return self.fixture.checks.folder(self.fixture.identifier,data['id'])

    def test_web_records_all_calculation_modules_and_adapter(self):
        data=self.start()
        expected={'tools/verify_saved_6t_read.py','tools/sample_audit.py', 'tools/saved_files.py','tools/check_saved_read_control.py','tools/verify_saved_operation.py','tools/hold_polyline_geometry.py','workbench/fusion/sample_verification.py'}
        self.assertEqual(set(data['tool_hashes']),expected)
        for name in expected:self.assertEqual(data['tool_hashes'][name],web.sha(ROOT/name))

    def test_each_changed_calculation_or_adapter_hash_is_rejected(self):
        data=self.start();folder=self.folder(data);original_sha=web.sha
        for name in data['tool_hashes']:
            with self.subTest(dependency=name):
                def changed(path):return '0'*64 if Path(path).resolve()==(ROOT/name).resolve() else original_sha(path)
                output=self.root/('changed-'+Path(name).stem)
                with patch.object(web,'sha',side_effect=changed), self.assertRaisesRegex(ValueError,'规则指纹已变化'):
                    web.replay_saved_check(folder/'check.json',output)
                self.assertFalse(output.exists())

    def test_legacy_hold_without_geometry_hash_is_explicit_and_unchanged(self):
        data=self.start();folder=self.folder(data)
        data['tool_hashes'].pop('tools/hold_polyline_geometry.py')
        web.save(folder/'check.json',data)
        manifest=web.load(folder/'manifest.json');manifest['cases'][0]['contract']={'operation':'hold_snm'}
        web.save(folder/'manifest.json',manifest)
        before={p.name:p.read_bytes() for p in folder.iterdir() if p.is_file()}
        with patch.object(self.verifier,'verify',side_effect=AssertionError('reject before judging')), self.assertRaisesRegex(ValueError,'旧保持裕量核验记录未保存几何模块规则指纹'):
            web.replay_saved_check(folder/'check.json',self.root/'legacy-hold-replay')
        self.assertEqual(before,{p.name:p.read_bytes() for p in folder.iterdir() if p.is_file()})
        self.assertFalse((self.root/'legacy-hold-replay').exists())

    def test_normal_replay_preserves_results_and_recorded_hashes(self):
        data=self.start();folder=self.folder(data);before=(folder/'check.json').read_bytes();output=self.root/'normal-replay'
        with patch('subprocess.Popen',side_effect=AssertionError('no external process')):
            web.replay_saved_check(folder/'check.json',output)
        result=web.load(output/'evidence.json')
        self.assertEqual(result['results'],data['results'])
        self.assertEqual(result['tool_hashes'],data['tool_hashes'])
        self.assertEqual((folder/'check.json').read_bytes(),before)

    def test_legacy_non_hold_does_not_acquire_invented_geometry_hash(self):
        data=self.start();folder=self.folder(data);data['tool_hashes'].pop('tools/hold_polyline_geometry.py');web.save(folder/'check.json',data)
        output=self.root/'legacy-read-replay';web.replay_saved_check(folder/'check.json',output)
        self.assertNotIn('tools/hold_polyline_geometry.py',web.load(output/'evidence.json')['tool_hashes'])

    def test_cli_native_index_records_adapter_dependency(self):
        source=self.fixture.native_fixture();output=self.root/'native-cli'
        argv=['verify_saved_6t_read.py','--run-dir',str(source),'--output-dir',str(output)]
        with patch.object(sys,'argv',argv), contextlib.redirect_stdout(io.StringIO()), patch('subprocess.Popen',side_effect=AssertionError('no external process')):
            self.verifier.main()
        result=web.load(output/'evidence.json')
        self.assertEqual(result['input_adapter_hashes'],{'workbench/fusion/sample_verification.py':web.sha(ROOT/'workbench/fusion/sample_verification.py')})

    def test_cli_records_dynamic_geometry_dependency(self):
        output=self.root/'direct-cli'
        argv=['verify_saved_6t_read.py','--manifest',str(self.fixture.source/'manifest.json'),'--output-dir',str(output)]
        with patch.object(sys,'argv',argv), contextlib.redirect_stdout(io.StringIO()), patch('subprocess.Popen',side_effect=AssertionError('no external process')):
            self.verifier.main()
        result=web.load(output/'evidence.json')
        self.assertEqual(set(result['dependency_hashes']),set(self.verifier.CALCULATION_DEPENDENCIES))
        self.assertEqual(result['dependency_hashes']['hold_polyline_geometry.py'],web.sha(ROOT/'tools/hold_polyline_geometry.py'))
        self.assertEqual(result['verifier_sha256'],web.sha(ROOT/'tools/verify_saved_6t_read.py'))

if __name__=='__main__':unittest.main(verbosity=2)
