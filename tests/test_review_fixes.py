from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from audit_rules.dj_09 import audit_dj_09
from audit_rules import stb_00, stb_04
from core.model_client import ModelReply
from extractors.dj_09 import DJ09ExtractionError, extract_asset_table_text
from extractors.stb_00 import extract_stb_00_data
from extractors.zic_02 import extract_zic_02_text
from extractors.zic_03 import extract_zic_03_text
from platform_app.audit_service import run_unit_audits


HEADER = '| 资产IP | 资产类型 | 资产型号 | 设备厂商 | 网络位置 | 责任人 |\n| --- | --- | --- | --- | --- | --- |\n'
def table(ip):
    return HEADER + f'| {ip} | 服务器 | M1 | 厂商A | 内网 | 张三 |\n'


class MaterialCheckRegressionTests(unittest.TestCase):
    def test_unsupported_asset_table_is_grouped_as_format_issue_without_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed=Path(tmp)/'parsed';parsed.mkdir()
            (parsed/'资产清单.md').write_text('| 设备名称 | 数量 |\n| --- | --- |\n| 服务器 | 1 |',encoding='utf-8')
            callback=Mock()
            result=run_unit_audits(parsed,Path(tmp)/'audits',item_ids=['ZIC-02','ZIC-03'],on_item_ready=callback)
            self.assertEqual(result['counts'],{'needs_review':2})
            self.assertEqual(result['material_checks'][0]['status'],'format_error')
            callback.assert_not_called()

    def test_three_sync_review_is_not_narrated_as_business_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed=Path(tmp)/'parsed';parsed.mkdir()
            (parsed/'三同步.md').write_text('本年度扩容',encoding='utf-8')
            (parsed/'三同步.json').write_text(json.dumps({'text_file':'三同步.md'}),encoding='utf-8')
            (parsed/'文件分析.json').write_text(json.dumps({'files':[{'source':'设备清单.xlsx'}]}),encoding='utf-8')
            callback=Mock()
            with patch.object(stb_00,'_chat',return_value=ModelReply('{"场景":"新改扩","依据":"扩容"}','fake',1)):
                result=run_unit_audits(parsed,Path(tmp)/'audits',item_ids=['STB-00'],on_item_ready=callback)
            self.assertEqual(result['items'][0]['status'],'needs_review')
            self.assertNotIn('failed',result['counts'])
            callback.assert_not_called()

    def test_shared_missing_material_is_grouped_and_models_and_rules_are_not_called(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed = Path(tmp) / 'parsed'; parsed.mkdir()
            callback = Mock()
            with patch('platform_app.audit_service.get_rule_spec') as rules:
                result = run_unit_audits(parsed, Path(tmp)/'audits', item_ids=['ZIC-01','ZIC-02','ZIC-03'], on_item_ready=callback)
            rules.assert_not_called(); callback.assert_not_called()
            self.assertEqual(result['counts'], {'skipped': 3})
            self.assertEqual(len(result['material_checks']), 1)
            self.assertEqual(result['material_checks'][0]['blocked_items'], ['ZIC-01','ZIC-02','ZIC-03'])
            self.assertTrue(all(not row['issues'] for row in result['items']))

    def test_failed_parse_is_not_reported_as_unuploaded_material(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed = Path(tmp)/'parsed'; parsed.mkdir()
            (parsed/'文件分析.json').write_text(json.dumps({'files':[{'status':'failed','category_name':'资产清单','source':'assets.xlsx'}]}),encoding='utf-8')
            result=run_unit_audits(parsed,Path(tmp)/'audits',item_ids=['ZIC-02'])
            self.assertEqual(result['material_checks'][0]['status'],'parse_failed')
            self.assertEqual(result['items'][0]['reason_code'],'blocked_by_parse_error')

    def test_all_missing_dependencies_are_reported_and_unrelated_item_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed=Path(tmp)/'parsed';parsed.mkdir()
            (parsed/'资产清单.md').write_text(table('10.0.0.1'),encoding='utf-8')
            result=run_unit_audits(parsed,Path(tmp)/'audits',item_ids=['ZIC-02','DJ-09'])
            self.assertEqual([r['status'] for r in result['items']],['passed','skipped'])
            self.assertEqual(result['items'][1]['blocked_materials'],['定级报告'])

    def test_multiple_matches_require_review_without_calling_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed=Path(tmp)/'parsed';parsed.mkdir()
            for name in ('资产清单A.md','资产清单B.md'):(parsed/name).write_text(table('10.0.0.1'),encoding='utf-8')
            callback=Mock()
            result=run_unit_audits(parsed,Path(tmp)/'audits',item_ids=['ZIC-02'],on_item_ready=callback)
            self.assertEqual(result['items'][0]['status'],'needs_review')
            callback.assert_not_called()

    def test_directory_material_checks_also_skip_missing_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            parsed=Path(tmp)/'parsed';parsed.mkdir()
            callback=Mock()
            result=run_unit_audits(parsed,Path(tmp)/'audits',item_ids=['DCZ-01'],on_item_ready=callback)
            self.assertEqual(result['items'][0]['status'],'skipped')
            self.assertEqual(len(result['material_checks']),3)
            callback.assert_not_called()


class AssetReviewRegressionTests(unittest.TestCase):
    def test_shared_empty_required_fields_are_not_treated_as_complete(self):
        rows=extract_asset_table_text(table('10.0.0.1'),'资产清单')
        rows[0]['责任人']=''
        result=audit_dj_09({'全量资产清单':rows,'定级报告末尾资产':rows})
        self.assertFalse(result['passed'])
        self.assertIn('责任人',result['issues'][0])

    def test_inventory_import_template_is_recognized_as_material(self):
        from parsing_engine.service import _classify_preview
        self.assertEqual(_classify_preview(Path('资产信息导入模板.xlsx')),('2.3','资产清单'))

    def test_virtual_resource_catalog_and_presentation_variants(self):
        for label in ['虚拟机','云主机','大模型资源','ＩＭＳ设备','plc设备','服务器\u200b']:
            with self.subTest(label=label):
                result=extract_zic_02_text(f'| 资产类型 |\n| --- |\n| {label} |')
                self.assertEqual(result['不在资产类型划分标准表的类型'],[])

    def test_business_near_matches_are_not_silently_accepted(self):
        for label in ['数据库','其他应用软件（含自研和第三方开放）','未知类型']:
            self.assertTrue(extract_zic_02_text(f'| 资产类型 |\n| --- |\n| {label} |')['不在资产类型划分标准表的类型'])

    def test_optional_ip_and_domain_fields_can_all_be_empty(self):
        text='| 资产IP | 映射IP（选填） | 其他IP | 域名 | 资产类型 | 责任人 | 备注 |\n| --- | --- | --- | --- | --- | --- | --- |\n| 10.0.0.1 | | | | 服务器 | 张三 | |'
        self.assertEqual(extract_zic_03_text(text)['不完整资产记录'],[])
        broken=text.replace('张三','')
        self.assertEqual(extract_zic_03_text(broken)['不完整资产记录'][0]['缺失字段'],['责任人'])

    def test_asset_appendix_combines_split_tables_and_excludes_next_appendix(self):
        text='# 报告\n附：系统资产清单\n'+table('10.0.0.1')+'\n续表\n'+table('10.0.0.2')+'\n附：其他示例\n'+table('10.0.0.99')
        rows=extract_asset_table_text(text,'定级报告',prefer_last=True)
        self.assertEqual([r['资产IP'] for r in rows],['10.0.0.1','10.0.0.2'])

    def test_common_tail_table_cannot_hide_missing_front_assets(self):
        inventory=extract_asset_table_text(table('10.0.0.1')+'\n'+table('10.0.0.2'),'资产清单')
        report=extract_asset_table_text('附：资产信息\n'+table('10.0.0.2'),'定级报告',prefer_last=True)
        result=audit_dj_09({'全量资产清单':inventory,'定级报告末尾资产':report})
        self.assertFalse(result['passed']);self.assertEqual(result['missing_in_report_count'],1)

    def test_actual_asset_appendix_takes_precedence_over_body_example(self):
        report='# 示例资产清单\n'+table('10.0.0.99')+'\n# 正文结束\n附：系统资产清单\n'+table('10.0.0.1')
        rows=extract_asset_table_text(report,'定级报告',prefer_last=True)
        self.assertEqual([row['资产IP'] for row in rows],['10.0.0.1'])

    def test_partial_later_table_is_not_silently_ignored(self):
        with self.assertRaisesRegex(DJ09ExtractionError,'缺少字段'):
            extract_asset_table_text('附：资产清单\n'+table('10.0.0.1')+'\n| 资产IP | 资产类型 |\n| --- | --- |\n| 10.0.0.2 | 服务器 |','定级报告',prefer_last=True)

    def test_multiple_unscoped_report_tables_are_ambiguous(self):
        with self.assertRaisesRegex(DJ09ExtractionError,'边界'):
            extract_asset_table_text(table('10.0.0.1')+'\n'+table('10.0.0.2'),'定级报告',prefer_last=True)


class ThreeSyncReviewRegressionTests(unittest.TestCase):
    def test_unmatched_excel_files_are_kept_for_manual_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'三同步.md').write_text('本年度扩容',encoding='utf-8')
            (root/'文件分析.json').write_text(json.dumps({'files':[{'source':'材料/设备清单.xlsx'},{'source':'~$三同步报告清单.xlsx'}]}),encoding='utf-8')
            fields,_=extract_stb_00_data({'text_file':'三同步.md'},root)
            self.assertFalse(fields['三同步报告清单存在'])
            self.assertEqual(fields['Excel候选文件'],['材料/设备清单.xlsx'])
            with patch.object(stb_00,'_chat',return_value=ModelReply('{"场景":"新改扩","依据":"本年度扩容"}','fake',1)):
                result=stb_00.audit_stb_00(fields)
            self.assertTrue(result['review_required']);self.assertFalse(result['passed'])

    def test_existing_named_checklist_wins_over_other_excel(self):
        fields={'三同步正文':'本年度扩容','图片文件':[],'三同步报告存在':True,'三同步报告清单存在':True,'Excel候选文件':['其他.xlsx']}
        with patch.object(stb_00,'_chat',return_value=ModelReply('{"场景":"新改扩","依据":"扩容"}','fake',1)):
            self.assertTrue(stb_00.audit_stb_00(fields)['passed'])

    def test_stamp_has_no_organization_requirement_and_unknown_goes_to_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'page.png';path.write_bytes(b'image')
            fields={'has_images':True,'图片文件':[{'路径':str(path)}]}
            for found,expected in [(True,True),(False,False),(None,False)]:
                with self.subTest(found=found), patch.object(stb_04,'_create_stamp_detail_images',return_value=[]), patch.object(stb_04,'_chat_with_images',return_value=ModelReply(json.dumps({'发现印章':found,'印文':'其他单位','依据':'盖章区域证据'}),'fake',1)):
                    result=stb_04.audit_stb_04(fields)
                    self.assertEqual(result['passed'],expected)
                    self.assertEqual(result.get('review_required',False),found is None)
