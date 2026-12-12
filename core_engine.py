# -*- coding: utf-8 -*-
"""
YouTube Pro 极速下载与多媒体引擎 (core_engine.py)
核心能力：
1. 10MB 分块 Range 切片加速与多流精准选型（真 4K/2K/HDR 原画 vs 通用 H.264 MP4 vs 自定义流 ID）
2. 硬件加速编码器自动探测与无感降级（AMD AMF / NVIDIA NVENC / Intel QSV / CPU libx264）
3. 全流程无黑窗子进程沙箱 (CREATE_NO_WINDOW) + 完整进程树清理 (kill_process_tree)
4. 浏览器 Cookie 桥接 + PO Token + SponsorBlock + 章节/封面/元数据内嵌 + 限速控制
5. 在线流媒体深度解析（可用清晰度列表/预计体积/字幕语言/视频章节/播单条目）
6. 创作者交付与转码工坊（实时进度汇报）：
   - 微信 / Discord / 自定义 MB 精准压制
   - 高保真调色板 GIF / 动图 WebP 导出
   - 通用音视频转码与响度标准化 (EBU R128 loudnorm)
   - 任意时间点无损高清截帧
   - 外科手术级本地精准/无损切片
   - 剪映级 4 风格自适应花字/卡拉OK/双语字幕烧录
"""

import os
import sys
import re
import json
import time
import shutil
import threading
import subprocess
from typing import Any, Callable, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DOWNLOADS = os.path.join(BASE_DIR, "Downloads")
os.makedirs(DEFAULT_DOWNLOADS, exist_ok=True)

FF_DIR = os.environ.get("FFMPEG_DIR") or os.path.join(BASE_DIR, "ffmpeg")
if os.path.isdir(FF_DIR) and FF_DIR not in os.environ.get("PATH", ""):
    os.environ["PATH"] = FF_DIR + os.pathsep + os.environ.get("PATH", "")

SUBPROCESS_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
FINAL_FILE_MARKER = "__YTDL_FINAL_FILE__:"


# ----------------- 子进程安全封装与进程树清理 -----------------

def popen_hidden(cmd: List[str], **kwargs) -> subprocess.Popen:
    if sys.platform == "win32":
        kwargs.setdefault("creationflags", SUBPROCESS_FLAGS)
    return subprocess.Popen(cmd, **kwargs)


def run_hidden(cmd: List[str], **kwargs) -> subprocess.CompletedProcess:
    if sys.platform == "win32":
        kwargs.setdefault("creationflags", SUBPROCESS_FLAGS)
    return subprocess.run(cmd, **kwargs)


def kill_process_tree(proc: Optional[subprocess.Popen]) -> None:
    """安全终止主进程及其所有子进程（如 yt-dlp 派生出的 ffmpeg），杜绝僵尸进程"""
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return

    pid = getattr(proc, "pid", None)
    if pid:
        try:
            import psutil
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
            for c in children:
                try:
                    c.terminate()
                except Exception:
                    pass
            try:
                parent.terminate()
            except Exception:
                pass
            gone, alive = psutil.wait_procs(children + [parent], timeout=2.0)
            for p in alive:
                try:
                    p.kill()
                except Exception:
                    pass
            return
        except Exception:
            pass

    if sys.platform == "win32" and pid:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=SUBPROCESS_FLAGS,
                timeout=4,
            )
            return
        except Exception:
            pass

    try:
        proc.terminate()
        proc.wait(timeout=2)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


# ----------------- GPU 硬件编码器探测与动态参数生成 -----------------

_hw_cache_lock = threading.Lock()
_hw_cache: Optional[Dict[str, Any]] = None


def _test_encoder_works(encoder_name: str) -> bool:
    """用 0.1s 空白帧实测硬件编码器是否真正在当前 GPU 驱动上可用"""
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1:r=25",
        "-c:v", encoder_name,
        "-f", "null", "-",
    ]
    try:
        r = run_hidden(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        return r.returncode == 0
    except Exception:
        return False


def detect_hw_encoders(force_refresh: bool = False) -> Dict[str, Any]:
    """
    自动探测当前机器真实可用的 H.264 / HEVC 硬件编码器（优先 NVENC > AMF > QSV > CPU）
    """
    global _hw_cache
    with _hw_cache_lock:
        if _hw_cache is not None and not force_refresh:
            return dict(_hw_cache)

        available_h264 = []
        available_hevc = []

        # 先查询 ffmpeg 编译支持的编码器清单，再逐个实测硬件握手
        listed = ""
        try:
            r = run_hidden(
                ["ffmpeg", "-hide_banner", "-encoders"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="ignore", timeout=5,
            )
            listed = r.stdout or ""
        except Exception:
            listed = ""

        for enc in ("h264_nvenc", "h264_amf", "h264_qsv"):
            if enc in listed and _test_encoder_works(enc):
                available_h264.append(enc)
        for enc in ("hevc_nvenc", "hevc_amf", "hevc_qsv"):
            if enc in listed and _test_encoder_works(enc):
                available_hevc.append(enc)

        best_h264 = available_h264[0] if available_h264 else "libx264"
        best_hevc = available_hevc[0] if available_hevc else "libx265"

        labels = {
            "h264_nvenc": "NVIDIA NVENC GPU 硬件加速",
            "h264_amf": "AMD AMF GPU 硬件加速",
            "h264_qsv": "Intel QuickSync 硬件加速",
            "libx264": "CPU libx264 通用编码",
        }
        _hw_cache = {
            "h264": available_h264,
            "hevc": available_hevc,
            "best_h264": best_h264,
            "best_hevc": best_hevc,
            "summary": labels.get(best_h264, best_h264),
        }
        return dict(_hw_cache)


def get_video_encode_args(
    hw_pref: str = "auto",
    crf: int = 20,
    preset: str = "veryfast",
    target_bitrate_k: Optional[int] = None,
    codec_family: str = "h264",
) -> Tuple[List[str], str]:
    """
    根据硬件偏好生成最优 FFmpeg 视频编码参数，返回 (args, selected_encoder)
    hw_pref: "auto" | "amf" | "nvenc" | "qsv" | "cpu"
    """
    pref = (hw_pref or "auto").strip().lower()
    selected = "libx264" if codec_family == "h264" else "libx265"

    if pref != "cpu":
        info = detect_hw_encoders()
        pool = info["h264"] if codec_family == "h264" else info["hevc"]
        if pref == "auto":
            selected = info["best_h264"] if codec_family == "h264" else info["best_hevc"]
        else:
            cand = f"{codec_family}_{pref}"
            if cand in pool:
                selected = cand

    if selected.endswith("_amf"):
        args = ["-c:v", selected, "-usage", "transcoding", "-quality", "balanced"]
        if target_bitrate_k:
            args.extend([
                "-rc", "vbr_peak",
                "-b:v", f"{target_bitrate_k}k",
                "-maxrate", f"{int(target_bitrate_k * 1.25)}k",
            ])
        else:
            qp = max(16, min(32, crf + 1))
            args.extend(["-rc", "cqp", "-qp_i", str(qp), "-qp_p", str(qp)])
        args.extend(["-pix_fmt", "yuv420p"])
        return args, selected

    if selected.endswith("_nvenc"):
        args = ["-c:v", selected, "-preset", "p4"]
        if target_bitrate_k:
            args.extend(["-b:v", f"{target_bitrate_k}k", "-maxrate", f"{int(target_bitrate_k * 1.25)}k"])
        else:
            args.extend(["-rc", "vbr", "-cq", str(crf)])
        args.extend(["-pix_fmt", "yuv420p"])
        return args, selected

    if selected.endswith("_qsv"):
        args = ["-c:v", selected, "-preset", "veryfast"]
        if target_bitrate_k:
            args.extend(["-b:v", f"{target_bitrate_k}k"])
        else:
            args.extend(["-global_quality", str(crf)])
        args.extend(["-pix_fmt", "yuv420p"])
        return args, selected

    # CPU fallback (libx264 / libx265)
    args = ["-c:v", selected, "-preset", preset]
    if target_bitrate_k:
        args.extend([
            "-b:v", f"{target_bitrate_k}k",
            "-maxrate", f"{int(target_bitrate_k * 1.3)}k",
            "-bufsize", f"{target_bitrate_k * 2}k",
        ])
    else:
        args.extend(["-crf", str(crf)])
    args.extend(["-pix_fmt", "yuv420p"])
    return args, selected


# ----------------- FFprobe 媒体信息探测与带进度 FFmpeg 运行器 -----------------

def probe_media_info(input_file: str) -> Dict[str, Any]:
    """一次性探测视频/音频完整技术参数"""
    result = {
        "duration": 0.0,
        "width": 1920,
        "height": 1080,
        "fps": 30.0,
        "vcodec": "",
        "acodec": "",
        "has_video": False,
        "has_audio": False,
        "size_bytes": 0,
        "bitrate_kbps": 0,
        "is_vertical": False,
    }
    if not input_file or not os.path.exists(input_file):
        return result
    try:
        result["size_bytes"] = os.path.getsize(input_file)
    except Exception:
        pass

    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_format", "-show_streams",
        input_file,
    ]
    try:
        r = run_hidden(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="ignore", timeout=10,
        )
        if r.returncode != 0 or not r.stdout:
            return result
        data = json.loads(r.stdout)
        fmt = data.get("format") or {}
        dur = float(fmt.get("duration") or 0.0)
        if dur > 0:
            result["duration"] = dur
        if fmt.get("bit_rate"):
            result["bitrate_kbps"] = int(float(fmt["bit_rate"]) / 1000)

        for st in data.get("streams") or []:
            ctype = st.get("codec_type")
            if ctype == "video" and not result["has_video"]:
                result["has_video"] = True
                result["width"] = int(st.get("width") or 1920)
                result["height"] = int(st.get("height") or 1080)
                result["vcodec"] = st.get("codec_name") or ""
                # 考虑竖屏旋转元数据
                rot = 0
                for sd in st.get("side_data_list") or []:
                    if "rotation" in sd:
                        rot = abs(int(sd["rotation"]))
                if rot in (90, 270):
                    result["width"], result["height"] = result["height"], result["width"]
                result["is_vertical"] = result["height"] > result["width"]

                fps_str = st.get("avg_frame_rate") or st.get("r_frame_rate") or "30/1"
                try:
                    num, den = fps_str.split("/")
                    if float(den) > 0:
                        fval = float(num) / float(den)
                        if 1.0 <= fval <= 240.0:
                            result["fps"] = round(fval, 3)
                except Exception:
                    pass
                if result["duration"] <= 0 and st.get("duration"):
                    result["duration"] = float(st["duration"])
            elif ctype == "audio" and not result["has_audio"]:
                result["has_audio"] = True
                result["acodec"] = st.get("codec_name") or ""
                if result["duration"] <= 0 and st.get("duration"):
                    result["duration"] = float(st["duration"])
    except Exception:
        pass
    return result


def probe_media_duration(input_file: str) -> Optional[float]:
    """ffprobe 探测媒体总时长（秒），失败返回 None"""
    info = probe_media_info(input_file)
    return info["duration"] if info["duration"] > 0 else None


def run_ffmpeg_with_progress(
    cmd: List[str],
    total_duration: Optional[float] = None,
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str]:
    """
    执行 FFmpeg 命令并实时解析 -progress pipe:1 输出，返回 (成功与否, 尾部错误诊断)
    progress_callback(percent_0_to_100, status_text)
    """
    # 在 -y 后或 ffmpeg 后注入 -progress pipe:1 -nostats
    full_cmd = list(cmd)
    if "-progress" not in full_cmd:
        insert_at = 1
        full_cmd[insert_at:insert_at] = ["-hide_banner", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]

    stderr_lines: List[str] = []
    proc = None
    try:
        proc = popen_hidden(
            full_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        def _drain_stderr():
            if proc.stderr:
                for ln in proc.stderr:
                    s = ln.strip()
                    if s:
                        stderr_lines.append(s)

        t_err = threading.Thread(target=_drain_stderr, daemon=True)
        t_err.start()

        cur_speed = ""
        last_report = 0.0
        if proc.stdout:
            for raw in proc.stdout:
                if cancel_event and cancel_event.is_set():
                    kill_process_tree(proc)
                    return False, "用户已取消任务"
                line = raw.strip()
                if line.startswith("speed="):
                    cur_speed = line.split("=", 1)[1].strip()
                elif line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                    val_s = line.split("=", 1)[1].strip()
                    if val_s.lstrip("-").isdigit():
                        sec = max(0.0, int(val_s) / 1_000_000.0)
                        now = time.time()
                        if progress_callback and (now - last_report >= 0.15):
                            last_report = now
                            if total_duration and total_duration > 0:
                                pct = min(99.5, (sec / total_duration) * 100.0)
                                sp = f" · {cur_speed}" if cur_speed and cur_speed != "N/A" else ""
                                progress_callback(pct, f"渲染中 {pct:.1f}%{sp}")
                            else:
                                progress_callback(0.0, f"已处理 {sec:.1f}s")
                elif line == "progress=end":
                    if progress_callback:
                        progress_callback(100.0, "封装完成")

        proc.wait()
        t_err.join(timeout=1.5)
        if proc.returncode == 0:
            return True, ""
        err_tail = " | ".join(stderr_lines[-3:]) if stderr_lines else f"FFmpeg 退出码 {proc.returncode}"
        return False, err_tail
    except Exception as e:
        kill_process_tree(proc)
        return False, str(e)


# ----------------- yt-dlp 命令构建与流媒体深度解析 -----------------

def detect_platform_name(url: str) -> str:
    u = (url or "").lower()
    if "youtube.com" in u or "youtu.be" in u:
        return "YouTube"
    if "bilibili.com" in u or "b23.tv" in u:
        return "Bilibili"
    if "douyin.com" in u or "iesdouyin.com" in u:
        return "抖音"
    if "tiktok.com" in u:
        return "TikTok"
    if "x.com" in u or "twitter.com" in u or "t.co" in u:
        return "X / Twitter"
    if "instagram.com" in u:
        return "Instagram"
    if "vimeo.com" in u:
        return "Vimeo"
    if "twitch.tv" in u:
        return "Twitch"
    if "xiaohongshu.com" in u or "xhslink.com" in u:
        return "小红书"
    if os.path.exists(url):
        return "本地素材"
    return "在线媒体"


def format_bytes(num_bytes: Optional[float]) -> str:
    if not num_bytes or num_bytes <= 0:
        return "未知大小"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.2f} TB"


def _curate_stream_options(info: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    从 yt-dlp --dump-json 的 formats 中提炼出像 4K Video Downloader+ 一样的清晰度选单
    返回 [{"label": ..., "mode": ..., "format_id": ..., "height": ..., "size_str": ...}, ...]
    """
    formats = info.get("formats") or []
    best_audio_size = 0
    for f in formats:
        if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none"):
            sz = f.get("filesize") or f.get("filesize_approx") or 0
            if sz > best_audio_size:
                best_audio_size = sz

    # 按高度分组，收集每个清晰度的最佳流
    height_best: Dict[int, Dict[str, Any]] = {}
    for f in formats:
        vcodec = f.get("vcodec") or "none"
        if vcodec == "none":
            continue
        h = int(f.get("height") or 0)
        if h < 240:
            continue
        fps = float(f.get("fps") or 0)
        tbr = float(f.get("tbr") or 0)
        sz = f.get("filesize") or f.get("filesize_approx") or 0
        # 若该流无音频，把最佳音轨体积估算加上
        has_aud = (f.get("acodec") or "none") != "none"
        est_sz = sz if has_aud else (sz + best_audio_size if sz > 0 else 0)
        prev = height_best.get(h)
        score = (fps, tbr, est_sz)
        if not prev or score > prev["_score"]:
            codec_tag = "AV1" if "av01" in vcodec else ("VP9" if "vp9" in vcodec or "vp09" in vcodec else ("HEVC" if "hev" in vcodec or "hvc" in vcodec else "H.264"))
            hdr_tag = " HDR" if (f.get("dynamic_range") and str(f.get("dynamic_range")).upper() != "SDR") else ""
            fps_tag = f" {int(round(fps))}fps" if fps >= 48 else ""
            height_best[h] = {
                "_score": score,
                "height": h,
                "format_id": f.get("format_id"),
                "has_audio": has_aud,
                "codec": codec_tag,
                "hdr": hdr_tag,
                "fps_tag": fps_tag,
                "est_size": est_sz,
            }

    options: List[Dict[str, Any]] = [
        {"label": "最高原画 (真 4K/2K/HDR 自动最佳编码)", "mode": "best", "format_id": ""},
        {"label": "最高兼容 MP4 (H.264 全设备/剪映秒开)", "mode": "best_h264", "format_id": ""},
    ]

    for h in sorted(height_best.keys(), reverse=True):
        item = height_best[h]
        res_name = "4K (2160p)" if h >= 2160 else ("2K (1440p)" if h >= 1440 else f"{h}p")
        sz_str = f" · ~{format_bytes(item['est_size'])}" if item["est_size"] > 0 else ""
        fid = item["format_id"]
        fmt_expr = fid if item["has_audio"] else f"{fid}+bestaudio/best[height<={h}]"
        options.append({
            "label": f"精准流: {res_name}{item['fps_tag']}{item['hdr']} [{item['codec']}]{sz_str}",
            "mode": f"custom:{fmt_expr}",
            "format_id": fmt_expr,
            "height": h,
        })

    options.extend([
        {"label": "限制最高 1080P (H.264 平衡体积)", "mode": "1080p", "format_id": ""},
        {"label": "限制 720P (省流轻量)", "mode": "720p", "format_id": ""},
        {"label": "发烧级 Opus 无损位流直出 (Format 251)", "mode": "opus", "format_id": ""},
        {"label": "纯音频 MP3 (320k 最高音质 + 封面)", "mode": "mp3", "format_id": ""},
        {"label": "纯音频 M4A (AAC 苹果/车载通用)", "mode": "m4a", "format_id": ""},
        {"label": "纯音频 FLAC (无损母带)", "mode": "flac", "format_id": ""},
    ])
    return options


def fetch_media_metadata(url: str, config: Optional[Dict[str, Any]] = None, allow_playlist: bool = False) -> Tuple[bool, Dict[str, Any]]:
    """
    深度解析在线视频或播单元数据（支持代理、Cookie、章节、可用流、可用字幕、播单条目）
    """
    cfg = config or {}
    platform = detect_platform_name(url)

    # 抖音走专用轻量元信息（避免 yt-dlp 403 长时间阻塞）
    if platform == "抖音":
        return True, {
            "is_playlist": False,
            "platform": "抖音",
            "title": "抖音短视频（入队后自动启用 Playwright 原生穿透捕获最高清流）",
            "uploader": "抖音创作者",
            "duration": 0,
            "view_count": 0,
            "upload_date": "",
            "thumbnail": "",
            "chapters": [],
            "subtitles": [],
            "stream_options": [
                {"label": "抖音原生最高清无水印流 (自动音画封装)", "mode": "best", "format_id": ""},
            ],
            "url": url,
        }

    from browser_cookie_bridge import get_cookie_cmd_args

    cmd = [sys.executable, "-m", "yt_dlp", "--dump-single-json", "--skip-download", "--no-warnings"]
    if allow_playlist:
        cmd.extend(["--yes-playlist", "--flat-playlist"])
    else:
        cmd.append("--no-playlist")

    if cfg.get("custom_proxy"):
        cmd.extend(["--proxy", cfg["custom_proxy"]])
    cmd.extend(get_cookie_cmd_args(cfg))
    cmd.extend(["--cache-dir", os.path.join(BASE_DIR, ".cache_signature")])

    pot_token = (cfg.get("youtube_po_token") or "").strip()
    if pot_token and platform == "YouTube":
        cmd.extend(["--extractor-args", f"youtube:player-client=web,mweb;po_token=web+{pot_token}"])

    cmd.append(url)

    try:
        proc = popen_hidden(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
        )
        out, err = proc.communicate(timeout=25)
        if proc.returncode != 0 or not out.strip():
            err_msg = (err.strip().splitlines()[-1] if err and err.strip() else "解析超时或受风控拦截")
            return False, {"error": err_msg[:200], "platform": platform}

        info = json.loads(out.splitlines()[0])

        # 播单判定
        if info.get("_type") == "playlist" and info.get("entries"):
            entries = []
            for idx, e in enumerate(info.get("entries") or [], 1):
                if not e:
                    continue
                e_url = e.get("url") or e.get("webpage_url") or ""
                if e_url and not e_url.startswith("http") and platform == "YouTube":
                    e_url = f"https://www.youtube.com/watch?v={e_url}"
                entries.append({
                    "index": idx,
                    "id": e.get("id", ""),
                    "title": e.get("title") or f"视频 #{idx}",
                    "duration": int(e.get("duration") or 0),
                    "url": e_url,
                })
            return True, {
                "is_playlist": True,
                "platform": platform,
                "title": info.get("title") or "在线播放列表",
                "uploader": info.get("uploader") or info.get("channel") or "未知频道",
                "entries": entries,
                "count": len(entries),
                "url": url,
            }

        # 单视频深度元数据
        chapters = []
        for ch in info.get("chapters") or []:
            chapters.append({
                "start_time": float(ch.get("start_time") or 0.0),
                "end_time": float(ch.get("end_time") or 0.0),
                "title": ch.get("title") or "章节",
            })

        # 可用字幕语言汇总
        sub_langs = []
        seen_langs = set()
        for src_key, tag in (("subtitles", "人工"), ("automatic_captions", "自动")):
            for lang in (info.get(src_key) or {}).keys():
                if lang.startswith(("zh", "en", "ja", "ko")) and lang not in seen_langs:
                    seen_langs.add(lang)
                    sub_langs.append(f"{lang} ({tag})")

        return True, {
            "is_playlist": False,
            "platform": platform,
            "id": info.get("id", ""),
            "title": info.get("title") or "在线视频",
            "uploader": info.get("uploader") or info.get("channel") or "未知频道",
            "duration": int(info.get("duration") or 0),
            "view_count": int(info.get("view_count") or 0),
            "upload_date": info.get("upload_date") or "",
            "thumbnail": info.get("thumbnail") or "",
            "chapters": chapters,
            "subtitles": sub_langs[:12],
            "stream_options": _curate_stream_options(info),
            "url": url,
        }
    except subprocess.TimeoutExpired:
        kill_process_tree(proc)
        return False, {"error": "元数据解析超时（可检查代理或直接入队下载）", "platform": platform}
    except Exception as e:
        return False, {"error": str(e)[:200], "platform": platform}


def build_ytdlp_cmd(task_spec: Dict[str, Any], config: Dict[str, Any]) -> List[str]:
    """
    根据任务描述规范与配置，生成高性能 yt-dlp 命令参数列表
    task_spec:
      - url: 视频地址
      - mode: "best" | "best_h264" | "2160p" | "1440p" | "1080p" | "720p" | "480p"
              | "opus" | "mp3" | "m4a" | "flac" | "wav" | "custom:<format_expr>"
      - is_playlist: bool
      - section_start: str (可选，如 "00:01:20" 或 "80")
      - section_end: str (可选，如 "00:03:45" 或 "225")
      - output_dir: str
      - split_chapters: bool (可选)
      - sub_langs: str (可选，如 "zh.*,en.*")
      - sponsorblock: str (可选覆盖 config: "off" | "mark" | "remove")
    """
    from browser_cookie_bridge import get_cookie_cmd_args

    out_dir = task_spec.get("output_dir") or config.get("output_dir", DEFAULT_DOWNLOADS)
    os.makedirs(out_dir, exist_ok=True)

    threads = max(1, min(16, int(config.get("concurrent_fragments", 8) or 8)))
    mode = task_spec.get("mode") or config.get("quality_mode", "best")

    cmd = [
        sys.executable, "-m", "yt_dlp",
        "-P", out_dir,
        "--newline",
        "--no-simulate",
        "--print", f"after_move:{FINAL_FILE_MARKER}%(filepath)s",
        "--http-chunk-size", "10485760",
        "--concurrent-fragments", str(threads),
        "--retries", "10",
        "--fragment-retries", "10",
        "--continue",
        "--no-mtime",
        "--windows-filenames",
    ]

    # 自定义代理
    proxy = (config.get("custom_proxy") or "").strip()
    if proxy:
        cmd.extend(["--proxy", proxy])

    # 浏览器 Cookie 桥接
    cmd.extend(get_cookie_cmd_args(config))

    # 速率限制 (如 "10M", "500K")
    rate_limit = (config.get("rate_limit") or "").strip()
    if rate_limit:
        cmd.extend(["-r", rate_limit])

    # 播单与单视频输出模板
    if task_spec.get("is_playlist", False):
        cmd.extend(["--yes-playlist", "-o", "%(playlist_title|播单)s/%(playlist_index)02d - %(title).120B.%(ext)s"])
    else:
        cmd.extend(["--no-playlist", "-o", "%(title).150B [%(id)s].%(ext)s"])

    # 流式时间段裁切 (Range-Stream Cropping)
    s_start = (task_spec.get("section_start") or "").strip()
    s_end = (task_spec.get("section_end") or "").strip()
    if s_start or s_end:
        s_start_val = s_start if s_start else "0"
        s_end_val = s_end if s_end else "inf"
        cmd.extend(["--download-sections", f"*{s_start_val}-{s_end_val}", "--force-keyframes-at-cuts"])

    # SponsorBlock 广告/片头跳过或标记
    sb_mode = (task_spec.get("sponsorblock") or config.get("sponsorblock_mode", "off") or "off").strip().lower()
    if sb_mode == "remove":
        cmd.extend(["--sponsorblock-remove", "sponsor,selfpromo,interaction"])
    elif sb_mode == "mark":
        cmd.extend(["--sponsorblock-mark", "all"])

    # 签名缓存与 YouTube PO Token
    cmd.extend(["--cache-dir", os.path.join(BASE_DIR, ".cache_signature")])
    pot_token = (config.get("youtube_po_token") or "").strip()
    if pot_token and detect_platform_name(task_spec.get("url", "")) == "YouTube":
        cmd.extend(["--extractor-args", f"youtube:player-client=web,mweb;po_token=web+{pot_token}"])

    embed_thumb = bool(config.get("embed_thumbnail", True))
    embed_subs = bool(config.get("embed_subs", True))
    embed_chapters = bool(config.get("embed_chapters", True))
    sub_langs = (task_spec.get("sub_langs") or config.get("sub_langs") or "zh.*,en.*").strip()

    is_audio_mode = mode in ("opus", "mp3", "m4a", "flac", "wav")

    if mode == "opus":
        cmd.extend([
            "-f", "251/bestaudio[acodec=opus]/bestaudio",
            "-x", "--audio-format", "opus",
            "--postprocessor-args", "ExtractAudio:-c:a copy",
            "--embed-metadata",
        ])
    elif mode == "mp3":
        cmd.extend(["-x", "--audio-format", "mp3", "--audio-quality", "0", "--embed-metadata"])
        if embed_thumb:
            cmd.append("--embed-thumbnail")
    elif mode == "m4a":
        cmd.extend(["-x", "--audio-format", "m4a", "--audio-quality", "0", "--embed-metadata"])
        if embed_thumb:
            cmd.append("--embed-thumbnail")
    elif mode == "flac":
        cmd.extend(["-x", "--audio-format", "flac", "--embed-metadata"])
        if embed_thumb:
            cmd.append("--embed-thumbnail")
    elif mode == "wav":
        cmd.extend(["-x", "--audio-format", "wav", "--embed-metadata"])
    else:
        if mode.startswith("custom:"):
            fmt_expr = mode.split("custom:", 1)[1].strip() or "bestvideo+bestaudio/best"
            cmd.extend(["-f", fmt_expr, "--merge-output-format", "mp4"])
        elif mode == "best_h264":
            cmd.extend([
                "-f", "bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[vcodec^=avc1]+bestaudio/bestvideo+bestaudio/best",
                "--merge-output-format", "mp4",
            ])
        elif mode == "2160p":
            cmd.extend([
                "-f", "bestvideo[height<=2160]+bestaudio/best[height<=2160]/best",
                "--merge-output-format", "mp4",
            ])
        elif mode == "1440p":
            cmd.extend([
                "-f", "bestvideo[height<=1440]+bestaudio/best[height<=1440]/best",
                "--merge-output-format", "mp4",
            ])
        elif mode == "1080p":
            cmd.extend([
                "-f", "bestvideo[height<=1080][vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
                "--merge-output-format", "mp4",
            ])
        elif mode == "720p":
            cmd.extend([
                "-f", "bestvideo[height<=720][vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best[height<=720]/best",
                "--merge-output-format", "mp4",
            ])
        elif mode == "480p":
            cmd.extend([
                "-f", "bestvideo[height<=480]+bestaudio/best[height<=480]/best",
                "--merge-output-format", "mp4",
            ])
        else:
            # 真原画：不强锁 avc1，完整保留 4K / 2K / 60fps / HDR，同时优先 MP4 封装
            cmd.extend([
                "-f", "bestvideo+bestaudio/best",
                "--merge-output-format", "mp4",
            ])

        cmd.append("--embed-metadata")
        if embed_chapters:
            cmd.append("--embed-chapters")
        if task_spec.get("split_chapters", False):
            cmd.append("--split-chapters")
        if embed_thumb:
            cmd.append("--embed-thumbnail")
        if embed_subs and sub_langs:
            cmd.extend(["--write-subs", "--write-auto-subs", "--sub-langs", sub_langs, "--embed-subs"])

    if not is_audio_mode and task_spec.get("subs_only"):
        cmd.append("--skip-download")

    cmd.append(task_spec["url"])
    return cmd


# ----------------- 交付工厂：后期制作与转码函数 -----------------

def compress_for_wechat(
    input_file: str,
    output_file: Optional[str] = None,
    target_mb: float = 24.0,
    hw_encoder: str = "auto",
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str]:
    """
    社交平台极速压缩（微信 24MB / Discord 10MB / 自定义体积），支持 GPU 硬件加速与实时进度
    """
    if not os.path.exists(input_file):
        return False, "输入文件不存在"

    if not output_file:
        base, _ = os.path.splitext(input_file)
        output_file = f"{base}_compact_{int(target_mb)}MB.mp4"

    info = probe_media_info(input_file)
    duration = info["duration"] if info["duration"] > 0 else 60.0

    # 预留 ~5% 封装容器开销
    effective_mb = max(1.0, float(target_mb) * 0.94)
    total_bitrate = int((effective_mb * 8192) / duration)
    audio_bitrate = 96 if total_bitrate >= 320 else 64
    video_bitrate = max(120, total_bitrate - audio_bitrate)

    # 低码率自动适配分辨率，避免高分辨率低码率出现马赛克
    max_edge = 1280 if video_bitrate >= 700 else (960 if video_bitrate >= 380 else 720)
    scale_vf = f"scale='if(gte(iw,ih),min({max_edge},iw),-2)':'if(gte(iw,ih),-2,min({max_edge},ih))'"

    for enc_mode in ([hw_encoder, "cpu"] if hw_encoder != "cpu" else ["cpu"]):
        v_args, _ = get_video_encode_args(hw_pref=enc_mode, target_bitrate_k=video_bitrate, preset="faster")
        cmd = [
            "ffmpeg", "-y", "-i", input_file,
            "-vf", scale_vf,
            *v_args,
            "-c:a", "aac", "-b:a", f"{audio_bitrate}k",
            "-movflags", "+faststart",
            output_file,
        ]
        ok, err = run_ffmpeg_with_progress(cmd, total_duration=duration, progress_callback=progress_callback, cancel_event=cancel_event)
        if ok and os.path.exists(output_file):
            return True, output_file
        if cancel_event and cancel_event.is_set():
            return False, "任务已取消"
    return False, err


def convert_to_high_quality_gif(
    input_file: str,
    output_file: Optional[str] = None,
    start_sec: float = 0.0,
    duration_sec: float = 5.0,
    fps: int = 15,
    width: int = 480,
    fmt: str = "gif",
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, Optional[str]]:
    """
    高保真调色板 GIF 或高压缩比动态 WebP 导出（单命令 filter_complex 零临时管道死锁）
    """
    if not os.path.exists(input_file):
        return False, "输入文件不存在"

    ext = ".webp" if fmt.lower() == "webp" else ".gif"
    if not output_file:
        base, _ = os.path.splitext(input_file)
        output_file = f"{base}_preview{ext}"

    if ext == ".webp":
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(max(0.0, start_sec)),
            "-t", str(max(0.5, duration_sec)),
            "-i", input_file,
            "-vf", f"fps={fps},scale={width}:-1:flags=lanczos",
            "-vcodec", "libwebp", "-lossless", "0", "-compression_level", "4",
            "-q:v", "78", "-loop", "0", "-an",
            output_file,
        ]
    else:
        vf = (
            f"fps={fps},scale={width}:-1:flags=lanczos,split[s0][s1];"
            f"[s0]palettegen=stats_mode=diff[p];"
            f"[s1][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle"
        )
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(max(0.0, start_sec)),
            "-t", str(max(0.5, duration_sec)),
            "-i", input_file,
            "-vf", vf,
            "-loop", "0",
            output_file,
        ]

    ok, err = run_ffmpeg_with_progress(
        cmd, total_duration=max(0.5, duration_sec),
        progress_callback=progress_callback, cancel_event=cancel_event,
    )
    return (ok and os.path.exists(output_file)), (output_file if ok else err)


def transcode_media(
    input_file: str,
    target_preset: str = "mp4_h264",
    output_file: Optional[str] = None,
    normalize_audio: bool = False,
    hw_encoder: str = "auto",
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str]:
    """
    通用音视频格式转换与广播级响度标准化 (EBU R128 loudnorm)
    target_preset:
      - mp4_h264: 通用高兼容 MP4 (H.264 + AAC)
      - mp4_hevc: 高压缩率 HEVC/H.265 MP4 (体积减半)
      - mp3_320:  320kbps MP3 音频提取
      - flac:     无损 FLAC 音频提取
      - wav:      无损 PCM WAV 音频提取
      - opus:     高保真 Opus 音频提取
      - loudnorm: 仅视频无损直通 + 人声响度标准化 (-16 LUFS)
    """
    if not os.path.exists(input_file):
        return False, "输入文件不存在"

    info = probe_media_info(input_file)
    duration = info["duration"] if info["duration"] > 0 else None
    base, _ = os.path.splitext(input_file)

    af_args = ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"] if (normalize_audio or target_preset == "loudnorm") else []

    if target_preset == "mp3_320":
        output_file = output_file or f"{base}_320k.mp3"
        cmd = ["ffmpeg", "-y", "-i", input_file, "-vn", *af_args, "-c:a", "libmp3lame", "-b:a", "320k", output_file]
        ok, err = run_ffmpeg_with_progress(cmd, total_duration=duration, progress_callback=progress_callback, cancel_event=cancel_event)
        return ok, (output_file if ok else err)

    if target_preset == "flac":
        output_file = output_file or f"{base}.flac"
        cmd = ["ffmpeg", "-y", "-i", input_file, "-vn", *af_args, "-c:a", "flac", output_file]
        ok, err = run_ffmpeg_with_progress(cmd, total_duration=duration, progress_callback=progress_callback, cancel_event=cancel_event)
        return ok, (output_file if ok else err)

    if target_preset == "wav":
        output_file = output_file or f"{base}.wav"
        cmd = ["ffmpeg", "-y", "-i", input_file, "-vn", *af_args, "-c:a", "pcm_s16le", output_file]
        ok, err = run_ffmpeg_with_progress(cmd, total_duration=duration, progress_callback=progress_callback, cancel_event=cancel_event)
        return ok, (output_file if ok else err)

    if target_preset == "opus":
        output_file = output_file or f"{base}.opus"
        cmd = ["ffmpeg", "-y", "-i", input_file, "-vn", *af_args, "-c:a", "libopus", "-b:a", "160k", output_file]
        ok, err = run_ffmpeg_with_progress(cmd, total_duration=duration, progress_callback=progress_callback, cancel_event=cancel_event)
        return ok, (output_file if ok else err)

    if target_preset == "loudnorm":
        output_file = output_file or f"{base}_loudnorm.mp4"
        cmd = [
            "ffmpeg", "-y", "-i", input_file,
            "-c:v", "copy",
            *af_args, "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            output_file,
        ]
        ok, err = run_ffmpeg_with_progress(cmd, total_duration=duration, progress_callback=progress_callback, cancel_event=cancel_event)
        return ok, (output_file if ok else err)

    codec_fam = "hevc" if target_preset == "mp4_hevc" else "h264"
    tag = "hevc" if codec_fam == "hevc" else "h264"
    output_file = output_file or f"{base}_{tag}.mp4"

    err = ""
    for enc_mode in ([hw_encoder, "cpu"] if hw_encoder != "cpu" else ["cpu"]):
        v_args, _ = get_video_encode_args(hw_pref=enc_mode, crf=21 if codec_fam == "h264" else 24, codec_family=codec_fam)
        extra = ["-tag:v", "hvc1"] if codec_fam == "hevc" else []
        cmd = [
            "ffmpeg", "-y", "-i", input_file,
            *v_args, *extra,
            *af_args, "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            output_file,
        ]
        ok, err = run_ffmpeg_with_progress(cmd, total_duration=duration, progress_callback=progress_callback, cancel_event=cancel_event)
        if ok and os.path.exists(output_file):
            return True, output_file
        if cancel_event and cancel_event.is_set():
            return False, "任务已取消"
    return False, err


def extract_video_frame(input_file: str, timestamp_sec: float = 5.0, output_file: Optional[str] = None) -> Tuple[bool, str]:
    """高清无损截取视频任意时间点作为封面图 (PNG/JPG)"""
    if not os.path.exists(input_file):
        return False, "输入文件不存在"
    if not output_file:
        base, _ = os.path.splitext(input_file)
        output_file = f"{base}_cover_{int(timestamp_sec)}s.png"
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(max(0.0, float(timestamp_sec))),
        "-i", input_file,
        "-vframes", "1", "-q:v", "1",
        output_file,
    ]
    r = run_hidden(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return (r.returncode == 0 and os.path.exists(output_file)), output_file


# ----------------- 爆款花字字幕烧录与精准裁切 -----------------

def _sanitize_ass_text(text: str) -> str:
    return (text or "").replace("{", "(").replace("}", ")").replace("\r", "").replace("\n", " ").strip()


def _fmt_ass(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = int(round((seconds - int(seconds)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def burn_viral_subtitles(
    input_file: str,
    segments: List[Dict[str, Any]],
    start_sec: Optional[float] = None,
    end_sec: Optional[float] = None,
    output_file: Optional[str] = None,
    style: str = "capsule",  # "capsule" | "karaoke" | "hot_title" | "bilingual"
    crf: int = 20,
    preset: str = "veryfast",
    hw_encoder: str = "auto",
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str]:
    """
    剪映级 4 风格爆款花字字幕烧录：
    - 自动探测输入视频分辨率 (横屏 16:9 / 竖屏 9:16)，智能缩放字号与边距
    - karaoke 模式自动利用词级时间戳 (words) 生成逐字平滑高亮 \\kf 特效
    - 支持 AMD AMF / NVENC / QSV GPU 硬件加速与实时进度回报
    """
    if not os.path.exists(input_file) or not segments:
        return False, "输入文件不存在或无字幕片段"

    from subtitle_engine import SubtitleEngine, escape_ffmpeg_filter_path

    work_file = input_file
    offset = 0.0
    if start_sec is not None or end_sec is not None:
        st = max(0.0, float(start_sec or 0.0))
        et = float(end_sec) if end_sec is not None else (probe_media_duration(input_file) or (st + 60.0))
        base, ext = os.path.splitext(input_file)
        cut_tmp = f"{base}_subcut_tmp_{os.getpid()}.mp4"
        ok, cut_tmp = cut_local_video_clip(input_file, st, et, output_file=cut_tmp, accurate=True, hw_encoder=hw_encoder)
        if not ok or not os.path.exists(cut_tmp):
            return False, "截取字幕片段失败"
        work_file = cut_tmp
        offset = st

    if not output_file:
        base, _ = os.path.splitext(input_file)
        tag = f"_{int(offset)}s" if offset else ""
        style_cn = {"capsule": "胶囊字幕", "karaoke": "卡拉OK花字", "hot_title": "爆款大花字", "bilingual": "双语字幕"}.get(style, "花字字幕")
        output_file = f"{base}{tag}_{style_cn}.mp4"

    info = probe_media_info(work_file)
    v_dur = info["duration"] if info["duration"] > 0 else 60.0
    res_x = info["width"] or 1920
    res_y = info["height"] or 1080
    eng = SubtitleEngine(res_x=res_x, res_y=res_y)

    dialogues: List[str] = []
    for seg in segments:
        raw_s = float(seg.get("start", 0.0))
        raw_e = float(seg.get("end", raw_s + 2.0))
        if raw_e <= offset or raw_s >= offset + v_dur + 0.5:
            continue
        s_time = max(0.0, raw_s - offset)
        e_time = min(v_dur, max(s_time + 0.25, raw_e - offset))
        text = _sanitize_ass_text(seg.get("text") or seg.get("display") or "")
        if not text:
            continue

        if style == "karaoke":
            words_raw = seg.get("words") or []
            if words_raw:
                words_timing = []
                for w in words_raw:
                    wt = _sanitize_ass_text(w.get("word", ""))
                    if not wt:
                        continue
                    dur_w = max(0.06, float(w.get("end", 0)) - float(w.get("start", 0)))
                    words_timing.append({"word": wt, "duration_sec": dur_w})
                if words_timing:
                    dialogues.append(eng.create_karaoke_dialogue(words_timing, s_time, e_time))
                    continue
            # 无词级时间戳时按字符均匀分配平滑 \\kf
            chars = [c for c in text]
            per_char = max(0.05, (e_time - s_time) / max(1, len(chars)))
            words_timing = [{"word": c, "duration_sec": per_char} for c in chars]
            dialogues.append(eng.create_karaoke_dialogue(words_timing, s_time, e_time))
        elif style == "hot_title":
            dialogues.append(eng.create_pop_title_dialogue(text, s_time, e_time))
        elif style == "bilingual":
            en_text = _sanitize_ass_text(seg.get("en_text") or seg.get("translation") or "")
            if en_text:
                dialogues.append(eng.create_bilingual_dialogue(text, en_text, s_time, e_time))
            else:
                dialogues.append(f"Dialogue: 0,{_fmt_ass(s_time)},{_fmt_ass(e_time)},JianYing_Bilingual,,0,0,0,,{text}")
        else:
            dialogues.append(f"Dialogue: 0,{_fmt_ass(s_time)},{_fmt_ass(e_time)},JianYing_Capsule,,0,0,0,,{text}")

    if not dialogues:
        if work_file != input_file and os.path.exists(work_file):
            try:
                os.remove(work_file)
            except Exception:
                pass
        return False, "目标时间区间内无有效字幕文本"

    ass_path = output_file + ".tmp.ass"
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(eng.build_ass_content(dialogues))

    clean_ass = escape_ffmpeg_filter_path(ass_path)
    err = ""
    try:
        for enc_mode in ([hw_encoder, "cpu"] if hw_encoder != "cpu" else ["cpu"]):
            v_args, _ = get_video_encode_args(hw_pref=enc_mode, crf=crf, preset=preset)
            cmd = [
                "ffmpeg", "-y", "-i", work_file,
                "-vf", f"ass='{clean_ass}'",
                *v_args,
                "-c:a", "copy",
                "-movflags", "+faststart",
                output_file,
            ]
            ok, err = run_ffmpeg_with_progress(
                cmd, total_duration=v_dur,
                progress_callback=progress_callback, cancel_event=cancel_event,
            )
            if ok and os.path.exists(output_file):
                return True, output_file
            if cancel_event and cancel_event.is_set():
                return False, "任务已取消"
        return False, err or "花字字幕压制失败"
    finally:
        for tmp in (ass_path, work_file if work_file != input_file else ""):
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass


def cut_local_video_clip(
    input_file: str,
    start_sec: float,
    end_sec: float,
    output_file: Optional[str] = None,
    accurate: bool = True,
    hw_encoder: str = "auto",
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, Optional[str]]:
    """
    精准/无损多媒体本地外科手术级裁切接口 (支持 GPU 加速与实时进度)
    """
    if not os.path.exists(input_file):
        return False, "输入文件不存在"

    if not output_file:
        base, ext = os.path.splitext(input_file)
        output_file = f"{base}_clip_{int(start_sec)}s_{int(end_sec)}s{ext or '.mp4'}"

    st = max(0.0, float(start_sec))
    duration = max(0.1, float(end_sec) - st)

    if accurate:
        err = ""
        for enc_mode in ([hw_encoder, "cpu"] if hw_encoder != "cpu" else ["cpu"]):
            v_args, _ = get_video_encode_args(hw_pref=enc_mode, crf=19, preset="veryfast")
            cmd = [
                "ffmpeg", "-y",
                "-ss", f"{st:.3f}",
                "-i", input_file,
                "-t", f"{duration:.3f}",
                *v_args,
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                output_file,
            ]
            ok, err = run_ffmpeg_with_progress(
                cmd, total_duration=duration,
                progress_callback=progress_callback, cancel_event=cancel_event,
            )
            if ok and os.path.exists(output_file):
                return True, output_file
            if cancel_event and cancel_event.is_set():
                return False, "任务已取消"
        return False, err or "切片编码失败"
    else:
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{st:.3f}",
            "-t", f"{duration:.3f}",
            "-i", input_file,
            "-c", "copy",
            "-avoid_negative_ts", "make_zero",
            "-movflags", "+faststart",
            output_file,
        ]
        ok, err = run_ffmpeg_with_progress(
            cmd, total_duration=duration,
            progress_callback=progress_callback, cancel_event=cancel_event,
        )
        return (ok and os.path.exists(output_file)), (output_file if ok else err)
