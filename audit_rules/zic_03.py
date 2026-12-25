from __future__ import annotations

from typing import Any, Mapping

from .registry import option
from .registry import register_rule
from extractors.zic_03 import _optional_header


@register_rule("ZIC-03", required_fields=("资产记录行数", "不完整资产记录"))
def audit_zic_03(fields: Mapping[str, Any]) -> dict[str, Any]:
    row_count = fields.get("资产记录行数")
    incomplete_rows = fields.get("不完整资产记录")
    if not isinstance(row_count, int) or isinstance(row_count, bool) or row_count <= 0:
        raise ValueError("资产记录行数格式无效")
    if not isinstance(incomplete_rows, list):
        raise ValueError("不完整资产记录必须是数组")

    issues: list[str] = []
    missing_columns = fields.get("缺失必填列", [])
    if not isinstance(missing_columns, list):
        raise ValueError("缺失必填列必须是数组")
    columns = option("columns", None)
    if columns:
        from extractors.zic_03 import REQUIRED_FIELDS
        ignored = set(REQUIRED_FIELDS) - set(columns)
        missing_columns = [{**table,"缺失字段":[x for x in table["缺失字段"] if x not in ignored]}
                           for table in missing_columns if any(x not in ignored for x in table["缺失字段"])]
    for table in missing_columns:
        if not isinstance(table, Mapping) or not isinstance(table.get("缺失字段"), list) or not table["缺失字段"]:
            raise ValueError("缺失必填列格式无效")
        issues.append(f"资产清单表头（Markdown第{table.get('表头Markdown行号')}行）缺少必填列：" + "、".join(map(str, table["缺失字段"])))
    missing_cell_count = 0
    for index, item in enumerate(incomplete_rows, start=1):
        if not isinstance(item, Mapping):
            raise ValueError(f"不完整资产记录第{index}项格式无效")
        row = item.get("资产清单行号")
        missing_fields = item.get("缺失字段")
        if not isinstance(row, int) or not isinstance(missing_fields, list) or not missing_fields:
            raise ValueError(f"不完整资产记录第{index}项字段不完整")
        field_names = [str(field).strip() for field in missing_fields if not _optional_header(str(field)) and (not columns or str(field).strip() not in ignored)]
        if not field_names:
            continue
        if any(not field for field in field_names):
            raise ValueError(f"不完整资产记录第{index}项包含空字段名")
        missing_cell_count += len(field_names)
        issues.append(f"资产清单第{row}行缺少：{'、'.join(field_names)}")

    passed = not issues
    return {
        "item_id": "ZIC-03",
        "passed": passed,
        "checked_rows": row_count,
        "incomplete_row_count": len(issues) - len(missing_columns),
        "missing_column_table_count": len(missing_columns),
        "missing_columns": missing_columns,
        "missing_cell_count": missing_cell_count,
        "issues": issues,
        "message": (
            f"资产记录行数={row_count}，每条记录必填字段均已填写（映射IP、其他IP、域名、备注可选）"
            if passed
            else f"资产记录行数={row_count}，缺列资产表={len(missing_columns)}张，不完整记录={len(issues) - len(missing_columns)}条"
        ),
    }
