import json
import unittest
from pathlib import Path
from unittest.mock import patch

from core import grading_reference as ref
from audit_rules.dj_02 import level_for_k
from audit_rules.dj_01 import audit_dj_01
from core.model_client import ModelReply


class GradingReferenceTests(unittest.TestCase):
    def test_complete_snapshot_and_relationship_integrity(self):
        data = ref.load_reference()
        self.assertEqual(data['counts'], dict(network_types=34,a_units=102,b_units=27,
            leaf_units=122,evaluation_rules=164,evaluation_conditions=452,scope_links=182,grade_mappings=5))
        entries = {n['id']: (n, p) for n,p in ref.nodes()}
        self.assertEqual(len(entries), 163)
        rules = data['evaluation_rules']
        self.assertEqual(len({r['id'] for r in rules}),164)
        self.assertEqual(sum(len(r['items']) for r in rules),452)
        self.assertEqual(sum(len(r['scopes']) for r in rules),182)
        for r in rules:
            for s in r['scopes']:
                self.assertEqual(s['path_ids'], [n['id'] for n in entries[s['target_id']][1]])
                self.assertEqual(s['path_names'], [n['name'] for n in entries[s['target_id']][1]])
            for item in r['items']:
                self.assertIn(item['score'], range(1,6))
                self.assertEqual(item['is_unconditional'],item['condition_text'] is None)

    def test_compatibility_catalogs_are_generated_from_same_snapshot(self):
        root=Path(__file__).resolve().parents[1]
        for name in ['Reference_documents/系统类型划分.json','templates/system-classification.json']:
            data=json.loads((root/name).read_text('utf-8'))
            self.assertEqual(data['tree'],ref.taxonomy()['tree'])

    def test_new_types_and_codes_are_preserved(self):
        for name in ['人工智能平台','算力/算网平台','卫星互联网（物联网）','VPN/零信任/VPDN系统']:
            self.assertIn(name,ref.taxonomy()['types'])
        for node,path in ref.nodes():
            if node['code'] is not None:
                self.assertRegex(node['code'],r'^\d{8}$')

    def test_ambiguous_names_and_unknowns_never_fall_back(self):
        self.assertIsNone(ref.resolve('其他', network='集中化安全管理系统', a_unit='不存在的父类'))
        self.assertIsNone(ref.resolve('魔法系统'))
        self.assertEqual(ref.context_for_keyword('魔法系统')['候选赋值规则'],[])
        with self.assertRaises(ValueError):
            ref.authoring_context('固定通信网','管理支撑系统','管理支撑系统')

    def test_format_normalization_and_exact_matching(self):
        self.assertIsNotNone(ref.resolve('卫星互联网(物联网)'))
        self.assertIsNone(ref.resolve('云服务'))
        self.assertIsNotNone(ref.resolve('5G核心网'))

    def test_scope_candidates_cannot_leak_sibling_or_other_network(self):
        node,path=ref.resolve('5G核心网')
        rules=ref.rules_for(path)
        allowed={n['id'] for n in path}
        self.assertTrue(rules)
        self.assertTrue(all(any(s['target_id'] in allowed for s in r['scopes']) for r in rules))
        text=ref.render_rules(rules,path)
        self.assertIn('对于同时满足多种赋值条件',text)
        self.assertNotIn('互联网云服务平台',text)

    def test_grade_mapping_boundaries(self):
        for k,grade in [(1,1),(1.499,1),(1.5,2),(2.499,2),(2.5,3),
                        (3.999,3),(4,4),(4.499,4),(4.5,5),(5,5),(.9,None),(5.1,None)]:
            self.assertEqual(level_for_k(k),grade)

    def test_missing_element_configuration_cannot_be_filled_by_model(self):
        context=ref.context_for_keyword('互联网云服务平台')
        context['候选赋值规则']=[r for r in context['候选赋值规则'] if r['element']=='social_impact']
        fields={'评测表网络类型':'互联网云服务平台','赋值理由':[
            {'要素':label,'理由原文':'示例','报告赋值':2} for label in ['社会影响力','规模和服务范围','提供服务的重要性']]}
        reply=ModelReply(text=json.dumps({'要素结论':[{'要素':r['要素'],'标准赋值':2,'依据':'伪造'} for r in fields['赋值理由']]}),model='fake',elapsed_ms=1)
        with patch('audit_rules.dj_01.context_for_keyword',return_value=context), patch('audit_rules.dj_01._chat',return_value=reply):
            result=audit_dj_01(fields)
        self.assertTrue(result['review_required'])
        self.assertFalse(result['passed'])

    def test_authenticated_api_uses_same_version(self):
        from platform_app.api import grading_reference
        result=grading_reference({'id':'test'})
        self.assertEqual(result['metadata'],ref.load_reference()['metadata'])
        self.assertEqual(result['counts']['evaluation_conditions'],452)

    def test_source_service_importance_label_is_accepted(self):
        fields={'评测表网络类型':'互联网云服务平台','赋值理由':[
            {'要素':label,'理由原文':'示例','报告赋值':2} for label in ['社会影响力','规模和服务范围','提供服务的重要性']]}
        payload={'要素结论':[{'要素':r['要素'].replace('提供服务','所提供服务'),'标准赋值':2,'依据':'测试'} for r in fields['赋值理由']]}
        with patch('audit_rules.dj_01._chat',return_value=ModelReply(json.dumps(payload), 'fake',1)):
            self.assertTrue(audit_dj_01(fields)['passed'])

    def test_dj10_has_no_local_output_cap_and_accepts_new_path(self):
        from audit_rules import dj_10
        payload={'是否一致':True,'匹配层级':'A类单元','网络类型':'VPN/零信任/VPDN系统',
                 'A类单元':'VPN/零信任/VPDN系统','B类单元':None,'判断依据':'零信任接入'}
        with patch.object(dj_10,'_chat',return_value=ModelReply(json.dumps(payload),'fake',1)) as chat:
            result=dj_10.audit_dj_10({'系统概述':'零信任接入系统'})
        self.assertIsNone(chat.call_args.kwargs['max_tokens'])
        self.assertTrue(result['passed'])
