import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core.model_client import ModelCallError, ModelReply
from extractors.zic_01 import extract_zic_01_text, ZIC01ExtractionError
from extractors.zic_03 import extract_zic_03_text, ZIC03ExtractionError
from audit_rules.zic_03 import audit_zic_03
from platform_app.audit_service import run_unit_audits, _normalize_success
from core.audit_catalog import audit_check_scope
from core.batch_process import _classify_success
from audit_rules import dj_01, dj_10, dj_08, stb_00, fx_06, fx_11, ylbg_05

HEADER = '|资产IP|资产类型|资产型号|设备厂商|网络位置（内网/外网）|责任人|\n|---|---|---|---|---|---|\n'
ROW = '|192.0.2.1|服务器|M1|厂商|内网|张三|\n'

def reply(payload):
    return ModelReply(json.dumps(payload, ensure_ascii=False), 'fake', 1)


class Phase1AssetTests(unittest.TestCase):
    def test_missing_entire_columns_cannot_pass(self):
        fields = extract_zic_03_text('|资产IP|资产类型|\n|---|---|\n|192.0.2.1|服务器|')
        result = audit_zic_03(fields)
        self.assertFalse(result['passed'])
        self.assertEqual(result['missing_column_table_count'], 1)
        self.assertIn('责任人', result['issues'][0])
        self.assertEqual(result['incomplete_row_count'], 0)

    def test_complete_schema_optional_and_unknown_columns_can_be_blank(self):
        text = HEADER.replace('|责任人|', '|责任人|映射IP|其他IP|域名|备注|自定义说明|').replace('|---|\n', '|---|---|---|---|---|---|\n')
        fields = extract_zic_03_text(text + ROW.rstrip() + '|||||\n')
        self.assertTrue(audit_zic_03(fields)['passed'])

    def test_second_table_missing_columns_not_hidden_by_first(self):
        fields = extract_zic_03_text(HEADER + ROW + '\n|资产IP|资产类型|\n|---|---|\n|192.0.2.2|服务器|')
        self.assertFalse(audit_zic_03(fields)['passed'])

    def test_repeated_full_header_is_not_asset_record(self):
        fields = extract_zic_03_text(HEADER + ROW + HEADER + ROW)
        self.assertEqual(fields['资产记录行数'], 2)
        self.assertTrue(audit_zic_03(fields)['passed'])

    def test_duplicate_required_columns_require_review(self):
        with self.assertRaises(ZIC03ExtractionError):
            extract_zic_03_text(HEADER.replace('|责任人|', '|责任人|责任人|') + ROW)

    def test_non_asset_template_table_does_not_generate_findings(self):
        text = '|模板说明|备注|\n|---|---|\n|示例|N/A|\n\n' + HEADER + ROW
        fields = extract_zic_01_text(text)
        self.assertEqual(fields['资产清单行数'], 1)
        self.assertEqual(fields['模糊占位符'], [])

    def test_only_non_asset_tables_require_review(self):
        with self.assertRaises(ZIC01ExtractionError):
            extract_zic_01_text('|模板说明|备注|\n|---|---|\n|示例|XXX|')

    def test_real_asset_placeholder_still_fails_and_blank_rows_ignored(self):
        fields = extract_zic_01_text(HEADER + '| | | | | | |\n' + ROW.replace('M1', 'XXX'))
        self.assertEqual(fields['资产清单行数'], 1)
        self.assertEqual(fields['模糊占位符'][0]['字段'], '资产型号')

    def test_platform_exposes_missing_columns_as_business_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); parsed = root/'parsed'; parsed.mkdir()
            (parsed/'资产清单.md').write_text('|资产IP|资产类型|\n|---|---|\n|192.0.2.1|服务器|', encoding='utf-8')
            result = run_unit_audits(parsed, root/'audit', item_ids=['ZIC-03'])
            self.assertEqual(result['counts'], {'failed': 1})
            self.assertIn('缺少必填列', result['items'][0]['issues'][0])


class Phase1ModelTests(unittest.TestCase):
    def assertReview(self, result):
        self.assertIs(result.get('review_required'), True)
        self.assertFalse(result['passed'])
        self.assertEqual(_classify_success({}, result)[0], 'needs_review')

    def test_model_outages_are_review_for_all_affected_rules(self):
        reasons = [{'要素': k, '理由原文': '原文', '报告赋值': 2} for k in ('社会影响力','规模和服务范围','提供服务的重要性')]
        cases = [(dj_01, 'audit_dj_01', {'赋值理由': reasons, '评测表网络类型': '互联网云服务平台'}),
                 (dj_10, 'audit_dj_10', {'系统概述': '系统提供业务服务'}),
                 (stb_00, 'audit_stb_00', {'三同步正文': '存量系统', '图片文件': [], '三同步报告存在': True}),
                 (fx_11, 'audit_fx_11', {'脆弱性识别章节文本': '识别对象'})]
        for module, function, fields in cases:
            with self.subTest(module=module.__name__), patch.object(module, '_chat', side_effect=ModelCallError('服务超时')):
                result = getattr(module, function)(fields)
                self.assertReview(result)
                self.assertIn('服务超时', result['模型调用记录'][0]['错误'])

    def test_invalid_json_keeps_raw_reply_and_needs_review(self):
        for module, function, fields in [(dj_10,'audit_dj_10', {'系统概述':'说明'}), (stb_00,'audit_stb_00', {'三同步正文':'存量说明','图片文件':[]})]:
            with self.subTest(module=module.__name__), patch.object(module,'_chat',return_value=ModelReply('未完成的JSON{','fake',1)):
                result = getattr(module,function)(fields)
                self.assertReview(result)
                self.assertEqual(result['模型调用记录'][0]['原始输出'],'未完成的JSON{')

    def test_dj01_invalid_scores_not_coerced_or_classified_as_business_failures(self):
        elements = ('社会影响力','规模和服务范围','提供服务的重要性')
        fields = {'评测表网络类型':'互联网云服务平台','赋值理由':[{'要素':k,'理由原文':'事实','报告赋值':2} for k in elements]}
        for value in (None, True, 2.5, '2', 0, 6):
            payload = {'要素结论':[{'要素':k,'标准赋值':value,'依据':'标准'} for k in elements]}
            with self.subTest(value=value), patch.object(dj_01,'_chat',return_value=reply(payload)):
                self.assertReview(dj_01.audit_dj_01(fields))

    def test_dj01_confirmed_mismatch_still_fails(self):
        elements = ('社会影响力','规模和服务范围','提供服务的重要性')
        fields = {'评测表网络类型':'互联网云服务平台','赋值理由':[{'要素':k,'理由原文':'事实','报告赋值':2} for k in elements]}
        payload = {'要素结论':[{'要素':k,'标准赋值':3,'依据':'标准'} for k in elements]}
        with patch.object(dj_01,'_chat',return_value=reply(payload)):
            result=dj_01.audit_dj_01(fields)
        self.assertFalse(result['passed']); self.assertFalse(result.get('review_required',False))

    def test_dj10_insufficient_information_vs_confirmed_nonmatch(self):
        for uncertain in (True,False):
            with patch.object(dj_10,'_chat',return_value=reply({'是否一致':False,'需人工校核':uncertain})):
                result=dj_10.audit_dj_10({'系统概述':'业务说明'})
            self.assertEqual(bool(result.get('review_required')),uncertain)

    def test_topology_failure_and_no_recognized_ip_require_review(self):
        from audit_rules import topology_support
        fields={'拓扑图':[{'id':'1'}],'报告图片':[], '图片文件':[{'id':'1','路径':'/tmp/example.png'}],'资产IP清单':['192.0.2.1']}
        for module, function in ((dj_08,'audit_dj_08'),(fx_06,'audit_fx_06')):
            for payload in ({'节点':[],'拓扑图清晰':True}, {'节点':7}, {'节点':[], '拓扑图清晰':False}):
                with self.subTest(module=module.__name__,payload=payload), patch.object(topology_support,'_chat_with_images',return_value=reply(payload)):
                    self.assertReview(getattr(module,function)(fields))

    def test_watermark_unreadable_review_but_confirmed_missing_still_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'image.png';p.write_bytes(b'image')
            fields={'图片数量':1,'图片清单':[{'图片序号':1,'可核验':True}], '图片文件':[{'图片序号':1,'路径':str(p)}]}
            for value in (True,False,None):
                with self.subTest(value=value), patch.object(ylbg_05,'_chat_with_images',return_value=reply({'有时间水印':value})):
                    result=ylbg_05.audit_ylbg_05(fields)
                self.assertEqual(bool(result.get('review_required')),value is None)
                self.assertEqual(result['passed'],value is True)

    def test_review_reason_survives_platform_normalization(self):
        root=Path('/tmp/test')
        result=_normalize_success(item_id='DJ-10',fields={},rule_result={'passed':False,'review_required':True,'reason_code':'model_unavailable'},sources=(),fields_file=root/'f.json',result_file=root/'r.json',output_root=root,run_root=root)
        self.assertEqual(result['status'],'needs_review');self.assertEqual(result['reason_code'],'model_unavailable')

    def test_invalid_fx11_category_structure_needs_review(self):
        payload={'覆盖情况':[{'类别':[], '已覆盖':True} for _ in range(7)]}
        with patch.object(fx_11,'_chat',return_value=reply(payload)):
            self.assertReview(fx_11.audit_fx_11({'脆弱性识别章节文本':'原文'}))

    def test_invalid_dj10_review_flag_needs_review(self):
        with patch.object(dj_10,'_chat',return_value=reply({'是否一致':False,'需人工校核':'false'})):
            self.assertReview(dj_10.audit_dj_10({'系统概述':'系统概述'}))


class Phase1ScopeTests(unittest.TestCase):
    def test_shallow_checks_have_explicit_scope(self):
        for item in ['DCZ-01','DCZ-02','DCZ-03','DCZ-04','DJ-07','YJYA-02','YJYA-03','YLBG-04','FHX-04']:
            self.assertTrue(audit_check_scope(item)['description'])
        self.assertIsNone(audit_check_scope('DJ-02'))

    def test_scope_is_returned_by_api_summary_and_embedded_in_report(self):
        from platform_app.report import generate_report
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);parsed=root/'parsed';parsed.mkdir()
            result=run_unit_audits(parsed,root/'audit',item_ids=['DCZ-01'])
            self.assertEqual(result['items'][0]['check_scope']['label'],'材料存在性检查')
            report=generate_report({'audit':result},root/'report.html')
            html=report.read_text(encoding='utf-8')
            self.assertIn('check_scope',html)
