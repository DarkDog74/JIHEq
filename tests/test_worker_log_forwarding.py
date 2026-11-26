import io
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from platform_app.job_manager import JobManager


class WorkerLogForwardingTests(unittest.TestCase):
    def test_legacy_console_encoding_does_not_abandon_worker_pipe(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'worker.log'
            console = io.TextIOWrapper(io.BytesIO(), encoding='gbk', errors='strict')
            child = SimpleNamespace(stdout=io.StringIO('replacement: \ufffd\nnext item\n'))
            manager = object.__new__(JobManager)
            with patch('sys.stdout', console):
                manager._forward_worker_output('synthetic-job', child, output)
            self.assertEqual(output.read_text(encoding='utf-8'), 'replacement: \ufffd\nnext item\n')
            console.close()

    def test_closed_console_still_drains_large_real_child_output(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'worker.log'
            console = io.StringIO()
            console.close()
            child = subprocess.Popen([sys.executable, '-u', '-c',
                "import sys;sys.stdout.write(('x'*2000+'\\n')*256);sys.stdout.write('finished\\n')"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
            manager = object.__new__(JobManager)
            errors = []
            def forward():
                try:
                    manager._forward_worker_output('synthetic-job', child, output)
                except Exception as error:
                    errors.append(error)
            try:
                with patch('sys.stdout', console):
                    reader = threading.Thread(target=forward, daemon=True)
                    reader.start()
                    child.wait(timeout=8)
                    reader.join(timeout=2)
                self.assertFalse(errors, errors)
                self.assertFalse(reader.is_alive())
                self.assertTrue(output.read_text(encoding='utf-8').endswith('finished\n'))
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()
                child.stdout.close()


if __name__ == '__main__':
    unittest.main()
