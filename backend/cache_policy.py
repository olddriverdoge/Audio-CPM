# -*- coding: utf-8 -*-
"""本地缓存容量策略：按「未使用时长 + 总大小上限」自动清理，并支持运行时配置。

默认策略（可用环境变量覆盖；空间管理里保存的策略优先于环境变量）：
  - 封面缓存 cache/covers：3 天未使用清理，上限 150 MB
  - AIF 中间态 cache/aiff：3 天未使用清理，上限 150 MB
  - 波形缓存 cache/wave：14 天未使用清理，上限 30 MB
  - 封面动效 cache/coverfx：14 天未使用清理，上限 150 MB（由 coverfx.prune 处理）

用户在「空间管理」保存的 TTL（天）与上限（MB）写入 DATA_DIR/ac2_cache_policy.json，
启动、访问缓存与手动「按策略立即整理缓存」都会读取当前值。
清理顺序：先删超过 TTL 的文件，再按最久未使用（mtime/atime 较旧者优先）淘汰到上限以内。
"""
import json
import os
import re
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional

from .config import CACHE_DIR, COVER_CACHE_DIR, DATA_DIR, WAVE_CACHE_DIR

AIFF_DIR = os.path.join(CACHE_DIR, "aiff")
TMP_MAX_AGE = 3600  # 残留 .tmp/.part 超过 1 小时清理
POLICY_FILE = os.path.join(DATA_DIR, "ac2_cache_policy.json")
POLICY_ORDER = ("covers", "aiff", "wave", "coverfx")
TTL_MIN_DAYS, TTL_MAX_DAYS = 1, 365
CAP_MIN_MB, CAP_MAX_MB = 1, 8192


def _env_int(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name, "") or default)
        return v if v > 0 else default
    except Exception:
        return default


def _clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


# 名称 -> 静态定义与默认值（环境变量作为默认值来源）
_DEFS: Dict[str, Dict[str, Any]] = {
    "covers": {
        "label": "封面缓存", "dir": COVER_CACHE_DIR,
        "defaultTtlDays": _clamp(_env_int("AC2_COVER_TTL_DAYS", 3), TTL_MIN_DAYS, TTL_MAX_DAYS),
        "defaultCapMB": _clamp(_env_int("AC2_COVER_LIMIT_MB", 150), CAP_MIN_MB, CAP_MAX_MB),
        "desc": "缩略图与专辑封面提取缓存",
    },
    "aiff": {
        "label": "AIF 中间格式缓存", "dir": AIFF_DIR,
        "defaultTtlDays": _clamp(_env_int("AC2_AIF_TTL_DAYS", 3), TTL_MIN_DAYS, TTL_MAX_DAYS),
        "defaultCapMB": _clamp(_env_int("AC2_AIF_LIMIT_MB", 150), CAP_MIN_MB, CAP_MAX_MB),
        "desc": "DSD/高码率音频转换后的 WAV 中间态",
    },
    "wave": {
        "label": "波形缓存", "dir": WAVE_CACHE_DIR,
        "defaultTtlDays": _clamp(_env_int("AC2_WAVE_TTL_DAYS", 14), TTL_MIN_DAYS, TTL_MAX_DAYS),
        "defaultCapMB": _clamp(_env_int("AC2_WAVE_LIMIT_MB", 30), CAP_MIN_MB, CAP_MAX_MB),
        "desc": "整曲峰值包络缓存，用于进度波形与落幕计划",
    },
    "coverfx": {
        "label": "封面动效缓存", "dir": os.path.join(CACHE_DIR, "coverfx"),
        "defaultTtlDays": _clamp(_env_int("AC2_COVERFX_TTL_DAYS", 14), TTL_MIN_DAYS, TTL_MAX_DAYS),
        "defaultCapMB": _clamp(_env_int("AC2_COVERFX_LIMIT_MB", 150), CAP_MIN_MB, CAP_MAX_MB),
        "desc": "主体/背景分层资产与动效数据库记录",
    },
}

# 兼容旧代码/环境变量常量名（仅默认值快照，运行时请用 get_policy）
COVER_TTL_DAYS = _DEFS["covers"]["defaultTtlDays"]
COVER_LIMIT_MB = _DEFS["covers"]["defaultCapMB"]
AIF_TTL_DAYS = _DEFS["aiff"]["defaultTtlDays"]
AIF_LIMIT_MB = _DEFS["aiff"]["defaultCapMB"]
WAVE_TTL_DAYS = _DEFS["wave"]["defaultTtlDays"]
WAVE_LIMIT_MB = _DEFS["wave"]["defaultCapMB"]
FX_TTL_DAYS = _DEFS["coverfx"]["defaultTtlDays"]
FX_LIMIT_MB = _DEFS["coverfx"]["defaultCapMB"]

POLICIES = {
    "covers": {"dir": COVER_CACHE_DIR, "ttl_days": COVER_TTL_DAYS, "cap_mb": COVER_LIMIT_MB, "label": "封面缓存"},
    "aiff": {"dir": AIFF_DIR, "ttl_days": AIF_TTL_DAYS, "cap_mb": AIF_LIMIT_MB, "label": "AIF 中间格式缓存"},
    "wave": {"dir": WAVE_CACHE_DIR, "ttl_days": WAVE_TTL_DAYS, "cap_mb": WAVE_LIMIT_MB, "label": "波形缓存"},
}

_cfg_lock = threading.RLock()
_VALUES: Dict[str, Dict[str, int]] = {
    name: {"ttlDays": int(d["defaultTtlDays"]), "capMB": int(d["defaultCapMB"])}
    for name, d in _DEFS.items()
}

_locks = {}
_locks_guard = threading.Lock()
_last_run = {}
MAINTAIN_INTERVAL = 120.0


def _lock_for(name: str) -> threading.Lock:
    with _locks_guard:
        lk = _locks.get(name)
        if lk is None:
            lk = threading.Lock()
            _locks[name] = lk
        return lk


def _defaults() -> Dict[str, Dict[str, int]]:
    return {name: {"ttlDays": int(d["defaultTtlDays"]), "capMB": int(d["defaultCapMB"])}
            for name, d in _DEFS.items()}


def _to_int(v: Any) -> int:
    if isinstance(v, bool):
        raise ValueError("布尔值不是有效数字")
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if v.is_integer():
            return int(v)
        raise ValueError("需要整数")
    s = str(v if v is not None else "").strip()
    if not re.fullmatch(r"[+-]?\d+", s):
        raise ValueError("需要整数")
    return int(s)


def _validate(name: str, ttl_raw: Any, cap_raw: Any) -> Dict[str, int]:
    label = _DEFS[name]["label"]
    try:
        ttl = _to_int(ttl_raw)
    except Exception:
        raise ValueError("「%s」清理天数需为 %d–%d 的整数" % (label, TTL_MIN_DAYS, TTL_MAX_DAYS))
    try:
        cap = _to_int(cap_raw)
    except Exception:
        raise ValueError("「%s」上限需为 %d–%d 的整数（MB）" % (label, CAP_MIN_MB, CAP_MAX_MB))
    if ttl < TTL_MIN_DAYS or ttl > TTL_MAX_DAYS:
        raise ValueError("「%s」清理天数需在 %d–%d 天之间" % (label, TTL_MIN_DAYS, TTL_MAX_DAYS))
    if cap < CAP_MIN_MB or cap > CAP_MAX_MB:
        raise ValueError("「%s」上限需在 %d–%d MB 之间" % (label, CAP_MIN_MB, CAP_MAX_MB))
    return {"ttlDays": ttl, "capMB": cap}


def _save_values(vals: Dict[str, Dict[str, int]]) -> None:
    try:
        os.makedirs(os.path.dirname(POLICY_FILE) or ".", exist_ok=True)
        payload = {"version": 1, "updatedAt": time.time(),
                   "policies": {name: {"ttlDays": int(vals[name]["ttlDays"]),
                                       "capMB": int(vals[name]["capMB"])}
                                for name in POLICY_ORDER}}
        fd, tmp = tempfile.mkstemp(prefix=".cache_policy.", suffix=".tmp", dir=os.path.dirname(POLICY_FILE) or ".")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, POLICY_FILE)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
    except Exception:
        raise


def _sync_compat(vals: Dict[str, Dict[str, int]]) -> None:
    for name, p in POLICIES.items():
        if name in vals:
            p["ttl_days"] = int(vals[name]["ttlDays"])
            p["cap_mb"] = int(vals[name]["capMB"])


def _load_saved() -> None:
    try:
        if not os.path.isfile(POLICY_FILE):
            return
        with open(POLICY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        raw = data.get("policies") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            return
        loaded = default_copy = _defaults()
        for name, item in raw.items():
            if name not in _DEFS or not isinstance(item, dict):
                continue
            try:
                loaded[name] = _validate(name, item.get("ttlDays"), item.get("capMB"))
            except Exception:
                continue
        with _cfg_lock:
            _VALUES.clear()
            _VALUES.update(loaded)
            _sync_compat(_VALUES)
    except Exception:
        pass


def get_policy(name: str) -> Dict[str, Any]:
    """返回某个缓存的当前运行时策略（含默认值/允许范围），供清理与界面使用。"""
    with _cfg_lock:
        vals = dict(_VALUES.get(name) or {})
    if not vals:
        return {}
    d = _DEFS[name]
    return {
        "name": name, "label": d["label"], "desc": d["desc"],
        "dir": d["dir"],
        "ttlDays": int(vals["ttlDays"]), "capMB": int(vals["capMB"]),
        "defaultTtlDays": int(d["defaultTtlDays"]), "defaultCapMB": int(d["defaultCapMB"]),
        "minTtlDays": TTL_MIN_DAYS, "maxTtlDays": TTL_MAX_DAYS,
        "minCapMB": CAP_MIN_MB, "maxCapMB": CAP_MAX_MB,
    }


def policy_specs() -> List[Dict[str, Any]]:
    out = []
    for name in POLICY_ORDER:
        p = get_policy(name)
        p.pop("dir", None)
        out.append(p)
    return out


def describe(name: str) -> str:
    """给空间管理界面展示的策略文案。"""
    p = get_policy(name)
    if not p:
        return ""
    return "%d 天未使用自动清理 · 上限 %d MB" % (p["ttlDays"], p["capMB"])


def set_policies(updates: Optional[Dict[str, Any]] = None, reset: bool = False) -> Dict[str, Any]:
    """保存用户自定义的 TTL/上限；reset=True 时恢复默认并删除配置文件。"""
    global _VALUES
    with _cfg_lock:
        if reset:
            new_vals = _defaults()
            try:
                if os.path.isfile(POLICY_FILE):
                    os.remove(POLICY_FILE)
            except Exception as e:
                return {"ok": False, "error": "恢复默认策略失败：%s" % str(e)[:160]}
            _VALUES.clear(); _VALUES.update(new_vals)
            _sync_compat(_VALUES)
            msg = "已恢复默认缓存策略"
        else:
            if not isinstance(updates, dict) or not updates:
                return {"ok": False, "error": "没有需要保存的缓存策略"}
            merged = {name: dict(_VALUES[name]) for name in POLICY_ORDER}
            for name, item in updates.items():
                if name not in _DEFS:
                    return {"ok": False, "error": "未知的缓存策略：%s" % str(name)[:40]}
                if not isinstance(item, dict):
                    return {"ok": False, "error": "「%s」策略格式不正确" % _DEFS[name]["label"]}
                ttl_raw = item.get("ttlDays", item.get("ttl_days", item.get("ttl", merged[name]["ttlDays"])))
                cap_raw = item.get("capMB", item.get("cap_mb", item.get("maxMB", item.get("max", merged[name]["capMB"]))))
                try:
                    merged[name] = _validate(name, ttl_raw, cap_raw)
                except ValueError as e:
                    return {"ok": False, "error": str(e)}
            try:
                _save_values(merged)
            except Exception as e:
                return {"ok": False, "error": "写入缓存策略失败：%s" % str(e)[:160]}
            _VALUES.clear(); _VALUES.update(merged)
            _sync_compat(_VALUES)
            msg = "缓存策略已保存（下次自动整理或点击「按策略立即整理缓存」时生效）"
        _last_run.clear()
        try:
            from . import coverfx
            coverfx._last_prune = 0.0
        except Exception:
            pass
        return {"ok": True, "message": msg, "policies": policy_specs()}


def touch(path: str) -> None:
    """命中缓存时刷新访问时间，保证 LRU 淘汰的是最久未用的文件。"""
    try:
        os.utime(path, None)
    except Exception:
        pass


def _scan(dirpath: str, now: float):
    """返回 (活跃缓存文件列表, 过期临时文件列表)，每项 (path, size, last_used)。"""
    items = []
    stale_tmp = []
    if not os.path.isdir(dirpath):
        return items, stale_tmp
    for root, dirs, names in os.walk(dirpath):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for nm in names:
            fp = os.path.join(root, nm)
            try:
                if os.path.islink(fp) or not os.path.isfile(fp):
                    continue
                st = os.stat(fp)
            except OSError:
                continue
            if nm.endswith(".tmp") or nm.endswith(".part"):
                if now - st.st_mtime > TMP_MAX_AGE:
                    stale_tmp.append((fp, int(st.st_size), st.st_mtime))
                continue
            items.append((fp, int(st.st_size), max(st.st_mtime, st.st_atime)))
    return items, stale_tmp


def _remove(fp: str) -> int:
    try:
        sz = os.path.getsize(fp)
    except OSError:
        sz = 0
    try:
        os.remove(fp)
        return sz
    except OSError:
        return 0


def maintain_dir(name: str, force: bool = False, protect: Optional[str] = None) -> Dict:
    """按策略整理单个目录缓存；protect 指定当前正在使用、不可删的文件。"""
    p = _DEFS.get(name)
    if not p:
        return {"ok": False, "error": "unknown cache"}
    pol = get_policy(name)
    now = time.time()
    if not force and (now - _last_run.get(name, 0)) < MAINTAIN_INTERVAL:
        return {"ok": True, "skipped": True, "name": name, "removed": 0, "freedBytes": 0}
    lk = _lock_for(name)
    if not lk.acquire(blocking=False):
        return {"ok": True, "skipped": True, "name": name, "removed": 0, "freedBytes": 0}
    try:
        _last_run[name] = now
        dirpath = p["dir"]
        ttl_sec = int(pol["ttlDays"]) * 86400
        cap = int(pol["capMB"]) * 1024 * 1024
        prot = os.path.abspath(protect) if protect else ""
        items, stale_tmp = _scan(dirpath, now)
        removed = 0
        freed = 0
        by_ttl = 0
        by_cap = 0
        for fp, sz, _ in stale_tmp:
            if os.path.abspath(fp) == prot:
                continue
            got = _remove(fp)
            removed += 1
            freed += got
        total = sum(sz for fp, sz, _ in items)
        alive = []
        for fp, sz, used in items:
            if os.path.abspath(fp) == prot:
                alive.append((fp, sz, used))
                continue
            if now - used > ttl_sec:
                got = _remove(fp)
                if got or not os.path.exists(fp):
                    removed += 1
                    by_ttl += 1
                    freed += got
                    total -= sz
                    continue
            alive.append((fp, sz, used))
        if total > cap:
            alive.sort(key=lambda x: x[2])  # 最久未用优先淘汰
            for fp, sz, _ in alive:
                if total <= cap:
                    break
                if os.path.abspath(fp) == prot:
                    continue
                got = _remove(fp)
                if got or not os.path.exists(fp):
                    removed += 1
                    by_cap += 1
                    freed += got
                    total -= sz
        return {"ok": True, "name": name, "removed": removed, "freedBytes": freed,
                "remainingBytes": max(0, total), "byTtl": by_ttl, "byCap": by_cap,
                "ttlDays": int(pol["ttlDays"]), "capMB": int(pol["capMB"])}
    finally:
        lk.release()


def maintain(name: str, force: bool = False, protect: Optional[str] = None) -> Dict:
    if name == "coverfx":
        try:
            from . import coverfx
            pol = get_policy("coverfx")
            return coverfx.prune(limit_bytes=int(pol["capMB"]) * 1024 * 1024,
                                 ttl_seconds=int(pol["ttlDays"]) * 86400, force=force)
        except Exception as e:
            return {"ok": False, "error": str(e)[:160]}
    return maintain_dir(name, force=force, protect=protect)


def maintain_all(force: bool = True) -> Dict:
    results = {}
    for name in POLICY_ORDER:
        results[name] = maintain(name, force=force)
    return {"ok": True, "results": results}


_load_saved()
