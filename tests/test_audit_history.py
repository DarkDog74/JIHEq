from __future__ import annotations

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from platform_app import api
from platform_app.auth import hash_password
from platform_app.database import Database
from platform_app.job_manager import JobManager
from platform_app import worker
from platform_app.worker import _archive_result, _preserve_previous_result


class AuditHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.password = hash_password('history-fixture-password')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = Database(self.root / 'state/platform.db')
        self.admin = self.db.create_user('admin', self.password, 'admin')
        self.alice = self.db.create_user('alice', self.password)
        self.bob = self.db.create_user('bob', self.password)
        for name, value in [('db', self.db), ('jobs', JobManager(self.db))]:
            p = patch.object(api, name, value); p.start(); self.addCleanup(p.stop)
        p = patch.dict(os.environ, {'AUDIT_COOKIE_SECURE': 'false'}); p.start(); self.addCleanup(p.stop)
        self.client = TestClient(api.app); self.addCleanup(self.client.close)
        self.login('alice')

    def login(self, name):
        r = self.client.post('/api/auth/login', json={'username': name, 'password': 'history-fixture-password'})
        self.assertEqual(r.status_code, 200)

    def seed(self, ident='old', owner=None, system='system', status='completed', snapshot=True, name='历史系统'):
        owner = owner or self.alice
        directory = self.root / system
        directory.mkdir(exist_ok=True)
        self.db.upsert_system(system_id=system, source_path=str(self.root / ('source-'+system)), display_name=name,
                              department='网络部', output_dir=str(directory), owner_user_id=owner['id'])
        self.db.create_job({'id': ident, 'system_id': system, 'source_path': 'deleted source', 'owner_user_id': owner['id']})
        self.db.update_job(ident, status=status)
        summary = {'schema_version': '1.0', 'job_id': ident, 'generated_at': '2026-11-12T10:00:00+08:00',
                   'system': {'id': system, 'name': name, 'department': '网络部', 'source_path': 'deleted source'},
                   'parse': {'file_count': 1, 'failed_file_count': 0},
                   'audit': {'item_count': 1, 'counts': {'passed': 1}, 'items': [
                       {'item_id': 'DJ-01', 'status': 'passed', 'item_name': '定级', 'message': ident,
                        'fields_file': 'audits/DJ-01/fields.json', 'result_file': 'audits/DJ-01/result.json'}]}}
        (directory/'summary.json').write_text(json.dumps(summary, ensure_ascii=False), encoding='utf-8')
        (directory/'汇总报告.html').write_text('<html>report</html>', encoding='utf-8')
        evidence = directory/'audits/DJ-01'; evidence.mkdir(parents=True, exist_ok=True)
        (evidence/'fields.json').write_text(json.dumps({'version': ident}), encoding='utf-8')
        (evidence/'result.json').write_text(json.dumps({'version': ident}), encoding='utf-8')
        result = _archive_result(directory, self.db.path, ident) if snapshot else directory/'summary.json'
        self.db.update_job(ident, result_path=str(result))
        return result

    def test_history_pagination_returns_older_than_twelve_and_stable_order(self):
        for i in range(25): self.seed('job-%02d' % i)
        first = self.client.get('/api/history?limit=20').json()
        second = self.client.get('/api/history?limit=20&offset=20').json()
        self.assertEqual(first['total'], 25)
        self.assertEqual(len(first['items']), 20)
        self.assertEqual(len(second['items']), 5)
        self.assertEqual(first['items'][0]['id'], 'job-24')
        self.assertEqual(len({x['id'] for x in first['items']+second['items']}), 25)

    def test_new_outcomes_and_material_groups_survive_job_api_and_report(self):
        path = self.seed('review', status='completed_with_errors')
        data = json.loads(path.read_text(encoding='utf-8'))
        data['audit']['items'] = [
            {'item_id': 'ZIC-02', 'item_name': '资产类型', 'status': 'skipped', 'reason_code': 'missing_document', 'message': '未执行', 'source_documents': [], 'issues': [], 'extracted_summary': []},
            {'item_id': 'STB-00', 'item_name': '三同步材料', 'status': 'needs_review', 'reason_code': 'needs_review', 'message': '需人工校核', 'source_documents': [], 'issues': [], 'extracted_summary': []},
        ]
        data['audit']['material_checks'] = [{'material': '资产清单', 'status': 'missing', 'message': '材料缺失', 'files': [], 'affected_items': ['ZIC-02'], 'blocked_items': ['ZIC-02']}]
        data['audit']['item_count'] = 2
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        response = self.client.get('/api/jobs/review/summary')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['audit']['counts'], {'skipped': 1, 'needs_review': 1})
        self.assertEqual(payload['audit']['material_checks'][0]['material'], '资产清单')
        report = path.parent / '汇总报告.html'
        self.assertIn(self.root, report.parents)
        report.unlink()
        download = self.client.get('/api/jobs/review/report')
        self.assertEqual(download.status_code, 200)
        self.assertIn('material_checks', download.text)
        self.assertIn("skipped:'未执行'", download.text)

    def test_owner_isolation_covers_history_summary_detail_report_and_admin(self):
        self.seed()
        for username in ('bob', 'admin'):
            self.login(username)
            self.assertEqual(self.client.get('/api/history').json()['total'], 0)
            for suffix in ('summary', 'audits/DJ-01', 'report'):
                self.assertEqual(self.client.get('/api/jobs/old/'+suffix).status_code, 404)

    def test_search_matches_name_id_and_literals(self):
        self.seed('task-123', name='网络%_系统')
        self.assertEqual(self.client.get('/api/history', params={'search':'%_'}).json()['total'], 1)
        self.assertEqual(self.client.get('/api/history', params={'search':'task-123'}).json()['total'], 1)
        self.assertEqual(self.client.get('/api/history', params={'search':"' OR 1=1 --"}).json()['total'], 0)

    def test_snapshot_summary_and_evidence_survive_rerun_and_source_deletion(self):
        old = self.seed('old')
        self.seed('new')
        data = self.client.get('/api/jobs/old/summary')
        self.assertEqual(data.status_code, 200)
        self.assertEqual(data.json()['job_id'], 'old')
        detail = self.client.get('/api/jobs/old/audits/DJ-01').json()
        self.assertEqual(detail['fields']['version'], 'old')
        self.assertEqual(detail['result']['version'], 'old')
        self.assertEqual(self.client.get('/api/jobs/old/report').status_code, 200)
        self.assertEqual(json.loads(old.read_text())['job_id'], 'old')

    def test_latest_legacy_result_is_available_but_overwritten_legacy_is_not(self):
        self.seed('old', snapshot=False)
        self.seed('new', snapshot=False)
        self.assertEqual(self.client.get('/api/jobs/old/summary').status_code, 404)
        self.assertEqual(self.client.get('/api/jobs/new/summary').status_code, 200)
        flags = {x['id']:x['result_available'] for x in self.client.get('/api/history').json()['items']}
        self.assertEqual(flags, {'old':False, 'new':True})

    def test_latest_legacy_without_job_marker_can_be_opened(self):
        path = self.seed(snapshot=False)
        data = json.loads(path.read_text()); del data['job_id']
        path.write_text(json.dumps(data), encoding='utf-8')
        self.assertEqual(self.client.get('/api/jobs/old/summary').status_code, 200)

    def test_failed_or_cancelled_job_does_not_expose_previous_system_result(self):
        self.seed('old')
        self.seed('failed', status='failed', snapshot=False)
        self.seed('cancelled', status='cancelled', snapshot=False)
        for ident in ('failed', 'cancelled'):
            self.assertEqual(self.client.get('/api/jobs/'+ident+'/summary').status_code, 404)
        self.assertEqual(self.client.get('/api/jobs/old/summary').status_code, 200)

    def test_missing_or_corrupt_result_shown_unavailable(self):
        path = self.seed()
        path.write_text('broken', encoding='utf-8')
        self.assertFalse(self.client.get('/api/history').json()['items'][0]['result_available'])
        path.unlink()
        self.assertEqual(self.client.get('/api/jobs/old/summary').status_code, 404)

    def test_anonymous_and_pagination_validation(self):
        for params in ({'limit':0}, {'limit':101}, {'offset':-1}, {'search':'x'*201}):
            self.assertEqual(self.client.get('/api/history', params=params).status_code, 422)
        with TestClient(api.app) as anonymous:
            self.assertEqual(anonymous.get('/api/history').status_code, 401)

    def test_snapshot_never_overwrites_existing_archive(self):
        path = self.seed()
        with self.assertRaises(FileExistsError):
            _archive_result(path.parent, self.db.path, 'old')

    def test_surviving_legacy_result_is_preserved_without_changing_completed_time(self):
        self.seed('old', snapshot=False)
        timestamp = self.db.get_job('old')['updated_at']
        system = self.db.get_system('system')
        self.assertTrue(_preserve_previous_result(self.db, system))
        self.assertFalse(_preserve_previous_result(self.db, system))
        self.assertEqual(self.db.get_job('old')['updated_at'], timestamp)
        self.seed('new', snapshot=False)
        self.assertEqual(self.client.get('/api/jobs/old/summary').json()['job_id'], 'old')

    def test_worker_completion_archives_both_legacy_and_new_run(self):
        self.seed('old', snapshot=False)
        self.db.create_job({'id':'next', 'system_id':'system', 'source_path':str(self.root/'source'), 'owner_user_id':self.alice['id']})
        parse = SimpleNamespace(analysis={'files':[]}, failed_files=[], exit_code=0)
        def audits(_parsed, output, **kwargs):
            output.mkdir(parents=True)
            return {'item_count':0, 'counts':{}, 'items':[]}
        with patch.object(worker, 'STAGING_ROOT', self.root/'staging'), \
             patch.object(worker, 'append_event'), \
             patch.object(worker, 'preview_source', return_value={'recognized_count':0, 'category_counts':{}}), \
             patch.object(worker, 'run_unit_parse', return_value=parse), \
             patch.object(worker, 'run_unit_audits', side_effect=audits):
            self.assertEqual(worker.run_job('next', self.db.path), 0)
        for ident in ('old', 'next'):
            job = self.db.get_job(ident)
            self.assertEqual(job['status'], 'completed')
            self.assertNotEqual(Path(job['result_path']).parent, self.root/'system')
            self.assertEqual(self.client.get('/api/jobs/'+ident+'/summary').json()['job_id'], ident)


if __name__ == '__main__':
    unittest.main()
