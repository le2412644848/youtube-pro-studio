# -*- coding: utf-8 -*-
"""
跨浏览器 Cookie 自动桥接与多源免封锁管理器 (browser_cookie_bridge.py)
核心能力：
1. 支持多种凭据模式：none / auto / edge / chrome / firefox / brave / cookies_file
2. 校验 Netscape cookies.txt 合规性，避免无效文件触发 yt-dlp 异常
3. Windows 无黑窗探针 (CREATE_NO_WINDOW) + 结果 TTL 缓存，避免每次下载重复启动子进程
4. Chromium 独占锁冲突友好诊断与自动降级
"""

import os
import sys
import time
import subprocess
from typing import Optional, Tuple, List, Dict, Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_COOKIE_FILE = os.path.join(BASE_DIR, "cookies.txt")
SUBPROCESS_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

SUPPORTED_BROWSERS = ("edge", "chrome", "firefox", "brave")

_probe_cache: Dict[str, Any] = {
    "ts": 0.0,
    "result": (None, None, "未检测"),
}
_PROBE_TTL_SEC = 120.0


def validate_cookie_file(file_path: str) -> Tuple[bool, str]:
    """校验 cookies.txt 是否存在且为有效 Netscape Cookie 格式"""
    if not file_path or not os.path.exists(file_path):
        return False, "Cookie 文件不存在"
    try:
        size = os.path.getsize(file_path)
        if size < 20:
            return False, "Cookie 文件内容过短或为空"
        valid_rows = 0
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if len(s.split("\t")) >= 7:
                    valid_rows += 1
                    if valid_rows >= 1:
                        return True, f"已加载有效 Cookie 文件 ({size} 字节)"
        return False, "文件不符合标准 Netscape cookies.txt 制表符格式"
    except Exception as e:
        return False, f"读取 Cookie 文件失败: {e}"


def probe_browser_cookie(browser: str, timeout: float = 6.0) -> Tuple[bool, str]:
    """探测单个浏览器是否可被 yt-dlp 正常读取 Cookie（无黑窗）"""
    b = browser.strip().lower()
    if b not in SUPPORTED_BROWSERS:
        return False, f"不支持的浏览器类型: {browser}"
    try:
        cmd = [
            sys.executable, "-m", "yt_dlp",
            "--cookies-from-browser", b,
            "--dump-user-agent",
        ]
        p = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=SUBPROCESS_FLAGS,
        )
        _, err = p.communicate(timeout=timeout)
        err_low = (err or "").lower()
        if "could not copy" in err_low or "being used by another process" in err_low or "permission denied" in err_low:
            return False, f"{b.title()} Cookie 数据库被浏览器进程锁定（建议关闭浏览器或改用 cookies.txt）"
        if "could not find" in err_low or "failed to decrypt" in err_low or "dpapi" in err_low or "app-bound" in err_low:
            return False, f"{b.title()} 未检测到可用配置或受系统加密保护（建议导出 cookies.txt）"
        if p.returncode == 0:
            return True, f"{b.title()} 浏览器 Cookie 读取正常"
        return False, (err.strip().splitlines()[-1][:120] if err.strip() else f"{b.title()} 探测失败")
    except subprocess.TimeoutExpired:
        try:
            p.kill()
        except Exception:
            pass
        return False, f"{b.title()} Cookie 探测超时"
    except Exception as e:
        return False, str(e)


def detect_available_browser_cookies(force_refresh: bool = False) -> Tuple[Optional[str], Optional[str]]:
    """
    自动识别当前系统上可用的浏览器 Cookie 源
    返回: (source_type, argument_str)
    """
    now = time.time()
    if not force_refresh and (now - _probe_cache["ts"] < _PROBE_TTL_SEC):
        src, arg, _ = _probe_cache["result"]
        return src, arg

    ok_file, msg_file = validate_cookie_file(LOCAL_COOKIE_FILE)
    if ok_file:
        _probe_cache["ts"] = now
        _probe_cache["result"] = ("file", f'--cookies "{LOCAL_COOKIE_FILE}"', msg_file)
        return "file", f'--cookies "{LOCAL_COOKIE_FILE}"'

    last_diag = "未检测到可用浏览器 Cookie"
    for b in SUPPORTED_BROWSERS:
        ok, diag = probe_browser_cookie(b)
        if ok:
            _probe_cache["ts"] = now
            _probe_cache["result"] = (b, f"--cookies-from-browser {b}", diag)
            return b, f"--cookies-from-browser {b}"
        last_diag = diag

    _probe_cache["ts"] = now
    _probe_cache["result"] = (None, None, last_diag)
    return None, None


def get_cookie_status(config: Optional[Dict[str, Any]] = None, force_refresh: bool = False) -> Tuple[bool, str]:
    """返回面向设置面板的诊断状态 (可用性, 可读提示文案)"""
    cfg = config or {}
    source = (cfg.get("cookie_source") or "none").strip().lower()
    custom_file = (cfg.get("cookie_file") or "").strip()

    if source == "none":
        return True, "未启用 Cookie（公开视频直连；B站 1080P+/YouTube 会员建议启用）"

    if source == "cookies_file":
        target = custom_file or LOCAL_COOKIE_FILE
        return validate_cookie_file(target)

    if source in SUPPORTED_BROWSERS:
        return probe_browser_cookie(source)

    # auto 模式
    src, _ = detect_available_browser_cookies(force_refresh=force_refresh)
    _, _, diag = _probe_cache["result"]
    return (src is not None), diag


def get_cookie_cmd_args(config: Optional[Dict[str, Any]] = None) -> List[str]:
    """
    为 core_engine 与 task_scheduler 生成可直接拼接到 yt-dlp 的参数列表。
    默认若 config 未指定 cookie_source，仅在本地存在有效 cookies.txt 时自动附带，
    避免无故触发 Chromium 锁库报错导致正常下载失败。
    """
    cfg = config or {}
    source = (cfg.get("cookie_source") or "none").strip().lower()
    custom_file = (cfg.get("cookie_file") or "").strip()

    if source == "none":
        return []

    if source == "cookies_file":
        target = custom_file or LOCAL_COOKIE_FILE
        ok, _ = validate_cookie_file(target)
        return ["--cookies", target] if ok else []

    if source in SUPPORTED_BROWSERS:
        return ["--cookies-from-browser", source]

    if source == "auto":
        if custom_file:
            ok_c, _ = validate_cookie_file(custom_file)
            if ok_c:
                return ["--cookies", custom_file]
        ok_local, _ = validate_cookie_file(LOCAL_COOKIE_FILE)
        if ok_local:
            return ["--cookies", LOCAL_COOKIE_FILE]
        src, _ = detect_available_browser_cookies()
        if src and src != "file":
            return ["--cookies-from-browser", src]
    return []
