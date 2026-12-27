# -*- coding: utf-8 -*-
"""本地预训练音乐语义分析（YAMNet TFLite，离线运行）。

用途：
- 把音频转换成 521 个 AudioSet 声音/乐器/人声/曲风/情绪类别概率；
- 汇总为固定顺序的音乐概念向量（弦乐、钢琴、铜管、说唱人声、管弦、电子等），
  供本地个人喜好模型 v4 做偏好训练与可解释概念瓶颈报告；
- Android 端由原生 Java TFLite 推理；开发/云端测试环境可用 ai_edge_litert 做同模型推理。

模型与标签：
- YAMNet (MobileNetV1, AudioSet 521 classes), TensorFlow 官方 TFLite 版本；
- 模型文件随 APK assets 打包（约 4MB），标签表 backend/data/yamnet_class_map.csv。
"""
import array
import csv
import json
import logging
import math
import os
import subprocess
import tempfile
import threading
import time
import wave
from typing import Any, Dict, List, Optional, Tuple

from . import ffbin

logger = logging.getLogger("ac2.semantic")

SEMANTIC_MODEL = "yamnet"
SEMANTIC_VERSION = "yamnet-tflite-1"
SEMANTIC_LICENSE = "YAMNet Apache-2.0; AudioSet ontology/class map attribution (Google AudioSet)"
TAG_COUNT = 521
SAMPLE_RATE = 16000
FRAME_SAMPLES = 15600  # 0.975s @ 16kHz
MAX_FRAMES = 120       # 最多约 117 秒语义帧，覆盖全曲高密度抽样窗口
# AudioSet 是层级本体：Music / Musical instrument 等父级泛标签会吸收大部分原始概率
# （Music 常达 0.6~0.9），具体乐器/曲风只有 0.01~0.05。这些泛标签不参与音乐语义判断，
# 诊断高分标签时需要剔除；概念特征按 Music 主类概率归一化后再送入模型，避免泛标签
# 占满概率质量、把具体概念压到近乎没有贡献。
GENERIC_TAGS = ("Music", "Musical instrument", "Silence", "Sound effect",
                "Background music", "Theme music")
MUSIC_PROB_FLOOR = 0.15
# 概念特征（已按 Music 主类占比归一化）仍然偏低，模型输入侧统一放大 4 倍（上限 1），
# 报告和诊断展示相对占比与原始概率。
MODEL_CONCEPT_SCALE = 4.0

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_MODEL_CANDIDATES = [
    os.environ.get("AC2_YAMNET_MODEL", ""),
    os.path.join(_ROOT, "packaging", "android", "app", "src", "main", "assets", "yamnet.tflite"),
    os.path.join(_ROOT, "assets", "yamnet.tflite"),
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "yamnet.tflite"),
]
_LABELS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "yamnet_class_map.csv")

_LABELS: Optional[List[str]] = None
_LABEL_INDEX: Optional[Dict[str, int]] = None
_CONCEPT_CACHE: Optional[List[Dict[str, Any]]] = None
_LOCAL_INTERP = None
_LOCAL_LOCK = threading.RLock()

# 固定顺序的音乐概念：报告与模型 skip/概念瓶颈依赖此顺序，不能随意改动；
# 若新增/修改概念，应同步提升 SEMANTIC_VERSION 或增加映射版本。
CONCEPTS: List[Dict[str, Any]] = [
    {"key": "strings", "label": "弦乐群/弓弦", "group": "乐器",
     "tags": ["String section", "Bowed string instrument", "Violin, fiddle", "Cello", "Double bass"]},
    {"key": "piano", "label": "钢琴", "group": "乐器",
     "tags": ["Piano", "Electric piano"]},
    {"key": "guitar", "label": "吉他", "group": "乐器",
     "tags": ["Guitar", "Acoustic guitar", "Electric guitar", "Steel guitar, slide guitar"]},
    {"key": "bass_guitar", "label": "贝斯/低音弦乐", "group": "乐器",
     "tags": ["Bass guitar", "Double bass"]},
    {"key": "brass", "label": "铜管/萨克斯", "group": "乐器",
     "tags": ["Brass instrument", "Trumpet", "Trombone", "French horn", "Saxophone"]},
    {"key": "woodwind", "label": "木管/吹奏", "group": "乐器",
     "tags": ["Wind instrument, woodwind instrument", "Flute", "Clarinet", "Harmonica"]},
    {"key": "orchestra", "label": "管弦/古典配乐", "group": "风格",
     "tags": ["Orchestra", "Classical music", "Soundtrack music", "Opera"]},
    {"key": "drums", "label": "鼓组/打击乐", "group": "乐器",
     "tags": ["Drum kit", "Drum", "Snare drum", "Bass drum", "Hi-hat", "Cymbal", "Percussion",
              "Mallet percussion", "Tambourine", "Drum machine"]},
    {"key": "synth", "label": "合成器/电子音色", "group": "乐器",
     "tags": ["Synthesizer", "Electronic organ", "Hammond organ"]},
    {"key": "organ", "label": "管风琴/风琴", "group": "乐器",
     "tags": ["Organ", "Electronic organ", "Hammond organ"]},
    {"key": "singing", "label": "人声演唱", "group": "人声",
     "tags": ["Singing", "Choir", "Vocal music", "Child singing", "Synthetic singing"]},
    {"key": "choir", "label": "合唱/人声群", "group": "人声",
     "tags": ["Choir", "Vocal music"]},
    {"key": "rapping", "label": "说唱/嘻哈人声", "group": "人声",
     "tags": ["Rapping", "Hip hop music"]},
    {"key": "speech", "label": "口语念白/说话", "group": "人声",
     "tags": ["Speech", "Narration, monologue", "Conversation", "Hubbub, speech noise, speech babble",
              "Child speech, kid speaking"]},
    {"key": "classical", "label": "古典", "group": "风格",
     "tags": ["Classical music", "Opera"]},
    {"key": "jazz_blues", "label": "爵士/蓝调/R&B", "group": "风格",
     "tags": ["Jazz", "Blues", "Rhythm and blues", "Soul music", "Funk", "Swing music"]},
    {"key": "rock_metal", "label": "摇滚/金属", "group": "风格",
     "tags": ["Rock music", "Heavy metal", "Punk rock", "Progressive rock", "Grunge", "Rock and roll",
              "Psychedelic rock"]},
    {"key": "pop", "label": "流行", "group": "风格",
     "tags": ["Pop music", "Dance music"]},
    {"key": "electronic", "label": "电子/舞曲", "group": "风格",
     "tags": ["Electronic music", "Electronica", "Electronic dance music", "Techno", "House music",
              "Dubstep", "Drum and bass"]},
    {"key": "ambient", "label": "氛围/环境", "group": "风格",
     "tags": ["Ambient music", "New-age music"]},
    {"key": "folk_country", "label": "民谣/乡村", "group": "风格",
     "tags": ["Folk music", "Country"]},
    {"key": "latin_reggae", "label": "拉丁/雷鬼", "group": "风格",
     "tags": ["Music of Latin America", "Reggae"]},
    {"key": "percussive", "label": "强节奏打击感", "group": "节奏",
     "tags": ["Drum kit", "Drum machine", "Percussion", "Snare drum", "Bass drum", "Hi-hat"]},
]


def load_labels() -> List[str]:
    global _LABELS, _LABEL_INDEX
    if _LABELS is not None:
        return _LABELS
    labels: List[str] = []
    try:
        from .yamnet_labels import LABELS as _PY_LABELS  # type: ignore
        labels = list(_PY_LABELS)
    except Exception:
        try:
            with open(_LABELS_PATH, "r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    labels.append((row.get("display_name") or "").strip())
        except Exception as e:
            logger.warning("load yamnet labels failed: %s", e)
    if len(labels) < TAG_COUNT:
        labels = labels + [""] * (TAG_COUNT - len(labels))
    _LABELS = labels[:TAG_COUNT]
    _LABEL_INDEX = {name: i for i, name in enumerate(_LABELS) if name}
    return _LABELS


def label_index(name: str) -> int:
    load_labels()
    return int((_LABEL_INDEX or {}).get(name, -1))


def _concept_defs() -> List[Dict[str, Any]]:
    global _CONCEPT_CACHE
    if _CONCEPT_CACHE is not None:
        return _CONCEPT_CACHE
    out = []
    for c in CONCEPTS:
        idxs = [label_index(t) for t in c.get("tags") or []]
        idxs = [i for i in idxs if i >= 0]
        out.append({"key": c["key"], "label": c["label"], "group": c.get("group", ""),
                    "idx": idxs})
    _CONCEPT_CACHE = out
    return out


def concept_dim() -> int:
    return len(CONCEPTS)


def concept_keys() -> List[str]:
    return [c["key"] for c in CONCEPTS]


def concept_labels() -> List[str]:
    return [c["label"] for c in CONCEPTS]


def _find_model() -> str:
    for p in _MODEL_CANDIDATES:
        if p and os.path.isfile(p) and os.path.getsize(p) > 100000:
            return p
    return ""


def _has_local_runtime() -> bool:
    try:
        import importlib.util
        return (importlib.util.find_spec("ai_edge_litert") is not None or
                importlib.util.find_spec("tflite_runtime") is not None) and bool(_find_model())
    except Exception:
        return False


def available() -> bool:
    """语义分析是否可用：Android 原生 TFLite 或开发环境 LiteRT。"""
    try:
        from . import native_bridge
        if native_bridge.semantic_available():
            return True
    except Exception:
        pass
    return _has_local_runtime()


def info() -> Dict[str, Any]:
    return {
        "model": SEMANTIC_MODEL,
        "version": SEMANTIC_VERSION,
        "license": SEMANTIC_LICENSE,
        "available": available(),
        "tagCount": TAG_COUNT,
        "conceptCount": concept_dim(),
        "conceptLabels": concept_labels(),
    }


def _empty_profile() -> Dict[str, Any]:
    scores = [0.0] * TAG_COUNT
    return {
        "model": SEMANTIC_MODEL, "version": SEMANTIC_VERSION,
        "frames": 0, "windows": 0, "sampleRate": SAMPLE_RATE,
        "scores": scores, "max_scores": scores[:],
        "concepts": {c["key"]: 0.0 for c in CONCEPTS},
        "mode": "empty",
    }


def _scores_to_concepts(scores: List[float], max_scores: Optional[List[float]] = None) -> Dict[str, float]:
    out: Dict[str, float] = {}
    use = scores or []
    for c in _concept_defs():
        vals = [float(use[i]) for i in c["idx"] if i < len(use)]
        if not vals:
            out[c["key"]] = 0.0
            continue
        # 乐器/人声概念取组内最大值：只要该家族任一子类明显，就认为存在该音色；
        # 对风格组同样使用组内强信号，避免多个细分类平均后被稀释。
        v = max(vals)
        out[c["key"]] = round(max(0.0, min(1.0, v)), 5)
    return out


def generic_tag_indexes() -> List[int]:
    load_labels()
    idx_map = _LABEL_INDEX or {}
    return [int(idx_map[name]) for name in GENERIC_TAGS if name in idx_map]


def music_probability(profile: Optional[Dict[str, Any]]) -> float:
    """曲目的 AudioSet Music 主类平均概率（用于概念占比归一化/诊断）。"""
    if not profile:
        return 0.0
    scores = profile.get("scores") or []
    i = label_index("Music")
    if i < 0 or i >= len(scores):
        return 0.0
    try:
        return max(0.0, min(1.0, float(scores[i] or 0.0)))
    except Exception:
        return 0.0


def concepts_from_profile(profile: Optional[Dict[str, Any]],
                          relative: bool = False) -> List[float]:
    """返回 23 维音乐概念。

    relative=False：原始 YAMNet 概念概率（诊断/原始记录）；
    relative=True：按 Music 主类概率归一化后的占比（v4.2 模型输入与报告使用），
    这样具体乐器/曲风不再被 Music 等父级泛标签挤压。
    """
    if not profile:
        return [0.0] * concept_dim()
    stored = profile.get("concepts")
    if isinstance(stored, dict):
        raw = [float(stored.get(c["key"], 0.0) or 0.0) for c in CONCEPTS]
    else:
        raw = [float(_scores_to_concepts(profile.get("scores") or []).get(c["key"], 0.0))
               for c in CONCEPTS]
    if not relative:
        return raw
    denom = max(MUSIC_PROB_FLOOR, music_probability(profile))
    return [max(0.0, min(1.0, float(v) / denom)) for v in raw]


def model_concepts_from_profile(profile: Optional[Dict[str, Any]]) -> List[float]:
    """送进个性化网络的语义概念：Music 主类占比归一化后放大到可用范围。"""
    rel = concepts_from_profile(profile, relative=True)
    return [max(0.0, min(1.0, float(v) * MODEL_CONCEPT_SCALE)) for v in rel]


def top_concepts(profile: Optional[Dict[str, Any]], k: int = 5) -> List[Dict[str, Any]]:
    if not profile:
        return []
    c = concepts_from_profile(profile)
    rows = [{"key": CONCEPTS[i]["key"], "label": CONCEPTS[i]["label"], "score": c[i]}
            for i in range(min(len(c), len(CONCEPTS)))]
    rows.sort(key=lambda x: x["score"], reverse=True)
    return rows[:max(0, int(k))]


def top_tags(profile: Optional[Dict[str, Any]], k: int = 8,
             exclude_generic: bool = True) -> List[Dict[str, Any]]:
    if not profile:
        return []
    scores = profile.get("scores") or []
    labels = load_labels()
    generic = set(generic_tag_indexes()) if exclude_generic else set()
    rows = []
    for i, v in enumerate(scores[:TAG_COUNT]):
        if i in generic:
            continue
        if i < len(labels) and labels[i]:
            rows.append({"label": labels[i], "score": float(v or 0.0)})
    rows.sort(key=lambda x: x["score"], reverse=True)
    return rows[:max(0, int(k))]


def _write_sampled_wav(src_path: str, wav_path: str) -> Tuple[int, int]:
    """按偏好系统的全曲抽样窗口解码 16kHz 单声道 WAV（供 YAMNet 推理）。"""
    # 延迟导入避免模块循环：preference.py 顶层会 import 本模块。
    from .preference import _audio_duration_sec, _sample_windows, _read_wav_pcm_windows
    dur = _audio_duration_sec(src_path)
    windows = _sample_windows(dur) if dur > 0 else [(0.0, 24.0)]
    if not windows:
        windows = [(0.0, 24.0)]
    if not ffbin.available():
        raise RuntimeError("ffmpeg 不可用，无法解码语义分析音频")
    cmd = ffbin.cmd("-v", "error", "-nostdin", "-i", src_path, "-vn",
                    "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "wav", "-")
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=120, env=ffbin.ENV)
    pcm = _read_wav_pcm_windows(p.stdout or b"", windows, out_rate=SAMPLE_RATE)
    if len(pcm) == 0:
        raise RuntimeError("语义分析解码为空")
    # 控制语义帧数，最多约 117 秒；正常全曲预算本来就约 96 秒。
    max_samples = FRAME_SAMPLES * MAX_FRAMES
    if len(pcm) > max_samples:
        pcm = pcm[:max_samples]
    with wave.open(wav_path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        if isinstance(pcm, array.array):
            w.writeframes(pcm.tobytes())
        else:
            w.writeframes(array.array("h", pcm).tobytes())
    return len(pcm), len(windows)


def _local_interpreter():
    global _LOCAL_INTERP
    if _LOCAL_INTERP is not None:
        return _LOCAL_INTERP
    model = _find_model()
    if not model:
        raise RuntimeError("YAMNet 模型文件不存在")
    Interpreter = None
    try:
        from ai_edge_litert.interpreter import Interpreter as _I  # type: ignore
        Interpreter = _I
    except Exception:
        try:
            from tflite_runtime.interpreter import Interpreter as _I  # type: ignore
            Interpreter = _I
        except Exception:
            raise RuntimeError("没有可用的 TFLite Python 运行时（开发环境可安装 ai-edge-litert）")
    interp = Interpreter(model_path=model, num_threads=2)
    interp.allocate_tensors()
    _LOCAL_INTERP = interp
    return interp


def _local_analyze_wav(wav_path: str) -> Dict[str, Any]:
    import numpy as np  # 仅开发/云端测试的 Python fallback 使用；APK 内走 Java TFLite
    with _LOCAL_LOCK:
        interp = _local_interpreter()
        inp = interp.get_input_details()[0]
        out = interp.get_output_details()[0]
        with wave.open(wav_path, "rb") as w:
            nch = w.getnchannels()
            sw = w.getsampwidth()
            sr = w.getframerate()
            raw = w.readframes(w.getnframes())
        if sw != 2 or nch != 1 or sr != SAMPLE_RATE:
            raise RuntimeError("语义分析 WAV 格式不支持")
        pcm = array.array("h")
        pcm.frombytes(raw[: len(raw) - (len(raw) % 2)])
        n = len(pcm)
        frames = max(1, int(math.ceil(n / float(FRAME_SAMPLES))))
        sum_s = np.zeros((TAG_COUNT,), dtype=np.float64)
        max_s = np.zeros((TAG_COUNT,), dtype=np.float32)
        actual = 0
        for fi in range(frames):
            a = fi * FRAME_SAMPLES
            b = min(n, a + FRAME_SAMPLES)
            chunk = np.zeros((FRAME_SAMPLES,), dtype=np.float32)
            if b > a:
                chunk[: b - a] = np.asarray(pcm[a:b], dtype=np.float32) / 32768.0
            interp.set_tensor(inp["index"], chunk.reshape(inp["shape"]))
            interp.invoke()
            res = interp.get_tensor(out["index"]).reshape(-1).astype(np.float32)
            if res.size != TAG_COUNT:
                raise RuntimeError("YAMNet 输出维度异常: %d" % res.size)
            sum_s += res.astype(np.float64)
            max_s = np.maximum(max_s, res)
            actual += 1
        mean_s = (sum_s / max(1, actual)).astype(np.float32)
        return {
            "ok": True, "frames": actual,
            "scores": [round(float(x), 5) for x in mean_s.tolist()],
            "max_scores": [round(float(x), 5) for x in max_s.tolist()],
        }


def _native_analyze_wav(wav_path: str, out_path: str) -> Dict[str, Any]:
    from . import native_bridge
    res = native_bridge.semantic_analyze_wav(wav_path, out_path)
    if not isinstance(res, dict) or not res.get("ok"):
        raise RuntimeError("原生 YAMNet 推理失败: %s" % (res,))
    if os.path.isfile(out_path):
        with open(out_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = res
    if not data.get("scores") or len(data.get("scores") or []) != TAG_COUNT:
        raise RuntimeError("YAMNet 输出 scores 不完整")
    return data


def analyze_file(path: str) -> Optional[Dict[str, Any]]:
    """分析单个音频文件，返回可直接 JSON 持久化的语义画像。"""
    if not path or not os.path.isfile(path):
        return None
    if not available():
        return None
    tmp_dir = tempfile.mkdtemp(prefix="ac2_sem_")
    wav_path = os.path.join(tmp_dir, "in16k.wav")
    out_path = os.path.join(tmp_dir, "out.json")
    try:
        samples, windows = _write_sampled_wav(path, wav_path)
        mode = "local"
        try:
            from . import native_bridge
            if native_bridge.semantic_available():
                data = _native_analyze_wav(wav_path, out_path)
                mode = "native"
            else:
                data = _local_analyze_wav(wav_path)
        except Exception as e:
            if mode == "native":
                # 原生不可用时若开发环境有 LiteRT，可回退；APK 不会走到 Python LiteRT
                if _has_local_runtime():
                    data = _local_analyze_wav(wav_path)
                    mode = "local"
                else:
                    raise
            else:
                raise
        scores = [round(float(x or 0.0), 5) for x in (data.get("scores") or [])[:TAG_COUNT]]
        max_scores = [round(float(x or 0.0), 5) for x in (data.get("max_scores") or scores)[:TAG_COUNT]]
        if len(scores) < TAG_COUNT:
            scores.extend([0.0] * (TAG_COUNT - len(scores)))
        if len(max_scores) < TAG_COUNT:
            max_scores.extend([0.0] * (TAG_COUNT - len(max_scores)))
        concepts = _scores_to_concepts(scores, max_scores)
        return {
            "model": SEMANTIC_MODEL, "version": SEMANTIC_VERSION,
            "frames": int(data.get("frames") or 0), "windows": int(windows),
            "samples": int(samples), "sampleRate": SAMPLE_RATE,
            "scores": scores, "max_scores": max_scores, "concepts": concepts,
            "mode": mode,
        }
    except Exception as e:
        logger.warning("semantic analyze failed %s: %s", os.path.basename(path), e)
        return None
    finally:
        try:
            for p in (wav_path, out_path):
                if os.path.exists(p):
                    os.unlink(p)
            os.rmdir(tmp_dir)
        except Exception:
            pass
