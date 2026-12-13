# YouTube Pro Studio (v4.0 Studio)

面向 Windows 平台的现代化视听下载与 AI 导演桌面工作站（GUI + 终端 CLI），基于 `yt-dlp`、`FFmpeg`、`CustomTkinter` 与多模态大模型/本地语音识别构建。

---

## 一、核心功能

### 1. 智能捕获与解析 (`Tab 1`)
- **多流深度解析**：解析真实视频/音频流清晰度、编码与预估体积选单，支持单视频、播单勾选、批量链接、视频章节快选及 SponsorBlock 跳过。
- **扩展平台适配**：除 `yt-dlp` 支持的主流站点外，内置基于 Playwright 的抖音高清视频流嗅探器 (`smart_download_dispatcher.py`)。
- **桌面效率交互**：支持全局文件/链接拖放 (`tkinterdnd2`)、剪贴板链接悬浮胶囊 HUD，以及下载完成后直接跳转 AI 剪辑工坊。

### 2. 并行队列与持久化历史 (`Tab 2`)
- **完整生命周期调度 (`task_scheduler.py`)**：支持排队、下载、封装、暂停（断点续传）、继续、重试、取消与删除，退出时按进程树清理残留子进程。
- **聚合速率与持久化**：实时聚合下载速率遥测，任务与断点状态持久化至 `.ai_cache/tasks_history.json`，支持 Windows 原生 Toast 通知与系统文件定位。

### 3. AI 导演剪辑工坊 (`Tab 3`)
- **本地逐词转录 + 在线字幕直拉**：通过独立进程运行 `faster-whisper` (`whisper_worker.py`) 生成带逐词时间戳的转录，或秒级拉取在线字幕；内置文件指纹记忆缓存 (`ai_memory_manager.py`)，支持导出 `SRT / ASS / VTT / TXT / JSON`。
- **AI 编导策划与视觉导演 (`ai_engine.py` / `gemini_vision_agent.py`)**：
  - 长视频 Map-Reduce 分块提取高光切片（支持 OpenAI 兼容协议与 Google Gemini 原生 REST）。
  - 支持抽取视频关键帧交由视觉大模型审片，并通过 Function Calling 自主调度切片、配音、竖屏重构或导出剪映草稿。
- **智能跳剪与竖屏重构**：
  - `smart_cutter.py`：自动合并重叠语段，通过 `-filter_complex_script` 避开 Windows 命令行长度限制，支持 15ms `qsin` 音频平滑淡入淡出与 GPU 硬件加速降级。
  - `reframe_engine.py`：9:16 竖屏重构（AI 动态主体追踪、电影级高斯模糊衬底、居中裁切）。
- **特效字幕、神经配音与剪映导出**：
  - `subtitle_engine.py`：横竖屏自适应 ASS 花字/卡拉 OK 逐字高亮/双语字幕生成与烧录。
  - `voiceover_engine.py`：接入微软 Edge-TTS 神经配音与原声闪避 (Audio Ducking) 混音。
  - `jianying_bridge.py`：重映射跳剪时间轴并导出为剪映草稿工程（自动探测本地草稿目录，未安装时降级导出至 `Downloads/JianYing_Drafts`）。

### 4. 后期交付与转码 (`Tab 4`)
- 支持微信 / Discord / 自定义目标体积精准压制、调色板 GIF / WebP 导出、H.264 / HEVC / MP3 / FLAC / WAV 转码、EBU R128 响度标准化与高清截帧，自动探测 `AMD AMF` / `NVIDIA NVENC` / `Intel QSV` 或回退 `libx264`。

### 5. 偏好设置、Cookie 与 CLI (`Tab 5` & `yt_console.py`)
- **网络与凭据**：支持自定义代理、YouTube PO Token 与多源浏览器 Cookie 桥接（`none` / `auto` / `edge` / `chrome` / `firefox` / `brave` / Netscape `cookies.txt`）。
- **独立终端版 (`yt_console.py`)**：零第三方 GUI 依赖，支持 `/settings`、`/config`、`/help`、`/history`、`/open`、`/update`、`/stats`、`/exit` 斜杠命令。

---

## 二、环境要求与快速启动

### 基础环境
- **Python 3.10+**（推荐 3.11+）
- **FFmpeg / FFprobe**：确保已加入系统 `PATH`，或放置在项目根目录 `ffmpeg/` 下，或通过环境变量 `FFMPEG_DIR` 指定目录
- **yt-dlp**：作为 Python 模块运行（`python -m pip install -U yt-dlp`）

### Python 依赖
- **GUI 核心必需**：
  ```bash
  pip install customtkinter pillow yt-dlp
  ```
- **增强功能可选依赖**（按需安装，缺失时对应增强功能自动降级）：
  - 桌面体验与进程清理：`pywinstyles pyperclip pystray tkinterdnd2 win11toast psutil`
  - AI 语音/配音/竖屏追踪/嗅探：`faster-whisper edge-tts opencv-python numpy playwright`

### 启动方式
- **桌面工作站（GUI）**：运行 `pythonw yt_gui.py`，或双击根目录 `YouTube下载器.bat` / `launch_gui.vbs`
- **极简终端版（CLI）**：
  ```bash
  python yt_console.py
  ```

---

## 三、配置与环境变量

首次运行后会在根目录生成本地 `config.json`（已在 `.gitignore` 中忽略，不会入库）。大模型与工具路径也可直接通过环境变量配置：

| 变量名 | 说明 |
| :--- | :--- |
| `LLM_API_KEY` | 大模型 API Key（也支持 `GEMINI_API_KEY`、`DEEPSEEK_API_KEY`） |
| `LLM_API_BASE` | OpenAI 兼容端点或代理基址（默认 `https://api.openai.com/v1`） |
| `LLM_MODEL` | 默认模型名称（未设置时代码默认回退 `gemini-3.8-flash`） |
| `FFMPEG_DIR` | 自定义 `ffmpeg` / `ffprobe` 所在目录 |

---

## 四、目录结构与测试

```text
youtube-pro-studio/
├── yt_gui.py                     # 桌面 GUI 主程序 (v4.0 Studio)
├── yt_console.py                 # 独立交互式终端下载器
├── launch_gui.vbs                # 无黑窗快捷启动脚本
├── YouTube下载器.bat              # Windows 批处理启动器
├── core_engine.py                # yt-dlp 解析、命令构建与 FFmpeg 转码核心
├── smart_download_dispatcher.py  # 扩展下载调度（含 Playwright 抖音嗅探）
├── task_scheduler.py             # 多任务队列、断点续传与历史持久化
├── browser_cookie_bridge.py      # 跨浏览器 Cookie 检测与桥接
├── ai_engine.py                  # Whisper 转录、在线字幕、Map-Reduce 编导与双协议 LLM
├── gemini_vision_agent.py        # 多模态视觉导演 Agent 与工具执行器
├── ai_memory_manager.py          # 转录结果指纹缓存
├── whisper_worker.py             # faster-whisper 独立沙箱转录进程
├── subtitle_engine.py            # ASS 花字/卡拉 OK/双语字幕生成与烧录
├── smart_cutter.py               # 智能区间合并与跳剪引擎
├── reframe_engine.py             # 9:16 竖屏动态追踪与模糊衬底引擎
├── voiceover_engine.py           # Edge-TTS 配音与音频闪避混音
├── jianying_bridge.py            # 剪映草稿工程导出桥接
├── test_e2e_integration.py       # 端到端集成测试（内置本地 Mock LLM 服务）
├── test_ai_clip_verification.py  # AI 切片编导决策验证套件
└── benchmark_subtitle.py         # 字幕烧录性能基准脚本
```

运行离线集成验证（无需真实 API Key）：
```bash
python test_e2e_integration.py
```
