# -*- coding: utf-8 -*-
"""应用空间管理：统计缓存/数据库/模型占用，提供可重算数据的精细清理与 SQLite 压缩。"""
import os
import json
import shutil
import sqlite3
import time
from typing import Any, Dict, List, Tuple

from . import cache_policy
from .config import (CACHE_DIR, COVER_CACHE_DIR, DATA_DIR, WAVE_CACHE_DIR)

LIB_DB = os.path.join(DATA_DIR, "ac2_library.db")
PREF_DB = os.path.join(DATA_DIR, "ac2_preference.db")
LOG_FILE = os.path.join(DATA_DIR, "ac2.log")
UPDATE_CACHE = os.path.join(DATA_DIR, "ac2_update_cache.json")
AIFF_DIR = os.path.join(CACHE_DIR, "aiff")
FX_DIR = os.path.join(CACHE_DIR, "coverfx")
DAV_DIR = os.path.join(DATA_DIR, "dav_cache")
DSD_DIR = os.path.join(DATA_DIR, "dsd_cache")


def _fmt_sizes(path: str) -> Tuple[int, int]:
    """返回单个文件或目录的 (bytes, fileCount)，不跟随符号链接。"""
    try:
        if os.path.isfile(path) or os.path.islink(path):
            return (os.path.getsize(path) if os.path.isfile(path) else 0), 1
        if not os.path.isdir(path):
            return 0, 0
        total = 0
        files = 0
        for root, dirs, names in os.walk(path):
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
            for name in names:
                fp = os.path.join(root, name)
                try:
                    if os.path.isfile(fp) and not os.path.islink(fp):
                        total += os.path.getsize(fp)
                        files += 1
                except OSError:
                    pass
        return total, files
    except OSError:
        return 0, 0


def _db_files_bytes(path: str) -> int:
    total = 0
    for suffix in ("", "-wal", "-shm", "-journal"):
        fp = path + suffix
        try:
            if os.path.isfile(fp):
                total += os.path.getsize(fp)
        except OSError:
            pass
    return total


def _conn(path: str) -> sqlite3.Connection:
    c = sqlite3.connect(path, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def _qident(name: str) -> str:
    return '"%s"' % str(name).replace('"', '""')


def _estimate_table_bytes(c: sqlite3.Connection, name: str) -> int:
    """dbstat 不可用时的表占用估算：按列值实际存储字节 + 行头/页内开销求和。

    只估算表本身的数据页内容（不含索引、空闲页），用于在 SQLite 未编译
    dbstat 虚拟表的安卓环境里给出有参考意义的非零占用，界面会标「约」。
    """
    qn = _qident(name)
    try:
        cols = [str(r[1]) for r in c.execute("PRAGMA table_info(%s)" % qn).fetchall()]
    except Exception:
        return 0
    if not cols:
        return 0
    parts = []
    for col in cols:
        qc = _qident(col)
        parts.append(
            "(CASE typeof(%s) "
            "WHEN 'text' THEN COALESCE(LENGTH(CAST(%s AS BLOB)), 0) "
            "WHEN 'blob' THEN COALESCE(LENGTH(%s), 0) "
            "WHEN 'integer' THEN CASE "
            "WHEN %s BETWEEN -128 AND 127 THEN 1 "
            "WHEN %s BETWEEN -32768 AND 32767 THEN 2 "
            "WHEN %s BETWEEN -8388608 AND 8388607 THEN 3 "
            "WHEN %s BETWEEN -2147483648 AND 2147483647 THEN 4 "
            "WHEN %s BETWEEN -140737488355328 AND 140737488355327 THEN 6 "
            "ELSE 8 END "
            "WHEN 'real' THEN 8 ELSE 0 END)" % (qc, qc, qc, qc, qc, qc, qc, qc)
        )
    expr = " + ".join(parts)
    try:
        row = c.execute("SELECT COUNT(*), COALESCE(SUM(%s), 0) FROM %s" % (expr, qn)).fetchone()
        n = int(row[0] or 0)
        payload = int(row[1] or 0)
        if n <= 0:
            return 0
        # 近似计入每行 rowid/header/指针与页碎片开销
        overhead = n * (4 + len(cols))
        return int(payload + overhead + int((payload + overhead) * 0.03))
    except Exception:
        return 0


def _table_info(db_path: str) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if not os.path.isfile(db_path):
        return out
    try:
        c = _conn(db_path)
        try:
            names = [r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            dbstat: Dict[str, int] = {}
            has_dbstat = False
            try:
                for name, sz in c.execute("SELECT name, SUM(pgsize) FROM dbstat GROUP BY name"):
                    dbstat[str(name)] = int(sz or 0)
                    has_dbstat = True
            except Exception:
                dbstat = {}
                has_dbstat = False
            for name in names:
                try:
                    rows = int(c.execute("SELECT COUNT(*) FROM %s" % _qident(name)).fetchone()[0])
                except Exception:
                    rows = 0
                b = dbstat.get(name)
                estimated = False
                # 安卓自带 SQLite 常未启用 dbstat：优先用页统计，拿不到（或非空表返回 0）时按内容估算
                if (not has_dbstat) or b is None or (int(b or 0) <= 0 and rows > 0):
                    b = _estimate_table_bytes(c, name) if rows > 0 else 0
                    estimated = rows > 0
                out[name] = {"rows": rows, "bytes": int(b or 0), "bytesEstimated": estimated}
        finally:
            c.close()
    except Exception:
        return out
    return out


def _model_rows() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not os.path.isfile(PREF_DB):
        return out
    try:
        from .preference import preference
        preference._migrate_unnamed_models()
        active = preference.active_model()
        active_id = int(active["id"]) if active else 0
    except Exception:
        active_id = 0
    try:
        c = _conn(PREF_DB)
        try:
            rows = c.execute(
                "SELECT id,version,encoder,name,kind,status,created_at,"
                "LENGTH(weights)+LENGTH(meta)+LENGTH(COALESCE(summary_text,'')) AS bytes "
                "FROM models ORDER BY id DESC").fetchall()
            for r in rows:
                out.append({
                    "id": int(r["id"]), "version": r["version"] or "",
                    "encoder": r["encoder"] or "", "createdAt": float(r["created_at"] or 0),
                    "name": r["name"] or "", "kind": r["kind"] or "main",
                    "status": r["status"] or "published",
                    "bytes": int(r["bytes"] or 0), "active": int(r["id"]) == active_id,
                })
        finally:
            c.close()
    except Exception:
        pass
    return out


def _rm_contents(path: str) -> Tuple[int, int]:
    before_b, before_n = _fmt_sizes(path)
    if not os.path.isdir(path):
        return 0, 0
    for name in os.listdir(path):
        fp = os.path.join(path, name)
        try:
            if os.path.isdir(fp) and not os.path.islink(fp):
                shutil.rmtree(fp, ignore_errors=True)
            else:
                os.remove(fp)
        except OSError:
            pass
    after_b, _ = _fmt_sizes(path)
    return max(0, before_b - after_b), before_n


def _vacuum_db(db_path: str) -> Tuple[bool, int, str]:
    if not os.path.isfile(db_path):
        return True, 0, ""
    before = _db_files_bytes(db_path)
    try:
        c = sqlite3.connect(db_path, timeout=30, isolation_level=None)
        try:
            c.execute("PRAGMA busy_timeout=30000")
            c.execute("VACUUM")
            try:
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
        finally:
            c.close()
        after = _db_files_bytes(db_path)
        return True, max(0, before - after), ""
    except Exception as e:
        return False, 0, str(e)[:200]


def _table_bytes_known(name: str, tables: Dict[str, Dict[str, Any]], db_total: int) -> int:
    t = tables.get(name) or {}
    return int(t.get("bytes") or 0)


def _table_estimated(name: str, tables: Dict[str, Dict[str, Any]]) -> bool:
    t = tables.get(name) or {}
    return bool(t.get("bytesEstimated"))


def overview() -> Dict[str, Any]:
    total_bytes, total_files = _fmt_sizes(DATA_DIR)
    lib_tables = _table_info(LIB_DB)
    pref_tables = _table_info(PREF_DB)
    models = _model_rows()
    lib_bytes = _db_files_bytes(LIB_DB)
    pref_bytes = _db_files_bytes(PREF_DB)

    def _cache_entry(cid, title, desc, rel, full, action, note):
        b, n = _fmt_sizes(full)
        entry = {"id": cid, "title": title, "desc": desc, "path": rel,
                 "bytes": b, "files": n, "deletable": True, "action": action, "note": note}
        if b == 0 and n > 0:
            entry["zeroHint"] = "目录内 %d 个文件均为 0 字节（多为下载/转码中断残留的临时文件），清理即可移除" % n
        return entry

    caches = [
        _cache_entry("cache_covers", "封面缓存", "缩略图与专辑封面提取缓存",
                     "cache/covers", COVER_CACHE_DIR, "cache_covers", "清理后首次浏览会重新提取封面"),
        _cache_entry("cache_wave", "波形缓存", "整曲峰值包络缓存，用于进度波形与落幕计划",
                     "cache/wave", WAVE_CACHE_DIR, "cache_wave", "清理后首次播放会重新解码采样"),
        _cache_entry("cache_coverfx", "封面动效缓存", "主体/背景分层资产与动效数据库记录",
                     "cache/coverfx", FX_DIR, "cache_coverfx", "清理后不会丢失收藏/打星，下次播放会按需重新计算"),
        _cache_entry("cache_aiff", "AIF 中间格式缓存", "DSD/高码率音频转换后的 WAV 中间态",
                     "cache/aiff", AIFF_DIR, "cache_aiff", "播放 DSD/AIF 时按需重新生成"),
        _cache_entry("dav_cache", "WebDAV 临时缓存", "远程音频/封面临时下载文件",
                     "dav_cache", DAV_DIR, "dav_cache", "清理后远程文件再次访问时重新下载"),
        _cache_entry("dsd_cache", "DSD 解码缓存", "DSD 音频临时解码中间文件",
                     "dsd_cache", DSD_DIR, "dsd_cache", "清理后再次播放 DSD 时重新解码"),
        _cache_entry("log", "运行日志", "ac2.log 运行与排查日志",
                     "ac2.log", LOG_FILE, "log", "清空日志；不影响曲库与偏好数据"),
        _cache_entry("update_cache", "更新检查缓存", "最近一次版本检查结果",
                     "ac2_update_cache.json", UPDATE_CACHE, "update_cache", "下次检查更新会重新获取"),
    ]
    _policy_key = {"cache_covers": "covers", "cache_wave": "wave",
                   "cache_aiff": "aiff", "cache_coverfx": "coverfx"}
    for _c in caches:
        _c["policy"] = cache_policy.describe(_policy_key.get(_c["id"], ""))

    model_bytes = sum(int(m.get("bytes") or 0) for m in models)
    pref_rows = {
        "feedback_events": {"title": "星级评价记录", "rows": int((pref_tables.get("feedback_events") or {}).get("rows") or 0),
                            "bytes": _table_bytes_known("feedback_events", pref_tables, pref_bytes),
                            "bytesEstimated": _table_estimated("feedback_events", pref_tables),
                            "protected": True, "note": "训练标签，不提供直接删除"},
        "dislike_archive": {"title": "不喜欢永久封存", "rows": int((pref_tables.get("dislike_archive") or {}).get("rows") or 0),
                            "bytes": _table_bytes_known("dislike_archive", pref_tables, pref_bytes),
                            "bytesEstimated": _table_estimated("dislike_archive", pref_tables),
                            "protected": True, "note": "按你的要求永久保留，不提供删除"},
        "embeddings": {"title": "声学 embedding", "rows": int((pref_tables.get("embeddings") or {}).get("rows") or 0),
                       "bytes": _table_bytes_known("embeddings", pref_tables, pref_bytes),
                       "bytesEstimated": _table_estimated("embeddings", pref_tables),
                       "protected": False, "deletable": True, "action": "pref_embeddings", "note": "清理后训练/分析时按需重新提取"},
        "semantic_embeddings": {"title": "MusicNN 语义画像", "rows": int((pref_tables.get("semantic_profiles") or {}).get("rows") or 0),
                                "bytes": _table_bytes_known("semantic_profiles", pref_tables, pref_bytes),
                                "bytesEstimated": _table_estimated("semantic_profiles", pref_tables),
                                "protected": False, "deletable": True, "action": "pref_semantic", "note": "紧凑存储的标签/概念/音色表征；清理后首次训练/分析会重新跑 MusicNN"},
        "models": {"title": "偏好模型", "rows": len(models), "bytes": model_bytes,
                   "protected": False, "models": models, "note": "已发布模型参与打分投票；可清理草稿模型、删除单个模型或删除全部"},
        "analysis_cache": {"title": "文件夹分析缓存", "rows": int((pref_tables.get("analysis_cache") or {}).get("rows") or 0),
                           "bytes": _table_bytes_known("analysis_cache", pref_tables, pref_bytes),
                           "bytesEstimated": _table_estimated("analysis_cache", pref_tables),
                           "protected": False, "deletable": True, "action": "pref_analysis_cache", "note": "清理后再次打开分析会重新计算"},
    }

    databases = [
        {"id": "library", "title": "曲库索引数据库", "file": "ac2_library.db", "bytes": lib_bytes,
         "tables": [
             {"id": "tracks", "title": "曲库索引曲目", "rows": int((lib_tables.get("tracks") or {}).get("rows") or 0),
              "bytes": _table_bytes_known("tracks", lib_tables, lib_bytes),
              "bytesEstimated": _table_estimated("tracks", lib_tables),
              "deletable": True, "action": "library_tracks", "note": "只清空曲库索引；不会删除音乐文件或目录配置，可重新扫描"},
             {"id": "cover_fx", "title": "封面动效数据库记录", "rows": int((lib_tables.get("cover_fx") or {}).get("rows") or 0),
              "bytes": _table_bytes_known("cover_fx", lib_tables, lib_bytes),
              "bytesEstimated": _table_estimated("cover_fx", lib_tables),
              "deletable": False, "note": "随“封面动效缓存”一起清理"},
             {"id": "cover_fx_skip", "title": "无需动效的专辑标记", "rows": int((lib_tables.get("cover_fx_skip") or {}).get("rows") or 0),
              "bytes": _table_bytes_known("cover_fx_skip", lib_tables, lib_bytes),
              "bytesEstimated": _table_estimated("cover_fx_skip", lib_tables),
              "deletable": False, "note": "保留用户标记；随封面动效全部清理"},
         ]},
        {"id": "preference", "title": "个人喜好数据库", "file": "ac2_preference.db", "bytes": pref_bytes,
         "tables": [dict({"id": k}, **v) for k, v in pref_rows.items()]},
    ]

    # 根级饼/条图分类：缓存 + 两个数据库 + 日志 + 其他（配置/任务/预设）
    chart = [{"id": c["id"], "label": c["title"], "bytes": c["bytes"]} for c in caches
             if c["bytes"] > 0]
    chart.append({"id": "db_library", "label": "曲库数据库", "bytes": lib_bytes})
    chart.append({"id": "db_preference", "label": "喜好数据库", "bytes": pref_bytes})
    other = max(0, total_bytes - sum(x["bytes"] for x in chart))
    if other > 0:
        chart.append({"id": "other", "label": "其他配置/预设", "bytes": other})
    disk_total = disk_free = 0
    try:
        du = shutil.disk_usage(DATA_DIR)
        disk_total, disk_free = int(du.total), int(du.free)
    except Exception:
        pass
    return {
        "ok": True, "dataDir": DATA_DIR, "totalBytes": total_bytes, "totalFiles": total_files,
        "diskTotal": disk_total, "diskFree": disk_free,
        "chart": chart, "caches": caches, "databases": databases,
        "policies": cache_policy.policy_specs(),
        "models": models, "modelBytes": model_bytes,
        "prefDbBytes": pref_bytes, "libDbBytes": lib_bytes,
        "protectedNotes": [
            "不喜欢永久封存记录永不提供删除入口；",
            "星级评价是训练标签，只展示占用，不提供直接清空；",
            "空间统计不包含音乐文件本身；",
            "数据库总大小按文件精确统计；若系统 SQLite 不支持 dbstat 页统计，表占用会按字段内容估算并标「约」。",
        ],
    }


def _active_model_id() -> int:
    try:
        from .preference import preference
        m = preference.active_model()
        return int(m["id"]) if m else 0
    except Exception:
        return 0


def _training_running() -> bool:
    try:
        from .preference import preference
        return bool(preference.training_state().get("running"))
    except Exception:
        return False


def _library_scanning() -> bool:
    try:
        from .library import library
        return bool(library.state().get("scanning"))
    except Exception:
        return False


def clean(action: str, model_id: int = 0) -> Dict[str, Any]:
    action = str(action or "").strip()
    freed = 0
    msg = ""
    auto_vacuum = False
    before_total, _ = _fmt_sizes(DATA_DIR)

    cache_actions = {
        "cache_covers": COVER_CACHE_DIR, "cache_wave": WAVE_CACHE_DIR,
        "cache_aiff": AIFF_DIR, "dav_cache": DAV_DIR, "dsd_cache": DSD_DIR,
    }
    if action in cache_actions:
        freed, n = _rm_contents(cache_actions[action])
        msg = "已清理 %d 个缓存文件" % n
    elif action == "cache_coverfx":
        try:
            from . import coverfx
            res = coverfx.clear("all")
            freed = int(res.get("removed") or 0)
            freed = max(freed, 0)
            # 用清理前后差值统计真实释放（DB 行在压缩后回收）
            auto_vacuum = True
            msg = "已清理封面动效缓存"
        except Exception as e:
            return {"ok": False, "error": "清理封面动效缓存失败：%s" % str(e)[:160]}
    elif action == "log":
        try:
            before = _fmt_sizes(LOG_FILE)[0]
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.write("")
            freed = before
            msg = "已清空运行日志"
        except Exception as e:
            return {"ok": False, "error": "清空日志失败：%s" % str(e)[:160]}
    elif action == "update_cache":
        try:
            if os.path.isfile(UPDATE_CACHE):
                freed = os.path.getsize(UPDATE_CACHE)
                os.remove(UPDATE_CACHE)
            msg = "已删除更新检查缓存"
        except Exception as e:
            return {"ok": False, "error": "删除更新缓存失败：%s" % str(e)[:160]}
    elif action == "library_tracks":
        if _library_scanning():
            return {"ok": False, "error": "曲库正在扫描，请稍后再清理曲库索引"}
        if not os.path.isfile(LIB_DB):
            msg = "曲库数据库尚不存在"
        else:
            try:
                c = _conn(LIB_DB)
                try:
                    c.execute("DELETE FROM tracks")
                    c.commit()
                finally:
                    c.close()
                ok, freed, err = _vacuum_db(LIB_DB)
                if not ok:
                    return {"ok": False, "error": "清空曲库索引后压缩失败：%s" % err}
                msg = "已清空曲库索引，保留曲库目录配置，可重新扫描"
            except Exception as e:
                return {"ok": False, "error": "清理曲库索引失败：%s" % str(e)[:160]}
    elif action in ("pref_embeddings", "pref_semantic", "pref_analysis_cache",
                    "pref_models_old", "pref_models_all", "pref_model"):
        if _training_running():
            return {"ok": False, "error": "模型正在训练，请等待训练结束后再清理偏好数据"}
        if not os.path.isfile(PREF_DB):
            msg = "个人喜好数据库尚不存在"
        else:
            try:
                from .preference import preference
                with preference._lock:
                    c = _conn(PREF_DB)
                    try:
                        if action == "pref_embeddings":
                            c.execute("DELETE FROM embeddings")
                            c.commit(); msg = "已清空声学 embedding；下次训练/分析会按需重算"
                        elif action == "pref_semantic":
                            c.execute("DELETE FROM semantic_profiles")
                            c.execute("DELETE FROM semantic_embeddings")
                            c.commit(); msg = "已清空 MusicNN 语义画像；下次训练/分析会重新提取"
                        elif action == "pref_analysis_cache":
                            c.execute("DELETE FROM analysis_cache")
                            c.commit(); msg = "已清空文件夹分析缓存"
                        elif action == "pref_models_old":
                            # 多模型时代：「删除旧模型/草稿模型」只清理未发布的草稿，绝不动已发布模型
                            c.execute("DELETE FROM models WHERE COALESCE(status,'published') <> 'published'")
                            c.execute("DELETE FROM analysis_cache WHERE model_id NOT IN (SELECT id FROM models)")
                            c.commit(); msg = "已删除未发布的草稿模型（已发布模型全部保留）"
                        elif action == "pref_models_all":
                            c.execute("DELETE FROM models")
                            c.execute("DELETE FROM analysis_cache")
                            c.commit(); msg = "已删除全部偏好模型与分析缓存；需要重新训练"
                        elif action == "pref_model":
                            mid = int(model_id or 0)
                            aid = _active_model_id()
                            row = c.execute("SELECT id FROM models WHERE id=?", (mid,)).fetchone()
                            if not row:
                                return {"ok": False, "error": "模型版本不存在"}
                            c.execute("DELETE FROM models WHERE id=?", (mid,))
                            c.execute("DELETE FROM analysis_cache WHERE model_id=?", (mid,))
                            if mid == aid:
                                nxt = c.execute(
                                    "SELECT id FROM models ORDER BY id DESC LIMIT 1").fetchone()
                                if nxt:
                                    c.execute(
                                        "INSERT INTO pref_meta(key,value) VALUES(?,?) "
                                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                                        ("active_model_id", json.dumps(int(nxt["id"]))),
                                    )
                                else:
                                    c.execute("DELETE FROM pref_meta WHERE key='active_model_id'")
                            c.commit(); msg = "已删除模型 #%d" % mid
                    finally:
                        c.close()
                ok, freed, err = _vacuum_db(PREF_DB)
                if not ok:
                    return {"ok": False, "error": "清理完成但压缩数据库失败：%s" % err}
            except Exception as e:
                return {"ok": False, "error": "清理偏好数据失败：%s" % str(e)[:160]}
    else:
        return {"ok": False, "error": "不支持的空间清理操作"}

    if action == "cache_coverfx" or auto_vacuum:
        ok, vf, _ = _vacuum_db(LIB_DB)
        freed += vf
    after_total, _ = _fmt_sizes(DATA_DIR)
    actual_freed = max(0, before_total - after_total)
    return {"ok": True, "action": action, "message": msg,
            "freedBytes": actual_freed, "estimatedBytes": freed,
            "overview": overview()}


def save_policies(updates: Any = None, reset: bool = False) -> Dict[str, Any]:
    """保存缓存自动清理的 TTL/上限配置；reset=True 恢复默认策略。"""
    res = cache_policy.set_policies(updates=updates, reset=bool(reset))
    if not res.get("ok"):
        return res
    return {"ok": True, "message": res.get("message") or "缓存策略已保存",
            "policies": cache_policy.policy_specs(), "overview": overview()}


def prune_all() -> Dict[str, Any]:
    """立即按 TTL 与容量上限整理各类缓存（等价于启动时的自动整理）。"""
    before_total, _ = _fmt_sizes(DATA_DIR)
    res = cache_policy.maintain_all(force=True)
    after_total, _ = _fmt_sizes(DATA_DIR)
    removed = 0
    freed = 0
    for item in (res.get("results") or {}).values():
        try:
            removed += int(item.get("removed") or 0)
            freed += int(item.get("freedBytes") or 0)
        except Exception:
            pass
    actual = max(0, before_total - after_total)
    msg = "已按策略整理缓存" + ("，删除 %d 个文件" % removed if removed else "，无需清理")
    if actual:
        msg += "，释放 %s" % _fmt_bytes(actual)
    return {"ok": True, "message": msg, "removed": removed,
            "freedBytes": actual, "estimatedBytes": freed,
            "results": res.get("results") or {}, "overview": overview()}


def _fmt_bytes(n: int) -> str:
    n = float(max(0, n or 0))
    if n < 1024:
        return "%d B" % n
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024)
    if n < 1024 * 1024 * 1024:
        return "%.1f MB" % (n / (1024 * 1024))
    return "%.2f GB" % (n / (1024 * 1024 * 1024))


def vacuum_db(which: str = "all") -> Dict[str, Any]:
    which = (which or "all").lower()
    targets = []
    if which in ("library", "all"):
        targets.append(("library", LIB_DB))
    if which in ("preference", "all"):
        targets.append(("preference", PREF_DB))
    if not targets:
        return {"ok": False, "error": "未知数据库"}
    if which in ("library", "all") and _library_scanning():
        return {"ok": False, "error": "曲库正在扫描，暂不能压缩曲库数据库"}
    if which in ("preference", "all") and _training_running():
        return {"ok": False, "error": "模型正在训练，暂不能压缩偏好数据库"}
    total_freed = 0
    for name, path in targets:
        ok, freed, err = _vacuum_db(path)
        if not ok:
            return {"ok": False, "error": "%s 压缩失败：%s" % (name, err)}
        total_freed += freed
    return {"ok": True, "message": "数据库已压缩", "freedBytes": total_freed, "overview": overview()}
