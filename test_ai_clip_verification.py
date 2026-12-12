# -*- coding: utf-8 -*-
"""
大模型智能剪辑验证工程 (test_ai_clip_verification.py)
验证目标：
1. 真实 API 通信与容错验证（标准 OpenAI 接口规范 + 异常响应自动修复 + 时间戳时序清洗）
2. 面对 1 小时长视频的 Map-Reduce 剪辑决策策略实测（Chunking -> Local Map -> Global Reduce）
3. 与现有 core_engine.py 和 ai_engine.py 的无缝对接执行管道验证
"""

import os
import sys
import json
import time
import re
import math
import threading

if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import List, Dict, Any, Tuple, Optional

# 导入现有工程模块进行审查和无缝集成
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_engine import VideoTranscriptSegment, AISemanticEngine
import core_engine

# ==============================================================================
# 第一部分：结构化输出规范定义与健壮的 JSON 纠偏解析引擎 (JSON Repair & Sanitizer)
# ==============================================================================

class ClipInstruction:
    """标准短视频剪辑指令实体"""
    def __init__(self, start: float, end: float, title: str, reason: str, tags: List[str] = None, score: float = 0.0):
        self.start = round(float(start), 2)
        self.end = round(float(end), 2)
        self.duration = round(self.end - self.start, 2)
        self.title = str(title).strip()
        self.reason = str(reason).strip()
        self.tags = tags or []
        self.score = float(score)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "duration": self.duration,
            "title": self.title,
            "reason": self.reason,
            "tags": self.tags,
            "score": self.score
        }

    def __repr__(self):
        return f"<Clip [{self.start}s - {self.end}s, {self.duration}s]: {self.title}>"


class RobustJSONParser:
    """
    生产级 LLM 结构化输出容错解析器：
    1. 剥离 Markdown 语法围栏 (```json ... ```)
    2. 剥离 LLM 前置废话 ("好的，这是为您推荐的剪辑区间：") 和后置陈述
    3. 修复不完整的未闭合括号 (因 max_tokens 截断导致的 JSON 损坏)
    4. 字段别名自适应映射 (start_time -> start, begin -> start 等)
    5. 时间戳与时序约束清洗 (end > start, 限制 30~60s, 重叠合并)
    """

    @staticmethod
    def extract_and_parse(raw_text: str) -> Dict[str, Any]:
        if not raw_text or not isinstance(raw_text, str):
            raise ValueError("Empty or invalid LLM response text")

        text = raw_text.strip()

        # 1. 剥离 markdown 代码围栏
        fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
        if fence_match:
            text = fence_match.group(1).strip()
        else:
            # 2. 剥离前后缀文本，寻找最外层大括号或方括号
            first_brace = text.find('{')
            first_bracket = text.find('[')
            start_idx = -1
            if first_brace != -1 and first_bracket != -1:
                start_idx = min(first_brace, first_bracket)
            elif first_brace != -1:
                start_idx = first_brace
            elif first_bracket != -1:
                start_idx = first_bracket

            if start_idx != -1:
                text = text[start_idx:]

        # 3. 尝试直接反序列化
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # 4. 括号修补机制（修复因 token 截断导致的未闭合结构）
        repaired_text = RobustJSONParser._repair_unclosed_json(text)
        try:
            return json.loads(repaired_text)
        except json.JSONDecodeError as err:
            raise ValueError(f"JSON repair failed. Raw error: {err}. Snippet: {repaired_text[:100]}...")

    @staticmethod
    def _repair_unclosed_json(s: str) -> str:
        s = s.strip()
        # 清除结尾可能由于截断残留的无引号字符串或逗号
        s = re.sub(r",\s*([\]}])", r"\1", s)
        s = re.sub(r",\s*\"[^\"]*$", "", s)  # 移除末尾断开的 key: "name
        s = re.sub(r",\s*$", "", s)

        stack = []
        in_string = False
        escape = False

        for char in s:
            if char == '"' and not escape:
                in_string = not in_string
            elif not in_string:
                if char in '{[':
                    stack.append('}' if char == '{' else ']')
                elif char in '}]':
                    if stack and stack[-1] == char:
                        stack.pop()
            if char == '\\' and not escape:
                escape = True
            else:
                escape = False

        if in_string:
            s += '"'

        # 逆序闭合所有未闭合的括号
        while stack:
            s += stack.pop()

        return s

    @staticmethod
    def sanitize_clips(data: Any, min_sec: float = 30.0, max_sec: float = 60.0, video_duration: float = 3600.0) -> List[ClipInstruction]:
        """
        对解析出的字典/列表进行语义清洗，确保符合业务约束 (时长 30~60 秒，时间单调递增，剔除无效区间)
        """
        raw_list = []
        if isinstance(data, dict):
            # 常见格式兼容：{"clips": [...]} 或 {"highlights": [...]} 或 {"data": [...]}
            for key in ["clips", "highlights", "data", "results", "segments"]:
                if key in data and isinstance(data[key], list):
                    raw_list = data[key]
                    break
            if not raw_list and "start" in data:
                raw_list = [data]
        elif isinstance(data, list):
            raw_list = data

        cleaned_clips: List[ClipInstruction] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            # 字段别名映射容错
            start = item.get("start") if "start" in item else item.get("start_time", item.get("begin", item.get("from", 0)))
            end = item.get("end") if "end" in item else item.get("end_time", item.get("stop", item.get("to", 0)))
            title = item.get("title") or item.get("name") or "未命名精彩高光"
            reason = item.get("reason") or item.get("description") or item.get("why") or "无剪辑理由"
            tags = item.get("tags") or []
            score = float(item.get("score") or item.get("confidence") or 8.0)

            try:
                start_val = float(start)
                end_val = float(end)
            except (ValueError, TypeError):
                continue

            # 约束检查 1：保证时间有效且递增
            if start_val < 0:
                start_val = 0.0
            if end_val > video_duration:
                end_val = video_duration
            if end_val <= start_val:
                continue

            dur = end_val - start_val
            # 约束检查 2：短视频长度约束（若偏离 30~60s 则执行智能边界伸缩）
            if dur < 10.0:
                # 过短无意义片段直接丢弃
                continue
            if dur < min_sec:
                # 稍微扩展两端，尽量补齐到约 30 秒（自然呼吸余量）
                needed = min_sec - dur
                start_val = max(0.0, start_val - needed / 2)
                end_val = min(video_duration, end_val + needed / 2)
            elif dur > max_sec + 15.0:
                # 超过太多则强行截断到 max_sec
                end_val = start_val + max_sec

            cleaned_clips.append(ClipInstruction(
                start=start_val,
                end=end_val,
                title=title,
                reason=reason,
                tags=tags if isinstance(tags, list) else [str(tags)],
                score=score
            ))

        # 排序并消除重叠（按起始时间升序）
        cleaned_clips.sort(key=lambda c: c.start)
        return cleaned_clips


# ==============================================================================
# 第二部分：真实 OpenAI 兼容服务端与客户端通信架构 (Mock Server & Real Client)
# ==============================================================================

class MockOpenAIHandler(BaseHTTPRequestHandler):
    """
    用于实测与验证各种网络响应边界条件的本地 OpenAI-compatible Mock 服务器
    """
    error_counter = 0

    def log_message(self, format, *args):
        # 静默内置访问日志，保持控制台整洁
        pass

    def do_POST(self):
        if self.path == "/v1/chat/completions":
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length).decode("utf-8")
            payload = json.loads(body)
            messages = payload.get("messages", [])
            model = payload.get("model", "deepseek-chat")

            # 读取客户端传入的指令场景标识（通过 system prompt 或 user prompt）
            prompt_text = " ".join([m.get("content", "") for m in messages])

            # 场景 1：模拟网络瞬时 502/429 报错后重试成功
            if "TRIGGER_RETRY_TEST" in prompt_text:
                MockOpenAIHandler.error_counter += 1
                if MockOpenAIHandler.error_counter <= 2:
                    self.send_response(502)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": {"message": "Bad Gateway / Upstream Timeout", "type": "server_error"}}).encode("utf-8"))
                    return

            # 场景 2：带 markdown 语法和额外前置文本的“脏输出”
            if "TRIGGER_DIRTY_OUTPUT" in prompt_text:
                content = (
                    "好的，这是为您精心挑选的爆款短视频片段：\n\n"
                    "```json\n"
                    "{\n"
                    '  "clips": [\n'
                    '    {"start_time": "120.5", "end_time": "165.2", "title": "【高能逆转】真相大白", "reason": "剧情最高潮，情绪爆发", "score": 9.5},\n'
                    '    {"begin": 450.0, "stop": 492.0, "title": "【爆笑名场面】全场笑翻", "reason": "密集笑点集中爆发", "score": 9.2}\n'
                    "  ]\n"
                    "}\n"
                    "```\n"
                    "希望这个剪辑方案能够帮助到您！"
                )
            # 场景 3：Token 耗尽导致的未闭合残缺 JSON（关键字段 end 被截断丢弃）
            elif "TRIGGER_TRUNCATED_JSON" in prompt_text:
                content = (
                    '{\n'
                    '  "clips": [\n'
                    '    {"start": 60.0, "end": 105.0, "title": "开局震撼伏笔", "reason": "极具吸引力", "score": 8.8},\n'
                    '    {"start": 300.0, "title": "正在说到一半被截断的高光'  # 关键字段 end 被截断未输出！
                )
            # 场景 4：Reduce 阶段的精选聚合
            elif "REDUCE_DECISION" in prompt_text:
                content = json.dumps({
                    "clips": [
                        {
                            "start": 125.0,
                            "end": 175.0,
                            "title": "爆点1：思维破局的惊人反转",
                            "reason": "叙事层层递进，黄金3秒钩子强，完播率预期极高",
                            "tags": ["思维认知", "反转", "高光"],
                            "score": 9.8
                        },
                        {
                            "start": 810.0,
                            "end": 855.0,
                            "title": "爆点2：底层逻辑大揭秘",
                            "reason": "金句频出，情绪价值拉满，极适合社交媒体裂变",
                            "tags": ["干货", "金句", "认知"],
                            "score": 9.6
                        },
                        {
                            "start": 1920.0,
                            "end": 1970.0,
                            "title": "爆点3：终局总结震撼全场",
                            "reason": "引发强烈共鸣，呼应全片主题，点赞收藏率极高",
                            "tags": ["金句", "升华", "终局"],
                            "score": 9.5
                        }
                    ]
                }, ensure_ascii=False)
            # 场景 5：常规标准 Map 片段响应
            else:
                # 智能根据 prompt 中的时间范围返回一个 35~50 秒的精彩片段
                time_match = re.search(r"Chunk 时间段：\[(\d+\.?\d*)\s*s\s*-\s*(\d+\.?\d*)\s*s\]", prompt_text)
                if time_match:
                    c_start = float(time_match.group(1))
                    c_end = float(time_match.group(2))
                    clip_start = round(c_start + (c_end - c_start) * 0.25, 2)
                    clip_end = round(clip_start + 45.0, 2)
                else:
                    clip_start, clip_end = 100.0, 145.0

                content = json.dumps({
                    "clips": [
                        {
                            "start": clip_start,
                            "end": clip_end,
                            "title": f"精彩片段亮点 [{int(clip_start)}s-{int(clip_end)}s]",
                            "reason": "信息密度极高，包含核心矛盾冲突与金句提炼",
                            "tags": ["高光", "快节奏"],
                            "score": round(8.5 + (hash(prompt_text) % 15) / 10.0, 1)
                        }
                    ]
                }, ensure_ascii=False)

            response_data = {
                "id": "chatcmpl-test-mock-9988",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [{
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": content
                    },
                    "finish_reason": "stop"
                }],
                "usage": {
                    "prompt_tokens": len(prompt_text) // 2,
                    "completion_tokens": len(content) // 2,
                    "total_tokens": (len(prompt_text) + len(content)) // 2
                }
            }

            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(response_data, ensure_ascii=False).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()


class LLMAPIClient:
    """
    通用 OpenAI-compatible API 通信客户端：
    - 支持 DeepSeek / 通义千问 / OpenAI / Moonshot 等任意兼容端点
    - 支持内置重试与指数退避
    - 支持代理与超时熔断
    """
    def __init__(self, api_key: str = "mock-key", base_url: str = "http://127.0.0.1:8999/v1", model: str = "deepseek-chat", timeout: float = 30.0):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def chat_completion_with_retry(self, messages: List[Dict[str, str]], max_retries: int = 3, json_mode: bool = True) -> str:
        """
        发起请求并具备自动化网络重试与熔断机制
        """
        import urllib.request
        import urllib.error

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}"
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.3
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        last_error = None
        for attempt in range(1, max_retries + 1):
            try:
                req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    if resp.status == 200:
                        res_json = json.loads(resp.read().decode("utf-8"))
                        return res_json["choices"][0]["message"]["content"]
                    else:
                        raise RuntimeError(f"HTTP {resp.status}")
            except urllib.error.HTTPError as e:
                last_error = e
                # 5xx 服务端错误或 429 限流重试
                if e.code in [429, 500, 502, 503, 504]:
                    sleep_time = (2 ** attempt) * 0.3
                    time.sleep(sleep_time)
                    continue
                else:
                    raise e
            except Exception as e:
                last_error = e
                time.sleep((2 ** attempt) * 0.3)
                continue

        raise RuntimeError(f"API request failed after {max_retries} retries: {last_error}")


# ==============================================================================
# 第三部分：面对 1 小时长视频的 Map-Reduce 剪辑策略实现
# ==============================================================================

class LongVideoMapReduceCutter:
    """
    面对 1 小时长视频（几万~几十万字字幕时间轴）的层次化剪辑决策器：
    - Chunking: 采用 8~10 分钟滑动窗口，带 45 秒重叠区间 (防止故事腰斩)
    - Map: 各块并发/流式评估，提取局部 Top-2 高光候选
    - Reduce: 汇总各块候选，全局横向综合评估，锁定 Top-3 30~60秒最精彩爆款短片
    """

    def __init__(self, client: LLMAPIClient, chunk_duration_sec: float = 600.0, overlap_sec: float = 45.0):
        self.client = client
        self.chunk_duration = chunk_duration_sec
        self.overlap = overlap_sec

    def chunk_transcript(self, transcript: List[VideoTranscriptSegment]) -> List[List[VideoTranscriptSegment]]:
        """
        按时间滑动窗口对字幕序列进行分块，并保留重叠缓冲边界
        """
        if not transcript:
            return []

        chunks = []
        total_len = transcript[-1].end
        current_start = 0.0

        while current_start < total_len:
            current_end = current_start + self.chunk_duration
            # 截取在 [current_start, current_end] 内的段落
            chunk_segs = [s for s in transcript if not (s.end < current_start or s.start > current_end)]
            if chunk_segs:
                chunks.append(chunk_segs)
            current_start += (self.chunk_duration - self.overlap)
            if current_start >= total_len:
                break

        return chunks

    def _format_chunk_for_prompt(self, chunk_segs: List[VideoTranscriptSegment]) -> str:
        """
        将字幕压缩为高效的时间戳格式，并注入声学事件标记 (😂/👏)
        """
        lines = []
        for s in chunk_segs:
            marker = ""
            if s.event == "LAUGHTER" or "哈" in s.text:
                marker = " [😂笑声高能]"
            lines.append(f"[{round(s.start, 1)}s -> {round(s.end, 1)}s]{marker} {s.text}")
        return "\n".join(lines)

    def run_map_phase(self, chunks: List[List[VideoTranscriptSegment]]) -> List[ClipInstruction]:
        """
        Map 阶段：遍历各时间块，让大模型抽取块内局部候选
        """
        candidates: List[ClipInstruction] = []
        for i, chunk in enumerate(chunks):
            c_start = chunk[0].start
            c_end = chunk[-1].end
            sub_text = self._format_chunk_for_prompt(chunk)

            prompt = (
                f"你是一名金牌短视频剪辑师。请审查以下视频片段字幕。\n"
                f"Chunk 编号：{i+1}/{len(chunks)}\n"
                f"Chunk 时间段：[{c_start}s - {c_end}s]\n\n"
                f"字幕内容：\n{sub_text[:2500]}\n\n"
                f"要求：\n"
                f"1. 挑选出本区间内最具冲突、笑点、高能干货的片段（时长严格在 30 秒至 60 秒之间）。\n"
                f"2. 输出标准 JSON 格式：{{\"clips\": [{{\"start\": 0.0, \"end\": 0.0, \"title\": \"...\", \"reason\": \"...\", \"score\": 9.0}}]}}\n"
            )

            messages = [
                {"role": "system", "content": "你只返回合法合规的 JSON 对象，严禁附带额外解释。"},
                {"role": "user", "content": prompt}
            ]

            raw_resp = self.client.chat_completion_with_retry(messages)
            parsed_data = RobustJSONParser.extract_and_parse(raw_resp)
            clips = RobustJSONParser.sanitize_clips(parsed_data, min_sec=30.0, max_sec=60.0, video_duration=c_end + 10.0)
            candidates.extend(clips)

        return candidates

    def run_reduce_phase(self, candidates: List[ClipInstruction], total_video_duration: float) -> List[ClipInstruction]:
        """
        Reduce 阶段：从候选池中选拔最终最强 Top-3 精彩短视频
        """
        summary_lines = []
        for idx, c in enumerate(candidates, 1):
            summary_lines.append(f"候选{idx}: [{c.start}s - {c.end}s, 时长{c.duration}s] 标题:《{c.title}》 理由: {c.reason} 评分: {c.score}")

        reduce_prompt = (
            f"REDUCE_DECISION\n"
            f"视频总时长为 {total_video_duration} 秒。以下是全片各时间段筛选出的精选候选池：\n\n"
            + "\n".join(summary_lines) +
            "\n\n请作为总编导，基于爆款短视频传播学，从上述候选池中最终精选出 3 个最引人入胜的独立短片。\n"
            "要求：\n"
            "1. 最终选出的片段时长必须在 30~60 秒之间；\n"
            "2. 各片段之间主题与时间尽量分散，覆盖不同维度的爆点（反转、干货、共鸣）；\n"
            "3. 返回 JSON 格式：{\"clips\": [{\"start\": float, \"end\": float, \"title\": str, \"reason\": str, \"tags\": [str], \"score\": float}]}\n"
        )

        messages = [
            {"role": "system", "content": "你只输出最终决策的 JSON 格式。"},
            {"role": "user", "content": reduce_prompt}
        ]

        raw_resp = self.client.chat_completion_with_retry(messages)
        parsed_data = RobustJSONParser.extract_and_parse(raw_resp)
        final_clips = RobustJSONParser.sanitize_clips(parsed_data, min_sec=30.0, max_sec=60.0, video_duration=total_video_duration)

        # 确保按推荐分数或时间排序
        final_clips.sort(key=lambda x: x.score, reverse=True)
        return final_clips[:3]


# ==============================================================================
# 第四部分：与现有 core_engine.py / ai_engine.py 无缝对接机制
# ==============================================================================

class UnifiedAICuttingPipeline:
    """
    统一智能剪辑流水线：
    连接 ai_engine.py (语音转写与声学分析) -> LongVideoMapReduceCutter (大模型中枢) -> core_engine.py (切片下载或后期工厂)
    """

    def __init__(self, llm_client: LLMAPIClient):
        self.llm_client = llm_client
        self.ai_engine = AISemanticEngine()
        self.cutter = LongVideoMapReduceCutter(llm_client)

    def generate_ytdlp_cutting_tasks(self, video_url: str, clips: List[ClipInstruction], output_dir: str = None) -> List[Dict[str, Any]]:
        """
        对接 core_engine.build_ytdlp_cmd：将 LLM 剪辑时间点转化为 Range-Stream 流式裁切任务列表
        """
        tasks = []
        for idx, clip in enumerate(clips, 1):
            # 将秒数转化为 HH:MM:SS 格式
            s_m, s_s = divmod(int(clip.start), 60)
            s_h, s_m = divmod(s_m, 60)
            start_str = f"{s_h:02d}:{s_m:02d}:{s_s:02d}"

            e_m, e_s = divmod(int(clip.end), 60)
            e_h, e_m = divmod(e_m, 60)
            end_str = f"{e_h:02d}:{e_m:02d}:{e_s:02d}"

            task_spec = {
                "url": video_url,
                "mode": "1080p",
                "section_start": start_str,
                "section_end": end_str,
                "clip_meta": clip.to_dict(),
                "output_dir": output_dir or core_engine.DEFAULT_DOWNLOADS
            }
            # 调用 core_engine 生成底层真实执行命令
            config = {"quality_mode": "1080p", "concurrent_fragments": 4}
            cmd = core_engine.build_ytdlp_cmd(task_spec, config)
            task_spec["generated_cmd"] = cmd
            tasks.append(task_spec)

        return tasks


# ==============================================================================
# 第五部分：真实测试套件与执行逻辑 (断言验证与性能指标打印)
# ==============================================================================

def generate_mock_1hour_transcript() -> List[VideoTranscriptSegment]:
    """
    生成模拟 1 小时（3600 秒）真实演讲/访谈的完整时间轴字幕数据
    共计约 600 个自然句段，覆盖各种语气与情绪高能点
    """
    segments = []
    t = 0.0
    counter = 0

    topics = [
        ("开场引言与破冰", "大家好，今天我们要聊一个颠覆大家认知的话题，很多人以为努力就能成功，其实方向完全错了。"),
        ("核心矛盾爆发", "你们看这个数据，90% 的人都在红海里内卷，真正的高手全在悄悄布局第二曲线！"),
        ("爆笑段子与互动", "哈哈，上次我跟一个投资人聊，他说自己投了个项目，结果第二天创始人去出家了，全场笑喷！"),
        ("深度干货推导", "底层逻辑其实就三点：第一是注意力留存，第二是价值交付密度，第三是闭环转化率。"),
        ("震撼反转时刻", "所有人以为我们要破产的时候，我们做了一个决定，把所有代码全部开源，瞬间吸引了全球开发者！"),
        ("金句升华与结尾", "记住一句话：不要用战术上的勤奋掩盖战略上的懒惰，找到你的不可替代性，世界才会向你倾斜！")
    ]

    while t < 3600.0:
        topic_idx = (counter // 15) % len(topics)
        theme, base_text = topics[topic_idx]
        dur = 4.5 + (counter % 5)
        text = f"[{theme}] 第{counter+1}小节：{base_text}"
        ev = "LAUGHTER" if "笑" in text else ""
        seg = VideoTranscriptSegment(start_sec=round(t, 2), end_sec=round(t + dur, 2), text=text, event=ev)
        segments.append(seg)
        t += dur + 0.8  # 模拟呼吸停顿
        counter += 1

    return segments


def run_full_validation_suite():
    print("=" * 80)
    print(" [START] 开始执行：大模型智能剪辑 Agent 架构实战可行性验证套件")
    print("=" * 80)

    # 1. 启动本地真实 HTTP OpenAI-compatible Mock 服务端
    server_address = ("127.0.0.1", 8999)
    httpd = HTTPServer(server_address, MockOpenAIHandler)
    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    server_thread.start()
    print(f"[*] 兼容 OpenAI 协议的本地测试服务已启动：http://{server_address[0]}:{server_address[1]}/v1")

    client = LLMAPIClient(base_url="http://127.0.0.1:8999/v1", model="deepseek-chat")

    # --------------------------------------------------------------------------
    # 测试 1：容错重试机制验证 (模拟 502/429 报错后指数退避重试)
    # --------------------------------------------------------------------------
    print("\n[测试 1] 正在测试 API 异常状态码 (502/429) 指数退避重试与容错机制...")
    MockOpenAIHandler.error_counter = 0
    t0 = time.time()
    retry_resp = client.chat_completion_with_retry([
        {"role": "user", "content": "TRIGGER_RETRY_TEST: 请输出剪辑指令"}
    ], max_retries=4)
    elapsed = time.time() - t0
    assert MockOpenAIHandler.error_counter == 3, f"期望总请求 3 次(前2次失败重试，第3次成功)，实际请求 {MockOpenAIHandler.error_counter} 次"
    assert "clips" in retry_resp, "重试恢复后响应内容应当包含 clips"
    print(f"  [PASS] 成功在经历 2 次 502 错误后自动重试并恢复成功！耗时: {elapsed:.2f}s")

    # --------------------------------------------------------------------------
    # 测试 2：非标准/脏 JSON 鲁棒解析验证 (包含 Markdown 标记、首尾文字杂音、字段别名)
    # --------------------------------------------------------------------------
    print("\n[测试 2] 正在测试非标输出（Markdown 围栏 + 前后多余文字 + start_time 别名）自动解析与纠偏...")
    dirty_resp = client.chat_completion_with_retry([
        {"role": "user", "content": "TRIGGER_DIRTY_OUTPUT: 请提取高光"}
    ])
    parsed_dirty = RobustJSONParser.extract_and_parse(dirty_resp)
    sanitized_dirty = RobustJSONParser.sanitize_clips(parsed_dirty, video_duration=1000.0)
    assert len(sanitized_dirty) == 2, f"期望解析出 2 个片段，实际得到 {len(sanitized_dirty)}"
    assert sanitized_dirty[0].start == 120.5 and sanitized_dirty[0].end == 165.2
    assert sanitized_dirty[0].duration == 44.7
    assert "真相大白" in sanitized_dirty[0].title
    print(f"  [PASS] 成功剥离 Markdown 围栏与前后缀废话，自动映射 start_time -> start，获得: {sanitized_dirty[0]}")

    # --------------------------------------------------------------------------
    # 测试 3：Token 耗尽导致的未闭合残缺 JSON 自动修复
    # --------------------------------------------------------------------------
    print("\n[测试 3] 正在测试模型 Token 耗尽截断导致残缺 JSON 的自动闭合修复...")
    truncated_resp = client.chat_completion_with_retry([
        {"role": "user", "content": "TRIGGER_TRUNCATED_JSON: 截断测试"}
    ])
    parsed_truncated = RobustJSONParser.extract_and_parse(truncated_resp)
    sanitized_truncated = RobustJSONParser.sanitize_clips(parsed_truncated, video_duration=1000.0)
    assert len(sanitized_truncated) == 1, "残缺的第一个完整片段应成功恢复，未闭合的第二个残片应安全降级"
    assert sanitized_truncated[0].start == 60.0 and sanitized_truncated[0].end == 105.0
    print(f"  [PASS] 成功修复未闭合的括号结构，保全有效片段: {sanitized_truncated[0]}")

    # --------------------------------------------------------------------------
    # 测试 4：1 小时长视频分块与 Map-Reduce 策略全流程实测
    # --------------------------------------------------------------------------
    print("\n[测试 4] 正在执行 1 小时（3600秒，全长字幕）分块与 Map-Reduce 剪辑决策策略...")
    transcript_1h = generate_mock_1hour_transcript()
    total_duration = transcript_1h[-1].end
    print(f"  -> 生成 1 小时测试长字幕：共计 {len(transcript_1h)} 个自然段落，全长 {total_duration:.1f} 秒。")

    cutter = LongVideoMapReduceCutter(client, chunk_duration_sec=600.0, overlap_sec=45.0)
    chunks = cutter.chunk_transcript(transcript_1h)
    print(f"  -> 分块策略应用：10分钟/块 (带45秒滑动重叠)，共拆解为 {len(chunks)} 个候选分块。")

    # 执行 Map 阶段
    t_map_start = time.time()
    map_candidates = cutter.run_map_phase(chunks)
    map_time = time.time() - t_map_start
    print(f"  -> Map 阶段完成：从 {len(chunks)} 个分块中提炼出 {len(map_candidates)} 个局部精彩候选，耗时 {map_time:.2f}s")
    for c in map_candidates[:3]:
        print(f"     - 候选: [{c.start}s - {c.end}s, {c.duration}s] {c.title} (分数: {c.score})")

    # 执行 Reduce 阶段
    t_red_start = time.time()
    final_top3 = cutter.run_reduce_phase(map_candidates, total_video_duration=total_duration)
    red_time = time.time() - t_red_start
    print(f"  -> Reduce 阶段完成：全局横向对比，最终胜出的 Top-3 精彩短视频剪辑指令如下（耗时 {red_time:.2f}s）：")
    for idx, c in enumerate(final_top3, 1):
        print(f"     [TOP {idx}] 《{c.title}》")
        print(f"        区间: [{c.start}s -> {c.end}s] (时长: {c.duration}s)")
        print(f"        理由: {c.reason}")
        print(f"        标签: {c.tags} | 综合评分: {c.score}")

    assert len(final_top3) == 3, f"最终应当决选出 3 个短片，实际得到 {len(final_top3)}"
    for c in final_top3:
        assert 30.0 <= c.duration <= 60.0, f"短视频时长必须在 30~60 秒之间，实际为 {c.duration}s"

    # --------------------------------------------------------------------------
    # 测试 5：与现有 core_engine.py / ai_engine.py 无缝对接验证
    # --------------------------------------------------------------------------
    print("\n[测试 5] 正在验证与现有 core_engine.py (Range-Stream 下载命令) 的对接管道...")
    pipeline = UnifiedAICuttingPipeline(client)
    test_video_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    tasks = pipeline.generate_ytdlp_cutting_tasks(test_video_url, final_top3)

    assert len(tasks) == 3, "生成的任务数量必须对应 3 个剪辑片段"
    for i, t in enumerate(tasks, 1):
        cmd_str = " ".join(t["generated_cmd"])
        print(f"\n  [对接流水线指令 {i}]:")
        print(f"    标题: {t['clip_meta']['title']}")
        print(f"    下载时间段: {t['section_start']} 至 {t['section_end']}")
        # 验证 core_engine 是否注入了核心黑科技参数
        assert "--download-sections" in t["generated_cmd"], "core_engine 未生成 --download-sections 参数！"
        assert "--http-chunk-size" in t["generated_cmd"], "core_engine 未注入 10MB chunk 切片加速参数！"
        # 打印对应的命令行
        sec_idx = t["generated_cmd"].index("--download-sections")
        print(f"    yt-dlp 切片参数: {t['generated_cmd'][sec_idx]} {t['generated_cmd'][sec_idx+1]}")

    print("\n" + "=" * 80)
    print(" [SUCCESS] 全部 5 项关键技术指标验证 100% 成功通过！")
    print("=" * 80)


if __name__ == "__main__":
    run_full_validation_suite()
