# -*- coding: utf-8 -*-
"""封面动效：一次性分析 + 资产落盘 + SQLite 索引（0.6.0 起）。

设计边界
- **只做"切歌时算一次"**，动画阶段由前端纯 CSS 合成，后端不参与逐帧。
- 不做模型推理（分类器是下一阶段）；本版用 16×16 采样的纯图像统计做启发式判定，
  零新依赖、毫秒级。接口与字段已按将来接 TFLite 的形状预留（mode/params/mask/depth）。
- 大图先降采样再算：`max_px` 由设置决定（渲染上限），任何超过的封面都会先缩到上限，
  避免 3000px 原图直接 decode 把内存打满。
- 缓存三层：
  1. `cover_fx` 表：元数据（封面哈希、模式、参数、资产路径、尺寸、用量）
  2. 资产文件：`cache/coverfx/<前2位>/<hash>/subject.jpg` 与 `bg.jpg`
  3. 曲库索引：`album_key` 聚合一列，便于"整张专辑清除/标记无需动效"
- `cover_hash` 用**封面图像字节**的 md5，不是文件路径：同一张专辑里每首歌内嵌同一封面，
  哈希天然相同，换歌不重算；换封面/换文件自动失效。
"""
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
from typing import Dict, Optional

from . import ffbin
from . import scene_gen
from .config import CACHE_DIR
from .ffmpeg import execute
from .library import DB_FILE
from .meta import cover_bytes
from .storage import parse_ref

FX_DIR = os.path.join(CACHE_DIR, "coverfx")
try:
    os.makedirs(FX_DIR, exist_ok=True)
except Exception:
    pass
EFFECT_VER = "fx12"          # 渲染参数版本：改参数就换这个，旧缓存自动失效
PROBE_N = 32                # 统计采样边长（32×32=1024 像素，够看纹理又不慢）
MIN_PX, MAX_PX = 240, 1440
DEFAULT_PX = 720
def _env_int(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name, "") or default)
        return v if v > 0 else default
    except Exception:
        return default


CACHE_LIMIT_BYTES = _env_int("AC2_COVERFX_LIMIT_MB", 150) * 1024 * 1024
CACHE_TTL_SECONDS = _env_int("AC2_COVERFX_TTL_DAYS", 14) * 86400
PRUNE_INTERVAL = 120.0
_last_prune = 0.0
LOCK = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cover_fx (
    cover_hash   TEXT NOT NULL,
    effect_ver   TEXT NOT NULL,
    album_key    TEXT DEFAULT '',
    mode         TEXT NOT NULL,
    params       TEXT DEFAULT '{}',
    subject      TEXT DEFAULT '',
    bg           TEXT DEFAULT '',
    natural_score REAL DEFAULT 0,
    width        INTEGER DEFAULT 0,
    height       INTEGER DEFAULT 0,
    bytes        INTEGER DEFAULT 0,
    status       INTEGER DEFAULT 0,
    last_used    REAL DEFAULT 0,
    created_at   REAL DEFAULT 0,
    PRIMARY KEY (cover_hash, effect_ver)
);
CREATE INDEX IF NOT EXISTS idx_cover_fx_album ON cover_fx(album_key);
CREATE INDEX IF NOT EXISTS idx_cover_fx_used ON cover_fx(last_used);
CREATE TABLE IF NOT EXISTS cover_fx_skip (
    album_key  TEXT PRIMARY KEY,
    created_at REAL NOT NULL
);
"""


_DB_INIT_LOCK = threading.Lock()
_DB_SCHEMA_READY = False


def _conn():
    os.makedirs(os.path.dirname(DB_FILE) or '.', exist_ok=True)
    c = sqlite3.connect(DB_FILE, timeout=5)
    global _DB_SCHEMA_READY
    if not _DB_SCHEMA_READY:
        with _DB_INIT_LOCK:
            if not _DB_SCHEMA_READY:
                c.execute("PRAGMA journal_mode=WAL")
                c.executescript(_SCHEMA)
                c.commit()
                _DB_SCHEMA_READY = True
    return c


def _clamp_px(v) -> int:
    try:
        v = int(v)
    except (TypeError, ValueError):
        return DEFAULT_PX
    return max(MIN_PX, min(MAX_PX, v))


def _asset_path(h: str, name: str) -> str:
    return os.path.join(FX_DIR, h[:2], h, name)


def _url_for(h: str, name: str) -> str:
    # 静态缓存目录由 coverfx_api 挂载到 /coverfx
    return f"/coverfx/{h[:2]}/{h}/{name}"


def _skiplist(c) -> set:
    return {r[0] for r in c.execute("SELECT album_key FROM cover_fx_skip")}


def _stat_bytes(raw: bytes):
    """把 PROBE_N×PROBE_N 的 RGB 原始字节算成几个判别特征。

    不引入 numpy / PIL：ffmpeg 缩到 32×32 rawvideo（3072 字节），纯 Python 够用。

    - colors: 4bit 量化后的唯一色数（照片通常 >45，平面设计 <35）
    - edge  : 相邻像素单通道平均差（整体“有多花”）
    - ratio : 相邻差 >12 的比例（纹理铺满 vs 只有几条硬边）
    - sat   : 平均单像素饱和度；lum: 平均亮度
    """
    n = PROBE_N
    need = n * n * 3
    if len(raw) < need:
        return None
    px = [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, need, 3)]
    quant = {(r >> 4, g >> 4, b >> 4) for r, g, b in px}
    sat = sum((max(p) - min(p)) for p in px) / (255.0 * len(px))
    lum = sum((r * 299 + g * 587 + b * 114) / 1000.0 for r, g, b in px) / len(px) / 255.0
    diffs = []
    for y in range(n):
        for x in range(n - 1):
            a = px[y * n + x]
            b = px[y * n + x + 1]
            diffs.append((abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])) / 3.0)
    for y in range(n - 1):
        for x in range(n):
            a = px[y * n + x]
            b = px[(y + 1) * n + x]
            diffs.append((abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])) / 3.0)
    edge = sum(diffs) / len(diffs) if diffs else 0.0
    ratio = sum(1 for d in diffs if d > 12) / len(diffs) if diffs else 0.0
    return {"colors": len(quant), "sat": sat, "edge": edge, "ratio": ratio, "lum": lum}


def _classify(st: Dict) -> Dict:
    """启发式：照片（色彩丰富 + 纹理铺满）→ parallax；平面设计 → breath。

    阈值来自 4 张真实专辑封面 + 2 张合成平面图的实测分布：
    照片 colors 53~125 / ratio 0.19~0.44；平面 colors 15~25 / ratio 0.03~0.10。
    """
    if not st:
        return {"mode": "breath", "score": 0.2, "why": "probe_failed_fallback"}
    c, edge, ratio = st["colors"], st["edge"], st.get("ratio", 0.0)
    if c >= 45 and ratio >= 0.12:
        score = min(0.95, 0.55 + (c - 45) / 300.0 + (ratio - 0.12) * 1.5)
    elif c >= 90:
        score = 0.55          # 色彩很多但纹理弱（大渐变/色块海报）：轻微视差更稳
    else:
        score = max(0.08, min(0.45, (c / 120.0) * 0.35 + ratio * 0.6))
    mode = "parallax" if score >= 0.5 else "breath"
    return {"mode": mode, "score": round(score, 3),
            "why": f"colors={c} ratio={ratio:.2f} edge={edge:.1f}"}


def _params_for(mode: str, st: Optional[Dict]) -> Dict:
    """动画参数：周期、幅度、背景放大、光效强度。周期单位秒。"""
    if mode == "parallax":
        return {"amp": 7, "period": 13, "scale": 1.06, "light": 0.10, "blur": 18}
    if mode == "breath":
        return {"amp": 2.5, "period": 10, "scale": 1.10, "light": 0.16, "blur": 22}
    return {}


def _ffmpeg_scale(src: str, dst: str, max_px: int, blur: int = 0):
    """长边缩到 max_px，短边等比；可选高斯模糊。输出 jpg。

    返回 (ok, err)：失败时把 stderr 摘要带出去，诊断页才能看到真机 ffmpeg 报什么。
    """
    vf = f"scale='min({max_px},iw)':-2"
    if blur:
        vf += f",gblur=sigma={blur}"
    cmd = ffbin.cmd('-y', '-v', 'error', '-i', src, '-an', '-vframes', '1', '-vf', vf,
                    '-q:v', '4', dst)
    ok, err = execute(cmd, timeout=30)
    good = ok and os.path.exists(dst) and os.path.getsize(dst) > 0
    return good, ('' if good else str(err or 'no output')[:160])


def _probe_raw(src: str, dst: str = '') -> Optional[bytes]:
    """缩到 16×16 RGB 取 768 字节统计样本。

    Android 上 ffmpeg 往 pipe 写偶尔拿不到数据（子进程/管道限制），
    所以先试 pipe，失败再落成临时文件读回来。
    """
    want = PROBE_N * PROBE_N * 3
    last_err = ''
    if dst:
        cmd = ffbin.cmd('-y', '-v', 'error', '-i', src, '-vf', f'scale={PROBE_N}:{PROBE_N},format=rgb24',
                        '-f', 'rawvideo', '-pix_fmt', 'rgb24', dst)
        ok, err = execute(cmd, timeout=30)
        if ok and os.path.exists(dst):
            try:
                with open(dst, 'rb') as f:
                    data = f.read(want)
                if len(data) >= want:
                    return data, ''
                last_err = 'short read %d/%d' % (len(data), want)
            except Exception as e:
                last_err = str(e)[:120]
        else:
            last_err = str(err or 'ffmpeg failed')[:160]
        try:
            os.remove(dst)
        except Exception:
            pass
    cmd = ffbin.cmd('-v', 'error', '-i', src, '-vf', f'scale={PROBE_N}:{PROBE_N},format=rgb24',
                    '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1')
    try:
        import subprocess
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=20, env=ffbin.ENV)
        if r.returncode == 0 and len(r.stdout) >= want:
            return r.stdout, ''
        last_err = (last_err or '') + ' pipe rc=%s len=%s' % (r.returncode, len(r.stdout))
    except Exception as e:
        last_err = (last_err or '') + ' pipe:%s' % str(e)[:80]
    return None, last_err


_SCENE_CACHE: Dict[str, Optional[Dict]] = {}
_CLIENT: Dict = {}
_PATH_COVER_CACHE: Dict[str, tuple] = {}
_PATH_COVER_CACHE_LIMIT = 512


def _cover_identity(path: str, need_data: bool = False):
    """返回 (hash, mime, bytes_len, data_or_None)。

    同一个音频文件的嵌入封面在文件 mtime/size 不变时不会变化：缓存 (mtime, size) → hash，
    避免每次切换曲目/预计算都重新用 mutagen 解析音频并整张封面 md5。需要原始字节时才读。
    """
    try:
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None
    rec = _PATH_COVER_CACHE.get(path)
    if sig is not None and rec and rec[0] == sig:
        if need_data:
            got = cover_bytes(path)
            if not got:
                return None
            data, mime = got
            h = hashlib.md5(data).hexdigest()
            _PATH_COVER_CACHE[path] = (sig, h, mime, len(data))
            return h, mime, len(data), data
        return rec[1], rec[2], rec[3], None
    got = cover_bytes(path)
    if not got:
        return None
    data, mime = got
    h = hashlib.md5(data).hexdigest()
    if sig is not None:
        if len(_PATH_COVER_CACHE) >= _PATH_COVER_CACHE_LIMIT:
            _PATH_COVER_CACHE.clear()
        _PATH_COVER_CACHE[path] = (sig, h, mime, len(data))
    return h, mime, len(data), data


def client_report(d: Optional[Dict] = None) -> Dict:
    """前端渲染器自报状态（WebGL2/是否生效/报错），给 diag 用。"""
    if d:
        _CLIENT.clear()
        _CLIENT.update({k: d[k] for k in d if isinstance(k, str)})
        _CLIENT['ts'] = time.time()
    return dict(_CLIENT)


def _scene_disk_path(subject_p: str) -> str:
    return os.path.join(os.path.dirname(subject_p), 'scene_%s_%s.json' % (EFFECT_VER, scene_gen.SCENE_VER))


def _scene_for(h: str, subject_p: str, st: Optional[Dict]) -> Optional[Dict]:
    """封面 → scene.json（规则式，无模型）。同一封面只算一次，并落盘复用。"""
    key = h + ':' + EFFECT_VER
    if key in _SCENE_CACHE:
        return _SCENE_CACHE[key]
    sc = None
    disk_p = _scene_disk_path(subject_p)
    try:
        if os.path.isfile(disk_p):
            with open(disk_p, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and isinstance(loaded.get('layers'), list) and loaded.get('layers'):
                sc = loaded
                sc['layers'][0]['src'] = _url_for(h, 'subject.jpg')
    except Exception:
        sc = None
    if sc is None:
        try:
            scene_gen.set_runner(ffbin.cmd, ffbin.ENV)
            sc = scene_gen.build_scene(subject_p, st)
            if sc:
                sc['layers'][0]['src'] = _url_for(h, 'subject.jpg')
                try:
                    tmp_p = '%s.%d.%d.tmp' % (disk_p, os.getpid(), threading.get_ident())
                    with open(tmp_p, 'w', encoding='utf-8') as f:
                        json.dump(sc, f, ensure_ascii=False)
                    os.replace(tmp_p, disk_p)
                except Exception:
                    pass
        except Exception:
            sc = None
    if len(_SCENE_CACHE) > 64:
        _SCENE_CACHE.clear()
    _SCENE_CACHE[key] = sc
    return sc


def ensure(path: str, album: str = '', max_px=DEFAULT_PX, ver: str = EFFECT_VER,
           peek: bool = False, force: bool = False) -> Dict:
    """取（或生成）某首歌封面的动效数据。同步，调用方放线程池。"""
    max_px = _clamp_px(max_px)
    # 前端 Player.current 常是 local: 前缀的 URI；直接喂给 mutagen 会打不开
    ref = parse_ref(path)
    if ref.kind != 'local':
        return {"ok": False, "error": "unsupported_source", "mode": "none"}
    path = ref.path
    ident = _cover_identity(path)
    if not ident:
        return {"ok": False, "error": "no_cover", "mode": "none"}
    h, _mime, _n, data = ident
    album = (album or '').strip()

    with LOCK:
        c = _conn()
        try:
            if album and album in _skiplist(c):
                return {"ok": True, "hash": h, "mode": "none", "skipped": True,
                        "album": album, "params": {}}
            row = None if force else c.execute(
                "SELECT mode, params, subject, bg, natural_score, width, height "
                "FROM cover_fx WHERE cover_hash=? AND effect_ver=?", (h, ver)).fetchone()
            if row and row[0] == 'none':
                # 0.6.3 及以前 probe 失败会写死 none，这种缓存视为无效
                row = None
            if row and row[2] and os.path.exists(row[2]):
                c.execute("UPDATE cover_fx SET last_used=? WHERE cover_hash=? AND effect_ver=?",
                          (time.time(), h, ver))
                c.commit()
                _sp = _asset_path(h, 'subject.jpg')
                return {"ok": True, "hash": h, "mode": row[0], "params": json.loads(row[1] or '{}'),
                        "scene": _scene_for(h, _sp, None),
                        "subject": _url_for(h, 'subject.jpg'),
                        "bg": _url_for(h, 'bg.jpg') if row[3] and os.path.exists(row[3]) else '',
                        "score": row[4], "width": row[5], "height": row[6],
                        "album": album, "cached": True, "max_px": max_px}
        finally:
            c.close()

    if peek:
        # 只查不生成：切换歌曲时先看有没有现成结果，没有就保持静态封面
        return {"ok": True, "hash": h, "mode": "none", "params": {},
                "album": album, "cached": False, "peek": True, "max_px": max_px}

    # 未命中：落原图 → 统计 → 分类 → 生成资产
    if data is None:
        got = cover_bytes(path)
        if got and hashlib.md5(got[0]).hexdigest() == h:
            data = got[0]
        else:
            ident = _cover_identity(path, need_data=True)
            if not ident or not ident[3]:
                return {"ok": False, "error": "no_cover", "mode": "none"}
            h, data = ident[0], ident[3]
    folder = os.path.dirname(_asset_path(h, 'subject.jpg'))
    os.makedirs(folder, exist_ok=True)
    src = os.path.join(folder, '.src')
    with open(src, 'wb') as f:
        f.write(data)

    st = None
    probe_err = ''
    if ffbin.available():
        raw, probe_err = _probe_raw(src, os.path.join(folder, '.probe.raw'))
        st = _stat_bytes(raw) if raw else None

    cls = _classify(st)
    mode = cls["mode"]
    params = _params_for(mode, st)
    subject_p = _asset_path(h, 'subject.jpg')
    bg_p = _asset_path(h, 'bg.jpg')
    ok_subject, sub_err = False, ''
    ok_bg, bg_err = False, ''

    if ffbin.available():
        ok_subject, sub_err = _ffmpeg_scale(src, subject_p, max_px, 0)
        ok_bg, bg_err = _ffmpeg_scale(src, bg_p, 96, 0)
    if not ok_subject:
        # 无 ffmpeg：直接复用原图（前端会用 CSS 限制显示尺寸）
        shutil.copyfile(src, subject_p)
        ok_subject = os.path.exists(subject_p)
    try:
        os.remove(src)
    except Exception:
        pass

    w = hgt = 0
    total = 0
    for p in (subject_p, bg_p):
        if os.path.exists(p):
            total += os.path.getsize(p)
    if ok_subject:
        try:
            from struct import unpack
            with open(subject_p, 'rb') as f:
                head = f.read(2)
            if head == b'\xff\xd8':
                # 交给浏览器解码后回报真实尺寸；这里先记 0，前端会用 naturalWidth 覆盖
                w = hgt = 0
        except Exception:
            pass

    with LOCK:
        c = _conn()
        try:
            now = time.time()
            c.execute(
                "INSERT INTO cover_fx (cover_hash, effect_ver, album_key, mode, params, subject, bg,"
                " natural_score, width, height, bytes, status, last_used, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(cover_hash, effect_ver) DO UPDATE SET"
                " album_key=excluded.album_key, mode=excluded.mode, params=excluded.params,"
                " subject=excluded.subject, bg=excluded.bg, natural_score=excluded.natural_score,"
                " bytes=excluded.bytes, status=0, last_used=excluded.last_used",
                (h, ver, album, mode, json.dumps(params, ensure_ascii=False),
                 subject_p, bg_p if ok_bg else '', cls["score"], w, hgt, total, 0, now, now))
            c.commit()
        finally:
            c.close()

    if not st and probe_err:
        cls = dict(cls, why=cls.get("why", "") + " | probe:" + probe_err)
    _maybe_prune()
    return {"ok": True, "hash": h, "mode": mode, "params": params,
            "scene": _scene_for(h, subject_p, st),
            "subject": _url_for(h, 'subject.jpg'), "bg": _url_for(h, 'bg.jpg') if ok_bg else '',
            "score": cls["score"], "why": cls.get("why", ''), "album": album,
            "probe_err": probe_err, "sub_err": sub_err, "bg_err": bg_err,
            "width": w, "height": hgt, "cached": False, "max_px": max_px}


def album_of(path: str) -> str:
    """从曲库索引取专辑名（只用于 skip 判定与展示，取不到就空串）。"""
    ref = parse_ref(path)
    if ref.kind != 'local':
        return ''
    try:
        c = _conn()
        try:
            row = c.execute("SELECT album FROM tracks WHERE path=? LIMIT 1", (ref.path,)).fetchone()
            return (row[0] if row and row[0] else '')
        finally:
            c.close()
    except Exception:
        return ''


def diag(path: str, album: str = '', max_px=DEFAULT_PX, compute: bool = True,
         force: bool = False) -> Dict:
    """一站式诊断：路径解析、有没有内嵌封面、ffmpeg、动效结果/失败原因。

    直接给 /api/playback/diag 用，用户不用自己拼 path 参数。
    """
    out = {"ok": True, "input": path, "ffmpeg": ffbin.available(),
           "max_px": _clamp_px(max_px), "compute": bool(compute),
           "client": client_report()}
    if not path:
        out.update({"ok": False, "error": "no_playing"})
        return out
    ref = parse_ref(path)
    out["kind"] = ref.kind
    out["path"] = ref.path
    out["exists"] = os.path.isfile(ref.path) if ref.kind == 'local' else None
    if ref.kind != 'local':
        out.update({"ok": False, "error": "unsupported_source"})
        return out
    got = cover_bytes(ref.path)
    out["has_cover"] = bool(got)
    out["cover_bytes"] = len(got[0]) if got else 0
    if not got:
        out.update({"ok": False, "error": "no_cover"})
        return out
    album = album or album_of(ref.path)
    out["album"] = album
    d = ensure(path, album, max_px, EFFECT_VER, not compute, force)
    for k in ("mode", "cached", "score", "why", "subject", "bg", "skipped", "error",
              "probe_err", "sub_err", "bg_err"):
        if k in d:
            out[k] = d[k]
    sc = d.get("scene")
    if sc:
        out["scene"] = {"tag": sc.get("tag"),
                        "elements": [l.get("element") for l in sc.get("layers", []) if l.get("type") == "particle"],
                        "pool": [l.get("element") for l in sc.get("pool", [])],
                        "text_boxes": len((sc.get("layers") or [{}])[0].get("text_boxes") or [])}
    else:
        out["scene"] = {"why": scene_gen.LAST_ERROR or "scene_failed"}
    out["client"] = client_report()
    out["ok"] = bool(d.get("ok"))
    return out


def stats() -> Dict:
    with LOCK:
        c = _conn()
        try:
            n, total, ok_n = 0, 0, 0
            for mode, sz, st in c.execute("SELECT mode, bytes, status FROM cover_fx"):
                n += 1
                total += sz or 0
                if mode != 'none':
                    ok_n += 1
            skipped = c.execute("SELECT COUNT(*) FROM cover_fx_skip").fetchone()[0]
            limit_mb = CACHE_LIMIT_BYTES // 1048576
            try:
                from . import cache_policy
                limit_mb = int(cache_policy.get_policy("coverfx").get("capMB") or limit_mb)
            except Exception:
                pass
            return {"ok": True, "rows": n, "active": ok_n, "bytes": total,
                    "mb": round(total / 1048576.0, 1), "skipped_albums": skipped,
                    "limit_mb": limit_mb}
        finally:
            c.close()


def clear(scope: str = 'all', album: str = '', cover_hash: str = '') -> Dict:
    """清除缓存。all=全部；album=某专辑；hash=单张封面。"""
    scope = (scope or 'all').lower()
    removed = 0
    with LOCK:
        c = _conn()
        try:
            if scope == 'hash' and cover_hash:
                rows = c.execute("SELECT cover_hash FROM cover_fx WHERE cover_hash=?",
                                 (cover_hash,)).fetchall()
                c.execute("DELETE FROM cover_fx WHERE cover_hash=?", (cover_hash,))
            elif scope == 'album' and album:
                rows = c.execute("SELECT cover_hash FROM cover_fx WHERE album_key=?",
                                 (album,)).fetchall()
                c.execute("DELETE FROM cover_fx WHERE album_key=?", (album,))
            else:
                rows = c.execute("SELECT cover_hash FROM cover_fx").fetchall()
                c.execute("DELETE FROM cover_fx")
                c.execute("DELETE FROM cover_fx_skip")
            c.commit()
            for (h,) in rows:
                d = os.path.join(FX_DIR, h[:2], h)
                try:
                    shutil.rmtree(d, ignore_errors=True)
                    removed += 1
                except Exception:
                    pass
            if scope == 'all':
                try:
                    shutil.rmtree(FX_DIR, ignore_errors=True)
                except Exception:
                    pass
        finally:
            c.close()
    return {"ok": True, "removed": removed, "scope": scope}


def mark_skip(album: str, skip: bool = True) -> Dict:
    album = (album or '').strip()
    if not album:
        return {"ok": False, "error": "album required"}
    with LOCK:
        c = _conn()
        try:
            if skip:
                c.execute("INSERT OR REPLACE INTO cover_fx_skip (album_key, created_at) VALUES (?,?)",
                          (album, time.time()))
            else:
                c.execute("DELETE FROM cover_fx_skip WHERE album_key=?", (album,))
            c.commit()
        finally:
            c.close()
    return {"ok": True, "album": album, "skip": bool(skip)}


def _maybe_prune() -> None:
    try:
        prune()
    except Exception:
        pass


def prune(limit_bytes: int = None, ttl_seconds: int = None,
          force: bool = False) -> Dict:
    """先按未使用时长删除过期项，再按 last_used 淘汰，直到总字节低于上限。

    未显式传入时读取「空间管理」里保存的当前策略（cache_policy），
    环境变量/默认值仅作为缺省策略。"""
    global _last_prune
    if limit_bytes is None or ttl_seconds is None:
        cur_cap, cur_ttl = CACHE_LIMIT_BYTES, CACHE_TTL_SECONDS
        try:
            from . import cache_policy
            pol = cache_policy.get_policy("coverfx")
            cur_cap = int(pol.get("capMB") or 0) * 1024 * 1024 or cur_cap
            cur_ttl = int(pol.get("ttlDays") or 0) * 86400 or cur_ttl
        except Exception:
            pass
        if limit_bytes is None:
            limit_bytes = cur_cap
        if ttl_seconds is None:
            ttl_seconds = cur_ttl
    now = time.time()
    with LOCK:
        if not force and (now - _last_prune) < PRUNE_INTERVAL:
            c = _conn()
            try:
                total = c.execute("SELECT COALESCE(SUM(bytes),0) FROM cover_fx").fetchone()[0]
            finally:
                c.close()
            return {"ok": True, "skipped": True, "removed": 0, "bytes": int(total or 0)}
        _last_prune = now
        c = _conn()
        try:
            total = int(c.execute("SELECT COALESCE(SUM(bytes),0) FROM cover_fx").fetchone()[0] or 0)
            removed = 0
            by_ttl = 0
            freed = 0
            if ttl_seconds and ttl_seconds > 0:
                cutoff = now - ttl_seconds
                rows = c.execute(
                    "SELECT cover_hash, bytes, COALESCE(NULLIF(last_used,0), created_at, 0) AS used "
                    "FROM cover_fx").fetchall()
                for h, sz, used in rows:
                    if (used or 0) < cutoff:
                        c.execute("DELETE FROM cover_fx WHERE cover_hash=?", (h,))
                        total -= int(sz or 0)
                        freed += int(sz or 0)
                        removed += 1
                        by_ttl += 1
                        shutil.rmtree(os.path.join(FX_DIR, h[:2], h), ignore_errors=True)
            by_cap = 0
            if total > limit_bytes:
                rows = c.execute(
                    "SELECT cover_hash, bytes FROM cover_fx ORDER BY last_used ASC").fetchall()
                for h, sz in rows:
                    if total <= limit_bytes:
                        break
                    c.execute("DELETE FROM cover_fx WHERE cover_hash=?", (h,))
                    total -= int(sz or 0)
                    freed += int(sz or 0)
                    removed += 1
                    by_cap += 1
                    shutil.rmtree(os.path.join(FX_DIR, h[:2], h), ignore_errors=True)
            c.commit()
            return {"ok": True, "removed": removed, "bytes": max(0, total),
                    "freedBytes": freed, "byTtl": by_ttl, "byCap": by_cap,
                    "ttlDays": int((ttl_seconds or 0) // 86400),
                    "capMB": int(limit_bytes // (1024 * 1024))}
        finally:
            c.close()
