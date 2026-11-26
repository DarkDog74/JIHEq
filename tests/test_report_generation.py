from __future__ import annotations

import base64
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from docx import Document
from fastapi.testclient import TestClient
from pydantic import ValidationError

from platform_app import api, report_generation as gen
from platform_app.auth import hash_password
from platform_app.database import Database


def complete_draft():
    fields = {f['key']: '真实资料待业务核对' for f in gen.FIELD_INDEX.values() if not f['cloud']}
    fields.update(name='中国移动浙江公司测试系统', unit='测试单位', version='1.0', date='2026-10-23',
                  networkType='支撑网', unitType='管理支撑系统', author='编制人', reviewer='审阅人', change='首次编制', deployment='物理机或虚拟机',
                  i='1', r='1', v='1', weights='1/3,1/3,1/3', k='1', level='1', topologyIps='192.0.2.10')
    image = Image.new('RGB', (800, 240), 'white')
    out = io.BytesIO(); image.save(out, 'PNG')
    return gen.Draft(fields=fields, confirmed=True,
                     assets=[gen.Asset(ip='192.0.2.10', type='服务器', model='虚拟机', vendor='测试厂商', location='内网', owner='负责人')],
                     topology='data:image/png;base64,' + base64.b64encode(out.getvalue()).decode())


class ReportGenerationTests(unittest.TestCase):
    def test_long_system_name_is_allowed_and_preserved(self):
        draft = complete_draft()
        draft.fields['name'] = '中国移动通信集团浙江有限公司业务支撑网网管系统网管运营应用系统'
        self.assertGreater(len(draft.fields['name']), 25)
        self.assertTrue(gen.validate(draft)['ready'])
        report = gen.export(draft, 'final')
        doc = Document(io.BytesIO(report.body))
        self.assertIn(draft.fields['name'], ''.join(cell.text for cell in doc.tables[0].rows[1].cells))
        from lxml import etree
        with zipfile.ZipFile(io.BytesIO(report.body)) as package:
            root = etree.fromstring(package.read('word/document.xml'))
            ns = {'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            height = root.xpath('./w:body/w:tbl[1]/w:tr[2]/w:trPr/w:trHeight', namespaces=ns)[0]
            self.assertEqual(height.get('{'+ns['w']+'}hRule'), 'atLeast')

    def test_writing_rules_returns_original_without_model(self):
        from platform_app import assignment_recommendation as ar
        draft = gen.Draft(fields={'networkType':'支撑网','unitType':'业务支撑网网管系统 / 省内网管系统'})
        with patch.object(ar, 'call_model') as model:
            result = gen.assignment_writing_rules(draft)
            self.assertEqual(result['rule_text'], ar.context_for(draft.fields, require_reasons=False)['rule_text'])
            model.assert_not_called()

    def test_legacy_capacity_is_merged_into_users_once(self):
        draft = complete_draft()
        payload = draft.model_dump()
        payload['fields'].update(users='内部员工', scale='100人，按注册账户统计')
        merged = gen.Draft.model_validate(payload)
        self.assertEqual(merged.fields['users'], '内部员工\n100人，按注册账户统计')
        self.assertNotIn('scale', merged.fields)
        self.assertNotIn('scale', gen.FIELD_INDEX)
        self.assertEqual(gen.Draft.model_validate_json(merged.model_dump_json()).fields['users'], merged.fields['users'])
        document = Document(io.BytesIO(gen.docx_bytes(merged)))
        self.assertIn('100人，按注册账户统计', '\n'.join(p.text for p in document.paragraphs))

    def test_classification_dropdown_paths_and_cross_type_validation(self):
        schema = gen.schema()
        self.assertEqual(len(gen.CLASSIFICATION['types']), 30)
        self.assertEqual(sum(len(v) for v in gen.UNIT_OPTIONS.values()), 119)
        self.assertIn('业务支撑网网管系统 / 其它网管系统', schema['unitOptionsByType']['支撑网'])
        self.assertIn('其他', schema['unitOptionsByType']['其他'])
        self.assertIn('其他', schema['unitOptionsByType']['集中化安全管理系统'])
        draft = complete_draft()
        draft.fields.update(networkType='支撑网', unitType='业务支撑网网管系统 / 省内网管系统')
        self.assertTrue(gen.validate(draft)['ready'])
        draft.fields['networkType'] = '固定通信网'
        self.assertTrue(any(i['key'] == 'unitType' for i in gen.validate(draft)['issues']))
        draft.fields.update(networkType='支撑网', unitType='管理支撑系统')
        self.assertTrue(gen.validate(draft)['ready'])
        draft.fields['unitType'] = '业务支撑网网管系统'
        self.assertTrue(any('继续选择B类' in i['message'] for i in gen.validate(draft)['issues']))
        draft.fields['unitType'] = '业务支撑网网管系统 / 省内网管系统'
        self.assertTrue(gen.validate(draft)['ready'])

    def test_complete_draft_and_word_contains_facts(self):
        draft = complete_draft()
        self.assertEqual(gen.validate(draft)['issues'], [])
        self.assertTrue(gen.validate(draft)['ready'])
        raw = gen.docx_bytes(draft, 'final')
        doc = Document(io.BytesIO(raw))
        text = '\n'.join(p.text for p in doc.paragraphs)
        self.assertIn(draft.fields['name'], text)
        self.assertIn('真实资料待业务核对', text)
        self.assertNotIn('待补充】', text)
        self.assertEqual(len(doc.inline_shapes), 3)  # original logo, original formula, topology
        self.assertTrue(any(t.cell(0, 0).text == '资产IP' for t in doc.tables))
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertTrue(any(n.startswith('word/media/') for n in archive.namelist()))

    def test_cloud_fields_only_apply_to_cloud(self):
        draft = complete_draft()
        self.assertFalse(any('云平台' in i['message'] for i in gen.validate(draft)['issues']))
        draft.fields['deployment'] = '云部署'
        self.assertEqual(sum(i['key'].startswith('cloud') for i in gen.validate(draft)['issues']), 1)
        draft.fields.update({f['key']: '云平台实际资料' for f in gen.FIELD_INDEX.values() if f['cloud']})
        self.assertTrue(gen.validate(draft)['ready'])
        doc = Document(io.BytesIO(gen.docx_bytes(draft)))
        self.assertIn('云平台实际资料', '\n'.join(p.text for p in doc.paragraphs))

    def test_mapping_boundaries_and_nonfinite(self):
        for factor in range(1, 6):
            draft = complete_draft(); draft.fields.update(i=str(factor), r=str(factor), v=str(factor), k='nan', level='错误')
            self.assertTrue(gen.validate(draft)['ready'])
            self.assertEqual(draft.fields['k'], str(factor))
        draft = complete_draft(); draft.fields.update(i='1', r='1', v='2', k='5', level='5')
        gen.validate(draft)
        self.assertEqual(draft.fields['k'], '1.4')
        self.assertEqual(draft.fields['level'], '1')

    def test_weight_sum_and_invalid_fractions(self):
        for value in ['0.3,0.3,0.3', '1/0,1,0', 'nan,0,1', '1,0', '-1,1,1']:
            draft = complete_draft(); draft.fields['weights'] = value
            self.assertTrue(any(i['key'] == 'weights' for i in gen.validate(draft)['issues']))

    def test_topology_asset_ip_set_and_duplicates(self):
        draft = complete_draft(); draft.fields['topologyIps'] = '192.0.2.11\ninvalid'
        self.assertEqual(sum(i['key'] == 'topologyIps' for i in gen.validate(draft)['issues']), 0)
        draft.assets.append(draft.assets[0])
        self.assertTrue(any('重复' in i['message'] for i in gen.validate(draft)['issues']))

    def test_incomplete_and_demo_cannot_be_final(self):
        self.assertFalse(gen.validate(gen.Draft())['ready'])
        draft = complete_draft(); draft.demo = True
        self.assertFalse(gen.validate(draft)['ready'])
        draft.demo = False; draft.confirmed = False
        self.assertFalse(gen.validate(draft)['ready'])

    def test_invalid_image_and_unknown_fields_are_rejected(self):
        for image in ['data:image/svg+xml;base64,PHN2Zz4=', 'data:image/png;base64,bm90YW5pbWFnZQ==']:
            with self.assertRaises(ValidationError):
                gen.Draft(topology=image)
        with self.assertRaises(ValidationError):
            gen.Draft(fields={'unknown': 'x'})


class ReportGenerationApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.db = Database(root / 'platform.db')
        password = hash_password('test-report-password')
        self.db.create_user('alice', password, 'admin'); self.db.create_user('bob', password)
        for patcher in [patch.object(api, 'db', self.db), patch.object(gen, 'STORE_PATH', root / 'reports.db'),
                        patch.dict(os.environ, {'AUDIT_COOKIE_SECURE': 'false'})]:
            patcher.start(); self.addCleanup(patcher.stop)
        self.a = TestClient(api.app); self.b = TestClient(api.app)
        self.addCleanup(self.a.close); self.addCleanup(self.b.close)

    def login(self, client, name):
        r = client.post('/api/auth/login', json={'username': name, 'password': 'test-report-password'})
        self.assertEqual(r.status_code, 200)
        client.headers['X-CSRF-Token'] = r.json()['csrf_token']

    def test_auth_csrf_and_draft_owner_isolation(self):
        self.assertEqual(self.a.get('/api/report-generation/schema').status_code, 401)
        self.login(self.a, 'alice'); self.login(self.b, 'bob')
        draft = complete_draft().model_dump()
        r = self.a.post('/api/report-generation/drafts', json=draft)
        self.assertEqual(r.status_code, 200, r.text)
        draft_id = r.json()['id']
        self.assertEqual(len(self.a.get('/api/report-generation/drafts').json()), 1)
        self.assertEqual(self.b.get('/api/report-generation/drafts').json(), [])
        path = '/api/report-generation/drafts/' + draft_id
        self.assertEqual(self.b.get(path).status_code, 404)
        self.assertEqual(self.b.put(path, json=draft).status_code, 404)
        self.assertEqual(self.a.post('/api/report-generation/validate', json=draft, headers={'X-CSRF-Token': 'bad'}).status_code, 403)
        draft['fields']['version'] = '1.1'
        self.assertEqual(self.a.put(path, json=draft).status_code, 200)
        self.assertEqual(self.a.get(path).json()['fields']['version'], '1.1')

    def test_export_is_docx_and_does_not_create_audit_jobs(self):
        self.login(self.a, 'alice')
        draft = complete_draft().model_dump()
        r = self.a.post('/api/report-generation/export?mode=final', json=draft)
        self.assertEqual(r.status_code, 200, r.text[:100] if r.status_code != 200 else '')
        self.assertTrue(r.content.startswith(b'PK'))
        self.assertIn('.docx', r.headers['content-disposition'])
        with self.db.connect() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM systems').fetchone()[0], 0)
        draft['fields']['k'] = '4'
        self.assertEqual(self.a.post('/api/report-generation/export?mode=final', json=draft).status_code, 200)
        calculated = self.a.post('/api/report-generation/validate', json=draft).json()['calculated']
        self.assertEqual(calculated['k'], '1')
        self.assertEqual(calculated['level'], '1')
        self.assertEqual(self.a.post('/api/report-generation/export?mode=draft', json=draft).status_code, 200)

    def test_exact_height_cell_overflow_is_not_silently_exported(self):
        self.login(self.a, 'alice')
        draft = complete_draft().model_dump()
        draft['fields']['change'] = '这段修订摘要超过了原模板固定单行可容纳的字数'
        response = self.a.post('/api/report-generation/export?mode=draft', json=draft)
        self.assertEqual(response.status_code, 422)
        self.assertTrue(any(i.get('capacity') for i in response.json()['detail']['issues']))
