"""Fill approved text slots in the immutable DOCX package, preserving other parts.

Bindings are specific to the SHA-256 pinned original. A changed template must be
inspected and rebound, rather than silently applying positional edits to it.
"""
from __future__ import annotations

import base64
from copy import deepcopy
from datetime import date
from hashlib import sha256
import io
import json
from pathlib import Path
import re
from zipfile import ZipFile

from lxml import etree as E
from PIL import Image

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "grading-report-original.docx"
MANIFEST = TEMPLATE.with_name("grading-report-manifest.json")
NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
}
W = "{" + NS["w"] + "}"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
XMLSPACE = "{http://www.w3.org/XML/1998/namespace}space"


class TemplateError(RuntimeError):
    pass


def load_template():
    try:
        raw = TEMPLATE.read_bytes()
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TemplateError("报告原模板或模板清单缺失，请重新部署templates目录") from error
    if sha256(raw).hexdigest() != manifest["sha256"]:
        raise TemplateError("报告母版已变化，请先重新核对字段映射，不能继续使用旧映射生成")
    return raw


def text(element):
    return "".join(element.xpath(".//w:t/text()", namespaces=NS))


def write_text(node, value):
    node.text = value
    # Keep original xml:space; add preserve only when new whitespace needs it.
    if value and (value[0].isspace() or value[-1].isspace()):
        node.set(XMLSPACE, "preserve")


def replace_span(element, start, end, value):
    """Change only w:t characters. Leave runs, drawings, fields and breaks intact."""
    offset = 0
    first = True
    for node in element.xpath(".//w:t", namespaces=NS):
        original = node.text or ""
        right = offset + len(original)
        if right > start and offset < end:
            left_index, right_index = max(0, start - offset), min(len(original), end - offset)
            write_text(node, original[:left_index] + (value if first else "") + original[right_index:])
            first = False
        offset = right


def replace(element, old, value):
    if old == value or not old:
        return
    source = text(element)
    for match in reversed(list(re.finditer(re.escape(old), source))):
        replace_span(element, match.start(), match.end(), value)


def set_text(paragraph, value):
    current = text(paragraph)
    if current == value:
        return
    if current:
        replace_span(paragraph, 0, len(current), value)
        return
    run = paragraph.find("w:r", NS)
    if run is None:
        run = E.SubElement(paragraph, W + "r")
        inherited = paragraph.find("w:pPr/w:rPr", NS)
        if inherited is not None:
            run.append(deepcopy(inherited))
    node = E.SubElement(run, W + "t")
    write_text(node, value)


def cell_text(cell, value):
    paras = cell.findall("w:p", NS)
    if not paras:
        paras = [E.SubElement(cell, W + "p")]
    set_text(paras[0], value)
    for paragraph in paras[1:]:
        set_text(paragraph, "")


def fill_rows(table, start, rows):
    existing = table.findall("w:tr", NS)[start:]
    prototype = deepcopy(existing[-1])
    while len(existing) < len(rows):
        clone = deepcopy(prototype)
        # New rows do not reuse the source's editing-session paragraph identifiers.
        for node in clone.iter():
            for attribute in list(node.attrib):
                if E.QName(attribute).localname in {"paraId", "textId"}:
                    del node.attrib[attribute]
        table.append(clone)
        existing.append(clone)
    for index, row in enumerate(existing):
        values = rows[index] if index < len(rows) else []
        for c, cell in enumerate(row.findall("w:tc", NS)):
            cell_text(cell, values[c] if c < len(values) else "")


def set_reference(paragraphs, indexes, value):
    values = value.splitlines() or [""]
    for index, target in enumerate(indexes):
        # Keep all original paragraph properties and never delete section markers.
        content = values[index] if index < len(values) else ""
        if index == len(indexes) - 1 and len(values) > len(indexes):
            content = "\n".join(values[index:])
        set_text(paragraphs[target], content)


def xml_bytes(root):
    return E.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


def render_template(draft):
    raw = load_template()
    source = ZipFile(io.BytesIO(raw))
    document = E.fromstring(source.read("word/document.xml"))
    ps = document.xpath("./w:body/w:p", namespaces=NS)
    tables = document.xpath("./w:body/w:tbl", namespaces=NS)
    f = draft.fields
    get = lambda key: f.get(key) or "【待补充】"
    name = get("name")
    original_base = "中国移动通信集团浙江有限公司xx分公司XXX"
    # Apply only known template tokens; no global cleanup of the letters 'xx'.
    substitutions = [
        (original_base + "系统", name),
        (original_base + "定级报告", name + "定级报告"),
        (original_base, name), ("XXX系统", name), ("XXX", name),
        ("附：xx定级报告资产信息：", "附：" + name + "定级报告资产信息："),
    ]
    for paragraph in document.xpath("//w:p", namespaces=NS):
        for old, value in substitutions:
            replace(paragraph, old, value)
    # The name row may grow when a complete system name wraps.
    name_row = tables[0].findall("w:tr", NS)[1]
    for height in name_row.findall("w:trPr/w:trHeight", NS):
        height.set(W + "hRule", "atLeast")
    for no_wrap in name_row.findall("w:tc/w:tcPr/w:noWrap", NS):
        no_wrap.getparent().remove(no_wrap)
    set_text(ps[2], "Ver." + get("version"))
    try:
        day = date.fromisoformat(f.get("date", ""))
        set_text(ps[18], f"{day.year}年 {day.month} 月")
    except ValueError:
        set_text(ps[18], "【待补充报告日期】")

    overview = get("overview")
    if f.get("networkType") or f.get("unitType"):
        overview += f"\n网络或系统类型：{get('networkType')}；单元划分：{get('unitType')}。"
    set_text(ps[36], overview)
    set_text(ps[40], get("business"))
    set_text(ps[44], get("area"))
    set_text(ps[46], get("users"))
    if not draft.preserve_reference:
        set_reference(ps, [49, 50, 51], get("company"))
        set_reference(ps, [53, 54], get("management"))
    else:
        # Preserve the shared introduction while filling this system's duties.
        for index in [51, 54]:
            replace(ps[index], "中国移动支撑网浙江省业务运营支撑系统", name)
            replace(ps[index], "中国移动浙江公司信息技术部", get("responsibleUnit"))
    # Keep physical safeguards; fill only the user-supplied location.
    replace(ps[59], "xx分公司机房", get("roomLocation"))
    set_text(ps[63], get("hardware"))
    set_text(ps[61], f.get("topologyText", ""))
    boundary = get("boundary")
    if f.get("deployment") in {"云部署", "混合部署"}:
        heading = deepcopy(ps[64])
        set_text(heading, "云服务平台使用情况")
        content = deepcopy(ps[65])
        set_text(content, get("cloudUsage"))
        for paragraph in [heading, content]:
            for node in paragraph.iter():
                for attribute in list(node.attrib):
                    if E.QName(attribute).localname in {'paraId', 'textId'}:
                        del node.attrib[attribute]
        ps[65].addnext(heading)
        heading.addnext(content)
    set_text(ps[65], boundary)
    for index, key in [(70, "i"), (72, "r"), (74, "v")]:
        set_text(ps[index], get(key + "Reason") + f"本要素赋值为{get(key)}。")
    # The original formula drawing at paragraph77 is never recreated or replaced.
    for index, symbol, label in [(78, "I", "社会影响力赋值"), (79, "R", "规模和服务范围赋值"), (80, "V", "提供服务的重要性赋值")]:
        replace(ps[index], f"{symbol}=1", f"{symbol}={get(symbol.lower())}")
    weights = re.split(r"[,，]", f.get("weights", ""))
    weight_text = "，".join(f"{symbol}={weights[i].strip() if i < len(weights) else '【待补充】'}" for i, symbol in enumerate("αβγ"))
    interval = "【待确认区间】"
    try:
        k = float(f.get("k", ""))
        if 1 <= k <= 5:
            interval = "1 ≤ k < 1.5" if k < 1.5 else "1.5 ≤ k < 2.5" if k < 2.5 else "2.5 ≤ k < 4" if k < 4 else "4 ≤ k < 4.5" if k < 4.5 else "4.5 ≤ k ≤ 5"
    except ValueError:
        pass
    set_text(ps[81], f"另外根据{name}的社会影响力、规模和服务范围、提供服务的重要性的不同重要性，我们取{weight_text}。经过计算，k = {get('k')}，{interval}，查询安全等级值与安全等级映射关系对应表，确定{name}的安全等级为第 {get('level')} 级。")
    # Replace the conclusion's value without touching its embedded page break.
    replace(ps[85], "安全等级确定为1级", "安全等级确定为" + get("level") + "级")

    meta = tables[0].findall("w:tr", NS)
    for index, value in [(1, name + "定级报告"), (2, get("author")),
                         (3, f.get("category", "")), (4, f.get("subcategory", "")),
                         (5, name + "定级报告"), (6, f.get("summary", ""))]:
        cell_text(meta[index].findall("w:tc", NS)[-1], value)
    records = draft.history + [{key: f.get(key, "") for key in ["version", "date", "author", "reviewer", "change"]}]
    fill_rows(tables[0], 9, [[r.get(key, "") for key in ["version", "date", "author", "reviewer", "change"]] for r in records])
    fill_rows(tables[2], 1, [[getattr(asset, key) for key in ["ip", "type", "model", "vendor", "location", "owner"]] for asset in draft.assets])
    changed = {}
    for part in ["word/header1.xml", "word/header2.xml"]:
        header = E.fromstring(source.read(part))
        for paragraph in header.xpath("//w:p", namespaces=NS):
            for old, value in substitutions:
                replace(paragraph, old, value)
        changed[part] = xml_bytes(header)

    if draft.topology:
        # Validated by Draft; use a new relationship/media part, retaining all originals.
        kind, encoded = draft.topology.split(";base64,", 1)
        extension = "png" if kind.endswith("png") else "jpeg"
        image = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(image)) as img:
            width, height = img.size
        cx = min(5_400_000, int(2_700_000 * width / height))
        cy = int(cx * height / width)
        media = f"word/media/generated_topology.{extension}"
        rels = E.fromstring(source.read("word/_rels/document.xml.rels"))
        rel_id = "rIdGeneratedTopology"
        relation = E.SubElement(rels, "{" + REL + "}Relationship")
        relation.attrib.update({"Id": rel_id, "Type": NS["r"] + "/image", "Target": media[5:]})
        # Clone an existing inline drawing, retaining its drawing vocabulary.
        drawing = deepcopy(ps[77].find("w:r/w:drawing", NS))
        inline = drawing.find("wp:inline", NS)
        for key in list(inline.attrib):
            if E.QName(key).namespace != NS["w"] and key.startswith("{"):
                del inline.attrib[key]
        inline.find("wp:extent", NS).attrib.update({"cx": str(cx), "cy": str(cy)})
        inline.find("wp:docPr", NS).attrib.update({"id": "100001", "name": "网络拓扑图"})
        drawing.find(".//a:blip", NS).set("{" + NS["r"] + "}embed", rel_id)
        drawing.find(".//a:xfrm/a:ext", NS).attrib.update({"cx": str(cx), "cy": str(cy)})
        drawing.find(".//pic:cNvPr", NS).attrib.update({"id": "100001", "name": "网络拓扑图"})
        run = E.SubElement(ps[61], W + "r")
        E.SubElement(run, W + "br")
        run.append(drawing)
        changed["word/_rels/document.xml.rels"] = xml_bytes(rels)
        changed[media] = image
    settings = E.fromstring(source.read("word/settings.xml"))
    update = settings.find("w:updateFields", NS)
    if update is None:
        update = E.SubElement(settings, W + "updateFields")
    update.set(W + "val", "true")
    changed["word/settings.xml"] = xml_bytes(settings)
    # These SHA-bound paragraphs contain template authoring instructions only.
    # Retain paragraph/section properties, but remove their note content.
    for index in [4, 37, 41, 56, 68]:
        for child in list(ps[index]):
            if child.tag != W + "pPr":
                ps[index].remove(child)
    for node in document.xpath('//w:commentRangeStart | //w:commentRangeEnd | //w:commentReference | //w:highlight', namespaces=NS):
        node.getparent().remove(node)
    changed["word/document.xml"] = xml_bytes(document)
    removed = {part for part in source.namelist()
               if part.startswith('word/comments') and part.endswith('.xml')}
    # Remove comment relationships and content types along with comment parts.
    for part in source.namelist():
        if part.endswith('.rels') or part == '[Content_Types].xml':
            root = E.fromstring(changed.get(part, source.read(part)))
            dirty = False
            for child in list(root):
                if ('comments' in child.get('Type', '').rsplit('/', 1)[-1].lower()
                        or child.get('PartName', '').lstrip('/') in removed):
                    root.remove(child)
                    dirty = True
            if dirty:
                changed[part] = xml_bytes(root)
    output = io.BytesIO()
    with ZipFile(output, "w") as result:
        for entry in source.infolist():
            if entry.filename in removed:
                continue
            result.writestr(entry, changed.pop(entry.filename, source.read(entry.filename)))
        for part, value in changed.items():
            result.writestr(part, value)
    source.close()
    return output.getvalue()
