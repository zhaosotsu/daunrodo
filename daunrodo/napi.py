# -*- coding: utf-8 -*-
"""拉起 / 复用本地 NeteaseCloudMusicApi（Node 服务）。"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Optional

import requests

from . import state

VENDOR_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "vendor",
    "NeteaseCloudMusicApi",
)
LOG_PATH = os.path.join(state.DATA_DIR, "netease-api.log")

_NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


class NapiServer:
    def __init__(self, port: int = 3000):
        self.port = port
        self.proc: Optional[subprocess.Popen] = None
        self.error = ""
        self._lock = threading.Lock()
        self._starting = False

    # ------------------------------------------------------------ 状态
    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @staticmethod
    def node_exe() -> Optional[str]:
        return shutil.which("node") or shutil.which("node.exe")

    def installed(self) -> bool:
        return os.path.isfile(os.path.join(VENDOR_DIR, "app.js")) and os.path.isdir(
            os.path.join(VENDOR_DIR, "node_modules")
        )

    def alive(self) -> bool:
        try:
            r = requests.get(
                self.base + "/search",
                params={"keywords": "test", "limit": 1, "type": 1},
                timeout=2.5,
            )
            return r.status_code == 200 and "code" in r.text
        except Exception:
            return False

    def status(self) -> dict:
        return {
            "available": self.alive(),
            "port": self.port,
            "installed": self.installed(),
            "node": bool(self.node_exe()),
            "starting": self._starting,
            "error": self.error,
        }

    # ------------------------------------------------------------ 启停
    def ensure(self, wait: float = 25.0) -> bool:
        with self._lock:
            if self.alive():
                self.error = ""
                return True
            if not self.node_exe():
                self.error = "没有找到 Node.js，音乐功能不可用"
                return False
            if not self.installed():
                self.error = "音乐接口依赖没装：先运行 启动面板.bat（会自动 npm install）"
                return False
            if self.proc and self.proc.poll() is None:
                self._starting = True
            else:
                self._spawn()
            self._starting = True
        deadline = time.time() + wait
        while time.time() < deadline:
            if self.alive():
                self._starting = False
                self.error = ""
                return True
            time.sleep(0.6)
        self._starting = False
        if not self.error:
            self.error = "音乐接口启动超时，看看 data/netease-api.log"
        return False

    def _spawn(self) -> None:
        if not _port_free(self.port):
            for p in range(self.port + 1, self.port + 12):
                if _port_free(p):
                    self.port = p
                    break
        os.makedirs(state.DATA_DIR, exist_ok=True)
        env = os.environ.copy()
        env["PORT"] = str(self.port)
        env["NODE_ENV"] = "production"
        try:
            log = open(LOG_PATH, "ab")
            self.proc = subprocess.Popen(
                [self.node_exe(), "app.js"],
                cwd=VENDOR_DIR,
                env=env,
                stdout=log,
                stderr=log,
                stdin=subprocess.DEVNULL,
                **_NO_WINDOW,
            )
        except Exception as exc:
            self.error = f"音乐接口启动失败：{exc}"

    def stop(self) -> None:
        proc = self.proc
        self.proc = None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


napi = NapiServer()
