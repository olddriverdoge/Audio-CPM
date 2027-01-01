# -*- coding: utf-8 -*-
"""YAMNet 精细听感引擎（离线 TFLite，外置依赖包安装）。

用途：
- 把音频转换成 521 个 AudioSet 声音/乐器/人声/曲风/情绪类别概率 + 1024 维神经音色嵌入；
- 0.15.0 起作为风格模型（sub_style_metric_v4）的第二引擎，与 MusicNN 交叉校验：
  两个引擎都认可才推荐，任一没把握就弃权（宁可少推，也不乱推）；
- 0.16.0 起同时参与主品味模型（taste_map_v6）融合特征：23 个音乐概念突出度 30% +
  1024 维音色嵌入 10%，与 MusicNN 一起构成 1966 维向量；主模型训练/打分强制要求双引擎；
- 缺少画像时主模型打分投待定、训练直接报错，不静默降级单引擎；
- 模型与 libtflite.so 都不打进 APK，由「依赖中心」下载安装（依赖包 id = yamnet）；
- 开发/云端测试环境用 ai_edge_litert 做同模型推理，Android 端由 ctypes 直调 libtflite.so。

模型与标签：
- YAMNet (MobileNetV1, AudioSet 521 classes), TensorFlow 官方 TFLite 版本；
- 标签表固化在 backend/yamnet_meta.py（不读 csv、不依赖 assets）。
"""
import logging
import math
import os
import threading
from array import array
from typing import Any, Dict, List, Optional

from . import yamnet_meta

logger = logging.getLogger("ac2.semantic_yamnet")

SEMANTIC_MODEL = "yamnet"
SEMANTIC_VERSION = "yamnet-embed-tflite-2"
SEMANTIC_LICENSE = "YAMNet Apache-2.0; AudioSet ontology/class map attribution (Google AudioSet)"
TAG_COUNT = yamnet_meta.TAG_COUNT
SEMANTIC_EMB_DIM = 1024
SAMPLE_RATE = 16000
FRAME_SAMPLES = 15600  # 0.975s @ 16kHz
MAX_FRAMES = 120
GENERIC_TAGS = yamnet_meta.GENERIC_TAG_NAMES
MUSIC_PROB_FLOOR = 0.15
MODEL_CONCEPT_SCALE = 4.0

ENGINE_PKG_ID = 'yamnet'
MODEL_REL_PATH = 'yamnet.tflite'
SO_REL_PATH = 'libtflite.so'

_CONCEPTS: List[Dict[str, Any]] = [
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

_LABELS: Optional[List[str]] = None
_LABEL_INDEX: Optional[Dict[str, int]] = None
_CONCEPT_CACHE: Optional[List[Dict[str, Any]]] = None

_ENGINE = None
_ENGINE_KEY = ''
_LAST_ERROR = ''
_LAST_ERROR_DETAIL: Dict[str, str] = {'stage': '', 'error': '', 'path': ''}
_INFER_LOCK = threading.RLock()


def load_labels() -> List[str]:
    global _LABELS, _LABEL_INDEX
    if _LABELS is not None:
        return _LABELS
    labels = list(yamnet_meta.TAG_LABELS)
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
    for c in _CONCEPTS:
        idxs = [label_index(t) for t in c.get("tags") or []]
        idxs = [i for i in idxs if i >= 0]
        out.append({"key": c["key"], "label": c["label"], "group": c.get("group", ""), "idx": idxs})
    _CONCEPT_CACHE = out
    return out


def generic_tag_indexes() -> List[int]:
    return list(yamnet_meta.GENERIC_TAG_INDEXES)


def info() -> Dict[str, Any]:
    return {
        "model": SEMANTIC_MODEL,
        "version": SEMANTIC_VERSION,
        "license": SEMANTIC_LICENSE,
        "available": available(),
        "tagCount": TAG_COUNT,
        "conceptCount": len(_CONCEPTS),
        "conceptLabels": [c["label"] for c in _CONCEPTS],
    }


def _scores_to_concepts(scores: List[float]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    use = scores or []
    for c in _concept_defs():
        vals = [float(use[i]) for i in c["idx"] if i < len(use)]
        if not vals:
            out[c["key"]] = 0.0
            continue
        out[c["key"]] = round(max(0.0, min(1.0, max(vals))), 5)
    return out


# ---------------------------------------------------------------------------
# 模型加载与推理（外置依赖包：YAMNet 完整三输出模型 + TFLite 运行时）
# ---------------------------------------------------------------------------

def _find_model() -> str:
    """优先取显式环境变量（开发/云端覆盖），其次依赖中心已安装模型；绝不在未安装时伪造可用。"""
    env_p = os.environ.get('AC2_YAMNET_MODEL') or ''
    if env_p and os.path.isfile(env_p) and os.path.getsize(env_p) > 100000:
        return env_p
    env_dir = os.environ.get('AC2_YAMNET_DIR') or ''
    if env_dir:
        p = os.path.join(env_dir, MODEL_REL_PATH)
        if os.path.isfile(p) and os.path.getsize(p) > 100000:
            return p
    try:
        from . import deps
        p = deps.installed_file(ENGINE_PKG_ID, MODEL_REL_PATH)
        if p and os.path.isfile(p) and os.path.getsize(p) > 100000:
            return p
    except Exception:
        pass
    return ''


def _find_so() -> str:
    env_so = os.environ.get('AC2_YAMNET_SO') or os.environ.get('AC2_TFLITE_SO') or ''
    if env_so and os.path.isfile(env_so):
        return env_so
    env_dir = os.environ.get('AC2_YAMNET_DIR') or ''
    if env_dir:
        p = os.path.join(env_dir, SO_REL_PATH)
        if os.path.isfile(p) and os.path.getsize(p) > 100000:
            return p
    try:
        from . import deps
        p = deps.installed_file(ENGINE_PKG_ID, SO_REL_PATH)
        if p and os.path.isfile(p) and os.path.getsize(p) > 100000:
            return p
    except Exception:
        pass
    return ''


def last_error_detail() -> Dict[str, str]:
    return dict(_LAST_ERROR_DETAIL)


def _capture_error(stage: str, exc: Exception, path: str = '') -> None:
    global _LAST_ERROR, _LAST_ERROR_DETAIL
    detail = str(exc or '')[:240]
    _LAST_ERROR = '[%s] %s' % (stage, detail) if stage else detail
    _LAST_ERROR_DETAIL = {'stage': stage, 'error': detail,
                          'path': os.path.basename(path or '')}


def _clear_error() -> None:
    global _LAST_ERROR, _LAST_ERROR_DETAIL
    _LAST_ERROR = ''
    _LAST_ERROR_DETAIL = {'stage': '', 'error': '', 'path': ''}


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
    """精细听感引擎是否就绪（模型包 + 对应运行时齐全）。"""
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
    global _ENGINE, _ENGINE_KEY, _LAST_ERROR, _LAST_ERROR_DETAIL
    with _INFER_LOCK:
        old = _ENGINE
        _ENGINE = None
        _ENGINE_KEY = ''
        _clear_error()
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
        _capture_error('engine', RuntimeError('未安装 YAMNet 模型文件（请到「依赖中心」下载「精细听感引擎」）'))
        raise RuntimeError(_LAST_ERROR)
    if _is_android():
        so = _find_so()
        if not so:
            _capture_error('engine', RuntimeError('未安装 TFLite C 推理库 libtflite.so（请到「依赖中心」修复「精细听感引擎」）'))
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
            _capture_error('engine', e)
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
            if sample_rate and int(sample_rate) != SAMPLE_RATE:
                seq = _resample_linear(list(seg), int(sample_rate), SAMPLE_RATE)
            elif isinstance(seg, array) and seg.typecode == 'h':
                # 解码链路返回 int16 array：值域 [-32768, 32767] 除 32768 必落在 [-1, 1)，
                # 无需逐点 max/min/float；乘 2^-15 与除 32768 二进制结果一致。
                seq_f = [x * (1.0 / 32768.0) for x in seg]
                seq = seq_f
            else:
                seq = [max(-1.0, min(1.0, float(x) / 32768.0)) for x in seg]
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
    concepts = _scores_to_concepts(scores)
    return {
        'model': SEMANTIC_MODEL, 'version': SEMANTIC_VERSION,
        'frames': n_frames, 'windows': n_win_used, 'sampleRate': SAMPLE_RATE,
        'scores': scores, 'max_scores': max_scores, 'emb': emb,
        'concepts': concepts, 'mode': mode,
    }


def analyze_file(path: str, pcm=None) -> Optional[Dict[str, Any]]:
    """从文件分析精细听感特征（16kHz 逐窗口解码，不跨窗拼接）。失败返回 None。

    pcm 非空时复用调用方已解码的整曲 16kHz int16 PCM，窗口切分规则与独立解码完全一致。
    """
    from . import audiodecode
    try:
        if pcm is not None:
            samples_list, _wins, mode = audiodecode.sample_windows_from_pcm(
                pcm, sample_rate=SAMPLE_RATE, sample_secs=4.0, max_windows=12, dense_max_sec=45.0)
        else:
            samples_list, _wins, mode = audiodecode.decode_sample_windows(
                path, sample_rate=SAMPLE_RATE, sample_secs=4.0, max_windows=12, dense_max_sec=45.0)
    except Exception as e:
        _capture_error('decode', e, path)
        logger.warning('yamnet decode failed %s: %s', os.path.basename(path), e)
        return None
    try:
        result = analyze_windows(samples_list, sample_rate=SAMPLE_RATE, mode=mode)
        _clear_error()
        return result
    except Exception as e:
        _capture_error('inference', e, path)
        logger.warning('yamnet inference failed %s: %s', os.path.basename(path), e)
        return None
