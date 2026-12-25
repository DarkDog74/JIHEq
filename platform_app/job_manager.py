from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from parsing_engine import preview_source

from .config import DATABASE_PATH, OUTPUT_ROOT, PROJECT_ROOT, STATE_ROOT, ensure_storage
from .database import Database
from .events import append_event, event_path


ACTIVE_STATUSES = {"queued", "running", "cancelling"}


def _windows() -> bool:
    return sys.platform == "win32"


def _process_alive(pid: int) -> bool:
    if _windows():
        # os.kill(pid, 0) is not a harmless POSIX-style probe on Windows.
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            code = ctypes.get_last_error()
            if code in (6, 87):
                return False
            if code == 5:
                return True  # Not entitled to inspect another process.
            raise ctypes.WinError(code)
        try:
            exit_code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                raise ctypes.WinError(ctypes.get_last_error())
            return exit_code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate_worker(pid: int, process: subprocess.Popen | None) -> None:
    if process is not None and process.poll() is not None:
        return
    if _windows():
        result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                                capture_output=True, timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode and _process_alive(pid):
            raise RuntimeError("无法终止任务工作进程")
    else:
        try:
            os.killpg(pid, signal.SIGTERM)
            if process is not None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(pid, signal.SIGKILL)
                    process.wait(timeout=5)
        except ProcessLookupError:
            pass


def system_id_for(source: Path, owner_user_id: str | None = None) -> str:
    return hashlib.sha256((f"{owner_user_id}:" + str(source.resolve()) if owner_user_id else str(source.resolve())).encode("utf-8")).hexdigest()[:12]


def safe_output_name(name: str, system_id: str) -> str:
    cleaned = re.sub(r"[^\w\-\u4e00-\u9fff]+", "-", name, flags=re.UNICODE).strip("-")
    return f"{cleaned[:72] or 'system'}-{system_id}"


class JobManager:
    def __init__(self, database: Database | None = None) -> None:
        ensure_storage()
        self.db = database or Database()
        self._processes: dict[str, subprocess.Popen[bytes]] = {}
        self._recover_stale_job()

    def _reap_process(self, job_id: str, process: subprocess.Popen[bytes]) -> None:
        process.wait()
        self._processes.pop(job_id, None)
        job = self.db.get_job(job_id)
        if job and job.get("status") in {"queued", "running"}:
            self.db.update_job(job_id, status="failed", stage="failed",
                               message="工作进程意外退出", error=f"worker exited with code {process.returncode}")

    def _forward_worker_output(
        self, job_id: str, process: subprocess.Popen[str], log_path: Path
    ) -> None:
        """把工作进程的输出同时写到日志文件和容器标准输出。

        文件仍然保留：docker 的日志会轮转、容器删了就没了，跑批记录需要留档。
        写文件失败不影响转发到标准输出，更不影响跑批本身。
        """
        stream = process.stdout
        if stream is None:
            return
        prefix = f"[worker {job_id[:8]}]"
        handle = None
        console_available = True
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            handle = log_path.open("a", encoding="utf-8")
        except OSError:
            handle = None
        try:
            for line in stream:
                if handle is not None:
                    try:
                        handle.write(line)
                        handle.flush()
                    except OSError:
                        handle.close()
                        handle = None
                if console_available:
                    try:
                        print(f"{prefix} {line.rstrip()}", flush=True)
                    except (UnicodeError, OSError, ValueError):
                        # Console encoding/closed pipes must never kill the reader:
                        # a full worker pipe would block auditing before HTTP timeouts.
                        # Keep draining and retain the complete UTF-8 worker log.
                        console_available = False
        finally:
            if handle is not None:
                handle.close()

    def _recover_stale_job(self) -> None:
        active = self.db.get_active_job()
        if not active:
            return
        pid = active.get("pid")
        if not pid:
            self.db.update_job(str(active["id"]), status="failed", stage="failed", message="服务重启前任务未启动完成", error="stale job")
            return
        if not _process_alive(int(pid)):
            self.db.update_job(str(active["id"]), status="failed", stage="failed", message="服务重启时发现任务已中断", error="worker process not running")

    def get_job(self, job_id: str) -> dict[str, object] | None:
        """读任务状态，顺带确认工作进程还活着。

        _recover_stale_job 只在服务启动时兜一次底。工作进程在服务运行期间自己
        崩掉（导入错误、被杀、内存不足）时，没有任何人会去更新任务状态，数据库
        里会一直停在 queued，前端就对着一个永远不动的 0% 无限轮询——看起来像
        「卡死」，实际是已经死了没人报丧。所以每次读状态都顺手探一下。
        """
        job = self.db.get_job(job_id)
        if job is None:
            return None
        return self._fail_if_worker_gone(job)

    def _fail_if_worker_gone(self, job: dict[str, object]) -> dict[str, object]:
        if str(job.get("status") or "") not in ACTIVE_STATUSES:
            return job
        job_id = str(job["id"])

        # 本进程起的任务，直接问 Popen 最准，也避开 PID 被复用的问题
        process = self._processes.get(job_id)
        if process is not None:
            if process.poll() is None:
                return job
            self._processes.pop(job_id, None)
            return self.db.update_job(
                job_id,
                status="failed",
                stage="failed",
                message="工作进程意外退出",
                error=f"worker exited with code {process.returncode}",
            )

        # 服务重启后接手的任务：进程对象没了，只能按 PID 探活
        pid = job.get("pid")
        if not pid:
            return job
        if not _process_alive(int(pid)):
            return self.db.update_job(
                job_id,
                status="failed",
                stage="failed",
                message="工作进程已不存在",
                error="worker process not running",
            )
        return job

    def describe_source(self, source_path: str, *, owner_user_id: str | None = None) -> dict[str, object]:
        preview = preview_source(Path(source_path))
        source = Path(str(preview["source_path"]))
        system_id = system_id_for(source, owner_user_id)
        output_root = OUTPUT_ROOT / "users" / owner_user_id if owner_user_id else OUTPUT_ROOT
        output_dir = output_root / safe_output_name(source.name, system_id)
        existing = self.db.get_system(system_id)
        if existing:
            output_dir = Path(str(existing["output_dir"]))
        return {
            **preview,
            "system_id": system_id,
            "output_dir": str(output_dir),
            "has_previous_result": bool(existing and (output_dir / "summary.json").is_file()),
        }

    def create_job(self, source_path: str, *, owner_user_id: str | None = None) -> dict[str, object]:
        from .audit_service import paired_item_ids
        from .rule_center import snapshot
        selected_items = snapshot(paired_item_ids())
        if not selected_items:
            raise ValueError("没有启用的稽核项")
        active = self.db.get_active_job()
        if active:
            raise RuntimeError("当前服务正在处理任务，请稍后重试")
        descriptor = self.describe_source(source_path, owner_user_id=owner_user_id)
        source = Path(str(descriptor["source_path"]))
        system_id = str(descriptor["system_id"])
        output_dir = Path(str(descriptor["output_dir"]))
        self.db.upsert_system(
            system_id=system_id,
            source_path=str(source),
            display_name=source.name,
            department=source.parent.name,
            output_dir=str(output_dir),
            owner_user_id=owner_user_id,
        )
        job_id = uuid.uuid4().hex
        events = event_path(job_id)
        events.parent.mkdir(parents=True, exist_ok=True)
        if events.exists():
            events.unlink()
        job = self.db.create_job(
            {
                "id": job_id,
                "owner_user_id": owner_user_id,
                "system_id": system_id,
                "source_path": str(source),
                "status": "queued",
                "stage": "queued",
                "progress": 0,
                "message": "等待工作进程启动",
                "audit_item_ids": json.dumps(selected_items),
            }
        )
        worker_log = STATE_ROOT / "jobs" / job_id / "worker.log"
        command = [
            sys.executable,
            "-m",
            "platform_app.worker",
            "--job-id",
            job_id,
            "--database",
            str(self.db.path),
        ]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(PROJECT_ROOT)
        environment["PYTHONUNBUFFERED"] = "1"
        # Match the UTF-8 pipe decoder on Windows as well as POSIX.
        environment["PYTHONIOENCODING"] = "utf-8:replace"
        try:
            process = subprocess.Popen(
                command,
                cwd=PROJECT_ROOT,
                # 用管道接出来再转写，而不是直接重定向到文件：只写文件的话
                # docker logs 里什么都看不到，排查时得先知道文件路径在哪，
                # 「任务是不是卡住了」「模型请求发出去没有」本该一眼看出来。
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=not _windows(),
                creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if _windows() else 0,
                env=environment,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except Exception:
            self.db.update_job(job_id, status="failed", stage="failed", message="无法启动工作进程")
            raise
        self._processes[job_id] = process
        threading.Thread(
            target=self._forward_worker_output,
            args=(job_id, process, worker_log),
            name=f"audit-worker-log-{job_id[:8]}",
            daemon=True,
        ).start()
        threading.Thread(
            target=self._reap_process,
            args=(job_id, process),
            name=f"audit-worker-{job_id[:8]}",
            daemon=True,
        ).start()
        job = self.db.update_job(job_id, pid=process.pid, message="工作进程已启动")
        append_event(job_id, {"type": "queued", "stage": "queued", "message": "任务已创建"})
        return job

    def cancel_job(self, job_id: str) -> dict[str, object]:
        job = self.db.get_job(job_id)
        if job is None:
            raise KeyError(f"任务不存在：{job_id}")
        if str(job.get("status")) not in ACTIVE_STATUSES:
            return job
        self.db.update_job(job_id, status="cancelling", message="正在取消任务")
        pid = job.get("pid")
        if pid:
            _terminate_worker(int(pid), self._processes.get(job_id))
        append_event(job_id, {"type": "job_cancelled", "stage": "cancelled", "message": "任务已取消，上一次有效结果保持不变"})
        return self.db.update_job(job_id, status="cancelled", stage="cancelled", message="任务已取消", error=None)
