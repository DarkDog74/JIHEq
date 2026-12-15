import unittest
import json
import base64
import tempfile
from pathlib import Path
import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from unittest.mock import patch
from platform_app import assignment_recommendation as ar
from core.grading_reference import nodes, authoring_context
from tests.test_report_generation import complete_draft


class AssignmentRecommendationTests(unittest.TestCase):
    def test_guidance_accepts_html_break_as_plain_newline_without_changing_facts(self):
        rule = '|用户容量在100万以下的端局，或者<br>用户容量在200万以下的本地网|1|'
        self.assertTrue(ar.guidance_quote_matches('用户容量在100万以下的端局，或者\n用户容量在200万以下的本地网', rule))
        self.assertFalse(ar.guidance_quote_matches('用户容量在100万以上的端局，或者\n用户容量在200万以下的本地网', rule))
        self.assertFalse(ar.guidance_quote_matches('用户容量在10万以下的端局，或者\n用户容量在200万以下的本地网', rule))

    def test_table_quote_rows_must_match_whole_rows_in_same_table(self):
        rule='|类型|赋值|\n|---|---|\n|IP城域网|2|\n|IP骨干网|3|\n\n其他表\n\n|类型|赋值|\n|其他网络|4|'
        self.assertTrue(ar.guidance_quote_matches('IP城域网 | 2；IP骨干网 | 3',rule))
        self.assertFalse(ar.guidance_quote_matches('IP城域网 | 3；IP骨干网 | 2',rule))
        self.assertFalse(ar.guidance_quote_matches('IP城域网 | 2；其他网络 | 4',rule))
        self.assertFalse(ar.guidance_quote_matches('IP城域网 | 2；不存在的网络 | 3',rule))

    def test_guidance_accepts_terminal_punctuation_but_rejects_changed_threshold(self):
        fields=dict(networkType='test',unitType='test')
        context=dict(rule_text='融合核心网的规模和服务范围可根据融合核心网的用户总数量确定，如表92所示。\n用户数为1.5万以上。',resolved_classification_path=['test'],mapping_note='',source_issues=[])
        item=dict(label='用户数',instruction='请提供用户总数量',why='判断规模',quote='融合核心网的规模和服务范围可根据融合核心网的用户总数量确定。')
        reply={'elements':[dict(element=s,description='请提供用户总数量。',items=[dict(item)],note='') for s in 'IRV']}
        with patch.object(ar,'context_for',return_value=context),patch.object(ar,'call_model',return_value=reply):
            self.assertEqual(len(ar.writing_guidance(fields)['elements']),3)
            reply['elements'][0]['items'][0]['quote']='用户数为15万以上。'
            with self.assertRaisesRegex(RuntimeError,'引用无法核对'):
                ar.writing_guidance(fields)
            reply['elements'][0]['items'][0]['quote']='。'
            with self.assertRaisesRegex(RuntimeError,'引用无法核对'):
                ar.writing_guidance(fields)

    def test_writing_guidance_needs_only_classification_and_checks_quotes(self):
        fields = {'networkType':'支撑网','unitType':'业务支撑网网管系统 / 省内网管系统'}
        context = ar.context_for(fields, require_reasons=False)
        reply = {'elements':[{'element':s,'items':[{'label':'服务对象','instruction':'填写服务对象','why':'判别影响范围','quote':context['rule_text'].splitlines()[0]}],'note':''} for s in 'IRV']}
        with patch.object(ar, 'call_model', return_value=reply) as model:
            result = ar.writing_guidance(fields)
            self.assertEqual(len(result['elements']), 3)
            self.assertTrue(all(e['description'].startswith('请提供') for e in result['elements']))
            payload = json.loads(model.call_args.kwargs['messages'][1]['content'])
            self.assertEqual(payload['assignment_rules'], context['rule_text'])
            self.assertNotIn('description', payload)
            self.assertIn('一段自然、简洁的话', model.call_args.kwargs['messages'][0]['content'])
            self.assertIn('不出现章节号、条款号、表号', model.call_args.kwargs['messages'][0]['content'])
            self.assertIn('优先直接沿用该描述', model.call_args.kwargs['messages'][0]['content'])
            self.assertNotIn('依据6.11的赋值说明', model.call_args.kwargs['messages'][0]['content'])
            self.assertNotIn('source_issues', payload)
            reply['elements'][0]['items'][0]['quote'] = '不存在的标准句子'
            with self.assertRaisesRegex(RuntimeError, '引用无法核对'):
                ar.writing_guidance(fields)

    def test_writing_guidance_rejects_incomplete_model_structure(self):
        with patch.object(ar, 'call_model', return_value={'elements':[]}):
            with self.assertRaisesRegex(RuntimeError, '未完整返回'):
                ar.writing_guidance({'networkType':'支撑网','unitType':'管理支撑系统'})

    def test_minimal_guidance_allows_fixed_value_and_rejects_extra_requirements(self):
        fields = {'networkType':'支撑网','unitType':'业务支撑网网管系统 / 省内网管系统'}
        context = ar.context_for(fields, require_reasons=False)
        quote = context['rule_text'].splitlines()[0]
        reply = {'elements':[{'element':symbol,'description':'原文已明确该项赋值，无需补充其他信息。','items':[],'note':''} for symbol in 'IRV']}
        with patch.object(ar, 'call_model', return_value=reply) as model:
            result = ar.writing_guidance(fields)
            self.assertEqual(result['elements'][0]['items'], [])
            prompt = model.call_args.kwargs['messages'][0]['content']
            self.assertIn('不设最少字数', prompt)
            self.assertNotIn('数量字段写明单位、统计口径/时间', prompt)
            for extra in ['统计口径','统计时间','数据来源','截止时间']:
                reply['elements'][1].update(description='请提供用户数及'+extra, items=[dict(label='用户数',instruction='请提供用户数',why='判断规模',quote=quote)])
                result = ar.writing_guidance(fields)
                self.assertTrue(result['elements'][1]['adjusted'])
                self.assertNotIn(extra, result['elements'][1]['description'])
                self.assertFalse(result['elements'][0]['adjusted'])

    def context(self):
        fields = complete_draft().fields
        fields.update(networkType='支撑网', unitType='业务支撑网网管系统 / 省内网管系统', iReason='只服务内部人员')
        return ar.context_for(fields)

    def test_guidance_negation_is_not_an_extra_request(self):
        fields = {'networkType':'支撑网','unitType':'管理支撑系统'}
        description = '请提供系统服务用户数，无需提供统计口径、统计时间和数据来源。'
        reply = {'elements':[dict(element=s,description=description,items=[],note='') for s in 'IRV']}
        with patch.object(ar, 'call_model', return_value=reply):
            result = ar.writing_guidance(fields)
        self.assertTrue(all(not e['adjusted'] for e in result['elements']))
        self.assertTrue(all(e['description'] == description for e in result['elements']))

    def test_guidance_filters_unsafe_items_but_retains_valid_element(self):
        fields = {'networkType':'支撑网','unitType':'管理支撑系统'}
        context = ar.context_for(fields, require_reasons=False)
        quote = context['rule_text'].splitlines()[0]
        safe = dict(label='用户数',instruction='请提供服务用户数',why='判断规模',quote=quote)
        extra = dict(label='资料',instruction='请提供统计时间与数据来源',why='核实资料',quote=quote)
        reply = {'elements':[dict(element=s,description='请提供服务用户数。',items=[safe],note='') for s in 'IRV']}
        reply['elements'][1].update(description='请提供服务用户数和数据来源。',items=[safe,extra])
        with patch.object(ar, 'call_model', return_value=reply):
            result = ar.writing_guidance(fields)
        self.assertTrue(result['elements'][1]['adjusted'])
        self.assertEqual(result['elements'][1]['items'], [safe])
        self.assertIn('服务用户数',result['elements'][1]['description'])
        self.assertNotIn('数据来源',result['elements'][1]['description'])
        self.assertEqual(result['elements'][0]['description'],'请提供服务用户数。')

    def test_negation_does_not_hide_a_following_positive_request(self):
        fields = {'networkType':'支撑网','unitType':'管理支撑系统'}
        reply = {'elements':[dict(element=s,description='无需提供统计时间，但请提供数据来源。',items=[],note='') for s in 'IRV']}
        with patch.object(ar, 'call_model', return_value=reply):
            result = ar.writing_guidance(fields)
        self.assertTrue(all(e['adjusted'] for e in result['elements']))
        self.assertTrue(all('数据来源' not in e['description'] for e in result['elements']))

    def test_classification_switches_do_not_fail_for_optional_extra_advice(self):
        for node,path in nodes():
            if len(path) < 2: continue
            fields = dict(networkType=path[0]['name'], unitType=' / '.join(n['name'] for n in path[1:]))
            reply = {'elements':[dict(element=s,description='请提供数据来源和统计截止时间。',items=[],note='') for s in 'IRV']}
            with patch.object(ar, 'call_model', return_value=reply):
                result = ar.writing_guidance(fields)
            self.assertEqual(len(result['elements']),3)
            self.assertTrue(all(e['description'] for e in result['elements']))

    def reply(self, context):
        return {'elements': [{'element':key,'value':1,'reason':'测试理由'} for key in 'IRV']}

    def test_all_current_classifications_retrieve_only_explicit_scope_candidates(self):
        for node,path in nodes():
            if len(path) < 2: continue
            ctx = authoring_context(path[0]['name'], node['name'], path[1]['name'])
            self.assertEqual(ctx['rule_set_id'], node['id'])
            self.assertEqual(ctx['reference_version']['system_version'], 'V261210.1')
            self.assertFalse(ctx['fallback_to_other'])
            ids = {n['id'] for n in path}
            self.assertTrue(all(any(s['target_id'] in ids for s in r['scopes']) for r in ctx['tables']))

    def test_simple_results_do_not_require_evidence_and_blank_reason_blocks_score(self):
        context = self.context()
        result = ar.checked_result(self.reply(context), context)
        self.assertEqual(result['status'],'complete')
        self.assertTrue(all(set(item)=={'element','value','reason'} for item in result['elements']))
        context['reasons']['规模和服务范围赋值理由']=''
        result = ar.checked_result(self.reply(context), context)
        self.assertIsNone(result['elements'][1]['value'])
        self.assertIn('尚未填写',result['elements'][1]['reason'])
        self.assertEqual(result['elements'][0]['value'],1)

    def test_bad_scores_and_duplicate_elements_rejected(self):
        context = self.context(); reply = self.reply(context)
        reply['elements'][0]['value'] = True
        with self.assertRaises(RuntimeError): ar.checked_result(reply, context)

    def test_prompt_contains_only_chinese_reasons_and_rules(self):
        fields = complete_draft().fields
        fields.update(name='不发送的系统名称',overview='不发送的业务概述',users='不发送的用户信息',iReason='I理由原文',rReason='R理由原文',vReason='V理由原文')
        context = ar.context_for(fields)
        messages = ar.messages_for(context)
        payload = json.loads(messages[1]['content'])
        self.assertEqual(set(payload),{'赋值规则','赋值理由'})
        self.assertEqual(payload['赋值规则'],context['rule_text'])
        self.assertEqual(payload['赋值理由'],{'社会影响力赋值理由':'I理由原文','规模和服务范围赋值理由':'R理由原文','服务重要性赋值理由':'V理由原文'})
        self.assertNotIn('不发送的',messages[1]['content'])
        self.assertNotIn('description_evidence',messages[0]['content'])
        reply=self.reply(context);reply['elements'][0]['element']='V'
        with self.assertRaises(RuntimeError):ar.checked_result(reply,context)

    def test_missing_reason_never_calls_model(self):
        fields = complete_draft().fields
        for key in ['iReason', 'rReason', 'vReason']: fields[key] = ''
        with patch.object(ar, 'call_model') as model:
            with self.assertRaises(ValueError): ar.recommend(fields)
            model.assert_not_called()

    def test_model_timeout_returns_actionable_safe_message(self):
        config = {'base_url':'https://example.invalid/v1','model':'shared-model','api_key':'private-test-key','timeout_seconds':65}
        with patch.object(ar, 'load_model_config', return_value=config), patch.object(ar.httpx, 'post', side_effect=httpx.ReadTimeout('private upstream detail')):
            with self.assertRaisesRegex(RuntimeError, '65秒') as caught:
                ar.call_model(self.context())
            self.assertNotIn('private', str(caught.exception))

    def test_recommendation_uses_current_shared_config(self):
        context = self.context()
        config = {'base_url':'https://example.invalid/v1','chat_path':'/chat/completions','model':'first-model','api_key':'private-test-key','auth_header':'X-Model-Key','auth_scheme':'','max_tokens':6000,'timeout_seconds':65}
        response = httpx.Response(200, json={'choices':[{'message':{'content':json.dumps(self.reply(context))},'finish_reason':'stop'}]}, request=httpx.Request('POST','https://example.invalid/v1/chat/completions'))
        with patch.object(ar, 'load_model_config', return_value=config), patch.object(ar.httpx, 'post', return_value=response) as post:
            self.assertEqual(ar.call_model(context)['_model'], 'first-model')
            self.assertEqual(post.call_args.args[0], 'https://example.invalid/v1/chat/completions')
            self.assertEqual(post.call_args.kwargs['headers']['X-Model-Key'], 'private-test-key')
            config['model'] = 'changed-model'
            self.assertEqual(ar.call_model(context)['_model'], 'changed-model')
            self.assertEqual(post.call_args.kwargs['json']['model'], 'changed-model')
