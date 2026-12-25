import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from platform_app import audit_service, rule_center as rc
from platform_app.document_inputs import Input, extract


class NewFieldTests(unittest.TestCase):
    def make(self):
        rule=rc.Rule(id="USR-NEW",source="DOC",name="恢复时限",op="flow",
            inputs=[dict(name="耗时",document="演练报告",mode="label",query="恢复耗时")],
            steps=[dict(source="DOC",field="耗时",tool="max",value="30")])
        rc.validate(rule,audit_service.available_item_ids())
        return rule

    def test_document_only_pipeline(self):
        with tempfile.TemporaryDirectory() as t, patch.object(rc.audit_config,"CONFIG_PATH",Path(t)/"items.json"):
            unit=Path(t)/"parsed"
            unit.mkdir()
            rc.change(rc.Change(action="publish",rule=self.make(),revision=0),"user",audit_service.available_item_ids())
            for i,(text,status) in enumerate([("恢复耗时：25","passed"),("恢复耗时：31","failed"),("未说明","needs_review"),("恢复耗时：20\n恢复耗时：25","needs_review")]):
                (unit/"演练报告.md").write_text(text,"utf8")
                out=audit_service.run_unit_audits(unit,Path(t)/str(i),item_ids=rc.active_ids())
                self.assertEqual(out["items"][0]["status"],status,out)
                self.assertIn("演练报告.md",out["items"][0]["message"])

    def test_separation(self):
        rule=self.make()
        rule.inputs=[Input(name=k,document="报告",mode="label",query=k) for k in ("实施人","复核人")]
        rule.steps=[rc.flow_checks.Step(source="DOC",field="实施人",tool="not_equal",other="DOC",target="复核人")]
        rc.validate(rule,audit_service.available_item_ids())
        for name in ("甲","乙"):
            actual=rc.evaluate(rule,{"材料":{"报告":f"实施人：甲\n复核人：{name}"}})
            self.assertEqual(actual["passed"],name=="乙")

    def test_extractors(self):
        for mode,query,text,value in [
            ("label","姓名","| 姓名 | 甲 |","甲"),
            ("column","系统","|系统|日期|\n|---|---|\n|甲|1|\n|乙|2|",["甲","乙"]),
            ("section","目标","# 目标\n恢复\n# 其他\n未记录","恢复")]:
            self.assertEqual(extract(Input(name="字段",document="报告",mode=mode,query=query),text)[0],value)
        with self.assertRaises(ValueError):
            Input(name="字段",document="../另一个系统",mode="label",query="姓名")

    def test_combine_existing_check(self):
        rule=self.make()
        rule.steps.append(rc.flow_checks.Step(source="YJYA-03",tool="audit"))
        rc.validate(rule,audit_service.available_item_ids())
        for levels,expected in [([1,2],True),([1],False)]:
            result=rc.evaluate(rule,{"材料":{"演练报告":"恢复耗时：25"},"YJYA-03":{"响应级别":levels}})
            self.assertEqual(result["passed"],expected)
        self.assertTrue(rc.evaluate(rule,{"DOC":{"耗时":"1"}})["review_required"])
