# -*- coding: utf-8 -*-
"""本地音乐语义识别（MusicNN 双词表 TFLite，离线运行）。

相较旧 YAMNet（AudioSet 通用声音事件）方案，本模块换成音乐专用模型：
- MTT_musicnn：MagnaTagATune 50 标签，偏重乐器/人声/节奏/情绪；
- MSD_musicnn：Million Song Dataset 50 标签，偏重流派/情绪/年代；
- 两个 790k 参数模型均接受 3 秒 16kHz log-mel（96×187），输出 50 类概率、
  753 维 mean-pool 与 753 维 max-pool 音色表征；
- 两词表概率合并为 100 维可读标签，并映射为 32 个四组语义概念
  （乐器 10 / 人声 4 / 风格 10 / 情绪 8），语义概念主导后续品味模型，
  黑盒音色 embedding 与技术声学参数仅作辅助；
- 模型包由依赖中心按插件下载安装（musicnn_mtt.tflite / musicnn_msd.tflite /
  libtflite.so），不把大模型打进 APK。
"""
import base64
import logging
import math
import os
import threading
from typing import Any, Dict, List, Optional, Tuple

from . import musicnn_meta
from . import musicnn_mel

logger = logging.getLogger("ac2.semantic")

SEMANTIC_MODEL = "musicnn"
SEMANTIC_VERSION = "musicnn-dual-tflite-1"
SEMANTIC_LICENSE = ("MusicNN (Apache-2.0 PyTorch conversion by oriyonay/musicnn-pytorch; "
                    "MTT/MSD training datasets per upstream authors) + TensorFlow Lite")
TAG_COUNT = musicnn_meta.TAG_COUNT
SAMPLE_RATE = musicnn_mel.SAMPLE_RATE
FRAME_PATCH = musicnn_mel.PATCH_FRAMES
SEMANTIC_EMB_DIM = 753  # MusicNN mean/max pool 各 753 维（753 = 64*3 + 561）
TRACK_EMB_DIM = 753
MODEL_CONCEPT_SCALE = 1.0
MUSIC_PROB_FLOOR = 1.0
CONCEPTS = musicnn_meta.CONCEPTS
GROUP_ORDER = ("乐器", "人声", "风格", "情绪")
GROUP_DIMS = {"乐器": 10, "人声": 4, "风格": 10, "情绪": 8}

ENGINE_PKG_ID = "musicnn"
MODEL_MTT_REL = "musicnn_mtt.tflite"
MODEL_MSD_REL = "musicnn_msd.tflite"
SO_REL_PATH = "libtflite.so"

_LABELS: Optional[List[str]] = None
_LABEL_INDEX: Optional[Dict[str, int]] = None
_CONCEPT_DEFS_CACHE: Optional[List[Dict[str, Any]]] = None
_ENGINE = None
_ENGINE_KEY = ""
_LAST_ERROR = ""
_LAST_ERROR_DETAIL: Dict[str, str] = {"stage": "", "error": "", "path": ""}
_INFER_LOCK = threading.RLock()


def load_labels() -> List[str]:
    global _LABELS, _LABEL_INDEX
    if _LABELS is None:
        _LABELS = list(musicnn_meta.TAG_LABELS)
        _LABEL_INDEX = {}
        for i, name in enumerate(_LABELS):
            if name and name not in _LABEL_INDEX:
                _LABEL_INDEX[name] = i
    return _LABELS


def label_index(name: str) -> int:
    load_labels()
    return int((_LABEL_INDEX or {}).get(name, -1))


def _concept_defs() -> List[Dict[str, Any]]:
    global _CONCEPT_DEFS_CACHE
    if _CONCEPT_DEFS_CACHE is not None:
        return _CONCEPT_DEFS_CACHE
    load_labels()
    idx_map = _LABEL_INDEX or {}
    out = []
    for c in CONCEPTS:
        idxs = []
        for t in c.get("tags") or []:
            for i, name in enumerate(_LABELS or []):
                if name == t:
                    idxs.append(i)
        # 去重保持顺序
        seen = set()
        idxs = [i for i in idxs if not (i in seen or seen.add(i))]
        out.append({"key": c["key"], "label": c["label"], "group": c.get("group", ""),
                    "idx": idxs})
    _CONCEPT_DEFS_CACHE = out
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
        "groups": list(GROUP_ORDER),
    }


def _empty_profile() -> Dict[str, Any]:
    scores = [0.0] * TAG_COUNT
    return {
        "model": SEMANTIC_MODEL, "version": SEMANTIC_VERSION,
        "frames": 0, "windows": 0, "sampleRate": SAMPLE_RATE,
        "scores": scores, "max_scores": scores[:],
        "concepts": {c["key"]: 0.0 for c in CONCEPTS},
        "emb": [0.0] * TRACK_EMB_DIM,
        "mode": "empty",
    }


def _scores_to_concepts(scores: List[float], max_scores: Optional[List[float]] = None) -> Dict[str, float]:
    use = list(scores or [])
    out: Dict[str, float] = {}
    for c in _concept_defs():
        vals = [float(use[i]) for i in c["idx"] if i < len(use)]
        v = max(vals) if vals else 0.0
        out[c["key"]] = round(max(0.0, min(1.0, v)), 5)
    return out


def generic_tag_indexes() -> List[int]:
    # MusicNN 是音乐专用 100 标签词表，没有 AudioSet 式泛父标签；保留接口给旧调用方。
    return []


def music_probability(profile: Optional[Dict[str, Any]]) -> float:
    if not profile:
        return 0.0
    try:
        return max(0.0, min(1.0, float(max(profile.get("scores") or [0.0]))))
    except Exception:
        return 0.0


def concepts_from_profile(profile: Optional[Dict[str, Any]],
                          relative: bool = False) -> List[float]:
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
    # MusicNN 已经直接输出音乐标签概率，无需按 AudioSet Music 父类归一化；
    # 保留 relative 参数是为兼容旧报表接口，只做线性放大钳位。
    return [max(0.0, min(1.0, float(v) * MODEL_CONCEPT_SCALE)) for v in raw]


def model_concepts_from_profile(profile: Optional[Dict[str, Any]]) -> List[float]:
    return concepts_from_profile(profile, relative=True)


def group_vectors(profile: Optional[Dict[str, Any]]) -> Dict[str, List[float]]:
    """返回四组各自 L2 单位化的语义向量（缺模态时为全零），供曲目表征融合使用。"""
    vals = concepts_from_profile(profile)
    out: Dict[str, List[float]] = {}
    pos = 0
    for g in GROUP_ORDER:
        dim = int(GROUP_DIMS.get(g) or 0)
        seg = [float(x) for x in vals[pos:pos + dim]]
        if len(seg) < dim:
            seg += [0.0] * (dim - len(seg))
        n = math.sqrt(sum(x * x for x in seg))
        if n > 1e-9:
            seg = [x / n for x in seg]
        else:
            seg = [0.0] * dim
        out[g] = seg
        pos += dim
    return out


def top_concepts(profile: Optional[Dict[str, Any]], k: int = 5) -> List[Dict[str, Any]]:
    if not profile:
        return []
    c = concepts_from_profile(profile)
    rows = [{"key": CONCEPTS[i]["key"], "label": CONCEPTS[i]["label"],
             "group": CONCEPTS[i].get("group", ""), "score": c[i]}
            for i in range(min(len(c), len(CONCEPTS)))]
    rows.sort(key=lambda x: x["score"], reverse=True)
    return rows[:max(0, int(k))]


def top_tags(profile: Optional[Dict[str, Any]], k: int = 8,
             exclude_generic: bool = True) -> List[Dict[str, Any]]:
    if not profile:
        return []
    scores = profile.get("scores") or []
    labels = load_labels()
    best: Dict[str, float] = {}
    for i, v in enumerate(scores[:TAG_COUNT]):
        if i < len(labels) and labels[i]:
            lab = labels[i]
            fv = float(v or 0.0)
            if lab not in best or fv > best[lab]:
                best[lab] = fv
    rows = [{"label": k2, "score": v} for k2, v in best.items()]
    rows.sort(key=lambda x: x["score"], reverse=True)
    return rows[:max(0, int(k))]


# ---------------------------------------------------------------------------
# 模型路径与运行时就绪
# ---------------------------------------------------------------------------

def _env_model(key: str, env: str) -> str:
    p = os.environ.get(env) or ""
    return p if p and os.path.isfile(p) and os.path.getsize(p) > 100000 else ""


def _find_model(rel: str, env_name: str) -> str:
    env_p = _env_model(rel, env_name)
    if env_p:
        return env_p
    try:
        from . import deps
        p = deps.installed_file(ENGINE_PKG_ID, rel)
        if p and os.path.isfile(p) and os.path.getsize(p) > 100000:
            return p
    except Exception:
        pass
    # 兼容本地测试目录（不取代依赖中心，只是显式覆盖）
    for d in (os.environ.get("AC2_MUSICNN_DIR") or "",):
        if d:
            p = os.path.join(d, rel)
            if os.path.isfile(p) and os.path.getsize(p) > 100000:
                return p
    return ""


def _find_models() -> Tuple[str, str]:
    return (_find_model(MODEL_MTT_REL, "AC2_MUSICNN_MTT"),
            _find_model(MODEL_MSD_REL, "AC2_MUSICNN_MSD"))


def _find_so() -> str:
    env_so = os.environ.get("AC2_TFLITE_SO") or ""
    if env_so and os.path.isfile(env_so):
        return env_so
    try:
        from . import deps
        p = deps.installed_file(ENGINE_PKG_ID, SO_REL_PATH)
        if p and os.path.isfile(p) and os.path.getsize(p) > 100000:
            return p
    except Exception:
        pass
    return ""


def last_error_detail() -> Dict[str, str]:
    return dict(_LAST_ERROR_DETAIL)


def _capture_error(stage: str, exc: Exception, path: str = "") -> None:
    global _LAST_ERROR, _LAST_ERROR_DETAIL
    detail = str(exc or "")[:240]
    _LAST_ERROR = "[%s] %s" % (stage, detail) if stage else detail
    _LAST_ERROR_DETAIL = {"stage": stage, "error": detail,
                          "path": os.path.basename(path or "")}


def _clear_error() -> None:
    global _LAST_ERROR, _LAST_ERROR_DETAIL
    _LAST_ERROR = ""
    _LAST_ERROR_DETAIL = {"stage": "", "error": "", "path": ""}


def last_error() -> str:
    return _LAST_ERROR


def _is_android() -> bool:
    return bool(os.environ.get("AC2_ANDROID") or os.environ.get("ANDROID_ARGUMENT"))


def _has_local_runtime() -> bool:
    if _is_android():
        return bool(_find_so())
    try:
        import importlib.util
        return (importlib.util.find_spec("ai_edge_litert") is not None or
                importlib.util.find_spec("tflite_runtime") is not None)
    except Exception:
        return False


def available() -> bool:
    mtt, msd = _find_models()
    return bool(mtt and msd and _has_local_runtime())


def self_test() -> tuple:
    if not available():
        return False, "MusicNN 模型文件或推理运行时未就绪（请到依赖中心安装「音乐语义识别引擎」）"
    try:
        _get_engine()
        return True, "MusicNN 双词表模型与推理运行时自检通过"
    except Exception as e:
        return False, (str(e) or last_error() or "引擎自检异常")[:160]


def refresh() -> None:
    global _ENGINE, _ENGINE_KEY, _LAST_ERROR, _LAST_ERROR_DETAIL
    with _INFER_LOCK:
        old = _ENGINE
        _ENGINE = None
        _ENGINE_KEY = ""
        _clear_error()
        if old is not None:
            try:
                old.close()
            except Exception:
                pass


class _PyMusicNNModel:
    """开发/云端：ai_edge_litert 或 tflite_runtime 运行单个 MusicNN 模型。"""

    def __init__(self, model_path: str):
        self._it = None
        self._in_idx = 0
        self._out_idx = 0
        self.input_shape = (1, musicnn_mel.N_MELS, musicnn_mel.PATCH_FRAMES)
        try:
            from ai_edge_litert.interpreter import Interpreter  # type: ignore
        except Exception:
            from tflite_runtime.interpreter import Interpreter  # type: ignore
        it = Interpreter(model_path=model_path, num_threads=2)
        it.allocate_tensors()
        ind = it.get_input_details()[0]
        outd = it.get_output_details()[0]
        raw_shape = ind.get("shape")
        shape = tuple(int(x) for x in raw_shape) if raw_shape is not None else ()
        if len(shape) == 3:
            self.input_shape = shape
        self._in_idx = int(ind["index"])
        self._out_idx = int(outd["index"])
        self._it = it

    def infer_patch(self, patch) -> List[float]:
        import numpy as np
        x = np.asarray(patch, dtype=np.float32).T
        target = tuple(self.input_shape)
        if x.ndim == 2:
            x = x[None, :, :]
        if tuple(x.shape) != target:
            x = x.reshape(target)
        self._it.set_tensor(self._in_idx, x)
        self._it.invoke()
        y = self._it.get_tensor(self._out_idx)
        return [float(v) for v in np.asarray(y).reshape(-1)]

    def close(self):
        self._it = None


class _CMusicNNModel:
    """Android：ctypes 直调依赖包中的 libtflite.so，支持 [1,96,187] 多维输入。"""

    def __init__(self, so_path: str, model_path: str):
        from .tflite_capi import TFLiteCInterpreter
        self.input_shape = (1, musicnn_mel.N_MELS, musicnn_mel.PATCH_FRAMES)
        self._c = TFLiteCInterpreter(so_path, model_path, input_shape=self.input_shape, num_threads=2)

    def infer_patch(self, patch) -> List[float]:
        # 纯 Python 转置为 [96,187] 再展平，APK 不依赖 numpy；兼容 numpy array / 嵌套 list。
        # zip(*patch) + chain 在 C 层完成转置展平并直接生成 array('f')，TFLite C 输入按块拷贝。
        if hasattr(patch, "tolist"):
            patch = patch.tolist()
        if not patch:
            return []
        from array import array
        from itertools import chain
        flat = array("f", chain.from_iterable(zip(*patch)))
        outs = self._c.invoke(flat)
        return outs[0] if outs else []

    def close(self):
        if self._c is not None:
            self._c.close()


def _sigmoid(x: float) -> float:
    if x >= 30:
        return 1.0
    if x <= -30:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def _unit(vals: List[float]) -> List[float]:
    n = math.sqrt(sum(float(x) * float(x) for x in vals)) or 1.0
    return [float(x) / n for x in vals]


class _DualEngine:
    def __init__(self, mtt: Any, msd: Any):
        self.mtt = mtt
        self.msd = msd

    @staticmethod
    def _decode(out: List[float], logits_n: int = 50, emb_n: int = 753):
        if len(out) < logits_n + emb_n * 2:
            raise RuntimeError("MusicNN 输出长度异常: %d" % len(out))
        logits = [float(x) for x in out[:logits_n]]
        probs = [_sigmoid(x) for x in logits]
        mean_p = _unit([float(x) for x in out[logits_n:logits_n + emb_n]])
        max_p = _unit([float(x) for x in out[logits_n + emb_n:logits_n + emb_n * 2]])
        emb = _unit([0.65 * a + 0.35 * b for a, b in zip(mean_p, max_p)])
        return probs, emb

    def invoke_patch(self, patch) -> Tuple[List[float], List[float], List[float]]:
        mtt_probs, mtt_emb = self._decode(self.mtt.infer_patch(patch))
        msd_probs, msd_emb = self._decode(self.msd.infer_patch(patch))
        emb = _unit([0.5 * a + 0.5 * b for a, b in zip(mtt_emb, msd_emb)])
        return mtt_probs + msd_probs, emb, emb

    def close(self):
        for m in (self.mtt, self.msd):
            try:
                m.close()
            except Exception:
                pass


def _get_engine():
    global _ENGINE, _ENGINE_KEY, _LAST_ERROR
    mtt_p, msd_p = _find_models()
    if not mtt_p or not msd_p:
        _capture_error("engine", RuntimeError("未安装 MusicNN 模型文件（请到「依赖中心」下载/修复「音乐语义识别引擎」）"))
        raise RuntimeError(_LAST_ERROR)
    if _is_android():
        so = _find_so()
        if not so:
            _capture_error("engine", RuntimeError("未安装 TFLite C 推理库 libtflite.so（请到「依赖中心」修复「音乐语义识别引擎」）"))
            raise RuntimeError(_LAST_ERROR)
        key = ("android-capi", mtt_p, msd_p, so)
    else:
        key = ("py-litert", mtt_p, msd_p)
    with _INFER_LOCK:
        if _ENGINE is not None and _ENGINE_KEY == key:
            return _ENGINE
        old = _ENGINE
        _ENGINE = None
        try:
            if _is_android():
                so = _find_so()
                eng = _DualEngine(_CMusicNNModel(so, mtt_p), _CMusicNNModel(so, msd_p))
            else:
                eng = _DualEngine(_PyMusicNNModel(mtt_p), _PyMusicNNModel(msd_p))
            # 自检：零输入也必须输出完整 finite 值，防止模型/运行库静默全零（纯 Python，不依赖 numpy）
            z = [[0.0] * musicnn_mel.N_MELS for _ in range(musicnn_mel.PATCH_FRAMES)]
            sc, em, _ = eng.invoke_patch(z)
            if len(sc) != TAG_COUNT or len(em) != TRACK_EMB_DIM:
                raise RuntimeError("MusicNN 自检输出维度异常")
            if not all(math.isfinite(float(x)) for x in sc[:4] + em[:4]):
                raise RuntimeError("MusicNN 自检输出非有限值")
            _ENGINE = eng
            _ENGINE_KEY = key
            _LAST_ERROR = ""
            if old is not None:
                try:
                    old.close()
                except Exception:
                    pass
            return _ENGINE
        except Exception as e:
            _capture_error("engine", e)
            logger.warning("MusicNN engine init failed: %s", _LAST_ERROR)
            raise


def analyze_windows(windows_samples, sample_rate: int = SAMPLE_RATE,
                    mode: str = "sampled") -> Dict[str, Any]:
    """对抽样窗口做 MusicNN 双词表推理，输出 100 标签均值/峰值、32 概念和 753 维音色 embedding。"""
    eng = _get_engine()
    max_patches_total = 24
    sum_s = [0.0] * TAG_COUNT
    max_s = [0.0] * TAG_COUNT
    emb_sum = [0.0] * TRACK_EMB_DIM
    n_patches = 0
    n_win_used = 0
    with _INFER_LOCK:
        eng = _ENGINE
        for seg in windows_samples:
            if n_patches >= max_patches_total:
                break
            if len(seg) < int(0.15 * int(sample_rate or SAMPLE_RATE)):
                continue
            left = max_patches_total - n_patches
            patches = musicnn_mel.mel_patches_from_samples(seg, sample_rate=int(sample_rate or SAMPLE_RATE),
                                                            max_patches=left)
            used = 0
            for patch in patches:
                if n_patches >= max_patches_total:
                    break
                sc, em, _ = eng.invoke_patch(patch)
                if len(sc) != TAG_COUNT or len(em) != TRACK_EMB_DIM:
                    raise RuntimeError("MusicNN 推理输出维度异常")
                for j in range(TAG_COUNT):
                    v = float(sc[j])
                    sum_s[j] += v
                    if v > max_s[j]:
                        max_s[j] = v
                for j in range(TRACK_EMB_DIM):
                    emb_sum[j] += float(em[j])
                n_patches += 1
                used += 1
            if used:
                n_win_used += 1
    if n_patches == 0:
        raise RuntimeError("没有可用于 MusicNN 推理的有效音频帧")
    scores = [round(v / n_patches, 6) for v in sum_s]
    max_scores = [round(v, 6) for v in max_s]
    emb = [round(v, 6) for v in _unit(emb_sum)]
    concepts = _scores_to_concepts(scores, max_scores)
    return {
        "model": SEMANTIC_MODEL, "version": SEMANTIC_VERSION,
        "frames": n_patches, "windows": n_win_used, "sampleRate": SAMPLE_RATE,
        "scores": scores, "max_scores": max_scores, "emb": emb,
        "concepts": concepts, "mode": mode,
    }


def analyze_file(path: str, pcm=None) -> Optional[Dict[str, Any]]:
    """pcm 非空时复用调用方已解码的整曲 16kHz int16 PCM，避免重复解码。"""
    from . import audiodecode
    try:
        if pcm is not None:
            samples_list, _wins, mode = audiodecode.sample_windows_from_pcm(
                pcm, sample_rate=SAMPLE_RATE, sample_secs=4.0, max_windows=12, dense_max_sec=45.0)
        else:
            samples_list, _wins, mode = audiodecode.decode_sample_windows(
                path, sample_rate=SAMPLE_RATE, sample_secs=4.0, max_windows=12, dense_max_sec=45.0)
    except Exception as e:
        _capture_error("decode", e, path)
        logger.warning("semantic decode failed %s: %s", os.path.basename(path), e)
        return None
    try:
        result = analyze_windows(samples_list, sample_rate=SAMPLE_RATE, mode=mode)
        _clear_error()
        return result
    except Exception as e:
        _capture_error("inference", e, path)
        logger.warning("semantic inference failed %s: %s", os.path.basename(path), e)
        return None
