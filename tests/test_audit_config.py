import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from fastapi.testclient import TestClient
from platform_app import api, audit_config, audit_service, job_manager, worker
from platform_app.auth import hash_password
from platform_app.database import Database


class AuditConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.password = hash_password('config-fixture-password')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = Database(self.root/'state/db.sqlite')
        self.admin = self.db.create_user('admin', self.password, 'admin')
        self.db.create_user('alice', self.password)
        for obj, key, value in [(audit_config,'CONFIG_PATH',self.root/'audit_items.json'), (api,'db',self.db), (api,'jobs',job_manager.JobManager(self.db))]:
            p=patch.object(obj,key,value); p.start(); self.addCleanup(p.stop)
        p=patch.dict(os.environ,{'AUDIT_COOKIE_SECURE':'false','AUDIT_URL_PREFIX':''});p.start();self.addCleanup(p.stop)
        self.client=TestClient(api.app); self.addCleanup(self.client.close)
        self.login('admin')

    def login(self, name):
        r=self.client.post('/api/auth/login',json={'username':name,'password':'config-fixture-password'})
        self.assertEqual(r.status_code,200)
        self.client.headers['X-CSRF-Token']=r.json()['csrf_token']

    def test_defaults_disable_nineteen_fx_and_fhx05(self):
        data=self.client.get('/api/audit-config').json()
        self.assertEqual(data['total_count'],54)
        self.assertEqual(data['enabled_count'],34)
        self.assertEqual(len(data['disabled_ids']),20)
        self.assertIn('FHX-05',data['disabled_ids'])
        self.assertFalse(any(x.startswith('FX-') for x in audit_service.paired_item_ids()))
        self.assertEqual(self.client.get('/api/health').json()['audit_item_count'],34)

    def test_save_enable_risk_persists_and_updates_health(self):
        r=self.client.put('/api/audit-config',json={'disabled_ids':[],'revision':0})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()['enabled_count'],54)
        self.assertTrue(audit_config.CONFIG_PATH.is_file())
        self.assertEqual(audit_service.paired_item_ids(),audit_service.available_item_ids())

    def test_unknown_all_disabled_and_stale_update_rejected(self):
        for ids in (['NO-01'],audit_service.available_item_ids(),['ZM-01']):
            self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':ids,'revision':0}).status_code,422)
        self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':[],'revision':0}).status_code,200)
        self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':['DJ-01'],'revision':0}).status_code,409)
        self.assertEqual(self.client.get('/api/audit-config').json()['disabled_ids'],[])

    def test_admin_only_auth_and_csrf(self):
        self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':[],'revision':0},headers={'X-CSRF-Token':''}).status_code,403)
        self.login('alice')
        self.assertEqual(self.client.get('/api/audit-config').status_code,403)
        self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':[],'revision':0}).status_code,403)
        with TestClient(api.app) as anonymous:
            self.assertEqual(anonymous.get('/api/audit-config').status_code,401)

    def test_disabled_risk_result_remains_readable(self):
        output=self.root/'old'; output.mkdir()
        self.db.upsert_system(system_id='old',source_path='/old',display_name='old',department='x',output_dir=str(output),owner_user_id=self.admin['id'])
        (output/'summary.json').write_text(json.dumps({'audit':{'items':[{'item_id':'FX-01','status':'passed'}]}}),encoding='utf-8')
        self.assertEqual(self.client.get('/api/systems/old/audits/FX-01').status_code,200)

    def test_job_selection_is_frozen_at_creation(self):
        source=self.root/'source'; source.mkdir()
        manager=job_manager.JobManager(self.db)
        descriptor={'source_path':str(source),'system_id':'s1','output_dir':str(self.root/'out')}
        with patch.object(manager,'describe_source',return_value=descriptor), patch.object(job_manager.subprocess,'Popen',return_value=SimpleNamespace(pid=123)), patch.object(job_manager.threading,'Thread'):
            job=manager.create_job(str(source),owner_user_id=self.admin['id'])
        captured=json.loads(job['audit_item_ids'])
        self.assertEqual(len(captured),34)
        audit_config.save_config(audit_service.available_item_ids(),[],0)
        self.assertEqual(len(audit_service.paired_item_ids()),54)
        self.assertEqual(json.loads(self.db.get_job(job['id'])['audit_item_ids']),captured)

    def test_worker_uses_job_selection_even_after_settings_change(self):
        output=self.root/'result'
        self.db.upsert_system(system_id='s1',source_path='/source',display_name='s1',department='x',output_dir=str(output),owner_user_id=self.admin['id'])
        self.db.create_job({'id':'job','system_id':'s1','source_path':'/source','audit_item_ids':json.dumps(['FX-01']),'owner_user_id':self.admin['id']})
        parse=SimpleNamespace(analysis={'files':[]},failed_files=[],exit_code=0)
        with patch.object(worker,'STAGING_ROOT',self.root/'stage'), patch.object(worker,'append_event'), patch.object(worker,'preview_source',return_value={'recognized_count':0,'category_counts':{}}), patch.object(worker,'run_unit_parse',return_value=parse), patch.object(worker,'run_unit_audits',return_value={'item_count':0,'counts':{},'items':[]}) as run:
            self.assertEqual(worker.run_job('job',self.db.path),0)
        self.assertEqual(run.call_args.kwargs['item_ids'],['FX-01'])
        self.assertIsNone(run.call_args.kwargs.get('on_item_ready'))


if __name__=='__main__': unittest.main()
