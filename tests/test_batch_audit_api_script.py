import argparse
import contextlib
import io
import importlib.util
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import httpx

spec = importlib.util.spec_from_file_location("batch_script", Path(__file__).resolve().parents[1]/"tools/batch_audit_api.py")
batch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch)


class BatchScriptTests(unittest.TestCase):
    def test_follow_prints_utf8_progress_and_does_not_terminate_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'batch.log';path.write_text('上传 50%\n稽核 25%\n',encoding='utf-8')
            child=Mock();child.poll.return_value=0;child.returncode=0
            stream=io.StringIO()
            with contextlib.redirect_stdout(stream):
                self.assertEqual(batch.follow_log(path,process=child),0)
            self.assertIn('上传 50%',stream.getvalue());self.assertIn('稽核 25%',stream.getvalue())
            child.terminate.assert_not_called()

    def test_follow_interrupt_only_stops_viewer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'batch.log';path.write_text('运行中\n',encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()) as output,patch.object(batch.time,'sleep',side_effect=KeyboardInterrupt):
                self.assertEqual(batch.follow_log(path),0)
            self.assertIn('没有取消后台稽核',output.getvalue())

    def test_follow_cli_needs_no_login_and_starts_no_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            args,_=self.fixture(Path(tmp))
            with patch.object(batch,'follow_log',return_value=0) as follow,patch.object(batch,'Api') as api:
                self.assertEqual(batch.main(['--root',str(args.root),'--output',str(args.output),'--follow']),0)
            follow.assert_called_once();api.assert_not_called()

    def test_foreground_logging_has_console_but_detached_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            for detached,count in [('0',2),('1',1)]:
                with patch.dict(os.environ,{'JIHE_BATCH_DETACHED':detached}),patch.object(batch.logging,'basicConfig') as config:
                    batch.setup_logging(Path(tmp))
                handlers=config.call_args.kwargs['handlers'];self.assertEqual(len(handlers),count)
                for handle in handlers:handle.close()

    @unittest.skipUnless(os.name=='nt','Windows DPAPI only')
    def test_cached_credential_is_encrypted_and_scoped(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'LOCALAPPDATA':tmp}):
            batch.save_password('http://test/jihe','user','dummy-cache-password')
            path=batch.credential_path('http://test/jihe','user')
            self.assertNotIn(b'dummy-cache-password',path.read_bytes())
            self.assertEqual(batch.cached_password('http://test/jihe','user'),'dummy-cache-password')
            self.assertIsNone(batch.cached_password('http://other/jihe','user'))
            self.assertIsNone(batch.cached_password('http://test/jihe','other'))

    @unittest.skipUnless(os.name=='nt','Windows DPAPI only')
    def test_tampered_cached_credential_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'LOCALAPPDATA':tmp}):
            batch.save_password('http://test','user','dummy')
            path=batch.credential_path('http://test','user');path.write_bytes(b'invalid')
            with self.assertRaises(OSError):batch.cached_password('http://test','user')

    def fixture(self, root):
        source=root/'source'; system=source/'部门'/'系统';system.mkdir(parents=True)
        (system/'报告.docx').write_bytes(b'document')
        output=root/'results';output.mkdir()
        args=argparse.Namespace(root=source,output=output,base_url='http://test/chuilei/jihe',username='tester',poll=1,max_wait=0)
        return args,system

    def test_discovery_depth_and_temp_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            args,system=self.fixture(Path(tmp));(system/'~$报告.docx').write_text('temp')
            (system/'.hidden').mkdir();(system/'.hidden'/'fake.docx').write_text('fake')
            self.assertEqual(batch.discover(args.root,2),[system])
            self.assertEqual(len(batch.material_files(system)),1)

    def test_complete_http_workflow_and_resume_does_not_recreate(self):
        with tempfile.TemporaryDirectory() as tmp:
            args,system=self.fixture(Path(tmp));calls=[]
            def handler(request):
                calls.append((request.method,request.url.path))
                if request.url.path.endswith('/auth/login'):return httpx.Response(200,json={'csrf_token':'csrf'})
                self.assertEqual(request.headers['X-CSRF-Token'],'csrf')
                if request.url.path.endswith('/upload'):
                    self.assertEqual(request.read(),b'document')
                    self.assertEqual(request.url.params['relative_path'],'报告.docx')
                    return httpx.Response(200,json={'ok':True})
                if request.url.path.endswith('/upload/finish'):return httpx.Response(200,json={'source_path':'/server/system'})
                if request.url.path.endswith('/jobs'):return httpx.Response(202,json={'id':'j1'})
                if request.url.path.endswith('/summary'):return httpx.Response(200,json={'audit':{'counts':{'failed':2,'needs_review':1}}})
                if request.url.path.endswith('/report'):return httpx.Response(200,content=b'<html>report</html>')
                return httpx.Response(200,json={'id':'j1','status':'completed_with_errors'})
            api=batch.Api(args.base_url,'tester','password-not-saved')
            api.client.close();api.client=httpx.Client(transport=httpx.MockTransport(handler))
            try:
                api.login()
                self.assertEqual(batch.run_batch(args,api,[system]),0)
                count=len(calls)
                self.assertEqual(batch.run_batch(args,api,[system]),0)
                self.assertEqual(len(calls),count)
                text=(args.output/'state.json').read_text(encoding='utf-8')
                self.assertNotIn('password-not-saved',text);self.assertNotIn('csrf',text)
                self.assertEqual(len(list(args.output.rglob('稽核报告.html'))),1)
            finally:api.close()

    def test_ambiguous_submission_reconciles_existing_history(self):
        api=Mock();api.json.return_value={'total':1,'items':[{'id':'j1','source_path':'/server/s'}]}
        self.assertEqual(batch.reconcile_submission(api,{'server_source':'/server/s'}),'j1')
        api.json.return_value={'total':0,'items':[]}
        with self.assertRaisesRegex(RuntimeError,'未重复创建'):batch.reconcile_submission(api,{'server_source':'/server/s'})

    def test_network_failure_during_submission_is_not_retried(self):
        calls=[]
        def handler(request):
            calls.append(request)
            raise httpx.ReadTimeout('uncertain')
        api=batch.Api('http://test','user','pass');api.client.close()
        api.client=httpx.Client(transport=httpx.MockTransport(handler))
        try:
            with self.assertRaises(httpx.ReadTimeout):api.json('POST','/api/jobs',json={'source_path':'s'})
            self.assertEqual(len(calls),1)
        finally:api.close()

    def test_expired_session_refreshes_once(self):
        times={'get':0}
        def handler(request):
            if request.url.path.endswith('/auth/login'):return httpx.Response(200,json={'csrf_token':'new'})
            times['get']+=1
            return httpx.Response(401 if times['get']==1 else 200,json={})
        api=batch.Api('http://test','user','pass');api.client.close()
        api.client=httpx.Client(transport=httpx.MockTransport(handler))
        try:self.assertEqual(api.json('GET','/api/health'),{});self.assertEqual(times['get'],2)
        finally:api.close()

    def test_changed_inputs_rejected_on_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            args,system=self.fixture(Path(tmp))
            batch.save_json(args.output/'state.json',{'root':str(args.root),'base_url':args.base_url,'username':args.username,
                   'systems':{'部门/系统':{'fingerprint':'different','phase':'done'}}})
            with self.assertRaisesRegex(ValueError,'材料发生变化'):batch.run_batch(args,Mock(),[system])

    def test_second_process_cannot_use_same_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'lock'
            with batch.batch_lock(path):
                with self.assertRaises(RuntimeError):
                    with batch.batch_lock(path):pass
            with batch.batch_lock(path):pass

    def test_busy_service_waits_then_only_creates_one_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            args,system=self.fixture(Path(tmp));api=Mock();submissions=[]
            def request(method,path,**kwargs):
                if path.endswith('/finish'):return {'source_path':'/server/system'}
                if path=='/api/jobs':
                    submissions.append(1)
                    if len(submissions)==1:raise batch.ApiError(409,'busy')
                    return {'id':'j1'}
                return {'status':'failed','error':'worker failure'}
            api.json.side_effect=request
            with patch.object(batch.time,'sleep'):
                self.assertEqual(batch.run_batch(args,api,[system]),1)
            state=json.loads((args.output/'state.json').read_text(encoding='utf-8'))
            self.assertEqual(state['systems']['部门/系统']['job_id'],'j1')
            self.assertEqual(state['systems']['部门/系统']['phase'],'failed')

    def test_detached_child_can_login_and_check_mock_service(self):
        # Isolated loopback server and dummy credentials; never creates real audit jobs.
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send_json(self,data):
                data=json.dumps(data).encode()
                self.send_response(200);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_json({'csrf_token':'dummy-csrf'})
            def do_GET(self):self.send_json({'ok':True,'audit_item_count':2})
        with tempfile.TemporaryDirectory() as tmp:
            args,_=self.fixture(Path(tmp))
            server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            environment=os.environ.copy();environment['JIHE_PASSWORD']='dummy-test-password'
            environment['PYTHONUTF8']='1';environment['PYTHONIOENCODING']='utf-8'
            try:
                result=subprocess.run([sys.executable,str(Path(batch.__file__).resolve()),'--root',str(args.root),
                    '--output',str(args.output),'--base-url',f'http://127.0.0.1:{server.server_port}',
                    '--background','--follow','--check'],env=environment,capture_output=True,timeout=15)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertIn('连接成功'.encode('utf-8'),result.stdout)
                for _ in range(100):
                    if (args.output/'connection_check.json').exists():break
                    time.sleep(0.1)
                self.assertTrue((args.output/'connection_check.json').exists())
                self.assertNotIn('dummy-test-password',(args.output/'batch.log').read_text(encoding='utf-8'))
                # Wait until child exits and releases log file before TemporaryDirectory cleanup.
                for _ in range(100):
                    try:
                        with batch.batch_lock(args.output/'batch.lock'):break
                    except RuntimeError:time.sleep(0.1)
            finally:
                server.shutdown();server.server_close();thread.join(timeout=3)


if __name__=='__main__':unittest.main()
