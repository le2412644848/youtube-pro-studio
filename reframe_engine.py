# -*- coding: utf-8 -*-
"""
9:16 自适应竖屏跟踪与智能构图引擎 (reframe_engine.py)
核心能力（3 种专业构图模式）：
1. smart_track (AI 动态主体追踪运镜)：
   - 320x180 双分辨率探针，融合 MOG2 运动能量 + YCrCb 人体肤色显著性 + Sobel 边缘细节重心
   - Deadband 死区 + EMA 阻尼平滑 + 最大角速度限幅，彻底杜绝画面抖动眩晕
   - 生成 FFmpeg 原生分段线性插值 crop 表达式 (-filter_complex_script)，C 级原生渲染 + GPU 硬件加速
2. blur_pad (电影级高斯模糊衬底)：
   - 完整保留 16:9 横屏全视野画面（游戏/PPT/代码/多人物零裁切）+ 电影感模糊背景填充
3. center (高清居中稳定裁切)：
   - 单人居中访谈/口播极速直出 1080x1920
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


def _analyze_subject_x_trajectory(
    input_file: str,
    src_w: int,
    src_h: int,
    crop_w: int,
    sample_interval_sec: float = 0.5,
    max_keyframes: int = 80,
    progress_callback: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[Tuple[float, float]]:
    """
    使用 OpenCV 320x180 双分辨率探针计算平滑后的水平裁剪左上角 x 轨迹 [(t_sec, crop_x_px), ...]
    """
    try:
        import cv2
        import numpy as np
    except Exception:
        return []

    cap = cv2.VideoCapture(input_file)
    if not cap.isOpened():
        return []

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration = (total_frames / fps) if (total_frames > 0 and fps > 0) else 60.0

    # 动态调整采样步长，确保长视频关键帧表达式简洁高效
    stride_sec = max(sample_interval_sec, duration / max(10, max_keyframes))
    step_frames = max(1, int(round(fps * stride_sec)))

    probe_w, probe_h = 320, max(90, int(round(320 * src_h / max(1, src_w))))
    bg_sub = cv2.createBackgroundSubtractorMOG2(history=25, varThreshold=28, detectShadows=False)

    max_x = max(0.0, float(src_w - crop_w))
    center_x = max_x / 2.0

    raw_samples: List[Tuple[float, float]] = []
    frame_idx = 0
    try:
        while True:
            if cancel_event and cancel_event.is_set():
                return []
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                break

            t_sec = frame_idx / fps
            small = cv2.resize(frame, (probe_w, probe_h), interpolation=cv2.INTER_AREA)

            # 1) MOG2 运动显著性
            fg_mask = bg_sub.apply(small)
            motion_energy = (fg_mask > 127).astype(np.float32)

            # 2) YCrCb 肤色显著性（定位说话人物面部/手势）
            ycrcb = cv2.cvtColor(small, cv2.COLOR_BGR2YCrCb)
            skin_mask = (
                (ycrcb[:, :, 1] >= 133) & (ycrcb[:, :, 1] <= 173)
                & (ycrcb[:, :, 2] >= 77) & (ycrcb[:, :, 2] <= 127)
            ).astype(np.float32)

            # 3) Sobel 视觉焦点/纹理边缘显著性
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
            gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
            edge_mag = np.sqrt(gx * gx + gy * gy)
            edge_max = float(edge_mag.max()) or 1.0
            edge_norm = edge_mag / edge_max

            # 加权融合显著图（上半身中景微加权）
            saliency = 0.50 * motion_energy + 0.30 * skin_mask + 0.20 * edge_norm
            col_weights = saliency.sum(axis=0)
            total_w = float(col_weights.sum())

            if total_w > 1.0:
                xs = np.arange(probe_w, dtype=np.float32)
                cx_probe = float((xs * col_weights).sum() / total_w)
                cx_src = (cx_probe / probe_w) * src_w
                target_x = max(0.0, min(max_x, cx_src - crop_w / 2.0))
            else:
                target_x = center_x

            raw_samples.append((round(t_sec, 2), target_x))

            if progress_callback and total_frames > 0:
                pct = min(28.0, (frame_idx / total_frames) * 28.0)
                progress_callback(pct, f"AI 视觉探针追踪主体中 ({int(pct / 28.0 * 100)}%)...")

            frame_idx += step_frames
            if total_frames > 0 and frame_idx >= total_frames:
                break
    finally:
        cap.release()

    if len(raw_samples) < 2:
        return []

    # Deadband 死区 + EMA 阻尼 + 最大横向平移速度限幅
    deadband = src_w * 0.04
    ema_alpha = 0.24
    max_step = src_w * 0.08 * max(1.0, stride_sec)

    cur_x = raw_samples[0][1]
    smoothed: List[Tuple[float, float]] = [(0.0, round(cur_x, 1))]
    for t_sec, target_x in raw_samples[1:]:
        diff = target_x - cur_x
        if abs(diff) <= deadband:
            next_x = cur_x
        else:
            step = diff * ema_alpha
            step = max(-max_step, min(max_step, step))
            next_x = max(0.0, min(max_x, cur_x + step))
        cur_x = next_x
        smoothed.append((t_sec, round(cur_x, 1)))

    return smoothed


def _build_piecewise_x_expr(keyframes: List[Tuple[float, float]]) -> str:
    """将 [(t0, x0), (t1, x1), ...] 构造成 FFmpeg crop 原生线性插值表达式"""
    if not keyframes:
        return "(iw-ow)/2"
    if len(keyframes) == 1:
        return f"{keyframes[0][1]:.1f}"

    expr = f"{keyframes[-1][1]:.1f}"
    for i in range(len(keyframes) - 2, -1, -1):
        t0, x0 = keyframes[i]
        t1, x1 = keyframes[i + 1]
        dt = max(0.05, t1 - t0)
        if abs(x1 - x0) < 0.5:
            seg = f"{x0:.1f}"
        else:
            slope = (x1 - x0) / dt
            seg = f"({x0:.1f}+({slope:.3f})*(t-{t0:.2f}))"
        expr = f"if(lt(t,{t1:.2f}),{seg},{expr})"
    return expr


def reframe_to_vertical(
    input_file: str,
    output_file: Optional[str] = None,
    target_aspect: Tuple[int, int] = (9, 16),
    mode: str = "smart_track",  # "smart_track" | "blur_pad" | "center"
    hw_encoder: str = "auto",
    progress_callback: Optional[Callable] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str]:
    """
    将横屏视频智能重构为 9:16 竖屏短视频（适配抖音 / 小红书 / YouTube Shorts）
    """
    if not os.path.exists(input_file):
        return False, "输入文件不存在"

    def _emit(pct: float, msg: str):
        if not progress_callback:
            return
        try:
            progress_callback(pct, msg)
        except TypeError:
            progress_callback(msg)

    info = probe_media_info(input_file)
    src_w = info["width"] or 1920
    src_h = info["height"] or 1080
    duration = info["duration"] if info["duration"] > 0 else None

    if not output_file:
        base, _ = os.path.splitext(input_file)
        tag = {"smart_track": "9x16_AI追踪", "blur_pad": "9x16_模糊衬底", "center": "9x16_居中"}.get(mode, "9x16_vertical")
        output_file = f"{base}_{tag}.mp4"

    aspect_w, aspect_h = target_aspect
    out_w, out_h = 1080, int(round(1080 * aspect_h / max(1, aspect_w)))
    out_h = out_h - (out_h % 2)

    script_path = None
    try:
        if mode == "blur_pad":
            _emit(5.0, "正在构建电影级 9:16 高斯模糊衬底构图滤镜...")
            filter_graph = (
                f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
                f"crop={out_w}:{out_h},gblur=sigma=28[bg];"
                f"[0:v]scale={out_w}:-2:force_original_aspect_ratio=decrease[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2[outv]"
            )
            use_complex = True
        elif mode == "smart_track" and src_w > src_h:
            crop_w = int(round(src_h * aspect_w / aspect_h))
            crop_w = min(src_w, crop_w - (crop_w % 2))
            crop_h = src_h - (src_h % 2)
            keyframes = _analyze_subject_x_trajectory(
                input_file, src_w, src_h, crop_w,
                progress_callback=_emit, cancel_event=cancel_event,
            )
            if cancel_event and cancel_event.is_set():
                return False, "任务已取消"
            x_expr = _build_piecewise_x_expr(keyframes)
            filter_graph = f"[0:v]crop=w={crop_w}:h={crop_h}:x='{x_expr}':y=0,scale={out_w}:{out_h}:flags=lanczos[outv]"
            use_complex = True
            _emit(30.0, f"已完成 {len(keyframes)} 个动态运镜锚点平滑，开始 GPU/极速渲染...")
        else:
            _emit(5.0, "正在执行 9:16 居中高清裁切渲染...")
            filter_graph = (
                f"crop='min(iw,ih*{aspect_w}/{aspect_h})':'min(ih,iw*{aspect_h}/{aspect_w})':"
                f"(iw-ow)/2:(ih-oh)/2,scale={out_w}:{out_h}:flags=lanczos"
            )
            use_complex = False

        if use_complex:
            fd, script_path = tempfile.mkstemp(prefix="ytdl_reframe_", suffix=".ffscript")
            with os.fdopen(fd, "w", encoding="utf-8") as sf:
                sf.write(filter_graph)

        base_pct = 30.0 if (mode == "smart_track" and src_w > src_h) else 5.0

        def _render_cb(p, txt):
            mapped = base_pct + (p / 100.0) * (100.0 - base_pct)
            _emit(mapped, txt)

        err = ""
        for enc_mode in ([hw_encoder, "cpu"] if hw_encoder != "cpu" else ["cpu"]):
            v_args, _ = get_video_encode_args(hw_pref=enc_mode, crf=20, preset="veryfast")
            cmd = ["ffmpeg", "-y", "-i", input_file]
            if use_complex and script_path:
                cmd.extend(["-filter_complex_script", script_path, "-map", "[outv]"])
                if info.get("has_audio"):
                    cmd.extend(["-map", "0:a?"])
            else:
                cmd.extend(["-vf", filter_graph])
            cmd.extend([*v_args, "-c:a", "copy", "-movflags", "+faststart", output_file])

            ok, err = run_ffmpeg_with_progress(
                cmd, total_duration=duration,
                progress_callback=_render_cb, cancel_event=cancel_event,
            )
            if ok and os.path.exists(output_file):
                return True, output_file
            if cancel_event and cancel_event.is_set():
                return False, "任务已取消"
        return False, err or "9:16 竖屏渲染失败"
    finally:
        if script_path and os.path.exists(script_path):
            try:
                os.remove(script_path)
            except Exception:
                pass
