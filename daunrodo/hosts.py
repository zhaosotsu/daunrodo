# -*- coding: utf-8 -*-
"""给面板配一个好记的本地域名：daunrodo.local -> 127.0.0.1。

Windows 改 hosts 需要管理员权限，所以这里只在缺少记录时弹一次 UAC；
用户拒绝也没关系，面板会退回 http://127.0.0.1:端口。
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys

HOST_NAME = "daunrodo.local"
HOST_IP = "127.0.0.1"
HOSTS_PATH = os.path.join(
    os.environ.get("SystemRoot", r"C:\Windows"), "System32", "drivers", "etc", "hosts"
)

_NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def has_entry(name: str = HOST_NAME) -> bool:
    try:
        with open(HOSTS_PATH, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) >= 2 and parts[0].startswith("127.") and name in parts[1:]:
                    return True
    except OSError:
        pass
    return False


def resolves(name: str = HOST_NAME) -> bool:
    try:
        infos = socket.getaddrinfo(name, None)
        return any(i[4][0] in ("127.0.0.1", "::1") for i in infos)
    except OSError:
        return False


_PsScript = r"""
$path = '{hosts}'
$line = '{ip} {name}'
$text = Get-Content -Path $path -Raw -ErrorAction SilentlyContinue
if ($text -match '(?im)^\s*127\.\d+\.\d+\.\d+\s+{name_esc}\s*$') {{
    exit 0
}}
try {{
    $content = "`r`n# daunrodo - local download panel`r`n$line`r`n"
    Add-Content -Path $path -Value $content -Encoding ASCII -ErrorAction Stop
    exit 0
}} catch {{
    exit 1
}}
"""


def ensure(interactive: bool = True, verbose: bool = True) -> bool:
    """确保 hosts 里有记录，返回最终是否可用。"""
    if has_entry():
        if verbose:
            print(f"[hosts] {HOST_NAME} 已配置")
        return True
    if not sys.platform.startswith("win"):
        return False
    if verbose:
        print(f"[hosts] 需要管理员权限写入 hosts（{HOST_NAME} -> {HOST_IP}）")
    script = _PsScript.format(hosts=HOSTS_PATH, ip=HOST_IP, name=HOST_NAME, name_esc=HOST_NAME.replace(".", r"\."))
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tmp = os.path.join(base_dir, "data", "hosts-fix.ps1")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    try:
        with open(tmp, "w", encoding="utf-8-sig") as f:
            f.write(script)
        subprocess.run(
            [
                "powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                f"Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
                f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','{tmp}'",
            ],
            timeout=120,
            **_NO_WINDOW,
        )
    except Exception as exc:
        if verbose:
            print(f"[hosts] 写入失败：{exc}")
        return False
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    try:
        subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=20, **_NO_WINDOW)
    except Exception:
        pass
    ok = has_entry() or resolves()
    if verbose:
        print(f"[hosts] {'已配置' if ok else '未配置（可使用 127.0.0.1 访问）'}")
    return ok


def main() -> int:
    if "--check" in sys.argv:
        return 0 if (has_entry() or resolves()) else 1
    return 0 if ensure() else 1


if __name__ == "__main__":
    sys.exit(main())
