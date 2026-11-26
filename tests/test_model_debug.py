import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import httpx
from platform_app import model_debug as debug, assignment_recommendation as ar
from tests.test_report_generation import ReportGenerationApiTests, complete_draft


class ModelDebugTests(unittest.TestCase):
    def test_full_request_response_and_timeout_are_redacted(self):
        with self.assertRaises(RuntimeError), debug.capture('debug-owner', 'test'):
            debug.request('https://example.invalid/chat?token=other-secret', {'messages':[{'content':'完整提示词'}], 'max_tokens':30000}, {'Authorization':'Bearer test-private-key'}, 'test-private-key')
            debug.update(raw_response=json.dumps({'content':'full output test-private-key','usage':{'total_tokens':123}}), response_status=200)
            raise RuntimeError('model timeout test-private-key')
        record=debug.list_for('debug-owner')[0]
        self.assertEqual(record['status'],'error')
        self.assertEqual(record['request']['body']['max_tokens'],30000)
        self.assertIn('完整提示词',str(record))
        self.assertIn('full output',record['raw_response'])
        self.assertNotIn('test-private-key',json.dumps(record))
        self.assertNotIn('other-secret',json.dumps(record))

    def test_concurrent_owners_are_isolated_and_normal_users_not_recorded(self):
        def run(owner):
            with debug.capture(owner,'test'):
                debug.update(raw_response=owner)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(run,['owner-a','owner-b']))
        self.assertEqual(debug.list_for('owner-a')[0]['raw_response'],'owner-a')
        self.assertEqual(debug.list_for('owner-b')[0]['raw_response'],'owner-b')
        with debug.capture(None,'no recording'):
            debug.update(raw_response='do not save')
        self.assertEqual(debug.list_for(None),[])

    def test_transport_retains_malformed_raw_output(self):
        config={'base_url':'https://example.invalid/v1','model':'test-model','api_key':'private-key','timeout_seconds':5}
        response=httpx.Response(200,text='not json; original raw output',request=httpx.Request('POST','https://example.invalid'))
        with patch.object(ar,'load_model_config',return_value=config),patch.object(ar.httpx,'post',return_value=response):
            with self.assertRaises(RuntimeError), debug.capture('malformed-owner','test'):
                ar.call_model({'rule_set_id':'test'},messages=[dict(role='system',content='system'),dict(role='user',content='user')])
        record=debug.list_for('malformed-owner')[0]
        self.assertEqual(record['raw_response'],response.text)
        self.assertEqual(record['status'],'error')


class ModelDebugApiTests(unittest.TestCase):
    setUp=ReportGenerationApiTests.setUp
    login=ReportGenerationApiTests.login

    def test_admin_sees_actual_request_and_full_length_failure_response(self):
        self.login(self.a,'alice')
        config=dict(base_url='https://example.invalid/v1',model='actual-model',api_key='private-api-key',max_tokens=30000,timeout_seconds=5)
        raw=dict(choices=[dict(message=dict(content='',reasoning_content='完整返回'+('长内容'*2000)+'private-api-key尾部标记'),finish_reason='length')],usage=dict(completion_tokens=30000))
        response=httpx.Response(200,json=raw,request=httpx.Request('POST','https://example.invalid'))
        with patch.object(ar,'load_model_config',return_value=config),patch.object(ar.httpx,'post',return_value=response):
            result=self.a.post('/api/report-generation/recommend',json=complete_draft().model_dump())
        self.assertEqual(result.status_code,502)
        trace=self.a.get('/api/report-generation/model-traces').json()[0]
        self.assertEqual(trace['request']['body']['max_tokens'],30000)
        self.assertEqual(trace['request']['body']['model'],'actual-model')
        self.assertEqual(len(trace['request']['body']['messages']),2)
        self.assertEqual(trace['finish_reason'],'length')
        self.assertIn('尾部标记',trace['raw_response'])
        self.assertIn('30000',trace['raw_response'])
        self.assertNotIn('private-api-key',json.dumps(trace))

    def test_admin_only_and_current_owner_only(self):
        path='/api/report-generation/model-traces'
        self.assertEqual(self.a.get(path).status_code,401)
        self.login(self.a,'alice');self.login(self.b,'bob')
        self.assertEqual(self.b.get(path).status_code,403)
        with patch.object(ar,'recommend',side_effect=RuntimeError('test transport failure')):
            self.assertEqual(self.a.post('/api/report-generation/recommend',json=complete_draft().model_dump()).status_code,502)
            self.assertEqual(self.b.post('/api/report-generation/recommend',json=complete_draft().model_dump()).status_code,502)
        records=self.a.get(path).json()
        self.assertEqual(len(records),1)
        self.assertEqual(records[0]['error'],'test transport failure')
        self.assertEqual(records[0]['operation'],'赋值分数推荐')
        self.assertEqual(debug.list_for('unrelated-admin'),[])
