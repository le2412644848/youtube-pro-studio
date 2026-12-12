# -*- coding: utf-8 -*-
"""
微软 Edge-TTS 高保真神经拟真配音与智能混音闪避引擎 (voiceover_engine.py)
核心能力：
1. 异步接入微软 Edge Neural TTS（免费零成本，支持语速/音调调节）
2. 7 大精选爆款解说音色（云希/云扬/晓晓/晓伊/辽宁方言/台湾甜美/英文解说）
3. 一键将旁白混入视频 (mix_voiceover_with_video)：视频轨零重编码直出，原声自动闪避压低 (Audio Ducking)
4. Windows 无黑窗探针与实时渲染进度
"""

import os
import time
import hashlib
import asyncio
import threading
import subprocess
from typing import Callable, Optional, Tuple

from core_engine import (
    BASE_DIR,
    probe_media_info,
    run_ffmpeg_with_progress,
    run_hidden,
)

CACHE_AUDIO_DIR = os.path.join(BASE_DIR, ".ai_cache", "voiceovers")
os.makedirs(CACHE_AUDIO_DIR, exist_ok=True)

try:
    import edge_tts
    HAS_EDGE_TTS = True
except Exception:
    HAS_EDGE_TTS = False


VOICE_PRESETS = {
    "云希 (悬疑/科技/电影标准解说男声)": "zh-CN-YunxiNeural",
    "云扬 (沉稳磁性纪录片青年男声)": "zh-CN-YunyangNeural",
    "晓晓 (温柔知性治愈系女声)": "zh-CN-XiaoxiaoNeural",
    "晓伊 (活泼网感短视频女声)": "zh-CN-XiaoyiNeural",
    "辽宁大爷 (幽默方言解说)": "zh-CN-liaoning-XiaobeiNeural",
    "台湾甜美女声 (Vlog亲切感)": "zh-TW-HsiaoChenNeural",
    "Andrew (电影级英语解说男声)": "en-US-AndrewMultilingualNeural",
}


async def _async_generate_tts(
    text: str,
    voice: str,
    output_mp3: str,
    rate: str = "+0%",
    pitch: str = "+0Hz",
) -> bool:
    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await communicate.save(output_mp3)
    return os.path.exists(output_mp3) and os.path.getsize(output_mp3) > 0


def generate_voiceover_mp3(
    text: str,
    voice_name: str = "zh-CN-YunxiNeural",
    output_mp3: Optional[str] = None,
    rate: str = "+0%",
    pitch: str = "+0Hz",
) -> Tuple[bool, str, float]:
    """
    同步对外接口：生成配音 MP3 并返回 (是否成功, 音频路径, 音频时长秒数)
    """
    if not HAS_EDGE_TTS:
        return False, "未安装 edge-tts 运行库", 0.0
    if not text or not text.strip():
        return False, "请输入配音旁白文案", 0.0

    # 支持传入中文显示名或直接传入 Neural ID
    voice_id = VOICE_PRESETS.get(voice_name, voice_name)

    if not output_mp3:
        h = hashlib.md5(f"{text}_{voice_id}_{rate}_{pitch}_{time.time()}".encode("utf-8")).hexdigest()[:10]
        output_mp3 = os.path.join(CACHE_AUDIO_DIR, f"voice_{h}.mp3")

    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            ok = loop.run_until_complete(_async_generate_tts(text.strip(), voice_id, output_mp3, rate=rate, pitch=pitch))
        finally:
            loop.close()

        if not ok or not os.path.exists(output_mp3):
            return False, "配音音频文件生成失败", 0.0

        dur = 0.0
        try:
            r = run_hidden(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", output_mp3],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=8,
            )
            dur = float((r.stdout or "").strip())
        except Exception:
            dur = max(2.0, len(text) * 0.25)

        return True, output_mp3, round(dur, 2)
    except Exception as e:
        return False, str(e), 0.0


def mix_voiceover_with_video(
    video_path: str,
    voice_mp3: str,
    output_file: Optional[str] = None,
    start_sec: float = 0.0,
    orig_volume: float = 0.22,
    voice_volume: float = 1.25,
    replace_orig_audio: bool = False,
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str]:
    """
    将 AI 配音无缝混入视频（视频轨 -c:v copy 零画质损失，原声自动压低闪避避免盖住解说）
    """
    if not os.path.exists(video_path):
        return False, "目标视频文件不存在"
    if not os.path.exists(voice_mp3):
        return False, "配音音频文件不存在"

    if not output_file:
        base, _ = os.path.splitext(video_path)
        output_file = f"{base}_AI配音.mp4"

    info = probe_media_info(video_path)
    duration = info["duration"] if info["duration"] > 0 else None
    has_orig_audio = bool(info.get("has_audio", False))
    delay_ms = max(0, int(round(float(start_sec) * 1000)))

    if replace_orig_audio or not has_orig_audio:
        fc = f"[1:a]adelay={delay_ms}|{delay_ms},volume={voice_volume:.2f}[aout]"
    else:
        # 使用 sidechaincompress 广播级自动闪避：配音发声时原声平滑压低，配音停顿时原声自然回升
        fc = (
            f"[1:a]adelay={delay_ms}|{delay_ms},volume={voice_volume:.2f},asplit=2[vo_sc][vo_mix];"
            f"[0:a]volume={orig_volume:.2f}[orig_base];"
            f"[orig_base][vo_sc]sidechaincompress=threshold=0.02:ratio=6:attack=25:release=350[orig_ducked];"
            f"[orig_ducked][vo_mix]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
        )

    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-i", voice_mp3,
        "-filter_complex", fc,
        "-map", "0:v:0",
        "-map", "[aout]",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        output_file,
    ]
    ok, err = run_ffmpeg_with_progress(
        cmd, total_duration=duration,
        progress_callback=progress_callback, cancel_event=cancel_event,
    )
    return (ok and os.path.exists(output_file)), (output_file if ok else err)
