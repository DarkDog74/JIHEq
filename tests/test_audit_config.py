import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from fastapi.testclient import TestClient
from platform_app import api, audit_config, audit_service, job_manager, worker
from platform_app.auth import hash_password
from platform_app.database import Database


class AuditConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.password = hash_password('config-fixture-password')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = Database(self.root/'state/db.sqlite')
        self.admin = self.db.create_user('admin', self.password, 'admin')
        self.db.create_user('alice', self.password)
        for obj, key, value in [(audit_config,'CONFIG_PATH',self.root/'audit_items.json'), (api,'db',self.db), (api,'jobs',job_manager.JobManager(self.db))]:
            p=patch.object(obj,key,value); p.start(); self.addCleanup(p.stop)
        p=patch.dict(os.environ,{'AUDIT_COOKIE_SECURE':'false','AUDIT_URL_PREFIX':''});p.start();self.addCleanup(p.stop)
        self.client=TestClient(api.app); self.addCleanup(self.client.close)
        self.login('admin')

    def login(self, name):
        r=self.client.post('/api/auth/login',json={'username':name,'password':'config-fixture-password'})
        self.assertEqual(r.status_code,200)
        self.client.headers['X-CSRF-Token']=r.json()['csrf_token']

    def test_preview_without_model(self):
        step=dict(tool="document",source="DOC",document="验收记录")
        rule=dict(id="USR-TEST",source="",name="材料预览",steps=[step],op="model_flow")
        with patch("core.model_client.chat") as chat:
            res=self.client.post("/api/rules/document-test?preview=true",data={"rule":json.dumps(rule)},
                                 files={"files":("验收记录.md","# 结果\n正常".encode())})
            self.assertEqual(res.status_code,200,res.text)
            self.assertEqual(res.json()["sections"][0]["title"],"结果")
            chat.assert_not_called()

    def test_document_trial(self):
        from io import BytesIO
        from docx import Document
        doc = Document()
        doc.add_paragraph("一级响应 二级响应 三级响应")
        stream = BytesIO()
        doc.save(stream)
        rule = dict(id="YJYA-03", source="YJYA-03", name="响应级别", op="minimum", value="3")
        def upload(name):
            return self.client.post("/api/rules/document-test", data={"rule":json.dumps(rule)},
                                    files={"files":(name, stream.getvalue())})
        before = self.client.get("/api/rules").json()
        result = upload("应急预案.docx")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["passed"])
        rule["value"] = "4"
        self.assertFalse(upload("应急预案.docx").json()["passed"])
        rule = dict(id="USR-X",source="",name="耗时",op="flow",
                    inputs=[dict(name="耗时",document="演练报告",query="恢复耗时",mode="label")],
                    steps=[dict(source="DOC",tool="max",field="耗时",value="30")])
        doc.add_paragraph("恢复耗时：25")
        stream = BytesIO()
        doc.save(stream)
        result = upload("演练报告.docx")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["passed"], result.text)
        self.assertEqual(before, self.client.get("/api/rules").json())
        self.assertEqual(upload("../test.docx").status_code, 422)
        self.login("alice")
        self.assertEqual(upload("应急预案.docx").status_code, 403)

    def test_switch_live_only(self):
        from platform_app import rule_center
        rule = dict(id="USR-01",name="已发布",source="DJ-02",field="名称",op="contains",value="系统")
        def post(action, revision):
            return self.client.post("/api/rules", json=dict(action=action, revision=revision, rule=rule))
        self.assertEqual(post("disable", 0).status_code, 422)
        post("publish", 0)
        rule.update(name="编辑中",value="草稿")
        draft = post("draft", 1).json()["USR-01"]["draft"]
        entry = post("disable", 2).json()["USR-01"]
        self.assertEqual(entry["draft"], draft)
        self.assertEqual(entry["versions"][-1]["value"], "系统")
        self.assertEqual(rule_center.active_ids(), [])
        self.assertEqual(post("enable", 2).status_code, 409)
        self.assertEqual(post("enable", 3).json()["USR-01"]["draft"], draft)
        self.assertEqual(rule_center.active_ids(), ["USR-01@3"])
        self.assertTrue(rule_center.resolve(["USR-01@1"])["USR-01@1"].enabled)

    def test_rule_lifecycle(self):
        from platform_app import rule_center
        rule = dict(id="USR-01", name="名称核对", source="DJ-02", field="名称", op="contains", value="系统")
        def post(action, revision, **kwargs):
            return self.client.post("/api/rules", json=dict(action=action, revision=revision, rule=rule, **kwargs))
        self.assertEqual(post("draft", 0).status_code, 200)
        self.assertEqual(rule_center.active_ids(), [])
        self.assertTrue(post("test", 1, sample={"名称":"示例系统"}).json()["passed"])
        self.assertFalse(post("test", 1, sample={"名称":"示例"}).json()["passed"])
        self.assertTrue(post("test", 1, sample={}).json()["review_required"])
        self.assertEqual(post("publish", 0).status_code, 409)
        self.assertEqual(post("publish", 1).status_code, 200)
        snapshot = rule_center.active_ids()
        self.assertEqual(snapshot, ["USR-01@1"])
        rule.update(enabled=False, value="其他")
        self.assertEqual(post("publish", 2).status_code, 200)
        self.assertEqual(rule_center.active_ids(), [])
        spec = SimpleNamespace(extractor=lambda _: {"名称":"示例系统"})
        with patch("platform_app.material_checks.check_materials", return_value=([],{})),              patch.object(audit_service, "get_extractor_spec", return_value=spec),              patch.object(audit_service, "select_input_documents", return_value=[self.root/"a.md"]):
            out = audit_service.run_unit_audits(self.root, self.root/"out", item_ids=snapshot)
        self.assertEqual(out["items"][0]["status"], "passed", out)
        self.assertEqual(out["items"][0]["rule_version"], snapshot[0])
        rule = self.client.get("/api/rules").json()["USR-01"]["versions"][0]
        self.assertEqual(post("publish", 3).status_code, 200)
        self.assertEqual(rule_center.active_ids(), ["USR-01@3"])
        self.login("alice")
        self.assertEqual(post("draft", 4).status_code, 403)
        self.assertEqual(self.client.get("/api/rules").status_code, 403)

    def test_model_rule_evidence(self):
        rule = dict(id="USR-02", name="名称核对", source="DJ-02", op="model", value="检查名称")
        body = dict(rule=rule, action="test", revision=0, sample={"名称":"示例系统"})
        with patch("core.model_client.chat") as chat:
            for evidence, passed in [("虚构", False), ("示例系统", True)]:
                chat.return_value = SimpleNamespace(text=json.dumps(dict(status="passed", message="符合", evidence=evidence)))
                result = self.client.post("/api/rules", json=body).json()
                self.assertEqual(result["passed"], passed)
                self.assertIn("检查名称", chat.call_args.args[0])


    def test_builtin_versions(self):
        from platform_app import rule_center
        from audit_rules import get_rule_spec
        key = "YJYA-03"
        rule = dict(id=key, source=key, name="响应级别", op="minimum", value="3")
        def publish(rev):
            return self.client.post("/api/rules", json=dict(rule=rule, action="publish", revision=rev))
        fields = {"响应级别":[1,2]}
        self.assertEqual(publish(0).status_code, 200)
        self.assertEqual(rule_center.active_ids(), [])
        self.assertEqual(rule_center.snapshot([]), [])
        frozen = rule_center.snapshot([key])
        self.assertEqual(frozen, [key+"@1"])
        rule.update(op="native")
        self.assertEqual(publish(1).status_code, 200)
        self.assertEqual(rule_center.snapshot([key]), [key])
        old = rule_center.resolve(frozen)[frozen[0]]
        self.assertFalse(rule_center.evaluate(old, fields)["passed"])
        self.assertTrue(get_rule_spec(key).rule(fields)["passed"])
        rule.update(op="required", field="名称")
        self.assertEqual(publish(2).status_code, 200)
        token = rule_center.snapshot([key])[0]
        self.assertTrue(rule_center.evaluate(rule_center.resolve([token])[token], {"名称":"测试"})["passed"])
        rule.update(source="DJ-01")
        self.assertEqual(publish(3).status_code, 422)

    def test_builtin_prompts(self):
        from platform_app import rule_center
        for key in audit_service.available_item_ids():
            data = self.client.get("/api/rules/builtin/"+key).json()
            self.assertIn("fields", data)
            if not data["template"]:
                continue
            rule = dict(id=key, source=key, name=key, op="template", value="缺少占位符")
            body = dict(rule=rule, action="publish", revision=0)
            self.assertEqual(self.client.post("/api/rules", json=body).status_code, 422)
            rule["value"] = "核对证据。" + data["template"]
            self.assertEqual(self.client.post("/api/rules", json=body).status_code, 200)
            self.assertEqual(rule_center.snapshot([key]), [key+"@1"])

    def test_dsh_preview_does_not_publish(self):
        current = dict(id="YJYA-03", source="YJYA-03", name="数量", op="minimum", value="2")
        body = dict(builtin=True, message="至少三个", current=current, trial=True)
        suggestion = dict(reply="调整为三个", rule=dict(current,value="3",id="USR-OTHER"),sample={"响应级别":[1,2]})
        endpoint = "/api/rules/assistant"
        with patch("platform_app.dsh_agent.invoke",return_value=json.dumps(suggestion)) as agent:
            result = self.client.post(endpoint,json=body)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["rule"]["id"], current["id"])
            self.assertFalse(result.json()["trial"]["passed"])
            self.assertEqual(self.client.get("/api/rules").json(), {})
            suggestion["rule"]["source"]="DJ-01"
            agent.return_value=json.dumps(suggestion)
            self.assertEqual(self.client.post(endpoint,json=body).status_code,422)
            agent.return_value="invalid"
            self.assertEqual(self.client.post(endpoint,json=body).status_code,422)
            agent.side_effect=RuntimeError("DSH 暂不可用")
            self.assertEqual(self.client.post(endpoint,json=body).status_code,502)
            self.login("alice")
            self.assertEqual(self.client.post(endpoint,json=body).status_code,403)
            self.assertEqual(agent.call_count,4)

    def test_defaults_disable_nineteen_fx_and_fhx05(self):
        data=self.client.get('/api/audit-config').json()
        self.assertEqual(data['total_count'],54)
        self.assertEqual(data['enabled_count'],34)
        self.assertEqual(len(data['disabled_ids']),20)
        self.assertIn('FHX-05',data['disabled_ids'])
        self.assertFalse(any(x.startswith('FX-') for x in audit_service.paired_item_ids()))
        self.assertEqual(self.client.get('/api/health').json()['audit_item_count'],34)

    def test_save_enable_risk_persists_and_updates_health(self):
        r=self.client.put('/api/audit-config',json={'disabled_ids':[],'revision':0})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()['enabled_count'],54)
        self.assertTrue(audit_config.CONFIG_PATH.is_file())
        self.assertEqual(audit_service.paired_item_ids(),audit_service.available_item_ids())

    def test_unknown_all_disabled_and_stale_update_rejected(self):
        for ids in (['NO-01'],audit_service.available_item_ids(),['ZM-01']):
            self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':ids,'revision':0}).status_code,422)
        self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':[],'revision':0}).status_code,200)
        self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':['DJ-01'],'revision':0}).status_code,409)
        self.assertEqual(self.client.get('/api/audit-config').json()['disabled_ids'],[])

    def test_admin_only_auth_and_csrf(self):
        self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':[],'revision':0},headers={'X-CSRF-Token':''}).status_code,403)
        self.login('alice')
        self.assertEqual(self.client.get('/api/audit-config').status_code,403)
        self.assertEqual(self.client.put('/api/audit-config',json={'disabled_ids':[],'revision':0}).status_code,403)
        with TestClient(api.app) as anonymous:
            self.assertEqual(anonymous.get('/api/audit-config').status_code,401)

    def test_disabled_risk_result_remains_readable(self):
        output=self.root/'old'; output.mkdir()
        self.db.upsert_system(system_id='old',source_path='/old',display_name='old',department='x',output_dir=str(output),owner_user_id=self.admin['id'])
        (output/'summary.json').write_text(json.dumps({'audit':{'items':[{'item_id':'FX-01','status':'passed'}]}}),encoding='utf-8')
        self.assertEqual(self.client.get('/api/systems/old/audits/FX-01').status_code,200)

    def test_job_selection_is_frozen_at_creation(self):
        source=self.root/'source'; source.mkdir()
        manager=job_manager.JobManager(self.db)
        descriptor={'source_path':str(source),'system_id':'s1','output_dir':str(self.root/'out')}
        with patch.object(manager,'describe_source',return_value=descriptor), patch.object(job_manager.subprocess,'Popen',return_value=SimpleNamespace(pid=123)), patch.object(job_manager.threading,'Thread'):
            job=manager.create_job(str(source),owner_user_id=self.admin['id'])
        captured=json.loads(job['audit_item_ids'])
        self.assertEqual(len(captured),34)
        audit_config.save_config(audit_service.available_item_ids(),[],0)
        self.assertEqual(len(audit_service.paired_item_ids()),54)
        self.assertEqual(json.loads(self.db.get_job(job['id'])['audit_item_ids']),captured)

    def test_worker_uses_job_selection_even_after_settings_change(self):
        output=self.root/'result'
        self.db.upsert_system(system_id='s1',source_path='/source',display_name='s1',department='x',output_dir=str(output),owner_user_id=self.admin['id'])
        self.db.create_job({'id':'job','system_id':'s1','source_path':'/source','audit_item_ids':json.dumps(['FX-01']),'owner_user_id':self.admin['id']})
        parse=SimpleNamespace(analysis={'files':[]},failed_files=[],exit_code=0)
        with patch.object(worker,'STAGING_ROOT',self.root/'stage'), patch.object(worker,'append_event'), patch.object(worker,'preview_source',return_value={'recognized_count':0,'category_counts':{}}), patch.object(worker,'run_unit_parse',return_value=parse), patch.object(worker,'run_unit_audits',return_value={'item_count':0,'counts':{},'items':[]}) as run:
            self.assertEqual(worker.run_job('job',self.db.path),0)
        self.assertEqual(run.call_args.kwargs['item_ids'],['FX-01'])
        self.assertIsNone(run.call_args.kwargs.get('on_item_ready'))


if __name__=='__main__': unittest.main()
