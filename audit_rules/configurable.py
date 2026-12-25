"""Business parameters shared by the editor, DSH and the native audit pipeline."""
from .registry import _active
from importlib import import_module

from audit_rules import get_rule_spec
from core.audit_catalog import audit_group_name, audit_item_name

def number(label, default=1, low=1, high=999):
    return dict(label=label, type="integer", default=default, min=low, max=high)


def choices(label, values, default=None):
    return dict(label=label, type="selection", options=list(values), default=list(values if default is None else default))


def text(label):
    return dict(label=label, type="text", default="")


def toggle(label, default=True):
    return dict(label=label, type="boolean", default=default)


# These thresholds only tighten the original presence check. Invalid input,
# extraction failure and non-applicability are handled by the native rule first.
COUNTS = {
    "FX-01": ("包含问题关键词文件数", "至少含风险问题的报告数"),
    "FX-03": ("完整标题报告数", "七类标题齐全的最低报告数"),
    "FX-04": ("关联IMAGE标识数量", "拓扑文字关联图片最少数量"),
    "FX-10": ("赋值记录", "至少检查的赋值记录行数"),
    "FX-13": ("保护性安全措施证据", "保护性措施最低证据条数"),
    "FX-14": ("预防性安全措施证据", "预防性措施最低证据条数"),
    "FX-16": ("有内容的数据行", "计算结果最少有效行数"),
    "FX-17": ("系统资产风险分析标题证据", "标题证据最少条数"),
    "FX-18": ("业务资产风险分析标题", "匹配标题最少数量"),
    "FX-19": ("残余风险处置标题证据", "标题证据最少条数"),
    "YLBG-02": ("演练科目", "最少演练科目数"),
    "YLBG-03": ("勒索关键词证据", "最少勒索关键词证据条数"),
}
SPECS = {
    "BEAN-01": ("核对总数、已填数与缺失记录，格式异常不能豁免。", dict(exempt=text("豁免字段完整路径，每行一个"))),
    "BEAN-02": ("对比备案 IP 与资产清单外网 IP 集合，保留数据问题。", dict(directions=choices("检查差异方向", ["资产清单缺少备案IP","资产清单多出IP"]))),
    "DJ-10": ("从系统概述识别分类并与标准分类树比对，保留原分类及证据校验。",{}),
    "DJ-01": ("按候选标准逐项核验三要素理由和报告赋值，模型返回三项结论。", {}),
    "DJ-02": ("验证权重和为 1，计算 k = log₂(α·2ᴵ + β·2ᴿ + γ·2ⱽ)，按一位小数核对 k 和等级，再与声明值比较。", dict(compare=choices("校验声明结果", ["k值","安全等级"]))),
    "DJ-03": ("页眉和文档名称均须填写，比较规范化后的文本。", dict(ignore_case=toggle("忽略英文字母大小写",False))),
    "DJ-04": ("忽略空白修订行，对有内容的记录逐行检查。", dict(columns=choices("必填列",["版本号","日期","作者"]))),
    "DJ-05": ("四个字段均须存在且格式有效，比较封面和最新修订记录。", dict(compare=choices("比对内容",["版本","年月"]))),
    "DJ-07": ("核对拓扑章节和图片标识，另查边界划分章节，不判断图片质量。", dict(images=number("拓扑章节最少图片数"), boundary=toggle("要求网络边界划分章节"))),
    "DJ-08": ("识别拓扑图 IP 并检查是否包含在资产清单中。缺图、模糊和无法识别仍按原逻辑处理。", dict(extra=number("允许清单外 IP 数",0,0))),
    "DJ-09": ("按 IP 配对两表记录，检查空字段、差异及两侧未配对行。",dict(directions=choices("核验差异",["字段差异","报告缺少记录","报告多出记录"]))),
    "FHX-01": ("缺乏实质说明的编号必须有证明，另查证明中多出的编号。",dict(extra=toggle("核验多出的证明编号"))),
    "FHX-02": ("逐条规范化答案后核对允许值，空白或多选仍不通过。",dict(answers=choices("允许的单选答案",["是","否","不适用"],["是","不适用"]))),
    "FHX-03": ("核对网络类型标准目录，再比较备案类型与评测表类型。",dict(ancestor=toggle("允许父子类关系匹配"))),
    "FHX-04": ("统计说明为空的评测项。超过允许数时必须提供证明材料。",dict(blanks=number("无需证明的空说明上限",0,0))),
    "FHX-05": ("仅一级系统适用，统计可读取的风险评估报告。",dict(reports=number("最少可读报告数"))),
    "FX-02": ("一级不适用。按相邻两次检验结束日期比较自然年，日期倒序不通过。",dict(level2=number("二级最大间隔（年）",2,1,20),higher=number("三级及以上最大间隔（年）",1,1,20))),
    "FX-05": ("比较报告资产数量与清单记录数的绝对差。",dict(tolerance=number("允许相差的记录数",0,0,99999))),
    "FX-06": ("判断拓扑清晰度并比较识别出的 IP 与清单，保留图片与证据检查。",dict(extra=number("允许清单外 IP 数",0,0))),
    "FX-07": ("按 IP、类型、型号组成的记录逐条核对重复次数，缺列、缺值不豁免。",dict(ignore_case=toggle("类型和型号忽略英文字母大小写",False))),
    "FX-08": ("核对赋值表必需列和每条记录的缺失值，无记录不通过。",dict(columns=choices("必填赋值列",["保密性","完整性","可用性"]))),
    "FX-09": ("核对威胁识别表头是否包含指定列。",dict(columns=choices("必需列",["威胁来源","威胁种类","威胁行为"]))),
    "FX-11": ("依据脆弱性识别章节逐类判断覆盖情况，检查原文证据。",{}),
    "FX-12": ("按 HTML 标识核验扫描证明，要求各类材料均可读取。",dict(separate=toggle("基线、漏扫和渗透测试须来自三个独立文件"))),
    "FX-15": ("从原方法检查结果中至少命中一种允许的方法。",dict(methods=choices("认可的计算方法",["矩阵法","相乘法"]))),
    "STB-00": ("区分新改扩和存量系统，分别核查清单或存量说明。",{}),
    "STB-04": ("模型核查三同步报告图片中的盖章证据，保留原附件校验。",{}),
    "YJYA-01": ("对比预案和报告的演练科目集合。",dict(directions=choices("核验差异",["仅预案有","仅报告有"]))),
    "YJYA-02": ("排除目录，正文 Markdown 标题须包含“安全事件定级”或一个补充关键词。",dict(aliases=text("补充标题关键词，每行一个"))),
    "YJYA-03": ("校验响应级别为 1 至 4 的互异整数，按数量判断。",dict(minimum=number("至少包含的不同响应级别数量",2,1,4))),
    "YLBG-01": ("低于适用级别时不适用，否则必须提供应急演练报告。",dict(level=number("适用的最低安全等级",2,1,5))),
    "YLBG-04": ("根据提取的五项命中情况，核验所有选中的必要要素。",dict(elements=choices("必要要素",import_module("audit_rules.ylbg_04")._REQUIRED_ELEMENTS))),
    "YLBG-05": ("逐张核查演练图片的时间水印，区分未识别与无法核验。",{}),
    "YLBG-06": ("以最新修订月份为起点，按自然月计算演练延迟，早于修订月份不通过。",dict(months=number("允许延迟月数（0 为仅当月）",1,0,120))),
    "YLP-01": ("逐行检查每个参演系统勾选的事件数量。",dict(events=number("每个系统至少勾选事件数"))),
    "ZIC-01": ("检查提取器识别的模糊占位符，按字段名排除豁免项。",dict(exempt=text("豁免字段名，每行一个"))),
    "ZIC-02": ("核对标准表以外的资产类型，允许补充精确匹配的类型名称。",dict(exempt=text("补充认可的资产类型，每行一个"))),
    "ZIC-03": ("检查清单表头和每条资产记录的必填列。",dict(columns=choices("必填列",import_module("extractors.zic_03").REQUIRED_FIELDS))),
}
COUNT_LOGIC = {
    "FX-01":"检验结论栏必须出现问题关键词。按符合条件的报告份数计，不按问题条数计。",
    "FX-03":"同一份报告须具备全部七类必要标题，分别统计完整报告。",
    "FX-04":"核对拓扑文字与关联 IMAGE 标识，单有文字不能通过。",
    "FX-10":"附录 B 中每个威胁赋值行均须识别出数字，并检查记录总数。",
    "FX-13":"已有安全措施分析表须包含类型列，并在指定位置识别保护性措施。",
    "FX-14":"已有安全措施分析表须包含类型列，并在指定位置识别预防性措施。",
    "FX-16":"统计风险计算结果附录内有内容的、不重复的数据行。",
    "FX-17":"识别系统资产风险分析标题，按标题证据数检查，不评价正文质量。",
    "FX-18":"按业务资产风险分析标题的有效记录数检查，不评价正文质量。",
    "FX-19":"识别残余风险处置标题，按标题证据数检查，不评价正文质量。",
    "YLBG-02":"须存在演练科目章节，统计章节内可识别的科目。",
    "YLBG-03":"须存在演练科目章节，统计勒索关键词的证据条数，不推断真实演练次数。",
}
for key, (field, label) in COUNTS.items():
    SPECS[key] = (COUNT_LOGIC[key],dict(count=number(label)))
for n in range(1,5):
    names = import_module(f"audit_rules.dcz_0{n}")._REQUIRED_MATERIALS
    SPECS[f"DCZ-0{n}"] = ("核对材料存在性和匹配文件，不核查内容质量。",
                          dict(materials=choices("必要材料", names if n != 4 else [v for _,v in names])))


def describe(key):
    logic, spec = SPECS[key]
    spec = {**spec, "review":toggle("业务不通过时转人工复核",False)}
    return dict(id=key, name=audit_item_name(key), group=audit_group_name(key), logic=logic,
                parameters=spec, defaults={k:v["default"] for k,v in spec.items()},
                fields=get_rule_spec(key).required_fields)


def validate(key, params):
    spec = describe(key)["parameters"]
    for name, value in params.items():
        if name not in spec:
            raise ValueError("未知规则参数：" + name)
        item = spec[name]
        kind = item["type"]
        if kind == "integer":
            valid = type(value) is int and item["min"] <= value <= item["max"]
        elif kind == "boolean":
            valid = type(value) is bool
        elif kind == "text":
            valid = isinstance(value,str) and len(value) <= 2000
        else:
            valid = (isinstance(value,list) and bool(value) and all(x in item["options"] for x in value)
                     and len(value)==len(set(value)))
        if not valid:
            raise ValueError("参数取值无效或未选择：" + item["label"])


def execute(key, params, fields):
    meta = describe(key)
    values = {**meta["defaults"], **params}
    token = _active.set(values)
    try:
        result = get_rule_spec(key).rule(fields)
    finally:
        _active.reset(token)
    if result.get("applicable") is False or result.get("review_required"):
        return result
    modified = {k:v for k,v in values.items() if v != meta["defaults"][k] and k != "review"}
    if key in COUNTS and result.get("passed"):
        field,label = COUNTS[key]
        raw = fields[field]
        count = raw if type(raw) is int else len(raw)
        if count < values["count"]:
            msg = f"{label}要求 {values['count']}，实际 {count}"
            result.update(passed=False, message=msg, issues=[msg], reason_code="business_rule_failed")
    if modified:
        changes = "；".join(meta["parameters"][k]["label"]+"="+(
            "、".join(v) if isinstance(v,list) else str(v)) for k,v in modified.items())
        reason = "通过" if result.get("passed") else "；".join(map(str,result.get("issues") or [])) or result.get("message","不通过")
        if key == "FX-02":
            reason = result["message"]
        result["message"] = f"{reason}（{changes}）"
    if values["review"] and result.get("passed") is False:
        result.update(review_required=True,reason_code="configured_review")
    return result
