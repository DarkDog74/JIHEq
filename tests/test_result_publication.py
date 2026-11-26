import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from platform_app import worker, job_manager
from platform_app.database import Database


class ResultPublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.db=Database(self.root/'state/db.sqlite')
        self.final=self.root/'locked-existing'; self.final.mkdir()
        (self.final/'summary.json').write_text('{"old":true}',encoding='utf-8')
        self.db.upsert_system(system_id='sys',source_path=str(self.root/'source'),display_name='test',department='dept',output_dir=str(self.final))

    def job(self, ident='new', status='queued'):
        self.db.create_job({'id':ident,'system_id':'sys','source_path':str(self.root/'source')})
        self.db.update_job(ident,status=status)

    def test_worker_finishes_with_all_directory_renames_denied(self):
        self.job()
        parse=SimpleNamespace(analysis={'files':[]},failed_files=[],exit_code=0)
        def parse_files(source, dest, **kwargs):
            dest.mkdir(parents=True)
            (dest/'文件分析.json').write_text('{}',encoding='utf-8')
            return parse
        with patch.object(worker,'STAGING_ROOT',self.root/'stage'), patch.object(worker,'append_event'), patch.object(worker,'preview_source',return_value={'recognized_count':0,'category_counts':{}}), patch.object(worker,'run_unit_parse',side_effect=parse_files), patch.object(worker,'run_unit_audits',return_value={'item_count':0,'counts':{},'items':[]}), patch.object(Path,'rename',side_effect=PermissionError('WinError 5: directory locked')):
            self.assertEqual(worker.run_job('new',self.db.path),0)
        job=self.db.get_job('new'); result=Path(job['result_path'])
        self.assertEqual(job['status'],'completed')
        self.assertEqual(self.db.get_system('sys')['output_dir'],str(result.parent))
        self.assertTrue((result.parent/'parsed/文件分析.json').is_file())
        self.assertEqual(json.loads((self.final/'summary.json').read_text()),{'old':True})

    def test_cancelled_job_never_changes_latest_result(self):
        self.job(status='cancelled')
        with self.assertRaises(RuntimeError):
            self.db.publish_job_result('new',self.root/'result/summary.json',status='completed',message='done')
        self.assertEqual(self.db.get_system('sys')['output_dir'],str(self.final))

    def test_failed_recovery_requires_explicit_option(self):
        self.job(status='failed')
        result=self.root/'result/summary.json'
        with self.assertRaises(RuntimeError):
            self.db.publish_job_result('new',result,status='completed',message='done')
        self.db.publish_job_result('new',result,status='completed_with_errors',message='restored',recover_failed=True)
        self.assertEqual(self.db.get_job('new')['status'],'completed_with_errors')
        self.assertEqual(self.db.get_system('sys')['output_dir'],str(result.parent))

    def test_old_failed_job_cannot_replace_newer_completed_result(self):
        self.job('old',status='failed'); self.job('new',status='completed')
        with self.assertRaises(RuntimeError):
            self.db.publish_job_result('old',self.root/'result/summary.json',status='completed',message='done',recover_failed=True)
        self.assertEqual(self.db.get_system('sys')['output_dir'],str(self.final))

    def test_new_job_descriptor_retains_published_snapshot_pointer(self):
        preview={'source_path':str(self.root/'source')}
        with patch.object(job_manager,'preview_source',return_value=preview), patch.object(job_manager,'system_id_for',return_value='sys'):
            descriptor=job_manager.JobManager(self.db).describe_source(str(self.root/'source'))
        self.assertEqual(descriptor['output_dir'],str(self.final))
        self.assertTrue(descriptor['has_previous_result'])

    def test_completion_status_keeps_parse_and_rule_errors_visible(self):
        self.assertEqual(worker.completion_status({'parse':{'failed_file_count':1},'audit':{'items':[]}})[0],'completed_with_errors')
        self.assertEqual(worker.completion_status({'parse':{},'audit':{'items':[{'reason_code':'extraction_error'}]}})[0],'completed_with_errors')
        self.assertEqual(worker.completion_status({'parse':{},'audit':{'items':[{'reason_code':'missing_document'}]}})[0],'completed')

    def test_database_failure_rolls_back_both_latest_pointer_and_job_state(self):
        self.job()
        with self.db.connect() as db:
            db.execute("CREATE TRIGGER reject_result BEFORE UPDATE OF result_path ON jobs BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.publish_job_result('new',self.root/'result/summary.json',status='completed',message='done')
        self.assertEqual(self.db.get_system('sys')['output_dir'],str(self.final))
        self.assertEqual(self.db.get_job('new')['status'],'queued')


if __name__=='__main__': unittest.main()
