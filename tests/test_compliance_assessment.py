import base64
from contextlib import closing
from copy import deepcopy
import io
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi import HTTPException
from pydantic import ValidationError
from platform_app import compliance_assessment as form
from platform_app import report_generation as gen


def complete(network='支撑网', unit='管理支撑系统', level=3):
    draft = form.ComplianceDraft(name='演示系统', networkType=network, unitType=unit, level=level)
    data = form.describe(draft)
    draft.templateKey, draft.templateSha = data['name'], data['sha']
    for item in data['items']:
        draft.answers[item['key']] = form.Answer(answer='是', evidence='已按本检查点落实，证明内容仅为开发测试。', scopeLevel=2 if item['scopeMissing'] else None)
    return draft


class ComplianceTests(unittest.TestCase):
    def test_every_source_workbook_and_selectable_classification_resolves(self):
        sources = list((form.ROOT/'compliance').glob('*.xlsx'))
        self.assertEqual(len(sources), 40)
        all_items = []
        for path in sources:
            data = form.parse_template(path.stem.split('－',1)[1])
            self.assertTrue(data['items'])
            self.assertEqual(len({i['code'] for i in data['items']}), len(data['items']))
            all_items.extend(data['items'])
        self.assertEqual(len(all_items), 5897)
        self.assertEqual(sum(i['scopeMissing'] for i in all_items), 7)
        unsupported = []
        for network, rows in form.CLASSIFICATION['tree'].items():
            for row in rows:
                for unit in ([row['A类单元']+' / '+b for b in row['B类单元']] or [row['A类单元']]):
                    try:
                        self.assertTrue(form.describe(form.Selection(networkType=network, unitType=unit))['items'])
                    except HTTPException as error:
                        self.assertEqual(error.status_code, 422)
                        self.assertEqual(error.detail, '当前单元尚无对应的符合性评测表模板')
                        unsupported.append((network,unit))
        # New classification data does not create new compliance workbooks.
        self.assertEqual(unsupported, [
            ('VPN/零信任/VPDN系统','VPN/零信任/VPDN系统'),
            ('卫星互联网（物联网）','地面段'),('卫星互联网（物联网）','空间段'),
            ('算力/算网平台','算力服务平台'),('算力/算网平台','算力数据中心'),
            ('算力/算网平台','算网调度平台/算力网络平台')])

    def test_dedicated_templates_and_ambiguous_other_are_contextual(self):
        self.assertEqual(form.resolve(form.Selection(networkType='移动通信网',unitType='5G多接入边缘计算平台'))[0],'5G边缘计算平台')
        for network, row in [('集中化安全管理系统', '其他'), ('其他','其他')]:
            valid = [u for u in gen.UNIT_OPTIONS[network] if u.split(' / ')[-1] == row]
            self.assertTrue(valid)
            self.assertEqual(form.resolve(form.Selection(networkType=network,unitType=valid[0]))[0],network)
        with self.assertRaises(HTTPException): form.resolve(form.Selection(networkType='域名服务系统',unitType='随意输入'))

    def test_merged_scope_and_three_point_one_three_point_two_use_grade_three(self):
        draft = complete(network='固定通信网',unit='固定通信网本地网 / 端局',level=2)
        data = form.describe(draft)
        fractional = [i for i in data['items'] if '3.1' in i['scope'] or '3.2' in i['scope']]
        self.assertTrue(fractional)
        self.assertTrue(all(i['minLevel']==3 and not i['applicable'] for i in fractional))
        draft.level=3
        self.assertTrue(all(i['applicable'] and i['proofRequired'] for i in form.describe(draft)['items'] if i['key'] in {r['key'] for r in fractional}))
        sync=complete(network='同步网',unit=gen.UNIT_OPTIONS['同步网'][-1],level=3)
        self.assertTrue(all(i['applicable'] for i in form.describe(sync)['items'] if '3.2' in i['scope']))
        # A merged B range must inherit its real anchor rather than the previous row's grade.
        web=form.parse_template('网上营业厅')
        self.assertEqual(next(i for i in web['items'] if i['row']==128)['minLevel'],2)

    def test_minimum_evidence_manual_na_and_unknown_scope_cannot_bypass_validation(self):
        draft=complete()
        self.assertTrue(form.validate(draft)['ready'])
        item=next(i for i in form.describe(draft)['items'] if i['applicable'])
        draft.answers[item['key']]=form.Answer(answer='不适用')
        issues=form.validate(draft)['issues']
        self.assertTrue(any('不适用说明' in i['message'] for i in issues))
        self.assertTrue(any('证明内容或附件' in i['message'] for i in issues))
        transmission=complete('传送网',gen.UNIT_OPTIONS['传送网'][-1],2)
        missing=next(i for i in form.describe(transmission)['items'] if i['scopeMissing'])
        transmission.answers[missing['key']].scopeLevel=None
        self.assertTrue(any('原表适用范围缺失' in i['message'] for i in form.validate(transmission)['issues']))

    def test_wrong_answer_and_stale_template_rejected(self):
        with self.assertRaises(ValidationError): form.Answer(answer='否')
        draft=complete(); draft.templateSha='0'*64
        self.assertFalse(form.validate(draft)['ready'])
        with self.assertRaises(HTTPException): form.export(draft,mode='draft')

    def test_excel_styles_merges_numbering_and_grade_exclusions(self):
        draft=complete(level=2); data=form.describe(draft)
        raw=form.workbook_bytes(draft,data)
        with ZipFile(form.template_path(data['name'])) as original, ZipFile(io.BytesIO(raw)) as result:
            self.assertEqual(original.read('xl/styles.xml'),result.read('xl/styles.xml'))
            for sheet in data['sheets']:
                before=form.xml(original.read(sheet['part'])); after=form.xml(result.read(sheet['part']))
                self.assertEqual([m.get('ref') for m in before.findall(f'{{{form.S}}}mergeCells/{{{form.S}}}mergeCell')], [m.get('ref') for m in after.findall(f'{{{form.S}}}mergeCells/{{{form.S}}}mergeCell')])
                for i in data['items']:
                    cell=lambda c: after.find(f'.//{{{form.S}}}c[@r="{c}{i["row"]}"]')
                    self.assertEqual(form.cell_text(cell('A'),[]),i['code'])
                    self.assertEqual(form.cell_text(cell('H'),[]),'是' if i['applicable'] else '不适用')
                    source_cell=before.find(f'.//{{{form.S}}}c[@r="A{i["row"]}"]')
                    if source_cell is not None: self.assertEqual(source_cell.get('s'),cell('A').get('s'))
                formulas=after.xpath('.//s:dataValidation/s:formula1/text()',namespaces=form.NS)
                self.assertTrue(formulas)
                self.assertTrue(all(v in ['"是,不适用"','"不适用"'] for v in formulas))

    def test_proof_word_exact_number_mapping_no_sample_facts_and_attachments(self):
        draft=complete(level=2); data=form.describe(draft)
        chosen=next(i for i in data['items'] if i['applicable'])
        draft.answers[chosen['key']].files=[form.Attachment(name='测试.txt',data=base64.b64encode('测试附件'.encode()).decode())]
        raw, files=form.proof_bytes(draft,data)
        with ZipFile(form.ROOT/'compliance-evidence-original.docx') as original, ZipFile(io.BytesIO(raw)) as result:
            doc=form.xml(result.read('word/document.xml'))
            text=''.join(doc.xpath('//w:t/text()',namespaces=form.NS))
            for i in data['items']:
                if i['applicable']: self.assertIn(i['code']+'  ',text)
                else: self.assertNotIn(i['code']+'  ',text)
            for unwanted in ['HA级别','TLS1.2','图片或文件']:
                self.assertNotIn(unwanted,text)
            self.assertIn('测试.txt',text)
            self.assertEqual(len(files),1)
            for part in ['word/styles.xml','word/settings.xml']:
                self.assertEqual(original.read(part),result.read(part))
            before=form.xml(original.read('word/document.xml')).find(f'{{{form.W}}}body/{{{form.W}}}sectPr')
            after=doc.find(f'{{{form.W}}}body/{{{form.W}}}sectPr')
            self.assertEqual(form.xml_bytes(before),form.xml_bytes(after))

    def test_number_supplements_are_stable_and_missing_scopes_explicit(self):
        data=form.parse_template('4A系统')
        self.assertTrue(any(i['supplemented'] for i in data['items']))
        for i in data['items']:
            if i['supplemented']: self.assertEqual(i['code'],f'补充-S{i["sheet"]}-R{i["row"]}')

    def test_attachment_paths_and_type_mismatch_rejected(self):
        for name,raw in [('../evil.txt',b'x'),('a.png',b'not an image'),('a.exe',b'abc')]:
            with self.assertRaises(ValueError): form.file_bytes(form.Attachment(name=name,data=base64.b64encode(raw).decode()))

    def test_saved_drafts_are_owner_scoped(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(gen,'STORE_PATH',form.Path(folder)/'test.db'):
            draft=complete();form.save(draft,'owner-one','test')
            self.assertEqual(form.get_owned('test','owner-one').name,draft.name)
            with self.assertRaises(HTTPException) as error: form.get_owned('test','owner-two')
            self.assertEqual(error.exception.status_code,404)
            form.save(form.ComplianceDraft(name='修改尝试'),'owner-two','test')
            self.assertEqual(form.get_owned('test','owner-one').name,draft.name)


if __name__=='__main__': unittest.main()
