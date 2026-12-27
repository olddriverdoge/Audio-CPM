# -*- coding: utf-8 -*-
"""本地缓存容量策略：按「未使用时长 + 总大小上限」自动清理。

默认策略（可用环境变量覆盖）：
  - 封面缓存 cache/covers：3 天未使用清理，上限 150 MB
  - AIF 中间态 cache/aiff：3 天未使用清理，上限 150 MB
  - 波形缓存 cache/wave：14 天未使用清理，上限 30 MB
  - 封面动效 cache/coverfx：14 天未使用清理，上限 150 MB（由 coverfx.prune 处理）

歌曲全部在本地，上述缓存都可以按需重新生成，因此不需要永久保留。
清理顺序：先删超过 TTL 的文件，再按最久未使用（mtime/atime 较旧者优先）淘汰到上限以内。
"""
import os
import threading
import time
from typing import Dict, Optional

from .config import CACHE_DIR, COVER_CACHE_DIR, WAVE_CACHE_DIR

AIFF_DIR = os.path.join(CACHE_DIR, "aiff")
TMP_MAX_AGE = 3600  # 残留 .tmp/.part 超过 1 小时清理

# 名称 -> (目录, TTL 秒, 上限字节)
def _env_int(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name, "") or default)
        return v if v > 0 else default
    except Exception:
        return default


COVER_TTL_DAYS = _env_int("AC2_COVER_TTL_DAYS", 3)
COVER_LIMIT_MB = _env_int("AC2_COVER_LIMIT_MB", 150)
AIF_TTL_DAYS = _env_int("AC2_AIF_TTL_DAYS", 3)
AIF_LIMIT_MB = _env_int("AC2_AIF_LIMIT_MB", 150)
WAVE_TTL_DAYS = _env_int("AC2_WAVE_TTL_DAYS", 14)
WAVE_LIMIT_MB = _env_int("AC2_WAVE_LIMIT_MB", 30)
FX_TTL_DAYS = _env_int("AC2_COVERFX_TTL_DAYS", 14)
FX_LIMIT_MB = _env_int("AC2_COVERFX_LIMIT_MB", 150)

POLICIES = {
    "covers": {"dir": COVER_CACHE_DIR, "ttl_days": COVER_TTL_DAYS,
               "cap_mb": COVER_LIMIT_MB, "label": "封面缓存"},
    "aiff": {"dir": AIFF_DIR, "ttl_days": AIF_TTL_DAYS,
             "cap_mb": AIF_LIMIT_MB, "label": "AIF 中间格式缓存"},
    "wave": {"dir": WAVE_CACHE_DIR, "ttl_days": WAVE_TTL_DAYS,
             "cap_mb": WAVE_LIMIT_MB, "label": "波形缓存"},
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


def describe(name: str) -> str:
    """给空间管理界面展示的策略文案。"""
    if name == "coverfx":
        return "%d 天未使用自动清理 · 上限 %d MB" % (FX_TTL_DAYS, FX_LIMIT_MB)
    p = POLICIES.get(name)
    if not p:
        return ""
    return "%d 天未使用自动清理 · 上限 %d MB" % (p["ttl_days"], p["cap_mb"])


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
    p = POLICIES.get(name)
    if not p:
        return {"ok": False, "error": "unknown cache"}
    now = time.time()
    if not force and (now - _last_run.get(name, 0)) < MAINTAIN_INTERVAL:
        return {"ok": True, "skipped": True, "name": name, "removed": 0, "freedBytes": 0}
    lk = _lock_for(name)
    if not lk.acquire(blocking=False):
        return {"ok": True, "skipped": True, "name": name, "removed": 0, "freedBytes": 0}
    try:
        _last_run[name] = now
        dirpath = p["dir"]
        ttl_sec = p["ttl_days"] * 86400
        cap = p["cap_mb"] * 1024 * 1024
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
                "ttlDays": p["ttl_days"], "capMB": p["cap_mb"]}
    finally:
        lk.release()


def maintain(name: str, force: bool = False, protect: Optional[str] = None) -> Dict:
    if name == "coverfx":
        try:
            from . import coverfx
            return coverfx.prune(limit_bytes=FX_LIMIT_MB * 1024 * 1024,
                                 ttl_seconds=FX_TTL_DAYS * 86400, force=force)
        except Exception as e:
            return {"ok": False, "error": str(e)[:160]}
    return maintain_dir(name, force=force, protect=protect)


def maintain_all(force: bool = True) -> Dict:
    results = {}
    for name in ("covers", "aiff", "wave", "coverfx"):
        results[name] = maintain(name, force=force)
    return {"ok": True, "results": results}
