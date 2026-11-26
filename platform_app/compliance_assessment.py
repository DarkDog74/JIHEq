"""Compliance workbook selection, original OOXML filling, and paired evidence export."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
import base64
import io
import json
from pathlib import Path, PurePosixPath
import re
import uuid
from typing import Literal
from urllib.parse import quote
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from lxml import etree as E
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .auth import current_user
from .report_generation import CLASSIFICATION, UNIT_OPTIONS, connect

router = APIRouter(prefix='/api/compliance-assessment', tags=['符合性评测表'])
ROOT = Path(__file__).resolve().parents[1] / 'templates'
MAPPING = json.loads((ROOT / 'compliance-template-mapping.json').read_text(encoding='utf-8-sig'))
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
CT = 'http://schemas.openxmlformats.org/package/2006/content-types'
NS = {'s': S, 'w': W, 'r': R}
MAX_FILE = 5 * 1024 * 1024
MAX_TOTAL = 30 * 1024 * 1024


def xml(data):
    return E.fromstring(data, E.XMLParser(resolve_entities=False, no_network=True))


def xml_bytes(node):
    return E.tostring(node, encoding='UTF-8', xml_declaration=True, standalone=True)


def clean(value, limit=12000):
    if len(value) > limit or any(ord(c) < 32 and c not in '\n\r\t' for c in value):
        raise ValueError('内容过长或包含非法控制字符')
    return value.strip()


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(default='', max_length=500)
    networkType: str = Field(default='', max_length=200)
    unitType: str = Field(default='', max_length=500)
    level: int = Field(default=3, ge=1, le=5, strict=True)


class Attachment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(max_length=200)
    data: str = Field(max_length=7 * 1024 * 1024)


class Answer(BaseModel):
    model_config = ConfigDict(extra='forbid')
    answer: Literal['', '是', '不适用'] = ''
    explanation: str = Field(default='', max_length=12000)
    evidence: str = Field(default='', max_length=24000)
    files: list[Attachment] = Field(default_factory=list, max_length=10)
    scopeLevel: int | None = Field(default=None, ge=1, le=5, strict=True)


class ComplianceDraft(Selection):
    answers: dict[str, Answer] = Field(default_factory=dict, max_length=600)
    # Prevent a changed template from silently reusing answers at the same row number.
    templateKey: str = Field(default='', max_length=100)
    templateSha: str = Field(default='', max_length=64)

    @model_validator(mode='after')
    def check_content(self):
        self.name = clean(self.name, 500)
        total = count = 0
        for value in self.answers.values():
            value.explanation = clean(value.explanation)
            value.evidence = clean(value.evidence, 24000)
            for file in value.files:
                total += len(file_bytes(file)); count += 1
                if total > MAX_TOTAL or count > 100:
                    raise ValueError('附件总量不能超过30MB或100个文件')
        return self


def file_bytes(file):
    if not file.name or file.name != PurePosixPath(file.name.replace('\\', '/')).name:
        raise ValueError('附件名称不能包含路径')
    try:
        data = base64.b64decode(file.data, validate=True)
    except Exception as exc:
        raise ValueError('附件编码不正确') from exc
    if not data or len(data) > MAX_FILE:
        raise ValueError('单个附件须为1字节至5MB')
    ext = Path(file.name).suffix.lower()
    allowed = {'.png', '.jpg', '.jpeg', '.pdf', '.docx', '.xlsx', '.xls', '.txt'}
    if ext not in allowed:
        raise ValueError('附件仅支持PNG/JPG/PDF/Word/Excel/TXT')
    valid = (ext == '.png' and data.startswith(b'\x89PNG\r\n\x1a\n') or
             ext in {'.jpg', '.jpeg'} and data.startswith(b'\xff\xd8') or
             ext == '.pdf' and data.startswith(b'%PDF-') or
             ext in {'.docx', '.xlsx'} and data.startswith(b'PK\x03\x04') or
             ext == '.xls' and data.startswith(b'\xd0\xcf\x11\xe0') or ext == '.txt')
    if not valid:
        raise ValueError('附件格式与扩展名不一致')
    if ext == '.txt':
        try: data.decode('utf-8-sig')
        except UnicodeDecodeError as exc: raise ValueError('TXT附件请使用UTF-8编码') from exc
    if ext in {'.png', '.jpg', '.jpeg'}:
        from PIL import Image
        try:
            with Image.open(io.BytesIO(data)) as im:
                if im.width * im.height > 40000000: raise ValueError('图片分辨率过大')
                im.verify()
        except Exception as exc: raise ValueError('图片损坏或分辨率过大') from exc
    return data


def resolve(selection):
    network, unit = selection.networkType, selection.unitType
    if network not in CLASSIFICATION['types'] or unit not in UNIT_OPTIONS.get(network, []):
        raise HTTPException(422, '请先选择有效的系统类型和A类单元')
    a, _, b = unit.partition(' / ')
    row = next(r for r in CLASSIFICATION['tree'][network] if r['A类单元'] == a)
    if row['B类单元'] and not b:
        raise HTTPException(422, '该A类单元下有B类单元，请选择B类单元')
    for name in [b, a, network]:
        if not name: continue
        detail = MAPPING['match_details'].get(name, {})
        target = MAPPING['mappings'].get(name)
        if name in MAPPING.get('ambiguous_names', {}):
            choices = [v for v in MAPPING['ambiguous_names'][name] if v['system_type'] == network]
            target = choices[0]['template_name'] if len(choices) == 1 else None
            detail = choices[0] if len(choices) == 1 else {}
        if target:
            return target, detail.get('status') == 'ancestor_fallback' or name not in {b or a, MAPPING.get('aliases', {}).get(b or a)}
    raise HTTPException(422, '当前单元尚无对应的符合性评测表模板')


def template_path(name):
    # Only mapping-controlled names reach here; never accept a client-supplied path.
    files = list((ROOT / 'compliance').glob('*－' + name + '.xlsx'))
    if len(files) != 1:
        raise HTTPException(422, '对应模板缺失或重名，请联系管理员')
    return files[0]


def cell_text(cell, strings):
    if cell is None: return ''
    if cell.get('t') == 'inlineStr': return ''.join(cell.xpath('.//s:t/text()', namespaces=NS)).strip()
    value = cell.findtext(f'{{{S}}}v', default='')
    return strings[int(value)] if cell.get('t') == 's' and value else value.strip()


def col_number(value):
    n = 0
    for char in value: n = n * 26 + ord(char) - 64
    return n


@lru_cache(maxsize=48)
def parse_template(name):
    path = template_path(name)
    content = path.read_bytes()
    items, sheets = [], []
    with ZipFile(io.BytesIO(content)) as z:
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = [''.join(si.xpath('.//s:t/text()', namespaces=NS)) for si in xml(z.read('xl/sharedStrings.xml'))]
        workbook = xml(z.read('xl/workbook.xml'))
        rels = {r.get('Id'): r.get('Target') for r in xml(z.read('xl/_rels/workbook.xml.rels'))}
        for si, sheet in enumerate(workbook.findall(f'{{{S}}}sheets/{{{S}}}sheet'), 1):
            target = rels[sheet.get(f'{{{R}}}id')]
            part = target.lstrip('/') if target.startswith('/') else 'xl/' + target
            root = xml(z.read(part))
            cells = {c.get('r'): c for c in root.findall(f'.//{{{S}}}sheetData/{{{S}}}row/{{{S}}}c')}
            inherited = {}
            for merge in root.findall(f'{{{S}}}mergeCells/{{{S}}}mergeCell'):
                start, end = merge.get('ref').split(':')
                sc, sr = re.fullmatch(r'([A-Z]+)(\d+)', start).groups()
                ec, er = re.fullmatch(r'([A-Z]+)(\d+)', end).groups()
                if sc == ec and sc in 'BCDE':
                    for rn in range(int(sr), int(er) + 1): inherited[f'{sc}{rn}'] = start
            def get(column, rn):
                addr = f'{column}{rn}'
                return cell_text(cells.get(inherited.get(addr, addr)), strings)
            group = ''
            for r in root.findall(f'{{{S}}}sheetData/{{{S}}}row'):
                rn = int(r.get('r'))
                question = get('F', rn)
                if rn <= 7: continue
                if not question:
                    if get('A', rn): group = get('A', rn)
                    continue
                scope = get('B', rn)
                match = re.search(r'第\s*([1-5])(?:\.[12])?\s*级', scope)
                if scope and not match:
                    raise HTTPException(422, f'{name}模板第{rn}行适用范围无法识别：{scope}')
                items.append(dict(key=f's{si}-r{rn}', sheet=si, row=rn, part=part,
                                  originalCode=get('A', rn), scope=scope, minLevel=int(match[1]) if match else None,
                                  scopeMissing=not bool(match),
                                  group=group, category=get('C', rn), requirement=get('D', rn),
                                  networkScope=get('E', rn), question=question, remark=get('G', rn)))
            sheets.append(dict(part=part, name=sheet.get('name')))
    counts = Counter(i['originalCode'] for i in items if i['originalCode'])
    for item in items:
        original = item['originalCode']
        item['supplemented'] = not original or counts[original] > 1
        item['code'] = f"补充-S{item['sheet']}-R{item['row']}" if item['supplemented'] else original
    if not items: raise HTTPException(422, f'{name}模板未识别到检查项')
    return dict(name=name, sha=sha256(content).hexdigest(), filename=path.name, items=items, sheets=sheets)


def describe(selection):
    name, fallback = resolve(selection)
    data = deepcopy(parse_template(name))
    data['fallback'] = fallback
    for item in data['items']:
        answer = getattr(selection, 'answers', {}).get(item['key'], Answer())
        minimum = item['minLevel'] or answer.scopeLevel
        item['applicable'] = minimum is None or selection.level >= minimum
        item['proofRequired'] = selection.level in (2, 3) and item['applicable']
    data['supplementCount'] = sum(i['supplemented'] for i in data['items'])
    return data


def validate(draft):
    data = describe(draft)
    issues = []
    if not draft.name: issues.append(dict(key='', message='请填写被定级系统名称'))
    if draft.answers and (draft.templateKey != data['name'] or draft.templateSha != data['sha']):
        issues.append(dict(key='', message='模板已变更，请重新载入检查项后填写'))
    valid_keys = {i['key'] for i in data['items']}
    if set(draft.answers) - valid_keys: issues.append(dict(key='', message='包含不属于当前模板的检查项'))
    for item in data['items']:
        answer = draft.answers.get(item['key'], Answer())
        if item['scopeMissing'] and not answer.scopeLevel:
            issues.append(dict(key=item['key'], message=item['code'] + '：原表适用范围缺失，请核实并确认适用等级'))
        if not item['applicable']: continue
        if not answer.answer: issues.append(dict(key=item['key'], message=item['code'] + '：请选择答案'))
        if answer.answer == '不适用' and not answer.explanation:
            issues.append(dict(key=item['key'], message=item['code'] + '：请填写不适用说明'))
        if item['proofRequired'] and not (answer.evidence or answer.files):
            issues.append(dict(key=item['key'], message=item['code'] + '：请提供证明内容或附件'))
    return dict(ready=not issues, issues=issues, total=len(data['items']),
                applicable=sum(i['applicable'] for i in data['items']),
                proofRequired=sum(i['proofRequired'] for i in data['items']))


def put_cell(root, address, value):
    sheet_data = root.find(f'{{{S}}}sheetData')
    rn = int(re.search(r'\d+', address)[0])
    row = sheet_data.find(f'{{{S}}}row[@r="{rn}"]')
    if row is None:
        row = E.Element(f'{{{S}}}row', r=str(rn))
        next_row = next((r for r in sheet_data if int(r.get('r')) > rn), None)
        if next_row is None: sheet_data.append(row)
        else: sheet_data.insert(sheet_data.index(next_row), row)
    cell = row.find(f'{{{S}}}c[@r="{address}"]')
    if cell is None:
        cell = E.Element(f'{{{S}}}c', r=address)
        n = col_number(re.match('[A-Z]+', address)[0])
        after = next((c for c in row if col_number(re.match('[A-Z]+', c.get('r'))[0]) > n), None)
        if after is None: row.append(cell)
        else: row.insert(row.index(after), cell)
    for child in list(cell): cell.remove(child)
    cell.set('t', 'inlineStr')
    t = E.SubElement(E.SubElement(cell, f'{{{S}}}is'), f'{{{S}}}t')
    t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve'); t.text = value


def workbook_bytes(draft, data):
    changed = {}
    with ZipFile(template_path(data['name'])) as z:
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = xml(z.read('xl/sharedStrings.xml'))
            for node in strings.xpath('.//s:t', namespaces=NS):
                if node.text:
                    node.text = node.text.replace('是、否、不适用', '是、不适用').replace('是,否,不适用', '是,不适用')
            changed['xl/sharedStrings.xml'] = xml_bytes(strings)
        for sheet in data['sheets']:
            root = xml(z.read(sheet['part']))
            selected = [i for i in data['items'] if i['part'] == sheet['part']]
            # Keep original instructions, replacing only the answer choices.
            for node in root.xpath('.//s:t', namespaces=NS):
                if node.text:
                    node.text = node.text.replace('是、否、不适用', '是、不适用').replace('是,否,不适用', '是,不适用')
            validations = root.find(f'{{{S}}}dataValidations')
            if validations is None:
                validations = E.Element(f'{{{S}}}dataValidations')
                # OOXML places validations after conditionalFormatting and before hyperlinks/print.
                later = {'hyperlinks','printOptions','pageMargins','pageSetup','headerFooter','drawing','legacyDrawing','extLst'}
                before = next((c for c in root if E.QName(c).localname in later), None)
                if before is None: root.append(validations)
                else: root.insert(root.index(before), validations)
            for dv in list(validations):
                # Source validations target H answers. Preserve other-column validations.
                ranges = dv.get('sqref', '').split()
                if any(re.match(r'\$?H\$?\d', r) for r in ranges):
                    keep = [r for r in ranges if not re.match(r'\$?H\$?\d', r)]
                    if keep: dv.set('sqref', ' '.join(keep))
                    else: validations.remove(dv)
            for item in selected:
                answer = draft.answers.get(item['key'], Answer())
                off = not item['applicable']
                rn = item['row']
                put_cell(root, f'A{rn}', item['code'])
                put_cell(root, f'H{rn}', '不适用' if off else answer.answer)
                notes = ['不在本系统备案等级的适用范围内'] if off else [answer.explanation]
                if item['scopeMissing'] and answer.scopeLevel:
                    put_cell(root, f'B{rn}', f'第{answer.scopeLevel}级及以上')
                    notes.append('原表适用范围缺失；适用等级由填表人确认')
                if item['supplemented']:
                    notes.append('补充编号；原编号：' + (item['originalCode'] or '原表缺失'))
                put_cell(root, f'I{rn}', '；'.join(n for n in notes if n))
                # J is the original analysis/advice column, not an evidence slot; preserve it.
                dv = E.SubElement(validations, f'{{{S}}}dataValidation', type='list', errorStyle='stop',
                                  allowBlank='1', showErrorMessage='1', errorTitle='答案选项不正确',
                                  error='本项只能选择不适用' if off else '答案只能选择是或不适用', sqref=f'H{rn}')
                E.SubElement(dv, f'{{{S}}}formula1').text = '"不适用"' if off else '"是,不适用"'
            validations.set('count', str(len(validations)))
            changed[sheet['part']] = xml_bytes(root)
        out = io.BytesIO()
        with ZipFile(out, 'w', ZIP_DEFLATED) as target:
            for info in z.infolist(): target.writestr(info, changed.get(info.filename, z.read(info.filename)))
    return out.getvalue()


def safe_name(name):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .')[:100] or '未命名'


def paragraph(source, value, keep_next=False):
    p = deepcopy(source)
    for child in list(p):
        if child.tag != f'{{{W}}}pPr': p.remove(child)
    run = E.SubElement(p, f'{{{W}}}r')
    original_run = source.find(f'{{{W}}}r/{{{W}}}rPr')
    if original_run is not None: run.append(deepcopy(original_run))
    t = E.SubElement(run, f'{{{W}}}t'); t.text = value
    t.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
    if keep_next:
        props = p.find(f'{{{W}}}pPr')
        if props is None: props = E.Element(f'{{{W}}}pPr'); p.insert(0, props)
        if props.find(f'{{{W}}}keepNext') is None: props.insert(0, E.Element(f'{{{W}}}keepNext'))
    return p


def proof_bytes(draft, data, is_draft=False):
    """Clone the reference paragraph roles; discard every sample assertion and red placeholder."""
    source = ROOT / 'compliance-evidence-original.docx'
    attachments = {}
    with ZipFile(source) as z:
        doc = xml(z.read('word/document.xml'))
        body = doc.find(f'{{{W}}}body'); originals = list(body)
        section = deepcopy(body.find(f'{{{W}}}sectPr'))
        for c in list(body): body.remove(c)
        normal, heading, label = originals[1], originals[0], originals[2]
        body.append(paragraph(heading, draft.name + '符合性评测证明材料' + ('（草稿）' if is_draft else '')))
        body.append(paragraph(normal, f'备案等级：第{draft.level}级；采用模板：{data["name"]}'))
        body.append(paragraph(normal, '以下编号与同包Excel逐项对应。补充编号用于定位原表缺失或重复编号的检查项。'))
        rel_name = 'word/_rels/document.xml.rels'
        rels = xml(z.read(rel_name)) if rel_name in z.namelist() else E.Element(f'{{{PKG}}}Relationships', nsmap={None: PKG})
        types = xml(z.read('[Content_Types].xml'))
        media = {}; image_no = 0; proof_count = 0
        for item in data['items']:
            if not item['applicable']: continue
            answer = draft.answers.get(item['key'], Answer())
            if not (item['proofRequired'] or answer.evidence or answer.files): continue
            proof_count += 1
            body.append(paragraph(heading, item['code'] + '  ' + item['requirement'], True))
            body.append(paragraph(normal, item['question'], True))
            body.append(paragraph(normal, '评测答案：' + (answer.answer or '待填写'), True))
            if item['supplemented']:
                body.append(paragraph(normal, '补充编号；原编号：' + (item['originalCode'] or '原表缺失'), True))
            if item['scopeMissing']:
                body.append(paragraph(normal, f'原表适用范围缺失；填表人确认：第{answer.scopeLevel}级及以上' if answer.scopeLevel else '原表适用范围缺失，待确认', True))
            if answer.explanation: body.append(paragraph(normal, '答案说明：' + answer.explanation, True))
            body.append(paragraph(label, '符合性证明：', True))
            for line in (answer.evidence or ('证明附件见下列文件。' if answer.files else '待补充证明材料')).splitlines():
                body.append(paragraph(normal, line))
            for fi, file in enumerate(answer.files, 1):
                raw = file_bytes(file)
                folder = safe_name(item['code'])
                filename = f'{fi:02d}-' + safe_name(file.name)
                relative = '证明附件/' + folder + '/' + filename
                attachments[relative] = raw
                body.append(paragraph(normal, '附件：' + relative))
                if Path(file.name).suffix.lower() in {'.png', '.jpg', '.jpeg'}:
                    from docx import Document
                    from docx.shared import Inches
                    from PIL import Image
                    image_no += 1
                    ext = '.png' if raw.startswith(b'\x89PNG') else '.jpeg'
                    rid = f'rIdComplianceImage{image_no}'
                    media_name = f'compliance-image-{image_no}{ext}'
                    media['word/media/' + media_name] = raw
                    E.SubElement(rels, f'{{{PKG}}}Relationship', Id=rid, Type=R + '/image', Target='media/' + media_name)
                    if not any(c.get('Extension') == ext[1:] for c in types):
                        E.SubElement(types, f'{{{CT}}}Default', Extension=ext[1:], ContentType='image/png' if ext == '.png' else 'image/jpeg')
                    with Image.open(io.BytesIO(raw)) as im: width, height = im.size
                    pg = section.find(f'{{{W}}}pgSz'); margins = section.find(f'{{{W}}}pgMar')
                    max_width = (int(pg.get(f'{{{W}}}w')) - int(margins.get(f'{{{W}}}left')) - int(margins.get(f'{{{W}}}right'))) / 1440
                    inches = min(max_width, 6 * width / height)
                    # python-docx constructs drawing XML only; original document ZIP remains authoritative.
                    temporary = Document(); p = temporary.add_paragraph()
                    shape = p.add_run().add_picture(io.BytesIO(raw), width=Inches(inches))
                    drawing = xml(E.tostring(p._p))
                    drawing.xpath('.//a:blip', namespaces={'a':'http://schemas.openxmlformats.org/drawingml/2006/main'})[0].set(f'{{{R}}}embed', rid)
                    for prop in drawing.xpath('.//wp:docPr', namespaces={'wp':'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing'}): prop.set('id', str(1000 + image_no))
                    body.append(drawing)
            body.append(paragraph(normal, ''))
        if not proof_count: body.append(paragraph(normal, '本次没有需要编入证明材料的检查项。'))
        body.append(section)
        changed = {'word/document.xml': xml_bytes(doc), rel_name: xml_bytes(rels), '[Content_Types].xml': xml_bytes(types), **media}
        out = io.BytesIO()
        with ZipFile(out, 'w', ZIP_DEFLATED) as target:
            for info in z.infolist(): target.writestr(info, changed.pop(info.filename, z.read(info.filename)))
            for name, value in changed.items(): target.writestr(name, value)
    return out.getvalue(), attachments


def ensure_current(draft, data):
    if draft.answers and (draft.templateKey != data['name'] or draft.templateSha != data['sha']):
        raise HTTPException(422, '模板已变更，请重新载入检查项，避免使用其他模板的答案')
    if set(draft.answers) - {i['key'] for i in data['items']}:
        raise HTTPException(422, '答案包含当前模板以外的检查项')


@router.get('/schema')
def schema():
    return dict(types=CLASSIFICATION['types'], classificationTree=CLASSIFICATION['tree'], answerOptions=['是','不适用'])


@router.post('/template')
def get_template(selection: Selection): return describe(selection)


@router.post('/validate')
def check(draft: ComplianceDraft): return validate(draft)


def db():
    c = connect()
    c.execute('CREATE TABLE IF NOT EXISTS compliance_drafts (id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, updated TEXT NOT NULL, payload TEXT NOT NULL)')
    c.commit(); return c


@router.get('/drafts')
def list_drafts(request: Request):
    with closing(db()) as c:
        return [dict(r) for r in c.execute('SELECT id,name,updated FROM compliance_drafts WHERE owner=? ORDER BY updated DESC', (current_user(request)['id'],))]


def get_owned(identifier, owner):
    with closing(db()) as c:
        row = c.execute('SELECT payload FROM compliance_drafts WHERE id=? AND owner=?', (identifier, owner)).fetchone()
    if not row: raise HTTPException(404, '草稿不存在')
    return ComplianceDraft.model_validate_json(row['payload'])


@router.get('/drafts/{identifier}')
def read_draft(identifier: str, request: Request): return get_owned(identifier, current_user(request)['id'])


def save(draft, owner, identifier):
    with closing(db()) as c, c:
        c.execute('INSERT INTO compliance_drafts VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,updated=excluded.updated,payload=excluded.payload WHERE compliance_drafts.owner=excluded.owner',
                  (identifier, owner, draft.name or '未命名符合性评测表', datetime.now().astimezone().isoformat(), draft.model_dump_json()))
    return dict(id=identifier)


@router.post('/drafts')
def create(draft: ComplianceDraft, request: Request): return save(draft, current_user(request)['id'], uuid.uuid4().hex)


@router.put('/drafts/{identifier}')
def update(identifier: str, draft: ComplianceDraft, request: Request):
    owner = current_user(request)['id']; get_owned(identifier, owner)
    return save(draft, owner, identifier)


@router.post('/export')
def export(draft: ComplianceDraft, mode: str = 'final', kind: str = 'bundle'):
    if mode not in {'draft', 'final'} or kind not in {'bundle', 'table'}: raise HTTPException(422, '导出参数不正确')
    data = describe(draft); ensure_current(draft, data)
    result = validate(draft)
    if mode == 'final' and not result['ready']:
        raise HTTPException(422, dict(message='请补全答案及证明材料后再正式导出', **result))
    suffix = '（草稿）' if mode == 'draft' else ''
    name = safe_name(draft.name) + '符合性评测表' + suffix
    table = workbook_bytes(draft, data)
    if kind == 'table':
        payload, extension, mime = table, '.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    else:
        proof, files = proof_bytes(draft, data, mode == 'draft')
        stream = io.BytesIO()
        with ZipFile(stream, 'w', ZIP_DEFLATED) as z:
            z.writestr(name + '.xlsx', table)
            z.writestr(safe_name(draft.name) + '符合性评测证明材料' + suffix + '.docx', proof)
            for path, raw in files.items(): z.writestr(path, raw)
        payload, extension, mime = stream.getvalue(), '.zip', 'application/zip'
    return Response(payload, media_type=mime, headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name + extension), 'Cache-Control': 'no-store'})
