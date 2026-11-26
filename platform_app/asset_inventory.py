"""Fill the supplied inventory template without host-specific runtimes."""
from copy import deepcopy
import io
from pathlib import Path
import posixpath
import re
from zipfile import ZipFile
from lxml import etree as E

ROOT = Path(__file__).resolve().parent.parent
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
S = "{" + NS["s"] + "}"
MAX_UPLOAD = 5 * 1024 * 1024
MAX_ASSETS = 1000
HEADERS = {
    'ip': ['资产IP', 'IP地址', '设备IP', 'IP'],
    'mappedIp': ['映射IP', '映射IP地址'],
    'type': ['资产类型', '设备类型'],
    'model': ['资产型号', '设备型号'],
    'vendor': ['设备厂商', '厂商', '生产厂商'],
    'domain': ['域名'],
    'location': ['网络位置（内网/外网）', '网络位置', '所在网络位置'],
    'owner': ['责任人', '负责人'],
}
REQUIRED = ('ip', 'type', 'model', 'vendor', 'location', 'owner')


def header_key(value):
    value = re.sub(r'\s+', '', value).replace('(', '（').replace(')', '）')
    value = value.replace('（选填）', '').replace('（必填）', '').rstrip('*＊')
    return value.casefold()


def parse_assets(raw):
    """Read mapped columns only; never execute formulas or trust cached formula results."""
    from .report_generation import Asset, ips
    import ipaddress

    if not raw or len(raw) > MAX_UPLOAD:
        raise ValueError('请选择5MB以内的.xlsx资产清单')
    parser = E.XMLParser(resolve_entities=False, no_network=True)
    def parse(value):
        try: node = E.fromstring(value, parser)
        except E.XMLSyntaxError as exc: raise ValueError('Excel内容损坏，请重新另存为.xlsx后上传') from exc
        if node.getroottree().docinfo.doctype: raise ValueError('不支持含外部声明的Excel文件')
        return node
    aliases = {header_key(label): key for key, labels in HEADERS.items() for label in labels}
    with ZipFile(io.BytesIO(raw)) as book:
        entries = book.infolist()
        if any(e.flag_bits & 1 for e in entries): raise ValueError('不支持加密的Excel文件，请取消密码后上传')
        if len(entries) > 512 or sum(e.file_size for e in entries) > 50 * 1024 * 1024:
            raise ValueError('Excel内容过大，请仅保留资产数据后上传')
        strings = []
        if 'xl/sharedStrings.xml' in book.namelist():
            strings = [''.join(n.itertext()) for n in parse(book.read('xl/sharedStrings.xml')).findall('s:si', NS)]
        def value(cell):
            if cell is None: return ''
            if cell.get('t') == 'inlineStr': return ''.join(cell.xpath('./s:is//s:t/text()', namespaces=NS)).strip()
            v = cell.findtext('s:v', default='', namespaces=NS)
            if cell.get('t') == 's':
                try: return strings[int(v)].strip()
                except (ValueError, IndexError): raise ValueError('Excel文本索引损坏，请重新另存为.xlsx后上传')
            return v.strip()
        rels = {r.get('Id'): r for r in parse(book.read('xl/_rels/workbook.xml.rels'))}
        workbook = parse(book.read('xl/workbook.xml'))
        sheets = workbook.findall('s:sheets/s:sheet', NS)
        if len(sheets) > 20: raise ValueError('工作表过多，最多支持20个工作表')
        assets, warnings, sources = [], [], []
        best_missing = None
        scanned_cells = 0
        seen_ips = set()
        for sheet in sheets:
            name = sheet.get('name', '')
            relation = rels.get(sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'))
            if relation is None or relation.get('TargetMode') == 'External': raise ValueError('Excel工作表关系不正确')
            target = relation.get('Target', '')
            part = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/' + target)
            if not part.startswith('xl/worksheets/'): continue
            root = parse(book.read(part))
            rows = root.findall('s:sheetData/s:row', NS)
            scanned_cells += sum(len(row) for row in rows)
            if scanned_cells > 100000: raise ValueError('Excel单元格过多，请仅保留资产数据后上传')
            columns = None; header_index = -1
            for index, row in enumerate(rows[:20]):
                candidate = {}
                for cell in row.findall('s:c', NS):
                    key = aliases.get(header_key(value(cell)))
                    if key:
                        if key in candidate: raise ValueError(f'工作表“{name}”存在重复表头：{HEADERS[key][0]}')
                        address = cell.get('r', '')
                        match = re.fullmatch(r'([A-Z]+)\d+', address)
                        if not match: raise ValueError('Excel单元格位置不正确')
                        candidate[key] = match[1]
                if 'ip' in candidate:
                    missing = [key for key in REQUIRED if key not in candidate]
                    if not missing:
                        columns, header_index = candidate, index
                        break
                    if best_missing is None or len(missing) < len(best_missing): best_missing = missing
            if columns is None:
                if any(value(c) for row in rows for c in row.findall('s:c', NS)):
                    warnings.append(f'工作表“{name}”未识别到完整资产表头，未导入')
                continue
            count = 0
            for row in rows[header_index + 1:]:
                rn = row.get('r', '?')
                cells = {re.sub(r'\d+$', '', c.get('r', '')): c for c in row.findall('s:c', NS)}
                mapped = {key: cells.get(col) for key, col in columns.items()}
                values = {key: value(cell) for key, cell in mapped.items()}
                has_formula = any(c is not None and c.find('s:f', NS) is not None for c in mapped.values())
                if not any(values.values()) and not has_formula: continue
                if has_formula: raise ValueError(f'工作表“{name}”第{rn}行包含公式，请将资产字段粘贴为值后上传')
                if any(c is not None and c.get('t') == 'e' for c in mapped.values()):
                    raise ValueError(f'工作表“{name}”第{rn}行包含Excel错误值，请修正后上传')
                try: asset = Asset(**values)
                except ValueError as exc: raise ValueError(f'工作表“{name}”第{rn}行存在超过300字或含非法字符的字段') from exc
                assets.append(asset.model_dump()); count += 1
                if len(assets) > MAX_ASSETS: raise ValueError('资产数量不能超过1000条，请拆分文件或删除多余行')
                missing = [HEADERS[k][0] for k in REQUIRED if not getattr(asset, k)]
                if missing: warnings.append(f'“{name}”第{rn}行缺少：' + '、'.join(missing))
                for ip in ips(asset.ip):
                    try: canonical = str(ipaddress.ip_address(ip))
                    except ValueError:
                        warnings.append(f'“{name}”第{rn}行IP格式需核对：{ip}'); continue
                    if canonical in seen_ips: warnings.append(f'“{name}”第{rn}行资产IP重复：{ip}')
                    seen_ips.add(canonical)
            sources.append(dict(sheet=name, count=count))
        if not sources:
            if best_missing: raise ValueError('资产表缺少列：' + '、'.join(HEADERS[k][0] for k in best_missing) + '；请使用下载的模板')
            raise ValueError('未找到资产表头，请使用下载的资产清单模板填写后上传')
        if not assets: raise ValueError('Excel中没有可导入的资产记录，请先填写模板')
        return dict(assets=assets, count=len(assets), sources=sources, warnings=warnings[:100], warningCount=len(warnings))


def xlsx_bytes(draft):
    try:
        source = ZipFile(ROOT / "templates/asset_inventory.xlsx")
        sheet = E.fromstring(source.read("xl/worksheets/sheet1.xml"))
        styles = E.fromstring(source.read("xl/styles.xml"))
        formats = styles.find("s:cellXfs", NS)
        style = deepcopy(formats[0])
        style.set("numFmtId", "49")
        style.set("applyNumberFormat", "1")
        alignment = style.find("s:alignment", NS)
        if alignment is None:
            alignment = E.SubElement(style, S + "alignment")
        alignment.set("wrapText", "1")
        alignment.set("vertical", "center")
        style_index = len(formats)
        formats.append(style)
        formats.set("count", str(len(formats)))
        data = sheet.find("s:sheetData", NS)
        for row in list(data)[1:]:
            data.remove(row)
        data[0].set("ht", "30")
        data[0].set("customHeight", "1")
        columns = sheet.find("s:cols", NS)
        if columns is None:
            columns = E.Element(S + "cols")
            sheet.insert(list(sheet).index(data), columns)
        columns.clear()
        widths = [22, 22, 18, 22, 22, 30, 24, 45, 18]
        for index, width in enumerate(widths, 1):
            E.SubElement(columns, S + "col", min=str(index), max=str(index), width=str(width), customWidth="1")
        for index, asset in enumerate(draft.assets, 2):
            row = E.SubElement(data, S + "row", r=str(index))
            values = [asset.ip, asset.mappedIp, asset.type, asset.model, asset.vendor, asset.domain, asset.location, draft.fields.get("name", ""), asset.owner]
            for column, value in zip("ABCDEFGHI", values):
                cell = E.SubElement(row, S + "c", r=column + str(index), t="inlineStr", s=str(style_index))
                node = E.SubElement(E.SubElement(cell, S + "is"), S + "t")
                node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                # Explicit text cells preserve IPs, leading zeroes and literal '='.
                node.text = value
        sheet.find("s:dimension", NS).set("ref", "A1:I" + str(len(draft.assets) + 1))
        output = io.BytesIO()
        changed = {"xl/worksheets/sheet1.xml": sheet, "xl/styles.xml": styles}
        with source, ZipFile(output, "w") as target:
            for entry in source.infolist():
                content = E.tostring(changed[entry.filename], encoding="UTF-8", xml_declaration=True) if entry.filename in changed else source.read(entry.filename)
                target.writestr(entry, content)
        return output.getvalue()
    except (OSError, ValueError, KeyError, E.XMLSyntaxError) as error:
        raise RuntimeError("资产清单生成失败，请联系管理员检查Excel模板") from error
