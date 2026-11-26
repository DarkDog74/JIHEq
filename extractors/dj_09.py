from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .dj_04 import _is_separator_row, _normalize_label, _split_markdown_row
from .registry import register_extractor
from .errors import ExtractorNotApplicableError


class DJ09ExtractionError(ExtractorNotApplicableError):
    """DJ-09 资产表无法可靠提取。"""


ASSET_FIELDS = ("资产IP", "资产类型", "资产型号", "设备厂商", "网络位置", "责任人")
_NORMALIZED_FIELDS = {_normalize_label(field): field for field in ASSET_FIELDS}
_NORMALIZED_FIELDS[_normalize_label("网络位置（内网/外网）")] = "网络位置"


def _recognized_fields(cells: list[str]) -> set[str]:
    return {
        field
        for cell in cells
        if (field := _NORMALIZED_FIELDS.get(_normalize_label(cell))) is not None
    }


def _column_indexes(cells: list[str]) -> dict[str, int] | None:
    indexes: dict[str, int] = {}
    for index, cell in enumerate(cells):
        field = _NORMALIZED_FIELDS.get(_normalize_label(cell))
        if field is None:
            continue
        if field in indexes:
            raise DJ09ExtractionError(f"资产表表头重复出现“{field}”列")
        indexes[field] = index
    return indexes if set(indexes) == set(ASSET_FIELDS) else None


def _best_partial_header(markdown: str) -> set[str]:
    best: set[str] = set()
    for line in markdown.splitlines():
        cells = _split_markdown_row(line)
        if cells is None:
            continue
        recognized = _recognized_fields(cells)
        if "资产IP" in recognized and len(recognized) > len(best):
            best = recognized
    return best


def _asset_anchor(line: str) -> bool:
    text = line.strip().replace("**", "")
    return bool(
        not text.startswith("|")
        and re.search(r"资产(?:清单|列表|信息)", text)
        and (text.startswith(("附", "#")) or re.fullmatch(r"(?:[0-9.、 ]+)?(?:系统)?资产(?:清单|列表|信息)[:：]?", text))
    )


def _report_scope(lines: list[str]) -> tuple[int, int, str]:
    anchors = [i for i, line in enumerate(lines) if _asset_anchor(line)]
    if not anchors:
        return 0, len(lines), "唯一资产表（未找到资产附件标题）"
    # 从资产附件标题开始，允许同一附件内按资产类别分表；遇到下一非资产附件/同级章节结束。
    appendix_anchors = [i for i in anchors if lines[i].lstrip("# ").startswith("附")]
    start = (appendix_anchors or anchors)[0]
    match = re.match(r"^(#{1,6})\s", lines[start].strip())
    level = len(match[1]) if match else None
    end = len(lines)
    for i in range(start + 1, len(lines)):
        text = lines[i].strip()
        if _asset_anchor(text):
            continue
        heading = re.match(r"^(#{1,6})\s", text)
        if (heading and (level is None or len(heading[1]) <= level)) or re.match(r"^附(?:件)?[：:、]", text):
            end = i
            break
    return start, end, lines[start].strip()


def _tables_with_evidence(markdown: str, document_label: str, *, prefer_last: bool = False):
    lines = markdown.splitlines()
    start, end, section = _report_scope(lines) if prefer_last else (0, len(lines), "独立资产清单")
    tables = []
    i = start
    while i < end:
        cells = _split_markdown_row(lines[i])
        recognized = _recognized_fields(cells) if cells else set()
        if "资产IP" not in recognized or len(recognized) < 2:
            i += 1
            continue
        indexes = _column_indexes(cells)
        if indexes is None:
            missing = [f for f in ASSET_FIELDS if f not in recognized]
            raise DJ09ExtractionError(f"{document_label}资产表缺少字段：{'、'.join(missing)}（Markdown第{i + 1}行）")
        first = i
        rows = []
        row_lines = []
        i += 1
        while i < end:
            row_cells = _split_markdown_row(lines[i])
            if row_cells is None:
                break
            repeated = _recognized_fields(row_cells)
            if "资产IP" in repeated and len(repeated) >= 2:
                # 新表头即新表，重新定位列序；不按上一表的列序读取。
                break
            if not _is_separator_row(row_cells):
                row = {f: row_cells[idx] if idx < len(row_cells) else "" for f, idx in indexes.items()}
                if any(row.values()):
                    rows.append(row)
                    row_lines.append(i + 1)
            i += 1
        tables.append({"rows": rows, "evidence": {"章节": section, "表头Markdown行号": first + 1,
                       "数据Markdown行号": row_lines, "资产记录数": len(rows)}})
    if not tables:
        partial = _best_partial_header("\n".join(lines[start:end]))
        if len(partial) >= 2:
            raise DJ09ExtractionError(f"{document_label}资产表缺少字段：{'、'.join(f for f in ASSET_FIELDS if f not in partial)}")
        raise DJ09ExtractionError(f"{document_label}中未找到包含{'、'.join(ASSET_FIELDS)}的资产表")
    if prefer_last and section.startswith("唯一资产表") and len(tables) > 1:
        raise DJ09ExtractionError(f"{document_label}有多张资产表但缺少资产章节边界，无法确认目标范围")
    if not any(table["rows"] for table in tables):
        raise DJ09ExtractionError(f"{document_label}的资产表中没有资产记录")
    return tables


def _extract_candidate_tables(markdown: str) -> list[list[dict[str, str]]]:
    return [table["rows"] for table in _tables_with_evidence(markdown, "文档")]


def extract_asset_table_text(markdown: str, document_label: str, *, prefer_last: bool = False) -> list[dict[str, str]]:
    # 保留历史参数供DJ-08复用；prefer_last现在表示定级报告资产附件范围，而非只取尾表。
    tables = _tables_with_evidence(markdown, document_label, prefer_last=prefer_last)
    return [row for table in tables for row in table["rows"]]


def extract_dj_09_documents(asset_inventory_path: Path, grading_report_path: Path) -> dict[str, Any]:
    for path in (asset_inventory_path, grading_report_path):
        if not path.is_file():
            raise FileNotFoundError(f"输入 Markdown 不存在：{path}")
    inventory = _tables_with_evidence(asset_inventory_path.read_text(encoding="utf-8-sig"), "资产清单")
    report = _tables_with_evidence(grading_report_path.read_text(encoding="utf-8-sig"), "定级报告", prefer_last=True)
    return {
        "全量资产清单": [row for table in inventory for row in table["rows"]],
        "定级报告末尾资产": [row for table in report for row in table["rows"]],
        "资产清单表来源": [table["evidence"] for table in inventory],
        "定级报告资产表来源": [table["evidence"] for table in report],
    }


@register_extractor(
    "DJ-09",
    document_name_contains=("资产清单",),
    additional_document_name_groups=(("定级报告",),),
)
def extract_dj_09(
    paths: Path | tuple[Path, ...],
) -> dict[str, list[dict[str, str]]]:
    if isinstance(paths, Path) or len(paths) != 2:
        raise DJ09ExtractionError("DJ-09 需要同时输入资产清单和定级报告")
    return extract_dj_09_documents(paths[0], paths[1])
