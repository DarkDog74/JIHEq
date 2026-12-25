"""Read one named material from the current unit, without a registered extractor."""
import re
from io import BytesIO
from pathlib import Path

from extractors.emergency_audit_common import find_named_section, EmergencyAuditExtractionError

FORMATS = {".docx", ".pdf", ".txt", ".md"}


def locate(root, name):
    root = root.resolve()
    candidates = [p for p in root.rglob("*") if p.suffix.lower() in FORMATS
                  and p.is_file() and not p.name.startswith(("~$", ".", "历史", "上一份"))
                  and p.resolve().is_relative_to(root) and name.casefold() in p.name.casefold()]
    matches = [p for p in candidates if name.casefold() in (p.name.casefold(), p.stem.casefold())] or candidates
    if not matches:
        raise ValueError(f"未找到「{name}」，请核对材料文件名和格式")
    if len(matches) != 1:
        raise ValueError(f"「{name}」匹配多份材料，请填写更完整的文件名")
    return matches[0]


def word_blocks(path, pictures):
    from docx import Document
    from docx.table import Table
    from docx.oxml.ns import qn
    doc = Document(path)
    for block in doc.iter_inner_content():
        if isinstance(block, Table):
            text = "\n".join(" | ".join(cell.text for cell in row.cells) for row in block.rows)
        else:
            text = block.text
            style = block.style.name if block.style else ""
            heading = re.fullmatch(r"(?:Heading|标题)\s*(\d)", style, re.I)
            if heading:
                text = "#" * int(heading[1]) + " " + text
        yield text, None
        if pictures:
            for node in block._element.xpath(".//a:blip"):
                rel = node.get(qn("r:embed"))
                part = doc.part.related_parts.get(rel)
                yield "", part.blob if part else b""


def blocks(path, pictures):
    if path.suffix.lower() == ".docx":
        yield from word_blocks(path, pictures)
    elif path.suffix.lower() == ".pdf":
        import pymupdf as fitz
        with fitz.open(path) as pdf:
            for page in pdf:
                if not pictures:
                    yield page.get_text(), None
                    continue
                for block in page.get_text("dict", sort=True)["blocks"]:
                    if block["type"] == 1:
                        yield "", block["image"]
                    elif block["type"] == 0:
                        for line in block["lines"]:
                            yield "".join(span["text"] for span in line["spans"]), None
    else:
        yield path.read_text("utf-8-sig"), None


def prepare(step, root, folder):
    path = locate(root, step.document)
    lines, photos = [], {}
    try:
        for text, blob in blocks(path, step.pictures):
            if blob is None:
                lines.extend(text.splitlines())
            else:
                lines.append(f"[嵌入图片 · 第{len(lines)+1}行]")
                photos[len(lines)] = blob
    except Exception as exc:
        raise ValueError("无法读取材料，请核对文档格式、编码或加密状态") from exc
    start, end = 1, len(lines)
    if step.chapter:
        try:
            section = find_named_section("\n".join(lines), (step.chapter,))
        except EmergencyAuditExtractionError as exc:
            raise ValueError("章节标题不唯一，请核对正文和目录") from exc
        if not section:
            raise ValueError(f"未找到「{step.chapter}」章节，请核对标题")
        start = section.title_line
        end = section.boundary_line.number - 1 if section.boundary_line else end
        # Plain numbered headings in exported documents may have no Word heading style.
        numeric = re.compile(r"^\s*\d+[、.．](?!\d)\s*\S")
        for i in range(start, end):
            if not section.heading_level and numeric.match(lines[start-1]) and numeric.match(lines[i]):
                end = i
                break
    refs = []
    for term in dict.fromkeys(t.strip() for t in re.split(r"[,，、\n]",step.references) if t.strip()):
        hits = [i for i,line in enumerate(lines) if term in line]
        if not hits:
            raise ValueError(f"正文中未找到关联信息「{term}」，请核对关键词")
        for i in hits:
            refs.append(lines[i])
            if lines[i].strip(" #：:|*") == term and i+1 < len(lines):
                refs.append(lines[i+1])
    prefix = "\n".join(dict.fromkeys(refs))
    body = "\n".join(lines[start-1:end]).strip()
    if not body or (step.chapter and end == start):
        raise ValueError("指定范围没有可读正文，请核对标题或扫描件")
    context = (prefix + "\n" + body).strip()
    if len(context)>24000:
        raise ValueError("所选文字超过 24000 字，请缩小章节范围或调整关联关键词")
    images = []
    if step.pictures:
        from PIL import Image
        selected = [(n,b) for n,b in photos.items() if start <= n <= end]
        if not selected:
            raise ValueError("所选范围没有可读取的嵌入图片，请检查章节和文档格式")
        if len(selected)>30:
            raise ValueError("所选范围超过 30 张图片，请缩小章节范围")
        folder.mkdir(parents=True,exist_ok=True)
        for number,(line,blob) in enumerate(selected,1):
            target = folder / f"photo-{number}.png"
            try:
                with Image.open(BytesIO(blob)) as pic:
                    pic.thumbnail((2048,2048))
                    pic.convert("RGB").save(target)
            except (OSError, ValueError, Image.DecompressionBombError):
                target = None
            images.append((line,target))
    return path, context, images
