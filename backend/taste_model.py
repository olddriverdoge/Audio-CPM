# -*- coding: utf-8 -*-
"""Audio-CPM 品味模型（0.16.0 / v11 多模态原生高维）：个体锚点 + 从零重聚的风格簇 + 显式待定边界。

设计原则（对应产品共识「求同存异」）：
- 每首歌永远保留为个体锚点（个体相似度参与打分），不会被强行塞进某个风格；
  风格簇只是「共同点」的提炼：只有足够多首歌反复呈现同一种听感、且与已有风格明显分得开时，
  才保守地长成一个成熟风格簇；其余歌曲作为零散收藏留在个体池里，照样参与打分与解释。
- 0.16.0：主模型训练/打分统一使用 MusicNN + YAMNet 融合的 1966 维向量（require_fused=True，
  缺任一引擎画像直接 ValueError，不静默降级）；每次训练从当前全部喜欢/不喜欢锚点重新做
  确定性平均层次聚类，不再沿用旧簇成员/旧簇骨架；旧大簇因此会被自动重分。
- 风格簇由模型自动决定：用户只做轻量信息维护（改名 / 恢复自动名），改名按新簇与旧簇的
  成员最大重合度迁移并沿用旧簇 ID/自动名；不提供手动拆分、合并、移出、停用。
- 打分：喜欢证据 = max(最相近喜欢风格簇, 个体最近喜欢歌曲集合 × 0.97)；
  差评证据同理；仅当差评证据达标且明显高于喜欢证据时才 👎，喜欢证据达标且不被差评反超才 👍。
  阈值由留一法自动校准（每次校准都排除查询自身，不拿自己给自己刷分）。
- 解释只给主观意境的自然语言：命中成熟风格簇时引用簇名，只匹配到零散个体时如实说明
  「还没形成固定风格」，不编造风格名，不出现 BPM/百分比/阈值/维度等技术词。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import pref_models

TASTE_ALGO = 'taste_map_v6'
PREV_TASTE_ALGO = 'taste_map_v5'
OLD_TASTE_ALGO = 'taste_map_v4'
OLDER_TASTE_ALGOS = ('taste_map_v3', 'taste_map_v2', 'taste_map_v1')
LEGACY_TASTE_ALGOS = (PREV_TASTE_ALGO, OLD_TASTE_ALGO) + OLDER_TASTE_ALGOS
TASTE_ARCH = 'v11-musicnn-yamnet-native-atlas'
CLUSTER_AVG_LINK_T = 0.70  # 1966 维融合空间平均层次聚类阈值：足够区分风格、又不把同一风格切碎
KNN_K = 8
JOIN_T = 0.72            # 新歌归入已有簇的门槛（簇主题相似度）
LOCAL_T = 0.68           # 新歌与簇内具体成员的最高相似度门槛（要求有真实共同点）
NEW_CLUSTER_MIN = 4      # 保守成簇：至少 4 首彼此相近
NEW_CLUSTER_LINK_T = 0.72
NEW_CLUSTER_COHESION = 0.68
SEPARATION_MAX = 0.78    # 新簇质心与已有簇不能太像
MERGE_T = 0.90           # 仅近重复风格自动合并
SPLIT_MIN_MEMBERS = 8    # 大簇内部明显分两拨时自动拆分
SPLIT_MIN_CHILD = 4
SPLIT_GAIN = 0.045
SPLIT_MAX_BETWEEN = 0.78
MAX_CLUSTERS = 24
TEMP = 0.07
DEFAULT_TLIKE = 0.58
DEFAULT_TDISLIKE = 0.60
DEFAULT_MARGIN = 0.03
INDIV_FACTOR = 0.97      # 个体证据略低于簇主题证据，让「共同点」优先负责泛化

# ---------------------------------------------------------------------------
# 意境化命名词库（喜欢 / 避雷分开，保证同库不重名）
# ---------------------------------------------------------------------------
_MOOD = {
    'piano': '琴键微光', 'guitar': '木吉他暖风', 'drums': '心跳鼓点',
    'strings': '丝绒弦乐', 'synth': '霓虹合成器', 'flute': '清亮木管',
    'sitar': '异域拨弦', 'harpsichord': '古键回响', 'ensemble': '宽银幕合奏',
    'acoustic': '原声木质感', 'female_vocal': '贴耳女声', 'male_vocal': '低沉男声',
    'singing': '人声暖流', 'instrumental': '纯器乐留白', 'classical_style': '典雅古典',
    'rock_metal': '炽烈摇滚', 'pop': '亮色流行', 'electronic_style': '夜行电子',
    'hiphop_rnb': '街头律动', 'jazz_blues': '微醺爵士', 'folk_country': '旷野民谣',
    'ambient_chill': '漂浮氛围', 'indie_alternative': '独立少年感', 'experimental_style': '实验边缘',
    'energetic': '热烈脉冲', 'calm': '安静松弛', 'melancholy': '忧郁余温',
    'cheerful': '明亮晴空', 'romantic': '浪漫微光', 'nostalgic': '怀旧胶片',
    'raw_edgy': '粗粝锋芒', 'dreamy': '梦幻漂浮',
}
_MOOD_DISLIKE = {
    'piano': '零碎琴声', 'guitar': '干涩扫弦', 'drums': '躁躁鼓点',
    'strings': '紧绷弦乐', 'synth': '嘈杂电子', 'flute': '尖亮木管',
    'sitar': '扰人拨弦', 'harpsichord': '生硬古键', 'ensemble': '冗长合奏',
    'acoustic': '寡淡原声', 'female_vocal': '尖细女声', 'male_vocal': '沉闷男声',
    'singing': '喧嚣人声', 'instrumental': '空洞留白', 'classical_style': '厚重古典',
    'rock_metal': '炸裂摇滚', 'pop': '甜腻流行', 'electronic_style': '刺耳电子',
    'hiphop_rnb': '黏腻律动', 'jazz_blues': '发腻爵士', 'folk_country': '寡淡民谣',
    'ambient_chill': '空泛氛围', 'indie_alternative': '散乱独立', 'experimental_style': '怪诞实验',
    'energetic': '吵嚷冲撞', 'calm': '拖沓沉闷', 'melancholy': '压抑低落',
    'cheerful': '甜亮过头', 'romantic': '黏糊甜腻', 'nostalgic': '陈旧发灰',
    'raw_edgy': '刺耳锋利', 'dreamy': '虚浮无力',
}
_KEYS = list(_MOOD.keys())
_LIKE_VIBES = ('深夜微醺', '午后窗边', '清晨透亮', '日落暖光', '雨夜窗台', '放空漂浮',
               '日光下奔跑', '踩着节拍前行', '暮色暖光', '起伏有戏', '慵懒舒展',
               '安静流淌', '远远回荡', '轻声摇晃')
_DISLIKE_VIBES = ('听感发紧', '越听越吵', '太闹太满', '干涩刺耳', '沉重发闷',
                  '漂浮散乱', '节奏逼人', '甜腻过头', '空洞寡淡', '生硬紧绷')
_NAME_SUFFIX = ('别样一面', '另一种味道', '近邻气质', '细枝末节', '边角余味')


def _unit(v: Sequence[float]) -> List[float]:
    return pref_models.unit(v)


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return pref_models.dot(a, b)


def _rounded(v: Sequence[float]) -> List[float]:
    return [round(float(x), 4) for x in v]


def _anchor_weight(kind: str, rating: Any) -> float:
    if kind == 'dislike':
        return 1.25
    try:
        r = int(rating or 0)
    except Exception:
        r = 0
    if r >= 5:
        return 1.25
    if r == 4:
        return 1.15
    if r == 3:
        return 0.95
    if r in (1, 2):
        return 0.7
    return 0.88


def _yamnet_of(s: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return s.get('semantic_y') or s.get('semantic_yamnet')


def _sample_vector(s: Dict[str, Any], stats: Optional[Dict[str, Any]]) -> List[float]:
    """取曲目在模型特征空间的向量；纯算法单测可用预先放好的 rep.nv / rep.mx 兼容。"""
    if stats is not None:
        if stats.get('fused'):
            v = pref_models.build_taste_vector(
                s.get('semantic') or {}, _yamnet_of(s), s.get('profile'), s.get('vec'), stats)
            return v or [0.0] * int(stats.get('dim') or pref_models.TASTE_FUSED_DIM)
        # 兼容旧 MusicNN 原生单测；正式训练要求 MusicNN+YAMNet 融合模式
        return pref_models.build_native(s.get('semantic') or {}, s.get('profile'), s.get('vec'), stats)
    rep = s.get('rep') or {}
    v = rep.get('nv') or rep.get('mx')
    if v:
        return list(v)
    return list(pref_models.build_rep(s.get('vec') or [], s.get('profile') or {}, s.get('semantic') or {})['mx'])


def _member_from_sample(s: Dict[str, Any], kind: str,
                        stats: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    v = _sample_vector(s, stats)
    w = _anchor_weight(kind, s.get('rating'))
    out = {
        'fp': str(s.get('fingerprint') or ''), 'w': round(w, 3),
        'rating': int(s.get('rating') or 0) if kind == 'like' else 0,
        'title': str(s.get('title') or '')[:100], 'artist': str(s.get('artist') or '')[:60],
        'v': _rounded(_unit(v)),
    }
    # 喜欢与避雷簇都必须带概念/画像，否则避雷簇命名永远退化成词表第一个“琴键/琴声”
    if stats is not None and isinstance(s.get('semantic'), dict) and (s.get('semantic') or {}).get('scores'):
        out['_c'] = pref_models.native_concept_prominence(s.get('semantic'), stats)
    else:
        out['_c'] = list(s.get('concepts') or [])
    out['_prof'] = dict(s.get('profile') or {})
    return out


def _centroid(members: Sequence[Dict[str, Any]]) -> List[float]:
    if not members:
        return []
    dim = len(members[0].get('v') or [])
    acc = [0.0] * dim
    wsum = 0.0
    for m in members:
        w = float(m.get('w') or 1.0)
        v = m.get('v') or []
        if len(v) != dim:
            continue
        wsum += w
        for j in range(dim):
            acc[j] += w * v[j]
    return _rounded(_unit(acc)) if wsum > 0 else _rounded(_unit(members[0].get('v') or [0.0] * max(1, dim)))


def _cohesion(members: Sequence[Dict[str, Any]], centroid: Sequence[float]) -> float:
    if not members or not centroid:
        return 0.0
    tot = 0.0
    wsum = 0.0
    for m in members:
        w = float(m.get('w') or 1.0)
        tot += w * _dot(m.get('v') or [], centroid)
        wsum += w
    return tot / wsum if wsum > 0 else 0.0


def _mean_concepts(members: Sequence[Dict[str, Any]]) -> List[float]:
    dim = len(_KEYS)
    acc = [0.0] * dim
    n = 0
    for m in members:
        c = m.get('_c') or []
        if not c:
            continue
        n += 1
        for i in range(min(dim, len(c))):
            acc[i] += float(c[i] or 0.0)
    if n <= 0:
        return acc
    return [x / n for x in acc]


def _profile_vibe(members: Sequence[Dict[str, Any]], kind: str = 'like') -> str:
    profs = [m.get('_prof') or {} for m in members if m.get('_prof')]
    if not profs:
        return ''
    n = len(profs)

    def avg(k: str, dflt: float = 0.0) -> float:
        return sum(float(p.get(k, dflt) or dflt) for p in profs) / n

    bright = avg('brightness', 0.4)
    energy = avg('energy', 0.4)
    dynamics = avg('dynamics', 0.4)
    rhythm = avg('rhythm', 0.1)
    ambient = avg('harmonicity', 0.4)
    if kind == 'dislike':
        if energy >= 0.6 and rhythm >= 0.18:
            return '越听越吵'
        if energy >= 0.58 and bright >= 0.5:
            return '太闹太满'
        if bright >= 0.52 and dynamics >= 0.5:
            return '干涩刺耳'
        if bright <= 0.3 and energy <= 0.4:
            return '沉重发闷'
        if bright <= 0.34:
            return '听感发紧'
        if dynamics >= 0.58:
            return '生硬紧绷'
        if ambient >= 0.55 and energy <= 0.45:
            return '漂浮散乱'
        if bright >= 0.48:
            return '甜腻过头'
        return '空洞寡淡'
    if energy >= 0.6 and rhythm >= 0.18:
        return '踩着节拍前行'
    if energy >= 0.58 and bright >= 0.5:
        return '日光下奔跑'
    if bright >= 0.52 and dynamics >= 0.5:
        return '清晨透亮'
    if bright <= 0.3 and energy <= 0.4:
        return '深夜微醺'
    if bright <= 0.34:
        return '暮色暖光'
    if dynamics >= 0.58:
        return '起伏有戏'
    if ambient >= 0.55 and energy <= 0.45:
        return '放空漂浮'
    if bright >= 0.48:
        return '午后窗边'
    return '雨夜窗台'


def _concept_picks(members: Sequence[Dict[str, Any]]) -> List[int]:
    mc = _mean_concepts(members)
    ranked = sorted(range(len(_KEYS)), key=lambda i: (-(mc[i] if i < len(mc) else 0.0), i))
    picked = [i for i in ranked[:4] if i < len(mc) and mc[i] >= 0.055]
    if not picked and ranked:
        picked = [ranked[0]]
    return picked


def name_cluster(members: Sequence[Dict[str, Any]], exclude: Optional[set] = None,
                 kind: str = 'like') -> str:
    """给簇起一个偏意境的中文风格名；喜欢/避雷分词语气，多处撞名时换词组避免「其二」。"""
    vocab = _MOOD_DISLIKE if kind == 'dislike' else _MOOD
    fallback = '听感不合' if kind == 'dislike' else '随性听感'
    picks = _concept_picks(members)
    first = vocab[_KEYS[picks[0]]] if picks else fallback
    second = ''
    if len(picks) >= 2:
        mc = _mean_concepts(members)
        if mc[picks[1]] >= max(0.075, 0.55 * mc[picks[0]]):
            second = vocab[_KEYS[picks[1]]]
    vibe = _profile_vibe(members, kind)
    if not second:
        second = vibe or ('越听越不合' if kind == 'dislike' else '随心流淌')
    base = '%s · %s' % (first, second)
    exclude = exclude or set()
    if base not in exclude:
        return base
    # 撞名：先换概念词，再换气质词组
    for i in _concept_picks(members) + list(range(len(_KEYS))):
        if i < 0 or i >= len(_KEYS):
            continue
        for phrase in (vocab[_KEYS[i]], _MOOD[_KEYS[i]]):
            if phrase == first:
                continue
            alt = '%s · %s' % (first, phrase)
            if alt not in exclude:
                return alt
            alt2 = '%s · %s' % (phrase, second)
            if alt2 not in exclude:
                return alt2
    vibes = _DISLIKE_VIBES if kind == 'dislike' else _LIKE_VIBES
    for v in vibes:
        alt = '%s · %s' % (first, v)
        if alt not in exclude:
            return alt
    for sfx in _NAME_SUFFIX:
        alt = '%s（%s）' % (base, sfx)
        if alt not in exclude:
            return alt
    return base


def describe_cluster(members: Sequence[Dict[str, Any]], kind: str, name: str,
                     keywords: Optional[Sequence[str]] = None) -> str:
    vocab = _MOOD_DISLIKE if kind == 'dislike' else _MOOD
    picks = _concept_picks(members)
    vibe = _profile_vibe(members, kind)
    kws: List[str] = []
    for i in picks[:2]:
        if 0 <= i < len(_KEYS):
            kws.append(vocab[_KEYS[i]])
    if vibe and vibe not in kws:
        kws.append(vibe)
    if keywords is not None:
        keywords[:] = kws[:3]
    a = kws[0] if kws else (name or ('听感不顺' if kind == 'dislike' else '听感舒服'))
    b = kws[1] if len(kws) > 1 else (vibe or '很有氛围')
    if kind == 'dislike':
        return '主要带着「%s」和「%s」的味道，%s；这类歌你通常不太来电。' % (a, b, vibe or '听着不太舒服')
    return '像是「%s」和「%s」揉在一起的感觉，%s；这是你反复打星偏爱的风格。' % (a, b, vibe or '听着很舒服')


# ---------------------------------------------------------------------------
# 相似度与打分
# ---------------------------------------------------------------------------

def _active_clusters(weights: Dict[str, Any], which: str = 'like') -> List[Dict[str, Any]]:
    key = 'clusters' if which == 'like' else 'negClusters'
    out = []
    for c in weights.get(key) or []:
        if not isinstance(c, dict):
            continue
        if not (c.get('members') or []):
            continue
        out.append(c)
    return out


def _all_anchors(weights: Dict[str, Any], kind: str = 'like') -> List[Dict[str, Any]]:
    key = 'clusters' if kind == 'like' else 'negClusters'
    loose_key = 'looseLikes' if kind == 'like' else 'looseDislikes'
    out: List[Dict[str, Any]] = []
    seen = set()
    for c in weights.get(key) or []:
        if not isinstance(c, dict):
            continue
        for m in c.get('members') or []:
            fp = str(m.get('fp') or '')
            if not fp or fp in seen:
                continue
            seen.add(fp)
            out.append(m)
    for m in weights.get(loose_key) or []:
        if not isinstance(m, dict):
            continue
        fp = str(m.get('fp') or '')
        if not fp or fp in seen:
            continue
        seen.add(fp)
        out.append(m)
    return out


def _cached_dot(qv: Sequence[float], v: Sequence[float], cache: Optional[Dict[int, float]]) -> float:
    """对同一 qv 反复计算与同一成员向量的内积时复用结果（不改数值，只省重复计算）。"""
    if cache is None:
        return _dot(qv, v)
    key = id(v)
    got = cache.get(key)
    if got is None:
        got = _dot(qv, v)
        cache[key] = got
    return got


def _anchor_knn_sim(qv: Sequence[float], anchors: Sequence[Dict[str, Any]],
                    exclude_fp: Optional[str] = None, knn_k: int = KNN_K,
                    sim_cache: Optional[Dict[int, float]] = None) -> float:
    if not qv or not anchors:
        return 0.0
    sims: List[Tuple[float, float]] = []
    for m in anchors:
        if exclude_fp and m.get('fp') == exclude_fp:
            continue
        v = m.get('v') or []
        if len(v) != len(qv):
            continue
        sims.append((_cached_dot(qv, v, sim_cache), float(m.get('w') or 1.0)))
    if not sims:
        return 0.0
    sims.sort(key=lambda x: x[0], reverse=True)
    top = sims[:max(1, min(knn_k, len(sims)))]
    s_max = top[0][0]
    num = den = 0.0
    for s, w in top:
        wk = w * math.exp(10.0 * (s - s_max))
        num += wk * s
        den += wk
    return num / den if den > 0 else s_max


def _cluster_sim(cluster: Dict[str, Any], qv: Sequence[float], exclude_fp: Optional[str] = None,
                 knn_k: int = KNN_K, sim_cache: Optional[Dict[int, float]] = None) -> float:
    members = cluster.get('members') or []
    if not members or not qv:
        return 0.0
    centroid = cluster.get('centroid') or _centroid(members)
    sims: List[Tuple[float, float]] = []
    for m in members:
        if exclude_fp and m.get('fp') == exclude_fp:
            continue
        v = m.get('v') or []
        if len(v) != len(qv):
            continue
        sims.append((_cached_dot(qv, v, sim_cache), float(m.get('w') or 1.0)))
    if not sims:
        return 0.0
    sims.sort(key=lambda x: x[0], reverse=True)
    top = sims[:max(1, min(knn_k, len(sims)))]
    s_max = top[0][0]
    num = den = 0.0
    for s, w in top:
        wk = w * math.exp(10.0 * (s - s_max))
        num += wk * s
        den += wk
    s_knn = num / den if den > 0 else s_max
    return 0.62 * s_knn + 0.38 * _cached_dot(qv, centroid, sim_cache)


def _evidence_prepared(qv: Sequence[float], clusters: Sequence[Dict[str, Any]],
                       anchors: Sequence[Dict[str, Any]], exclude_fp: Optional[str] = None,
                       knn_k: int = KNN_K) -> Tuple[float, float, float, Optional[Dict[str, Any]]]:
    # 簇内成员本身就是 anchors 的子集：同一 qv 与同一成员向量的内积只算一次，
    # 同时供各簇的 knn 相似度与 anchor_knn_sim 使用。排序、加权与数值运算顺序不变。
    sim_cache: Dict[int, float] = {}
    best_c, theme = None, 0.0
    for c in clusters:
        s = _cluster_sim(c, qv, exclude_fp=exclude_fp, knn_k=knn_k, sim_cache=sim_cache)
        if s > theme:
            theme, best_c = s, c
    indiv = _anchor_knn_sim(qv, anchors, exclude_fp=exclude_fp, knn_k=knn_k, sim_cache=sim_cache)
    combined = max(theme, indiv * INDIV_FACTOR)
    return theme, indiv, combined, best_c


def _evidence(weights: Dict[str, Any], qv: Sequence[float], which: str,
              exclude_fp: Optional[str] = None, knn_k: int = KNN_K):
    clusters = _active_clusters(weights, which)
    anchors = _all_anchors(weights, which)
    return _evidence_prepared(qv, clusters, anchors, exclude_fp=exclude_fp, knn_k=knn_k)


def _vote_from_scores(ls: float, ds: float, thresholds: Dict[str, Any],
                      has_like: bool, has_dislike: bool) -> str:
    t_l = float(thresholds.get('tLike') or DEFAULT_TLIKE)
    t_d = float(thresholds.get('tDislike') or DEFAULT_TDISLIKE)
    margin = max(0.0, float(thresholds.get('margin') if thresholds.get('margin') is not None else DEFAULT_MARGIN))
    # 对称边界：喜欢与不喜欢都必须比对方高出校准出的 margin 才给出硬判定；中间带一律待定。
    # 旧版用非对称容差（👎 需 ≥2% 反超，👍 却允许被反超 2%），两簇相似度接近时会导致
    # 差评曲目普遍落入“差评只高一点点”的死区并反被判成 👍；对称写法保证 ds > ls 时绝不投喜欢。
    if has_dislike and ds >= t_d and (not has_like or (ds - ls) >= margin):
        return 'disliked'
    if has_like and ls >= t_l and (not has_dislike or (ls - ds) >= margin):
        return 'liked'
    return 'uncertain'


def _sigmoid(z: float) -> float:
    if z >= 30:
        return 1.0
    if z <= -30:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


def score_taste(weights: Dict[str, Any], qv: Sequence[float],
                knn_k: Optional[int] = None) -> Dict[str, Any]:
    """对查询曲目打分：返回 vote / 分数 / 命中的风格簇或个体证据 / 自然语言解释。"""
    k = int(knn_k or weights.get('knnK') or KNN_K)
    th = weights.get('thresholds') or {}
    like_cs = _active_clusters(weights, 'like')
    neg_cs = _active_clusters(weights, 'negClusters')
    like_anchors = _all_anchors(weights, 'like')
    neg_anchors = _all_anchors(weights, 'dislike')
    lt, li, ls, best_l = _evidence_prepared(qv, like_cs, like_anchors, knn_k=k)
    dt, di, ds, best_d = _evidence_prepared(qv, neg_cs, neg_anchors, knn_k=k)
    has_like = bool(like_anchors)
    has_dislike = bool(neg_anchors)
    # 原始语义空间余弦相似度直接判定：100 标签 + 753 音色嵌入本身就带绝对语义尺度
    # （同风格通常 0.85+，跨风格 0.2~0.5），不再按曲库背景做相对 z 换算——
    # 否则曲库里普通歌和喜欢的歌同风格时，会把真正喜欢的歌也压成“待定”。
    vote = _vote_from_scores(ls, ds, th, has_like, has_dislike)

    t_l = float(th.get('tLike') or DEFAULT_TLIKE)
    t_d = float(th.get('tDislike') or DEFAULT_TDISLIKE)
    margin_th = max(0.0, float(th.get('margin') if th.get('margin') is not None else DEFAULT_MARGIN))
    temp = TEMP
    # 展示概率必须与最终投票一致：两类证据都存在时，用「领先另一边多少」映射成互补概率，
    # 避免出现“不喜欢 91 分却投喜欢”的矛盾观感；待定则明确显示 50/50。
    if has_like and has_dislike:
        if vote == 'liked':
            lp = _sigmoid(((ls - ds) - margin_th) / temp)
            dp = 1.0 - lp
        elif vote == 'disliked':
            dp = _sigmoid(((ds - ls) - margin_th) / temp)
            lp = 1.0 - dp
        else:
            lp = dp = 0.5
    elif has_like:
        lp = _sigmoid((ls - t_l) / temp)
        dp = 0.0
    elif has_dislike:
        dp = _sigmoid((ds - t_d) / temp)
        lp = 0.0
    else:
        lp = dp = 0.0

    # 解释来源：簇主题证据占优 → 引用成熟风格名；个体证据占优 → 如实说明未成风格。
    theme_l = lt if best_l else 0.0
    theme_d = dt if best_d else 0.0
    indiv_l = li * INDIV_FACTOR
    indiv_d = di * INDIV_FACTOR
    l_name = str(best_l.get('name') or '') if best_l else ''
    d_name = str(best_d.get('name') or '') if best_d else ''
    l_from_cluster = bool(best_l) and theme_l >= indiv_l - 0.025
    d_from_cluster = bool(best_d) and theme_d >= indiv_d - 0.025

    cluster_id = ''
    cluster_name = ''
    cluster_status = ''
    competing = ''
    if vote == 'liked':
        if best_l and l_from_cluster:
            explain = '像你平时偏爱的「%s」这一类，整体很对你的胃口' % l_name
            explain_kind = 'like'
            cluster_id = str(best_l.get('id') or '')
            cluster_name = l_name
            cluster_status = str(best_l.get('status') or 'formal')
            if best_d and d_from_cluster:
                competing = d_name
        else:
            explain = '像你之前很喜欢的几首歌那种感觉，还没形成固定风格'
            explain_kind = 'individual'
    elif vote == 'disliked':
        if best_d and d_from_cluster:
            explain = '更接近你平时不太来电的「%s」这一类，所以暂时不推荐' % d_name
            explain_kind = 'dislike'
            cluster_id = str(best_d.get('id') or '')
            cluster_name = d_name
            cluster_status = str(best_d.get('status') or 'formal')
            competing = l_name if best_l else ''
        else:
            explain = '更像你之前划掉不喜欢的那几首歌那种感觉，还没形成固定风格'
            explain_kind = 'individual'
    else:
        if best_l and l_from_cluster and theme_l >= theme_d:
            explain = '还没找到特别贴合的品味类型，最接近「%s」，但还拿不准' % l_name
            explain_kind = 'uncertain'
            cluster_id = str(best_l.get('id') or '')
            cluster_name = l_name
            cluster_status = str(best_l.get('status') or 'formal')
        elif best_d and d_from_cluster and theme_d > theme_l:
            explain = '还没找到特别贴合的品味类型，最接近「%s」，但还拿不准' % d_name
            explain_kind = 'uncertain'
            cluster_id = str(best_d.get('id') or '')
            cluster_name = d_name
            cluster_status = str(best_d.get('status') or 'formal')
        elif has_like or has_dislike:
            explain = '有点像你收藏里的几首歌，但还没形成固定风格，先保持待定'
            explain_kind = 'uncertain'
        else:
            explain = '你的口味模型还在积累中，多打几首歌的星会越来越准'
            explain_kind = 'uncertain'

    return {
        'vote': vote,
        'likeScore': round(lp * 100.0, 1), 'dislikeScore': round(dp * 100.0, 1),
        'styleMatch': round(lp * 100.0, 1),
        'clusterId': cluster_id, 'clusterName': cluster_name, 'clusterStatus': cluster_status,
        'explainKind': explain_kind, 'explain': explain, 'competingName': competing,
        'tasteMargin': round(ls - ds, 4),
        'rawSim': round(max(ls, ds), 4),
    }


# ---------------------------------------------------------------------------
# 训练：个体锚点保留 + 保守成簇 + 自动拆分/合并/解散
# ---------------------------------------------------------------------------

def _new_cluster(cid: int, kind: str, members: List[Dict[str, Any]], vtag: str,
                 name: str = '') -> Dict[str, Any]:
    c = {
        'id': '%s%d' % ('c' if kind == 'like' else 'd', cid), 'kind': kind,
        'name': name, 'autoName': name, 'userNamed': False, 'status': 'formal',
        'members': members, 'description': '', 'keywords': [],
        'createdV': vtag, 'changedV': vtag, 'lastAction': 'new',
    }
    _recompute(c)
    return c


def _recompute(c: Dict[str, Any]) -> None:
    c['centroid'] = _centroid(c.get('members') or [])
    c['cohesion'] = round(_cohesion(c.get('members') or [], c['centroid']), 4)


def _next_num(weights: Optional[Dict[str, Any]]) -> int:
    try:
        n = int((weights or {}).get('nextId') or 0)
    except Exception:
        n = 0
    if n <= 0:
        ids = [str(c.get('id') or '') for k in ('clusters', 'negClusters') for c in ((weights or {}).get(k) or [])]
        nums = [int(''.join(ch for ch in s if ch.isdigit()) or 0) for s in ids]
        n = (max(nums) + 1) if nums else 1
    return n


def _two_split(members: List[Dict[str, Any]]) -> Optional[Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]:
    if len(members) < SPLIT_MIN_MEMBERS:
        return None
    vecs = [m.get('v') or [] for m in members]
    ws = [float(m.get('w') or 1.0) for m in members]
    cents, assign = pref_models._spherical_kmeans(vecs, ws, 2)
    if not cents or len(cents) < 2:
        return None
    g0 = [members[i] for i in range(len(members)) if assign[i] == 0]
    g1 = [members[i] for i in range(len(members)) if assign[i] == 1]
    if len(g0) < SPLIT_MIN_CHILD or len(g1) < SPLIT_MIN_CHILD:
        return None
    c0, c1 = _centroid(g0), _centroid(g1)
    if _dot(c0, c1) > SPLIT_MAX_BETWEEN:
        return None
    old_coh = _cohesion(members, _centroid(members))
    new_coh = 0.0
    wsum = sum(ws) or 1.0
    for grp, cent in ((g0, c0), (g1, c1)):
        gw = sum(float(m.get('w') or 1.0) for m in grp)
        new_coh += (gw / wsum) * _cohesion(grp, cent)
    if new_coh - old_coh < SPLIT_GAIN:
        return None
    return g0, g1


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    n = len(sorted_vals)
    if n <= 0:
        return 0.0
    if n == 1:
        return float(sorted_vals[0])
    pos = max(0.0, min(1.0, q)) * (n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    frac = pos - lo
    return float(sorted_vals[lo]) * (1.0 - frac) + float(sorted_vals[hi]) * frac


def _robust_center_scale(vals: Sequence[float]) -> Tuple[float, float]:
    xs = sorted(float(x) for x in vals)
    if len(xs) < 3:
        return 0.0, 1.0
    med = _percentile(xs, 0.5)
    iqr = _percentile(xs, 0.75) - _percentile(xs, 0.25)
    # 稳健标准差，并设下限避免极窄分布把 z 放大到失真
    return med, max(0.08, iqr / 1.349)


def _pair_vote(pair: Tuple[float, float], th: Dict[str, float], has_l: bool, has_d: bool) -> str:
    return _vote_from_scores(float(pair[0]), float(pair[1]), th, has_l, has_d)


def _calibrate(likes: List[Dict[str, Any]], dislikes: List[Dict[str, Any]],
               like_clusters: List[Dict[str, Any]], neg_clusters: List[Dict[str, Any]],
               knn_k: int = KNN_K, bg_vecs: Optional[List[Sequence[float]]] = None
               ) -> Tuple[Dict[str, float], Dict[str, Any]]:
    """留一法校准原生语义空间的绝对相似度阈值与对称间隔。

    - 喜欢/不喜欢分别在自己的同类留一证据上选阈值（尽量覆盖同类，允许少量因没有同类
      证据而落空）；同时出现的两边证据必须拉开 margin 才下硬判定，中间带与证据弱时待定。
    - 背景歌只用于自检统计（看普通曲库歌里有多少仍保持待定），不参与阈值归一化：
      普通歌若本来就像某个喜欢簇，模型判喜欢是合理的，不应为了制造待定而把它压下去。
    """
    pos_pairs: List[Tuple[float, float]] = []
    for m in likes:
        qv = m.get('v') or []
        _, _, ls, _ = _evidence_prepared(qv, like_clusters, likes, exclude_fp=m.get('fp') or '', knn_k=knn_k)
        _, _, ds, _ = _evidence_prepared(qv, neg_clusters, dislikes, knn_k=knn_k)
        pos_pairs.append((ls, ds))
    neg_pairs: List[Tuple[float, float]] = []
    for m in dislikes:
        qv = m.get('v') or []
        _, _, ls, _ = _evidence_prepared(qv, like_clusters, likes, knn_k=knn_k)
        _, _, ds, _ = _evidence_prepared(qv, neg_clusters, dislikes, exclude_fp=m.get('fp') or '', knn_k=knn_k)
        neg_pairs.append((ls, ds))

    bg_pairs: List[Tuple[float, float]] = []
    for v in (bg_vecs or []):
        if not v:
            continue
        try:
            _, _, ls, _ = _evidence_prepared(v, like_clusters, likes, knn_k=knn_k)
            _, _, ds, _ = _evidence_prepared(v, neg_clusters, dislikes, knn_k=knn_k)
        except Exception:
            continue
        bg_pairs.append((ls, ds))

    def candidates(vals: List[float], dflt: float) -> List[float]:
        ss = sorted(vals)
        out = {round(dflt, 2)}
        if ss:
            for q in (0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
                out.add(round(_percentile(ss, q), 3))
        for t in (0.42, 0.50, 0.56, 0.62, 0.68, 0.74, 0.78, 0.82, 0.86, 0.90):
            out.add(t)
        return sorted(out)

    like_vals = [p[0] for p in pos_pairs] + [p[0] for p in neg_pairs]
    dis_vals = [p[1] for p in pos_pairs] + [p[1] for p in neg_pairs]
    t_l_cands = candidates(like_vals, DEFAULT_TLIKE) if pos_pairs else [DEFAULT_TLIKE]
    t_d_cands = candidates(dis_vals, DEFAULT_TDISLIKE) if neg_pairs else [DEFAULT_TDISLIKE]
    margins = [0.03, 0.06, 0.10, 0.15, 0.20, 0.28]

    has_l = bool(pos_pairs)
    has_d = bool(neg_pairs)

    # 原实现把每个候选阈值组合逐对调用 _pair_vote 3~4 次（117 首 + 背景池 × 上千组合
    # ≈ 百万次 Python 调用）。这里把每一对 (ls, ds) 编码成位图，阈值比较和计数全部
    # 交给 C 级 int 位运算 + bit_count；判定条件和优先级与原 _vote_from_scores 完全一致。
    def _ge_mask(vals: Sequence[float], t: float) -> int:
        m = 0
        bit = 1
        for v in vals:
            if v >= t:
                m |= bit
            bit <<= 1
        return m

    def _popcount(x: int) -> int:
        try:
            return x.bit_count()
        except AttributeError:  # pragma: no cover - Python < 3.8 兼容
            return bin(x).count('1')

    pos_l = [p[0] for p in pos_pairs]
    pos_d = [p[1] for p in pos_pairs]
    neg_l = [p[0] for p in neg_pairs]
    neg_d = [p[1] for p in neg_pairs]
    bg_l = [p[0] for p in bg_pairs]
    bg_d = [p[1] for p in bg_pairs]
    pos_like_t = {t: _ge_mask(pos_l, t) for t in t_l_cands}
    pos_d_td = {t: _ge_mask(pos_d, t) for t in t_d_cands}
    neg_l_t = {t: _ge_mask(neg_l, t) for t in t_l_cands} if has_l else {}
    neg_d_td = {t: _ge_mask(neg_d, t) for t in t_d_cands}
    bg_l_t = {t: _ge_mask(bg_l, t) for t in t_l_cands}
    bg_d_td = {t: _ge_mask(bg_d, t) for t in t_d_cands}
    if has_d:
        pos_like_mg = {mg: _ge_mask([a - b for a, b in zip(pos_l, pos_d)], mg) for mg in margins}
        pos_dis_mg = {mg: _ge_mask([b - a for a, b in zip(pos_l, pos_d)], mg) for mg in margins}
        bg_like_mg = {mg: _ge_mask([a - b for a, b in zip(bg_l, bg_d)], mg) for mg in margins}
        bg_dis_mg = {mg: _ge_mask([b - a for a, b in zip(bg_l, bg_d)], mg) for mg in margins}
    else:
        pos_like_mg = pos_dis_mg = {}
        bg_like_mg = bg_dis_mg = {}
    if has_l:
        neg_like_mg = {mg: _ge_mask([a - b for a, b in zip(neg_l, neg_d)], mg) for mg in margins}
        neg_dis_mg = {mg: _ge_mask([b - a for a, b in zip(neg_l, neg_d)], mg) for mg in margins}
    else:
        neg_like_mg = neg_dis_mg = {}
    total_bg = len(bg_pairs)
    pos_den = max(1, len(pos_pairs))
    neg_den = max(1, len(neg_pairs))

    best = (DEFAULT_TLIKE, DEFAULT_TDISLIKE, DEFAULT_MARGIN)
    best_score = -1e9
    if pos_pairs or neg_pairs:
        for tl in t_l_cands:
            pos_like_base = pos_like_t[tl]
            neg_like_base = neg_l_t[tl] if has_l else 0
            bg_like_base = bg_l_t[tl]
            for td in t_d_cands:
                pos_d_mask = pos_d_td[td]
                neg_d_mask = neg_d_td[td]
                bg_d_mask = bg_d_td[td]
                for mg in margins:
                    if has_d:
                        pos_dis = pos_d_mask & pos_dis_mg[mg]
                        pos_like = pos_like_base & pos_like_mg[mg] & ~pos_dis
                    else:
                        pos_dis = 0
                        pos_like = pos_like_base
                    if has_l:
                        neg_dis = neg_d_mask & neg_dis_mg[mg]
                        neg_like = neg_like_base & neg_like_mg[mg] & ~neg_dis
                    else:
                        neg_dis = neg_d_mask
                        neg_like = 0
                    lr = _popcount(pos_like) / pos_den
                    dr = _popcount(neg_dis) / neg_den
                    l_wrong = _popcount(pos_dis) / pos_den
                    d_wrong = _popcount(neg_like) / neg_den
                    recall_term = (lr if pos_pairs else 1.0) + (dr if neg_pairs else 1.0)
                    sc = recall_term - 2.0 * (l_wrong + d_wrong)
                    if pos_pairs:
                        sc -= 0.8 * max(0.0, 0.80 - lr)
                    if neg_pairs:
                        sc -= 0.8 * max(0.0, 0.80 - dr)
                    if total_bg:
                        bg_dis = bg_d_mask & bg_dis_mg[mg]
                        bg_like = bg_like_base & bg_like_mg[mg] & ~bg_dis
                        bg_unc = (total_bg - _popcount(bg_dis | bg_like)) / float(total_bg)
                    else:
                        bg_unc = 0.0
                    # 轻惩罚阈值漂移与过大 margin，避免只有少量样本时把门槛推到极端
                    sel = sc - 0.004 * abs(tl - 0.66) - 0.004 * abs(td - 0.66) - 0.015 * mg - 0.0 * bg_unc
                    if sel > best_score + 1e-9 or (abs(sel - best_score) <= 1e-9 and
                                                  (tl, td, -mg) < (best[0], best[1], -best[2])):
                        best_score, best = sel, (tl, td, mg)
    th = {'tLike': round(float(best[0]), 3), 'tDislike': round(float(best[1]), 3),
          'margin': round(float(best[2]), 3), 'mode': 'raw'}
    lr = sum(1 for p in pos_pairs if _pair_vote(p, th, True, has_d) == 'liked') / max(1, len(pos_pairs))
    mr = sum(1 for p in pos_pairs if _pair_vote(p, th, True, has_d) == 'disliked') / max(1, len(pos_pairs))
    dr = sum(1 for p in neg_pairs if _pair_vote(p, th, has_l, True) == 'disliked') / max(1, len(neg_pairs))
    fr = sum(1 for p in neg_pairs if _pair_vote(p, th, has_l, True) == 'liked') / max(1, len(neg_pairs))
    lu = sum(1 for p in pos_pairs if _pair_vote(p, th, True, has_d) == 'uncertain') / max(1, len(pos_pairs))
    du = sum(1 for p in neg_pairs if _pair_vote(p, th, has_l, True) == 'uncertain') / max(1, len(neg_pairs))
    bg_unc = 0.0
    bg_like = 0.0
    bg_dis = 0.0
    if bg_pairs:
        bg_unc = sum(1 for p in bg_pairs if _pair_vote(p, th, True, True) == 'uncertain') / len(bg_pairs)
        bg_like = sum(1 for p in bg_pairs if _pair_vote(p, th, True, True) == 'liked') / len(bg_pairs)
        bg_dis = sum(1 for p in bg_pairs if _pair_vote(p, th, True, True) == 'disliked') / len(bg_pairs)
    check = {
        'likeRecall': round(lr, 3), 'likeMisjudgedAsDislike': round(mr, 3),
        'dislikeRecall': round(dr, 3), 'dislikeMisjudgedAsLike': round(fr, 3),
        'likeUncertain': round(lu, 3), 'dislikeUncertain': round(du, 3),
        'bgUncertainRate': round(bg_unc, 3), 'bgLikeRate': round(bg_like, 3),
        'bgDislikeRate': round(bg_dis, 3),
        'posPairs': len(pos_pairs), 'negPairs': len(neg_pairs), 'bgPairs': len(bg_pairs),
        'mode': 'raw',
    }
    return th, check


def recalibrate(weights: Dict[str, Any]) -> Tuple[Dict[str, float], Dict[str, Any]]:
    likes = _all_anchors(weights, 'like')
    dislikes = _all_anchors(weights, 'dislike')
    like_cs = _active_clusters(weights, 'like')
    neg_cs = _active_clusters(weights, 'negClusters')
    th, check = _calibrate(likes, dislikes, like_cs, neg_cs,
                           knn_k=int(weights.get('knnK') or KNN_K))
    if not dislikes:
        check.setdefault('dislikeRecall', 0.0)
    weights['thresholds'] = th
    return th, check


def _local_support(member: Dict[str, Any], cluster: Dict[str, Any]) -> float:
    best = 0.0
    v = member.get('v') or []
    for mm in cluster.get('members') or []:
        mv = mm.get('v') or []
        if len(mv) != len(v):
            continue
        s = _dot(v, mv)
        if s > best:
            best = s
    return best


def _adaptive_thresholds(members: List[Dict[str, Any]]) -> Tuple[float, float]:
    """按当前用户同类曲目的相似度分布标定成簇连接/内聚门槛（q75 钳位在 0.62..0.82）。

    原生 MusicNN 100 标签 + 音色嵌入空间里，同风格通常 0.85+、跨风格 0.2~0.5；
    仍取同类锚点上四分位自适应并限幅在保守区间，避免小众或跨度大的曲库长不出簇。
    """
    vecs = [m.get('v') or [] for m in members if len(m.get('v') or []) >= 8]
    # 防止大曲库 O(n^2) 采样拖慢手机训练：超过 140 首时用确定性等距子集估计阈值
    if len(vecs) > 140:
        step = len(vecs) / 140.0
        vecs = [vecs[int(i * step)] for i in range(140)]
    sims: List[float] = []
    for i in range(len(vecs)):
        for j in range(i + 1, len(vecs)):
            if len(vecs[i]) == len(vecs[j]):
                sims.append(_dot(vecs[i], vecs[j]))
    if len(sims) < 2:
        return NEW_CLUSTER_LINK_T, NEW_CLUSTER_COHESION
    sims.sort()
    q = sims[min(len(sims) - 1, int(round(0.75 * (len(sims) - 1))))]
    link = max(0.62, min(0.82, float(q)))
    coh = max(0.58, link - 0.04)
    return round(link, 4), round(coh, 4)


def _grow_clusters(pool: List[Dict[str, Any]], kind: str, existing: List[Dict[str, Any]],
                   next_id: int, vtag: str, changes: Dict[str, Any],
                   link_t: float = NEW_CLUSTER_LINK_T,
                   cohesion_t: float = NEW_CLUSTER_COHESION) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    """从零散池里保守长出新风格簇：需 ≥4 首互相贴近、内部内聚、且与已有风格明显分得开。"""
    out: List[Dict[str, Any]] = []
    remaining = sorted([m for m in pool if (m.get('v') or [])], key=lambda m: str(m.get('fp') or ''))
    while len(remaining) >= NEW_CLUSTER_MIN and len(existing) + len(out) < MAX_CLUSTERS:
        best_key = None
        best_group: Optional[List[Dict[str, Any]]] = None
        for i, seed in enumerate(remaining):
            sv = seed.get('v') or []
            group = [m for m in remaining
                     if m is seed or (len(m.get('v') or []) == len(sv) and _dot(sv, m.get('v') or []) >= link_t)]
            if len(group) < NEW_CLUSTER_MIN:
                continue
            cent = _centroid(group)
            coh = _cohesion(group, cent)
            if coh < cohesion_t:
                continue
            sep = max([_dot(cent, c.get('centroid') or []) for c in (existing + out)] or [0.0])
            if sep > SEPARATION_MAX:
                continue
            key = (round(coh, 6), len(group), -i)
            if best_key is None or key > best_key:
                best_key, best_group = key, group
        if not best_group:
            break
        fps = {str(m.get('fp') or '') for m in best_group}
        remaining = [m for m in remaining if str(m.get('fp') or '') not in fps]
        c = _new_cluster(next_id, kind, best_group, vtag)
        next_id += 1
        out.append(c)
        changes['newClusters'] = int(changes.get('newClusters') or 0) + 1
    return out, remaining, next_id


def _avg_linkage_groups(members: List[Dict[str, Any]],
                        link_t: float = CLUSTER_AVG_LINK_T) -> Tuple[List[List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """从零重新聚类：确定性平均层次聚类 + 最小簇规模约束，不沿用任何旧簇成员骨架。

    平均连接（average linkage）只有在两簇成员的平均余弦相似度仍达到阈值时才合并，既不靠单点
    链式吞并，也不会被单个大群体的高相似度阈值提走。平均相似度低于阈值的簇自然断开。
    """
    n = len(members)
    if n < NEW_CLUSTER_MIN:
        return [], list(members)
    vecs = [m.get('v') or [] for m in members]
    sims: Dict[Tuple[int, int], float] = {}
    for i in range(n):
        vi = vecs[i]
        for j in range(i + 1, n):
            vj = vecs[j]
            sims[(i, j)] = _dot(vi, vj) if (vi and len(vi) == len(vj)) else 0.0
    groups: Dict[int, List[int]] = {i: [i] for i in range(n)}
    sizes: Dict[int, int] = {i: 1 for i in range(n)}
    active = set(range(n))
    while len(active) > 1:
        best: Optional[Tuple[float, int, int]] = None
        al = sorted(active)
        for ai in range(len(al)):
            a = al[ai]
            for bi in range(ai + 1, len(al)):
                b = al[bi]
                key = (a, b) if a < b else (b, a)
                sim = sims.get(key, 0.0)
                if sim < link_t:
                    continue
                if best is None or sim > best[0] + 1e-12 or (
                        abs(sim - best[0]) <= 1e-12 and key < (best[1], best[2])):
                    best = (sim, key[0], key[1])
        if best is None:
            break
        _sim, a, b = best
        sa, sb = sizes[a], sizes[b]
        olda = {c: sims[(min(a, c), max(a, c))] for c in active if c not in (a, b)}
        oldb = {c: sims[(min(b, c), max(b, c))] for c in active if c not in (a, b)}
        groups[a] = groups[a] + groups[b]
        sizes[a] = sa + sb
        del groups[b]
        del sizes[b]
        active.remove(b)
        for key in [key for key in sims if a in key or b in key]:
            del sims[key]
        for c in active:
            if c == a:
                continue
            new_sim = (sa * olda[c] + sb * oldb[c]) / float(sa + sb)
            sims[(min(a, c), max(a, c))] = new_sim
    out: List[List[Dict[str, Any]]] = []
    loose: List[Dict[str, Any]] = []
    for i in sorted(groups):
        mem = [members[k] for k in groups[i]]
        if len(mem) >= NEW_CLUSTER_MIN:
            out.append(mem)
        else:
            loose.extend(mem)
    out.sort(key=lambda g: (-len(g), min(str(m.get('fp') or '') for m in g)))
    loose.sort(key=lambda m: str(m.get('fp') or ''))
    return out, loose


def train_taste_map(samples: List[Dict[str, Any]],
                    prev_weights: Optional[Dict[str, Any]] = None,
                    vtag: str = '',
                    background: Optional[List[Dict[str, Any]]] = None,
                    require_fused: bool = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """训练品味模型：保留个体锚点，多模态融合从零重聚；风格由模型自决，人工只保留簇改名。

    require_fused=True 时强制要求 MusicNN + YAMNet 双引擎完整画像（0.16 生产主模型路径），
    缺任一侧会直接报错而不是静默退化。旧权重的簇成员只用于按成员重合度继承人工改名/审计，
    不再作为新簇的硬骨架携带。
    """
    prev_raw = prev_weights if isinstance(prev_weights, dict) else {}
    like_samples_raw = [s for s in samples if isinstance(s, dict) and s.get('kind') == 'like']
    dis_samples_raw = [s for s in samples if isinstance(s, dict) and s.get('kind') == 'dislike']

    def has_mn(s: Dict[str, Any]) -> bool:
        if pref_models.has_musicnn_profile(s.get('semantic')):
            return True
        rep = s.get('rep') or {}
        return bool(rep.get('nv') or rep.get('mx'))

    if require_fused:
        bad = [s for s in like_samples_raw + dis_samples_raw
               if not pref_models.has_musicnn_profile(s.get('semantic')) or
               not pref_models.has_yamnet_profile(_yamnet_of(s))]
        if bad:
            raise ValueError("有 %d 首曲目缺少完整的 MusicNN / YAMNet 特征，请确认两个听感引擎均已安装且音频可正常解码后重试" % len(bad))
    cand = [s for s in like_samples_raw + dis_samples_raw if has_mn(s)]
    fused_mode = bool(require_fused or (cand and all(
        pref_models.has_musicnn_profile(s.get('semantic')) and pref_models.has_yamnet_profile(_yamnet_of(s))
        for s in cand)))

    def usable(s: Dict[str, Any]) -> bool:
        if not isinstance(s, dict):
            return False
        if not has_mn(s):
            return False
        if fused_mode:
            return (pref_models.has_musicnn_profile(s.get('semantic')) and
                    pref_models.has_yamnet_profile(_yamnet_of(s)))
        sem = s.get('semantic')
        if isinstance(sem, dict) and len(sem.get('emb') or []) >= pref_models.EMB_DIM:
            return True
        rep = s.get('rep') or {}
        return bool(rep.get('nv') or rep.get('mx'))

    like_samples = [s for s in like_samples_raw if usable(s)]
    dis_samples = [s for s in dis_samples_raw if usable(s)]
    labeled_fps = {str(s.get('fingerprint') or '') for s in like_samples + dis_samples}
    bg_list = [b for b in (background or []) if isinstance(b, dict) and
               str(b.get('fingerprint') or '') not in labeled_fps]
    bg_list = bg_list[:160]
    sem_pool: List[Optional[Dict[str, Any]]] = []
    for s in like_samples + dis_samples:
        if isinstance(s.get('semantic'), dict):
            sem_pool.append(s.get('semantic'))
    for b in bg_list:
        if isinstance(b.get('semantic'), dict):
            sem_pool.append(b.get('semantic'))
    base_stats = pref_models.native_stats(sem_pool)
    stats = pref_models.fused_native_stats(base_stats, [_yamnet_of(s) for s in like_samples + dis_samples]) if fused_mode else base_stats
    likes = [_member_from_sample(s, 'like', stats) for s in like_samples]
    dislikes = [_member_from_sample(s, 'dislike', stats) for s in dis_samples]
    dis_fps = {m['fp'] for m in dislikes}
    likes = [m for m in likes if m['fp'] not in dis_fps]
    dis_map = {m['fp']: m for m in dislikes}
    bg_vecs: List[List[float]] = []
    for b in bg_list:
        v: List[float] = []
        if fused_mode:
            v = pref_models.build_taste_vector(
                b.get('semantic'), _yamnet_of(b), b.get('profile'), b.get('vec'), stats)
        elif stats is not None:
            v = pref_models.build_native(b.get('semantic') or {}, b.get('profile'), b.get('vec'), stats)
        else:
            rep = b.get('rep') or {}
            v = rep.get('nv') or rep.get('mx') or []
        if v and len(v) >= 8:
            bg_vecs.append(list(v))

    next_id = _next_num(prev_raw)
    retired_history: List[Dict[str, Any]] = list(prev_raw.get('retiredClusters') or [])[-40:]
    changes = {'newClusters': 0, 'merged': 0, 'split': 0, 'promoted': 0,
               'demoted': 0, 'retired': 0, 'joined': 0}

    # 旧权重（无论新/旧算法版本）只用于人工改名的成员重合迁移与流转审计，不再决定新簇成员。
    old_named: List[Tuple[str, str, set, str, str]] = []
    old_clusters: Dict[str, List[Dict[str, Any]]] = {'like': [], 'dislike': []}
    overrides_in = prev_raw.get('overrides') if isinstance(prev_raw.get('overrides'), dict) else {}
    override_names = dict(overrides_in.get('names') or {})
    for kind, key in (('like', 'clusters'), ('dislike', 'negClusters')):
        for oc in prev_raw.get(key) or []:
            if not isinstance(oc, dict):
                continue
            old_clusters[kind].append(oc)
            fps = {str(m.get('fp') or '') for m in (oc.get('members') or []) if m.get('fp')}
            if not fps:
                continue
            nm = ''
            if oc.get('userNamed') and oc.get('name'):
                nm = str(oc.get('name') or '').strip()
            if not nm and oc.get('id') and override_names.get(str(oc.get('id'))):
                nm = str(override_names.get(str(oc.get('id')))).strip()
            if nm:
                old_named.append((kind, nm, fps, str(oc.get('id') or ''), str(oc.get('autoName') or '')))

    like_groups, loose_likes = _avg_linkage_groups(likes)
    neg_groups, loose_dis = _avg_linkage_groups(dislikes)

    def make_clusters(groups: List[List[Dict[str, Any]]], kind: str) -> Tuple[List[Dict[str, Any]], int]:
        nonlocal next_id
        out: List[Dict[str, Any]] = []
        for g in groups[:MAX_CLUSTERS]:
            c = _new_cluster(next_id, kind, list(g), vtag)
            next_id += 1
            out.append(c)
        for g in groups[MAX_CLUSTERS:]:
            (loose_likes if kind == 'like' else loose_dis).extend(g)
        return out, next_id

    new_like, next_id = make_clusters(like_groups, 'like')
    new_neg, next_id = make_clusters(neg_groups, 'dislike')

    def merge_near_duplicates(cs: List[Dict[str, Any]], kind: str) -> None:
        while True:
            best_pair, best_sim = None, MERGE_T
            for i in range(len(cs)):
                for j in range(i + 1, len(cs)):
                    s_ij = _dot(cs[i].get('centroid') or [], cs[j].get('centroid') or [])
                    if s_ij >= best_sim:
                        best_sim, best_pair = s_ij, (cs[i], cs[j])
            if not best_pair:
                break
            a, b = best_pair
            if len(a.get('members') or []) < len(b.get('members') or []):
                a, b = b, a
            fp_a = {m['fp'] for m in a.get('members') or []}
            for m in b.get('members') or []:
                if m['fp'] not in fp_a:
                    a['members'].append(m)
                    fp_a.add(m['fp'])
            a['lastAction'] = 'merged'
            a['changedV'] = vtag
            _recompute(a)
            cs.remove(b)
            retired_history.append({'id': b.get('id'), 'kind': kind, 'name': b.get('name') or '',
                                    'count': len(b.get('members') or []), 'retiredV': vtag, 'reason': 'merged'})
            changes['merged'] += 1

    merge_near_duplicates(new_like, 'like')
    merge_near_duplicates(new_neg, 'dislike')

    # ---------- 人工改名按成员最大重合继承到新簇（即使旧大簇被拆分也落到主要子簇） ----------
    used_names = set()
    claimed_old_ids = set()
    overrides = {'names': {}}
    for kind, nm, fps, old_id, old_auto in old_named:
        if not nm:
            continue
        cs = new_like if kind == 'like' else new_neg
        best_c, best_ov = None, 0
        for c in cs:
            ov = len(fps & {m['fp'] for m in c.get('members') or []})
            if (ov > best_ov) or (ov == best_ov and ov > 0 and best_c is not None and
                                  len(c.get('members') or []) > len(best_c.get('members') or [])):
                best_ov, best_c = ov, c
        if best_c is not None and best_ov >= min(2, len(fps)) and nm not in used_names:
            # 人工改名跟着最大重合的新簇走；同时沿用旧簇 ID / 自动名，界面与 reset_name 才能稳定衔接
            if old_id and old_id not in claimed_old_ids and not any(
                    str(x.get('id') or '') == old_id for x in new_like + new_neg if x is not best_c):
                best_c['id'] = old_id
                claimed_old_ids.add(old_id)
            if old_auto:
                best_c['autoName'] = old_auto
            best_c['name'] = nm
            best_c['userNamed'] = True
            overrides['names'][best_c['id']] = nm
            used_names.add(nm)

    # ---------- 流转审计：按新旧簇成员重合标注 new/kept/joined/split/merged ----------
    for kind, cs in (('like', new_like), ('dislike', new_neg)):
        old_cs = old_clusters[kind]
        for c in cs:
            new_fps = {m['fp'] for m in c.get('members') or []}
            overlaps: List[Tuple[int, Dict[str, Any], set]] = []
            for oc in old_cs:
                ofps = {str(m.get('fp') or '') for m in (oc.get('members') or []) if m.get('fp')}
                ov = len(new_fps & ofps)
                if ov > 0:
                    overlaps.append((ov, oc, ofps))
            overlaps.sort(key=lambda x: (-x[0], str(x[1].get('id') or '')))
            if not overlaps or overlaps[0][0] < min(2, len(new_fps)):
                c['lastAction'] = 'new'
                changes['newClusters'] += 1
                continue
            ov, dom, dom_fps = overlaps[0]
            contributing_old = [x for x in overlaps if x[0] >= 2]
            if len(contributing_old) >= 2:
                c['lastAction'] = 'merged'
                changes['merged'] += 1
                continue
            # 旧簇的成员是否被分到别的多个新簇
            spread = 0
            for oc2 in old_cs:
                if oc2 is not dom:
                    continue
                ofps2 = {str(m.get('fp') or '') for m in (oc2.get('members') or []) if m.get('fp')}
                for other in cs:
                    if other is c:
                        continue
                    overlap2 = len(ofps2 & {m['fp'] for m in other.get('members') or []})
                    if overlap2 >= min(2, len(ofps2)):
                        spread += 1
                break
            if spread >= 1:
                c['lastAction'] = 'split'
                changes['split'] += 1
            elif new_fps - dom_fps:
                c['lastAction'] = 'joined'
                changes['joined'] += 1
            else:
                c['lastAction'] = 'kept'
        for oc in old_cs:
            ofps = {str(m.get('fp') or '') for m in (oc.get('members') or []) if m.get('fp')}
            if not ofps:
                continue
            best_ov = 0
            for c in cs:
                best_ov = max(best_ov, len(ofps & {m['fp'] for m in c.get('members') or []}))
            if best_ov < min(2, len(ofps)):
                retired_history.append({'id': oc.get('id'), 'kind': kind,
                                        'name': oc.get('name') or '', 'count': len(ofps),
                                        'retiredV': vtag, 'reason': 'repartitioned'})
                changes['retired'] += 1

    # ---------- 自动命名：人工改名保留；自动名全局不撞名 ----------
    all_cs = new_like + new_neg
    auto_used = set()
    for c in all_cs:
        if c.get('userNamed') and c.get('name'):
            if not c.get('autoName'):
                c['autoName'] = name_cluster(c.get('members') or [], exclude=used_names | auto_used, kind=c['kind'])
            auto_used.add(c['autoName'])
    for c in all_cs:
        if c.get('userNamed') and c.get('name'):
            continue
        nm = name_cluster(c.get('members') or [], exclude=used_names | auto_used, kind=c['kind'])
        c['autoName'] = nm
        c['name'] = nm
        used_names.add(nm)
        auto_used.add(nm)

    # ---------- 描述与气质关键词 ----------
    for c in all_cs:
        kws: List[str] = []
        c['description'] = describe_cluster(c.get('members') or [], c['kind'], c['name'], keywords=kws)
        c['keywords'] = kws

    # 清理训练期私有字段（概念 / 画像向量不进入持久权重）
    for m in likes:
        m.pop('_c', None)
        m.pop('_prof', None)
    for c in all_cs:
        for m in c.get('members') or []:
            m.pop('_c', None)
            m.pop('_prof', None)

    def clean_loose(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out, seen = [], set()
        for m in items:
            fp = str(m.get('fp') or '')
            if not fp or fp in seen:
                continue
            seen.add(fp)
            out.append({'fp': fp, 'w': m.get('w', 1.0), 'rating': int(m.get('rating') or 0),
                        'title': m.get('title') or '', 'artist': m.get('artist') or '',
                        'v': list(m.get('v') or [])})
        return out

    loose_likes = clean_loose(loose_likes)
    loose_dis = clean_loose(loose_dis)

    # ---------- 阈值校准（留一，排除查询自身） ----------
    likes_all = [m for c in new_like for m in (c.get('members') or [])] + loose_likes
    dis_all = [m for c in new_neg for m in (c.get('members') or [])] + loose_dis
    thresholds, self_check = _calibrate(
        likes_all, dis_all, new_like, new_neg, knn_k=KNN_K, bg_vecs=bg_vecs)
    if not dislikes:
        self_check.setdefault('dislikeRecall', 0.0)
    feat_dim = len((likes_all[0].get('v') if likes_all else []) or (dis_all[0].get('v') if dis_all else []) or [])
    native_mode = bool(stats is not None and feat_dim in (pref_models.NATIVE_DIM, pref_models.TASTE_FUSED_DIM))
    self_check['featureDim'] = int(feat_dim)
    self_check['nativeMode'] = bool(native_mode)
    self_check['multimodalMode'] = bool(fused_mode)
    self_check['engines'] = ['musicnn', 'yamnet'] if fused_mode else ['musicnn']
    link_t = CLUSTER_AVG_LINK_T

    weights = {
        'algo': TASTE_ALGO, 'modelArch': TASTE_ARCH,
        'clusters': new_like, 'negClusters': new_neg,
        'looseLikes': loose_likes, 'looseDislikes': loose_dis,
        'retiredClusters': retired_history[-40:],
        'thresholds': thresholds, 'knnK': KNN_K,
        'native': stats if native_mode else None,
        'nativeMode': bool(native_mode),
        'multimodalMode': bool(fused_mode),
        'featureVersion': pref_models.TASTE_FEATURE_VERSION if fused_mode else pref_models.FEATURE_VERSION,
        'engines': ['musicnn', 'yamnet'] if fused_mode else ['musicnn'],
        'clusterThresholds': {'likeLink': link_t, 'likeCohesion': link_t,
                              'negLink': link_t, 'negCohesion': link_t},
        'overrides': overrides, 'nextId': next_id,
        'trainedV': vtag,
        'n_in': (pref_models.TASTE_FUSED_DIM if fused_mode else
                 (pref_models.NATIVE_DIM if native_mode else pref_models.MAIN_IN_DIM)), 'n_hidden': 8,
        'acoustic_dim': pref_models.AC_DIM,
        'concept_dim': pref_models.YAMNET_TASTE_CONCEPT_DIM if fused_mode else pref_models.NATIVE_TAG_DIM,
    }
    meta_extra = {
        'algo': TASTE_ALGO, 'modelArch': TASTE_ARCH,
        'has_pos': bool(likes_all), 'has_neg': bool(dis_all),
        'n_pos': len(likes), 'n_neg': len(dislikes),
        'clusterCount': len(new_like), 'negClusterCount': len(new_neg),
        'looseLikeCount': len(loose_likes), 'looseDislikeCount': len(loose_dis),
        'seedCount': 0, 'disabledClusterCount': 0,
        'clusterSummary': [{
            'id': c['id'], 'kind': c.get('kind') or 'like', 'name': c.get('name') or '',
            'autoName': c.get('autoName') or '', 'userNamed': bool(c.get('userNamed')),
            'status': 'formal', 'count': len(c.get('members') or []),
            'cohesion': c.get('cohesion'), 'description': c.get('description') or '',
            'keywords': list(c.get('keywords') or []), 'lastAction': c.get('lastAction') or 'new',
        } for c in (new_like + new_neg)],
        'selfCheck': self_check,
        'changeSummary': changes,
        'thresholds': thresholds,
        'clusterThresholds': weights.get('clusterThresholds'),
        'embedding_dim': pref_models.EMB_DIM, 'embedding_dim_max': pref_models.EMB_DIM,
        'model_in_dim': weights.get('n_in'),
        'acoustic_dim': pref_models.AC_DIM,
        'concept_dim': weights.get('concept_dim'),
        'featureDim': self_check.get('featureDim'),
        'nativeMode': bool(self_check.get('nativeMode')),
        'multimodalMode': bool(fused_mode),
        'engines': ['musicnn', 'yamnet'] if fused_mode else ['musicnn'],
        'hidden_dim': 8,
        'semantic_version': 'musicnn-dual-tflite-1',
        'rep_feature_version': pref_models.TASTE_FEATURE_VERSION if fused_mode else pref_models.FEATURE_VERSION,
    }
    return weights, meta_extra


# ---------------------------------------------------------------------------
# 风格星图：把风格簇的听感距离投影成平面坐标（经典 MDS，纯标准库确定性）
# ---------------------------------------------------------------------------

def _power_eigen(B: List[List[float]], iters: int = 160) -> Tuple[float, List[float]]:
    n = len(B)
    if n == 0:
        return 0.0, []
    v = [math.cos(0.7 * (i + 1)) + 0.1 for i in range(n)]
    nv = math.sqrt(sum(x * x for x in v)) or 1.0
    v = [x / nv for x in v]
    lam = 0.0
    for _ in range(iters):
        w = [sum(B[i][j] * v[j] for j in range(n)) for i in range(n)]
        lam = sum(v[i] * w[i] for i in range(n))
        nw = math.sqrt(sum(x * x for x in w))
        if nw <= 1e-12:
            return 0.0, [0.0] * n
        v = [x / nw for x in w]
    # 符号确定性：绝对值最大的分量取正
    k = max(range(n), key=lambda i: abs(v[i]))
    if v[k] < 0:
        v = [-x for x in v]
    return max(0.0, lam), v


def mds_2d(vectors: Sequence[Sequence[float]]) -> List[Tuple[float, float]]:
    """经典多维缩放：输入单位向量，输出保留相对余弦距离的 2D 坐标，范围约 [-0.5, 0.5]。"""
    n = len(vectors)
    if n == 0:
        return []
    if n == 1:
        return [(0.0, 0.0)]
    D2 = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            sim = _dot(vectors[i], vectors[j])
            d2 = max(0.0, 2.0 - 2.0 * sim)
            D2[i][j] = D2[j][i] = d2
    row_mean = [sum(row) / n for row in D2]
    all_mean = sum(row_mean) / n
    B = [[-0.5 * (D2[i][j] - row_mean[i] - row_mean[j] + all_mean) for j in range(n)] for i in range(n)]
    lam1, v1 = _power_eigen(B)
    # 收缩第一主成分
    B2 = [[B[i][j] - lam1 * v1[i] * v1[j] for j in range(n)] for i in range(n)]
    lam2, v2 = _power_eigen(B2)
    s1 = math.sqrt(max(0.0, lam1))
    s2 = math.sqrt(max(0.0, lam2))
    pts = [(v1[i] * s1, v2[i] * s2) for i in range(n)]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    span = max(max(xs) - min(xs), max(ys) - min(ys))
    if span <= 1e-9:
        # 全部重合：摆成一个确定性小圆环，避免节点完全压在一起
        return [(math.cos(2 * math.pi * i / n) * 0.18, math.sin(2 * math.pi * i / n) * 0.18) for i in range(n)]
    cx = (max(xs) + min(xs)) / 2.0
    cy = (max(ys) + min(ys)) / 2.0
    scale = 0.86 / span
    return [((p[0] - cx) * scale, (p[1] - cy) * scale) for p in pts]


def _fp_jitter(fp: str, idx: int) -> Tuple[float, float]:
    h = 2166136261
    for ch in str(fp or ''):
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    ang = (h % 360) * math.pi / 180.0
    r = 0.012 + ((idx % 5) * 0.003)
    return math.cos(ang) * r, math.sin(ang) * r


def build_style_map(weights: Dict[str, Any]) -> Dict[str, Any]:
    """生成风格星图数据：风格簇坐标 + 未成风格单曲坐标（按与簇的相似度落点）。"""
    clusters = _active_clusters(weights, 'like') + _active_clusters(weights, 'negClusters')
    cents = [c.get('centroid') or _centroid(c.get('members') or []) for c in clusters]
    coords = mds_2d(cents) if cents else []
    points = []
    for c, (x, y) in zip(clusters, coords):
        points.append({
            'id': str(c.get('id') or ''), 'kind': c.get('kind') or 'like',
            'name': str(c.get('name') or ''), 'count': len(c.get('members') or []),
            'x': round(x + 0.5, 4), 'y': round(y + 0.5, 4),
        })
    loose_likes = weights.get('looseLikes') or []
    loose_dis = weights.get('looseDislikes') or []
    loose_pts = []
    all_loose = [('like', m) for m in loose_likes] + [('dislike', m) for m in loose_dis]
    if clusters and cents:
        for idx, (kind, m) in enumerate(all_loose):
            qv = m.get('v') or []
            if not qv:
                continue
            sims = [max(0.0, _dot(qv, c)) for c in cents]
            mx = max(sims) if sims else 0.0
            ws = [math.exp(8.0 * (s - mx)) for s in sims]
            tot = sum(ws) or 1.0
            x = sum(w * p[0] for w, p in zip(ws, coords)) / tot
            y = sum(w * p[1] for w, p in zip(ws, coords)) / tot
            jx, jy = _fp_jitter(m.get('fp') or '', idx)
            loose_pts.append({
                'id': str(m.get('fp') or ''), 'kind': kind,
                'title': str(m.get('title') or ''), 'artist': str(m.get('artist') or ''),
                'rating': int(m.get('rating') or 0),
                'x': round(x + jx + 0.5, 4), 'y': round(y + jy + 0.5, 4),
            })
    else:
        sv = [m.get('v') or [] for _, m in all_loose if (m.get('v') or [])]
        # 未成簇时最多画 30 个零散收藏点，避免移动端过密
        items = [(k, m) for k, m in all_loose if (m.get('v') or [])][:30]
        coords2 = mds_2d([m.get('v') or [] for _, m in items])
        for idx, (kind, m) in enumerate(items):
            x, y = coords2[idx]
            loose_pts.append({
                'id': str(m.get('fp') or ''), 'kind': kind,
                'title': str(m.get('title') or ''), 'artist': str(m.get('artist') or ''),
                'rating': int(m.get('rating') or 0),
                'x': round(x + 0.5, 4), 'y': round(y + 0.5, 4),
            })
    return {'points': points, 'loose': loose_pts,
            'looseLikeCount': len(loose_likes), 'looseDislikeCount': len(loose_dis)}
