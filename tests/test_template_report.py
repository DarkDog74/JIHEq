import io
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from lxml import etree as E
from platform_app import report_generation as gen
from platform_app import template_report as tpl
from tests.test_report_generation import complete_draft


class TemplateFidelityTests(unittest.TestCase):
    def test_location_merged_boundary_and_optional_inputs(self):
        payload = complete_draft().model_dump()
        payload['fields'].update(roomLocation='杭州某园区A楼三层机房', boundary='边界原文', connections='对接某系统用于查询', topologyIps='旧IP输入不应输出')
        for key in ['topologyText', 'reviewer', 'change']:
            payload['fields'].pop(key, None)
        draft = gen.Draft.model_validate(payload)
        self.assertTrue(gen.validate(draft)['ready'])
        self.assertNotIn('connections', draft.fields)
        self.assertNotIn('topologyIps', draft.fields)
        with ZipFile(io.BytesIO(gen.docx_bytes(draft))) as z:
            root = E.fromstring(z.read('word/document.xml'))
            ps = root.xpath('./w:body/w:p', namespaces=tpl.NS)
            self.assertIn('杭州某园区A楼三层机房', tpl.text(ps[59]))
            self.assertNotIn('xx分公司机房', tpl.text(ps[59]))
            self.assertEqual(tpl.text(ps[61]), '')
            self.assertEqual(tpl.text(ps[65]), '边界原文\n对接某系统用于查询')
            self.assertNotIn('拓扑图内IP', tpl.text(root))
        draft.fields.pop('roomLocation')
        self.assertTrue(any(i['key'] == 'roomLocation' for i in gen.validate(draft)['issues']))

    def test_cloud_usage_is_separate_fifth_technical_subsection(self):
        draft = complete_draft()
        draft.fields.update(hardware='用户硬件部署原文', boundary='用户网络边界原文')
        for enabled in [False, True]:
            draft.fields['deployment'] = '云部署' if enabled else '物理机或虚拟机'
            draft.fields['cloudUsage'] = '独立云平台示例'
            with ZipFile(io.BytesIO(gen.docx_bytes(draft))) as z:
                root = E.fromstring(z.read('word/document.xml'))
                ps = root.xpath('./w:body/w:p', namespaces=tpl.NS)
                self.assertEqual(tpl.text(ps[63]), '用户硬件部署原文')
                self.assertIn('用户网络边界原文', tpl.text(ps[65]))
                self.assertNotIn('独立云平台示例', tpl.text(ps[65]))
                if enabled:
                    self.assertEqual(tpl.text(ps[66]), '云服务平台使用情况')
                    self.assertIn('独立云平台示例', tpl.text(ps[67]))
                    self.assertEqual(E.tostring(ps[64].find('w:pPr', tpl.NS)), E.tostring(ps[66].find('w:pPr', tpl.NS)))
                else:
                    self.assertNotIn('云服务平台使用情况', tpl.text(root))

    def test_service_area_and_users_use_only_user_entered_content(self):
        draft = complete_draft()
        draft.fields.update(area='自行填写服务范围\n范围补充', users='自行填写用户类型\n对象补充')
        with ZipFile(io.BytesIO(gen.docx_bytes(draft))) as z:
            root = E.fromstring(z.read('word/document.xml'))
            ps = root.xpath('./w:body/w:p', namespaces=tpl.NS)
            self.assertEqual(tpl.text(ps[44]), draft.fields['area'])
            self.assertEqual(tpl.text(ps[46]), draft.fields['users'])
        for key in ['business', 'area', 'users']:
            self.assertEqual(gen.FIELD_INDEX[key]['kind'], 'textarea')

    def setUp(self):
        self.original = ZipFile(io.BytesIO(tpl.load_template()))
        self.addCleanup(self.original.close)
        self.root = E.fromstring(self.original.read('word/document.xml'))

    def test_original_package_parts_are_preserved_byte_for_byte(self):
        draft = complete_draft()
        with ZipFile(io.BytesIO(gen.docx_bytes(draft))) as z:
            allowed = {'word/document.xml', 'word/header1.xml', 'word/header2.xml', 'word/settings.xml', 'word/_rels/document.xml.rels', '[Content_Types].xml'}
            for name in self.original.namelist():
                if name not in allowed and not name.startswith('word/comments'):
                    self.assertEqual(self.original.read(name), z.read(name), name)
            self.assertEqual(set(z.namelist()) - set(self.original.namelist()), {'word/media/generated_topology.png'})

    def test_source_properties_fixed_text_and_page_breaks_survive(self):
        with ZipFile(io.BytesIO(gen.docx_bytes(complete_draft()))) as z:
            generated = E.fromstring(z.read('word/document.xml'))
            for query in ['//w:sectPr', '//w:bookmarkStart']:
                old = self.root.xpath(query, namespaces=tpl.NS)
                new = generated.xpath(query, namespaces=tpl.NS)
                self.assertEqual([E.tostring(x) for x in old], [E.tostring(x) for x in new], query)
            old_ps = self.root.xpath('./w:body/w:p', namespaces=tpl.NS)
            new_ps = generated.xpath('./w:body/w:p', namespaces=tpl.NS)
            self.assertEqual(len(old_ps), len(new_ps))
            for old, new in zip(old_ps, new_ps):
                a, b = old.find('w:pPr', tpl.NS), new.find('w:pPr', tpl.NS)
                if a is not None:
                    a = deepcopy(a)
                    for highlight in a.xpath('.//w:highlight', namespaces=tpl.NS):
                        highlight.getparent().remove(highlight)
                self.assertEqual(E.tostring(a, method="c14n", exclusive=True) if a is not None else None, E.tostring(b, method="c14n", exclusive=True) if b is not None else None)
                for before, after in zip(old.findall('w:r', tpl.NS), new.findall('w:r', tpl.NS)):
                    a, b = before.find('w:rPr', tpl.NS), after.find('w:rPr', tpl.NS)
                    self.assertEqual(E.tostring(a, method="c14n", exclusive=True) if a is not None else None, E.tostring(b, method="c14n", exclusive=True) if b is not None else None)
            for index in [49, 50, 53, 76]:
                self.assertEqual(tpl.text(old_ps[index]), tpl.text(new_ps[index]), index)
            self.assertEqual(len(old_ps[85].xpath('.//w:br[@w:type="page"]', namespaces=tpl.NS)),
                             len(new_ps[85].xpath('.//w:br[@w:type="page"]', namespaces=tpl.NS)))
            self.assertEqual(E.tostring(old_ps[77]), E.tostring(new_ps[77]))  # formula drawing

    def test_headers_all_names_replaced_without_dropping_textboxes(self):
        draft = complete_draft()
        with ZipFile(io.BytesIO(gen.docx_bytes(draft))) as z:
            for name in ['word/header1.xml', 'word/header2.xml']:
                before, after = E.fromstring(self.original.read(name)), E.fromstring(z.read(name))
                self.assertEqual(len(before.xpath('//w:txbxContent', namespaces=tpl.NS)), len(after.xpath('//w:txbxContent', namespaces=tpl.NS)))
                self.assertNotIn('XXX', tpl.text(after))
                self.assertIn(draft.fields['name'], tpl.text(after))
            self.assertEqual(z.read('word/footer1.xml'), self.original.read('word/footer1.xml'))

    def test_shared_responsible_unit_replaces_both_template_duties(self):
        draft = complete_draft()
        draft.fields['responsibleUnit'] = '中国移动浙江公司网管中心网管支撑部'
        with ZipFile(io.BytesIO(gen.docx_bytes(draft))) as z:
            root = E.fromstring(z.read('word/document.xml'))
            ps = root.xpath('./w:body/w:p', namespaces=tpl.NS)
            for index in [51, 54]:
                value = tpl.text(ps[index])
                self.assertIn(draft.fields['name'], value)
                self.assertIn(draft.fields['responsibleUnit'], value)
                self.assertNotIn('中国移动支撑网浙江省业务运营支撑系统', value)
                self.assertNotIn('中国移动浙江公司信息技术部', value)
            self.assertNotIn('主管部门：', tpl.text(ps[59]))

    def test_responsible_unit_required_and_legacy_department_not_reused(self):
        draft = complete_draft()
        payload = draft.model_dump()
        payload['fields'].pop('responsibleUnit')
        payload['fields']['department'] = '旧主管部门'
        migrated = gen.Draft.model_validate(payload)
        self.assertNotIn('department', migrated.fields)
        self.assertTrue(any(i['key'] == 'responsibleUnit' for i in gen.validate(migrated)['issues']))
        self.assertNotIn('department', gen.FIELD_INDEX)

    def test_physical_and_hardware_only_replace_template_system_name(self):
        draft = complete_draft()
        payload = draft.model_dump()
        payload['fields'].update(physical='旧物理环境输入不应出现', hardware='旧硬件输入不应出现')
        draft = gen.Draft.model_validate(payload)
        self.assertNotIn('physical', gen.FIELD_INDEX)
        self.assertIn('hardware', gen.FIELD_INDEX)
        for preserve in [True, False]:
            draft.preserve_reference = preserve
            with ZipFile(io.BytesIO(gen.docx_bytes(draft))) as z:
                root = E.fromstring(z.read('word/document.xml'))
                old = self.root.xpath('./w:body/w:p', namespaces=tpl.NS)
                new = root.xpath('./w:body/w:p', namespaces=tpl.NS)
                for index in [59]:
                    expected = deepcopy(old[index])
                    tpl.replace(expected, 'xx分公司机房', draft.fields['roomLocation'])
                    tpl.replace(expected, '中国移动通信集团浙江有限公司xx分公司XXX系统', draft.fields['name'])
                    tpl.replace(expected, 'XXX系统', draft.fields['name'])
                    self.assertEqual(E.tostring(expected, method='c14n', exclusive=True),
                                     E.tostring(new[index], method='c14n', exclusive=True))
                self.assertNotIn('旧物理环境输入', tpl.text(root))
                self.assertEqual(tpl.text(new[63]), draft.fields['hardware'])

    def test_reference_override_is_explicit_and_all_facts_are_in_docx(self):
        draft = complete_draft(); draft.preserve_reference = False
        draft.fields.update(company='自定义单位第一段\n自定义单位第二段', management='本系统实际管理职责',
                            deployment='云部署', cloudUsage='测试云运营者，测试位置，192.0.2.10，租户边界，实际评估资料')
        with ZipFile(io.BytesIO(gen.docx_bytes(draft))) as z:
            root = E.fromstring(z.read('word/document.xml')); value = tpl.text(root)
            self.assertIn('自定义单位第一段', value)
            self.assertNotIn('2500 万户', value)
            self.assertIn('本系统实际管理职责', value)
            self.assertIn('测试云运营者', value)
            self.assertIn('实际评估资料', value)
            self.assertIn('192.0.2.10', value)

    def test_rows_clone_source_grid_and_cells(self):
        draft = complete_draft(); draft.assets *= 12
        draft.history = [dict(version=str(i), date='2025-01-01', author='历史作者', reviewer='历史审阅人', change='历史变更') for i in range(6)]
        with ZipFile(io.BytesIO(gen.docx_bytes(draft))) as z:
            root = E.fromstring(z.read('word/document.xml'))
            old_tables = self.root.xpath('//w:tbl', namespaces=tpl.NS)
            new_tables = root.xpath('//w:tbl', namespaces=tpl.NS)
            for old, new in zip(old_tables, new_tables):
                for key in ['tblPr', 'tblGrid']:
                    self.assertEqual(E.tostring(old.find('w:' + key, tpl.NS)), E.tostring(new.find('w:' + key, tpl.NS)))
            self.assertEqual(len(new_tables[2].findall('w:tr', tpl.NS)), 13)
            self.assertEqual(len(new_tables[0].findall('w:tr', tpl.NS)), 16)

    def test_exports_remove_comments_and_yellow_instructions(self):
        with ZipFile(io.BytesIO(gen.docx_bytes(complete_draft()))) as z:
            self.assertFalse(any(n.startswith('word/comments') for n in z.namelist()))
            root = E.fromstring(z.read('word/document.xml'))
            self.assertFalse(root.xpath('//w:commentRangeStart | //w:commentRangeEnd | //w:commentReference | //w:highlight', namespaces=tpl.NS))
            ps = root.xpath('./w:body/w:p', namespaces=tpl.NS)
            for index in [4, 37, 41, 56, 68]:
                self.assertEqual(tpl.text(ps[index]), '')
            self.assertNotIn(b'/comments', z.read('word/_rels/document.xml.rels'))
            self.assertNotIn(b'/word/comments', z.read('[Content_Types].xml'))

    def test_changed_template_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'changed.docx'; p.write_bytes(b'changed')
            with patch.object(tpl, 'TEMPLATE', p):
                with self.assertRaises(tpl.TemplateError):
                    tpl.load_template()

    def test_range_replacement_preserves_run_styles_and_embedded_break(self):
        paragraph = E.fromstring(f'<w:p xmlns:w="{tpl.NS["w"]}"><w:r><w:rPr><w:b/></w:rPr><w:t>AB</w:t></w:r><w:r><w:t>CD</w:t></w:r><w:r><w:br w:type="page"/><w:t>EF</w:t></w:r></w:p>')
        tpl.replace(paragraph, 'BCDE', '替换内容')
        self.assertEqual(tpl.text(paragraph), 'A替换内容F')
        self.assertEqual(len(paragraph.xpath('.//w:b', namespaces=tpl.NS)), 1)
        self.assertEqual(len(paragraph.xpath('.//w:br', namespaces=tpl.NS)), 1)
