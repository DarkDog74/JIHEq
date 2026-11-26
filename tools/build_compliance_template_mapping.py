"""Build system-name to assessment-name mappings without outputting paths.

Run with --template-dir pointing to the directory containing the assessment files.
This builds reference data only; it does not change audit rules or certify applicability.
"""
import argparse
import json
from pathlib import Path


PREFIX = "2020年度通信网络安全防护符合性评测表－"
ALIASES = {
    "增值业务网－智能网": "智能网",
    "5G多接入边缘计算平台": "5G边缘计算平台",
}


def build(classification, directory):
    files = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path.suffix.lower() in {".xls", ".xlsx"}:
            if not path.stem.startswith(PREFIX):
                continue
            name = path.stem[len(PREFIX):]
            if name in files:
                raise ValueError("评测表名称重复：" + name)
            files[name] = path.relative_to(directory).as_posix()

    paths = []
    for top in classification["types"]:
        paths.append([top])
        for unit in classification["tree"][top]:
            a = unit["A类单元"]
            paths.append([top, a])
            paths.extend([top, a, b] for b in unit["B类单元"])

    rows = []
    for path in paths:
        candidates = []
        for index in reversed(range(len(path))):
            node = path[index]
            # Generic labels are not dedicated templates for an unrelated parent.
            if node == "其他" and path[0] != "其他":
                continue
            key = node if node in files else ALIASES.get(node)
            if key in files and not any(c["file"] == files[key] for c in candidates):
                candidates.append({
                    "file": files[key],
                    "matched_path": path[:index + 1],
                    "match_kind": "exact" if key == node else "alias",
                    "template_name": key,
                })
        if candidates:
            selected = candidates[0]
            status = "direct" if selected["matched_path"] == path else "ancestor_fallback"
        else:
            selected = None
            status = "requires_unit_selection" if len(path) == 1 else "unmatched"
        rows.append({"path": path, "status": status, "selected": selected,
                     "candidates": candidates,
                     "applicability": "filename_only_not_content_verified"})

    grouped = {}
    for row in rows:
        name = row["path"][-1]
        selected = row["selected"]
        item = {
            "system_type": row["path"][0],
            "template_name": selected["template_name"] if selected else None,
            "status": row["status"],
            "match_kind": selected["match_kind"] if selected else None,
            "fallback_names": [c["template_name"] for c in row["candidates"][1:]],
        }
        grouped.setdefault(name, []).append(item)
    mappings = {}
    details = {}
    ambiguous = {}
    for name, items in grouped.items():
        targets = {item["template_name"] for item in items}
        if len(targets) > 1:
            mappings[name] = None
            ambiguous[name] = list({item["system_type"]: item for item in items}.values())
        else:
            mappings[name] = items[0]["template_name"]
            # Prefer the direct match when a top-level name is repeated as an A unit.
            best = next((i for i in items if i["status"] == "direct"), items[0])
            details[name] = {k: v for k, v in best.items() if k != "system_type"}
    used = {c["template_name"] for row in rows for c in row["candidates"]}
    return {
        "schema_version": 2,
        "policy": {
            "priority": ["B类专用表", "A类专用表", "顶层表"],
            "match_by": "系统名称映射到评测表名称；名称不含统一年度前缀和扩展名",
            "ancestor_fallback": "无专用表时，就近向上选择",
            "parent_without_template": "要求选择具体单元，不任取子类模板",
            "ambiguous_name": "重名对应不同表时，mappings设为null，按ambiguous_names中的系统类型区分",
            "scope": "仅名称映射；尚未接入应用；表内检查项适用性未核验",
        },
        "aliases": ALIASES,
        "summary": {"template_names": len(files), "system_names": len(mappings),
                    "mapped_names": sum(v is not None for v in mappings.values()),
                    "ambiguous_names": len(ambiguous),
                    "requires_unit_selection": sum(i["status"] == "requires_unit_selection" for i in details.values())},
        "mappings": mappings,
        "match_details": details,
        "ambiguous_names": ambiguous,
        "unmapped_template_names": [name for name in files if name not in used],
    }


def main():
    repo = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template-dir", type=Path, required=True)
    args = parser.parse_args()
    source = repo / "templates/system-classification.json"
    data = build(json.loads(source.read_text(encoding="utf-8-sig")), args.template_dir)
    valid_names = {p.stem[len(PREFIX):] for p in args.template_dir.rglob("*")
                   if p.is_file() and p.suffix.lower() in {".xls", ".xlsx"} and p.stem.startswith(PREFIX)}
    assert all(name is None or name in valid_names for name in data["mappings"].values())
    for variants in data["ambiguous_names"].values():
        assert all(v["template_name"] in valid_names for v in variants)
    destination = repo / "templates/compliance-template-mapping.json"
    destination.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["符合性评测表名称映射", "", "规则：B类专用表 → A类专用表 → 顶层表。",
             "仅列名称，不含文件路径、分类路径、年度前缀及扩展名。",
             "以下为文件名匹配，未核验表内检查项的适用性，尚未接入应用。",
             "统计：" + json.dumps(data["summary"], ensure_ascii=False), "",
             "系统名称\t评测表名称\t匹配方式"]
    labels = {"direct": "直接匹配", "ancestor_fallback": "上级回退",
              "requires_unit_selection": "需选择具体单元", "unmatched": "未匹配"}
    for name, target in data["mappings"].items():
        if name in data["ambiguous_names"]:
            lines.append(name + "\t—\t重名，见下方区分")
            continue
        detail = data["match_details"][name]
        label = labels[detail["status"]]
        if detail["match_kind"] == "alias":
            label += "（别名）"
        lines.append("\t".join([name, target or "—", label]))
    lines.extend(["", "重名区分（需要系统类型）："])
    for name, variants in data["ambiguous_names"].items():
        for variant in variants:
            lines.append(name + "（系统类型：" + variant["system_type"] + "）\t" + variant["template_name"])
    lines.extend(["", "未自动关联的评测表名称（需核对表内内容）："])
    lines.extend(data["unmapped_template_names"])
    report = repo / "docs/符合性评测表匹配关系.txt"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    print(json.dumps(data["summary"], ensure_ascii=False))
    print(destination)
    print(report)


if __name__ == "__main__":
    main()
