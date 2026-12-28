# -*- coding: utf-8 -*-
"""本地个人喜好：显式反馈、永久封存、轻量神经网络训练、文件夹分析。

数据全部落在独立的 SQLite 数据库（ac2_preference.db），不与曲库 tracks 表
共享删除生命周期：
  - feedback_events : 只追加的显式评价事件（打星 / 不喜欢 / 清除）
  - dislike_archive : 点过“不喜欢”的记录永久封存，只增不删
  - embeddings      : 按曲目指纹保存声学表征（v3），原文件删除后仍可用于训练
  - semantic_embeddings : 按曲目指纹缓存 YAMNet 语义画像（乐器/人声/曲风/概念）
  - semantic_models : 预训练语义模型版本登记
  - models          : 本地训练出的声学+语义融合网络与自然语言理解文本
  - analysis_cache  : 文件夹分析结果缓存（按目录 + 范围 + 模型）

当前运行环境（PC / Termux / Android Chaquopy）没有 numpy/torch，因此音频
编码器与个性化网络都使用纯 Python 实现：固定的音频声学特征经一层固定
投影编码为 24 维 embedding，再训练一个很小的双头 MLP（喜好 + 不喜欢）。
"""
from __future__ import annotations

import array
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import subprocess
import threading
import time
import uuid
import wave
from typing import Any, Dict, List, Optional, Tuple

from .config import DATA_DIR, DEFAULT_ROOT, MEDIA_EXTS, PUBLIC_PREFIXES
from .storage import local_uri, parse_ref
from . import ffbin
from . import semantic as semantic_lib

PREF_DB_FILE = os.path.join(DATA_DIR, "ac2_preference.db")
# 声学 embedding 编码器版本：v3 已在用户设备上缓存，v4 复用而不强制重算声学向量。
ENCODER_VERSION = "local-music-v3"
# 偏好模型特征/网络版本：v4 = 声学 v3 + YAMNet 概念瓶颈。旧 v3 模型不兼容，
# 但仅作废偏好模型与文件夹分析缓存，不删除 acoustic embeddings / 评价 / 封存记录。
MODEL_VERSION = "local-music-v4.2-yamnet"
# 理解报告文本口径版本：口径升级后旧模型首次读取会按新口径重算报告文字（不重训模型）
SUMMARY_REPORT_VERSION = 2
EMB_DIM_MAX = 128
EMB_DIM = EMB_DIM_MAX          # 固定存储向量上限；训练时可按样本量自适应截取
HIDDEN_DIM = 16                # 最小隐藏层宽度；实际宽度随样本量自适应
HIDDEN_DIM_MAX = 64
ENCODER_IN_DIM = 75
# 全曲高密度间隔抽样：<=180s 尽量铺满全曲，最长不超过约 96s 音频预算；
# 更长的曲目仍按 24 段均匀覆盖全曲，既看到主歌/副歌内核，也控制纯 Python 计算量。
SAMPLE_BUDGET_SEC = 96.0
SAMPLE_DENSE_MAX_SEC = 180.0
SAMPLE_MAX_WINDOWS = 24
MIN_TRAIN_SAMPLES = 2
MAX_ANALYZE_FILES = 3000
# 离线分析/自动训练统一节流：每 5 分钟只探测一次电池，只有“正在充电且电量 > 80%”才执行队列。
OFFLINE_INTERVAL_SEC = 300.0
OFFLINE_SOC_MIN = 80.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pref_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL,
    action TEXT NOT NULL,
    rating INTEGER DEFAULT 0,
    path TEXT DEFAULT '',
    title TEXT DEFAULT '',
    artist TEXT DEFAULT '',
    album TEXT DEFAULT '',
    source TEXT DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_fp ON feedback_events(fingerprint, id);
CREATE TABLE IF NOT EXISTS dislike_archive (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL,
    path_at_time TEXT DEFAULT '',
    title TEXT DEFAULT '',
    artist TEXT DEFAULT '',
    album TEXT DEFAULT '',
    source TEXT DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dislike_archive_fp ON dislike_archive(fingerprint);
CREATE TABLE IF NOT EXISTS embeddings (
    fingerprint TEXT NOT NULL,
    encoder TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vec BLOB NOT NULL,
    profile TEXT DEFAULT '{}',
    created_at REAL NOT NULL,
    PRIMARY KEY (fingerprint, encoder)
);
CREATE TABLE IF NOT EXISTS semantic_embeddings (
    fingerprint TEXT NOT NULL,
    model TEXT NOT NULL,
    version TEXT NOT NULL,
    tag_count INTEGER NOT NULL DEFAULT 521,
    scores TEXT NOT NULL DEFAULT '[]',
    max_scores TEXT NOT NULL DEFAULT '[]',
    concepts TEXT NOT NULL DEFAULT '{}',
    frames INTEGER NOT NULL DEFAULT 0,
    windows INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    PRIMARY KEY (fingerprint, model, version)
);
CREATE TABLE IF NOT EXISTS semantic_models (
    model TEXT NOT NULL,
    version TEXT NOT NULL,
    tag_count INTEGER NOT NULL,
    concept_count INTEGER NOT NULL,
    license TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    PRIMARY KEY (model, version)
);
CREATE TABLE IF NOT EXISTS models (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version TEXT NOT NULL,
    encoder TEXT NOT NULL,
    weights TEXT NOT NULL,
    meta TEXT NOT NULL,
    summary_text TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'main',
    status TEXT NOT NULL DEFAULT 'published',
    train_tracks TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS analysis_cache (
    cache_key TEXT PRIMARY KEY,
    dir TEXT NOT NULL,
    include_subdirs INTEGER NOT NULL,
    model_id INTEGER NOT NULL,
    result TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS offline_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dir TEXT NOT NULL,
    include_subdirs INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'waiting',
    progress_done INTEGER NOT NULL DEFAULT 0,
    progress_total INTEGER NOT NULL DEFAULT 0,
    model_id INTEGER NOT NULL DEFAULT 0,
    model_version TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    started_at REAL NOT NULL DEFAULT 0,
    finished_at REAL NOT NULL DEFAULT 0,
    UNIQUE(dir, include_subdirs)
);
"""


def _log(msg: str) -> None:
    try:
        with open(os.path.join(DATA_DIR, "ac2.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "pref: " + msg + "\n")
    except Exception:
        pass


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(PREF_DB_FILE), exist_ok=True)
    c = sqlite3.connect(PREF_DB_FILE, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


def _init_db() -> None:
    try:
        with _conn() as c:
            c.executescript(_SCHEMA)
            # 多模型字段迁移：旧库补充 name/kind/status/train_tracks/updated_at
            cols = {r["name"] for r in c.execute("PRAGMA table_info(models)").fetchall()}
            for col, ddl in (
                ("name", "TEXT NOT NULL DEFAULT ''"),
                ("kind", "TEXT NOT NULL DEFAULT 'main'"),
                ("status", "TEXT NOT NULL DEFAULT 'published'"),
                ("train_tracks", "TEXT NOT NULL DEFAULT '[]'"),
                ("updated_at", "REAL NOT NULL DEFAULT 0"),
            ):
                if col not in cols:
                    c.execute("ALTER TABLE models ADD COLUMN %s %s" % (col, ddl))
    except Exception as e:
        _log("init db failed: %s" % e)


_init_db()


# ---------------------------------------------------------------------------
# 路径 / 指纹 / 元数据
# ---------------------------------------------------------------------------

def _norm_local_dir(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        ref = parse_ref(raw)
        if ref.kind == "dav":
            return ""
        p = ref.path
    except Exception:
        p = raw[6:] if raw.startswith("local:") else raw
    try:
        return os.path.abspath(os.path.expanduser(p)).rstrip(os.sep) or os.sep
    except Exception:
        return ""


def _norm_local_file(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.startswith("dav:"):
        return ""
    if raw.startswith("local:"):
        raw = raw[6:]
    try:
        return os.path.abspath(os.path.expanduser(raw))
    except Exception:
        return ""


def _under(path: str, root: str) -> bool:
    if not path or not root:
        return False
    p = os.path.abspath(path)
    r = os.path.abspath(root).rstrip(os.sep) or os.sep
    if r == os.sep:
        return p.startswith(os.sep)
    return p == r or p.startswith(r + os.sep)


def _allowed_roots() -> List[str]:
    roots = [DEFAULT_ROOT]
    for x in PUBLIC_PREFIXES:
        if x and x not in roots:
            roots.append(x)
    try:
        from .library import library
        for d in library.dirs():
            if d and d not in roots:
                roots.append(d)
    except Exception:
        pass
    return [r for r in roots if r]


def _allowed_local_path(path: str) -> bool:
    if not path:
        return False
    return any(_under(path, r) for r in _allowed_roots())


def stable_fingerprint(path: str) -> str:
    """稳定曲目指纹：大小 + 头/中/尾各 128KB 内容哈希。

    移动文件、改名不会改变指纹；删除文件后仍可用于关联封存记录和
    embedding 归档。
    """
    st = os.stat(path)
    size = int(st.st_size)
    chunk = 128 * 1024
    h = hashlib.sha1()
    h.update(str(size).encode("ascii"))
    with open(path, "rb") as f:
        for pos in (0, max(0, size // 2 - chunk // 2), max(0, size - chunk)):
            f.seek(pos)
            h.update(f.read(chunk))
    return h.hexdigest()


def _style_tags(profile: Optional[Dict[str, Any]], semantic_profile: Optional[Dict[str, Any]],
                limit: int = 6) -> List[str]:
    """把音乐语义概念与声学质感归纳成普通用户看得懂的自然语言风格标签。

    不使用 BPM 等没有情感含义的数字；优先预训练 YAMNet 概念（乐器/曲风/人声），
    再用声学特征补充质感、动态、节奏疏密和调性色彩。
    """
    tags: List[str] = []

    def add(label: Any) -> None:
        t = str(label or "").strip()
        if t and t not in tags and len(tags) < limit:
            tags.append(t)

    # 1) 预训练音乐语义概念（按 Music 主类概率归一化后的相对占比）
    rel: List[float] = []
    try:
        if semantic_profile:
            rel = list(semantic_lib.concepts_from_profile(semantic_profile, relative=True))
            concepts = list(getattr(semantic_lib, "CONCEPTS", []) or [])
            pairs = sorted(
                [(float(rel[i]) if i < len(rel) else 0.0, concepts[i].get("label"))
                 for i in range(min(len(rel), len(concepts)))],
                key=lambda x: x[0], reverse=True,
            )
            for score, label in pairs:
                if score >= 0.02:
                    add(label)
                if len(tags) >= 3:
                    break
            if not tags and pairs and pairs[0][0] > 0.001:
                add(pairs[0][1])
    except Exception:
        pass

    # 2) 声学质感/动态/节奏/调性色彩（全部为自然语言，不输出 BPM）
    p = profile or {}
    def fv(key: str, default: float = 0.0) -> float:
        try:
            v = p.get(key, default)
            return float(default if v is None else v)
        except Exception:
            return float(default)
    energy = fv("energy")
    bass = fv("bass")
    brightness = fv("brightness")
    dynamics = fv("dynamics")
    rhythm = fv("rhythm")
    flatness = fv("flatness", 0.45)
    harmonicity = 1.0 - flatness
    percussive = fv("percussive")
    speech_mod = fv("speech_mod")
    key_strength = fv("key_strength")
    mode_major = fv("mode_major", 0.5)

    if bass >= 0.40:
        add("低频厚重")
    elif bass <= 0.18 and p:
        add("低频轻盈")
    if brightness >= 0.30:
        add("音色明亮")
    elif brightness <= 0.10 and p:
        add("音色偏暗柔和")
    if dynamics >= 0.38:
        add("动态起伏明显")
    elif dynamics <= 0.12 and p:
        add("动态平缓")
    if rhythm >= 0.55:
        add("节奏密集")
    elif rhythm <= 0.18 and p:
        add("节奏舒缓")
    if flatness >= 0.55:
        add("质感粗粝")
    elif harmonicity >= 0.72 and p:
        add("质感平滑")
    if percussive >= 0.42:
        add("打击感突出")
    if speech_mod >= 0.32:
        add("口语化律动")
    if energy >= 0.48:
        add("能量充沛")
    elif energy <= 0.16 and p:
        add("能量克制")
    if key_strength >= 0.52:
        add("调性清晰")
    elif key_strength and key_strength <= 0.24:
        add("调性游离")
    if key_strength >= 0.30:
        if mode_major >= 0.62:
            add("偏大调色彩")
        elif mode_major <= 0.38:
            add("偏小调色彩")

    # 3) 人声/器乐倾向（能直接回应用户喜欢的“管弦/纯音乐”或排斥的“说唱/人声”）
    try:
        concepts = list(getattr(semantic_lib, "CONCEPTS", []) or [])
        idx = {str(c.get("key")): i for i, c in enumerate(concepts)}
        vocal_keys = ("singing", "choir", "rapping", "speech")
        vocal = sum(float(rel[idx[k]]) if k in idx and idx[k] < len(rel) else 0.0 for k in vocal_keys)
        if rel:
            if vocal >= 0.03:
                add("有人声倾向")
            else:
                add("器乐/纯音乐倾向")
    except Exception:
        pass

    if not tags:
        add("器乐质感")
    return tags[:max(1, int(limit))]


def _row_style_tags(row: Dict[str, Any]) -> List[str]:
    """读取已保存的风格标签；旧缓存没有 styleTags 时回退到 topConcepts 的标签。"""
    tags = row.get("styleTags")
    if isinstance(tags, list):
        out = [str(x).strip() for x in tags if str(x or "").strip()]
        if out:
            return out
    out = []
    for c in row.get("topConcepts") or []:
        if isinstance(c, dict):
            label = str(c.get("label") or "").strip()
            if label and label not in out:
                out.append(label)
    return out[:6]


def _tag_counts_for_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    counts: Dict[str, int] = {}
    for row in rows or []:
        if not isinstance(row, dict) or row.get("pending"):
            continue
        for tag in _row_style_tags(row):
            counts[tag] = counts.get(tag, 0) + 1
    return [{"tag": k, "count": v} for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


_REPORT_CONCEPT_GROUP_CACHE: Optional[List[Dict[str, Any]]] = None


def _report_concept_groups() -> List[Dict[str, Any]]:
    """理解报告展示用的概念分组（仅展示层合并，不改模型的 23 维概念特征）。

    YAMNet 概念里有些维度标签高度重叠，直接当成分构成会重复计算：
    - 「强节奏打击感」的标签几乎是「鼓组/打击乐」的子集；
    - 「古典」的标签是「管弦/古典配乐」的子集；
    - 「合成器/电子音色」与「管风琴/风琴」共享 Electronic organ / Hammond organ。
    展示时把它们各合并为一组（组内取最大值），其余概念各自成组。
    """
    global _REPORT_CONCEPT_GROUP_CACHE
    if _REPORT_CONCEPT_GROUP_CACHE is not None:
        return _REPORT_CONCEPT_GROUP_CACHE
    try:
        keys = semantic_lib.concept_keys()
        labels = semantic_lib.concept_labels()
    except Exception:
        keys, labels = [], []
    idx = {k: i for i, k in enumerate(keys)}
    merged_defs = [
        ("鼓组/打击乐", ["drums", "percussive"]),
        ("管弦/古典配乐", ["orchestra", "classical"]),
        ("合成器/键盘音色", ["synth", "organ"]),
    ]
    groups: List[Dict[str, Any]] = []
    used = set()
    for lab, members in merged_defs:
        mi = [idx[m] for m in members if m in idx]
        if mi:
            used.update(mi)
            groups.append({"key": "_".join(members), "label": lab, "members": mi})
    for i, k in enumerate(keys):
        if i in used:
            continue
        groups.append({"key": k, "label": labels[i] if i < len(labels) else k, "members": [i]})
    _REPORT_CONCEPT_GROUP_CACHE = groups
    return groups


def _collapse_report_concepts(vec: List[float]) -> List[float]:
    """把 23 维概念向量折叠成展示分组向量（组内取最大值）。"""
    out: List[float] = []
    for g in _report_concept_groups():
        vals = [float(vec[i]) for i in g["members"] if i < len(vec)]
        out.append(max(vals) if vals else 0.0)
    return out


def _track_snapshot(path: str) -> Dict[str, Any]:
    name = os.path.basename(path)
    out = {
        "path": local_uri(path),
        "name": name,
        "title": os.path.splitext(name)[0],
        "artist": "", "album": "", "albumArtist": "", "genre": "", "year": "",
        "composer": "", "track": "", "disc": "", "duration": 0.0,
        "format": os.path.splitext(name)[1].lower().lstrip("."),
        "bitrate": 0, "sampleRate": 0, "channels": 0,
        "folder": os.path.basename(os.path.dirname(path)),
        "hasCover": False, "indexed": False,
    }
    try:
        from .library import library, _probe
        with library._conn() as c:
            row = c.execute("SELECT * FROM tracks WHERE path=?", (path,)).fetchone()
            if row is None:
                row = c.execute("SELECT * FROM tracks WHERE path=? COLLATE NOCASE", (path,)).fetchone()
        if row is not None:
            out.update({
                "path": local_uri(row["path"]),
                "dir": local_uri(row["dir"]),
                "name": row["name"],
                "title": row["title"] or os.path.splitext(row["name"])[0],
                "artist": row["artist"] or "",
                "album": row["album"] or "",
                "albumArtist": row["album_artist"] or "",
                "genre": row["genre"] or "",
                "year": row["year"] or "",
                "composer": row["composer"] or "",
                "track": row["track"] or "",
                "disc": row["disc"] or "",
                "duration": float(row["duration"] or 0),
                "format": row["format"] or out["format"],
                "bitrate": int(row["bitrate"] or 0),
                "sampleRate": int(row["sample_rate"] or 0),
                "channels": int(row["channels"] or 0),
                "folder": row["folder"] or out["folder"],
                "hasCover": bool(row["has_cover"]),
                "indexed": True,
            })
            return out
        p = _probe(path)
        out.update({
            "title": p.get("title") or out["title"],
            "artist": p.get("artist") or "", "album": p.get("album") or "",
            "albumArtist": p.get("album_artist") or "", "genre": p.get("genre") or "",
            "year": p.get("year") or "", "composer": p.get("composer") or "",
            "track": p.get("track") or "", "disc": p.get("disc") or "",
            "duration": float(p.get("duration") or 0),
            "format": p.get("format") or out["format"],
            "bitrate": int(p.get("bitrate") or 0),
            "sampleRate": int(p.get("sample_rate") or 0),
            "channels": int(p.get("channels") or 0),
            "hasCover": bool(p.get("has_cover")),
            "dir": local_uri(os.path.dirname(path)),
        })
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# 音频特征（纯 Python，固定编码器）
# ---------------------------------------------------------------------------

def _fft(re: List[float], im: List[float]) -> None:
    n = len(re)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            re[i], re[j] = re[j], re[i]
            im[i], im[j] = im[j], im[i]
    length = 2
    while length <= n:
        ang = -2.0 * math.pi / length
        wlen_r, wlen_i = math.cos(ang), math.sin(ang)
        half = length >> 1
        for i in range(0, n, length):
            wr, wi = 1.0, 0.0
            for k in range(i, i + half):
                ur, ui = re[k], im[k]
                vr = re[k + half] * wr - im[k + half] * wi
                vi = re[k + half] * wi + im[k + half] * wr
                re[k], im[k] = ur + vr, ui + vi
                re[k + half], im[k + half] = ur - vr, ui - vi
                nr = wr * wlen_r - wi * wlen_i
                wi = wr * wlen_i + wi * wlen_r
                wr = nr
        length <<= 1


def _read_wav_pcm(raw: bytes, out_rate: int = 8000, max_sec: int = 24) -> List[int]:
    idx = raw.find(b"data")
    if idx < 0 or idx + 8 > len(raw):
        return []
    pcm = raw[idx + 8:]
    samples = array.array("h")
    try:
        samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    except Exception:
        return []
    max_n = out_rate * max_sec
    return list(samples[:max_n])


def _wav_pcm_python(path: str, out_rate: int = 8000, max_sec: int = 24) -> List[int]:
    try:
        with wave.open(path, "rb") as w:
            nch = max(1, w.getnchannels())
            sw = w.getsampwidth()
            fr = w.getframerate() or out_rate
            n = min(w.getnframes(), int(fr * max_sec))
            raw = w.readframes(n)
            if sw != 2:
                return []
            a = array.array("h")
            a.frombytes(raw[: len(raw) - (len(raw) % 2)])
            if nch == 1:
                mono = list(a)
            else:
                mono = []
                for i in range(0, len(a) - nch + 1, nch):
                    mono.append(int(sum(a[i:i + nch]) / nch))
            if fr != out_rate and mono:
                step = fr / out_rate
                out = []
                x = 0.0
                while int(x) < len(mono) and len(out) < out_rate * max_sec:
                    out.append(mono[int(x)])
                    x += step
                return out
            return mono[: out_rate * max_sec]
    except Exception:
        return []


def _audio_duration_sec(path: str) -> float:
    try:
        from .meta import probe_file_detail
        d = probe_file_detail(path)
        return float((d.get("audio") or {}).get("duration") or
                     (d.get("format") or {}).get("duration") or 0.0)
    except Exception:
        return 0.0


def _read_wav_pcm_windows(raw: bytes, windows: List[Tuple[float, float]],
                          out_rate: int = 8000) -> List[int]:
    """从一次解码得到的完整 WAV 字节里抽取多个时间窗口，返回拼接后的 PCM。

    长曲只做一次 ffmpeg 解码，避免为 20 个窗口启动 20 次进程；Python 只保留
    抽样后的样本，不把整首数分钟的 PCM 全部转成 Python int 列表。
    """
    idx = raw.find(b"data")
    if idx < 0 or idx + 8 > len(raw):
        return []
    pcm = raw[idx + 8:]
    samples = array.array("h")
    try:
        samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    except Exception:
        return []
    out = array.array("h")
    total = len(samples)
    for st, en in windows:
        a = max(0, int(float(st) * out_rate))
        b = min(total, int(float(en) * out_rate))
        if b > a:
            out.extend(samples[a:b])
    return out


def _sample_windows(dur: float) -> List[Tuple[float, float]]:
    """按曲目时长给出覆盖全曲的抽样窗口。

    - <=32 秒：直接分析全曲；
    - 32 秒 ~ 3 分钟：每 5 秒窗口、约 8 秒一步的高密度间隔抽样，均匀铺满
      从头到尾的整首曲目，而不是只取开头/中间/结尾 3 段；
    - >3 分钟：固定最多 24 段 × 4 秒（96 秒预算），等间距覆盖全曲。
    """
    if dur <= 0:
        return []
    if dur <= 32.0:
        return [(0.0, dur)]
    if dur <= SAMPLE_DENSE_MAX_SEC:
        win = 5.0
        stride = 8.0
        count = int(math.ceil((dur - win) / stride)) + 1
        count = max(4, min(SAMPLE_MAX_WINDOWS, count))
        max_by_budget = max(1, int(SAMPLE_BUDGET_SEC // win))
        count = min(count, max_by_budget)
    else:
        win = 4.0
        count = SAMPLE_MAX_WINDOWS
    span = max(0.0, dur - win)
    starts = [span * i / max(1, count - 1) for i in range(count)]
    return [(st, min(dur, st + win)) for st in starts]


def _decode_pcm(path: str) -> Tuple[List[int], str]:
    """全曲高密度间隔抽样解码，覆盖主歌/副歌/桥段等曲子内核。"""
    dur = _audio_duration_sec(path)
    windows = _sample_windows(dur) if dur > 0 else []
    try:
        if ffbin.available():
            if windows:
                # 一次解码整首曲目，再在 Python 里只抽取等间距窗口。
                # 相比逐窗口启动 ffmpeg，既能看到全曲内核，也减少进程开销。
                cmd = ffbin.cmd(
                    "-v", "error", "-nostdin", "-i", path, "-vn",
                    "-ac", "1", "-ar", "8000", "-f", "wav", "-",
                )
                try:
                    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       timeout=120, env=ffbin.ENV)
                    pcm = _read_wav_pcm_windows(p.stdout or b"", windows, out_rate=8000)
                    if pcm:
                        total_sec = sum(en - st for st, en in windows)
                        return pcm, "ffmpeg-dense-%d-%ds" % (len(windows), int(round(total_sec)))
                except Exception as e:
                    _log("dense decode failed %s: %s" % (os.path.basename(path), e))
            # 兜底：时长探测失败时仍读取开头 24 秒，保证流程不中断。
            cmd = ffbin.cmd(
                "-v", "error", "-nostdin", "-i", path, "-vn",
                "-ac", "1", "-ar", "8000", "-t", "24", "-f", "wav", "-",
            )
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=60, env=ffbin.ENV)
            pcm = _read_wav_pcm(p.stdout or b"")
            if pcm:
                return pcm, "ffmpeg"
    except Exception as e:
        _log("decode ffmpeg failed %s: %s" % (os.path.basename(path), e))
    if path.lower().endswith(".wav"):
        pcm = _wav_pcm_python(path, max_sec=32)
        if pcm:
            return pcm, "wave"
    return [], ""


_MEL_FB_CACHE: Optional[List[List[float]]] = None


def _mel_fb(n_mels: int = 24, n_fft: int = 512, sr: int = 8000) -> List[List[float]]:
    global _MEL_FB_CACHE
    if _MEL_FB_CACHE is not None and len(_MEL_FB_CACHE) == n_mels:
        return _MEL_FB_CACHE
    def hz2mel(f):
        return 2595.0 * math.log10(1.0 + f / 700.0)
    def mel2hz(m):
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)
    lo, hi = hz2mel(50.0), hz2mel(sr / 2.0)
    pts = [mel2hz(lo + (hi - lo) * i / (n_mels + 1)) for i in range(n_mels + 2)]
    bins = [int(round(p * n_fft / sr)) for p in pts]
    fb = []
    for i in range(n_mels):
        f = [0.0] * (n_fft // 2 + 1)
        left, center, right = bins[i], bins[i + 1], bins[i + 2]
        if right <= left:
            right = left + 1
        for k in range(max(0, left), min(len(f), right + 1)):
            if k <= center:
                f[k] = (k - left) / float(max(1, center - left))
            else:
                f[k] = (right - k) / float(max(1, right - center))
        fb.append(f)
    _MEL_FB_CACHE = fb
    return fb


def _dct13(log_mel: List[float], out_n: int = 13) -> List[float]:
    n = len(log_mel)
    out = []
    for k in range(out_n):
        v = 0.0
        for i, x in enumerate(log_mel):
            v += x * math.cos(math.pi * k * (i + 0.5) / n)
        out.append(v)
    return out


_KR_MAJOR = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
_KR_MINOR = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]


def _corr(a: List[float], b: List[float]) -> float:
    n = max(1, min(len(a), len(b)))
    ma = sum(a[:n]) / n
    mb = sum(b[:n]) / n
    num = sum((a[i] - ma) * (b[i] - mb) for i in range(n))
    da = math.sqrt(sum((a[i] - ma) ** 2 for i in range(n))) or 1e-9
    db = math.sqrt(sum((b[i] - mb) ** 2 for i in range(n))) or 1e-9
    return num / (da * db)


def _estimate_key(chroma: List[float]) -> Tuple[str, float, float]:
    if not chroma or sum(chroma) <= 1e-9:
        return "major", 0.0, 0.5
    best_major = -1.0
    best_minor = -1.0
    for root in range(12):
        maj = [_KR_MAJOR[(i - root) % 12] for i in range(12)]
        mnr = [_KR_MINOR[(i - root) % 12] for i in range(12)]
        best_major = max(best_major, _corr(chroma, maj))
        best_minor = max(best_minor, _corr(chroma, mnr))
    if best_major >= best_minor:
        return "major", max(0.0, min(1.0, best_major)), max(0.0, min(1.0, (best_major - best_minor) * 2.5 + 0.5))
    return "minor", max(0.0, min(1.0, best_minor)), max(0.0, min(1.0, 0.5 + (best_minor - best_major) * 2.5))


def _fallback_embedding(path: str) -> Optional[Tuple[List[float], Dict[str, Any]]]:
    """极少数解码失败场景：用已有波形峰值兜底，至少保证流程可继续。"""
    try:
        from .waveform import compute_wave_peaks
        peaks = compute_wave_peaks(path, 128)
    except Exception:
        peaks = []
    if not peaks:
        return None
    n = max(1, len(peaks))
    mean = sum(peaks) / n
    ordered = sorted(peaks)
    p20 = ordered[int(n * 0.2)]
    p90 = ordered[min(n - 1, int(n * 0.9))]
    energy = max(0.0, min(1.0, mean))
    dynamics = max(0.0, min(1.0, p90 - p20))
    changes = sum(1 for i in range(1, n) if abs(peaks[i] - peaks[i - 1]) > 0.04)
    rhythm = max(0.0, min(1.0, changes / max(1, n * 0.35)))
    profile = {
        "energy": energy, "brightness": 0.5, "bass": 0.35, "mids": 0.35,
        "highs": 0.30, "rhythm": rhythm, "dynamics": dynamics, "flux": 0.0,
        "zcr": 0.0, "flatness": 0.45, "harmonicity": 0.55, "percussive": rhythm * 0.4,
        "speech_mod": 0.0, "tempo": 0.0, "tempo_norm": 0.35, "beat": 0.0,
        "key_strength": 0.0, "key_mode": "major", "mode_major": 0.5, "contrast": 0.5,
        "energy_std": 0.0, "brightness_std": 0.0, "flux_std": 0.0,
        "flatness_std": 0.0, "zcr_std": 0.0, "chroma_entropy": 1.0,
        "chroma_peak": 1.0 / 12.0, "onset_std": 0.0,
        "mfcc": [0.0] * 13, "mel": [0.5] * 24, "chroma": [1.0 / 12.0] * 12,
        "decode_mode": "peaks",
    }
    return _encode_vector(_features_to_input(profile)), profile


def _features_to_input(p: Dict[str, Any]) -> List[float]:
    def pad_list(key, n, default=0.0):
        arr = list(p.get(key) or [])
        arr = [float(x) for x in arr[:n]]
        while len(arr) < n:
            arr.append(default)
        return arr
    scalars = [
        float(p.get("energy", 0)), float(p.get("brightness", 0)),
        float(p.get("bass", 0)), float(p.get("mids", 0)), float(p.get("highs", 0)),
        float(p.get("dynamics", 0)), float(p.get("rhythm", 0)), float(p.get("flux", 0)),
        float(p.get("zcr", 0)), float(p.get("flatness", 0.5)),
        float(p.get("harmonicity", 0.5)), float(p.get("percussive", 0)),
        float(p.get("speech_mod", 0)), float(p.get("tempo_norm", 0.35)),
        float(p.get("beat", 0)), float(p.get("key_strength", 0)),
        float(p.get("mode_major", 0.5)), float(p.get("contrast", 0.5)),
    ]
    temporal = [
        float(p.get("energy_std", 0)), float(p.get("brightness_std", 0)),
        float(p.get("flux_std", 0)), float(p.get("flatness_std", 0)),
        float(p.get("zcr_std", 0)), float(p.get("chroma_entropy", 1.0)),
        float(p.get("chroma_peak", 1.0 / 12.0)), float(p.get("onset_std", 0)),
    ]
    vec = (pad_list("mfcc", 13, 0.0) + pad_list("mel", 24, 0.5) +
           pad_list("chroma", 12, 1.0 / 12.0) + scalars + temporal)
    # 固定长度 75，保证 encoder 版本内向量空间一致。
    while len(vec) < ENCODER_IN_DIM:
        vec.append(0.0)
    return vec[:ENCODER_IN_DIM]


_ENC_W: Optional[List[List[float]]] = None


def _enc_weights() -> List[List[float]]:
    global _ENC_W
    if _ENC_W is None:
        rng = random.Random(20261228)
        _ENC_W = [[rng.uniform(-0.12, 0.12) for _ in range(ENCODER_IN_DIM)] for _ in range(EMB_DIM_MAX)]
    return _ENC_W


def _encode_vector(x: List[float]) -> List[float]:
    out = []
    for wi in _enc_weights():
        s = 0.0
        for a, b in zip(wi, x):
            s += a * b
        out.append(math.tanh(s))
    norm = math.sqrt(sum(v * v for v in out)) or 1.0
    return [v / norm for v in out]


def extract_embedding(path: str) -> Tuple[List[float], Dict[str, Any]]:
    pcm, mode = _decode_pcm(path)
    if not pcm:
        fb = _fallback_embedding(path)
        if fb is not None:
            return fb
        raise RuntimeError("无法读取音频内容")
    sr = 8000.0
    frame = 512
    hop = 512
    w = [0.5 - 0.5 * math.cos(2.0 * math.pi * i / (frame - 1)) for i in range(frame)]
    mel_fb = _mel_fb(24, frame, 8000)
    rms_list: List[float] = []
    centroid_list: List[float] = []
    zcr_list: List[float] = []
    flux_list: List[float] = []
    flat_list: List[float] = []
    contrast_list: List[float] = []
    onset_env: List[float] = []
    mel_acc = [0.0] * 24
    chroma_acc = [0.0] * 12
    band_low = band_mid = band_high = 0.0
    prev_mag = [0.0] * (frame // 2 + 1)
    prev_energy = 0.0
    onsets = 0
    frames = 0
    inv_bin_hz = sr / frame
    for start in range(0, max(0, len(pcm) - frame), hop):
        seg = pcm[start:start + frame]
        if len(seg) < frame:
            break
        re = [0.0] * frame
        im = [0.0] * frame
        e = 0.0
        zc = 0
        prev_s = seg[0]
        for i, sv in enumerate(seg):
            v = sv / 32768.0
            re[i] = v * w[i]
            e += v * v
            if (sv >= 0) != (prev_s >= 0):
                zc += 1
            prev_s = sv
        rms = math.sqrt(e / frame)
        if frames and rms > prev_energy * 1.25 + 0.006:
            onsets += 1
        prev_energy = rms
        _fft(re, im)
        power = [0.0] * (frame // 2 + 1)
        mag = [0.0] * (frame // 2 + 1)
        for k in range(frame // 2 + 1):
            pw = re[k] * re[k] + im[k] * im[k]
            power[k] = pw
            mag[k] = math.sqrt(pw)
        sum_mag = sum(mag[1:]) + 1e-9
        centroid = sum(k * mag[k] for k in range(1, frame // 2 + 1)) / sum_mag * inv_bin_hz
        flux_pos = 0.0
        flux_all = 0.0
        for k in range(1, frame // 2 + 1):
            d = mag[k] - prev_mag[k]
            flux_all += abs(d)
            if d > 0:
                flux_pos += d
            freq = k * inv_bin_hz
            if 55.0 <= freq <= 3000.0:
                midi = 69.0 + 12.0 * math.log2(freq / 440.0)
                chroma_acc[int(round(midi)) % 12] += power[k]
            if freq < 200.0:
                band_low += power[k]
            elif freq < 2500.0:
                band_mid += power[k]
            else:
                band_high += power[k]
        prev_mag = mag
        # 24 维对数梅尔频带能量
        for mi, filt in enumerate(mel_fb):
            me = 0.0
            for k in range(1, frame // 2 + 1):
                if filt[k]:
                    me += power[k] * filt[k]
            mel_acc[mi] += math.log(me + 1e-10)
        # 谱平坦度 / 音调集中度
        p_slice = power[1:]
        am = sum(p_slice) / max(1, len(p_slice))
        gm = math.exp(sum(math.log(x + 1e-12) for x in p_slice) / max(1, len(p_slice)))
        flat = gm / (am + 1e-12)
        top = sum(sorted(p_slice, reverse=True)[:8])
        contrast = top / (sum(p_slice) + 1e-12)
        rms_list.append(rms)
        centroid_list.append(centroid)
        zcr_list.append(zc / frame)
        flux_list.append(flux_all / sum_mag)
        flat_list.append(flat)
        contrast_list.append(contrast)
        onset_env.append(flux_pos / sum_mag)
        if frames:
            pass
        frames += 1
    if frames == 0:
        fb = _fallback_embedding(path)
        if fb is not None:
            return fb
        raise RuntimeError("音频时长过短")

    def mean(xs):
        return sum(xs) / len(xs) if xs else 0.0

    def std(xs, fallback=0.0):
        if not xs:
            return fallback
        mu = mean(xs)
        return math.sqrt(sum((x - mu) * (x - mu) for x in xs) / len(xs))

    mean_rms = mean(rms_list)
    ordered = sorted(rms_list)
    p20 = ordered[int(len(ordered) * 0.2)]
    p90 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))]
    energy = max(0.0, min(1.0, mean_rms / 0.24))
    dynamics = max(0.0, min(1.0, (p90 - p20) / 0.22))
    brightness = max(0.0, min(1.0, mean(centroid_list) / 3000.0))
    total_band = band_low + band_mid + band_high or 1.0
    bass = max(0.0, min(1.0, band_low / total_band))
    mids = max(0.0, min(1.0, band_mid / total_band))
    highs = max(0.0, min(1.0, band_high / total_band))
    rhythm = max(0.0, min(1.0, onsets / max(1.0, frames * 0.55)))
    mean_flux = mean(flux_list)
    flatness = max(0.0, min(1.0, mean(flat_list) * 4.0))
    harmonicity = 1.0 - flatness
    percussive = max(0.0, min(1.0, mean(onset_env) * 4.5))

    # 3-8Hz 语音/说唱式包络调制占比
    vals = rms_list
    n_vals = len(vals)
    speech_mod = 0.0
    if n_vals >= 16:
        mu = sum(vals) / n_vals
        env = [v - mu for v in vals]
        env_rms = math.sqrt(sum(v * v for v in env) / n_vals)
        cv = env_rms / (abs(mu) + 1e-9)
        # 近似恒定的纯音/持续长音不应被当成“口语化节奏”；调制深度足够才计入。
        if cv >= 0.045:
            total_pow = sum(v * v for v in env) * n_vals / 2.0 + 1e-12
            mod_pow = 0.0
            fr = sr / hop
            for f in (2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 6.0, 7.0, 8.0):
                re_s = sum(env[i] * math.cos(2.0 * math.pi * f * i / fr) for i in range(n_vals))
                im_s = sum(env[i] * math.sin(2.0 * math.pi * f * i / fr) for i in range(n_vals))
                mod_pow += re_s * re_s + im_s * im_s
            speech_mod = max(0.0, min(1.0, mod_pow / total_pow * 1.6 * min(1.0, cv * 4.0)))

    # 速度/节拍强度：对 onset 包络做自相关（约 47-187 BPM）
    tempo = 0.0
    beat = 0.0
    if len(onset_env) >= 24:
        mu = sum(onset_env) / len(onset_env)
        oe = [max(0.0, v - mu) for v in onset_env]
        norm0 = sum(v * v for v in oe) + 1e-12
        best_corr, best_lag = 0.0, 0
        for lag in range(6, 21):
            if lag >= len(oe) - 2:
                break
            corr = sum(oe[i] * oe[i + lag] for i in range(len(oe) - lag)) / norm0
            if corr > best_corr:
                best_corr, best_lag = corr, lag
        beat = max(0.0, min(1.0, best_corr))
        if best_lag:
            tempo = 60.0 * (sr / hop) / best_lag
    tempo_norm = max(0.0, min(1.0, (tempo - 50.0) / 130.0)) if tempo else 0.35

    # 24 个对数梅尔能量中心化后转 MFCC 13 维
    mean_mels = [x / max(1, frames) for x in mel_acc]
    mel_mean = sum(mean_mels) / len(mean_mels)
    mel_centered = [x - mel_mean for x in mean_mels]
    mfcc_raw = _dct13(mel_centered, 13)
    mfcc = [max(-1.0, min(1.0, (v / 8.0))) for v in mfcc_raw]
    # mel 形状映射到 [0,1]，保留相对音色包络而不是绝对响度
    mel_norm = [max(0.0, min(1.0, (v + 4.0) / 8.0)) for v in mel_centered]

    chroma_total = sum(chroma_acc) or 1.0
    chroma = [max(0.0, min(1.0, v / chroma_total)) for v in chroma_acc]
    key_mode, key_strength, mode_major = _estimate_key(chroma)
    contrast = max(0.0, min(1.0, mean(contrast_list) * 2.0))

    # 全曲抽样带来的时间变化特征：区分“整首平稳”与“主歌/副歌/高潮起伏明显”的曲目。
    energy_std = max(0.0, min(1.0, std(rms_list) / 0.24))
    brightness_std = max(0.0, min(1.0, std(centroid_list) / 3000.0))
    flux_std = max(0.0, min(1.0, std(flux_list)))
    flatness_std = max(0.0, min(1.0, std(flat_list) * 4.0))
    zcr_std = max(0.0, min(1.0, std(zcr_list) * 4.0))
    chroma_entropy = 1.0
    chroma_peak = max(chroma) if chroma else 1.0 / 12.0
    probs = [v / (sum(chroma) or 1.0) for v in chroma]
    ent = -sum(pr * math.log2(pr) for pr in probs if pr > 1e-9)
    if ent > 0:
        chroma_entropy = max(0.0, min(1.0, ent / math.log2(12.0)))
    onset_std = max(0.0, min(1.0, std(onset_env) * 4.5))

    profile = {
        "energy": round(energy, 5), "brightness": round(brightness, 5),
        "bass": round(bass, 5), "mids": round(mids, 5), "highs": round(highs, 5),
        "dynamics": round(dynamics, 5), "rhythm": round(rhythm, 5),
        "flux": round(mean_flux, 5), "zcr": round(mean(zcr_list), 5),
        "flatness": round(flatness, 5), "harmonicity": round(harmonicity, 5),
        "percussive": round(percussive, 5), "speech_mod": round(speech_mod, 5),
        "tempo": round(tempo, 1), "tempo_norm": round(tempo_norm, 5),
        "beat": round(beat, 5), "key_strength": round(key_strength, 5),
        "key_mode": key_mode, "mode_major": round(mode_major, 5),
        "contrast": round(contrast, 5),
        "energy_std": round(energy_std, 5), "brightness_std": round(brightness_std, 5),
        "flux_std": round(flux_std, 5), "flatness_std": round(flatness_std, 5),
        "zcr_std": round(zcr_std, 5), "chroma_entropy": round(chroma_entropy, 5),
        "chroma_peak": round(chroma_peak, 5), "onset_std": round(onset_std, 5),
        "mfcc": [round(v, 5) for v in mfcc],
        "mel": [round(v, 5) for v in mel_norm],
        "chroma": [round(v, 5) for v in chroma],
        "decode_mode": mode,
    }
    return _encode_vector(_features_to_input(profile)), profile


# ---------------------------------------------------------------------------
# 模型训练 / 推理（纯 Python 小 MLP）
# ---------------------------------------------------------------------------

def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def _pack_vec(v: List[float]) -> bytes:
    return array.array("f", v).tobytes()


def _unpack_vec(b: bytes) -> List[float]:
    a = array.array("f")
    a.frombytes(b or b"")
    return list(a)


def _adaptive_model_dims(n_samples: int) -> Tuple[int, int]:
    """按已标注样本量自适应决定声学输入维度与隐藏层宽度。

    存储的声学 embedding 始终为 128 维（上限）；样本少时只启用前 64/96 维和
    较小隐藏层，降低过拟合；样本变多后自动放宽到 128 维、最多 64 隐藏单元。
    返回 (acoustic_dim, hidden_dim)。
    """
    n = max(0, int(n_samples))
    if n < 24:
        return 64, 16
    if n < 64:
        return 96, 24
    if n < 160:
        return 128, 32
    if n < 400:
        return 128, 48
    return 128, 64


def _init_weights(seed: int, n_in: Optional[int] = None,
                  n_hidden: Optional[int] = None,
                  concept_dim: int = 0) -> Dict[str, Any]:
    n_in = int(n_in or EMB_DIM_MAX)
    n_hidden = int(n_hidden or HIDDEN_DIM)
    k = max(0, int(concept_dim or 0))
    rng = random.Random(seed)
    scale1 = math.sqrt(2.0 / (n_in + n_hidden))
    return {
        "n_in": n_in, "n_hidden": n_hidden,
        "acoustic_dim": max(0, n_in - k), "concept_dim": k,
        "n_hidden_max": HIDDEN_DIM_MAX,
        "W1": [[rng.uniform(-scale1, scale1) for _ in range(n_in)] for _ in range(n_hidden)],
        "b1": [0.0] * n_hidden,
        "W2": [[rng.uniform(-0.25, 0.25) for _ in range(n_hidden)] for _ in range(2)],
        "b2": [0.0, 0.0],
        # 概念瓶颈 skip：模型对每个音乐概念的喜好/排斥权重，报告直接读取。
        "skip_l": [0.0] * k, "skip_d": [0.0] * k,
    }


def _forward(weights: Dict[str, Any], x: List[float],
             concepts: Optional[List[float]] = None) -> Tuple[List[float], List[float]]:
    W1, b1, W2, b2 = weights["W1"], weights["b1"], weights["W2"], weights["b2"]
    h = []
    for j in range(len(W1)):
        s = b1[j]
        row = W1[j]
        for a, b in zip(row, x):
            s += a * b
        h.append(math.tanh(s))
    z = []
    for k in range(len(W2)):
        s = b2[k]
        row = W2[k]
        for a, b in zip(row, h):
            s += a * b
        z.append(s)
    if concepts:
        sl = weights.get("skip_l") or []
        sd = weights.get("skip_d") or []
        if sl:
            for j in range(min(len(concepts), len(sl))):
                z[0] += sl[j] * concepts[j]
        if sd:
            for j in range(min(len(concepts), len(sd))):
                z[1] += sd[j] * concepts[j]
    return h, z


def _predict(weights: Dict[str, Any], x: List[float],
             concepts: Optional[List[float]] = None) -> Tuple[float, float]:
    _, z = _forward(weights, x, concepts)
    return _sigmoid(z[0]), _sigmoid(z[1])


def _model_vote(kind: str, lp: float, dp: float, has_pos: bool, has_neg: bool) -> str:
    """统一模型投票职责：
    - 子模型 = 特定文件夹/风格口味的偏好推荐器：只投「喜欢」（推荐本风格）或弃权，绝不投「不喜欢」。
      训练时仍共享导入全部差评曲目作负样本，让子模型分清本风格与用户讨厌曲目的边界。
    - 主模型 = 整体喜好判断：负责整体「喜欢 / 不喜欢」，「不喜欢」只由主模型结合用户差评判定。
    """
    if kind == "sub":
        if has_pos and lp >= 0.55 and (not has_neg or lp >= dp):
            return "liked"
        return "uncertain"
    if has_neg and dp >= 0.55 and (not has_pos or dp >= lp):
        return "disliked"
    if has_pos and lp >= 0.55 and (not has_neg or lp > dp):
        return "liked"
    return "uncertain"


def _auto_main_name(n: Any) -> bool:
    t = str(n or "").strip()
    return (not t) or t == "原模型" or t == "主模型" or bool(re.match(r"^pref-\d{8}", t))


def _bucket_from_vote_counts(lv: int, dv: int) -> str:
    """dv 只可能来自主模型（子模型不投不喜欢）：
    主模型判不喜欢则整体归不喜欢（不被多个子模型多数票推翻）；
    否则只要有模型（主模型或风格子模型）正向推荐，就归喜欢。"""
    if int(dv or 0) > 0:
        return "disliked"
    if int(lv or 0) > 0:
        return "liked"
    return "uncertain"


def _prepare_feature_vec(sample: Dict[str, Any], acoustic_dim: int, concept_dim: int) -> Tuple[List[float], List[float]]:
    av = list(sample.get("vec") or [])[:acoustic_dim]
    if len(av) < acoustic_dim:
        av.extend([0.0] * (acoustic_dim - len(av)))
    cv = list(sample.get("concepts") or [])[:concept_dim]
    if len(cv) < concept_dim:
        cv.extend([0.0] * (concept_dim - len(cv)))
    return av + cv, cv


def _train_weights(samples: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    pos = [s for s in samples if s["kind"] == "like"]
    neg = [s for s in samples if s["kind"] == "dislike"]
    n_pos, n_neg = len(pos), len(neg)
    n_total = max(1, n_pos + n_neg)
    acoustic_dim, n_hidden = _adaptive_model_dims(n_total)
    concept_dim = semantic_lib.concept_dim()
    n_in = acoustic_dim + concept_dim
    weights = _init_weights(12345, n_in, n_hidden, concept_dim)
    W1, b1, W2, b2 = weights["W1"], weights["b1"], weights["W2"], weights["b2"]

    prepared = []
    for s in samples:
        x, cv = _prepare_feature_vec(s, acoustic_dim, concept_dim)
        prepared.append((s, x, cv))
    if not prepared:
        meta = {"encoder": MODEL_VERSION, "has_pos": False, "has_neg": False, "n_pos": 0, "n_neg": 0}
        return weights, meta

    w_pos = min(2.0, max(0.5, math.sqrt(n_total / (2.0 * max(1, n_pos))))) if n_pos else 0.0
    w_neg = min(2.0, max(0.5, math.sqrt(n_total / (2.0 * max(1, n_neg))))) if n_neg else 0.0
    epochs = 150 if n_total <= 200 else (110 if n_total <= 800 else 75)
    lr0 = 0.08
    for epoch in range(epochs):
        lr = lr0 / (1.0 + epoch * 0.012)
        gW1 = [[0.0] * n_in for _ in range(n_hidden)]
        gb1 = [0.0] * n_hidden
        gW2 = [[0.0] * n_hidden for _ in range(2)]
        gb2 = [0.0, 0.0]
        gskip_l = [0.0] * concept_dim
        gskip_d = [0.0] * concept_dim
        cache = []
        loss = 0.0
        for s, x, cv in prepared:
            h, z = _forward(weights, x, cv)
            zl, zd = z[0], z[1]
            pl, pd = _sigmoid(zl), _sigmoid(zd)
            dzl = dzd = 0.0
            if s["kind"] == "dislike":
                wt = w_neg / max(1.0, n_neg)
                target_l, target_d = 0.0, 1.0
            else:
                wt = w_pos / max(1.0, n_pos)
                rating_v = float(s.get("rating") or 3)
                target_l = max(0.0, min(1.0, rating_v / 5.0))
                # 低星只作弱负向信号（1 星 0.25 / 2 星 0.10），明确“不喜欢”仍是强标签
                target_d = 0.25 if rating_v <= 1 else (0.10 if rating_v <= 2 else 0.0)
            dzl += wt * (pl - target_l) * 2.0
            dzd += wt * (pd - target_d) * 2.0
            loss += wt * ((pl - target_l) ** 2 + (pd - target_d) ** 2)
            cache.append([s, x, cv, h, zl, zd, dzl, dzd])
        # 成对排序：喜好头 z_like > z_like(不喜欢)，排斥头 z_dislike(不喜欢) > z_dislike(喜欢)；
        # 两个输出头都加 margin 约束，避免排斥头只在“均值回归”附近挤压、区分度不足。
        if pos and neg:
            pair_grad_l = [0.0] * len(cache)
            pair_grad_d = [0.0] * len(cache)
            for i, ci in enumerate(cache):
                if ci[0]["kind"] != "like":
                    continue
                for j, cj in enumerate(cache):
                    if cj[0]["kind"] != "dislike":
                        continue
                    viol = 0.75 - (ci[4] - cj[4])
                    if viol > 0:
                        g = 0.28 * viol / max(1, n_pos)
                        pair_grad_l[i] -= g
                        pair_grad_l[j] += g
                        loss += 0.04 * viol * viol / max(1, n_pos)
                    viol_d = 0.75 - (cj[5] - ci[5])
                    if viol_d > 0:
                        gd = 0.28 * viol_d / max(1, n_neg)
                        # 不喜欢样本: z_dislike 需升高；喜欢样本: z_dislike 需降低
                        pair_grad_d[j] -= gd
                        pair_grad_d[i] += gd
                        loss += 0.04 * viol_d * viol_d / max(1, n_neg)
            for idx in range(len(cache)):
                cache[idx][6] += pair_grad_l[idx]
                cache[idx][7] += pair_grad_d[idx]
        for s, x, cv, h, zl, zd, dzl, dzd in cache:
            dout = [dzl, dzd]
            for k in range(2):
                gb2[k] += dout[k]
                g = dout[k]
                for j in range(n_hidden):
                    gW2[k][j] += g * h[j]
            for j in range(concept_dim):
                gskip_l[j] += dzl * cv[j]
                gskip_d[j] += dzd * cv[j]
            dh = [0.0] * n_hidden
            for j in range(n_hidden):
                ssum = 0.0
                for k in range(2):
                    ssum += dout[k] * W2[k][j]
                dh[j] = ssum * (1.0 - h[j] * h[j])
            for j in range(n_hidden):
                gb1[j] += dh[j]
                g = dh[j]
                row = gW1[j]
                for i in range(n_in):
                    row[i] += g * x[i]
        # 梯度下降：权重 -= lr * (loss_grad + L2)；bias 不做衰减
        for j in range(n_hidden):
            for i in range(n_in):
                W1[j][i] -= lr * (gW1[j][i] + 1e-4 * W1[j][i])
            b1[j] -= lr * gb1[j]
        for k in range(2):
            for j in range(n_hidden):
                W2[k][j] -= lr * (gW2[k][j] + 1e-4 * W2[k][j])
            b2[k] -= lr * gb2[k]
        skip_l, skip_d = weights["skip_l"], weights["skip_d"]
        for j in range(concept_dim):
            skip_l[j] -= lr * (gskip_l[j] + 1e-3 * skip_l[j])
            skip_d[j] -= lr * (gskip_d[j] + 1e-3 * skip_d[j])
        if epoch > 25 and loss / max(1, n_total) < 2e-4:
            break
    meta = {
        "encoder": MODEL_VERSION,
        "acoustic_encoder": ENCODER_VERSION,
        "semantic_model": semantic_lib.SEMANTIC_MODEL,
        "semantic_version": semantic_lib.SEMANTIC_VERSION,
        "has_pos": bool(pos), "has_neg": bool(neg),
        "n_pos": n_pos, "n_neg": n_neg,
        "embedding_dim": len(prepared[0][0].get("vec") or []) if prepared else EMB_DIM_MAX,
        "embedding_dim_max": EMB_DIM_MAX,
        "acoustic_dim": acoustic_dim,
        "concept_dim": concept_dim,
        "concept_scale": semantic_lib.MODEL_CONCEPT_SCALE,
        "concept_keys": semantic_lib.concept_keys(),
        "model_in_dim": n_in,
        "hidden_dim": n_hidden,
        "hidden_dim_max": HIDDEN_DIM_MAX,
        "trained_at": time.time(),
    }
    return weights, meta


# ---------------------------------------------------------------------------
# 偏好存储与任务
# ---------------------------------------------------------------------------

class PreferenceStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._train_thread: Optional[threading.Thread] = None
        self._train_state = {
            "running": False, "phase": "idle", "message": "",
            "done": 0, "total": 0, "error": "", "modelId": 0,
            "startedAt": 0, "finishedAt": 0,
        }
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._scheduler_thread: Optional[threading.Thread] = None
        self._scheduler_lock = threading.RLock()
        self._offline_thread: Optional[threading.Thread] = None
        self._offline_stop = threading.Event()
        _init_db()

    # ---------- meta ----------
    def _meta_get(self, key: str, default=None):
        try:
            with _conn() as c:
                row = c.execute("SELECT value FROM pref_meta WHERE key=?", (key,)).fetchone()
                if row:
                    return json.loads(row["value"])
        except Exception:
            pass
        return default

    def _meta_set(self, key: str, value) -> None:
        try:
            with _conn() as c:
                c.execute(
                    "INSERT INTO pref_meta(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, json.dumps(value, ensure_ascii=False)),
                )
        except Exception as e:
            _log("meta set failed: %s" % e)

    # ---------- feedback ----------
    def _latest_labels(self, conn: sqlite3.Connection) -> List[sqlite3.Row]:
        rows = conn.execute("SELECT * FROM feedback_events ORDER BY id ASC").fetchall()
        latest: Dict[str, sqlite3.Row] = {}
        for r in rows:
            latest[r["fingerprint"]] = r
        return [r for r in latest.values() if r["action"] in ("like", "dislike")]

    def set_feedback(self, path_value: Any, action: str, rating: int = 0,
                     source: str = "", paths: Optional[List[Any]] = None) -> Dict[str, Any]:
        action = str(action or "").strip().lower()
        if action not in ("like", "dislike", "clear"):
            return {"ok": False, "error": "不支持的评价操作"}
        raw_items = paths if isinstance(paths, list) and paths else [path_value]
        results = []
        errors = []
        now = time.time()
        for raw in raw_items:
            p = _norm_local_file(raw)
            if not p or not os.path.isfile(p):
                errors.append({"path": str(raw), "error": "文件不存在或不是本地文件"})
                continue
            if not _allowed_local_path(p):
                errors.append({"path": str(raw), "error": "路径不在允许的本地目录内"})
                continue
            try:
                fp = stable_fingerprint(p)
                snap = _track_snapshot(p)
            except Exception as e:
                errors.append({"path": str(raw), "error": str(e)[:160]})
                continue
            rate = 0
            if action == "like":
                try:
                    rate = int(rating or 0)
                except Exception:
                    rate = 0
                if rate < 1 or rate > 5:
                    errors.append({"path": str(raw), "error": "星级必须在 1-5 之间"})
                    continue
            with self._lock:
                with _conn() as c:
                    c.execute(
                        "INSERT INTO feedback_events(fingerprint,action,rating,path,title,artist,album,source,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        (fp, action, rate, p, snap.get("title") or snap.get("name") or "",
                         snap.get("artist") or "", snap.get("album") or "", source, now),
                    )
                    if action == "dislike":
                        # 永久封存：独立表只插入，不更新、不删除，不依赖 tracks 表。
                        c.execute(
                            "INSERT INTO dislike_archive(fingerprint,path_at_time,title,artist,album,source,created_at) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (fp, p, snap.get("title") or snap.get("name") or "",
                             snap.get("artist") or "", snap.get("album") or "", source, now),
                        )
                results.append({
                    "path": local_uri(p), "fingerprint": fp,
                    "rating": rate if action == "like" else 0,
                    "disliked": action == "dislike",
                })
        if errors and not results:
            return {"ok": False, "error": errors[0].get("error") or "评价失败", "errors": errors}
        return {
            "ok": True, "action": action, "updated": len(results),
            "results": results, "errors": errors,
            "state": self.state(),
        }

    # ---------- embeddings ----------
    def _get_embedding(self, conn: sqlite3.Connection, fp: str) -> Optional[Tuple[List[float], Dict[str, Any]]]:
        row = conn.execute(
            "SELECT vec, profile FROM embeddings WHERE fingerprint=? AND encoder=?",
            (fp, ENCODER_VERSION),
        ).fetchone()
        if not row:
            return None
        try:
            prof = json.loads(row["profile"] or "{}")
        except Exception:
            prof = {}
        return _unpack_vec(row["vec"]), prof

    def _save_embedding(self, conn: sqlite3.Connection, fp: str,
                        vec: List[float], profile: Dict[str, Any]) -> None:
        conn.execute(
            "INSERT INTO embeddings(fingerprint,encoder,dim,vec,profile,created_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(fingerprint,encoder) DO UPDATE SET vec=excluded.vec, "
            "profile=excluded.profile, dim=excluded.dim",
            (fp, ENCODER_VERSION, len(vec), _pack_vec(vec),
             json.dumps(profile, ensure_ascii=False), time.time()),
        )

    def ensure_embedding(self, path: str, conn: Optional[sqlite3.Connection] = None) -> Tuple[Optional[List[float]], Dict[str, Any], Optional[str]]:
        p = _norm_local_file(path)
        if not p or not os.path.isfile(p):
            return None, {}, "文件不存在"
        fp = stable_fingerprint(p)
        own = conn is None
        c = _conn() if own else conn
        try:
            got = self._get_embedding(c, fp)
            if got:
                return got[0], got[1], None
            vec, prof = extract_embedding(p)
            self._save_embedding(c, fp, vec, prof)
            if own:
                c.commit()
            return vec, prof, None
        except Exception as e:
            return None, {}, str(e)[:160]
        finally:
            if own:
                c.close()

    # ---------- semantic (YAMNet) cache ----------
    def _get_semantic(self, conn: sqlite3.Connection, fp: str) -> Optional[Dict[str, Any]]:
        row = conn.execute(
            "SELECT scores,max_scores,concepts,frames,windows,mode,created_at FROM semantic_embeddings "
            "WHERE fingerprint=? AND model=? AND version=?",
            (fp, semantic_lib.SEMANTIC_MODEL, semantic_lib.SEMANTIC_VERSION),
        ).fetchone()
        if not row:
            return None
        try:
            scores = json.loads(row["scores"] or "[]")
            max_scores = json.loads(row["max_scores"] or "[]")
            concepts = json.loads(row["concepts"] or "{}")
        except Exception:
            return None
        if not isinstance(scores, list) or len(scores) < semantic_lib.TAG_COUNT:
            return None
        return {
            "model": semantic_lib.SEMANTIC_MODEL, "version": semantic_lib.SEMANTIC_VERSION,
            "scores": scores, "max_scores": max_scores,
            "concepts": concepts if isinstance(concepts, dict) else {},
            "frames": int(row["frames"] or 0), "windows": int(row["windows"] or 0),
            "mode": row["mode"] or "", "createdAt": row["created_at"],
        }

    def _save_semantic(self, conn: sqlite3.Connection, fp: str, profile: Dict[str, Any]) -> None:
        now = time.time()
        scores = profile.get("scores") or []
        max_scores = profile.get("max_scores") or scores
        concepts = profile.get("concepts") or semantic_lib._scores_to_concepts(scores, max_scores)
        conn.execute(
            "INSERT INTO semantic_models(model,version,tag_count,concept_count,license,created_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(model,version) DO UPDATE SET "
            "tag_count=excluded.tag_count,concept_count=excluded.concept_count,license=excluded.license",
            (semantic_lib.SEMANTIC_MODEL, semantic_lib.SEMANTIC_VERSION,
             semantic_lib.TAG_COUNT, semantic_lib.concept_dim(),
             semantic_lib.SEMANTIC_LICENSE, now),
        )
        conn.execute(
            "INSERT INTO semantic_embeddings(fingerprint,model,version,tag_count,scores,max_scores,"
            "concepts,frames,windows,mode,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(fingerprint,model,version) DO UPDATE SET scores=excluded.scores, "
            "max_scores=excluded.max_scores, concepts=excluded.concepts, frames=excluded.frames, "
            "windows=excluded.windows, mode=excluded.mode, created_at=excluded.created_at",
            (fp, semantic_lib.SEMANTIC_MODEL, semantic_lib.SEMANTIC_VERSION,
             len(scores), json.dumps(scores, ensure_ascii=False, separators=(",", ":")),
             json.dumps(max_scores, ensure_ascii=False, separators=(",", ":")),
             json.dumps(concepts, ensure_ascii=False, separators=(",", ":")),
             int(profile.get("frames") or 0), int(profile.get("windows") or 0),
             str(profile.get("mode") or ""), now),
        )

    def ensure_semantic(self, path: str, conn: Optional[sqlite3.Connection] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        p = _norm_local_file(path)
        if not p or not os.path.isfile(p):
            return None, "文件不存在"
        fp = stable_fingerprint(p)
        own = conn is None
        c = _conn() if own else conn
        try:
            got = self._get_semantic(c, fp)
            if got:
                return got, None
            prof = semantic_lib.analyze_file(p)
            if not prof:
                return None, "语义模型不可用或分析失败"
            self._save_semantic(c, fp, prof)
            if own:
                c.commit()
            return prof, None
        except Exception as e:
            return None, str(e)[:160]
        finally:
            if own:
                c.close()

    # ---------- models ----------
    def _unique_model_name(self, desired: str, exclude_id: int = 0) -> str:
        base = str(desired or "").strip() or "模型"
        nm = base[:40]
        with _conn() as c:
            rows = c.execute("SELECT name FROM models WHERE encoder=?", (MODEL_VERSION,)).fetchall()
        used = {str(r["name"] or "").strip() for r in rows}
        if exclude_id:
            with _conn() as c:
                r0 = c.execute("SELECT name FROM models WHERE id=?", (int(exclude_id),)).fetchone()
            if r0:
                used.discard(str(r0["name"] or "").strip())
        if nm not in used:
            return nm
        i = 2
        while ("%s %d" % (nm, i)) in used:
            i += 1
        return "%s %d" % (nm, i)

    def _model_name_exists(self, name: str, exclude_id: int = 0) -> bool:
        nm = str(name or "").strip()
        with _conn() as c:
            if exclude_id:
                row = c.execute(
                    "SELECT id FROM models WHERE encoder=? AND TRIM(COALESCE(name,''))=? AND id<>? LIMIT 1",
                    (MODEL_VERSION, nm, int(exclude_id))).fetchone()
            else:
                row = c.execute(
                    "SELECT id FROM models WHERE encoder=? AND TRIM(COALESCE(name,''))=? LIMIT 1",
                    (MODEL_VERSION, nm)).fetchone()
        return bool(row)

    @staticmethod
    def _row_has_weights(row: Any) -> bool:
        try:
            w = json.loads(row["weights"] or "{}")
            return bool(isinstance(w, dict) and w)
        except Exception:
            return False

    def _published_voter_rows(self) -> List[Any]:
        """当前参与打分投票的模型：状态为「参与打分」（存为 published）且已训练出权重的命名模型。

        训练完成会自动开启参与打分；用户也可在模型卡片上手动「暂停/恢复打分」。
        主模型全局唯一并排在首位；子模型只投风格喜好票（见 _model_vote）。
        """
        out: List[Any] = []
        try:
            with _conn() as c:
                rows = c.execute(
                    "SELECT * FROM models WHERE encoder=? ORDER BY id ASC", (MODEL_VERSION,)
                ).fetchall()
            for r in rows:
                if (r["status"] or "published") != "published":
                    continue
                if not (r["name"] or "").strip():
                    continue
                if not self._row_has_weights(r):
                    continue
                out.append(r)
        except Exception:
            pass
        out.sort(key=lambda r: (0 if (r["kind"] or "main") == "main" else 1, int(r["id"])))
        return out

    def _voting_signature(self) -> str:
        """当前投票模型集合+权重版本签名：任一模型重训或发布集合变化都会改变。"""
        vs = []
        for r in self._published_voter_rows():
            vs.append("%d:%s" % (int(r["id"]), str(r["version"] or "")))
        return "|".join(sorted(vs))

    def _migrate_unnamed_models(self) -> None:
        """一次性迁移旧版「开始训练」产生的无名模型行：

        - 保留正在使用/最新一个有训练权重的无名行，原地命名为「原模型」（主模型、已发布），
          收进「我的模型」列表，让用户自己决定改名、取消发布或删除；
        - 其余无名空壳与历史版本快照全部清除，不再以「当前模型」身份游离在列表之外。
        """
        if self._meta_get("unnamed_models_migrated_v1", False):
            return
        try:
            with _conn() as c:
                rows = c.execute(
                    "SELECT * FROM models WHERE encoder=? AND (name IS NULL OR TRIM(name)='') ORDER BY id DESC",
                    (MODEL_VERSION,),
                ).fetchall()
            if rows:
                keep = None
                active_id = int(self._meta_get("active_model_id", 0) or 0)
                trained = [r for r in rows if self._row_has_weights(r)]
                if trained:
                    for r in trained:
                        if int(r["id"]) == active_id:
                            keep = r
                            break
                    if keep is None:
                        keep = trained[0]
                if keep is not None:
                    nm = self._unique_model_name("原模型")
                    try:
                        tr = json.loads(keep["train_tracks"] or "[]")
                    except Exception:
                        tr = []
                    entries = tr if (isinstance(tr, list) and tr) else self._liked_entries()
                    with _conn() as c:
                        c.execute(
                            "UPDATE models SET name=?, kind='main', status='published', train_tracks=?, updated_at=? WHERE id=?",
                            (nm, json.dumps(entries, ensure_ascii=False), time.time(), int(keep["id"])),
                        )
                    self._meta_set("active_model_id", int(keep["id"]))
                    self._meta_set("default_main_model_id", int(keep["id"]))
                # 清除剩余所有无名行（未选中的历史快照与无权重空壳）
                with _conn() as c:
                    c.execute(
                        "DELETE FROM models WHERE encoder=? AND (name IS NULL OR TRIM(name)='')",
                        (MODEL_VERSION,),
                    )
            self._meta_set("unnamed_models_migrated_v1", True)
        except Exception as e:
            _log("migrate unnamed models failed: %s" % e)

    MODEL_SOURCES_KEY = "model_sources_v1"

    def _all_model_sources(self) -> Dict[str, Any]:
        mp = self._meta_get(self.MODEL_SOURCES_KEY, {})
        return mp if isinstance(mp, dict) else {}

    def model_sources(self, mid: Any) -> Dict[str, Any]:
        raw = self._all_model_sources().get(str(int(mid))) or {}
        folders = []
        for f in (raw.get("folders") or []):
            if isinstance(f, dict):
                d = _norm_local_dir(f.get("path") or "")
                inc = bool(f.get("includeSubdirs"))
            else:
                d = _norm_local_dir(f)
                inc = False
            if d and not any(x["path"] == d for x in folders):
                folders.append({"path": local_uri(d), "name": os.path.basename(d) or d,
                                "includeSubdirs": inc})
        excl = []
        for x in (raw.get("excluded") or []):
            np = _norm_local_file(x)
            if np and np not in excl:
                excl.append(np)
        manual = []
        for x in (raw.get("manual") or []):
            np = _norm_local_file(x)
            if np and np not in manual:
                manual.append(np)
        return {"folders": folders, "excluded": excl, "manual": manual}

    def _save_model_sources(self, mid: Any, cfg: Dict[str, Any]) -> None:
        mp = self._all_model_sources()
        mp[str(int(mid))] = cfg
        self._meta_set(self.MODEL_SOURCES_KEY, mp)

    @staticmethod
    def _looks_like_local_path(raw: str) -> bool:
        s = str(raw or "").strip()
        return bool(s and not s.startswith("dav:") and (s.startswith(("local:", "/", "~/")) or "/" in s))

    @classmethod
    def _norm_paths_list(cls, items: Any) -> List[str]:
        out: List[str] = []
        for it in (items if isinstance(items, list) else []):
            v = str(it.get("path") or "") if isinstance(it, dict) else str(it or "")
            if not cls._looks_like_local_path(v):
                continue
            np = _norm_local_file(v)
            if np and np not in out:
                out.append(np)
        return out

    def _normalize_manual_paths(self, tracks: Any) -> List[str]:
        """手动勾选曲目列表 → 本地绝对路径列表（兼容路径、local: URI、{path} 或打星池指纹）。
        裸指纹必须先查打星池指纹表，严禁直接喂给 os.path.abspath 拼成 cwd 相对假路径。"""
        fp_to_path = {x["fingerprint"]: _norm_local_file(x["path"])
                      for x in self._liked_pool() if x.get("fingerprint")}
        out: List[str] = []
        for it in (tracks if isinstance(tracks, list) else []):
            np = ""
            if isinstance(it, dict):
                raw_p = str(it.get("path") or "").strip()
                fp = str(it.get("fingerprint") or "").strip()
                if self._looks_like_local_path(raw_p):
                    np = _norm_local_file(raw_p)
                if not np and fp in fp_to_path:
                    np = fp_to_path[fp]
                if not np and raw_p in fp_to_path:
                    np = fp_to_path[raw_p]
            else:
                raw = str(it or "").strip()
                if raw in fp_to_path:
                    np = fp_to_path[raw]
                elif self._looks_like_local_path(raw):
                    np = _norm_local_file(raw)
            if np and np not in out:
                out.append(np)
        return out

    def _normalize_folders_arg(self, folders: Any) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        out: List[Dict[str, Any]] = []
        if not isinstance(folders, list):
            return out, None
        for f in folders:
            inc = False
            if isinstance(f, dict):
                inc = bool(f.get("includeSubdirs"))
                raw = f.get("path") or ""
            else:
                raw = str(f or "")
            d = _norm_local_dir(raw)
            if not d or not os.path.isdir(d):
                return [], "文件夹不存在：%s" % str(raw)[:80]
            if not _allowed_local_path(d):
                return [], "文件夹不在可访问目录范围内：%s" % str(raw)[:80]
            if not any(x["path"] == local_uri(d) for x in out):
                out.append({"path": local_uri(d), "name": os.path.basename(d) or d,
                            "includeSubdirs": inc})
        return out, None

    def _ensure_single_main_model(self, force: bool = False) -> int:
        """全局主模型收敛：始终有且只有一个 kind='main' 的主模型。

        - 历史遗留的多个主模型（如「原模型」、多个命名主模型）合并为一行：
          优先保留用户命名且已训练的主模型，其次已训练/最新更新；自动名改为「主模型」。
        - 没有任何主模型时自动补建唯一主模型壳（未训练出权重前不参与打分）。
        - default_main_model_id 始终指向这个唯一主模型。
        """
        now = time.time()
        if not force and getattr(self, "_main_ensured_at", 0) and now - self._main_ensured_at < 5.0:
            return int(getattr(self, "_main_ensured_id", 0) or 0)
        keep_id = 0
        try:
            self._migrate_unnamed_models()
            with _conn() as c:
                rows = c.execute(
                    "SELECT * FROM models WHERE encoder=? ORDER BY id ASC", (MODEL_VERSION,)
                ).fetchall()
            mains = [r for r in rows if (r["kind"] or "main") == "main"]

            def _auto_name(n: Any) -> bool:
                t = str(n or "").strip()
                return (not t) or t == "原模型" or bool(re.match(r"^pref-\d{8}", t))

            if len(mains) > 1:
                def _rank(r: Any):
                    named = not _auto_name(r["name"])
                    trained = self._row_has_weights(r)
                    return (1 if (named and trained) else 0, 1 if named else 0,
                            1 if trained else 0, float(r["updated_at"] or 0))

                keeper = max(mains, key=_rank)
                keep_id = int(keeper["id"])
                drop_ids = [int(r["id"]) for r in mains if int(r["id"]) != keep_id]
                ph = ",".join("?" for _ in drop_ids)
                with _conn() as c:
                    c.execute("DELETE FROM models WHERE id IN (%s)" % ph, tuple(drop_ids))
                mp = self._all_model_sources()
                changed = False
                for did in drop_ids:
                    if mp.pop(str(did), None) is not None:
                        changed = True
                if changed:
                    self._meta_set(self.MODEL_SOURCES_KEY, mp)
                if int(self._meta_get("active_model_id", 0) or 0) in drop_ids:
                    self._meta_set("active_model_id", keep_id)
                keeper_row = keeper
            elif mains:
                keeper_row = mains[0]
                keep_id = int(keeper_row["id"])
            else:
                keeper_row = None
                keep_id = 0

            if keeper_row is not None:
                nm = str(keeper_row["name"] or "").strip()
                if _auto_name(nm):
                    nm = "主模型"
                status = keeper_row["status"] or "published"
                if self._row_has_weights(keeper_row) and status != "published":
                    status = "published"
                with _conn() as c:
                    c.execute("UPDATE models SET kind='main', name=?, status=? WHERE id=?",
                              (nm, status, keep_id))
                self._meta_set("default_main_model_id", keep_id)
                dmid = int(self._meta_get("active_model_id", 0) or 0)
                remaining_ids = {keep_id} | {
                    int(r["id"]) for r in rows
                    if (r["kind"] or "main") != "main" and int(r["id"]) not in set(m["id"] for m in [])
                }
                # 上面已剔除被删主模型 id，重算剩余有效行
                remaining_ids = {keep_id}
                for r in rows:
                    if (r["kind"] or "main") != "main":
                        remaining_ids.add(int(r["id"]))
                if dmid not in remaining_ids:
                    self._meta_set("active_model_id", keep_id)
            else:
                entries = self._liked_entries()
                ts = time.time()
                with _conn() as c:
                    cur = c.execute(
                        "INSERT INTO models(version,encoder,weights,meta,summary_text,name,kind,"
                        "status,train_tracks,updated_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        ("", MODEL_VERSION, "{}", "{}", "", "主模型", "main", "published",
                         json.dumps(entries, ensure_ascii=False), ts, ts),
                    )
                    keep_id = int(cur.lastrowid)
                self._meta_set("default_main_model_id", keep_id)
            self._main_ensured_at = now
            self._main_ensured_id = keep_id
        except Exception as e:
            _log("ensure single main failed: %s" % e)
        return keep_id

    def _entry_for_path_cached(self, p: Any, cache_by_path: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """按路径取训练条目：文件未改动时复用已有指纹与标签，避免每次重训全量重算指纹和读标签。"""
        np = _norm_local_file(p)
        if not np or not os.path.isfile(np):
            return None
        try:
            mt = os.path.getmtime(np)
        except Exception:
            mt = None
        cached = cache_by_path.get(np)
        if cached and cached.get("fingerprint"):
            cmt = cached.get("mtime")
            if cmt is None or mt is None or float(cmt) == float(mt):
                out = dict(cached)
                out["path"] = out.get("path") or local_uri(np)
                return out
        e = self._track_entry_from_path(local_uri(np))
        if e and mt is not None:
            e["mtime"] = mt
        return e

    def _sync_submodel_sources(self, mid: int, persist: bool = True) -> Dict[str, Any]:
        """把子模型「绑定文件夹歌单（含子目录开关）+ 手动曲目 - 手动排除」合并为当前训练集。

        文件夹里新增的歌曲会自动追加进来；被用户手动取消（excluded）的文件夹内曲目不会加回。
        """
        model = self._get_model_by_id(int(mid))
        if not model:
            return {"entries": [], "added": 0, "removed": 0, "folderCount": 0}
        if model.get("kind") != "sub":
            return {"entries": model.get("trainTracks") or [], "added": 0, "removed": 0,
                    "folderCount": 0}
        cfg = self.model_sources(mid)
        cache_by_path: Dict[str, Dict[str, Any]] = {}
        for e in (model.get("trainTracks") or []):
            if isinstance(e, dict):
                np = _norm_local_file(e.get("path") or "")
                if np:
                    cache_by_path[np] = e
        excl = set(x for x in cfg.get("excluded") or [] if x)
        merged: List[Dict[str, Any]] = []
        seen_np = set()

        def _add(np: str, ent: Optional[Dict[str, Any]]) -> None:
            if not np or np in excl or np in seen_np or not ent:
                return
            seen_np.add(np)
            merged.append(ent)

        for f in cfg.get("folders") or []:
            d = _norm_local_dir(f.get("path") or "")
            if not d or not os.path.isdir(d) or not _allowed_local_path(d):
                continue
            try:
                files = self._collect_folder(d, bool(f.get("includeSubdirs")))
            except Exception:
                files = []
            for fp in files:
                np = _norm_local_file(fp)
                if not np or np in excl or np in seen_np:
                    continue
                ent = self._entry_for_path_cached(np, cache_by_path)
                _add(np, ent)

        # 手动勾选（非绑定文件夹内的补充曲目）
        raw_manual = cfg.get("manual") or []
        unresolved_legacy: List[str] = []
        for p in raw_manual:
            np = _norm_local_file(p)
            if not np or np in excl or np in seen_np:
                continue
            if os.path.isfile(np):
                ent = self._entry_for_path_cached(np, cache_by_path)
                _add(np, ent)
            else:
                unresolved_legacy.append(p)
        if unresolved_legacy:
            for ent in self._normalize_track_entries(unresolved_legacy):
                np = _norm_local_file(ent.get("path") or "")
                if np and np not in excl and np not in seen_np:
                    seen_np.add(np)
                    merged.append(ent)

        old_paths = set()
        for e in (model.get("trainTracks") or []):
            np = _norm_local_file((e or {}).get("path") if isinstance(e, dict) else "")
            if np:
                old_paths.add(np)
        new_paths = set(seen_np)
        added = len(new_paths - old_paths)
        removed = len(old_paths - new_paths)
        if persist:
            with _conn() as c:
                c.execute("UPDATE models SET train_tracks=?, updated_at=? WHERE id=?",
                          (json.dumps(merged, ensure_ascii=False), time.time(), int(mid)))
        return {"entries": merged, "added": added, "removed": removed,
                "folderCount": len(cfg.get("folders") or [])}

    def update_model_selection(self, mid: Any, tracks: Any = None, folders: Any = None,
                               exclude_paths: Any = None) -> Dict[str, Any]:
        """更新子模型选曲来源：tracks=手动曲目、folders=绑定文件夹歌单、excludePaths=文件夹内排除曲目。
        三个参数传 None 表示保持该项原值不变。主模型固定全选打星曲目，只返回当前主模型。"""
        self._ensure_single_main_model(force=True)
        model = self._get_model_by_id(int(mid))
        if not model:
            return {"ok": False, "error": "模型不存在"}
        if model.get("kind") == "main":
            entries = self._liked_entries()
            with _conn() as c:
                c.execute("UPDATE models SET train_tracks=?, updated_at=? WHERE id=?",
                          (json.dumps(entries, ensure_ascii=False), time.time(), int(mid)))
            return {"ok": True, "model": self._get_model_by_id(int(mid)),
                    "added": 0, "removed": 0, "total": len(entries)}
        cfg = self.model_sources(mid)
        if tracks is not None:
            cfg["manual"] = self._normalize_manual_paths(tracks)
        if folders is not None:
            norm_folders, err = self._normalize_folders_arg(folders)
            if err:
                return {"ok": False, "error": err}
            cfg["folders"] = norm_folders
        if exclude_paths is not None:
            cfg["excluded"] = self._norm_paths_list(exclude_paths)
        self._save_model_sources(mid, cfg)
        sync = self._sync_submodel_sources(int(mid), persist=True)
        entries = sync["entries"]
        if not entries:
            return {"ok": False, "error": "所选文件夹歌单和勾选曲目合并后为空（可能文件夹内暂无音频或都被排除了）",
                    "total": 0}
        return {"ok": True, "model": self._get_model_by_id(int(mid)),
                "added": sync["added"], "removed": sync["removed"], "total": len(entries)}

    def sync_model_sources(self, mid: Any) -> Dict[str, Any]:
        model = self._get_model_by_id(int(mid))
        if not model:
            return {"ok": False, "error": "模型不存在"}
        if model.get("kind") != "sub":
            return {"ok": False, "error": "只有子模型绑定文件夹歌单，主模型训练时自动同步全部打星曲目"}
        sync = self._sync_submodel_sources(int(mid), persist=True)
        return {"ok": True, "model": self._get_model_by_id(int(mid)),
                "added": sync["added"], "removed": sync["removed"],
                "total": len(sync["entries"]), "folderCount": sync["folderCount"]}

    def preview_selection(self, folders: Any = None, tracks: Any = None,
                          exclude_paths: Any = None, prev_paths: Any = None) -> Dict[str, Any]:
        """选曲页实时预览合并结果（只列文件路径、不算指纹/音频特征，毫秒级返回）。"""
        norm_folders, err = self._normalize_folders_arg(folders or [])
        if err:
            return {"ok": False, "error": err}
        manual = self._normalize_manual_paths(tracks or [])
        excl = set(self._normalize_manual_paths(exclude_paths or []))
        prev = set()
        for x in (prev_paths if isinstance(prev_paths, list) else []):
            np = _norm_local_file(x.get("path") if isinstance(x, dict) else x)
            if np:
                prev.add(np)
        items: List[Dict[str, Any]] = []
        seen = set()
        total_all = 0
        folder_count_songs = 0
        for f in norm_folders:
            d = _norm_local_dir(f.get("path") or "")
            files = self._collect_folder(d, bool(f.get("includeSubdirs"))) if os.path.isdir(d) else []
            for fp in files:
                np = _norm_local_file(fp)
                if not np or np in excl or np in seen:
                    continue
                seen.add(np)
                folder_count_songs += 1
                total_all += 1
                if len(items) < MAX_ANALYZE_FILES:
                    items.append({"path": local_uri(np), "name": os.path.basename(np),
                                  "title": os.path.splitext(os.path.basename(np))[0],
                                  "fromFolder": f.get("name") or "", "folderPath": f.get("path")})
        manual_added = 0
        for np in manual:
            if np in excl or np in seen or not os.path.isfile(np):
                continue
            seen.add(np)
            manual_added += 1
            total_all += 1
            if len(items) < MAX_ANALYZE_FILES:
                items.append({"path": local_uri(np), "name": os.path.basename(np),
                              "title": os.path.splitext(os.path.basename(np))[0],
                              "fromFolder": "", "folderPath": ""})
        added_vs_prev = sum(1 for np in seen if np not in prev) if prev else 0
        # 手动/文件夹绑定路径清单（供前端回显勾选状态）
        return {
            "ok": True, "total": total_all, "folderCount": len(norm_folders),
            "folderSongs": folder_count_songs, "manualCount": manual_added,
            "excludedCount": len(excl), "addedVsPrev": added_vs_prev,
            "folders": norm_folders, "manual": manual, "excluded": sorted(excl),
            "items": items,
        }

    def _dir_audio_count(self, d: str, recursive: bool) -> int:
        cnt = 0
        try:
            if recursive:
                for _root, _dirs, names in os.walk(d):
                    for n in names:
                        if os.path.splitext(n)[1].lower() in MEDIA_EXTS:
                            cnt += 1
                            if cnt >= 10000:
                                return cnt
            else:
                with os.scandir(d) as it:
                    for e in it:
                        try:
                            if e.is_file(follow_symlinks=False) and os.path.splitext(e.name)[1].lower() in MEDIA_EXTS:
                                cnt += 1
                        except Exception:
                            pass
        except Exception:
            pass
        return cnt

    def browse_pick_folders(self, path: Any = "", include_subdirs: bool = False) -> Dict[str, Any]:
        """全屏选曲页的目录浏览接口：一次返回子文件夹（含音频数）、当前目录音频与根目录快捷入口。"""
        roots = [r for r in _allowed_roots() if r and os.path.isdir(r)]
        root_infos = []
        seen_r = set()
        for r in roots:
            if r not in seen_r and _allowed_local_path(r):
                seen_r.add(r)
                root_infos.append({"path": local_uri(r), "name": os.path.basename(r.rstrip(os.sep)) or r})
        d = _norm_local_dir(path or "") or _norm_local_dir(DEFAULT_ROOT)
        if not d or not os.path.isdir(d) or not _allowed_local_path(d):
            d = next((r for r in roots if os.path.isdir(r) and _allowed_local_path(r)), "")
        if not d:
            return {"ok": False, "error": "没有可浏览的本地目录"}
        dirs_out: List[Dict[str, Any]] = []
        files_out: List[Dict[str, Any]] = []
        try:
            names = sorted(os.listdir(d), key=_natural_key)
        except Exception as e:
            return {"ok": False, "error": "目录读取失败：%s" % str(e)[:80]}
        for name in names:
            if name.startswith("."):
                continue
            full = os.path.join(d, name)
            try:
                if os.path.isdir(full):
                    cnt = self._dir_audio_count(full, bool(include_subdirs))
                    dirs_out.append({
                        "path": local_uri(full), "name": name, "audioCount": cnt,
                    })
                elif os.path.isfile(full) and os.path.splitext(name)[1].lower() in MEDIA_EXTS:
                    files_out.append({
                        "path": local_uri(full), "name": name,
                        "title": os.path.splitext(name)[0],
                    })
                    if len(files_out) >= MAX_ANALYZE_FILES:
                        break
            except Exception:
                continue
        cur = os.path.abspath(d)
        parent = os.path.dirname(cur) if cur != os.sep else ""
        if parent and not _allowed_local_path(parent):
            parent = ""
        return {
            "ok": True, "path": local_uri(cur),
            "parent": local_uri(parent) if parent else "",
            "includeSubdirs": bool(include_subdirs),
            "dirs": dirs_out, "files": files_out, "roots": root_infos,
            "filesTotal": len(files_out), "dirsTotal": len(dirs_out),
        }

    def _report_model(self) -> Optional[Dict[str, Any]]:
        """「AI 对我的理解」展示来源：最近训练的已训练模型（不用于决定投票）。"""
        try:
            with _conn() as c:
                mid = int(self._meta_get("active_model_id", 0) or 0)
                row = None
                if mid:
                    row = c.execute(
                        "SELECT * FROM models WHERE id=? AND encoder=?", (mid, MODEL_VERSION)).fetchone()
                if row is not None and self._row_has_weights(row):
                    r = row
                else:
                    r = c.execute(
                        "SELECT * FROM models WHERE encoder=? ORDER BY updated_at DESC, id DESC",
                        (MODEL_VERSION,)).fetchall()
                    r = next((x for x in r if self._row_has_weights(x)), None)
                if r is None:
                    return None
                return {
                    "id": r["id"], "version": r["version"], "encoder": r["encoder"],
                    "weights": json.loads(r["weights"] or "{}"),
                    "meta": json.loads(r["meta"] or "{}"),
                    "summary": r["summary_text"] or "",
                    "name": r["name"] or "模型", "kind": r["kind"] or "main",
                    "status": r["status"] or "published",
                    "createdAt": r["created_at"],
                }
        except Exception:
            return None

    def _reconcile_votes_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """统一投票结果口径：与当前「已发布」模型严格一致。

        - 已取消发布/删除的模型立即从每行 voteDetail、票数和分组中剔除（无需重新解码音频）；
        - 改名后浮窗显示最新名称；主/子类型同步最新值；
        - 新发布的模型未参与过该行、或参与模型重训过权重变化时，标记 voteRefreshNeeded；
        - 无逐模型明细的远古缓存不伪造 1 票；重新分组并刷新 counts / tagCounts。
        """
        if not isinstance(payload, dict):
            return payload
        pub_rows = self._published_voter_rows()
        pub_map = {}
        for r in pub_rows:
            pub_map[int(r["id"])] = (str(r["name"] or "未命名"), str(r["kind"] or "main"), str(r["version"] or ""))
        pub_ids = set(pub_map.keys())
        main_info = next(((pid, info) for pid, info in pub_map.items() if info[1] == "main"), None)
        buckets: Dict[str, List[Dict[str, Any]]] = {"liked": [], "disliked": [], "uncertain": []}
        pending_rows: List[Dict[str, Any]] = []
        refresh_flags: List[bool] = []
        seen_keys = set()
        for b in ("liked", "disliked", "uncertain"):
            for x in payload.get(b) or []:
                if not isinstance(x, dict):
                    continue
                row = dict(x)
                key = _norm_local_file(row.get("path") or "") or str(row.get("path") or row.get("title") or "")
                if key and key in seen_keys:
                    continue
                if key:
                    seen_keys.add(key)
                if row.get("pending"):
                    pending_rows.append(row)
                    continue
                detail = row.get("voteDetail")
                row_needs = False
                if isinstance(detail, list) and detail:
                    orig_ids = set()
                    orig_vers = {}
                    for v in detail:
                        if isinstance(v, dict):
                            vid = int(v.get("id") or 0)
                            orig_ids.add(vid)
                            if v.get("ver"):
                                orig_vers[vid] = str(v.get("ver"))
                    kept: List[Dict[str, Any]] = []
                    for v in detail:
                        if not isinstance(v, dict):
                            continue
                        vid = int(v.get("id") or 0)
                        if vid in pub_map:
                            v2 = dict(v)
                            v2["name"] = pub_map[vid][0]
                            v2["kind"] = pub_map[vid][1]
                            if v2["kind"] == "sub" and v2.get("vote") == "disliked":
                                # 新规则下子模型不投不喜欢：把旧缓存里的子模型 dislike 票按它自身的匹配分折算为推荐或弃权
                                lp_pct = float(v2.get("likeScore") or 0)
                                dp_pct = float(v2.get("dislikeScore") or 0)
                                v2["vote"] = "liked" if (lp_pct >= 55.0 and lp_pct >= dp_pct) else "uncertain"
                            kept.append(v2)
                    if pub_ids - orig_ids:
                        row_needs = True
                    for vid, ver in orig_vers.items():
                        if vid in pub_map and pub_map[vid][2] and pub_map[vid][2] != ver:
                            row_needs = True
                    if kept:
                        lv = sum(1 for v in kept if v.get("vote") == "liked")
                        dv = sum(1 for v in kept if v.get("vote") == "disliked")
                        row["voteDetail"] = kept
                        row["likedVotes"] = lv
                        row["dislikedVotes"] = dv
                        row["modelCount"] = len(kept)
                        row["bucket"] = _bucket_from_vote_counts(lv, dv)
                        row["mainVote"] = next((v.get("vote") for v in kept if v.get("kind") == "main"), None)
                        row["hasVoteDetail"] = True
                    else:
                        row["voteDetail"] = []
                        row["likedVotes"] = 0
                        row["dislikedVotes"] = 0
                        row["modelCount"] = 0
                        row["bucket"] = "uncertain"
                        row["mainVote"] = None
                        row["hasVoteDetail"] = True
                        row_needs = True
                else:
                    # 无 voteDetail 的旧单模型缓存：归为当前主模型的票，仍可点开浮窗看清来源
                    bk0 = row.get("bucket") if row.get("bucket") in buckets else "uncertain"
                    row["bucket"] = bk0
                    v0 = bk0 if bk0 in ("liked", "disliked") else "uncertain"
                    if main_info is not None:
                        mid0, (mname0, mkind0, mver0) = main_info
                        row["voteDetail"] = [{
                            "id": int(mid0), "name": mname0, "kind": mkind0, "vote": v0,
                            "likeScore": row.get("likeScore") or 0,
                            "dislikeScore": row.get("dislikeScore") or 0,
                            "ver": mver0, "legacy": True,
                        }]
                        row["likedVotes"] = 1 if v0 == "liked" else 0
                        row["dislikedVotes"] = 1 if v0 == "disliked" else 0
                        row["modelCount"] = 1
                        row["mainVote"] = v0
                        row["hasVoteDetail"] = True
                    else:
                        row["hasVoteDetail"] = False
                    row_needs = True
                row["voteNeedsRefresh"] = bool(row_needs)
                refresh_flags.append(bool(row_needs))
                bk = row.get("bucket") if row.get("bucket") in buckets else "uncertain"
                buckets[bk].append(row)
        liked = sorted(buckets["liked"], key=lambda x: (x.get("likeScore") or 0, x.get("predictedRating") or 0), reverse=True)
        disliked = sorted(buckets["disliked"], key=lambda x: (x.get("dislikeScore") or 0), reverse=True)
        uncertain = buckets["uncertain"] + pending_rows
        out = dict(payload)
        out["liked"] = liked
        out["disliked"] = disliked
        out["uncertain"] = uncertain
        orig_counts = out.get("counts") if isinstance(out.get("counts"), dict) else {}
        total_n = int(orig_counts.get("total") or 0) or (len(liked) + len(disliked) + len(uncertain))
        out["counts"] = {
            "liked": len(liked), "disliked": len(disliked), "uncertain": len(uncertain),
            "pending": len(pending_rows), "analyzed": len(liked) + len(disliked) + len(buckets["uncertain"]),
            "total": total_n,
        }
        out["pendingCount"] = len(pending_rows)
        out["tagCounts"] = _tag_counts_for_rows(liked + disliked + uncertain)
        out["publishedModels"] = [
            {"id": int(r["id"]), "name": str(r["name"] or "未命名"), "kind": str(r["kind"] or "main")}
            for r in pub_rows
        ]
        out["publishedModelCount"] = len(pub_rows)
        out["voteRefreshNeeded"] = bool(any(refresh_flags)) if (refresh_flags or not pub_rows) else False
        return out

    def _model_dict(self, row, liked_by_fp: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
        try:
            tracks = json.loads(row["train_tracks"] or "[]")
        except Exception:
            tracks = []
        if not isinstance(tracks, list):
            tracks = []
        # 旧库字符串指纹 → 条目对象（打星池提供路径/标题），新格式条目原样透传
        pool = liked_by_fp if liked_by_fp is not None else {x["fingerprint"]: x for x in self._liked_pool()}
        norm: List[Dict[str, Any]] = []
        for t in tracks:
            if isinstance(t, dict):
                norm.append(t)
                continue
            fp = str(t)
            src = pool.get(fp)
            if not src:
                continue
            norm.append({"path": src["path"], "fingerprint": fp,
                         "title": src["title"] or "", "artist": src["artist"] or "",
                         "album": src["album"] or ""})
        try:
            weights = json.loads(row["weights"] or "{}")
        except Exception:
            weights = {}
        src_info = None
        try:
            if (row["kind"] or "main") == "sub":
                src_info = self.model_sources(row["id"])
        except Exception:
            src_info = None
        return {
            "id": row["id"], "version": row["version"], "encoder": row["encoder"],
            "name": row["name"] or "", "kind": row["kind"] or "main",
            "status": row["status"] or "published",
            "trainTracks": norm,
            "hasWeights": bool(weights),
            "sourceFolders": (src_info or {}).get("folders", []),
            "excludedPaths": (src_info or {}).get("excluded", []),
            "manualPaths": [local_uri(x) for x in ((src_info or {}).get("manual", []) if src_info else [])],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"] or row["created_at"],
        }

    def list_models(self) -> Dict[str, Any]:
        """多模型管理：列出全部命名模型 + 候选曲目池 + 当前已发布投票模型。"""
        try:
            self._migrate_unnamed_models()
            self._ensure_single_main_model(force=True)
            with _conn() as c:
                rows = c.execute(
                    "SELECT * FROM models WHERE encoder=? ORDER BY id DESC", (MODEL_VERSION,)
                ).fetchall()
                liked_by_fp = {x["fingerprint"]: x for x in self._liked_pool()}
                all_src = self._all_model_sources()
                models = []
                for r in rows:
                    d0 = dict(r)
                    key = str(int(r["id"]))
                    if (r["kind"] or "main") == "sub" and isinstance(all_src.get(key), dict):
                        d0["_sources"] = self.model_sources(int(r["id"]))
                    models.append(self._model_dict(d0, liked_by_fp))
            models.sort(key=lambda m: (0 if m.get("kind") != "sub" else 1, -float(m.get("updatedAt") or 0)))
            active = self._report_model()
            liked = self._liked_pool()
            with _conn() as c:
                label_rows = self._latest_labels(c)
            latest_dis: Dict[str, Any] = {}
            for r in label_rows:
                if r["action"] == "dislike":
                    latest_dis[r["fingerprint"]] = r
            return {
                "ok": True,
                "models": models,
                "pools": {
                    "liked": [{
                        "fingerprint": x["fingerprint"], "rating": x["rating"],
                        "title": x["title"] or "", "artist": x["artist"] or "",
                        "album": x["album"] or "",
                    } for x in liked],
                    "disliked": [{
                        "fingerprint": r["fingerprint"], "title": r["title"] or "",
                        "artist": r["artist"] or "", "album": r["album"] or "",
                    } for r in latest_dis.values()],
                },
                "active": {
                    "id": active["id"], "name": active.get("name") or "",
                    "kind": active.get("kind") or "main",
                    "hasWeights": True,
                } if active else None,
                "publishedModels": [
                    {"id": int(r["id"]), "name": str(r["name"] or ""), "kind": str(r["kind"] or "main")}
                    for r in self._published_voter_rows()
                ],
                "training": self.training_state(),
            }
        except Exception as e:
            return {"ok": False, "error": str(e)[:200]}

    def _liked_pool(self) -> List[Dict[str, Any]]:
        with _conn() as c:
            rows = self._latest_labels(c)
        return [{
            "fingerprint": r["fingerprint"], "kind": r["action"],
            "rating": int(r["rating"] or 0), "path": r["path"] or "",
            "title": r["title"] or "", "artist": r["artist"] or "",
            "album": r["album"] or "", "event_id": r["id"],
        } for r in rows if r["action"] == "like"]

    def _track_entry_from_path(self, path_uri: Any) -> Optional[Dict[str, Any]]:
        """把任意本地曲库路径解析成训练曲目条目 {path, fingerprint, title, artist, album}。"""
        p = _norm_local_file(path_uri)
        if not p or not os.path.isfile(p):
            return None
        try:
            fp = stable_fingerprint(p)
        except Exception:
            fp = ""
        if not fp:
            return None
        title = os.path.basename(p)
        artist, album = "", ""
        try:
            from .meta import probe_file_detail
            d = probe_file_detail(p)
            tg = d.get("tags") or {}
            title = str(tg.get("title") or "") or title
            artist = str(tg.get("artist") or "") or artist
            album = str(tg.get("album") or "") or album
        except Exception:
            pass
        return {"path": local_uri(p), "fingerprint": fp, "title": title,
                "artist": artist, "album": album}

    def _normalize_track_entries(self, raw: Any) -> List[Dict[str, Any]]:
        """训练曲目归一：接受 旧格式（打星池指纹字符串）、本地路径字符串 或 条目对象，
        输出统一条目列表。按文件路径去重以忠实保留用户勾选清单（同内容不同路径各保留）。"""
        liked_by_fp = {x["fingerprint"]: x for x in self._liked_pool()}
        out: List[Dict[str, Any]] = []
        seen_paths: set = set()
        for it in (raw or []):
            entry: Optional[Dict[str, Any]] = None
            if isinstance(it, dict):
                uri = str(it.get("path") or "")
                if uri:
                    entry = self._track_entry_from_path(uri)
                else:
                    fp = str(it.get("fingerprint") or "")
                    src = liked_by_fp.get(fp)
                    if src:
                        entry = {"path": src["path"], "fingerprint": fp,
                                 "title": src["title"], "artist": src["artist"],
                                 "album": src["album"]}
            else:
                s = str(it or "").strip()
                if s.startswith("local:") or s.startswith("/"):
                    entry = self._track_entry_from_path(s)
                if entry is None:
                    src = liked_by_fp.get(s)
                    if src:
                        entry = {"path": src["path"], "fingerprint": src["fingerprint"],
                                 "title": src["title"], "artist": src["artist"],
                                 "album": src["album"]}
            if not entry or not entry.get("fingerprint"):
                continue
            pkey = str(entry.get("path") or entry["fingerprint"])
            if pkey in seen_paths:
                continue
            seen_paths.add(pkey)
            out.append(entry)
        return out

    def _liked_entries(self) -> List[Dict[str, Any]]:
        """主模型一键全选：全部打星曲目转条目。"""
        return [{"path": x["path"], "fingerprint": x["fingerprint"],
                 "title": x["title"], "artist": x["artist"], "album": x["album"]}
                for x in self._liked_pool() if x.get("fingerprint")]

    def create_model(self, name: Any, kind: Any, track_fps: Any, folders: Any = None,
                     exclude_paths: Any = None) -> Dict[str, Any]:
        self._migrate_unnamed_models()
        keep_main = self._ensure_single_main_model(force=True)
        nm = str(name or "").strip()
        kd = str(kind or "sub").strip()
        if kd not in ("main", "sub"):
            return {"ok": False, "error": "模型类型只能是主模型或子模型"}
        if kd == "main":
            # 主模型全局唯一：任何「新建/训练主模型」请求都只指向同一个主模型，绝不产生第二个主模型
            entries = self._liked_entries()
            if not entries:
                return {"ok": False, "error": "还没有打星的喜欢曲目，请先给曲目打星"}
            with _conn() as c:
                row = c.execute(
                    "SELECT * FROM models WHERE encoder=? AND (kind='main' OR kind IS NULL) ORDER BY id ASC LIMIT 1",
                    (MODEL_VERSION,)).fetchone()
                mid = int(row["id"]) if row else int(keep_main or 0)
                cur_name = str(row["name"] or "") if row else ""
                new_name = cur_name
                if nm and _auto_main_name(cur_name) and not _auto_main_name(nm):
                    if not self._model_name_exists(nm, exclude_id=mid):
                        new_name = nm
                c.execute("UPDATE models SET name=?, kind='main', train_tracks=?, updated_at=? WHERE id=?",
                          (new_name, json.dumps(entries, ensure_ascii=False), time.time(), mid))
            self._meta_set("default_main_model_id", mid)
            out = self._get_model_by_id(mid)
            return {"ok": True, "model": out, "alreadyExists": True}
        if not nm:
            nm = self._unique_model_name("口味模型")
        elif self._model_name_exists(nm):
            return {"ok": False, "error": "已存在同名模型「%s」，请换个名字区分" % nm}
        now = time.time()
        try:
            with _conn() as c:
                cur = c.execute(
                    "INSERT INTO models(version,encoder,weights,meta,summary_text,name,kind,"
                    "status,train_tracks,updated_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    ("", MODEL_VERSION, "{}", "{}", "", nm, "sub", "draft",
                     "[]", now, now),
                )
                mid = int(cur.lastrowid)
        except Exception as e:
            return {"ok": False, "error": str(e)[:160]}
        out = self.update_model_selection(mid, tracks=track_fps or [],
                                          folders=folders if folders is not None else [],
                                          exclude_paths=exclude_paths or [])
        if not out.get("ok"):
            with _conn() as c:
                c.execute("DELETE FROM models WHERE id=?", (mid,))
            mp = self._all_model_sources()
            mp.pop(str(mid), None)
            self._meta_set(self.MODEL_SOURCES_KEY, mp)
            return {"ok": False, "error": out.get("error") or "请先在文件夹歌单或曲库勾选至少一首歌曲"}
        return {"ok": True, "model": self._get_model_by_id(mid)}

    def _get_model_by_id(self, mid: int) -> Optional[Dict[str, Any]]:
        with _conn() as c:
            row = c.execute("SELECT * FROM models WHERE id=?", (int(mid),)).fetchone()
        return self._model_dict(row) if row else None

    def rename_model(self, mid: Any, name: Any) -> Dict[str, Any]:
        nm = str(name or "").strip()
        if not nm:
            return {"ok": False, "error": "模型名称不能为空"}
        if not self._get_model_by_id(int(mid)):
            return {"ok": False, "error": "模型不存在"}
        if self._model_name_exists(nm, exclude_id=int(mid)):
            return {"ok": False, "error": "已存在同名模型「%s」，请换个名字区分" % nm}
        with _conn() as c:
            c.execute(
                "UPDATE models SET name=?, updated_at=? WHERE id=?",
                (nm, time.time(), int(mid)))
        return {"ok": True, "model": self._get_model_by_id(int(mid))}

    def update_model_tracks(self, mid: Any, track_fps: Any) -> Dict[str, Any]:
        return self.update_model_selection(int(mid), tracks=track_fps)

    def publish_model(self, mid: Any, published: Any) -> Dict[str, Any]:
        model = self._get_model_by_id(int(mid))
        if not model:
            return {"ok": False, "error": "模型不存在"}
        want = bool(published)
        if want and not model.get("hasWeights"):
            return {"ok": False, "error": "模型还没有训练完成，训练完成后会自动参与打分"}
        with _conn() as c:
            c.execute(
                "UPDATE models SET status=?, updated_at=? WHERE id=?",
                ("published" if want else "draft", time.time(), int(mid)))
        return {"ok": True, "model": self._get_model_by_id(int(mid))}

    def delete_model(self, mid: Any) -> Dict[str, Any]:
        model = self._get_model_by_id(int(mid))
        if not model:
            return {"ok": False, "error": "模型不存在"}
        if model.get("kind") == "main":
            # 主模型唯一保留：删除主模型等价于清空其训练权重并重置名称为「主模型」，不留下第二个主模型位
            entries = self._liked_entries()
            with _conn() as c:
                c.execute(
                    "UPDATE models SET version='', weights='{}', meta='{}', summary_text='', "
                    "name='主模型', kind='main', train_tracks=?, status='published', updated_at=? WHERE id=?",
                    (json.dumps(entries, ensure_ascii=False), time.time(), int(mid)))
            self._meta_set("default_main_model_id", int(mid))
            self._main_ensured_at = 0
            return {"ok": True, "reset": True, "model": self._get_model_by_id(int(mid))}
        with _conn() as c:
            cur = c.execute("DELETE FROM models WHERE id=?", (int(mid),))
            if cur.rowcount == 0:
                return {"ok": False, "error": "模型不存在"}
        mp = self._all_model_sources()
        if mp.pop(str(int(mid)), None) is not None:
            self._meta_set(self.MODEL_SOURCES_KEY, mp)
        keep = self._ensure_single_main_model(force=True)
        if str(self._meta_get("active_model_id", 0)) == str(int(mid)):
            self._meta_set("active_model_id", int(keep or 0))
        return {"ok": True}

    def _voting_models(self) -> List[Dict[str, Any]]:
        """参与打分投票的模型 = 全部「已发布」且已训练的模型（含主/子，无隐藏主模型特例）。"""
        out: List[Dict[str, Any]] = []
        for r in self._published_voter_rows():
            try:
                out.append({
                    "id": int(r["id"]), "version": r["version"] or "", "encoder": r["encoder"],
                    "weights": json.loads(r["weights"] or "{}"),
                    "meta": json.loads(r["meta"] or "{}"),
                    "summary": r["summary_text"] or "",
                    "name": r["name"] or "", "kind": r["kind"] or "main",
                    "createdAt": r["created_at"],
                })
            except Exception:
                continue
        return out

    def active_model(self) -> Optional[Dict[str, Any]]:
        keep = self._ensure_single_main_model()
        try:
            with _conn() as c:
                rows = c.execute(
                    "SELECT * FROM models WHERE encoder=? AND (kind='main' OR kind IS NULL) ORDER BY id ASC",
                    (MODEL_VERSION,),
                ).fetchall()
                row = None
                for r in rows:
                    if self._row_has_weights(r) and (r["status"] or "published") == "published":
                        row = r
                        break
                if row is None and rows:
                    row = rows[0]
                if row is None:
                    # 极端情况下无主模型则退回 active_model_id
                    mid = self._meta_get("active_model_id", 0) or 0
                    if mid:
                        row = c.execute("SELECT * FROM models WHERE id=? AND encoder=?",
                                        (int(mid), MODEL_VERSION)).fetchone()
                if row is None and keep:
                    row = c.execute("SELECT * FROM models WHERE id=?", (int(keep),)).fetchone()
                if row is None:
                    return None
                return {
                    "id": row["id"], "version": row["version"], "encoder": row["encoder"],
                    "weights": json.loads(row["weights"] or "{}"),
                    "meta": json.loads(row["meta"] or "{}"),
                    "summary": row["summary_text"] or "",
                    "name": row["name"] or "", "kind": row["kind"] or "main",
                    "status": row["status"] or "published",
                    "createdAt": row["created_at"],
                }
        except Exception:
            return None

    # ---------- training ----------
    def start_training(self, force: bool = True, source: str = "manual") -> Dict[str, Any]:
        """兼容旧「训练」入口与自动训练：统一训练一个可见的命名主模型，不再产生无名隐藏模型。

        首次触发时若没有任何主模型，自动创建「主模型」（默认已发布，保持旧版训练后即可打分的行为）；
        之后每次触发原地重训该主模型（全选当前打星曲目 + 共享不喜欢），行 id 不变、版本号更新。
        """
        self._migrate_unnamed_models()
        self._ensure_single_main_model(force=True)
        target_id = 0
        try:
            with _conn() as c:
                rows = c.execute(
                    "SELECT id,kind FROM models WHERE encoder=? ORDER BY id ASC", (MODEL_VERSION,)
                ).fetchall()
            main_ids = [int(r["id"]) for r in rows if (r["kind"] or "main") == "main"]
            dmid = int(self._meta_get("default_main_model_id", 0) or 0)
            if dmid and dmid in main_ids:
                target_id = dmid
            elif main_ids:
                target_id = main_ids[0]
        except Exception:
            target_id = 0
        now = time.time()
        entries = self._liked_entries()
        if not target_id:
            nm = self._unique_model_name("主模型")
            try:
                with _conn() as c:
                    cur = c.execute(
                        "INSERT INTO models(version,encoder,weights,meta,summary_text,name,kind,"
                        "status,train_tracks,updated_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        ("", MODEL_VERSION, "{}", "{}", "", nm, "main", "published",
                         json.dumps(entries, ensure_ascii=False), now, now),
                    )
                    target_id = int(cur.lastrowid)
            except Exception as e:
                return {"ok": False, "error": "创建主模型失败：%s" % str(e)[:120]}
        self._meta_set("default_main_model_id", int(target_id))
        try:
            with _conn() as c:
                c.execute(
                    "UPDATE models SET train_tracks=?, updated_at=? WHERE id=?",
                    (json.dumps(entries, ensure_ascii=False), now, int(target_id)),
                )
        except Exception:
            pass
        return self.start_model_training(int(target_id), source=str(source or "manual"))

    def _active_label_rows(self) -> List[Dict[str, Any]]:
        with _conn() as c:
            rows = self._latest_labels(c)
            return [{
                "fingerprint": r["fingerprint"], "kind": r["action"],
                "rating": int(r["rating"] or 0), "path": r["path"] or "",
                "title": r["title"] or "", "artist": r["artist"] or "",
                "album": r["album"] or "", "event_id": r["id"],
            } for r in rows]

    def _build_train_samples(self, labels: List[Dict[str, Any]]
                             ) -> Tuple[List[Dict[str, Any]], int, int]:
        samples: List[Dict[str, Any]] = []
        unavailable = 0
        semantic_missing = 0
        # 不在整段特征提取期间持有写事务，避免阻塞用户正在进行的打星/不喜欢保存。
        for idx, lab in enumerate(labels):
            self._train_state.update({"phase": "embedding", "done": idx,
                                      "total": len(labels),
                                      "message": "分析音频与语义特征 %d/%d" % (idx + 1, len(labels))})
            fp = lab["fingerprint"]
            with _conn() as c:
                got = self._get_embedding(c, fp)
            p = _norm_local_file(lab["path"])
            if got is None:
                if p and os.path.isfile(p):
                    try:
                        vec, prof = extract_embedding(p)
                        with _conn() as c:
                            self._save_embedding(c, fp, vec, prof)
                            c.commit()
                        got = (vec, prof)
                    except Exception as e:
                        _log("embedding failed %s: %s" % (os.path.basename(p), e))
                        got = None
                else:
                    got = None
            if got is None:
                unavailable += 1
                continue
            vec, prof = got
            # 预训练语义画像：按 fingerprint 缓存；老设备升级后每首只分析一次。
            with _conn() as c:
                sem = self._get_semantic(c, fp)
            if sem is None and p and os.path.isfile(p):
                if semantic_lib.available():
                    try:
                        sem_new = semantic_lib.analyze_file(p)
                        if sem_new:
                            with _conn() as c:
                                self._save_semantic(c, fp, sem_new)
                                c.commit()
                            sem = sem_new
                    except Exception as e:
                        _log("semantic failed %s: %s" % (os.path.basename(p), e))
            if sem is None:
                semantic_missing += 1
            concepts = semantic_lib.model_concepts_from_profile(sem)
            samples.append(dict(lab, vec=vec, profile=prof, semantic=sem, concepts=concepts))
        return samples, unavailable, semantic_missing

    # ---------- 命名模型训练（主模型 / 子模型） ----------
    def start_model_training(self, mid: Any, source: str = "model") -> Dict[str, Any]:
        with self._lock:
            if self._train_state.get("running"):
                return {"ok": True, "alreadyRunning": True, "state": self.training_state()}
            model = self._get_model_by_id(int(mid))
            if not model:
                return {"ok": False, "error": "模型不存在"}
            # 主模型每次训练实时全选最新打星曲目；子模型训练前自动同步绑定文件夹的新增曲目
            if model.get("kind") == "main":
                self._ensure_single_main_model(force=True)
                entries = self._liked_entries()
            else:
                entries = self._sync_submodel_sources(int(mid), persist=True)["entries"]
            seen_lfp = set()
            liked = []
            for e in entries:
                if e["fingerprint"] in seen_lfp:
                    continue
                seen_lfp.add(e["fingerprint"])
                liked.append({
                    "fingerprint": e["fingerprint"], "kind": "like", "rating": 4,
                    "path": e.get("path") or "", "title": e.get("title") or "",
                    "artist": e.get("artist") or "", "album": e.get("album") or "",
                    "event_id": 0,
                })
            with _conn() as c:
                rows = self._latest_labels(c)
            disliked = [{
                "fingerprint": r["fingerprint"], "kind": r["action"],
                "rating": int(r["rating"] or 0), "path": r["path"] or "",
                "title": r["title"] or "", "artist": r["artist"] or "",
                "album": r["album"] or "", "event_id": r["id"],
            } for r in rows if r["action"] == "dislike"]
            labels = liked + disliked
            if len(labels) < MIN_TRAIN_SAMPLES:
                return {"ok": False,
                        "error": "至少需要 2 首曲目才能训练（所选喜欢曲目 + 共享的不喜欢曲目）"}
            with _conn() as c:
                c.execute(
                    "UPDATE models SET train_tracks=?, updated_at=? WHERE id=?",
                    (json.dumps(entries, ensure_ascii=False), time.time(), int(mid)),
                )
            self._train_state = {
                "running": True, "phase": "prepare", "message": "准备训练…",
                "done": 0, "total": len(labels), "error": "",
                "modelId": int(mid), "modelName": model.get("name") or "",
                "source": str(source or "model"),
                "startedAt": time.time(), "finishedAt": 0,
            }
            th = threading.Thread(target=self._model_train_worker,
                                  args=(int(mid), model.get("name") or "", str(source or "model")), daemon=True)
            self._train_thread = th
            th.start()
        return {"ok": True, "started": True, "state": self.training_state()}

    def _model_train_worker(self, mid: int, name: str, source: str = "model") -> None:
        started = time.time()
        try:
            model = self._get_model_by_id(mid)
            if not model:
                raise RuntimeError("模型不存在")
            if model.get("kind") == "main":
                entries = self._liked_entries()
            else:
                entries = self._sync_submodel_sources(int(mid), persist=False)["entries"]
            seen_lfp = set()
            liked = []
            for e in entries:
                if e["fingerprint"] in seen_lfp:
                    continue
                seen_lfp.add(e["fingerprint"])
                liked.append({
                    "fingerprint": e["fingerprint"], "kind": "like", "rating": 4,
                    "path": e.get("path") or "", "title": e.get("title") or "",
                    "artist": e.get("artist") or "", "album": e.get("album") or "",
                    "event_id": 0,
                })
            with _conn() as c:
                rows = self._latest_labels(c)
            disliked = [{
                "fingerprint": r["fingerprint"], "kind": r["action"],
                "rating": int(r["rating"] or 0), "path": r["path"] or "",
                "title": r["title"] or "", "artist": r["artist"] or "",
                "album": r["album"] or "", "event_id": r["id"],
            } for r in rows if r["action"] == "dislike"]
            labels = liked + disliked
            samples, unavailable, semantic_missing = self._build_train_samples(labels)
            if len(samples) < MIN_TRAIN_SAMPLES:
                raise RuntimeError("可用于训练的音频不足（需要至少 2 首，且文件不能已被删除或无法解码）")
            self._train_state.update({"phase": "train",
                                      "message": "训练「%s」…" % (name or "模型"),
                                      "done": len(labels), "total": len(labels)})
            weights, meta = _train_weights(samples)
            meta["unavailable"] = unavailable
            meta["semanticMissing"] = semantic_missing
            meta["source"] = ("model:" + str(mid)) if source == "model" else str(source)
            meta["summaryVersion"] = SUMMARY_REPORT_VERSION
            summary = self._build_summary(weights, meta, samples)
            version = "pref-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(started)) + ("-%05d" % ((time.time_ns() // 100000) % 100000))
            with _conn() as c:
                c.execute(
                    "UPDATE models SET version=?, weights=?, meta=?, summary_text=?, train_tracks=?, status='published', updated_at=? WHERE id=?",
                    (version, json.dumps(weights, ensure_ascii=False),
                     json.dumps(meta, ensure_ascii=False), summary,
                     json.dumps(entries, ensure_ascii=False), time.time(), mid),
                )
            # 报告来源指向最近训练的模型；只有主模型重训才刷新自动训练样本水位（主模型=全量打星）
            self._meta_set("active_model_id", int(mid))
            if model.get("kind") == "main":
                self._meta_set("last_train_event_id", max([int(r["id"]) for r in rows] or [0]))
                self._meta_set("last_trained_at", started)
            if str(source or "").startswith("auto"):
                att = self._meta_get("auto_train_attempt", {}) or {}
                if isinstance(att, dict):
                    att["ok"] = True
                    att["finishedAt"] = time.time()
                    self._meta_set("auto_train_attempt", att)
            self._train_state.update({
                "running": False, "phase": "done", "message": "「%s」训练完成，已自动参与打分" % (name or "模型"),
                "done": len(samples), "total": len(labels), "error": "",
                "modelId": mid, "finishedAt": time.time(),
            })
        except Exception as e:
            _log("model train failed (%s): %s" % (mid, e))
            self._train_state.update({
                "running": False, "phase": "error", "message": "",
                "error": str(e)[:240], "modelId": mid, "finishedAt": time.time(),
            })
            try:
                if str(source or "").startswith("auto"):
                    att = self._meta_get("auto_train_attempt", {}) or {}
                    if isinstance(att, dict):
                        att["ok"] = False
                        att["error"] = str(e)[:160]
                        att["finishedAt"] = time.time()
                        self._meta_set("auto_train_attempt", att)
            except Exception:
                pass

    def training_state(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._train_state)

    def _build_summary(self, weights: Dict[str, Any], meta: Dict[str, Any],
                       samples: List[Dict[str, Any]]) -> str:
        """把训练结果归纳成音乐语言（不列曲目名，不展示技术准确率指标）。

        只在有足够音频特征证据时使用“管弦/器乐”“说唱/人声律动”等风格表述；
        否则退回到可验证的音色、节奏、调性、动态描述，避免过度断言。
        """
        pos = [s for s in samples if s["kind"] == "like"]
        neg = [s for s in samples if s["kind"] == "dislike"]
        n_pos, n_neg = len(pos), len(neg)
        keys = ("energy", "brightness", "bass", "mids", "highs", "dynamics", "rhythm",
                "flux", "flatness", "harmonicity", "percussive", "speech_mod",
                "beat", "key_strength", "mode_major", "contrast", "tempo", "tempo_norm")

        def clamp(v, a=0.0, b=1.0):
            return max(a, min(b, float(v or 0.0)))

        def mean_profile(items):
            out = {}
            for k in keys:
                vals = [float((x.get("profile") or {}).get(k, 0.0) or 0.0) for x in items]
                out[k] = sum(vals) / len(vals) if vals else 0.0
            return out

        def orch_score(p):
            return clamp(0.30 * p.get("harmonicity", 0) + 0.24 * (1.0 - p.get("percussive", 0)) +
                         0.14 * (1.0 - min(1.0, p.get("rhythm", 0))) +
                         0.15 * p.get("dynamics", 0) + 0.10 * p.get("contrast", 0) +
                         0.07 * (1.0 - p.get("speech_mod", 0)))

        def rap_score(p):
            return clamp(0.30 * p.get("percussive", 0) + 0.24 * p.get("rhythm", 0) +
                         0.22 * p.get("speech_mod", 0) + 0.12 * p.get("mids", 0) +
                         0.07 * p.get("beat", 0) + 0.05 * (1.0 - p.get("harmonicity", 0)))

        def style_phrase(p, other):
            o, r = orch_score(p), rap_score(p)
            if other is not None:
                oo, ro = orch_score(other), rap_score(other)
                do, dr = o - oo, r - ro
                if dr >= 0.07 and dr >= do:
                    return ("更接近说唱/人声律动型音乐：鼓点与节奏脉冲更突出，中频的口语化节奏更密，"
                            "持续和声铺底相对较少")
                if do >= 0.07:
                    return ("更接近管弦/原声器乐质感：持续音与和声铺底更多，打击乐占比相对较低，"
                            "声音更连贯、动态更舒展")
                # 明显弱于另一组时，也给出方向性描述
                if ro - r >= 0.07 and do <= -0.04:
                    return "管弦/原声器乐质感相对较弱，音乐更依赖节拍与短促的节奏推进"
                if oo - o >= 0.07 and dr <= -0.04:
                    return "节奏脉冲和口语化人声律动相对较弱，更偏向持续音与和声铺底"
                if p.get("harmonicity", 0) - other.get("harmonicity", 0) >= 0.08:
                    return "持续音与有调性的和声成分更多，器乐感更强"
                if p.get("percussive", 0) - other.get("percussive", 0) >= 0.08:
                    return "鼓点和短促脉冲更突出，节奏驱动感更强"
                return ""
            if r >= 0.58 and r > o + 0.03:
                return "较接近说唱/人声律动型音乐：鼓点与节奏脉冲突出，口语化节奏较密，持续和声较少"
            if o >= 0.60 and o >= r:
                return "较接近管弦/原声器乐质感：持续音、和声铺底和较宽的动态更明显，打击乐比例较低"
            if p.get("percussive", 0) >= 0.45:
                return "节奏脉冲和打击乐成分较突出"
            return "以持续音和声与器乐色彩为主" if p.get("harmonicity", 0) >= 0.55 else ""

        def timbre_phrase(p, other):
            out = []
            def diff(k):
                return p.get(k, 0) - other.get(k, 0) if other is not None else 0.0
            b = p.get("brightness", 0)
            if other is not None:
                if diff("brightness") >= 0.045:
                    out.append("音色更明亮、高频更突出")
                elif diff("brightness") <= -0.045:
                    out.append("音色更偏暗、高频更收敛")
                if diff("bass") >= 0.055:
                    out.append("低频更厚实")
                elif diff("bass") <= -0.055:
                    out.append("低频更轻、更干净")
                if diff("flatness") >= 0.055:
                    out.append("质感更粗粝、颗粒感更强")
                elif diff("flatness") <= -0.055:
                    out.append("质感更平滑、音色更圆润")
                if diff("contrast") >= 0.05:
                    out.append("音色轮廓更锐利、层次更分明")
                elif diff("contrast") <= -0.05:
                    out.append("音色更融合、层次更柔")
            else:
                if b >= 0.48: out.append("音色偏明亮")
                elif b <= 0.28: out.append("音色偏暗、偏暖")
                if p.get("bass", 0) >= 0.52: out.append("低频较厚实")
                if p.get("flatness", 0) >= 0.55: out.append("音色颗粒感较明显")
                elif p.get("flatness", 0) <= 0.25: out.append("音色平滑圆润")
            return "，".join(out[:3])

        def rhythm_phrase(p, other):
            out = []
            def diff(k):
                return p.get(k, 0) - other.get(k, 0) if other is not None else 0.0
            beat = p.get("beat", 0)
            tempo = p.get("tempo", 0)
            if other is None:
                if beat >= 0.18 and tempo > 0:
                    out.append("拍速约 %d BPM，节拍脉冲较清楚" % int(round(tempo)))
                elif beat < 0.18:
                    out.append("节拍脉冲不明显、节奏较自由舒缓")
                if p.get("rhythm", 0) >= 0.34: out.append("节奏密度偏高")
                elif p.get("rhythm", 0) <= 0.12: out.append("节奏密度偏低")
                if p.get("percussive", 0) >= 0.36: out.append("打击乐比例较高")
                elif p.get("percussive", 0) <= 0.14: out.append("打击乐比例较低")
                return "，".join(out[:3])
            # 两组对比：只写有相对差异的项，共性的节拍/拍速交给“共同点”单独说明，
            # 避免喜欢和不喜欢两段都重复“节拍脉冲较清楚”造成方向重叠的错觉。
            db = diff("beat")
            if db >= 0.07:
                out.append("节拍脉冲更明显")
            elif db <= -0.07:
                out.append("节拍脉冲更弱")
            ot = float(other.get("tempo", 0) or 0)
            if tempo > 0 and ot > 0 and abs(tempo - ot) >= 3.0:
                out.append("拍速约 %d BPM" % int(round(tempo)))
            dr = diff("rhythm")
            if dr >= 0.07:
                out.append("节奏密度更高")
            elif dr <= -0.07:
                out.append("节奏密度更低")
            dp = diff("percussive")
            if dp >= 0.07:
                out.append("打击乐/鼓点比例更高")
            elif dp <= -0.07:
                out.append("打击乐/鼓点比例更低")
            ds = diff("speech_mod")
            if ds >= 0.06:
                out.append("中频口语化节奏更突出")
            elif ds <= -0.06:
                out.append("口语化/短音节节奏更少")
            return "，".join(out[:4])

        def tonal_phrase(p, other):
            out = []
            ks = p.get("key_strength", 0)
            mm = p.get("mode_major", 0.5)
            if other is None:
                if ks >= 0.42:
                    out.append("调性中心较明确")
                elif ks <= 0.22:
                    out.append("调性较游离、半音化或噪音化成分较多")
                if ks >= 0.28:
                    if mm >= 0.58: out.append("偏大调色彩")
                    elif mm <= 0.42: out.append("偏小调/暗色调")
                if p.get("harmonicity", 0) >= 0.58:
                    out.append("和声与持续音成分较多")
                return "，".join(out[:3])
            # 对比模式：调性/大小调只在两组确有差异时写入方向；相同则归入共同点。
            dks = ks - other.get("key_strength", 0)
            if dks >= 0.08:
                out.append("调性中心更明确")
            elif dks <= -0.08:
                out.append("调性中心较弱、更偏游离")
            dmm = mm - other.get("mode_major", 0.5)
            if dmm >= 0.08:
                out.append("大调色彩更明显")
            elif dmm <= -0.08:
                out.append("更偏小调/暗色调")
            dh = p.get("harmonicity", 0) - other.get("harmonicity", 0)
            if dh >= 0.06:
                out.append("和声持续感更强")
            elif dh <= -0.06:
                out.append("和声持续感较弱")
            return "，".join(out[:3])

        def dynamic_phrase(p, other):
            d = p.get("dynamics", 0)
            if other is not None:
                if d - other.get("dynamics", 0) >= 0.06:
                    return "动态起伏更明显、强弱对比更大"
                if d - other.get("dynamics", 0) <= -0.06:
                    return "动态更平缓、整体更克制"
                return ""
            if d >= 0.46: return "动态起伏明显、强弱对比大"
            if d <= 0.24: return "动态较平缓、整体更克制"
            return ""

        def describe_group(p, other):
            chunks = []
            st = style_phrase(p, other)
            if st: chunks.append(st)
            times = [timbre_phrase(p, other), rhythm_phrase(p, other),
                     tonal_phrase(p, other), dynamic_phrase(p, other)]
            chunks.extend([x for x in times if x])
            return "；".join(chunks[:4])

        lines = ["我目前对你的理解："]
        counts = []
        if n_pos: counts.append("%d 首喜欢" % n_pos)
        if n_neg: counts.append("%d 首不喜欢" % n_neg)
        if counts:
            lines.append("这次学习了 " + "、".join(counts) + " 的曲目，下面从预训练音乐语义和声学特征两个层面归纳，不列具体曲目。")

        # ---- 预训练 YAMNet 语义 + 概念瓶颈权重：乐器 / 人声 / 曲风 / 节奏类型 ----
        sem_samples = [s for s in samples if s.get("semantic")]
        if sem_samples:
            kdim = semantic_lib.concept_dim()

            def pct(v):
                p = float(v) * 100.0
                return ("约%d%%" % int(round(p))) if p >= 10.0 else ("约%.1f%%" % p)

            groups = _report_concept_groups()
            g_labels = [g["label"] for g in groups]
            g_n = len(groups)

            # 展示口径（和模型输入解耦）：
            # 1) 每首曲的概念先除以该曲 Music 主类概率（还原被父级泛标签吸收的概率质量，
            #    近似“在是音乐的前提下该概念有多强”）；
            # 2) 把标签重叠的概念合并成展示分组（组内取最大），避免同一信号重复计；
            # 3) 再对组内曲目求平均，最后除以 20 个展示分组的总强度 → 构成占比合计 100%。
            # 原始 23 维概念仍原样送进模型，这里只是把数字换算成用户能直接比较的份额。
            def mean_group(items, relative=True):
                out = [0.0] * g_n
                its = [s for s in items if s.get("semantic")]
                if not its:
                    return out
                for s in its:
                    gv = _collapse_report_concepts(
                        semantic_lib.concepts_from_profile(s.get("semantic"), relative=relative))
                    for i in range(min(g_n, len(gv))):
                        out[i] += float(gv[i] or 0.0)
                return [v / len(its) for v in out]

            def shares(vec):
                tot = sum(max(0.0, float(v)) for v in vec)
                if tot <= 0:
                    return [0.0] * len(vec)
                return [max(0.0, float(v)) / tot for v in vec]

            pos_sem = [s for s in pos if s.get("semantic")]
            neg_sem = [s for s in neg if s.get("semantic")]
            pos_g = mean_group(pos_sem, relative=True)
            neg_g = mean_group(neg_sem, relative=True)
            pos_sh = shares(pos_g)
            neg_sh = shares(neg_g)

            def presence(shvec, other_sh=None, topn=4, min_share=0.02):
                arr = []
                for i in range(g_n):
                    v = float(shvec[i])
                    # 强度门槛：该元素在原始相对强度上也要有可见信号，避免极弱噪声被占比放大
                    if v < min_share or max(pos_g[i], neg_g[i]) < 0.008:
                        continue
                    if other_sh is not None and v <= other_sh[i] + 0.004:
                        continue
                    arr.append((v, g_labels[i]))
                arr.sort(reverse=True)
                return "、".join("%s（%s）" % (lab, pct(v)) for v, lab in arr[:topn])

            p_pres = presence(pos_sh, neg_sh if neg_sem else None)
            n_pres = presence(neg_sh, pos_sh if pos_sem else None)
            if p_pres or n_pres:
                lines.append("预训练 YAMNet 音乐语义（已剔除 Music、Silence 等通用标签；百分比为各音乐元素在全部已识别音乐概念中的构成占比，全部概念合计 100%，同一首曲可同时命中多个元素，不代表曲目比例；这里只列出较突出的几项）：")
                if p_pres:
                    lines.append("你喜欢组里相对更突出的音乐元素：" + p_pres + "。")
                if n_pres:
                    lines.append("你不喜欢组里相对更突出的音乐元素：" + n_pres + "。")
                if pos_sem and neg_sem:
                    diffs = []
                    for i in range(g_n):
                        d = pos_g[i] - neg_g[i]
                        if max(pos_g[i], neg_g[i]) >= 0.008 and abs(d) >= 0.006:
                            diffs.append((abs(d), d, g_labels[i]))
                    diffs.sort(reverse=True)
                    pos_d = [lab for _, d, lab in diffs if d > 0][:3]
                    neg_d = [lab for _, d, lab in diffs if d < 0][:3]
                    if pos_d or neg_d:
                        parts = []
                        if pos_d:
                            parts.append("喜欢组更偏" + "、".join(pos_d))
                        if neg_d:
                            parts.append("不喜欢组更偏" + "、".join(neg_d))
                        lines.append("两组语义差异最明显：" + "；".join(parts) + "。")
            else:
                lines.append("预训练 YAMNet 目前没有识别到足够稳定的乐器/人声/风格概念；原始标签可看下方“语义诊断”。")
            # 概念瓶颈 skip 权重：模型真正学到的偏好/排斥方向，而非仅人工对比均值。
            # 展示按同一分组合并（同组内权重相加，对应模型里重复概念维度的实际合计贡献）。
            sl = weights.get("skip_l") or []
            sd = weights.get("skip_d") or []
            if len(sl) >= kdim and len(sd) >= kdim:
                favor = []
                reject_w = []
                for gi, g in enumerate(groups):
                    if max(pos_g[gi], neg_g[gi]) < 0.008:
                        continue
                    w = 0.0
                    for ci in g["members"]:
                        if ci < len(sl) and ci < len(sd):
                            w += float(sl[ci]) - float(sd[ci])
                    if w >= 0.02:
                        favor.append((w, g["label"]))
                    elif w <= -0.02:
                        reject_w.append((w, g["label"]))
                favor.sort(reverse=True)
                reject_w.sort()
                if favor:
                    lines.append("模型学到的正向偏好概念：" + "、".join(lab for _, lab in favor[:4]) + "。")
                if reject_w:
                    lines.append("模型学到的负向排斥概念：" + "、".join(lab for _, lab in reject_w[:4]) + "。")
                if not favor and not reject_w and not (p_pres or n_pres):
                    lines.append("预训练语义模型目前识别到的乐器/人声/风格信号较弱，或两组语义还比较接近；继续标记后会逐渐清晰。")
            else:
                lines.append("当前语义概念差异还不足以形成稳定的乐器/风格方向，继续标记后会逐渐清晰。")
        else:
            lines.append("本次训练没有可用的预训练语义画像，只能按声学特征归纳。")

        pos_prof = mean_profile(pos) if pos else {}
        neg_prof = mean_profile(neg) if neg else {}
        if pos:
            desc = describe_group(pos_prof, neg_prof if neg else None)
            lines.append("你喜欢的方向：" + (desc or "目前还没有形成足够清晰的声音特征倾向") + "。")
        if neg:
            desc = describe_group(neg_prof, pos_prof if pos else None)
            lines.append("你不喜欢的方向：" + (desc or "目前还没有形成足够清晰的声音特征倾向") + "。")
        if pos and neg:
            shared = []
            def both(fn):
                return fn(pos_prof) and fn(neg_prof)
            if both(lambda p: p.get("key_strength", 0) >= 0.42) and \
                    abs(pos_prof.get("key_strength", 0) - neg_prof.get("key_strength", 0)) < 0.08:
                shared.append("调性中心都较明确")
            if both(lambda p: p.get("mode_major", 0.5) >= 0.58) and \
                    abs(pos_prof.get("mode_major", 0.5) - neg_prof.get("mode_major", 0.5)) < 0.08:
                shared.append("都偏大调色彩")
            if both(lambda p: p.get("beat", 0) >= 0.18) and \
                    abs(pos_prof.get("beat", 0) - neg_prof.get("beat", 0)) < 0.07:
                shared.append("节拍脉冲都较清楚")
            if both(lambda p: p.get("harmonicity", 0) >= 0.55) and \
                    abs(pos_prof.get("harmonicity", 0) - neg_prof.get("harmonicity", 0)) < 0.06:
                shared.append("和声持续感都较强")
            tp, tn = pos_prof.get("tempo", 0), neg_prof.get("tempo", 0)
            if tp > 0 and tn > 0 and abs(tp - tn) <= 12:
                shared.append("拍速接近（约 %d 与 %d BPM）" % (int(round(tp)), int(round(tn))))
            if shared:
                lines.append("两组的共同点：" + "、".join(shared) + "；这些是共性，不作为区分依据。")
            dims = [
                ("brightness", "音色明暗"), ("bass", "低频厚度"), ("flatness", "音色粗粝度"),
                ("harmonicity", "持续和声与器乐感"), ("percussive", "打击乐/节奏脉冲"),
                ("rhythm", "节奏密度"), ("speech_mod", "口语化人声节奏"),
                ("dynamics", "动态对比"), ("key_strength", "调性清晰度"),
                ("contrast", "音色层次"),
            ]
            def vals(items, k):
                return [float((x.get("profile") or {}).get(k, 0.0) or 0.0) for x in items]
            scored = []
            effects = []
            for k, label in dims:
                delta = abs(pos_prof.get(k, 0) - neg_prof.get(k, 0))
                scored.append((delta, label))
                pv, nv = vals(pos, k), vals(neg, k)
                if len(pv) >= 2 and len(nv) >= 2:
                    mp, mn = sum(pv) / len(pv), sum(nv) / len(nv)
                    vp = sum((v - mp) ** 2 for v in pv) / max(1, len(pv) - 1)
                    vn = sum((v - mn) ** 2 for v in nv) / max(1, len(nv) - 1)
                    pooled = math.sqrt(max(1e-6, (vp + vn) / 2.0))
                    effects.append((abs(mp - mn) / pooled, label, delta))
            scored.sort(reverse=True)
            top = [label for delta, label in scored[:3] if delta >= 0.045]
            if top:
                lines.append("两组最明显的区别在：" + "、".join(top) + "。")
            # 用标准化差异（两组均值差 / 合并标准差）判断重叠程度，避免把“均值有小差异”
            # 误写成“分类稳定”；同时保留边界不确定区说明。
            effects.sort(reverse=True)
            if effects:
                top_eff = effects[:5]
                # 只统计本身也有可见均值差的方向，避免标准化差异被极小方差放大。
                usable = [e for e in top_eff if e[2] >= 0.03]
                mean_eff = (sum(e[0] for e in usable) / len(usable)) if usable else 0.0
                if mean_eff >= 0.8:
                    lines.append("两组在多项声音特征上的差异比较明显，多数曲目的特征偏向较清楚；边界附近的曲目会被放到“不确定”里。")
                elif mean_eff >= 0.45:
                    lines.append("两组在声音特征上有中等程度差异，但部分曲目特征会重叠，边界附近的曲目会被放到“不确定”里。")
                else:
                    lines.append("两组在声音特征上比较接近、重叠较多，边界附近的曲目会被放到“不确定”里。")
        if not neg:
            lines.append("目前你还没有标记“不喜欢”的曲目，所以现在只能归纳你喜欢的方向，还无法判断你排斥什么。")
        elif n_neg < 4:
            lines.append("目前“不喜欢”的样本还比较少，这部分判断会偏保守。")
        if not pos:
            lines.append("目前喜欢的样本还不多，我还不太了解你会被什么吸引。")
        if meta.get("unavailable"):
            lines.append("有 %d 条评价因为原文件已被删除且没有提前分析音频，暂时无法参与学习，但记录仍然保留。" % int(meta["unavailable"]))
        if meta.get("semanticMissing"):
            lines.append("有 %d 首缺少预训练语义画像（文件已删除或语义模型暂不可用），本次仅按声学特征参与。" % int(meta["semanticMissing"]))
        return "\n".join(lines)

    def _samples_from_cache(self, labels: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """只用本地已缓存的声学 embedding 与语义画像重建训练样本（不解码音频、不改任何数据）。"""
        out: List[Dict[str, Any]] = []
        with _conn() as c:
            for lab in labels:
                fp = lab.get("fingerprint") or ""
                got = self._get_embedding(c, fp)
                if got is None:
                    continue
                vec, prof = got
                sem = self._get_semantic(c, fp)
                out.append(dict(lab, vec=vec, profile=prof, semantic=sem))
        return out

    def _summary_for_model(self, active: Dict[str, Any]) -> str:
        """返回当前报告口径的理解文本；旧口径模型首次读取时用缓存特征重算并写回。

        只重写报告文字 models.summary_text 与 meta.summaryVersion，不改模型权重与训练数据，
        也不需要重新解码音频。新训练出的模型自带 SUMMARY_REPORT_VERSION，直接命中缓存。
        """
        mid = int(active.get("id") or 0)
        stored = active.get("summary") or ""
        meta = dict(active.get("meta") or {})
        cur_ver = int(meta.get("summaryVersion") or 0)
        cache = getattr(self, "_summary_cache", None)
        if cache is None:
            cache = {}
            self._summary_cache = cache
        if cur_ver >= SUMMARY_REPORT_VERSION and mid in cache:
            return cache[mid]
        try:
            weights = active.get("weights") or {}
            if not weights or not (meta.get("has_pos") or meta.get("has_neg")):
                cache[mid] = stored
                return stored
            labels = self._active_label_rows()
            last_ev = int(self._meta_get("last_train_event_id", 0) or 0)
            if last_ev > 0:
                labels = [l for l in labels if int(l.get("event_id") or 0) <= last_ev]
            samples = self._samples_from_cache(labels)
            if len(samples) < MIN_TRAIN_SAMPLES:
                cache[mid] = stored
                return stored
            text = self._build_summary(weights, meta, samples)
            cache.clear()
            cache[mid] = text
            if text and (text != stored or cur_ver < SUMMARY_REPORT_VERSION):
                try:
                    meta["summaryVersion"] = SUMMARY_REPORT_VERSION
                    with _conn() as c:
                        c.execute("UPDATE models SET summary_text=?, meta=? WHERE id=?",
                                  (text, json.dumps(meta, ensure_ascii=False), mid))
                        c.commit()
                    try:
                        active["meta"] = meta
                    except Exception:
                        pass
                except Exception as e:
                    _log("update model summary failed: %s" % e)
            return text
        except Exception as e:
            _log("rebuild model summary failed: %s" % e)
            cache[mid] = stored
            return stored

    def semantic_debug(self) -> Dict[str, Any]:
        """语义模型生效情况诊断（只读缓存，不触发重算，不改变任何状态）。"""
        labels = self._active_label_rows()
        groups = {"like": [l for l in labels if l["kind"] == "like"],
                  "dislike": [l for l in labels if l["kind"] == "dislike"]}
        kdim = semantic_lib.concept_dim()
        labels_c = semantic_lib.concept_labels()
        tag_names = semantic_lib.load_labels()
        tag_n = semantic_lib.TAG_COUNT
        generic_idx = set(semantic_lib.generic_tag_indexes())
        sums = {"like": [0.0] * tag_n, "dislike": [0.0] * tag_n}
        counts = {"like": 0, "dislike": 0}
        csums = {"like": [0.0] * kdim, "dislike": [0.0] * kdim}
        rsums = {"like": [0.0] * kdim, "dislike": [0.0] * kdim}
        modes: Dict[str, int] = {}
        missing: List[str] = []
        frames: List[int] = []
        all_zero = 0
        nonzero_n: List[int] = []
        max_scores: List[float] = []
        parsed: List[Dict[str, Any]] = []
        with _conn() as c:
            semantic_rows = int(c.execute(
                "SELECT COUNT(*) FROM semantic_embeddings WHERE model=? AND version=?",
                (semantic_lib.SEMANTIC_MODEL, semantic_lib.SEMANTIC_VERSION),
            ).fetchone()[0])
            for lab in labels:
                sem = self._get_semantic(c, lab["fingerprint"])
                if not sem:
                    missing.append(lab.get("title") or os.path.basename(lab.get("path") or "") or lab["fingerprint"][:8])
                    continue
                scores = [float(x or 0.0) for x in (sem.get("scores") or [])]
                if len(scores) < tag_n:
                    scores.extend([0.0] * (tag_n - len(scores)))
                scores = scores[:tag_n]
                mx = max(scores) if scores else 0.0
                nz = sum(1 for x in scores if x > 0.001)
                if mx <= 0.0001:
                    all_zero += 1
                nonzero_n.append(nz)
                max_scores.append(mx)
                frames.append(int(sem.get("frames") or 0))
                modes[str(sem.get("mode") or "unknown")] = modes.get(str(sem.get("mode") or "unknown"), 0) + 1
                kind = lab["kind"]
                if kind in sums:
                    counts[kind] += 1
                    for i in range(tag_n):
                        sums[kind][i] += scores[i]
                    cv = semantic_lib.concepts_from_profile(sem)
                    rv = semantic_lib.concepts_from_profile(sem, relative=True)
                    for i in range(kdim):
                        csums[kind][i] += float(cv[i] if i < len(cv) else 0.0)
                        rsums[kind][i] += float(rv[i] if i < len(rv) else 0.0)
                parsed.append({"kind": kind, "scores": scores, "sem": sem})

        def top_tags(kind: str, topn: int = 10, generic: bool = False) -> List[Dict[str, Any]]:
            n = counts.get(kind, 0)
            if not n:
                return []
            vals = [(sums[kind][i] / n, tag_names[i] if i < len(tag_names) else ("#%d" % i))
                    for i in range(tag_n) if (i in generic_idx) == bool(generic)]
            vals.sort(reverse=True)
            return [{"label": lab, "score": round(v, 5)} for v, lab in vals[:topn]]

        pos_top = top_tags("like", generic=False)
        neg_top = top_tags("dislike", generic=False)
        pos_generic = top_tags("like", topn=6, generic=True)
        neg_generic = top_tags("dislike", topn=6, generic=True)
        active = self.active_model()
        weights = active.get("weights") if active else {}
        meta = active.get("meta") if active else {}
        skip_l = list((weights or {}).get("skip_l") or [])
        skip_d = list((weights or {}).get("skip_d") or [])
        concept_rows = []
        for i in range(kdim):
            raw_pm = (csums["like"][i] / counts["like"]) if counts["like"] else 0.0
            raw_nm = (csums["dislike"][i] / counts["dislike"]) if counts["dislike"] else 0.0
            pm = (rsums["like"][i] / counts["like"]) if counts["like"] else 0.0
            nm = (rsums["dislike"][i] / counts["dislike"]) if counts["dislike"] else 0.0
            concept_rows.append({
                "key": semantic_lib.CONCEPTS[i].get("key", ""),
                "label": labels_c[i] if i < len(labels_c) else ("#%d" % i),
                "likeMean": round(pm, 5), "dislikeMean": round(nm, 5),
                "rawLikeMean": round(raw_pm, 5), "rawDislikeMean": round(raw_nm, 5),
                "diff": round(pm - nm, 5),
                "skipLike": round(float(skip_l[i]), 5) if i < len(skip_l) else None,
                "skipDislike": round(float(skip_d[i]), 5) if i < len(skip_d) else None,
                "netWeight": round((float(skip_l[i]) - float(skip_d[i])), 5)
                if i < len(skip_l) and i < len(skip_d) else None,
                "maxAbs": round(max(pm, nm), 5),
            })
        concept_rows.sort(key=lambda x: x["maxAbs"], reverse=True)

        logs: List[str] = []
        try:
            lp = os.path.join(DATA_DIR, "ac2.log")
            if os.path.isfile(lp):
                with open(lp, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()[-160:]
                for ln in lines:
                    low = ln.lower()
                    if "semantic" in low or "训练" in ln or "pref:" in low:
                        logs.append(ln.strip()[:220])
                logs = logs[-18:]
        except Exception:
            logs = []

        info = semantic_lib.info()
        lines = []
        lines.append("语义模型: %s (%s)  available=%s" % (info.get("model"), info.get("version"), info.get("available")))
        lines.append("语义缓存: %d 行；已标注曲目有语义 %d/%d，缺失 %d" %
                     (semantic_rows, len(parsed), len(labels), len(missing)))
        lines.append("推理模式: %s；帧数均值 %.1f；全零曲目 %d；平均非零类别 %.1f/%d；单曲最高标签均值 %.4f" % (
            ", ".join("%s=%d" % (k, v) for k, v in sorted(modes.items())) or "无",
            (sum(frames) / len(frames)) if frames else 0.0, all_zero,
            (sum(nonzero_n) / len(nonzero_n)) if nonzero_n else 0.0, tag_n,
            (sum(max_scores) / len(max_scores)) if max_scores else 0.0))
        if active:
            lines.append("当前模型: %s · acoustic %s + concepts %s = %s → hidden %s · semanticMissing=%s · conceptScale=%s" % (
                active.get("version"), meta.get("acoustic_dim"), meta.get("concept_dim"),
                meta.get("model_in_dim"), meta.get("hidden_dim"), meta.get("semanticMissing"),
                meta.get("concept_scale")))
        else:
            lines.append("当前模型: 无 v4 模型")
        if missing:
            lines.append("缺失语义的曲目(前10): " + "、".join(missing[:10]))
        lines.append("")
        lines.append("通用背景标签（AudioSet 父级/占位标签，已剔除，不参与音乐语义判断；数值为组内均值）:")
        lines.append("  喜欢: " + ("; ".join("%s %.4f" % (x["label"], x["score"]) for x in pos_generic) or "无"))
        lines.append("  不喜欢: " + ("; ".join("%s %.4f" % (x["label"], x["score"]) for x in neg_generic) or "无"))
        lines.append("")
        lines.append("喜欢组 YAMNet 特定高分标签（已剔除通用标签） (n=%d):" % counts.get("like", 0))
        lines.append("  " + ("; ".join("%s %.4f" % (x["label"], x["score"]) for x in pos_top) or "无"))
        lines.append("不喜欢组 YAMNet 特定高分标签（已剔除通用标签） (n=%d):" % counts.get("dislike", 0))
        lines.append("  " + ("; ".join("%s %.4f" % (x["label"], x["score"]) for x in neg_top) or "无"))
        lines.append("  （Music 主类原始概率均值：喜欢 %.4f / 不喜欢 %.4f；概念占比 = 原始概念均值 ÷ Music 主类概率）" % (
            (sums["like"][semantic_lib.label_index("Music")] / counts["like"]) if counts.get("like") and semantic_lib.label_index("Music") >= 0 else 0.0,
            (sums["dislike"][semantic_lib.label_index("Music")] / counts["dislike"]) if counts.get("dislike") and semantic_lib.label_index("Music") >= 0 else 0.0))
        lines.append("")
        lines.append("音乐概念（占 Music 主类比例均值 = 原始概念概率 ÷ 该曲 Music 主类概率；AudioSet 是多标签、概念之间并不互斥，各概念数值不相加为 100%；模型输入就使用这份相对强度，理解报告里的百分比则换算成下面的概念构成占比）:")
        lines.append("  %-14s %8s %8s %8s %9s %9s" % ("概念", "喜欢", "不喜欢", "差值", "偏好权重", "排斥权重"))
        for row in concept_rows[:12]:
            sl = "%.4f" % row["skipLike"] if row["skipLike"] is not None else "-"
            sd = "%.4f" % row["skipDislike"] if row["skipDislike"] is not None else "-"
            lines.append("  %-14s %8.4f %8.4f %+8.4f %9s %9s" % (
                row["label"][:14], row["likeMean"], row["dislikeMean"], row["diff"], sl, sd))
        if not parsed:
            lines.append("  （还没有任何缓存的语义画像；先点一次“开始训练”或对文件夹点“喜好分析”）")
        # 理解报告展示口径：合并标签重叠的概念（组内取最大）后按总强度归一，合计 100%
        rep_groups = _report_concept_groups()
        rep_acc = {"like": [0.0] * len(rep_groups), "dislike": [0.0] * len(rep_groups)}
        rep_n = {"like": 0, "dislike": 0}
        for it in parsed:
            kind = it.get("kind")
            if kind not in rep_acc:
                continue
            gv = _collapse_report_concepts(semantic_lib.concepts_from_profile(it.get("sem"), relative=True))
            for i in range(len(rep_groups)):
                rep_acc[kind][i] += float(gv[i] if i < len(gv) else 0.0)
            rep_n[kind] += 1
        composition: Dict[str, List[Dict[str, Any]]] = {"like": [], "dislike": []}
        for kind in ("like", "dislike"):
            nn = rep_n[kind]
            means = [v / nn for v in rep_acc[kind]] if nn else [0.0] * len(rep_groups)
            tot = sum(max(0.0, v) for v in means)
            rows_c = []
            for i, g in enumerate(rep_groups):
                sh = (max(0.0, means[i]) / tot) if tot > 0 else 0.0
                rows_c.append({"label": g["label"], "strength": round(means[i], 5), "share": round(sh, 5)})
            rows_c.sort(key=lambda x: x["share"], reverse=True)
            composition[kind] = rows_c
        lines.append("")
        lines.append("理解报告的概念构成占比（仅展示口径：把标签重叠的概念合并后按总强度归一，每组合计 100%；同一首曲可同时命中多个概念，不代表曲目比例）:")
        for kind, title in (("like", "喜欢"), ("dislike", "不喜欢")):
            rows_c = [x for x in composition[kind] if x["share"] >= 0.005]
            lines.append("  %s组: " % title + ("; ".join("%s %.1f%%" % (x["label"], x["share"] * 100.0) for x in rows_c) or "无"))
        if logs:
            lines.append("")
            lines.append("最近日志(节选):")
            lines.extend("  " + x for x in logs[-6:])
        text = "\n".join(lines)
        return {
            "ok": True, "text": text,
            "semantic": info,
            "counts": {"labeled": len(labels), "withSemantic": len(parsed),
                       "missingSemantic": len(missing), "semanticRows": semantic_rows,
                       "allZeroTracks": all_zero, "modes": modes},
            "model": {"version": active.get("version") if active else "",
                      "meta": meta} if active else None,
            "topTags": {"like": pos_top, "dislike": neg_top},
            "genericTags": {"like": pos_generic, "dislike": neg_generic},
            "concepts": concept_rows,
            "composition": composition,
            "missing": missing[:30],
            "logs": logs,
        }

    def rollback_model(self) -> Dict[str, Any]:
        """回滚到上一个模型版本（不删除较新的模型记录）。"""
        active = self.active_model()
        if not active:
            return {"ok": False, "error": "还没有可回滚的模型"}
        try:
            with _conn() as c:
                row = c.execute(
                    "SELECT id FROM models WHERE id<? AND encoder=? ORDER BY id DESC LIMIT 1",
                    (int(active["id"]), MODEL_VERSION),
                ).fetchone()
                if row is None:
                    return {"ok": False, "error": "没有更早的模型版本"}
                self._meta_set("active_model_id", int(row["id"]))
        except Exception as e:
            return {"ok": False, "error": str(e)[:160]}
        return {"ok": True, "state": self.state()}

    # ---------- state ----------
    def state(self) -> Dict[str, Any]:
        self._migrate_unnamed_models()
        labels = self._active_label_rows()
        labels_by_path: Dict[str, Any] = {}
        embedded = 0
        pending = 0
        unavailable = 0
        with _conn() as c:
            archive_count = int(c.execute("SELECT COUNT(*) FROM dislike_archive").fetchone()[0])
            for lab in labels:
                got = self._get_embedding(c, lab["fingerprint"])
                plain = _norm_local_file(lab["path"])
                exists = bool(plain and os.path.isfile(plain))
                if got is not None:
                    embedded += 1
                elif exists:
                    pending += 1
                else:
                    unavailable += 1
                if plain:
                    labels_by_path[plain] = {
                        "rating": int(lab["rating"]) if lab["kind"] == "like" else 0,
                        "disliked": lab["kind"] == "dislike",
                        "fingerprint": lab["fingerprint"],
                        "embedded": got is not None,
                        "pathExists": exists,
                    }
            like_count = sum(1 for l in labels if l["kind"] == "like")
            dislike_count = sum(1 for l in labels if l["kind"] == "dislike")
            active = self._report_model()
            last_train_event = int(self._meta_get("last_train_event_id", 0) or 0)
            new_since = sum(1 for l in labels if int(l["event_id"]) > last_train_event) if active else len(labels)
            model_count = int(c.execute(
                "SELECT COUNT(*) FROM models WHERE encoder=?", (MODEL_VERSION,)
            ).fetchone()[0])
            semantic_embedded = int(c.execute(
                "SELECT COUNT(*) FROM semantic_embeddings WHERE model=? AND version=?",
                (semantic_lib.SEMANTIC_MODEL, semantic_lib.SEMANTIC_VERSION),
            ).fetchone()[0])
            offline_counts = {"waiting": 0, "running": 0, "done": 0, "error": 0}
            for r in c.execute("SELECT status, COUNT(*) AS n FROM offline_tasks GROUP BY status").fetchall():
                if r["status"] in offline_counts:
                    offline_counts[r["status"]] = int(r["n"] or 0)
        auto_enabled = bool(self._meta_get("auto_train", True))
        threshold = int(self._meta_get("auto_threshold", 8) or 8)
        cfg = self.scheduler_config()
        sched = self._sched_state()
        last_check = sched.get("lastCheck") if isinstance(sched.get("lastCheck"), dict) else None
        eligible = bool(last_check.get("eligible")) if last_check else False
        model = None
        if active:
            model = {
                "id": active["id"], "version": active["version"],
                "name": active.get("name") or "模型", "kind": active.get("kind") or "main",
                "status": active.get("status") or "published",
                "createdAt": active["createdAt"], "summary": self._summary_for_model(active),
                "meta": active["meta"],
            }
        pub_rows = self._published_voter_rows()
        return {
            "ok": True,
            "model": model,
            "publishedModels": [
                {"id": int(r["id"]), "name": str(r["name"] or ""), "kind": str(r["kind"] or "main")}
                for r in pub_rows
            ],
            "publishedModelCount": len(pub_rows),
            "activeModelId": active["id"] if active else 0,
            "counts": {
                "liked": like_count, "disliked": dislike_count,
                "embedded": embedded, "pendingEmbedding": pending,
                "unavailable": unavailable, "archiveCount": archive_count,
                "semanticEmbedded": semantic_embedded,
                "newSinceTrain": new_since,
            },
            "labels": labels_by_path,
            "training": self.training_state(),
            # 只返回最近一次 5 分钟调度的电池快照，不在每次状态请求时探测电池。
            "auto": {"enabled": auto_enabled,
                     "charging": bool(last_check.get("charging")) if last_check else False,
                     "soc": last_check.get("percent") if last_check else None,
                     "socMin": cfg["socMin"], "intervalSec": cfg["intervalSec"],
                     "eligible": eligible,
                     "threshold": threshold, "canAuto": bool(eligible and auto_enabled),
                     "lastCheckAt": sched.get("lastCheckAt", 0),
                     "nextCheckAt": sched.get("nextCheckAt", 0),
                     "lastCheck": last_check},
            "offline": {"counts": offline_counts,
                        "workerRunning": self._offline_worker_running()},
            "modelCount": model_count,
            "encoder": MODEL_VERSION,
            "acousticEncoder": ENCODER_VERSION,
            "semantic": {
                "model": semantic_lib.SEMANTIC_MODEL,
                "version": semantic_lib.SEMANTIC_VERSION,
                "available": semantic_lib.available(),
                "conceptDim": semantic_lib.concept_dim(),
            },
        }

    def update_settings(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if "auto_train" in data:
            self._meta_set("auto_train", bool(data.get("auto_train")))
        if "auto_threshold" in data:
            try:
                self._meta_set("auto_threshold", max(2, min(200, int(data.get("auto_threshold") or 8))))
            except Exception:
                pass
        return self.state()

    # ---------- 5 分钟离线调度：充电且电量 > 80% 才运行队列/自动训练 ----------
    def scheduler_config(self) -> Dict[str, Any]:
        try:
            interval = float(os.environ.get("AC2_OFFLINE_INTERVAL_SEC") or OFFLINE_INTERVAL_SEC)
        except Exception:
            interval = OFFLINE_INTERVAL_SEC
        try:
            soc_min = float(os.environ.get("AC2_OFFLINE_SOC_MIN") or OFFLINE_SOC_MIN)
        except Exception:
            soc_min = OFFLINE_SOC_MIN
        return {"intervalSec": max(1.0, interval), "socMin": max(0.0, min(100.0, soc_min))}

    def _sched_state(self) -> Dict[str, Any]:
        raw = self._meta_get("offline_scheduler", {})
        return dict(raw) if isinstance(raw, dict) else {}

    def _sched_save(self, st: Dict[str, Any]) -> None:
        self._meta_set("offline_scheduler", st)

    def _set_sched_outcome(self, text: str, **extra) -> None:
        with self._scheduler_lock:
            st = self._sched_state()
            st["lastOutcome"] = str(text or "")
            st["lastActionAt"] = time.time()
            st.update(extra)
            self._sched_save(st)

    def start_scheduler(self) -> bool:
        """启动唯一的 5 分钟后台调度线程（幂等）。"""
        with self._scheduler_lock:
            if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
                return True
            cfg = self.scheduler_config()
            st = self._sched_state()
            st.setdefault("nextCheckAt", time.time() + cfg["intervalSec"])
            st["intervalSec"] = cfg["intervalSec"]
            st["socMin"] = cfg["socMin"]
            self._sched_save(st)
            th = threading.Thread(target=self._scheduler_loop, name="ac2-pref-scheduler", daemon=True)
            self._scheduler_thread = th
            th.start()
            return True

    def _scheduler_loop(self) -> None:
        # 低频常驻：只按 nextCheckAt 睡眠（最长 30s 醒来确认一次时钟），不轮询电池/接口。
        while True:
            try:
                st = self._sched_state()
                cfg = self.scheduler_config()
                next_at = float(st.get("nextCheckAt") or 0)
                if next_at <= 0:
                    next_at = time.time() + cfg["intervalSec"]
                    with self._scheduler_lock:
                        st = self._sched_state()
                        st["nextCheckAt"] = next_at
                        self._sched_save(st)
                now = time.time()
                if now < next_at:
                    time.sleep(min(30.0, max(0.5, next_at - now)))
                    continue
                self.scheduler_tick(trigger="timer")
                with self._scheduler_lock:
                    st = self._sched_state()
                    st["nextCheckAt"] = time.time() + cfg["intervalSec"]
                    st["intervalSec"] = cfg["intervalSec"]
                    st["socMin"] = cfg["socMin"]
                    self._sched_save(st)
            except Exception as e:
                _log("scheduler loop error: %s" % e)
                try:
                    time.sleep(30.0)
                except Exception:
                    pass

    def scheduler_tick(self, trigger: str = "timer",
                       battery_override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """一次调度判断：读一次电池，满足“充电且 SOC > 80%”才触发自动训练或离线分析。"""
        cfg = self.scheduler_config()
        bat = read_battery_state(battery_override)
        percent = float(bat.get("percent") or 0.0)
        eligible = bool(bat.get("charging") and percent > cfg["socMin"])
        now = time.time()
        last = {"at": now, "charging": bool(bat.get("charging")), "percent": round(percent, 1),
                "eligible": eligible, "trigger": str(trigger), "source": bat.get("source", "")}
        with self._scheduler_lock:
            st = self._sched_state()
            st["lastCheckAt"] = now
            st["lastCheck"] = last
            if not st.get("nextCheckAt"):
                st["nextCheckAt"] = now + cfg["intervalSec"]
            st["intervalSec"] = cfg["intervalSec"]
            st["socMin"] = cfg["socMin"]
            self._sched_save(st)
        out: Dict[str, Any] = {"ok": True, "at": now, "eligible": eligible, "battery": bat,
                               "socMin": cfg["socMin"], "actions": []}
        if not eligible:
            reason = ("未触发：设备未在充电" if not bat.get("charging")
                      else "未触发：电量 %.0f%% 未高于 %d%%" % (percent, int(cfg["socMin"])))
            self._set_sched_outcome(reason)
            out["reason"] = reason
            return out
        # 自动训练优先：新模型才能用于离线文件夹分析；训练进行中不启动队列。
        try:
            dec = self._auto_train_decision(now)
            if dec.get("start"):
                res = self.start_training(force=True, source="auto_offline")
                if res.get("ok"):
                    out["actions"].append("train")
                    out["train"] = bool(res.get("started") or res.get("alreadyRunning"))
                    self._set_sched_outcome("满足条件，已开始自动训练；离线分析队列将在后续检查继续")
                else:
                    att = self._meta_get("auto_train_attempt", {}) or {}
                    if isinstance(att, dict):
                        att["ok"] = False
                        att["error"] = str(res.get("error") or "")[:160]
                        self._meta_set("auto_train_attempt", att)
                    self._set_sched_outcome("自动训练未启动：%s" % (res.get("error") or "未知原因"))
                out["autoTrain"] = dec
                return out
        except Exception as e:
            _log("auto train decision failed: %s" % e)
        if self._offline_worker_running():
            out["actions"].append("worker_running")
            out["reason"] = "离线分析任务正在运行"
            self._set_sched_outcome("满足条件；离线分析任务正在运行")
            return out
        waiting = self._count_offline_tasks("waiting")
        if waiting <= 0:
            out["reason"] = "满足条件；离线队列为空"
            self._set_sched_outcome(out["reason"])
            return out
        if not self._voting_models():
            out["reason"] = "满足条件；有 %d 个离线任务等待，但没有已发布的模型参与打分" % waiting
            self._set_sched_outcome(out["reason"])
            return out
        started = self._start_offline_worker()
        out["actions"].append("analysis" if started else "worker_busy")
        out["reason"] = ("满足条件；已开始处理离线分析队列（%d 个等待）" % waiting) if started else "离线分析任务已在运行"
        self._set_sched_outcome(out["reason"])
        return out

    def _auto_train_decision(self, now: Optional[float] = None) -> Dict[str, Any]:
        if not bool(self._meta_get("auto_train", True)):
            return {"start": False, "reason": "自动训练已关闭"}
        if self.training_state().get("running"):
            return {"start": False, "reason": "训练进行中"}
        if self._offline_worker_running():
            return {"start": False, "reason": "离线分析进行中"}
        labels = self._active_label_rows()
        if len(labels) < MIN_TRAIN_SAMPLES:
            return {"start": False, "reason": "评价样本不足"}
        active = self.active_model()
        last_train_event = int(self._meta_get("last_train_event_id", 0) or 0)
        new_since = (sum(1 for l in labels if int(l["event_id"]) > last_train_event)
                     if active else len(labels))
        threshold = int(self._meta_get("auto_threshold", 8) or 8)
        if new_since < threshold:
            return {"start": False, "reason": "新增样本不足（%d/%d）" % (new_since, threshold)}
        max_event = max([int(l["event_id"]) for l in labels] or [0])
        attempt = self._meta_get("auto_train_attempt", {})
        if isinstance(attempt, dict) and int(attempt.get("eventId") or -1) == max_event and attempt.get("ok") is False:
            return {"start": False, "reason": "上次相同样本训练失败，等待新增评价后再试"}
        self._meta_set("auto_train_attempt", {"eventId": max_event, "at": now or time.time(), "ok": None})
        return {"start": True, "newSince": new_since, "eventId": max_event, "threshold": threshold}

    def _offline_worker_running(self) -> bool:
        th = self._offline_thread
        return bool(th is not None and th.is_alive())

    def _count_offline_tasks(self, status: Optional[str] = None) -> int:
        try:
            with _conn() as c:
                if status:
                    row = c.execute("SELECT COUNT(*) FROM offline_tasks WHERE status=?", (status,)).fetchone()
                else:
                    row = c.execute("SELECT COUNT(*) FROM offline_tasks").fetchone()
                return int(row[0] if row else 0)
        except Exception:
            return 0

    def _update_offline_task(self, task_id: int, **fields: Any) -> None:
        allowed = ("status", "progress_done", "progress_total", "model_id", "model_version",
                   "error", "started_at", "finished_at")
        cols = [k for k in fields if k in allowed]
        if not cols:
            return
        try:
            with _conn() as c:
                sets = ", ".join("%s=?" % k for k in cols) + ", updated_at=?"
                vals = [fields[k] for k in cols] + [time.time(), int(task_id)]
                c.execute("UPDATE offline_tasks SET " + sets + " WHERE id=?", vals)
        except Exception as e:
            _log("offline task update failed: %s" % e)

    def _start_offline_worker(self) -> bool:
        with self._scheduler_lock:
            if self._offline_worker_running():
                return False
            self._offline_stop.clear()
            th = threading.Thread(target=self._offline_worker, name="ac2-pref-offline", daemon=True)
            self._offline_thread = th
            th.start()
            return True

    def _offline_worker(self) -> None:
        """顺序处理等待中的离线分析任务；每个任务开始前复查一次电池门槛。"""
        try:
            while not self._offline_stop.is_set():
                with _conn() as c:
                    row = c.execute(
                        "SELECT * FROM offline_tasks WHERE status='waiting' ORDER BY id ASC LIMIT 1"
                    ).fetchone()
                if not row:
                    break
                cfg = self.scheduler_config()
                bat = read_battery_state()
                soc = float(bat.get("percent") or 0.0)
                if not (bat.get("charging") and soc > cfg["socMin"]):
                    self._set_sched_outcome("离线分析暂停：充电/电量条件不再满足，剩余任务继续等待")
                    break
                tid = int(row["id"])
                directory = _norm_local_dir(row["dir"])
                now = time.time()
                if not directory or not os.path.isdir(directory) or not _allowed_local_path(directory):
                    self._update_offline_task(tid, status="error", error="目录不存在或不在允许范围内",
                                              finished_at=now, updated_at=now)
                    continue
                models = self._voting_models()
                if not models:
                    self._set_sched_outcome("离线分析等待模型训练完成")
                    break
                model = models[0]
                inc = bool(row["include_subdirs"])
                files = self._collect_folder(directory, inc)
                job_id = "offline-" + uuid.uuid4().hex[:12]
                preload = []
                try:
                    valid = {_norm_local_file(f) for f in files}
                    preload = [x for x in self._partial_cache_items(directory, inc, model["id"])
                               if _norm_local_file(x.get("path") or "") in valid]
                except Exception:
                    preload = []
                job = {
                    "job": job_id, "dir": local_uri(directory), "includeSubdirs": inc,
                    "modelId": model["id"], "modelVersion": model["version"],
                    "modelIds": [int(m["id"]) for m in models],
                    "modelCount": len(models),
                    "votingModels": [{"id": m["id"], "name": m.get("name") or "",
                                      "kind": m.get("kind") or "main"} for m in models],
                    "votingSignature": self._voting_signature(),
                    "status": "running", "done": 0, "total": len(files), "current": "",
                    "error": "", "startedAt": now, "finishedAt": 0, "items": preload, "errors": 0,
                    "partial": False, "stopRequested": False, "offlineTaskId": tid,
                    "_files": list(files),
                }
                with self._lock:
                    for old in self._jobs.values():
                        if (isinstance(old, dict) and old.get("status") == "stopped"
                                and _norm_local_dir(old.get("dir")) == directory
                                and bool(old.get("includeSubdirs")) == inc):
                            old["status"] = "superseded"
                    # 先注册再标记 running：停止请求按离线任务 id 直接找到内存任务，
                    # 避免「DB 已 running 但任务尚未注册」的竞态窗口。
                    self._jobs[job_id] = job
                    if len(self._jobs) > 12:
                        for k in list(self._jobs.keys())[:-12]:
                            self._jobs.pop(k, None)
                self._update_offline_task(tid, status="running", progress_done=0, progress_total=len(files),
                                          model_id=model["id"], model_version=model["version"],
                                          error="", started_at=now, finished_at=0, updated_at=now)
                # 注册任务与停止请求之间可能存在极短竞争窗口：若任务在启动前已被标为暂停，则不再真正跑。
                try:
                    with _conn() as c2:
                        cur_row = c2.execute("SELECT status FROM offline_tasks WHERE id=?", (tid,)).fetchone()
                    if not cur_row or str(cur_row["status"] or "") != "running":
                        job["status"] = "stopped"
                        job["partial"] = True
                        job["finishedAt"] = time.time()
                        break
                except Exception:
                    pass
                try:
                    self._analysis_worker(job, directory, files, models, task_id=tid)
                except Exception as e:
                    job["status"] = "error"
                    job["error"] = str(e)[:240]
                jst = str(job.get("status") or "")
                if jst == "stopped":
                    self._update_offline_task(
                        tid, status="paused",
                        progress_done=int(job.get("done") or 0), progress_total=len(files),
                        error="", finished_at=0, updated_at=time.time(),
                    )
                    # 用户主动停止后退出本轮工作线程，避免立刻接着跑下一个排队任务
                    break
                ok_done = jst == "done"
                self._update_offline_task(
                    tid, status="done" if ok_done else "error",
                    progress_done=int(job.get("done") or 0), progress_total=len(files),
                    error="" if ok_done else (job.get("error") or "分析失败"),
                    finished_at=time.time(), updated_at=time.time(),
                )
        except Exception as e:
            _log("offline worker error: %s" % e)
        finally:
            try:
                left = self._count_offline_tasks("waiting")
                if left <= 0:
                    st = self._sched_state()
                    if "正在运行" in str(st.get("lastOutcome") or "") or "已开始处理" in str(st.get("lastOutcome") or ""):
                        done = self._count_offline_tasks("done")
                        self._set_sched_outcome("离线分析队列处理完成（累计完成 %d 项）" % done)
            except Exception:
                pass

    def add_offline_task(self, directory: Any, include_subdirs: bool = True,
                         force: bool = False) -> Dict[str, Any]:
        """把文件夹加入离线队列，并做三层自动去重：

        1. 同目录同范围：reuse 已有任务（existing）；
        2. 结果已是最新模型：默认提示 redundant，不重复入队（force=True 才强制重算）；
        3. 已被上层目录（含子目录）覆盖：返回 covered，不重复入队。
        另外，新增“含子目录”任务时会顺带吸收其覆盖的等待/已停止子任务，避免重复计算。
        """
        p = _norm_local_dir(directory)
        if not p or not os.path.isdir(p):
            return {"ok": False, "error": "目录不存在或不是本地目录"}
        if not _allowed_local_path(p):
            return {"ok": False, "error": "目录不在允许的本地范围内"}
        inc = 1 if include_subdirs else 0
        now = time.time()
        result = "queued"
        tid = 0
        existing = False
        message = ""

        def dir_cache_current(c) -> bool:
            """缓存结果是否已反映当前投票模型及其最新权重版本。

            原地重训保持 model id 不变但权重 version 改变（或新发布了模型）时，
            缓存虽 model_id 相等仍需重跑分析，绝不能判为「已是最新」拒绝入队；
            仅取消发布某模型时票已实时调和且无需刷新音频，不强制重跑。
            """
            if not self._published_voter_rows():
                return False
            r = c.execute(
                "SELECT result FROM analysis_cache WHERE dir=? AND include_subdirs=? "
                "ORDER BY updated_at DESC LIMIT 1", (p, inc)).fetchone()
            if not r:
                return False
            try:
                data = json.loads(r["result"] or "{}")
            except Exception:
                return False
            if not isinstance(data, dict) or data.get("partial"):
                return False
            rec = self._reconcile_votes_payload(data)
            return bool(rec.get("publishedModelCount") and not rec.get("voteRefreshNeeded"))

        with self._lock:
            with _conn() as c:
                row = c.execute("SELECT id,status FROM offline_tasks WHERE dir=? AND include_subdirs=?",
                                (p, inc)).fetchone()
                if row:
                    tid = int(row["id"])
                    existing = True
                    st = str(row["status"] or "")
                    if st == "done" and not force:
                        if dir_cache_current(c):
                            result = "redundant"
                            message = "该文件夹的结果已是最新模型，无需重复入队"
                    elif st in ("waiting", "running"):
                        result = "existing"
                    else:
                        # paused / error / done(过期)：重新排队
                        result = "existing"
                        c.execute(
                            "UPDATE offline_tasks SET status='waiting', progress_done=0, progress_total=0, "
                            "model_id=0, model_version='', error='', created_at=?, updated_at=?, "
                            "started_at=0, finished_at=0 WHERE id=?",
                            (now, now, tid),
                        )
                else:
                    if not force:
                        if dir_cache_current(c):
                            result = "redundant"
                            message = "该文件夹的结果已是最新模型，无需重复入队"
                        else:
                            rows = c.execute(
                                "SELECT id,dir,include_subdirs FROM offline_tasks "
                                "WHERE status IN ('waiting','running','paused')").fetchall()
                            for rr in rows:
                                other = _norm_local_dir(rr["dir"])
                                if other and other != p and bool(rr["include_subdirs"]) and _under(p, other):
                                    result = "covered"
                                    tid = int(rr["id"])
                                    message = "已被上层目录的离线任务覆盖（含子目录），无需重复入队"
                                    break
                    if result == "queued":
                        total = int(c.execute("SELECT COUNT(*) FROM offline_tasks").fetchone()[0])
                        if total >= 200:
                            return {"ok": False, "error": "离线队列已满（最多 200 项）"}
                        cur = c.execute(
                            "INSERT INTO offline_tasks(dir,include_subdirs,status,created_at,updated_at) "
                            "VALUES(?,?,?,?,?)", (p, inc, "waiting", now, now),
                        )
                        tid = int(cur.lastrowid)
                        # 新增“含子目录”任务：吸收已被它覆盖的等待/已停止子任务
                        if inc:
                            rows = c.execute(
                                "SELECT id,dir FROM offline_tasks WHERE status IN ('waiting','paused') "
                                "AND include_subdirs=0").fetchall()
                            absorbed = 0
                            for rr in rows:
                                sub = _norm_local_dir(rr["dir"])
                                if sub and sub != p and _under(sub, p):
                                    c.execute("DELETE FROM offline_tasks WHERE id=?", (int(rr["id"]),))
                                    absorbed += 1
                            if absorbed:
                                message = "已并入上层目录，并移除了 " + str(absorbed) + " 个重复子任务"
        out = {"ok": True, "id": tid, "existing": existing, "result": result,
               "status": self.offline_status()}
        if message:
            out["message"] = message
        return out

    def remove_offline_task(self, task_id: Any) -> Dict[str, Any]:
        try:
            tid = int(task_id)
        except Exception:
            return {"ok": False, "error": "无效的任务编号"}
        with self._lock:
            with _conn() as c:
                row = c.execute("SELECT id,status FROM offline_tasks WHERE id=?", (tid,)).fetchone()
                if not row:
                    return {"ok": False, "error": "离线任务不存在"}
                if row["status"] == "running":
                    return {"ok": False, "error": "任务正在运行，暂时不能移除"}
                c.execute("DELETE FROM offline_tasks WHERE id=?", (tid,))
        return {"ok": True, "status": self.offline_status()}

    def clear_done_offline_tasks(self) -> Dict[str, Any]:
        """清理已完成/失败的任务记录（保留运行中、等待中、已停止的任务）。"""
        with self._lock:
            with _conn() as c:
                c.execute("DELETE FROM offline_tasks WHERE status IN ('done','error')")
        return {"ok": True, "status": self.offline_status()}

    def stop_offline_task(self, task_id: Any) -> Dict[str, Any]:
        """停止正在运行的离线分析任务，保留已分析进度，标记为 paused（可继续）。"""
        try:
            tid = int(task_id or 0)
        except Exception:
            tid = 0
        if tid <= 0:
            return {"ok": False, "error": "无效的任务编号"}
        row = None
        try:
            with _conn() as c:
                row = c.execute("SELECT id,status FROM offline_tasks WHERE id=?", (tid,)).fetchone()
        except Exception as e:
            return {"ok": False, "error": str(e)[:160]}
        if not row:
            return {"ok": False, "error": "离线任务不存在"}
        # 优先命中内存中的运行任务（含刚注册、DB 尚未标 running 的窗口）：
        # 让工作线程处理完当前曲目后停在断点，保留真实进度。
        out = self.stop_folder_analysis(task_id=tid)
        if out.get("stopped"):
            return {"ok": True, "stopping": True,
                    "message": "正在停止：处理完当前曲目后停下并保留进度",
                    "status": self.offline_status()}
        status = str(row["status"] or "")
        if status == "waiting":
            self._update_offline_task(tid, status="paused", error="", finished_at=0)
            return {"ok": True, "stopping": False, "message": "任务尚未开始，已转为已停止，可随时继续",
                    "status": self.offline_status()}
        if status != "running":
            return {"ok": True, "stopping": False, "message": "任务不在运行中",
                    "status": self.offline_status()}
        self._update_offline_task(tid, status="paused", error="", finished_at=0)
        return {"ok": True, "stopping": False,
                "message": "已停止",
                "status": self.offline_status()}

    def resume_offline_task(self, task_id: Any) -> Dict[str, Any]:
        """继续已停止的离线任务：回到等待队列；若当前满足充电且 SOC>80% 则立即启动。"""
        try:
            tid = int(task_id or 0)
        except Exception:
            tid = 0
        if tid <= 0:
            return {"ok": False, "error": "无效的任务编号"}
        row = None
        try:
            with _conn() as c:
                row = c.execute("SELECT id,status FROM offline_tasks WHERE id=?", (tid,)).fetchone()
        except Exception as e:
            return {"ok": False, "error": str(e)[:160]}
        if not row:
            return {"ok": False, "error": "离线任务不存在"}
        status = str(row["status"] or "")
        if status == "running":
            return {"ok": True, "queued": False, "started": True, "eligible": True,
                    "message": "任务正在运行", "status": self.offline_status()}
        if status not in ("paused", "error"):
            return {"ok": True, "queued": bool(status == "waiting"),
                    "started": False, "eligible": False,
                    "message": "已完成的任务无需继续", "status": self.offline_status()}
        if not self.active_model():
            return {"ok": False, "error": "还没有训练好的本地模型，请先完成一次训练"}
        self._update_offline_task(tid, status="waiting", error="", finished_at=0)
        cfg = self.scheduler_config()
        bat = read_battery_state()
        soc = float(bat.get("percent") or 0.0)
        eligible = bool(bat.get("charging") and soc > cfg["socMin"])
        started = False
        if eligible:
            started = self._start_offline_worker()
            if not started and self._offline_worker_running():
                # 上一个停止请求正在收尾、工作线程即将退出：等它退出后再拉起，避免任务卡到下一次 5 分钟检查。
                old_th = self._offline_thread

                def _kick_after_worker():
                    try:
                        if old_th is not None:
                            old_th.join(timeout=20)
                        with _conn() as c2:
                            r2 = c2.execute("SELECT status FROM offline_tasks WHERE id=?", (tid,)).fetchone()
                        if not r2 or str(r2["status"] or "") != "waiting":
                            return
                        cfg2 = self.scheduler_config()
                        b2 = read_battery_state()
                        if b2.get("charging") and float(b2.get("percent") or 0.0) > cfg2["socMin"]:
                            self._start_offline_worker()
                    except Exception:
                        pass

                threading.Thread(target=_kick_after_worker, daemon=True).start()
        msg = ("已继续离线分析" if started else
               ("已恢复排队：离线分析正在运行，稍后继续" if eligible else
                "已恢复排队：%s 时自动继续" % (cfg.get("gateText") or "正在充电且电量高于 80%")))
        return {"ok": True, "queued": True, "started": started, "eligible": eligible,
                "message": msg, "status": self.offline_status()}


    def offline_status(self) -> Dict[str, Any]:
        """离线任务与调度器状态（只读缓存/DB，不探测电池）。"""
        cfg = self.scheduler_config()
        st = self._sched_state()
        last = st.get("lastCheck") if isinstance(st.get("lastCheck"), dict) else None
        tasks: List[Dict[str, Any]] = []
        counts = {"waiting": 0, "running": 0, "paused": 0, "done": 0, "error": 0}
        try:
            with _conn() as c:
                rows = c.execute(
                    "SELECT * FROM offline_tasks ORDER BY CASE status WHEN 'running' THEN 0 "
                    "WHEN 'paused' THEN 1 WHEN 'waiting' THEN 2 WHEN 'error' THEN 3 ELSE 4 END, id ASC"
                ).fetchall()
                for r in rows:
                    status = str(r["status"] or "waiting")
                    if status in counts:
                        counts[status] += 1
                    item = {
                        "id": int(r["id"]), "path": r["dir"], "dir": local_uri(r["dir"]),
                        "includeSubdirs": bool(r["include_subdirs"]), "status": status,
                        "done": int(r["progress_done"] or 0), "total": int(r["progress_total"] or 0),
                        "modelId": int(r["model_id"] or 0), "modelVersion": r["model_version"] or "",
                        "error": r["error"] or "", "createdAt": r["created_at"],
                        "updatedAt": r["updated_at"], "startedAt": r["started_at"] or 0,
                        "finishedAt": r["finished_at"] or 0, "counts": None,
                    }
                    if status == "done":
                        try:
                            row = c.execute(
                                "SELECT result FROM analysis_cache WHERE dir=? AND include_subdirs=? "
                                "AND model_id=? ORDER BY updated_at DESC LIMIT 1",
                                (r["dir"], int(r["include_subdirs"] or 0), int(r["model_id"] or 0)),
                            ).fetchone()
                            if row:
                                data = json.loads(row["result"] or "{}")
                                item["counts"] = data.get("counts")
                        except Exception:
                            pass
                    tasks.append(item)
        except Exception as e:
            _log("offline status read failed: %s" % e)
        return {
            "ok": True,
            "scheduler": {
                "intervalSec": cfg["intervalSec"], "socMin": cfg["socMin"],
                "gateText": "正在充电且电量高于 %d%%" % int(cfg["socMin"]),
                "nextCheckAt": float(st.get("nextCheckAt") or 0),
                "lastCheckAt": float(st.get("lastCheckAt") or 0),
                "lastCheck": last,
                "lastOutcome": st.get("lastOutcome") or "",
                "lastActionAt": float(st.get("lastActionAt") or 0),
                "workerRunning": self._offline_worker_running(),
                "trainingRunning": bool(self.training_state().get("running")),
                "autoTrain": bool(self._meta_get("auto_train", True)),
                "autoThreshold": int(self._meta_get("auto_threshold", 8) or 8),
                "started": bool(self._scheduler_thread is not None and self._scheduler_thread.is_alive()),
            },
            "tasks": tasks,
            "counts": counts,
        }

    def maybe_auto_train(self) -> None:
        """兼容旧接口：不再在高频状态/评价请求里探测电池或自动训练。

        自动训练与离线分析统一由每 5 分钟的 scheduler_tick 在“充电且 SOC > 80%”时触发。
        """
        return None

    # ---------- folder analysis ----------
    def _collect_folder(self, directory: str, include_subdirs: bool) -> List[str]:
        out: List[str] = []
        if include_subdirs:
            for root, dirs, files in os.walk(directory):
                dirs.sort(key=_natural_key)
                for name in sorted(files, key=_natural_key):
                    if os.path.splitext(name)[1].lower() in MEDIA_EXTS:
                        out.append(os.path.join(root, name))
                        if len(out) >= MAX_ANALYZE_FILES:
                            return out
        else:
            try:
                for name in sorted(os.listdir(directory), key=_natural_key):
                    p = os.path.join(directory, name)
                    if os.path.isfile(p) and os.path.splitext(name)[1].lower() in MEDIA_EXTS:
                        out.append(p)
                        if len(out) >= MAX_ANALYZE_FILES:
                            break
            except Exception:
                pass
        return out

    def _partial_cache_items(self, directory: str, include_subdirs: bool,
                             model_id: int) -> List[Dict[str, Any]]:
        """读取“已停止但保留进度”的部分分析结果行，用于继续分析时跳过已处理曲目。"""
        try:
            key = _analysis_cache_key(local_uri(_norm_local_dir(directory)), bool(include_subdirs), int(model_id))
            with _conn() as c:
                row = c.execute("SELECT result FROM analysis_cache WHERE cache_key=?", (key,)).fetchone()
            if not row:
                return []
            data = json.loads(row["result"] or "{}")
            if not isinstance(data, dict) or not data.get("partial"):
                return []
            out: List[Dict[str, Any]] = []
            seen = set()
            for b in ("liked", "disliked", "uncertain"):
                for x in data.get(b) or []:
                    if not isinstance(x, dict) or x.get("pending"):
                        continue
                    np = _norm_local_file(x.get("path") or "")
                    if not np or np in seen:
                        continue
                    seen.add(np)
                    out.append(dict(x))
            return out
        except Exception as e:
            _log("partial cache read failed: %s" % e)
            return []

    def _save_analysis_result(self, directory: str, job: Dict[str, Any], model_id: int,
                              partial: bool = False) -> None:
        """写入分析结果缓存；停止时标记 partial=True 保留进度，完成后覆盖为完整结果。"""
        try:
            result = self._analysis_payload(dict(job, status=("stopped" if partial else "done")))
            result["partial"] = bool(partial)
            if partial:
                result["stopped"] = True
            key = _analysis_cache_key(job["dir"], job["includeSubdirs"], model_id)
            with _conn() as c:
                c.execute(
                    "INSERT INTO analysis_cache(cache_key,dir,include_subdirs,model_id,result,updated_at) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET "
                    "result=excluded.result, updated_at=excluded.updated_at",
                    (key, directory, 1 if job["includeSubdirs"] else 0, model_id,
                     json.dumps(result, ensure_ascii=False), time.time()),
                )
        except Exception as e:
            _log("analysis cache save failed: %s" % e)

    def _job_meta(self, job: Dict[str, Any]) -> Dict[str, Any]:
        st = str(job.get("status") or "")
        return {
            "job": job.get("job"), "status": st, "running": st == "running",
            "stopping": bool(job.get("stopRequested")) and st == "running",
            "done": int(job.get("done") or 0), "total": int(job.get("total") or 0),
            "current": job.get("current") or "",
            "partial": bool(job.get("partial")) or st == "stopped",
            "canResume": st == "stopped",
            "offlineTaskId": int(job.get("offlineTaskId") or 0),
            "includeSubdirs": bool(job.get("includeSubdirs")),
        }

    def _folder_job_info(self, directory: str, include_subdirs: bool = True) -> Dict[str, Any]:
        """查某个文件夹当前的运行中/已停止分析任务，供缓存状态接口向界面暴露停止/继续入口。"""
        target = _norm_local_dir(directory)
        inc = bool(include_subdirs)
        running: List[Dict[str, Any]] = []
        stopped: List[Dict[str, Any]] = []
        try:
            with self._lock:
                for j in self._jobs.values():
                    if not isinstance(j, dict):
                        continue
                    if _norm_local_dir(j.get("dir")) != target:
                        continue
                    st = j.get("status")
                    if st == "running":
                        running.append(j)
                    elif st == "stopped":
                        stopped.append(j)
        except Exception:
            pass
        # 本目录自己的任务：视图始终只看当前目录文件，所以分析任务无论是
        # 「含子目录」还是「仅当前目录」，都要能被当前目录视图发现（同范围优先、其次最新）。
        def _pick_own(cands: List[Dict[str, Any]], ts_key: str) -> Optional[Dict[str, Any]]:
            if not cands:
                return None
            return max(cands, key=lambda x: (1 if bool(x.get("includeSubdirs")) == inc else 0,
                                            float(x.get(ts_key) or x.get("startedAt") or 0)))
        j = _pick_own(running, "startedAt")
        if j is not None:
            meta = self._job_meta(j)
            return {"activeJob": meta, "canResume": False}
        j = _pick_own(stopped, "finishedAt")
        if j is not None:
            meta = self._job_meta(j)
            meta["canResume"] = True
            return {"activeJob": meta, "canResume": True}
        # 自身没有任务时，继承父级目录「含子目录」范围的任务（运行中优先），进度按当前目录统计
        inherited: Optional[Dict[str, Any]] = None
        try:
            with self._lock:
                best_key = None
                for j in self._jobs.values():
                    if not isinstance(j, dict):
                        continue
                    jd = _norm_local_dir(j.get("dir"))
                    if (not jd or jd == target or not bool(j.get("includeSubdirs"))
                            or not _under(target, jd)):
                        continue
                    st_j = j.get("status")
                    if st_j not in ("running", "stopped"):
                        continue
                    kk = (0 if st_j == "running" else 1, -len(jd),
                          -float(j.get("startedAt") or 0))
                    if best_key is None or kk < best_key:
                        best_key, inherited = kk, j
        except Exception:
            inherited = None
        if inherited is not None:
            meta = self._job_meta(inherited)
            jd = _norm_local_dir(inherited.get("dir"))
            try:
                items = inherited.get("items") or []
                done_c = 0
                for x in items:
                    if isinstance(x, dict) and _under(_norm_local_file(x.get("path") or ""), target):
                        done_c += 1
                meta["done"] = done_c
                meta["total"] = len(self._collect_folder(target, inc))
            except Exception:
                pass
            meta["inherited"] = True
            meta["sourceDir"] = local_uri(jd)
            meta["sourceName"] = os.path.basename(jd) or jd
            return {"activeJob": meta, "canResume": bool(meta.get("canResume"))}
        return {"activeJob": None, "canResume": False}

    def start_folder_analysis(self, directory: Any, include_subdirs: bool = True) -> Dict[str, Any]:
        p = _norm_local_dir(directory)
        if not p or not os.path.isdir(p):
            return {"ok": False, "error": "目录不存在或不是本地目录"}
        if not _allowed_local_path(p):
            return {"ok": False, "error": "目录不在允许的本地范围内"}
        models = self._voting_models()
        if not models:
            return {"ok": False, "error": "还没有已发布的模型参与打分，请先在「个人喜好」训练模型并点击「发布」"}
        primary = models[0]
        inc = bool(include_subdirs)
        files = self._collect_folder(p, inc)
        job_id = uuid.uuid4().hex[:16]
        job = {
            "job": job_id, "dir": local_uri(p), "includeSubdirs": inc,
            "modelId": primary["id"], "modelVersion": primary["version"],
            "modelIds": [int(m["id"]) for m in models],
            "modelCount": len(models),
            "votingModels": [{"id": m["id"], "name": m.get("name") or "",
                              "kind": m.get("kind") or "main"} for m in models],
            "votingSignature": self._voting_signature(),
            "status": "running", "done": 0, "total": len(files), "current": "",
            "error": "", "startedAt": time.time(), "finishedAt": 0,
            "items": [], "errors": 0, "partial": False, "stopRequested": False,
        }
        try:
            job["_files"] = list(files)
            valid = {_norm_local_file(f) for f in files}
            preload = [x for x in self._partial_cache_items(p, inc, primary["id"])
                       if _norm_local_file(x.get("path") or "") in valid]
        except Exception:
            job["_files"] = list(files)
            preload = []
        job["items"] = preload
        with self._lock:
            # 同一文件夹重新开始新任务后，旧的中断任务不再作为可继续任务暴露
            for old in self._jobs.values():
                if (isinstance(old, dict) and old.get("status") == "stopped"
                        and _norm_local_dir(old.get("dir")) == p
                        and bool(old.get("includeSubdirs")) == inc):
                    old["status"] = "superseded"
            self._jobs[job_id] = job
            # 只保留最近 12 个任务，避免内存无限增长
            if len(self._jobs) > 12:
                for k in list(self._jobs.keys())[:-12]:
                    self._jobs.pop(k, None)
        th = threading.Thread(target=self._analysis_worker, args=(job, p, files, models), daemon=True)
        th.start()
        return {"ok": True, "job": job_id, "resumed": bool(preload), "state": self.analysis_state(job_id)}

    def _analysis_worker(self, job: Dict[str, Any], directory: str,
                         files: List[str], models: List[Dict[str, Any]], task_id: int = 0) -> None:
        models = [m for m in (models or []) if m.get("weights")]
        if not models:
            job["status"] = "error"
            job["error"] = "没有可用的投票模型"
            job["finishedAt"] = time.time()
            return
        conn = _conn()
        last_progress = [0.0]
        files = list(files or [])
        try:
            job["_files"] = list(files)
            job["total"] = len(files)
            job["stopRequested"] = False if job.get("status") != "running" else bool(job.get("stopRequested"))
            valid = {_norm_local_file(f) for f in files}
            # 保留已处理曲目（可能是上次停止前的结果），过滤已删除的旧项并去重
            kept: List[Dict[str, Any]] = []
            processed = set()
            for x in list(job.get("items") or []):
                if not isinstance(x, dict):
                    continue
                np = _norm_local_file(x.get("path") or "")
                if not np or np not in valid or np in processed:
                    continue
                processed.add(np)
                kept.append(x)
            job["items"] = kept
            stopped_now = False
            for idx, path in enumerate(files):
                # 停在第 idx 首之前：至少处理完当前（第 0 首）曲目再停，保证暂停时进度 > 0
                if job.get("stopRequested") and idx > 0:
                    job["done"] = idx
                    job["current"] = ""
                    job["status"] = "stopped"
                    job["partial"] = True
                    job["stopRequested"] = False
                    job["finishedAt"] = time.time()
                    stopped_now = True
                    break
                np = _norm_local_file(path)
                if np in processed:
                    job["done"] = idx + 1
                    continue
                job["done"] = idx
                job["current"] = os.path.basename(path)
                if task_id:
                    now_p = time.time()
                    if now_p - last_progress[0] >= 1.0 or idx == 0 or idx == len(files) - 1:
                        last_progress[0] = now_p
                        self._update_offline_task(int(task_id), progress_done=idx,
                                                  progress_total=len(files), updated_at=now_p)
                job["done"] = idx
                proceeded = False
                if os.path.isfile(path):
                    try:
                        fp = stable_fingerprint(path)
                        got = self._get_embedding(conn, fp)
                        if got is None:
                            try:
                                vec, prof = extract_embedding(path)
                                self._save_embedding(conn, fp, vec, prof)
                                conn.commit()
                                got = (vec, prof)
                            except Exception as e:
                                _log("analysis embed failed %s: %s" % (os.path.basename(path), e))
                                job["errors"] += 1
                        if got is not None:
                            vec, prof = got
                            sem = self._get_semantic(conn, fp)
                            if sem is None and semantic_lib.available():
                                try:
                                    sem_new = semantic_lib.analyze_file(path)
                                    if sem_new:
                                        self._save_semantic(conn, fp, sem_new)
                                        conn.commit()
                                        sem = sem_new
                                except Exception as e:
                                    _log("analysis semantic failed %s: %s" % (os.path.basename(path), e))
                            concepts = semantic_lib.model_concepts_from_profile(sem)
                            # 多模型投票：每个已训练模型独立打分，统计喜欢/不喜欢票数
                            lsum, dsum, n = 0.0, 0.0, 0
                            liked_votes = disliked_votes = 0
                            vote_detail: List[Dict[str, Any]] = []
                            for m in models:
                                w2, m2 = m["weights"], m["meta"]
                                has_pos = bool(m2.get("has_pos"))
                                has_neg = bool(m2.get("has_neg"))
                                a_dim = int(m2.get("acoustic_dim") or w2.get("acoustic_dim") or len(vec))
                                k_dim = int(m2.get("concept_dim") or w2.get("concept_dim") or semantic_lib.concept_dim())
                                model_x, model_c = _prepare_feature_vec(
                                    {"vec": vec, "concepts": concepts}, a_dim, k_dim)
                                lp, dp = _predict(w2, model_x, model_c)
                                lsum += lp
                                dsum += dp
                                n += 1
                                vote = _model_vote(m.get("kind") or "main", lp, dp, has_pos, has_neg)
                                if vote == "disliked":
                                    disliked_votes += 1
                                elif vote == "liked":
                                    liked_votes += 1
                                vote_detail.append({
                                    "id": int(m["id"]),
                                    "name": m.get("name") or "",
                                    "kind": m.get("kind") or "main",
                                    "vote": vote,
                                    "likeScore": round(lp * 100.0, 1),
                                    "dislikeScore": round(dp * 100.0, 1),
                                    "ver": str(m.get("version") or ""),
                                })
                            bucket = _bucket_from_vote_counts(liked_votes, disliked_votes)
                            mean_lp = lsum / n if n else 0.0
                            mean_dp = dsum / n if n else 0.0
                            row = _track_snapshot(path)
                            row.update({
                                "fingerprint": fp,
                                "predictedRating": round(5.0 * mean_lp, 2),
                                "likeScore": round(mean_lp * 100.0, 1),
                                "dislikeScore": round(mean_dp * 100.0, 1),
                                "confidence": round(max(mean_lp, mean_dp) * 100.0, 1),
                                "bucket": bucket,
                                "likedVotes": liked_votes,
                                "dislikedVotes": disliked_votes,
                                "modelCount": n,
                                "mainVote": next((v["vote"] for v in vote_detail if v.get("kind") == "main"), None),
                                "voteDetail": vote_detail,
                                "topConcepts": semantic_lib.top_concepts(sem, 3),
                                "styleTags": _style_tags(prof, sem, 6),
                            })
                            job["items"].append(row)
                            processed.add(np)
                            proceeded = True
                    except Exception as e:
                        job["errors"] += 1
                        _log("analysis item failed %s: %s" % (os.path.basename(path), e))
                else:
                    job["errors"] += 1
                job["done"] = idx + 1
                if proceeded:
                    job["current"] = ""
            if stopped_now:
                self._save_analysis_result(directory, job, models[0]["id"], partial=True)
                if task_id:
                    self._update_offline_task(int(task_id), status="paused",
                                              progress_done=int(job.get("done") or 0),
                                              progress_total=len(files), error="", finished_at=0)
                return
            job["done"] = len(files)
            job["current"] = ""
            job["finishedAt"] = time.time()
            job["partial"] = False
            job["stopRequested"] = False
            # 先构建并落盘缓存，再把任务标为 done，避免前端刚看到完成就立即关闭重开时读不到缓存。
            self._save_analysis_result(directory, job, models[0]["id"], partial=False)
            job["status"] = "done"
            if task_id:
                self._update_offline_task(int(task_id), progress_done=len(files), progress_total=len(files))
        except Exception as e:
            job["status"] = "error"
            job["error"] = str(e)[:240]
            job["finishedAt"] = time.time()
            job["current"] = ""
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _analysis_payload(self, job: Dict[str, Any]) -> Dict[str, Any]:
        items = list(job.get("items") or [])
        liked = sorted([x for x in items if x.get("bucket") == "liked"],
                       key=lambda x: (x.get("likeScore", 0), x.get("predictedRating", 0)), reverse=True)
        disliked = sorted([x for x in items if x.get("bucket") == "disliked"],
                          key=lambda x: x.get("dislikeScore", 0), reverse=True)
        uncertain = [x for x in items if x.get("bucket") == "uncertain"]
        for row in liked + disliked + uncertain:
            try:
                if not row.get("styleTags"):
                    row["styleTags"] = _row_style_tags(row)
            except Exception:
                pass
        st = str(job.get("status") or "")
        payload = {
            "ok": True, "job": job["job"], "status": st,
            "running": st == "running",
            "stopping": bool(job.get("stopRequested")) and st == "running",
            "partial": bool(job.get("partial")) or st == "stopped",
            "canResume": st == "stopped",
            "dir": job["dir"], "includeSubdirs": job["includeSubdirs"],
            "modelVersion": job["modelVersion"], "modelId": job["modelId"],
            "modelIds": job.get("modelIds") or [],
            "modelCount": job.get("modelCount") or 0,
            "votingModels": job.get("votingModels") or [],
            "votingSignature": job.get("votingSignature") or "",
            "done": job["done"], "total": job["total"], "current": job["current"],
            "error": job["error"], "errors": job["errors"],
            "liked": liked, "disliked": disliked, "uncertain": uncertain,
            "counts": {"liked": len(liked), "disliked": len(disliked),
                       "uncertain": len(uncertain), "pending": 0,
                       "analyzed": len(liked) + len(disliked) + len(uncertain),
                       "total": job["total"]},
            "tagCounts": _tag_counts_for_rows(liked + disliked + uncertain),
        }
        return self._reconcile_votes_payload(payload)

    def analysis_state(self, job_id: str, scope_dir: str = "") -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            return {"ok": False, "error": "分析任务不存在或已过期"}
        payload = self._analysis_payload(job)
        st = str(job.get("status") or "")
        if st in ("running", "stopped"):
            try:
                payload = self._merge_pending_analysis(payload, job.get("_files") or [])
                payload = self._finalize_payload_rows(payload)
                payload["running"] = (st == "running")
                payload["status"] = st
                payload["stopping"] = bool(job.get("stopRequested")) and st == "running"
                payload["partial"] = (st == "stopped") or bool(job.get("partial"))
                payload["canResume"] = (st == "stopped")
                payload["done"] = int(job.get("done") or 0)
                payload["total"] = int(job.get("total") or 0)
                payload["current"] = job.get("current") or ""
            except Exception:
                pass
        # 视图只展示当前文件夹自己的曲目（不含子目录文件）：含子目录的分析任务在
        # 轮询/查看时同样按 scope_dir 的直接文件裁剪；分析范围（includeSubdirs）保持任务真实范围。
        sp = _norm_local_dir(scope_dir) if scope_dir else ""
        jd = _norm_local_dir(job.get("dir"))
        if sp and jd and bool(job.get("includeSubdirs")) and _under(sp, jd):
            try:
                job_done, job_total = int(job.get("done") or 0), int(job.get("total") or 0)
                sf = self._collect_folder(sp, False)
                payload = self._merge_pending_analysis(payload, sf)
                payload = self._finalize_payload_rows(payload)
                payload["includeSubdirs"] = True
                payload["viewScoped"] = True
                payload["dir"] = local_uri(sp)
                payload["scopeDir"] = local_uri(sp)
                payload["jobDone"] = job_done
                payload["jobTotal"] = job_total
                if sp != jd:
                    payload["inheritedFrom"] = local_uri(jd)
                    payload["inheritedName"] = os.path.basename(jd) or jd
                cts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
                payload["done"] = int(cts.get("analyzed") or 0)
                payload["total"] = int(cts.get("total") or 0)
            except Exception:
                pass
        return self._reconcile_votes_payload(payload)

    def stop_folder_analysis(self, job_id: str = "", directory: str = "",
                             include_subdirs: Optional[bool] = None,
                             task_id: Optional[int] = None) -> Dict[str, Any]:
        """请求停止正在运行的分析任务；工作线程处理完当前曲目后停在断点并保留部分结果。"""
        targets: List[Dict[str, Any]] = []
        with self._lock:
            if job_id:
                j = self._jobs.get(str(job_id))
                if j and j.get("status") == "running":
                    targets = [j]
            elif task_id is not None:
                tid = int(task_id or 0)
                targets = [j for j in self._jobs.values()
                           if isinstance(j, dict) and j.get("status") == "running"
                           and int(j.get("offlineTaskId") or 0) == tid]
            elif directory:
                p = _norm_local_dir(directory)
                inc = True if include_subdirs is None else bool(include_subdirs)
                targets = [j for j in self._jobs.values()
                           if isinstance(j, dict) and j.get("status") == "running"
                           and _norm_local_dir(j.get("dir")) == p
                           and bool(j.get("includeSubdirs")) == inc]
            else:
                targets = [j for j in self._jobs.values()
                           if isinstance(j, dict) and j.get("status") == "running"]
            for j in targets:
                j["stopRequested"] = True
        if not targets:
            return {"ok": True, "stopped": False, "jobs": [],
                    "message": "没有正在运行的分析任务"}
        ids = [j.get("job") for j in targets]
        first = targets[0]
        _log("analysis stop requested: %s" % ",".join(str(x) for x in ids))
        return {"ok": True, "stopped": True, "jobs": ids, "job": first.get("job"),
                "state": self.analysis_state(str(first.get("job")))}

    def resume_folder_analysis(self, job_id: str = "", directory: Any = "",
                               include_subdirs: bool = True) -> Dict[str, Any]:
        """继续已停止的分析任务：优先复用内存中的断点任务，应用重启后从 partial 缓存续跑。"""
        models = self._voting_models()
        if not models:
            return {"ok": False, "error": "还没有已发布的模型参与打分，请先在「个人喜好」训练模型并点击「发布」"}
        active = models[0]
        job: Optional[Dict[str, Any]] = None
        with self._lock:
            if job_id:
                job = self._jobs.get(str(job_id))
            elif directory:
                p = _norm_local_dir(directory)
                inc = bool(include_subdirs)
                cand = [j for j in self._jobs.values()
                        if isinstance(j, dict) and j.get("status") == "stopped"
                        and _norm_local_dir(j.get("dir")) == p
                        and bool(j.get("includeSubdirs")) == inc]
                if cand:
                    job = max(cand, key=lambda x: float(x.get("finishedAt") or x.get("startedAt") or 0))
        if job is not None:
            st = str(job.get("status") or "")
            if st == "running":
                return {"ok": True, "job": job.get("job"), "resumed": False, "running": True,
                        "state": self.analysis_state(str(job.get("job")))}
            if st == "done":
                return {"ok": True, "job": job.get("job"), "resumed": False, "done": True,
                        "state": self.analysis_state(str(job.get("job")))}
            if st == "stopped" and int(job.get("modelId") or 0) == int(active["id"]):
                directory_path = _norm_local_dir(job.get("dir"))
                if not directory_path or not os.path.isdir(directory_path):
                    return {"ok": False, "error": "目录不存在或不是本地目录"}
                files = list(job.get("_files") or self._collect_folder(directory_path, bool(job.get("includeSubdirs"))))
                tid = int(job.get("offlineTaskId") or 0)
                now = time.time()
                with self._lock:
                    job["stopRequested"] = False
                    job["status"] = "running"
                    job["partial"] = False
                    job["error"] = ""
                    job["finishedAt"] = 0
                    job["startedAt"] = now
                    job["_files"] = list(files)
                    job["modelIds"] = [int(m["id"]) for m in models]
                    job["modelCount"] = len(models)
                    job["votingModels"] = [{"id": m["id"], "name": m.get("name") or "",
                                            "kind": m.get("kind") or "main"} for m in models]
                if tid:
                    self._update_offline_task(tid, status="running",
                                              progress_done=int(job.get("done") or 0),
                                              progress_total=len(files), error="",
                                              started_at=now, finished_at=0, updated_at=now)
                th = threading.Thread(target=self._analysis_worker,
                                      args=(job, directory_path, files, models, tid), daemon=True)
                th.start()
                return {"ok": True, "job": job.get("job"), "resumed": True,
                        "state": self.analysis_state(str(job.get("job")))}
        if directory:
            out = self.start_folder_analysis(directory, bool(include_subdirs))
            if out.get("ok"):
                out["resumed"] = bool(out.get("resumed"))
            return out
        return {"ok": False, "error": "没有可继续的分析任务"}

    def analysis_folders(self) -> Dict[str, Any]:
        """返回已分析过的文件夹结构树（按目录层级组织，最新结果在前，不触发计算）。"""
        active = self.active_model()
        active_id = int(active["id"]) if active else 0
        try:
            with _conn() as c:
                rows = c.execute(
                    "SELECT dir, include_subdirs, result, updated_at, model_id FROM analysis_cache "
                    "ORDER BY updated_at DESC"
                ).fetchall()
        except Exception as e:
            _log("analysis folders read failed: %s" % e)
            return {"ok": True, "count": 0, "folders": [], "tree": []}
        seen = set()
        cur_vsig = self._voting_signature()
        folders: List[Dict[str, Any]] = []
        for r in rows:
            d = _norm_local_dir(r["dir"])
            if not d or d in seen:
                continue
            seen.add(d)
            inc = bool(r["include_subdirs"])
            try:
                data = json.loads(r["result"] or "{}")
            except Exception:
                data = {}
            if not isinstance(data, dict):
                data = {}
            counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
            mid = int(r["model_id"] or 0)
            folders.append({
                "dir": d, "includeSubdirs": inc,
                "name": os.path.basename(d) or d,
                "counts": {"liked": int(counts.get("liked") or 0),
                           "disliked": int(counts.get("disliked") or 0),
                           "uncertain": int(counts.get("uncertain") or 0),
                           "total": int(counts.get("total") or 0)},
                "updatedAt": float(r["updated_at"] or 0),
                "modelId": mid,
                "modelVersion": str(data.get("modelVersion") or ""),
                "stale": bool(data.get("voteRefreshNeeded")) or (
                    (str(data.get("votingSignature") or "") != cur_vsig)
                    if data.get("votingSignature") else (bool(active_id and mid != active_id) or not bool(active_id))
                ),
            })
        root: Dict[str, Any] = {"children": {}}
        for f in folders:
            d = f["dir"].rstrip(os.sep) or os.sep
            if d == os.sep:
                parts = []
            elif d.startswith(os.sep):
                parts = [x for x in d.split(os.sep) if x]
            else:
                parts = [x for x in d.replace("\\", "/").split("/") if x]
            node = root
            cur = ""
            for part in parts:
                if d.startswith(os.sep):
                    cur = cur + os.sep + part if cur else os.sep + part
                else:
                    cur = (cur + "/" + part) if cur else part
                ch = node["children"].get(part)
                if ch is None:
                    ch = {"name": part, "dir": cur, "cached": False, "children": {}}
                    node["children"][part] = ch
                node = ch
            node.update({"cached": True, "dir": d, "includeSubdirs": f["includeSubdirs"],
                         "counts": f["counts"], "updatedAt": f["updatedAt"],
                         "modelVersion": f["modelVersion"], "stale": f["stale"]})

        def finish(node: Dict[str, Any]) -> Dict[str, Any]:
            kids = [finish(node["children"][k]) for k in sorted(node["children"].keys(), key=_natural_key)]
            out = {"name": node.get("name", ""), "dir": node.get("dir", ""),
                   "cached": bool(node.get("cached")), "children": kids}
            for k in ("includeSubdirs", "counts", "updatedAt", "modelVersion", "stale"):
                if k in node:
                    out[k] = node[k]
            return out

        tree = [finish(root["children"][k]) for k in sorted(root["children"].keys(), key=_natural_key)]
        return {"ok": True, "count": len(folders), "folders": folders, "tree": tree,
                "activeModelId": active_id}

    def _folder_status_one(self, directory: str, active_id: int) -> Dict[str, Any]:
        """单个文件夹的分析状态（统一状态机）：供文件管理目录行徽标使用。

        状态：unanalyzed / queued / running / stopped / done / stale。
        优先级：内存运行/停止任务 > 离线任务 > 分析缓存。
        父级目录以「含子目录」范围发起的任务/缓存会同步继承给它的每个子文件夹
        （返回 inherited=True 与 sourceDir/sourceName），不再出现父级分析完子目录仍显示未分析。
        """
        p = _norm_local_dir(directory)
        if not p or not os.path.isdir(p) or not _allowed_local_path(p):
            return {"path": local_uri(p) if p else "", "status": "unanalyzed", "taskId": 0,
                    "done": 0, "total": 0, "modelVersion": "", "stale": False,
                    "error": False, "includeSubdirs": True, "inherited": False}
        out = {"path": local_uri(p), "status": "unanalyzed", "taskId": 0,
               "done": 0, "total": 0, "modelVersion": "", "stale": False,
               "error": False, "includeSubdirs": True, "inherited": False}
        # 候选：(优先级, 顺序, 状态字典, 缓存原始 result)，取优先级最小者
        cands: List[Tuple[float, int, Dict[str, Any], Optional[str]]] = []

        def _add(rank: float, info: Dict[str, Any], raw: Optional[str] = None) -> None:
            cands.append((rank, len(cands), info, raw))

        def _mark(info: Dict[str, Any], src: str) -> Dict[str, Any]:
            info["inherited"] = True
            info["sourceDir"] = local_uri(src)
            info["sourceName"] = os.path.basename(src) or src
            return info

        def _child_files_under(items: Any) -> int:
            n = 0
            try:
                for x in (items or []):
                    if not isinstance(x, dict):
                        continue
                    np = _norm_local_file(x.get("path") or "")
                    if np and _under(np, p):
                        n += 1
            except Exception:
                pass
            return n

        # 1) 内存中正在运行 / 已停止的分析任务（自己的优先）
        jobs: List[Dict[str, Any]] = []
        try:
            with self._lock:
                jobs = [j for j in self._jobs.values() if isinstance(j, dict)]
        except Exception:
            jobs = []
        for j in jobs:
            jd = _norm_local_dir(j.get("dir"))
            st = j.get("status")
            if not jd or st not in ("running", "stopped"):
                continue
            inherited = jd != p
            if inherited and not (bool(j.get("includeSubdirs")) and _under(p, jd)):
                continue
            info: Dict[str, Any] = {"status": st, "includeSubdirs": bool(j.get("includeSubdirs")),
                                    "done": int(j.get("done") or 0), "total": int(j.get("total") or 0)}
            if st == "running":
                info["taskId"] = int(j.get("offlineTaskId") or 0)
            if inherited:
                # 父级任务的进度按当前子文件夹内的曲目统计
                info["done"] = _child_files_under(j.get("items"))
                info["total"] = len(self._collect_folder(p, False))
                _mark(info, jd)
            _add((1.0 if inherited else 0.0) if st == "running" else (3.0 if inherited else 2.0), info)

        # 2) 离线任务队列
        try:
            with _conn() as c:
                trows = c.execute(
                    "SELECT id,dir,status,include_subdirs,progress_done,progress_total FROM offline_tasks "
                    "ORDER BY id DESC").fetchall()
        except Exception:
            trows = []
        for row in trows:
            td = _norm_local_dir(row["dir"])
            if not td:
                continue
            inherited = td != p
            if inherited and not (bool(row["include_subdirs"]) and _under(p, td)):
                continue
            st = str(row["status"] or "")
            info = {"taskId": int(row["id"]), "includeSubdirs": bool(row["include_subdirs"]),
                    "done": int(row["progress_done"] or 0), "total": int(row["progress_total"] or 0)}
            rank = {"running": 0.2, "waiting": 4.0, "paused": 5.0, "error": 6.0, "done": 7.5}.get(st, 4.0)
            if st == "running":
                info["status"] = "running"
            elif st == "waiting":
                info["status"] = "queued"
            elif st == "paused":
                info["status"] = "stopped"
            elif st == "error":
                info["status"] = "stopped"
                info["error"] = True
            elif st == "done":
                info["status"] = "done"
            else:
                info["status"] = "queued"
            if inherited:
                rank += 0.5
                _mark(info, td)
            _add(rank, info)

        # 3) 分析缓存（当前模型 done，旧模型 stale）；继承父级缓存时只统计落在当前子文件夹内的曲目
        try:
            with _conn() as c:
                crows = c.execute(
                    "SELECT dir,include_subdirs,result,updated_at,model_id FROM analysis_cache "
                    "ORDER BY updated_at DESC").fetchall()
        except Exception:
            crows = []
        for row in crows:
            cd = _norm_local_dir(row["dir"])
            if not cd:
                continue
            inherited = cd != p
            if inherited and not (bool(row["include_subdirs"]) and _under(p, cd)):
                continue
            mid = int(row["model_id"] or 0)
            stale = bool(not active_id or mid != active_id)
            info = {"status": "stale" if stale else "done", "stale": stale, "taskId": 0,
                    "includeSubdirs": bool(row["include_subdirs"]), "done": 0, "total": 0,
                    "modelVersion": ""}
            if inherited:
                _mark(info, cd)
            _add((9.0 if stale else 7.0) + (1.8 if inherited else 0.0), info, str(row["result"] or ""))

        if not cands:
            return out
        cands.sort(key=lambda x: (x[0], x[1]))
        _, _, best, raw = cands[0]
        out.update(best)
        if raw is not None:
            try:
                data = json.loads(raw or "{}")
            except Exception:
                data = {}
            if isinstance(data, dict):
                out["modelVersion"] = str(data.get("modelVersion") or "")
                if best.get("inherited"):
                    dn = tn = 0
                    for b in ("liked", "disliked", "uncertain"):
                        for x in (data.get(b) or []):
                            if not isinstance(x, dict):
                                continue
                            np = _norm_local_file(x.get("path") or "")
                            if not np or not _under(np, p):
                                continue
                            tn += 1
                            if not x.get("pending"):
                                dn += 1
                    out["done"], out["total"] = dn, tn
                else:
                    cts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
                    out["done"] = int(cts.get("analyzed") or 0)
                    out["total"] = int(cts.get("total") or 0)
        return out

    def folder_status(self, dirs: Any) -> Dict[str, Any]:
        """批量查询文件夹分析状态（只读缓存/任务，不触发任何计算）。"""
        active = self.active_model()
        active_id = int(active["id"]) if active else 0
        src = dirs if isinstance(dirs, (list, tuple)) else [dirs]
        items = [self._folder_status_one(str(d or ""), active_id) for d in src]
        return {"ok": True, "items": items, "activeModelId": active_id}

    def analysis_tasks(self) -> Dict[str, Any]:
        """任务中心：合并离线任务与已分析文件夹为一张统一列表（不触发任何计算）。"""
        active = self.active_model()
        active_id = int(active["id"]) if active else 0
        tasks: List[Dict[str, Any]] = []
        seen: Dict[Tuple[str, int], int] = {}
        try:
            with _conn() as c:
                rows = c.execute("SELECT * FROM offline_tasks ORDER BY id ASC").fetchall()
        except Exception:
            rows = []
        for r in rows:
            p = _norm_local_dir(r["dir"])
            if not p:
                continue
            st = str(r["status"] or "")
            status = {"waiting": "queued", "running": "running", "paused": "stopped",
                      "done": "done", "error": "failed"}.get(st, "queued")
            mid = int(r["model_id"] or 0)
            stale = bool(active_id and mid and mid != active_id)
            item = {
                "key": p, "dir": local_uri(p), "name": os.path.basename(p) or p,
                "includeSubdirs": bool(r["include_subdirs"]), "status": status,
                "taskId": int(r["id"]), "done": int(r["progress_done"] or 0),
                "total": int(r["progress_total"] or 0),
                "modelVersion": r["model_version"] or "", "stale": stale,
                "error": r["error"] or "", "updatedAt": r["updated_at"], "source": "task",
            }
            tasks.append(item)
            seen[(p, bool(r["include_subdirs"]))] = len(tasks) - 1
        try:
            with _conn() as c:
                rows = c.execute(
                    "SELECT dir, include_subdirs, result, updated_at, model_id FROM analysis_cache "
                    "ORDER BY updated_at DESC").fetchall()
        except Exception:
            rows = []
        for r in rows:
            p = _norm_local_dir(r["dir"])
            inc = bool(r["include_subdirs"])
            if not p or (p, inc) in seen:
                continue
            try:
                data = json.loads(r["result"] or "{}")
            except Exception:
                data = {}
            if not isinstance(data, dict):
                data = {}
            cts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
            mid = int(r["model_id"] or 0)
            stale = bool(not active_id or mid != active_id)
            partial = bool(data.get("partial"))
            status = "stopped" if partial else "done"
            tasks.append({
                "key": p, "dir": local_uri(p), "name": os.path.basename(p) or p,
                "includeSubdirs": inc, "status": status, "taskId": 0,
                "done": int(cts.get("analyzed") or 0), "total": int(cts.get("total") or 0),
                "modelVersion": str(data.get("modelVersion") or ""), "stale": stale,
                "error": "", "updatedAt": r["updated_at"], "source": "cache",
            })
            seen[(p, inc)] = len(tasks) - 1
        # 合并正在运行的「立即分析」任务（内存 _jobs，offlineTaskId 为空）：
        # 离线任务已由 offline_tasks 覆盖，这里只补立即分析；running/stopping 覆盖同目录的缓存记录。
        try:
            with self._lock:
                live = [dict(j) for j in self._jobs.values()
                        if isinstance(j, dict) and not j.get("offlineTaskId")
                        and str(j.get("status") or "") in ("running", "stopped", "error", "done")]
        except Exception:
            live = []
        for j in live:
            p = _norm_local_dir(j.get("dir"))
            inc = bool(j.get("includeSubdirs"))
            if not p:
                continue
            st = str(j.get("status") or "")
            if st == "superseded":
                continue
            status = {"running": "running", "stopped": "stopped", "error": "failed", "done": "done"}.get(st, "running")
            stopping = bool(j.get("stopRequested")) and st == "running"
            mid = int(j.get("modelId") or 0)
            stale = bool(active_id and mid and mid != active_id)
            item = {
                "key": p, "dir": local_uri(p), "name": os.path.basename(p) or p,
                "includeSubdirs": inc, "status": status, "jobId": str(j.get("job") or ""),
                "taskId": 0, "stopping": stopping,
                "done": int(j.get("done") or 0), "total": int(j.get("total") or 0),
                "current": j.get("current") or "", "modelVersion": j.get("modelVersion") or "",
                "stale": stale, "error": j.get("error") or "",
                "updatedAt": float(j.get("startedAt") or 0), "source": "job",
            }
            key = (p, inc)
            if status in ("running",) or stopping:
                if key in seen:
                    tasks[seen[key]] = item
                else:
                    seen[key] = len(tasks)
                    tasks.append(item)
            elif key not in seen:
                seen[key] = len(tasks)
                tasks.append(item)
        order = {"running": 0, "queued": 1, "stopped": 2, "failed": 3, "done": 4}
        tasks.sort(key=lambda t: (order.get(t["status"], 9), -float(t.get("updatedAt") or 0)))
        counts = {s: 0 for s in ("queued", "running", "stopped", "failed", "done")}
        for t in tasks:
            if t["status"] in counts:
                counts[t["status"]] += 1
        return {"ok": True, "tasks": tasks, "counts": counts, "activeModelId": active_id}

    def _pending_track_row(self, path: str) -> Dict[str, Any]:
        """未分析曲目的占位行：只读文件名，不探测音频，统一归入不确定。"""
        name = os.path.basename(path)
        stem, ext = os.path.splitext(name)
        return {
            "path": local_uri(path), "name": name, "title": stem,
            "artist": "", "album": "", "format": ext.lower().lstrip("."),
            "folder": os.path.basename(os.path.dirname(path)),
            "hasCover": False, "indexed": False,
            "bucket": "uncertain", "pending": True, "analyzed": False,
            "likeScore": None, "dislikeScore": None, "predictedRating": None,
            "confidence": None, "topConcepts": [], "styleTags": [],
        }

    def _pending_analysis_state(self, directory: str, include_subdirs: bool,
                               files: List[str]) -> Dict[str, Any]:
        pending = [self._pending_track_row(f) for f in files]
        return {
            "ok": True, "job": "", "status": "pending", "running": False,
            "dir": local_uri(directory), "includeSubdirs": bool(include_subdirs),
            "modelVersion": "", "modelId": 0, "done": 0, "total": len(files),
            "current": "", "error": "", "errors": 0,
            "liked": [], "disliked": [], "uncertain": pending,
            "counts": {"liked": 0, "disliked": 0, "uncertain": len(pending),
                       "pending": len(pending), "analyzed": 0, "total": len(files)},
            "pendingCount": len(pending), "pendingOnly": bool(pending),
            "cached": False, "stale": False, "hasResult": False, "updatedAt": 0,
            "partial": False, "canResume": False, "stopping": False,
            "activeJob": None, "tagCounts": [],
            "publishedModels": [
                {"id": int(r["id"]), "name": str(r["name"] or ""), "kind": str(r["kind"] or "main")}
                for r in self._published_voter_rows()
            ],
            "publishedModelCount": len(self._published_voter_rows()),
            "voteRefreshNeeded": False,
        }

    def _merge_pending_analysis(self, data: Dict[str, Any], files: List[str]) -> Dict[str, Any]:
        """把缓存结果与当前目录实际音频文件对齐：未分析/新增文件统一放入不确定并计数。"""
        if not isinstance(data, dict):
            data = {}
        current = [f for f in files if f]
        cur_set = set()
        for f in current:
            nf = _norm_local_file(f)
            if nf:
                cur_set.add(nf)
        seen = set()
        buckets: Dict[str, List[Dict[str, Any]]] = {"liked": [], "disliked": [], "uncertain": []}
        for b in ("liked", "disliked", "uncertain"):
            for x in data.get(b) or []:
                if not isinstance(x, dict):
                    continue
                np = _norm_local_file(x.get("path") or "")
                if not np or np in seen:
                    continue
                # 已删除/已移走的曲目不再占用当前文件夹视图
                if np not in cur_set:
                    continue
                seen.add(np)
                row = dict(x)
                row["pending"] = False
                row["analyzed"] = True
                row["styleTags"] = _row_style_tags(row)
                buckets[b].append(row)
        pending_rows = []
        for f in current:
            nf = _norm_local_file(f)
            if nf and nf not in seen:
                pending_rows.append(self._pending_track_row(f))
        buckets["uncertain"] = buckets["uncertain"] + pending_rows
        out = dict(data)
        out["liked"] = buckets["liked"]
        out["disliked"] = buckets["disliked"]
        out["uncertain"] = buckets["uncertain"]
        out["pendingCount"] = len(pending_rows)
        out["pendingOnly"] = (not seen) and bool(pending_rows)
        out["hasResult"] = bool(seen)
        out["counts"] = {
            "liked": len(buckets["liked"]), "disliked": len(buckets["disliked"]),
            "uncertain": len(buckets["uncertain"]), "pending": len(pending_rows),
            "analyzed": len(seen), "total": len(current),
        }
        out["total"] = len(current)
        out["tagCounts"] = _tag_counts_for_rows(buckets["liked"] + buckets["disliked"] + buckets["uncertain"])
        return out

    def _enrich_analysis_rows(self, rows: Any, active: Optional[Dict[str, Any]] = None) -> int:
        """给缓存里的分析结果行补齐缺失的风格标签与分类（旧版缓存可能没有这些字段）。

        只复用曲目指纹对应的本地 embedding / 语义缓存（不解码音频，代价很低）：
        - 缺 styleTags / topConcepts：用已保存的声学画像 + YAMNet 语义概念重新归纳自然语言风格标签；
        - 缺分类分数（likeScore / dislikeScore / bucket）：用当前模型权重对已保存特征在线打分。
        没有可用缓存的行保持原样。返回被补齐的行数。
        """
        if not isinstance(rows, (list, tuple)) or not rows:
            return 0
        items = [r for r in rows if isinstance(r, dict) and not r.get("pending")]
        if not items:
            return 0

        def _no_tags(r: Dict[str, Any]) -> bool:
            return (not isinstance(r.get("styleTags"), list)) or (not _row_style_tags(r))

        def _no_cls(r: Dict[str, Any]) -> bool:
            return (r.get("bucket") not in ("liked", "disliked", "uncertain")
                    or r.get("likeScore") is None or r.get("dislikeScore") is None)

        if not any(_no_tags(r) for r in items) and not any(_no_cls(r) for r in items):
            return 0
        if active is None:
            try:
                active = self.active_model()
            except Exception:
                active = None
        weights = (active.get("weights") or {}) if isinstance(active, dict) else {}
        meta = (active.get("meta") or {}) if isinstance(active, dict) else {}
        has_pos = bool(meta.get("has_pos"))
        has_neg = bool(meta.get("has_neg"))
        a_dim = int(meta.get("acoustic_dim") or weights.get("acoustic_dim") or 0)
        k_dim = int(meta.get("concept_dim") or weights.get("concept_dim") or 0)
        changed = 0
        try:
            with _conn() as c:
                for r in items:
                    nt, nc = _no_tags(r), _no_cls(r) and bool(weights)
                    if not nt and not nc:
                        continue
                    fp = str(r.get("fingerprint") or "")
                    if not fp:
                        np = _norm_local_file(r.get("path") or "")
                        if np and os.path.isfile(np):
                            try:
                                fp = stable_fingerprint(np)
                                r["fingerprint"] = fp
                            except Exception:
                                fp = ""
                    if not fp:
                        continue
                    got = self._get_embedding(c, fp)
                    vec = got[0] if got is not None else None
                    prof = got[1] if got is not None else None
                    sem = self._get_semantic(c, fp)
                    if vec is None and prof is None and sem is None:
                        continue
                    touched = False
                    if nt:
                        tags = _style_tags(prof, sem, 6)
                        if tags:
                            r["styleTags"] = tags
                            touched = True
                        if not r.get("topConcepts") and sem is not None:
                            try:
                                tc = semantic_lib.top_concepts(sem, 3)
                                if tc:
                                    r["topConcepts"] = tc
                                    touched = True
                            except Exception:
                                pass
                    if nc and vec is not None:
                        try:
                            concepts = semantic_lib.model_concepts_from_profile(sem)
                            use_a = a_dim or len(vec)
                            use_k = k_dim or semantic_lib.concept_dim()
                            mx, mc = _prepare_feature_vec({"vec": vec, "concepts": concepts}, use_a, use_k)
                            lp, dp = _predict(weights, mx, mc)
                            r["predictedRating"] = round(5.0 * lp, 2)
                            r["likeScore"] = round(lp * 100.0, 1)
                            r["dislikeScore"] = round(dp * 100.0, 1)
                            r["confidence"] = round(max(lp, dp) * 100.0, 1)
                            if r.get("bucket") not in ("liked", "disliked", "uncertain"):
                                b = "uncertain"
                                if has_neg and dp >= 0.55 and (not has_pos or dp >= lp):
                                    b = "disliked"
                                elif has_pos and lp >= 0.55 and (not has_neg or lp > dp):
                                    b = "liked"
                                r["bucket"] = b
                            touched = True
                        except Exception:
                            pass
                    if touched:
                        changed += 1
        except Exception as e:
            _log("enrich analysis rows failed: %s" % e)
        return changed

    def _finalize_payload_rows(self, payload: Dict[str, Any], active: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """对即将返回给界面的分析结果行做一次在线补齐，并同步刷新标签计数。

        只有确实存在缺风格标签 / 缺分类分数的行时才读取当前模型权重，
        正常结果（字段齐全）在这里直接返回，不增加轮询开销。
        """
        try:
            rows: List[Dict[str, Any]] = []
            for b in ("liked", "disliked", "uncertain"):
                rows.extend([x for x in (payload.get(b) or []) if isinstance(x, dict)])
            need = False
            for r in rows:
                if r.get("pending"):
                    continue
                if (not isinstance(r.get("styleTags"), list)) or (not _row_style_tags(r)):
                    need = True
                    break
                if (r.get("bucket") not in ("liked", "disliked", "uncertain")
                        or r.get("likeScore") is None or r.get("dislikeScore") is None):
                    need = True
                    break
            if not need:
                return payload
            if active is None:
                active = self.active_model()
            if self._enrich_analysis_rows(rows, active):
                payload["tagCounts"] = _tag_counts_for_rows(rows)
        except Exception as e:
            _log("finalize payload rows failed: %s" % e)
        return payload

    def _cache_map_for(self, c: sqlite3.Connection, row: Any) -> Dict[str, Dict[str, Any]]:
        """把一条 analysis_cache 记录的 result 解析成 归一化路径 → 分类信息 的索引（进程内按 updated_at 缓存）。"""
        ck = str(row["cache_key"] or "")
        up = float(row["updated_at"] or 0)
        store = getattr(self, "_cache_maps", None)
        if store is None:
            store = self._cache_maps = {}
        sig = self._voting_signature()
        hit = store.get(ck)
        if hit is not None and hit[0] == (up, sig):
            return hit[1]
        mp: Dict[str, Dict[str, Any]] = {}
        try:
            data = json.loads(row["result"] or "{}")
        except Exception:
            data = {}
        if isinstance(data, dict):
            data = self._reconcile_votes_payload(data)
            for b in ("liked", "disliked", "uncertain"):
                for x in (data.get(b) or []):
                    if not isinstance(x, dict) or x.get("pending"):
                        continue
                    np = _norm_local_file(x.get("path") or "")
                    if not np:
                        continue
                    mp[np] = {
                        "bucket": x.get("bucket") or b,
                        "likeScore": x.get("likeScore"),
                        "dislikeScore": x.get("dislikeScore"),
                        "likedVotes": int(x.get("likedVotes") or 0),
                        "dislikedVotes": int(x.get("dislikedVotes") or 0),
                        "modelCount": int(x.get("modelCount") or 0),
                        "mainVote": x.get("mainVote"),
                        "voteDetail": x.get("voteDetail") if isinstance(x.get("voteDetail"), list) else [],
                        "title": x.get("title") or "",
                        "artist": x.get("artist") or "",
                        "pending": False,
                    }
        if len(store) > 48:
            store.clear()
        store[ck] = ((up, sig), mp)
        return mp

    def file_badges(self, paths: Any) -> Dict[str, Any]:
        """批量查询每个音频文件的喜好分析分类（供文件列表第一列徽标使用，只读不计算）。

        每个文件取其所在目录自己的分析缓存，或祖先目录「含子目录」分析缓存（当前模型优先、
        目录最近优先、较新优先）；未分析的文件不返回。只读已有结果，不会触发任何计算。
        """
        src = [str(x or "") for x in (paths if isinstance(paths, list) else [paths])][:800]
        active = self.active_model()
        active_id = int(active["id"]) if active else 0
        out: Dict[str, Any] = {}
        if not src:
            return {"ok": True, "items": out, "activeModelId": active_id}
        needed: Dict[str, List[Tuple[str, str]]] = {}
        for raw in src:
            np = _norm_local_file(raw)
            if not np:
                continue
            needed.setdefault(os.path.dirname(np), []).append((raw, np))
        if not needed:
            return {"ok": True, "items": out, "activeModelId": active_id}
        try:
            with _conn() as c:
                rows = c.execute(
                    "SELECT cache_key,dir,include_subdirs,model_id,result,updated_at FROM analysis_cache "
                ).fetchall()
                parsed = []
                for r in rows:
                    cd = _norm_local_dir(r["dir"])
                    if not cd:
                        continue
                    parsed.append((cd, bool(r["include_subdirs"]), int(r["model_id"] or 0),
                                   float(r["updated_at"] or 0), r))
                for ndir, members in needed.items():
                    best = None
                    best_key = None
                    for cd, inc, mid, up, r in parsed:
                        own = cd == ndir
                        if not own and not (inc and _under(ndir, cd)):
                            continue
                        fresh = bool(active_id and mid == active_id)
                        k = (0 if fresh else 1, 0 if own else 1, 0 if inc else 1, -len(cd), -up)
                        if best is None or k < best_key:
                            best, best_key = (cd, inc, mid, up, r), k
                    if best is None:
                        continue
                    cd, inc, mid, up, r = best
                    mp = self._cache_map_for(c, r)
                    inherited = cd != ndir
                    for raw, np in members:
                        info = mp.get(np)
                        if not info:
                            continue
                        item = dict(info)
                        item["stale"] = bool(not active_id or mid != active_id)
                        item["modelId"] = mid
                        item["updatedAt"] = up
                        if inherited:
                            item["inherited"] = True
                            item["sourceDir"] = local_uri(cd)
                            item["sourceName"] = os.path.basename(cd) or cd
                        out[raw] = item
        except Exception as e:
            _log("file badges failed: %s" % e)
        return {"ok": True, "items": out, "activeModelId": active_id}

    def cached_analysis(self, directory: Any, include_subdirs: bool = True) -> Dict[str, Any]:
        """读取某目录的分析结果；优先当前模型，没有则回退到该目录最近一次历史结果并标记 stale。

        始终结合当前目录的实际音频文件返回：未分析过/新增的曲目统一放入 uncertain 并标记
        pending=True，counts.pending 给出待分析数量；没有任何缓存时 hit=False 但仍返回
        state（全部为待分析的不确定项），供文件管理直接切换分析视图。
        父级目录以「含子目录」范围分析过（或正在分析）时，子文件夹继承落在本目录内的结果。
        """
        p = _norm_local_dir(directory)
        if not p or not os.path.isdir(p) or not _allowed_local_path(p):
            return {"ok": True, "hit": False}
        include = bool(include_subdirs)
        try:
            files = self._collect_folder(p, include)
        except Exception:
            files = []
        active = self.active_model()
        active_id = int(active["id"]) if active else 0
        key = _analysis_cache_key(local_uri(p), include, active_id) if active_id else ""
        job_info = self._folder_job_info(p, include)

        def _attach_job(st: Dict[str, Any], partial: bool = False) -> Dict[str, Any]:
            st.update(job_info)
            aj = st.get("activeJob") or {}
            running = bool(aj and aj.get("running"))
            st["partial"] = bool(partial or st.get("partial"))
            if running:
                st["canResume"] = False
                st["stopping"] = bool(aj.get("stopping"))
            else:
                st["canResume"] = bool(job_info.get("canResume") or st.get("partial"))
                st["stopping"] = False
            if aj and aj.get("status") == "stopped":
                st["status"] = "stopped"
                st["partial"] = True
                st["canResume"] = True
            return st

        try:
            with _conn() as c:
                # 候选：本目录自己的分析缓存 + 祖先目录「含子目录」分析缓存。
                # 统一排序：当前模型优先 → 自己的缓存优先 → 范围匹配优先 / 层级最近的父目录 → 更新时间新
                cands: List[Tuple[Tuple[int, int, int, int, float], Any, str]] = []
                orows = c.execute(
                    "SELECT dir,result,updated_at,model_id,include_subdirs FROM analysis_cache WHERE dir=?",
                    (p,)).fetchall()
                for r in orows:
                    mid_i = int(r["model_id"] or 0)
                    fresh = bool(active_id and mid_i == active_id)
                    inc_i = bool(r["include_subdirs"])
                    k = (0 if fresh else 1, 0, 0 if inc_i == include else 1, 0,
                         -float(r["updated_at"] or 0))
                    cands.append((k, r, ""))
                arows = c.execute(
                    "SELECT dir,result,updated_at,model_id FROM analysis_cache WHERE include_subdirs=1").fetchall()
                for r in arows:
                    ad = _norm_local_dir(r["dir"])
                    if not ad or ad == p or not _under(p, ad):
                        continue
                    mid_i = int(r["model_id"] or 0)
                    fresh = bool(active_id and mid_i == active_id)
                    k = (0 if fresh else 1, 1, 0, -len(ad), -float(r["updated_at"] or 0))
                    cands.append((k, r, ad))
                row = None
                anc_dir = ""
                if cands:
                    cands.sort(key=lambda x: x[0])
                    _, row, anc_dir = cands[0]
            if not row:
                # 还没有任何缓存：若父级目录正在（或已暂停）分析，则按当前目录范围展示这次运行的进度
                aj = job_info.get("activeJob") or {}
                if aj.get("inherited") and aj.get("job"):
                    st = self.analysis_state(str(aj.get("job")), scope_dir=p)
                    if st.get("ok"):
                        st["cached"] = False
                        st["stale"] = False
                        st["updatedAt"] = 0
                        cts0 = st.get("counts") if isinstance(st.get("counts"), dict) else {}
                        st["hasResult"] = bool(int(cts0.get("analyzed") or 0))
                        if not st.get("inheritedFrom"):
                            st["inheritedFrom"] = aj.get("sourceDir") or ""
                            st["inheritedName"] = aj.get("sourceName") or ""
                        return {"ok": True, "hit": False, "state": _attach_job(st)}
                st = self._pending_analysis_state(p, include, files)
                return {"ok": True, "hit": False, "state": _attach_job(st)}
            data = json.loads(row["result"] or "{}")
            if not isinstance(data, dict):
                st = self._pending_analysis_state(p, include, files)
                return {"ok": True, "hit": False, "state": _attach_job(st)}
            mid = int(row["model_id"] or 0)
            partial = bool(data.get("partial"))
            data = self._merge_pending_analysis(data, files)
            # 旧缓存里可能没有风格标签/分类，按已保存的 embedding + 语义缓存自动补齐
            data = self._finalize_payload_rows(data, active)
            data = self._reconcile_votes_payload(data)
            vsig_cached = str(data.get("votingSignature") or "")
            stale = bool(data.get("voteRefreshNeeded")) or (
                vsig_cached != self._voting_signature()
                if vsig_cached else bool(not active_id or mid != active_id)
            )
            data["ok"] = True
            data["cached"] = True
            data["stale"] = stale
            data["cachedModelId"] = mid
            data["running"] = False
            data["status"] = "stopped" if partial else "done"
            data["partial"] = partial
            data["updatedAt"] = row["updated_at"]
            if anc_dir:
                data["includeSubdirs"] = include
                data["dir"] = local_uri(p)
                data["inheritedFrom"] = local_uri(anc_dir)
                data["inheritedName"] = os.path.basename(anc_dir) or anc_dir
            data = _attach_job(data, partial=partial)
            return {"ok": True, "hit": True, "state": data}
        except Exception as e:
            _log("cached analysis read failed: %s" % e)
            st = self._pending_analysis_state(p, include, files)
            try:
                st = _attach_job(st)
            except Exception:
                pass
            return {"ok": True, "hit": False, "state": st}

def _analysis_cache_key(directory: str, include_subdirs: bool, model_id: int) -> str:
    return hashlib.sha1((
        str(directory or "") + "|" + ("1" if include_subdirs else "0") + "|" + str(int(model_id or 0))
    ).encode("utf-8")).hexdigest()


def _natural_key(s: str):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", str(s or ""))]


def read_battery_state(override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """读取一次电池状态。只在每 5 分钟的调度判断（或用户手动点“立即检查”）调用。

    优先 Android 原生 BatteryManager（sticky broadcast，读取零功耗），
    其次 Linux sysfs；PC/测试环境没有电池时按“接通电源、100%”处理。
    返回 {"charging": bool, "percent": float, "source": str}。
    """
    if isinstance(override, dict) and ("charging" in override or "percent" in override):
        try:
            pct = float(override.get("percent", 100.0))
        except Exception:
            pct = 100.0
        return {"charging": bool(override.get("charging")), "percent": max(0.0, min(100.0, pct)),
                "source": "manual"}
    try:
        fn = getattr(__import__("backend.native_bridge", fromlist=["battery_status"]), "battery_status", None)
        if fn is not None:
            got = fn()
            if isinstance(got, dict) and got.get("ok", True) and got.get("percent") is not None:
                return {"charging": bool(got.get("charging")), "percent": max(0.0, min(100.0, float(got.get("percent")))),
                        "source": "android"}
    except Exception:
        pass
    base = "/sys/class/power_supply"
    found = False
    charging = False
    percent: Optional[float] = None
    try:
        names = os.listdir(base)
    except Exception:
        names = []
    for name in names:
        d = os.path.join(base, name)
        try:
            with open(os.path.join(d, "type"), "r", encoding="utf-8") as f:
                if f.read().strip().lower() != "battery":
                    continue
            found = True
            try:
                with open(os.path.join(d, "status"), "r", encoding="utf-8") as f:
                    st = f.read().strip().lower()
                if st in ("charging", "full"):
                    charging = True
            except Exception:
                pass
            if percent is None:
                try:
                    with open(os.path.join(d, "capacity"), "r", encoding="utf-8") as f:
                        percent = max(0.0, min(100.0, float(f.read().strip())))
                except Exception:
                    pass
        except Exception:
            continue
    if found:
        return {"charging": bool(charging), "percent": 100.0 if percent is None else float(percent),
                "source": "sysfs"}
    return {"charging": True, "percent": 100.0, "source": "default"}


def is_charging() -> bool:
    """兼容旧调用：单次读取是否在充电。新代码不要在高频接口里调用。"""
    return bool(read_battery_state().get("charging"))

preference = PreferenceStore()