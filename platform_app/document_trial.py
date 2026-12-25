"""Run one unpublished rule in an isolated workspace."""
import re
import shutil
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from parsing_engine import run_unit_parse
from extractors import get_extractor_spec, select_input_documents
from extractors.common import audit_artifact_scope
from . import flow_checks, rule_center
from .llm_transport import private_call

LIMIT = 50 * 1024 * 1024
FORMATS = {".doc", ".docx", ".wps", ".xls", ".xlsx", ".pdf", ".txt", ".md"}


def docx_text(stream):
    from docx import Document
    from docx.table import Table
    lines = []
    for block in Document(stream).iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                lines.append("| " + " | ".join(cell.text for cell in row.cells) + " |")
        else:
            lines.append(block.text)
    return "\n".join(lines)


def run_trial(rule, files, preview=False):
    if sum(f.size or 0 for f in files) > LIMIT:
        raise ValueError("上传材料总计不能超过 50 MB")
    with TemporaryDirectory(prefix="rule-trial-") as folder:
        source, parsed, artifacts = (Path(folder) / n for n in ("source", "parsed", "artifacts"))
        source.mkdir()
        artifacts.mkdir()
        texts = {}
        raw = Path(folder) / "materials"
        raw.mkdir()
        direct = any(s.tool=="document" for s in rule.steps)
        seen = set()
        for upload in files:
            name = upload.filename or ""
            path = Path(name)
            if (not upload.size or len(name) > 160 or name.startswith((".", "~$"))
                    or re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or PureWindowsPath(name).is_reserved()
                    or path.suffix.lower() not in FORMATS):
                raise ValueError("文件为空、名称不合法或格式不支持")
            if path.stem.casefold() in seen:
                raise ValueError("材料名称重复，请区分文件名")
            seen.add(path.stem.casefold())
            if direct:
                from .material_review import FORMATS as readable
                if path.suffix.lower() in readable:
                    with (raw/name).open("xb") as out:
                        shutil.copyfileobj(upload.file,out)
                    upload.file.seek(0)
                elif not flow_checks.sources(rule.steps):
                    raise ValueError("材料核对支持 DOCX、PDF、TXT 和 Markdown")
                if not rule.inputs and not flow_checks.sources(rule.steps):
                    continue
            if path.suffix.lower() == ".docx" and rule.inputs and not flow_checks.sources(rule.steps):
                try:
                    texts[path.stem] = docx_text(upload.file)
                except Exception as exc:
                    raise ValueError("无法读取 Word 文档，请检查是否损坏或加密") from exc
            elif path.suffix.lower() in {".txt", ".md"}:
                if not rule.inputs or flow_checks.sources(rule.steps):
                    raise ValueError("纯文本仅可用于只提取新字段的规则，请上传原始业务文档")
                try:
                    texts[path.stem] = upload.file.read().decode("utf-8-sig")
                except UnicodeError:
                    raise ValueError("文本文件请使用 UTF-8 编码")
            else:
                with (source / name).open("xb") as out:
                    shutil.copyfileobj(upload.file, out)
        if preview:
            from .material_review import MaterialIndex, locate
            if not direct:
                raise ValueError("请先选择直接核对材料")
            step=next(s for s in rule.steps if s.tool=="document")
            path=locate(raw,step.document.strip())
            return MaterialIndex(artifacts).preview(path)
        if any(source.iterdir()):
            try:
                report = run_unit_parse(source, parsed)
            except Exception as exc:
                raise ValueError("文档解析失败，请检查文件格式、材料名称及解析服务") from exc
            if report.failed_files:
                raise ValueError("部分材料解析失败，请检查文件是否损坏或加密")
        parsed.mkdir(exist_ok=True)
        for stem, text in texts.items():
            (parsed / (stem + ".md")).write_text(text, encoding="utf-8")
        token = private_call.set(True)
        try:
            if rule.steps:
                fields, docs, images = flow_checks.collect(rule, parsed, artifacts, raw)
                result = flow_checks.execute(rule, fields, images)
            else:
                spec = get_extractor_spec(rule.source)
                docs = select_input_documents(spec, parsed)
                with audit_artifact_scope(artifacts):
                    fields = spec.extractor(docs[0] if len(docs) == 1 else docs)
                    result = rule_center.evaluate(rule, fields)
            reviewed=[v["文件"] for v in fields.get("材料核对",{}).values() if "文件" in v] if direct else []
            return {**result, "materials": [Path(d).name for d in docs]+reviewed,
                    "evidence": fields.get("字段证据", {})}
        except Exception as exc:
            keys = flow_checks.sources(rule.steps) if rule.steps else [rule.source]
            required = [m for k in keys for m in rule_center.settings(k)["materials"]]
            raise ValueError("单项稽核未完成，请核对文件名、内容及模型配置。所需材料 " +
                             "、".join(dict.fromkeys(required + [x.document for x in rule.inputs]))) from exc
        finally:
            private_call.reset(token)
