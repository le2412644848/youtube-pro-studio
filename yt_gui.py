# -*- coding: utf-8 -*-
"""
YouTube Pro 旗舰视听下载与 AI 导演工作站 (yt_gui.py v4.0 Studio)
对标 4K Video Downloader+ / Downie / OpusClip / CapCut Pro 构建的现代全功能桌面工作站：
1. Studio Obsidian 暗黑设计系统 + 无缝暗色标题栏 + 矢量品牌图标 + 系统托盘常驻 + 单实例唤醒前置
2. 全局文件/链接拖拽 (tkinterdnd2) + 剪贴板悬浮胶囊 HUD + 全局非阻塞 Toast 反馈系统
3. Tab 1 [智能捕获与解析]: 真实多流清晰度/编码/体积选单、视频章节快选胶囊、播单勾选器、批量多链模式、SponsorBlock、一键下载直通 AI 剪辑
4. Tab 2 [并行队列与历史]: 状态筛选与搜索、聚合速率遥测、暂停/续传/重试/删除/诊断日志弹窗、精准定位文件 (explorer /select,)、跨重启持久化历史
5. Tab 3 [AI 导演剪辑工坊]:
   - 本地 Whisper 词级实时进度转录 + 在线字幕 2 秒直拉 + 永久记忆抽屉(搜索/删除) + SRT/ASS/VTT/TXT 导出
   - 大模型 Map-Reduce 爆款编导卡片 + Gemini 多模态视觉审片导演 (看真实画面 + 自主调用工具)
   - 智能跳剪(防重叠+GPU加速) + 9:16 竖屏重构(AI 动态主体追踪 / 高斯模糊衬底 / 居中) + 完整剪映草稿桥
   - 剪映 4 风格花字字幕烧录(卡拉OK逐字/胶囊/大花字/双语AI翻译) + Edge-TTS 神经配音与广播级自动闪避混音
6. Tab 4 [后期交付与转码]: 实时 FFmpeg 进度条与取消 + 微信/Discord 精准压制 + 高保真 GIF/WebP + H.264/HEVC/MP3/FLAC/WAV/响度标准化 + 高清截帧
7. Tab 5 [偏好设置与诊断]: 全可滚动分组面板、GPU 硬件加速探测、浏览器 Cookie/代理/LLM 一键连通诊断、内核升级与缓存清理
"""

import os
import sys
import re
import json
import queue
import time
import shutil
import ctypes
import winreg
import threading
import subprocess
import urllib.request
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

import customtkinter as ctk
from PIL import Image, ImageDraw

try:
    import pywinstyles
    HAS_PYWINSTYLES = True
except Exception:
    HAS_PYWINSTYLES = False

try:
    import pyperclip
    HAS_PYPERCLIP = True
except Exception:
    HAS_PYPERCLIP = False

try:
    import pystray
    HAS_PYSTRAY = True
except Exception:
    HAS_PYSTRAY = False

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except Exception:
    DND_FILES = None
    TkinterDnD = None
    HAS_DND = False

from core_engine import (
    BASE_DIR,
    DEFAULT_DOWNLOADS,
    burn_viral_subtitles,
    compress_for_wechat,
    convert_to_high_quality_gif,
    cut_local_video_clip,
    detect_hw_encoders,
    detect_platform_name,
    extract_video_frame,
    fetch_media_metadata,
    format_bytes,
    probe_media_duration,
    probe_media_info,
    run_hidden,
    transcode_media,
)
from browser_cookie_bridge import get_cookie_status
from task_scheduler import TaskScheduler
from ai_engine import VideoTranscriptSegment, export_transcript_file, get_ai_engine
from smart_cutter import jump_cut_video, merge_keep_segments
from reframe_engine import reframe_to_vertical
from jianying_bridge import export_to_jianying_project, get_jianying_draft_root
from ai_memory_manager import VideoMemoryItem, get_memory_manager
from voiceover_engine import VOICE_PRESETS, generate_voiceover_mp3, mix_voiceover_with_video
from gemini_vision_agent import VideoDirectorAgent

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

WINDOW_TITLE = "YouTube Pro Studio · 旗舰视听下载与 AI 导演工作站"
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
DEFAULT_OUT_DIR = DEFAULT_DOWNLOADS
CACHE_DIR = os.path.join(BASE_DIR, ".ai_cache")
os.makedirs(DEFAULT_OUT_DIR, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)

# ----------------- Studio Obsidian 设计令牌 -----------------
BG_CANVAS = "#0C0E13"
BG_SIDEBAR = "#11141B"
BG_CARD = "#161922"
BG_SUBCARD = "#1C202C"
BG_INPUT = "#0E1016"
BORDER_SUBTLE = "#232838"
BORDER_STRONG = "#2F364B"

ACCENT = "#E07A5F"
ACCENT_HOVER = "#CC684D"
ACCENT_SOFT = "#2D1E1B"

SUCCESS = "#3ECF8E"
SUCCESS_BG = "#152B22"
SUCCESS_BTN = "#257552"
SUCCESS_HOVER = "#1F6345"

INFO = "#58A6FF"
INFO_BG = "#162438"
INFO_BTN = "#234975"
INFO_HOVER = "#2D5B8F"

WARN = "#F5B74F"
WARN_BG = "#2D2515"

DANGER = "#F06464"
DANGER_BG = "#331A1E"
DANGER_HOVER = "#4D2329"

TEXT_PRIMARY = "#F1F3F8"
TEXT_SECONDARY = "#9CA3B8"
TEXT_MUTED = "#677089"

FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"

DEFAULT_CONFIG: Dict[str, Any] = {
    "output_dir": DEFAULT_OUT_DIR,
    "quality_mode": "best",
    "audio_format": "mp3",
    "concurrent_fragments": 8,
    "max_concurrent_downloads": 3,
    "rate_limit": "",
    "embed_subs": True,
    "embed_thumbnail": True,
    "embed_chapters": True,
    "sub_langs": "zh.*,en.*",
    "sponsorblock_mode": "off",
    "auto_playlist": False,
    "custom_proxy": "",
    "cookie_source": "none",
    "cookie_file": "",
    "clipboard_auto_detect": True,
    "enable_notifications": True,
    "minimize_to_tray": True,
    "hw_encoder": "auto",
    "whisper_model": "base",
    "whisper_language": "auto",
    "transcribe_limit_sec": 1800,
    "theme": "obsidian",
    "llm_provider": "openai",
    "llm_api_base": "",
    "llm_api_key": "",
    "llm_model": "",
    "youtube_po_token": "",
}

CLIPBOARD_URL_DOMAINS = (
    "youtube.com", "youtu.be", "bilibili.com", "b23.tv",
    "douyin.com", "iesdouyin.com", "tiktok.com",
    "x.com", "twitter.com", "t.co", "instagram.com",
    "facebook.com", "vimeo.com", "twitch.tv", "xiaohongshu.com", "xhslink.com",
)

VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".m4v", ".ts")


def load_config() -> Dict[str, Any]:
    if not os.path.exists(CONFIG_FILE):
        return DEFAULT_CONFIG.copy()
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        for k, v in DEFAULT_CONFIG.items():
            if k not in cfg:
                cfg[k] = v
        return cfg
    except Exception:
        return DEFAULT_CONFIG.copy()


def save_config(cfg: Dict[str, Any]):
    try:
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_FILE)
    except Exception:
        pass


def ensure_brand_icon() -> Tuple[str, Image.Image]:
    """生成高清矢量感品牌应用图标 (.ico + PIL Image)，告别默认 Tk 羽毛图标"""
    icon_path = os.path.join(CACHE_DIR, "app_icon.ico")
    size = 128
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # 现代圆角渐变深底 + 陶土橙描边 + 居中播放三角与微光点
    draw.rounded_rectangle([6, 6, size - 6, size - 6], radius=28, fill=(22, 25, 34, 255), outline=(224, 122, 95, 255), width=6)
    draw.rounded_rectangle([18, 18, size - 18, size - 18], radius=20, fill=(224, 122, 95, 255))
    # 白色播放三角
    draw.polygon([(50, 38), (50, 90), (92, 64)], fill=(255, 255, 255, 255))
    # AI 星芒微点
    draw.ellipse([86, 26, 102, 42], fill=(245, 183, 79, 255))
    try:
        img.save(icon_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    except Exception:
        pass
    return icon_path, img


def open_in_explorer(path: str):
    """在资源管理器中精准定位并高亮选中目标文件（若为目录则直接打开）"""
    if not path:
        return
    try:
        norm = os.path.normpath(path)
        if os.path.isfile(norm):
            subprocess.Popen(["explorer", "/select,", norm])
        elif os.path.isdir(norm):
            os.startfile(norm)
        elif os.path.isdir(os.path.dirname(norm)):
            os.startfile(os.path.dirname(norm))
    except Exception:
        pass


def open_file_default(path: str):
    if path and os.path.exists(path):
        try:
            os.startfile(path)
        except Exception:
            pass


def format_duration_hms(secs: float) -> str:
    total = max(0, int(round(float(secs))))
    mins, s = divmod(total, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs:02d}:{mins:02d}:{s:02d}"


def format_views_cn(num: int) -> str:
    if not num or num <= 0:
        return ""
    if num >= 100_000_000:
        return f"{num / 100_000_000:.1f}亿次观看"
    if num >= 10_000:
        return f"{num / 10_000:.1f}万次观看"
    return f"{num:,}次观看"


_BaseAppClass = type("_StudioBase", (ctk.CTk, TkinterDnD.DnDWrapper), {}) if HAS_DND else ctk.CTk


class WorkstationApp(_BaseAppClass):
    def __init__(self):
        super().__init__()
        self._is_closing = False
        self._ui_queue: "queue.Queue" = queue.Queue()
        self._tray_icon = None
        self._toast_after_id = None
        self._thumb_img_ref = None
        self._active_tab = "workspace"

        # 拖拽混入安全初始化
        self._dnd_enabled = False
        if HAS_DND:
            try:
                self.TkdndVersion = TkinterDnD._require(self)
                self._dnd_enabled = True
            except Exception:
                self._dnd_enabled = False

        self.title(WINDOW_TITLE)
        self.geometry("1240x790")
        self.minsize(1100, 720)
        self.configure(fg_color=BG_CANVAS)

        # 品牌图标与无割裂暗色标题栏
        self._icon_path, self._icon_pil = ensure_brand_icon()
        if os.path.exists(self._icon_path):
            try:
                self.iconbitmap(self._icon_path)
            except Exception:
                pass
        if HAS_PYWINSTYLES:
            try:
                pywinstyles.apply_style(self, "dark")
                pywinstyles.change_header_color(self, color=BG_SIDEBAR)
            except Exception:
                pass

        self.cfg = load_config()

        # 核心引擎与持久化任务调度器
        self.scheduler = TaskScheduler(
            self.cfg,
            on_task_update_callback=self.on_tasks_batch_update,
            on_task_completed_callback=self.on_task_completed_hook,
            persist_history=True,
        )
        self.ai_engine = get_ai_engine()
        self.memory_manager = get_memory_manager()

        # 工作区状态
        self._parsed_meta: Dict[str, Any] = {}
        self._stream_map: Dict[str, str] = {}
        self._batch_visible = False

        # 队列状态
        self.task_ui_map: Dict[str, Dict[str, Any]] = {}
        self.task_data_map: Dict[str, Dict[str, Any]] = {}
        self._task_filter = "all"

        # AI 工坊状态
        self.current_transcript: List[VideoTranscriptSegment] = []
        self._transcript_checked: Dict[int, ctk.BooleanVar] = {}
        self._transcript_render_limit = 120
        self._ai_cancel_event = threading.Event()
        self._last_voiceover_mp3 = ""
        self._ai_clips_plan: List[Dict[str, Any]] = []

        # 后期工厂状态
        self._factory_cancel_event = threading.Event()
        self._factory_busy = False

        # 剪贴板 HUD 状态
        self.last_clipboard = ""
        self.pending_clip_url = ""

        # 主网格布局
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.setup_sidebar()
        self.setup_main_container()
        self.setup_floating_hud()
        self.setup_toast_banner()

        if self._dnd_enabled:
            self._bind_drag_and_drop()

        # 还原历史任务卡片
        self._hydrate_persisted_tasks()

        # 窗口关闭行为与托盘
        self.protocol("WM_DELETE_WINDOW", self.on_window_close)
        if HAS_PYSTRAY:
            self._setup_system_tray()

        # 启动主线程安全事件泵与后台周期探针
        self.after(20, self._pump_ui_queue)
        self.after(200, self.async_check_env)
        self.after(600, self._telemetry_tick)
        self.after(900, self.clipboard_monitor_loop)

    # =========================================================================
    # 全局通用能力：主线程安全消息泵、Toast、拖拽、托盘
    # =========================================================================

    def _pump_ui_queue(self):
        if self._is_closing:
            return
        processed = 0
        while processed < 60:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            processed += 1
            try:
                fn()
            except Exception:
                pass
        if not self._is_closing:
            try:
                self.after(20, self._pump_ui_queue)
            except Exception:
                pass

    def ui_call(self, fn):
        if not self._is_closing:
            self._ui_queue.put(fn)

    def setup_toast_banner(self):
        self.toast_frame = ctk.CTkFrame(
            self, corner_radius=12, fg_color="#1D2230",
            border_width=1, border_color=BORDER_STRONG,
        )
        self.toast_dot = ctk.CTkLabel(self.toast_frame, text="●", font=ctk.CTkFont(size=13, weight="bold"), text_color=SUCCESS, width=16)
        self.toast_dot.pack(side="left", padx=(14, 6), pady=10)
        self.toast_lbl = ctk.CTkLabel(
            self.toast_frame, text="", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            text_color=TEXT_PRIMARY, wraplength=420, justify="left",
        )
        self.toast_lbl.pack(side="left", padx=(0, 10), pady=10)
        ctk.CTkButton(
            self.toast_frame, text="✕", width=24, height=24, corner_radius=6,
            fg_color="transparent", hover_color=BG_SUBCARD, text_color=TEXT_MUTED,
            command=self._hide_toast,
        ).pack(side="right", padx=(0, 8), pady=6)

    def _hide_toast(self):
        try:
            self.toast_frame.place_forget()
        except Exception:
            pass

    def show_toast(self, message: str, kind: str = "info", duration_ms: int = 3400):
        colors = {
            "success": (SUCCESS, "#1A3329"),
            "warn": (WARN, "#332A18"),
            "error": (DANGER, "#381B20"),
            "info": (INFO, "#192638"),
        }
        dot_col, border_col = colors.get(kind, colors["info"])

        def _show():
            if self._toast_after_id:
                try:
                    self.after_cancel(self._toast_after_id)
                except Exception:
                    pass
            self.toast_dot.configure(text_color=dot_col)
            self.toast_frame.configure(border_color=border_col)
            self.toast_lbl.configure(text=message)
            self.toast_frame.place(relx=0.985, rely=0.968, anchor="se")
            self.toast_frame.lift()
            self._toast_after_id = self.after(duration_ms, self._hide_toast)

        self.ui_call(_show)

    def _bind_drag_and_drop(self):
        try:
            self.drop_target_register(DND_FILES)
            self.dnd_bind("<<Drop>>", self._on_files_dropped)
        except Exception:
            pass

    def _on_files_dropped(self, event):
        try:
            files = list(self.tk.splitlist(event.data))
        except Exception:
            files = [event.data.strip("{}")]
        if not files:
            return
        first = files[0]
        ext = os.path.splitext(first)[1].lower()
        if ext == ".txt":
            try:
                with open(first, "r", encoding="utf-8", errors="ignore") as f:
                    lines = [ln.strip() for ln in f if ln.strip().startswith("http")]
                if lines:
                    self.switch_tab("workspace")
                    if not self._batch_visible:
                        self.toggle_batch_panel()
                    self.txt_batch_urls.delete("1.0", "end")
                    self.txt_batch_urls.insert("1.0", "\n".join(lines))
                    self.show_toast(f"已从文本导入 {len(lines)} 条链接到批量队列", "success")
                    return
            except Exception:
                pass

        if ext in VIDEO_EXTS or ext in (".mp3", ".m4a", ".wav", ".flac", ".opus"):
            if self._active_tab == "factory":
                self.entry_factory_file.delete(0, "end")
                self.entry_factory_file.insert(0, first)
                self.show_toast(f"已载入后期素材: {os.path.basename(first)}", "success")
            else:
                self.send_file_to_ai(first)
                self.show_toast(f"已拖入 AI 剪辑工坊: {os.path.basename(first)}", "success")

    def _setup_system_tray(self):
        try:
            menu = pystray.Menu(
                pystray.MenuItem("显示 YouTube Pro 工作站", lambda icon, item: self.ui_call(self.restore_window), default=True),
                pystray.MenuItem("粘贴剪贴板链接并下载", lambda icon, item: self.ui_call(self._tray_paste_download)),
                pystray.MenuItem("打开下载文件夹", lambda icon, item: open_in_explorer(self.cfg.get("output_dir", DEFAULT_OUT_DIR))),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("彻底退出工作站", lambda icon, item: self.ui_call(self.quit_app)),
            )
            self._tray_icon = pystray.Icon("YouTubeProStudio", self._icon_pil, "YouTube Pro Studio", menu)
            threading.Thread(target=self._tray_icon.run, daemon=True).start()
        except Exception:
            self._tray_icon = None

    def _tray_paste_download(self):
        if not HAS_PYPERCLIP:
            return
        try:
            txt = pyperclip.paste().strip()
        except Exception:
            txt = ""
        if txt.startswith("http"):
            self.scheduler.add_task(url=txt, mode=self.cfg.get("quality_mode", "best"))
            self.restore_window()
            self.switch_tab("tasks")
            self.show_toast("已从剪贴板极速入队", "success")
        else:
            self.restore_window()
            self.show_toast("剪贴板中未检测到有效链接", "warn")

    def restore_window(self):
        try:
            self.deiconify()
            self.state("normal")
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def on_window_close(self):
        if self.cfg.get("minimize_to_tray", True) and self._tray_icon is not None:
            self.withdraw()
            return
        self.quit_app()

    def quit_app(self):
        self._is_closing = True
        self._ai_cancel_event.set()
        self._factory_cancel_event.set()
        try:
            self.scheduler.shutdown()
        except Exception:
            pass
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        try:
            self.destroy()
        except Exception:
            pass

    # =========================================================================
    # 左侧专业导航栏
    # =========================================================================

    def setup_sidebar(self):
        self.sidebar = ctk.CTkFrame(self, width=238, corner_radius=0, fg_color=BG_SIDEBAR, border_width=0)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_rowconfigure(7, weight=1)

        # 右侧 1px 分隔线
        divider = ctk.CTkFrame(self.sidebar, width=1, fg_color=BORDER_SUBTLE, corner_radius=0)
        divider.place(relx=1.0, rely=0, relheight=1.0, anchor="ne")

        # 品牌头
        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand.grid(row=0, column=0, padx=18, pady=(22, 18), sticky="ew")

        title_row = ctk.CTkFrame(brand, fg_color="transparent")
        title_row.pack(fill="x")
        ctk.CTkLabel(
            title_row, text="YouTube Pro",
            font=ctk.CTkFont(family=FONT_UI, size=19, weight="bold"), text_color=TEXT_PRIMARY,
        ).pack(side="left")
        ctk.CTkLabel(
            title_row, text="STUDIO",
            font=ctk.CTkFont(family=FONT_MONO, size=10, weight="bold"),
            fg_color=ACCENT_SOFT, text_color=ACCENT, corner_radius=6, padx=6, pady=1,
        ).pack(side="left", padx=(8, 0), pady=(3, 0))

        ctk.CTkLabel(
            brand, text="旗舰视听下载与 AI 导演工作站",
            font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED,
        ).pack(anchor="w", pady=(3, 0))

        # 导航菜单
        self._nav_buttons: Dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("workspace", "  智能捕获与解析"),
            ("tasks", "  并行队列与历史"),
            ("ai", "  AI 导演剪辑工坊"),
            ("factory", "  后期交付与转码"),
            ("settings", "  偏好设置与诊断"),
        ]
        for idx, (key, label) in enumerate(nav_items, start=1):
            btn = ctk.CTkButton(
                self.sidebar, text=label, height=42, corner_radius=10,
                font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"),
                fg_color="transparent", hover_color=BG_SUBCARD,
                text_color=TEXT_SECONDARY, anchor="w",
                command=lambda k=key: self.switch_tab(k),
            )
            btn.grid(row=idx, column=0, padx=14, pady=4, sticky="ew")
            self._nav_buttons[key] = btn

        # 底部实时遥测与环境状态卡片
        self.status_card = ctk.CTkFrame(
            self.sidebar, fg_color=BG_CANVAS, corner_radius=12,
            border_width=1, border_color=BORDER_SUBTLE,
        )
        self.status_card.grid(row=8, column=0, padx=14, pady=(8, 16), sticky="sew")

        self.lbl_live_speed = ctk.CTkLabel(
            self.status_card, text="队列空闲 · 0 任务运行",
            font=ctk.CTkFont(family=FONT_MONO, size=11, weight="bold"), text_color=ACCENT, anchor="w",
        )
        self.lbl_live_speed.pack(fill="x", padx=12, pady=(10, 4))

        self.lbl_net_status = ctk.CTkLabel(
            self.status_card, text="● 正在探测网络链路...",
            font=ctk.CTkFont(family=FONT_UI, size=11), text_color=WARN, anchor="w",
        )
        self.lbl_net_status.pack(fill="x", padx=12, pady=2)

        self.lbl_hw_status = ctk.CTkLabel(
            self.status_card, text="● 硬件编码探测中...",
            font=ctk.CTkFont(family=FONT_UI, size=11), text_color=INFO, anchor="w",
        )
        self.lbl_hw_status.pack(fill="x", padx=12, pady=2)

        jy_ok = get_jianying_draft_root() is not None
        self.lbl_jy_status = ctk.CTkLabel(
            self.status_card,
            text="● 剪映草稿桥: 已连接" if jy_ok else "○ 剪映草稿: 便携包模式",
            font=ctk.CTkFont(family=FONT_UI, size=11),
            text_color=SUCCESS if jy_ok else TEXT_MUTED, anchor="w",
        )
        self.lbl_jy_status.pack(fill="x", padx=12, pady=(2, 10))

    def setup_main_container(self):
        self.container = ctk.CTkFrame(self, corner_radius=0, fg_color=BG_CANVAS)
        self.container.grid(row=0, column=1, sticky="nsew")
        self.container.grid_rowconfigure(0, weight=1)
        self.container.grid_columnconfigure(0, weight=1)

        self.tabs_frames: Dict[str, ctk.CTkFrame] = {
            "workspace": ctk.CTkFrame(self.container, fg_color="transparent"),
            "tasks": ctk.CTkFrame(self.container, fg_color="transparent"),
            "ai": ctk.CTkFrame(self.container, fg_color="transparent"),
            "factory": ctk.CTkFrame(self.container, fg_color="transparent"),
            "settings": ctk.CTkFrame(self.container, fg_color="transparent"),
        }

        self.setup_workspace_view()
        self.setup_tasks_view()
        self.setup_ai_view()
        self.setup_factory_view()
        self.setup_settings_view()

        self.switch_tab("workspace")

    def switch_tab(self, name: str):
        self._active_tab = name
        for k, fr in self.tabs_frames.items():
            fr.grid_forget()
        for k, btn in self._nav_buttons.items():
            if k == name:
                btn.configure(fg_color=BG_SUBCARD, text_color=TEXT_PRIMARY, border_width=1, border_color=BORDER_STRONG)
            else:
                btn.configure(fg_color="transparent", text_color=TEXT_SECONDARY, border_width=0)
        self.tabs_frames[name].grid(row=0, column=0, sticky="nsew", padx=26, pady=20)
        if name == "workspace":
            self._refresh_recent_downloads()
        elif name == "ai":
            self._refresh_ai_recent_combo()

    # =========================================================================
    # 剪贴板悬浮胶囊 HUD
    # =========================================================================

    def setup_floating_hud(self):
        self.hud_capsule = ctk.CTkFrame(
            self, height=48, corner_radius=24,
            fg_color="#1B1F2B", border_width=1, border_color=ACCENT,
        )
        self.lbl_hud_badge = ctk.CTkLabel(
            self.hud_capsule, text="LINK", font=ctk.CTkFont(family=FONT_UI, size=10, weight="bold"),
            fg_color=ACCENT_SOFT, text_color=ACCENT, corner_radius=8, padx=8, pady=2,
        )
        self.lbl_hud_badge.pack(side="left", padx=(14, 8), pady=10)

        self.lbl_hud_text = ctk.CTkLabel(
            self.hud_capsule, text="监测到剪贴板媒体链接",
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=TEXT_PRIMARY,
        )
        self.lbl_hud_text.pack(side="left", padx=(0, 12))

        ctk.CTkButton(
            self.hud_capsule, text="✕", width=28, height=28, corner_radius=14,
            fg_color="transparent", hover_color=BG_SUBCARD, text_color=TEXT_MUTED,
            command=self.hide_hud,
        ).pack(side="right", padx=(2, 10))

        ctk.CTkButton(
            self.hud_capsule, text="解析选流", width=76, height=30, corner_radius=15,
            fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            command=self.trigger_hud_parse,
        ).pack(side="right", padx=4)

        ctk.CTkButton(
            self.hud_capsule, text="极速入队", width=86, height=30, corner_radius=15,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            command=self.trigger_hud_download,
        ).pack(side="right", padx=4)

        self.bind("<Escape>", lambda e: self.hide_hud() if self.pending_clip_url else None)

    def show_hud(self, url: str):
        self.pending_clip_url = url
        plat = detect_platform_name(url)
        short_u = (url[:46] + "...") if len(url) > 46 else url
        self.lbl_hud_badge.configure(text=plat)
        self.lbl_hud_text.configure(text=short_u)
        self.hud_capsule.place(relx=0.58, y=14, anchor="n")
        self.hud_capsule.lift()

    def hide_hud(self):
        self.hud_capsule.place_forget()
        self.pending_clip_url = ""

    def trigger_hud_download(self):
        if not self.pending_clip_url:
            return
        url = self.pending_clip_url
        self.hide_hud()
        self.scheduler.add_task(url=url, mode=self.cfg.get("quality_mode", "best"))
        self.switch_tab("tasks")
        self.show_toast("已从剪贴板极速加入并发下载队列", "success")

    def trigger_hud_parse(self):
        if not self.pending_clip_url:
            return
        url = self.pending_clip_url
        self.hide_hud()
        self.switch_tab("workspace")
        self.entry_url.delete(0, "end")
        self.entry_url.insert(0, url)
        self.start_preview_parse()

    def clipboard_monitor_loop(self):
        if self._is_closing:
            return
        if self.cfg.get("clipboard_auto_detect", True) and HAS_PYPERCLIP:
            try:
                txt = (pyperclip.paste() or "").strip()
                if txt and txt != self.last_clipboard:
                    if txt.startswith(("http://", "https://")) and any(d in txt.lower() for d in CLIPBOARD_URL_DOMAINS):
                        self.last_clipboard = txt
                        self.show_hud(txt.splitlines()[0].strip())
            except Exception:
                pass
        self.after(1500, self.clipboard_monitor_loop)

    # =========================================================================
    # Tab 1: 智能捕获与解析中枢
    # =========================================================================

    def setup_workspace_view(self):
        parent = self.tabs_frames["workspace"]
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)

        scroll = ctk.CTkScrollableFrame(parent, fg_color="transparent")
        scroll.grid(row=0, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)

        # 顶标题
        top_bar = ctk.CTkFrame(scroll, fg_color="transparent")
        top_bar.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        ctk.CTkLabel(
            top_bar, text="智能捕获与精准选流",
            font=ctk.CTkFont(family=FONT_UI, size=22, weight="bold"), text_color=TEXT_PRIMARY,
        ).pack(side="left")
        ctk.CTkLabel(
            top_bar, text="支持 YouTube · B站 · 抖音 · TikTok · X · 播单批量 · 拖拽视频/链接清单",
            font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED,
        ).pack(side="left", padx=(14, 0), pady=(6, 0))

        # 卡片 1: 输入与批量捕获
        input_card = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=14, border_width=1, border_color=BORDER_SUBTLE)
        input_card.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        input_card.grid_columnconfigure(0, weight=1)

        url_row = ctk.CTkFrame(input_card, fg_color="transparent")
        url_row.grid(row=0, column=0, sticky="ew", padx=16, pady=14)
        url_row.grid_columnconfigure(0, weight=1)

        self.entry_url = ctk.CTkEntry(
            url_row, placeholder_text="粘贴 YouTube / B站 / 抖音 / 播单链接，按回车极速解析多画质流...",
            height=42, font=ctk.CTkFont(family=FONT_UI, size=13),
            fg_color=BG_INPUT, border_color=BORDER_STRONG, text_color=TEXT_PRIMARY,
        )
        self.entry_url.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.entry_url.bind("<Return>", lambda e: self.start_preview_parse())

        ctk.CTkButton(
            url_row, text="粘贴", width=56, height=42, corner_radius=8,
            fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            command=self._paste_url_into_entry,
        ).grid(row=0, column=1, padx=(0, 8))

        self.btn_batch_toggle = ctk.CTkButton(
            url_row, text="批量多链", width=84, height=42, corner_radius=8,
            fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            command=self.toggle_batch_panel,
        )
        self.btn_batch_toggle.grid(row=0, column=2, padx=(0, 8))

        self.btn_parse = ctk.CTkButton(
            url_row, text="深度解析", width=96, height=42, corner_radius=8,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"),
            command=self.start_preview_parse,
        )
        self.btn_parse.grid(row=0, column=3, padx=(0, 8))

        ctk.CTkButton(
            url_row, text="直接下载", width=92, height=42, corner_radius=8,
            fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"),
            command=lambda: self.dispatch_current_task(auto_send_ai=False),
        ).grid(row=0, column=4)

        # 可折叠批量多链区
        self.batch_panel = ctk.CTkFrame(input_card, fg_color=BG_CANVAS, corner_radius=10, border_width=1, border_color=BORDER_SUBTLE)
        self.batch_panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            self.batch_panel, text="批量链接队列（每行一条 URL，也支持直接把 .txt 链接清单拖进窗口）",
            font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY,
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(8, 4))
        self.txt_batch_urls = ctk.CTkTextbox(
            self.batch_panel, height=96, fg_color=BG_INPUT, border_width=1,
            border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_MONO, size=11),
        )
        self.txt_batch_urls.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        batch_btn_row = ctk.CTkFrame(self.batch_panel, fg_color="transparent")
        batch_btn_row.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 10))
        ctk.CTkButton(
            batch_btn_row, text="导入 .txt 清单", width=110, height=30,
            fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_UI, size=11),
            command=self._import_batch_txt,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            batch_btn_row, text="批量加入并发下载队列", width=165, height=30,
            fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER,
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            command=self._dispatch_batch_urls,
        ).pack(side="right")

        # 卡片 2: 媒体详情、流规格、章节与流式时间切片
        self.card_details = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=14, border_width=1, border_color=BORDER_SUBTLE)
        self.card_details.grid(row=2, column=0, sticky="ew", pady=(0, 14))
        self.card_details.grid_columnconfigure(1, weight=1)

        self.lbl_thumb = ctk.CTkLabel(
            self.card_details, text="等待解析预览", width=264, height=148,
            fg_color=BG_INPUT, corner_radius=10,
            font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_MUTED,
        )
        self.lbl_thumb.grid(row=0, column=0, rowspan=4, padx=16, pady=16, sticky="nw")

        title_meta_head = ctk.CTkFrame(self.card_details, fg_color="transparent")
        title_meta_head.grid(row=0, column=1, sticky="ew", padx=(4, 16), pady=(16, 4))
        self.lbl_platform_pill = ctk.CTkLabel(
            title_meta_head, text="待机", font=ctk.CTkFont(family=FONT_UI, size=10, weight="bold"),
            fg_color=BG_SUBCARD, text_color=TEXT_SECONDARY, corner_radius=6, padx=8, pady=2,
        )
        self.lbl_platform_pill.pack(side="left", padx=(0, 8))
        self.lbl_video_title = ctk.CTkLabel(
            title_meta_head, text="输入媒体链接或复制链接由剪贴板自动捕捉...",
            font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold"),
            text_color=TEXT_PRIMARY, anchor="w", justify="left", wraplength=560,
        )
        self.lbl_video_title.pack(side="left", fill="x", expand=True)

        self.lbl_video_meta = ctk.CTkLabel(
            self.card_details, text="频道: --  ·  时长: --  ·  热度: --  ·  可用字幕: --",
            font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY, anchor="w",
        )
        self.lbl_video_meta.grid(row=1, column=1, sticky="w", padx=(4, 16), pady=(0, 8))

        # 流规格与高级下载选项
        opt_row1 = ctk.CTkFrame(self.card_details, fg_color="transparent")
        opt_row1.grid(row=2, column=1, sticky="ew", padx=(4, 16), pady=(2, 6))

        self._default_format_choices = [
            ("最高原画 (真 4K/2K/HDR 自动最佳编码)", "best"),
            ("最高兼容 MP4 (H.264 全设备/剪映秒开)", "best_h264"),
            ("限制最高 4K (2160p)", "2160p"),
            ("限制最高 2K (1440p)", "1440p"),
            ("限制最高 1080P (H.264 平衡体积)", "1080p"),
            ("限制 720P (省流轻量)", "720p"),
            ("发烧级 Opus 无损位流直出 (Format 251)", "opus"),
            ("纯音频 MP3 (320k 最高音质 + 封面)", "mp3"),
            ("纯音频 M4A (AAC 苹果/车载通用)", "m4a"),
            ("纯音频 FLAC (无损母带)", "flac"),
            ("纯音频 WAV (未压缩母带)", "wav"),
        ]
        self._stream_map = {lbl: code for lbl, code in self._default_format_choices}

        self.combo_format = ctk.CTkComboBox(
            opt_row1, values=[lbl for lbl, _ in self._default_format_choices],
            width=265, height=34, state="readonly",
            fg_color=BG_INPUT, border_color=BORDER_STRONG, button_color=BG_SUBCARD,
            font=ctk.CTkFont(family=FONT_UI, size=12),
        )
        self.combo_format.set(self._default_format_choices[0][0])
        self.combo_format.pack(side="left", padx=(0, 8))

        self.combo_sponsorblock = ctk.CTkComboBox(
            opt_row1, values=["去广告: 跟随设置", "跳过赞助广告", "仅标记广告章节", "关闭"],
            width=138, height=34, state="readonly",
            fg_color=BG_INPUT, border_color=BORDER_STRONG, button_color=BG_SUBCARD,
            font=ctk.CTkFont(family=FONT_UI, size=11),
        )
        self.combo_sponsorblock.set("去广告: 跟随设置")
        self.combo_sponsorblock.pack(side="left", padx=(0, 10))

        self.chk_playlist = ctk.CTkCheckBox(
            opt_row1, text="播单", width=56, font=ctk.CTkFont(family=FONT_UI, size=12),
            checkbox_width=18, checkbox_height=18,
        )
        self.chk_playlist.pack(side="left", padx=(0, 8))

        self.chk_split_chapters = ctk.CTkCheckBox(
            opt_row1, text="按章节拆分", width=92, font=ctk.CTkFont(family=FONT_UI, size=12),
            checkbox_width=18, checkbox_height=18,
        )
        self.chk_split_chapters.pack(side="left")

        # Range-Stream 时间段裁切与投递条
        slice_bar = ctk.CTkFrame(self.card_details, fg_color=BG_CANVAS, corner_radius=10, border_width=1, border_color=BORDER_SUBTLE)
        slice_bar.grid(row=3, column=1, sticky="ew", padx=(4, 16), pady=(4, 14))

        ctk.CTkLabel(
            slice_bar, text="流式区间切片", font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            text_color=ACCENT,
        ).pack(side="left", padx=(12, 8), pady=8)

        ctk.CTkLabel(slice_bar, text="从", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY).pack(side="left", padx=2)
        self.entry_start_time = ctk.CTkEntry(
            slice_bar, placeholder_text="00:00:00", width=84, height=30,
            fg_color=BG_INPUT, border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_MONO, size=11),
        )
        self.entry_start_time.pack(side="left", padx=4)

        ctk.CTkLabel(slice_bar, text="到", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY).pack(side="left", padx=2)
        self.entry_end_time = ctk.CTkEntry(
            slice_bar, placeholder_text="全程留空", width=84, height=30,
            fg_color=BG_INPUT, border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_MONO, size=11),
        )
        self.entry_end_time.pack(side="left", padx=4)

        ctk.CTkButton(
            slice_bar, text="清空", width=44, height=28, fg_color="transparent",
            hover_color=BG_SUBCARD, text_color=TEXT_MUTED, font=ctk.CTkFont(family=FONT_UI, size=11),
            command=self._clear_time_range,
        ).pack(side="left", padx=(2, 8))

        ctk.CTkButton(
            slice_bar, text="下载并送入 AI 工坊", width=136, height=32, corner_radius=8,
            fg_color=INFO_BTN, hover_color=INFO_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            command=lambda: self.dispatch_current_task(auto_send_ai=True),
        ).pack(side="right", padx=(4, 10), pady=6)

        ctk.CTkButton(
            slice_bar, text="加入并发队列", width=116, height=32, corner_radius=8,
            fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            command=lambda: self.dispatch_current_task(auto_send_ai=False),
        ).pack(side="right", padx=4, pady=6)

        # 章节快选条（仅当视频存在 chapters 时显示）
        self.chapters_bar = ctk.CTkFrame(self.card_details, fg_color="transparent")

        # 卡片 3: 最近本地成品快速访问区
        recent_card = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=14, border_width=1, border_color=BORDER_SUBTLE)
        recent_card.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        recent_card.grid_columnconfigure(0, weight=1)

        rc_head = ctk.CTkFrame(recent_card, fg_color="transparent")
        rc_head.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 6))
        ctk.CTkLabel(
            rc_head, text="最近下载与交付资产",
            font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), text_color=TEXT_PRIMARY,
        ).pack(side="left")
        ctk.CTkButton(
            rc_head, text="打开目录", width=80, height=26, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG,
            font=ctk.CTkFont(family=FONT_UI, size=11),
            command=lambda: open_in_explorer(self.cfg.get("output_dir", DEFAULT_OUT_DIR)),
        ).pack(side="right")

        self.recent_files_box = ctk.CTkFrame(recent_card, fg_color="transparent")
        self.recent_files_box.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))
        self.recent_files_box.grid_columnconfigure(0, weight=1)
        self._refresh_recent_downloads()

    def _paste_url_into_entry(self):
        if not HAS_PYPERCLIP:
            return
        try:
            txt = (pyperclip.paste() or "").strip()
        except Exception:
            txt = ""
        if not txt:
            self.show_toast("剪贴板为空", "warn")
            return
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip().startswith("http")]
        if len(lines) > 1:
            if not self._batch_visible:
                self.toggle_batch_panel()
            self.txt_batch_urls.delete("1.0", "end")
            self.txt_batch_urls.insert("1.0", "\n".join(lines))
            self.show_toast(f"检测到 {len(lines)} 条多行链接，已自动切至批量面板", "info")
        else:
            self.entry_url.delete(0, "end")
            self.entry_url.insert(0, txt)

    def toggle_batch_panel(self):
        if self._batch_visible:
            self.batch_panel.grid_forget()
            self._batch_visible = False
            self.btn_batch_toggle.configure(fg_color=BG_SUBCARD, text_color=TEXT_PRIMARY)
        else:
            self.batch_panel.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 14))
            self._batch_visible = True
            self.btn_batch_toggle.configure(fg_color=ACCENT_SOFT, text_color=ACCENT)

    def _import_batch_txt(self):
        from tkinter import filedialog
        p = filedialog.askopenfilename(filetypes=[("文本链接列表", "*.txt"), ("所有文件", "*.*")])
        if not p:
            return
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                urls = [ln.strip() for ln in f if ln.strip().startswith("http")]
            self.txt_batch_urls.delete("1.0", "end")
            self.txt_batch_urls.insert("1.0", "\n".join(urls))
            self.show_toast(f"已导入 {len(urls)} 条有效链接", "success")
        except Exception as e:
            self.show_toast(f"读取文件失败: {e}", "error")

    def _get_selected_mode_and_opts(self) -> Tuple[str, str]:
        fmt_label = self.combo_format.get()
        mode = self._stream_map.get(fmt_label, "best")
        sb_map = {
            "去广告: 跟随设置": "",
            "跳过赞助广告": "remove",
            "仅标记广告章节": "mark",
            "关闭": "off",
        }
        sb = sb_map.get(self.combo_sponsorblock.get(), "")
        return mode, sb

    def _dispatch_batch_urls(self):
        raw = self.txt_batch_urls.get("1.0", "end").strip()
        urls = [ln.strip() for ln in raw.splitlines() if ln.strip().startswith("http")]
        if not urls:
            self.show_toast("请先在批量框中输入至少一条 http/https 链接", "warn")
            return
        mode, sb = self._get_selected_mode_and_opts()
        for u in urls:
            self.scheduler.add_task(url=u, mode=mode, sponsorblock=sb, title=u if len(u) <= 58 else u[:55] + "...")
        self.txt_batch_urls.delete("1.0", "end")
        self.toggle_batch_panel()
        self.switch_tab("tasks")
        self.show_toast(f"已批量投递 {len(urls)} 个任务进入并发下载队列", "success")

    def _clear_time_range(self):
        self.entry_start_time.delete(0, "end")
        self.entry_end_time.delete(0, "end")

    def start_preview_parse(self):
        url = self.entry_url.get().strip()
        if not url:
            self.show_toast("请先粘贴媒体链接", "warn")
            return
        self.btn_parse.configure(state="disabled", text="解析中...")
        self.lbl_video_title.configure(text="正在深度探针解析视频元数据、多画质码率、字幕与章节...")
        self.lbl_platform_pill.configure(text=detect_platform_name(url), fg_color=ACCENT_SOFT, text_color=ACCENT)
        allow_pl = bool(self.chk_playlist.get()) or ("list=" in url and "watch?" not in url)

        def worker():
            ok, meta = fetch_media_metadata(url, config=self.cfg, allow_playlist=allow_pl)
            thumb_ctk = None
            if ok and not meta.get("is_playlist") and meta.get("thumbnail"):
                try:
                    req = urllib.request.Request(meta["thumbnail"], headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=7) as resp:
                        pil_img = Image.open(BytesIO(resp.read())).convert("RGB")
                        pil_img.thumbnail((264, 148), Image.Resampling.LANCZOS)
                        thumb_ctk = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=pil_img.size)
                except Exception:
                    pass

            def done():
                self.btn_parse.configure(state="normal", text="深度解析")
                if not ok:
                    self.lbl_video_title.configure(text="元数据解析失败，您仍可直接点击「直接下载」尝试拉流")
                    self.show_toast(f"解析异常: {meta.get('error', '未知错误')}", "error")
                    return

                self._parsed_meta = meta
                if meta.get("is_playlist"):
                    self.lbl_video_title.configure(text=f"[播单] {meta['title']} (共 {meta['count']} 个视频)")
                    self.lbl_video_meta.configure(text=f"频道: {meta['uploader']}  ·  点击弹窗自由勾选要下载的条目")
                    self._open_playlist_picker(meta)
                    return

                self.lbl_video_title.configure(text=meta.get("title", "在线媒体"))
                dur = meta.get("duration", 0)
                dur_s = format_duration_hms(dur) if dur > 0 else "实时流"
                views = format_views_cn(meta.get("view_count", 0))
                subs = ", ".join(meta.get("subtitles")[:4]) if meta.get("subtitles") else "无/自动"
                meta_parts = [f"频道: {meta.get('uploader', '未知')}", f"时长: {dur_s}"]
                if views:
                    meta_parts.append(views)
                meta_parts.append(f"字幕: {subs}")
                self.lbl_video_meta.configure(text="  ·  ".join(meta_parts))

                if thumb_ctk:
                    self._thumb_img_ref = thumb_ctk
                    self.lbl_thumb.configure(image=thumb_ctk, text="")

                # 更新真实流规格下拉框
                opts = meta.get("stream_options") or []
                if opts:
                    self._stream_map = {o["label"]: o["mode"] for o in opts}
                    labels = [o["label"] for o in opts]
                    self.combo_format.configure(values=labels)
                    self.combo_format.set(labels[0])

                # 渲染视频章节快选胶囊
                self._render_chapters_bar(meta.get("chapters") or [])

                # 同步到 AI 工坊 URL 栏方便一键联动
                self.entry_ai_url.delete(0, "end")
                self.entry_ai_url.insert(0, url)
                self.show_toast(f"解析完成！共探测到 {len(opts)} 组可选画质/音轨流", "success")

            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def _render_chapters_bar(self, chapters: List[Dict[str, Any]]):
        for w in self.chapters_bar.winfo_children():
            w.destroy()
        if not chapters:
            self.chapters_bar.grid_forget()
            return
        self.chapters_bar.grid(row=4, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 14))
        ctk.CTkLabel(
            self.chapters_bar, text=f"章节快选 ({len(chapters)} 章，点击自动填入切片区间):",
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"), text_color=TEXT_SECONDARY,
        ).pack(anchor="w", pady=(0, 6))
        pills_row = ctk.CTkScrollableFrame(self.chapters_bar, height=44, orientation="horizontal", fg_color=BG_CANVAS, corner_radius=8)
        pills_row.pack(fill="x")
        for ch in chapters[:30]:
            st_s = format_duration_hms(ch["start_time"])
            et_s = format_duration_hms(ch["end_time"])
            lbl = f"{st_s} {ch['title'][:18]}"
            ctk.CTkButton(
                pills_row, text=lbl, height=28, corner_radius=14,
                fg_color=BG_SUBCARD, hover_color=ACCENT_SOFT, text_color=TEXT_PRIMARY,
                font=ctk.CTkFont(family=FONT_UI, size=11),
                command=lambda a=st_s, b=et_s, t=ch["title"]: self._apply_chapter_slice(a, b, t),
            ).pack(side="left", padx=4, pady=4)

    def _apply_chapter_slice(self, start_s: str, end_s: str, title: str):
        self.entry_start_time.delete(0, "end")
        self.entry_start_time.insert(0, start_s)
        self.entry_end_time.delete(0, "end")
        self.entry_end_time.insert(0, end_s)
        self.show_toast(f"已锁定章节区间 [{start_s} -> {end_s}] {title}", "info")

    def _open_playlist_picker(self, meta: Dict[str, Any]):
        entries = meta.get("entries") or []
        dlg = ctk.CTkToplevel(self)
        dlg.title(f"播单精准选择器 · {meta.get('title', '')[:36]}")
        dlg.geometry("760x540")
        dlg.configure(fg_color=BG_CANVAS)
        dlg.transient(self)
        dlg.grab_set()

        head = ctk.CTkFrame(dlg, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(16, 8))
        ctk.CTkLabel(
            head, text=f"{meta.get('title', '播单')}  ({len(entries)} 个视频)",
            font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold"), text_color=TEXT_PRIMARY,
        ).pack(side="left")

        vars_list: List[Tuple[ctk.BooleanVar, Dict[str, Any]]] = []
        scroll = ctk.CTkScrollableFrame(dlg, fg_color=BG_CARD, corner_radius=12)
        scroll.pack(fill="both", expand=True, padx=20, pady=8)

        for item in entries:
            v = ctk.BooleanVar(value=True)
            vars_list.append((v, item))
            row = ctk.CTkFrame(scroll, fg_color=BG_SUBCARD, corner_radius=8)
            row.pack(fill="x", padx=6, pady=3)
            dur_s = format_duration_hms(item["duration"]) if item.get("duration") else "--:--"
            ctk.CTkCheckBox(
                row, text=f"#{item['index']:02d}  [{dur_s}]  {item['title'][:64]}",
                variable=v, font=ctk.CTkFont(family=FONT_UI, size=12),
                checkbox_width=18, checkbox_height=18,
            ).pack(side="left", padx=10, pady=6)

        foot = ctk.CTkFrame(dlg, fg_color="transparent")
        foot.pack(fill="x", padx=20, pady=(6, 16))
        ctk.CTkButton(foot, text="全选", width=70, height=32, fg_color=BG_SUBCARD, command=lambda: [v.set(True) for v, _ in vars_list]).pack(side="left", padx=(0, 6))
        ctk.CTkButton(foot, text="全不选", width=70, height=32, fg_color=BG_SUBCARD, command=lambda: [v.set(False) for v, _ in vars_list]).pack(side="left")

        def confirm():
            chosen = [it for v, it in vars_list if v.get() and it.get("url")]
            if not chosen:
                self.show_toast("请至少勾选一个视频", "warn")
                return
            mode, sb = self._get_selected_mode_and_opts()
            for it in chosen:
                self.scheduler.add_task(url=it["url"], mode=mode, sponsorblock=sb, title=it["title"])
            dlg.destroy()
            self.switch_tab("tasks")
            self.show_toast(f"已从播单精准投递 {len(chosen)} 个视频至下载队列", "success")

        ctk.CTkButton(
            foot, text="投递已选视频到并发队列", width=180, height=34,
            fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER,
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), command=confirm,
        ).pack(side="right")

    def dispatch_current_task(self, auto_send_ai: bool = False):
        url = self.entry_url.get().strip()
        if not url:
            self.show_toast("请先输入或粘贴视频链接", "warn")
            return
        mode, sb = self._get_selected_mode_and_opts()
        s_start = self.entry_start_time.get().strip()
        s_end = self.entry_end_time.get().strip()
        is_pl = bool(self.chk_playlist.get())
        split_ch = bool(self.chk_split_chapters.get())

        raw_title = self.lbl_video_title.cget("text")
        if not raw_title or raw_title.startswith(("输入媒体链接", "正在深度探针", "元数据解析失败")):
            raw_title = url if len(url) <= 60 else url[:57] + "..."

        self.scheduler.add_task(
            url=url, mode=mode, is_playlist=is_pl,
            section_start=s_start, section_end=s_end,
            title=raw_title, split_chapters=split_ch,
            sponsorblock=sb, auto_send_ai=auto_send_ai,
        )
        self.switch_tab("tasks")
        msg = "已入队，下载完成后将自动送入 AI 剪辑工坊" if auto_send_ai else "已加入多任务并发下载队列"
        self.show_toast(msg, "success")

    def _list_recent_media_files(self, limit: int = 8) -> List[str]:
        out_dir = self.cfg.get("output_dir", DEFAULT_OUT_DIR)
        if not os.path.isdir(out_dir):
            return []
        files = []
        try:
            for name in os.listdir(out_dir):
                full = os.path.join(out_dir, name)
                if os.path.isfile(full) and os.path.splitext(name)[1].lower() in VIDEO_EXTS:
                    files.append((os.path.getmtime(full), full))
        except Exception:
            pass
        files.sort(key=lambda x: x[0], reverse=True)
        return [p for _, p in files[:limit]]

    def _refresh_recent_downloads(self):
        for w in self.recent_files_box.winfo_children():
            w.destroy()
        recent = self._list_recent_media_files(limit=5)
        if not recent:
            ctk.CTkLabel(
                self.recent_files_box, text="暂无本地视频资产，下载后的作品将自动展示在此处。",
                font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_MUTED,
            ).pack(pady=14)
            return
        for p in recent:
            row = ctk.CTkFrame(self.recent_files_box, fg_color=BG_SUBCARD, corner_radius=8)
            row.pack(fill="x", pady=3)
            row.grid_columnconfigure(0, weight=1)
            sz = format_bytes(os.path.getsize(p)) if os.path.exists(p) else ""
            ctk.CTkLabel(
                row, text=f"{os.path.basename(p)}   ({sz})",
                font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_PRIMARY, anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=12, pady=7)

            btns = ctk.CTkFrame(row, fg_color="transparent")
            btns.grid(row=0, column=1, padx=8, pady=4)
            ctk.CTkButton(btns, text="播放", width=48, height=24, fg_color=BG_CARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=lambda fp=p: open_file_default(fp)).pack(side="left", padx=2)
            ctk.CTkButton(btns, text="定位", width=48, height=24, fg_color=BG_CARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=lambda fp=p: open_in_explorer(fp)).pack(side="left", padx=2)
            ctk.CTkButton(btns, text="送入 AI", width=62, height=24, fg_color=ACCENT_SOFT, hover_color=ACCENT, text_color=ACCENT, font=ctk.CTkFont(size=11, weight="bold"), command=lambda fp=p: self.send_file_to_ai(fp)).pack(side="left", padx=2)

    # =========================================================================
    # Tab 2: 并行队列与持久化历史中心
    # =========================================================================

    def setup_tasks_view(self):
        parent = self.tabs_frames["tasks"]
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(parent, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(
            head, text="并行下载队列与任务历史",
            font=ctk.CTkFont(family=FONT_UI, size=22, weight="bold"), text_color=TEXT_PRIMARY,
        ).pack(side="left")

        self.lbl_queue_stats = ctk.CTkLabel(
            head, text="运行 0 · 排队 0 · 完成 0",
            font=ctk.CTkFont(family=FONT_MONO, size=11, weight="bold"),
            fg_color=BG_CARD, text_color=TEXT_SECONDARY, corner_radius=8, padx=10, pady=4,
        )
        self.lbl_queue_stats.pack(side="left", padx=14)

        action_box = ctk.CTkFrame(head, fg_color="transparent")
        action_box.pack(side="right")
        ctk.CTkButton(action_box, text="全部暂停", width=76, height=30, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=self.scheduler.pause_all).pack(side="left", padx=3)
        ctk.CTkButton(action_box, text="全部继续", width=76, height=30, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=self.scheduler.resume_all).pack(side="left", padx=3)
        ctk.CTkButton(action_box, text="重试失败", width=76, height=30, fg_color=WARN_BG, hover_color="#473A1E", text_color=WARN, font=ctk.CTkFont(size=11, weight="bold"), command=self.scheduler.retry_all_failed).pack(side="left", padx=3)
        ctk.CTkButton(action_box, text="清理已完成", width=86, height=30, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=self._action_clear_completed).pack(side="left", padx=3)
        ctk.CTkButton(action_box, text="打开目录", width=80, height=30, fg_color=ACCENT_SOFT, hover_color=ACCENT, text_color=ACCENT, font=ctk.CTkFont(size=11, weight="bold"), command=lambda: open_in_explorer(self.cfg.get("output_dir", DEFAULT_OUT_DIR))).pack(side="left", padx=(3, 0))

        # 筛选与搜索栏
        filter_bar = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=10, border_width=1, border_color=BORDER_SUBTLE)
        filter_bar.grid(row=1, column=0, sticky="ew", pady=(0, 12))

        self._filter_btns: Dict[str, ctk.CTkButton] = {}
        for f_key, f_lbl in (("all", "全部"), ("active", "进行中"), ("paused", "已暂停"), ("completed", "已完成"), ("error", "失败/取消")):
            b = ctk.CTkButton(
                filter_bar, text=f_lbl, width=74, height=28, corner_radius=8,
                fg_color=ACCENT if f_key == "all" else "transparent",
                hover_color=BG_SUBCARD,
                text_color="#FFFFFF" if f_key == "all" else TEXT_SECONDARY,
                font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
                command=lambda k=f_key: self._set_task_filter(k),
            )
            b.pack(side="left", padx=(8 if f_key == "all" else 3, 2), pady=7)
            self._filter_btns[f_key] = b

        self.entry_task_search = ctk.CTkEntry(
            filter_bar, placeholder_text="搜索任务标题或链接...", width=240, height=28,
            fg_color=BG_INPUT, border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_UI, size=11),
        )
        self.entry_task_search.pack(side="right", padx=10, pady=7)
        self.entry_task_search.bind("<KeyRelease>", lambda e: self._apply_task_filters())

        self.scroll_tasks = ctk.CTkScrollableFrame(parent, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        self.scroll_tasks.grid(row=2, column=0, sticky="nsew")
        self.scroll_tasks.grid_columnconfigure(0, weight=1)

        self.lbl_tasks_empty = ctk.CTkLabel(
            self.scroll_tasks, text="当前队列为空 · 粘贴链接或复制网址即可一键开启高速多任务下载",
            font=ctk.CTkFont(family=FONT_UI, size=13), text_color=TEXT_MUTED,
        )
        self.lbl_tasks_empty.pack(pady=60)

    def _hydrate_persisted_tasks(self):
        snaps = self.scheduler.get_all_snapshots()
        if snaps:
            self.lbl_tasks_empty.pack_forget()
            for s in snaps:
                self.create_task_card(s, prepend=False)
            self._apply_task_filters()

    def _set_task_filter(self, key: str):
        self._task_filter = key
        for k, b in self._filter_btns.items():
            if k == key:
                b.configure(fg_color=ACCENT, text_color="#FFFFFF")
            else:
                b.configure(fg_color="transparent", text_color=TEXT_SECONDARY)
        self._apply_task_filters()

    def _matches_filter(self, s: Dict[str, Any]) -> bool:
        st = s.get("status", "")
        if self._task_filter == "active" and st not in ("queued", "parsing", "downloading", "postprocessing"):
            return False
        if self._task_filter == "paused" and st != "paused":
            return False
        if self._task_filter == "completed" and st != "completed":
            return False
        if self._task_filter == "error" and st not in ("error", "cancelled"):
            return False
        kw = (self.entry_task_search.get() or "").strip().lower()
        if kw and kw not in (s.get("title", "").lower() + " " + s.get("url", "").lower() + " " + s.get("platform", "").lower()):
            return False
        return True

    def _apply_task_filters(self):
        visible = 0
        for tid, ui in list(self.task_ui_map.items()):
            s = self.task_data_map.get(tid)
            if not s:
                continue
            if self._matches_filter(s):
                ui["card"].pack(fill="x", padx=10, pady=6)
                visible += 1
            else:
                ui["card"].pack_forget()
        if visible == 0:
            self.lbl_tasks_empty.pack(pady=60)
        else:
            self.lbl_tasks_empty.pack_forget()

    def _action_clear_completed(self):
        removed = self.scheduler.clear_completed()
        for tid in removed:
            ui = self.task_ui_map.pop(tid, None)
            self.task_data_map.pop(tid, None)
            if ui:
                try:
                    ui["card"].destroy()
                except Exception:
                    pass
        self._apply_task_filters()
        self.show_toast(f"已清理 {len(removed)} 条已完成/取消记录", "info")

    def on_task_completed_hook(self, snap: Dict[str, Any]):
        def _handle():
            self._refresh_recent_downloads()
            fp = snap.get("final_file_path", "")
            if snap.get("auto_send_ai") and fp and os.path.exists(fp):
                self.send_file_to_ai(fp)
                self.show_toast(f"下载完成并已自动载入 AI 剪辑工坊: {os.path.basename(fp)}", "success", duration_ms=4500)
        self.ui_call(_handle)

    def on_tasks_batch_update(self, snapshots: List[Dict[str, Any]]):
        def _upd():
            for s in snapshots:
                tid = s["task_id"]
                self.task_data_map[tid] = s
                if tid not in self.task_ui_map:
                    self.create_task_card(s, prepend=True)
                else:
                    self.update_task_card(tid, s)
            self._apply_task_filters()
        self.ui_call(_upd)

    def create_task_card(self, s: Dict[str, Any], prepend: bool = True):
        tid = s["task_id"]
        self.task_data_map[tid] = s
        card = ctk.CTkFrame(self.scroll_tasks, fg_color=BG_SUBCARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        if prepend and self.task_ui_map:
            existing_children = [w for w in self.scroll_tasks.winfo_children() if w is not self.lbl_tasks_empty and w is not card]
            if existing_children:
                card.pack(fill="x", padx=10, pady=6, before=existing_children[0])
            else:
                card.pack(fill="x", padx=10, pady=6)
        else:
            card.pack(fill="x", padx=10, pady=6)
        card.grid_columnconfigure(2, weight=1)

        lbl_badge = ctk.CTkLabel(
            card, text="队列中", width=66, corner_radius=6,
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            fg_color=WARN_BG, text_color=WARN,
        )
        lbl_badge.grid(row=0, column=0, padx=(12, 6), pady=(10, 4), sticky="w")

        lbl_plat = ctk.CTkLabel(
            card, text=s.get("platform", "媒体"), corner_radius=6, padx=6,
            font=ctk.CTkFont(family=FONT_UI, size=10, weight="bold"),
            fg_color=BG_CARD, text_color=TEXT_SECONDARY,
        )
        lbl_plat.grid(row=0, column=1, padx=(0, 8), pady=(10, 4), sticky="w")

        lbl_title = ctk.CTkLabel(
            card, text=s["title"], font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"),
            text_color=TEXT_PRIMARY, anchor="w",
        )
        lbl_title.grid(row=0, column=2, sticky="ew", padx=4, pady=(10, 4))

        btn_bar = ctk.CTkFrame(card, fg_color="transparent")
        btn_bar.grid(row=0, column=3, padx=(6, 12), pady=(10, 4), sticky="e")

        btn_pause = ctk.CTkButton(btn_bar, text="暂停", width=48, height=24, fg_color=BG_CARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=lambda t=tid: self.scheduler.pause_task(t))
        btn_resume = ctk.CTkButton(btn_bar, text="继续", width=48, height=24, fg_color=INFO_BTN, hover_color=INFO_HOVER, font=ctk.CTkFont(size=11, weight="bold"), command=lambda t=tid: self.scheduler.resume_task(t))
        btn_retry = ctk.CTkButton(btn_bar, text="重试", width=48, height=24, fg_color=WARN_BG, hover_color="#473A1E", text_color=WARN, font=ctk.CTkFont(size=11, weight="bold"), command=lambda t=tid: self.scheduler.retry_task(t))
        btn_cancel = ctk.CTkButton(btn_bar, text="取消", width=48, height=24, fg_color=DANGER_BG, hover_color=DANGER_HOVER, text_color=DANGER, font=ctk.CTkFont(size=11), command=lambda t=tid: self.scheduler.cancel_task(t))
        btn_play = ctk.CTkButton(btn_bar, text="播放", width=48, height=24, fg_color=SUCCESS_BG, hover_color=SUCCESS_BTN, text_color=SUCCESS, font=ctk.CTkFont(size=11, weight="bold"), command=lambda t=tid: self._open_task_media(t))
        btn_locate = ctk.CTkButton(btn_bar, text="定位", width=48, height=24, fg_color=BG_CARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=lambda t=tid: self._locate_task_media(t))
        btn_to_ai = ctk.CTkButton(btn_bar, text="送AI", width=48, height=24, fg_color=ACCENT_SOFT, hover_color=ACCENT, text_color=ACCENT, font=ctk.CTkFont(size=11, weight="bold"), command=lambda t=tid: self._send_task_to_ai(t))
        btn_log = ctk.CTkButton(btn_bar, text="日志", width=48, height=24, fg_color=BG_CARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=lambda t=tid: self._show_task_logs(t))
        btn_remove = ctk.CTkButton(btn_bar, text="✕", width=26, height=24, fg_color="transparent", hover_color=DANGER_BG, text_color=TEXT_MUTED, font=ctk.CTkFont(size=11), command=lambda t=tid: self._remove_task_card(t))

        pbar = ctk.CTkProgressBar(card, height=7, corner_radius=4, fg_color=BG_INPUT, progress_color=ACCENT)
        pbar.grid(row=1, column=0, columnspan=4, sticky="ew", padx=12, pady=(4, 4))
        pbar.set(max(0.0, min(1.0, s["percent"] / 100.0)))

        meta_box = ctk.CTkFrame(card, fg_color="transparent")
        meta_box.grid(row=2, column=0, columnspan=4, sticky="ew", padx=12, pady=(0, 8))
        lbl_info = ctk.CTkLabel(
            meta_box, text="", font=ctk.CTkFont(family=FONT_MONO, size=11), text_color=TEXT_SECONDARY, anchor="w",
        )
        lbl_info.pack(side="left")

        mode_disp = s.get("mode", "best")
        if mode_disp.startswith("custom:"):
            mode_disp = "精准流"
        lbl_right = ctk.CTkLabel(
            meta_box, text=f"{mode_disp}  ·  {s.get('created_at', '')[-8:]}",
            font=ctk.CTkFont(family=FONT_MONO, size=10), text_color=TEXT_MUTED,
        )
        lbl_right.pack(side="right")

        lbl_error = ctk.CTkLabel(
            card, text="", font=ctk.CTkFont(family=FONT_UI, size=11),
            text_color=DANGER, anchor="w", justify="left", wraplength=820,
        )

        self.task_ui_map[tid] = {
            "card": card, "badge": lbl_badge, "title": lbl_title,
            "pbar": pbar, "info": lbl_info, "error": lbl_error,
            "btns": {
                "pause": btn_pause, "resume": btn_resume, "retry": btn_retry,
                "cancel": btn_cancel, "play": btn_play, "locate": btn_locate,
                "to_ai": btn_to_ai, "log": btn_log, "remove": btn_remove,
            },
        }
        self.update_task_card(tid, s)

    def _open_task_media(self, tid: str):
        s = self.task_data_map.get(tid) or {}
        fp = s.get("final_file_path", "")
        if fp and os.path.exists(fp):
            open_file_default(fp)
        else:
            open_in_explorer(s.get("output_dir", DEFAULT_OUT_DIR))

    def _locate_task_media(self, tid: str):
        s = self.task_data_map.get(tid) or {}
        fp = s.get("final_file_path", "")
        open_in_explorer(fp if (fp and os.path.exists(fp)) else s.get("output_dir", DEFAULT_OUT_DIR))

    def _send_task_to_ai(self, tid: str):
        s = self.task_data_map.get(tid) or {}
        fp = s.get("final_file_path", "")
        target = fp if (fp and os.path.exists(fp)) else s.get("url", "")
        if target:
            self.send_file_to_ai(target)

    def _remove_task_card(self, tid: str):
        self.scheduler.remove_task(tid)
        ui = self.task_ui_map.pop(tid, None)
        self.task_data_map.pop(tid, None)
        if ui:
            try:
                ui["card"].destroy()
            except Exception:
                pass
        self._apply_task_filters()

    def _show_task_logs(self, tid: str):
        snap = self.scheduler.get_task_snapshot(tid) or self.task_data_map.get(tid) or {}
        dlg = ctk.CTkToplevel(self)
        dlg.title(f"任务诊断日志 · {snap.get('title', '')[:32]}")
        dlg.geometry("740x460")
        dlg.configure(fg_color=BG_CANVAS)
        dlg.transient(self)

        txt = ctk.CTkTextbox(dlg, fg_color=BG_INPUT, font=ctk.CTkFont(family=FONT_MONO, size=11), text_color=TEXT_PRIMARY)
        txt.pack(fill="both", expand=True, padx=16, pady=(16, 10))
        content = (
            f"URL: {snap.get('url', '')}\n"
            f"状态: {snap.get('status', '')} | 模式: {snap.get('mode', '')}\n"
            f"错误摘要: {snap.get('error_msg', '无')}\n"
            f"{'-' * 60}\n"
            + ("\n".join(snap.get("logs") or ["(暂无更多底层输出日志)"]))
        )
        txt.insert("1.0", content)

        def copy_log():
            if HAS_PYPERCLIP:
                pyperclip.copy(content)
                self.show_toast("已复制完整诊断日志到剪贴板", "success")

        ctk.CTkButton(dlg, text="复制诊断日志", width=130, height=32, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=copy_log).pack(anchor="e", padx=16, pady=(0, 14))

    def update_task_card(self, tid: str, s: Dict[str, Any]):
        ui = self.task_ui_map.get(tid)
        if not ui:
            return
        ui["title"].configure(text=s["title"])
        ui["pbar"].set(max(0.0, min(1.0, s["percent"] / 100.0)))

        sz = s.get("total_size", "--")
        sz_part = f" · {sz}" if sz and sz != "--" else ""
        ui["info"].configure(text=f"{s['percent']:.1f}%{sz_part} · {s['speed']} · ETA {s['eta']}")

        st = s["status"]
        btns = ui["btns"]
        for b in btns.values():
            b.pack_forget()

        if st == "queued":
            ui["badge"].configure(text="队列中", fg_color=WARN_BG, text_color=WARN)
            ui["pbar"].configure(progress_color=WARN)
            btns["pause"].pack(side="left", padx=2)
            btns["cancel"].pack(side="left", padx=2)
        elif st in ("parsing", "downloading"):
            ui["badge"].configure(text="下载中", fg_color=ACCENT_SOFT, text_color=ACCENT)
            ui["pbar"].configure(progress_color=ACCENT)
            btns["pause"].pack(side="left", padx=2)
            btns["cancel"].pack(side="left", padx=2)
        elif st == "postprocessing":
            ui["badge"].configure(text="封装中", fg_color=INFO_BG, text_color=INFO)
            ui["pbar"].configure(progress_color=INFO)
            btns["cancel"].pack(side="left", padx=2)
        elif st == "paused":
            ui["badge"].configure(text="已暂停", fg_color=WARN_BG, text_color=WARN)
            ui["pbar"].configure(progress_color=TEXT_MUTED)
            btns["resume"].pack(side="left", padx=2)
            btns["remove"].pack(side="left", padx=2)
        elif st == "completed":
            ui["badge"].configure(text="已完成", fg_color=SUCCESS_BG, text_color=SUCCESS)
            ui["pbar"].configure(progress_color=SUCCESS)
            fp = s.get("final_file_path", "")
            if fp and os.path.exists(fp):
                btns["play"].pack(side="left", padx=2)
            btns["locate"].pack(side="left", padx=2)
            btns["to_ai"].pack(side="left", padx=2)
            btns["remove"].pack(side="left", padx=2)
        elif st == "error":
            ui["badge"].configure(text="失败", fg_color=DANGER_BG, text_color=DANGER)
            ui["pbar"].configure(progress_color=DANGER)
            btns["retry"].pack(side="left", padx=2)
            btns["log"].pack(side="left", padx=2)
            btns["remove"].pack(side="left", padx=2)
        else:
            ui["badge"].configure(text="已取消", fg_color=BG_CARD, text_color=TEXT_MUTED)
            ui["pbar"].configure(progress_color=TEXT_MUTED)
            btns["retry"].pack(side="left", padx=2)
            btns["remove"].pack(side="left", padx=2)

        err = s.get("error_msg") or ""
        if st == "error" and err:
            ui["error"].configure(text=f"失败原因: {err}")
            ui["error"].grid(row=3, column=0, columnspan=4, sticky="w", padx=14, pady=(0, 8))
        else:
            ui["error"].grid_forget()

    # =========================================================================
    # Tab 3: AI 导演与剪映级剪辑工坊
    # =========================================================================

    def send_file_to_ai(self, path_or_url: str):
        self.entry_ai_url.delete(0, "end")
        self.entry_ai_url.insert(0, path_or_url)
        self.switch_tab("ai")

    def setup_ai_view(self):
        parent = self.tabs_frames["ai"]
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(2, weight=1)

        # 标题栏
        head = ctk.CTkFrame(parent, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(
            head, text="AI 导演与剪映级剪辑工坊",
            font=ctk.CTkFont(family=FONT_UI, size=22, weight="bold"), text_color=TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkLabel(
            head, text="Whisper 词级时间轴 · Map-Reduce 编导 · Gemini 视觉审片 · GPU 加速",
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            fg_color=ACCENT_SOFT, text_color=ACCENT, corner_radius=6, padx=8, pady=3,
        ).pack(side="left", padx=12)

        self.btn_memory_drawer = ctk.CTkButton(
            head, text="记忆抽屉 (0)", width=116, height=30, corner_radius=8,
            fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            command=self.open_memory_drawer_dialog,
        )
        self.btn_memory_drawer.pack(side="right")

        # 顶控素材与转录条
        source_card = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        source_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        source_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(source_card, text="剪辑素材", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=TEXT_SECONDARY).grid(row=0, column=0, padx=(14, 8), pady=(12, 6))
        self.entry_ai_url = ctk.CTkEntry(
            source_card, placeholder_text="拖入本地视频、选最近下载或输入在线链接...",
            height=34, fg_color=BG_INPUT, border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_UI, size=12),
        )
        self.entry_ai_url.grid(row=0, column=1, sticky="ew", padx=(0, 6), pady=(12, 6))

        self.combo_ai_recent = ctk.CTkComboBox(
            source_card, values=["最近下载素材..."], width=155, height=34, state="readonly",
            fg_color=BG_INPUT, border_color=BORDER_STRONG, button_color=BG_SUBCARD,
            font=ctk.CTkFont(family=FONT_UI, size=11), command=self._on_pick_recent_for_ai,
        )
        self.combo_ai_recent.grid(row=0, column=2, padx=(0, 6), pady=(12, 6))

        ctk.CTkButton(
            source_card, text="本地文件", width=76, height=34, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG,
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"), command=self.pick_local_for_ai,
        ).grid(row=0, column=3, padx=(0, 6), pady=(12, 6))

        self.btn_online_sub = ctk.CTkButton(
            source_card, text="秒拉在线字幕", width=100, height=34, fg_color=INFO_BTN, hover_color=INFO_HOVER,
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"), command=self.action_fetch_online_subs,
        )
        self.btn_online_sub.grid(row=0, column=4, padx=(0, 6), pady=(12, 6))

        self.btn_transcribe = ctk.CTkButton(
            source_card, text="Whisper 语音转录", width=124, height=34, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), command=self.action_start_transcribe,
        )
        self.btn_transcribe.grid(row=0, column=5, padx=(0, 14), pady=(12, 6))

        # 实时状态与进度行
        state_row = ctk.CTkFrame(source_card, fg_color="transparent")
        state_row.grid(row=1, column=0, columnspan=6, sticky="ew", padx=14, pady=(0, 10))
        state_row.grid_columnconfigure(0, weight=1)

        self.lbl_ai_state = ctk.CTkLabel(
            state_row, text="就绪：选择本地视频或输入网址，点击「Whisper 语音转录」或「秒拉在线字幕」解锁全套 AI 导演工坊",
            font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY, anchor="w",
        )
        self.lbl_ai_state.grid(row=0, column=0, sticky="w")

        self.ai_pbar = ctk.CTkProgressBar(state_row, width=160, height=7, fg_color=BORDER_SUBTLE, progress_color=ACCENT)
        self.ai_pbar.set(0)
        self.ai_pbar.grid(row=0, column=1, padx=(10, 6))

        self.btn_ai_stop = ctk.CTkButton(
            state_row, text="停止", width=48, height=22, fg_color=DANGER_BG, hover_color=DANGER_HOVER,
            text_color=DANGER, font=ctk.CTkFont(size=10, weight="bold"), command=self._cancel_ai_job,
        )
        self.btn_ai_stop.grid(row=0, column=2)

        # 5 大 NLE 子工作台 Tabview
        self.ai_tabs = ctk.CTkTabview(
            parent, corner_radius=12, fg_color=BG_CARD,
            border_width=1, border_color=BORDER_SUBTLE,
            segmented_button_fg_color=BG_INPUT,
            segmented_button_selected_color=ACCENT,
            segmented_button_selected_hover_color=ACCENT_HOVER,
            segmented_button_unselected_color=BG_SUBCARD,
            segmented_button_unselected_hover_color=BORDER_STRONG,
        )
        self.ai_tabs.grid(row=2, column=0, sticky="nsew")

        t_script = self.ai_tabs.add("台词时间轴与精剪")
        t_director = self.ai_tabs.add("AI 导演与视觉审片")
        t_nle = self.ai_tabs.add("跳剪 / 9:16 / 剪映")
        t_subs = self.ai_tabs.add("爆款花字字幕工坊")
        t_vo = self.ai_tabs.add("AI 配音与闪避混音")

        self._build_ai_tab_script(t_script)
        self._build_ai_tab_director(t_director)
        self._build_ai_tab_nle(t_nle)
        self._build_ai_tab_subtitles(t_subs)
        self._build_ai_tab_voiceover(t_vo)

        self.refresh_memory_drawer_count()
        self._refresh_ai_recent_combo()

    def _cancel_ai_job(self):
        self._ai_cancel_event.set()
        self.show_toast("已发送中止信号，正在停止当前 AI/渲染任务...", "warn")

    def _set_ai_status(self, text: str, color: str = TEXT_SECONDARY, pct: Optional[float] = None):
        def _u():
            self.lbl_ai_state.configure(text=text, text_color=color)
            if pct is not None:
                self.ai_pbar.set(max(0.0, min(1.0, pct / 100.0)))
        self.ui_call(_u)

    def _refresh_ai_recent_combo(self):
        files = self._list_recent_media_files(limit=10)
        self._recent_ai_map = {os.path.basename(p)[:26]: p for p in files}
        vals = ["最近下载素材..."] + list(self._recent_ai_map.keys())
        self.combo_ai_recent.configure(values=vals)
        self.combo_ai_recent.set("最近下载素材...")

    def _on_pick_recent_for_ai(self, choice: str):
        p = getattr(self, "_recent_ai_map", {}).get(choice)
        if p:
            self.entry_ai_url.delete(0, "end")
            self.entry_ai_url.insert(0, p)

    # ---------- AI SubTab 1: 台词时间轴、搜索、语义定位与字幕导出 ----------

    def _build_ai_tab_script(self, tab):
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(2, weight=1)

        # 语义意图定位条
        sem_row = ctk.CTkFrame(tab, fg_color=BG_CANVAS, corner_radius=10, border_width=1, border_color=BORDER_SUBTLE)
        sem_row.grid(row=0, column=0, sticky="ew", padx=8, pady=(6, 8))
        sem_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(sem_row, text="意图定位", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=ACCENT).grid(row=0, column=0, padx=(12, 8), pady=8)
        self.entry_ai_prompt = ctk.CTkEntry(
            sem_row, placeholder_text="输入你想找的片段意图：如「切出讲价格性价比那段」「搞笑段子」...",
            height=32, fg_color=BG_INPUT, border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_UI, size=12),
        )
        self.entry_ai_prompt.grid(row=0, column=1, sticky="ew", padx=4, pady=8)
        self.entry_ai_prompt.bind("<Return>", lambda e: self.action_semantic_cut())

        ctk.CTkButton(
            sem_row, text="智能定位并切片", width=116, height=32, fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER,
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"), command=self.action_semantic_cut,
        ).grid(row=0, column=2, padx=(6, 10), pady=8)

        # 工具控制栏：搜索 + 导出字幕 + 勾选合并导出
        ctrl = ctk.CTkFrame(tab, fg_color="transparent")
        ctrl.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 6))

        self.entry_sub_filter = ctk.CTkEntry(
            ctrl, placeholder_text="实时过滤台词关键词...", width=210, height=30,
            fg_color=BG_INPUT, border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_UI, size=11),
        )
        self.entry_sub_filter.pack(side="left", padx=(0, 8))
        self.entry_sub_filter.bind("<KeyRelease>", lambda e: self.render_transcript_list())

        ctk.CTkButton(
            ctrl, text="导出勾选合并片", width=118, height=30, fg_color=ACCENT_SOFT, hover_color=ACCENT,
            text_color=ACCENT, font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            command=self.action_export_checked_segments,
        ).pack(side="left", padx=(0, 6))

        self.combo_export_sub_fmt = ctk.CTkComboBox(
            ctrl, values=["导出 SRT", "导出 ASS (剪映花字)", "导出 VTT", "导出纯文本 TXT"],
            width=148, height=30, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG,
            font=ctk.CTkFont(family=FONT_UI, size=11),
        )
        self.combo_export_sub_fmt.set("导出 SRT")
        self.combo_export_sub_fmt.pack(side="right", padx=(6, 0))

        ctk.CTkButton(
            ctrl, text="导出字幕文件", width=96, height=30, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG,
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"), command=self.action_export_subtitle_file,
        ).pack(side="right")

        self.scroll_transcript = ctk.CTkScrollableFrame(tab, fg_color=BG_CANVAS, corner_radius=10)
        self.scroll_transcript.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 8))
        self.render_transcript_list()

    # ---------- AI SubTab 2: AI 爆款导演 (LLM + Gemini Vision) ----------

    def _build_ai_tab_director(self, tab):
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(tab, fg_color=BG_CANVAS, corner_radius=10, border_width=1, border_color=BORDER_SUBTLE)
        bar.grid(row=0, column=0, sticky="ew", padx=8, pady=(6, 8))
        bar.grid_columnconfigure(1, weight=1)

        self.combo_clip_topk = ctk.CTkComboBox(
            bar, values=["生成 3 个高光", "生成 5 个高光", "生成 8 个高光"],
            width=126, height=32, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG,
            font=ctk.CTkFont(family=FONT_UI, size=11),
        )
        self.combo_clip_topk.set("生成 3 个高光")
        self.combo_clip_topk.grid(row=0, column=0, padx=(10, 6), pady=8)

        self.entry_director_prompt = ctk.CTkEntry(
            bar, placeholder_text="可选导演要求（如：重点找冲突反转/干货金句/美食特写画面）...",
            height=32, fg_color=BG_INPUT, border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_UI, size=11),
        )
        self.entry_director_prompt.grid(row=0, column=1, sticky="ew", padx=4, pady=8)

        ctk.CTkButton(
            bar, text="大模型编导 (Map-Reduce)", width=164, height=32,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            command=self.action_llm_plan_clips,
        ).grid(row=0, column=2, padx=4, pady=8)

        ctk.CTkButton(
            bar, text="Gemini 视觉审片导演", width=148, height=32,
            fg_color=INFO_BTN, hover_color=INFO_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(family=FONT_UI, size=11, weight="bold"),
            command=self.action_vision_director,
        ).grid(row=0, column=3, padx=(4, 10), pady=8)

        self.scroll_director_cards = ctk.CTkScrollableFrame(tab, fg_color=BG_CANVAS, corner_radius=10)
        self.scroll_director_cards.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        ctk.CTkLabel(
            self.scroll_director_cards,
            text="点击「大模型编导」基于台词自动提炼高留存爆款切片卡片；\n或点击「Gemini 视觉审片导演」抽取真实视频关键帧，让 AI 亲眼看画面下达剪辑与配音指令。",
            font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_MUTED, justify="center",
        ).pack(pady=50)

    # ---------- AI SubTab 3: 跳剪 / 9:16 竖屏 / 剪映草稿 ----------

    def _build_ai_tab_nle(self, tab):
        tab.grid_columnconfigure((0, 1, 2), weight=1)
        tab.grid_rowconfigure(0, weight=1)

        # 卡 1: 智能跳剪
        c1 = ctk.CTkFrame(tab, fg_color=BG_SUBCARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        c1.grid(row=0, column=0, sticky="nsew", padx=(8, 6), pady=8)
        ctk.CTkLabel(c1, text="智能跳剪 / 去除停顿废话", font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold"), text_color=TEXT_PRIMARY).pack(anchor="w", padx=16, pady=(16, 4))
        ctk.CTkLabel(c1, text="自动合并重叠区间 + 15ms qsin 防爆音淡化\n使用滤镜脚本彻底突破长视频切片数量上限", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY, justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        ctk.CTkLabel(c1, text="最小静音切分间隔:", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED).pack(anchor="w", padx=16)
        self.combo_jumpcut_gap = ctk.CTkComboBox(c1, values=["0.20 秒 (紧凑节奏)", "0.35 秒 (自然口播)", "0.60 秒 (舒缓访谈)"], state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.combo_jumpcut_gap.set("0.20 秒 (紧凑节奏)")
        self.combo_jumpcut_gap.pack(fill="x", padx=16, pady=(4, 16))

        ctk.CTkButton(
            c1, text="执行一键智能跳剪", height=38, fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER,
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), command=self.action_jump_cut,
        ).pack(fill="x", padx=16, pady=(4, 16))

        # 卡 2: 9:16 智能竖屏重构
        c2 = ctk.CTkFrame(tab, fg_color=BG_SUBCARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        c2.grid(row=0, column=1, sticky="nsew", padx=6, pady=8)
        ctk.CTkLabel(c2, text="9:16 竖屏智能构图", font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold"), text_color=TEXT_PRIMARY).pack(anchor="w", padx=16, pady=(16, 4))
        ctk.CTkLabel(c2, text="适配抖音 / 小红书 / Shorts 满屏观看\n支持 OpenCV 动态主体追踪与电影模糊衬底", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY, justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        ctk.CTkLabel(c2, text="竖屏构图模式:", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED).pack(anchor="w", padx=16)
        self.combo_reframe_mode = ctk.CTkComboBox(
            c2, values=["AI 动态主体追踪 (Deadband+EMA)", "电影级高斯模糊衬底 (保留全画幅)", "高清居中稳定裁切"],
            state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG,
        )
        self.combo_reframe_mode.set("AI 动态主体追踪 (Deadband+EMA)")
        self.combo_reframe_mode.pack(fill="x", padx=16, pady=(4, 16))

        ctk.CTkButton(
            c2, text="生成 9:16 竖屏成片", height=38, fg_color=INFO_BTN, hover_color=INFO_HOVER,
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), command=self.action_reframe_vertical,
        ).pack(fill="x", padx=16, pady=(4, 16))

        # 卡 3: 剪映专业版草稿桥
        c3 = ctk.CTkFrame(tab, fg_color=BG_SUBCARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        c3.grid(row=0, column=2, sticky="nsew", padx=(6, 8), pady=8)
        ctk.CTkLabel(c3, text="剪映专业版草稿桥", font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold"), text_color=TEXT_PRIMARY).pack(anchor="w", padx=16, pady=(16, 4))
        ctk.CTkLabel(c3, text="零重编码导出微秒级多轨草稿\n自动重映射跳剪字幕时间轴并挂载 AI 旁白", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY, justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        ctk.CTkLabel(c3, text="剪映工程名称 (可选):", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED).pack(anchor="w", padx=16)
        self.entry_jy_name = ctk.CTkEntry(c3, placeholder_text="留空自动按时间戳命名", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_jy_name.pack(fill="x", padx=16, pady=(4, 16))

        ctk.CTkButton(
            c3, text="一键注入剪映并唤醒", height=38, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), command=self.action_export_to_jianying,
        ).pack(fill="x", padx=16, pady=(4, 16))

    # ---------- AI SubTab 4: 爆款花字字幕烧录工坊 ----------

    def _build_ai_tab_subtitles(self, tab):
        tab.grid_columnconfigure(0, weight=1)
        box = ctk.CTkFrame(tab, fg_color=BG_SUBCARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        box.grid(row=0, column=0, sticky="ew", padx=10, pady=10)
        box.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(box, text="剪映级 4 风格爆款花字字幕压制（自动适配横屏 / 9:16 竖屏安全区）", font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), text_color=TEXT_PRIMARY).grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(14, 10))

        ctk.CTkLabel(box, text="花字视觉样式:", font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_SECONDARY).grid(row=1, column=0, sticky="w", padx=16, pady=6)
        self.combo_sub_style = ctk.CTkComboBox(
            box, values=[
                "逐字卡拉OK高亮 (\\kf 词级点亮)",
                "剪映经典半透明胶囊底衬",
                "爆款吸睛弹出大花字",
                "中英双语精致排版字幕",
            ], width=320, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG,
        )
        self.combo_sub_style.set("逐字卡拉OK高亮 (\\kf 词级点亮)")
        self.combo_sub_style.grid(row=1, column=1, sticky="w", padx=10, pady=6)

        ctk.CTkLabel(box, text="压制时间范围:", font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_SECONDARY).grid(row=2, column=0, sticky="w", padx=16, pady=6)
        rng = ctk.CTkFrame(box, fg_color="transparent")
        rng.grid(row=2, column=1, sticky="w", padx=10, pady=6)
        self.entry_burn_start = ctk.CTkEntry(rng, placeholder_text="起始秒(留空全片)", width=120, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_burn_start.pack(side="left", padx=(0, 8))
        self.entry_burn_end = ctk.CTkEntry(rng, placeholder_text="结束秒(留空全片)", width=120, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_burn_end.pack(side="left")

        btn_row = ctk.CTkFrame(box, fg_color="transparent")
        btn_row.grid(row=3, column=0, columnspan=2, sticky="w", padx=16, pady=(12, 16))
        ctk.CTkButton(
            btn_row, text="先由 LLM 批量翻译为双语台词", width=200, height=36,
            fg_color=INFO_BTN, hover_color=INFO_HOVER, font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            command=self.action_translate_bilingual,
        ).pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            btn_row, text="一键烧录花字字幕成片 (GPU加速)", width=230, height=36,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            command=self.action_burn_full_subtitles,
        ).pack(side="left")

    # ---------- AI SubTab 5: Edge-TTS 神经配音与混音闪避 ----------

    def _build_ai_tab_voiceover(self, tab):
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)

        top = ctk.CTkFrame(tab, fg_color=BG_SUBCARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        top.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 8))

        ctk.CTkLabel(top, text="音色:", font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_SECONDARY).pack(side="left", padx=(12, 6), pady=10)
        self.combo_vo_voice = ctk.CTkComboBox(
            top, values=list(VOICE_PRESETS.keys()), width=250, state="readonly",
            fg_color=BG_INPUT, border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_UI, size=11),
        )
        self.combo_vo_voice.set(list(VOICE_PRESETS.keys())[0])
        self.combo_vo_voice.pack(side="left", padx=(0, 10), pady=10)

        ctk.CTkLabel(top, text="语速:", font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_SECONDARY).pack(side="left", padx=(4, 4))
        self.combo_vo_rate = ctk.CTkComboBox(
            top, values=["-15%", "-5%", "+0%", "+10%", "+20%", "+30%"], width=82, state="readonly",
            fg_color=BG_INPUT, border_color=BORDER_STRONG,
        )
        self.combo_vo_rate.set("+5%" if "+5%" in ["-15%", "-5%", "+0%", "+10%", "+20%", "+30%"] else "+0%")
        self.combo_vo_rate.pack(side="left", padx=(0, 10))

        ctk.CTkLabel(top, text="入点(秒):", font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_SECONDARY).pack(side="left", padx=(4, 4))
        self.entry_vo_start = ctk.CTkEntry(top, width=62, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_vo_start.insert(0, "0.0")
        self.entry_vo_start.pack(side="left", padx=(0, 10))

        self.chk_vo_replace = ctk.CTkCheckBox(top, text="替换原声(取消勾选则自动闪避保留原声)", font=ctk.CTkFont(family=FONT_UI, size=11), checkbox_width=18, checkbox_height=18)
        self.chk_vo_replace.pack(side="left", padx=6)

        mid = ctk.CTkFrame(tab, fg_color=BG_SUBCARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        mid.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))
        mid.grid_columnconfigure(0, weight=1)
        mid.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(mid, text="解说旁白文案（支持微软 Edge Neural 零成本神经拟真合成）:", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=TEXT_SECONDARY).grid(row=0, column=0, sticky="w", padx=14, pady=(10, 4))
        self.txt_vo_script = ctk.CTkTextbox(mid, fg_color=BG_INPUT, border_width=1, border_color=BORDER_STRONG, font=ctk.CTkFont(family=FONT_UI, size=13))
        self.txt_vo_script.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 10))

        foot = ctk.CTkFrame(mid, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 12))
        self.lbl_vo_file = ctk.CTkLabel(foot, text="尚未生成配音音频", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_MUTED)
        self.lbl_vo_file.pack(side="left")

        ctk.CTkButton(
            foot, text="混音合成进当前视频 (原声自动闪避)", width=220, height=34,
            fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER, font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            command=self.action_mix_voiceover_video,
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            foot, text="生成并试听配音 MP3", width=155, height=34,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"),
            command=self.action_generate_voiceover,
        ).pack(side="right")

    # ---------- AI 工坊核心交互逻辑 ----------

    def refresh_memory_drawer_count(self):
        mems = self.memory_manager.list_all_memories()
        self.btn_memory_drawer.configure(text=f"记忆抽屉 ({len(mems)})")

    def open_memory_drawer_dialog(self):
        mems = self.memory_manager.list_all_memories()
        if not mems:
            self.show_toast("记忆抽屉为空，完成一次语音转录或在线字幕拉取后将自动永久归档", "info")
            return

        dlg = ctk.CTkToplevel(self)
        dlg.title("永久台词记忆抽屉 · 秒级切换免重复识别")
        dlg.geometry("760x500")
        dlg.configure(fg_color=BG_CANVAS)
        dlg.transient(self)

        search_entry = ctk.CTkEntry(dlg, placeholder_text="搜索已存档视频标题...", height=34, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        search_entry.pack(fill="x", padx=18, pady=(14, 8))

        scroll = ctk.CTkScrollableFrame(dlg, fg_color=BG_CARD, corner_radius=10)
        scroll.pack(fill="both", expand=True, padx=18, pady=(0, 14))

        def render_rows(*_):
            for w in scroll.winfo_children():
                w.destroy()
            kw = search_entry.get().strip().lower()
            for m in self.memory_manager.list_all_memories():
                if kw and kw not in m.title.lower() and kw not in m.source.lower():
                    continue
                row = ctk.CTkFrame(scroll, fg_color=BG_SUBCARD, corner_radius=8)
                row.pack(fill="x", padx=6, pady=4)
                row.grid_columnconfigure(1, weight=1)
                ctk.CTkLabel(row, text=m.created_at, font=ctk.CTkFont(family=FONT_MONO, size=10), text_color=TEXT_MUTED, width=116).grid(row=0, column=0, padx=8, pady=8)
                ctk.CTkLabel(row, text=f"{m.title} ({len(m.transcript)} 句)", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), anchor="w").grid(row=0, column=1, sticky="w", padx=6)
                ctk.CTkButton(row, text="秒开载入", width=74, height=28, fg_color=ACCENT, hover_color=ACCENT_HOVER, font=ctk.CTkFont(size=11, weight="bold"), command=lambda it=m: self.load_from_memory(it, dlg)).grid(row=0, column=2, padx=4)
                ctk.CTkButton(row, text="删除", width=50, height=28, fg_color=DANGER_BG, hover_color=DANGER_HOVER, text_color=DANGER, font=ctk.CTkFont(size=11), command=lambda k=m.key: (self.memory_manager.delete_memory(k), self.refresh_memory_drawer_count(), render_rows())).grid(row=0, column=3, padx=(2, 8))

        search_entry.bind("<KeyRelease>", render_rows)
        render_rows()

    def load_from_memory(self, item: VideoMemoryItem, dialog=None):
        if dialog:
            dialog.destroy()
        self.entry_ai_url.delete(0, "end")
        self.entry_ai_url.insert(0, item.source)
        self.current_transcript = [
            VideoTranscriptSegment(
                start_sec=s["start"], end_sec=s["end"], text=s["text"],
                event=s.get("event", ""), words=s.get("words") or [], translation=s.get("translation", ""),
            )
            for s in item.transcript
        ]
        self._transcript_render_limit = 120
        self.render_transcript_list()
        self._set_ai_status(f"已从记忆抽屉秒开: 【{item.title}】({len(self.current_transcript)} 句台词)", SUCCESS, 100.0)
        self.show_toast(f"命中记忆缓存，0 秒载入 {len(self.current_transcript)} 句台词", "success")

    def pick_local_for_ai(self):
        from tkinter import filedialog
        p = filedialog.askopenfilename(initialdir=self.cfg.get("output_dir", DEFAULT_OUT_DIR), filetypes=[("音视频文件", "*.mp4;*.mkv;*.webm;*.mov;*.mp3;*.m4a;*.wav")])
        if p:
            self.entry_ai_url.delete(0, "end")
            self.entry_ai_url.insert(0, p)

    def action_fetch_online_subs(self):
        target = self.entry_ai_url.get().strip()
        if not target or os.path.exists(target):
            self.show_toast("「秒拉在线字幕」适用于在线视频链接，本地文件请使用 Whisper 语音转录", "warn")
            return
        self.btn_online_sub.configure(state="disabled", text="拉取中...")
        self._set_ai_status("正在秒级拉取在线平台原生字幕...", INFO, 25.0)

        def worker():
            segs = self.ai_engine.fetch_online_subtitles(target, config=self.cfg, progress_callback=lambda m: self._set_ai_status(m, INFO, 60.0))
            if segs:
                self.current_transcript = segs
                self.memory_manager.put_memory(target, f"在线字幕_{detect_platform_name(target)}", segs[-1].end, [s.to_dict() for s in segs])

            def done():
                self.btn_online_sub.configure(state="normal", text="秒拉在线字幕")
                if segs:
                    self._transcript_render_limit = 120
                    self.render_transcript_list()
                    self.refresh_memory_drawer_count()
                    self._set_ai_status(f"秒级在线字幕提取成功，共 {len(segs)} 句（已自动存档）", SUCCESS, 100.0)
                    self.show_toast(f"秒拉在线字幕成功 ({len(segs)} 句)", "success")
                else:
                    self._set_ai_status("该链接无可用在线字幕，请点击右侧「Whisper 语音转录」", WARN, 0.0)
                    self.show_toast("未探测到在线字幕，请改用本地 Whisper 语音转录", "warn")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_start_transcribe(self):
        target = self.entry_ai_url.get().strip()
        if not target:
            self.show_toast("请先选择本地视频或粘贴在线视频链接", "warn")
            return

        cached = self.memory_manager.get_memory(target)
        if cached:
            self.load_from_memory(cached)
            return

        self._ai_cancel_event.clear()
        self.btn_transcribe.configure(state="disabled", text="转录中...")
        self._set_ai_status("正在启动 Whisper 独立沙箱进程...", ACCENT, 5.0)

        def worker():
            def prog_cb(msg: str):
                m_pct = re.search(r"([0-9.]+)%", msg)
                pct = float(m_pct.group(1)) if m_pct else None
                self._set_ai_status(msg, ACCENT, pct)

            limit_sec = int(self.cfg.get("transcribe_limit_sec", 1800) or 1800)
            m_size = self.cfg.get("whisper_model", "base")
            lang = self.cfg.get("whisper_language", "auto")
            segs = self.ai_engine.transcribe_media(
                target, duration_limit=limit_sec, model_size=m_size, language=lang,
                config=self.cfg, progress_callback=prog_cb, cancel_event=self._ai_cancel_event,
            )
            if segs:
                self.current_transcript = segs
                title_guess = os.path.splitext(os.path.basename(target))[0] if os.path.exists(target) else "在线视频"
                self.memory_manager.put_memory(target, title_guess, segs[-1].end, [s.to_dict() for s in segs])

            def done():
                self.btn_transcribe.configure(state="normal", text="Whisper 语音转录")
                self._transcript_render_limit = 120
                self.render_transcript_list()
                self.refresh_memory_drawer_count()
                if segs:
                    self._set_ai_status(f"转录完成并自动存档！共 {len(segs)} 句（含词级卡拉OK时间戳）", SUCCESS, 100.0)
                    self.show_toast(f"语音转录完成，共识别 {len(segs)} 句台词", "success")
                else:
                    self._set_ai_status("未捕获到有效语音或任务已中止", DANGER, 0.0)
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def render_transcript_list(self):
        for w in self.scroll_transcript.winfo_children():
            w.destroy()
        self._transcript_checked.clear()

        if not self.current_transcript:
            ctk.CTkLabel(
                self.scroll_transcript, text="暂无台词时间轴 · 点击上方「Whisper 语音转录」或「秒拉在线字幕」开始",
                font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_MUTED,
            ).pack(pady=48)
            return

        kw = (self.entry_sub_filter.get() or "").strip().lower() if hasattr(self, "entry_sub_filter") else ""
        filtered = [
            (idx, seg) for idx, seg in enumerate(self.current_transcript)
            if not kw or kw in seg.text.lower() or kw in seg.translation.lower()
        ]
        if not filtered:
            ctk.CTkLabel(self.scroll_transcript, text=f"未匹配到包含「{kw}」的台词", font=ctk.CTkFont(size=12), text_color=TEXT_MUTED).pack(pady=36)
            return

        shown = filtered[:self._transcript_render_limit]
        for idx, seg in shown:
            row = ctk.CTkFrame(self.scroll_transcript, fg_color=BG_SUBCARD, corner_radius=8)
            row.pack(fill="x", padx=6, pady=3)
            row.grid_columnconfigure(2, weight=1)

            var = ctk.BooleanVar(value=False)
            self._transcript_checked[idx] = var
            ctk.CTkCheckBox(row, text="", variable=var, width=22, checkbox_width=16, checkbox_height=16).grid(row=0, column=0, padx=(8, 2), pady=6)

            t_str = f"{format_duration_hms(seg.start)} → {format_duration_hms(seg.end)}"
            ctk.CTkLabel(row, text=t_str, font=ctk.CTkFont(family=FONT_MONO, size=11, weight="bold"), text_color=ACCENT, width=138).grid(row=0, column=1, padx=4, pady=6)

            disp = seg.display_text() + (f"\n{seg.translation}" if seg.translation else "")
            ctk.CTkLabel(row, text=disp, font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_PRIMARY, anchor="w", justify="left", wraplength=540).grid(row=0, column=2, sticky="w", padx=6, pady=6)

            b_box = ctk.CTkFrame(row, fg_color="transparent")
            b_box.grid(row=0, column=3, padx=8, pady=4)
            ctk.CTkButton(b_box, text="切此句", width=52, height=24, fg_color=BG_CARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=lambda s=seg: self.fill_cut_from_seg(s)).pack(side="left", padx=2)
            ctk.CTkButton(b_box, text="压花字", width=52, height=24, fg_color=SUCCESS_BG, hover_color=SUCCESS_BTN, text_color=SUCCESS, font=ctk.CTkFont(size=11, weight="bold"), command=lambda s=seg: self.burn_sub_from_seg(s)).pack(side="left", padx=2)

        if len(filtered) > self._transcript_render_limit:
            rem = len(filtered) - self._transcript_render_limit
            ctk.CTkButton(
                self.scroll_transcript, text=f"加载更多台词（剩余 {rem} 句）", height=32,
                fg_color=BG_SUBCARD, hover_color=BORDER_STRONG,
                command=self._load_more_transcript,
            ).pack(pady=10)

    def _load_more_transcript(self):
        self._transcript_render_limit += 150
        self.render_transcript_list()

    def fill_cut_from_seg(self, seg: VideoTranscriptSegment):
        self.entry_start_time.delete(0, "end")
        self.entry_start_time.insert(0, format_duration_hms(max(0, seg.start - 0.4)))
        self.entry_end_time.delete(0, "end")
        self.entry_end_time.insert(0, format_duration_hms(seg.end + 0.6))
        self.entry_url.delete(0, "end")
        self.entry_url.insert(0, self.entry_ai_url.get().strip())
        self.switch_tab("workspace")
        self.show_toast("已回填该句时间区间至切片栏", "info")

    def burn_sub_from_seg(self, seg: VideoTranscriptSegment):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target):
            self.show_toast("单句压制花字需要本地视频文件", "warn")
            return
        style = self._get_selected_sub_style()
        self._ai_cancel_event.clear()
        self._set_ai_status("正在截取该句并烧录剪映爆款花字...", ACCENT, 15.0)

        def worker():
            ok, out_p = burn_viral_subtitles(
                target, [seg.to_dict()],
                start_sec=max(0.0, seg.start - 0.4), end_sec=seg.end + 0.6,
                style=style, hw_encoder=self.cfg.get("hw_encoder", "auto"),
                progress_callback=lambda p, m: self._set_ai_status(m, ACCENT, p),
                cancel_event=self._ai_cancel_event,
            )
            def done():
                if ok:
                    self._set_ai_status(f"花字成片已生成: {os.path.basename(out_p)}", SUCCESS, 100.0)
                    self.show_toast("单句花字视频生成成功", "success")
                    open_in_explorer(out_p)
                else:
                    self._set_ai_status(f"压制失败: {out_p}", DANGER, 0.0)
                    self.show_toast(f"压制失败: {out_p}", "error")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_export_checked_segments(self):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target):
            self.show_toast("合并导出勾选片段需要本地视频文件", "warn")
            return
        picked = [
            (max(0.0, self.current_transcript[idx].start - 0.1), self.current_transcript[idx].end + 0.15)
            for idx, var in self._transcript_checked.items() if var.get()
        ]
        if not picked:
            self.show_toast("请先勾选至少 1 条需要保留合并的台词", "warn")
            return
        self._ai_cancel_event.clear()
        self._set_ai_status(f"正在将勾选的 {len(picked)} 句合成为精华剪辑...", ACCENT, 5.0)

        def worker():
            base, _ = os.path.splitext(target)
            out_p = f"{base}_精选{len(picked)}句.mp4"
            ok, res = jump_cut_video(
                target, picked, output_file=out_p,
                hw_encoder=self.cfg.get("hw_encoder", "auto"),
                progress_callback=lambda p, m: self._set_ai_status(m, ACCENT, p),
                cancel_event=self._ai_cancel_event,
            )
            def done():
                if ok:
                    self._set_ai_status(f"精选合并完成: {os.path.basename(res)}", SUCCESS, 100.0)
                    self.show_toast("勾选台词合并导出成功", "success")
                    open_in_explorer(res)
                else:
                    self._set_ai_status(f"合并失败: {res}", DANGER, 0.0)
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_export_subtitle_file(self):
        if not self.current_transcript:
            self.show_toast("请先完成语音转录或拉取在线字幕", "warn")
            return
        choice = self.combo_export_sub_fmt.get()
        fmt = "ass" if "ASS" in choice else ("vtt" if "VTT" in choice else ("txt" if "TXT" in choice else "srt"))
        from tkinter import filedialog
        target = self.entry_ai_url.get().strip()
        base_name = os.path.splitext(os.path.basename(target))[0] if os.path.exists(target) else "subtitles"
        save_p = filedialog.asksaveasfilename(
            initialdir=self.cfg.get("output_dir", DEFAULT_OUT_DIR),
            initialfile=f"{base_name}.{fmt}",
            defaultextension=f".{fmt}",
            filetypes=[(f"{fmt.upper()} 字幕文件", f"*.{fmt}")],
        )
        if not save_p:
            return
        res_x, res_y = 1920, 1080
        if os.path.exists(target):
            info = probe_media_info(target)
            res_x, res_y = info["width"], info["height"]
        ok, res = export_transcript_file(self.current_transcript, save_p, fmt=fmt, res_x=res_x, res_y=res_y)
        if ok:
            self.show_toast(f"字幕已导出至 {os.path.basename(res)}", "success")
            open_in_explorer(res)
        else:
            self.show_toast(f"导出失败: {res}", "error")

    def action_semantic_cut(self):
        prompt = self.entry_ai_prompt.get().strip()
        if not prompt or not self.current_transcript:
            self.show_toast("请先提取台词并输入剪辑意图", "warn")
            return
        hits = self.ai_engine.semantic_search_clips(prompt, self.current_transcript, top_k=3)
        if not hits:
            self.show_toast("未找到高度匹配的语义区间，请尝试换个关键词", "warn")
            return

        # 弹窗展示 Top-3 候选匹配让用户精准挑选或一键切片
        st, et, snip, conf = hits[0]
        st_s, et_s = format_duration_hms(st), format_duration_hms(et)
        self._set_ai_status(f"命中 [{st_s} → {et_s}] (匹配度 {int(conf * 100)}%): {snip[:46]}...", SUCCESS, 100.0)
        target = self.entry_ai_url.get().strip()
        self.scheduler.add_task(url=target, mode="best", section_start=st_s, section_end=et_s, title=f"【AI语义切片】{prompt[:28]}")
        self.switch_tab("tasks")
        self.show_toast(f"语义命中 [{st_s} → {et_s}]，已投递切片队列", "success")

    # ---------- AI 导演卡片与视觉审片 ----------

    def action_llm_plan_clips(self):
        if not self.current_transcript:
            self.show_toast("请先点击「Whisper 语音转录」或「秒拉在线字幕」获取台词", "warn")
            return
        m_k = re.search(r"(\d+)", self.combo_clip_topk.get())
        top_k = int(m_k.group(1)) if m_k else 3
        self._set_ai_status(f"大模型编导正在通过 Map-Reduce 提炼 {top_k} 个高光爆款切片...", ACCENT, 20.0)

        def worker():
            clips = self.ai_engine.plan_highlight_clips_with_llm(
                self.current_transcript,
                api_key=self.cfg.get("llm_api_key") or None,
                api_base=self.cfg.get("llm_api_base") or None,
                model=self.cfg.get("llm_model") or None,
                provider=self.cfg.get("llm_provider") or "auto",
                top_k=top_k,
                progress_callback=lambda m: self._set_ai_status(m, ACCENT, 55.0),
            )
            self._ai_clips_plan = clips

            def done():
                if clips:
                    self._render_director_clip_cards(clips)
                    self._set_ai_status(f"编导完成！共生成 {len(clips)} 张高光切片方案卡，可自由试看、单独导出或批量导出", SUCCESS, 100.0)
                    self.show_toast(f"大模型已构思 {len(clips)} 个高留存爆款切片", "success")
                else:
                    self._set_ai_status("未能生成有效高光切片，请检查设置中的 LLM 配置", DANGER, 0.0)
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def _render_director_clip_cards(self, clips: List[Dict[str, Any]], vision_summary: str = "", vision_tools: Optional[List[Dict[str, Any]]] = None):
        for w in self.scroll_director_cards.winfo_children():
            w.destroy()

        target = self.entry_ai_url.get().strip()

        if vision_summary:
            vbox = ctk.CTkFrame(self.scroll_director_cards, fg_color=INFO_BG, corner_radius=10, border_width=1, border_color=INFO_BTN)
            vbox.pack(fill="x", padx=8, pady=(6, 8))
            ctk.CTkLabel(vbox, text="Gemini 多模态视觉审片报告", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=INFO).pack(anchor="w", padx=12, pady=(8, 2))
            ctk.CTkLabel(vbox, text=vision_summary, font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_PRIMARY, justify="left", wraplength=820).pack(anchor="w", padx=12, pady=(0, 10))

        if vision_tools:
            for idx, tc in enumerate(vision_tools, 1):
                tcard = ctk.CTkFrame(self.scroll_director_cards, fg_color=BG_SUBCARD, corner_radius=10, border_width=1, border_color=BORDER_STRONG)
                tcard.pack(fill="x", padx=8, pady=4)
                tcard.grid_columnconfigure(1, weight=1)
                ctk.CTkLabel(tcard, text=f"视觉指令 #{idx}", font=ctk.CTkFont(family=FONT_MONO, size=11, weight="bold"), fg_color=ACCENT_SOFT, text_color=ACCENT, corner_radius=6, padx=8, pady=2).grid(row=0, column=0, padx=10, pady=10)
                ctk.CTkLabel(tcard, text=f"{tc['name']}  →  {json.dumps(tc['arguments'], ensure_ascii=False)}", font=ctk.CTkFont(family=FONT_UI, size=12), text_color=TEXT_PRIMARY, anchor="w", wraplength=560).grid(row=0, column=1, sticky="w", padx=6)
                ctk.CTkButton(tcard, text="立即执行", width=82, height=28, fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER, font=ctk.CTkFont(size=11, weight="bold"), command=lambda item=tc: self._execute_vision_tool(item)).grid(row=0, column=2, padx=10)

        if clips:
            top_ctrl = ctk.CTkFrame(self.scroll_director_cards, fg_color="transparent")
            top_ctrl.pack(fill="x", padx=8, pady=(4, 6))
            ctk.CTkLabel(top_ctrl, text=f"AI 爆款高光切片方案 ({len(clips)} 个)", font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT_PRIMARY).pack(side="left")
            ctk.CTkButton(
                top_ctrl, text="全部批量投递切片队列", width=155, height=28,
                fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER, font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda cs=clips: self._batch_enqueue_ai_clips(cs),
            ).pack(side="right")

            for idx, c in enumerate(clips, 1):
                card = ctk.CTkFrame(self.scroll_director_cards, fg_color=BG_SUBCARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
                card.pack(fill="x", padx=8, pady=5)
                card.grid_columnconfigure(1, weight=1)

                score_val = c.get("score", 9.0)
                ctk.CTkLabel(
                    card, text=f"{score_val:.1f}分", width=54, height=34, corner_radius=8,
                    fg_color=ACCENT_SOFT, text_color=ACCENT,
                    font=ctk.CTkFont(family=FONT_MONO, size=13, weight="bold"),
                ).grid(row=0, column=0, rowspan=2, padx=(12, 10), pady=10, sticky="nw")

                st_s = format_duration_hms(c["start"])
                et_s = format_duration_hms(c["end"])
                dur_s = round(c["end"] - c["start"], 1)
                ctk.CTkLabel(
                    card, text=f"#{idx}  {c.get('title', 'AI精选切片')}   [{st_s} → {et_s} · {dur_s}s]",
                    font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), text_color=TEXT_PRIMARY, anchor="w",
                ).grid(row=0, column=1, sticky="w", pady=(10, 2))

                ctk.CTkLabel(
                    card, text=f"爆款理由: {c.get('reason', '')}",
                    font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY, anchor="w", wraplength=600, justify="left",
                ).grid(row=1, column=1, sticky="w", pady=(0, 10))

                act = ctk.CTkFrame(card, fg_color="transparent")
                act.grid(row=0, column=2, rowspan=2, padx=12, pady=10)
                ctk.CTkButton(
                    act, text="精准切片", width=78, height=28, fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER,
                    font=ctk.CTkFont(size=11, weight="bold"),
                    command=lambda cl=c: self._enqueue_single_ai_clip(cl),
                ).pack(side="left", padx=3)
                if os.path.exists(target):
                    ctk.CTkButton(
                        act, text="切+花字", width=74, height=28, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                        font=ctk.CTkFont(size=11, weight="bold"),
                        command=lambda cl=c: self._export_clip_with_subtitles(cl),
                    ).pack(side="left", padx=3)

    def _enqueue_single_ai_clip(self, c: Dict[str, Any]):
        target = self.entry_ai_url.get().strip()
        self.scheduler.add_task(
            url=target, mode="best",
            section_start=format_duration_hms(c["start"]),
            section_end=format_duration_hms(c["end"]),
            title=f"【AI高光】{c.get('title', '爆款切片')}",
        )
        self.show_toast(f"已投递高光切片: {c.get('title', '')[:24]}", "success")

    def _batch_enqueue_ai_clips(self, clips: List[Dict[str, Any]]):
        for c in clips:
            self._enqueue_single_ai_clip(c)
        self.switch_tab("tasks")

    def _export_clip_with_subtitles(self, c: Dict[str, Any]):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target):
            return
        style = self._get_selected_sub_style()
        self._ai_cancel_event.clear()
        self._set_ai_status(f"正在渲染【{c.get('title','')}】高光花字成品...", ACCENT, 10.0)

        def worker():
            safe = re.sub(r'[\\/*?:"<>|]', "", c.get("title", "AI高光")).strip()[:60]
            out_p = os.path.join(self.cfg.get("output_dir", DEFAULT_OUT_DIR), f"【AI爆款花字】{safe}.mp4")
            ok, res = burn_viral_subtitles(
                target, [s.to_dict() for s in self.current_transcript],
                start_sec=c["start"], end_sec=c["end"], output_file=out_p,
                style=style, hw_encoder=self.cfg.get("hw_encoder", "auto"),
                progress_callback=lambda p, m: self._set_ai_status(m, ACCENT, p),
                cancel_event=self._ai_cancel_event,
            )
            def done():
                if ok:
                    self._set_ai_status(f"爆款花字切片渲染完成: {os.path.basename(res)}", SUCCESS, 100.0)
                    self.show_toast("高光花字切片已就绪", "success")
                    open_in_explorer(res)
                else:
                    self._set_ai_status(f"渲染失败: {res}", DANGER, 0.0)
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_vision_director(self):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target):
            self.show_toast("Gemini 视觉审片导演需要本地视频文件（抽取真实关键帧）", "warn")
            return
        self._set_ai_status("正在启动 Gemini 视觉导演抽取关键帧审片...", INFO, 15.0)
        prompt = self.entry_director_prompt.get().strip()
        snippet = "\n".join(f"[{s.start:.1f}s] {s.text}" for s in self.current_transcript[:40])

        def worker():
            agent = VideoDirectorAgent(target, output_dir=self.cfg.get("output_dir", DEFAULT_OUT_DIR), hw_encoder=self.cfg.get("hw_encoder", "auto"))
            ok, res = agent.analyze_video_with_vision(
                director_prompt=prompt,
                transcript_snippet=snippet,
                api_key=self.cfg.get("llm_api_key") or None,
                api_base=self.cfg.get("llm_api_base") or None,
                model=self.cfg.get("llm_model") or None,
                progress_callback=lambda m: self._set_ai_status(m, INFO, 55.0),
            )
            def done():
                if ok:
                    self._render_director_clip_cards(
                        self._ai_clips_plan,
                        vision_summary=res.get("visual_summary", "视觉审片完成"),
                        vision_tools=res.get("tool_calls") or [],
                    )
                    self._set_ai_status(f"视觉审片完成，AI 提出了 {len(res.get('tool_calls') or [])} 项实操剪辑指令", SUCCESS, 100.0)
                    self.show_toast("Gemini 视觉审片完成！可一键执行导演建议指令", "success")
                else:
                    self._set_ai_status(res.get("error", "视觉审片失败"), DANGER, 0.0)
                    self.show_toast(res.get("error", "视觉审片失败"), "error")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def _execute_vision_tool(self, tc: Dict[str, Any]):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target):
            return
        self._set_ai_status(f"正在执行导演指令 [{tc['name']}]...", ACCENT, 30.0)

        def worker():
            agent = VideoDirectorAgent(target, output_dir=self.cfg.get("output_dir", DEFAULT_OUT_DIR), hw_encoder=self.cfg.get("hw_encoder", "auto"))
            res = agent.execute_tool(tc["name"], tc["arguments"])
            def done():
                if res.get("success"):
                    out_p = res.get("output_path") or res.get("voice_file") or res.get("vertical_path") or ""
                    if tc["name"] == "add_ai_voiceover" and out_p:
                        self._last_voiceover_mp3 = out_p
                        self.txt_vo_script.delete("1.0", "end")
                        self.txt_vo_script.insert("1.0", res.get("text", ""))
                        self.lbl_vo_file.configure(text=f"已生成配音: {os.path.basename(out_p)} ({res.get('duration', 0)}s)", text_color=SUCCESS)
                    self._set_ai_status(f"导演指令 [{tc['name']}] 执行成功！", SUCCESS, 100.0)
                    self.show_toast(f"指令 {tc['name']} 已完成落地", "success")
                    if out_p and os.path.exists(out_p):
                        open_in_explorer(out_p)
                else:
                    self._set_ai_status(f"执行失败: {res}", DANGER, 0.0)
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    # ---------- 跳剪 / 9:16 / 剪映 / 字幕 / 配音执行 ----------

    def action_jump_cut(self):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target):
            self.show_toast("智能跳剪请选择本地视频文件", "warn")
            return
        if not self.current_transcript:
            self.show_toast("请先提取语音台词以识别静音停顿区间", "warn")
            return

        gap_val = float(re.search(r"([0-9.]+)", self.combo_jumpcut_gap.get()).group(1))
        raw_keep = [(max(0.0, s.start - 0.08), s.end + 0.14) for s in self.current_transcript]
        total_dur = probe_media_duration(target)
        if total_dur and self.current_transcript[-1].end < total_dur - 2.5:
            raw_keep.append((max(0.0, self.current_transcript[-1].end - 0.08), total_dur))

        self._ai_cancel_event.clear()
        self._set_ai_status("正在执行防重叠平滑智能跳剪流水线...", ACCENT, 5.0)

        def worker():
            ok, out_p = jump_cut_video(
                target, raw_keep, min_gap=gap_val,
                hw_encoder=self.cfg.get("hw_encoder", "auto"),
                progress_callback=lambda p, m: self._set_ai_status(m, ACCENT, p),
                cancel_event=self._ai_cancel_event,
            )
            def done():
                if ok:
                    self._set_ai_status(f"智能跳剪完成: {os.path.basename(out_p)}", SUCCESS, 100.0)
                    self.show_toast("智能跳剪完成，已自动定位成品文件", "success")
                    open_in_explorer(out_p)
                else:
                    self._set_ai_status(f"跳剪失败: {out_p}", DANGER, 0.0)
                    self.show_toast(f"跳剪失败: {out_p}", "error")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_reframe_vertical(self):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target):
            self.show_toast("9:16 竖屏重构请选择本地视频文件", "warn")
            return
        choice = self.combo_reframe_mode.get()
        mode = "blur_pad" if "模糊" in choice else ("center" if "居中" in choice else "smart_track")
        self._ai_cancel_event.clear()
        self._set_ai_status(f"正在启动 9:16 竖屏重构 ({choice})...", INFO, 5.0)

        def worker():
            ok, out_p = reframe_to_vertical(
                target, mode=mode, hw_encoder=self.cfg.get("hw_encoder", "auto"),
                progress_callback=lambda p, m: self._set_ai_status(m, INFO, p),
                cancel_event=self._ai_cancel_event,
            )
            def done():
                if ok:
                    self._set_ai_status(f"9:16 竖屏成片就绪: {os.path.basename(out_p)}", SUCCESS, 100.0)
                    self.show_toast("9:16 竖屏短视频已生成", "success")
                    open_in_explorer(out_p)
                else:
                    self._set_ai_status(f"竖屏转换失败: {out_p}", DANGER, 0.0)
                    self.show_toast(f"竖屏转换失败: {out_p}", "error")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_export_to_jianying(self):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target):
            self.show_toast("导出剪映工程请选择本地视频文件", "warn")
            return
        if self.current_transcript:
            keep_segs = [(max(0.0, s.start - 0.08), s.end + 0.14) for s in self.current_transcript]
            subs = [s.to_dict() for s in self.current_transcript]
        else:
            dur = probe_media_duration(target) or 60.0
            keep_segs = [(0.0, dur)]
            subs = None

        proj_name = self.entry_jy_name.get().strip() or None
        vo_path = self._last_voiceover_mp3 if (self._last_voiceover_mp3 and os.path.exists(self._last_voiceover_mp3)) else None
        ok, msg = export_to_jianying_project(target, keep_segs, subtitles=subs, project_name=proj_name, voiceover_path=vo_path)
        if ok:
            self._set_ai_status(msg, SUCCESS, 100.0)
            self.show_toast(msg, "success", duration_ms=4500)
            jy_exe = os.path.expandvars(r"%LOCALAPPDATA%\JianyingPro\Apps\JianyingPro.exe")
            if os.path.exists(jy_exe):
                try:
                    subprocess.Popen([jy_exe])
                except Exception:
                    pass
        else:
            self._set_ai_status(msg, DANGER, 0.0)
            self.show_toast(msg, "error")

    def _get_selected_sub_style(self) -> str:
        c = self.combo_sub_style.get()
        if "卡拉OK" in c:
            return "karaoke"
        if "大花字" in c:
            return "hot_title"
        if "双语" in c:
            return "bilingual"
        return "capsule"

    def action_translate_bilingual(self):
        if not self.current_transcript:
            self.show_toast("请先提取语音台词再执行双语翻译", "warn")
            return
        self._set_ai_status("正在调用大模型生成地道中英双语字幕...", INFO, 15.0)

        def worker():
            ok, msg = self.ai_engine.translate_transcript_to_bilingual(
                self.current_transcript,
                target_lang="English",
                api_key=self.cfg.get("llm_api_key") or None,
                api_base=self.cfg.get("llm_api_base") or None,
                model=self.cfg.get("llm_model") or None,
                provider=self.cfg.get("llm_provider") or "auto",
                progress_callback=lambda m: self._set_ai_status(m, INFO, 55.0),
            )
            def done():
                if ok:
                    self.render_transcript_list()
                    self.combo_sub_style.set("中英双语精致排版字幕")
                    self._set_ai_status(msg, SUCCESS, 100.0)
                    self.show_toast(msg, "success")
                else:
                    self._set_ai_status(msg, DANGER, 0.0)
                    self.show_toast(msg, "error")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_burn_full_subtitles(self):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target) or not self.current_transcript:
            self.show_toast("请先选择本地视频并提取台词", "warn")
            return
        style = self._get_selected_sub_style()
        st_raw = self.entry_burn_start.get().strip()
        et_raw = self.entry_burn_end.get().strip()
        st = float(st_raw) if st_raw else None
        et = float(et_raw) if et_raw else None

        self._ai_cancel_event.clear()
        self._set_ai_status("正在启动剪映级花字字幕 GPU/极速压制...", ACCENT, 5.0)

        def worker():
            ok, res = burn_viral_subtitles(
                target, [s.to_dict() for s in self.current_transcript],
                start_sec=st, end_sec=et, style=style,
                hw_encoder=self.cfg.get("hw_encoder", "auto"),
                progress_callback=lambda p, m: self._set_ai_status(m, ACCENT, p),
                cancel_event=self._ai_cancel_event,
            )
            def done():
                if ok:
                    self._set_ai_status(f"花字字幕成品就绪: {os.path.basename(res)}", SUCCESS, 100.0)
                    self.show_toast("花字字幕烧录完成", "success")
                    open_in_explorer(res)
                else:
                    self._set_ai_status(f"压制失败: {res}", DANGER, 0.0)
                    self.show_toast(f"压制失败: {res}", "error")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_generate_voiceover(self):
        text = self.txt_vo_script.get("1.0", "end").strip()
        if not text:
            self.show_toast("请先输入解说旁白文案", "warn")
            return
        voice = self.combo_vo_voice.get()
        rate = self.combo_vo_rate.get()
        self._set_ai_status("正在合成微软 Edge Neural 拟真配音...", ACCENT, 35.0)

        def worker():
            ok, path_or_err, dur = generate_voiceover_mp3(text, voice_name=voice, rate=rate)
            def done():
                if ok:
                    self._last_voiceover_mp3 = path_or_err
                    self.lbl_vo_file.configure(text=f"已生成: {os.path.basename(path_or_err)} (时长 {dur}s)", text_color=SUCCESS)
                    self._set_ai_status(f"配音生成完成 ({dur}s)，已自动播放试听", SUCCESS, 100.0)
                    self.show_toast("AI 神经配音已生成，正在打开试听", "success")
                    open_file_default(path_or_err)
                else:
                    self._set_ai_status(f"配音合成失败: {path_or_err}", DANGER, 0.0)
                    self.show_toast(f"配音合成失败: {path_or_err}", "error")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_mix_voiceover_video(self):
        target = self.entry_ai_url.get().strip()
        if not os.path.exists(target):
            self.show_toast("请先在上方选择本地视频素材", "warn")
            return
        if not self._last_voiceover_mp3 or not os.path.exists(self._last_voiceover_mp3):
            self.show_toast("请先点击「生成并试听配音 MP3」生成旁白音频", "warn")
            return
        try:
            start_s = float(self.entry_vo_start.get().strip() or "0.0")
        except ValueError:
            start_s = 0.0
        replace_orig = bool(self.chk_vo_replace.get())
        self._ai_cancel_event.clear()
        self._set_ai_status("正在执行视频轨零损直通 + 原声自动闪避混音...", SUCCESS, 10.0)

        def worker():
            ok, res = mix_voiceover_with_video(
                target, self._last_voiceover_mp3, start_sec=start_s,
                replace_orig_audio=replace_orig,
                progress_callback=lambda p, m: self._set_ai_status(m, SUCCESS, p),
                cancel_event=self._ai_cancel_event,
            )
            def done():
                if ok:
                    self._set_ai_status(f"AI 配音混音成品完成: {os.path.basename(res)}", SUCCESS, 100.0)
                    self.show_toast("配音视频合成完成", "success")
                    open_in_explorer(res)
                else:
                    self._set_ai_status(f"混音失败: {res}", DANGER, 0.0)
                    self.show_toast(f"混音失败: {res}", "error")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    # =========================================================================
    # Tab 4: 创作者后期交付与转码工厂（带实时 FFmpeg 进度条）
    # =========================================================================

    def setup_factory_view(self):
        parent = self.tabs_frames["factory"]
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)

        scroll = ctk.CTkScrollableFrame(parent, fg_color="transparent")
        scroll.grid(row=0, column=0, sticky="nsew")
        scroll.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkLabel(
            scroll, text="创作者后期交付与 GPU 转码工厂",
            font=ctk.CTkFont(family=FONT_UI, size=22, weight="bold"), text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))

        # 公共素材选择器与实时渲染进度条
        shared = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        shared.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        shared.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(shared, text="待处理素材:", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=TEXT_SECONDARY).grid(row=0, column=0, padx=(14, 8), pady=(12, 6))
        self.entry_factory_file = ctk.CTkEntry(
            shared, placeholder_text="选择或直接拖拽本地音视频文件到窗口...", height=36,
            fg_color=BG_INPUT, border_color=BORDER_STRONG,
        )
        self.entry_factory_file.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=(12, 6))
        ctk.CTkButton(shared, text="浏览文件", width=84, height=36, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, command=lambda: self._pick_file_into(self.entry_factory_file)).grid(row=0, column=2, padx=(0, 14), pady=(12, 6))

        prog_row = ctk.CTkFrame(shared, fg_color="transparent")
        prog_row.grid(row=1, column=0, columnspan=3, sticky="ew", padx=14, pady=(2, 12))
        prog_row.grid_columnconfigure(1, weight=1)

        self.lbl_factory_state = ctk.CTkLabel(prog_row, text="就绪 · 已自动接入本机最佳硬件编码器", font=ctk.CTkFont(family=FONT_UI, size=11), text_color=TEXT_SECONDARY)
        self.lbl_factory_state.grid(row=0, column=0, padx=(0, 12))
        self.factory_pbar = ctk.CTkProgressBar(prog_row, height=8, fg_color=BORDER_SUBTLE, progress_color=SUCCESS)
        self.factory_pbar.set(0)
        self.factory_pbar.grid(row=0, column=1, sticky="ew", padx=(0, 10))
        ctk.CTkButton(
            prog_row, text="取消渲染", width=72, height=24, fg_color=DANGER_BG, hover_color=DANGER_HOVER,
            text_color=DANGER, font=ctk.CTkFont(size=11, weight="bold"),
            command=lambda: (self._factory_cancel_event.set(), self.show_toast("已中止后期渲染任务", "warn")),
        ).grid(row=0, column=2)

        # 卡 1: 社交平台精准压制
        c1 = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        c1.grid(row=2, column=0, sticky="nsew", padx=(0, 7), pady=(0, 14))
        ctk.CTkLabel(c1, text="社交平台精准体积压制", font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold")).pack(anchor="w", padx=16, pady=(14, 4))
        ctk.CTkLabel(c1, text="智能码率约束 + 分辨率自适应，微信/Discord 秒发不超限", font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY).pack(anchor="w", padx=16, pady=(0, 12))

        r1 = ctk.CTkFrame(c1, fg_color="transparent")
        r1.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(r1, text="目标体积:", font=ctk.CTkFont(size=12)).pack(side="left", padx=(0, 8))
        self.combo_target_mb = ctk.CTkComboBox(r1, values=["24 MB (微信直发)", "10 MB (Discord)", "50 MB (高清群分享)", "100 MB (高质量压缩)"], width=180, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.combo_target_mb.set("24 MB (微信直发)")
        self.combo_target_mb.pack(side="left")

        ctk.CTkButton(c1, text="开始 GPU/极速精准压制", height=36, fg_color=SUCCESS_BTN, hover_color=SUCCESS_HOVER, font=ctk.CTkFont(size=12, weight="bold"), command=self.action_compress_wechat).pack(fill="x", padx=16, pady=(0, 16))

        # 卡 2: 高保真 GIF / WebP 动图工坊
        c2 = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        c2.grid(row=2, column=1, sticky="nsew", padx=(7, 0), pady=(0, 14))
        ctk.CTkLabel(c2, text="高保真 GIF / WebP 动图工坊", font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold")).pack(anchor="w", padx=16, pady=(14, 4))
        ctk.CTkLabel(c2, text="单趟 Palette 调色板消除色块噪点，支持现代 WebP 动图", font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY).pack(anchor="w", padx=16, pady=(0, 10))

        r2 = ctk.CTkFrame(c2, fg_color="transparent")
        r2.pack(fill="x", padx=16, pady=(0, 10))
        ctk.CTkLabel(r2, text="起点(s):").pack(side="left")
        self.entry_gif_start = ctk.CTkEntry(r2, width=54, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_gif_start.insert(0, "0")
        self.entry_gif_start.pack(side="left", padx=(4, 8))
        ctk.CTkLabel(r2, text="时长(s):").pack(side="left")
        self.entry_gif_dur = ctk.CTkEntry(r2, width=54, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_gif_dur.insert(0, "5")
        self.entry_gif_dur.pack(side="left", padx=(4, 8))
        self.combo_gif_fmt = ctk.CTkComboBox(r2, values=["GIF 动图 (15fps)", "WebP 动图 (体积更小)"], width=150, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.combo_gif_fmt.set("GIF 动图 (15fps)")
        self.combo_gif_fmt.pack(side="left")

        ctk.CTkButton(c2, text="导出高画质动图", height=36, fg_color=ACCENT, hover_color=ACCENT_HOVER, font=ctk.CTkFont(size=12, weight="bold"), command=self.action_export_gif).pack(fill="x", padx=16, pady=(0, 16))

        # 卡 3: 全能格式转换与广播级响度标准化
        c3 = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        c3.grid(row=3, column=0, sticky="nsew", padx=(0, 7), pady=(0, 14))
        ctk.CTkLabel(c3, text="全能转码与音频响度标准化", font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold")).pack(anchor="w", padx=16, pady=(14, 4))
        ctk.CTkLabel(c3, text="H.264 / HEVC 体积减半 / 320k MP3 / FLAC 无损 / EBU R128 响度平衡", font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY).pack(anchor="w", padx=16, pady=(0, 10))

        self._transcode_presets = {
            "通用兼容 MP4 (H.264 + AAC)": "mp4_h264",
            "高压缩 HEVC MP4 (H.265 省空间)": "mp4_hevc",
            "音频响度标准化 (-16 LUFS 零画质损失)": "loudnorm",
            "提取 320kbps 极品 MP3": "mp3_320",
            "提取无损母带 FLAC": "flac",
            "提取无损 PCM WAV": "wav",
            "提取高保真 Opus": "opus",
        }
        self.combo_transcode = ctk.CTkComboBox(c3, values=list(self._transcode_presets.keys()), state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.combo_transcode.set("通用兼容 MP4 (H.264 + AAC)")
        self.combo_transcode.pack(fill="x", padx=16, pady=(0, 10))

        ctk.CTkButton(c3, text="执行转码 / 音频提取", height=36, fg_color=INFO_BTN, hover_color=INFO_HOVER, font=ctk.CTkFont(size=12, weight="bold"), command=self.action_run_transcode).pack(fill="x", padx=16, pady=(0, 16))

        # 卡 4: 无损封面高清截帧
        c4 = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        c4.grid(row=3, column=1, sticky="nsew", padx=(7, 0), pady=(0, 14))
        ctk.CTkLabel(c4, text="高清无损封面截帧", font=ctk.CTkFont(family=FONT_UI, size=15, weight="bold")).pack(anchor="w", padx=16, pady=(14, 4))
        ctk.CTkLabel(c4, text="精准定位任意秒数导出无损 PNG 原图，用于封面制作", font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY).pack(anchor="w", padx=16, pady=(0, 10))

        r4 = ctk.CTkFrame(c4, fg_color="transparent")
        r4.pack(fill="x", padx=16, pady=(0, 10))
        ctk.CTkLabel(r4, text="截帧时间点 (秒):").pack(side="left", padx=(0, 8))
        self.entry_frame_ts = ctk.CTkEntry(r4, width=90, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_frame_ts.insert(0, "5.0")
        self.entry_frame_ts.pack(side="left")

        ctk.CTkButton(c4, text="导出无损 PNG 封面", height=36, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=12, weight="bold"), command=self.action_extract_frame).pack(fill="x", padx=16, pady=(0, 16))

    def _pick_file_into(self, entry_widget):
        from tkinter import filedialog
        p = filedialog.askopenfilename(initialdir=self.cfg.get("output_dir", DEFAULT_OUT_DIR), filetypes=[("音视频文件", "*.mp4;*.mkv;*.webm;*.mov;*.mp3;*.m4a;*.wav;*.flac"), ("所有文件", "*.*")])
        if p:
            entry_widget.delete(0, "end")
            entry_widget.insert(0, p)

    def _run_factory_job(self, label: str, fn):
        if self._factory_busy:
            self.show_toast("当前已有后期任务正在运行，请等待或点击取消", "warn")
            return
        f = self.entry_factory_file.get().strip()
        if not os.path.exists(f):
            self.show_toast("请先选择有效的本地素材文件", "warn")
            return
        self._factory_busy = True
        self._factory_cancel_event.clear()
        self.lbl_factory_state.configure(text=f"正在执行: {label}...", text_color=ACCENT)
        self.factory_pbar.set(0.05)

        def on_prog(pct, text):
            self.ui_call(lambda: (self.lbl_factory_state.configure(text=f"{label} · {text}", text_color=ACCENT), self.factory_pbar.set(max(0.0, min(1.0, pct / 100.0)))))

        def worker():
            try:
                ok, out_p = fn(f, on_prog)
            finally:
                self._factory_busy = False

            def done():
                if ok:
                    self.factory_pbar.set(1.0)
                    self.lbl_factory_state.configure(text=f"完成: {os.path.basename(str(out_p))}", text_color=SUCCESS)
                    self.show_toast(f"{label}完成！", "success")
                    open_in_explorer(str(out_p))
                else:
                    self.factory_pbar.set(0.0)
                    self.lbl_factory_state.configure(text=f"失败: {out_p}", text_color=DANGER)
                    self.show_toast(f"{label}失败: {out_p}", "error")
            self.ui_call(done)

        threading.Thread(target=worker, daemon=True).start()

    def action_compress_wechat(self):
        mb = float(re.search(r"(\d+)", self.combo_target_mb.get()).group(1))
        hw = self.cfg.get("hw_encoder", "auto")
        self._run_factory_job(
            f"{int(mb)}MB 精准压制",
            lambda f, cb: compress_for_wechat(f, target_mb=mb, hw_encoder=hw, progress_callback=cb, cancel_event=self._factory_cancel_event),
        )

    def action_export_gif(self):
        try:
            st = float(self.entry_gif_start.get().strip() or "0")
            dur = float(self.entry_gif_dur.get().strip() or "5")
        except ValueError:
            self.show_toast("请输入有效的数字秒数", "warn")
            return
        fmt = "webp" if "WebP" in self.combo_gif_fmt.get() else "gif"
        self._run_factory_job(
            f"导出 {fmt.upper()} 动图",
            lambda f, cb: convert_to_high_quality_gif(f, start_sec=st, duration_sec=dur, fmt=fmt, progress_callback=cb, cancel_event=self._factory_cancel_event),
        )

    def action_run_transcode(self):
        preset = self._transcode_presets.get(self.combo_transcode.get(), "mp4_h264")
        hw = self.cfg.get("hw_encoder", "auto")
        self._run_factory_job(
            self.combo_transcode.get(),
            lambda f, cb: transcode_media(f, target_preset=preset, hw_encoder=hw, progress_callback=cb, cancel_event=self._factory_cancel_event),
        )

    def action_extract_frame(self):
        f = self.entry_factory_file.get().strip()
        if not os.path.exists(f):
            self.show_toast("请先选择视频文件", "warn")
            return
        try:
            ts = float(self.entry_frame_ts.get().strip() or "5.0")
        except ValueError:
            ts = 5.0
        ok, out_p = extract_video_frame(f, timestamp_sec=ts)
        if ok:
            self.show_toast(f"无损封面已保存: {os.path.basename(out_p)}", "success")
            open_in_explorer(out_p)
        else:
            self.show_toast("截帧失败，请检查视频与时间点", "error")

    # =========================================================================
    # Tab 5: 可滚动全功能偏好设置与系统诊断中心
    # =========================================================================

    def setup_settings_view(self):
        parent = self.tabs_frames["settings"]
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        head = ctk.CTkFrame(parent, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(head, text="工作站偏好配置与系统诊断", font=ctk.CTkFont(family=FONT_UI, size=22, weight="bold"), text_color=TEXT_PRIMARY).pack(side="left")

        ctk.CTkButton(
            head, text="保存全部配置", width=132, height=36, corner_radius=8,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(family=FONT_UI, size=13, weight="bold"), command=self.save_settings,
        ).pack(side="right")

        self.lbl_settings_saved = ctk.CTkLabel(head, text="", font=ctk.CTkFont(family=FONT_UI, size=12, weight="bold"), text_color=SUCCESS)
        self.lbl_settings_saved.pack(side="right", padx=14)

        scroll = ctk.CTkScrollableFrame(parent, fg_color="transparent")
        scroll.grid(row=1, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)

        # 分组 1: 下载与交互
        s1 = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        s1.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        s1.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(s1, text="下载引擎与桌面交互", font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), text_color=ACCENT).grid(row=0, column=0, columnspan=2, sticky="w", padx=18, pady=(14, 8))

        ctk.CTkLabel(s1, text="默认下载目录").grid(row=1, column=0, sticky="w", padx=18, pady=6)
        p_row = ctk.CTkFrame(s1, fg_color="transparent")
        p_row.grid(row=1, column=1, sticky="ew", padx=18, pady=6)
        p_row.grid_columnconfigure(0, weight=1)
        self.entry_out_path = ctk.CTkEntry(p_row, height=34, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_out_path.insert(0, self.cfg["output_dir"])
        self.entry_out_path.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkButton(p_row, text="浏览...", width=74, height=34, fg_color=BG_SUBCARD, command=self.browse_dir).grid(row=0, column=1)

        ctk.CTkLabel(s1, text="同时下载任务数").grid(row=2, column=0, sticky="w", padx=18, pady=6)
        dl_r = ctk.CTkFrame(s1, fg_color="transparent")
        dl_r.grid(row=2, column=1, sticky="ew", padx=18, pady=6)
        dl_r.grid_columnconfigure(0, weight=1)
        self.slider_dl_tasks = ctk.CTkSlider(dl_r, from_=1, to=6, number_of_steps=5, command=lambda v: self.lbl_dl_tasks_val.configure(text=f"{int(v)} 个并发任务"))
        self.slider_dl_tasks.set(self.cfg.get("max_concurrent_downloads", 3))
        self.slider_dl_tasks.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.lbl_dl_tasks_val = ctk.CTkLabel(dl_r, text=f"{self.cfg.get('max_concurrent_downloads', 3)} 个并发任务", width=95)
        self.lbl_dl_tasks_val.grid(row=0, column=1)

        ctk.CTkLabel(s1, text="10MB 分块并发数").grid(row=3, column=0, sticky="w", padx=18, pady=6)
        th_r = ctk.CTkFrame(s1, fg_color="transparent")
        th_r.grid(row=3, column=1, sticky="ew", padx=18, pady=6)
        th_r.grid_columnconfigure(0, weight=1)
        self.slider_threads = ctk.CTkSlider(th_r, from_=1, to=16, number_of_steps=15, command=lambda v: self.lbl_thread_val.configure(text=f"{int(v)} 分片线程"))
        self.slider_threads.set(self.cfg.get("concurrent_fragments", 8))
        self.slider_threads.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.lbl_thread_val = ctk.CTkLabel(th_r, text=f"{self.cfg.get('concurrent_fragments', 8)} 分片线程", width=95)
        self.lbl_thread_val.grid(row=0, column=1)

        ctk.CTkLabel(s1, text="带宽限速 / SponsorBlock").grid(row=4, column=0, sticky="w", padx=18, pady=6)
        lim_r = ctk.CTkFrame(s1, fg_color="transparent")
        lim_r.grid(row=4, column=1, sticky="ew", padx=18, pady=6)
        self.entry_rate_limit = ctk.CTkEntry(lim_r, placeholder_text="限速如 10M (留空不限)", width=180, height=32, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_rate_limit.insert(0, self.cfg.get("rate_limit", ""))
        self.entry_rate_limit.pack(side="left", padx=(0, 12))
        self.combo_cfg_sb = ctk.CTkComboBox(lim_r, values=["关闭 SponsorBlock", "标记广告章节 (mark)", "自动移除赞助广告 (remove)"], width=210, height=32, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        sb_init = {"off": "关闭 SponsorBlock", "mark": "标记广告章节 (mark)", "remove": "自动移除赞助广告 (remove)"}.get(self.cfg.get("sponsorblock_mode", "off"), "关闭 SponsorBlock")
        self.combo_cfg_sb.set(sb_init)
        self.combo_cfg_sb.pack(side="left")

        sw_box = ctk.CTkFrame(s1, fg_color="transparent")
        sw_box.grid(row=5, column=0, columnspan=2, sticky="ew", padx=18, pady=(8, 14))
        self.var_embed_subs = ctk.BooleanVar(value=bool(self.cfg.get("embed_subs", True)))
        self.var_embed_thumb = ctk.BooleanVar(value=bool(self.cfg.get("embed_thumbnail", True)))
        self.var_embed_ch = ctk.BooleanVar(value=bool(self.cfg.get("embed_chapters", True)))
        self.var_clip_watch = ctk.BooleanVar(value=bool(self.cfg.get("clipboard_auto_detect", True)))
        self.var_notify = ctk.BooleanVar(value=bool(self.cfg.get("enable_notifications", True)))
        self.var_tray = ctk.BooleanVar(value=bool(self.cfg.get("minimize_to_tray", True)))

        for txt, var in (
            ("自动内嵌字幕", self.var_embed_subs),
            ("内嵌高清封面", self.var_embed_thumb),
            ("内嵌视频章节", self.var_embed_ch),
            ("剪贴板自动捕获", self.var_clip_watch),
            ("系统完成通知", self.var_notify),
            ("关闭最小化到托盘", self.var_tray),
        ):
            ctk.CTkCheckBox(sw_box, text=txt, variable=var, font=ctk.CTkFont(family=FONT_UI, size=11), checkbox_width=18, checkbox_height=18).pack(side="left", padx=(0, 14))

        # 分组 2: 代理、Cookie 认证与反风控
        s2 = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        s2.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        s2.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(s2, text="网络代理、浏览器 Cookie 认证与防风控", font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), text_color=INFO).grid(row=0, column=0, columnspan=2, sticky="w", padx=18, pady=(14, 8))

        ctk.CTkLabel(s2, text="自定义代理服务器").grid(row=1, column=0, sticky="w", padx=18, pady=6)
        self.entry_proxy = ctk.CTkEntry(s2, placeholder_text="例如 http://127.0.0.1:7890 (留空走系统代理/TUN)", height=34, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_proxy.insert(0, self.cfg.get("custom_proxy", ""))
        self.entry_proxy.grid(row=1, column=1, sticky="ew", padx=18, pady=6)

        ctk.CTkLabel(s2, text="浏览器 Cookie 来源").grid(row=2, column=0, sticky="w", padx=18, pady=6)
        ck_row = ctk.CTkFrame(s2, fg_color="transparent")
        ck_row.grid(row=2, column=1, sticky="ew", padx=18, pady=6)
        self._cookie_label_map = {
            "不使用 Cookie (默认)": "none",
            "自动探测 (优先 cookies.txt)": "auto",
            "Microsoft Edge": "edge",
            "Google Chrome": "chrome",
            "Mozilla Firefox": "firefox",
            "指定 Netscape cookies.txt 文件": "cookies_file",
        }
        self._cookie_rev_map = {v: k for k, v in self._cookie_label_map.items()}
        self.combo_cookie_src = ctk.CTkComboBox(ck_row, values=list(self._cookie_label_map.keys()), width=230, height=32, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.combo_cookie_src.set(self._cookie_rev_map.get(self.cfg.get("cookie_source", "none"), "不使用 Cookie (默认)"))
        self.combo_cookie_src.pack(side="left", padx=(0, 8))
        ctk.CTkButton(ck_row, text="检测 Cookie 状态", width=116, height=32, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11), command=self.action_test_cookies).pack(side="left", padx=(0, 8))
        self.lbl_cookie_diag = ctk.CTkLabel(ck_row, text="", font=ctk.CTkFont(size=11), text_color=TEXT_MUTED)
        self.lbl_cookie_diag.pack(side="left")

        ctk.CTkLabel(s2, text="cookies.txt 路径").grid(row=3, column=0, sticky="w", padx=18, pady=6)
        ckf_row = ctk.CTkFrame(s2, fg_color="transparent")
        ckf_row.grid(row=3, column=1, sticky="ew", padx=18, pady=6)
        ckf_row.grid_columnconfigure(0, weight=1)
        self.entry_cookie_file = ctk.CTkEntry(ckf_row, placeholder_text="可选：导出的 Netscape 格式 cookies.txt（解锁 B站 4K / YouTube 会员）", height=32, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_cookie_file.insert(0, self.cfg.get("cookie_file", ""))
        self.entry_cookie_file.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkButton(ckf_row, text="选择文件", width=76, height=32, fg_color=BG_SUBCARD, command=self._browse_cookie_file).grid(row=0, column=1)

        ctk.CTkLabel(s2, text="YouTube PO Token").grid(row=4, column=0, sticky="w", padx=18, pady=(6, 14))
        self.entry_pot_token = ctk.CTkEntry(s2, placeholder_text="可选：高防风控 PoToken 签名 (默认自动复用 .cache_signature)", height=34, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_pot_token.insert(0, self.cfg.get("youtube_po_token", ""))
        self.entry_pot_token.grid(row=4, column=1, sticky="ew", padx=18, pady=(6, 14))

        # 分组 3: GPU 硬件加速与 AI 大脑
        s3 = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        s3.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        s3.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(s3, text="GPU 硬件加速与 AI 大脑配置", font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), text_color=SUCCESS).grid(row=0, column=0, columnspan=2, sticky="w", padx=18, pady=(14, 8))

        ctk.CTkLabel(s3, text="视频硬件编码器").grid(row=1, column=0, sticky="w", padx=18, pady=6)
        hw_r = ctk.CTkFrame(s3, fg_color="transparent")
        hw_r.grid(row=1, column=1, sticky="ew", padx=18, pady=6)
        self._hw_label_map = {
            "自动探测最佳 GPU (推荐)": "auto",
            "AMD AMF (RX 显卡硬件加速)": "amf",
            "NVIDIA NVENC 硬件加速": "nvenc",
            "Intel QSV 核显加速": "qsv",
            "纯 CPU libx264 编码": "cpu",
        }
        self._hw_rev_map = {v: k for k, v in self._hw_label_map.items()}
        self.combo_hw_enc = ctk.CTkComboBox(hw_r, values=list(self._hw_label_map.keys()), width=230, height=32, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.combo_hw_enc.set(self._hw_rev_map.get(self.cfg.get("hw_encoder", "auto"), "自动探测最佳 GPU (推荐)"))
        self.combo_hw_enc.pack(side="left", padx=(0, 10))
        self.lbl_hw_diag = ctk.CTkLabel(hw_r, text="探测中...", font=ctk.CTkFont(size=11), text_color=INFO)
        self.lbl_hw_diag.pack(side="left")

        ctk.CTkLabel(s3, text="Whisper 模型 / 语言 / 上限").grid(row=2, column=0, sticky="w", padx=18, pady=6)
        wh_r = ctk.CTkFrame(s3, fg_color="transparent")
        wh_r.grid(row=2, column=1, sticky="ew", padx=18, pady=6)
        self.combo_whisper_model = ctk.CTkComboBox(wh_r, values=["tiny", "base", "small", "medium"], width=110, height=32, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.combo_whisper_model.set(self.cfg.get("whisper_model", "base"))
        self.combo_whisper_model.pack(side="left", padx=(0, 8))

        self.combo_whisper_lang = ctk.CTkComboBox(wh_r, values=["auto", "zh", "en", "ja"], width=90, height=32, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.combo_whisper_lang.set(self.cfg.get("whisper_language", "auto"))
        self.combo_whisper_lang.pack(side="left", padx=(0, 8))

        self.combo_transcribe_limit = ctk.CTkComboBox(wh_r, values=["10 分钟", "30 分钟", "60 分钟", "120 分钟"], width=110, height=32, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        lim_map = {600: "10 分钟", 1800: "30 分钟", 3600: "60 分钟", 7200: "120 分钟"}
        self.combo_transcribe_limit.set(lim_map.get(int(self.cfg.get("transcribe_limit_sec", 1800) or 1800), "30 分钟"))
        self.combo_transcribe_limit.pack(side="left")

        ctk.CTkLabel(s3, text="LLM 协议提供商").grid(row=3, column=0, sticky="w", padx=18, pady=6)
        self.combo_llm_provider = ctk.CTkComboBox(
            s3, values=["OpenAI 兼容协议 (DeepSeek / 代理 / Qwen / 统一网关)", "Google Gemini 官方 REST 签名模式"],
            height=32, state="readonly", fg_color=BG_INPUT, border_color=BORDER_STRONG, command=self.on_provider_change,
        )
        cur_prov = (self.cfg.get("llm_provider") or "openai").lower()
        self.combo_llm_provider.set("Google Gemini 官方 REST 签名模式" if cur_prov in ("google", "google_native") else "OpenAI 兼容协议 (DeepSeek / 代理 / Qwen / 统一网关)")
        self.combo_llm_provider.grid(row=3, column=1, sticky="ew", padx=18, pady=6)

        ctk.CTkLabel(s3, text="LLM API Key").grid(row=4, column=0, sticky="w", padx=18, pady=6)
        self.entry_llm_key = ctk.CTkEntry(s3, placeholder_text="留空自动读取系统环境变量 LLM_API_KEY / GEMINI_API_KEY", height=34, show="*", fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_llm_key.insert(0, self.cfg.get("llm_api_key", ""))
        self.entry_llm_key.grid(row=4, column=1, sticky="ew", padx=18, pady=6)

        ctk.CTkLabel(s3, text="API Base URL").grid(row=5, column=0, sticky="w", padx=18, pady=6)
        self.entry_llm_base = ctk.CTkEntry(s3, placeholder_text="留空读取环境变量 LLM_API_BASE", height=34, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_llm_base.insert(0, self.cfg.get("llm_api_base", ""))
        self.entry_llm_base.grid(row=5, column=1, sticky="ew", padx=18, pady=6)

        ctk.CTkLabel(s3, text="模型名称 & 连通测试").grid(row=6, column=0, sticky="w", padx=18, pady=(6, 14))
        mod_r = ctk.CTkFrame(s3, fg_color="transparent")
        mod_r.grid(row=6, column=1, sticky="ew", padx=18, pady=(6, 14))
        mod_r.grid_columnconfigure(0, weight=1)
        self.entry_llm_model = ctk.CTkEntry(mod_r, placeholder_text="留空读取环境变量 LLM_MODEL", height=34, fg_color=BG_INPUT, border_color=BORDER_STRONG)
        self.entry_llm_model.insert(0, self.cfg.get("llm_model", ""))
        self.entry_llm_model.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkButton(mod_r, text="测试 LLM 连通性", width=124, height=34, fg_color=INFO_BTN, hover_color=INFO_HOVER, font=ctk.CTkFont(size=11, weight="bold"), command=self.action_test_llm).grid(row=0, column=1)

        # 分组 4: 内核维护与缓存管理
        s4 = ctk.CTkFrame(scroll, fg_color=BG_CARD, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        s4.grid(row=3, column=0, sticky="ew", pady=(0, 14))
        s4.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(s4, text="核心内核维护与缓存清理", font=ctk.CTkFont(family=FONT_UI, size=14, weight="bold"), text_color=TEXT_PRIMARY).grid(row=0, column=0, columnspan=2, sticky="w", padx=18, pady=(14, 8))

        ctk.CTkLabel(s4, text="下载核心 (yt-dlp)").grid(row=1, column=0, sticky="w", padx=18, pady=6)
        u_row = ctk.CTkFrame(s4, fg_color="transparent")
        u_row.grid(row=1, column=1, sticky="ew", padx=18, pady=6)
        ctk.CTkButton(u_row, text="一键升级 yt-dlp", width=124, height=32, fg_color=BG_SUBCARD, hover_color=BORDER_STRONG, font=ctk.CTkFont(size=11, weight="bold"), command=self.action_update_ytdlp).pack(side="left", padx=(0, 10))
        self.lbl_ytdlp_ver = ctk.CTkLabel(u_row, text="版本检测中...", font=ctk.CTkFont(family=FONT_MONO, size=11), text_color=TEXT_SECONDARY)
        self.lbl_ytdlp_ver.pack(side="left")

        ctk.CTkLabel(s4, text="临时视听缓存 (.ai_cache)").grid(row=2, column=0, sticky="w", padx=18, pady=(6, 14))
        c_row = ctk.CTkFrame(s4, fg_color="transparent")
        c_row.grid(row=2, column=1, sticky="ew", padx=18, pady=(6, 14))
        ctk.CTkButton(c_row, text="清理临时视频/语音缓存", width=155, height=32, fg_color=DANGER_BG, hover_color=DANGER_HOVER, text_color=DANGER, font=ctk.CTkFont(size=11, weight="bold"), command=self.action_clean_temp_cache).pack(side="left", padx=(0, 10))
        self.lbl_cache_size = ctk.CTkLabel(c_row, text=self._calc_temp_cache_label(), font=ctk.CTkFont(family=FONT_MONO, size=11), text_color=TEXT_SECONDARY)
        self.lbl_cache_size.pack(side="left")

    def on_provider_change(self, choice: str):
        if "Google" in choice:
            if not self.entry_llm_base.get().strip():
                self.entry_llm_base.insert(0, "https://generativelanguage.googleapis.com")
            if not self.entry_llm_model.get().strip():
                self.entry_llm_model.insert(0, "gemini-2.0-flash")

    def browse_dir(self):
        from tkinter import filedialog
        p = filedialog.askdirectory(initialdir=self.cfg["output_dir"])
        if p:
            self.entry_out_path.delete(0, "end")
            self.entry_out_path.insert(0, p)

    def _browse_cookie_file(self):
        from tkinter import filedialog
        p = filedialog.askopenfilename(filetypes=[("Netscape Cookie", "*.txt"), ("所有文件", "*.*")])
        if p:
            self.entry_cookie_file.delete(0, "end")
            self.entry_cookie_file.insert(0, p)
            self.combo_cookie_src.set("指定 Netscape cookies.txt 文件")

    def save_settings(self):
        self.cfg["output_dir"] = self.entry_out_path.get().strip() or DEFAULT_OUT_DIR
        os.makedirs(self.cfg["output_dir"], exist_ok=True)
        self.cfg["concurrent_fragments"] = int(self.slider_threads.get())
        self.cfg["max_concurrent_downloads"] = max(1, int(self.slider_dl_tasks.get()))
        self.cfg["rate_limit"] = self.entry_rate_limit.get().strip()
        sb_rev = {"关闭 SponsorBlock": "off", "标记广告章节 (mark)": "mark", "自动移除赞助广告 (remove)": "remove"}
        self.cfg["sponsorblock_mode"] = sb_rev.get(self.combo_cfg_sb.get(), "off")

        self.cfg["embed_subs"] = bool(self.var_embed_subs.get())
        self.cfg["embed_thumbnail"] = bool(self.var_embed_thumb.get())
        self.cfg["embed_chapters"] = bool(self.var_embed_ch.get())
        self.cfg["clipboard_auto_detect"] = bool(self.var_clip_watch.get())
        self.cfg["enable_notifications"] = bool(self.var_notify.get())
        self.cfg["minimize_to_tray"] = bool(self.var_tray.get())

        self.cfg["custom_proxy"] = self.entry_proxy.get().strip()
        self.cfg["cookie_source"] = self._cookie_label_map.get(self.combo_cookie_src.get(), "none")
        self.cfg["cookie_file"] = self.entry_cookie_file.get().strip()
        self.cfg["youtube_po_token"] = self.entry_pot_token.get().strip()

        self.cfg["hw_encoder"] = self._hw_label_map.get(self.combo_hw_enc.get(), "auto")
        self.cfg["whisper_model"] = self.combo_whisper_model.get()
        self.cfg["whisper_language"] = self.combo_whisper_lang.get()
        lim_rev = {"10 分钟": 600, "30 分钟": 1800, "60 分钟": 3600, "120 分钟": 7200}
        self.cfg["transcribe_limit_sec"] = lim_rev.get(self.combo_transcribe_limit.get(), 1800)

        self.cfg["llm_provider"] = "google_native" if "Google" in self.combo_llm_provider.get() else "openai"
        self.cfg["llm_api_key"] = self.entry_llm_key.get().strip()
        self.cfg["llm_api_base"] = self.entry_llm_base.get().strip()
        self.cfg["llm_model"] = self.entry_llm_model.get().strip()

        save_config(self.cfg)
        self.scheduler.config = self.cfg
        self.lbl_settings_saved.configure(text="已保存并即时生效")
        self.after(3000, lambda: self.lbl_settings_saved.configure(text="") if not self._is_closing else None)
        self.show_toast("全局偏好配置已保存并即时生效", "success")

    def action_test_cookies(self):
        self.lbl_cookie_diag.configure(text="检测中...", text_color=WARN)
        temp_cfg = {
            "cookie_source": self._cookie_label_map.get(self.combo_cookie_src.get(), "none"),
            "cookie_file": self.entry_cookie_file.get().strip(),
        }
        def worker():
            ok, msg = get_cookie_status(temp_cfg, force_refresh=True)
            self.ui_call(lambda: (self.lbl_cookie_diag.configure(text=msg[:64], text_color=SUCCESS if ok else DANGER), self.show_toast(msg, "success" if ok else "warn")))
        threading.Thread(target=worker, daemon=True).start()

    def action_test_llm(self):
        self.show_toast("正在测试大模型连通性与响应延迟...", "info")
        key = self.entry_llm_key.get().strip() or None
        base = self.entry_llm_base.get().strip() or None
        model = self.entry_llm_model.get().strip() or None
        prov = "google_native" if "Google" in self.combo_llm_provider.get() else "openai"
        def worker():
            ok, msg = self.ai_engine.test_llm_connection(api_key=key, api_base=base, model=model, provider=prov)
            self.ui_call(lambda: self.show_toast(msg, "success" if ok else "error", duration_ms=4500))
        threading.Thread(target=worker, daemon=True).start()

    def action_update_ytdlp(self):
        self.lbl_ytdlp_ver.configure(text="正在升级 yt-dlp...", text_color=WARN)
        def worker():
            try:
                run_hidden([sys.executable, "-m", "pip", "install", "-U", "yt-dlp", "-q", "--disable-pip-version-check"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=240)
                r = run_hidden([sys.executable, "-m", "yt_dlp", "--version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=15)
                ver = (r.stdout or "").strip() or "未知"
                self.ui_call(lambda: (self.lbl_ytdlp_ver.configure(text=f"已升级至 v{ver}", text_color=SUCCESS), self.show_toast(f"yt-dlp 已更新至 v{ver}", "success")))
            except Exception as e:
                self.ui_call(lambda: self.lbl_ytdlp_ver.configure(text=f"更新失败: {str(e)[:50]}", text_color=DANGER))
        threading.Thread(target=worker, daemon=True).start()

    def _calc_temp_cache_label(self) -> str:
        total = 0
        for sub in ("vision_proxies", "voiceovers"):
            d = os.path.join(CACHE_DIR, sub)
            if os.path.isdir(d):
                for fn in os.listdir(d):
                    fp = os.path.join(d, fn)
                    if os.path.isfile(fp):
                        total += os.path.getsize(fp)
        return f"可清理临时缓存约 {format_bytes(total)} (不删台词记忆与下载历史)"

    def action_clean_temp_cache(self):
        removed = 0
        for sub in ("vision_proxies", "voiceovers"):
            d = os.path.join(CACHE_DIR, sub)
            if os.path.isdir(d):
                for fn in os.listdir(d):
                    fp = os.path.join(d, fn)
                    try:
                        os.remove(fp)
                        removed += 1
                    except Exception:
                        pass
        self.lbl_cache_size.configure(text=self._calc_temp_cache_label())
        self.show_toast(f"已安全清理 {removed} 个临时缓存文件", "success")

    # =========================================================================
    # 后台实时遥测与环境探针
    # =========================================================================

    def _telemetry_tick(self):
        if self._is_closing:
            return
        try:
            st = self.scheduler.get_stats()
            active_total = st["active"] + st["queued"]
            if active_total > 0:
                self.lbl_live_speed.configure(text=f"↓ {st['total_speed_str']} · {st['active']} 运行 / {st['queued']} 排队", text_color=ACCENT)
                self._nav_buttons["tasks"].configure(text=f"  并行队列与历史  ({active_total})")
            else:
                self.lbl_live_speed.configure(text=f"队列空闲 · 历史 {st['total']} 项", text_color=TEXT_SECONDARY)
                self._nav_buttons["tasks"].configure(text=f"  并行队列与历史" + (f"  ({st['total']})" if st["total"] else ""))
            self.lbl_queue_stats.configure(
                text=f"运行 {st['active']} · 排队 {st['queued']} · 暂停 {st['paused']} · 完成 {st['completed']} · 聚合 {st['total_speed_str']}"
            )
        except Exception:
            pass
        self.after(600, self._telemetry_tick)

    def async_check_env(self):
        def _probe_hw():
            hw = detect_hw_encoders()
            def _u():
                hw_txt = f"● {hw['summary']}" if hw["best_h264"] != "libx264" else "○ CPU libx264 编码"
                self.lbl_hw_status.configure(text=hw_txt, text_color=SUCCESS if hw["best_h264"] != "libx264" else TEXT_MUTED)
                self.lbl_hw_diag.configure(text=f"实测可用: {', '.join(hw['h264'] + hw['hevc']) or '仅 CPU libx264'}", text_color=SUCCESS if hw["h264"] else TEXT_MUTED)
            self.ui_call(_u)

        def _probe_ytdlp():
            try:
                r = run_hidden([sys.executable, "-m", "yt_dlp", "--version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=12)
                ytdlp_ver = (r.stdout or "").strip() or "未就绪"
            except Exception:
                ytdlp_ver = "未就绪"
            self.ui_call(lambda: self.lbl_ytdlp_ver.configure(text=f"当前版本: v{ytdlp_ver}"))

        def _probe_net():
            proxy_on = False
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
                    proxy_on = bool(winreg.QueryValueEx(k, "ProxyEnable")[0])
            except Exception:
                pass
            net_ok = False
            try:
                urllib.request.urlopen("https://www.youtube.com/generate_204", timeout=3)
                net_ok = True
            except Exception:
                pass
            def _u():
                if net_ok:
                    p_txt = "系统代理" if proxy_on else "直连/TUN"
                    self.lbl_net_status.configure(text=f"● 媒体链路畅通 ({p_txt})", text_color=SUCCESS)
                else:
                    self.lbl_net_status.configure(text="○ 国际链路受限 (国内可用)", text_color=WARN)
            self.ui_call(_u)

        for fn in (_probe_hw, _probe_ytdlp, _probe_net):
            threading.Thread(target=fn, daemon=True).start()


def _activate_existing_window():
    """若工作站已在后台/托盘运行，重复双击图标时唤醒并前置已有窗口"""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def main():
    _mutex_handle = None
    if sys.platform == "win32":
        try:
            _mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, False, "YouTubeDL_Workstation_SingleInstance")
            if ctypes.windll.kernel32.GetLastError() == 183:
                _activate_existing_window()
                sys.exit(0)
        except Exception:
            pass

    app = WorkstationApp()
    app.mainloop()


if __name__ == "__main__":
    main()
