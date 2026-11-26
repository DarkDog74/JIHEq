import io
import unittest
from copy import deepcopy
from zipfile import ZipFile
from lxml import etree as E
from pydantic import ValidationError
from platform_app import filing_information as form
from platform_app import report_generation as gen
from tests.test_report_generation import ReportGenerationApiTests


def complete_filing():
    fields={key: ('2026-10-28' if f['kind']=='date' else f['options'][0] if f['options'] else '演示资料') for key,f in form.FIELDS.items()}
    fields.update(name='中国移动浙江公司演示管理系统',author='张三',networkType='支撑网',unitType='管理支撑系统',
                  contactName='张三',contactRole='工程师',officePhone='0571-12345678',email='demo@example.com',mobile='13800000000',
                  serviceArea='全省（区、市）',serviceUsers='单位内部人员',review='未评审',level='1',
                  ipv6='不适用',publicIp='否',hasProtocols='否',userData='未处理或存储信息',bandwidth='无',useDomain='否',useCn='否',
                  domains='无',nsRecords='无',aRecords='无',registrar='无',registrarPhone='无')
    return form.FilingDraft(fields=fields,collections={'maintainers':[{'0':'张三','1':'网管支撑部','2':'13800000000'}]},notApplicable=[key for key in form.GROUPS if key not in ['maintainers','protocols']])


class FilingRenderingTests(unittest.TestCase):
    def test_reference_demo_preserves_source_values_and_missing_information(self):
        result=form.load_demo();draft=result['draft']
        self.assertEqual(draft.fields['startDate'],'2024-10-16')
        self.assertEqual(draft.fields['fillDate'],'2024-10-30')
        self.assertEqual(draft.fields['unitType'],'业务支撑网网管系统')
        self.assertEqual(draft.fields['serviceArea'],'其它')
        self.assertEqual(draft.fields['areaOther'],'')
        self.assertEqual(draft.fields['review'],'未评审')
        self.assertEqual(len(draft.collections['maintainers']),1)
        self.assertEqual(len(draft.collections['basicSoftware']),5)
        self.assertEqual(sum(int(row['3']) for row in draft.collections['basicSoftware']),114)
        self.assertEqual(len(draft.collections['applications']),1)
        self.assertEqual(draft.collections['applications'][0]['0'],'IP运维工作台')
        self.assertEqual(draft.collections['applications'][0]['9'],'7007')
        self.assertEqual(draft.collections['applications'][0]['2'],'自行开发')
        self.assertEqual(draft.collections['networkData'][0]['1'],'')
        self.assertEqual(set(draft.notApplicable),{'hardware','security'})
        self.assertEqual({i['key'] for i in result['validation']['issues']},{'unitType','areaOther','networkData'})
        self.assertFalse(result['validation']['ready'])

    def test_service_choices_preserve_template_paragraphs_and_styles(self):
        draft=complete_filing();draft.fields.update(serviceArea='跨省（区、市）',areaCount='3',serviceUsers='其他',usersOther='合作单位人员')
        with ZipFile(form.TEMPLATE) as original,ZipFile(io.BytesIO(form.render(draft))) as output:
            before=E.fromstring(original.read('word/document.xml')).xpath('./w:body/w:tbl/w:tr',namespaces=form.NS)
            after=E.fromstring(output.read('word/document.xml')).xpath('./w:body/w:tbl/w:tr',namespaces=form.NS)
            for row,column in [(9,2),(10,2),(12,1),(25,1),(27,1),(28,1),(37,1),(37,3)]:
                a=before[row].findall('w:tc',form.NS)[column];b=after[row].findall('w:tc',form.NS)[column]
                self.assertEqual(len(a.findall('w:p',form.NS)),len(b.findall('w:p',form.NS)))
                for query in ['./w:tcPr','.//w:pPr','.//w:rPr']:
                    self.assertEqual([E.tostring(n,method='c14n',exclusive=True) for n in a.xpath(query,namespaces=form.NS)],
                                     [E.tostring(n,method='c14n',exclusive=True) for n in b.xpath(query,namespaces=form.NS)])
            area=after[9].findall('w:tc',form.NS)[2]
            paras=area.findall('w:p',form.NS)
            self.assertIn('☑跨省（区、市） 跨 3 个',form.node_text(paras[0]))
            self.assertIn('□全省（区、市）',form.node_text(paras[1]))
            self.assertEqual(form.node_text(area).count('☑'),1)
            users=after[10].findall('w:tc',form.NS)[2]
            self.assertIn('☑其他（合作单位人员）',form.node_text(users))

    def test_maintenance_developer_and_application_options_stay_in_place(self):
        draft=complete_filing();draft.notApplicable.remove('applications')
        draft.collections['applications']=[{str(i):'无' for i in range(13)} for _ in range(3)]
        for row in draft.collections['applications']:row.update({'2':'第三方（示例公司）','6':'本地','9':'443','11':'Tomcat'})
        with ZipFile(io.BytesIO(form.render(draft))) as output:
            rows=E.fromstring(output.read('word/document.xml')).xpath('./w:body/w:tbl/w:tr',namespaces=form.NS)
            for row in rows[23:26]:
                cells=row.findall('w:tc',form.NS)
                self.assertIn('□远程☑本地',form.node_text(cells[7]))
                self.assertEqual(len(cells[7].findall('w:p',form.NS)),2)
                self.assertIn('☑第三方开发',form.node_text(cells[3]))
                self.assertIn('示例公司',form.node_text(cells[3]))
                self.assertIn('☑无',form.node_text(cells[9]))
                self.assertIn('☑有',form.node_text(cells[10]))
                self.assertIn('443',form.node_text(cells[10]))

    def test_complete_and_optional_fields(self):
        draft=complete_filing()
        self.assertTrue(form.validate(draft)['ready'],form.validate(draft))
        draft.fields.pop('mobile')
        self.assertTrue(any(i['key']=='mobile' for i in form.validate(draft)['issues']))

    def test_preserves_template_parts_and_populates_correct_cells(self):
        draft=complete_filing()
        with ZipFile(form.TEMPLATE) as original, ZipFile(io.BytesIO(form.render(draft))) as output:
            self.assertEqual(original.namelist(),output.namelist())
            for name in original.namelist():
                if name!='word/document.xml':self.assertEqual(original.read(name),output.read(name),name)
            old=E.fromstring(original.read('word/document.xml'));new=E.fromstring(output.read('word/document.xml'))
            rows=new.xpath('./w:body/w:tbl/w:tr',namespaces=form.NS)
            text=lambda r,c:''.join(rows[r].findall('w:tc',form.NS)[c].xpath('.//w:t/text()',namespaces=form.NS))
            self.assertEqual(text(0,1),draft.fields['name'])
            self.assertIn('2026年10月28日',text(1,1))
            self.assertIn('支撑网 / 管理支撑系统',text(2,1))
            self.assertIn('☑全省',text(9,2))
            self.assertIn('☑第1级',text(12,1))
            self.assertEqual(text(14,1),'无')
            self.assertNotIn('XX省',text(14,7))
            self.assertEqual(E.tostring(old.find('.//w:tblGrid',form.NS)),E.tostring(new.find('.//w:tblGrid',form.NS)))
            self.assertEqual(E.tostring(old.find('.//w:sectPr',form.NS)),E.tostring(new.find('.//w:sectPr',form.NS)))

    def test_repeating_rows_insert_before_next_section_and_multiline(self):
        draft=complete_filing();draft.notApplicable.remove('hardware')
        draft.collections['hardware']=[{str(i):f'{n}-{i}' for i in range(10)} for n in range(5)]
        draft.fields['ipv6Note']='第一行\n第二行'
        with ZipFile(io.BytesIO(form.render(draft))) as output:
            root=E.fromstring(output.read('word/document.xml'))
            rows=root.xpath('./w:body/w:tbl/w:tr',namespaces=form.NS)
            self.assertEqual(len(rows),45)
            self.assertIn('4-0',''.join(rows[18].xpath('.//w:t/text()',namespaces=form.NS)))
            self.assertIn('安全系统使用情况',''.join(rows[19].xpath('.//w:t/text()',namespaces=form.NS)))
            self.assertFalse(root.xpath('//w:t[contains(text(),"\n")]',namespaces=form.NS))
            self.assertTrue(root.xpath('//w:br',namespaces=form.NS))

    def test_bounds_and_conditional_requirements(self):
        draft=complete_filing();draft.fields.update(serviceArea='其它',areaOther='')
        self.assertTrue(any(i['key']=='areaOther' for i in form.validate(draft)['issues']))
        with self.assertRaises(ValidationError):form.FilingDraft(notApplicable=['maintainers'])
        with self.assertRaises(ValidationError):form.FilingDraft(fields={'unknown':'value'})


class FilingApiTests(ReportGenerationApiTests):
    # Reuse isolated DB/auth fixtures, not the parent's unrelated test methods.
    def test_filing_drafts_are_owner_scoped_and_export_is_independent(self):
        payload=complete_filing().model_dump()
        self.assertEqual(self.a.get('/api/filing-information/schema').status_code,401)
        self.assertEqual(self.a.get('/api/filing-information/demo').status_code,401)
        self.login(self.a,'alice')
        demo=self.a.get('/api/filing-information/demo')
        self.assertEqual(demo.status_code,200)
        self.assertEqual(len(demo.json()['draft']['collections']['basicSoftware']),5)
        response=self.a.post('/api/filing-information/drafts',json=payload)
        self.assertEqual(response.status_code,200,response.text)
        identifier=response.json()['id']
        self.login(self.b,'bob')
        self.assertEqual(self.b.get('/api/filing-information/demo').status_code,403)
        self.assertEqual(self.b.get('/api/filing-information/demo',headers={'X-Role':'admin'}).status_code,403)
        self.assertEqual(self.b.get('/api/filing-information/schema').status_code,200)
        self.assertEqual(self.b.get('/api/filing-information/drafts/'+identifier).status_code,404)
        self.assertEqual(self.b.put('/api/filing-information/drafts/'+identifier,json=payload).status_code,404)
        self.assertEqual(self.b.get('/api/filing-information/drafts').json(),[])
        exported=self.a.post('/api/filing-information/export',json=payload)
        self.assertEqual(exported.status_code,200,exported.text[:100] if exported.status_code!=200 else '')
        self.assertTrue(exported.content.startswith(b'PK'))
        self.assertEqual(self.a.get('/api/report-generation/drafts').json(),[])
        with self.db.connect() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)

    def test_filing_final_blocks_incomplete_but_draft_available(self):
        self.login(self.a,'alice')
        self.assertEqual(self.a.post('/api/filing-information/export',json={}).status_code,422)
        self.assertEqual(self.a.post('/api/filing-information/export?mode=draft',json={}).status_code,200)
        self.a.headers.pop('X-CSRF-Token')
        self.assertEqual(self.a.post('/api/filing-information/drafts',json={}).status_code,403)
