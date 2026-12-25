import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audit_rules import configurable, get_rule_spec
from platform_app import audit_service, rule_center as rc, dsh_agent


class NativeSettings(unittest.TestCase):
    def setUp(self):
        self.ids = audit_service.available_item_ids()

    def make(self, key, **params):
        meta = rc.settings(key)
        rule = rc.Rule(id=key, name=meta["name"], source=key, op="configured", params=params, value=meta["template"])
        rc.validate(rule,self.ids)
        return rule

    def test_all_schemas_and_guardrails(self):
        self.assertEqual(set(self.ids),set(configurable.SPECS))
        for key in self.ids:
            with self.subTest(key=key):
                meta = rc.settings(key)
                self.assertTrue(meta["logic"] and meta["fields"])
                self.assertEqual(bool(meta["template"]),meta["uses_model"])
                self.assertEqual(self.make(key).params,meta["defaults"])
                for param, value in meta["defaults"].items():
                    with self.assertRaises(ValueError):
                        self.make(key,**{param:[] if isinstance(value,list) else None})
                with self.assertRaises(ValueError):
                    self.make(key, typo=1)

    def test_real_configured_decisions(self):
        cases = {
            "YJYA-02":dict(aliases="事件分级"),"FX-02":dict(higher=2), "FX-05":dict(tolerance=1),
            "DJ-03":dict(ignore_case=True), "DJ-04":dict(columns=["日期","版本号"]),
            "DJ-07":dict(boundary=False),"BEAN-02":dict(directions=["资产清单多出IP"]),
            "YLBG-01":dict(level=3), "YLBG-06":dict(months=2),
            "FHX-02":dict(answers=["是","否"]),
            "ZIC-02":dict(exempt="新增类型"),"ZIC-03":dict(columns=["资产IP"]),
            "YLBG-04":dict(elements=["演练时间"]),
        }
        samples = {**rc.EXAMPLES,
                   "FHX-02":{"答案记录":[{"题目行号":1,"检查点":"核对","答案":"否"}]},
                   "ZIC-02":{"资产类型行数":1,"不在资产类型划分标准表的类型":[{"行号":1,"资产类型":"新增类型","行":1,"资产清单行号":1}]},
                   "ZIC-03":{"资产记录行数":1,"不完整资产记录":[{"资产清单行号":1,"缺失字段":["责任人"]}]},
                   "YLBG-04":{"要素命中":{x:x=="演练时间" for x in rc.settings("YLBG-04")["defaults"]["elements"]}}}
        for key, params in cases.items():
            with self.subTest(key=key):
                fields=samples[key]
                native=get_rule_spec(key).rule
                before=native(fields)
                self.assertFalse(before["passed"])
                self.assertEqual(before,rc.evaluate(self.make(key),fields))
                self.assertTrue(rc.evaluate(self.make(key,**params),fields)["passed"])
                self.assertEqual(native(fields),before)

    def test_minimum_review_and_counts(self):
        for key,params,fields in [
            ("YJYA-03",dict(minimum=3),rc.EXAMPLES["YJYA-03"]),
            ("YLBG-02",dict(count=2),{"演练科目章节存在":True,"演练科目":["演练"]}),
        ]:
            self.assertTrue(rc.evaluate(self.make(key),fields)["passed"])
            self.assertFalse(rc.evaluate(self.make(key,**params),fields)["passed"])
        self.assertTrue(rc.evaluate(self.make("YJYA-02",review=True),rc.EXAMPLES["YJYA-02"])["review_required"])

    def test_material_dependency_and_job(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(rc.audit_config,"CONFIG_PATH",Path(tmp)/"items.json"):
            folder=Path(tmp)/"parsed"
            folder.mkdir()
            (folder/"定级报告.md").write_text("测试","utf8")
            rule=self.make("DCZ-01",materials=["定级报告"])
            rc.change(rc.Change(action="publish",revision=0,rule=rule),"admin",self.ids)
            frozen=rc.snapshot(["DCZ-01"])
            result=audit_service.run_unit_audits(folder,Path(tmp)/"out",item_ids=frozen)
            self.assertEqual(result["items"][0]["status"],"passed",result)
            self.assertEqual(result["items"][0]["rule_version"],"DCZ-01@1")

    def test_dsh_partial_update(self):
        rule=self.make("FX-02",level2=3,review=True)
        ask=dsh_agent.Ask(message="调整三级周期",builtin=True,current=rule.model_dump(),trial=True)
        answer=dict(reply="修改",rule={"params":{"higher":2}},sample={**rc.EXAMPLES["FX-02"],"时间间隔天数":999})
        with patch.object(dsh_agent,"invoke",return_value=json.dumps(answer)):
            result=dsh_agent.propose(ask,self.ids)
            self.assertEqual(result["rule"]["params"],dict(level2=3,higher=2,review=True))
            self.assertTrue(result["trial"]["passed"])
            self.assertEqual(result["sample"]["时间间隔天数"],366)
        for change in ({"op":"required"},{"params":{"higher":0}},{"params":{"unknown":True}}):
            with patch.object(dsh_agent,"invoke",return_value=json.dumps(dict(reply="建议",rule=change))):
                with self.assertRaises(ValueError):
                    dsh_agent.propose(ask,self.ids)
