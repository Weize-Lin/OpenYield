"""The documented script launch must work without a preconfigured PYTHONPATH."""
import os,subprocess,sys,tempfile,unittest
from pathlib import Path
class DirectStartup(unittest.TestCase):
    def test_verification_adapter_imports_from_script_directory(self):
        root=Path(__file__).resolve().parents[3]
        env=dict(os.environ);env.pop('PYTHONPATH',None)
        with tempfile.TemporaryDirectory() as d:
            code="import sys;sys.path.insert(0,"+repr(str(root/'workbench/fusion'))+");import sample_verification;print(sample_verification.SavedPath.__module__)"
            result=subprocess.run([sys.executable,'-c',code],cwd=d,env=env,capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('tools.saved_files',result.stdout)
