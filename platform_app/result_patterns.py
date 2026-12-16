"""Summarize recurring evidence formats without changing rule outcomes."""
from collections import defaultdict
from itertools import groupby
import re


def compact(text, limit=80):
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    head = re.split(r"[。；（\n]", text, maxsplit=1)[0]
    return head if 6 <= len(head) <= limit else text[:limit-1] + "…"


def ranges(numbers):
    result = []
    for _, group in groupby(enumerate(sorted(set(numbers))), lambda p: p[1]-p[0]):
        rows = [x[1] for x in group]
        result.append(str(rows[0]) if len(rows)==1 else f"{rows[0]}–{rows[-1]}")
    return "、".join(result)


def asset_groups(issues):
    buckets = defaultdict(list)
    for issue in issues:
        match = re.fullmatch(r"资产清单第(\d+)行资产类型“(.+?)”不在资产类型划分标准表中", issue)
        if match:
            buckets["类型 · "+match[2]].append(int(match[1]))
        missing = re.fullmatch(r"资产清单第(\d+)行缺少：(.+)", issue)
        if missing:
            for name in missing[2].split("、"):
                buckets["缺少 · "+name].append(int(missing[1]))
    return [{"name": name, "count": len(rows), "unit": "处",
             "rows": [{"label": "资产清单行号", "fields": [ranges(rows)]}]}
            for name,rows in sorted(buckets.items(), key=lambda pair: -len(pair[1]))]


def summarize(item, kind, action, title, sections, issues):
    message = str(item.get("message") or "").strip()
    code = item.get("item_id")
    facts = []
    if sections:
        return title, action, facts
    title = compact(message)
    if kind == "执行异常":
        return "执行异常，需排查后重新核验", action, [compact(message, 64)]
    if kind == "材料核对":
        title = compact(message.split("：.\\")[0].replace("未执行，依赖材料不可用", "依赖材料不可用"))
    if kind == "业务差异":
        sections.extend(asset_groups(issues))
        if sections:
            action = "按行号核对资产清单与类型标准，确认原始表头和字段映射。" if code=="ZIC-02" else "按缺失字段核对原表和适用的必填要求。"
            facts = [f"{s['name']}（{s['count']}处）" for s in sections[:3]]
        elif code == "DJ-01" and issues:
            for issue in issues:
                m = re.match(r"(.+?)：报告赋值\s*(\d+)，按标准应为\s*(\d+)", issue)
                if m:
                    facts.append(f"{m[1]} · 报告 {m[2]} / 标准 {m[3]}")
            action = "逐项对照细化指标与报告中的赋值理由，确认适用条款和分数。"
        elif code in {"DJ-09","BEAN-02","FHX-01","YJYA-01","FX-05","FX-07","DJ-08"} and issues:
            heads = [re.split(r"（IP[：:]|（(?=\d)|：", t, 1)[0] for t in issues]
            if code == "DJ-09":
                heads = [re.split("（", h)[0] for h in heads]
                action = "核对两份资产表的版本、工作表范围和匹配字段，再检查缺少、多出及字段差异。"
            if code == "BEAN-02":
                action = "确认两份材料的 IP 统计范围，再逐条核对缺少和多出的地址。"
            title = compact("；".join(dict.fromkeys(heads[:3])))
            facts = [compact(v, 48) for v in message.split(" | ") if v and v != title]
        elif code in {"DJ-03","DJ-05"}:
            title = message.split("：")[0] if code=="DJ-03" else title
            if code=="DJ-03":
                facts = [compact(t,60) for t in re.split("，(?=文档名称)",message.partition("：")[2]) if t]
        elif issues and (not title or title in {"未通过","不通过","稽核失败"} or len(message)>90):
            title = compact(issues[0]) + (f" 等 {len(issues)} 条问题" if len(issues)>1 else "")
    if not facts and " | " in message and title==compact(message):
        parts = message.split(" | ")
        stats = [v for v in parts if "=" in v]
        notes = [v for v in parts if "=" not in v]
        if notes and stats:
            title = compact("；".join(notes))
            facts = [compact(v,48) for v in stats]
    if not title:
        title = {"passed":"本项符合要求","not_applicable":"本项不适用"}.get(item.get("status"),"请核对原始记录")
    return title, action, facts[:6]
