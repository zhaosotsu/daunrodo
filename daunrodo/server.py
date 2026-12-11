# -*- coding: utf-8 -*-
"""本地 HTTP 服务：静态页面 + JSON API。"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlparse

import requests

from . import api, dl, hosts, music, state, xhs
from .manager import Manager
from .napi import napi

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "web")
VERSION = "2.0.0"
APP_NAME = "daunrodo"

manager = Manager()
xhs_client = xhs.XhsClient()

_pick_lock = threading.Lock()

# 启动后填好，设置面板用它展示实际访问地址
SERVER_INFO: Dict[str, Any] = {"host": "127.0.0.1", "port": 8080, "named": False}


def disk_info(path: Optional[str]) -> Dict[str, Any]:
    """返回目录所在磁盘的可用 / 总空间（取不到就返回空结构）。"""
    target = os.path.abspath(os.path.expandvars(path or "")) if path else ""
    if not target:
        return {}
    try:
        usage = shutil.disk_usage(target)
        return {"path": target, "free": usage.free, "total": usage.total}
    except Exception:
        return {"path": target, "free": 0, "total": 0, "error": "无法读取磁盘空间"}





def json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = APP_NAME + "/" + VERSION
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------ 基础
    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8",
              extra: Dict[str, str] = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: Any, code: int = 200) -> None:
        self._send(code, json_bytes(obj))

    def _error(self, message: str, code: int = 400) -> None:
        self._json({"ok": False, "error": message}, code)

    def _body(self) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    # ------------------------------------------------------------ 路由
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/"):
            try:
                self._api_get(path, parse_qs(parsed.query))
            except Exception as exc:
                self._error(f"内部错误：{exc}", 500)
            return
        self._static(path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if not self._same_origin():
            self._error("拒绝跨站请求", 403)
            return
        try:
            self._api_post(parsed.path, self._body())
        except Exception as exc:
            self._error(f"内部错误：{exc}", 500)

    def _same_origin(self) -> bool:
        """只接受本面板自己发出的请求，防止别的网页偷偷调用本地接口。"""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host") or ""
        return origin in (f"http://{host}", f"https://{host}")

    # ------------------------------------------------------------ 静态文件
    def _static(self, path: str) -> None:
        if path in ("/", ""):
            path = "/index.html"
        rel = unquote(path.lstrip("/"))
        target = os.path.abspath(os.path.join(WEB_DIR, rel))
        if not target.startswith(os.path.abspath(WEB_DIR)) or not os.path.isfile(target):
            self._send(404, b"Not Found", "text/plain; charset=utf-8")
            return
        ctype = mimetypes.guess_type(target)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(target, "rb") as f:
            body = f.read()
        self._send(200, body, ctype)

    # ------------------------------------------------------------ GET API
    def _api_get(self, path: str, query: Dict[str, List[str]]) -> None:
        if path == "/api/status":
            self._json(self._status())
        elif path == "/api/tasks":
            self._json(manager.snapshot())
        elif path == "/api/music/search":
            self._music_search(query.get("q", [""])[0], int(query.get("limit", ["30"])[0]))
        elif path == "/api/music/status":
            self._json({"ok": True, "music": self._music_status()})
        elif path == "/api/xhs/status":
            self._json({"ok": True, "xhs": xhs_client.status()})
        elif path == "/api/cover":
            self._cover(query.get("url", [""])[0])
        else:
            self._error("未知接口", 404)

    def _music_status(self) -> Dict[str, Any]:
        st = napi.status()
        st["level"] = state.load_settings().get("music_level") or "exhigh"
        return st

    def _music_client(self) -> music.MusicClient:
        settings = state.load_settings()
        return music.MusicClient(napi.base, settings.get("netease_cookie", ""))

    def _music_search(self, q: str, limit: int = 30) -> None:
        q = (q or "").strip()
        if not q:
            self._error("请输入歌名或歌手")
            return
        if not napi.alive() and not napi.ensure(wait=20):
            self._error(napi.error or "音乐接口未就绪")
            return
        try:
            songs = self._music_client().search(q, limit=max(1, min(limit, 50)))
        except music.MusicError as exc:
            self._error(str(exc))
            return
        self._json({"ok": True, "songs": songs})

    def _status(self) -> Dict[str, Any]:
        settings = state.load_settings()
        login = {"logged_in": False, "uname": "", "vip": False, "level": 0}
        if str(settings.get("cookie") or "").strip():
            try:
                login = api.check_login(api.new_session(settings["cookie"]))
            except Exception:
                login = {"logged_in": False, "uname": "", "vip": False, "level": 0,
                         "error": "Cookie 无效或网络异常"}
        snap = manager.snapshot()
        download_dir = settings.get("download_dir") or state.DEFAULT_DOWNLOAD_DIR
        return {
            "ok": True,
            "name": APP_NAME,
            "version": VERSION,
            "ffmpeg": manager.ffmpeg or "",
            "ffmpeg_version": dl.ffmpeg_version(manager.ffmpeg) if manager.ffmpeg else "",
            "download_dir": download_dir,
            "default_dir": state.DEFAULT_DOWNLOAD_DIR,
            "disk": disk_info(download_dir),
            "music_disk": disk_info(settings.get("music_dir") or download_dir),
            "cookie": "",
            "cookie_len": len(str(settings.get("cookie") or "")),
            "concurrency": settings.get("concurrency"),
            "quality": settings.get("quality"),
            "codec": settings.get("codec"),
            "keep_temp": settings.get("keep_temp"),
            "music_level": settings.get("music_level") or "exhigh",
            "cookie_set": bool(str(settings.get("cookie") or "").strip()),
            "login": login,
            "music": self._music_status(),
            "xhs": xhs_client.status(),
            "music_dir": settings.get("music_dir") or "",
            "netease_cookie_set": bool(str(settings.get("netease_cookie") or "").strip()),
            "stats": snap["stats"],
            "daemon": dict(SERVER_INFO),
            "data_dir": state.DATA_DIR,
            "python": sys.version.split()[0],
            "platform": sys.platform,
        }

    def _cover(self, url: str) -> None:
        host = urlparse(url).hostname or ""
        if not url.startswith("http") or not host.endswith(
            (".hdslb.com", ".bilibili.com", ".bilivideo.com", ".126.net", ".163.com")
        ):
            self._send(404, b"", "image/png")
            return
        try:
            r = requests.get(
                url,
                headers={"User-Agent": api.UA, "Referer": "https://www.bilibili.com/"},
                timeout=20,
            )
            if r.status_code != 200:
                raise RuntimeError(str(r.status_code))
            ctype = r.headers.get("Content-Type") or "image/jpeg"
            self._send(200, r.content, ctype)
        except Exception:
            self._send(404, b"", "image/png")

    # ------------------------------------------------------------ POST API
    def _api_post(self, path: str, body: Dict[str, Any]) -> None:
        if path == "/api/parse":
            self._parse(body)
        elif path == "/api/music/parse":
            self._music_parse(body)
        elif path == "/api/music/tasks":
            self._music_tasks(body)
        elif path == "/api/xhs/parse":
            self._xhs_parse(body)
        elif path == "/api/xhs/tasks":
            self._xhs_tasks(body)
        elif path == "/api/xhs/login":
            ok = xhs_client.start_login()
            self._json({"ok": True, "started": ok, "xhs": xhs_client.status()})
        elif path == "/api/xhs/logout":
            xhs_client.logout()
            self._json({"ok": True, "xhs": xhs_client.status()})
        elif path == "/api/tasks":
            self._create_tasks(body)
        elif path == "/api/settings":
            self._settings(body)
        elif path == "/api/settings/reset":
            self._settings_reset(body)
        elif path == "/api/cookie":
            self._cookie_test(body)
        elif path == "/api/open-folder":
            self._open_folder(body)
        elif path == "/api/pick-folder":
            self._pick_folder()
        elif re.fullmatch(r"/api/tasks/[0-9a-f]+/(cancel|retry|delete|reveal)", path):
            tid, action = path.split("/")[3:]
            self._task_action(tid, action)
        elif path == "/api/tasks/clear-finished":
            self._json({"ok": True, "removed": manager.clear_finished()})
        else:
            self._error("未知接口", 404)

    def _parse(self, body: Dict[str, Any]) -> None:
        urls = body.get("urls") or ([body["url"]] if body.get("url") else [])
        urls = [str(u).strip() for u in urls if str(u).strip()][:20]
        if not urls:
            self._error("请先粘贴视频链接")
            return
        settings = state.load_settings()
        session = api.new_session(settings.get("cookie", ""))
        items = []
        for url in urls:
            try:
                vid = api.parse_input(url)
                info = api.get_video_info(session, vid)
                page = vid.get("page")
                items.append({"ok": True, "url": url, "info": info, "page": page or 1})
            except api.BiliError as exc:
                items.append({"ok": False, "url": url, "error": str(exc)})
            except Exception as exc:
                items.append({"ok": False, "url": url, "error": f"解析失败：{exc}"})
        self._json({"ok": True, "items": items})

    def _create_tasks(self, body: Dict[str, Any]) -> None:
        entries = body.get("items") or []
        if not isinstance(entries, list) or not entries:
            self._error("没有可下载的内容")
            return
        settings = state.load_settings()
        session = api.new_session(settings.get("cookie", ""))
        payload = []
        for entry in entries[:50]:
            bvid = entry.get("bvid")
            pages = entry.get("pages") or [1]
            quality = int(entry.get("quality") or 0)
            codec = entry.get("codec") or settings.get("codec") or "avc"
            try:
                idxs = sorted({int(p) for p in pages if str(p).isdigit()})
            except Exception:
                idxs = [1]
            if not bvid or not idxs:
                continue
            try:
                info = api.get_video_info(session, {"bvid": bvid})
            except Exception:
                continue
            page_map = {p["index"]: p for p in info.get("pages") or []}
            mode = "audio" if entry.get("mode") == "audio" else "video"
            audio_format = entry.get("audio_format") or "m4a"
            if audio_format not in ("m4a", "mp3_320", "mp3_192"):
                audio_format = "m4a"
            for idx in idxs[:60]:
                page = page_map.get(idx)
                if not page:
                    continue
                payload.append(
                    {
                        "bvid": bvid,
                        "page": idx,
                        "pages_total": len(page_map),
                        "title": info["title"],
                        "part_title": page["title"] if len(page_map) > 1 else "",
                        "cover": info.get("cover", ""),
                        "owner": info.get("owner", ""),
                        "duration": page.get("duration") or info.get("duration") or 0,
                        "quality": quality,
                        "codec": codec,
                        "mode": mode,
                        "audio_format": audio_format,
                    }
                )
        if not payload:
            self._error("没有可下载的内容")
            return
        created = manager.add_many(payload)
        self._json({"ok": True, "created": created})

    def _music_parse(self, body: Dict[str, Any]) -> None:
        text = str(body.get("text") or "").strip()
        if not text:
            self._error("请输入歌名、歌手或网易云链接")
            return
        if not napi.alive() and not napi.ensure(wait=25):
            self._error(napi.error or "音乐接口未就绪")
            return
        link = music.parse_link(text)
        client = self._music_client()
        try:
            if not link:
                songs = client.search(text, limit=int(body.get("limit") or 30))
                self._json({"ok": True, "kind": "search", "songs": songs})
                return
            if link["kind"] == "song":
                songs = client.song_detail([link["id"]])
            elif link["kind"] == "album":
                songs = client.album_songs(link["id"])
            else:
                songs = client.playlist_songs(link["id"])
        except music.MusicError as exc:
            self._error(str(exc))
            return
        if not songs:
            self._error("这个链接里没有取到歌曲（歌单可能是空的或需要登录）")
            return
        self._json({"ok": True, "kind": link["kind"], "id": link["id"], "songs": songs})

    def _music_tasks(self, body: Dict[str, Any]) -> None:
        entries = body.get("items") or []
        if not isinstance(entries, list) or not entries:
            self._error("没有选中歌曲")
            return
        level = str(body.get("level") or state.load_settings().get("music_level") or "exhigh")
        if level not in music.LEVEL_LABELS:
            level = "exhigh"
        payload = []
        for e in entries[:200]:
            try:
                sid = int(e.get("id"))
            except Exception:
                continue
            payload.append(
                {
                    "kind": "music",
                    "music_id": sid,
                    "level": level,
                    "title": str(e.get("name") or "未命名"),
                    "artist": str(e.get("artists") or ""),
                    "album": str(e.get("album") or ""),
                    "cover": str(e.get("cover") or ""),
                    "duration": int(e.get("duration") or 0),
                    "owner": str(e.get("artists") or ""),
                }
            )
        if not payload:
            self._error("没有选中歌曲")
            return
        created = manager.add_many(payload)
        self._json({"ok": True, "created": created})

    def _xhs_parse(self, body: Dict[str, Any]) -> None:
        urls = body.get("urls") or []
        urls = [str(u).strip() for u in urls if str(u).strip()][:10]
        if not urls:
            self._error("请粘贴小红书笔记链接")
            return
        if not xhs_client.logged_in():
            self._error("还没登录小红书：先点「登录小红书」扫码")
            return
        items = []
        for u in urls:
            try:
                link = xhs.parse_link(u)
                note = xhs_client.fetch_note(link["url"])
                items.append({"ok": True, "url": u, "note": note})
            except xhs.XhsError as exc:
                items.append({"ok": False, "url": u, "error": str(exc)})
            except Exception as exc:
                items.append({"ok": False, "url": u, "error": f"解析失败：{exc}"})
        self._json({"ok": True, "items": items})

    def _xhs_tasks(self, body: Dict[str, Any]) -> None:
        entries = body.get("items") or []
        if not isinstance(entries, list) or not entries:
            self._error("没有可下载的笔记")
            return
        payload = []
        for e in entries[:30]:
            images = [str(u) for u in (e.get("images") or []) if u]
            video = str(e.get("video") or "")
            if not images and not video:
                continue
            payload.append(
                {
                    "kind": "xhs",
                    "title": str(e.get("title") or "小红书笔记"),
                    "author": str(e.get("author") or ""),
                    "cover": str(e.get("cover") or (images[0] if images else "")),
                    "owner": str(e.get("author") or ""),
                    "xhs_images": images,
                    "xhs_video": video,
                }
            )
        if not payload:
            self._error("没有可下载的内容")
            return
        created = manager.add_many(payload)
        self._json({"ok": True, "created": created})

    def _settings(self, body: Dict[str, Any]) -> None:
        patch: Dict[str, Any] = {}
        settings = state.load_settings()
        if "download_dir" in body:
            d = str(body["download_dir"] or "").strip()
            if d:
                d = os.path.abspath(os.path.expandvars(d))
                try:
                    os.makedirs(d, exist_ok=True)
                except Exception as exc:
                    self._error(f"下载目录不可用：{exc}")
                    return
                patch["download_dir"] = d
        if "cookie" in body:
            cookie = str(body["cookie"] or "").strip()
            if body.get("clear_cookie"):
                patch["cookie"] = ""
            elif cookie:
                patch["cookie"] = cookie
        if "netease_cookie" in body:
            ncookie = str(body["netease_cookie"] or "").strip()
            if body.get("clear_netease_cookie"):
                patch["netease_cookie"] = ""
            elif ncookie:
                patch["netease_cookie"] = ncookie
        if "music_dir" in body:
            p = str(body["music_dir"] or "").strip()
            if p:
                p = os.path.abspath(os.path.expandvars(p))
                try:
                    os.makedirs(p, exist_ok=True)
                except Exception as exc:
                    self._error(f"音乐目录不可用：{exc}")
                    return
            patch["music_dir"] = p
        if "music_level" in body:
            level = str(body["music_level"] or "").strip()
            if level in music.LEVEL_LABELS:
                patch["music_level"] = level
        if "concurrency" in body:
            try:
                patch["concurrency"] = max(1, min(6, int(body["concurrency"] or 2)))
            except (TypeError, ValueError):
                pass
        if "quality" in body:
            try:
                patch["quality"] = max(0, min(127, int(body["quality"] or 0)))
            except (TypeError, ValueError):
                pass
        if "codec" in body:
            patch["codec"] = "hev" if body["codec"] == "hev" else "avc"
        if "keep_temp" in body:
            patch["keep_temp"] = bool(body["keep_temp"])
        if patch:
            state.save_settings(patch)
        self._json(self._status())

    def _settings_reset(self, body: Dict[str, Any]) -> None:
        """恢复默认设置；默认保留两个账号的 Cookie。"""
        current = state.load_settings()
        patch = dict(state.DEFAULT_SETTINGS)
        if body.get("keep_accounts", True):
            patch["cookie"] = current.get("cookie", "")
            patch["netease_cookie"] = current.get("netease_cookie", "")
        try:
            os.makedirs(patch["download_dir"], exist_ok=True)
        except Exception:
            patch["download_dir"] = current.get("download_dir") or state.DEFAULT_DOWNLOAD_DIR
        state.save_settings(patch)
        self._json(self._status())

    def _cookie_test(self, body: Dict[str, Any]) -> None:
        cookie = str(body.get("cookie") or "").strip()
        if not cookie:
            cookie = str(state.load_settings().get("cookie") or "").strip()
        if not cookie:
            self._json({"ok": True, "login": {"logged_in": False}})
            return
        try:
            self._json({"ok": True, "login": api.check_login(api.new_session(cookie))})
        except Exception as exc:
            self._json({"ok": False, "error": str(exc)}, 200)

    def _task_action(self, task_id: str, action: str) -> None:
        task = manager.tasks.get(task_id)
        if not task:
            self._error("任务不存在", 404)
            return
        if action == "cancel":
            manager.cancel(task_id)
        elif action == "retry":
            manager.retry(task_id)
        elif action == "delete":
            manager.remove(task_id)
        elif action == "reveal":
            target = task.get("out_path") or ""
            if not target or not os.path.exists(target):
                self._error("文件还没有下载完成")
                return
            reveal(target)
        self._json({"ok": True})

    def _open_folder(self, body: Dict[str, Any]) -> None:
        target = str(body.get("path") or "").strip()
        if not target:
            target = state.load_settings().get("download_dir") or state.DEFAULT_DOWNLOAD_DIR
        target = os.path.abspath(os.path.expandvars(target))
        if not os.path.isdir(target):
            self._error("目录不存在")
            return
        open_dir(target)
        self._json({"ok": True})

    def _pick_folder(self) -> None:
        if not _pick_lock.acquire(blocking=False):
            self._error("已经有一个选择窗口开着")
            return
        try:
            path = pick_folder_dialog()
        finally:
            _pick_lock.release()
        if not path:
            self._json({"ok": False, "canceled": True})
            return
        self._json({"ok": True, "path": path})


# ---------------------------------------------------------------- 系统交互

def _no_window() -> Dict[str, int]:
    return {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def open_dir(path: str) -> None:
    try:
        os.startfile(path)  # type: ignore[attr-defined]
    except Exception:
        subprocess.Popen(["explorer", path], **_no_window())


def reveal(path: str) -> None:
    try:
        subprocess.Popen(["explorer", "/select,", path], **_no_window())
    except Exception:
        open_dir(os.path.dirname(path))


PICK_SCRIPT = r"""
import sys
try:
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    p = filedialog.askdirectory(title='选择保存目录')
    root.destroy()
    sys.stdout.write(p or '')
except Exception as exc:
    sys.stderr.write(str(exc))
    sys.exit(1)
"""


def pick_folder_dialog() -> str:
    try:
        proc = subprocess.run(
            [sys.executable, "-c", PICK_SCRIPT],
            capture_output=True,
            timeout=300,
            **_no_window(),
        )
    except Exception:
        return ""
    out = (proc.stdout or b"").decode("utf-8", "ignore").strip()
    return out


# ---------------------------------------------------------------- 启动

def _writable(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".daunrodo-write-test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


def serve(port: int = 8080, open_browser: bool = True, max_tries: int = 12) -> None:
    os.makedirs(state.DATA_DIR, exist_ok=True)
    os.makedirs(os.path.join(state.DATA_DIR, "tmp"), exist_ok=True)
    settings = state.load_settings()
    try:
        os.makedirs(settings.get("download_dir") or state.DEFAULT_DOWNLOAD_DIR, exist_ok=True)
    except Exception:
        pass

    manager.start(6)

    # 音乐接口（Node）在后台拉起，不阻塞面板启动
    threading.Thread(target=napi.ensure, kwargs={"wait": 40}, daemon=True).start()

    httpd = None
    chosen = port
    for i in range(max_tries):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", port + i), Handler)
            chosen = port + i
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit("端口被占用，无法启动面板")

    named = hosts.has_entry() or hosts.resolves()
    host = hosts.HOST_NAME if named else "127.0.0.1"
    url = f"http://{host}" if chosen == 80 else f"http://{host}:{chosen}"
    SERVER_INFO.update({"host": host, "port": chosen, "named": named, "url": url})
    print("=" * 58)
    print("  daunrodo 本地下载面板已启动")
    print(f"  版本：{VERSION}")
    print(f"  地址：{url}")
    if named:
        alt = "http://127.0.0.1" if chosen == 80 else f"http://127.0.0.1:{chosen}"
        print(f"  备用：{alt}")
    else:
        print(f"  提示：运行 启动面板.bat 可启用 http://{hosts.HOST_NAME}:{chosen}")
    print(f"  下载目录：{settings.get('download_dir')}")
    print(f"  FFmpeg：{manager.ffmpeg or '未找到（将使用整段 MP4 模式）'}")
    print(f"  解释器：{sys.executable}")
    if not _writable(settings.get("download_dir") or state.DEFAULT_DOWNLOAD_DIR):
        print()
        print("  [!] 当前解释器无法写入下载目录（常见原因：以受限/低完整性方式启动）。")
        print("      视频能下载到临时目录但无法保存成文件。")
        print("      请关闭面板，改用 启动面板.bat 启动（它会用系统 Python 解释器）。")
    print("  关闭此窗口即退出面板")
    print("=" * 58)
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        manager.shutdown()
        napi.stop()
        httpd.server_close()
        print("\ndaunrodo 已退出")
