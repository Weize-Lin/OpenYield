import contextlib,hashlib,io,json,os,random,signal,socket,subprocess,sys,tempfile,time,unittest,zipfile
from pathlib import Path
import pack_saved_hold_transfer as module

class DetachedPackTests(unittest.TestCase):
    def make_app(self,root,name='request.pyz',large=False):
        data=root/'input.bin'
        if not data.exists():data.write_bytes(random.Random(17).randbytes(16*1024**2) if large else b'fixed read-only software evidence')
        plan=dict(project=str(root),expected_host=socket.gethostname().split('.')[0],files={'input.bin':dict(bytes=data.stat().st_size,mtime_ns=data.stat().st_mtime_ns,sha256=hashlib.sha256(data.read_bytes()).hexdigest())})
        app=root/name
        with zipfile.ZipFile(app,'w',zipfile.ZIP_DEFLATED) as z:z.write(module.__file__,'__main__.py');z.writestr('plan.json',json.dumps(plan))
        return app,plan
    def wait_state(self,app,wanted,timeout=12):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            p=app.with_suffix('.job.json')
            if p.exists():
                d=json.loads(p.read_text())
                if d['state'] in wanted:return d
            time.sleep(.01)
        self.fail('Timed out waiting for '+str(wanted))
    def test_disconnect_does_not_kill_worker_and_rejoin_reuses_result(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);app,plan=self.make_app(root,large=True)
            monitor=subprocess.Popen([sys.executable,str(app),'--ensure'],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True)
            worker=None
            try:
                state=self.wait_state(app,{'running','complete'});worker=state['pid']
                if state['state']=='running':self.assertNotEqual(os.getsid(worker),monitor.pid)
                os.killpg(monitor.pid,signal.SIGHUP);monitor.wait(timeout=3)
                ready=self.wait_state(app,{'complete','failed'});self.assertEqual(ready['state'],'complete')
                receipt=app.with_suffix('.files')/'pack_receipt.json';before=receipt.read_bytes()
                join=subprocess.run([sys.executable,str(app),'--ensure'],capture_output=True,text=True,timeout=3)
                self.assertEqual(join.returncode,0,join.stdout+join.stderr);self.assertIn('REUSING COMPLETED',join.stdout)
                self.assertEqual(receipt.read_bytes(),before);self.assertEqual(hashlib.sha256((root/'input.bin').read_bytes()).hexdigest(),plan['files']['input.bin']['sha256'])
            finally:
                if monitor.poll() is None:monitor.terminate();monitor.wait(timeout=3)
                if worker and module.process_running(app,worker,worker_only=True):os.kill(worker,signal.SIGTERM)
                if monitor.stdout:monitor.stdout.close()
    def test_completed_legacy_cache_is_reused_without_repacking(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);old,plan=self.make_app(root,'old.pyz');new,_=self.make_app(root,'new.pyz')
            with contextlib.redirect_stdout(io.StringIO()):module.pack(plan,old.with_suffix('.files'))
            result=subprocess.run([sys.executable,str(new),'--ensure','--previous-app',str(old)],capture_output=True,text=True,timeout=3)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertIn('REUSING PREVIOUS',result.stdout)
            self.assertEqual((old.with_suffix('.files')/'hold_missing.tar.gz').stat().st_ino,(new.with_suffix('.files')/'hold_missing.tar.gz').stat().st_ino)
    def test_interrupted_cache_is_preserved_when_explicitly_rejoined(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);app,plan=self.make_app(root);directory=app.with_suffix('.files');directory.mkdir();(directory/'hold_missing.tar.gz.partial').write_bytes(b'previous partial')
            module.save_job(app,dict(state='running',pid=-1))
            result=subprocess.run([sys.executable,str(app),'--ensure'],capture_output=True,text=True,timeout=4)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            retained=list(root.glob('request.files.interrupted_*/hold_missing.tar.gz.partial'));self.assertEqual(len(retained),1);self.assertEqual(retained[0].read_bytes(),b'previous partial')
            self.assertTrue((directory/'hold_missing.tar.gz').is_file())

if __name__=='__main__':unittest.main(verbosity=2)
