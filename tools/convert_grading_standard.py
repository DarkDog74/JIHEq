"""Lossless Markdown-to-JSON conversion of the grading reference (stdlib only).

Conditions stay as source text: this is a reference dataset, not an executable
threshold engine. Every section retains its original Markdown and line numbers.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
from collections import defaultdict
from pathlib import Path


HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
CAPTION = re.compile(r"^表\s*(\d+[a-zA-Z]?|X+)\s*(.*)$")
ELEMENT_NAMES = {"I": "社会影响力", "R": "规模和服务范围", "V": "所提供服务的重要性"}


def clean(text):
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    return html.unescape(text.replace("**", "").replace("__", "")).strip()


def cells(line):
    return [clean(c) for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def elements(text):
    result = []
    if "社会影响力" in text:
        result.append("I")
    if "规模" in text or "服务范围" in text or re.search(r"R[1-4]", text):
        result.append("R")
    if "重要性" in text:
        result.append("V")
    return result


def convert(source):
    raw = source.read_bytes()
    text = raw.decode("utf-8-sig")
    lines = text.splitlines(keepends=True)
    starts = [(i, HEADING.match(line.rstrip("\r\n"))) for i, line in enumerate(lines)]
    starts = [(i, m) for i, m in starts if m]
    if not starts or starts[0][0] != 0:
        raise ValueError("Source must start with a Markdown heading")
    sections, tables, order, issues = {}, {}, [], []
    by_number, by_title, table_numbers = defaultdict(list), defaultdict(list), defaultdict(list)
    stack = []

    def issue(code, message, section_id, line, table_id=None, row_id=None):
        item = {"id": "issue-%03d" % (len(issues) + 1), "code": code,
                "message": message, "section_id": section_id, "source_line": line,
                "source_text": lines[line - 1].rstrip("\r\n"),
                "resolution": "保留原文，未自动修订；用于自动赋值前需核实"}
        if table_id:
            item["table_id"] = table_id
        if row_id:
            item["row_id"] = row_id
        issues.append(item)

    for pos, (start, match) in enumerate(starts):
        end = starts[pos + 1][0] if pos + 1 < len(starts) else len(lines)
        level, heading = len(match[1]), match[2].strip()
        nm = re.match(r"^(\d+(?:\.\d+)*)\s*(.*)$", heading)
        number, title = (nm[1], nm[2].strip()) if nm else (None, heading)
        base = "sec-" + (number or str(pos + 1))
        sid = base if base not in sections else base + "-" + str(len(by_number[number]) + 1)
        while stack and sections[stack[-1]]["level"] >= level:
            stack.pop()
        parent = stack[-1] if stack else None
        section = {"id": sid, "number": number, "title": title, "level": level,
                   "parent_id": parent, "children": [], "blocks": [],
                   "table_ids": [], "assignment_mentions": [],
                   "source_lines": [start + 1, end],
                   "source_markdown": "".join(lines[start:end])}
        sections[sid] = section
        order.append(sid)
        if parent:
            sections[parent]["children"].append(sid)
        stack.append(sid)
        by_number[number].append(sid)
        by_title[title].append(sid)
        if len(by_number[number]) > 1:
            issue("duplicate_section_number", "原文章号重复，使用独立章节 ID 防止覆盖", sid, start + 1)

        i = start + 1
        while i < end:
            if not lines[i].strip():
                i += 1
                continue
            caption = CAPTION.fullmatch(lines[i].strip())
            if caption:
                j = i + 1
                while j < end and not lines[j].strip():
                    j += 1
                if j + 1 >= end or not lines[j].lstrip().startswith("|"):
                    raise ValueError("Table caption has no table at line %d" % (i + 1))
                columns = cells(lines[j])
                separator = cells(lines[j + 1])
                if len(columns) != 2 or not all(re.fullmatch(r":?-{3,}:?", c) for c in separator):
                    raise ValueError("Unexpected table header at line %d" % (j + 1))
                table_no, table_title = caption[1], caption[2].strip()
                tid = sid + "/table-" + table_no
                if tid in tables:
                    raise ValueError("Duplicate table within a section: " + tid)
                # Title describes the table's intended element; keep conflicting headers verbatim.
                inferred = elements(table_title) or elements(columns[0])
                if "安全等级" in columns[0]:
                    inferred = []
                table = {"id": tid, "section_id": sid, "number": table_no,
                         "title": table_title, "caption": lines[i].strip(),
                         "element": inferred[0] if len(inferred) == 1 else None,
                         "metric_code": None, "columns": columns, "rows": [], "notes": []}
                metric = re.search(r"R([1-4])", table_title)
                if metric:
                    table["metric_code"] = metric[0]
                row_start = j + 2
                k = row_start
                while k < end and lines[k].lstrip().startswith("|"):
                    row_cells = cells(lines[k])
                    if len(row_cells) != len(columns):
                        raise ValueError("Column count mismatch at line %d" % (k + 1))
                    rid = tid + "/row-" + str(k - row_start + 1)
                    is_note = not row_cells[1] and row_cells[0].startswith(("注", "说明"))
                    row = {"id": rid, "condition_text": row_cells[0],
                           "value_text": row_cells[1], "value": None,
                           "kind": "note" if is_note else "assignment",
                           "source_line": k + 1, "cells": row_cells}
                    if re.fullmatch(r"[1-5]", row_cells[1]):
                        row["value"] = int(row_cells[1])
                    elif re.fullmatch(r"第[1-5]级", row_cells[1]):
                        row["kind"] = "level_mapping"
                        row["value"] = int(row_cells[1][1])
                    elif not is_note:
                        issue("unparsed_value", "赋值不是1至5整数，保留原值", sid, k + 1, tid, rid)
                    table["rows"].append(row)
                    if is_note:
                        table["notes"].append(row_cells[0])
                    k += 1
                table["source_lines"] = [i + 1, k]
                tables[tid] = table
                section["table_ids"].append(tid)
                section["blocks"].append({"type": "table", "table_id": tid,
                                          "source_lines": [i + 1, k]})
                table_numbers[table_no].append(tid)
                if len(table_numbers[table_no]) > 1:
                    issue("duplicate_table_number", "原文表号重复，按章节限定的表 ID 查询", sid, i + 1, tid)
                if "X" in table_no:
                    issue("placeholder_table_number", "原文使用占位表号", sid, i + 1, tid)
                if not table_title:
                    issue("missing_table_title", "原文仅有表号，按表头识别要素", sid, i + 1, tid)
                header_elements = elements(columns[0])
                if table["element"] and header_elements and table["element"] not in header_elements:
                    issue("table_title_header_conflict", "表标题与表头的要素名称不一致；element按标题归类", sid, j + 1, tid)
                i = k
                continue
            j = i + 1
            while j < end and lines[j].strip() and not CAPTION.fullmatch(lines[j].strip()):
                j += 1
            markdown = "".join(lines[i:j]).rstrip("\r\n")
            if lines[i].lstrip().startswith("|"):
                raise ValueError("Unattached table at line %d" % (i + 1))
            plain = clean(markdown)
            tags = []
            if "赋值" in plain:
                tags.append("assignment_guidance")
            if any(word in plain for word in ("取最高", "最大值", "较大值", "加权平均", "向上进位", "取单项")):
                tags.append("aggregation_guidance")
            if any(word in plain for word in ("不能低于", "应遵循", "应证明", "否则")):
                tags.append("constraint")
            if re.search(r"[=＝]|Round1|Log2", plain):
                tags.append("formula_or_definition")
            block = {"type": "paragraph", "text": plain, "markdown": markdown,
                     "tags": tags, "elements": elements(plain), "source_lines": [i + 1, j]}
            section["blocks"].append(block)
            # Mentions retain full paragraph context; never promote conditional advice to a default.
            pattern = r"(社会影响力|规模和服务范围|(?:所)?提供服务的?重要性)(?:统一)?赋值(?:建议)?(?:为)?([1-5])"
            for m in re.finditer(pattern, plain):
                name = m[1]
                element = "I" if name == "社会影响力" else "R" if name == "规模和服务范围" else "V"
                section["assignment_mentions"].append({"element": element, "value": int(m[2]),
                    "matched_text": m[0], "context_text": plain, "source_lines": [i + 1, j],
                    "automatic_default": False})
            i = j

    # Known source ambiguities are annotations only, never corrected values.
    checks = [
        ("使用定位服务的终端数量1以上", "possible_missing_unit", "数量下界疑似缺少“亿”，保留原文"),
        ("月度覆盖人数在9000万以上、9000万（含）以下", "empty_numeric_interval", "同一行上下界构成空区间，不能直接自动定档"),
        ("接入用户数在10001以上", "possible_boundary_gap", "该表多处边界可能有缺口，需逐档核实"),
        ("网间互联能力在100G以下", "missing_boundary_equality", "相邻两档均未明确包含100G"),
        ("数据规模200PB以下", "missing_boundary_equality", "该表200/500/1500PB边界未明确包含等号"),
        ("社会影响力赋 值", "source_layout_space", "正文词语中存在排版空格，保留原文"),
        ("采用以下公式", "formula_typesetting", "原文公式的2I/2R/2V没有明确上标；保留公式文本，未推导可执行公式"),
        ("映射关系如表90所示", "table_reference_mismatch", "正文引用表90，而紧随映射表标为表93"),
    ]
    for sid in order:
        s = sections[sid]
        for lineno in range(s["source_lines"][0], s["source_lines"][1] + 1):
            for needle, code, message in checks:
                if needle in lines[lineno - 1]:
                    issue(code, message, sid, lineno)

    index = {
        "sections_by_title": dict(by_title), "sections_by_number": dict(by_number),
        "system_types": {s["title"]: s["id"] for s in sections.values() if s["level"] == 2},
        "tables_by_number": dict(table_numbers),
        "tables_by_element": {e: [t["id"] for t in tables.values() if t["element"] == e] for e in ELEMENT_NAMES},
    }
    result = {"schema_version": "1.0", "title": "网络和系统定级要素赋值细化指标",
        "source": {"filename": source.name, "sha256": hashlib.sha256(raw).hexdigest(),
                   "encoding": "utf-8", "line_count": len(lines)},
        "usage_notes": ["本文件为原文结构化数据，不代表已验证的可执行规则引擎。",
            "sections中的source_markdown为该标题至下一标题前的原文；按section_order拼接可还原原文。",
            "查询某系统需同时读取该节、父节和子节中的正文及表格；正文含适用范围、固定建议值、取值合成和例外。",
            "assignment_mentions仅供检索；须结合context_text判断适用对象，不是无条件默认赋值。",
            "condition_text保留单位、或/且、含/不含及例外，没有自动补齐阈值或解释逻辑关系。",
            "重复章号和表号以唯一ID保存，编号索引返回数组；不要将原编号直接用作唯一键。",
            "source_issues只列出本次发现的问题，不构成对全部标准内容和阈值的审定。"],
        "elements": ELEMENT_NAMES, "section_order": order, "sections": sections,
        "tables": tables, "indexes": index, "source_issues": issues}
    assert "".join(sections[s]["source_markdown"] for s in order) == text
    assert len(tables) == sum(1 for line in lines if CAPTION.fullmatch(line.strip()))
    expected_rows = sum(1 for line in lines if line.lstrip().startswith("|")) - 2 * len(tables)
    assert expected_rows == sum(len(t["rows"]) for t in tables.values())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or args.source.with_suffix(".json")
    if output.resolve() == args.source.resolve():
        raise ValueError("Output must differ from the source")
    payload = convert(args.source)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "sections": len(payload["sections"]),
        "tables": len(payload["tables"]), "rows": sum(len(t["rows"]) for t in payload["tables"].values()),
        "source_issues": len(payload["source_issues"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
