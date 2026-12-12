# -*- coding: utf-8 -*-
"""
独立进程 Worker：专门运行 faster-whisper，杜绝与 GUI/WinRT 线程库冲突
升级特性：
1. 支持自定义模型规格 (tiny / base / small / medium / large-v3-turbo) 与语言 (auto / zh / en / ja)
2. 启用 word_timestamps=True 输出逐词级时间戳，赋能剪映级逐字卡拉OK特效字幕
3. 实时向 stdout 输出标准化进度行 PROGRESS:<pct>:<count>:<text>，让主界面流畅展示转录进度
"""

import sys
import os
import json

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def run_worker(audio_path: str, output_json: str, model_size: str = "base", language: str = "auto"):
    from faster_whisper import WhisperModel

    base_dir = os.path.dirname(os.path.abspath(__file__))
    model_dir = os.path.join(base_dir, ".ai_models")
    os.makedirs(model_dir, exist_ok=True)
    os.environ["HF_ENDPOINT"] = os.environ.get("HF_ENDPOINT") or "https://hf-mirror.com"

    cpu_threads = max(2, min(8, (os.cpu_count() or 4)))
    print(f"STATUS:正在加载 Whisper ({model_size}) 语音模型...", flush=True)

    # 若所选本地模型目录损坏或不完整，安全回退到 base
    try:
        model = WhisperModel(
            model_size,
            device="cpu",
            compute_type="int8",
            download_root=model_dir,
            cpu_threads=cpu_threads,
        )
    except Exception:
        if model_size != "base":
            print(f"STATUS:模型 {model_size} 加载异常，自动回退至 base 模型...", flush=True)
            model = WhisperModel(
                "base",
                device="cpu",
                compute_type="int8",
                download_root=model_dir,
                cpu_threads=cpu_threads,
            )
        else:
            raise

    lang_arg = None if (not language or language.lower() == "auto") else language.lower()
    print("STATUS:AI 正在进行 VAD 静音过滤与逐词时间轴对齐...", flush=True)

    segments, info = model.transcribe(
        audio_path,
        language=lang_arg,
        beam_size=5,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=350),
        word_timestamps=True,
    )

    total_dur = float(getattr(info, "duration", 0.0) or 0.0)
    res = []
    for s in segments:
        text = (s.text or "").strip()
        if not text:
            continue
        ev = "LAUGHTER" if any(k in text for k in ("哈哈", "笑死", "搞笑", "呵哈哈", "[laughter]")) else ""
        words = []
        if getattr(s, "words", None):
            for w in s.words:
                wt = (w.word or "").strip()
                if wt:
                    words.append({
                        "word": wt,
                        "start": round(float(w.start), 2),
                        "end": round(float(w.end), 2),
                    })
        res.append({
            "start": round(float(s.start), 2),
            "end": round(float(s.end), 2),
            "text": text,
            "event": ev,
            "words": words,
        })
        pct = min(99.0, (float(s.end) / total_dur) * 100.0) if total_dur > 0 else 0.0
        snippet = text[:28].replace("\n", " ")
        print(f"PROGRESS:{pct:.1f}:{len(res)}:{snippet}", flush=True)

    with open(output_json, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    print(f"PROGRESS:100.0:{len(res)}:转录完成", flush=True)


if __name__ == "__main__":
    if len(sys.argv) >= 3:
        audio = sys.argv[1]
        out_j = sys.argv[2]
        m_size = sys.argv[3] if len(sys.argv) >= 4 else "base"
        lang = sys.argv[4] if len(sys.argv) >= 5 else "auto"
        run_worker(audio, out_j, model_size=m_size, language=lang)
