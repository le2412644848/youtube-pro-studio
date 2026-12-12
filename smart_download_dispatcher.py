# -*- coding: utf-8 -*-
"""
万能智能下载适配器 (smart_download_dispatcher.py)
核心升级：
1. 抖音原生穿透嗅探器：自动识别最高画质真实视频轨 + 音频轨（按 Content-Length 择优，不再误选低码预览流）
2. 完整支持取消令牌 (cancel_event) 与百分比/速率实时回调
3. Windows 无黑窗封装 (CREATE_NO_WINDOW) 与异常自动临时文件清理
"""

import os
import re
import time
import uuid
import shutil
import subprocess
import threading
import urllib.request
from typing import Tuple, Optional, Callable, List

from core_engine import run_hidden

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DOWNLOADS = os.path.join(BASE_DIR, "Downloads")
os.makedirs(DEFAULT_DOWNLOADS, exist_ok=True)


def is_douyin_url(url: str) -> bool:
    u = (url or "").lower()
    return "douyin.com" in u or "iesdouyin.com" in u


def download_douyin_video(
    url: str,
    output_dir: str = DEFAULT_DOWNLOADS,
    progress_callback: Optional[Callable] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str, str]:
    """
    抖音全自动化原生穿透下载器：捕获最高画质视频流 + 音轨无损合并
    progress_callback 支持 1 参 callback(msg) 或 2 参 callback(percent, msg)
    """
    def _emit(pct: float, msg: str):
        if not progress_callback:
            return
        try:
            progress_callback(pct, msg)
        except TypeError:
            progress_callback(msg)

    _emit(5.0, "启动原生穿透嗅探，自动绕过抖音 403 风控...")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False, "未安装 Playwright，无法执行抖音流嗅探", ""

    video_candidates: List[Tuple[int, str]] = []
    audio_candidates: List[Tuple[int, str]] = []
    page_title = "抖音精彩视频"

    def handle_response(response):
        u = response.url
        if "douyinvod.com" not in u and "aweme/v1/play" not in u:
            return
        try:
            cl = int(response.headers.get("content-length") or 0)
        except Exception:
            cl = 0
        ctype = (response.headers.get("content-type") or "").lower()

        if "tos-cn-vd" in u or "audio" in ctype:
            audio_candidates.append((cl, u))
        elif "tos-cn-ve" in u or "tos-cn-v" in u or "video" in ctype or "aweme/v1/play" in u:
            video_candidates.append((cl, u))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
        )
        page = context.new_page()
        page.on("response", handle_response)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=22000)
            for _ in range(10):
                if cancel_event and cancel_event.is_set():
                    return False, "任务已取消", ""
                page.wait_for_timeout(450)
                if video_candidates and audio_candidates:
                    break
            t = page.title()
            if t:
                t_clean = re.sub(r"#\S+", "", t).replace("- 抖音", "").replace("抖音", "").strip(" -_|")
                if t_clean:
                    page_title = t_clean
        except Exception:
            pass
        finally:
            browser.close()

    if cancel_event and cancel_event.is_set():
        return False, "任务已取消", ""

    if not video_candidates:
        return False, "未能捕获到抖音视频媒体流（链接可能已失效或需滑动验证）", ""

    # 优先挑选体积最大（最高码率/画质）的流
    video_candidates.sort(key=lambda x: x[0], reverse=True)
    video_stream_url = video_candidates[0][1]

    audio_stream_url = None
    if audio_candidates:
        audio_candidates.sort(key=lambda x: x[0], reverse=True)
        audio_stream_url = audio_candidates[0][1]

    safe_title = re.sub(r'[\\/*?:"<>|\n\r]', "", page_title).strip()[:80] or "抖音视频"
    os.makedirs(output_dir, exist_ok=True)
    output_mp4 = os.path.join(output_dir, f"{safe_title}.mp4")

    os.makedirs(os.path.join(BASE_DIR, ".ai_cache"), exist_ok=True)
    uid = uuid.uuid4().hex[:8]
    temp_v = os.path.join(BASE_DIR, ".ai_cache", f"temp_v_{uid}.mp4")
    temp_a = os.path.join(BASE_DIR, ".ai_cache", f"temp_a_{uid}.m4a")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Referer": "https://www.douyin.com/",
    }

    def _stream_download(stream_url: str, dest_path: str, tag: str, pct_base: float, pct_span: float) -> bool:
        req = urllib.request.Request(stream_url, headers=headers)
        last_report = 0.0
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=30) as r, open(dest_path, "wb") as f:
                total = 0
                try:
                    content_length = int(r.headers.get("Content-Length") or 0)
                except ValueError:
                    content_length = 0
                while True:
                    if cancel_event and cancel_event.is_set():
                        return False
                    chunk = r.read(512 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    total += len(chunk)
                    now = time.time()
                    if now - last_report >= 0.35:
                        last_report = now
                        speed_mb = (total / 1048576.0) / max(0.1, now - t0)
                        if content_length > 0:
                            ratio = min(1.0, total / content_length)
                            _emit(
                                pct_base + ratio * pct_span,
                                f"{tag} {total / 1048576:.1f}/{content_length / 1048576:.1f}MB · {speed_mb:.1f}MB/s",
                            )
                        else:
                            _emit(pct_base + pct_span * 0.5, f"{tag} {total / 1048576:.1f}MB · {speed_mb:.1f}MB/s")
            return os.path.exists(dest_path) and os.path.getsize(dest_path) > 0
        except Exception:
            return False

    _emit(15.0, "正在高速拉取高清画面轨...")
    if not _stream_download(video_stream_url, temp_v, "画面轨", 15.0, 60.0):
        _cleanup_temp(temp_v, temp_a)
        return False, ("任务已取消" if (cancel_event and cancel_event.is_set()) else "视频轨下载失败"), ""

    if audio_stream_url:
        _emit(76.0, "正在拉取无损音频轨...")
        has_audio = _stream_download(audio_stream_url, temp_a, "音频轨", 76.0, 14.0)
        if cancel_event and cancel_event.is_set():
            _cleanup_temp(temp_v, temp_a)
            return False, "任务已取消", ""
        if has_audio:
            _emit(92.0, "正在无损封装音画轨道...")
            cmd = [
                "ffmpeg", "-y", "-i", temp_v, "-i", temp_a,
                "-c:v", "copy", "-c:a", "copy",
                "-movflags", "+faststart",
                output_mp4,
            ]
            r = run_hidden(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode != 0 or not os.path.exists(output_mp4):
                _emit(96.0, "音轨封装异常，已保留主视频轨")
                shutil.move(temp_v, output_mp4)
            _cleanup_temp(temp_v, temp_a)
        else:
            shutil.move(temp_v, output_mp4)
            _cleanup_temp(temp_v, temp_a)
    else:
        shutil.move(temp_v, output_mp4)

    if not os.path.exists(output_mp4) or os.path.getsize(output_mp4) == 0:
        _cleanup_temp(temp_v, temp_a)
        return False, "下载产物写入失败", ""

    _emit(100.0, "已就绪")
    return True, output_mp4, safe_title


def _cleanup_temp(*paths):
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except Exception:
            pass
