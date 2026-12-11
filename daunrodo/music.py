# -*- coding: utf-8 -*-
"""网易云音乐：搜索 / 取播放地址 / 解析链接。

数据来自本地运行的 NeteaseCloudMusicApi（vendor/NeteaseCloudMusicApi），
由 daunrodo.napi 负责拉起，默认 127.0.0.1:3000。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import requests

LEVELS = [
    {"id": "standard", "label": "标准 128k"},
    {"id": "higher", "label": "较高 192k"},
    {"id": "exhigh", "label": "极高 320k"},
    {"id": "lossless", "label": "无损 FLAC"},
]
LEVEL_LABELS = {x["id"]: x["label"] for x in LEVELS}
LEVEL_BR = {"standard": 128000, "higher": 192000, "exhigh": 320000, "lossless": 999000}


class MusicError(Exception):
    """带中文说明的音乐接口错误。"""


class MusicClient:
    def __init__(self, base: str = "http://127.0.0.1:3000", cookie: str = ""):
        self.base = base.rstrip("/")
        self.cookie = cookie or ""
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers.update(
            {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) daunrodo/1.3"}
        )

    # ------------------------------------------------------------ 基础
    def _get(self, path: str, params: Dict[str, Any], timeout: int = 15) -> Dict[str, Any]:
        q = dict(params)
        if self.cookie:
            q["cookie"] = self.cookie
        try:
            r = self.http.get(self.base + path, params=q, timeout=timeout)
            data = r.json()
        except requests.RequestException as exc:
            raise MusicError(f"音乐接口连接失败：{exc}") from exc
        except ValueError as exc:
            raise MusicError("音乐接口返回了非 JSON 数据，服务可能没启动好") from exc
        code = data.get("code")
        if code not in (200, 0, None):
            raise MusicError(data.get("message") or data.get("msg") or f"接口错误 {code}")
        return data

    def ping(self) -> bool:
        try:
            self._get("/search", {"keywords": "test", "limit": 1, "type": 1}, timeout=4)
            return True
        except MusicError:
            return False

    # ------------------------------------------------------------ 搜索
    @staticmethod
    def _song_view(s: Dict[str, Any]) -> Dict[str, Any]:
        ar = s.get("ar") or s.get("artists") or []
        if isinstance(ar, str):
            ar = [{"name": ar}]
        al = s.get("al") or s.get("album") or {}
        cover = al.get("picUrl") if isinstance(al, dict) else ""
        if not cover:
            cover = (s.get("album") or {}).get("picUrl", "") if isinstance(s.get("album"), dict) else ""
        dt = s.get("dt") or s.get("duration") or 0
        fee = s.get("fee")
        return {
            "id": s.get("id"),
            "name": s.get("name") or "",
            "artists": " / ".join([a.get("name", "") for a in ar if a.get("name")]) or "未知歌手",
            "album": (al.get("name") if isinstance(al, dict) else "") or "",
            "cover": cover,
            "duration": int(dt / 1000) if dt > 10000 else int(dt),
            "vip": fee in (1, 4),
        }

    def search(self, keywords: str, limit: int = 30, offset: int = 0) -> List[Dict[str, Any]]:
        keywords = (keywords or "").strip()
        if not keywords:
            raise MusicError("请输入歌名、歌手，或粘贴网易云链接")
        data = self._get(
            "/cloudsearch",
            {"keywords": keywords, "type": 1, "limit": limit, "offset": offset},
        )
        result = data.get("result") or {}
        songs = result.get("songs") or []
        return [self._song_view(s) for s in songs if s.get("id")]

    def song_detail(self, ids: List[int]) -> List[Dict[str, Any]]:
        if not ids:
            return []
        data = self._get("/song/detail", {"ids": ",".join(str(i) for i in ids)})
        return [self._song_view(s) for s in (data.get("songs") or [])]

    def playlist_songs(self, playlist_id: int, limit: int = 200) -> List[Dict[str, Any]]:
        data = self._get("/playlist/track/all", {"id": playlist_id, "limit": limit, "offset": 0})
        songs = data.get("songs") or []
        if not songs:  # 回退到 detail 接口
            detail = self._get("/playlist/detail", {"id": playlist_id})
            ids = [t.get("id") for t in ((detail.get("playlist") or {}).get("trackIds") or [])][:limit]
            return self.song_detail([i for i in ids if i])
        return [self._song_view(s) for s in songs if s.get("id")]

    def album_songs(self, album_id: int, limit: int = 200) -> List[Dict[str, Any]]:
        data = self._get("/album", {"id": album_id})
        songs = (data.get("songs") or [])[:limit]
        return [self._song_view(s) for s in songs if s.get("id")]

    # ------------------------------------------------------------ 播放地址
    def song_url(self, song_id: int, level: str = "exhigh") -> Dict[str, Any]:
        """取播放地址。

        用 /song/url（老接口）而不是 /song/url/v1：后者在部分网络环境下会返回
        code -460「检测到您的网络环境存在风险」。
        """
        level = level if level in LEVEL_LABELS else "exhigh"
        data = self._get("/song/url", {"id": song_id, "br": LEVEL_BR.get(level, 320000)})
        item = (data.get("data") or [{}])[0]
        url = item.get("url")
        if not url:
            raise MusicError("这个音质拿不到地址：可能是 VIP / 付费歌曲，或该音质不存在")
        fmt = (item.get("type") or "mp3").lower()
        if fmt not in ("mp3", "flac", "m4a", "aac", "wav"):
            fmt = "mp3"
        trial = bool(item.get("freeTrialInfo"))
        return {
            "url": url,
            "size": int(item.get("size") or 0),
            "format": fmt,
            "br": int(item.get("br") or 0) or LEVEL_BR.get(level, 0),
            "level": item.get("level") or level,
            "trial": trial,
        }


# ------------------------------------------------------------------ 链接

_SONG_RE = re.compile(r"music\.163\.com/(?:#/)?song\?.*?\bid=(\d+)", re.I)
_PLAYLIST_RE = re.compile(r"music\.163\.com/(?:#/)?(?:playlist|my/m/music/playlist)\?.*?\bid=(\d+)", re.I)
_ALBUM_RE = re.compile(r"music\.163\.com/(?:#/)?album\?.*?\bid=(\d+)", re.I)


def parse_link(text: str) -> Optional[Dict[str, Any]]:
    """识别网易云歌曲 / 歌单 / 专辑链接。"""
    raw = (text or "").strip()
    m = _PLAYLIST_RE.search(raw)
    if m:
        return {"kind": "playlist", "id": int(m.group(1))}
    m = _ALBUM_RE.search(raw)
    if m:
        return {"kind": "album", "id": int(m.group(1))}
    m = _SONG_RE.search(raw)
    if m:
        return {"kind": "song", "id": int(m.group(1))}
    if raw.isdigit():
        return {"kind": "song", "id": int(raw)}
    return None
