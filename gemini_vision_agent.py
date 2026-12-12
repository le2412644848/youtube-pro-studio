# -*- coding: utf-8 -*-
"""
Gemini 原生多模态视觉理解与导演工具箱 Agent 运行时 (gemini_vision_agent.py)
核心能力：
1. 多关键帧视觉采样 (extract_visual_keyframes) + 低码率视觉探针 (generate_vision_proxy_video)
2. 多模态视觉导演大脑 (run_visual_director)：真正“看懂”视频真实画面，自主提出画面解读与 Function Calling 剪辑/配音/竖屏/剪映指令
3. 剪辑总监本地工具箱执行器 (VideoDirectorAgent.execute_tool)：支持自定义输出目录与 GPU 硬件加速
"""

import os
import re
import json
import base64
import hashlib
import subprocess
import urllib.request
from typing import List, Dict, Any, Tuple, Optional

from core_engine import (
    BASE_DIR,
    DEFAULT_DOWNLOADS,
    cut_local_video_clip,
    probe_media_duration,
    run_hidden,
)
from reframe_engine import reframe_to_vertical
from voiceover_engine import generate_voiceover_mp3
from jianying_bridge import export_to_jianying_project
from ai_engine import get_env_var_safe

CACHE_VISION_DIR = os.path.join(BASE_DIR, ".ai_cache", "vision_proxies")
os.makedirs(CACHE_VISION_DIR, exist_ok=True)


def generate_vision_proxy_video(input_video_path: str, max_duration: int = 180, fps: int = 1, width: int = 480) -> Optional[str]:
    """生成紧凑的极低码率视觉探针视频（无黑窗）"""
    if not os.path.exists(input_video_path):
        return None

    h = hashlib.md5(f"{input_video_path}_{os.path.getsize(input_video_path)}".encode("utf-8")).hexdigest()[:10]
    out_proxy = os.path.join(CACHE_VISION_DIR, f"proxy_{h}.mp4")
    if os.path.exists(out_proxy) and os.path.getsize(out_proxy) > 1000:
        return out_proxy

    cmd = [
        "ffmpeg", "-y", "-i", input_video_path,
        "-t", str(max_duration),
        "-vf", f"fps={fps},scale={width}:-2:flags=lanczos",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "32",
        "-c:a", "aac", "-b:a", "48k", "-ar", "16000",
        "-movflags", "+faststart",
        out_proxy,
    ]
    try:
        r = run_hidden(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_proxy if r.returncode == 0 and os.path.exists(out_proxy) else None
    except Exception:
        return None


def extract_visual_keyframes(input_video_path: str, count: int = 4, width: int = 640) -> List[Tuple[float, str]]:
    """均匀抽取视频代表性关键帧 JPEG，返回 [(timestamp_sec, jpg_path), ...]"""
    if not os.path.exists(input_video_path):
        return []
    dur = probe_media_duration(input_video_path) or 30.0
    h = hashlib.md5(f"{input_video_path}_{os.path.getsize(input_video_path)}".encode("utf-8")).hexdigest()[:8]

    frames: List[Tuple[float, str]] = []
    n = max(1, min(6, int(count)))
    for i in range(n):
        frac = (i + 0.5) / n
        ts = round(max(0.5, min(dur - 0.5, dur * frac)), 1)
        out_jpg = os.path.join(CACHE_VISION_DIR, f"kf_{h}_{i}.jpg")
        cmd = [
            "ffmpeg", "-y", "-ss", str(ts), "-i", input_video_path,
            "-vframes", "1", "-vf", f"scale='min({width},iw)':-2", "-q:v", "4",
            out_jpg,
        ]
        r = run_hidden(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0 and os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 500:
            frames.append((ts, out_jpg))
    return frames


DIRECTOR_TOOLS_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "cut_highlight_clip",
            "description": "截取视频中的一段精彩高光画面片段",
            "parameters": {
                "type": "object",
                "properties": {
                    "start_time": {"type": "number", "description": "起始秒数 (如 14.5)"},
                    "end_time": {"type": "number", "description": "结束秒数 (如 45.0)"},
                    "title": {"type": "string", "description": "该切片的爆款吸睛标题"},
                },
                "required": ["start_time", "end_time", "title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_ai_voiceover",
            "description": "为视频自动生成一段富有感染力的专业解说旁白配音",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "解说词旁白台词文案"},
                    "voice": {
                        "type": "string",
                        "enum": ["zh-CN-YunxiNeural", "zh-CN-YunyangNeural", "zh-CN-XiaoxiaoNeural"],
                        "description": "解说音色 (云希男声/云扬男声/晓晓女声)",
                    },
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reframe_9x16_vertical",
            "description": "将横屏素材转换为 9:16 手机竖屏短视频 (用于抖音/小红书满屏播放)",
            "parameters": {
                "type": "object",
                "properties": {
                    "enabled": {"type": "boolean", "description": "是否开启竖屏自适应构图"},
                    "mode": {"type": "string", "enum": ["smart_track", "blur_pad", "center"], "description": "构图模式"},
                },
                "required": ["enabled"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "export_to_jianying_draft",
            "description": "将剪辑片段一键打包为剪映草稿工程",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_title": {"type": "string", "description": "剪映工程名称"},
                },
                "required": ["project_title"],
            },
        },
    },
]


class VideoDirectorAgent:
    """全自动多模态视觉剪辑总监 Agent"""

    def __init__(self, target_video_path: str, output_dir: str = DEFAULT_DOWNLOADS, hw_encoder: str = "auto"):
        self.video_path = target_video_path
        self.output_dir = output_dir or DEFAULT_DOWNLOADS
        self.hw_encoder = hw_encoder
        self.actions_taken: List[Dict[str, Any]] = []

    def analyze_video_with_vision(
        self,
        director_prompt: str = "",
        transcript_snippet: str = "",
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        model: Optional[str] = None,
        sample_count: int = 4,
        progress_callback=None,
    ) -> Tuple[bool, Dict[str, Any]]:
        """
        多模态视觉分析：抽取真实关键帧送入视觉大模型，返回画面理解总结 + 自主规划的导演工具指令清单
        """
        if not os.path.exists(self.video_path):
            return False, {"error": "目标视频文件不存在"}

        actual_key = (api_key or get_env_var_safe("LLM_API_KEY") or get_env_var_safe("GEMINI_API_KEY")).strip()
        actual_base = (api_base or get_env_var_safe("LLM_API_BASE") or "https://api.openai.com/v1").strip()
        actual_model = (model or get_env_var_safe("LLM_MODEL") or "gemini-3.8-flash").strip()

        if not actual_key:
            return False, {"error": "请先在设置中配置支持视觉多模态的 API Key"}

        if progress_callback:
            progress_callback(f"正在抽取 {sample_count} 帧高清视频画面探针...")

        frames = extract_visual_keyframes(self.video_path, count=sample_count, width=640)
        if not frames:
            return False, {"error": "提取视频关键帧失败"}

        dur = probe_media_duration(self.video_path) or 30.0
        ts_desc = ", ".join(f"第{ts}秒" for ts, _ in frames)
        extra_req = director_prompt.strip() or (
            "请以顶级短视频剪辑导演的视角：1. 用中文简明描述你在这些画面帧里看到了什么主体与视觉看点；"
            "2. 结合画面与台词，自主调用工具箱规划高光切片(cut_highlight_clip)并撰写一句爆款开场旁白配音(add_ai_voiceover)。"
        )
        text_part = f"视频总时长约 {dur:.1f} 秒，下方按时间顺序附上了 {len(frames)} 帧真实画面（分别位于 {ts_desc}）。\n"
        if transcript_snippet:
            text_part += f"\n台词摘要:\n{transcript_snippet[:2500]}\n"
        text_part += f"\n导演指令:\n{extra_req}"

        content_parts: List[Dict[str, Any]] = [{"type": "text", "text": text_part}]
        for _, jpg_path in frames:
            with open(jpg_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("utf-8")
            content_parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
            })

        if progress_callback:
            progress_callback(f"正在连线视觉导演大模型 ({actual_model}) 审片并规划剪辑指令...")

        payload = {
            "model": actual_model,
            "messages": [{"role": "user", "content": content_parts}],
            "tools": DIRECTOR_TOOLS_DEFINITIONS,
            "tool_choice": "auto",
            "temperature": 0.3,
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {actual_key}",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36",
        }
        endpoint = f"{actual_base.rstrip('/')}/chat/completions"

        try:
            req = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=55) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
            msg = res_data["choices"][0]["message"]
            tool_calls = []
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except Exception:
                    args = {}
                tool_calls.append({"name": fn.get("name", ""), "arguments": args})
            return True, {
                "visual_summary": (msg.get("content") or "").strip(),
                "tool_calls": tool_calls,
                "frames": frames,
            }
        except Exception as e:
            return False, {"error": f"视觉多模态请求失败: {str(e)[:150]}"}

    def execute_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """执行本地导演工具调用"""
        if tool_name == "cut_highlight_clip":
            st = max(0.0, float(arguments.get("start_time", 0.0)))
            et = max(st + 1.0, float(arguments.get("end_time", st + 15.0)))
            title = str(arguments.get("title") or "AI高光片段")
            safe_title = re.sub(r'[\\/*?:"<>|]', "", title).strip()[:70] or "AI高光片段"
            out_p = os.path.join(self.output_dir, f"【AI导演切片】{safe_title}.mp4")
            ok, res_p = cut_local_video_clip(self.video_path, st, et, output_file=out_p, accurate=True, hw_encoder=self.hw_encoder)
            res = {"success": ok, "output_path": res_p, "start": st, "end": et, "title": title}
            self.actions_taken.append({"tool": tool_name, "result": res})
            return res

        if tool_name == "add_ai_voiceover":
            text = str(arguments.get("text") or "")
            voice = str(arguments.get("voice") or "zh-CN-YunxiNeural")
            ok, p, dur = generate_voiceover_mp3(text, voice_name=voice)
            res = {"success": ok, "voice_file": p, "duration": dur, "text": text}
            self.actions_taken.append({"tool": tool_name, "result": res})
            return res

        if tool_name == "reframe_9x16_vertical":
            mode = str(arguments.get("mode") or "smart_track")
            ok, p = reframe_to_vertical(self.video_path, mode=mode, hw_encoder=self.hw_encoder)
            res = {"success": ok, "vertical_path": p, "mode": mode}
            self.actions_taken.append({"tool": tool_name, "result": res})
            return res

        if tool_name == "export_to_jianying_draft":
            title = str(arguments.get("project_title") or "AI导演工程")
            dur = probe_media_duration(self.video_path) or 15.0
            ok, msg = export_to_jianying_project(self.video_path, [(0.0, min(dur, 60.0))], project_name=title)
            res = {"success": ok, "message": msg}
            self.actions_taken.append({"tool": tool_name, "result": res})
            return res

        return {"success": False, "error": f"Unknown tool: {tool_name}"}
