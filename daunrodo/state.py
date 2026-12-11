# -*- coding: utf-8 -*-
"""本地持久化：设置 + 任务历史。"""
from __future__ import annotations

import json
import os
import threading
from typing import Any, Dict, List

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 默认放在项目下的 data/；设置 DAUNRODO_DATA 可以改到别的目录（便携版 / 调试用）
DATA_DIR = os.environ.get("DAUNRODO_DATA") or os.path.join(ROOT_DIR, "data")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
TASKS_FILE = os.path.join(DATA_DIR, "tasks.json")

DEFAULT_DOWNLOAD_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "daunrodo")

DEFAULT_SETTINGS: Dict[str, Any] = {
    "download_dir": DEFAULT_DOWNLOAD_DIR,
    "music_dir": "",
    "cookie": "",
    "netease_cookie": "",
    "concurrency": 2,
    "quality": 0,          # 0 = 最高可用
    "codec": "avc",        # avc 兼容性最好；hev 更小
    "music_level": "exhigh",
    "auto_merge": True,
    "keep_temp": False,
}

_lock = threading.RLock()


def _ensure_dir() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)


def _read_json(path: str, fallback: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return fallback


def _write_json(path: str, value: Any) -> None:
    _ensure_dir()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_settings() -> Dict[str, Any]:
    with _lock:
        data = dict(DEFAULT_SETTINGS)
        data.update(_read_json(SETTINGS_FILE, {}) or {})
        if not data.get("download_dir"):
            data["download_dir"] = DEFAULT_DOWNLOAD_DIR
        return data


def save_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
    with _lock:
        merged = load_settings()
        for k in DEFAULT_SETTINGS:
            if k in settings:
                merged[k] = settings[k]
        _write_json(SETTINGS_FILE, merged)
        return merged


def load_tasks() -> List[Dict[str, Any]]:
    with _lock:
        return _read_json(TASKS_FILE, []) or []


def save_tasks(tasks: List[Dict[str, Any]]) -> None:
    with _lock:
        _write_json(TASKS_FILE, tasks)
