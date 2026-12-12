# -*- coding: utf-8 -*-
"""
多任务异步调度器与持久化历史引擎 (task_scheduler.py)
核心升级：
1. 完整任务生命周期管理：排队 / 下载 / 封装 / 暂停(断点续传) / 继续 / 重试 / 取消 / 删除 / 批量控制
2. 进程树级清理 (kill_process_tree) + 无黑窗运行 (CREATE_NO_WINDOW)，彻底消灭残留 ffmpeg 僵尸进程
3. 精准捕获终态产物路径：优先解析 --print after_move 标记与 [Merger]/[ExtractAudio] 真实落盘路径
4. 任务历史与断点状态持久化 (.ai_cache/tasks_history.json)，重启后完整保留历史与可续传队列
5. 全局实时聚合下载速率统计 + 30FPS 节流事件总线 + Windows 原生 Actionable Toast 通知
6. 完整保留尾部诊断日志，失败任务支持一键查看/复制错误上下文
"""

import os
import re
import json
import time
import queue
import threading
import subprocess
import uuid
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DOWNLOADS = os.path.join(BASE_DIR, "Downloads")
CACHE_DIR = os.path.join(BASE_DIR, ".ai_cache")
os.makedirs(DEFAULT_DOWNLOADS, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)
HISTORY_STORE_FILE = os.path.join(CACHE_DIR, "tasks_history.json")

try:
    from win11toast import toast
    HAS_WIN_TOAST = True
except Exception:
    HAS_WIN_TOAST = False

from core_engine import (
    FINAL_FILE_MARKER,
    build_ytdlp_cmd,
    cut_local_video_clip,
    detect_platform_name,
    kill_process_tree,
    popen_hidden,
)


def _parse_speed_to_bps(speed_str: str) -> float:
    """将 '12.4MiB/s' / '850KiB/s' / '3.2MB/s' 转换为字节每秒，用于全局聚合速率显示"""
    if not speed_str:
        return 0.0
    m = re.search(r"([0-9.]+)\s*([KMGT])?i?B/s", speed_str, re.IGNORECASE)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = (m.group(2) or "").upper()
    mult = {"": 1.0, "K": 1024.0, "M": 1024.0 ** 2, "G": 1024.0 ** 3, "T": 1024.0 ** 4}.get(unit, 1.0)
    return val * mult


def format_speed_bps(bps: float) -> str:
    if bps <= 1.0:
        return "0 B/s"
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if bps < 1024.0:
            return f"{bps:.1f} {unit}"
        bps /= 1024.0
    return f"{bps:.2f} TB/s"


class DownloadTask:
    def __init__(
        self,
        task_id: str,
        url: str,
        title: str = "视频加载中...",
        mode: str = "best",
        is_playlist: bool = False,
        section_start: str = "",
        section_end: str = "",
        output_dir: str = "",
        split_chapters: bool = False,
        sub_langs: str = "",
        sponsorblock: str = "",
        auto_send_ai: bool = False,
        platform: str = "",
        created_at: str = "",
        status: str = "queued",
        percent: float = 0.0,
        final_file_path: str = "",
        error_msg: str = "",
        total_size: str = "--",
    ):
        self.task_id = task_id
        self.url = url
        self.title = title
        self.mode = mode
        self.is_playlist = is_playlist
        self.section_start = section_start
        self.section_end = section_end
        self.output_dir = output_dir or DEFAULT_DOWNLOADS
        self.split_chapters = split_chapters
        self.sub_langs = sub_langs
        self.sponsorblock = sponsorblock
        self.auto_send_ai = auto_send_ai
        self.platform = platform or detect_platform_name(url)

        self.status = status  # queued, parsing, downloading, postprocessing, paused, completed, error, cancelled
        self.percent = percent
        self.speed = "--"
        self.speed_bps = 0.0
        self.total_size = total_size
        self.eta = "--"
        self.error_msg = error_msg
        self.created_at = created_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.final_file_path = final_file_path
        self.logs: List[str] = []

        self.process: Optional[subprocess.Popen] = None
        self.cancel_event = threading.Event()
        self.pause_requested = False

    def append_log(self, line: str):
        if line:
            self.logs.append(line)
            if len(self.logs) > 50:
                self.logs = self.logs[-50:]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "url": self.url,
            "title": self.title,
            "mode": self.mode,
            "platform": self.platform,
            "is_playlist": self.is_playlist,
            "section_start": self.section_start,
            "section_end": self.section_end,
            "output_dir": self.output_dir,
            "split_chapters": self.split_chapters,
            "sub_langs": self.sub_langs,
            "sponsorblock": self.sponsorblock,
            "auto_send_ai": self.auto_send_ai,
            "status": self.status,
            "percent": round(self.percent, 2),
            "speed": self.speed,
            "speed_bps": self.speed_bps,
            "total_size": self.total_size,
            "eta": self.eta,
            "created_at": self.created_at,
            "final_file_path": self.final_file_path,
            "error_msg": self.error_msg,
            "logs": list(self.logs[-15:]),
        }

    def to_persist_dict(self) -> Dict[str, Any]:
        d = self.to_dict()
        d.pop("logs", None)
        d.pop("speed_bps", None)
        return d

    @classmethod
    def from_persist_dict(cls, d: Dict[str, Any]) -> "DownloadTask":
        st = d.get("status", "paused")
        # 上次退出时尚在进行中的任务，重启后标记为 paused 以便用户一键续传
        if st in ("queued", "parsing", "downloading", "postprocessing"):
            st = "paused"
        return cls(
            task_id=d["task_id"],
            url=d["url"],
            title=d.get("title", "历史任务"),
            mode=d.get("mode", "best"),
            is_playlist=bool(d.get("is_playlist", False)),
            section_start=d.get("section_start", ""),
            section_end=d.get("section_end", ""),
            output_dir=d.get("output_dir", DEFAULT_DOWNLOADS),
            split_chapters=bool(d.get("split_chapters", False)),
            sub_langs=d.get("sub_langs", ""),
            sponsorblock=d.get("sponsorblock", ""),
            auto_send_ai=False,
            platform=d.get("platform", ""),
            created_at=d.get("created_at", ""),
            status=st,
            percent=float(d.get("percent", 0.0)),
            final_file_path=d.get("final_file_path", ""),
            error_msg=d.get("error_msg", ""),
            total_size=d.get("total_size", "--"),
        )


class TaskScheduler:
    def __init__(
        self,
        config: Dict[str, Any],
        on_task_update_callback: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
        on_task_completed_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
        persist_history: bool = True,
    ):
        self.config = config
        self.on_task_update = on_task_update_callback
        self.on_task_completed = on_task_completed_callback
        self.persist_history = persist_history

        self.tasks: Dict[str, DownloadTask] = {}
        self.task_order: List[str] = []  # 最新在前
        self.tasks_lock = threading.Lock()

        self.parse_queue: "queue.Queue[DownloadTask]" = queue.Queue()
        self.download_queue: "queue.Queue[DownloadTask]" = queue.Queue()

        self.active_downloads_count = 0
        self.active_lock = threading.Lock()
        self.running = True

        self.dirty_tasks = set()
        self.dirty_lock = threading.Lock()
        self._last_save_ts = 0.0

        if self.persist_history:
            self._load_persisted_tasks()

        self.dispatch_thread = threading.Thread(target=self._dispatch_loop, daemon=True)
        self.dispatch_thread.start()

        self.flush_thread = threading.Thread(target=self._throttle_flush_loop, daemon=True)
        self.flush_thread.start()

    # ----------------- 持久化历史 -----------------

    def _load_persisted_tasks(self):
        if not os.path.exists(HISTORY_STORE_FILE):
            return
        try:
            with open(HISTORY_STORE_FILE, "r", encoding="utf-8") as f:
                raw_list = json.load(f)
            if not isinstance(raw_list, list):
                return
            with self.tasks_lock:
                for item in raw_list[:100]:
                    if not isinstance(item, dict) or not item.get("task_id") or not item.get("url"):
                        continue
                    t = DownloadTask.from_persist_dict(item)
                    self.tasks[t.task_id] = t
                    self.task_order.append(t.task_id)
        except Exception:
            pass

    def save_persisted_tasks(self, force: bool = False):
        if not self.persist_history:
            return
        now = time.time()
        if not force and (now - self._last_save_ts < 1.5):
            return
        self._last_save_ts = now
        try:
            with self.tasks_lock:
                items = [
                    self.tasks[tid].to_persist_dict()
                    for tid in self.task_order[:100]
                    if tid in self.tasks
                ]
            tmp_path = HISTORY_STORE_FILE + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, HISTORY_STORE_FILE)
        except Exception:
            pass

    def get_all_snapshots(self) -> List[Dict[str, Any]]:
        with self.tasks_lock:
            return [self.tasks[tid].to_dict() for tid in self.task_order if tid in self.tasks]

    def get_task_snapshot(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self.tasks_lock:
            t = self.tasks.get(task_id)
            return t.to_dict() if t else None

    def get_stats(self) -> Dict[str, Any]:
        active = queued = completed = failed = paused = 0
        total_bps = 0.0
        with self.tasks_lock:
            for t in self.tasks.values():
                if t.status in ("downloading", "postprocessing", "parsing"):
                    active += 1
                    total_bps += t.speed_bps
                elif t.status == "queued":
                    queued += 1
                elif t.status == "completed":
                    completed += 1
                elif t.status == "error":
                    failed += 1
                elif t.status == "paused":
                    paused += 1
        return {
            "total": len(self.tasks),
            "active": active,
            "queued": queued,
            "paused": paused,
            "completed": completed,
            "failed": failed,
            "total_speed_bps": total_bps,
            "total_speed_str": format_speed_bps(total_bps),
        }

    # ----------------- 事件总线 -----------------

    def mark_dirty(self, task_id: str):
        with self.dirty_lock:
            self.dirty_tasks.add(task_id)

    def _throttle_flush_loop(self):
        """每 33ms (~30FPS) 批量推送一次有更新的任务状态，杜绝刷屏卡死 UI"""
        while self.running:
            time.sleep(0.033)
            with self.dirty_lock:
                if not self.dirty_tasks:
                    continue
                ids_to_flush = list(self.dirty_tasks)
                self.dirty_tasks.clear()

            if self.on_task_update:
                with self.tasks_lock:
                    snapshots = [self.tasks[tid].to_dict() for tid in ids_to_flush if tid in self.tasks]
                if snapshots:
                    try:
                        self.on_task_update(snapshots)
                    except Exception:
                        pass

    # ----------------- 任务生命周期控制 -----------------

    def add_task(
        self,
        url: str,
        mode: str = "best",
        is_playlist: bool = False,
        section_start: str = "",
        section_end: str = "",
        title: str = "视频解析中...",
        split_chapters: bool = False,
        sub_langs: str = "",
        sponsorblock: str = "",
        auto_send_ai: bool = False,
        output_dir: str = "",
    ) -> str:
        task_id = str(uuid.uuid4())[:8]
        task = DownloadTask(
            task_id=task_id,
            url=url.strip(),
            title=title,
            mode=mode,
            is_playlist=is_playlist,
            section_start=section_start,
            section_end=section_end,
            output_dir=output_dir or self.config.get("output_dir", DEFAULT_DOWNLOADS),
            split_chapters=split_chapters,
            sub_langs=sub_langs,
            sponsorblock=sponsorblock,
            auto_send_ai=auto_send_ai,
        )
        with self.tasks_lock:
            self.tasks[task_id] = task
            self.task_order.insert(0, task_id)

        self.save_persisted_tasks(force=True)
        self.mark_dirty(task_id)
        self.download_queue.put(task)
        return task_id

    def pause_task(self, task_id: str):
        proc_to_kill = None
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task or task.status in ("completed", "paused", "cancelled"):
                return
            task.pause_requested = True
            task.cancel_event.set()
            task.status = "paused"
            task.speed = "已暂停"
            task.speed_bps = 0.0
            task.eta = "--"
            proc_to_kill = task.process
        if proc_to_kill:
            kill_process_tree(proc_to_kill)
        self.save_persisted_tasks(force=True)
        self.mark_dirty(task_id)

    def resume_task(self, task_id: str):
        task_to_queue = None
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task or task.status in ("queued", "downloading", "postprocessing", "completed"):
                return
            task.pause_requested = False
            task.cancel_event = threading.Event()
            task.status = "queued"
            task.error_msg = ""
            task.speed = "等待续传"
            task.speed_bps = 0.0
            task.eta = "--"
            task_to_queue = task
        if task_to_queue:
            self.save_persisted_tasks(force=True)
            self.mark_dirty(task_id)
            self.download_queue.put(task_to_queue)

    def retry_task(self, task_id: str):
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if task and task.status in ("error", "cancelled", "paused"):
                task.percent = 0.0 if task.status == "error" else task.percent
                task.logs.clear()
        self.resume_task(task_id)

    def cancel_task(self, task_id: str):
        proc_to_kill = None
        with self.tasks_lock:
            task = self.tasks.get(task_id)
            if not task:
                return
            task.pause_requested = False
            task.cancel_event.set()
            task.status = "cancelled"
            task.speed = "--"
            task.speed_bps = 0.0
            task.eta = "--"
            proc_to_kill = task.process
        if proc_to_kill:
            kill_process_tree(proc_to_kill)
        self.save_persisted_tasks(force=True)
        self.mark_dirty(task_id)

    def remove_task(self, task_id: str):
        proc_to_kill = None
        with self.tasks_lock:
            task = self.tasks.pop(task_id, None)
            if task_id in self.task_order:
                self.task_order.remove(task_id)
            if task:
                task.cancel_event.set()
                proc_to_kill = task.process
        if proc_to_kill:
            kill_process_tree(proc_to_kill)
        self.save_persisted_tasks(force=True)

    def pause_all(self):
        with self.tasks_lock:
            tids = [tid for tid, t in self.tasks.items() if t.status in ("queued", "downloading", "parsing")]
        for tid in tids:
            self.pause_task(tid)

    def resume_all(self):
        with self.tasks_lock:
            tids = [tid for tid in reversed(self.task_order) if tid in self.tasks and self.tasks[tid].status == "paused"]
        for tid in tids:
            self.resume_task(tid)

    def retry_all_failed(self):
        with self.tasks_lock:
            tids = [tid for tid in reversed(self.task_order) if tid in self.tasks and self.tasks[tid].status == "error"]
        for tid in tids:
            self.retry_task(tid)

    def clear_completed(self) -> List[str]:
        removed = []
        with self.tasks_lock:
            for tid in list(self.task_order):
                t = self.tasks.get(tid)
                if t and t.status in ("completed", "cancelled"):
                    self.tasks.pop(tid, None)
                    self.task_order.remove(tid)
                    removed.append(tid)
        self.save_persisted_tasks(force=True)
        return removed

    def shutdown(self):
        """应用退出时安全清理全部子进程并持久化任务历史"""
        self.running = False
        procs = []
        with self.tasks_lock:
            for t in self.tasks.values():
                if t.status in ("queued", "parsing", "downloading", "postprocessing"):
                    t.cancel_event.set()
                    t.status = "paused"
                    if t.process:
                        procs.append(t.process)
        for p in procs:
            kill_process_tree(p)
        self.save_persisted_tasks(force=True)

    # ----------------- 调度执行循环 -----------------

    def _parse_title_from_output(self, task: DownloadTask, filepath: str):
        placeholder_prefixes = ("视频解析中", "视频加载中", "在线流媒体", "在线视频", "http://", "https://")
        if not task.title or task.title.startswith(placeholder_prefixes):
            base = os.path.splitext(os.path.basename(filepath))[0]
            clean = re.sub(r"\s*\[[A-Za-z0-9_-]{6,}\]$", "", base).strip()
            if clean:
                task.title = clean

    def _dispatch_loop(self):
        while self.running:
            time.sleep(0.1)
            try:
                max_dl = max(1, int(self.config.get("max_concurrent_downloads", 3) or 3))
            except Exception:
                max_dl = 3

            with self.active_lock:
                if self.active_downloads_count >= max_dl:
                    continue

            try:
                task = self.download_queue.get_nowait()
            except queue.Empty:
                continue

            with self.tasks_lock:
                if task.status in ("cancelled", "paused") or task.task_id not in self.tasks:
                    continue

            with self.active_lock:
                self.active_downloads_count += 1

            threading.Thread(target=self._run_download_task, args=(task,), daemon=True).start()

    def _finalize_task(self, task: DownloadTask, ok: bool, err_msg: str = ""):
        completed_snap = None
        with self.tasks_lock:
            task.process = None
            task.speed_bps = 0.0
            if task.pause_requested:
                task.status = "paused"
                task.speed = "已暂停"
                task.eta = "--"
            elif task.status == "cancelled" or task.cancel_event.is_set():
                task.status = "cancelled"
                task.speed = "--"
                task.eta = "--"
            elif ok:
                task.status = "completed"
                task.percent = 100.0
                task.speed = "已就绪"
                task.eta = "00:00"
                task.error_msg = ""
                completed_snap = task.to_dict()
                self.trigger_system_notification(task)
            else:
                task.status = "error"
                task.speed = "--"
                task.eta = "--"
                if err_msg:
                    task.error_msg = err_msg[:220]
                elif not task.error_msg:
                    task.error_msg = "任务执行异常退出"

        self.save_persisted_tasks(force=True)
        self.mark_dirty(task.task_id)

        if completed_snap and self.on_task_completed:
            try:
                self.on_task_completed(completed_snap)
            except Exception:
                pass

    def _run_download_task(self, task: DownloadTask):
        with self.tasks_lock:
            task.status = "downloading"
            task.speed = "连接中..."
        self.mark_dirty(task.task_id)

        try:
            # 分流 1：本地文件直接走 FFmpeg 精准/硬件加速切片
            if os.path.exists(task.url):
                self._run_local_clip_task(task)
                return

            # 分流 2：抖音走原生穿透嗅探下载器
            from smart_download_dispatcher import is_douyin_url, download_douyin_video
            if is_douyin_url(task.url):
                def prog_cb(pct, msg):
                    task.percent = float(pct)
                    task.speed = str(msg)
                    task.speed_bps = _parse_speed_to_bps(str(msg))
                    self.mark_dirty(task.task_id)

                ok, out_path, final_title = download_douyin_video(
                    task.url,
                    output_dir=task.output_dir,
                    progress_callback=prog_cb,
                    cancel_event=task.cancel_event,
                )
                if ok:
                    task.title = final_title or task.title
                    task.final_file_path = out_path
                self._finalize_task(task, ok, "" if ok else (out_path or "抖音嗅探下载失败"))
                return

            # 分流 3：通用流媒体走 yt-dlp 高速分片下载引擎
            self._run_ytdlp_task(task)
        finally:
            with self.active_lock:
                self.active_downloads_count = max(0, self.active_downloads_count - 1)

    def _run_local_clip_task(self, task: DownloadTask):
        def parse_time_to_sec(t_str: str) -> float:
            if not t_str:
                return 0.0
            parts = t_str.strip().split(":")
            if len(parts) == 3:
                return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
            if len(parts) == 2:
                return float(parts[0]) * 60 + float(parts[1])
            return float(parts[0])

        st = parse_time_to_sec(task.section_start)
        et = parse_time_to_sec(task.section_end)
        safe_title = re.sub(r'[\\/*?:"<>|]', "", task.title).strip()[:90] or f"clip_{task.task_id}"
        out_path = os.path.join(task.output_dir, f"{safe_title}.mp4")

        def on_prog(pct, text):
            task.percent = float(pct)
            task.speed = text
            self.mark_dirty(task.task_id)

        hw_pref = self.config.get("hw_encoder", "auto")
        ok, res_path = cut_local_video_clip(
            task.url, st, et,
            output_file=out_path,
            accurate=True,
            hw_encoder=hw_pref,
            progress_callback=on_prog,
            cancel_event=task.cancel_event,
        )
        if ok and res_path:
            task.final_file_path = res_path
        self._finalize_task(task, ok, "" if ok else (str(res_path) or "本地切片失败"))

    def _run_ytdlp_task(self, task: DownloadTask):
        task_spec = {
            "url": task.url,
            "mode": task.mode,
            "is_playlist": task.is_playlist,
            "section_start": task.section_start,
            "section_end": task.section_end,
            "output_dir": task.output_dir,
            "split_chapters": task.split_chapters,
            "sub_langs": task.sub_langs,
            "sponsorblock": task.sponsorblock,
        }
        cmd = build_ytdlp_cmd(task_spec, self.config)

        prog_regex = re.compile(
            r"\[download\]\s+([0-9.]+)%\s+of\s+~?\s*([0-9.]+\s*[KMGT]?i?B)\s+"
            r"(?:at\s+([0-9.]+\s*[KMGT]?i?B/s|Unknown\s*\S*/s|Unknown)\s+)?"
            r"(?:ETA\s+([0-9:]+|Unknown))?"
        )
        pct_only_regex = re.compile(r"\[download\]\s+([0-9.]+)%")
        dest_regex = re.compile(r"\[download\]\s+Destination:\s+(.+)")
        already_regex = re.compile(r"\[download\]\s+(.+)\s+has already been downloaded")
        merger_regex = re.compile(r'\[Merger\]\s+Merging formats into\s+"(.+)"')
        extract_regex = re.compile(r"\[ExtractAudio\]\s+Destination:\s+(.+)")

        rc = 1
        try:
            proc = popen_hidden(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            task.process = proc

            if proc.stdout:
                for raw_line in proc.stdout:
                    if task.cancel_event.is_set():
                        kill_process_tree(proc)
                        break
                    line = raw_line.strip()
                    if not line:
                        continue
                    task.append_log(line)

                    # 最权威的终态产物路径 (--print after_move:)
                    if line.startswith(FINAL_FILE_MARKER):
                        fpath = line[len(FINAL_FILE_MARKER):].strip()
                        if fpath:
                            task.final_file_path = fpath
                            self._parse_title_from_output(task, fpath)
                            self.mark_dirty(task.task_id)
                        continue

                    m_prog = prog_regex.search(line)
                    if m_prog:
                        task.percent = float(m_prog.group(1))
                        task.total_size = m_prog.group(2).replace(" ", "")
                        if m_prog.group(3):
                            sp = m_prog.group(3).replace(" ", "")
                            task.speed = sp
                            task.speed_bps = _parse_speed_to_bps(sp)
                        if m_prog.group(4):
                            task.eta = m_prog.group(4)
                        self.mark_dirty(task.task_id)
                    else:
                        m_pct = pct_only_regex.search(line)
                        if m_pct:
                            task.percent = float(m_pct.group(1))
                            self.mark_dirty(task.task_id)

                    if "[Merger]" in line or "[ffmpeg]" in line or "[ExtractAudio]" in line or "[EmbedSubtitle]" in line:
                        task.status = "postprocessing"
                        task.speed = "音画封装中"
                        task.speed_bps = 0.0
                        self.mark_dirty(task.task_id)

                    m_merge = merger_regex.search(line)
                    if m_merge:
                        task.final_file_path = m_merge.group(1).strip()
                        self._parse_title_from_output(task, task.final_file_path)

                    m_ext = extract_regex.search(line)
                    if m_ext:
                        task.final_file_path = m_ext.group(1).strip()
                        self._parse_title_from_output(task, task.final_file_path)

                    m_dest = dest_regex.search(line)
                    if m_dest:
                        cand = m_dest.group(1).strip()
                        if not task.final_file_path:
                            task.final_file_path = cand
                        self._parse_title_from_output(task, cand)

                    m_alr = already_regex.search(line)
                    if m_alr:
                        task.final_file_path = m_alr.group(1).strip()
                        self._parse_title_from_output(task, task.final_file_path)

                    if line.startswith("ERROR:"):
                        task.error_msg = line[6:].strip()[:220]

            proc.wait()
            rc = proc.returncode
        except Exception as e:
            task.error_msg = str(e)[:220]
            rc = 1

        # 如果 final_file_path 被封装成 .mp4 后原临时扩展名已不存在，尝试同名 .mp4 兜底定位
        if rc == 0 and task.final_file_path and not os.path.exists(task.final_file_path):
            base_no_f = re.sub(r"\.f\d+$", "", os.path.splitext(task.final_file_path)[0])
            for ext in (".mp4", ".mkv", ".mp3", ".m4a", ".opus", ".flac", ".wav", ".webm"):
                cand = base_no_f + ext
                if os.path.exists(cand):
                    task.final_file_path = cand
                    break

        self._finalize_task(task, rc == 0, task.error_msg or (f"下载进程异常退出 (code {rc})" if rc != 0 else ""))

    def trigger_system_notification(self, task: DownloadTask):
        if not HAS_WIN_TOAST or not self.config.get("enable_notifications", True):
            return
        try:
            target_dir = os.path.dirname(task.final_file_path) if (task.final_file_path and os.path.exists(task.final_file_path)) else task.output_dir
            toast_text = f"【{task.title[:34]}】已处理完成"
            threading.Thread(
                target=lambda: toast(
                    "YouTube Pro 视听工作站",
                    toast_text,
                    buttons=[{"activationType": "protocol", "arguments": f"file:///{target_dir}", "content": "打开所在文件夹"}],
                ),
                daemon=True,
            ).start()
        except Exception:
            pass
