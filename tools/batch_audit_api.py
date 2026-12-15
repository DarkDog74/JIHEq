"""顺序调用稽核API；后台运行、断点续跑、下载每个任务的JSON/HTML。

依赖：httpx。密码读取Windows当前账号的加密缓存或JIHE_PASSWORD，不默认询问密码。
示例：python 批量稽核.py --username report_demo --background
"""
from __future__ import annotations

import argparse
import ctypes
import codecs
from contextlib import contextmanager, nullcontext
from datetime import datetime
import getpass
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

DEFAULT_ROOT = r"E:\工作-创新院\2026\定级备案迎检\网管中心_20261207_185959"
TERMINAL = {"completed", "completed_with_errors", "failed", "cancelled"}


def linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


def credential_path(base_url, username):
    identity = json.dumps([base_url.rstrip("/"), username], ensure_ascii=False)
    folder = Path(os.environ.get("LOCALAPPDATA", str(Path.home()/"AppData/Local")))/"JIHEq/batch_credentials"
    return folder/(hashlib.sha256(identity.encode()).hexdigest()+".dpapi")


def protect_bytes(data, *, decrypt=False):
    """Windows DPAPI：当前Windows账号加密，不需要额外依赖或交互。"""
    if os.name != "nt":
        raise RuntimeError("加密凭据缓存仅支持Windows，其他平台请设置JIHE_PASSWORD")
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]
    source_buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel.LocalFree(target.pbData)


def save_password(base_url, username, password):
    data = json.dumps({"base_url": base_url.rstrip("/"), "username": username, "password": password}).encode()
    encrypted = protect_bytes(data)
    path = credential_path(base_url, username)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(encrypted)
    os.replace(temporary, path)


def cached_password(base_url, username):
    path = credential_path(base_url, username)
    if not path.is_file():
        return None
    data = json.loads(protect_bytes(path.read_bytes(), decrypt=True))
    if data.get("base_url") != base_url.rstrip("/") or data.get("username") != username:
        raise ValueError("加密凭据与当前服务或账号不一致")
    return data["password"]


def save_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def material_files(directory):
    files = []
    for current, dirs, names in os.walk(directory, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not linked(Path(current)/d))
        for name in sorted(names):
            p = Path(current)/name
            if name.startswith((".", "~$")) or name in {"Thumbs.db", "desktop.ini"} or p.is_symlink():
                continue
            if not p.resolve().is_relative_to(directory.resolve()):
                raise ValueError(f"材料路径越界：{p}")
            files.append(p)
    return files


def discover(root, depth):
    directories = [root]
    for _ in range(depth):
        directories = [child for parent in directories for child in sorted(parent.iterdir())
                       if child.is_dir() and not child.name.startswith(".")
                       and not linked(child)]
    return [d for d in directories if material_files(d)]


def fingerprint(directory):
    # 元数据快照用于续跑检查；不是文件内容真实性验证。
    rows = [(p.relative_to(directory).as_posix(), p.stat().st_size, p.stat().st_mtime_ns)
            for p in material_files(directory)]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


@contextmanager
def batch_lock(path):
    with path.open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0"); handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("同一输出目录已有批处理在运行，请勿重复启动") from error
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


class ApiError(RuntimeError):
    def __init__(self, status, detail):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status


class Api:
    def __init__(self, base, username, password):
        try:
            import httpx
        except ImportError:
            raise RuntimeError("缺少httpx，请使用项目.venv解释器，或执行 python -m pip install httpx") from None
        self.httpx = httpx
        self.base = base.rstrip("/")
        self.username, self.password = username, password
        self.client = httpx.Client(timeout=httpx.Timeout(180, connect=15), follow_redirects=False)
        self.csrf = ""

    def close(self):
        self.client.close()

    def login(self):
        response = self.client.post(self.base + "/api/auth/login", json={"username": self.username, "password": self.password})
        self.checked(response)
        self.csrf = response.json()["csrf_token"]

    @staticmethod
    def checked(response):
        if response.is_success:
            return response
        try:
            detail = response.json().get("detail", "接口请求失败")
        except ValueError:
            detail = "接口未返回JSON错误信息"
        raise ApiError(response.status_code, str(detail))

    def request(self, method, path, *, body_file=None, **kwargs):
        # GET、按同一路径覆盖上传可以重试；创建任务不可盲重试。
        retries = 3 if method == "GET" or body_file is not None else 1
        refreshed = False
        attempt = 0
        while True:
            try:
                headers = {"X-CSRF-Token": self.csrf}
                if body_file is not None:
                    headers.update({"Content-Type": "application/octet-stream", "Content-Length": str(body_file.stat().st_size)})
                with body_file.open("rb") if body_file is not None else nullcontext() as handle:
                    content = iter(lambda: handle.read(1024*1024), b"") if handle is not None else None
                    response = self.client.request(method, self.base + path, headers=headers, content=content, **kwargs)
                if response.status_code == 401 and not refreshed:
                    self.login(); refreshed = True
                    continue
                if response.status_code >= 500 and attempt + 1 < retries:
                    attempt += 1; time.sleep(attempt * 3)
                    continue
                return self.checked(response)
            except self.httpx.TransportError:
                attempt += 1
                if attempt >= retries:
                    raise
                time.sleep(attempt * 3)

    def json(self, method, path, **kwargs):
        return self.request(method, path, **kwargs).json()


def reconcile_submission(api, record):
    matches, offset = [], 0
    while True:
        page = api.json("GET", "/api/history", params={"limit": 100, "offset": offset})
        matches.extend(j for j in page["items"] if j.get("source_path") == record["server_source"])
        offset += len(page["items"])
        if offset >= page["total"] or not page["items"]:
            break
    if len(matches) == 1:
        return matches[0]["id"]
    raise RuntimeError("上次提交结果不确定，未重复创建任务。请在网页历史记录核对该上传目录，"
                       "并将确认的任务编号填入state.json对应记录的job_id后重跑；无任务时用新的输出目录重试。")


def write_totals(output, state):
    counts = {}
    for record in state["systems"].values():
        label = record.get("phase", "pending")
        counts[label] = counts.get(label, 0) + 1
    save_json(output/"batch_summary.json", {"updated_at": datetime.now().isoformat(), "counts": counts,
              "systems": list(state["systems"].values())})


def setup_logging(output):
    handlers = [logging.FileHandler(output/"batch.log", encoding="utf-8")]
    if os.environ.get("JIHE_BATCH_DETACHED") != "1":
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def follow_log(path, *, start=0, process=None):
    """只查看日志，不获取账号或启动稽核；Ctrl+C不影响后台进程。"""
    print("正在显示实时进度，按 Ctrl+C 退出查看，后台任务继续运行。", flush=True)
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    try:
        while not path.exists():
            if process is not None and process.poll() is not None:
                return process.returncode
            time.sleep(0.5)
        with path.open("rb") as handle:
            handle.seek(start)
            while True:
                chunk = handle.read(65536)
                if chunk:
                    print(decoder.decode(chunk).replace("\r\n", "\n"), end="", flush=True)
                    continue
                if process is not None and process.poll() is not None:
                    print(decoder.decode(handle.read(), final=True).replace("\r\n", "\n"), end="", flush=True)
                    return process.returncode
                if path.stat().st_size < handle.tell():
                    handle.seek(0)
                    decoder.reset()
                time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n已退出进度查看；没有取消后台稽核任务。", flush=True)
        return 0


def run_batch(args, api, directories):
    state_path = args.output/"state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if state["root"] != str(args.root) or state["base_url"] != args.base_url or state["username"] != args.username:
            raise ValueError("输出目录属于其他材料、服务或账号，请选择新的--output")
    else:
        state = {"root": str(args.root), "base_url": args.base_url, "username": args.username,
                 "batch_id": uuid.uuid4().hex[:12], "systems": {}}
    for directory in directories:
        key = directory.relative_to(args.root).as_posix()
        digest = fingerprint(directory)
        record = state["systems"].setdefault(key, {"system": key, "fingerprint": digest,
                     "phase": "pending", "uploaded": {}, "job_id": None})
        if record["fingerprint"] != digest:
            raise ValueError(f"续跑材料发生变化：{key}。请使用新的--output，避免混用旧结果")
    save_json(state_path, state)
    for system_index, directory in enumerate(directories, start=1):
        key = directory.relative_to(args.root).as_posix()
        record = state["systems"][key]
        logging.info("[系统 %s/%s] %s", system_index, len(directories), key)
        if record["phase"] in {"done", "failed", "cancelled"}:
            logging.info("跳过已结束系统 %s（%s）", key, record["phase"])
            continue
        local = args.output/"systems"/(hashlib.sha256(key.encode()).hexdigest()[:10]+"_"+directory.name[:40])
        local.mkdir(parents=True, exist_ok=True)
        record["local_output"] = str(local)
        try:
            if not record.get("server_source"):
                folder = record.setdefault("upload_folder", directory.name[:50]+"-batch-"+state["batch_id"]+hashlib.sha256(key.encode()).hexdigest()[:6])
                record["phase"] = "uploading"
                save_json(state_path, state)
                files = material_files(directory)
                for file_index, file in enumerate(files, start=1):
                    relative = file.relative_to(directory).as_posix()
                    if relative in record["uploaded"]:
                        continue
                    api.request("POST", "/api/systems/upload", body_file=file,
                                params={"folder": folder, "relative_path": relative})
                    record["uploaded"][relative] = file.stat().st_size
                    save_json(state_path, state)
                    logging.info("[上传 %s/%s %.1f%%] %s / %s", file_index, len(files), file_index/len(files)*100, key, relative)
                finish = api.json("POST", "/api/systems/upload/finish", json={"folder": folder})
                if fingerprint(directory) != record["fingerprint"]:
                    raise ValueError("上传过程中材料发生变化，请使用新输出目录重新运行")
                record["server_source"] = finish["source_path"]
                record["phase"] = "uploaded"
                save_json(state_path, state)
            if not record.get("job_id"):
                if record["phase"] == "submitting":
                    record["job_id"] = reconcile_submission(api, record)
                    save_json(state_path, state)
                else:
                    while True:
                        record["phase"] = "submitting"
                        save_json(state_path, state)
                        try:
                            record["job_id"] = api.json("POST", "/api/jobs", json={"source_path": record["server_source"]})["id"]
                            save_json(state_path, state)
                            break
                        except ApiError as error:
                            if error.status != 409:
                                raise
                            record["phase"] = "uploaded"
                            save_json(state_path, state)
                            logging.info("服务正忙，等待 %s", key)
                            time.sleep(args.poll)
            record["phase"] = "running"
            save_json(state_path, state)
            started, last_log, last_print = time.monotonic(), "", 0
            while True:
                job = api.json("GET", f"/api/jobs/{record['job_id']}")
                percent = max(0, min(1, float(job.get("progress") or 0))) * 100
                message = f"{job['status']} {job.get('stage','')} {percent:.1f}% {job.get('message','')}"
                if message != last_log or time.monotonic()-last_print >= 60:
                    logging.info("%s [%s] %s", key, record["job_id"], message)
                    last_log = message
                    last_print = time.monotonic()
                if job["status"] in TERMINAL:
                    break
                if args.max_wait and time.monotonic()-started > args.max_wait:
                    raise TimeoutError("等待超时；服务器任务继续运行，重跑同一命令可继续等待")
                time.sleep(args.poll)
            record["job_status"] = job["status"]
            save_json(local/"job.json", job)
            if job["status"] in {"failed", "cancelled"}:
                record["phase"] = job["status"]
                record["error"] = str(job.get("error") or job.get("message"))
            else:
                record["phase"] = "downloading"
                save_json(state_path, state)
                summary = api.json("GET", f"/api/jobs/{record['job_id']}/summary")
                save_json(local/"summary.json", summary)
                html = api.request("GET", f"/api/jobs/{record['job_id']}/report").content
                (local/"稽核报告.html").write_bytes(html)
                record["audit_counts"] = summary.get("audit", {}).get("counts", {})
                record["phase"] = "done"
                record.pop("error", None)
                logging.info("[报告已保存] %s → %s；结果数量 %s", key, local, record["audit_counts"])
        except KeyboardInterrupt:
            save_json(state_path, state)
            raise
        except Exception as error:
            # Keep submitting/running/downloading phase and job ID for safe resume.
            record["error"] = f"{type(error).__name__}: {error}"
            logging.error("系统 %s 未完成：%s", key, record["error"])
        save_json(state_path, state)
        write_totals(args.output, state)
        finished = sum(r["phase"] in {"done", "failed", "cancelled"} for r in state["systems"].values())
        logging.info("[批次进度] 已结束 %s/%s 个系统；当前 %s", finished, len(directories), record["phase"])
    write_totals(args.output, state)
    return 1 if any(r["phase"] != "done" for r in state["systems"].values()) else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(DEFAULT_ROOT))
    parser.add_argument("--base-url", default="http://127.0.0.1:8768/chuilei/jihe")
    parser.add_argument("--username", default="report_demo")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--depth", type=int, default=2, help="默认2：部门/系统；直接系统列表用1")
    parser.add_argument("--poll", type=float, default=10)
    parser.add_argument("--max-wait", type=float, default=0, help="每任务等待秒数，0为不限；超时不取消服务任务")
    parser.add_argument("--dry-run", action="store_true", help="只扫描，生成计划，不登录、不上传、不创建任务")
    parser.add_argument("--check", action="store_true", help="只检查登录和健康，不上传、不创建任务")
    parser.add_argument("--background", action="store_true", help="后台运行，可关闭终端，电脑须保持开机")
    parser.add_argument("--follow", action="store_true", help="查看实时日志；与--background一起使用则启动后台后查看")
    parser.add_argument("--save-credential", action="store_true", help="仅在需要更新Windows加密凭据时交互输入一次密码")
    args = parser.parse_args(argv)
    if args.depth < 0 or args.poll < 1 or args.max_wait < 0:
        parser.error("depth必须非负，poll至少1秒，max-wait非负")
    args.root = args.root.expanduser().resolve()
    if not args.root.is_dir():
        parser.error("材料根目录不存在")
    args.base_url = args.base_url.rstrip("/")
    args.output = (args.output or args.root.parent/("稽核批次_"+args.root.name)).expanduser().resolve()
    if args.output.is_relative_to(args.root):
        parser.error("输出目录不能放在材料根目录内")
    args.output.mkdir(parents=True, exist_ok=True)
    if args.follow and not args.background:
        return follow_log(args.output/"batch.log")
    if args.dry_run:
        directories = discover(args.root, args.depth)
        plan = [{"system": d.relative_to(args.root).as_posix(), "files": len(material_files(d))} for d in directories]
        save_json(args.output/"plan.json", plan)
        print(f"发现{len(plan)}个系统；扫描计划：{args.output/'plan.json'}")
        return 0
    if args.save_credential:
        if not sys.stdin.isatty():
            parser.error("更新加密凭据需要交互终端")
        password = getpass.getpass("新密码（仅此次输入，Windows加密保存）：")
        api = Api(args.base_url, args.username, password)
        try:
            api.login()
            save_password(args.base_url, args.username, password)
        finally:
            api.close()
        print("Windows当前账号的加密凭据已更新，今后启动无需输入密码")
        return 0
    try:
        password = os.environ.get("JIHE_PASSWORD") or cached_password(args.base_url, args.username)
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(f"无法读取加密凭据：{error}")
    if not password:
        parser.error("没有本机加密凭据，请用--save-credential配置一次，或设置JIHE_PASSWORD环境变量")
    if args.background:
        arguments = list(argv if argv is not None else sys.argv[1:])
        arguments = [value for value in arguments if value not in {"--background", "--follow"}]
        environment = os.environ.copy()
        environment.update(JIHE_PASSWORD=password, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", JIHE_BATCH_DETACHED="1")
        with (args.output/"batch.log").open("ab") as log:
            start_offset = log.tell()
            options = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "env": environment}
            if os.name == "nt":
                options["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                options["start_new_session"] = True
            child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *arguments], **options)
        save_json(args.output/"process.json", {"pid": child.pid, "started_at": datetime.now().isoformat()})
        print(f"后台进程PID={child.pid}\n日志：{args.output/'batch.log'}\n结果：{args.output}")
        if args.follow:
            return follow_log(args.output/"batch.log", start=start_offset, process=child)
        return 0
    setup_logging(args.output)
    api = Api(args.base_url, args.username, password)
    try:
        with batch_lock(args.output/"batch.lock"):
            api.login()
            health = api.json("GET", "/api/health")
            logging.info("连接成功，已启用%s个稽核项", health.get("audit_item_count"))
            if args.check:
                save_json(args.output/"connection_check.json", {"ok": True, "health": health})
                return 0
            directories = discover(args.root, args.depth)
            if not directories:
                raise ValueError("未发现有材料的系统，请检查--root及--depth")
            logging.info("批次开始：%s个系统", len(directories))
            code = run_batch(args, api, directories)
            logging.info("批次执行结束，退出码%s；详见batch_summary.json", code)
            return code
    except KeyboardInterrupt:
        logging.warning("脚本已停止；服务器已提交任务继续执行。再次运行同一命令可续跑")
        return 130
    except Exception as error:
        logging.error("批处理退出：%s: %s", type(error).__name__, error)
        print(f"批处理未完成：{error}；详见 {args.output/'batch.log'}", file=sys.stderr)
        return 1
    finally:
        api.close()


if __name__ == "__main__":
    raise SystemExit(main())
