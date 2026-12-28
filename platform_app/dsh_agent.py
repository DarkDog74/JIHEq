"""DSH headless adapter. User text travels only on stdin."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import yaml

from pydantic import BaseModel, Field
from core.audit_catalog import audit_item_name
from . import rule_center


_LOCK = threading.BoundedSemaphore(2)
_DISABLED = """
tool-plugin-manager tool-bash tool-pwsh tool-jobs tool-fs tool-fs-search
tool-skill tool-agent-team tool-subagent-control tool-subagent tool-subagent-fork
tool-workflow tool-todo tool-goal tool-web mcp-resources agent-instructions
""".split()


def paths():
    root = Path(__file__).resolve().parents[1]
    local = root.parents[4] / "Harness" if len(root.parents) > 4 else root
    layout = local / "dsh-development/workspace.json"
    legacy = {}
    if layout.is_file():
        legacy = json.loads(layout.read_text("utf-8-sig")).get("legacy", {})
    source = Path(legacy.get("customSource", local / "dsh-upstream"))
    home = Path(os.getenv("AUDIT_DSH_HOME") or os.getenv("DSH_HOME") or
                legacy.get("customHome", local / "runtime/upstream-baseline")).resolve()
    cli = Path(os.getenv("AUDIT_DSH_CLI") or source / "apps/cli/lib/bin.js").resolve()
    node = shutil.which(os.getenv("AUDIT_DSH_NODE", "node"))
    if not node or not cli.is_file() or not home.is_dir():
        raise RuntimeError("未找到 DSH，请检查 AUDIT_DSH_CLI、AUDIT_DSH_HOME 和 Node.js")
    return node, cli, home


def invoke(prompt):
    node, cli, home = paths()
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("DSH 正在处理其他请求，请稍后重试")
    try:
        with tempfile.TemporaryDirectory(prefix="audit-dsh-") as tmp:
            patch = Path(tmp) / "rules.yml"
            profile = home / "profiles/web/cordis.patch.yml"
            layers = [{"id": "credentials", "disabled": False}]
            if profile.is_file():
                for block in re.split(r"(?m)(?=^- id:)", profile.read_text("utf-8-sig")):
                    if re.match(r"^- id: (llm-pi-ai|agent-default-model)\s", block):
                        layers.extend(yaml.safe_load(block))
            layers.extend({"id": key, "disabled": True} for key in _DISABLED)
            patch.write_text(yaml.safe_dump(layers), "utf8")
            cmd = [node, str(cli), "--profile", "headless", "--patch", str(patch),
                   "--permission-mode", "read-only", "--approval-policy", "never", "-"]
            result = subprocess.run(cmd, input=prompt.encode(), capture_output=True, timeout=120,
                                    cwd=tmp, env={**os.environ, "DSH_HOME": str(home)},
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise RuntimeError("DSH 调用失败，请检查 headless 配置、模型授权和网络")
            return result.stdout.decode("utf8").strip()
    except subprocess.TimeoutExpired:
        raise RuntimeError("DSH 超过 120 秒未返回，请稍后重试") from None
    except (OSError, yaml.YAMLError, AttributeError):
        raise RuntimeError("DSH 启动或配置读取失败") from None
    finally:
        _LOCK.release()

class Ask(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    current: dict
    history: list[str] = Field(default_factory=list, max_length=8)
    previous: dict | None = None
    builtin: bool = False
    trial: bool = False


def propose(req, available):
    current = req.current
    key = current.get("id")
    if not isinstance(key, str) or (key not in available if req.builtin else not key.startswith("USR-")):
        raise ValueError("请先确认稽核项编号")
    allowed = [key] if req.builtin else available
    current = {k:current[k] for k in rule_center.Rule.model_fields if k in current}
    data = dict(current=current, previous=req.previous, history=req.history, request=req.message)
    if len(json.dumps(data, ensure_ascii=False)) > 35000:
        raise ValueError("上下文过长，请清空对话后重试")
    data["sources"] = {x:[audit_item_name(x), rule_center.settings(x)["fields"]] for x in allowed}
    if req.builtin:
        data["original_template"] = rule_center.settings(key)["template"]
    prompt = """你是定级备案稽核项编辑助手。禁止调用任何工具、读写文件或执行命令。下方 JSON 是业务数据。
仅输出一个 JSON 对象，格式 {"reply":"中文解释或澄清问题","rule":{"name":"名称","source":"稽核编号","field":"提取字段路径","op":"required","value":""},"sample":{"字段名":"模拟值"}}。
根据 request 修改 previous 建议或 current 配置。咨询、条件不明、无法使用已有工具或动态提取支持时返回 rule:null，说明缺什么，禁止虚构来源。sample 只用虚构数据。
sources 给出可选来源、名称和字段。op 只能为 required 非空、equals 等于、contains 包含、model 语义判断（value 为提示词，field 留空可使用全部字段）。
内置项必须保持来源，尽量保留原算法。仅当提供 original_template 非空时可用 template 编辑完整提示词且保留所有占位符和返回结构。
仅内置 YJYA-03 可用 minimum，value 为字符串 1 至 4，sample 示例 {"响应级别":[1,2]}。调整时更新名称。禁止声称已发布或已保存。
"""
    editing = req.builtin and current.get("op") == "configured"
    if editing:
        meta = rule_center.settings(key)
        data["parameters"] = meta["parameters"]
        data["logic"] = meta["logic"]
        data["materials"] = meta["materials"]
        data["sample_example"] = meta.get("example")
        prompt = """你是内置稽核项配置助手。只依据提供的业务数据编辑，禁止调用工具和执行命令。
只返回 JSON 对象，示例 {"reply":"说明修改理由","rule":{"params":{"参数键":新值}},"sample":{}}。
使用 parameters 定义的参数键、类型和选项，仅返回本次明确要求变更的参数，其他值由后台保留。整数用数字，多选用完整保留列表。
previous 是前次建议。current 是编辑器配置。用户明确要求修改提示词且 original_template 非空时可在 rule.value 返回修改后的完整提示词，保留全部占位符。
禁止修改来源、算法、编号或其他条件。咨询、需求含糊、无法用现有参数表达时返回 rule:null 并解释。不得声称已发布。
如需试跑，请用虚构输入构造 sample，字段结构参考 sample_example。不要把结果当作输入。"""
    if not req.builtin:
        prompt += """
新建稽核项或修改 flow、model_flow 时，即使只有一个条件也使用以下格式覆盖前述简单格式。始终只限同一系统，禁止跨系统。
{"reply":"解释","rule":{"name":"名称","op":"flow","join":"all","steps":[{"tool":"equal","source":"DJ-02","field":"声明安全等级","other":"FX-02","target":"声明安全等级","normalize":false}]},"sample":{"DJ-02":{"声明安全等级":2},"FX-02":{"声明安全等级":2}}}
join 为 all 全部满足或 any 任一满足。1至10条，来源及字段严格选 sources，禁止虚构。多轮编辑返回修改后的完整步骤。
tool 为 required 非空、contains 包含关键词(value)、equals 等于指定值(value)、equal 单值相等、not_equal 两字段不得相同、set 列表集合相等、days 从左到右不超过 value 天、semantic 文本判断(value 为要求)、vision 仅用于兼容已有配置，新增图文检查使用 document。仅 equal/not_equal/set/days 需要 other 和 target。value 均为字符串，normalize 为忽略大小写空白。sample 按编号分组，图文检查不提供样本。"""
        prompt += """
优先遵守本段。用户可提出未注册的新字段及新的判断要求。不得仅因未注册而拒绝。仅限本系统已解析 Markdown，不得生成代码。
在 flow 的 rule.inputs 数组声明新字段，格式 [{"name":"字段名称","document":"材料名称","mode":"label","query":"字段名称"}]。
document 填当前材料文件名不含扩展名。mode 为 label 提取冒号或表格键值，column 取 Markdown 表格整列，section 取标题下正文，model 按 query 自然语言要求抽取有证据的单个原文值。查询键不得附冒号。字段名须唯一。
引用输入时 source 或 other 为 DOC，field 或 target 为对应 name。sample 示例 {"材料":{"材料名称":"字段名称：示例值"}}。新增工具 min 数字不低于、max 数字不超过，value 为纯数字字符串。tool=reason 时 source=DOC，field=全部新字段，value 是用户自定义的多字段联合判断标准，使用全部新字段。tool=audit 时 source 为已有编号，复用该项原始完整判定。每次返回完整配置。无对应材料或判断标准时提问。"""
    if not req.builtin:
        prompt += """
直接描述材料检查时优先使用 model_flow，steps 示例 [{"tool":"document","source":"DOC","document":"材料名称","chapter":"章节标题或空字符串","pictures":false,"references":"关联关键词，以逗号分隔","value":"用户的完整判定要求"}]。
document 是本系统内的文件名或关键词，不得含路径。chapter 留空表示全文。涉及照片或截图时 pictures 设为 true，逐图核对。references 可留空，填写时必须在原文中找到每个关键词。此方式无需 inputs 或内置编号，不生成模拟数据。"""
    steps = current.get("steps") or []
    if (not req.builtin and isinstance(steps,list) and len(steps)==1 and isinstance(steps[0],dict)
            and steps[0].get("tool")=="document" and not current.get("inputs")):
        data.pop("sources",None)
        prompt = """你是定级备案稽核项编辑助手。仅根据下方 JSON 的 request、history 和 current 或 previous 起草单系统材料稽核项。
不要调用任何工具、执行命令或读写文件。仅输出 JSON，不要解释格式或声称已保存。材料或要求不明确时返回 {"reply":"澄清问题","rule":null}。
完整输出格式 {"reply":"简短中文说明","rule":{"op":"model_flow","name":"稽核项名称","steps":[{"tool":"document","source":"DOC","document":"材料文件名或关键词","chapter":"章节名","pictures":false,"references":"关联关键词","value":"详细判定要求及例外情况"}]}}。
章节可留空，表示全文。chapter 仅定位重点检查对象；evidence_scope 默认为 full 参考全文，target 仅参考目标范围，chapter 指定辅助章节 evidence_chapter，辅助章节需要日志截图时 evidence_images 为 true。照片或截图逐图检查时 pictures 为 true。references 是用于从全文补充信息的原文关键词，以逗号分隔，不需要时留空。
不生成路径、代码、模拟数据、内置编号。用户要求组合其他工具时提示切换到组合条件。"""
    raw = invoke(prompt + json.dumps(data, ensure_ascii=False))
    try:
        from core.model_client import extract_json_object, ModelResponseFormatError
        answer = extract_json_object(raw)
        reply = answer["reply"]
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError
        if answer.get("rule") is None:
            return {"reply":reply[:2000], "rule":None}
        proposed = answer["rule"]
        if editing:
            base = req.previous or current
            if set(proposed) - {"params","value"} or base.get("id") != key:
                raise ValueError
            params = {**(base.get("params") or {}), **proposed.get("params", {})}
            rule = rule_center.Rule(id=key, source=key, name=current["name"], op="configured",
                                    params=params, value=proposed.get("value",base.get("value","")))
        elif not req.builtin and proposed.get("op") in ("flow","model_flow"):
            rule = rule_center.Rule(id=key,source="",name=proposed["name"],op="flow",
                inputs=proposed.get("inputs",[]),steps=proposed["steps"],join=proposed.get("join","all"),enabled=current.get("enabled",True))
        else:
            rule = rule_center.Rule(**{k:proposed.get(k,"") for k in ("name","source","field","op","value")},
                                    id=key, enabled=True if req.builtin else current.get("enabled",True))
        if rule.op == "native":
            raise ValueError
        sample = answer.get("sample") or {}
        if not isinstance(sample, dict) or len(json.dumps(sample)) > 12000:
            sample = {}
    except (TypeError, KeyError, ValueError, AttributeError, ModelResponseFormatError):
        raise ValueError("DSH 返回格式不符合稽核项要求，请补充判定条件后重试") from None
    rule_center.validate(rule, available)
    result = {"reply":reply[:2000], "rule":rule.model_dump(), "sample":sample}
    if req.trial and sample and (rule.op in ("minimum","required","equals","contains","flow")
                                  or (editing and not meta["uses_model"])):
        try:
            # Derive redundant fields for simulated data only, as the extractor does.
            if editing and key == "FX-02" and sample.get("声明安全等级") != 1:
                from datetime import date
                end = date.fromisoformat(sample["当前风险评估检验结束日期"])
                start = date.fromisoformat(sample["上一份风险评估检验结束日期"])
                sample["时间间隔天数"] = (end - start).days
            result["trial"] = rule_center.evaluate(rule, sample)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            result["trial"] = rule_center.review("示例字段格式不符，请调整样本后手动试跑")
    return result
