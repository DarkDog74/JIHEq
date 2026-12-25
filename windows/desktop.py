"""Local-only Windows entry point. Keep state outside the versioned runtime."""
import getpass
from datetime import datetime
import os
from pathlib import Path
import socket
import sys
import threading
import time
import urllib.request
import webbrowser


def setup():
    from platform_app.auth import hash_password
    from platform_app.database import Database
    db = Database()
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return
    print("首次使用，请为本机管理员 admin 设置密码。输入时不显示字符。", flush=True)
    read = getpass.getpass if sys.stdin.isatty() else input
    while True:
        password = read("请输入密码（12 至 256 个字符）：")
        if password != read("请再次输入密码："):
            print("两次密码不一致，请重试。")
            continue
        try:
            db.create_user("admin", hash_password(password), "admin")
            return
        except ValueError as error:
            print(error)


def open_when_ready(url):
    for _ in range(60):
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except OSError:
            pass
        time.sleep(0.5)


def main():
    import uvicorn
    root = Path(os.environ["JIHE_HOME"])
    data = root / "data"
    port = int(os.environ.get("JIHE_PORT", "8770"))
    origin = f"http://127.0.0.1:{port}"
    prefix = "/chuilei/jihe"
    os.environ.update(AUDIT_PLATFORM_OUTPUT=str(data / "单系统"), AUDIT_UPLOAD_ROOT=str(data / "上传"),
                      AUDIT_URL_PREFIX=prefix, AUDIT_PUBLIC_ORIGIN=origin, AUDIT_COOKIE_SECURE="false",
                      AUDIT_PARSER_PYTHON=sys.executable)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))
        setup()
        with (root / "logs" / "startup.log").open("a", encoding="utf-8") as log:
            print(datetime.now().isoformat(timespec="seconds"), origin, file=log)
        url = origin + prefix + "/"
        print(f"定级备案工作台 {url}\n数据目录 {data}\n运行期间请保留此窗口，按 Ctrl+C 退出。", flush=True)
        if "--no-browser" not in sys.argv:
            threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
        config = uvicorn.Config("platform_app.api:app", host="127.0.0.1", port=port, access_log=False)
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    main()
