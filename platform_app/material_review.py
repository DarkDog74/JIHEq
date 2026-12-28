"""Read one named material from the current unit, without a registered extractor."""
import re
import json
import base64
from io import BytesIO
from pathlib import Path

from extractors.emergency_audit_common import find_named_section, EmergencyAuditExtractionError, _without_number_prefix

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
            style = block.style.name if block.style else ""
            heading = re.fullmatch(r"(?:Heading|标题)\s*(\d)", style, re.I)
            text = block.text
            # Word may place the preceding section's last photo before the next
            # heading in the same paragraph. Keep inline XML order.
            if pictures and block._element.xpath(".//a:blip"):
                buffer = []
                for node in block._element.xpath(".//w:t|.//w:tab|.//w:br|.//w:cr|.//a:blip"):
                    if node.tag != qn("a:blip"):
                        buffer.append((node.text or "") if node.tag==qn("w:t") else
                                      ("\t" if node.tag==qn("w:tab") else "\n"))
                        continue
                    fragment = "".join(buffer).strip()
                    if fragment:
                        yield ("#"*int(heading[1])+" " if heading else "")+fragment, None, "text"
                        heading = None
                    buffer.clear()
                    part = doc.part.related_parts.get(node.get(qn("r:embed")))
                    yield "", part.blob if part else b"", "image"
                text = "".join(buffer).strip()
                if not text:
                    continue
            if heading:
                text = "#" * int(heading[1]) + " " + text
        yield text, None, "table" if isinstance(block, Table) else "text"
        if pictures and isinstance(block, Table):
            for node in block._element.xpath(".//a:blip"):
                rel = node.get(qn("r:embed"))
                part = doc.part.related_parts.get(rel)
                yield "", part.blob if part else b"", "image"


def blocks(path, pictures):
    if path.suffix.lower() == ".docx":
        yield from word_blocks(path, pictures)
    elif path.suffix.lower() == ".pdf":
        import pymupdf as fitz
        with fitz.open(path) as pdf:
            for page in pdf:
                if not pictures:
                    yield page.get_text(), None, "text"
                    continue
                for block in page.get_text("dict", sort=True)["blocks"]:
                    if block["type"] == 1:
                        yield "", block["image"], "image"
                    elif block["type"] == 0:
                        for line in block["lines"]:
                            yield "".join(span["text"] for span in line["spans"]), None, "text"
    else:
        yield path.read_text("utf-8-sig"), None, "text"


class MaterialIndex:
    """One cache per task. Never share files between users or jobs."""
    def __init__(self, root):
        self.root = root
        self.entries = {}

    def get(self, path):
        if path not in self.entries:
            folder = self.root / f"DOC-{len(self.entries)+1:03}"
            self.entries[path] = None
            try:
                self.entries[path] = self.build(path, folder)
            except Exception as exc:
                raise ValueError("无法读取材料，请核对文档格式、编码或加密状态") from exc
        if self.entries[path] is None:
            raise ValueError("材料解析失败")
        return self.entries[path]

    def build(self, path, folder):
        from PIL import Image
        for sub in ("images","thumbnails"):
            (folder/sub).mkdir(parents=True,exist_ok=True)
        lines, sections, items, tables, photos = [], [], [], [], []
        stack = []
        styled = False
        for text,blob,kind in blocks(path,True):
            if kind=="table":
                tables.append({"line":len(lines)+1,"text":text})
            for line in text.splitlines() if blob is None else [""]:
                n = len(lines)+1
                match = re.match(r"^\s*(#{1,6})\s+(.+)",line)
                styled = styled or bool(match)
                if kind!="table" and (match or not styled and re.match(r"^\s*(?:[一二三四五六七八九十]+[、．]|第.{1,6}章\s*)\S",line)):
                    level = len(match[1]) if match else 1
                    while stack and stack[-1]["level"]>=level:
                        stack.pop()["end"]=n-1
                    sec=dict(id=f"SEC-{len(sections)+1:03}",title=_without_number_prefix(match[2] if match else line),level=level,start=n)
                    sections.append(sec)
                    stack.append(sec)
                    kind_line="heading"
                else:
                    kind_line=kind
                section=stack[-1]["title"] if stack else ""
                if blob is not None:
                    key=f"IMG-{len(photos)+1:03}"
                    line=f"[嵌入图片 · 第{n}行]"
                    photo=dict(id=key,line=n,section=section,file=None)
                    try:
                        with Image.open(BytesIO(blob)) as pic:
                            pic.thumbnail((2048,2048))
                            image=pic.convert("RGB")
                            image.save(folder/"images"/(key+".png"))
                            image.thumbnail((200,140))
                            image.save(folder/"thumbnails"/(key+".jpg"))
                            photo["file"]=f"images/{key}.png"
                    except (OSError,ValueError,Image.DecompressionBombError):
                        pass
                    photos.append(photo)
                lines.append(line)
                items.append(dict(id=f"B-{n}",line=n,type=kind_line,section=stack[-1]["id"] if stack else None,text=line))
        for sec in stack:
            sec["end"]=len(lines)
        for sec in sections:
            sec["image_ids"]=[p["id"] for p in photos if sec["start"]<=p["line"]<=sec["end"]]
        (folder/"content.md").write_text("\n".join(lines),"utf8")
        for key, value in {"document":{"name":path.name,"version":1},"blocks":items,"sections":sections,
                           "tables":tables,"images":photos}.items():
            (folder/(key+".json")).write_text(json.dumps(value,ensure_ascii=False),"utf8")
        return folder,lines,sections,photos,tables

    def preview(self,path):
        folder,lines,sections,photos,tables=self.get(path)
        pictures=[]
        for photo in photos[:60]:
            thumb=folder/"thumbnails"/(photo["id"]+".jpg")
            pictures.append({**photo,"thumbnail":base64.b64encode(thumb.read_bytes()).decode() if thumb.exists() else ""})
        return dict(name=path.name,sections=sections,images=pictures,count=len(photos),tables=len(tables),
                    text="\n".join(lines))


def bounds(lines,chapter,sections=()):
    # Prefer the same block ranges displayed by the preview. Preserve the
    # legacy plain-text lookup for documents without indexed headings.
    if chapter:
        def key(title):
            return re.sub(r"\s+", "", _without_number_prefix(title))
        matches=[s for s in sections if key(s["title"])==key(chapter)]
        if len(matches)>1:
            raise ValueError("章节标题不唯一，请核对正文和目录")
        if matches:
            return matches[0]["start"],matches[0]["end"]
    start, end = 1, len(lines)
    if chapter:
        try:
            section = find_named_section("\n".join(lines), (_without_number_prefix(chapter) or chapter,))
        except EmergencyAuditExtractionError as exc:
            raise ValueError("章节标题不唯一，请核对正文和目录") from exc
        if not section:
            raise ValueError(f"未找到「{chapter}」章节，请核对标题")
        start = section.title_line
        end = section.boundary_line.number - 1 if section.boundary_line else end
        # Plain numbered headings in exported documents may have no Word heading style.
        numeric = re.compile(r"^\s*\d+[、.．](?!\d)\s*\S")
        for i in range(start, end):
            if not section.heading_level and numeric.match(lines[start-1]) and numeric.match(lines[i]):
                end = i
                break
    return start,end


def prepare(step,root,folder,index=None):
    path=locate(root,step.document)
    storage,lines,sections,photos,_=(index or MaterialIndex(folder)).get(path)
    start,end=bounds(lines,step.chapter,sections)
    refs = []
    if step.evidence_scope=="full" and step.chapter:
        refs.extend(lines[:start-1]+lines[end:])
    if step.evidence_scope=="chapter" and step.evidence_chapter:
        a,b=bounds(lines,step.evidence_chapter,sections)
        refs.extend(lines[a-1:b])
    for term in dict.fromkeys(t.strip() for t in re.split(r"[,，、\n]",step.references) if t.strip()):
        hits = [i for i,line in enumerate(lines) if term in line]
        if not hits:
            raise ValueError(f"正文中未找到关联信息「{term}」，请核对关键词")
        if step.evidence_scope=="full":
            continue
        for i in hits:
            refs.append(lines[i])
            if lines[i].strip(" #：:|*") == term and i+1 < len(lines):
                refs.append(lines[i+1])
    prefix = "\n".join(line for line in refs if not line.startswith("[嵌入图片 · 第"))
    body = "\n".join(lines[start-1:end]).strip()
    if not step.pictures and (not body or (step.chapter and end == start)):
        raise ValueError("指定范围没有可读正文，请核对标题或扫描件")
    context = (("辅助证据：\n"+prefix+"\n重点检查内容：\n" if prefix else "") + body).strip()
    if len(context)>24000:
        raise ValueError("所选文字超过 24000 字，请缩小章节范围或调整关联关键词")
    images = []
    if step.pictures:
        selected = [p for p in photos if start<=p["line"]<=end]
        if not selected:
            raise ValueError(f"「{step.chapter or '全文'}」第 {start}–{end} 行未找到嵌入图片，请在预览中核对图片位置")
        if len(selected)>30:
            raise ValueError("所选范围超过 30 张图片，请缩小章节范围")
        for pic in selected:
            images.append((pic["line"],storage/pic["file"] if pic["file"] else None))
    return path, context, images
