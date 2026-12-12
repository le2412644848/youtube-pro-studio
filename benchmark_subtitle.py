# -*- coding: utf-8 -*-
"""
剪映爆款字幕与 ASS 协议实战评测基准程序 - 深度性能分解版 (benchmark_subtitle.py)
"""

import os
import sys
import time
import shutil
import subprocess
import json
import threading
import re
from typing import Dict, Any, Optional

from subtitle_engine import SubtitleEngine, escape_ffmpeg_filter_path, format_ass_time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOADS_DIR = os.path.join(BASE_DIR, "Downloads")
OUTPUT_DIR = os.path.join(BASE_DIR, "benchmark_outputs")
os.makedirs(OUTPUT_DIR, exist_ok=True)

FFMPEG_PATH = os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg") or "ffmpeg"
FFPROBE_PATH = os.environ.get("FFPROBE_PATH") or shutil.which("ffprobe") or "ffprobe"


class CpuSampler:
    """Windows 简易后台 CPU 采样器"""
    def __init__(self):
        self._running = False
        self.samples = []
        self._thread = None

    def _sample_loop(self):
        cmd = [
            "powershell", "-NoProfile", "-Command",
            "while ($true) { (Get-Counter '\\Processor(_Total)\\% Processor Time').CounterSamples.CookedValue; Start-Sleep -Milliseconds 400 }"
        ]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            while self._running:
                line = proc.stdout.readline()
                if line:
                    val = line.strip()
                    try:
                        self.samples.append(float(val))
                    except ValueError:
                        pass
            proc.terminate()
        except Exception:
            pass

    def start(self):
        self._running = True
        self.samples = []
        self._thread = threading.Thread(target=self._sample_loop, daemon=True)
        self._thread.start()

    def stop(self) -> float:
        self._running = False
        if self.samples:
            return round(sum(self.samples) / len(self.samples), 2)
        return 0.0


def generate_benchmark_ass(ass_path: str):
    """生成剪映核心样式的 ASS 特效脚本"""
    engine = SubtitleEngine(res_x=1920, res_y=1080)
    dialogues = []

    # 1. 0.0s ~ 3.5s 剪映爆款吸睛大花字
    dialogues.append(
        engine.create_pop_title_dialogue(
            text=r"{\c&H0000E6FF&\b1}【挑战】{\c&H00FFFFFF&}自助餐最亏本食物！",
            start_time=0.0,
            end_time=3.5,
            style_name="JianYing_Hot_Title"
        )
    )

    # 2. 1.0s ~ 5.5s 剪映卡拉OK逐字高亮平滑点亮
    karaoke_words = [
        {"word": "今天", "duration_sec": 0.40},
        {"word": "我们", "duration_sec": 0.40},
        {"word": "来把", "duration_sec": 0.40},
        {"word": "最亏本的", "duration_sec": 0.80},
        {"word": "食物", "duration_sec": 0.50},
        {"word": "通通吃一遍", "duration_sec": 1.00},
        {"word": "！", "duration_sec": 0.50},
    ]
    dialogues.append(
        engine.create_karaoke_dialogue(
            words_timing=karaoke_words,
            start_time=1.0,
            end_time=5.5,
            style_name="JianYing_Karaoke",
            highlight_keywords=["最亏本的", "通通吃一遍"],
            highlight_color="&H0000FFFF&"
        )
    )

    # 3. 5.5s ~ 10.0s 剪映胶囊半透明圆角底衬字幕
    capsule_text = r"这波操作直接让老板{\c&H0000E6FF&\b1}连夜坐飞机{\rJianYing_Capsule}跑路！"
    dialogues.append(
        f"Dialogue: 0,{format_ass_time(5.5)},{format_ass_time(10.0)},JianYing_Capsule,,0,0,0,,{capsule_text}"
    )

    # 4. 10.0s ~ 15.0s 剪映中英双语字幕
    dialogues.append(
        engine.create_bilingual_dialogue(
            zh_text="老板看完当场痛哭流涕，直呼亏大发了！",
            en_text="The boss cried on the spot, shouting that he lost a fortune!",
            start_time=10.0,
            end_time=15.0,
            highlight_keywords=["痛哭流涕", "亏大发了"],
            style_name="JianYing_Bilingual"
        )
    )

    ass_content = engine.build_ass_content(dialogues)
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass_content)
    print(f"[ASS 生成完毕] -> {ass_path}")


def run_encode_test(
    label: str,
    input_file: str,
    output_file: str,
    vcodec_args: list,
    ass_path: Optional[str] = None,
    duration: float = 15.0
) -> Dict[str, Any]:
    cmd = [
        FFMPEG_PATH, "-y",
        "-ss", "0",
        "-t", str(duration),
        "-i", input_file,
    ]
    if ass_path:
        escaped_ass = escape_ffmpeg_filter_path(ass_path)
        cmd.extend(["-vf", f"ass='{escaped_ass}'"])

    cmd.extend(vcodec_args)
    cmd.extend([
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        output_file
    ])

    print(f"\n>>> 正在测试: [{label}] ...")
    sampler = CpuSampler()
    sampler.start()

    start_wall = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="ignore"
    )
    stdout, stderr = proc.communicate()
    end_wall = time.perf_counter()
    avg_cpu = sampler.stop()

    elapsed = end_wall - start_wall
    ret = proc.returncode

    if ret != 0:
        print(f"[{label}] 压制失败！退出码: {ret}")
        print("STDERR 尾部日志:\n", "\n".join(stderr.splitlines()[-15:]))
        return {"success": False, "error": stderr}

    # 解析所有 frame/fps 匹配
    all_frames = re.findall(r"frame=\s*(\d+)", stderr)
    last_frame = int(all_frames[-1]) if all_frames else int(duration * 30)
    
    all_fps = re.findall(r"fps=\s*([\d\.]+)", stderr)
    last_fps = float(all_fps[-1]) if all_fps else round(last_frame / elapsed, 1)

    all_speed = re.findall(r"speed=\s*([\d\.]+)x", stderr)
    reported_speed = float(all_speed[-1]) if all_speed else round(duration / elapsed, 2)

    stats = {
        "label": label,
        "success": True,
        "elapsed_sec": round(elapsed, 3),
        "target_duration_sec": duration,
        "total_frames": last_frame,
        "fps": round(last_frame / elapsed, 1),
        "speed_ratio": round(duration / elapsed, 2),
        "ffmpeg_reported_speed": reported_speed,
        "avg_cpu_percent": avg_cpu,
        "file_size_bytes": os.path.getsize(output_file) if os.path.exists(output_file) else 0,
    }
    print(f"[{label}] 完成! 耗时: {stats['elapsed_sec']}s | 处理FPS: {stats['fps']} | 倍速: {stats['speed_ratio']}x (实时基准: 1.0x) | CPU: ~{avg_cpu}%")
    return stats


def export_snapshots(video_path: str, snapshot_dir: str):
    os.makedirs(snapshot_dir, exist_ok=True)
    times = [
        ("00:00:02.00", "01_karaoke_highlight.jpg"),
        ("00:00:07.50", "02_capsule_box.jpg"),
        ("00:00:12.50", "03_bilingual_sub.jpg")
    ]
    for ts, name in times:
        out_img = os.path.join(snapshot_dir, name)
        cmd = [
            FFMPEG_PATH, "-y",
            "-ss", ts,
            "-i", video_path,
            "-vframes", "1",
            "-q:v", "2",
            out_img
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    input_video = os.path.join(DOWNLOADS_DIR, "挑战自助餐最亏本的十类食物！通通吃一遍！ [BV1tNab65ECw].mp4")
    ass_path = os.path.join(OUTPUT_DIR, "jianying_effects.ass")
    generate_benchmark_ass(ass_path)

    test_matrix = [
        {
            "label": "Baseline_CPU_NoSub (纯转码对照)",
            "output": os.path.join(OUTPUT_DIR, "baseline_cpu_nosub.mp4"),
            "vcodec": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"],
            "ass": None,
        },
        {
            "label": "CPU_libx264_veryfast_WithASS (标准CPU花字压制)",
            "output": os.path.join(OUTPUT_DIR, "output_cpu_veryfast.mp4"),
            "vcodec": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"],
            "ass": ass_path,
        },
        {
            "label": "CPU_libx264_ultrafast_WithASS (极速CPU花字压制)",
            "output": os.path.join(OUTPUT_DIR, "output_cpu_ultrafast.mp4"),
            "vcodec": ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "22"],
            "ass": ass_path,
        },
        {
            "label": "GPU_AMF_Hardware_WithASS (RX 7800XT 硬件花字压制)",
            "output": os.path.join(OUTPUT_DIR, "output_gpu_amf.mp4"),
            "vcodec": ["-c:v", "h264_amf", "-usage", "transcoding", "-quality", "speed", "-b:v", "4500k"],
            "ass": ass_path,
        },
    ]

    results = []
    for item in test_matrix:
        res = run_encode_test(
            label=item["label"],
            input_file=input_video,
            output_file=item["output"],
            vcodec_args=item["vcodec"],
            ass_path=item["ass"],
            duration=15.0
        )
        results.append(res)

    report_json = os.path.join(OUTPUT_DIR, "detailed_benchmark_report.json")
    with open(report_json, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n[完整度量数据已落盘] -> {report_json}")

    export_snapshots(os.path.join(OUTPUT_DIR, "output_cpu_veryfast.mp4"), os.path.join(OUTPUT_DIR, "snapshots"))


if __name__ == "__main__":
    main()
