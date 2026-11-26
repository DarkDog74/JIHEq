from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from core.path_config import soffice_candidates
from platform_app import job_manager
from platform_app.ai_service import AuditAIService
from platform_app.config import AISettings
from platform_app.llm_transport import consume_stream
from platform_app.model_http import post_json, post_stream


@contextlib.contextmanager
def model_server(mode):
    observed = threading.Event()
    stop = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                if mode == "done":
                    self.wfile.write(b'data: {"choices":[{"delta":{"content":"OK"}}]}\n\ndata: [DONE]\n\n')
                    self.wfile.flush()
                    observed.set()
                    stop.wait(3)  # Gateway leaves socket open after DONE.
                else:
                    while not stop.is_set():
                        self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
                        observed.set()
                        stop.wait(0.02)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:{}/chat".format(server.server_port), observed
    finally:
        stop.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class ModelDeadlineTests(unittest.TestCase):
    def test_rule_retries_share_one_budget(self):
        from core import model_client
        with patch.object(model_client.time, "monotonic", side_effect=[0, 0, 2, 3]), \
             patch.object(model_client.time, "sleep") as sleep, \
             patch.object(model_client, "_post_once", side_effect=model_client.ModelCallError("模型超时")) as post:
            with self.assertRaisesRegex(model_client.ModelCallError, "含重试总上限"):
                model_client._post({}, 3)
        self.assertEqual(post.call_count, 1)
        sleep.assert_called_once_with(1)

    def test_visual_calls_do_not_silently_raise_configured_timeout(self):
        from core.model_client import _effective_timeout
        self.assertEqual(_effective_timeout(65, 20000, has_images=True), 65)

    def test_done_does_not_wait_for_socket_eof(self):
        with model_server("done") as (url, observed):
            start = time.monotonic()
            response = post_stream(url, b"{}", {}, 1.5)
            self.assertLess(time.monotonic() - start, 1.5)
            self.assertTrue(observed.is_set())
            self.assertEqual(consume_stream(response.iter_lines())[0], "OK")

    def test_heartbeats_cannot_extend_total_deadline(self):
        with model_server("heartbeat") as (url, observed):
            start = time.monotonic()
            with self.assertRaises(httpx.ReadTimeout):
                post_stream(url, b"{}", {}, 0.8)
            self.assertTrue(observed.is_set())
            self.assertLess(time.monotonic() - start, 2)

    def test_non_streaming_drip_response_has_total_deadline(self):
        with model_server("heartbeat") as (url, observed):
            with self.assertRaises(httpx.ReadTimeout):
                post_json(url, json={}, headers={}, timeout=0.8)
            self.assertTrue(observed.is_set())

    def test_ai_timeout_is_persisted_as_failure(self):
        with model_server("heartbeat") as (url, _), tempfile.TemporaryDirectory() as directory:
            service = AuditAIService(AISettings(enabled=True, api_key="test-key", endpoint=url,
                                               model="zhanlu/deepseek-v4.1-flash", timeout_seconds=0.8))
            result = service.generate({"item_id": "DCZ-01", "item_dir": Path(directory),
                                       "normalized": {"status": "failed", "message": "缺材料"},
                                       "fields": {}, "rule_result": {"passed": False}})
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error_code"], "timeout")
            self.assertTrue((Path(directory) / "AI复述.json").is_file())

    def test_shared_parser_stops_at_done(self):
        def lines():
            yield 'data: {"choices":[{"delta":{"content":"OK"}}]}'
            yield ""
            yield "data: [DONE]"
            yield ""
            raise AssertionError("read past DONE")
        self.assertEqual(consume_stream(lines())[0], "OK")


class OfficeDiscoveryTests(unittest.TestCase):
    def test_windows_install_is_found_without_path_changes(self):
        from parser.word_header import _find_soffice
        from parser.filing_form_parser.office_source import resolve_libreoffice
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "LibreOffice/program/soffice.exe"
            executable.parent.mkdir(parents=True)
            executable.touch()
            with patch("core.path_config.sys.platform", "win32"), \
                 patch.dict(os.environ, {"ProgramFiles": directory, "LIBREOFFICE_PATH": "", "SOFFICE_PATH": ""}), \
                 patch("core.path_config.get_value", return_value=[]), \
                 patch("shutil.which", return_value=None):
                self.assertIn(executable, soffice_candidates())
                self.assertEqual(_find_soffice(), executable)
                self.assertEqual(resolve_libreoffice(), str(executable))

    def test_explicit_override_is_in_shared_candidates(self):
        with patch.dict(os.environ, {"LIBREOFFICE_PATH": str(Path("custom-office.exe").resolve())}):
            self.assertEqual(soffice_candidates()[0], Path("custom-office.exe").resolve())


class WorkerRecoveryTests(unittest.TestCase):
    def test_dead_worker_updates_job_without_http_error(self):
        manager = job_manager.JobManager.__new__(job_manager.JobManager)
        manager._processes = {}
        manager.db = Mock()
        job = {"id": "job", "status": "running", "pid": 99999999}
        with patch.object(job_manager, "_process_alive", return_value=False):
            manager._fail_if_worker_gone(job)
        self.assertEqual(manager.db.update_job.call_args.kwargs["status"], "failed")

    def test_cancel_uses_platform_termination_and_publishes_terminal_state(self):
        manager = job_manager.JobManager.__new__(job_manager.JobManager)
        manager._processes = {}
        manager.db = Mock()
        manager.db.get_job.return_value = {"id": "job", "status": "running", "pid": 123}
        with patch.object(job_manager, "_terminate_worker") as terminate, patch.object(job_manager, "append_event"):
            manager.cancel_job("job")
        terminate.assert_called_once_with(123, None)
        self.assertEqual(manager.db.update_job.call_args.kwargs["status"], "cancelled")

    @unittest.skipUnless(sys.platform == "win32", "Windows process APIs")
    def test_real_windows_worker_tree_is_terminated(self):
        script = "import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); print(p.pid,flush=True); time.sleep(60)"
        process = subprocess.Popen([sys.executable, "-u", "-c", script], stdout=subprocess.PIPE,
                                   text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        child_pid = int(process.stdout.readline().strip())
        try:
            self.assertTrue(job_manager._process_alive(process.pid))
            job_manager._terminate_worker(process.pid, process)
            process.wait(timeout=5)
            self.assertFalse(job_manager._process_alive(process.pid))
            self.assertFalse(job_manager._process_alive(child_pid))
        finally:
            if process.poll() is None:
                job_manager._terminate_worker(process.pid, process)
            process.stdout.close()

    @unittest.skipUnless(sys.platform == "win32", "Windows process APIs")
    def test_windows_probe_does_not_signal_running_process(self):
        self.assertTrue(job_manager._process_alive(os.getpid()))
        self.assertFalse(job_manager._process_alive(0x7fffffff))
