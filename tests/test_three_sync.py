from datetime import date
import io
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from lxml import etree as E
from fastapi import HTTPException
from platform_app import three_sync as form
from platform_app import report_generation as gen


def example(changed=False,business='existing'):
    return form.ThreeSyncDraft(company='中国移动通信集团浙江有限公司杭州分公司',name='网管运营应用系统',business=business,signDate='2026-11-10',changes=['新建' if business=='new' else '改建'] if changed else [],equipment=[form.Equipment(networkUnit='网管运营应用系统',project='应用系统改造项目',measures='延续原有安全防护措施，增加访问控制规则',notes='演示填写')] if changed else [])


class ThreeSyncTests(unittest.TestCase):
    def setUp(self):
        self.clock=patch.object(form,'today',return_value=date(2026,11,10));self.clock.start();self.addCleanup(self.clock.stop)

    def test_existing_and_new_body_year_and_signature_current_year(self):
        for changed,business,year in [(False,'existing',2025),(True,'existing',2025),(True,'new',2026)]:
            draft=example(changed,business);self.assertTrue(form.validate(draft)['ready'])
            with ZipFile(io.BytesIO(form.word_bytes(draft))) as z:
                paras=E.fromstring(z.read('word/document.xml')).findall('w:body/w:p',form.NS)
                self.assertIn(f'在{year}年度',form.text(paras[6]))
                self.assertIn('2026年',form.text(paras[12]))
                self.assertEqual(form.text(paras[1]),draft.company+'三同步情况报告')
                self.assertEqual(form.text(paras[11]),draft.company)
                alltext=''.join(form.text(p) for p in paras)
                for stale in ['台州分公司','2019','2020','xxxx']:self.assertNotIn(stale,alltext)

    def test_historical_drafts_keep_years_after_calendar_rollover(self):
        draft=example()
        with patch.object(form,'today',return_value=date(2027,1,1)):
            self.assertEqual(form.years(draft),dict(bodyYear=2025,signatureYear=2026))
            self.assertTrue(form.validate(draft)['ready'])

    def test_default_company_and_historical_year_overrides_are_exported(self):
        self.assertEqual(form.ThreeSyncDraft().company,'中国移动通信集团浙江有限公司省公司')
        for business,default_body in [('existing',2022),('new',2023)]:
            draft=example(True,business);draft.signDate='2023-06-15'
            self.assertEqual(form.years(draft)['bodyYear'],default_body)
            draft.bodyYear=2021
            self.assertTrue(form.validate(draft)['ready'])
            with ZipFile(io.BytesIO(form.word_bytes(draft))) as z:
                ps=E.fromstring(z.read('word/document.xml')).findall('w:body/w:p',form.NS)
                self.assertIn('在2021年度',form.text(ps[6]))
                self.assertEqual(form.text(ps[12]),'2023年 6月 15日')
            self.assertEqual(form.ThreeSyncDraft.model_validate_json(draft.model_dump_json()).bodyYear,2021)

    def test_every_change_requires_equipment_and_three_required_columns(self):
        for kind in form.CHANGE_TYPES:
            draft=example();draft.changes=[kind]
            self.assertFalse(form.validate(draft)['ready'])
            draft.equipment=[form.Equipment()]
            self.assertEqual(len([i for i in form.validate(draft)['issues'] if i['key']=='equipment']),3)
            draft.equipment=example(True).equipment
            self.assertTrue(form.validate(draft)['ready'])
        draft=example(business='new')
        self.assertFalse(form.validate(draft)['ready'])
        with self.assertRaises(HTTPException):form.export(draft)

    def test_changed_bundle_has_both_files_but_unchanged_ignores_stale_equipment(self):
        draft=example(True);response=form.export(draft)
        self.assertEqual(response.media_type,'application/zip')
        with ZipFile(io.BytesIO(response.body)) as z:
            self.assertEqual(len(z.namelist()),2)
            self.assertTrue(any(n.endswith('.xlsx') for n in z.namelist()))
            self.assertTrue(any(n.endswith('.docx') for n in z.namelist()))
        draft.changes=[]
        response=form.export(draft)
        self.assertTrue(response.media_type.endswith('wordprocessingml.document'))
        with ZipFile(io.BytesIO(response.body)) as z:self.assertIn('word/document.xml',z.namelist())

    def test_all_word_parts_and_paragraph_styles_preserved_outside_slots(self):
        for changed in [False,True]:
            draft=example(changed)
            with ZipFile(form.ROOT/('changed.docx' if changed else 'unchanged.docx')) as before, ZipFile(io.BytesIO(form.word_bytes(draft))) as after:
                self.assertEqual(before.namelist(),after.namelist())
                for name in before.namelist():
                    if name!='word/document.xml':self.assertEqual(before.read(name),after.read(name))
                a=E.fromstring(before.read('word/document.xml'));b=E.fromstring(after.read('word/document.xml'))
                for query in ['//w:sectPr','//w:pPr','//w:rPr']:
                    self.assertEqual([E.tostring(n,method='c14n') for n in a.xpath(query,namespaces=form.NS)],[E.tostring(n,method='c14n') for n in b.xpath(query,namespaces=form.NS)])

    def test_equipment_headers_style_and_no_example_rows(self):
        draft=example(True);draft.equipment[0].project='=1+1'
        with ZipFile(form.ROOT/'equipment.xlsx') as before,ZipFile(io.BytesIO(form.equipment_bytes(draft))) as after:
            a=E.fromstring(before.read('xl/worksheets/sheet1.xml'));b=E.fromstring(after.read('xl/worksheets/sheet1.xml'))
            for query in ['s:cols','s:mergeCells','s:sheetData/s:row[@r="2"]']:
                self.assertEqual(E.tostring(a.find(query,form.SN)),E.tostring(b.find(query,form.SN)))
            self.assertEqual(len(b.findall('s:sheetData/s:row',form.SN)),3)
            values=b.xpath('//s:c[@r="C3"]/s:is/s:t/text()',namespaces=form.SN)
            self.assertEqual(values,['=1+1']);self.assertFalse(b.xpath('//s:f',namespaces=form.SN))
            texts=''.join(b.xpath('//s:t/text()',namespaces=form.SN))
            for stale in ['例：','台州','扩建交换机一台']: self.assertNotIn(stale,texts)
            self.assertEqual(b.find('s:dimension',form.SN).get('ref'),'A1:E3')

    def test_drafts_are_owner_scoped(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(gen,'STORE_PATH',form.Path(folder)/'drafts.db'):
            form.save(example(),'one','id')
            self.assertEqual(form.get_owned('id','one').name,example().name)
            with self.assertRaises(HTTPException) as error:form.get_owned('id','two')
            self.assertEqual(error.exception.status_code,404)

    def test_incomplete_final_blocked_and_draft_allowed(self):
        draft=form.ThreeSyncDraft(changes=['改建'])
        with self.assertRaises(HTTPException):form.export(draft)
        self.assertEqual(form.export(draft,'draft').media_type,'application/zip')


if __name__=='__main__':unittest.main()
