import unittest
from types import SimpleNamespace
from unittest.mock import patch

from platform_app.result_analysis import describe, enrich, report_advice, advise


class PresentationTests(unittest.TestCase):
    def test_evidence(self):
        result = describe(dict(item_id="BEAN-01",status="failed",message="缺失2个必填项：详情",
                               issues=["表[第1条].品牌：未填写（原值：空）","表[第1条].数量：未填写（原值：空）"]))
        self.assertEqual(result["title"],"缺失 2 个必填项，涉及 1 个区块、1 条记录")
        self.assertEqual(result["sections"][0]["rows"][0]["fields"],["品牌","数量"])

    def test_rows(self):
        item = dict(item_id="ZIC-03", status="failed", message="4条不完整记录",
                    issues=[f"资产清单第{i}行缺少：型号、品牌" for i in (1,2,3,8)])
        groups = describe(item)["sections"]
        self.assertEqual(len(groups),2)
        self.assertEqual(groups[0]["rows"][0]["fields"],["1–3、8"])

    def test_difference_before_count(self):
        info = describe(dict(item_id="DJ-09",status="failed",message="资产清单=2条 | 定级报告=2条",
                             issues=["定级报告缺少1条资产（IP：示例）","定级报告多出1条资产（IP：示例）"]))
        self.assertEqual(info["title"],"定级报告缺少1条资产；定级报告多出1条资产")
        self.assertEqual(len(info["facts"]),2)

    def test_technical_failure(self):
        info = describe(dict(item_id="DJ-08",status="failed",reason_code="rule_failed",message="模型调用失败"))
        self.assertEqual(info["kind"],"执行异常")

    @patch("platform_app.result_analysis.model_client.chat")
    def test_invalid_reference(self, chat):
        chat.return_value=SimpleNamespace(text='{"groups":[{"ids":["X"],"summary":"a","action":"b"}]}',model="test")
        with self.assertRaises(ValueError):
            report_advice(enrich({"audit":{"items":[dict(item_id="Y",status="failed",message="示例")]}}))

    @patch("platform_app.result_analysis.model_client.chat")
    def test_no_call_for_passed(self, chat):
        with self.assertRaises(ValueError):
            advise(dict(item_id="A",status="passed",message="通过"))
        chat.assert_not_called()
