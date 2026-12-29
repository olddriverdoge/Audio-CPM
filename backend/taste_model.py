# -*- coding: utf-8 -*-
"""Audio-CPM v6 品味模型：多风格簇原型记忆 + 相对差评边界 + 自然语言解释。

设计目标（与 v5 全局 MLP 主模型的根本区别）：
- 不再训练一个把所有风格揉在一起的平均模板，而是把用户打星的曲目组织成若干「风格簇」，
  每个簇记住自己的原型与成员（原型记忆）。样本越多，能覆盖的风格越细、越懂用户；
- 自动聚簇 + 固定生命周期流转：新歌归位 → 合并 → 拆分 → 萌芽簇转正（≥3 首）→
  降级/淘汰（保留历史不展示）；人工改名/合并（永久锁住）/停用/移出误入曲在训练间持久保留；
- 打分：取与查询曲目最相近的喜欢簇相似度 ls、最相近的差评簇相似度 ds，
  用训练期留一校准得到的阈值 (tLike, tDislike, margin) 做「相对差评边界」判断：
    - ds 达到差评阈值且明显比 ls 更近（差值 ≥ margin）→ 👎
    - ls 达到喜欢阈值且不比 ds 远出 margin → 👍
    - 其余 → 弃权（待定）
  这彻底解决 v5「打星重训后仍判不喜欢」的平均模板问题：同一首歌只要是喜欢簇的成员，
  留一相似度必然接近该簇，重训后不会被旧的平均权重拖向不喜欢；
- 解释：每个簇用一组偏主观意境的自然语言名字（由语义概念 + 声学气质生成，不含 BPM/维度等技术词），
  打分同时记录命中的喜欢簇/差评簇与竞争簇，供 UI 直接展示「为什么」。
"""
from __future__ import annotations

import math
import random
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import pref_models

TASTE_ALGO = 'taste_map_v1'
TASTE_ARCH = 'v6-taste-map'
KNN_K = 8
JOIN_T = 0.60
MERGE_T = 0.74
SPLIT_MIN_MEMBERS = 8
PROMOTE_MIN_MEMBERS = 3
SPLIT_GAIN = 0.045
MAX_CLUSTERS = 24
TEMP = 0.07
DEFAULT_TLIKE = 0.58
DEFAULT_TDISLIKE = 0.60
DEFAULT_MARGIN = 0.03

# 语义概念 → 偏主观意境的中文短语（不出现乐器技术名以外的参数/数字）
_MOOD = {
    'strings': '丝绒弦乐', 'piano': '琴键微光', 'guitar': '木吉他暖风',
    'bass_guitar': '低频暗涌', 'brass': '铜管余晖', 'woodwind': '清亮木管',
    'orchestra': '宽银幕交响', 'drums': '心跳鼓点', 'synth': '霓虹电子',
    'organ': '复古风琴', 'singing': '贴耳人声', 'choir': '合唱圣光',
    'rapping': '街头押韵', 'speech': '低声念白', 'classical': '典雅古典',
    'jazz_blues': '微醺爵士', 'rock_metal': '炽烈摇滚', 'pop': '亮色流行',
    'electronic': '夜行电子', 'ambient': '漂浮氛围', 'folk_country': '旷野民谣',
    'latin_reggae': '阳光摇摆', 'percussive': '跃动脉冲',
}
_KEYS = list(_MOOD.keys())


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


def _member_from_sample(s: Dict[str, Any], kind: str) -> Dict[str, Any]:
    rep = s.get('rep') or {}
    v = rep.get('mx')
    if not v:
        v = pref_models.build_rep(s.get('vec') or [], s.get('profile') or {}, s.get('semantic') or {})['mx']
    w = _anchor_weight(kind, s.get('rating'))
    out = {
        'fp': str(s.get('fingerprint') or ''), 'w': round(w, 3),
        'rating': int(s.get('rating') or 0) if kind == 'like' else 0,
        'title': str(s.get('title') or '')[:100], 'artist': str(s.get('artist') or '')[:60],
        'v': _rounded(_unit(v)),
    }
    if kind == 'like':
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


def _pair_sim(a: Sequence[float], b: Sequence[float]) -> float:
    return _dot(a, b)


# ---------------------------------------------------------------------------
# 意境化命名
# ---------------------------------------------------------------------------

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


def _profile_vibe(members: Sequence[Dict[str, Any]]) -> str:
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


def name_cluster(members: Sequence[Dict[str, Any]], exclude: Optional[set] = None) -> str:
    """给簇起一个偏意境的中文风格名；多处撞名时自动追加区分词。"""
    mc = _mean_concepts(members)
    ranked = sorted(range(len(_KEYS)), key=lambda i: (mc[i] if i < len(mc) else 0.0), reverse=True)
    picks = [i for i in ranked[:3] if i < len(mc) and mc[i] >= 0.06]
    first = _MOOD[_KEYS[picks[0]]] if picks else '随性听感'
    second = ''
    if len(picks) >= 2 and (mc[picks[1]] >= max(0.08, 0.55 * mc[picks[0]])):
        second = _MOOD[_KEYS[picks[1]]]
    if not second:
        second = _profile_vibe(members) or '随心流淌'
    base = '%s · %s' % (first, second)
    if exclude and base in exclude:
        # 撞名：换第二词组或追加序号；保证每个簇名字可区分
        for i in ranked[1:6]:
            if i < len(mc) and mc[i] >= 0.04:
                alt = '%s · %s' % (first, _MOOD[_KEYS[i]])
                if alt not in exclude:
                    return alt
        for suffix in ('其二', '其三', '其四', '其五', '其六'):
            alt = '%s（%s）' % (base, suffix)
            if alt not in exclude:
                return alt
    return base


# ---------------------------------------------------------------------------
# 簇几何与打分
# ---------------------------------------------------------------------------

def _cluster_sim(cluster: Dict[str, Any], qv: Sequence[float], exclude_fp: Optional[str] = None,
                 knn_k: int = KNN_K) -> float:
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
        sims.append((_dot(qv, v), float(m.get('w') or 1.0)))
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
    return 0.62 * s_knn + 0.38 * _dot(qv, centroid)


def _vote_from_scores(ls: float, ds: float, thresholds: Dict[str, Any],
                      has_like: bool, has_dislike: bool) -> str:
    t_l = float(thresholds.get('tLike') or DEFAULT_TLIKE)
    t_d = float(thresholds.get('tDislike') or DEFAULT_TDISLIKE)
    margin = float(thresholds.get('margin') or DEFAULT_MARGIN)
    if has_dislike and ds >= t_d and (ds - ls) >= margin:
        return 'disliked'
    if has_like and ls >= t_l and (ls - ds) >= -margin and not (has_dislike and ds > ls):
        return 'liked'
    return 'uncertain'


def _active_clusters(weights: Dict[str, Any], which: str = 'like') -> List[Dict[str, Any]]:
    key = 'clusters' if which == 'like' else 'negClusters'
    out = []
    for c in weights.get(key) or []:
        if not isinstance(c, dict):
            continue
        if str(c.get('status') or '') == 'disabled':
            continue
        if not (c.get('members') or []):
            continue
        out.append(c)
    return out


def _sigmoid(z: float) -> float:
    if z >= 30:
        return 1.0
    if z <= -30:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


def score_taste(weights: Dict[str, Any], qv: Sequence[float], cluster_rev: Optional[str] = None,
                knn_k: Optional[int] = None) -> Dict[str, Any]:
    """对查询曲目打分：返回 vote / 分数 / 命中簇 / 自然语言解释。"""
    k = int(knn_k or weights.get('knnK') or KNN_K)
    th = weights.get('thresholds') or {}
    like_cs = _active_clusters(weights, 'like')
    neg_cs = _active_clusters(weights, 'negClusters')
    like_scores: List[Tuple[float, Dict[str, Any]]] = []
    for c in like_cs:
        like_scores.append((_cluster_sim(c, qv, knn_k=k), c))
    neg_scores: List[Tuple[float, Dict[str, Any]]] = []
    for c in neg_cs:
        neg_scores.append((_cluster_sim(c, qv, knn_k=k), c))
    like_scores.sort(key=lambda x: x[0], reverse=True)
    neg_scores.sort(key=lambda x: x[0], reverse=True)
    best_l = like_scores[0] if like_scores else None
    best_d = neg_scores[0] if neg_scores else None
    ls = best_l[0] if best_l else 0.0
    ds = best_d[0] if best_d else 0.0
    has_like = best_l is not None
    has_dislike = best_d is not None
    vote = _vote_from_scores(ls, ds, th, has_like, has_dislike)

    t_l = float(th.get('tLike') or DEFAULT_TLIKE)
    t_d = float(th.get('tDislike') or DEFAULT_TDISLIKE)
    lp = _sigmoid((ls - t_l) / TEMP) if has_like else 0.0
    dp = _sigmoid((ds - t_d) / TEMP) if has_dislike else 0.0

    # 解释：只用主观意境化的簇名，不暴露阈值/维度/相似度小数等术语
    l_name = str(best_l[1].get('name') or '') if best_l else ''
    d_name = str(best_d[1].get('name') or '') if best_d else ''
    if vote == 'liked' and best_l:
        second = like_scores[1] if len(like_scores) > 1 else None
        extra = ''
        if second and second[0] >= max(0.5, ls - 0.06):
            extra = '，也带一点「%s」的味道' % str(second[1].get('name') or '')
        explain = '像你平时偏爱的「%s」这一类，整体很对你的胃口%s' % (l_name, extra)
        explain_kind = 'like'
        cluster_id = str(best_l[1].get('id') or '')
        cluster_name = l_name
        cluster_status = str(best_l[1].get('status') or 'formal')
        competing = str(second[1].get('name') or '') if second else ''
    elif vote == 'disliked' and best_d:
        explain = '更接近你平时不太来电的「%s」这一类，所以暂时不推荐' % d_name
        explain_kind = 'dislike'
        cluster_id = str(best_d[1].get('id') or '')
        cluster_name = d_name
        cluster_status = str(best_d[1].get('status') or 'formal')
        competing = l_name
    else:
        top_name = l_name or d_name
        if top_name:
            explain = '还没找到特别贴合的品味类型，最接近「%s」，但还拿不准' % top_name
            cluster_id = str(best_l[1].get('id') or '') if best_l else str(best_d[1].get('id') or '')
            cluster_name = top_name
            cluster_status = str((best_l[1] if best_l else best_d[1]).get('status') or 'formal')
            competing = ''
        else:
            explain = '你的口味模型还在积累中，多打几首歌的星会越来越准'
            cluster_id, cluster_name, cluster_status, competing = '', '', '', ''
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
# 训练：自动聚簇 + 生命周期流转 + 阈值校准
# ---------------------------------------------------------------------------

def _new_cluster(cid: int, kind: str, members: List[Dict[str, Any]], vtag: str,
                 status: str = 'seed', locked: bool = False) -> Dict[str, Any]:
    centroid = _centroid(members)
    return {
        'id': '%s%d' % ('c' if kind == 'like' else 'd', cid), 'kind': kind,
        'name': '', 'autoName': '', 'userNamed': False, 'status': status,
        'locked': bool(locked), 'members': members, 'centroid': centroid,
        'cohesion': round(_cohesion(members, centroid), 4),
        'createdV': vtag, 'changedV': vtag, 'lastAction': 'new' if status != 'formal' else 'kept',
    }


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
    if len(g0) < PROMOTE_MIN_MEMBERS or len(g1) < PROMOTE_MIN_MEMBERS:
        return None
    c0, c1 = _centroid(g0), _centroid(g1)
    old_coh = _cohesion(members, _centroid(members))
    new_coh = 0.0
    wsum = sum(ws) or 1.0
    for grp, cent in ((g0, c0), (g1, c1)):
        gw = sum(float(m.get('w') or 1.0) for m in grp)
        new_coh += (gw / wsum) * _cohesion(grp, cent)
    if new_coh - old_coh < SPLIT_GAIN:
        return None
    return g0, g1


def _calibrate(likes: List[Dict[str, Any]], dislikes: List[Dict[str, Any]],
               like_clusters: List[Dict[str, Any]], neg_clusters: List[Dict[str, Any]]) -> Tuple[Dict[str, float], Dict[str, Any]]:
    """留一法阈值校准：喜欢/差评锚点各自留一后计算 ls/ds，再在网格上选三参数。"""
    def best_sim(cs: List[Tuple[float, Dict[str, Any]]]) -> float:
        return cs[0][0] if cs else 0.0

    def dist(qv: Sequence[float], cs: Sequence[Dict[str, Any]], exclude_fp: str = '') -> float:
        arr = [(_cluster_sim(c, qv, exclude_fp=exclude_fp or None), c) for c in cs]
        arr.sort(key=lambda x: x[0], reverse=True)
        return best_sim(arr)

    pos_pairs: List[Tuple[float, float]] = []
    for i, m in enumerate(likes):
        qv = m.get('v') or []
        ls = dist(qv, like_clusters, exclude_fp=m.get('fp') or '')
        # 极端单样本簇：排除自身后为空则为 0；由阈值兜底避免误判
        ds = dist(qv, neg_clusters)
        pos_pairs.append((ls, ds))
    neg_pairs: List[Tuple[float, float]] = []
    for m in dislikes:
        qv = m.get('v') or []
        ls = dist(qv, like_clusters)
        ds = dist(qv, neg_clusters, exclude_fp=m.get('fp') or '')
        neg_pairs.append((ls, ds))

    # 候选阈值：从观测相似度里取分位点 + 固定网格，避免过拟合
    def candidates(vals: List[float], dflt: float) -> List[float]:
        s = sorted(vals)
        out = {round(dflt, 2), round(max(0.25, min(0.9, dflt * 0.9)), 2), round(min(0.95, dflt * 1.1), 2)}
        if s:
            for q in (0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
                out.add(round(s[min(len(s) - 1, int(q * (len(s) - 1)))], 3))
        return sorted(out)

    like_vals = [p[0] for p in pos_pairs] + [p[0] for p in neg_pairs]
    dis_vals = [p[1] for p in pos_pairs] + [p[1] for p in neg_pairs]
    t_l_cands = candidates(like_vals, DEFAULT_TLIKE) if pos_pairs else [DEFAULT_TLIKE]
    t_d_cands = candidates(dis_vals, DEFAULT_TDISLIKE) if neg_pairs else [DEFAULT_TDISLIKE]

    def acc_for(tl: float, td: float, mg: float) -> Tuple[float, float, float]:
        th = {'tLike': tl, 'tDislike': td, 'margin': mg}
        lr = sum(1 for ls, ds in pos_pairs if _vote_from_scores(ls, ds, th, True, bool(neg_pairs)) == 'liked') / max(1, len(pos_pairs))
        dr = sum(1 for ls, ds in neg_pairs if _vote_from_scores(ls, ds, th, bool(pos_pairs), True) == 'disliked') / max(1, len(neg_pairs))
        # 误判：喜欢被判不喜欢 / 差评被判喜欢 都视为严重
        l_wrong = sum(1 for ls, ds in pos_pairs if _vote_from_scores(ls, ds, th, True, bool(neg_pairs)) == 'disliked') / max(1, len(pos_pairs))
        d_wrong = sum(1 for ls, ds in neg_pairs if _vote_from_scores(ls, ds, th, bool(pos_pairs), True) == 'liked') / max(1, len(neg_pairs))
        recall_term = (lr if pos_pairs else 1.0) + (dr if neg_pairs else 1.0)
        score = recall_term - 1.2 * (l_wrong + d_wrong)
        score -= 0.8 * max(0.0, 0.85 - lr) if pos_pairs else 0.0
        score -= 0.8 * max(0.0, 0.85 - dr) if neg_pairs else 0.0
        return score, lr, dr

    best = (DEFAULT_TLIKE, DEFAULT_TDISLIKE, DEFAULT_MARGIN)
    best_score = -1e9
    if not pos_pairs and not neg_pairs:
        return {'tLike': DEFAULT_TLIKE, 'tDislike': DEFAULT_TDISLIKE, 'margin': DEFAULT_MARGIN}, {}
    margins = (0.0, 0.015, 0.03, 0.05, 0.08, 0.12, 0.16)
    for tl in t_l_cands:
        for td in t_d_cands:
            for mg in margins:
                sc, lr, dr = acc_for(tl, td, mg)
                # 并列时偏保守（阈值略高、margin 略大），降低误杀
                if sc > best_score + 1e-9 or (abs(sc - best_score) <= 1e-9 and (tl, td, -mg) < (best[0], best[1], -best[2])):
                    best_score, best = sc, (tl, td, mg)
    th = {'tLike': round(min(0.86, float(best[0])), 3),
          'tDislike': round(min(0.88, float(best[1])), 3),
          'margin': round(float(best[2]), 3)}
    # 自检统计（LOO）
    th_eval = th
    lr = sum(1 for ls, ds in pos_pairs if _vote_from_scores(ls, ds, th_eval, True, bool(neg_pairs)) == 'liked') / max(1, len(pos_pairs))
    mr = sum(1 for ls, ds in pos_pairs if _vote_from_scores(ls, ds, th_eval, True, bool(neg_pairs)) == 'disliked') / max(1, len(pos_pairs))
    dr = sum(1 for ls, ds in neg_pairs if _vote_from_scores(ls, ds, th_eval, bool(pos_pairs), True) == 'disliked') / max(1, len(neg_pairs))
    fr = sum(1 for ls, ds in neg_pairs if _vote_from_scores(ls, ds, th_eval, bool(pos_pairs), True) == 'liked') / max(1, len(neg_pairs))
    check = {
        'likeRecall': round(lr, 3), 'likeMisjudgedAsDislike': round(mr, 3),
        'dislikeRecall': round(dr, 3), 'dislikeMisjudgedAsLike': round(fr, 3),
        'posPairs': len(pos_pairs), 'negPairs': len(neg_pairs),
    }
    return th, check


def train_taste_map(samples: List[Dict[str, Any]],
                    prev_weights: Optional[Dict[str, Any]] = None,
                    vtag: str = '') -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """训练品味模型：自动聚簇 + 生命周期流转，返回 (weights, meta_extra)。"""
    prev = prev_weights if isinstance(prev_weights, dict) and prev_weights.get('algo') == TASTE_ALGO else {}
    overrides = dict(prev.get('overrides') or {}) if prev else {}
    overrides.setdefault('names', {})
    overrides.setdefault('disabled', [])
    overrides.setdefault('removed', {})
    disabled_ids = set(str(x) for x in (overrides.get('disabled') or []))

    like_samples = [s for s in samples if s.get('kind') == 'like' and (s.get('rep') or {}).get('mx')]
    dis_samples = [s for s in samples if s.get('kind') == 'dislike' and (s.get('rep') or {}).get('mx')]
    likes = [_member_from_sample(s, 'like') for s in like_samples]
    dislikes = [_member_from_sample(s, 'dislike') for s in dis_samples]
    # 同一首歌不能既是喜欢锚点又是差评锚点（最新标签已保证唯一，双保险去重）
    dis_fps = {m['fp'] for m in dislikes}
    likes = [m for m in likes if m['fp'] not in dis_fps]
    like_fps = {m['fp'] for m in likes}
    next_id = _next_num(prev)
    retired_history: List[Dict[str, Any]] = list(prev.get('retiredClusters') or [])[-40:]

    # ---------- 1) 沿用旧簇骨架（保持 id/名字/锁定/停用状态） ----------
    old_like = list(prev.get('clusters') or [])
    old_neg = list(prev.get('negClusters') or [])
    new_like: List[Dict[str, Any]] = []
    new_neg: List[Dict[str, Any]] = []
    assigned: Dict[str, str] = {}
    retired_names: set = set()
    changes = {'newClusters': 0, 'merged': 0, 'split': 0, 'promoted': 0,
               'demoted': 0, 'retired': 0}

    def carry(old_cs: List[Dict[str, Any]], kind: str, liked_fps: set) -> List[Dict[str, Any]]:
        nonlocal next_id
        out: List[Dict[str, Any]] = []
        old_removed = (overrides.get('removed') or {}).get(kind) or {}
        for oc in old_cs:
            cid = str(oc.get('id') or '')
            if not cid:
                cid = ('c' if kind == 'like' else 'd') + str(next_id); next_id += 1
            removed = set(str(x) for x in (old_removed.get(cid) or []))
            mem = []
            seen = set()
            for m in oc.get('members') or []:
                fp = str(m.get('fp') or '')
                if not fp or fp in seen or fp in removed:
                    continue
                if kind == 'like' and fp not in liked_fps:
                    continue  # 取消打星的歌移出锚点（用户最新标签已变）
                if kind == 'dislike' and fp not in {d['fp'] for d in dislikes}:
                    continue
                seen.add(fp)
                mem.append(dict(m))
            st0 = str(oc.get('status') or 'formal')
            if st0 == 'disabled' and cid not in disabled_ids:
                st0 = str(oc.get('status_before_disable') or ('formal' if len(mem) >= PROMOTE_MIN_MEMBERS else 'seed'))
            c = {
                'id': cid, 'kind': kind, 'members': mem,
                'name': str(oc.get('name') or ''), 'autoName': str(oc.get('autoName') or ''),
                'userNamed': bool(oc.get('userNamed')),
                'status': st0,
                'locked': bool(oc.get('locked')),
                'createdV': str(oc.get('createdV') or vtag), 'changedV': vtag,
                'lastAction': 'kept',
            }
            if cid in disabled_ids:
                c['status_before_disable'] = str(oc.get('status_before_disable') or st0)
                c['status'] = 'disabled'
            _recompute(c)
            if kind == 'like' and c['userNamed'] and (overrides.get('names') or {}).get(cid):
                c['name'] = str(overrides['names'][cid])
            out.append(c)
            if not mem:
                # 空簇淘汰留档
                retired_history.append({'id': cid, 'kind': kind, 'name': c.get('name') or '',
                                        'count': 0, 'retiredV': vtag, 'reason': 'empty'})
                changes['retired'] += 1
        return out

    new_like = carry(old_like, 'like', like_fps)
    new_neg = carry(old_neg, 'dislike', dis_fps)
    for cs in (new_like, new_neg):
        for c in cs:
            for m in c.get('members') or []:
                assigned[m['fp']] = c['id']

    # ---------- 2) 新打星归位：先尝试加入最相近的非停用簇，否则进候选池 ----------
    orphan_likes: List[Dict[str, Any]] = []
    for m in likes:
        if m['fp'] in assigned:
            continue
        best_c, best_s = None, -1.0
        for c in new_like:
            if str(c['status']) == 'disabled' or c['id'] in disabled_ids:
                continue
            s = _cluster_sim(c, m['v'])
            if s > best_s:
                best_s, best_c = s, c
        if best_c is not None and best_s >= JOIN_T:
            best_c['members'].append(m)
            best_c['lastAction'] = 'joined'
            best_c['changedV'] = vtag
            _recompute(best_c)
            assigned[m['fp']] = best_c['id']
        else:
            orphan_likes.append(m)

    # ---------- 3) 萌芽池：未归位的喜欢曲目按相似度贪心长成新的萌芽簇 ----------
    seed_pool = list(orphan_likes)
    while seed_pool:
        if len([c for c in new_like if c['status'] != 'disabled']) >= MAX_CLUSTERS:
            break
        leader = seed_pool.pop(0)
        mem = [leader]
        rest = []
        for m in seed_pool:
            if _dot(leader['v'], m['v']) >= JOIN_T and len(mem) < 5:
                mem.append(m)
            else:
                rest.append(m)
        seed_pool = rest
        c = _new_cluster(next_id, 'like', mem, vtag, status='seed')
        next_id += 1
        # 用户设置过的停用状态按 id 生效（新 id 不会停用）
        new_like.append(c)
        changes['newClusters'] += 1
        for m in mem:
            assigned[m['fp']] = c['id']

    # ---------- 3b) 差评锚点：同样归位/长成差评风格簇（差评样本通常较少） ----------
    orphan_dis: List[Dict[str, Any]] = []
    for m in dislikes:
        if m['fp'] in assigned:
            continue
        best_c, best_s = None, -1.0
        for c in new_neg:
            if str(c['status']) == 'disabled' or c['id'] in disabled_ids:
                continue
            s = _cluster_sim(c, m['v'])
            if s > best_s:
                best_s, best_c = s, c
        if best_c is not None and best_s >= JOIN_T:
            best_c['members'].append(m)
            best_c['lastAction'] = 'joined'
            best_c['changedV'] = vtag
            _recompute(best_c)
            assigned[m['fp']] = best_c['id']
        else:
            orphan_dis.append(m)
    seed_pool = list(orphan_dis)
    while seed_pool:
        if len(new_neg) >= MAX_CLUSTERS:
            break
        leader = seed_pool.pop(0)
        mem = [leader]
        rest = []
        for m in seed_pool:
            if _dot(leader['v'], m['v']) >= JOIN_T and len(mem) < 8:
                mem.append(m)
            else:
                rest.append(m)
        seed_pool = rest
        c = _new_cluster(next_id, 'dislike', mem, vtag, status='formal')
        next_id += 1
        new_neg.append(c)
        changes['newClusters'] += 1
        for m in mem:
            assigned[m['fp']] = c['id']

    # ---------- 4) 合并：相近且未锁定的簇合并（避免同类被切碎） ----------
    def do_merge(cs: List[Dict[str, Any]], kind: str) -> None:
        nonlocal changes
        merged_any = True
        while merged_any:
            merged_any = False
            best_pair = None
            best_sim = MERGE_T
            active = [c for c in cs if c.get('members') and not c.get('locked') and c.get('status') != 'disabled']
            for i in range(len(active)):
                for j in range(i + 1, len(active)):
                    a, b = active[i], active[j]
                    s = _dot(a.get('centroid') or _centroid(a['members']), b.get('centroid') or _centroid(b['members']))
                    if s >= best_sim:
                        best_sim, best_pair = s, (a, b)
            if not best_pair:
                break
            a, b = best_pair
            if len(a['members']) < len(b['members']):
                a, b = b, a  # 保留成员多的 id
            fp_a = {m['fp'] for m in a['members']}
            for m in b['members']:
                if m['fp'] not in fp_a:
                    a['members'].append(m)
                    fp_a.add(m['fp'])
            if b.get('userNamed') and not a.get('userNamed'):
                a['name'], a['userNamed'] = b.get('name'), True
                (overrides.get('names') or {})[a['id']] = a.get('name')
            a['status'] = 'formal' if 'formal' in (a.get('status'), b.get('status')) else 'seed'
            a['lastAction'] = 'merged'
            a['changedV'] = vtag
            a['createdV'] = min(str(a.get('createdV') or vtag), str(b.get('createdV') or vtag))
            _recompute(a)
            cs.remove(b)
            retired_history.append({'id': b.get('id'), 'kind': kind, 'name': b.get('name') or '',
                                    'count': len(b.get('members') or []), 'retiredV': vtag, 'reason': 'merged'})
            changes['merged'] += 1
            merged_any = True
            for m in a['members']:
                assigned[m['fp']] = a['id']

    do_merge(new_like, 'like')
    do_merge(new_neg, 'dislike')

    # ---------- 5) 拆分：大且松散的未锁定簇二分 ----------
    idx = 0
    while idx < len(new_like):
        c = new_like[idx]
        idx += 1
        if c.get('locked') or c.get('status') == 'disabled' or len(c.get('members') or []) < SPLIT_MIN_MEMBERS:
            continue
        if float(c.get('cohesion') or 0.0) >= 0.72:
            continue
        sp = _two_split(c['members'])
        if not sp:
            continue
        g0, g1 = sp
        if len(g0) >= len(g1):
            c['members'], other = g0, g1
        else:
            c['members'], other = g1, g0
        c['lastAction'] = 'split'
        c['changedV'] = vtag
        _recompute(c)
        nc = _new_cluster(next_id, 'like', other, vtag, status='formal')
        next_id += 1
        nc['lastAction'] = 'split'
        new_like.append(nc)
        changes['split'] += 1
        for m in c['members']:
            assigned[m['fp']] = c['id']
        for m in other:
            assigned[m['fp']] = nc['id']

    # ---------- 6) 转正 / 降级 / 淘汰 ----------
    def lifecycle(cs: List[Dict[str, Any]], kind: str) -> List[Dict[str, Any]]:
        nonlocal changes
        out = []
        for c in cs:
            cid = str(c.get('id') or '')
            if cid in disabled_ids and c.get('status') != 'disabled':
                c['status_before_disable'] = c.get('status') or 'formal'
                c['status'] = 'disabled'
            nb = int(c.get('members') and len(c['members']) or 0)
            st = str(c.get('status') or 'seed')
            if st != 'disabled':
                if kind == 'like':
                    if nb >= PROMOTE_MIN_MEMBERS and st == 'seed':
                        c['status'] = 'formal'; c['lastAction'] = 'promoted'; changes['promoted'] += 1
                    elif nb < PROMOTE_MIN_MEMBERS and st == 'formal':
                        c['status'] = 'seed'; c['lastAction'] = 'demoted'; changes['demoted'] += 1
                else:
                    c['status'] = 'formal' if nb >= 1 else 'seed'
            if not nb:
                retired_history.append({'id': cid, 'kind': kind, 'name': c.get('name') or '',
                                        'count': 0, 'retiredV': vtag, 'reason': 'empty'})
                changes['retired'] += 1
                continue
            _recompute(c)
            out.append(c)
        return out

    new_like = lifecycle(new_like, 'like')
    new_neg = lifecycle(new_neg, 'dislike')

    # ---------- 7) 命名：用户改过名的保留；自动名按成员重新生成且全局不撞名 ----------
    used_names: set = set()
    for cs in (new_like, new_neg):
        for c in cs:
            if c.get('userNamed') and c.get('name'):
                c['autoName'] = str(c.get('autoName') or c.get('name'))
                used_names.add(c['name'])
    for cs in (new_like, new_neg):
        for c in cs:
            if c.get('userNamed') and c.get('name'):
                continue
            nm = name_cluster(c.get('members') or [], exclude=used_names)
            c['autoName'] = nm
            c['name'] = nm
            used_names.add(nm)

    # ---------- 8) 阈值校准（留一） ----------
    thresholds, self_check = _calibrate(likes, dislikes, new_like, new_neg)
    if not dislikes:
        self_check.setdefault('dislikeRecall', 0.0)

    # 清理训练期的私有字段（概念/画像向量只在生成名字时用，不进入持久权重）
    for cs in (new_like, new_neg):
        for c in cs:
            for m in c.get('members') or []:
                m.pop('_c', None)
                m.pop('_prof', None)

    weights = {
        'algo': TASTE_ALGO, 'modelArch': TASTE_ARCH,
        'clusters': new_like, 'negClusters': new_neg,
        'retiredClusters': retired_history[-40:],
        'thresholds': thresholds, 'knnK': KNN_K,
        'overrides': overrides, 'nextId': next_id,
        'trainedV': vtag,
        # 兼容字段（模型卡片/旧接口读取）
        'n_in': pref_models.MAIN_IN_DIM, 'n_hidden': 8,
        'acoustic_dim': pref_models.MAIN_AC_IN, 'concept_dim': pref_models.MAIN_SEM_IN,
    }
    meta_extra = {
        'algo': TASTE_ALGO, 'modelArch': TASTE_ARCH,
        'has_pos': bool(new_like), 'has_neg': bool(new_neg),
        'n_pos': len(likes), 'n_neg': len(dislikes),
        'clusterCount': len([c for c in new_like if c.get('status') != 'disabled']),
        'seedCount': len([c for c in new_like if c.get('status') == 'seed']),
        'negClusterCount': len([c for c in new_neg if c.get('status') != 'disabled']),
        'disabledClusterCount': len([c for c in new_like + new_neg if c.get('status') == 'disabled']),
        'clusterSummary': [{
            'id': c['id'], 'kind': c.get('kind') or 'like', 'name': c.get('name') or '',
            'autoName': c.get('autoName') or '', 'userNamed': bool(c.get('userNamed')),
            'status': c.get('status') or 'formal', 'count': len(c.get('members') or []),
            'locked': bool(c.get('locked')), 'cohesion': c.get('cohesion'),
        } for c in (new_like + new_neg)],
        'selfCheck': self_check,
        'changeSummary': changes,
        'thresholds': thresholds,
        'embedding_dim': 128, 'embedding_dim_max': 128,
        'model_in_dim': pref_models.MAIN_IN_DIM,
        'acoustic_dim': pref_models.MAIN_AC_IN, 'concept_dim': pref_models.MAIN_SEM_IN,
        'hidden_dim': 8,
        'semantic_version': 'yamnet-embed-tflite-2',
    }
    return weights, meta_extra