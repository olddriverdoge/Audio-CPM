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
SEMANTIC_VERSION = "yamnet-embed-tflite-2"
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



# ---------------------------------------------------------------------------
# 模型加载与推理（外置依赖包：YAMNet 完整三输出模型 + TFLite 运行时）
# ---------------------------------------------------------------------------

SEMANTIC_EMB_DIM = 1024
ENGINE_PKG_ID = 'yamnet'
MODEL_REL_PATH = 'yamnet.tflite'
SO_REL_PATH = 'libtflite.so'

_ENGINE = None
_ENGINE_KEY = ''
_LAST_ERROR = ''
_INFER_LOCK = threading.RLock()


def _find_model() -> str:
    """优先取依赖中心已安装模型，其次显式环境变量（开发覆盖），绝不在未安装时伪造可用。"""
    env_p = os.environ.get('AC2_YAMNET_MODEL') or ''
    if env_p and os.path.isfile(env_p) and os.path.getsize(env_p) > 100000:
        return env_p
    try:
        from . import deps
        p = deps.installed_file(ENGINE_PKG_ID, MODEL_REL_PATH)
        if p and os.path.isfile(p) and os.path.getsize(p) > 100000:
            return p
    except Exception:
        pass
    return ''


def _find_so() -> str:
    env_so = os.environ.get('AC2_TFLITE_SO') or ''
    if env_so and os.path.isfile(env_so):
        return env_so
    try:
        from . import deps
        p = deps.installed_file(ENGINE_PKG_ID, SO_REL_PATH)
        if p and os.path.isfile(p) and os.path.getsize(p) > 100000:
            return p
    except Exception:
        pass
    return ''


def last_error() -> str:
    return _LAST_ERROR


def _is_android() -> bool:
    return bool(os.environ.get('AC2_ANDROID') or os.environ.get('ANDROID_ARGUMENT'))


def _has_local_runtime() -> bool:
    if _is_android():
        return bool(_find_so())
    try:
        import importlib.util
        return (importlib.util.find_spec('ai_edge_litert') is not None or
                importlib.util.find_spec('tflite_runtime') is not None)
    except Exception:
        return False


def available() -> bool:
    """语义与音色引擎是否就绪（模型包 + 对应运行时齐全）。"""
    return bool(_find_model() and _has_local_runtime())


def self_test() -> tuple:
    """真实加载推理引擎并跑一帧自检信号，返回 (ok, message)。供依赖中心安装/修复后验证。"""
    if not available():
        return False, 'YAMNet 模型文件或推理运行时未就绪'
    try:
        _get_engine()
        return True, '模型与推理运行时自检通过'
    except Exception as e:
        return False, (str(e) or last_error() or '引擎自检异常')[:160]



def refresh() -> None:
    """依赖安装/卸载后重置已加载引擎与路径缓存。"""
    global _ENGINE, _ENGINE_KEY, _LAST_ERROR
    with _INFER_LOCK:
        old = _ENGINE
        _ENGINE = None
        _ENGINE_KEY = ''
        _LAST_ERROR = ''
        if old is not None:
            try:
                if hasattr(old, 'close'):
                    old.close()
            except Exception:
                pass


class _PyTFLiteEngine:
    """开发/云端 Python 运行时（ai_edge_litert / tflite_runtime），输入固定 [15600] float32。"""

    def __init__(self, model_path: str):
        self._interp = None
        try:
            from ai_edge_litert.interpreter import Interpreter as _I  # type: ignore
        except Exception:
            try:
                from tflite_runtime.interpreter import Interpreter as _I  # type: ignore
            except Exception as e:
                raise RuntimeError('当前 Python 环境缺少 TFLite 推理运行时（ai_edge_litert）') from e
        self._interp = _I(model_path=model_path, num_threads=2)
        self._interp.resize_tensor_input(0, [FRAME_SAMPLES])
        self._interp.allocate_tensors()
        inp = self._interp.get_input_details()[0]
        self._in_idx = inp['index']
        self._score_idx, self._emb_idx = self._locate_outputs(self._interp.get_output_details())

    @staticmethod
    def _locate_outputs(details):
        score_idx = emb_idx = None
        for i, d in enumerate(details):
            raw_sh = d.get('shape')
            sh = list(raw_sh) if raw_sh is not None else []
            last = int(sh[-1]) if sh else 0
            if last == TAG_COUNT and score_idx is None:
                score_idx = d['index']
            elif last == SEMANTIC_EMB_DIM and emb_idx is None:
                emb_idx = d['index']
        if score_idx is None or emb_idx is None:
            raise RuntimeError('YAMNet 模型输出不符合预期（需要 521 维标签与 1024 维嵌入，实际 %s）'
                               % [list(d.get('shape')) if d.get('shape') is not None else [] for d in details])
        return score_idx, emb_idx

    def invoke_frame(self, floats_list):
        import numpy as np
        arr = np.asarray(floats_list, dtype=np.float32).reshape(FRAME_SAMPLES)
        self._interp.set_tensor(self._in_idx, arr)
        self._interp.invoke()
        sc = self._interp.get_tensor(self._score_idx).reshape(-1).astype(float).tolist()
        em = self._interp.get_tensor(self._emb_idx).reshape(-1).astype(float).tolist()
        return sc[:TAG_COUNT], em[:SEMANTIC_EMB_DIM]

    def close(self):
        self._interp = None


class _CApiEngine:
    """Android 端：ctypes 直调外置依赖包内 libtflite.so（TFLite C API），零 Java TFLite 依赖。"""

    def __init__(self, so_path: str, model_path: str):
        from .tflite_capi import TFLiteCInterpreter
        self._c = TFLiteCInterpreter(so_path, model_path, input_len=FRAME_SAMPLES, num_threads=2)
        # 优先按静态最后一维定位（YAMNet 频谱输出 [T,64] 的 dim0 是动态帧数，不能用总字节数判断）
        dims = self._c.output_last_dims()
        score_i = emb_i = None
        for i, n in enumerate(dims):
            if n == TAG_COUNT and score_i is None:
                score_i = i
            elif n == SEMANTIC_EMB_DIM and emb_i is None:
                emb_i = i
        if score_i is None or emb_i is None:
            sizes = self._c.output_shapes_floats()
            for i, n in enumerate(sizes):
                if n == TAG_COUNT and score_i is None:
                    score_i = i
                elif n == SEMANTIC_EMB_DIM and emb_i is None:
                    emb_i = i
        if score_i is None or emb_i is None:
            self._c.close()
            raise RuntimeError('外置 YAMNet 模型输出形状异常: dims=%s floats=%s' % (dims, sizes))
        self._score_i, self._emb_i = score_i, emb_i

    def invoke_frame(self, floats_list):
        outs = self._c.invoke(floats_list)
        return outs[self._score_i][:TAG_COUNT], outs[self._emb_i][:SEMANTIC_EMB_DIM]

    def close(self):
        if self._c is not None:
            self._c.close()


def _self_test_engine(eng) -> None:
    """加载引擎后用一段确定性强度的双音信号自检：输出维度齐全且非全零，防止静默跑出全零特征。"""
    import math
    probe = [0.18 * math.sin(2 * math.pi * 330.0 * (i / float(SAMPLE_RATE)))
             + 0.12 * math.sin(2 * math.pi * 660.0 * (i / float(SAMPLE_RATE)))
             for i in range(FRAME_SAMPLES)]
    sc, em = eng.invoke_frame(probe)
    if len(sc) != TAG_COUNT or len(em) != SEMANTIC_EMB_DIM:
        raise RuntimeError('YAMNet 自检输出维度异常')
    if sum(abs(float(x)) for x in sc) <= 1e-6 or sum(abs(float(x)) for x in em) <= 1e-4:
        raise RuntimeError('YAMNet 自检输出全零，引擎或模型文件异常')


def _get_engine():
    global _ENGINE, _ENGINE_KEY, _LAST_ERROR
    mp = _find_model()
    if not mp:
        _LAST_ERROR = '未安装 YAMNet 模型文件（请到「依赖中心」下载「音乐语义与音色引擎」）'
        raise RuntimeError(_LAST_ERROR)
    if _is_android():
        so = _find_so()
        if not so:
            _LAST_ERROR = '未安装 TFLite C 推理库 libtflite.so（请到「依赖中心」修复「音乐语义与音色引擎」）'
            raise RuntimeError(_LAST_ERROR)
        key = ('android-capi', mp, so)
    else:
        so = ''
        key = ('py-litert', mp)
    with _INFER_LOCK:
        if _ENGINE is not None and _ENGINE_KEY == key:
            return _ENGINE
        old = _ENGINE
        _ENGINE = None
        try:
            eng = _CApiEngine(so, mp) if _is_android() else _PyTFLiteEngine(mp)
            _self_test_engine(eng)
            _ENGINE = eng
            _ENGINE_KEY = key
            _LAST_ERROR = ''
            if old is not None:
                try:
                    old.close()
                except Exception:
                    pass
            return _ENGINE
        except Exception as e:
            _LAST_ERROR = str(e)[:240]
            logger.warning('YAMNet engine init failed: %s', _LAST_ERROR)
            raise


def _resample_linear(samples, src_sr: int, dst_sr: int = SAMPLE_RATE):
    if src_sr == dst_sr or not samples:
        return list(samples)
    out_n = max(1, int(len(samples) * dst_sr / float(src_sr)))
    ratio = float(src_sr) / dst_sr
    out = [0.0] * out_n
    n = len(samples)
    for i in range(out_n):
        pos = i * ratio
        i0 = int(pos)
        frac = pos - i0
        i1 = min(n - 1, i0 + 1)
        if i0 < n:
            out[i] = float(samples[i0]) * (1.0 - frac) + float(samples[i1]) * frac
    return out


def analyze_windows(windows_samples, sample_rate: int = SAMPLE_RATE,
                    mode: str = 'sampled') -> Dict[str, Any]:
    """对已解码的「逐窗口独立」采样序列做 YAMNet 神经音色嵌入 + 标签推理。

    - 每个窗口内部独立切 0.975s（15600 采样）帧，帧绝不跨两个抽样窗口；
    - 分数：取全部帧均值 scores 与最大值 max_scores；
    - 神经音色向量：每帧 1024 维嵌入先做 L2 归一化（消除响度差异），再球面平均并归一化，
      既抗响度起伏又保留音色/频谱结构。
    """
    eng = _get_engine()
    max_frames_total = 72
    sum_s = [0.0] * TAG_COUNT
    max_s = [0.0] * TAG_COUNT
    emb_sum = [0.0] * SEMANTIC_EMB_DIM
    n_frames = 0
    n_win_used = 0
    with _INFER_LOCK:
        # 重新取一次，确保锁内引用的是当前引擎实例
        eng = _ENGINE
        for seg in windows_samples:
            if n_frames >= max_frames_total:
                break
            seq = list(seg)
            if sample_rate and int(sample_rate) != SAMPLE_RATE:
                seq_f = _resample_linear(seq, int(sample_rate), SAMPLE_RATE)
            else:
                seq_f = [max(-1.0, min(1.0, float(x) / 32768.0)) for x in seq]
            seq = seq_f
            n = len(seq)
            if n < FRAME_SAMPLES // 3:
                continue
            win_got = 0
            off = 0
            while off < n and n_frames < max_frames_total:
                chunk = seq[off:off + FRAME_SAMPLES]
                if len(chunk) < FRAME_SAMPLES // 3:
                    break
                if len(chunk) < FRAME_SAMPLES:
                    chunk = chunk + [0.0] * (FRAME_SAMPLES - len(chunk))
                sc, em = eng.invoke_frame(chunk)
                if len(sc) != TAG_COUNT or len(em) != SEMANTIC_EMB_DIM:
                    raise RuntimeError('YAMNet 推理输出维度异常')
                for j in range(TAG_COUNT):
                    v = float(sc[j])
                    sum_s[j] += v
                    if v > max_s[j]:
                        max_s[j] = v
                norm = math.sqrt(sum(float(x) * float(x) for x in em)) or 1.0
                for j in range(min(SEMANTIC_EMB_DIM, len(em))):
                    emb_sum[j] += float(em[j]) / norm
                n_frames += 1
                win_got += 1
                off += FRAME_SAMPLES
            if win_got:
                n_win_used += 1
    if n_frames == 0:
        raise RuntimeError('没有可用于 YAMNet 推理的有效音频帧')
    scores = [round(v / n_frames, 6) for v in sum_s]
    max_scores = [round(v, 6) for v in max_s]
    enorm = math.sqrt(sum(v * v for v in emb_sum)) or 1.0
    emb = [round(v / enorm, 6) for v in emb_sum]
    concepts = _scores_to_concepts(scores, max_scores)
    return {
        'model': SEMANTIC_MODEL, 'version': SEMANTIC_VERSION,
        'frames': n_frames, 'windows': n_win_used, 'sampleRate': SAMPLE_RATE,
        'scores': scores, 'max_scores': max_scores, 'emb': emb,
        'concepts': concepts, 'mode': mode,
    }


def analyze_file(path: str) -> Optional[Dict[str, Any]]:
    """从文件分析语义与神经音色嵌入（内部走 16kHz 逐窗口解码，不跨窗拼接）。"""
    try:
        from . import audiodecode
        samples_list, _wins, mode = audiodecode.decode_sample_windows(
            path, sample_rate=SAMPLE_RATE, sample_secs=4.0, max_windows=12, dense_max_sec=45.0)
        return analyze_windows(samples_list, sample_rate=SAMPLE_RATE, mode=mode)
    except Exception as e:
        logger.warning('semantic analyze failed %s: %s', os.path.basename(path), e)
        return None
