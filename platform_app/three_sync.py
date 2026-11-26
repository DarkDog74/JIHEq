"""Template-based three-synchronizations report and conditional equipment list."""
from contextlib import closing
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import re
from typing import Literal
from urllib.parse import quote
import uuid
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from lxml import etree as E
from pydantic import BaseModel, ConfigDict, Field, field_validator
from .auth import current_user
from .report_generation import connect
from .template_report import NS, W, replace_span, set_text, text, xml_bytes

router = APIRouter(prefix='/api/three-sync', tags=['三同步报告'])
ROOT = Path(__file__).resolve().parents[1] / 'templates/three-sync'
CHANGE_TYPES = ['新建', '改建', '扩建']
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
SN = {'s': S}


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def clean(value):
    if any(ord(c) < 32 and c not in '\n\r\t' for c in value): raise ValueError('内容含非法控制字符')
    return value.strip()


class Equipment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    networkUnit: str = Field(default='', max_length=300)
    project: str = Field(default='', max_length=300)
    measures: str = Field(default='', max_length=500)
    notes: str = Field(default='', max_length=80)

    @field_validator('*')
    @classmethod
    def clean_fields(cls, value): return clean(value)


class ThreeSyncDraft(BaseModel):
    model_config = ConfigDict(extra='forbid')
    company: str = Field(default='中国移动通信集团浙江有限公司省公司', max_length=300)
    name: str = Field(default='', max_length=500)
    business: Literal['existing', 'new'] = 'existing'
    changes: list[Literal['新建','改建','扩建']] = Field(default_factory=list, max_length=3)
    summary: str = Field(default='', max_length=500)
    signDate: str = Field(default='', max_length=10)
    bodyYear: int | None = Field(default=None, ge=1000, le=9999, strict=True)
    equipment: list[Equipment] = Field(default_factory=list, max_length=200)

    @field_validator('company','name','summary','signDate')
    @classmethod
    def clean_fields(cls, value): return clean(value)

    @field_validator('changes')
    @classmethod
    def normalize_changes(cls, values): return [c for c in CHANGE_TYPES if c in values]


def years(draft):
    try: signature_year = date.fromisoformat(draft.signDate).year
    except ValueError: signature_year = today().year
    return dict(bodyYear=draft.bodyYear if draft.bodyYear is not None else signature_year - (draft.business == 'existing'), signatureYear=signature_year)


def validate(draft):
    issues = []
    if not draft.company: issues.append(dict(key='company', message='请填写完整公司名称'))
    if not draft.name: issues.append(dict(key='name', message='请填写通信网络单元／系统名称'))
    try:
        signed = date.fromisoformat(draft.signDate)
        if signed.year < 1000: issues.append(dict(key='signDate', message='落款日期请使用有效四位年份'))
    except ValueError: issues.append(dict(key='signDate', message='请填写有效落款日期'))
    if draft.business == 'new' and '新建' not in draft.changes:
        issues.append(dict(key='changes', message='新增系统须选择新建，并填写配套设备／项目清单'))
    if draft.changes:
        if not draft.equipment: issues.append(dict(key='equipment', message='发生新建、改建或扩建时，至少填写一条设备／项目清单'))
        for i, row in enumerate(draft.equipment, 1):
            for key, label in [('networkUnit','通信网络单元名称'),('project','新建（改建、扩建）项目名称'),('measures','网络安全配套措施')]:
                if not getattr(row, key): issues.append(dict(key='equipment', message=f'第{i}条请填写{label}'))
    return dict(ready=not issues, issues=issues, **years(draft), needsEquipment=bool(draft.changes))


def load_template(filename):
    try:
        payload = (ROOT / filename).read_bytes()
        manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
        if sha256(payload).hexdigest() != manifest[filename]: raise ValueError('模板版本发生变化')
        return payload
    except (OSError, KeyError, ValueError) as exc:
        raise HTTPException(503, '三同步模板缺失或发生变化，请联系管理员核对模板映射') from exc


def summary_text(draft):
    if draft.summary: return draft.summary
    if not draft.equipment: return '待填写建设内容'
    first = draft.equipment[0].project or '待填写项目'
    return first + (f'等{len(draft.equipment)}项工程' if len(draft.equipment) > 1 else '')


def word_bytes(draft):
    filename = 'changed.docx' if draft.changes else 'unchanged.docx'
    with ZipFile(io.BytesIO(load_template(filename))) as source:
        doc = E.fromstring(source.read('word/document.xml'))
        paras = doc.findall('w:body/w:p', NS)
        set_text(paras[1], (draft.company or '待填写公司名称') + '三同步情况报告')
        p = paras[6]; original = text(p)
        if draft.changes:
            edits = [(original.index('xxxxxx'), 6, draft.name or '待填写系统名称'),
                     (original.index('2019'), 4, str(years(draft)['bodyYear'])),
                     (original.index('新增（扩建，改建）'), len('新增（扩建，改建）'), '、'.join(draft.changes)),
                     (original.rindex('xxxxxx'), 6, summary_text(draft))]
        else:
            edits = [(original.index('xxxx'), 4, draft.name or '待填写系统名称'),
                     (original.index('在xxx年度')+1, 3, str(years(draft)['bodyYear']))]
        for start, length, value in sorted(edits, reverse=True): replace_span(p, start, start + length, value)
        set_text(paras[11], draft.company or '待填写公司名称')
        try: signed = date.fromisoformat(draft.signDate)
        except ValueError: signed = today()
        set_text(paras[12], f'{signed.year}年 {signed.month}月 {signed.day}日')
        output = io.BytesIO()
        with ZipFile(output, 'w', ZIP_DEFLATED) as target:
            for entry in source.infolist():
                target.writestr(entry, xml_bytes(doc) if entry.filename == 'word/document.xml' else source.read(entry.filename))
    return output.getvalue()


def put_text(cell, value):
    for child in list(cell): cell.remove(child)
    cell.set('t','inlineStr')
    node = E.SubElement(E.SubElement(cell, f'{{{S}}}is'), f'{{{S}}}t')
    node.set('{http://www.w3.org/XML/1998/namespace}space','preserve'); node.text = value


def line_count(value, width):
    return sum(max(1, math.ceil(sum(2 if ord(c)>127 else 1 for c in line) / max(1,width-2))) for line in value.split('\n'))


def equipment_bytes(draft):
    with ZipFile(io.BytesIO(load_template('equipment.xlsx'))) as source:
        sheet = E.fromstring(source.read('xl/worksheets/sheet1.xml'))
        styles = E.fromstring(source.read('xl/styles.xml'))
        formats = styles.find('s:cellXfs', SN)
        wrapped = {}
        for original in [6,7,8]:
            style = deepcopy(formats[original])
            alignment = style.find('s:alignment', SN)
            if alignment is None: alignment = E.SubElement(style, f'{{{S}}}alignment')
            alignment.set('wrapText','1'); wrapped[str(original)] = str(len(formats)); formats.append(style)
        formats.set('count',str(len(formats)))
        data = sheet.find('s:sheetData', SN)
        prototype = deepcopy(data.find('s:row[@r="4"]', SN))
        for row in list(data)[2:]: data.remove(row)
        title = (draft.company or '待填写公司名称') + '网络安全三同步情况报告新建、改建、扩建项目清单'
        title_cell = data[0].find('s:c[@r="A1"]', SN); put_text(title_cell,title)
        title_cell.set('s',wrapped['8'])
        data[0].set('ht',str(max(54,line_count(title,115)*20+10)))
        widths = [5,49,32,38,10]
        for i, item in enumerate(draft.equipment,3):
            row = deepcopy(prototype); row.set('r',str(i))
            values = [str(i-2),item.networkUnit,item.project,item.measures,item.notes]
            for col, cell, value in zip('ABCDE',list(row),values):
                cell.set('r',col+str(i)); cell.set('s',wrapped.get(cell.get('s'),cell.get('s'))); put_text(cell,value)
            height = max(35,max(line_count(value,width) for value,width in zip(values,widths))*15+10)
            row.set('ht',str(min(409,height))); row.set('customHeight','1'); data.append(row)
        last = max(2,len(draft.equipment)+2)
        sheet.find('s:dimension', SN).set('ref',f'A1:E{last}')
        workbook = E.fromstring(source.read('xl/workbook.xml'))
        for defined in workbook.findall('s:definedNames/s:definedName', SN):
            if defined.get('name') == '_xlnm.Print_Area':
                prefix = defined.text.rsplit('!',1)[0]; defined.text = f'{prefix}!$A$1:$E${last}'
        changed = {'xl/worksheets/sheet1.xml':xml_bytes(sheet),'xl/styles.xml':xml_bytes(styles),'xl/workbook.xml':xml_bytes(workbook)}
        output = io.BytesIO()
        with ZipFile(output,'w',ZIP_DEFLATED) as target:
            for entry in source.infolist(): target.writestr(entry, changed.get(entry.filename,source.read(entry.filename)))
    return output.getvalue()


def db():
    c = connect(); c.execute('CREATE TABLE IF NOT EXISTS three_sync_drafts (id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, updated TEXT NOT NULL, payload TEXT NOT NULL)'); c.commit(); return c


@router.get('/schema')
def schema(): return dict(today=today().isoformat(), currentYear=today().year, changeTypes=CHANGE_TYPES, defaultCompany='中国移动通信集团浙江有限公司省公司')


@router.post('/validate')
def check(draft: ThreeSyncDraft): return validate(draft)


@router.get('/drafts')
def list_drafts(request: Request):
    with closing(db()) as c: return [dict(r) for r in c.execute('SELECT id,name,updated FROM three_sync_drafts WHERE owner=? ORDER BY updated DESC',(current_user(request)['id'],))]


def get_owned(identifier,owner):
    with closing(db()) as c: row = c.execute('SELECT payload FROM three_sync_drafts WHERE id=? AND owner=?',(identifier,owner)).fetchone()
    if not row: raise HTTPException(404,'草稿不存在')
    return ThreeSyncDraft.model_validate_json(row['payload'])


@router.get('/drafts/{identifier}')
def read_draft(identifier: str, request: Request): return get_owned(identifier,current_user(request)['id'])


def save(draft,owner,identifier):
    with closing(db()) as c,c:
        c.execute('INSERT INTO three_sync_drafts VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,updated=excluded.updated,payload=excluded.payload WHERE three_sync_drafts.owner=excluded.owner',
                  (identifier,owner,draft.name or '未命名三同步报告',datetime.now(timezone.utc).isoformat(),draft.model_dump_json()))
    return dict(id=identifier)


@router.post('/drafts')
def create(draft: ThreeSyncDraft, request: Request): return save(draft,current_user(request)['id'],uuid.uuid4().hex)


@router.put('/drafts/{identifier}')
def update(identifier: str,draft: ThreeSyncDraft,request: Request):
    owner=current_user(request)['id'];get_owned(identifier,owner);return save(draft,owner,identifier)


@router.post('/export')
def export(draft: ThreeSyncDraft, mode: Literal['draft','final']='final'):
    result = validate(draft)
    if mode == 'final' and not result['ready']: raise HTTPException(422,dict(message='请补全三同步报告及设备清单后再正式生成',**result))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',draft.name or '未命名系统')[:100]
    suffix = '（草稿）' if mode == 'draft' else ''
    filename = name + '三同步情况报告' + suffix
    payload = word_bytes(draft)
    if draft.changes:
        output = io.BytesIO()
        with ZipFile(output,'w',ZIP_DEFLATED) as z:
            z.writestr(filename+'.docx',payload)
            z.writestr(name+'三同步报告新建、改建、扩建设备清单'+suffix+'.xlsx',equipment_bytes(draft))
        payload, mime, extension = output.getvalue(),'application/zip','.zip'
    else: mime, extension = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document','.docx'
    return Response(payload,media_type=mime,headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(filename+extension),'Cache-Control':'no-store'})
