import io
import unittest
import zipfile
from unittest.mock import patch
from lxml import etree
from fastapi import HTTPException
from platform_app import report_generation as gen
from tests.test_report_generation import complete_draft
from platform_app import asset_inventory as inventory


def edit_sheet(raw, edit):
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(output,'w') as target:
        for entry in source.infolist():
            data=source.read(entry.filename)
            if entry.filename=='xl/worksheets/sheet1.xml':
                root=etree.fromstring(data);edit(root);data=etree.tostring(root)
            target.writestr(entry,data)
    return output.getvalue()


class AssetImportTests(unittest.TestCase):
    def setUp(self):
        self.draft=complete_draft()
        self.raw=inventory.xlsx_bytes(self.draft)

    def test_export_import_round_trip_keeps_literal_text_and_optional_fields(self):
        self.draft.assets[0].mappedIp='198.51.100.10'
        self.draft.assets[0].domain='=1+1'
        result=inventory.parse_assets(inventory.xlsx_bytes(self.draft))
        self.assertEqual(result['assets'],[a.model_dump() for a in self.draft.assets])
        self.assertEqual(result['warningCount'],0)
        self.assertNotIn('name',result['assets'][0])

    def test_download_template_is_blank_and_has_original_headers(self):
        response=gen.download_asset_template()
        self.assertTrue(str(response.path).endswith('asset_inventory.xlsx'))
        with self.assertRaisesRegex(ValueError,'没有可导入'): inventory.parse_assets(inventory.Path(response.path).read_bytes())

    def test_column_order_does_not_change_mapping_and_optional_columns_can_be_absent(self):
        def edit(root):
            for row in root.findall('s:sheetData/s:row',inventory.NS):
                for cell in row.findall('s:c',inventory.NS):
                    col=cell.get('r')[0]
                    if col in 'BDFH': row.remove(cell)
                    elif col=='A': cell.set('r','D'+row.get('r'))
                    elif col=='I': cell.set('r','A'+row.get('r'))
                row[:]=sorted(row,key=lambda c:c.get('r'))
            # D was the model column, so removing it should produce a clear missing-column error.
        with self.assertRaisesRegex(ValueError,'资产型号'):
            inventory.parse_assets(edit_sheet(self.raw,edit))
        def reordered(root):
            for row in root.findall('s:sheetData/s:row',inventory.NS):
                for cell in list(row):
                    col=cell.get('r')[0]
                    if col in 'BFH': row.remove(cell)
                    elif col=='A': cell.set('r','I'+row.get('r'))
                    elif col=='I': cell.set('r','A'+row.get('r'))
                row[:]=sorted(row,key=lambda c:c.get('r'))
        result=inventory.parse_assets(edit_sheet(self.raw,reordered))
        self.assertEqual(result['assets'][0]['ip'],self.draft.assets[0].ip)
        self.assertEqual(result['assets'][0]['owner'],self.draft.assets[0].owner)
        self.assertEqual(result['assets'][0]['mappedIp'],'')
        self.assertEqual(result['assets'][0]['domain'],'')

    def test_missing_values_and_duplicate_ips_are_visible_and_not_silently_dropped(self):
        self.draft.assets.append(self.draft.assets[0].model_copy())
        self.draft.assets[1].owner=''
        result=inventory.parse_assets(inventory.xlsx_bytes(self.draft))
        self.assertEqual(result['count'],2)
        self.assertTrue(any('缺少：责任人' in message for message in result['warnings']))
        self.assertTrue(any('IP重复' in message for message in result['warnings']))

    def test_formulas_errors_long_fields_and_corrupt_files_are_rejected(self):
        def formula(root):
            cell=root.find('.//s:c[@r="A2"]',inventory.NS)
            etree.SubElement(cell,inventory.S+'f').text='1+1'
        with self.assertRaisesRegex(ValueError,'包含公式'): inventory.parse_assets(edit_sheet(self.raw,formula))
        def error(root):
            cell=root.find('.//s:c[@r="A2"]',inventory.NS);cell.set('t','e')
            etree.SubElement(cell,inventory.S+'v').text='#REF!'
        with self.assertRaisesRegex(ValueError,'错误值'): inventory.parse_assets(edit_sheet(self.raw,error))
        def long(root):
            root.find('.//s:c[@r="D2"]/s:is/s:t',inventory.NS).text='x'*301
        with self.assertRaisesRegex(ValueError,'超过300字'): inventory.parse_assets(edit_sheet(self.raw,long))
        with self.assertRaises(zipfile.BadZipFile): inventory.parse_assets(b'not a workbook')
        with self.assertRaisesRegex(ValueError,'5MB'): inventory.parse_assets(b'x'*(inventory.MAX_UPLOAD+1))

    def test_too_many_assets_do_not_partially_import(self):
        self.draft.assets=[self.draft.assets[0]]*1001
        with self.assertRaisesRegex(ValueError,'1000条'):
            inventory.parse_assets(inventory.xlsx_bytes(self.draft))


class AssetInventoryTests(unittest.TestCase):
    def test_bundle_maps_template_and_keeps_optional_fields_optional(self):
        draft = complete_draft()
        self.assertTrue(gen.validate(draft)['ready'])
        draft.assets[0].mappedIp = '198.51.100.10'
        draft.assets[0].domain = '=1+1'
        response = gen.export_bundle(draft, 'final')
        self.assertEqual(response.media_type, 'application/zip')
        with zipfile.ZipFile(io.BytesIO(response.body)) as package:
            self.assertEqual(len(package.namelist()), 2)
            self.assertTrue(any(n.endswith('.docx') for n in package.namelist()))
            raw = package.read(next(n for n in package.namelist() if n.endswith('.xlsx')))
        with zipfile.ZipFile(io.BytesIO(raw)) as workbook:
            ns = {'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            xml = etree.fromstring(workbook.read('xl/worksheets/sheet1.xml'))
            self.assertFalse(xml.findall('.//s:f', ns))
            shared = etree.fromstring(workbook.read('xl/sharedStrings.xml')) if 'xl/sharedStrings.xml' in workbook.namelist() else None
            strings = [''.join(n.itertext()) for n in shared] if shared is not None else []
            def value(address):
                cell = xml.find(f'.//s:c[@r="{address}"]', ns)
                if cell.get('t') == 's':
                    return strings[int(cell.find('s:v',ns).text)]
                if cell.find('s:v',ns) is not None:
                    return cell.find('s:v',ns).text or ''
                return ''.join(cell.find('s:is',ns).itertext())
            self.assertEqual([value(f'{c}1').strip() for c in 'ABCDEFGHI'], ['资产IP','映射IP','资产类型','资产型号','设备厂商','域名','网络位置（内网/外网）','定级对象名称','责任人'])
            self.assertEqual([value(f'{c}2') for c in 'ABCDEFGHI'], ['192.0.2.10','198.51.100.10','服务器','虚拟机','测试厂商','=1+1','内网',draft.fields['name'],'负责人'])

    def test_generator_failure_does_not_return_partial_package(self):
        with patch('platform_app.asset_inventory.xlsx_bytes', side_effect=RuntimeError('运行环境未配置')):
            with self.assertRaises(HTTPException) as error:
                gen.export_bundle(complete_draft(), 'final')
            self.assertEqual(error.exception.status_code, 503)

    def test_final_export_still_requires_validation(self):
        with self.assertRaises(HTTPException) as error:
            gen.export_bundle(gen.Draft(), 'final')
        self.assertEqual(error.exception.status_code, 422)
