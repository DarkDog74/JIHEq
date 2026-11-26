"""Independent filing-information form and original-DOCX filling."""
from contextlib import closing
from copy import deepcopy
from datetime import date, datetime
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import uuid
from urllib.parse import quote
from zipfile import ZipFile

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from lxml import etree as E
from pydantic import BaseModel, ConfigDict, Field, field_validator
from .auth import current_user
from .report_generation import connect, CLASSIFICATION, UNIT_OPTIONS
from .template_report import NS, W, set_text, xml_bytes, replace, replace_span, text as node_text

router = APIRouter(prefix='/api/filing-information', tags=['备案信息表'])
TEMPLATE = Path(__file__).resolve().parents[1]/'templates/filing-information-original.docx'
TEMPLATE_SHA = '0439eecda0eceb349f72a13e2a177198c1189aecaf0324fd44b507b059dc6588'


def field(key, label, row=None, cell=None, *, kind='text', required=True, options=None, when=None):
    return dict(key=key, label=label, row=row, cell=cell, kind=kind, required=required, options=options or [], when=when)


SECTIONS = [
    dict(title='基础信息', fields=[
        field('name','网络/系统单元名称',0,1), field('startDate','投入运行时间',1,1,kind='date'),
        field('author','填表人',1,3), field('fillDate','填表时间',1,5,kind='date'),
        field('networkType','网络或系统类型',kind='network'), field('unitType','A类及B类单元',kind='unit'),
    ], groups=[]),
    dict(title='联系人与服务', fields=[
        field('contactName','联系人姓名',3,2),field('contactRole','职务/职称',3,4),
        field('officePhone','办公电话',4,2,required=False),field('email','电子邮件',4,4),field('mobile','移动电话',5,2),
        field('serviceArea','服务范围',9,2,kind='select',options=['全国','跨省（区、市）','全省（区、市）','跨地（市、区）','地（市、区）内','其它']),
        field('areaCount','跨区域数量',when={'serviceArea':['跨省（区、市）','跨地（市、区）']},kind='number'),
        field('areaOther','其它服务范围说明',when={'serviceArea':['其它']}),
        field('serviceUsers','服务对象',10,2,kind='select',options=['单位内部人员','社会公众人员','两者均包括','其他']),
        field('usersOther','其他服务对象说明',when={'serviceUsers':['其他']}),
        field('review','专家评审',11,1,kind='select',options=['未评审','已评审']),
        field('reviewNote','评审情况及材料说明',kind='textarea',required=False,when={'review':['已评审']}),
        field('level','所要申报的安全等级',12,1,kind='select',options=['1','2','3','4','5']),field('gradeDate','定级时间',12,3,kind='date'),
    ], groups=['maintainers']),
    dict(title='设备与软件', fields=[], groups=['hardware','security','basicSoftware','applications']),
    dict(title='网络与数据', fields=[
        field('ipv6','IPv6改造情况',25,1,kind='select',options=['已完成改造','部分改造','不适用']),
        field('ipv6Note','IPv6改造情况说明',26,1,kind='textarea',required=False),
        field('publicIp','是否拥有公网IP地址',27,1,kind='select',options=['是','否']),
        field('hasProtocols','是否存在主要的协议和端口（公网）',28,1,kind='select',options=['是','否']),
        field('userData','网络用户信息存储处理情况',35,1,kind='select',required=False,options=['未处理或存储信息','处理或存储信息']),
        field('userDataTypes','存储或处理的用户信息类型',kind='textarea',when={'userData':['处理或存储信息']}),
        field('bandwidth','接入带宽',36,1,required=False),
    ], groups=['protocols','networkData']),
    dict(title='域名信息', fields=[
        field('useDomain','是否使用域名',37,1,kind='select',required=False,options=['是','否']),
        field('useCn','是否使用.cn域名',37,3,kind='select',required=False,options=['是','否']),
        field('domains','网络单元所用域名',38,1,kind='textarea',required=False),
        field('nsRecords','NS记录',39,2,kind='textarea',required=False),field('aRecords','A记录',39,4,kind='textarea',required=False),
        field('registrar','域名注册机构名称',40,2,required=False),field('registrarPhone','注册机构办公电话',40,4,required=False),
    ], groups=[]),
]
FIELDS = {f['key']:f for s in SECTIONS for f in s['fields']}


def columns(labels):
    return [dict(key=str(i), label=label, options=['远程','本地'] if label=='维护方式' else []) for i,label in enumerate(labels)]


GROUPS = {
    'maintainers': dict(title='网络运维负责人', start=7, end=8, columns=columns(['网络运维责任人','部门名称','联系方式'])),
    'hardware': dict(title='主要硬件使用情况', start=14, end=15, columns=columns(['类型','品牌','型号','数量（台）','维护方式','已运行时间（天）','所在机房位置','负责人','联系方式','存在问题'])),
    'security': dict(title='安全系统使用情况', start=17, end=18, columns=columns(['类型','品牌','型号/系统名称','数量（台）','维护方式','已运行时间（天）','所在机房位置','负责人','联系方式','存在问题'])),
    'basicSoftware': dict(title='基础软件使用情况', start=20, end=21, columns=columns(['类型','厂家','当前版本','数量（套）','维护方式','已运行时间（天）','所在机房位置','承载设备','正版软件（是/否）','存在问题'])),
    'applications': dict(title='应用软件情况', start=23, end=24, columns=columns(['名称','当前版本','研发方（自行开发/第三方及单位）','所在机房位置','承载设备','数量（套）','维护方式','已运行时间（天）','域名（没有填无）','端口（没有填无）','URL（没有填无）','中间件类型（没有填无）','存在问题'])),
    'protocols': dict(title='主要协议和端口（公网）', start=30, end=31, columns=columns(['端口','端口描述（协议）','对应IP段'])),
    'networkData': dict(title='处理网络数据信息', start=33, end=34, columns=columns(['网络数据类型','数量（M/兆）'])),
}


class FilingDraft(BaseModel):
    model_config = ConfigDict(extra='forbid')
    fields: dict[str,str] = Field(default_factory=dict, max_length=60)
    collections: dict[str,list[dict[str,str]]] = Field(default_factory=dict, max_length=7)
    notApplicable: list[str] = Field(default_factory=list, max_length=7)

    @field_validator('fields')
    @classmethod
    def check_fields(cls, values):
        if set(values)-FIELDS.keys(): raise ValueError('存在未知表单字段')
        return {key: clean(value) for key,value in values.items()}

    @field_validator('collections')
    @classmethod
    def check_rows(cls, values):
        for group, rows in values.items():
            if group not in GROUPS or len(rows)>200: raise ValueError('明细分组或数量不正确')
            allowed={c['key'] for c in GROUPS[group]['columns']}
            for row in rows:
                if set(row)-allowed: raise ValueError('存在未知明细字段')
                for key,value in list(row.items()): row[key]=clean(value,1000)
        return values

    @field_validator('notApplicable')
    @classmethod
    def check_none(cls, values):
        if set(values)-GROUPS.keys() or 'maintainers' in values: raise ValueError('运维负责人须填写，其他无内容分组可选择无')
        return list(dict.fromkeys(values))


def clean(value, limit=4000):
    if len(value)>limit or any(ord(c)<32 and c not in '\n\r\t' for c in value): raise ValueError('内容过长或包含非法控制字符')
    return value.strip()


def applicable(f, values):
    return not f['when'] or all(values.get(key) in options for key,options in f['when'].items())


def validate(draft):
    f=draft.fields; issues=[]
    for section_index, section in enumerate(SECTIONS):
        for field in section['fields']:
            key=field['key']; value=f.get(key,'')
            if not applicable(field,f): continue
            if field['required'] and not value: issues.append(dict(key=key,message='请填写'+field['label'],step=section_index))
            if value and field['options'] and value not in field['options']: issues.append(dict(key=key,message=field['label']+'选项不正确',step=section_index))
            if value and field['kind']=='date':
                try: date.fromisoformat(value)
                except ValueError: issues.append(dict(key=key,message=field['label']+'日期格式不正确',step=section_index))
        for group in section['groups']:
            if group=='protocols' and f.get('hasProtocols')!='是': continue
            rows=draft.collections.get(group,[])
            if group in draft.notApplicable:
                if rows: issues.append(dict(key=group,message=GROUPS[group]['title']+'已选无，请清空已有明细或取消无',step=section_index))
                if group=='protocols': issues.append(dict(key=group,message='已选择存在公网协议和端口，请填写明细；没有时应选择否',step=section_index))
                continue
            if not rows: issues.append(dict(key=group,message='请添加'+GROUPS[group]['title']+'，没有则明确选择无',step=section_index))
            for n,row in enumerate(rows,1):
                missing=[c['label'] for c in GROUPS[group]['columns'] if not row.get(c['key'])]
                if missing: issues.append(dict(key=group,message=f'{GROUPS[group]["title"]}第{n}行请填写：'+ '、'.join(missing),step=section_index))
                for col in GROUPS[group]['columns']:
                    if col['options'] and row.get(col['key']) and row[col['key']] not in col['options']:
                        issues.append(dict(key=group,message=f'{GROUPS[group]["title"]}第{n}行{col["label"]}请按模板选择远程或本地',step=section_index))
    if f.get('unitType') and f['unitType'] not in UNIT_OPTIONS.get(f.get('networkType'),[]): issues.append(dict(key='unitType',message='请选择该系统类型下的有效A/B类单元',step=0))
    if f.get('unitType'):
        row=next((r for r in CLASSIFICATION['tree'].get(f.get('networkType'),[]) if r['A类单元']==f['unitType']),None)
        if row and row['B类单元']: issues.append(dict(key='unitType',message='请继续选择B类单元',step=0))
    if f.get('areaCount') and applicable(FIELDS['areaCount'],f) and (not f['areaCount'].isdigit() or int(f['areaCount'])<1): issues.append(dict(key='areaCount',message='跨区域数量应为正整数',step=1))
    if f.get('useDomain')=='否' and f.get('useCn')=='是': issues.append(dict(key='useCn',message='未使用域名时不能选择使用.cn域名',step=4))
    if f.get('useDomain')=='是' and not f.get('domains'): issues.append(dict(key='domains',message='请填写所用域名',step=4))
    if f.get('hasProtocols')=='是' and f.get('publicIp')=='否': issues.append(dict(key='hasProtocols',message='未拥有公网IP时请核对公网协议和端口选择',step=3))
    return dict(ready=not issues,issues=issues)


def fill_cell(cell,value):
    paras=cell.findall('w:p',NS)
    for i,p in enumerate(paras):
        set_text(p,value if i==0 else '')
        # Reference hints are red; completed user content is black.
        for run in p.findall('w:r',NS):
            prop=run.find('w:rPr',NS)
            if prop is None: prop=E.Element(W+'rPr');run.insert(0,prop)
            color=prop.find('w:color',NS)
            if color is None: color=E.SubElement(prop,W+'color')
            color.set(W+'val','000000')
            # Source blank slots sometimes inherit header emphasis. User values
            # use the normal body weight; genuine option underline runs stay intact.
            for tag,val in [('b','0'),('bCs','0'),('u','none')]:
                item=prop.find('w:'+tag,NS)
                if item is None:item=E.SubElement(prop,W+tag)
                item.set(W+'val',val)
        for node in p.xpath('.//w:t',namespaces=NS):
            if node.text and '\n' in node.text:
                lines=node.text.splitlines();node.text=lines[0]
                previous=node
                for line in lines[1:]:
                    br=E.Element(W+'br');previous.addnext(br)
                    text=E.Element(W+'t');text.text=line;br.addnext(text);previous=text


def mark_choice(cell,index):
    """Patch one checkbox character, leaving every paragraph/run/space intact."""
    positions=[m.start() for m in re.finditer('□',node_text(cell))]
    if index is not None and 0<=index<len(positions):
        start=positions[index];replace_span(cell,start,start+1,'☑')


def fill_brackets(cell,value):
    match=re.search(r'（[ \u3000]+）',node_text(cell))
    if match:replace_span(cell,match.start()+1,match.end()-1,value)


def append_note(cell,value):
    if not value:return
    p=cell.findall('w:p',NS)[-1]
    run=deepcopy(p.findall('w:r',NS)[-1]) if p.findall('w:r',NS) else E.Element(W+'r')
    for child in list(run):
        if child.tag!=W+'rPr':run.remove(child)
    E.SubElement(run,W+'t').text='；'+value
    p.append(run)


def restore_option_paragraphs(cell,prototype):
    if '□' in node_text(cell):return
    for p in cell.findall('w:p',NS):cell.remove(p)
    for p in prototype.findall('w:p',NS):cell.append(deepcopy(p))


def render(draft):
    raw=TEMPLATE.read_bytes()
    if sha256(raw).hexdigest()!=TEMPLATE_SHA: raise HTTPException(503,'备案信息表模板已变化，请重新核对字段映射')
    source=ZipFile(io.BytesIO(raw));root=E.fromstring(source.read('word/document.xml'))
    table=root.find('w:body/w:tbl',NS);rows=table.findall('w:tr',NS);f=draft.fields
    def put(row,cell,value):fill_cell(rows[row].findall('w:tc',NS)[cell],value)
    def cell(row,column):return rows[row].findall('w:tc',NS)[column]
    for key,field in FIELDS.items():
        if field['row'] is None: continue
        value=f.get(key,'') if applicable(field,f) else ''
        if field['kind']=='date' and value:
            try:
                dt=date.fromisoformat(value);value=f'{dt.year}年{dt.month}月{dt.day}日'
            except ValueError: pass
        if field['kind']=='select':
            mark_choice(cell(field['row'],field['cell']),field['options'].index(value) if value in field['options'] else None)
            continue
        put(field['row'],field['cell'],value)
    put(2,1,' / '.join(v for v in [f.get('networkType'),f.get('unitType')] if v))
    if f.get('serviceArea') in ['跨省（区、市）','跨地（市、区）']:
        paragraph=cell(9,2).findall('w:p',NS)[0 if f['serviceArea']=='跨省（区、市）' else 1]
        replace(paragraph,'跨     个','跨 '+f.get('areaCount','')+' 个')
    if f.get('serviceArea')=='其它':fill_brackets(cell(9,2),f.get('areaOther',''))
    if f.get('serviceUsers')=='其他':fill_brackets(cell(10,2),f.get('usersOther',''))
    # This source phrase is an example assertion, not a user-confirmed finding.
    replace(cell(11,1),'已通过专家评审','')
    if f.get('review')=='已评审':append_note(cell(11,1),f.get('reviewNote',''))
    if f.get('userData')=='处理或存储信息':
        replace(cell(35,1),'            （如：',' '+f.get('userDataTypes','')+' （如：')
    for group,spec in GROUPS.items():
        existing=rows[spec['start']:spec['end']+1]
        data=draft.collections.get(group,[])
        if group in draft.notApplicable or (group=='protocols' and f.get('hasProtocols')!='是'):data=[{'0':'无'}]
        prototype=deepcopy(existing[-1])
        first_cells=deepcopy(existing[0].findall('w:tc',NS))
        for n in range(len(existing),len(data)):
            clone=deepcopy(prototype)
            for node in clone.iter():
                for attr in list(node.attrib):
                    if E.QName(attr).localname in ['paraId','textId']:del node.attrib[attr]
            existing[-1].addnext(clone);existing.append(clone)
        for n,row in enumerate(existing):
            value=data[n] if n<len(data) else {}
            for i,target in enumerate(row.findall('w:tc',NS)[1:]):
                entered=value.get(str(i),'')
                col=spec['columns'][i]
                if col['options'] and entered in col['options']:
                    restore_option_paragraphs(target,first_cells[i+1]);mark_choice(target,col['options'].index(entered))
                elif group=='applications' and i==2 and entered and ('自行' in entered or '第三方' in entered):
                    restore_option_paragraphs(target,first_cells[i+1])
                    third=not entered.startswith('自行')
                    mark_choice(target,1 if third else 0)
                    provider=re.sub(r'^第三方(?:开发)?[（(：:\s]*','',entered).strip(' ）)') if third else ''
                    fill_brackets(target,provider)
                elif group=='applications' and i in [8,9,10,11] and entered:
                    restore_option_paragraphs(target,first_cells[i+1]);mark_choice(target,0 if entered=='无' else 1)
                    fill_brackets(target,'' if entered=='无' else entered)
                else:fill_cell(target,entered)
    result=io.BytesIO()
    with ZipFile(result,'w') as out:
        for entry in source.infolist():out.writestr(entry,xml_bytes(root) if entry.filename=='word/document.xml' else source.read(entry.filename))
    source.close();return result.getvalue()


def db():
    c=connect()
    c.execute('CREATE TABLE IF NOT EXISTS filing_drafts (id TEXT PRIMARY KEY,owner TEXT NOT NULL,name TEXT NOT NULL,updated TEXT NOT NULL,payload TEXT NOT NULL)')
    c.commit();return c


@router.get('/schema')
def schema():return dict(sections=SECTIONS,groups=GROUPS,classificationTree=CLASSIFICATION['tree'],types=CLASSIFICATION['types'])


def load_demo():
    sample=json.loads(TEMPLATE.with_name('filing-information-demo.json').read_text(encoding='utf-8'))
    draft=FilingDraft.model_validate(sample['draft'])
    return dict(draft=draft,source=sample['source'],notes=sample['notes'],validation=validate(draft))


@router.get('/demo')
def demo(request:Request):
    if current_user(request).get('role')!='admin':
        raise HTTPException(403,'参考演示仅供管理员开发调试使用')
    return load_demo()


@router.post('/validate')
def check(draft:FilingDraft):return validate(draft)


@router.get('/drafts')
def list_drafts(request:Request):
    with closing(db()) as c:return [dict(r) for r in c.execute('SELECT id,name,updated FROM filing_drafts WHERE owner=? ORDER BY updated DESC',(current_user(request)['id'],)).fetchall()]


def get_owned(identifier,owner):
    with closing(db()) as c:row=c.execute('SELECT payload FROM filing_drafts WHERE id=? AND owner=?',(identifier,owner)).fetchone()
    if not row:raise HTTPException(404,'草稿不存在')
    return FilingDraft.model_validate_json(row['payload'])


@router.get('/drafts/{identifier}')
def read_draft(identifier:str,request:Request):return get_owned(identifier,current_user(request)['id'])


def save(draft,owner,identifier):
    with closing(db()) as c,c:c.execute('INSERT INTO filing_drafts VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,updated=excluded.updated,payload=excluded.payload WHERE filing_drafts.owner=excluded.owner',(identifier,owner,draft.fields.get('name') or '未命名备案信息表',datetime.now().astimezone().isoformat(),draft.model_dump_json()))
    return dict(id=identifier)


@router.post('/drafts')
def create(draft:FilingDraft,request:Request):return save(draft,current_user(request)['id'],uuid.uuid4().hex)


@router.put('/drafts/{identifier}')
def update(identifier:str,draft:FilingDraft,request:Request):
    owner=current_user(request)['id'];get_owned(identifier,owner);return save(draft,owner,identifier)


@router.post('/export')
def export(draft:FilingDraft,mode:str='final'):
    if mode not in ['draft','final']:raise HTTPException(422,'导出模式不正确')
    result=validate(draft)
    if mode=='final' and not result['ready']:raise HTTPException(422,dict(message='请补全必填内容后再生成正式文件',**result))
    name=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',draft.fields.get('name') or '未命名单元')[:80]
    filename=name+'备案信息表'+('-草稿' if mode=='draft' else '')+'.docx'
    return Response(render(draft),media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(filename)})
