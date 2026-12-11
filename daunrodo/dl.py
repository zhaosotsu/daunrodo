# -*- coding: utf-8 -*-
"""流下载 + FFmpeg 合并。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from typing import Callable, Dict, Optional

import requests

CHUNK = 1024 * 256
Progress = Callable[[int, int], None]


class Cancelled(Exception):
    pass


def find_ffmpeg() -> Optional[str]:
    env = os.environ.get("FFMPEG_PATH")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("ffmpeg")
    if found:
        return found
    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe"),
        r"C:\ffmpeg\bin\ffmpeg.exe",
        os.path.expandvars(r"%ProgramFiles%\ffmpeg\bin\ffmpeg.exe"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def _no_window() -> Dict[str, int]:
    if sys.platform == "win32":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def order_urls(urls) -> list:
    """按 CDN 稳定性排序：upos 镜像最快，mcdn 边缘节点经常很慢。"""
    urls = [u for u in (urls or []) if u]

    def score(u: str) -> int:
        host = u.split("//", 1)[-1].split("/", 1)[0].lower()
        if "upos" in host:
            return 0
        if "mcdn" in host:
            return 3
        if "edge" in host or "hd" in host:
            return 2
        return 1

    return sorted(urls, key=score)


def download_stream(
    session: requests.Session,
    urls,
    dest: str,
    on_progress: Optional[Progress] = None,
    cancel: Optional[object] = None,
    max_retries: int = 3,
) -> int:
    """下载单个流到 dest，支持断点续传与多备用地址。返回字节数。"""
    if isinstance(urls, str):
        urls = [urls]
    urls = order_urls(urls)
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)

    last_error: Optional[Exception] = None
    for url in urls:
        for attempt in range(max_retries):
            if cancel is not None and getattr(cancel, "is_set", lambda: False)():
                raise Cancelled()
            try:
                done = os.path.getsize(dest) if os.path.exists(dest) else 0
                headers = {"Range": f"bytes={done}-"} if done else {}
                with session.get(url, headers=headers, stream=True, timeout=(15, 60)) as r:
                    if r.status_code not in (200, 206):
                        raise RuntimeError(f"HTTP {r.status_code}")
                    if r.status_code == 200 and done:
                        done = 0  # 服务端不支持续传，重下
                    total = done
                    if "Content-Length" in r.headers:
                        total = done + int(r.headers["Content-Length"])
                    elif "Content-Range" in r.headers:
                        total = int(r.headers["Content-Range"].split("/")[-1])
                    mode = "ab" if done else "wb"
                    with open(dest, mode) as f:
                        for chunk in r.iter_content(CHUNK):
                            if cancel is not None and getattr(cancel, "is_set", lambda: False)():
                                raise Cancelled()
                            if not chunk:
                                continue
                            f.write(chunk)
                            done += len(chunk)
                            if on_progress:
                                on_progress(done, total)
                    if total and done < total:
                        raise RuntimeError(f"下载不完整 {done}/{total}")
                    return done
            except Cancelled:
                raise
            except Exception as exc:  # 网络抖动 → 退避重试 / 换备用地址
                last_error = exc
                time.sleep(min(2 ** attempt, 6))
    raise RuntimeError(f"下载失败：{last_error}")


def merge_to_mp4(
    ffmpeg: str, video: str, audio: Optional[str], out: str, timeout: int = 1800
) -> None:
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin"]
    cmd += ["-i", video]
    if audio:
        cmd += ["-i", audio]
    cmd += ["-map", "0:v:0"]
    if audio:
        cmd += ["-map", "1:a:0"]
    cmd += ["-c", "copy"]
    if not audio:
        cmd += ["-an"]
    cmd += ["-movflags", "+faststart", out]
    proc = subprocess.run(
        cmd, capture_output=True, timeout=timeout, **_no_window()
    )
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", "ignore").strip()
        raise RuntimeError(f"FFmpeg 合并失败：{err[-400:] or proc.returncode}")


def concat_mp4(ffmpeg: str, parts: list, out: str, workdir: str, timeout: int = 1800) -> None:
    """把多段 MP4（B 站 html5 平台长视频会切段）无损拼接成一个文件。"""
    list_file = os.path.join(workdir, "concat.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for p in parts:
            f.write("file '%s'\n" % p.replace("'", "'\\''"))
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-f", "concat", "-safe", "0", "-i", list_file,
        "-c", "copy", "-movflags", "+faststart", out,
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout, **_no_window())
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", "ignore").strip()
        raise RuntimeError(f"FFmpeg 拼接失败：{err[-400:] or proc.returncode}")


def convert_audio(ffmpeg: str, src: str, out: str, bitrate: str = "320k", timeout: int = 1800) -> None:
    """把音频流转成 MP3。"""
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", bitrate,
        "-id3v2_version", "3", out,
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout, **_no_window())
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", "ignore").strip()
        raise RuntimeError(f"FFmpeg 转码失败：{err[-400:] or proc.returncode}")


def ffmpeg_version(ffmpeg: str) -> str:
    try:
        proc = subprocess.run(
            [ffmpeg, "-version"], capture_output=True, timeout=20, **_no_window()
        )
        return (proc.stdout or b"").decode("utf-8", "ignore").splitlines()[0]
    except Exception:
        return ""
