import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from platform_app import audit_service as service, rule_center as rc, flow_checks as flow


class FlowTests(unittest.TestCase):
    def make(self,*steps,join="all"):
        rule=rc.Rule(id="USR-FLOW",name="组合规则",source="",op="flow",steps=list(steps),join=join)
        rc.validate(rule,service.available_item_ids())
        return rule

    def test_conditions(self):
        step=dict(tool="equal",source="DJ-02",field="声明安全等级",other="FX-02",target="声明安全等级")
        check=dict(tool="required",source="DJ-03",field="页眉")
        data={"DJ-02":{"声明安全等级":3},"FX-02":{"声明安全等级":2},"DJ-03":{"页眉":"测试"}}
        self.assertFalse(rc.evaluate(self.make(step,check),data)["passed"])
        self.assertTrue(rc.evaluate(self.make(step,check,join="any"),data)["passed"])
        del data["FX-02"]
        self.assertTrue(rc.evaluate(self.make(step,check),data)["review_required"])
        with self.assertRaises(ValueError):
            self.make(dict(step,target="不存在"))

    def test_tools(self):
        days=dict(tool="days",source="FX-02",field="上一份风险评估检验结束日期",other="FX-02",target="当前风险评估检验结束日期",value="366")
        equal=dict(tool="set",source="BEAN-02",field="备案IP",other="BEAN-02",target="资产清单外网资产IP",normalize=True)
        contains=dict(tool="contains",source="DJ-03",field="页眉",normalize=True,value="例A")
        data={"FX-02":rc.EXAMPLES["FX-02"],"BEAN-02":{"备案IP":["A","B"],"资产清单外网资产IP":[" b ","a"]},"DJ-03":{"页眉":"示例 Ａ"}}
        self.assertTrue(rc.evaluate(self.make(days,equal,contains),data)["passed"])
        self.assertFalse(rc.evaluate(self.make(dict(days,value="365")),data)["passed"])

    def test_live_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(rc.audit_config,"CONFIG_PATH",Path(tmp)/"items.json"):
            folder=Path(tmp)/"parsed"
            folder.mkdir()
            (folder/"a.png").write_bytes(b"fixture")
            record={"用途":"应急演练报告","解析状态":"success","标准Markdown":"应急演练报告.md","图片":[{"marker_id":"IMG-01","media_type":"image/png","file":"a.png","status":"exported"}]}
            (folder/"应急材料分析.json").write_text(json.dumps({"files":[record]}),"utf8")
            (folder/"应急演练报告.md").write_text('# 应急演练报告\n# 演练过程\n演练系统为甲\n[[IMAGE id=IMG-01 file="a.png"]]','utf8')
            rule=self.make(dict(tool="vision",source="YLBG-05",value="核对系统"))
            rc.change(rc.Change(rule=rule,action="publish",revision=0),"admin",service.available_item_ids())
            response=SimpleNamespace(text=json.dumps(dict(status="failed",message="名称不符",visual="系统乙",evidence="系统为甲")))
            with patch.object(flow.model_client,"chat_with_images",return_value=response) as chat:
                out=service.run_unit_audits(folder,Path(tmp)/"audits",item_ids=rc.active_ids())
                self.assertEqual(out["items"][0]["status"],"failed",out)
                self.assertIn("第4行",out["items"][0]["message"])
                self.assertEqual(chat.call_count,1)
                self.assertTrue(chat.call_args.args[1][0].is_file())
            with self.assertRaises(ValueError):
                rc.change(rc.Change(rule=rule,action="test",revision=1,sample={"路径":"local"}),"admin",service.available_item_ids())

    def test_chapter_photos(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)/"parsed"
            folder.mkdir()
            images=[]
            for n in range(3):
                (folder/f"{n}.png").write_bytes(bytes([n]))
                images.append(dict(marker_id=f"IMG-{n}",media_type="image/png",file=f"{n}.png",status="exported"))
            record={"用途":"应急演练报告","解析状态":"success","标准Markdown":"应急演练报告.md","图片":images}
            (folder/"应急材料分析.json").write_text(json.dumps({"files":[record]}),"utf8")
            report=folder/"应急演练报告.md"
            title="演练现场照片记录"
            body='\n'.join(f'# {name}\n[[IMAGE id=IMG-{n} file="{n}.png"]]' for n,name in enumerate(["准备",title,"总结"]))
            rule=self.make(dict(tool="vision",source="YLBG-05",chapter=title,require_date=True,value="检查季节"))
            def run():
                data,_,files=flow.collect(rule,folder,Path(temp)/"audit")
                return flow.execute(rule,data,files)
            with patch.object(flow.model_client,"chat_with_images") as chat:
                report.write_text(body,"utf8")
                self.assertIn("未找到明确演练日期",run()["message"])
                report.write_text(body.replace(title,"其他"),"utf8")
                self.assertIn("未找到正文",run()["message"])
                chat.assert_not_called()
                report.write_text("演练时间：2025年7月10日\n"+body,"utf8")
                chat.return_value=SimpleNamespace(text=json.dumps(dict(status="passed",message="相符",visual="短袖",evidence="2025年7月10日")))
                result=run()
                self.assertTrue(result["passed"],result)
                self.assertEqual(chat.call_count,1)
                self.assertEqual(chat.call_args.args[1][0].read_bytes(),bytes([1]))
                self.assertIn("2025年7月10日",chat.call_args.args[0])
                self.assertEqual(result["steps"][0]["visual"],"短袖")

    def test_direct_material_published(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(rc.audit_config,"CONFIG_PATH",Path(tmp)/"items.json"):
            source=Path(tmp)/"business"
            source.mkdir()
            parsed=Path(tmp)/"parsed"
            parsed.mkdir()
            (source/"处理记录.md").write_text("时限：30分钟\n# 处理情况\n实际耗时：45分钟\n# 附录\n无关内容","utf8")
            rule=self.make(dict(tool="document",document="处理记录",source="DOC",chapter="处理情况",
                                references="时限",value="核对实际耗时"))
            rc.change(rc.Change(rule=rule,action="publish",revision=0),"admin",service.available_item_ids())
            reply=SimpleNamespace(text=json.dumps(dict(status="failed",message="超时",evidence=["时限：30分钟","实际耗时：45分钟"])))
            with patch.object(flow.model_client,"chat",return_value=reply) as chat:
                out=service.run_unit_audits(parsed,Path(tmp)/"audits",item_ids=rc.active_ids(),source_dir=source)
                self.assertEqual(out["items"][0]["status"],"failed",out)
                self.assertNotIn("无关内容",chat.call_args.args[0])
                self.assertIn("时限：30分钟",chat.call_args.args[0])
                self.assertEqual(chat.call_count,1)
                reply.text=json.dumps(dict(status="passed",message="符合",evidence=["时限：30分钟","伪造引文"]))
                data,_,images=flow.collect(rule,parsed,Path(tmp)/"test",source)
                self.assertTrue(flow.execute(rule,data,images)["review_required"])

    def test_direct_material_missing_or_ambiguous(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(flow.model_client,"chat") as chat:
            root=Path(tmp)
            step=dict(tool="document",source="DOC",document="工单",value="检查日期")
            rule=self.make(step)
            def check():
                data,_,images=flow.collect(rule,root,root)
                return flow.execute(rule,data,images)["message"]
            self.assertIn("未找到",check())
            (root/"甲工单.txt").write_text("正文","utf8")
            rule.steps[0].references="提交日期"
            self.assertIn("关联信息",check())
            rule.steps[0].chapter="审批"
            self.assertIn("章节",check())
            (root/"乙工单.txt").write_text("正文","utf8")
            self.assertIn("多份",check())
            chat.assert_not_called()

    def test_direct_word_image(self):
        from io import BytesIO
        from docx import Document
        from PIL import Image
        from starlette.datastructures import UploadFile
        from platform_app.document_trial import run_trial
        doc=Document()
        doc.add_paragraph("设备颜色：绿色")
        for heading,color in [("准备","red"),("验收","green"),("结束","blue")]:
            doc.add_heading(heading,1)
            pic=BytesIO()
            Image.new("RGB",(32,32),color).save(pic,"PNG")
            doc.add_picture(pic)
        raw=BytesIO()
        doc.save(raw)
        raw.seek(0)
        rule=self.make(dict(tool="document",document="验收单",source="DOC",chapter="验收",
                            pictures=True,references="设备颜色",value="核对颜色"))
        def inspect(prompt,files):
            self.assertIn("设备颜色：绿色",prompt)
            with Image.open(files[0]) as img:
                self.assertEqual(img.getpixel((0,0)),(0,128,0))
            return SimpleNamespace(text=json.dumps(dict(status="passed",message="符合",evidence="绿色",visual="绿灯")))
        with patch.object(flow.model_client,"chat_with_images",side_effect=inspect) as chat:
            result=run_trial(rule,[UploadFile(raw,filename="验收单.docx",size=len(raw.getvalue()))])
            self.assertTrue(result["passed"],result)
            self.assertEqual(chat.call_count,1)

    def test_direct_pdf(self):
        import pymupdf as fitz
        from platform_app.material_review import prepare
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            with fitz.open() as pdf:
                page=pdf.new_page()
                page.insert_text((60,80),"Check: A")
                page.insert_text((60,120),"# Proof")
                pix=fitz.Pixmap(fitz.csRGB,fitz.IRect(0,0,40,40),False)
                pix.clear_with(100)
                page.insert_image(fitz.Rect(60,140,120,200),pixmap=pix)
                page.insert_text((60,240),"# Other")
                pdf.save(folder/"test.pdf")
            rule=self.make(dict(tool="document",source="DOC",document="test",chapter="Proof",
                                references="Check",pictures=True,value="check"))
            path,context,pictures=prepare(rule.steps[0],folder,folder/"output")
            self.assertEqual(len(pictures),1)
            self.assertIn("Check: A",context)
            self.assertNotIn("Other",context)

    def test_shared_index_and_separate_evidence(self):
        from platform_app.material_review import MaterialIndex, prepare
        from docx import Document
        from PIL import Image
        from io import BytesIO
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            doc=Document()
            for title,color in [("一、操作日志","red"),("二、现场","green"),("三、总结","blue")]:
                doc.add_heading(title,1)
                doc.add_paragraph(title+"正文")
                blob=BytesIO()
                Image.new("RGB",(32,32),color).save(blob,"PNG")
                doc.add_picture(blob)
            doc.add_table(rows=1,cols=1).cell(0,0).text="备注"
            path=root/"检查报告.docx"
            doc.save(path)
            index=MaterialIndex(root/"artifacts")
            rule=self.make(dict(tool="document",source="DOC",document="检查报告",chapter="现场",
                evidence_scope="chapter",evidence_chapter="操作日志",evidence_images=True,pictures=True,value="核对"))
            with patch.object(index,"build",wraps=index.build) as build:
                preview=index.preview(path)
                self.assertEqual(preview["count"],3)
                self.assertEqual(preview["tables"],1)
                self.assertEqual(preview["images"][1]["section"],"现场")
                data,_,images=flow.collect(rule,root,root,root,index)
                context,targets,extra=images["material",1]
                self.assertIn("操作日志正文",context)
                self.assertNotIn("总结正文",context)
                self.assertEqual(len(targets),1)
                self.assertEqual(targets[0][1].name,"IMG-002.png")
                self.assertEqual([p.name for p in extra],["IMG-001.png"])
                with patch.object(flow.model_client,"chat_with_images",return_value=SimpleNamespace(text='{"status":"review","message":"复核"}')) as call:
                    flow.execute(rule,data,images)
                    self.assertEqual(call.call_args.args[1],[targets[0][1],extra[0]])
                rule.steps[0].evidence_scope="full"
                _,text,pics=prepare(rule.steps[0],root,root,index)
                self.assertIn("总结正文",text)
                self.assertEqual(len(pics),1)
                self.assertEqual(build.call_count,1)
                for name in ["blocks.json","sections.json","images.json","tables.json","content.md"]:
                    self.assertTrue((root/"artifacts"/"DOC-001"/name).exists())

    def test_inline_image_preceding_next_heading(self):
        from docx import Document
        from PIL import Image
        from io import BytesIO
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            doc=Document()
            doc.add_paragraph("一、时间安排")
            doc.add_paragraph("时间：2024年7月17日")
            blob=BytesIO()
            Image.new("RGB",(24,24),"green").save(blob,"PNG")
            for _ in range(4):
                doc.add_picture(blob)
            doc.add_paragraph("二、现场照片")
            para=doc.add_paragraph()
            para.add_run().add_picture(blob)
            para.add_run("三、演练总结")
            doc.add_paragraph("不应进入模型的总结")
            doc.save(root/"演练报告.docx")
            rule=self.make(dict(tool="document",source="DOC",document="演练报告",
                chapter="现场照片",pictures=True,evidence_scope="chapter",evidence_chapter="时间安排",value="检查照片"))
            data,_,images=flow.collect(rule,root,root)
            context,photos,extra=images["material",1]
            self.assertEqual([p.name for _,p in photos],["IMG-005.png"])
            self.assertIn("2024年7月17日",context)
            self.assertNotIn("不应进入",context)
            self.assertFalse(extra)

    def test_unverified_quote(self):
        rule=self.make(dict(tool="semantic",source="DJ-03",field="页眉",value="核对"))
        with patch.object(flow.model_client,"chat",return_value=SimpleNamespace(text='{"status":"passed","message":"ok","evidence":"虚构"}')):
            self.assertTrue(rc.evaluate(rule,{"DJ-03":{"页眉":"演示"}})["review_required"])
