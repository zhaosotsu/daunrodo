# -*- coding: utf-8 -*-
"""小红书：解析笔记链接、抓取笔记媒体（图片 / 视频）。

小红书网页端现在必须登录才能看笔记，所以这里用 Playwright 驱动本机 Edge：
- 登录：弹一个真实浏览器窗口，扫码后把 Cookie 状态存到 data/xhs-state.json
- 抓取：用保存的登录态在后台打开笔记页，从页面状态里取图片 / 视频地址
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

import requests

from . import state

TMP_DIR = os.path.join(state.DATA_DIR, "pwtmp")
os.makedirs(TMP_DIR, exist_ok=True)
# Playwright 会在 TEMP 下建临时目录；统一放到项目里，避免权限问题
os.environ["TEMP"] = TMP_DIR
os.environ["TMP"] = TMP_DIR

STATE_FILE = os.path.join(state.DATA_DIR, "xhs-state.json")
MARK_FILE = os.path.join(state.DATA_DIR, "xhs-login.json")
HOME = "https://www.xiaohongshu.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_NOTE_RE = re.compile(r"(?:explore|discovery/item)/([0-9a-f]{24})", re.I)


class XhsError(Exception):
    pass


def _norm_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise XhsError("请粘贴小红书笔记链接")
    if url.startswith("http://"):
        url = "https://" + url[7:]
    if "xhslink.com" in url:
        try:
            r = requests.get(
                url, headers={"User-Agent": UA}, allow_redirects=True, timeout=20
            )
            url = r.url
        except requests.RequestException as exc:
            raise XhsError(f"短链接解析失败：{exc}") from exc
    return url


def parse_link(text: str) -> Dict[str, str]:
    """从链接里取出笔记 id 和 xsec_token。"""
    url = _norm_url(text)
    m = _NOTE_RE.search(url)
    if not m:
        raise XhsError("没找到笔记 id，请确认是小红书笔记链接")
    token = ""
    mt = re.search(r"[?&]xsec_token=([^&]+)", url)
    if mt:
        token = mt.group(1)
    return {"url": url, "note_id": m.group(1), "token": token}


def _note_view(note: Dict[str, Any], note_id: str) -> Dict[str, Any]:
    images: List[str] = []
    for img in note.get("imageList") or []:
        u = img.get("urlDefault") or img.get("urlPre") or img.get("url") or ""
        if not u:
            for info in img.get("infoList") or []:
                if info.get("url"):
                    u = info["url"]
                    break
        if u:
            images.append(u)

    video = note.get("video") or {}
    vurl, vsize = "", 0
    media = video.get("media") or {}
    for key in ("h264", "h265", "av1"):
        arr = media.get(key) or []
        if arr:
            vurl = arr[0].get("masterUrl") or ""
            break
    if not vurl:
        key = (video.get("consumer") or {}).get("originVideoKey")
        if key:
            vurl = f"https://sns-video-bd.xhscdn.com/{key}"
    cover = ""
    if images:
        cover = images[0]
    elif (note.get("cover") or {}).get("urlDefault"):
        cover = note["cover"]["urlDefault"]

    return {
        "note_id": note_id,
        "title": (note.get("title") or "").strip() or "无标题",
        "desc": (note.get("desc") or "").strip(),
        "author": ((note.get("user") or {}).get("nickname") or "").strip(),
        "type": note.get("type") or ("video" if vurl else "normal"),
        "cover": cover,
        "images": images,
        "video": vurl,
        "video_type": "mp4",
    }


class XhsClient:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._login_thread: Optional[threading.Thread] = None
        self._login_error = ""
        self._login_open = False

    # ------------------------------------------------------------ 状态
    def logged_in(self) -> bool:
        """只有真正抓成功过一次，才算登录可用。"""
        return os.path.isfile(MARK_FILE) and os.path.isfile(STATE_FILE)

    def _mark(self, ok: bool) -> None:
        try:
            if ok:
                with open(MARK_FILE, "w", encoding="utf-8") as f:
                    json.dump({"ts": time.time()}, f)
            elif os.path.exists(MARK_FILE):
                os.remove(MARK_FILE)
        except OSError:
            pass

    def status(self) -> Dict[str, Any]:
        return {
            "logged_in": self.logged_in(),
            "login_window": self._login_open,
            "error": self._login_error,
            "playwright": self._has_playwright(),
        }

    def logout(self) -> None:
        """退出登录：删掉保存的登录态，下次抓取会要求重新扫码。"""
        self._mark(False)
        for path in (STATE_FILE, MARK_FILE):
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass
        self._login_error = ""

    @staticmethod
    def _has_playwright() -> bool:
        try:
            import playwright  # noqa: F401
            return True
        except Exception:
            return False

    # ------------------------------------------------------------ 登录
    def start_login(self) -> bool:
        if self._login_thread and self._login_thread.is_alive():
            return False
        self._login_error = ""
        self._login_thread = threading.Thread(target=self._login, daemon=True)
        self._login_thread.start()
        return True

    def _login(self) -> None:
        self._login_open = True
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(channel="msedge", headless=False)
                ctx = browser.new_context(locale="zh-CN", user_agent=UA)
                page = ctx.new_page()
                page.goto(HOME + "/explore", wait_until="domcontentloaded", timeout=45000)

                def session_value() -> str:
                    for c in ctx.cookies():
                        if c.get("name") == "web_session":
                            return (c.get("value") or "").strip()
                    return ""

                before = session_value()
                # 扫码期间不断把 Cookie 落盘；用户关窗口后循环自然结束
                deadline = time.time() + 300
                last_save = 0.0
                while time.time() < deadline:
                    if not browser.is_connected():
                        break
                    now = time.time()
                    if now - last_save > 2:
                        try:
                            ctx.storage_state(path=STATE_FILE)
                        except Exception:
                            break
                        last_save = now
                    try:
                        page.wait_for_timeout(500)
                    except Exception:
                        break
                try:
                    ctx.storage_state(path=STATE_FILE)
                except Exception:
                    pass
                after = session_value()
                if after and after != before:
                    self._mark(True)
                try:
                    browser.close()
                except Exception:
                    pass
        except Exception as exc:
            self._login_error = f"登录窗口出错：{exc}"
        finally:
            self._login_open = False

    # ------------------------------------------------------------ 抓取
    def fetch_note(self, url: str, wait_ms: int = 3500) -> Dict[str, Any]:
        if not self._has_playwright():
            raise XhsError("缺少 playwright，无法抓取小红书（在设置里看环境信息）")
        if not self.logged_in():
            raise XhsError("还没登录小红书：先点「登录小红书」扫码")
        from playwright.sync_api import sync_playwright

        with self._lock:
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(channel="msedge", headless=True)
                    ctx = browser.new_context(
                        storage_state=STATE_FILE, locale="zh-CN", user_agent=UA
                    )
                    page = ctx.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(wait_ms)
                    raw = page.evaluate(
                        "() => { try { return JSON.stringify(window.__INITIAL_STATE__ || null); } catch(e) { return null; } }"
                    )
                    browser.close()
            except Exception as exc:
                raise XhsError(f"打开笔记失败：{exc}") from exc

        if not raw or raw == "null":
            raise XhsError("页面没拿到数据，可能是登录过期了，重新扫码试试")
        try:
            st = json.loads(raw)
        except Exception:
            raise XhsError("页面数据解析失败")
        note_map = ((st.get("note") or {}).get("noteDetailMap") or {})
        if not note_map:
            self._mark(False)
            raise XhsError("看不到这篇笔记：可能未登录 / 登录已失效，请重新点「登录小红书」扫码")
        note_id, entry = next(iter(note_map.items()))
        note = entry.get("note") or {}
        if not note:
            self._mark(False)
            raise XhsError("笔记内容为空，可能登录态失效")
        self._mark(True)
        return _note_view(note, note_id)
