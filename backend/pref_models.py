# -*- coding: utf-8 -*-
"""Audio-CPM 音乐模型核心算法层（纯 Python 标准库，无 numpy/torch 依赖）。

0.16.0 / v11 MusicNN + YAMNet 多模态融合架构：
1. 多模态曲目表征 cv（851 维单位向量，点积即余弦相似度）：
   - MusicNN 双词表（MTT+MSD）753 维音色表征（mean/max pool 球面归一融合）15%；
   - 32 维四组可读语义概念（乐器 10 / 人声 4 / 风格 10 / 情绪 8）共 75%（乐器 25% + 人声 10% + 风格 25% + 情绪 15%）；
   - 66 维 16kHz 声学特征 10%（节奏/动态/响度/MFCC/谱形/色度等，只作辅助）。
   风格子模型消费 cv；主品味模型不再走旧 96 维 mx 通道。
2. 子模型 = 风格参考集度量模型（只推荐不排斥）：
   - 0.15.0 起 `sub_style_metric_v4` 为 MusicNN + YAMNet 双引擎交叉校验：两个引擎各自用
     参考集度量 + 多子簇原型 + top-k kNN + 留一/背景校准，只有两边都判定贴合才投 👍，任一
     边没把握就弃权（宁可少推也不乱推）；旧 `sub_style_metric_v3`（MusicNN 单引擎）继续兼容；
   - 训练前先做参考集一致性校验（整体内聚 + 严重离群曲目），不通过不形成/更新模型；
   - 输出 styleMatch 与 topRefs，绝不投 👎。
3. 品味主体（`taste_map_v6` / `v11-musicnn-yamnet-native-atlas`）：
   - 1966 维 MusicNN + YAMNet 融合单位向量：MusicNN 100 标签突出度 35%（单曲内减均值去基线）
     + YAMNet 23 音乐概念突出度 30% + MusicNN 753 维去均值音色嵌入 15%
     + YAMNet 1024 维去均值音色嵌入 10% + 66 维低权重声学 10%；
   - 0.16.0 起主品味模型训练/打分强制要求 MusicNN 与 YAMNet 双引擎完整画像，缺任一侧
     直接报错或投待定，不再静默退化单引擎；
   - 每次训练从全部喜欢/不喜欢锚点用确定性平均层次聚类从零重聚（不再携带旧簇骨架），
     新簇保守形成、个体锚点始终参与打分；打分沿用绝对余弦阈值 + 对称 margin + 显式待定带；
     旧模型 (v1-v5) 只在后台等待重训升级，不再用旧 919 维向量打分。
4. 统一投票聚合 aggregate_votes 保持唯一口径，避免分析缓存与重新分析分叉。
"""
import math
import operator
import random
from array import array
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import semantic as semantic_lib
from . import semantic_yamnet as semantic_yamnet_lib
from . import yamnet_meta as yamnet_meta_lib

MODEL_ARCH = 'v6-neural-musicnn'
MAIN_MODEL_VERSION = 'local-music-v6-musicnn'
ACOUSTIC_ENCODER_VERSION = 'local-music-v5-16k'

# MusicNN 语义主导表征（32 个可读概念 + 753 维音色 + 66 维技术声学）
EMB_DIM = 753
SCORE_DIM = 32
AC_DIM = 66
CV_DIM = SCORE_DIM + EMB_DIM + AC_DIM  # 851

MAIN_AC_IN = 32
MAIN_SEM_IN = 64
MAIN_IN_DIM = MAIN_AC_IN + MAIN_SEM_IN  # 96
MAIN_HIDDEN = 24

SUB_ALGO_V3 = 'sub_style_metric_v3'
SUB_ALGO = 'sub_style_metric_v4'          # 0.15.0 双引擎（MusicNN + YAMNet）交叉校验
STYLE_ALGOS = (SUB_ALGO, SUB_ALGO_V3)
OLD_SUB_ALGO = 'sub_style_metric_v2'
FEATURE_VERSION = 'musicnn-native-v3'
MAIN_ALGO = 'main_mlp_v6'

# YAMNet 精细听感引擎风格表征（与 v0.12 算法栈保持一致）：521 标签 23% + 1024 嵌入 62% + 66 声学 15%
YAMNET_TAG_DIM = 521
YAMNET_EMB_DIM = 1024
YAMNET_W_TAG, YAMNET_W_EMB, YAMNET_W_AC = 0.23, 0.62, 0.15
YAMNET_CV_DIM = YAMNET_TAG_DIM + YAMNET_EMB_DIM + AC_DIM  # 1611
YAMNET_GENERIC_TAG_INDEXES = frozenset(yamnet_meta_lib.GENERIC_TAG_INDEXES)

# 风格参考集一致性校验门槛（用 GTZAN 纯流派/混合集校准：纯流派全过、明显混入异类被拦下）
CONSISTENCY_MN_FLOOR = 0.60     # MusicNN 参考集平均两两相似度低于此值 → 整体像混了多种风格
CONSISTENCY_YN_FLOOR = 0.62     # YAMNet 同上
CONSISTENCY_SEVERE_PEER = 0.58  # 单首与最近 3 首同风格同伴的相似度低于此值 → 严重离群
YAMNET_SEVERE_PEER = 0.55       # YAMNet 侧对应的严重离群底线

# 主权重：乐器 25% + 人声 10% = 35%；风格 25%；情绪 15%；黑盒音色 15%；技术声学 10%
W_INST, W_VOC, W_STYLE, W_MOOD, W_EMB, W_AC = 0.25, 0.10, 0.25, 0.15, 0.15, 0.10
STRICTNESS_OFFSET = {'loose': -0.03, 'standard': 0.0, 'strict': 0.03}

AC_SCALARS = ('energy', 'brightness', 'bass', 'mids', 'highs', 'dynamics', 'rhythm',
              'flux', 'flatness', 'harmonicity', 'percussive', 'speech_mod',
              'beat', 'key_strength', 'mode_major', 'contrast', 'tempo_norm')

_MUL = operator.mul


# ---------------------------------------------------------------------------
# 基础向量工具
# ---------------------------------------------------------------------------

def dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(map(_MUL, a, b))


def l2_norm(a: Sequence[float]) -> float:
    return math.sqrt(dot(a, a))


def unit(a: Sequence[float]) -> List[float]:
    n = l2_norm(a)
    if n <= 1e-12:
        return [0.0] * len(a)
    inv = 1.0 / n
    return [float(x) * inv for x in a]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    na, nb = l2_norm(a), l2_norm(b)
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    return dot(a, b) / (na * nb)


def _sp(a, b) -> float:
    return math.sqrt(max(0.0, a - b))


def _build_sparse_proj(n_out: int, n_in: int, taps: int, seed: int) -> List[List[Tuple[int, float]]]:
    rng = random.Random(seed)
    w = 1.0 / math.sqrt(taps)
    cols = []
    for _ in range(n_out):
        idxs = rng.sample(range(n_in), min(taps, n_in))
        cols.append([(i, w if rng.random() < 0.5 else -w) for i in idxs])
    return cols


_SPARSE_AC32 = _build_sparse_proj(32, AC_DIM, 8, 202603)
_SPARSE_EMB32 = _build_sparse_proj(32, EMB_DIM, 48, 202615)

# 0.14.0 品味模型原生高维表征：100 标签 + 753 音色嵌入 + 66 声学 = 919 维
NATIVE_TAG_DIM = 100
NATIVE_DIM = NATIVE_TAG_DIM + EMB_DIM + AC_DIM  # 919
NATIVE_W_TAG = 0.65       # 乐器/人声/风格/情绪标签（语义主导）
NATIVE_W_EMB = 0.25       # MusicNN 音色嵌入（不替代语义，只补足同类风格内部差异）
NATIVE_W_AC = 0.10        # 声学技术特征（仅作辅助）
NATIVE_TAG_STD_FLOOR = 0.05

# 0.16.0 品味模型多模态融合表征：MusicNN 语义 + YAMNet 音乐概念/音色 + 声学辅助
# 语义标签 65%（MusicNN 100 标签 35% + YAMNet 23 概念 30%），两种引擎的音色嵌入 25%
# （MusicNN 15% + YAMNet 10%），声学 10%。两块语义都做单曲内突出度去基线，压掉共享正分基线。
TASTE_FEATURE_VERSION = 'musicnn-yamnet-fused-v1'
YAMNET_TASTE_CONCEPT_DIM = 23
YAMNET_TASTE_CONCEPT_KEYS = tuple(c['key'] for c in semantic_yamnet_lib._concept_defs())
TASTE_FUSED_DIM = NATIVE_TAG_DIM + YAMNET_TASTE_CONCEPT_DIM + EMB_DIM + YAMNET_EMB_DIM + AC_DIM  # 1966
TASTE_W_MN_TAG = 0.35
TASTE_W_YN_CONCEPT = 0.30
TASTE_W_MN_EMB = 0.15
TASTE_W_YN_EMB = 0.10
TASTE_W_AC = 0.10
TASTE_MN_TAG_CONTRAST = 0.02
TASTE_YN_CONCEPT_CONTRAST = 0.005


def _centered_unit(seg: Sequence[float], min_contrast: float = 0.02) -> List[float]:
    """组内去基线：只保留“哪几个概念比这首歌的平均更突出”，再 L2 单位化。

    MusicNN 概念是独立 sigmoid 概率，任意歌曲都带一层共同的正分基线；直接单位化会让
    无关歌曲的余弦相似度集中在 0.9 以上，聚簇时把所有喜欢/不喜欢各压成一大簇。这里先减去
    组内均值，抹掉共同基线；若组内几乎没有对比（全平），视为该组无有效信息返回零向量，
    避免把舍入噪声放大成风格信号。
    """
    vals = [float(x) for x in (seg or [])]
    if not vals:
        return []
    if max(vals) - min(vals) < min_contrast:
        return [0.0] * len(vals)
    mean = sum(vals) / len(vals)
    return unit([x - mean for x in vals])


def _centered_emb(raw: Sequence[float]) -> List[float]:
    """音色嵌入同样去掉逐曲的平均激活基线，避免所有歌共享方向抵消风格差异。"""
    vals = [float(x) for x in raw]
    if not vals:
        return []
    mean = sum(vals) / len(vals)
    centered = [x - mean for x in vals]
    return unit(centered) if l2_norm(centered) > 1e-9 else unit(vals)


def _sparse_apply(vec: Sequence[float], cols: List[List[Tuple[int, float]]]) -> List[float]:
    return unit([sum(w * vec[i] for i, w in col) for col in cols])


def pack_f32(vals: Sequence[float]) -> bytes:
    arr = array('f', [float(x) for x in vals])
    return arr.tobytes()


def unpack_f32(blob: Any) -> List[float]:
    if not blob:
        return []
    arr = array('f')
    arr.frombytes(bytes(blob[: len(blob) - (len(blob) % 4)]))
    return list(arr)


# ---------------------------------------------------------------------------
# 曲目表征构建
# ---------------------------------------------------------------------------

_GENERIC_IDX = None


def semantic_groups(sem: Optional[Dict[str, Any]]) -> Dict[str, List[float]]:
    """从语义画像取四组“去基线后的相对突出度”单位向量；缺语义/组内全平返回零向量。"""
    dims = dict(getattr(semantic_lib, 'GROUP_DIMS', {}) or {})
    order = tuple(getattr(semantic_lib, 'GROUP_ORDER', ()) or ())
    try:
        flat = [float(x) for x in semantic_lib.concepts_from_profile(sem or {})]
        out: Dict[str, List[float]] = {}
        pos = 0
        for k in order:
            dim = int(dims.get(k, 0) or 0)
            seg = flat[pos:pos + dim]
            if len(seg) < dim:
                seg += [0.0] * (dim - len(seg))
            out[k] = _centered_unit(seg)
            pos += dim
        return out
    except Exception:
        return {k: [0.0] * int(dims.get(k, 0)) for k in order}


def acoustic_block(vec: Sequence[float], prof: Optional[Dict[str, Any]]) -> List[float]:
    """66 维归一化声学特征块（标量组 17 + MFCC c1..c13 13 + log-mel 谱形 24 + 色度 12）。"""
    prof = prof or {}
    g1 = [max(0.0, min(1.0, float(prof.get(k, 0.0) or 0.0))) * 2.0 - 1.0 for k in AC_SCALARS]
    mf = list(prof.get('mfcc') or [])
    if len(mf) < 13:
        mf = mf + [0.0] * (13 - len(mf))
    g2 = [math.tanh(float(x) * 0.3) for x in mf[:13]]
    mel = [max(0.0, float(x)) for x in (prof.get('mel_mean') or [])]
    if mel:
        mm = sum(mel) / len(mel)
        g3 = [math.tanh((x - mm) * 1.5) for x in mel[:24]]
        if len(g3) < 24:
            g3 += [0.0] * (24 - len(g3))
    else:
        g3 = [0.0] * 24
    ch = [float(x) for x in (prof.get('chroma') or prof.get('chroma_mean') or [])]
    if len(ch) < 12:
        ch = ch + [0.0] * (12 - len(ch))
    g4 = [float(x) for x in ch[:12]]
    if l2_norm(g4) <= 1e-9 and vec:
        # 缺 chroma 时从向量里取一小段补齐
        g4 = [float(x) for x in vec[:12]]
    combined = unit(g1) + unit(g2) + unit(g3) + unit(g4)
    return unit(combined)


def native_stats(semantics: Sequence[Optional[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """用曲库语义画像计算原生高维表征的逐标签均值/标准差与音色嵌入均值。

    这些统计量只用于簇命名/解释（把标签换算成“相对你曲库更突出”的概念），以及保存特征版本元数据；
    不参与 919 维相似度向量本身，避免同风格曲库被减均值后把真正的共同风格方向抹掉。
    """
    n_sc = 0
    n_emb = 0
    tag_sum = [0.0] * NATIVE_TAG_DIM
    tag_sq = [0.0] * NATIVE_TAG_DIM
    emb_sum = [0.0] * EMB_DIM
    for sem in semantics or []:
        if not isinstance(sem, dict):
            continue
        scores = sem.get("scores") or []
        emb = sem.get("emb") or []
        if len(scores) >= NATIVE_TAG_DIM:
            n_sc += 1
            for i in range(NATIVE_TAG_DIM):
                p = max(0.0, min(1.0, float(scores[i] or 0.0)))
                tag_sum[i] += p
                tag_sq[i] += p * p
        if len(emb) >= EMB_DIM:
            n_emb += 1
            for j in range(EMB_DIM):
                emb_sum[j] += float(emb[j] or 0.0)
    if n_sc <= 0 and n_emb <= 0:
        return None
    tag_mean = [0.0] * NATIVE_TAG_DIM
    tag_std = [NATIVE_TAG_STD_FLOOR] * NATIVE_TAG_DIM
    if n_sc > 0:
        for i in range(NATIVE_TAG_DIM):
            mu = tag_sum[i] / n_sc
            var = max(0.0, tag_sq[i] / n_sc - mu * mu)
            tag_mean[i] = round(mu, 5)
            tag_std[i] = round(max(NATIVE_TAG_STD_FLOOR, math.sqrt(var)), 5)
    emb_mean = [0.0] * EMB_DIM
    if n_emb > 0:
        for j in range(EMB_DIM):
            emb_mean[j] = round(emb_sum[j] / n_emb, 5)
    return {
        "version": "musicnn-native-v3", "dim": NATIVE_DIM,
        "tagDim": NATIVE_TAG_DIM, "embDim": EMB_DIM, "acDim": AC_DIM,
        "tagMean": tag_mean, "tagStd": tag_std, "embMean": emb_mean,
        "wTag": NATIVE_W_TAG, "wEmb": NATIVE_W_EMB, "wAc": NATIVE_W_AC,
        "nTagProfiles": n_sc, "nEmbProfiles": n_emb,
    }


def build_native(sem: Optional[Dict[str, Any]], prof: Optional[Dict[str, Any]],
                 vec: Optional[Sequence[float]], stats: Optional[Dict[str, Any]],
                 return_parts: bool = False) -> Any:
    """构建 919 维原生 MusicNN 品味表征（不再投影/降维到 96 维 mx）。

    分块各自单位化后按权重拼接再整体单位化：
      语义标签 65%：100 个 MusicNN 概率直接单位化（保留乐器的绝对显著度，不按曲库 z 分数放大噪声）；
      音色嵌入 25%：753 维逐曲减均值后单位化（只去掉每首歌共有的整体激活基线，不减曲库均值，
        避免同风格曲库把共同风格方向减没）；
      声学特征 10%：原有 66 维归一化声学块。
    """
    sem = sem or {}
    scores = sem.get("scores") or []
    tag_v = [0.0] * NATIVE_TAG_DIM
    if len(scores) >= NATIVE_TAG_DIM:
        tag_v = unit([max(0.0, min(1.0, float(scores[i] or 0.0))) for i in range(NATIVE_TAG_DIM)])

    raw_emb = sem.get("emb") or []
    emb_v = [0.0] * EMB_DIM
    if len(raw_emb) >= EMB_DIM:
        emb_v = _centered_emb([float(raw_emb[j] or 0.0) for j in range(EMB_DIM)])

    ac_v = acoustic_block(vec or [], prof)
    wt = float(stats.get("wTag") or NATIVE_W_TAG)
    we = float(stats.get("wEmb") or NATIVE_W_EMB)
    wa = float(stats.get("wAc") or NATIVE_W_AC)
    v = unit([math.sqrt(wt) * x for x in tag_v] +
             [math.sqrt(we) * x for x in emb_v] +
             [math.sqrt(wa) * x for x in ac_v])
    if return_parts:
        return {"v": v, "tag": tag_v, "emb": emb_v, "ac": ac_v, "dim": len(v)}
    return v


def _prominent_unit(raw: Sequence[float], min_contrast: float = 0.02) -> List[float]:
    """单曲内突出度去基线：只保留高于本曲平均的正向突出项，再 L2 单位化。

    与四组概念走同一思路，但这里用于整块词表（MusicNN 100 标签 / YAMNet 23 概念）：
    抹掉“每首歌都有的泛标签正分基线”，保留真正有辨识度的乐器、人声、风格与情绪项。
    """
    vals = [max(0.0, min(1.0, float(x or 0.0))) for x in (raw or [])]
    if not vals:
        return []
    if max(vals) - min(vals) < float(min_contrast):
        return [0.0] * len(vals)
    mean = sum(vals) / len(vals)
    z = [max(0.0, x - mean) for x in vals]
    if l2_norm(z) <= 1e-9:
        return [0.0] * len(vals)
    return unit(z)


def has_musicnn_profile(sem: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(sem, dict):
        return False
    return (len(sem.get('scores') or []) >= NATIVE_TAG_DIM and
            len(sem.get('emb') or []) >= EMB_DIM)


def yamnet_concept_values(sem_y: Optional[Dict[str, Any]]) -> List[float]:
    """按固定顺序取 YAMNet 的 23 个可读音乐概念（优先已存 concepts，其次由 521 标签换算）。"""
    if not isinstance(sem_y, dict):
        return [0.0] * YAMNET_TASTE_CONCEPT_DIM
    cp = sem_y.get('concepts')
    if isinstance(cp, dict) and all(k in cp for k in YAMNET_TASTE_CONCEPT_KEYS):
        return [max(0.0, min(1.0, float(cp.get(k) or 0.0))) for k in YAMNET_TASTE_CONCEPT_KEYS]
    scores = sem_y.get('scores') or []
    if len(scores) >= YAMNET_TAG_DIM:
        try:
            calc = semantic_yamnet_lib._scores_to_concepts([float(x or 0.0) for x in scores[:YAMNET_TAG_DIM]])
            return [max(0.0, min(1.0, float(calc.get(k) or 0.0))) for k in YAMNET_TASTE_CONCEPT_KEYS]
        except Exception:
            pass
    return [0.0] * YAMNET_TASTE_CONCEPT_DIM


def has_yamnet_profile(sem_y: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(sem_y, dict):
        return False
    if len(sem_y.get('emb') or []) < YAMNET_EMB_DIM:
        return False
    if isinstance(sem_y.get('concepts'), dict) and all(k in (sem_y.get('concepts') or {}) for k in YAMNET_TASTE_CONCEPT_KEYS):
        return True
    return len(sem_y.get('scores') or []) >= YAMNET_TAG_DIM


def build_taste_vector(sem: Optional[Dict[str, Any]], sem_y: Optional[Dict[str, Any]],
                       prof: Optional[Dict[str, Any]], vec: Optional[Sequence[float]],
                       stats: Optional[Dict[str, Any]] = None,
                       return_parts: bool = False) -> Any:
    """构建 1966 维多模态品味表征（MusicNN + YAMNet 融合，单位向量，点积即余弦相似度）。

    缺少任一引擎的完整画像时返回 []，调用方据此保持待定/提示安装依赖，绝不静默降级成单引擎。
    """
    if not has_musicnn_profile(sem) or not has_yamnet_profile(sem_y):
        return []
    sem = sem or {}
    sem_y = sem_y or {}
    mn_scores = [max(0.0, min(1.0, float(x or 0.0))) for x in (sem.get('scores') or [])[:NATIVE_TAG_DIM]]
    mn_tag = _prominent_unit(mn_scores, TASTE_MN_TAG_CONTRAST)
    yn_tag = _prominent_unit(yamnet_concept_values(sem_y), TASTE_YN_CONCEPT_CONTRAST)
    mn_emb = _centered_emb([float(x or 0.0) for x in (sem.get('emb') or [])[:EMB_DIM]])
    yn_emb = _centered_emb([float(x or 0.0) for x in (sem_y.get('emb') or [])[:YAMNET_EMB_DIM]])
    ac_v = acoustic_block(vec or [], prof)
    v = unit(
        [math.sqrt(TASTE_W_MN_TAG) * x for x in mn_tag]
        + [math.sqrt(TASTE_W_YN_CONCEPT) * x for x in yn_tag]
        + [math.sqrt(TASTE_W_MN_EMB) * x for x in mn_emb]
        + [math.sqrt(TASTE_W_YN_EMB) * x for x in yn_emb]
        + [math.sqrt(TASTE_W_AC) * x for x in ac_v]
    )
    if return_parts:
        return {"v": v, "mnTag": mn_tag, "ynConcept": yn_tag, "mnEmb": mn_emb,
                "ynEmb": yn_emb, "ac": ac_v, "dim": len(v)}
    return v


def fused_native_stats(base: Optional[Dict[str, Any]], sem_y_list: Optional[Sequence[Optional[Dict[str, Any]]]] = None
                       ) -> Dict[str, Any]:
    """在 MusicNN 命名统计量基础上补充多模态特征元数据（不改写命名用的 tagMean/tagStd）。"""
    st = dict(base or {})
    ny = sum(1 for x in (sem_y_list or []) if has_yamnet_profile(x))
    st.update({
        "version": TASTE_FEATURE_VERSION,
        "dim": TASTE_FUSED_DIM,
        "fused": True,
        "mnTagDim": NATIVE_TAG_DIM,
        "ynConceptDim": YAMNET_TASTE_CONCEPT_DIM,
        "mnEmbDim": EMB_DIM,
        "ynEmbDim": YAMNET_EMB_DIM,
        "acDim": AC_DIM,
        "wMnTag": TASTE_W_MN_TAG, "wYnConcept": TASTE_W_YN_CONCEPT,
        "wMnEmb": TASTE_W_MN_EMB, "wYnEmb": TASTE_W_YN_EMB, "wAc": TASTE_W_AC,
        "nYamnetProfiles": ny,
    })
    return st


def native_concept_prominence(sem: Optional[Dict[str, Any]],
                              stats: Optional[Dict[str, Any]]) -> List[float]:
    """按曲库基线计算 32 个可读概念的相对突出度（只取正向突出），用于簇命名与自然语言解释。

    仅用于命名/解释：用相对曲库的标签 z 分数，避免未去基线的原始概率把每个簇都命名成同一个乐器；
    这些 z 分数不回写进 919 维原生相似度向量。
    """
    sem = sem or {}
    stats = stats or {}
    scores = sem.get("scores") or []
    tag_mean = stats.get("tagMean") or []
    tag_std = stats.get("tagStd") or []
    z = [0.0] * NATIVE_TAG_DIM
    if len(scores) >= NATIVE_TAG_DIM and len(tag_mean) >= NATIVE_TAG_DIM and len(tag_std) >= NATIVE_TAG_DIM:
        for i in range(NATIVE_TAG_DIM):
            p = max(0.0, min(1.0, float(scores[i] or 0.0)))
            sd = max(NATIVE_TAG_STD_FLOOR, float(tag_std[i] or NATIVE_TAG_STD_FLOOR))
            z[i] = max(0.0, min(2.5, (p - float(tag_mean[i] or 0.0)) / sd))
    out: List[float] = []
    try:
        defs = semantic_lib._concept_defs()
    except Exception:
        defs = []
    for c in defs:
        vals = [z[i] for i in (c.get("idx") or []) if 0 <= i < len(z)]
        out.append(round(max(vals), 4) if vals else 0.0)
    if not out:
        out = [0.0] * max(1, len(getattr(semantic_lib, "CONCEPTS", []) or []))
    return out


def build_rep(vec: Sequence[float], prof: Optional[Dict[str, Any]],
              sem: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """构建语义主导曲目表征（0.13.1 去基线版）：
    - cv: 乐器 25% + 人声 10% + 风格 25% + 情绪 15% + 黑盒音色 15% + 技术声学 10%；
      四组概念先做组内去基线（相对突出度），避免所有歌共享正分基线导致相似度虚高。
    - mx: 96 维主模型/品味模型相似度输入 = 32 维声学投影 + 32 维去基线语义概念
      + 32 维去基线音色嵌入投影（不再对概念做随机稀疏投影，保留语义细节）。
    缺失模态按零向量占位，不重复计分，也不因缺项而把整条向量压成零。
    """
    sem = sem or {}
    g = semantic_groups(sem)
    inst = unit(g.get("乐器") or [0.0] * 10)
    vocal = unit(g.get("人声") or [0.0] * 4)
    style = unit(g.get("风格") or [0.0] * 10)
    mood = unit(g.get("情绪") or [0.0] * 8)
    raw_emb = sem.get("emb") or []
    has_emb = len(raw_emb) >= EMB_DIM
    emb = _centered_emb([float(x) for x in raw_emb[:EMB_DIM]]) if has_emb else None
    ac = acoustic_block(vec or [], prof)
    has_sem = any(abs(float(x)) > 1e-9 for grp in (inst, vocal, style, mood) for x in grp)

    cv = unit(
        [math.sqrt(W_INST) * x for x in inst]
        + [math.sqrt(W_VOC) * x for x in vocal]
        + [math.sqrt(W_STYLE) * x for x in style]
        + [math.sqrt(W_MOOD) * x for x in mood]
        + ([math.sqrt(W_EMB) * x for x in emb] if emb is not None else [0.0] * EMB_DIM)
        + [math.sqrt(W_AC) * x for x in ac]
    )

    # 主模型/品味模型 96 维输入：声学 32 + 语义概念 32 + 去基线音色投影 32
    p_ac = [math.sqrt(W_AC) * x for x in _sparse_apply(ac, _SPARSE_AC32)]
    p_con = (
        [math.sqrt(W_INST) * x for x in inst]
        + [math.sqrt(W_VOC) * x for x in vocal]
        + [math.sqrt(W_STYLE) * x for x in style]
        + [math.sqrt(W_MOOD) * x for x in mood]
    )
    p_emb = ([math.sqrt(W_EMB) * x for x in _sparse_apply(emb, _SPARSE_EMB32)]
             if emb is not None else [0.0] * 32)
    mx = unit(p_ac + p_con + p_emb)
    mc = mx[MAIN_AC_IN:]
    return {'cv': cv, 'mx': mx, 'mc': mc, 'has_emb': has_emb, 'has_sc': has_sem,
            'featureVersion': FEATURE_VERSION}


def build_yamnet_cv(sem_y: Optional[Dict[str, Any]], vec: Optional[Sequence[float]],
                    prof: Optional[Dict[str, Any]]) -> List[float]:
    """YAMNet 精细听感表征 cv_yn（1611 维单位向量）：521 标签平方锐化并压低泛标签 23%
    + 1024 维音色嵌入 62% + 66 维声学 15%。只供风格模型双引擎交叉校验使用，不改变主模型 919 维表征。
    缺少完整 YAMNet 画像（未安装/未分析）时返回 []，调用方据此让风格模型保守弃权。
    """
    sem = sem_y or {}
    raw_emb = sem.get('emb') or []
    raw_sc = sem.get('scores') or []
    if len(raw_emb) < YAMNET_EMB_DIM or len(raw_sc) < YAMNET_TAG_DIM:
        return []
    emb = unit([float(x) for x in raw_emb[:YAMNET_EMB_DIM]])
    sharp = [0.0] * YAMNET_TAG_DIM
    for i in range(YAMNET_TAG_DIM):
        v = max(0.0, min(1.0, float(raw_sc[i] or 0.0)))
        w = v * v
        if i in YAMNET_GENERIC_TAG_INDEXES:
            w *= 0.12
        sharp[i] = w
    tag = unit(sharp)
    ac = acoustic_block(vec or [], prof)
    return unit(
        [math.sqrt(YAMNET_W_TAG) * x for x in tag]
        + [math.sqrt(YAMNET_W_EMB) * x for x in emb]
        + [math.sqrt(YAMNET_W_AC) * x for x in ac]
    )


# ---------------------------------------------------------------------------
# 前向推理（自包含，避免与 preference.py 循环引用）
# ---------------------------------------------------------------------------

def _sigmoid(z: float) -> float:
    if z >= 30:
        return 1.0
    if z <= -30:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


def predict_mlp(weights: Dict[str, Any], x: Sequence[float],
                c: Optional[Sequence[float]] = None) -> Tuple[float, float]:
    W1 = weights.get('W1') or []
    b1 = weights.get('b1') or [0.0] * len(W1)
    W2 = weights.get('W2') or []
    b2 = weights.get('b2') or [0.0] * len(W2)
    h = []
    for j, row in enumerate(W1):
        s = float(b1[j]) if j < len(b1) else 0.0
        for a, b in zip(row, x):
            s += a * b
        h.append(math.tanh(s))
    z = []
    for k in range(len(W2)):
        s = float(b2[k]) if k < len(b2) else 0.0
        for a, b in zip(W2[k], h):
            s += a * b
        z.append(s)
    while len(z) < 2:
        z.append(0.0)
    if c:
        sl = weights.get('skip_l') or []
        sd = weights.get('skip_d') or []
        for j in range(min(len(c), len(sl))):
            z[0] += sl[j] * c[j]
        for j in range(min(len(c), len(sd))):
            z[1] += sd[j] * c[j]
    return _sigmoid(z[0]), _sigmoid(z[1])


def is_v5_model(m: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(m, dict):
        return False
    meta = m.get('meta') or {}
    if isinstance(meta, str):
        try:
            import json
            meta = json.loads(meta)
        except Exception:
            meta = {}
    w = m.get('weights') or {}
    algo = str(w.get('algo') or '')
    arch = str(meta.get('modelArch') or '') or str(w.get('modelArch') or '')
    # 0.16.0 起只有多模态融合品味模型（taste_map_v6 / v11）与当前风格子模型算当前架构；
    # 旧的 MusicNN 单模态品味模型（v5/v4/v3/v2/v1）必须触发后台无损重训，绝不能用旧权重配新特征硬算。
    if algo == 'taste_map_v6' and arch == 'v11-musicnn-yamnet-native-atlas':
        return True
    if algo in STYLE_ALGOS:
        return True
    return False


# ---------------------------------------------------------------------------
# 子模型：风格参考集度量模型
# ---------------------------------------------------------------------------

def _rating_ref_weight(rating: Any) -> float:
    try:
        r = int(rating or 0)
    except Exception:
        r = 0
    if r == 5:
        return 1.25
    if r == 4:
        return 1.1
    if r == 3:
        return 0.9
    if r in (1, 2):
        return 0.65
    return 0.85  # 未打星但用户主动挑选/绑定文件夹收录的歌：本身即为该风格参考


def _weighted_centroid(vecs: List[Sequence[float]], weights: List[float],
                       exclude: Optional[int] = None) -> List[float]:
    dim = len(vecs[0]) if vecs else CV_DIM
    acc = [0.0] * dim
    wsum = 0.0
    for i, (v, w) in enumerate(zip(vecs, weights)):
        if exclude is not None and i == exclude:
            continue
        wsum += w
        for j in range(dim):
            acc[j] += w * v[j]
    if wsum <= 1e-12:
        return unit(list(vecs[0])) if vecs else [0.0] * dim
    return unit(acc)


def _spherical_kmeans(vecs: List[Sequence[float]], weights: List[float], k: int,
                      iters: int = 8) -> Tuple[List[List[float]], List[int]]:
    n = len(vecs)
    if n == 0:
        return [], []
    k = max(1, min(int(k), n))
    # 确定性 k-means++：首种子取与整体质心最近的 medoid，其余种子取离已选质心最远的点
    overall = _weighted_centroid(vecs, weights)
    first = max(range(n), key=lambda i: dot(vecs[i], overall))
    seeds = [first]
    while len(seeds) < k:
        best_idx, best_d = -1, -1.0
        for i in range(n):
            if i in seeds:
                continue
            max_sim_to_seed = max(dot(vecs[i], vecs[s]) for s in seeds)
            d = 1.0 - max_sim_to_seed  # 与任一已选种子越远分越高
            if d > best_d:
                best_d, best_idx = d, i
        if best_idx < 0:
            best_idx = [i for i in range(n) if i not in seeds][0]
        seeds.append(best_idx)
    centroids = [unit(list(vecs[s])) for s in seeds]
    assign = [0] * n
    for _ in range(iters):
        changed = False
        for i in range(n):
            best_c = max(range(len(centroids)), key=lambda c: dot(vecs[i], centroids[c]))
            if best_c != assign[i]:
                assign[i] = best_c
                changed = True
        groups: List[List[int]] = [[] for _ in range(k)]
        for i, c in enumerate(assign):
            groups[c].append(i)
        # 处理空簇：把当前最松散大簇里最远成员拆出来重设为新质心
        for c in range(k):
            if not groups[c]:
                big_c = max(range(k), key=lambda cc: (len(groups[cc]) >= 2, -len(groups[cc])))
                if len(groups[big_c]) >= 2:
                    bidx = max(groups[big_c], key=lambda ii: sum(dot(vecs[ii], vecs[m]) for m in groups[big_c]))
                    groups[big_c].remove(bidx)
                    groups[c].append(bidx)
                    assign[bidx] = c
        new_cents = []
        for c in range(k):
            mem = groups[c]
            if not mem:
                new_cents.append(unit(list(vecs[seeds[c % len(seeds)]])))
            else:
                mw = [weights[i] for i in mem]
                mv = [vecs[i] for i in mem]
                new_cents.append(_weighted_centroid(mv, mw))
        centroids = new_cents
        if not changed and _ > 0:
            break
    # 最终重分配一次
    for i in range(n):
        assign[i] = max(range(k), key=lambda c: dot(vecs[i], centroids[c]))
    return centroids, assign


def _choose_clusters(vecs: List[Sequence[float]], weights: List[float]) -> Tuple[List[List[float]], List[int]]:
    n = len(vecs)
    max_k = min(5, max(1, n // 3 if n >= 6 else (2 if n >= 3 else 1)), n)
    if max_k <= 1:
        return _spherical_kmeans(vecs, weights, 1)

    def intra_quality(cents, assign):
        # 加权平均（成员到所属簇质心的余弦相似度），簇越小方差对均值贡献越大
        groups: List[List[int]] = [[] for _ in range(len(cents))]
        for i, c in enumerate(assign):
            if 0 <= c < len(groups):
                groups[c].append(i)
        qual = 0.0
        wtot = sum(weights) or 1.0
        for c, mem in enumerate(groups):
            if not mem:
                continue
            cw = sum(weights[i] for i in mem)
            # 小簇惩罚：少于 2 人的簇质量打折，防止把单首异常曲拆成专属孤岛
            sim_c = sum(weights[i] * dot(vecs[i], cents[c]) for i in mem) / (cw or 1.0)
            factor = 1.0 if len(mem) >= 2 else 0.92
            qual += (cw / wtot) * sim_c * factor
        return qual

    prev_q = -1.0
    best_cents, best_assign = _spherical_kmeans(vecs, weights, 1)
    best_q = intra_quality(best_cents, best_assign)
    chosen_k = 1
    prev_q = best_q
    for k in range(2, max_k + 1):
        cs, asg = _spherical_kmeans(vecs, weights, k)
        q = intra_quality(cs, asg)
        # 只有显著提升（≥0.035）才接受拆簇，避免把同类轻微差异过度切碎
        if q - prev_q >= 0.035:
            best_cents, best_assign, best_q = cs, asg, q
            prev_q = q
            chosen_k = k
        else:
            break
    return best_cents, best_assign


def _knn_weighted_sim(query_cv: Sequence[float], ref_cvs: List[Sequence[float]],
                      ref_weights: List[float], exclude_idx: Optional[int] = None,
                      k: int = 8) -> Tuple[float, List[Tuple[int, float]]]:
    sims: List[Tuple[int, float]] = []
    for i, rcv in enumerate(ref_cvs):
        if exclude_idx is not None and i == exclude_idx:
            continue
        sims.append((i, dot(query_cv, rcv)))
    if not sims:
        return 0.0, []
    sims.sort(key=lambda x: x[1], reverse=True)
    top = sims[:max(1, min(k, len(sims)))]
    s_max = top[0][1]
    num = den = 0.0
    for idx, s in top:
        wk = ref_weights[idx] * math.exp(10.0 * (s - s_max))
        num += wk * s
        den += wk
    return (num / den if den > 0 else top[0][1]), top[:3]


def _clean_style_refs(pos_samples: List[Dict[str, Any]], disliked_fps: set):
    """清洗风格参考集：按指纹去重并剔除与全局「不喜欢」冲突的参考曲目。"""
    seen = set()
    clean, conflicts = [], []
    for s in pos_samples:
        fp = s['fingerprint']
        if fp in seen:
            continue
        if fp in disliked_fps:
            conflicts.append(s)
            seen.add(fp)
            continue
        seen.add(fp)
        clean.append(s)
    return clean, conflicts


def _style_refs_meta(clean: List[Dict[str, Any]], ref_weights: List[float]) -> List[Dict[str, Any]]:
    out = []
    for i, s in enumerate(clean):
        title = str(s.get('title') or '').strip() or (str(s.get('path') or '').replace('\\', '/').rsplit('/', 1)[-1])
        out.append({
            'fp': s['fingerprint'], 'w': round(ref_weights[i], 4),
            'title': title[:120], 'artist': str(s.get('artist') or '')[:80],
            'rating': int(s.get('rating') or 0), 'c': 0,
        })
    return out


def _train_style_metric(ref_cvs: List[Sequence[float]], ref_weights: List[float],
                        bg_cvs: List[Sequence[float]], strictness: str,
                        dim: int, base_refs: List[Dict[str, Any]],
                        rng_seed: int = 777) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """单引擎风格参考集度量训练：多子簇原型 + top-k kNN + 留一/背景校准。

    返回 (metric_block, stats)；metric_block 可直接序列化进 weights（MN 放顶层 / YN 放 weights['yamnet']）。
    """
    cents, assign = _choose_clusters(ref_cvs, ref_weights)
    k = len(cents)

    # 正样本留一相似度（排除自身，绝不拿“自己对自己相似度=1”骗阈值）
    pos_loo = []
    for i, cv in enumerate(ref_cvs):
        cidx = assign[i] if i < len(assign) else 0
        # 同簇其它成员构造 leave-one-out 质心；单成员簇退化到全局排除自身质心
        same = [j for j in range(len(ref_cvs)) if assign[j] == cidx and j != i]
        if same:
            wsum = sum(ref_weights[j] for j in same) or 1.0
            cloo = unit([sum(ref_weights[j] * ref_cvs[j][d] for j in same) / wsum for d in range(dim)])
        else:
            cloo = _weighted_centroid(ref_cvs, ref_weights, exclude=i)
        s_knn_loo, _ = _knn_weighted_sim(cv, ref_cvs, ref_weights, exclude_idx=i, k=8)
        s_cent_loo = dot(cv, cloo)
        pos_loo.append(0.62 * s_knn_loo + 0.38 * s_cent_loo)

    # 背景相似度分布（曲库非参考曲目 + 共享差评曲目）
    bg = list(bg_cvs[:220])
    if len(bg) < 12:
        rng = random.Random(rng_seed)
        for _ in range(24):
            i = rng.randrange(len(ref_cvs))
            j = rng.randrange(len(ref_cvs))
            mix = [0.45 * ref_cvs[i][d] + 0.55 * ref_cvs[j][d] + rng.gauss(0, 0.012) for d in range(dim)]
            bg.append(unit(mix))
    bg_sims = []
    for bcv in bg:
        s_knn_bg, _ = _knn_weighted_sim(bcv, ref_cvs, ref_weights, exclude_idx=None, k=8)
        s_cent_bg = max(dot(bcv, cent) for cent in cents)
        bg_sims.append(0.62 * s_knn_bg + 0.38 * s_cent_bg)

    # 阈值联合校准：目标正样本召回 ≥ 0.85，最大化 tpr - fpr
    cand = set()
    ps = sorted(pos_loo)
    bs = sorted(bg_sims)
    for q in (0.05, 0.08, 0.10, 0.12, 0.15, 0.20, 0.25, 0.30, 0.40):
        idx = min(len(ps) - 1, max(0, int(q * (len(ps) - 1))))
        cand.add(ps[idx])
    for q in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95):
        idx = min(len(bs) - 1, max(0, int(q * (len(bs) - 1))))
        cand.add(bs[idx])
    cand.add((ps[len(ps) // 5] + bs[int(len(bs) * 0.85)]) * 0.5)

    best_t, best_obj, best_rec, best_fpr = 0.35, -1e9, 0.0, 1.0
    for t in cand:
        rec = sum(1 for v in pos_loo if v >= t) / max(1, len(pos_loo))
        fpr = sum(1 for v in bg_sims if v >= t) / max(1, len(bg_sims))
        obj = (rec - fpr) - 2.2 * max(0.0, 0.85 - rec)
        # 并列时优先更高的阈值（误推更低）
        if obj > best_obj + 1e-9 or (abs(obj - best_obj) <= 1e-9 and t > best_t):
            best_t, best_obj, best_rec, best_fpr = t, obj, rec, fpr

    t_final = max(0.06, min(0.88, best_t))
    mean_pos = sum(pos_loo) / len(pos_loo)
    temp = max(0.035, min(0.11, (mean_pos - t_final) / 1.35))
    strictness = strictness if strictness in STRICTNESS_OFFSET else 'standard'
    refs_meta = [dict(r, c=int(assign[i] if i < len(assign) else 0)) for i, r in enumerate(base_refs)]
    block = {
        'threshold': round(t_final, 5), 'temp': round(temp, 5), 'knnK': 8,
        'centroids': [[round(v, 5) for v in c] for c in cents],
        'refs': refs_meta, 'strictness': strictness,
    }
    stats = {
        'clusterCount': k,
        'posRecallLoO': round(best_rec, 4),
        'bgFalseRate': round(best_fpr, 4),
        'baseThreshold': round(t_final, 5),
    }
    return block, stats


def train_submodel(pos_samples: List[Dict[str, Any]],
                   disliked_fps: set,
                   background_cvs: List[Sequence[float]],
                   strictness: str = 'standard') -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """训练 MusicNN 单引擎风格参考集度量模型（v3 兼容路径），返回 (weights, meta_extra)。"""
    clean, conflicts = _clean_style_refs(pos_samples, disliked_fps)
    if not clean:
        return {}, {
            'error': '所选曲目均已标记为「不喜欢」，已全部从风格参考集排除，请重新挑选该风格曲目',
            'conflictCount': len(conflicts),
        }
    rep_cvs = [s['rep']['cv'] for s in clean]
    ref_weights = [_rating_ref_weight(s.get('rating')) for s in clean]
    base_refs = _style_refs_meta(clean, ref_weights)
    block, stats = _train_style_metric(rep_cvs, ref_weights, list(background_cvs or []),
                                       strictness, CV_DIM, base_refs, 777)
    strictness = block['strictness']
    weights = {
        'algo': SUB_ALGO_V3, 'modelArch': MODEL_ARCH,
        'n_in': MAIN_IN_DIM, 'n_hidden': MAIN_HIDDEN, 'acoustic_dim': MAIN_AC_IN,
        'concept_dim': MAIN_SEM_IN, 'W1': [], 'W2': [], 'skip_l': [], 'skip_d': [],
        'threshold': block['threshold'], 'temp': block['temp'], 'knnK': block['knnK'],
        'centroids': block['centroids'], 'refs': block['refs'], 'strictness': strictness,
    }
    meta_extra = {
        'algo': SUB_ALGO_V3, 'modelArch': MODEL_ARCH,
        'conflictCount': len(conflicts),
        'conflictTitles': [str(c.get('title') or '') for c in conflicts[:5]],
        'refCount': len(clean),
        'clusterCount': stats['clusterCount'],
        'posRecallLoO': stats['posRecallLoO'],
        'bgFalseRate': stats['bgFalseRate'],
        'baseThreshold': stats['baseThreshold'],
        'strictness': strictness,
    }
    return weights, meta_extra


def train_submodel_dual(pos_samples: List[Dict[str, Any]], disliked_fps: set,
                        background_cvs_mn: List[Sequence[float]],
                        background_cvs_yn: List[Sequence[float]],
                        strictness: str = 'standard') -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """训练 MusicNN + YAMNet 双引擎交叉校验风格模型（sub_style_metric_v4）。

    两个引擎各自独立完成参考集度量训练与阈值校准；打分时只有两边都投 👍 才推荐，任一没把握都弃权。
    pos_samples 需带 rep.cv（MusicNN）、semantic_y（YAMNet 画像）、vec/profile（声学块）。
    """
    clean, conflicts = _clean_style_refs(pos_samples, disliked_fps)
    if not clean:
        return {}, {
            'error': '所选曲目均已标记为「不喜欢」，已全部从风格参考集排除，请重新挑选该风格曲目',
            'conflictCount': len(conflicts),
        }
    rep_cvs, yn_cvs = [], []
    yn_missing = 0
    for s in clean:
        rep_cvs.append(s['rep']['cv'])
        cy = build_yamnet_cv(s.get('semantic_y'), s.get('vec'), s.get('profile'))
        if not cy:
            yn_missing += 1
        yn_cvs.append(cy)
    if yn_missing:
        return {}, {
            'error': '有 %d 首参考曲目还没完成精细听感分析，请重新分析或检查文件后重试' % yn_missing,
            'yamnetMissing': yn_missing,
        }
    ref_weights = [_rating_ref_weight(s.get('rating')) for s in clean]
    base_refs = _style_refs_meta(clean, ref_weights)
    mn_blk, mn_stats = _train_style_metric(rep_cvs, ref_weights, list(background_cvs_mn or []),
                                           strictness, CV_DIM, base_refs, 777)
    yn_blk, yn_stats = _train_style_metric(yn_cvs, ref_weights, list(background_cvs_yn or []),
                                           strictness, YAMNET_CV_DIM, base_refs, 778)
    strictness = mn_blk['strictness']
    weights = {
        'algo': SUB_ALGO, 'modelArch': MODEL_ARCH,
        'n_in': MAIN_IN_DIM, 'n_hidden': MAIN_HIDDEN, 'acoustic_dim': MAIN_AC_IN,
        'concept_dim': MAIN_SEM_IN, 'W1': [], 'W2': [], 'skip_l': [], 'skip_d': [],
        'threshold': mn_blk['threshold'], 'temp': mn_blk['temp'], 'knnK': mn_blk['knnK'],
        'centroids': mn_blk['centroids'], 'refs': mn_blk['refs'], 'strictness': strictness,
        'engines': ['musicnn', 'yamnet'],
        'yamnet': {
            'model': 'yamnet', 'version': 'yamnet-embed-tflite-2', 'dim': YAMNET_CV_DIM,
            'threshold': yn_blk['threshold'], 'temp': yn_blk['temp'], 'knnK': yn_blk['knnK'],
            'centroids': yn_blk['centroids'], 'refs': yn_blk['refs'],
        },
    }
    meta_extra = {
        'algo': SUB_ALGO, 'modelArch': MODEL_ARCH,
        'conflictCount': len(conflicts),
        'conflictTitles': [str(c.get('title') or '') for c in conflicts[:5]],
        'refCount': len(clean),
        'clusterCount': mn_stats['clusterCount'],
        'posRecallLoO': mn_stats['posRecallLoO'],
        'bgFalseRate': mn_stats['bgFalseRate'],
        'baseThreshold': mn_stats['baseThreshold'],
        'strictness': strictness,
        'dualEngine': True,
        'engines': ['musicnn', 'yamnet'],
        'yamnet': {
            'clusterCount': yn_stats['clusterCount'],
            'posRecallLoO': yn_stats['posRecallLoO'],
            'bgFalseRate': yn_stats['bgFalseRate'],
            'baseThreshold': yn_stats['baseThreshold'],
        },
    }
    return weights, meta_extra


def mean_pairwise_similarity(cvs: List[Sequence[float]]) -> float:
    n = len(cvs)
    if n < 2:
        return 1.0
    total = 0.0
    cnt = 0
    for i in range(n):
        for j in range(i + 1, n):
            total += dot(cvs[i], cvs[j])
            cnt += 1
    return total / max(1, cnt)


def _peer_top_similarity(cvs: List[Sequence[float]], k: int = 3) -> List[float]:
    """每首曲目与最像自己的 top-k 首同伴的平均相似度（留一）。"""
    n = len(cvs)
    if n < 2:
        return [1.0] * n
    kk = min(k, n - 1)
    out = []
    for i in range(n):
        sims = sorted((dot(cvs[i], cvs[j]) for j in range(n) if j != i), reverse=True)[:kk]
        out.append(sum(sims) / len(sims))
    return out


def check_style_consistency(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    """风格模型训练前的参考集输入一致性校验（MusicNN + YAMNet 双引擎）。

    规则（用 GTZAN 100 首纯流派/混合集校准：纯流派参考集全过，明显混入异类被拦下）：
    1. 整体内聚：参考集平均两两相似度低于门槛（或严重离群曲目占比过高）→ reason='mixed'，
       说明像好几种风格混在一起，不列出「一键剔除」名单，引导用户自己去选曲页调整；
    2. 严重离群：单首与最近 3 首同伴的平均相似度低于绝对底线 → reason='outliers'，列出离群曲目，
       要求用户剔除后重训；
    3. 通过：ok=True。
    样本数 < 2 时视为通过（无法比较）。
    """
    items = list(samples or [])
    n = len(items)
    report: Dict[str, Any] = {
        'ok': True, 'reason': '', 'refCount': n,
        'cohesion': {}, 'outliers': [], 'weakest': [],
    }
    if n < 2:
        return report
    mn_cvs = [(s.get('rep') or {}).get('cv') or [] for s in items]
    yn_cvs = [build_yamnet_cv(s.get('semantic_y'), s.get('vec'), s.get('profile')) for s in items]
    have_yn = all(len(v) == YAMNET_CV_DIM for v in yn_cvs)
    coh_mn = mean_pairwise_similarity(mn_cvs)
    report['cohesion']['musicnn'] = round(coh_mn, 4)
    coh_yn = mean_pairwise_similarity(yn_cvs) if have_yn else None
    if coh_yn is not None:
        report['cohesion']['yamnet'] = round(coh_yn, 4)
    peer_mn = _peer_top_similarity(mn_cvs)
    peer_yn = _peer_top_similarity(yn_cvs) if have_yn else None

    def _brief(i: int) -> Dict[str, Any]:
        s = items[i]
        return {
            'fingerprint': str(s.get('fingerprint') or ''),
            'path': str(s.get('path') or ''),
            'title': str(s.get('title') or '')[:120],
            'artist': str(s.get('artist') or '')[:80],
        }

    severe = []
    for i in range(n):
        bad_mn = peer_mn[i] < CONSISTENCY_SEVERE_PEER
        bad_yn = peer_yn is not None and peer_yn[i] < YAMNET_SEVERE_PEER
        if bad_mn or bad_yn:
            severe.append(i)
    mixed = coh_mn < CONSISTENCY_MN_FLOOR or (coh_yn is not None and coh_yn < CONSISTENCY_YN_FLOOR)
    if severe and len(severe) >= max(3, int(round(0.35 * n))):
        mixed = True
    if mixed:
        # 给用户看几首“最不像大部队”的曲目作调整线索（整体混杂时不提供一键剔除，避免误删多数派）
        weakest = sorted(range(n), key=lambda i: peer_mn[i])[:min(6, n)]
        report['ok'] = False
        report['reason'] = 'mixed'
        report['weakest'] = [_brief(i) for i in weakest]
        return report
    if severe:
        report['ok'] = False
        report['reason'] = 'outliers'
        report['outliers'] = [_brief(i) for i in sorted(severe, key=lambda i: peer_mn[i])[:20]]
    return report


def submodel_refs_with_vectors(weights: Dict[str, Any], cv_by_fp: Dict[str, Sequence[float]],
                               dim: Optional[int] = None) -> List[Tuple[Dict[str, Any], Sequence[float]]]:
    want = int(dim or CV_DIM)
    out = []
    for r in weights.get('refs') or []:
        fp = r.get('fp') or ''
        cv = cv_by_fp.get(fp)
        if cv is not None and len(cv) == want:
            out.append((r, cv))
    return out


def _score_metric_block(block: Dict[str, Any], q_cv: Sequence[float],
                        ref_vecs: List[Tuple[Dict[str, Any], Sequence[float]]],
                        strictness: str) -> Dict[str, Any]:
    """单引擎参考集度量打分（绝不返回 disliked）。"""
    refs = list(ref_vecs)
    eff_t = float(block.get('threshold') or 0.35) + STRICTNESS_OFFSET.get(strictness, 0.0)
    temp = max(0.02, float(block.get('temp') or 0.06))
    cents = block.get('centroids') or []
    ref_cvs = [rcv for _r, rcv in refs]
    ref_ws = [float(r.get('w') or 0.85) for r, _cv in refs]
    if not ref_cvs or not cents:
        # 缓存极端缺失时保守返回弃权并给合理中性分
        return {'vote': 'uncertain', 'likeScore': 50.0, 'dislikeScore': 0.0,
                'styleMatch': 50.0, 'refTop': [], 'rawSim': 0.0}
    s_knn, top3 = _knn_weighted_sim(q_cv, ref_cvs, ref_ws, exclude_idx=None, k=int(block.get('knnK') or 8))
    s_cent = max(dot(q_cv, c) for c in cents)
    raw_sim = 0.62 * s_knn + 0.38 * s_cent
    z = max(-12.0, min(12.0, (raw_sim - eff_t) / temp))
    p_match = _sigmoid(z)
    vote = 'liked' if p_match >= 0.5 else 'uncertain'
    ref_top = []
    for idx, sim in top3:
        rm = refs[idx][0]
        ref_top.append({
            'title': str(rm.get('title') or '')[:60],
            'sim': round(max(0.0, min(1.0, float(sim))) * 100.0, 1),
        })
    score_pct = round(p_match * 100.0, 1)
    return {
        'vote': vote, 'likeScore': score_pct, 'dislikeScore': 0.0,
        'styleMatch': score_pct, 'refTop': ref_top, 'rawSim': round(raw_sim, 4),
    }


def score_submodel(weights: Dict[str, Any], cv: Sequence[float],
                   ref_vecs: List[Tuple[Dict[str, Any], Sequence[float]]]) -> Dict[str, Any]:
    """单引擎（v3）风格子模型打分：返回 vote('liked'/'uncertain'), styleMatch(0..100), refTop 等；绝不返回 disliked。"""
    strictness = weights.get('strictness') or 'standard'
    return _score_metric_block(weights, cv, ref_vecs, strictness)


def score_submodel_dual(weights: Dict[str, Any], cv_mn: Sequence[float],
                        ref_vecs_mn: List[Tuple[Dict[str, Any], Sequence[float]]],
                        cv_yn: Optional[Sequence[float]],
                        ref_vecs_yn: List[Tuple[Dict[str, Any], Sequence[float]]]) -> Dict[str, Any]:
    """双引擎（v4）风格子模型打分：MusicNN 与 YAMNet 都投 👍 才推荐，任一没把握即弃权。

    styleMatch 取两边里更保守的一边（两边都认可的程度），refTop 用 MusicNN 的最近参考曲目。
    缺少 YAMNet 画像时返回弃权 + engineMissing='yamnet'（绝不在只有单边证据时给出 👍）。
    """
    strictness = weights.get('strictness') or 'standard'
    mn = _score_metric_block(weights, cv_mn, ref_vecs_mn, strictness)
    yw = weights.get('yamnet') or {}
    if not cv_yn or not ref_vecs_yn or not yw.get('centroids'):
        return {
            'vote': 'uncertain', 'likeScore': 0.0, 'dislikeScore': 0.0,
            'styleMatch': 0.0, 'refTop': mn.get('refTop') or [], 'rawSim': 0.0,
            'dualEngine': True, 'engineMissing': 'yamnet',
            'engines': {
                'musicnn': {'vote': mn['vote'], 'styleMatch': mn['styleMatch'], 'rawSim': mn['rawSim']},
                'yamnet': None,
            },
        }
    yn = _score_metric_block(yw, cv_yn, ref_vecs_yn, strictness)
    liked = mn['vote'] == 'liked' and yn['vote'] == 'liked'
    sm = round(min(float(mn['styleMatch']), float(yn['styleMatch'])), 1)
    return {
        'vote': 'liked' if liked else 'uncertain',
        'likeScore': sm, 'dislikeScore': 0.0, 'styleMatch': sm,
        'refTop': mn.get('refTop') or [],
        'rawSim': round((float(mn['rawSim']) + float(yn['rawSim'])) / 2.0, 4),
        'dualEngine': True,
        'engines': {
            'musicnn': {'vote': mn['vote'], 'styleMatch': mn['styleMatch'], 'rawSim': mn['rawSim']},
            'yamnet': {'vote': yn['vote'], 'styleMatch': yn['styleMatch'], 'rawSim': yn['rawSim']},
        },
    }


# ---------------------------------------------------------------------------
# 主模型：真实星级权重 + 校准阈值
# ---------------------------------------------------------------------------

def rate_targets(kind: str, rating: Any) -> Tuple[float, float, float]:
    """返回 (target_like, target_dislike, sample_weight)。"""
    if kind == 'dislike':
        return 0.0, 1.0, 1.35
    try:
        r = int(rating or 3)
    except Exception:
        r = 3
    if r >= 5:
        return 1.0, 0.0, 1.3
    if r == 4:
        return 0.88, 0.0, 1.15
    if r == 3:
        return 0.6, 0.08, 0.8
    if r == 2:
        return 0.35, 0.2, 0.7
    return 0.2, 0.3, 0.65


def calibrate_main_thresholds(weights: Dict[str, Any], samples: List[Dict[str, Any]]) -> None:
    pos = [s for s in samples if s.get('kind') == 'like']
    neg = [s for s in samples if s.get('kind') == 'dislike']
    lp_likes = [predict_mlp(weights, s['rep']['mx'], s['rep']['mc'])[0] for s in pos]
    dp_dis = [predict_mlp(weights, s['rep']['mx'], s['rep']['mc'])[1] for s in neg]
    dp_likes = [predict_mlp(weights, s['rep']['mx'], s['rep']['mc'])[1] for s in pos]
    lp_dis = [predict_mlp(weights, s['rep']['mx'], s['rep']['mc'])[0] for s in neg]

    # 喜欢阈值：兼顾 3-5 星召回与对明确差评的低误判
    if lp_likes and lp_dis:
        best_tl, best_sc = 0.55, -1e9
        for i in range(35, 82):
            t = i / 100.0
            rec = sum(1 for v in lp_likes if v >= t) / len(lp_likes)
            fpr = sum(1 for v in lp_dis if v >= t) / len(lp_dis)
            sc = rec - 1.3 * fpr - 0.6 * max(0.0, 0.8 - rec)
            if sc > best_sc:
                best_sc, best_tl = sc, t
        weights['tLike'] = round(max(0.48, min(0.78, best_tl)), 3)
    else:
        weights['tLike'] = 0.54

    # 排斥阈值（决定全局 👎）：对误杀喜欢更保守——要求对喜欢样本的误排斥率尽量低
    if dp_dis and dp_likes:
        best_td, best_sc = 0.56, -1e9
        for i in range(42, 90):
            t = i / 100.0
            rec = sum(1 for v in dp_dis if v >= t) / len(dp_dis)
            fpr = sum(1 for v in dp_likes if v >= t) / len(dp_likes)
            sc = rec - 2.0 * fpr - 1.2 * max(0.0, 0.72 - rec)
            if sc > best_sc:
                best_sc, best_td = sc, t
        weights['tDislike'] = round(max(0.5, min(0.85, best_td)), 3)
    else:
        weights['tDislike'] = 0.56


def score_main_model(weights: Dict[str, Any], mx: Sequence[float], mc: Sequence[float],
                     has_pos: bool, has_neg: bool) -> Tuple[str, float, float]:
    lp, dp = predict_mlp(weights, mx, mc)
    t_l = float(weights.get('tLike') or 0.54)
    t_d = float(weights.get('tDislike') or 0.56)
    vote = 'uncertain'
    if has_neg and dp >= t_d and (not has_pos or dp >= lp):
        vote = 'disliked'
    elif has_pos and lp >= t_l and (not has_neg or lp > dp + 0.02):
        vote = 'liked'
    return vote, lp, dp


# ---------------------------------------------------------------------------
# 统一投票聚合（唯一口径）
# ---------------------------------------------------------------------------

def aggregate_votes(vote_detail: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """给定清洗后的 voteDetail，返回统一的行级聚合字段。

    不变量（与 API 契约一致）：
    - likedVotes = vote 为 'liked' 的条目数；dislikedVotes = vote 为 'disliked' 的条目数；
    - 子模型永不出现 vote == 'disliked'（此处兜底强制修正）；
    - dv > 0 -> 'disliked'；否则 lv >= 1 -> 'liked'；否则 'uncertain'。
    """
    kept: List[Dict[str, Any]] = []
    for v in vote_detail or []:
        if not isinstance(v, dict):
            continue
        kind = 'main' if v.get('kind') == 'main' else 'sub'
        vote = v.get('vote') if v.get('vote') in ('liked', 'disliked', 'uncertain') else 'uncertain'
        if kind == 'sub' and vote == 'disliked':
            vote = 'uncertain'
        try:
            lp = float(v.get('likeScore') or 0.0)
        except Exception:
            lp = 0.0
        try:
            dp = float(v.get('dislikeScore') or 0.0)
        except Exception:
            dp = 0.0
        sm_raw = v.get('styleMatch')
        try:
            sm = float(sm_raw) if sm_raw is not None else (lp if kind == 'sub' else None)
        except Exception:
            sm = lp if kind == 'sub' else None
        item = {
            'id': int(v.get('id') or 0), 'name': str(v.get('name') or ''),
            'kind': kind, 'vote': vote,
            'likeScore': round(lp, 1), 'dislikeScore': round(dp, 1),
            'ver': str(v.get('ver') or ''),
        }
        if kind == 'sub':
            item['styleMatch'] = round(sm, 1) if sm is not None else item['likeScore']
            if isinstance(v.get('refTop'), list):
                item['refTop'] = [
                    (r if isinstance(r, dict) and 'title' in r else {'title': str(r)[:40], 'sim': 0.0})
                    for r in v.get('refTop')[:2]
                ]
        else:
            # 品味模型的结构化解释（命中的自然语言风格簇 + 一句话原因）随票一起保留
            for fld in ('clusterId', 'clusterName', 'clusterStatus', 'explainKind',
                        'explain', 'competingName'):
                if v.get(fld):
                    item[fld] = v.get(fld)
        kept.append(item)

    lv = sum(1 for v in kept if v['vote'] == 'liked')
    dv = sum(1 for v in kept if v['vote'] == 'disliked')
    bucket = 'disliked' if dv > 0 else ('liked' if lv >= 1 else 'uncertain')
    main_v = next((v for v in kept if v['kind'] == 'main'), None)
    main_vote = main_v['vote'] if main_v else None

    sub_recs = [v for v in kept if v['kind'] == 'sub' and v['vote'] == 'liked']
    style_recommenders = [
        {'id': v['id'], 'name': v['name'], 'styleMatch': v.get('styleMatch', v['likeScore']),
         'refTop': v.get('refTop') or []}
        for v in sorted(sub_recs, key=lambda x: x.get('styleMatch', x['likeScore']), reverse=True)
    ]
    subs_all = [v for v in kept if v['kind'] == 'sub']
    best_sub_v = max(subs_all, key=lambda x: x.get('styleMatch', x['likeScore'])) if subs_all else None
    best_sub = None
    if best_sub_v is not None:
        best_sub = {
            'id': best_sub_v['id'], 'name': best_sub_v['name'],
            'styleMatch': best_sub_v.get('styleMatch', best_sub_v['likeScore']),
            'vote': best_sub_v['vote'], 'refTop': best_sub_v.get('refTop') or [],
        }

    main_lp = main_v['likeScore'] if main_v else 0.0
    main_dp = main_v['dislikeScore'] if main_v else 0.0
    dislike_score = main_dp if main_v else (max([v['dislikeScore'] for v in kept] or [0.0]))
    if bucket == 'liked':
        if main_vote == 'liked' and main_v:
            like_score = main_lp
        elif sub_recs:
            like_score = max(v['likeScore'] for v in sub_recs)
        else:
            like_score = main_lp
    else:
        like_score = main_lp

    style_only = bool(bucket == 'liked' and main_vote != 'liked' and sub_recs)
    conf = round(max(like_score, dislike_score) if bucket != 'uncertain' else (main_lp or 50.0), 1)
    explain_fields = {}
    if main_v:
        for fld in ('clusterId', 'clusterName', 'clusterStatus', 'explainKind',
                    'explain', 'competingName'):
            if main_v.get(fld):
                explain_fields[fld] = main_v.get(fld)
    out = {
        'voteDetail': kept,
        'likedVotes': lv, 'dislikedVotes': dv, 'modelCount': len(kept),
        'bucket': bucket, 'mainVote': main_vote,
        'likeScore': round(like_score, 1), 'dislikeScore': round(dislike_score, 1),
        'mainScore': round(main_lp, 1) if main_v else None,
        'styleScore': (round(best_sub['styleMatch'], 1) if best_sub else None),
        'styleOnly': style_only,
        'styleRecommenders': style_recommenders,
        'styleRecommenderCount': len(style_recommenders),
        'bestSub': best_sub,
        'predictedRating': round(like_score / 20.0, 2),
        'confidence': conf,
    }
    if explain_fields:
        out['explainKind'] = explain_fields.get('explainKind') or ''
        out['explain'] = explain_fields.get('explain') or ''
        out['clusterId'] = explain_fields.get('clusterId') or ''
        out['clusterName'] = explain_fields.get('clusterName') or ''
        out['clusterStatus'] = explain_fields.get('clusterStatus') or ''
        if explain_fields.get('competingName'):
            out['competingName'] = explain_fields.get('competingName')
    return out
