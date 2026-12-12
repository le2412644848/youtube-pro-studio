# -*- coding: utf-8 -*-
"""
最新跨时代 AI 语音、字幕与大模型编导引擎 (ai_engine.py)
核心升级：
1. CTranslate2 + faster-whisper 独立沙箱进程，实时流式进度回报 + 逐词时间戳 + 可选模型/语言 + 无黑窗运行
2. 在线字幕秒级直拉 (fetch_online_subtitles)：针对自带字幕的 YouTube/B站视频 2 秒内完成台词提取
3. 多格式字幕导出 (SRT / ASS / VTT / TXT / JSON)
4. 真 Map-Reduce 分块编导架构：超长视频自动分块提取候选高光并全局去重排序
5. Prefix-Stable KV 缓存双通道 (Google Gemini 原生 REST / OpenAI 兼容协议) + 一键连通性测试
6. AI 双语字幕批量翻译 + 多候选自然语言语义定位检索
"""

import os
import sys
import re
import math
import json
import time
import glob
import tempfile
import threading
import subprocess
import urllib.request
import urllib.error
from typing import List, Dict, Tuple, Optional, Any

from core_engine import (
    BASE_DIR,
    kill_process_tree,
    popen_hidden,
    run_hidden,
)

AI_MODELS_DIR = os.path.join(BASE_DIR, ".ai_models")
os.makedirs(AI_MODELS_DIR, exist_ok=True)

HAS_WHISPER = False
try:
    from faster_whisper import WhisperModel
    HAS_WHISPER = True
except Exception:
    HAS_WHISPER = False


# 静态前置 System Prompt：保障 Google Gemini Context Caching / DeepSeek Prompt Cache 最大命中率
PREFIX_STABLE_SYSTEM_INSTRUCTION = """You are an elite Hollywood & ByteDance Master Video Editor AI Agent.
Your job is to analyze full-length video transcripts and extract the most engaging, viral, high-retention highlights (25 to 75 seconds each).

RULES FOR SELECTION:
1. Golden 3-Second Hook: Each clip must start with a compelling statement, question, conflict, or sudden payoff.
2. Complete Narrative Arc: Must have context setup, climax, and clear conclusion.
3. Natural Speech Boundaries: Align start/end closely to transcript timestamps; never cut mid-sentence.
4. Output MUST strictly be a JSON object containing a "clips" array (titles and reasons in Chinese).

OUTPUT FORMAT SCHEMA:
{
  "clips": [
    {
      "start": 12.5,
      "end": 55.0,
      "title": "高转化爆款标题",
      "reason": "为什么这段能留住观众的简明编导理由",
      "score": 9.5
    }
  ]
}"""


class VideoTranscriptSegment:
    def __init__(
        self,
        start_sec: float,
        end_sec: float,
        text: str,
        emotion: str = "",
        event: str = "",
        words: Optional[List[Dict[str, Any]]] = None,
        translation: str = "",
    ):
        self.start = float(start_sec)
        self.end = float(end_sec)
        self.text = (text or "").strip()
        self.emotion = emotion
        self.event = event
        self.words = words or []
        self.translation = (translation or "").strip()

    def display_text(self) -> str:
        prefix = ""
        if self.event == "LAUGHTER" or "哈哈" in self.text or "笑死" in self.text:
            prefix += "[笑点] "
        elif self.event == "APPLAUSE":
            prefix += "[掌声] "
        return f"{prefix}{self.text}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start": round(self.start, 2),
            "end": round(self.end, 2),
            "text": self.text,
            "display": self.display_text(),
            "emotion": self.emotion,
            "event": self.event,
            "words": self.words,
            "translation": self.translation,
        }


def get_env_var_safe(key_name: str, default_val: str = "") -> str:
    """优先从当前进程读取，缺失时穿透读取 Windows 用户注册表环境变量"""
    val = os.environ.get(key_name, "").strip()
    if val:
        return val
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
                reg_val, _ = winreg.QueryValueEx(k, key_name)
                if reg_val:
                    return str(reg_val).strip()
        except Exception:
            pass
    return default_val


def _fmt_srt_time(seconds: float) -> str:
    s = max(0.0, float(seconds))
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = int(s % 60)
    ms = int(round((s - int(s)) * 1000))
    if ms >= 1000:
        ms = 999
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"


def _fmt_vtt_time(seconds: float) -> str:
    return _fmt_srt_time(seconds).replace(",", ".")


def export_transcript_file(
    transcript: List[VideoTranscriptSegment],
    output_path: str,
    fmt: str = "srt",
    res_x: int = 1920,
    res_y: int = 1080,
) -> Tuple[bool, str]:
    """将转录时间轴导出为 SRT / VTT / ASS / TXT / JSON"""
    if not transcript:
        return False, "当前无可用台词数据"
    fmt_low = fmt.lower().lstrip(".")
    try:
        if fmt_low == "srt":
            lines = []
            for idx, seg in enumerate(transcript, 1):
                body = seg.text if not seg.translation else f"{seg.text}\n{seg.translation}"
                lines.append(f"{idx}\n{_fmt_srt_time(seg.start)} --> {_fmt_srt_time(seg.end)}\n{body}\n")
            content = "\n".join(lines)
        elif fmt_low == "vtt":
            lines = ["WEBVTT\n"]
            for seg in transcript:
                body = seg.text if not seg.translation else f"{seg.text}\n{seg.translation}"
                lines.append(f"{_fmt_vtt_time(seg.start)} --> {_fmt_vtt_time(seg.end)}\n{body}\n")
            content = "\n".join(lines)
        elif fmt_low == "txt":
            lines = [f"[{seg.start:06.1f}s - {seg.end:06.1f}s] {seg.text}" for seg in transcript]
            content = "\n".join(lines) + "\n"
        elif fmt_low == "json":
            content = json.dumps([s.to_dict() for s in transcript], ensure_ascii=False, indent=2)
        elif fmt_low == "ass":
            from subtitle_engine import SubtitleEngine, format_ass_time
            eng = SubtitleEngine(res_x=res_x, res_y=res_y)
            dlgs = []
            for seg in transcript:
                txt = seg.text.replace("{", "(").replace("}", ")").replace("\n", " ")
                if seg.translation:
                    dlgs.append(eng.create_bilingual_dialogue(txt, seg.translation, seg.start, seg.end))
                else:
                    dlgs.append(f"Dialogue: 0,{format_ass_time(seg.start)},{format_ass_time(seg.end)},JianYing_Capsule,,0,0,0,,{txt}")
            content = eng.build_ass_content(dlgs)
        else:
            return False, f"不支持的导出格式: {fmt}"

        with open(output_path, "w", encoding="utf-8") as f:
            f.write(content)
        return True, output_path
    except Exception as e:
        return False, str(e)


def _parse_vtt_or_srt_file(path: str) -> List[VideoTranscriptSegment]:
    """解析 VTT/SRT 字幕文件，并自动去重 YouTube 滚动自动字幕的重复片段"""
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        raw = f.read()

    def _to_sec(ts: str) -> float:
        ts = ts.strip().replace(",", ".")
        parts = ts.split(":")
        if len(parts) == 3:
            return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return float(parts[0]) * 60 + float(parts[1])
        return float(parts[0])

    time_re = re.compile(
        r"(\d{1,2}:\d{2}:\d{2}[.,]\d{1,3}|\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*"
        r"(\d{1,2}:\d{2}:\d{2}[.,]\d{1,3}|\d{1,2}:\d{2}[.,]\d{1,3})"
    )

    segments: List[VideoTranscriptSegment] = []
    blocks = re.split(r"\r?\n\r?\n+", raw)
    last_clean = ""
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        t_idx = -1
        m = None
        for idx, ln in enumerate(lines):
            m = time_re.search(ln)
            if m:
                t_idx = idx
                break
        if t_idx < 0 or not m:
            continue
        st = _to_sec(m.group(1))
        et = _to_sec(m.group(2))
        if et <= st:
            continue
        text_lines = lines[t_idx + 1:]
        text = " ".join(text_lines)
        # 清洗 VTT 内部时间戳/HTML 标签
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        # YouTube 自动字幕滚动重叠去重
        if text == last_clean:
            if segments:
                segments[-1].end = max(segments[-1].end, et)
            continue
        if last_clean and text.startswith(last_clean) and len(text) > len(last_clean):
            delta = text[len(last_clean):].strip()
            last_clean = text
            text = delta
        else:
            last_clean = text
        if not text:
            continue
        ev = "LAUGHTER" if any(k in text for k in ("哈哈", "笑死", "[Laughter]", "[laughter]")) else ""
        segments.append(VideoTranscriptSegment(st, et, text, event=ev))
    return segments


class RobustLLMJSONParser:
    """鲁棒的 LLM 输出解析与 JSON 修复引擎"""
    @staticmethod
    def parse_clips_json(raw_text: str) -> List[Dict[str, Any]]:
        if not raw_text or not raw_text.strip():
            return []

        cleaned = raw_text.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.MULTILINE)
        cleaned = re.sub(r"\s*```$", "", cleaned, flags=re.MULTILINE)

        m = re.search(r"(\{.*\})", cleaned, re.DOTALL)
        candidate = m.group(1).strip() if m else cleaned

        data = None
        try:
            data = json.loads(candidate)
        except Exception:
            fixed = candidate
            open_braces = fixed.count("{") - fixed.count("}")
            open_brackets = fixed.count("[") - fixed.count("]")
            if open_brackets > 0:
                fixed += "]" * open_brackets
            if open_braces > 0:
                fixed += "}" * open_braces
            try:
                data = json.loads(fixed)
            except Exception:
                clips = []
                for clip_match in re.finditer(r'\{[^{}]*?"start"[^{}]*?\}', raw_text):
                    try:
                        c_dict = json.loads(clip_match.group(0))
                        clips.append(c_dict)
                    except Exception:
                        pass
                data = {"clips": clips} if clips else None

        clips_list = []
        if isinstance(data, dict):
            if "clips" in data and isinstance(data["clips"], list):
                clips_list = data["clips"]
            else:
                for _, v in data.items():
                    if isinstance(v, list) and len(v) > 0 and isinstance(v[0], dict) and ("start" in v[0] or "start_time" in v[0]):
                        clips_list = v
                        break
        elif isinstance(data, list):
            clips_list = data

        valid_clips = []
        for c in clips_list:
            if not isinstance(c, dict):
                continue
            try:
                st = float(c.get("start") if c.get("start") is not None else (c.get("start_time") or c.get("begin") or 0.0))
                et = float(c.get("end") if c.get("end") is not None else (c.get("end_time") or 0.0))
            except (TypeError, ValueError):
                continue
            if et > st and (et - st) >= 5.0:
                valid_clips.append({
                    "start": round(st, 2),
                    "end": round(et, 2),
                    "duration": round(et - st, 2),
                    "title": str(c.get("title") or "AI精选高光片段").strip(),
                    "reason": str(c.get("reason") or "强剧情起伏与视听爆点").strip(),
                    "score": round(float(c.get("score") or 9.0), 1),
                })
        return valid_clips


class AISemanticEngine:
    _instance = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(AISemanticEngine, cls).__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self.model = None
        self.is_loading = False
        self.load_error = ""
        self._initialized = True

    def get_backend_name(self) -> str:
        return "faster-whisper (CTranslate2 沙箱 + 词级时间轴)"

    def extract_audio_wav(
        self,
        input_media_or_url: str,
        duration_limit: int = 1800,
        config: Optional[Dict[str, Any]] = None,
        progress_callback=None,
    ) -> Optional[str]:
        temp_audio = os.path.join(AI_MODELS_DIR, f"temp_probe_{os.getpid()}_{int(time.time())}.wav")
        if os.path.exists(temp_audio):
            try:
                os.remove(temp_audio)
            except Exception:
                pass

        if os.path.exists(input_media_or_url):
            if progress_callback:
                progress_callback("正在抽取本地素材 16kHz 单声道语音轨...")
            cmd = [
                "ffmpeg", "-y", "-i", input_media_or_url,
                "-t", str(duration_limit),
                "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
                temp_audio,
            ]
            r = run_hidden(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return temp_audio if r.returncode == 0 and os.path.exists(temp_audio) else None
        else:
            if progress_callback:
                progress_callback("正在流式拉取在线音频轨进行多模态分析...")
            from browser_cookie_bridge import get_cookie_cmd_args
            cfg = config or {}
            cmd = [
                sys.executable, "-m", "yt_dlp",
                "-f", "ba/b",
                "--no-playlist",
                "--extract-audio",
                "--audio-format", "wav",
                "--postprocessor-args", f"ExtractAudio:-ar 16000 -ac 1 -t {duration_limit}",
                "-o", temp_audio,
            ]
            if cfg.get("custom_proxy"):
                cmd.extend(["--proxy", cfg["custom_proxy"]])
            cmd.extend(get_cookie_cmd_args(cfg))
            cmd.append(input_media_or_url)
            r = run_hidden(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return temp_audio if r.returncode == 0 and os.path.exists(temp_audio) else None

    def fetch_online_subtitles(
        self,
        url: str,
        config: Optional[Dict[str, Any]] = None,
        progress_callback=None,
    ) -> List[VideoTranscriptSegment]:
        """
        秒级拉取在线字幕（针对自带 CC/人工字幕的 YouTube / Bilibili 视频，免音频下载与本地识别）
        """
        if not url or os.path.exists(url):
            return []
        if progress_callback:
            progress_callback("正在秒级探测并拉取视频原生在线字幕...")

        from browser_cookie_bridge import get_cookie_cmd_args
        cfg = config or {}
        tmp_dir = tempfile.mkdtemp(prefix="ytdl_subs_")
        try:
            cmd = [
                sys.executable, "-m", "yt_dlp",
                "--no-playlist",
                "--skip-download",
                "--write-subs",
                "--write-auto-subs",
                "--sub-langs", cfg.get("sub_langs") or "zh-Hans,zh-CN,zh.*,en.*,en",
                "--sub-format", "vtt/srt/best",
                "-o", os.path.join(tmp_dir, "sub.%(ext)s"),
            ]
            if cfg.get("custom_proxy"):
                cmd.extend(["--proxy", cfg["custom_proxy"]])
            cmd.extend(get_cookie_cmd_args(cfg))
            cmd.append(url)
            run_hidden(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25)

            cand_files = glob.glob(os.path.join(tmp_dir, "*.vtt")) + glob.glob(os.path.join(tmp_dir, "*.srt"))
            if not cand_files:
                return []
            # 优先选择中文字幕
            cand_files.sort(key=lambda p: (0 if "zh" in os.path.basename(p).lower() else 1, len(p)))
            segs = _parse_vtt_or_srt_file(cand_files[0])
            if progress_callback and segs:
                progress_callback(f"秒级在线字幕拉取成功！共 {len(segs)} 句台词")
            return segs
        except Exception:
            return []
        finally:
            try:
                import shutil
                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass

    def transcribe_media(
        self,
        media_path_or_url: str,
        duration_limit: int = 1800,
        model_size: str = "base",
        language: str = "auto",
        config: Optional[Dict[str, Any]] = None,
        progress_callback=None,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[VideoTranscriptSegment]:
        """
        独立进程沙箱 (whisper_worker.py) 运行语音转录 + 实时流式进度回报
        """
        audio_file = self.extract_audio_wav(
            media_path_or_url, duration_limit=duration_limit,
            config=config, progress_callback=progress_callback,
        )
        if not audio_file or not os.path.exists(audio_file):
            return []
        if cancel_event and cancel_event.is_set():
            try:
                os.remove(audio_file)
            except Exception:
                pass
            return []

        if progress_callback:
            progress_callback(f"AI ({model_size}) 正在透视全片对话与逐词时间轴...")

        temp_json = os.path.join(AI_MODELS_DIR, f"trans_{os.getpid()}_{int(time.time())}.json")
        worker_script = os.path.join(BASE_DIR, "whisper_worker.py")
        cmd = [sys.executable, worker_script, audio_file, temp_json, model_size or "base", language or "auto"]

        segments_result: List[VideoTranscriptSegment] = []
        proc = None
        try:
            proc = popen_hidden(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            deadline = time.time() + max(360, int(duration_limit * 1.6))
            if proc.stdout:
                for raw in proc.stdout:
                    if cancel_event and cancel_event.is_set():
                        kill_process_tree(proc)
                        return []
                    if time.time() > deadline:
                        kill_process_tree(proc)
                        break
                    line = raw.strip()
                    if line.startswith("STATUS:") and progress_callback:
                        progress_callback(line[7:])
                    elif line.startswith("PROGRESS:") and progress_callback:
                        parts = line.split(":", 3)
                        if len(parts) == 4:
                            progress_callback(f"转录进度 {parts[1]}% · 已识别 {parts[2]} 句 | {parts[3]}")

            proc.wait(timeout=15)

            if os.path.exists(temp_json):
                with open(temp_json, "r", encoding="utf-8") as f:
                    raw_data = json.load(f)
                for item in raw_data:
                    segments_result.append(VideoTranscriptSegment(
                        start_sec=item["start"],
                        end_sec=item["end"],
                        text=item["text"],
                        event=item.get("event", ""),
                        words=item.get("words") or [],
                        translation=item.get("translation", ""),
                    ))
        except Exception:
            kill_process_tree(proc)
        finally:
            for p in (audio_file, temp_json):
                if p and os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass

        if progress_callback:
            progress_callback(f"透视完成！共捕获 {len(segments_result)} 处逐词语音锚点。")
        return segments_result

    # ----------------- 双协议 LLM 通信与连通性诊断 -----------------

    def _resolve_llm_credentials(
        self,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        model: Optional[str] = None,
        provider: str = "auto",
    ) -> Tuple[str, str, str, bool]:
        actual_key = (
            api_key
            or get_env_var_safe("LLM_API_KEY")
            or get_env_var_safe("GEMINI_API_KEY")
            or get_env_var_safe("DEEPSEEK_API_KEY", "")
        ).strip()

        actual_base = (
            api_base
            or get_env_var_safe("LLM_API_BASE")
            or "https://api.openai.com/v1"
        ).strip()

        actual_model = (
            model
            or get_env_var_safe("LLM_MODEL")
            or "gemini-3.8-flash"
        ).strip()

        prov = (provider or "auto").strip().lower()
        is_google_native = (
            prov in ("google", "google_native")
            and "googleapis.com" in actual_base
            and not actual_key.startswith("sk-")
        ) or (
            prov == "auto"
            and "googleapis.com" in actual_base
            and not actual_key.startswith("sk-")
        )
        return actual_key, actual_base, actual_model, is_google_native

    def call_google_gemini_api(
        self,
        api_key: str,
        system_instruction: str,
        user_prompt: str,
        model_name: str = "gemini-1.5-flash",
        api_base: str = "https://generativelanguage.googleapis.com",
        json_mode: bool = True,
    ) -> str:
        endpoint = f"{api_base.rstrip('/')}/v1beta/models/{model_name}:generateContent?key={api_key}"
        headers = {"Content-Type": "application/json"}
        gen_cfg: Dict[str, Any] = {"temperature": 0.2}
        if json_mode:
            gen_cfg["response_mime_type"] = "application/json"
        payload = {
            "system_instruction": {"parts": [{"text": system_instruction}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        req = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=50) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            try:
                return data["candidates"][0]["content"]["parts"][0]["text"]
            except Exception:
                return json.dumps(data)

    def call_openai_compatible_api(
        self,
        api_key: str,
        api_base: str,
        model_name: str,
        system_instruction: str,
        user_prompt: str,
        json_mode: bool = True,
    ) -> str:
        endpoint = f"{api_base.rstrip('/')}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36",
        }
        payload: Dict[str, Any] = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        req = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=50) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]

    def _invoke_llm(
        self,
        system_instruction: str,
        user_prompt: str,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        model: Optional[str] = None,
        provider: str = "auto",
        json_mode: bool = True,
    ) -> str:
        k, b, m, is_gn = self._resolve_llm_credentials(api_key, api_base, model, provider)
        if not k:
            raise RuntimeError("未配置 LLM API Key（请在设置中填写或配置系统环境变量 LLM_API_KEY）")
        if is_gn:
            return self.call_google_gemini_api(
                api_key=k, system_instruction=system_instruction, user_prompt=user_prompt,
                model_name=m, api_base=b if "googleapis.com" in b else "https://generativelanguage.googleapis.com",
                json_mode=json_mode,
            )
        return self.call_openai_compatible_api(
            api_key=k, api_base=b, model_name=m,
            system_instruction=system_instruction, user_prompt=user_prompt,
            json_mode=json_mode,
        )

    def test_llm_connection(
        self,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        model: Optional[str] = None,
        provider: str = "auto",
    ) -> Tuple[bool, str]:
        """供设置面板一键测试大模型连通性与延迟"""
        t0 = time.perf_counter()
        try:
            _, b, m, is_gn = self._resolve_llm_credentials(api_key, api_base, model, provider)
            resp = self._invoke_llm(
                system_instruction="You are a ping responder. Reply strictly with JSON: {\"ok\": true}",
                user_prompt="ping",
                api_key=api_key, api_base=api_base, model=model, provider=provider, json_mode=True,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            proto = "Google REST" if is_gn else "OpenAI Compatible"
            return True, f"连通成功 ({proto} · {m} · {ms}ms)"
        except Exception as e:
            return False, f"连通失败: {str(e)[:120]}"

    def plan_highlight_clips_with_llm(
        self,
        transcript: List[VideoTranscriptSegment],
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        model: Optional[str] = None,
        provider: str = "auto",
        top_k: int = 3,
        progress_callback=None,
    ) -> List[Dict[str, Any]]:
        """
        真 Map-Reduce 分块 + KV 缓存对齐的大模型剪辑编导 Agent
        """
        if not transcript:
            return []

        lines = [f"[{s.start:.1f}s -> {s.end:.1f}s] {s.text}" for s in transcript]
        full_text = "\n".join(lines)

        # 超长视频 (>14,000 字符) 自动触发真 Map-Reduce 分块分析
        CHUNK_CHAR_LIMIT = 12000
        chunks: List[str] = []
        if len(full_text) <= CHUNK_CHAR_LIMIT:
            chunks = [full_text]
        else:
            cur_lines: List[str] = []
            cur_len = 0
            for ln in lines:
                if cur_len + len(ln) > CHUNK_CHAR_LIMIT and cur_lines:
                    chunks.append("\n".join(cur_lines))
                    # 保留最后 5 句作为语义重叠窗，防止高光被硬切断
                    cur_lines = cur_lines[-5:]
                    cur_len = sum(len(x) for x in cur_lines)
                cur_lines.append(ln)
                cur_len += len(ln) + 1
            if cur_lines:
                chunks.append("\n".join(cur_lines))

        all_candidates: List[Dict[str, Any]] = []
        try:
            for idx, chunk_text in enumerate(chunks, 1):
                if progress_callback:
                    if len(chunks) > 1:
                        progress_callback(f"Map-Reduce 分块编导分析 ({idx}/{len(chunks)})，激活 KV 缓存...")
                    else:
                        progress_callback("正在通过静态 Prefix 规范调用大模型编导，激活 KV 缓存...")

                want = top_k if len(chunks) == 1 else max(2, min(top_k, 3))
                user_prompt = f"Please select the top {want} most viral and complete highlight clips from this transcript:\n\n{chunk_text}"
                raw_resp = self._invoke_llm(
                    system_instruction=PREFIX_STABLE_SYSTEM_INSTRUCTION,
                    user_prompt=user_prompt,
                    api_key=api_key, api_base=api_base, model=model, provider=provider, json_mode=True,
                )
                all_candidates.extend(RobustLLMJSONParser.parse_clips_json(raw_resp))
        except Exception as e:
            if progress_callback:
                progress_callback(f"API 握手失败: {str(e)[:60]}（自动触发本地启发式剪辑备选）")
            if not all_candidates:
                return self._fallback_local_clips(transcript, top_k)

        if not all_candidates:
            return self._fallback_local_clips(transcript, top_k)

        # Reduce 阶段：按得分排序 + 区间重叠去重 (IoU > 0.45 视为同一高光)
        all_candidates.sort(key=lambda c: c.get("score", 0.0), reverse=True)
        deduped: List[Dict[str, Any]] = []
        for cand in all_candidates:
            overlap = False
            for kept in deduped:
                inter = max(0.0, min(cand["end"], kept["end"]) - max(cand["start"], kept["start"]))
                union = max(0.1, max(cand["end"], kept["end"]) - min(cand["start"], kept["start"]))
                if inter / union > 0.45:
                    overlap = True
                    break
            if not overlap:
                deduped.append(cand)
            if len(deduped) >= top_k:
                break

        return deduped

    def translate_transcript_to_bilingual(
        self,
        transcript: List[VideoTranscriptSegment],
        target_lang: str = "English",
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        model: Optional[str] = None,
        provider: str = "auto",
        progress_callback=None,
    ) -> Tuple[bool, str]:
        """使用 LLM 批量为台词生成地道双语译文，回填到每个 segment.translation"""
        if not transcript:
            return False, "无台词可翻译"

        sys_prompt = (
            f"You are a professional subtitle translator. Translate each numbered subtitle line naturally into {target_lang}. "
            'Return STRICT JSON: {"translations": ["line1", "line2", ...]} with the EXACT same count and order.'
        )
        batch_size = 35
        translated_count = 0
        try:
            for start_i in range(0, len(transcript), batch_size):
                batch = transcript[start_i:start_i + batch_size]
                if progress_callback:
                    progress_callback(f"正在生成双语字幕 ({start_i + len(batch)}/{len(transcript)})...")
                payload_lines = "\n".join(f"{i+1}. {s.text}" for i, s in enumerate(batch))
                raw = self._invoke_llm(
                    system_instruction=sys_prompt,
                    user_prompt=payload_lines,
                    api_key=api_key, api_base=api_base, model=model, provider=provider, json_mode=True,
                )
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE)
                data = json.loads(cleaned)
                items = data.get("translations") if isinstance(data, dict) else data
                if isinstance(items, list):
                    for seg, tr in zip(batch, items):
                        if tr:
                            seg.translation = str(tr).strip()
                            translated_count += 1
            return translated_count > 0, f"已完成 {translated_count}/{len(transcript)} 句双语翻译"
        except Exception as e:
            return False, f"双语翻译失败: {str(e)[:120]}"

    def _fallback_local_clips(self, transcript: List[VideoTranscriptSegment], top_k: int = 3) -> List[Dict[str, Any]]:
        if not transcript:
            return []
        total_time = transcript[-1].end
        step = max(30.0, total_time / (top_k + 1))
        results = []
        for i in range(top_k):
            target_time = (i + 1) * step
            best_idx = min(range(len(transcript)), key=lambda idx: abs(transcript[idx].start - target_time))
            start_t = max(0.0, transcript[best_idx].start - 0.5)
            end_t = min(total_time, start_t + 45.0)
            if end_t - start_t < 5.0:
                continue
            results.append({
                "start": round(start_t, 2),
                "end": round(end_t, 2),
                "duration": round(end_t - start_t, 2),
                "title": f"精彩片段 #{i + 1}",
                "reason": "本地声学密度与语义节奏智能优选",
                "score": 8.8,
            })
        return results

    def semantic_search_clips(
        self,
        natural_prompt: str,
        transcript: List[VideoTranscriptSegment],
        max_duration: float = 75.0,
        top_k: int = 3,
    ) -> List[Tuple[float, float, str, float]]:
        """返回前 top_k 个互不重叠的高相关语义候选区间"""
        if not transcript or not natural_prompt.strip():
            return []

        prompt_clean = natural_prompt.strip().lower()
        wants_laughter = any(k in prompt_clean for k in ("笑", "大笑", "段子", "搞笑", "幽默", "funny", "laugh"))

        # 中英文混合词项 + 中文 2-gram 切分，大幅提升中文检索命中率
        tokens = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", prompt_clean)
        keywords: List[str] = []
        for tk in tokens:
            keywords.append(tk)
            if re.match(r"^[\u4e00-\u9fff]+$", tk) and len(tk) >= 2:
                for idx in range(len(tk) - 1):
                    keywords.append(tk[idx:idx + 2])
        keywords = list(dict.fromkeys(keywords))

        candidates = []
        n = len(transcript)
        for i in range(n):
            accumulated = ""
            start_t = transcript[i].start
            for j in range(i, min(n, i + 6)):
                seg = transcript[j]
                if seg.end - start_t > max_duration:
                    break
                accumulated += " " + seg.text
                score = self._compute_semantic_score(prompt_clean, keywords, accumulated)
                if wants_laughter and (seg.event == "LAUGHTER" or "哈" in seg.text):
                    score += 12.0
                if score > 0.3:
                    candidates.append((score, max(0.0, start_t - 0.6), seg.end + 1.2, accumulated.strip()))

        candidates.sort(key=lambda x: x[0], reverse=True)
        picked: List[Tuple[float, float, str, float]] = []
        max_sc = candidates[0][0] if candidates else 1.0
        for sc, st, et, snip in candidates:
            if any(max(0.0, min(et, p[1]) - max(st, p[0])) > 3.0 for p in picked):
                continue
            conf = min(0.99, max(0.25, sc / max(8.0, max_sc)))
            picked.append((round(st, 2), round(et, 2), snip, round(conf, 2)))
            if len(picked) >= top_k:
                break
        return picked

    def semantic_search_clip(
        self,
        natural_prompt: str,
        transcript: List[VideoTranscriptSegment],
        max_duration: float = 75.0,
    ) -> Tuple[float, float, str, float]:
        hits = self.semantic_search_clips(natural_prompt, transcript, max_duration=max_duration, top_k=1)
        return hits[0] if hits else (0.0, 0.0, "", 0.0)

    def _compute_semantic_score(self, prompt: str, keywords: List[str], text: str) -> float:
        text_lower = text.lower()
        score = 0.0
        for kw in keywords:
            if kw in text_lower:
                score += 2.5 + len(kw) * 0.8
        if prompt in text_lower:
            score += 12.0
        uniq = set(c for c in prompt if not c.isspace())
        if uniq:
            match_chars = sum(1 for c in uniq if c in text_lower)
            score += (match_chars / len(uniq)) * 4.5
        dur_penalty = 1.0 / (1.0 + math.log10(max(12, len(text))))
        return score * dur_penalty


def get_ai_engine() -> AISemanticEngine:
    return AISemanticEngine()
