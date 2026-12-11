# -*- coding: utf-8 -*-
"""下载任务队列：解析、下载、合并、进度与取消。"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
import uuid
from collections import deque
from typing import Any, Dict, List, Optional

import requests

from . import api, dl, music, state
from .napi import napi

TMP_ROOT = os.path.join(state.DATA_DIR, "tmp")

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(name: str, max_len: int = 110) -> str:
    name = _BAD_CHARS.sub("_", (name or "").strip())
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name or "video")[:max_len]


def unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(f"{stem} ({i}){ext}"):
        i += 1
    return f"{stem} ({i}){ext}"


class Task:
    def __init__(self, data: Dict[str, Any]):
        self.data = data
        self.cancel = threading.Event()
        self.speed_points: deque = deque(maxlen=10)

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    @property
    def id(self) -> str:
        return self.data["id"]

    def public(self) -> Dict[str, Any]:
        return dict(self.data)


RUNNING = ("resolving", "downloading", "merging")
TERMINAL = ("done", "error", "canceled")


def new_task(payload: Dict[str, Any]) -> Task:
    return Task(
        {
            "id": uuid.uuid4().hex[:12],
            "bvid": payload.get("bvid"),
            "kind": payload.get("kind") or "video",
            "music_id": payload.get("music_id"),
            "level": payload.get("level") or "exhigh",
            "artist": payload.get("artist") or "",
            "album": payload.get("album") or "",
            "xhs_images": payload.get("xhs_images") or [],
            "xhs_video": payload.get("xhs_video") or "",
            "author": payload.get("author") or "",
            "page": int(payload.get("page") or 1),
            "pages_total": int(payload.get("pages_total") or 1),
            "title": payload.get("title") or "",
            "part_title": payload.get("part_title") or "",
            "cover": payload.get("cover") or "",
            "owner": payload.get("owner") or "",
            "duration": int(payload.get("duration") or 0),
            "quality": int(payload.get("quality") or 0),
            "codec": payload.get("codec") or "avc",
            "mode": payload.get("mode") or "video",
            "audio_format": payload.get("audio_format") or "m4a",
            "status": "queued",
            "stage": "排队中",
            "percent": 0.0,
            "downloaded": 0,
            "total": 0,
            "speed": 0.0,
            "eta": 0,
            "quality_label": "",
            "height": 0,
            "codecs": "",
            "out_path": "",
            "out_name": "",
            "size": 0,
            "error": "",
            "note": "",
            "created_at": time.time(),
            "started_at": 0,
            "finished_at": 0,
        }
    )


class Manager:
    def __init__(self) -> None:
        self.tasks: Dict[str, Task] = {}
        self.order: List[str] = []
        self.cond = threading.Condition()
        self.workers: List[threading.Thread] = []
        self.ffmpeg = dl.find_ffmpeg()
        self._stop = False
        self._save_lock = threading.Lock()
        self._last_save = 0.0
        self._load()

    # ------------------------------------------------------------ 持久化
    def _load(self) -> None:
        for raw in state.load_tasks():
            t = Task(raw)
            if t["status"] in RUNNING:
                t["status"] = "error"
                t["stage"] = "已中断"
                t["error"] = "面板关闭时任务未完成，可点击重试"
                t["speed"] = 0.0
                t["eta"] = 0
            self.tasks[t.id] = t
            self.order.append(t.id)

    def save(self, force: bool = False) -> None:
        now = time.time()
        with self._save_lock:
            if not force and now - self._last_save < 1.5:
                return
            self._last_save = now
            payload = [self.tasks[i].data for i in self.order[-300:] if i in self.tasks]
            try:
                state.save_tasks(payload)
            except Exception:
                pass

    # ------------------------------------------------------------ 生命周期
    def start(self, workers: int = 6) -> None:
        for i in range(workers):
            th = threading.Thread(target=self._worker, name=f"dl-worker-{i}", daemon=True)
            th.start()
            self.workers.append(th)

    def shutdown(self) -> None:
        self._stop = True
        with self.cond:
            self.cond.notify_all()
        self.save(force=True)

    def _active_count(self) -> int:
        return sum(1 for t in self.tasks.values() if t["status"] in RUNNING)

    def _worker(self) -> None:
        while not self._stop:
            task = self._take()
            if task is None:
                continue
            try:
                self._run(task)
            except dl.Cancelled:
                task["status"] = "canceled"
                task["stage"] = "已取消"
                task["speed"] = 0.0
                task["eta"] = 0
                task["finished_at"] = time.time()
                self._cleanup_tmp(task)
            except Exception as exc:
                task["status"] = "error"
                task["stage"] = "失败"
                task["error"] = str(exc)[:600]
                task["speed"] = 0.0
                task["eta"] = 0
                task["finished_at"] = time.time()
                # 保留临时文件，重试时可以续传；删除任务时再清理
            self.save(force=True)

    def _take(self) -> Optional[Task]:
        with self.cond:
            while not self._stop:
                limit = max(1, int(state.load_settings().get("concurrency") or 2))
                if self._active_count() < limit:
                    for tid in self.order:
                        t = self.tasks.get(tid)
                        if t and t["status"] == "queued":
                            return t
                self.cond.wait(timeout=1.0)
        return None

    # ------------------------------------------------------------ 操作
    def add_many(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        created = []
        with self.cond:
            for item in items:
                task = new_task(item)
                self.tasks[task.id] = task
                self.order.append(task.id)
                created.append(task.public())
            self.cond.notify_all()
        self.save(force=True)
        return created

    def cancel(self, task_id: str) -> bool:
        t = self.tasks.get(task_id)
        if not t or t["status"] in TERMINAL:
            return False
        t.cancel.set()
        if t["status"] == "queued":
            with self.cond:
                t["status"] = "canceled"
                t["stage"] = "已取消"
                t["finished_at"] = time.time()
                self.cond.notify_all()
            self.save(force=True)
        return True

    def retry(self, task_id: str) -> bool:
        t = self.tasks.get(task_id)
        if not t or t["status"] not in ("error", "canceled"):
            return False
        t.cancel.clear()
        t.speed_points.clear()
        t.data.update(
            status="queued", stage="排队中", percent=0.0, downloaded=0, total=0,
            speed=0.0, eta=0, error="", note="", out_path="", out_name="", size=0,
            finished_at=0,
        )
        with self.cond:
            self.cond.notify_all()
        self.save(force=True)
        return True

    def remove(self, task_id: str) -> bool:
        with self.cond:
            t = self.tasks.get(task_id)
            if not t:
                return False
            if t["status"] in RUNNING:
                t.cancel.set()
            self.tasks.pop(task_id, None)
            if task_id in self.order:
                self.order.remove(task_id)
            self._cleanup_tmp(t)
        self.save(force=True)
        return True

    def clear_finished(self) -> int:
        with self.cond:
            ids = [tid for tid, t in self.tasks.items() if t["status"] in TERMINAL]
            for tid in ids:
                t = self.tasks.pop(tid, None)
                if tid in self.order:
                    self.order.remove(tid)
                if t is not None:
                    self._cleanup_tmp(t)
        self.save(force=True)
        return len(ids)

    # ------------------------------------------------------------ 执行
    def _progress(self, task: Task, base: int, total_all: int):
        def cb(done: int, _total: int) -> None:
            overall = base + done
            task["downloaded"] = overall
            task["total"] = total_all
            task["percent"] = round(min(99.0, overall * 100.0 / total_all), 1) if total_all else 0.0
            now = time.time()
            task.speed_points.append((now, overall))
            pts = task.speed_points
            if len(pts) >= 2 and pts[-1][0] - pts[0][0] > 0.3:
                task["speed"] = max(0.0, (pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0]))
            speed = task["speed"] or 0
            task["eta"] = int((total_all - overall) / speed) if speed > 1 else 0

        return cb

    def _probe_sizes(self, session, streams: List[Dict[str, Any]]) -> List[int]:
        """用 Range 请求探出总字节数，进度条才能准确。"""
        sizes: List[int] = []
        for s in streams:
            known = int(s.get("size") or 0)
            if known > 0:
                sizes.append(known)
                continue
            size = 0
            for url in dl.order_urls([s.get("url"), *(s.get("backup") or [])])[:2]:
                try:
                    r = session.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=20)
                    cr = r.headers.get("Content-Range") or ""
                    r.close()
                    if "/" in cr:
                        size = int(cr.split("/")[-1])
                        break
                except Exception:
                    continue
            sizes.append(size)
        return sizes

    def _finish(self, task: Task, out_path: str, settings: Dict[str, Any]) -> None:
        task["out_path"] = out_path
        task["out_name"] = os.path.basename(out_path)
        if os.path.isdir(out_path):
            task["size"] = sum(
                os.path.getsize(os.path.join(out_path, f)) for f in os.listdir(out_path)
            )
        else:
            task["size"] = os.path.getsize(out_path)
        task["percent"] = 100.0
        task["speed"] = 0.0
        task["eta"] = 0
        task["status"] = "done"
        task["stage"] = "已完成"
        task["finished_at"] = time.time()
        if not settings.get("keep_temp"):
            self._cleanup_tmp(task)

    def _target_dir(self, task: Task, pages: List[Dict[str, Any]], settings: Dict[str, Any]):
        base = safe_name(task["title"])
        idx = task["page"]
        if len(pages) > 1:
            part = (task["part_title"] or "").strip()
            if task["title"] and part.startswith(task["title"]):
                part = part[len(task["title"]):].lstrip(" -—·:：")
            if not part or part in task["title"] or task["title"] in part or len(part) > 40:
                base = f"{base} P{idx}"
            else:
                base = f"{base} P{idx} {safe_name(part, 60)}"
        out_dir = settings.get("download_dir") or state.DEFAULT_DOWNLOAD_DIR
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(
                f"下载目录不可写：{out_dir}（{exc.strerror}），请在设置里换一个目录"
            ) from exc
        return out_dir, base

    def _run_audio(
        self,
        session,
        task: Task,
        page: Dict[str, Any],
        tmp_dir: str,
        out_dir: str,
        base: str,
        settings: Dict[str, Any],
    ) -> None:
        fmt = task.get("audio_format") or "m4a"
        plan = api.choose_audio(session, task["bvid"], page["cid"])
        label = plan["quality_label"]
        if fmt != "m4a":
            label = "MP3 " + ("320k" if fmt == "mp3_320" else "192k")
        task["quality_label"] = label
        task["codecs"] = plan.get("codecs") or ""
        sizes = self._probe_sizes(session, [plan])
        total = sizes[0] or int(plan.get("size") or 0) or int(plan.get("bandwidth") or 0) * max(
            int(task["duration"] or 0), 1
        ) // 8

        task["total"] = total
        task["status"] = "downloading"
        task["stage"] = "下载中"
        self.save(force=True)

        dest = os.path.join(tmp_dir, "audio.m4a")
        dl.download_stream(
            session,
            [plan["url"], *(plan.get("backup") or [])],
            dest,
            self._progress(task, 0, total),
            cancel=task.cancel,
        )

        ext = ".m4a" if fmt == "m4a" else ".mp3"
        out_path = unique_path(os.path.join(out_dir, base + ext))
        if fmt == "m4a":
            task["status"] = "merging"
            task["stage"] = "写入文件"
            task["percent"] = 99.0
            self.save(force=True)
            shutil.move(dest, out_path)
        else:
            if not self.ffmpeg:
                raise RuntimeError("转 MP3 需要 FFmpeg，请安装后重试，或改选 M4A 原始音频")
            task["status"] = "merging"
            task["stage"] = "转码中"
            task["percent"] = 99.0
            self.save(force=True)
            dl.convert_audio(self.ffmpeg, dest, out_path, "320k" if fmt == "mp3_320" else "192k")
        self._finish(task, out_path, settings)

    def _run_xhs(self, task: Task, settings: Dict[str, Any]) -> None:
        images = [u for u in (task.get("xhs_images") or []) if u]
        video = task.get("xhs_video") or ""
        if not images and not video:
            raise RuntimeError("这条笔记里没有可下载的图片或视频")

        out_dir = settings.get("download_dir") or state.DEFAULT_DOWNLOAD_DIR
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(f"下载目录不可写：{out_dir}（{exc.strerror}）") from exc

        author = str(task.get("author") or "").strip()
        task["quality_label"] = "视频" if video else f"{len(images)} 张图"
        base = safe_name(f"{task['title']} - {author}" if author else task["title"])
        sess = requests.Session()
        sess.trust_env = False
        sess.headers.update({"User-Agent": api.UA, "Referer": "https://www.xiaohongshu.com/"})

        tmp_dir = os.path.join(TMP_ROOT, task.id)
        os.makedirs(tmp_dir, exist_ok=True)

        if video:
            total = self._probe_sizes(sess, [{"url": video, "size": 0}])[0]
            task["total"] = total
            task["status"] = "downloading"
            task["stage"] = "下载中"
            self.save(force=True)
            dest = os.path.join(tmp_dir, "video.mp4")
            dl.download_stream(sess, [video], dest, self._progress(task, 0, total), cancel=task.cancel)
            out_path = unique_path(os.path.join(out_dir, base + ".mp4"))
            task["status"] = "merging"
            task["stage"] = "写入文件"
            task["percent"] = 99.0
            self.save(force=True)
            shutil.move(dest, out_path)
            self._finish(task, out_path, settings)
            return

        # 图文笔记：整条存成一个文件夹
        folder = unique_path(os.path.join(out_dir, base))
        os.makedirs(folder, exist_ok=True)
        sizes = self._probe_sizes(sess, [{"url": u, "size": 0} for u in images])
        total = sum(sizes)
        task["total"] = total
        task["status"] = "downloading"
        task["stage"] = "下载中"
        self.save(force=True)
        consumed = 0
        for i, url in enumerate(images, 1):
            ext = os.path.splitext(url.split("?")[0])[1].lower()
            if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic"):
                ext = ".jpg"
            dest = os.path.join(folder, f"{i:02d}{ext}")
            dl.download_stream(
                sess, [url], dest, self._progress(task, consumed, total), cancel=task.cancel
            )
            consumed += os.path.getsize(dest)
        self._finish(task, folder, settings)

    def _run_music(self, task: Task, settings: Dict[str, Any]) -> None:
        client = music.MusicClient(napi.base, settings.get("netease_cookie", ""))
        info = client.song_url(int(task["music_id"]), task["level"] or "exhigh")

        level_label = music.LEVEL_LABELS.get(task["level"], task["level"] or "")
        task["quality_label"] = level_label
        task["note"] = "试听片段：需要会员 / 付费" if info.get("trial") else ""

        tmp_dir = os.path.join(TMP_ROOT, task.id)
        os.makedirs(tmp_dir, exist_ok=True)
        dest = os.path.join(tmp_dir, "song." + info["format"])

        sess = requests.Session()
        sess.trust_env = False
        sess.headers.update({"User-Agent": api.UA, "Referer": "https://music.163.com/"})
        size = int(info.get("size") or 0)
        if not size:
            size = self._probe_sizes(sess, [{"url": info["url"], "size": 0}])[0]
        total = size
        task["total"] = total
        task["status"] = "downloading"
        task["stage"] = "下载中"
        self.save(force=True)

        dl.download_stream(
            sess, [info["url"]], dest, self._progress(task, 0, total), cancel=task.cancel
        )

        out_dir = settings.get("music_dir") or settings.get("download_dir") or state.DEFAULT_DOWNLOAD_DIR
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(f"音乐目录不可写：{out_dir}（{exc.strerror}）") from exc
        base = safe_name(task["title"])
        if task.get("artist"):
            artist = str(task["artist"]).replace(" / ", ", ").replace("/", ", ")
            base = safe_name(f"{task['title']} - {artist}")
        out_path = unique_path(os.path.join(out_dir, f"{base}.{info['format']}"))
        task["status"] = "merging"
        task["stage"] = "写入文件"
        task["percent"] = 99.0
        self.save(force=True)
        shutil.move(dest, out_path)
        self._finish(task, out_path, settings)

    def _run(self, task: Task) -> None:
        settings = state.load_settings()
        task["started_at"] = time.time()
        task["status"] = "resolving"
        task["stage"] = "解析中"
        self.save(force=True)

        if (task.get("kind") or "video") == "music":
            self._run_music(task, settings)
            return
        if (task.get("kind") or "video") == "xhs":
            self._run_xhs(task, settings)
            return

        session = api.new_session(settings.get("cookie", ""))
        logged_in = bool(str(settings.get("cookie") or "").strip())
        info = api.get_video_info(session, {"bvid": task["bvid"]})
        pages = info.get("pages") or []
        idx = task["page"]
        if idx < 1 or idx > len(pages):
            raise api.BiliError(f"分P不存在：P{idx}")
        page = pages[idx - 1]
        task["title"] = info["title"]
        task["part_title"] = page.get("title") or ""
        task["cover"] = info.get("cover") or task["cover"]
        task["owner"] = info.get("owner") or task["owner"]
        task["duration"] = page.get("duration") or info.get("duration") or 0

        qn = task["quality"] or int(settings.get("quality") or 0) or 127
        tmp_dir = os.path.join(TMP_ROOT, task.id)
        os.makedirs(tmp_dir, exist_ok=True)
        out_dir, base = self._target_dir(task, pages, settings)

        if (task.get("mode") or "video") == "audio":
            self._run_audio(session, task, page, tmp_dir, out_dir, base, settings)
            return

        if self.ffmpeg:
            plan = api.choose_streams(
                session, info["bvid"], page["cid"], qn=qn,
                codec_pref=task["codec"], logged_in=logged_in,
            )
        else:
            h5 = api.get_html5_playurl(session, info["bvid"], page["cid"], qn=max(qn, 80))
            plan = {
                "mode": "mp4",
                "quality_id": h5["quality"],
                "quality_label": h5["label"],
                "height": api.QUALITY_HEIGHTS.get(h5["quality"], 0),
                "codecs": "avc",
                "video": None,
                "audio": None,
                "segments": h5["segments"],
                "note": "未检测到 FFmpeg，使用整段 MP4 下载",
            }

        task["quality_label"] = plan["quality_label"]
        task["height"] = plan["height"]
        task["codecs"] = plan["codecs"]
        note = plan.get("note") or ""
        if task["quality"] and int(plan["quality_id"] or 0) < int(task["quality"]):
            note = "所选画质不可用，已使用最高可用画质" + ("（登录可解锁 1080P+）" if not logged_in else "")
        got_dur = int(plan.get("duration") or 0)
        expect = int(task["duration"] or 0)
        if expect > 400 and got_dur and got_dur + 15 < expect:
            note = "这是试看片段：完整视频需要大会员 / 付费，登录 Cookie 后再试"
        task["note"] = note

        mode = plan["mode"]
        if mode == "mp4":
            segments = plan["segments"]
            if len(segments) > 1 and not self.ffmpeg:
                raise RuntimeError("该视频分段较多，拼接需要 FFmpeg，请安装后重试")
            sizes = self._probe_sizes(session, segments)
        else:
            if not self.ffmpeg:
                raise RuntimeError("未找到 FFmpeg，无法合并音视频。请安装 FFmpeg 后重启面板")
            parts = [s for s in (plan["video"], plan["audio"]) if s]
            sizes = self._probe_sizes(session, parts)

        total_all = sum(sizes) or 0
        task["total"] = total_all
        task["status"] = "downloading"
        task["stage"] = "下载中"

        consumed = 0
        paths: List[str] = []
        items = plan["segments"] if mode == "mp4" else [s for s in (plan["video"], plan["audio"]) if s]
        for i, s in enumerate(items):
            ext = ".mp4" if mode == "mp4" else ".m4s"
            dest = os.path.join(tmp_dir, f"part{i}{ext}")
            urls = [s["url"], *(s.get("backup") or [])]
            dl.download_stream(
                session, urls, dest,
                self._progress(task, consumed, total_all), cancel=task.cancel,
            )
            consumed += os.path.getsize(dest)
            paths.append(dest)

        out_path = unique_path(os.path.join(out_dir, base + ".mp4"))

        if mode == "mp4" and len(paths) == 1:
            task["status"] = "merging"
            task["stage"] = "写入文件"
            task["percent"] = 99.0
            self.save(force=True)
            shutil.move(paths[0], out_path)
        else:
            task["status"] = "merging"
            task["stage"] = "合并中"
            task["percent"] = 99.0
            self.save(force=True)
            if mode == "mp4":
                dl.concat_mp4(self.ffmpeg, paths, out_path, tmp_dir)
            else:
                dl.merge_to_mp4(self.ffmpeg, paths[0], paths[1] if len(paths) > 1 else None, out_path)

        self._finish(task, out_path, settings)

    def _cleanup_tmp(self, task: Task) -> None:
        shutil.rmtree(os.path.join(TMP_ROOT, task.id), ignore_errors=True)

    # ------------------------------------------------------------ 查询
    def snapshot(self) -> Dict[str, Any]:
        items = [self.tasks[i].public() for i in reversed(self.order[-300:]) if i in self.tasks]
        done = sum(1 for t in items if t["status"] == "done")
        running = sum(1 for t in items if t["status"] in RUNNING)
        return {"tasks": items, "stats": {"done": done, "running": running, "total": len(items)}}
