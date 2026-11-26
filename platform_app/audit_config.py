"""Persistent, global audit selection. Applied to new platform jobs only."""
import json
import os
import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from .config import STATE_ROOT

CONFIG_PATH = STATE_ROOT / "audit_items.json"
LOCK = threading.Lock()


class ConfigConflict(ValueError):
    pass


@contextmanager
def _write_lock():
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Serialize revisions across server processes sharing the same output volume.
    with LOCK, closing(sqlite3.connect(CONFIG_PATH.parent / "platform.db", timeout=30)) as database:
        database.execute("BEGIN IMMEDIATE")
        try:
            yield
        finally:
            database.rollback()


def read_config(available: list[str]) -> dict:
    if CONFIG_PATH.is_file():
        payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("disabled_ids"), list):
            raise ValueError("稽核项配置文件格式错误")
        disabled = payload["disabled_ids"]
        revision = int(payload.get("revision", 0))
    else:
        disabled = [x for x in available if x.startswith("FX-") or x == "FHX-05"]
        revision = 0
    return {"disabled_ids": sorted(set(disabled) & set(available)), "revision": revision}


def enabled_ids(available: list[str]) -> list[str]:
    disabled = set(read_config(available)["disabled_ids"])
    return [x for x in available if x not in disabled]


def save_config(available: list[str], disabled_ids: list[str], revision: int) -> dict:
    unknown = set(disabled_ids) - set(available)
    if unknown:
        raise ValueError("未知或不可配置的稽核项：" + ", ".join(sorted(unknown)))
    if set(available) <= set(disabled_ids):
        raise ValueError("至少保留一个启用的稽核项")
    with _write_lock():
        current = read_config(available)
        if current["revision"] != revision:
            raise ConfigConflict("配置已被其他管理员更新，请刷新后重试")
        payload = {"disabled_ids": sorted(set(disabled_ids)), "revision": revision + 1}
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp = CONFIG_PATH.with_name(CONFIG_PATH.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temp.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, CONFIG_PATH)
        finally:
            temp.unlink(missing_ok=True)
        return payload
