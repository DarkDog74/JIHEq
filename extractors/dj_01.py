from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .common import stage_audit_artifacts
from core.grading_reference import context_for_keyword
from .dj_10 import extract_system_overview
from .errors import TargetSectionNotFoundError
from .dj_02 import (
    DJ02ExtractionError,
    DJ02NotApplicableError,
    _extract_assignment_section,
    _FIELD_HEADING_LABELS,
    _subsection_for_field,
    extract_dj_02_text,
)
from .errors import ExtractorNotApplicableError
from .fhx_03 import FHX03ExtractionError, extract_fhx_03_text
from .registry import register_extractor


class DJ01ExtractionError(ValueError):
    """DJ-01 三要素赋值理由或细化指标章节无法可靠提取。"""


class DJ01NotApplicableError(DJ01ExtractionError, ExtractorNotApplicableError):
    """输入文档不包含 DJ-01 需要的赋值理由章节。"""


_ELEMENTS = (
    ("社会影响力", "社会影响力赋值"),
    ("规模和服务范围", "规模和服务范围赋值"),
    ("提供服务的重要性", "提供服务的重要性赋值"),
)

def _extract_assessment_title(assessment_markdown: str) -> dict[str, Any]:
    """复用 FHX-03 的标题提取逻辑，取“…符合性评测表－<网络类型>”横线后关键词。"""
    try:
        return extract_fhx_03_text(assessment_markdown)
    except FHX03ExtractionError as error:
        raise DJ01ExtractionError(f"符合性评测表标题无法提取：{error}") from error


def _reason_paragraphs(markdown: str) -> dict[str, str]:
    try:
        section = _extract_assignment_section(markdown)
    except DJ02NotApplicableError as error:
        raise DJ01NotApplicableError(str(error)) from error
    except DJ02ExtractionError as error:
        raise DJ01ExtractionError(str(error)) from error

    paragraphs: dict[str, str] = {}
    missing: list[str] = []
    for element, label in _ELEMENTS:
        subsection = _subsection_for_field(section, label)
        if subsection is None or not subsection.strip():
            missing.append(label)
            continue
        paragraphs[element] = subsection.strip()
    if missing:
        raise DJ01ExtractionError(
            "赋值理由章节缺少字段小节：" + "、".join(missing)
        )
    return paragraphs


def extract_dj_01_data(
    report_markdown: str, assessment_markdown: str
) -> dict[str, Any]:
    try:
        values = extract_dj_02_text(report_markdown)
    except DJ02NotApplicableError as error:
        raise DJ01NotApplicableError(str(error)) from error
    except DJ02ExtractionError as error:
        raise DJ01ExtractionError(str(error)) from error

    paragraphs = _reason_paragraphs(report_markdown)
    assignments = []
    for element, label in _ELEMENTS:
        assignments.append(
            {
                "要素": element,
                "理由原文": paragraphs[element],
                "报告赋值": values[label],
            }
        )

    assessment = _extract_assessment_title(assessment_markdown)
    network_type_keyword = str(assessment["网络类型"])
    try:
        overview = extract_system_overview(report_markdown)
    except TargetSectionNotFoundError:
        overview = ""
    return {
        "系统概述": overview,
        "赋值理由": assignments,
        "评测表标题": str(assessment["评测表标题"]),
        "评测表网络类型": network_type_keyword,
        "定级依据": context_for_keyword(network_type_keyword),
    }


@register_extractor(
    "DJ-01",
    document_name_contains=("定级报告",),
    additional_document_name_groups=(("符合性评测表.md",),),
)
def extract_dj_01(source: Path | tuple[Path, ...]) -> dict[str, Any]:
    if not isinstance(source, tuple) or len(source) != 2:
        raise DJ01ExtractionError("DJ-01 需要定级报告 Markdown 和符合性评测表 Markdown")
    report_path, assessment_path = source
    if not report_path.is_file():
        raise FileNotFoundError(f"输入定级报告不存在：{report_path}")
    if not assessment_path.is_file():
        raise FileNotFoundError(f"输入符合性评测表不存在：{assessment_path}")

    fields = extract_dj_01_data(
        report_path.read_text(encoding="utf-8-sig"),
        assessment_path.read_text(encoding="utf-8-sig"),
    )
    stage_audit_artifacts("DJ-01", source, fields)
    return fields
