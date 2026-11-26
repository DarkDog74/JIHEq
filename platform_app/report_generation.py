"""Independent report authoring: user-scoped drafts, validation and DOCX export.

No audit tasks, model calls or audit material directories are written here.
"""
from __future__ import annotations

import base64
import binascii
import io
import ipaddress
import json
import math
import re
import sqlite3
import uuid
import zipfile
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, FileResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .auth import current_user
from .config import STATE_ROOT

router = APIRouter(prefix="/api/report-generation", tags=["报告编制"])


@router.get('/assets/template')
def download_asset_template():
    return FileResponse(Path(__file__).resolve().parents[1] / 'templates/asset_inventory.xlsx',
                        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        filename='资产清单模板.xlsx', headers={'Cache-Control': 'no-store'})


@router.post('/assets/import')
async def import_asset_excel(request: Request, filename: str = ''):
    from .asset_inventory import MAX_UPLOAD, parse_assets
    if not filename.lower().endswith('.xlsx'):
        raise HTTPException(422, '请上传.xlsx文件；旧版.xls请在Excel中另存为.xlsx后上传')
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_UPLOAD: raise HTTPException(413, '资产清单文件不能超过5MB')
    try:
        return parse_assets(bytes(raw))
    except (ValueError, KeyError, IndexError, OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise HTTPException(422, str(exc) if isinstance(exc, ValueError) else 'Excel文件损坏或格式不正确，请重新另存为.xlsx后上传') from exc


STORE_PATH = STATE_ROOT / "report-generation.db"
CLASSIFICATION = json.loads((Path(__file__).resolve().parents[1] / "templates/system-classification.json").read_text(encoding="utf-8-sig"))
UNIT_OPTIONS = {
    network: [value for row in CLASSIFICATION['tree'][network]
              for value in [row['A类单元'], *[row['A类单元'] + ' / ' + b for b in row['B类单元']]]]
    for network in CLASSIFICATION['types']
}


def field(key, label, kind="text", *, required=True, hint="", options=None, cloud=False):
    return dict(key=key, label=label, kind=kind, required=required, hint=hint,
                options=options or [], cloud=cloud)


STEPS = [
    dict(title="基础信息", subtitle="确定唯一对象与本次报告版本", fields=[
        field("name", "定级对象名称", hint="至少包含企业和系统名称；更新时沿用原名称。"),
        field("responsibleUnit", "负责单位", hint="填写负责系统建设维护及安全管理的完整单位名称，两处职责表述统一使用。"),
        field("version", "报告版本号", hint="如 1.0，与最新修订记录对应。"),
        field("date", "报告日期", "date"), field("author", "编制人"),
        field("reviewer", "审阅人", required=False, hint="原模板修订表列宽固定，最多4个汉字等宽长度。"),
        field("change", "本次修订摘要", required=False, hint="原模板修订表为固定行高，最多8个汉字等宽长度。"),
        field("category", "文档类别", required=False),
        field("subcategory", "文档子类别", required=False),
        field("summary", "文档摘要", required=False, hint="留空保留模板空栏；固定行高，最多28个汉字等宽长度。"),
    ]),
    dict(title="业务与定级对象", subtitle="描述实际业务，为定级提供事实依据", fields=[
        field("overview", "系统概述", "textarea", hint="建设目的、主要功能、建设或运营主体、合作方。"),
        field("business", "业务应用范围", "textarea"), field("area", "服务范围", "textarea"),
        field("users", "用户类型", "textarea", hint="填写用户类型、用户数量或容量及统计口径（数量、单位、统计时间和数据来源）。"),
        field("networkType", "网络或系统类型", "select", options=CLASSIFICATION['types'], hint="选项来自系统划分材料，选定后联动显示对应单元。"),
        field("unitType", "A类及B类单元", "select", hint="先选A类；有B类划分时继续选B类，无B类划分时无需再选。"),
    ]),
    dict(title="管理与技术", subtitle="明确责任分工、部署环境和系统边界", fields=[
        field("company", "所属单位基本情况", "textarea", hint="使用经确认的现行介绍，避免沿用模板历史经营数据。"),
        field("management", "安全管理架构与责任分工", "textarea", hint="主管、安全管理、建设、运营、维护和第三方职责。"),
        field("deployment", "是否使用云服务平台", "checkbox", required=False, options=["物理机或虚拟机", "云部署", "混合部署"]),
        field("roomLocation", "机房部署位置", hint="填写完整位置，如某市某园区某楼某机房；替换物理环境中的部署位置。"),
        field("hardware", "硬件设备部署情况", "textarea"),
        field("boundary", "网络边界划分（含对接系统及连接用途）", "textarea", hint="统一描述边界、出入口、防护措施及对接系统的名称、连接方式和用途；无对接时如实说明。"),
        field("cloudUsage", "云服务平台使用情况", "textarea", cloud=True,
              hint="请自行编写完整内容，可说明平台名称、运营者、资源及IP、位置、职责边界和安全评估情况；报告直接使用填写原文。"),
    ]),
    dict(title="资产与拓扑", subtitle="维护资产明细并上传真实网络拓扑", fields=[
        field("topologyText", "网络拓扑说明", "textarea", required=False, hint="可补充系统范围、区域及对外连接说明；应与图一致。"),
    ]),
    dict(title="定级依据", subtitle="记录三要素、权重和经确认的定级结果", fields=[
        field("i", "社会影响力 I", "select", options=["1", "2", "3", "4", "5"]),
        field("iReason", "社会影响力赋值理由", "textarea"),
        field("r", "规模和服务范围 R", "select", options=["1", "2", "3", "4", "5"]),
        field("rReason", "规模和服务范围赋值理由", "textarea"),
        field("v", "服务重要性 V", "select", options=["1", "2", "3", "4", "5"]),
        field("vReason", "服务重要性赋值理由", "textarea"),
        field("weights", "权重 α、β、γ", hint="用逗号分隔；支持小数及 1/3，合计应为1。"),
        field("method", "定级方法及权重理由", "readonly", hint="沿用模板说明，自动替换系统名称。"),
        field("k", "安全等级值 k", "readonly", hint="按模板公式计算，四舍五入保留一位小数。"),
        field("level", "最终安全等级", "readonly"),
    ]),
    dict(title="检查与生成", subtitle="核对完整性，生成原模板格式的Word报告", fields=[]),
]
FIELD_INDEX = {f["key"]: f for s in STEPS for f in s["fields"]}


def calculate_fields(fields):
    from fractions import Fraction
    fields.setdefault('weights', '1/3,1/3,1/3')
    name = fields.get('name') or '【待补充系统名称】'
    fields['method'] = f'另外根据{name}的社会影响力、规模和服务范围、提供服务的重要性的不同重要性，我们取α=β=γ=1/3。'
    fields['k'] = fields['level'] = ''
    try:
        weights = [float(Fraction(v.strip())) for v in re.split(r'[,，]', fields['weights'])]
        factors = [int(fields[key]) for key in ['i', 'r', 'v']]
        if len(weights) != 3 or any(not math.isfinite(w) or not 0 <= w <= 1 for w in weights) or abs(sum(weights)-1) > 1e-6 or any(not 1 <= v <= 5 for v in factors):
            return
        k = round(math.log2(sum(w * 2 ** v for w, v in zip(weights, factors))), 1)
        fields['k'] = f'{k:g}'
        fields['level'] = str(1 if k < 1.5 else 2 if k < 2.5 else 3 if k < 4 else 4 if k < 4.5 else 5)
    except (KeyError, ValueError, ZeroDivisionError, OverflowError):
        pass


class Asset(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=300)
    ip: str = ""
    mappedIp: str = ""
    domain: str = ""
    type: str = ""
    model: str = ""
    vendor: str = ""
    location: str = ""
    owner: str = ""

    @field_validator("*")
    @classmethod
    def clean_text(cls, text):
        if any(ord(c) < 32 and c not in "\n\r\t" for c in text):
            raise ValueError("资产字段包含非法控制字符")
        return text.strip()


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fields: dict[str, str] = Field(default_factory=dict, max_length=60)
    assets: list[Asset] = Field(default_factory=list, max_length=1000)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=100)
    topology: str = Field(default="", max_length=7_000_000)
    demo: bool = False
    confirmed: bool = False
    preserve_reference: bool = True

    @field_validator("fields")
    @classmethod
    def check_fields(cls, values):
        values = dict(values)
        # Fold the retired capacity field into user information on load/save/export.
        scale = values.pop('scale', '')
        if scale.strip():
            values['users'] = '\n'.join(v for v in [values.get('users', ''), scale] if v)
        # Preserve older drafts' separate connection text in the merged field.
        connections = values.pop('connections', '')
        if connections:
            values['boundary'] = '\n'.join(v for v in [values.get('boundary', ''), connections] if v)
        values.pop('topologyIps', None)
        legacy_cloud = [('cloudName', '云平台名称及运营者'), ('cloudLocation', '云平台物理位置与服务范围'),
                        ('cloudResources', '所用云资源及IP'), ('cloudBoundary', '平台与租户边界及职责'),
                        ('cloudAssessment', '云平台安全等级及评估信息')]
        if not values.get('cloudUsage'):
            legacy_text = '\n'.join(label + '：' + values[key] for key, label in legacy_cloud if values.get(key))
            if legacy_text:
                values['cloudUsage'] = legacy_text
        for key, _ in legacy_cloud:
            values.pop(key, None)
        # Older saved drafts may still carry the removed department field.
        # Do not infer the responsible unit from a different responsibility.
        values = {k: v for k, v in values.items() if k not in {"unit", "department", "physical"}}
        if set(values) - FIELD_INDEX.keys():
            raise ValueError("存在未定义字段")
        for text in values.values():
            if len(text) > 10000 or any(ord(c) < 32 and c not in "\n\r\t" for c in text):
                raise ValueError("字段过长或包含非法控制字符")
        return {k: v.strip() for k, v in values.items()}

    @field_validator("history")
    @classmethod
    def check_history(cls, values):
        allowed = {"version", "date", "author", "reviewer", "change"}
        if any(set(row) - allowed or any(len(v) > 2000 for v in row.values()) for row in values):
            raise ValueError("历史修订记录格式错误")
        if any(any(ord(c) < 32 and c not in "\n\r\t" for c in value) for row in values for value in row.values()):
            raise ValueError("修订记录包含非法控制字符")
        return values

    @field_validator("topology")
    @classmethod
    def check_topology(cls, text):
        if text:
            image_bytes(text)
        return text


def image_bytes(text):
    match = re.fullmatch(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/=\r\n]+)", text)
    if not match:
        raise ValueError("拓扑仅支持PNG或JPEG图片")
    try:
        raw = base64.b64decode(match[2], validate=True)
        if len(raw) > 5 * 1024 * 1024:
            raise ValueError("拓扑图片不能超过5MB")
        with Image.open(io.BytesIO(raw)) as img:
            if img.format not in {"PNG", "JPEG"} or img.width * img.height > 24_000_000:
                raise ValueError("图片格式不匹配或分辨率过大")
            img.verify()
        return raw
    except (binascii.Error, UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("拓扑图片损坏或格式不正确") from error


def is_cloud(draft):
    return draft.fields.get("deployment") in {"云部署", "混合部署"}


def applicable_fields(draft):
    return [f for f in FIELD_INDEX.values()
            if (not f["cloud"] or is_cloud(draft))
            and not (draft.preserve_reference and f["key"] in {"company", "management"})]


def ips(text):
    return [x for x in re.split(r"[\s,，;；]+", text.strip()) if x]


def validate(draft):
    calculate_fields(draft.fields)
    issues = []
    def issue(key, message, step):
        issues.append(dict(key=key, message=message, step=step))
    fields = draft.fields
    if fields.get('unitType') and fields['unitType'] not in UNIT_OPTIONS.get(fields.get('networkType'), []):
        issue('unitType', '请选择当前网络或系统类型下的有效A类及B类单元', 1)
    elif fields.get('unitType'):
        selected = next((row for row in CLASSIFICATION['tree'].get(fields.get('networkType'), [])
                         if row['A类单元'] == fields['unitType']), None)
        if selected and selected['B类单元']:
            issue('unitType', '该A类单元有B类划分，请继续选择B类单元', 1)
    for n, step in enumerate(STEPS):
        for f in step["fields"]:
            if draft.preserve_reference and f["key"] in {"company", "management"}:
                continue
            if f["cloud"] and not is_cloud(draft):
                continue
            if f["required"] and not fields.get(f["key"]):
                issue(f["key"], "请补充" + f["label"], n)
            if fields.get(f["key"]) and f["options"] and fields[f["key"]] not in f["options"]:
                issue(f["key"], f["label"] + "取值不正确", n)
    if fields.get("date"):
        try:
            date.fromisoformat(fields["date"])
        except ValueError:
            issue("date", "报告日期格式不正确", 0)
    if not draft.assets:
        issue("assets", "请至少补充一条资产", 3)
    known_ips = set()
    for n, asset in enumerate(draft.assets, 1):
        if not all(getattr(asset, key) for key in ("ip", "type", "model", "vendor", "location", "owner")):
            issue("assets", f"第{n}条资产有未填写字段", 3)
        for ip in ips(asset.ip):
            try:
                normalized = str(ipaddress.ip_address(ip))
                if normalized in known_ips:
                    issue("assets", f"资产IP重复：{ip}，请核对设备对应关系", 3)
                known_ips.add(normalized)
            except ValueError:
                issue("assets", f"第{n}条资产IP格式错误：{ip}", 3)
    if not draft.topology:
        issue("topology", "请上传网络拓扑图", 3)
    if fields.get("weights"):
        try:
            from fractions import Fraction
            values = [float(Fraction(v.strip())) for v in re.split(r"[,，]", fields["weights"])]
            if len(values) != 3 or any(not math.isfinite(v) or v < 0 or v > 1 for v in values) or abs(sum(values) - 1) > 1e-6:
                raise ValueError
        except (ValueError, ZeroDivisionError, OverflowError):
            issue("weights", "请填写三个有效权重且合计为1，例如 1/3,1/3,1/3", 4)
    if fields.get("k"):
        try:
            k = float(fields["k"])
            if not math.isfinite(k) or not 1 <= k <= 5:
                raise ValueError
            level = 1 if k < 1.5 else 2 if k < 2.5 else 3 if k < 4 else 4 if k < 4.5 else 5
            if fields.get("level") and str(level) != fields["level"]:
                issue("level", "最终等级与模板的k值映射区间不一致", 4)
        except ValueError:
            issue("k", "安全等级值应在1至5之间", 4)
    for row in draft.history:
        if not all(row.get(k, "").strip() for k in ["version", "date", "author"]):
            issue("history", "历史修订记录缺少版本、日期或作者", 0)
        if row.get("version") == fields.get("version"):
            issue("history", "历史记录版本与本次版本重复，请核对", 0)
    issues.extend(capacity_issues(draft))
    required = [f for f in applicable_fields(draft) if f["required"]]
    complete = sum(bool(fields.get(f["key"])) for f in required)
    return dict(issues=issues, calculated={key: fields[key] for key in ["method", "k", "level"]}, completed=complete, total=len(required),
                ready=not issues and draft.confirmed and not draft.demo)


def capacity_issues(draft):
    # Conservative budgets for this SHA-pinned template's exact-height cells.
    # Reject oversized inputs instead of shrinking fonts or silently clipping.
    def width(value):
        return sum(0.6 if ord(c) < 128 else 1 for c in value)
    caps = {"version": 8, "author": 8, "reviewer": 4, "change": 8,
            "category": 28, "subcategory": 28, "summary": 28}
    issues = []
    for key, limit in caps.items():
        value = draft.fields.get(key, "")
        if width(value) > limit or '\n' in value:
            issues.append(dict(key=key, step=0, capacity=True,
                               message=f"{FIELD_INDEX[key]['label']}超过原模板固定单行容量，请精简至{limit}个汉字等宽长度以内"))
    for n, row in enumerate(draft.history, 1):
        for key in ["version", "author", "reviewer", "change"]:
            if width(row.get(key, "")) > caps[key] or '\n' in row.get(key, ""):
                issues.append(dict(key="history", step=0, capacity=True,
                                   message=f"第{n}条历史记录的{FIELD_INDEX[key]['label']}超出固定单行容量，请精简"))
    return issues


def docx_bytes(draft, mode="draft"):
    calculate_fields(draft.fields)
    from .template_report import render_template
    # Draft/demo states are identified by the UI and file name, without adding
    # extra banner paragraphs to the original report layout.
    return render_template(draft)


def connect():
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(STORE_PATH)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, updated TEXT NOT NULL, payload TEXT NOT NULL)")
    return c


def get_owned(draft_id, owner):
    with closing(connect()) as c:
        row = c.execute("SELECT * FROM drafts WHERE id=? AND owner=?", (draft_id, owner)).fetchone()
    if row is None:
        raise HTTPException(404, "草稿不存在")
    return Draft.model_validate_json(row["payload"])


@router.get("/schema")
def schema():
    return dict(steps=STEPS, unitOptionsByType=UNIT_OPTIONS, classificationTree=CLASSIFICATION['tree'], template="原模板保真填充版", note="复制原DOCX后定点填充，保留原样式、分节、页眉页脚、标志及公式，移除批注和黄色编写备注。目录页码请在Word中更新。")


@router.get("/drafts")
def list_drafts(request: Request):
    with closing(connect()) as c:
        rows = c.execute("SELECT id,name,updated FROM drafts WHERE owner=? ORDER BY updated DESC", (current_user(request)["id"],)).fetchall()
    return [dict(row) for row in rows]


@router.get("/drafts/{draft_id}")
def read_draft(draft_id: str, request: Request):
    return get_owned(draft_id, current_user(request)["id"])


def save(draft, owner, draft_id):
    with closing(connect()) as c, c:
        c.execute("INSERT INTO drafts VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,updated=excluded.updated,payload=excluded.payload WHERE drafts.owner=excluded.owner",
                  (draft_id, owner, draft.fields.get("name") or "未命名报告", datetime.now().astimezone().isoformat(), draft.model_dump_json()))
    return dict(id=draft_id)


@router.post("/drafts")
def create_draft(draft: Draft, request: Request):
    return save(draft, current_user(request)["id"], uuid.uuid4().hex)


@router.put("/drafts/{draft_id}")
def update_draft(draft_id: str, draft: Draft, request: Request):
    owner = current_user(request)["id"]
    get_owned(draft_id, owner)
    return save(draft, owner, draft_id)


@router.post("/validate")
def check_draft(draft: Draft):
    return validate(draft)


@router.post('/recommend')
def recommend_assignment(draft: Draft, request: Request):
    from .assignment_recommendation import recommend
    if draft.fields.get('unitType') not in UNIT_OPTIONS.get(draft.fields.get('networkType'), []):
        raise HTTPException(422, '请先选择有效的网络或系统类型和A/B类单元')
    try:
        from . import model_debug
        user = current_user(request)
        with model_debug.capture(user['id'] if user.get('role') == 'admin' else None, '赋值分数推荐'):
            return model_debug.result(recommend(draft.fields))
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except RuntimeError as error:
        raise HTTPException(502, str(error)) from None


@router.post('/writing-guidance')
def assignment_writing_guidance(draft: Draft, request: Request):
    from .assignment_recommendation import writing_guidance
    if draft.fields.get('unitType') not in UNIT_OPTIONS.get(draft.fields.get('networkType'), []):
        raise HTTPException(422, '请先选择有效的网络或系统类型和A/B类单元')
    try:
        from . import model_debug
        user = current_user(request)
        with model_debug.capture(user['id'] if user.get('role') == 'admin' else None, '填写说明生成'):
            return model_debug.result(writing_guidance(draft.fields))
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except RuntimeError as error:
        raise HTTPException(502, str(error)) from None


@router.post('/writing-rules')
def assignment_writing_rules(draft: Draft):
    from .assignment_recommendation import context_for
    if draft.fields.get('unitType') not in UNIT_OPTIONS.get(draft.fields.get('networkType'), []):
        raise HTTPException(422, '请先选择有效的网络或系统类型和A/B类单元')
    context = context_for({key: draft.fields.get(key, '') for key in ['networkType', 'unitType']}, require_reasons=False)
    return dict(rule_text=context['rule_text'], classification_path=context['resolved_classification_path'], mapping_note=context['mapping_note'])


@router.post("/export")
def export(draft: Draft, mode: Literal["draft", "final"] = "draft"):
    result = validate(draft)
    if any(i.get("capacity") for i in result["issues"]):
        raise HTTPException(422, dict(message="存在超出原模板固定单行容量的字段，请先精简后导出，避免文字被裁切", **result))
    if mode == "final" and not result["ready"]:
        raise HTTPException(422, dict(message="请补全信息、处理问题、关闭演示标记并确认事实后再生成报告", **result))
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", draft.fields.get("name") or "未命名系统")[:90]
    filename = safe_name + "定级报告" + (("-演示草稿" if draft.demo else "-草稿") if mode == "draft" else "") + ".docx"
    from .template_report import TemplateError
    try:
        content = docx_bytes(draft, mode)
    except TemplateError as error:
        raise HTTPException(503, str(error)) from error
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename)})



@router.post("/export-bundle")
def export_bundle(draft: Draft, mode: Literal["draft", "final"] = "draft"):
    report = export(draft, mode)
    from .asset_inventory import xlsx_bytes
    try:
        inventory = xlsx_bytes(draft)
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from error
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", draft.fields.get("name") or "未命名系统")[:90]
    suffix = (("-演示草稿" if draft.demo else "-草稿") if mode == "draft" else "")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name + "定级报告" + suffix + ".docx", report.body)
        archive.writestr(name + "资产清单" + suffix + ".xlsx", inventory)
    return Response(output.getvalue(), media_type="application/zip", headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name + "报告及资产清单" + suffix + ".zip")})

@router.get('/model-traces')
def model_traces(request: Request):
    from . import model_debug
    user = current_user(request)
    if user.get('role') != 'admin':
        raise HTTPException(403, '模型调试记录仅管理员可见')
    return model_debug.list_for(user['id'])
