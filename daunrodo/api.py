# -*- coding: utf-8 -*-
"""Bilibili 数据接口：链接解析、视频信息、WBI 签名播放流。

只依赖 requests，不需要 lxml / bs4。游客态即可拿到 720P~1080P，
带上 Cookie（SESSDATA 等）可拿到更高码率。
"""
from __future__ import annotations

import hashlib
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BASE_HEADERS = {
    "User-Agent": UA,
    "Referer": "https://www.bilibili.com/",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# WBI mixinKey 重排表（B 站前端 getMixinKey）
_MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]

QUALITY_NAMES = {
    127: "8K 超高清",
    126: "杜比视界",
    125: "HDR 真彩",
    120: "4K 超清",
    116: "1080P60 高帧率",
    112: "1080P+ 高码率",
    80: "1080P 高清",
    74: "720P60 高帧率",
    64: "720P 准高清",
    32: "480P 清晰",
    16: "360P 流畅",
    6: "240P 极速",
}

QUALITY_HEIGHTS = {
    127: 4320, 126: 2160, 125: 2160, 120: 2160, 116: 1080,
    112: 1080, 80: 1080, 74: 720, 64: 720, 32: 480, 16: 360, 6: 240,
}


class BiliError(Exception):
    """带中文提示的接口错误。"""


def new_session(cookie_text: str = "") -> requests.Session:
    s = requests.Session()
    s.headers.update(BASE_HEADERS)
    s.trust_env = False  # 忽略系统代理，避免代理导致的连接异常
    apply_cookie_text(s, cookie_text)
    return s


def apply_cookie_text(session: requests.Session, cookie_text: str) -> None:
    """接受 'a=b; c=d' 形式的 Cookie 串，或 Netscape cookies.txt 内容。"""
    session.cookies.clear()
    text = (cookie_text or "").strip()
    if not text:
        return
    pairs: Dict[str, str] = {}
    if "\t" in text:  # Netscape 格式
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 7:
                pairs[parts[5]] = parts[6]
    else:
        for chunk in re.split(r"[;\n]", text):
            if "=" in chunk:
                k, v = chunk.split("=", 1)
                pairs[k.strip()] = v.strip()
    for k, v in pairs.items():
        if k:
            session.cookies.set(k, v, domain=".bilibili.com")


# ---------------------------------------------------------------- 链接解析

def parse_input(text: str) -> Dict[str, Any]:
    """把用户输入（可能是 BV号 / 链接 / b23.tv 短链 / av号 / 分P链接）标准化。"""
    raw = (text or "").strip()
    if not raw:
        raise BiliError("请输入视频链接或 BV 号")

    m = re.search(r"b23\.tv/([A-Za-z0-9]+)", raw)
    if m and "http" not in raw:
        raw = "https://b23.tv/" + m.group(1)

    if re.search(r"https?://b23\.tv/", raw):
        try:
            r = requests.get(raw, headers=BASE_HEADERS, allow_redirects=True, timeout=15)
            raw = r.url
        except Exception as exc:
            raise BiliError(f"短链接解析失败：{exc}") from exc

    page = None
    m = re.search(r"[?&]p=(\d+)", raw)
    if m:
        page = int(m.group(1))

    bv = re.search(r"(BV[0-9A-Za-z]{10})", raw)
    if bv:
        return {"kind": "video", "bvid": bv.group(1), "page": page, "raw": raw}

    av = re.search(r"av(\d+)", raw, re.I)
    if av:
        return {"kind": "video", "aid": int(av.group(1)), "page": page, "raw": raw}

    if re.search(r"bilibili\.com/video/", raw):
        raise BiliError("链接里没找到 BV 号，请检查链接是否完整")
    if re.search(r"bilibili\.com/bangumi/", raw):
        raise BiliError("暂不支持番剧 / 影视（需大会员），请用普通投稿视频链接")
    raise BiliError("无法识别的链接，请粘贴 B 站视频地址或 BV 号")


# ---------------------------------------------------------------- WBI 签名

def _mixin_key(img_key: str, sub_key: str) -> str:
    lookup = img_key + sub_key
    return "".join(lookup[i] for i in _MIXIN_TAB)[:32]


def wbi_sign(session: requests.Session, params: Dict[str, Any]) -> Dict[str, Any]:
    nav = session.get("https://api.bilibili.com/x/web-interface/nav", timeout=15).json()
    wbi = (nav.get("data") or {}).get("wbi_img") or {}
    img = str(wbi.get("img_url", "")).rsplit("/", 1)[-1].split(".")[0]
    sub = str(wbi.get("sub_url", "")).rsplit("/", 1)[-1].split(".")[0]
    if not img or not sub:
        raise BiliError("获取 WBI 签名密钥失败，请稍后重试")
    key = _mixin_key(img, sub)

    signed = dict(params)
    signed["wts"] = int(time.time())
    signed = {k: "".join(c for c in str(v) if c not in "!'()*") for k, v in sorted(signed.items())}
    query = urllib.parse.urlencode(signed, quote_via=urllib.parse.quote)
    signed["w_rid"] = hashlib.md5((query + key).encode()).hexdigest()
    return signed


# ---------------------------------------------------------------- 视频信息

def get_video_info(session: requests.Session, vid: Dict[str, Any]) -> Dict[str, Any]:
    params = {"bvid": vid["bvid"]} if vid.get("bvid") else {"aid": str(vid["aid"])}
    r = session.get("https://api.bilibili.com/x/web-interface/view", params=params, timeout=20)
    data = r.json()
    if data.get("code") != 0:
        raise BiliError(f"视频信息获取失败：{data.get('message')}（{data.get('code')}）")
    d = data["data"]
    pages = [
        {
            "index": p.get("page", i + 1),
            "cid": p.get("cid"),
            "title": p.get("part", "") or f"P{i + 1}",
            "duration": p.get("duration", 0),
        }
        for i, p in enumerate(d.get("pages") or [])
    ]
    return {
        "bvid": d.get("bvid"),
        "aid": d.get("aid"),
        "title": d.get("title", ""),
        "cover": d.get("pic", ""),
        "desc": (d.get("desc") or "")[:500],
        "owner": (d.get("owner") or {}).get("name", ""),
        "owner_face": (d.get("owner") or {}).get("face", ""),
        "duration": d.get("duration", 0),
        "pubdate": d.get("pubdate", 0),
        "pages": pages,
    }


def get_playurl(
    session: requests.Session,
    bvid: str,
    cid: int,
    qn: int = 120,
    codec_pref: str = "avc",
) -> Dict[str, Any]:
    """取播放流清单（DASH）。返回可用画质、以及按偏好挑好的视频/音频流。"""
    params = {
        "bvid": bvid,
        "cid": cid,
        "qn": qn,
        "fnval": 4048,
        "fnver": 0,
        "fourk": 1,
        "try_look": 1,
    }
    signed = wbi_sign(session, params)
    r = session.get(
        "https://api.bilibili.com/x/player/wbi/playurl", params=signed, timeout=25
    )
    payload = r.json()
    if payload.get("code") != 0:
        raise BiliError(f"获取播放地址失败：{payload.get('message')}（{payload.get('code')}）")
    d = payload.get("data") or {}
    dash = d.get("dash") or {}
    videos = dash.get("video") or []
    audios = list(dash.get("audio") or [])
    for key in ("dolby", "flac"):
        extra = (dash.get(key) or {})
        if isinstance(extra, dict) and extra.get("audio"):
            audios.append(extra["audio"])
    if not videos:
        raise BiliError("没有取到可下载的视频流（可能需要登录 Cookie 或该视频受限）")

    qualities: Dict[int, str] = {}
    for fmt in d.get("support_formats") or []:
        q = fmt.get("quality")
        if q:
            qualities[int(q)] = fmt.get("new_description") or QUALITY_NAMES.get(int(q), str(q))
    for v in videos:
        q = int(v.get("id") or 0)
        qualities.setdefault(q, QUALITY_NAMES.get(q, f"{q}P"))

    def codec_rank(stream: Dict[str, Any]) -> int:
        codecs = str(stream.get("codecs") or "").lower()
        pref = (codec_pref or "avc").lower()
        order = ["avc", "hev", "av01"] if pref == "avc" else ["hev", "avc", "av01"]
        for i, name in enumerate(order):
            if name == "avc" and codecs.startswith("avc"):
                return i
            if name == "hev" and (codecs.startswith("hev") or codecs.startswith("hvc")):
                return i
            if name == "av01" and codecs.startswith("av01"):
                return i
        return 9

    eligible = [v for v in videos if int(v.get("id") or 0) <= qn] or videos
    best_video = max(
        eligible,
        key=lambda v: (int(v.get("id") or 0), -codec_rank(v), int(v.get("bandwidth") or 0)),
    )
    best_audio = max(
        audios, key=lambda a: int(a.get("bandwidth") or 0)
    ) if audios else None

    def stream_view(s: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not s:
            return None
        return {
            "id": s.get("id"),
            "codecs": s.get("codecs"),
            "width": s.get("width"),
            "height": s.get("height"),
            "bandwidth": s.get("bandwidth"),
            "url": s.get("baseUrl") or s.get("base_url"),
            "backup": list(s.get("backupUrl") or s.get("backup_url") or []),
        }

    return {
        "qualities": [
            {"id": q, "label": label}
            for q, label in sorted(qualities.items(), reverse=True)
        ],
        "video": stream_view(best_video),
        "audio": stream_view(best_audio),
        "duration": int(d.get("timelength") or 0) // 1000,
        "accept_quality": d.get("accept_quality") or [],
        "accept_description": d.get("accept_description") or [],
    }


def get_html5_playurl(
    session: requests.Session, bvid: str, cid: int, qn: int = 80
) -> Dict[str, Any]:
    """html5 平台的整段 MP4（游客最高 720P，单文件、不需要合并）。"""
    signed = wbi_sign(
        session,
        {
            "bvid": bvid,
            "cid": cid,
            "qn": qn,
            "fnval": 16,
            "fnver": 0,
            "fourk": 0,
            "platform": "html5",
            "try_look": 1,
        },
    )
    payload = session.get(
        "https://api.bilibili.com/x/player/wbi/playurl", params=signed, timeout=25
    ).json()
    if payload.get("code") != 0:
        raise BiliError(f"获取 MP4 地址失败：{payload.get('message')}")
    d = payload.get("data") or {}
    durl = d.get("durl") or []
    if not durl:
        raise BiliError("没有取到 MP4 地址")
    segments = []
    for seg in durl:
        url = seg.get("url")
        if not url:
            continue
        segments.append(
            {
                "url": url,
                "backup": list(seg.get("backup_url") or []),
                "size": int(seg.get("size") or 0),
                "duration": int(seg.get("length") or 0) // 1000,
            }
        )
    if not segments:
        raise BiliError("没有取到 MP4 地址")
    quality = int(d.get("quality") or 0)
    return {
        "quality": quality,
        "label": QUALITY_NAMES.get(quality, f"{quality}P"),
        "segments": segments,
        "size": sum(s["size"] for s in segments),
        "format": d.get("format") or "mp4",
    }


def choose_streams(
    session: requests.Session,
    bvid: str,
    cid: int,
    qn: int = 0,
    codec_pref: str = "avc",
    logged_in: bool = False,
) -> Dict[str, Any]:
    """决定这次下载用 DASH 还是整段 MP4，并给出可下载地址与预期画质。"""
    want = int(qn or 0) or 127
    try:
        dash = get_playurl(session, bvid, cid, qn=want, codec_pref=codec_pref)
    except BiliError:
        dash = None

    dash_q = int(((dash or {}).get("video") or {}).get("id") or 0)
    dash_height = int(((dash or {}).get("video") or {}).get("height") or 0)

    # 游客的 DASH 通常只给到 480P；此时改用 720P 整段 MP4，画质更高且无需合并
    if (not logged_in) and want > 64 and dash_q < 64:
        try:
            h5 = get_html5_playurl(session, bvid, cid, qn=80)
        except Exception:
            h5 = None
        if h5 and h5["quality"] > dash_q:
            return {
                "mode": "mp4",
                "quality_id": h5["quality"],
                "quality_label": h5["label"],
                "height": QUALITY_HEIGHTS.get(h5["quality"], 0),
                "codecs": "avc",
                "video": None,
                "audio": None,
                "segments": h5["segments"],
                "total_bytes": h5["size"],
                "duration": sum(s.get("duration") or 0 for s in h5["segments"]),
                "note": "游客模式：720P 整段 MP4，无需登录",
            }

    if not dash:
        raise BiliError("获取播放地址失败，请稍后重试或导入 Cookie")
    video = dash.get("video")
    if not video or not video.get("url"):
        raise BiliError("没有可用的视频流")
    quality_id = int(video.get("id") or 0)
    return {
        "mode": "dash",
        "quality_id": quality_id,
        "quality_label": QUALITY_NAMES.get(quality_id, f"{dash_height}P"),
        "height": int(video.get("height") or 0),
        "codecs": video.get("codecs") or "",
        "video": video,
        "audio": dash.get("audio"),
        "segments": None,
        "total_bytes": 0,
        "duration": int(dash.get("duration") or 0),
        "note": "" if logged_in else "游客模式：未登录，画质受限",
    }


def choose_audio(session: requests.Session, bvid: str, cid: int) -> Dict[str, Any]:
    """只要音轨：返回最佳音频流（优先 AAC，其次杜比，最后 FLAC）。"""
    signed = wbi_sign(
        session,
        {"bvid": bvid, "cid": cid, "qn": 127, "fnval": 4048, "fnver": 0,
         "fourk": 1, "try_look": 1},
    )
    payload = session.get(
        "https://api.bilibili.com/x/player/wbi/playurl", params=signed, timeout=25
    ).json()
    if payload.get("code") != 0:
        raise BiliError(f"获取音频失败：{payload.get('message')}（{payload.get('code')}）")
    d = payload.get("data") or {}
    dash = d.get("dash") or {}
    audios = list(dash.get("audio") or [])
    for key in ("dolby", "flac"):
        extra = dash.get(key) or {}
        if isinstance(extra, dict) and extra.get("audio"):
            audios.append(extra["audio"])
    if not audios:
        raise BiliError("这个视频没有音轨")

    def rank(a: Dict[str, Any]) -> int:
        c = str(a.get("codecs") or "").lower()
        if c.startswith("mp4a") or c.startswith("aac"):
            return 0
        if c.startswith("ec-3") or c.startswith("eac3"):
            return 1
        if "flac" in c:
            return 2
        return 3

    best = max(audios, key=lambda a: (-rank(a), int(a.get("bandwidth") or 0)))
    bw = int(best.get("bandwidth") or 0)
    kbps = round(bw / 1000)
    codecs = str(best.get("codecs") or "")
    if "flac" in codecs.lower():
        label = "FLAC 无损"
    elif rank(best) == 1:
        label = f"E-AC-3 {kbps}k"
    else:
        label = f"AAC {kbps}k"
    return {
        "url": best.get("baseUrl") or best.get("base_url"),
        "backup": list(best.get("backupUrl") or best.get("backup_url") or []),
        "codecs": codecs,
        "bandwidth": bw,
        "quality_label": label,
        "duration": int(d.get("timelength") or 0) // 1000,
        "size": int(best.get("size") or 0),
    }


def check_login(session: requests.Session) -> Dict[str, Any]:
    try:
        d = session.get("https://api.bilibili.com/x/web-interface/nav", timeout=15).json()
    except Exception as exc:
        raise BiliError(f"网络请求失败：{exc}") from exc
    data = d.get("data") or {}
    return {
        "logged_in": bool(data.get("isLogin")),
        "uname": data.get("uname") or "",
        "vip": (data.get("vipStatus") or 0) == 1,
        "level": (data.get("level_info") or {}).get("current_level", 0),
    }
