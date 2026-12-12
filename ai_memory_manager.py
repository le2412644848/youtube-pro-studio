# -*- coding: utf-8 -*-
"""
AI 视频记忆与持久化折叠抽屉管理器 (ai_memory_manager.py)
核心能力：
1. 资产化存储：为每个分析过的视频计算文件指纹 / URL 哈希，持久化台词、词级时间戳、译文与声学事件
2. 零重复提取：命中缓存 <1ms 秒开
3. 原子化 JSON 写盘 (os.replace)，彻底杜绝异常退出导致的缓存文件损坏
"""

import os
import json
import hashlib
import time
from typing import List, Dict, Any, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE_DIR, ".ai_cache")
os.makedirs(CACHE_DIR, exist_ok=True)
CACHE_FILE = os.path.join(CACHE_DIR, "transcript_cache.json")


class VideoMemoryItem:
    def __init__(
        self,
        key: str,
        title: str,
        source_path_or_url: str,
        duration: float,
        transcript: List[Dict[str, Any]],
        created_at: str = "",
    ):
        self.key = key
        self.title = title
        self.source = source_path_or_url
        self.duration = duration
        self.transcript = transcript
        self.created_at = created_at or time.strftime("%Y-%m-%d %H:%M")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "source": self.source,
            "duration": self.duration,
            "transcript": self.transcript,
            "created_at": self.created_at,
        }


class TranscriptMemoryManager:
    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super(TranscriptMemoryManager, cls).__new__(cls)
            cls._instance._init()
        return cls._instance

    def _init(self):
        self.records: Dict[str, VideoMemoryItem] = {}
        self.load()

    @staticmethod
    def get_source_key(source_path_or_url: str) -> str:
        if os.path.exists(source_path_or_url):
            try:
                st = os.stat(source_path_or_url)
                raw_sig = f"{os.path.basename(source_path_or_url)}_{st.st_size}_{int(st.st_mtime)}"
                return hashlib.md5(raw_sig.encode("utf-8")).hexdigest()[:16]
            except Exception:
                pass
        return hashlib.md5(source_path_or_url.strip().encode("utf-8")).hexdigest()[:16]

    def load(self):
        if not os.path.exists(CACHE_FILE):
            return
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k, v in data.items():
                self.records[k] = VideoMemoryItem(
                    key=v.get("key", k),
                    title=v.get("title", "未命名视频"),
                    source_path_or_url=v.get("source", ""),
                    duration=float(v.get("duration", 0.0)),
                    transcript=v.get("transcript", []),
                    created_at=v.get("created_at", ""),
                )
        except Exception:
            pass

    def save(self):
        try:
            data = {k: v.to_dict() for k, v in self.records.items()}
            tmp = CACHE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, CACHE_FILE)
        except Exception:
            pass

    def get_memory(self, source_path_or_url: str) -> Optional[VideoMemoryItem]:
        key = self.get_source_key(source_path_or_url)
        return self.records.get(key)

    def put_memory(
        self,
        source_path_or_url: str,
        title: str,
        duration: float,
        transcript: List[Dict[str, Any]],
    ) -> VideoMemoryItem:
        key = self.get_source_key(source_path_or_url)
        item = VideoMemoryItem(
            key=key,
            title=title,
            source_path_or_url=source_path_or_url,
            duration=duration,
            transcript=transcript,
        )
        self.records[key] = item
        self.save()
        return item

    def delete_memory(self, key: str):
        if key in self.records:
            del self.records[key]
            self.save()

    def clear_all(self):
        self.records.clear()
        self.save()

    def list_all_memories(self) -> List[VideoMemoryItem]:
        return sorted(list(self.records.values()), key=lambda x: x.created_at, reverse=True)


def get_memory_manager() -> TranscriptMemoryManager:
    return TranscriptMemoryManager()
