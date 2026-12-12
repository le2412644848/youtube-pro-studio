# -*- coding: utf-8 -*-
"""
YouTube Pro CLI - Claude Code Style Terminal Downloader
优雅沉浸式 CLI 交互终端：
- Claude Code 极简科技感 UI (ANSI 渐变色、状态胶囊、动态加载与反馈)
- 斜杠命令系统 (/settings, /config, /help, /history, /open, /update, /stats, /exit)
- 持久化配置系统 (config.json)：默认画质、音频模式、并发数、字幕语言、代理端口等
- 菜单式设置交互 (快捷按键直接修改配置)
- 历史记录与统计追踪 (下载历史、用量分析)
- 零第三方外部库依赖 (纯标准库 + Windows ANSI 虚拟终端)
"""

import os
import sys
import json
import time
import shutil
import ctypes
import winreg
import urllib.request
import subprocess
from datetime import datetime

# Windows 控制台 ANSI 转义序列与 UTF-8 启用
def enable_windows_ansi():
    try:
        kernel32 = ctypes.windll.kernel32
        hOut = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        kernel32.GetConsoleMode(hOut, ctypes.byref(mode))
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        kernel32.SetConsoleMode(hOut, mode.value | 0x0004)
    except Exception:
        pass

enable_windows_ansi()

# ----------------- 颜色与 UI 样式 (Claude Code 风格) -----------------
class Style:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    ITALIC = "\033[3m"
    UNDERLINE = "\033[4m"

    # Claude 经典配色：陶土橙(Coral/Terracotta)、温暖白、深炭灰、柔和绿、柔和紫
    CLAUDE_ORANGE = "\033[38;2;217;119;87m"
    CLAUDE_BG_ORANGE = "\033[48;2;217;119;87m\033[38;2;255;255;255m"
    
    TEXT = "\033[38;2;240;240;240m"
    MUTED = "\033[38;2;138;143;152m"
    BORDER = "\033[38;2;70;74;82m"
    
    GREEN = "\033[38;2;78;201;135m"
    BLUE = "\033[38;2;92;160;229m"
    YELLOW = "\033[38;2;230;180;80m"
    RED = "\033[38;2;235;87;87m"
    PURPLE = "\033[38;2;177;125;232m"
    CYAN = "\033[38;2;86;209;222m"


def badge(text, bg_color=Style.CLAUDE_BG_ORANGE):
    return f"{bg_color} {text} {Style.RESET}"

def tag(text, color=Style.CLAUDE_ORANGE):
    return f"{color}[{text}]{Style.RESET}"

# ----------------- 配置与持久化管理 -----------------
APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(APP_DIR, "config.json")
HISTORY_FILE = os.path.join(APP_DIR, "history.json")
DEFAULT_OUT_DIR = os.path.join(APP_DIR, "Downloads")
FF_DIR = os.environ.get("FFMPEG_DIR") or os.path.join(APP_DIR, "ffmpeg")

# 将自定义 FFmpeg 目录加入 PATH（默认优先使用系统 PATH 中的 ffmpeg）
if os.path.isdir(FF_DIR) and FF_DIR not in os.environ.get("PATH", ""):
    os.environ["PATH"] = FF_DIR + os.pathsep + os.environ.get("PATH", "")

DEFAULT_CONFIG = {
    "output_dir": DEFAULT_OUT_DIR,
    "quality_mode": "best",          # "best" (最高原画), "1080p", "720p", "mp3" (纯音频)
    "audio_format": "mp3",          # "mp3", "m4a", "flac"
    "concurrent_fragments": 5,      # 并发切片下载数 1~16
    "embed_subs": True,             # 自动内嵌双语字幕
    "embed_thumbnail": True,        # 内嵌高清封面
    "auto_playlist": False,         # 默认是否下载播单
    "custom_proxy": "",             # 自定义代理 (如 http://127.0.0.1:7890)
    "theme": "claude",
}

def load_config():
    if not os.path.exists(CONFIG_FILE):
        save_config(DEFAULT_CONFIG)
        return DEFAULT_CONFIG.copy()
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
            # 合并默认值防字段丢失
            for k, v in DEFAULT_CONFIG.items():
                if k not in cfg:
                    cfg[k] = v
            return cfg
    except Exception:
        return DEFAULT_CONFIG.copy()

def save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"{Style.RED}保存配置失败: {e}{Style.RESET}")

def load_history():
    if not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

def add_history_entry(urls, mode, success):
    hist = load_history()
    entry = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "urls": urls,
        "mode": mode,
        "success": success
    }
    hist.insert(0, entry)
    # 只保留最新 50 条
    hist = hist[:50]
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(hist, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

# ----------------- 系统探针 -----------------
def get_env_info():
    # 检查 ffmpeg
    ff_ok = shutil.which("ffmpeg") is not None
    # 检查 yt-dlp
    try:
        ytdlp_ver = subprocess.check_output([sys.executable, "-m", "yt_dlp", "--version"], text=True).strip()
    except Exception:
        ytdlp_ver = "未安装"
    # 检查网络与代理
    proxy_on = False
    PROXY_REG = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PROXY_REG) as k:
            proxy_on = bool(winreg.QueryValueEx(k, "ProxyEnable")[0])
    except Exception:
        pass
    net_ok = False
    try:
        urllib.request.urlopen("https://www.youtube.com/generate_204", timeout=4)
        net_ok = True
    except Exception:
        pass

    return {
        "ffmpeg": ff_ok,
        "ytdlp": ytdlp_ver,
        "proxy_on": proxy_on,
        "net_ok": net_ok
    }

# ----------------- Claude Code 风格 UI 组件 -----------------
def render_header(env, cfg):
    os.system("cls")
    print()
    print(f"  {Style.CLAUDE_BG_ORANGE}{Style.BOLD} ⯌ Claude Code Style {Style.RESET} {Style.BOLD}YouTube Pro Terminal{Style.RESET} {Style.DIM}v2.5{Style.RESET}")
    print(f"  {Style.BORDER}{'─' * 66}{Style.RESET}")

    # 状态条
    net_str = f"{Style.GREEN}● YouTube Connected{Style.RESET}" if env["net_ok"] else f"{Style.RED}○ Offline/No Proxy{Style.RESET}"
    if env["proxy_on"]:
        net_str += f" {Style.DIM}(Proxy Enabled){Style.RESET}"
    else:
        net_str += f" {Style.DIM}(Direct/TUN){Style.RESET}"

    ff_str = f"{Style.GREEN}√ FFmpeg Ready{Style.RESET}" if env["ffmpeg"] else f"{Style.RED}× FFmpeg Missing{Style.RESET}"
    ytdlp_str = f"{Style.CYAN}yt-dlp v{env['ytdlp']}{Style.RESET}"
    
    print(f"  {net_str}  {Style.BORDER}|{Style.RESET}  {ff_str}  {Style.BORDER}|{Style.RESET}  {ytdlp_str}")
    
    # 当前环境配置摘要
    q_label = {
        "best": "最高原画 (4K/2K/1080P)",
        "1080p": "限 1080P 高清",
        "720p": "720P 标清",
        "mp3": "纯音频 MP3 (最高音质)"
    }.get(cfg["quality_mode"], cfg["quality_mode"])

    print(f"  {Style.MUTED}默认输出:{Style.RESET} {Style.TEXT}{cfg['output_dir']}{Style.RESET}")
    print(f"  {Style.MUTED}当前模式:{Style.RESET} {Style.PURPLE}{q_label}{Style.RESET}  {Style.MUTED}并发切片:{Style.RESET} {Style.YELLOW}{cfg['concurrent_fragments']}{Style.RESET}  {Style.MUTED}字幕内嵌:{Style.RESET} {'√' if cfg['embed_subs'] else '×'}")
    print(f"  {Style.BORDER}{'─' * 66}{Style.RESET}")
    print(f"  {Style.DIM}输入视频/歌单链接直接下载，或键入 {Style.RESET}{Style.CLAUDE_ORANGE}/help{Style.RESET}{Style.DIM} 查看斜杠指令系统{Style.RESET}")
    print()

def render_help():
    print(f"\n  {Style.BOLD}Claude Code YouTube Pro · 命令字典与使用指南{Style.RESET}")
    print(f"  {Style.BORDER}{'─' * 60}{Style.RESET}")
    commands = [
        ("/settings, /config", "进入交互式图形设置菜单 (修改清晰度/目录/并发等)"),
        ("/open, /dir", "在 Windows 文件资源管理器中打开当前下载目录"),
        ("/update, /upgrade", "一键更新核心引擎 yt-dlp 到官方最新版本"),
        ("/history, /log", "查看历史下载记录与状态"),
        ("/clear, /cls", "刷新界面与网络状态检测"),
        ("/help", "显示本帮助文档"),
        ("/exit, /quit", "退出控制台"),
    ]
    for cmd, desc in commands:
        print(f"    {Style.CLAUDE_ORANGE}{cmd:<20}{Style.RESET} {Style.TEXT}{desc}{Style.RESET}")

    print(f"\n  {Style.BOLD}快捷下载模式修饰符 (直接在链接前/后附加)：{Style.RESET}")
    print(f"  {Style.BORDER}{'─' * 60}{Style.RESET}")
    modifiers = [
        ("mp3, audio", "单次强制提取为 MP3 (内嵌高清专辑封面)"),
        ("1080, 1080p", "单次强制限制最高 1080P (不下载 4K/2K)"),
        ("pl, playlist", "允许下载整张播放列表/播单 (默认只下单个)"),
        ("pl mp3", "整张播放列表一键批量转为 MP3 音乐库"),
    ]
    for mod, desc in modifiers:
        print(f"    {Style.YELLOW}{mod:<20}{Style.RESET} {Style.MUTED}→{Style.RESET} {Style.TEXT}{desc}{Style.RESET}")
    print()

def interactive_settings(cfg):
    """像 Claude Code 命令行一样的全键盘交互式设置面板"""
    while True:
        os.system("cls")
        print(f"\n  {badge('CONFIG', Style.CLAUDE_BG_ORANGE)} {Style.BOLD}交互式偏好设置 (Interactive Settings){Style.RESET}")
        print(f"  {Style.BORDER}{'─' * 62}{Style.RESET}")
        
        q_label = {
            "best": "最高原画 (自动合并最佳音画 4K/2K/1080P)",
            "1080p": "限制最高 1080P",
            "720p": "限制 720P",
            "mp3": "默认仅下载 MP3 纯音频"
        }.get(cfg["quality_mode"], cfg["quality_mode"])

        print(f"    {Style.CLAUDE_ORANGE}[1]{Style.RESET} 默认画质模式      : {Style.BOLD}{q_label}{Style.RESET}")
        print(f"    {Style.CLAUDE_ORANGE}[2]{Style.RESET} 下载存储目录      : {Style.CYAN}{cfg['output_dir']}{Style.RESET}")
        print(f"    {Style.CLAUDE_ORANGE}[3]{Style.RESET} 多线程分片并发数  : {Style.YELLOW}{cfg['concurrent_fragments']} 线程{Style.RESET} (范围: 1~16)")
        print(f"    {Style.CLAUDE_ORANGE}[4]{Style.RESET} 自动提取内嵌字幕  : {Style.GREEN if cfg['embed_subs'] else Style.MUTED}{'已开启 (中英双语)' if cfg['embed_subs'] else '已关闭'}{Style.RESET}")
        print(f"    {Style.CLAUDE_ORANGE}[5]{Style.RESET} 自动嵌入高清封面  : {Style.GREEN if cfg['embed_thumbnail'] else Style.MUTED}{'已开启' if cfg['embed_thumbnail'] else '已关闭'}{Style.RESET}")
        print(f"    {Style.CLAUDE_ORANGE}[6]{Style.RESET} 默认允许下载播单  : {Style.GREEN if cfg['auto_playlist'] else Style.MUTED}{'是' if cfg['auto_playlist'] else '否 (防误下整张列表)'}{Style.RESET}")
        print(f"    {Style.CLAUDE_ORANGE}[7]{Style.RESET} 自定义代理服务器  : {Style.TEXT}{cfg['custom_proxy'] if cfg['custom_proxy'] else '未设置 (默认走系统代理/TUN)'}{Style.RESET}")
        print(f"    {Style.BORDER}{'─' * 62}{Style.RESET}")
        print(f"    {Style.MUTED}[R] 恢复默认设置   [B/回车] 保存并返回主界面{Style.RESET}")
        print()

        choice = input(f"  {Style.BOLD}请选择要修改的项编号 [1-7]> {Style.RESET}").strip().lower()
        if choice in ["b", "back", "q", "exit", ""]:
            save_config(cfg)
            break
        elif choice == "r":
            cfg = DEFAULT_CONFIG.copy()
            save_config(cfg)
            print(f"  {Style.GREEN}√ 已恢复默认设置！{Style.RESET}")
            time.sleep(0.8)
        elif choice == "1":
            print("\n    请选择默认模式:")
            print("      1. 最高原画 (推荐, 自动合并 4K/2K/1080P)")
            print("      2. 1080P")
            print("      3. 720P")
            print("      4. 纯音频 MP3")
            sub_c = input("    请选择 [1-4]> ").strip()
            mode_map = {"1": "best", "2": "1080p", "3": "720p", "4": "mp3"}
            if sub_c in mode_map:
                cfg["quality_mode"] = mode_map[sub_c]
        elif choice == "2":
            new_path = input(f"\n    输入新的存储路径 (直接回车保持不变):\n    当前: {cfg['output_dir']}\n    新路径> ").strip()
            if new_path:
                try:
                    os.makedirs(new_path, exist_ok=True)
                    cfg["output_dir"] = new_path
                    print(f"  {Style.GREEN}√ 路径已更新并就绪！{Style.RESET}")
                    time.sleep(0.6)
                except Exception as e:
                    print(f"  {Style.RED}创建路径失败: {e}{Style.RESET}")
                    time.sleep(1.2)
        elif choice == "3":
            new_c = input("\n    输入并发切片线程数 (推荐 5~10，过高可能被限速) [1-16]> ").strip()
            if new_c.isdigit() and 1 <= int(new_c) <= 16:
                cfg["concurrent_fragments"] = int(new_c)
        elif choice == "4":
            cfg["embed_subs"] = not cfg["embed_subs"]
        elif choice == "5":
            cfg["embed_thumbnail"] = not cfg["embed_thumbnail"]
        elif choice == "6":
            cfg["auto_playlist"] = not cfg["auto_playlist"]
        elif choice == "7":
            proxy_in = input("\n    输入自定义代理地址 (如 http://127.0.0.1:7890，输入 clear 清除)> ").strip()
            if proxy_in.lower() == "clear":
                cfg["custom_proxy"] = ""
            elif proxy_in:
                cfg["custom_proxy"] = proxy_in

    return cfg

def show_history():
    hist = load_history()
    print(f"\n  {badge('LOGS', Style.CLAUDE_BG_ORANGE)} {Style.BOLD}下载历史记录 (最近 {len(hist)} 项){Style.RESET}")
    print(f"  {Style.BORDER}{'─' * 64}{Style.RESET}")
    if not hist:
        print(f"    {Style.MUTED}暂无下载记录。{Style.RESET}")
    else:
        for idx, item in enumerate(hist[:15], 1):
            st = f"{Style.GREEN}√ 成功{Style.RESET}" if item["success"] else f"{Style.RED}× 失败{Style.RESET}"
            urls_str = " ".join(item["urls"])
            if len(urls_str) > 42:
                urls_str = urls_str[:40] + "..."
            print(f"  {Style.DIM}{idx:02d}.{Style.RESET} {Style.MUTED}[{item['timestamp']}]{Style.RESET} {st} {Style.PURPLE}{item['mode']:<10}{Style.RESET} {Style.TEXT}{urls_str}{Style.RESET}")
    print(f"  {Style.BORDER}{'─' * 64}{Style.RESET}\n")

def run_update():
    print(f"\n  {badge('UPDATE', Style.CLAUDE_BG_ORANGE)} {Style.BOLD}正在连接清华镜像源升级核心组件 yt-dlp...{Style.RESET}")
    print(f"  {Style.BORDER}{'─' * 60}{Style.RESET}")
    cmd = [sys.executable, "-m", "pip", "install", "-U", "yt-dlp", "-i", "https://pypi.tuna.tsinghua.edu.cn/simple"]
    rc = subprocess.call(cmd)
    print(f"  {Style.BORDER}{'─' * 60}{Style.RESET}")
    if rc == 0:
        print(f"  {Style.GREEN}√ 升级成功完成！当前版本: {get_env_info()['ytdlp']}{Style.RESET}\n")
    else:
        print(f"  {Style.RED}× 升级遇到异常，退出码: {rc}{Style.RESET}\n")

# ----------------- 下载引擎执行逻辑 -----------------
def execute_download(urls, runtime_opts, cfg):
    from core_engine import build_ytdlp_cmd
    from smart_download_dispatcher import is_douyin_url, download_douyin_video

    out_dir = cfg.get("output_dir") or DEFAULT_OUT_DIR
    os.makedirs(out_dir, exist_ok=True)
    is_pl = runtime_opts.get("playlist", cfg.get("auto_playlist", False))
    mode_str = runtime_opts.get("mode") or cfg.get("quality_mode", "best")

    print()
    print(f"  {badge('RUNNING', Style.CLAUDE_BG_ORANGE)} {Style.BOLD}下载任务执行中...{Style.RESET}")
    print(f"  {Style.MUTED}模式:{Style.RESET} {Style.PURPLE}{mode_str}{Style.RESET} | {Style.MUTED}播单:{Style.RESET} {'是' if is_pl else '否'} | {Style.MUTED}切片并发:{Style.RESET} {cfg.get('concurrent_fragments', 8)}")
    print(f"  {Style.BORDER}{'─' * 64}{Style.RESET}")

    start_time = time.time()
    all_ok = True
    last_rc = 0
    for u in urls:
        if is_douyin_url(u):
            ok, res_p, _ = download_douyin_video(u, output_dir=out_dir, progress_callback=lambda p, m: print(f"  [抖音] {p:.0f}% {m}"))
            if not ok:
                all_ok = False
                last_rc = 1
                print(f"  {Style.RED}抖音下载失败: {res_p}{Style.RESET}")
        else:
            cmd = build_ytdlp_cmd(
                {"url": u, "mode": mode_str, "is_playlist": is_pl, "output_dir": out_dir},
                cfg,
            )
            rc = subprocess.call(cmd)
            if rc != 0:
                all_ok = False
                last_rc = rc

    duration = time.time() - start_time
    print(f"  {Style.BORDER}{'─' * 64}{Style.RESET}")

    add_history_entry(urls, mode_str, all_ok)

    if all_ok:
        print(f"  {Style.GREEN}{Style.BOLD}√ 全部任务处理完成！{Style.RESET} {Style.DIM}(用时: {duration:.1f}s){Style.RESET}")
        print(f"  {Style.MUTED}文件已保存至: {Style.RESET}{Style.CYAN}{out_dir}{Style.RESET}\n")
    else:
        print(f"  {Style.RED}{Style.BOLD}× 任务异常中断 (退出码 {last_rc}){Style.RESET}")
        print(f"  {Style.MUTED}排查建议: 若出现 403 / 提取器失效，请键入 {Style.CLAUDE_ORANGE}/update{Style.MUTED} 升级内核{Style.RESET}\n")

# ----------------- 命令行主循环 -----------------
def main():
    cfg = load_config()
    os.system("title Claude Code YouTube Pro CLI")
    env = get_env_info()
    render_header(env, cfg)

    while True:
        try:
            # 优雅的 Claude Code 风格交互 Prompt
            prompt_str = f"  {Style.CLAUDE_ORANGE}❯{Style.RESET} "
            raw_input = input(prompt_str).strip()
        except (EOFError, KeyboardInterrupt):
            print("\n")
            break

        if not raw_input:
            continue

        # 处理斜杠命令系统
        if raw_input.startswith("/"):
            parts = raw_input.split()
            cmd = parts[0].lower()
            
            if cmd in ["/exit", "/quit", "/q"]:
                break
            elif cmd in ["/settings", "/config", "/set"]:
                cfg = interactive_settings(cfg)
                env = get_env_info()
                render_header(env, cfg)
                continue
            elif cmd in ["/open", "/dir"]:
                os.startfile(cfg["output_dir"])
                print(f"  {Style.GREEN}√ 已在资源管理器打开: {cfg['output_dir']}{Style.RESET}\n")
                continue
            elif cmd in ["/update", "/upgrade"]:
                run_update()
                env = get_env_info()
                continue
            elif cmd in ["/history", "/log"]:
                show_history()
                continue
            elif cmd in ["/clear", "/cls"]:
                env = get_env_info()
                render_header(env, cfg)
                continue
            elif cmd in ["/help", "/h", "/?"]:
                render_help()
                continue
            else:
                print(f"  {Style.RED}未知命令: {cmd}{Style.RESET} {Style.DIM}(输入 /help 查看支持的命令){Style.RESET}\n")
                continue

        # 解析用户输入的 URL 和修饰符
        tokens = raw_input.split()
        runtime_opts = {}
        urls = []

        for token in tokens:
            t_low = token.lower()
            if t_low in ["mp3", "audio", "music"]:
                runtime_opts["mode"] = "mp3"
            elif t_low in ["1080", "1080p"]:
                runtime_opts["mode"] = "1080p"
            elif t_low in ["720", "720p"]:
                runtime_opts["mode"] = "720p"
            elif t_low in ["pl", "playlist"]:
                runtime_opts["playlist"] = True
            elif token.startswith("http://") or token.startswith("https://") or "youtu" in token or "bilibili" in token:
                urls.append(token)
            else:
                urls.append(token)

        if not urls:
            print(f"  {Style.YELLOW}！未检测到有效网址或指令。输入 /help 获取指引。{Style.RESET}\n")
            continue

        execute_download(urls, runtime_opts, cfg)

    print(f"  {Style.DIM}Session closed. 祝使用愉快！{Style.RESET}\n")

if __name__ == "__main__":
    main()
