# -*- coding: utf-8 -*-
"""
智能跳剪与去废话引擎 (smart_cutter.py)
核心升级：
1. 智能区间合并与去重 (merge_keep_segments)：彻底修复相邻台词加 padding 后重叠导致音频双倍回声卡顿的 Bug
2. 采用 -filter_complex_script 临时滤镜脚本文件：彻底突破 Windows 32KB 命令行长度上限 (WinError 206)，支持数百上千段长视频跳剪
3. 15ms 四分之一正弦 (qsin) 音频微淡入淡出防切口爆音 + 无音轨素材自动兼容
4. GPU 硬件加速编码 (AMD AMF / NVENC / QSV) 自动降级 + 实时进度回调 + 取消支持
"""

import os
import tempfile
import threading
from typing import Callable, List, Optional, Tuple

from core_engine import (
    get_video_encode_args,
    probe_media_info,
    run_ffmpeg_with_progress,
)


def merge_keep_segments(
    raw_segments: List[Tuple[float, float]],
    min_gap: float = 0.25,
    pad_start: float = 0.0,
    pad_end: float = 0.0,
    max_duration: Optional[float] = None,
) -> List[Tuple[float, float]]:
    """
    对保留区间执行排序、边界裁剪与重叠/极短停顿合并，防止重复播放同一帧造成鬼畜卡顿
    """
    if not raw_segments:
        return []

    normalized: List[Tuple[float, float]] = []
    for st, et in raw_segments:
        s = max(0.0, float(st) - pad_start)
        e = float(et) + pad_end
        if max_duration and max_duration > 0:
            s = min(s, max_duration)
            e = min(e, max_duration)
        if e - s >= 0.06:
            normalized.append((s, e))

    if not normalized:
        return []

    normalized.sort(key=lambda x: x[0])
    merged: List[List[float]] = [[normalized[0][0], normalized[0][1]]]
    for s, e in normalized[1:]:
        if s <= merged[-1][1] + min_gap:
            if e > merged[-1][1]:
                merged[-1][1] = e
        else:
            merged.append([s, e])

    return [(round(s, 3), round(e, 3)) for s, e in merged]


def jump_cut_video(
    input_file: str,
    keep_segments: List[Tuple[float, float]],
    output_file: Optional[str] = None,
    afade_duration: float = 0.015,
    min_gap: float = 0.25,
    hw_encoder: str = "auto",
    progress_callback: Optional[Callable] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str]:
    """
    针对输入的视频与保留区间，执行无重叠、无爆音平滑一趟式跳剪拼接
    """
    if not os.path.exists(input_file) or not keep_segments:
        return False, "输入文件不存在或无有效保留区间"

    info = probe_media_info(input_file)
    has_audio = bool(info.get("has_audio", True))
    max_dur = info["duration"] if info["duration"] > 0 else None

    clean_segments = merge_keep_segments(keep_segments, min_gap=min_gap, max_duration=max_dur)
    if not clean_segments:
        return False, "合并后无有效保留片段"

    if not output_file:
        base, _ = os.path.splitext(input_file)
        output_file = f"{base}_jumpcut.mp4"

    target_dur = sum(et - st for st, et in clean_segments)

    def _emit(pct: float, msg: str):
        if not progress_callback:
            return
        try:
            progress_callback(pct, msg)
        except TypeError:
            progress_callback(msg)

    _emit(2.0, f"已智能合并为 {len(clean_segments)} 段平滑节点 (成片约 {target_dur:.1f}s)...")

    v_filters: List[str] = []
    a_filters: List[str] = []
    concat_inputs: List[str] = []

    for i, (st, et) in enumerate(clean_segments):
        dur = max(0.05, et - st)
        v_filters.append(f"[0:v]trim=start={st:.3f}:end={et:.3f},setpts=PTS-STARTPTS[v{i}]")
        if has_audio:
            if dur > afade_duration * 2.5:
                fade_out_st = max(0.0, dur - afade_duration)
                a_filters.append(
                    f"[0:a]atrim=start={st:.3f}:end={et:.3f},asetpts=PTS-STARTPTS,"
                    f"afade=t=in:st=0:d={afade_duration}:curve=qsin,"
                    f"afade=t=out:st={fade_out_st:.3f}:d={afade_duration}:curve=qsin[a{i}]"
                )
            else:
                a_filters.append(f"[0:a]atrim=start={st:.3f}:end={et:.3f},asetpts=PTS-STARTPTS[a{i}]")
            concat_inputs.append(f"[v{i}][a{i}]")
        else:
            concat_inputs.append(f"[v{i}]")

    n = len(clean_segments)
    if has_audio:
        concat_str = "".join(concat_inputs) + f"concat=n={n}:v=1:a=1[outv][outa]"
        filter_complex = ";\n".join(v_filters + a_filters) + ";\n" + concat_str
    else:
        concat_str = "".join(concat_inputs) + f"concat=n={n}:v=1:a=0[outv]"
        filter_complex = ";\n".join(v_filters) + ";\n" + concat_str

    # 写入临时滤镜脚本，彻底避免 Windows CreateProcess 命令行 32KB 超限
    script_fd, script_path = tempfile.mkstemp(prefix="ytdl_jumpcut_", suffix=".ffscript")
    try:
        with os.fdopen(script_fd, "w", encoding="utf-8") as sf:
            sf.write(filter_complex)

        err = ""
        for enc_mode in ([hw_encoder, "cpu"] if hw_encoder != "cpu" else ["cpu"]):
            v_args, _ = get_video_encode_args(hw_pref=enc_mode, crf=20, preset="veryfast")
            cmd = [
                "ffmpeg", "-y", "-i", input_file,
                "-filter_complex_script", script_path,
                "-map", "[outv]",
            ]
            if has_audio:
                cmd.extend(["-map", "[outa]", "-c:a", "aac", "-b:a", "192k"])
            cmd.extend([*v_args, "-movflags", "+faststart", output_file])

            ok, err = run_ffmpeg_with_progress(
                cmd, total_duration=target_dur,
                progress_callback=_emit, cancel_event=cancel_event,
            )
            if ok and os.path.exists(output_file):
                return True, output_file
            if cancel_event and cancel_event.is_set():
                return False, "任务已取消"
        return False, err or "跳剪渲染失败"
    finally:
        if os.path.exists(script_path):
            try:
                os.remove(script_path)
            except Exception:
                pass
