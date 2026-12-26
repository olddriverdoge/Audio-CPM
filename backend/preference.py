# -*- coding: utf-8 -*-
"""本地个人喜好：显式反馈、永久封存、轻量神经网络训练、文件夹分析。

数据全部落在独立的 SQLite 数据库（ac2_preference.db），不与曲库 tracks 表
共享删除生命周期：
  - feedback_events : 只追加的显式评价事件（打星 / 不喜欢 / 清除）
  - dislike_archive : 点过“不喜欢”的记录永久封存，只增不删
  - embeddings      : 按曲目指纹保存音频表征，原文件删除后仍可用于训练
  - models          : 本地训练出的轻量网络与自然语言理解文本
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

PREF_DB_FILE = os.path.join(DATA_DIR, "ac2_preference.db")
ENCODER_VERSION = "local-acoustic-mlp-v1"
EMB_DIM = 24
HIDDEN_DIM = 10
MIN_TRAIN_SAMPLES = 2
MAX_ANALYZE_FILES = 3000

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
CREATE TABLE IF NOT EXISTS models (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version TEXT NOT NULL,
    encoder TEXT NOT NULL,
    weights TEXT NOT NULL,
    meta TEXT NOT NULL,
    summary_text TEXT NOT NULL DEFAULT '',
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


def _decode_pcm(path: str) -> Tuple[List[int], str]:
    try:
        if ffbin.available():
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
        pcm = _wav_pcm_python(path)
        if pcm:
            return pcm, "wave"
    return [], ""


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
    # 峰值曲线的过零/起伏次数近似节奏活跃度
    changes = sum(1 for i in range(1, n) if abs(peaks[i] - peaks[i - 1]) > 0.04)
    rhythm = max(0.0, min(1.0, changes / max(1, n * 0.35)))
    profile = {
        "energy": energy, "brightness": 0.5, "bass": 0.35, "mids": 0.35,
        "highs": 0.2, "rhythm": rhythm, "dynamics": dynamics,
        "flux": 0.0, "zcr": 0.0, "bands": [0.2] * 8,
    }
    return _encode_vector(_features_to_input(profile)), profile


def _features_to_input(p: Dict[str, Any]) -> List[float]:
    bands = list(p.get("bands") or [0.0] * 8)
    while len(bands) < 8:
        bands.append(0.0)
    return [
        float(p.get("energy", 0)), float(p.get("brightness", 0)),
        float(p.get("bass", 0)), float(p.get("mids", 0)),
        float(p.get("highs", 0)), float(p.get("rhythm", 0)),
        float(p.get("dynamics", 0)), float(p.get("flux", 0)),
        float(p.get("zcr", 0)),
    ] + [float(x) for x in bands[:8]]


_ENC_W: Optional[List[List[float]]] = None


def _enc_weights() -> List[List[float]]:
    global _ENC_W
    if _ENC_W is None:
        rng = random.Random(20261226)
        n_in = 17
        _ENC_W = [[rng.uniform(-0.42, 0.42) for _ in range(n_in)] for _ in range(EMB_DIM)]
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
    hop = 2048
    w = [0.5 - 0.5 * math.cos(2.0 * math.pi * i / (frame - 1)) for i in range(frame)]
    rms_list, centroid_list, zcr_list, flux_list = [], [], [], []
    band_acc = [0.0] * 8
    total_mag = 0.0
    prev_mag = [0.0] * (frame // 2)
    onsets = 0
    prev_energy = 0.0
    band_edges = [1, 8, 16, 32, 64, 96, 128, 192, 257]
    frames = 0
    for start in range(0, max(0, len(pcm) - frame), hop):
        seg = pcm[start:start + frame]
        if len(seg) < frame:
            break
        re = [0.0] * frame
        im = [0.0] * frame
        e = 0.0
        zc = 0
        prev_s = seg[0]
        for i, s in enumerate(seg):
            v = s / 32768.0
            re[i] = v * w[i]
            e += v * v
            if (s >= 0) != (prev_s >= 0):
                zc += 1
            prev_s = s
        rms = math.sqrt(e / frame)
        if frames and rms > prev_energy * 1.28 + 0.008:
            onsets += 1
        prev_energy = rms
        _fft(re, im)
        mags = []
        num = 0.0
        den = 0.0
        flux = 0.0
        for k in range(1, frame // 2):
            m = math.sqrt(re[k] * re[k] + im[k] * im[k])
            mags.append(m)
            num += k * m
            den += m
            flux += abs(m - prev_mag[k - 1])
            for bi in range(8):
                if band_edges[bi] <= k < band_edges[bi + 1]:
                    band_acc[bi] += m * m
                    break
        total_mag += sum(mags)
        prev_mag = mags
        centroid = (num / den) * (sr / frame) if den > 1e-9 else 0.0
        rms_list.append(rms)
        centroid_list.append(centroid)
        zcr_list.append(zc / frame)
        flux_list.append(flux / (sum(mags) + 1e-6))
        frames += 1
    if frames == 0:
        fb = _fallback_embedding(path)
        if fb is not None:
            return fb
        raise RuntimeError("音频时长过短")
    def mean(xs):
        return sum(xs) / len(xs) if xs else 0.0
    mean_rms = mean(rms_list)
    ordered = sorted(rms_list)
    p20 = ordered[int(len(ordered) * 0.2)]
    p90 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))]
    energy = max(0.0, min(1.0, mean_rms / 0.24))
    dynamics = max(0.0, min(1.0, (p90 - p20) / 0.22))
    brightness = max(0.0, min(1.0, mean(centroid_list) / 3000.0))
    total_band = sum(band_acc) or 1.0
    bands = [max(0.0, min(1.0, x / total_band)) for x in band_acc]
    bass = max(0.0, min(1.0, bands[0] + bands[1] + bands[2]))
    mids = max(0.0, min(1.0, bands[3] + bands[4] + bands[5]))
    highs = max(0.0, min(1.0, bands[6] + bands[7]))
    rhythm = max(0.0, min(1.0, onsets / max(1.0, frames * 0.55)))
    profile = {
        "energy": round(energy, 5), "brightness": round(brightness, 5),
        "bass": round(bass, 5), "mids": round(mids, 5), "highs": round(highs, 5),
        "rhythm": round(rhythm, 5), "dynamics": round(dynamics, 5),
        "flux": round(mean(flux_list), 5), "zcr": round(mean(zcr_list), 5),
        "bands": [round(x, 5) for x in bands],
        "mode": mode,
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


def _init_weights(seed: int) -> Dict[str, Any]:
    rng = random.Random(seed)
    scale1 = math.sqrt(2.0 / (EMB_DIM + HIDDEN_DIM))
    return {
        "n_in": EMB_DIM, "n_hidden": HIDDEN_DIM,
        "W1": [[rng.uniform(-scale1, scale1) for _ in range(EMB_DIM)] for _ in range(HIDDEN_DIM)],
        "b1": [0.0] * HIDDEN_DIM,
        "W2": [[rng.uniform(-0.25, 0.25) for _ in range(HIDDEN_DIM)] for _ in range(2)],
        "b2": [0.0, 0.0],
    }


def _forward(weights: Dict[str, Any], x: List[float]) -> Tuple[List[float], List[float]]:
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
    return h, z


def _predict(weights: Dict[str, Any], x: List[float]) -> Tuple[float, float]:
    _, z = _forward(weights, x)
    return _sigmoid(z[0]), _sigmoid(z[1])


def _train_weights(samples: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    pos = [s for s in samples if s["kind"] == "like"]
    neg = [s for s in samples if s["kind"] == "dislike"]
    weights = _init_weights(12345)
    W1, b1, W2, b2 = weights["W1"], weights["b1"], weights["W2"], weights["b2"]
    n_pos, n_neg = len(pos), len(neg)
    n_total = max(1, n_pos + n_neg)
    w_pos = min(2.0, max(0.5, math.sqrt(n_total / (2.0 * max(1, n_pos))))) if n_pos else 0.0
    w_neg = min(2.0, max(0.5, math.sqrt(n_total / (2.0 * max(1, n_neg))))) if n_neg else 0.0
    epochs = 150 if n_total <= 200 else (110 if n_total <= 800 else 75)
    lr0 = 0.08
    for epoch in range(epochs):
        lr = lr0 / (1.0 + epoch * 0.012)
        gW1 = [[0.0] * EMB_DIM for _ in range(HIDDEN_DIM)]
        gb1 = [0.0] * HIDDEN_DIM
        gW2 = [[0.0] * HIDDEN_DIM for _ in range(2)]
        gb2 = [0.0, 0.0]
        cache = []
        loss = 0.0
        for s in samples:
            h, z = _forward(weights, s["vec"])
            zl, zd = z[0], z[1]
            pl, pd = _sigmoid(zl), _sigmoid(zd)
            dzl = dzd = 0.0
            if s["kind"] == "dislike":
                wt = w_neg / max(1.0, n_neg)
                target_l, target_d = 0.0, 1.0
            else:
                wt = w_pos / max(1.0, n_pos)
                target_l = max(0.0, min(1.0, float(s.get("rating") or 3) / 5.0))
                target_d = 0.0
            dzl += wt * (pl - target_l) * 2.0
            dzd += wt * (pd - target_d) * 2.0
            loss += wt * ((pl - target_l) ** 2 + (pd - target_d) ** 2)
            cache.append([s, h, zl, dzl, dzd])
        # 成对排序：已喜欢应当排在不喜欢的之前。这里只对喜好输出加 margin 约束。
        if pos and neg:
            pair_grad = [0.0] * len(cache)
            for i, ci in enumerate(cache):
                if ci[0]["kind"] != "like":
                    continue
                for j, cj in enumerate(cache):
                    if cj[0]["kind"] != "dislike":
                        continue
                    viol = 0.75 - (ci[2] - cj[2])
                    if viol > 0:
                        g = 0.28 * viol / max(1, n_pos)
                        # dL/dz_pos = -g, dL/dz_neg = +g
                        pair_grad[i] -= g
                        pair_grad[j] += g
                        loss += 0.04 * viol * viol / max(1, n_pos)
            for idx in range(len(cache)):
                cache[idx][3] += pair_grad[idx]
        for s, h, zl, dzl, dzd in cache:
            dout = [dzl, dzd]
            for k in range(2):
                gb2[k] += dout[k]
                g = dout[k]
                for j in range(HIDDEN_DIM):
                    gW2[k][j] += g * h[j]
            dh = [0.0] * HIDDEN_DIM
            for j in range(HIDDEN_DIM):
                ssum = 0.0
                for k in range(2):
                    ssum += dout[k] * W2[k][j]
                dh[j] = ssum * (1.0 - h[j] * h[j])
            for j in range(HIDDEN_DIM):
                gb1[j] += dh[j]
                g = dh[j]
                x = s["vec"]
                row = gW1[j]
                for i in range(EMB_DIM):
                    row[i] += g * x[i]
        # 梯度下降：权重 -= lr * (loss_grad + L2)；bias 不做衰减
        for j in range(HIDDEN_DIM):
            for i in range(EMB_DIM):
                W1[j][i] -= lr * (gW1[j][i] + 1e-4 * W1[j][i])
            b1[j] -= lr * gb1[j]
        for k in range(2):
            for j in range(HIDDEN_DIM):
                W2[k][j] -= lr * (gW2[k][j] + 1e-4 * W2[k][j])
            b2[k] -= lr * gb2[k]
        if epoch > 25 and loss / max(1, n_total) < 2e-4:
            break
    meta = {
        "encoder": ENCODER_VERSION,
        "has_pos": bool(pos), "has_neg": bool(neg),
        "n_pos": n_pos, "n_neg": n_neg,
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

    # ---------- models ----------
    def active_model(self) -> Optional[Dict[str, Any]]:
        mid = self._meta_get("active_model_id", 0) or 0
        try:
            with _conn() as c:
                row = None
                if mid:
                    row = c.execute("SELECT * FROM models WHERE id=?", (int(mid),)).fetchone()
                if row is None:
                    row = c.execute("SELECT * FROM models ORDER BY id DESC LIMIT 1").fetchone()
                if row is None:
                    return None
                return {
                    "id": row["id"], "version": row["version"], "encoder": row["encoder"],
                    "weights": json.loads(row["weights"] or "{}"),
                    "meta": json.loads(row["meta"] or "{}"),
                    "summary": row["summary_text"] or "",
                    "createdAt": row["created_at"],
                }
        except Exception:
            return None

    # ---------- training ----------
    def start_training(self, force: bool = True, source: str = "manual") -> Dict[str, Any]:
        with self._lock:
            if self._train_state["running"]:
                return {"ok": True, "alreadyRunning": True, "state": self.training_state()}
            labels = self._active_label_rows()
            if len(labels) < MIN_TRAIN_SAMPLES:
                return {"ok": False, "error": "至少需要 2 首已打星或点过不喜欢的曲目才能训练"}
            self._train_state = {
                "running": True, "phase": "prepare", "message": "准备训练…",
                "done": 0, "total": len(labels), "error": "", "modelId": 0,
                "startedAt": time.time(), "finishedAt": 0,
            }
            th = threading.Thread(target=self._train_worker, args=(source,), daemon=True)
            self._train_thread = th
            th.start()
        return {"ok": True, "started": True, "state": self.training_state()}

    def _active_label_rows(self) -> List[Dict[str, Any]]:
        with _conn() as c:
            rows = self._latest_labels(c)
            return [{
                "fingerprint": r["fingerprint"], "kind": r["action"],
                "rating": int(r["rating"] or 0), "path": r["path"] or "",
                "title": r["title"] or "", "artist": r["artist"] or "",
                "album": r["album"] or "", "event_id": r["id"],
            } for r in rows]

    def _train_worker(self, source: str) -> None:
        started = time.time()
        try:
            labels = self._active_label_rows()
            samples: List[Dict[str, Any]] = []
            unavailable = 0
            # 不在整段特征提取期间持有写事务，避免阻塞用户正在进行的打星/不喜欢保存。
            for idx, lab in enumerate(labels):
                self._train_state.update({"phase": "embedding", "done": idx,
                                          "total": len(labels),
                                          "message": "分析音频特征 %d/%d" % (idx + 1, len(labels))})
                fp = lab["fingerprint"]
                with _conn() as c:
                    got = self._get_embedding(c, fp)
                if got is None:
                    p = _norm_local_file(lab["path"])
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
                samples.append(dict(lab, vec=vec, profile=prof))
            if len(samples) < MIN_TRAIN_SAMPLES:
                raise RuntimeError("可用于训练的音频不足（需要至少 2 首，且文件不能已被删除或无法解码）")
            self._train_state.update({"phase": "train", "message": "训练本地模型…",
                                      "done": len(labels), "total": len(labels)})
            weights, meta = _train_weights(samples)
            meta["unavailable"] = unavailable
            meta["source"] = source
            # 生成自然语言理解文本（只做推理 / 代表曲目归纳，不改网络头）
            summary = self._build_summary(weights, meta, samples)
            version = "pref-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(started))
            with _conn() as c:
                cur = c.execute(
                    "INSERT INTO models(version,encoder,weights,meta,summary_text,created_at) VALUES(?,?,?,?,?,?)",
                    (version, ENCODER_VERSION, json.dumps(weights, ensure_ascii=False),
                     json.dumps(meta, ensure_ascii=False), summary, started),
                )
                model_id = int(cur.lastrowid)
                c.execute("DELETE FROM analysis_cache")
            self._meta_set("active_model_id", model_id)
            self._meta_set("last_train_event_id", max([int(l["event_id"]) for l in labels] or [0]))
            self._meta_set("last_trained_at", started)
            self._train_state.update({
                "running": False, "phase": "done", "message": "训练完成",
                "done": len(samples), "total": len(labels), "error": "",
                "modelId": model_id, "finishedAt": time.time(),
            })
        except Exception as e:
            _log("train failed: %s" % e)
            self._train_state.update({
                "running": False, "phase": "error", "message": "",
                "error": str(e)[:240], "finishedAt": time.time(),
            })

    def training_state(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._train_state)

    def _build_summary(self, weights: Dict[str, Any], meta: Dict[str, Any],
                       samples: List[Dict[str, Any]]) -> str:
        pos = [s for s in samples if s["kind"] == "like"]
        neg = [s for s in samples if s["kind"] == "dislike"]
        n_pos, n_neg = len(pos), len(neg)
        lines = ["我目前对你的理解："]
        counts = []
        if n_pos:
            counts.append("%d 首喜欢" % n_pos)
        if n_neg:
            counts.append("%d 首不喜欢" % n_neg)
        if counts:
            lines.append("这次我学习了 " + "、".join(counts) + " 的曲目。")

        def title(s):
            return "《" + str(s.get("title") or os.path.basename(s.get("path") or "")) + "》"

        def mean_profile(items):
            keys = ("energy", "brightness", "bass", "mids", "highs", "rhythm", "dynamics")
            out = {}
            for k in keys:
                vals = [float((x.get("profile") or {}).get(k, 0.0)) for x in items]
                out[k] = sum(vals) / len(vals) if vals else 0.0
            return out

        def describe(p, other=None):
            labels = []
            def diff(key):
                return abs(p.get(key, 0.0) - other.get(key, 0.0)) if other else 0.0
            pairs = [
                ("energy", 0.10, "声音能量更足", "声音更安静、克制"),
                ("brightness", 0.07, "音色更明亮", "音色更偏暗"),
                ("bass", 0.10, "低频更突出", "低频更少"),
                ("rhythm", 0.10, "节奏更密集", "节奏更舒缓"),
                ("dynamics", 0.10, "强弱起伏更明显", "动态更平缓"),
                ("highs", 0.08, "高频细节更丰富", "高频细节更少"),
            ]
            for key, th, high, low in pairs:
                val = p.get(key, 0.0)
                if other is not None:
                    if diff(key) < th:
                        continue
                    labels.append(high if val > other.get(key, 0.0) else low)
                else:
                    if key == "energy":
                        if val > 0.50: labels.append(high)
                        elif val < 0.32: labels.append(low)
                    elif key == "brightness":
                        if val > 0.45: labels.append(high)
                        elif val < 0.28: labels.append(low)
                    elif key == "bass":
                        if val > 0.48: labels.append(high)
                    elif key == "rhythm":
                        if val > 0.36: labels.append(high)
                        elif val < 0.16: labels.append(low)
                    elif key == "dynamics" and val > 0.42:
                        labels.append(high)
            return labels[:3]

        pos_prof = mean_profile(pos) if pos else {}
        neg_prof = mean_profile(neg) if neg else {}
        if pos:
            scored = []
            for s in pos:
                pl, pd = _predict(weights, s["vec"])
                scored.append((int(s.get("rating") or 0), pl, s))
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            ex = [title(x[2]) for x in scored[:3]]
            traits = describe(pos_prof, neg_prof if neg else None)
            if traits:
                lines.append("你喜欢的曲目整体上" + "、".join(traits) + "，代表曲目有" + "、".join(ex) + "。")
            else:
                lines.append("从目前的音频特征看，你喜欢的曲目比较接近" + "、".join(ex) + "这一类声音。")
        if neg:
            scored = []
            for s in neg:
                pl, pd = _predict(weights, s["vec"])
                scored.append((pd, s))
            scored.sort(key=lambda x: x[0], reverse=True)
            ex = [title(x[1]) for x in scored[:3]]
            traits = describe(neg_prof, pos_prof if pos else None)
            if traits:
                lines.append("你明确不喜欢的曲目整体上" + "、".join(traits) + "，代表曲目有" + "、".join(ex) + "。")
            else:
                lines.append("你明确不喜欢的方向比较接近" + "、".join(ex) + "这一类声音。")
        if pos and neg:
            delta = sum(abs(pos_prof.get(k, 0) - neg_prof.get(k, 0))
                        for k in ("energy", "brightness", "bass", "mids", "highs", "rhythm", "dynamics"))
            if delta >= 0.42:
                lines.append("喜欢和不喜欢这两组曲目在声音特征上的区分比较明显。")
            else:
                lines.append("喜欢和不喜欢这两组曲目目前还有一些接近的地方，我会继续谨慎判断。")
        if not neg:
            lines.append("目前你还没有标记“不喜欢”的曲目，所以我现在只清楚你喜欢什么，还不了解你排斥什么。")
        elif n_neg < 4:
            lines.append("目前“不喜欢”的样本还比较少，这部分判断还不够稳定。")
        if not pos:
            lines.append("目前喜欢的样本还不多，我还不太了解你会被什么吸引。")
        if meta.get("unavailable"):
            lines.append("有 %d 条评价因为原文件已被删除且没有提前分析音频，暂时无法参与学习，但记录仍然保留。" % int(meta["unavailable"]))
        return "\n".join(lines)

    def rollback_model(self) -> Dict[str, Any]:
        """回滚到上一个模型版本（不删除较新的模型记录）。"""
        active = self.active_model()
        if not active:
            return {"ok": False, "error": "还没有可回滚的模型"}
        try:
            with _conn() as c:
                row = c.execute(
                    "SELECT id FROM models WHERE id<? ORDER BY id DESC LIMIT 1",
                    (int(active["id"]),),
                ).fetchone()
                if row is None:
                    return {"ok": False, "error": "没有更早的模型版本"}
                self._meta_set("active_model_id", int(row["id"]))
                c.execute("DELETE FROM analysis_cache")
        except Exception as e:
            return {"ok": False, "error": str(e)[:160]}
        return {"ok": True, "state": self.state()}

    # ---------- state ----------
    def state(self) -> Dict[str, Any]:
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
            active = self.active_model()
            last_train_event = int(self._meta_get("last_train_event_id", 0) or 0)
            new_since = sum(1 for l in labels if int(l["event_id"]) > last_train_event)
            model_count = int(c.execute("SELECT COUNT(*) FROM models").fetchone()[0])
        auto_enabled = bool(self._meta_get("auto_train", True))
        threshold = int(self._meta_get("auto_threshold", 8) or 8)
        charging = bool(is_charging())
        model = None
        if active:
            model = {
                "id": active["id"], "version": active["version"],
                "createdAt": active["createdAt"], "summary": active["summary"],
                "meta": active["meta"],
            }
        return {
            "ok": True,
            "model": model,
            "activeModelId": active["id"] if active else 0,
            "counts": {
                "liked": like_count, "disliked": dislike_count,
                "embedded": embedded, "pendingEmbedding": pending,
                "unavailable": unavailable, "archiveCount": archive_count,
                "newSinceTrain": new_since,
            },
            "labels": labels_by_path,
            "training": self.training_state(),
            "auto": {"enabled": auto_enabled, "charging": charging,
                     "threshold": threshold, "canAuto": bool(charging and auto_enabled)},
            "modelCount": model_count,
            "encoder": ENCODER_VERSION,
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

    def maybe_auto_train(self) -> None:
        try:
            if not bool(self._meta_get("auto_train", True)):
                return
            if not is_charging():
                return
            st = self.state()
            tr = st.get("training") or {}
            if tr.get("running"):
                return
            if int(st["counts"].get("newSinceTrain", 0)) < int((st.get("auto") or {}).get("threshold", 8)):
                return
            if int(st["counts"].get("liked", 0)) + int(st["counts"].get("disliked", 0)) < MIN_TRAIN_SAMPLES:
                return
            self.start_training(force=True, source="auto")
        except Exception:
            pass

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

    def start_folder_analysis(self, directory: Any, include_subdirs: bool = True) -> Dict[str, Any]:
        p = _norm_local_dir(directory)
        if not p or not os.path.isdir(p):
            return {"ok": False, "error": "目录不存在或不是本地目录"}
        if not _allowed_local_path(p):
            return {"ok": False, "error": "目录不在允许的本地范围内"}
        active = self.active_model()
        if not active:
            return {"ok": False, "error": "还没有训练好的本地模型，请先到「个人喜好」模块完成一次训练"}
        files = self._collect_folder(p, bool(include_subdirs))
        job_id = uuid.uuid4().hex[:16]
        job = {
            "job": job_id, "dir": local_uri(p), "includeSubdirs": bool(include_subdirs),
            "modelId": active["id"], "modelVersion": active["version"],
            "status": "running", "done": 0, "total": len(files), "current": "",
            "error": "", "startedAt": time.time(), "finishedAt": 0,
            "items": [], "errors": 0,
        }
        with self._lock:
            self._jobs[job_id] = job
            # 只保留最近 12 个任务，避免内存无限增长
            if len(self._jobs) > 12:
                for k in list(self._jobs.keys())[:-12]:
                    self._jobs.pop(k, None)
        th = threading.Thread(target=self._analysis_worker, args=(job, p, files, active), daemon=True)
        th.start()
        return {"ok": True, "job": job_id, "state": self.analysis_state(job_id)}

    def _analysis_worker(self, job: Dict[str, Any], directory: str,
                         files: List[str], model: Dict[str, Any]) -> None:
        weights, meta = model["weights"], model["meta"]
        has_pos, has_neg = bool(meta.get("has_pos")), bool(meta.get("has_neg"))
        conn = _conn()
        try:
            for idx, path in enumerate(files):
                job["done"] = idx
                job["current"] = os.path.basename(path)
                if not os.path.isfile(path):
                    job["errors"] += 1
                    continue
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
                            continue
                    vec, prof = got
                    lp, dp = _predict(weights, vec)
                    pred_rating = round(5.0 * lp, 2)
                    bucket = "uncertain"
                    if has_neg and dp >= 0.55 and (not has_pos or dp >= lp):
                        bucket = "disliked"
                    elif has_pos and lp >= 0.55 and (not has_neg or lp > dp):
                        bucket = "liked"
                    row = _track_snapshot(path)
                    row.update({
                        "fingerprint": fp,
                        "predictedRating": pred_rating,
                        "likeScore": round(lp * 100.0, 1),
                        "dislikeScore": round(dp * 100.0, 1),
                        "confidence": round(max(lp, dp) * 100.0, 1),
                        "bucket": bucket,
                    })
                    job["items"].append(row)
                except Exception as e:
                    job["errors"] += 1
                    _log("analysis item failed %s: %s" % (os.path.basename(path), e))
            job["done"] = len(files)
            job["status"] = "done"
            job["finishedAt"] = time.time()
            result = self._analysis_payload(job)
            key = hashlib.sha1((
                job["dir"] + "|" + ("1" if job["includeSubdirs"] else "0") + "|" + str(model["id"])
            ).encode("utf-8")).hexdigest()
            try:
                with _conn() as c:
                    c.execute(
                        "INSERT INTO analysis_cache(cache_key,dir,include_subdirs,model_id,result,updated_at) "
                        "VALUES(?,?,?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET "
                        "result=excluded.result, updated_at=excluded.updated_at",
                        (key, directory, 1 if job["includeSubdirs"] else 0, model["id"],
                         json.dumps(result, ensure_ascii=False), time.time()),
                    )
            except Exception:
                pass
        except Exception as e:
            job["status"] = "error"
            job["error"] = str(e)[:240]
            job["finishedAt"] = time.time()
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
        return {
            "ok": True, "job": job["job"], "status": job["status"],
            "running": job["status"] == "running",
            "dir": job["dir"], "includeSubdirs": job["includeSubdirs"],
            "modelVersion": job["modelVersion"], "modelId": job["modelId"],
            "done": job["done"], "total": job["total"], "current": job["current"],
            "error": job["error"], "errors": job["errors"],
            "liked": liked, "disliked": disliked, "uncertain": uncertain,
            "counts": {"liked": len(liked), "disliked": len(disliked),
                       "uncertain": len(uncertain), "total": job["total"]},
        }

    def analysis_state(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            return {"ok": False, "error": "分析任务不存在或已过期"}
        return self._analysis_payload(job)


def _natural_key(s: str):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", str(s or ""))]


def is_charging() -> bool:
    """读取 Android/Linux 电池状态；没有电池信息的环境按接通电源处理。"""
    base = "/sys/class/power_supply"
    try:
        names = os.listdir(base)
    except Exception:
        return True
    found = False
    for name in names:
        d = os.path.join(base, name)
        try:
            with open(os.path.join(d, "type"), "r", encoding="utf-8") as f:
                if f.read().strip().lower() != "battery":
                    continue
            with open(os.path.join(d, "status"), "r", encoding="utf-8") as f:
                st = f.read().strip().lower()
            found = True
            if st in ("charging", "full"):
                return True
            if st in ("discharging", "not charging"):
                return False
        except Exception:
            continue
    return True if not found else False


preference = PreferenceStore()