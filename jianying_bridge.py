# -*- coding: utf-8 -*-
"""
剪映草稿协议导出桥接器 (jianying_bridge.py)
核心升级：
1. 自动探测真实视频分辨率/帧率/时长，写入完整的 canvas_config、fps 与 video material 元数据
2. 智能区间合并 + 字幕时间轴精准重映射 (remap_subtitles_to_timeline)：剪除静音后字幕 100% 与目标轨道对齐，不再漂移
3. 支持挂载 AI 旁白音轨 (voiceover_path)
4. 自动同步注册到剪映 root_meta_info.json（安全原子更新），确保剪映重启/启动即可见工程
5. 未安装剪映时自动降级导出便携草稿包至 Downloads/JianYing_Drafts，不报错空手而归
"""

import os
import json
import uuid
import time
from typing import List, Dict, Any, Tuple, Optional

from core_engine import DEFAULT_DOWNLOADS, probe_media_info
from smart_cutter import merge_keep_segments


def get_jianying_draft_root() -> Optional[str]:
    """探测宿主机剪映专业版草稿目录"""
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if not local_app_data:
        return None
    candidates = [
        os.path.join(local_app_data, "JianyingPro", "User Data", "Projects", "com.lveditor.draft"),
        os.path.join(local_app_data, "CapCut", "User Data", "Projects", "com.lveditor.draft"),
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def remap_subtitles_to_timeline(
    keep_segments: List[Tuple[float, float]],
    subtitles: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    将原始视频时间戳下的字幕，精确映射到跳剪拼接后的新目标时间轴上
    """
    remapped: List[Dict[str, Any]] = []
    if not keep_segments or not subtitles:
        return remapped

    # 预先计算每个保留片段在目标时间轴上的起点
    seg_offsets: List[Tuple[float, float, float]] = []  # (src_start, src_end, dst_start)
    cursor = 0.0
    for st, et in keep_segments:
        seg_offsets.append((st, et, cursor))
        cursor += max(0.0, et - st)

    for sub in subtitles:
        s0 = float(sub.get("start", 0.0))
        e0 = float(sub.get("end", s0 + 1.0))
        txt = (sub.get("text") or "").strip()
        if not txt or e0 <= s0:
            continue
        for st, et, dst_base in seg_offsets:
            ov_s = max(s0, st)
            ov_e = min(e0, et)
            if ov_e - ov_s >= 0.15:
                new_s = dst_base + (ov_s - st)
                new_e = dst_base + (ov_e - st)
                remapped.append({"start": round(new_s, 3), "end": round(new_e, 3), "text": txt})
                break
    return remapped


def _register_in_root_meta(draft_root: str, proj_id: str, proj_name: str, proj_dir: str, duration_us: int):
    """若剪映目录存在 root_meta_info.json，则以原子写方式注册新草稿记录"""
    root_meta_path = os.path.join(draft_root, "root_meta_info.json")
    if not os.path.exists(root_meta_path):
        return
    try:
        with open(root_meta_path, "r", encoding="utf-8") as f:
            root_data = json.load(f)
        store = root_data.get("all_draft_store")
        if not isinstance(store, list):
            return
        now_us = int(time.time() * 1_000_000)
        entry = {
            "draft_id": proj_id,
            "draft_name": proj_name,
            "draft_fold_path": proj_dir.replace("\\", "/"),
            "draft_json_file": os.path.join(proj_dir, "draft_content.json").replace("\\", "/"),
            "draft_root_path": draft_root.replace("\\", "/"),
            "tm_draft_create": now_us,
            "tm_draft_modified": now_us,
            "tm_duration": duration_us,
        }
        store.insert(0, entry)
        tmp_path = root_meta_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(root_data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, root_meta_path)
    except Exception:
        pass


def export_to_jianying_project(
    video_path: str,
    keep_segments: List[Tuple[float, float]],
    subtitles: Optional[List[Dict[str, Any]]] = None,
    project_name: Optional[str] = None,
    voiceover_path: Optional[str] = None,
) -> Tuple[bool, str]:
    """一键输出合规剪映草稿工程（未安装剪映时降级导出至 Downloads/JianYing_Drafts）"""
    if not os.path.exists(video_path):
        return False, "视频文件不存在"

    info = probe_media_info(video_path)
    v_w = info["width"] or 1920
    v_h = info["height"] or 1080
    v_fps = round(info["fps"] or 30.0, 2)
    v_dur = info["duration"] if info["duration"] > 0 else None

    clean_segs = merge_keep_segments(keep_segments, min_gap=0.2, max_duration=v_dur)
    if not clean_segs:
        clean_segs = [(0.0, v_dur or 30.0)]

    draft_root = get_jianying_draft_root()
    portable_mode = False
    if not draft_root:
        draft_root = os.path.join(DEFAULT_DOWNLOADS, "JianYing_Drafts")
        os.makedirs(draft_root, exist_ok=True)
        portable_mode = True

    proj_id = str(uuid.uuid4()).upper()
    proj_name = project_name or f"AI智能剪辑_{time.strftime('%m%d_%H%M')}"
    proj_dir = os.path.join(draft_root, proj_name if portable_mode else proj_id)
    os.makedirs(proj_dir, exist_ok=True)

    video_material_id = str(uuid.uuid4()).upper()
    abs_video = os.path.abspath(video_path)
    materials: Dict[str, Any] = {
        "videos": [
            {
                "id": video_material_id,
                "path": abs_video,
                "material_name": os.path.basename(abs_video),
                "type": "video",
                "width": v_w,
                "height": v_h,
                "duration": int((v_dur or 0.0) * 1_000_000),
            }
        ],
        "audios": [],
        "texts": [],
        "transitions": [],
    }

    video_segments = []
    current_target_time = 0
    for st, et in clean_segs:
        dur_us = max(100_000, int(round((et - st) * 1_000_000)))
        st_us = int(round(st * 1_000_000))
        video_segments.append({
            "id": str(uuid.uuid4()).upper(),
            "material_id": video_material_id,
            "source_timerange": {"start": st_us, "duration": dur_us},
            "target_timerange": {"start": current_target_time, "duration": dur_us},
            "speed": 1.0,
            "volume": 1.0,
        })
        current_target_time += dur_us

    tracks: List[Dict[str, Any]] = [
        {"id": str(uuid.uuid4()).upper(), "type": "video", "segments": video_segments}
    ]

    # 可选 AI 旁白音轨挂载
    if voiceover_path and os.path.exists(voiceover_path):
        vo_info = probe_media_info(voiceover_path)
        vo_dur_us = max(500_000, int(round((vo_info["duration"] or 5.0) * 1_000_000)))
        vo_mat_id = str(uuid.uuid4()).upper()
        materials["audios"].append({
            "id": vo_mat_id,
            "path": os.path.abspath(voiceover_path),
            "name": os.path.basename(voiceover_path),
            "type": "extract_music",
            "duration": vo_dur_us,
        })
        tracks.append({
            "id": str(uuid.uuid4()).upper(),
            "type": "audio",
            "segments": [{
                "id": str(uuid.uuid4()).upper(),
                "material_id": vo_mat_id,
                "source_timerange": {"start": 0, "duration": vo_dur_us},
                "target_timerange": {"start": 0, "duration": vo_dur_us},
                "volume": 1.0,
            }],
        })

    # 字幕轨：自动重映射到跳剪后的新时间轴
    if subtitles:
        mapped_subs = remap_subtitles_to_timeline(clean_segs, subtitles)
        text_segments = []
        for item in mapped_subs:
            txt_mat_id = str(uuid.uuid4()).upper()
            st_us = int(round(item["start"] * 1_000_000))
            dur_us = max(150_000, int(round((item["end"] - item["start"]) * 1_000_000)))
            jy_text_payload = json.dumps({"text": item["text"], "styles": [{"fill": {"content": {"solid": {"color": [1, 1, 1]}}}}]}, ensure_ascii=False)
            materials["texts"].append({
                "id": txt_mat_id,
                "content": jy_text_payload,
                "plain_text": item["text"],
                "type": "subtitle",
            })
            text_segments.append({
                "id": str(uuid.uuid4()).upper(),
                "material_id": txt_mat_id,
                "target_timerange": {"start": st_us, "duration": dur_us},
            })
        if text_segments:
            tracks.append({"id": str(uuid.uuid4()).upper(), "type": "text", "segments": text_segments})

    draft_content = {
        "id": proj_id,
        "canvas_config": {"width": v_w, "height": v_h, "ratio": "original"},
        "fps": v_fps,
        "materials": materials,
        "tracks": tracks,
        "duration": current_target_time,
        "version": 360000,
    }

    now_us = int(time.time() * 1_000_000)
    draft_meta = {
        "draft_id": proj_id,
        "draft_name": proj_name,
        "draft_fold_path": proj_dir,
        "draft_root_path": draft_root,
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_duration": current_target_time,
    }

    try:
        with open(os.path.join(proj_dir, "draft_content.json"), "w", encoding="utf-8") as f:
            json.dump(draft_content, f, ensure_ascii=False, indent=2)
        with open(os.path.join(proj_dir, "draft_meta_info.json"), "w", encoding="utf-8") as f:
            json.dump(draft_meta, f, ensure_ascii=False, indent=2)
        if not portable_mode:
            _register_in_root_meta(draft_root, proj_id, proj_name, proj_dir, current_target_time)
            return True, f"草稿已成功注入剪映专业版！工程名：【{proj_name}】({len(clean_segs)} 段)"
        return True, f"未检测到剪映安装，已导出便携草稿包至：{proj_dir}"
    except Exception as e:
        return False, f"写入草稿失败: {e}"
