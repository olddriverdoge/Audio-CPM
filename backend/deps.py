# -*- coding: utf-8 -*-
"""统一外部依赖包中心（后端）。

职责：
- 管理全部外置依赖（YAMNet 语义与神经音色引擎含 TFLite C 运行时、FFmpeg 解码器等），
  ExoPlayer 等核心原生运行库作为内置项如实展示并说明为什么不热插拔；
- 存储桶：仓库自身 GitHub Release（固定 tag `deps-latest`），默认只走 GitHub 官方域名与
  Releases 直链（不占 GitHub API 匿名限流，不依赖第三方镜像）；
- 下载：httpx 流式落盘，实时记录进度；下载完成强制校验文件大小 + SHA-256；
- 安装：逐成员路径安全检查（防 zip-slip/符号链接）→ 临时目录解压并逐文件校验 SHA-256 →
  同分区原子目录切换，失败自动回滚旧版本，绝不把半成品标为已安装；
- 完整性巡检：检测文件缺失、损坏（大小或哈希不符），状态明确区分
  missing（未安装）/ incomplete（不完整）/ corrupt（损坏）/ ok（就绪）；
- 安装/卸载后刷新 ffbin 与 semantic 的运行时缓存，避免一次性缓存导致装了还用不了。
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
import zipfile

from .config import DATA_DIR

DEPS_DIR = os.environ.get('AC2_DEPS_DIR') or os.path.join(DATA_DIR, 'deps')
REPO = 'olddriverdoge/Audio-CPM'
DEFAULT_RELEASE_TAG = 'deps-latest'
DEFAULT_ASSET_BASE = 'https://github.com/%s/releases/download/%s/' % (REPO, DEFAULT_RELEASE_TAG)
DEFAULT_MANIFEST_URL = DEFAULT_ASSET_BASE + 'manifest.json'

_ID_RE = re.compile(r'^[a-z0-9_]{2,32}$')

# 静态内置兜底清单：保证没有联网拉 manifest.json 时，也能展示全部依赖并直接按直链下载校验。
# 具体版本号与 SHA-256 由发布脚本写入 deps_manifest_builtin.BUILTIN_MANIFEST 覆盖。
def _load_builtin_manifest() -> dict:
    try:
        from .deps_manifest_builtin import BUILTIN_MANIFEST
        if isinstance(BUILTIN_MANIFEST, dict) and isinstance(BUILTIN_MANIFEST.get('packages'), dict):
            return BUILTIN_MANIFEST
    except Exception:
        pass
    return {
        'schema': 1, 'releaseTag': DEFAULT_RELEASE_TAG,
        'assetBase': DEFAULT_ASSET_BASE,
        'packages': {
            'yamnet': {
                'id': 'yamnet', 'name': '音乐语义与音色引擎',
                'subtitle': 'YAMNet 1024 维神经音色嵌入 + 521 类标签 + TFLite C 推理引擎',
                'version': '2.0.0', 'asset': 'deps-yamnet-2.0.0.zip',
                'size': 0, 'sha256': '', 'category': 'ai',
                'usedBy': ['pref', 'analysis', 'pick'],
                'usedByLabel': '模型训练、喜好分析、风格挑歌',
                'description': '决定子模型能否听出风格音色、主模型能否分辨音乐内核的核心模型包。',
            },
            'ffmpeg': {
                'id': 'ffmpeg', 'name': 'FFmpeg 多格式解码器',
                'subtitle': 'FFmpeg 8.0.1 arm64 多格式解码与音频处理组件',
                'version': '8.0.1', 'asset': 'deps-ffmpeg-8.0.1.zip',
                'size': 0, 'sha256': '', 'category': 'codec',
                'usedBy': ['pref', 'analysis', 'waveform', 'convert'],
                'usedByLabel': '多格式解码、波形图、音频转换、音频特征提取',
                'description': '用于 MP3/FLAC/AIFF/APE 等非 WAV 格式的解码与波形绘制。安装后在后台隔离子进程运行。',
            },
            'exoplayer': {
                'id': 'exoplayer', 'name': 'ExoPlayer 播放核心',
                'subtitle': 'Android Media3 ExoPlayer / MediaSession 原生播放器',
                'version': '1.5.1', 'builtin': True, 'size': 0, 'category': 'player',
                'usedBy': ['play', 'playpanel'],
                'usedByLabel': 'HiFi 播放、通知栏控制、后台与锁屏播放',
                'description': '通知栏按钮、后台播放与原生 HiFi 输出直接调用 MediaSession 和 Java 播放器类。'
                               '若拆成热插拔插件，卸载或加载异常会直接破坏通知栏与后台播放，因此随安装包内置。',
            },
        },
    }


_LOCK = threading.RLock()
_STATE: dict = {}          # id -> progress dict
_STATUS_CACHE: dict = {}   # id -> (ts, status_dict)
_REMOTE_MANIFEST = None
_REMOTE_FETCH_AT = 0.0
_REMOTE_ERROR = ''
_MAX_ZIP_UNCOMPRESSED = 512 * 1024 * 1024  # 512MB 防爆上限


def deps_root() -> str:
    d = os.environ.get('AC2_DEPS_DIR') or DEPS_DIR
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def is_android() -> bool:
    return bool(os.environ.get('AC2_ANDROID') or os.environ.get('ANDROID_ARGUMENT'))


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(1024 * 256)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _clean_pkg_entry(pid: str, raw: dict) -> dict:
    if not isinstance(raw, dict):
        return {}
    entry = dict(raw)
    entry['id'] = pid
    entry['builtin'] = bool(entry.get('builtin'))
    return entry


def _remote_manifest_url() -> str:
    return os.environ.get('AC2_DEPS_MANIFEST_URL') or DEFAULT_MANIFEST_URL


def _asset_base() -> str:
    if os.environ.get('AC2_DEPS_ASSET_BASE'):
        return os.environ['AC2_DEPS_ASSET_BASE'].rstrip('/') + '/'
    with _LOCK:
        rm = _REMOTE_MANIFEST
    if isinstance(rm, dict) and isinstance(rm.get('assetBase'), str) and rm['assetBase'].startswith('http'):
        return rm['assetBase'].rstrip('/') + '/'
    return DEFAULT_ASSET_BASE


def fetch_remote_manifest(force: bool = False) -> dict:
    """拉取 GitHub Release 上的 manifest.json（直链，不走 API 限流）；失败保留上次可用结果。"""
    global _REMOTE_MANIFEST, _REMOTE_FETCH_AT, _REMOTE_ERROR
    now = time.time()
    with _LOCK:
        if not force and _REMOTE_MANIFEST is not None and now - _REMOTE_FETCH_AT < 300:
            return {'ok': True, 'cached': True, 'manifest': _REMOTE_MANIFEST}
        url = _remote_manifest_url()
    try:
        import httpx
        with httpx.Client(timeout=httpx.Timeout(12.0, connect=8.0), follow_redirects=True,
                          headers={'User-Agent': 'Audio-CPM-Deps'}) as cli:
            r = cli.get(url)
            r.raise_for_status()
            data = r.json()
        if not isinstance(data, dict) or not isinstance(data.get('packages'), dict):
            raise ValueError('manifest 格式无效')
        clean_pkgs = {}
        for pid, p in data['packages'].items():
            if not _ID_RE.match(str(pid or '')):
                continue
            clean_pkgs[pid] = _clean_pkg_entry(pid, p)
        data = dict(data)
        data['packages'] = clean_pkgs
        with _LOCK:
            _REMOTE_MANIFEST = data
            _REMOTE_FETCH_AT = time.time()
            _REMOTE_ERROR = ''
            _STATUS_CACHE.clear()
        return {'ok': True, 'manifest': data}
    except Exception as e:
        with _LOCK:
            _REMOTE_ERROR = str(e)[:200]
        return {'ok': False, 'error': _REMOTE_ERROR, 'manifest': _REMOTE_MANIFEST}


_EXOPLAYER_BUILTIN = {
    'id': 'exoplayer', 'name': 'ExoPlayer 播放核心',
    'subtitle': 'Android Media3 ExoPlayer / MediaSession 原生播放器',
    'version': '1.5.1', 'builtin': True, 'size': 0, 'asset': '', 'category': 'player',
    'usedBy': ['play', 'playpanel'],
    'usedByLabel': 'HiFi 播放、通知栏控制、后台与锁屏播放',
    'description': '通知栏按钮、后台播放与原生 HiFi 输出直接调用 MediaSession 和 Java 播放器类。'
                   '若拆成热插拔插件，卸载或加载异常会直接破坏通知栏与后台播放，因此随安装包内置。',
}


def catalog() -> dict:
    """合并内置兜底清单与已拉到的远端清单（远端同 id 覆盖版本/大小/哈希，并可扩展新包）。"""
    base = _load_builtin_manifest()
    with _LOCK:
        rm = _REMOTE_MANIFEST if isinstance(_REMOTE_MANIFEST, dict) else None
    merged: dict = {}
    merged['exoplayer'] = dict(_EXOPLAYER_BUILTIN)
    for pid, p in (base.get('packages') or {}).items():
        if pid != 'exoplayer':
            merged[pid] = dict(p)
    if rm:
        for pid, p in (rm.get('packages') or {}).items():
            if pid != 'exoplayer':
                merged[pid] = dict(p)
    pkgs = {}
    for pid, p in merged.items():
        if not _ID_RE.match(pid):
            continue
        entry = dict(p)
        entry['id'] = pid
        entry['builtin'] = bool(entry.get('builtin'))
        if not entry.get('asset'):
            entry['asset'] = 'deps-%s-%s.zip' % (pid, entry.get('version') or '1.0.0')
        entry['downloadUrl'] = (
            str(entry['url']) if str(entry.get('url') or '').startswith('http')
            else _asset_base() + str(entry['asset'])
        )
        entry.setdefault('usedBy', ['pref'])
        entry.setdefault('usedByLabel', '相关功能模块')
        pkgs[pid] = entry
    return pkgs


def _installed_dir(pid: str) -> str:
    return os.path.join(deps_root(), pid)


def _read_json_file(path: str) -> dict:
    try:
        with open(path, 'r', encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _expected_files(pid: str, pkg: dict, install_dir: str) -> list:
    """期望安装的文件清单（优先读取安装后落盘的 installed.json / 包内 pkg.json）。"""
    for fn in ('installed.json', 'pkg.json'):
        d = _read_json_file(os.path.join(install_dir, fn))
        files = d.get('files')
        if isinstance(files, list) and files:
            out = []
            for f in files:
                if isinstance(f, dict) and f.get('path'):
                    rel = str(f['path']).replace('\\', '/')
                    if not rel.startswith('/') and '..' not in rel.split('/'):
                        out.append({'path': rel, 'size': int(f.get('size') or 0),
                                    'sha256': str(f.get('sha256') or '').lower()})
            if out:
                return out
    return []


def installed_file(pid: str, rel_path: str) -> str:
    """运行时快速定位已安装文件（只查存在性与非零大小，供每首推理热路径调用；完整 SHA 校验走 status）。"""
    p = _installed_dir(pid)
    meta = _read_json_file(os.path.join(p, 'installed.json'))
    if not meta:
        return ''
    target = os.path.abspath(os.path.join(p, rel_path))
    if os.path.commonpath([os.path.abspath(p), target]) != os.path.abspath(p):
        return ''
    try:
        if os.path.isfile(target) and os.path.getsize(target) > 0:
            return target
    except Exception:
        pass
    return ''


def verify_package(pid: str, force: bool = False, do_hash: bool = True) -> dict:
    """巡检单个依赖当前状态；带 10 秒缓存避免高频轮询重复哈希大文件。"""
    pkgs = catalog()
    pkg = pkgs.get(pid)
    if not pkg:
        return {'id': pid, 'ok': False, 'error': '未知依赖项'}
    now = time.time()
    if not force:
        with _LOCK:
            cached = _STATUS_CACHE.get(pid)
        if cached and now - cached[0] < (10.0 if not do_hash else 3.0):
            st = dict(cached[1])
            with _LOCK:
                st['progress'] = dict(_STATE.get(pid) or _idle_progress(pid))
            return st
    common = {
        'id': pid, 'name': pkg.get('name') or pid, 'subtitle': pkg.get('subtitle') or '',
        'description': pkg.get('description') or '', 'category': pkg.get('category') or '',
        'version': str(pkg.get('version') or ''), 'asset': pkg.get('asset') or '',
        'expectedSize': int(pkg.get('size') or 0),
        'expectedSha256': str(pkg.get('sha256') or ''),
        'downloadUrl': pkg.get('downloadUrl') or '',
        'builtin': bool(pkg.get('builtin')), 'usedBy': list(pkg.get('usedBy') or []),
        'usedByLabel': pkg.get('usedByLabel') or '',
    }
    if pkg.get('builtin'):
        st = dict(common)
        st.update({
            'installed': True, 'integrity': 'builtin', 'statusLabel': '内置核心 · 随包提供',
            'installedSize': 0, 'installedVersion': str(pkg.get('version') or ''),
            'missingFiles': [], 'corruptFiles': [], 'runtimeReady': True,
        })
        with _LOCK:
            st['progress'] = dict(_STATE.get(pid) or _idle_progress(pid))
            _STATUS_CACHE[pid] = (now, {k: v for k, v in st.items() if k != 'progress'})
        return st

    pdir = _installed_dir(pid)
    exists_dir = os.path.isdir(pdir)
    meta = _read_json_file(os.path.join(pdir, 'installed.json')) if exists_dir else {}
    files = _expected_files(pid, pkg, pdir) if exists_dir else []
    missing_files, corrupt_files = [], []
    installed_size = 0
    for f in files:
        fp = os.path.join(pdir, f['path'])
        if not os.path.isfile(fp):
            missing_files.append(f['path'])
            continue
        try:
            sz = os.path.getsize(fp)
            installed_size += sz
            if f['size'] and sz != f['size']:
                corrupt_files.append(f['path'])
                continue
            if do_hash and f['sha256'] and _sha256_file(fp) != f['sha256']:
                corrupt_files.append(f['path'])
        except Exception:
            corrupt_files.append(f['path'])
    if not exists_dir or not meta:
        integrity = 'missing'
        installed = False
        status_label = '未安装'
        if exists_dir and (missing_files or files):
            integrity = 'incomplete'
            status_label = '安装不完整（缺少清单，可修复）'
    elif missing_files:
        integrity = 'incomplete'
        installed = False
        status_label = '文件缺失（%d 个）' % len(missing_files)
    elif corrupt_files:
        integrity = 'corrupt'
        installed = False
        status_label = '文件校验不符（需修复）'
    else:
        integrity = 'ok'
        installed = True
        status_label = '已安装 · 完整'

    st = dict(common)
    st.update({
        'installed': installed, 'integrity': integrity, 'statusLabel': status_label,
        'installedVersion': str(meta.get('version') or (pkg.get('version') if installed else '')),
        'installedAt': meta.get('installedAt') or 0,
        'installedSize': installed_size if installed else 0,
        'pkgVersion': str(pkg.get('version') or ''),
        'versionMismatch': bool(installed and pkg.get('version') and str(meta.get('version') or '') != str(pkg.get('version'))),
        'missingFiles': missing_files, 'corruptFiles': corrupt_files,
        'runtimeReady': bool(meta.get('runtimeReady', True)) if installed else False,
        'runtimeNote': meta.get('runtimeNote') or '',
    })
    if st['versionMismatch'] and integrity == 'ok':
        st['statusLabel'] = '已安装（新版本可更新）'
    with _LOCK:
        st['progress'] = dict(_STATE.get(pid) or _idle_progress(pid))
        _STATUS_CACHE[pid] = (now, {k: v for k, v in st.items() if k != 'progress'})
    return st


def _idle_progress(pid: str) -> dict:
    return {'running': False, 'phase': 'idle', 'percent': 0, 'downloaded': 0,
            'total': 0, 'message': '', 'error': '', 'startedAt': 0, 'finishedAt': 0}


def _set_progress(pid: str, **kw) -> None:
    with _LOCK:
        cur = _STATE.get(pid) or _idle_progress(pid)
        cur.update(kw)
        _STATE[pid] = cur
        # 下载中状态变化频繁，清掉状态缓存保证进度实时可见
        _STATUS_CACHE.pop(pid, None)


def _notify_runtime_change() -> None:
    try:
        from . import ffbin
        ffbin.refresh()
    except Exception:
        pass
    try:
        from . import semantic
        semantic.refresh()
    except Exception:
        pass


def status(force: bool = False, do_hash: bool = True) -> dict:
    pkgs = catalog()
    # 固定展示顺序：核心播放内置 -> 音乐AI引擎 -> 解码器 -> 其它远端扩展包
    order = ['exoplayer', 'yamnet', 'ffmpeg']
    ordered_ids = [x for x in order if x in pkgs] + sorted([k for k in pkgs.keys() if k not in order])
    items = [verify_package(pid, force=force, do_hash=do_hash) for pid in ordered_ids]
    required_ai = [x for x in items if not x.get('builtin') and 'yamnet' == x['id']]
    missing_required = [x['id'] for x in items if x['id'] == 'yamnet' and not x['installed']]
    total_installed_bytes = sum(int(x.get('installedSize') or 0) for x in items)
    return {
        'ok': True, 'depsDir': deps_root(), 'releaseTag': DEFAULT_RELEASE_TAG,
        'items': items,
        'byId': {x['id']: x for x in items},
        'missingRequired': missing_required,
        'yamnetReady': bool(not required_ai or required_ai[0]['installed']),
        'totalInstalledBytes': total_installed_bytes,
        'remoteFetched': _REMOTE_MANIFEST is not None,
        'remoteError': _REMOTE_ERROR,
        'android': is_android(),
    }


def safe_extract_zip(zip_path: str, dest_root: str) -> str:
    """手动逐成员解压并做严格路径/符号链接/大小防护；返回包根目录。"""
    zf = zipfile.ZipFile(zip_path, 'r')
    try:
        infos = zf.infolist()
        if len(infos) > 200:
            raise ValueError('压缩包文件数量异常')
        total_uncompressed = sum(int(i.file_size or 0) for i in infos)
        if total_uncompressed > _MAX_ZIP_UNCOMPRESSED:
            raise ValueError('压缩包解压后体积异常')
        for info in infos:
            name = info.filename.replace('\\', '/')
            parts = name.split('/')
            if name.startswith('/') or (len(name) >= 2 and name[1] == ':') or '..' in parts:
                raise ValueError('非法压缩包路径: %s' % name)
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError('压缩包含符号链接，已拒绝: %s' % name)
            target = os.path.abspath(os.path.join(dest_root, name))
            if os.path.commonpath([os.path.abspath(dest_root), target]) != os.path.abspath(dest_root):
                raise ValueError('压缩包路径越界: %s' % name)
            if name.endswith('/'):
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info, 'r') as src, open(target, 'wb') as dst:
                shutil.copyfileobj(src, dst, length=1024 * 256)
            is_exec = name.endswith('.so') or os.path.basename(name).startswith('ffmpeg') or (info.external_attr & 0o111)
            try:
                os.chmod(target, 0o755 if is_exec else 0o644)
            except Exception:
                pass
    finally:
        zf.close()
    return dest_root


def install_sync(pid: str) -> dict:
    """同步下载+校验+原子安装；供后台线程或测试直接调用。"""
    pkg = catalog().get(pid)
    if not pkg:
        return {'ok': False, 'error': '未知依赖项：%s' % pid}
    if pkg.get('builtin'):
        return {'ok': False, 'error': '%s 是内置核心组件，随安装包提供，无需单独下载' % (pkg.get('name') or pid)}
    cur = _STATE.get(pid) or {}
    if cur.get('running'):
        return {'ok': True, 'alreadyRunning': True, 'state': status()}

    st_tmp_dir = os.path.join(deps_root(), '.tmp')
    os.makedirs(st_tmp_dir, exist_ok=True)
    part_path = os.path.join(st_tmp_dir, '%s-%s.zip.part' % (pid, uuid.uuid4().hex[:8]))
    staging_dir = ''
    old_dir = ''
    target_dir = _installed_dir(pid)
    total_expected = int(pkg.get('size') or 0)
    url = pkg.get('downloadUrl') or ''
    try:
        if not url.startswith('http'):
            raise ValueError('下载地址无效（请检查网络或刷新依赖清单）')
        _set_progress(pid, running=True, phase='download', percent=0, downloaded=0,
                      total=total_expected, message='开始下载 %s…' % (pkg.get('name') or pid),
                      error='', startedAt=time.time(), finishedAt=0)
        import httpx
        h = hashlib.sha256()
        downloaded = 0
        last_ui = [0.0]
        with httpx.Client(timeout=httpx.Timeout(30.0, connect=15.0, read=120.0),
                          follow_redirects=True, headers={'User-Agent': 'Audio-CPM-Deps'}) as cli:
            with cli.stream('GET', url) as resp:
                resp.raise_for_status()
                clen = int(resp.headers.get('content-length') or 0)
                total = total_expected or clen
                with open(part_path, 'wb') as f:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                        if not chunk:
                            continue
                        f.write(chunk)
                        h.update(chunk)
                        downloaded += len(chunk)
                        now = time.time()
                        if now - last_ui[0] >= 0.2 or (total and downloaded >= total):
                            last_ui[0] = now
                            pct = min(99, int(downloaded * 100 / total)) if total else 0
                            mb_done = downloaded / 1048576.0
                            mb_tot = total / 1048576.0 if total else 0
                            msg = ('正在下载 %.1f / %.1f MB' % (mb_done, mb_tot)) if total else ('已下载 %.1f MB' % mb_done)
                            _set_progress(pid, percent=pct, downloaded=downloaded, total=total, message=msg)
        got_sha = h.hexdigest().lower()
        exp_sha = str(pkg.get('sha256') or '').lower()
        if total_expected and downloaded != total_expected:
            raise ValueError('下载大小不符（期望 %d 字节，实收 %d 字节）' % (total_expected, downloaded))
        if exp_sha and got_sha != exp_sha:
            raise ValueError('安装包 SHA-256 校验失败（下载内容不完整或被篡改），请重试')

        _set_progress(pid, phase='verify', percent=99, message='校验通过，正在解压并检查文件完整性…')
        staging_dir = os.path.join(deps_root(), '.staging-%s-%s' % (pid, uuid.uuid4().hex[:8]))
        os.makedirs(staging_dir, exist_ok=True)
        safe_extract_zip(part_path, staging_dir)
        # 优先读取包内 pkg.json；若无则使用安装元数据生成
        pkg_meta = _read_json_file(os.path.join(staging_dir, 'pkg.json'))
        files = _expected_files(pid, pkg, staging_dir)
        if pkg_meta and pkg_meta.get('id') and str(pkg_meta.get('id')) != pid:
            raise ValueError('包 ID 不匹配（期望 %s，包内为 %s）' % (pid, pkg_meta.get('id')))
        if not files:
            raise ValueError('包内缺少文件清单（pkg.json）')
        for f in files:
            fp = os.path.join(staging_dir, f['path'])
            if not os.path.isfile(fp):
                raise ValueError('包内缺少文件 %s' % f['path'])
            if f['size'] and os.path.getsize(fp) != f['size']:
                raise ValueError('文件 %s 大小不符' % f['path'])
            if f['sha256'] and _sha256_file(fp) != f['sha256']:
                raise ValueError('文件 %s SHA-256 校验失败' % f['path'])

        install_meta = {
            'id': pid,
            'version': str(pkg_meta.get('version') or pkg.get('version') or ''),
            'installedAt': time.time(), 'files': files, 'pkgZipSha256': got_sha,
            'runtimeReady': True, 'runtimeNote': '',
        }
        with open(os.path.join(staging_dir, 'installed.json'), 'w', encoding='utf-8') as f:
            json.dump(install_meta, f, ensure_ascii=False, indent=2)

        _set_progress(pid, phase='install', percent=99, message='原子替换安装…')
        if os.path.isdir(target_dir):
            old_dir = target_dir + '.old-' + uuid.uuid4().hex[:8]
            os.replace(target_dir, old_dir)
        try:
            os.replace(staging_dir, target_dir)
            staging_dir = ''
        except Exception:
            if old_dir and os.path.isdir(old_dir):
                os.replace(old_dir, target_dir)
                old_dir = ''
            raise
        if old_dir and os.path.isdir(old_dir):
            shutil.rmtree(old_dir, ignore_errors=True)
            old_dir = ''

        # 先刷新缓存让运行时立即能看到新文件，再做可执行性探测
        _notify_runtime_change()
        runtime_ready, runtime_note = _post_install_runtime_probe(pid)
        if runtime_note:
            ipath = os.path.join(target_dir, 'installed.json')
            im = _read_json_file(ipath)
            im['runtimeReady'] = runtime_ready
            im['runtimeNote'] = runtime_note
            with open(ipath + '.tmp', 'w', encoding='utf-8') as f:
                json.dump(im, f, ensure_ascii=False, indent=2)
            os.replace(ipath + '.tmp', ipath)
        with _LOCK:
            _STATUS_CACHE.clear()
        _set_progress(pid, running=False, phase='done', percent=100, message='安装完成',
                      error='', finishedAt=time.time())
        return {'ok': True, 'installed': True, 'runtimeReady': runtime_ready,
                'runtimeNote': runtime_note, 'state': status()}
    except Exception as e:
        if old_dir and os.path.isdir(old_dir) and not os.path.isdir(target_dir):
            try:
                os.replace(old_dir, target_dir)
                old_dir = ''
            except Exception:
                pass
        msg = str(e)[:240] or '安装失败'
        _set_progress(pid, running=False, phase='error', error=msg, message='安装失败：' + msg,
                      finishedAt=time.time())
        return {'ok': False, 'error': msg, 'code': 'DEPS_INSTALL_FAILED', 'state': status()}
    finally:
        try:
            if os.path.isfile(part_path):
                os.remove(part_path)
        except Exception:
            pass
        if staging_dir and os.path.isdir(staging_dir):
            shutil.rmtree(staging_dir, ignore_errors=True)
        if old_dir and os.path.isdir(old_dir):
            shutil.rmtree(old_dir, ignore_errors=True)


def _post_install_runtime_probe(pid: str) -> tuple:
    try:
        if pid == 'ffmpeg':
            from . import ffbin
            ok = ffbin.available()
            st = ffbin.STATE
            if ok:
                return True, '可执行正常（%s，%s）' % (st.get('mode') or 'system', st.get('version') or 'FFmpeg')
            return False, '文件已安装但当前系统未能执行 -version，功能调用时会重试探测'
        if pid == 'yamnet':
            from . import semantic
            ok, msg = semantic.self_test()
            return (True, msg or '模型与推理运行时自检通过') if ok else (False, msg or '引擎自检未通过')
    except Exception as e:
        return False, str(e)[:160]
    return True, ''


def start_install(pid: str) -> dict:
    cur = _STATE.get(pid) or {}
    if cur.get('running'):
        return {'ok': True, 'alreadyRunning': True, 'state': status()}
    _set_progress(pid, running=True, phase='queued', percent=0, message='排队准备下载…',
                  error='', startedAt=time.time(), finishedAt=0)
    th = threading.Thread(target=install_sync, args=(pid,), daemon=True)
    th.start()
    return {'ok': True, 'started': True, 'state': status()}


def start_install_missing() -> dict:
    """一键补齐推荐缺失依赖（按 yamnet -> ffmpeg 顺序后台串行安装）。"""
    st = status()
    todo = [x['id'] for x in st['items'] if not x.get('builtin') and not x.get('installed')]
    for x in todo:
        cur = _STATE.get(x) or {}
        if cur.get('running'):
            continue
        _set_progress(x, running=True, phase='queued', percent=0, message='排队准备下载…',
                      error='', startedAt=time.time(), finishedAt=0)

    def _run_all(ids):
        for pid in ids:
            install_sync(pid)

    if todo:
        threading.Thread(target=_run_all, args=(todo,), daemon=True).start()
    return {'ok': True, 'queued': todo, 'state': status()}


def uninstall(pid: str) -> dict:
    pkg = catalog().get(pid)
    if pkg and pkg.get('builtin'):
        return {'ok': False, 'error': '%s 为内置核心组件，不可卸载' % (pkg.get('name') or pid)}
    pdir = _installed_dir(pid)
    if os.path.isdir(pdir):
        shutil.rmtree(pdir, ignore_errors=True)
    _set_progress(pid, running=False, phase='idle', percent=0, downloaded=0,
                  message='已卸载', error='', finishedAt=time.time())
    with _LOCK:
        _STATUS_CACHE.clear()
    _notify_runtime_change()
    return {'ok': True, 'uninstalled': pid, 'state': status()}


def require_or_error(ids: list, feature_label: str = '当前功能') -> dict:
    """业务入口检查依赖是否完整：不完整时返回结构化错误（前端据此弹出补全引导按钮）。"""
    missing = []
    names = []
    for pid in ids:
        v = verify_package(pid, do_hash=False)
        # 文件完整性 ok 但 runtimeReady 标记为 False 时，现场重新做一次真实探测自愈（避免历史标记误锁）
        if v.get('installed') and v.get('integrity') == 'ok' and not v.get('runtimeReady', True):
            ok_rt, note_rt = _post_install_runtime_probe(pid)
            if ok_rt:
                pdir = _installed_dir(pid)
                im = _read_json_file(os.path.join(pdir, 'installed.json'))
                im['runtimeReady'] = True
                im['runtimeNote'] = note_rt
                with open(os.path.join(pdir, 'installed.json') + '.tmp', 'w', encoding='utf-8') as f:
                    json.dump(im, f, ensure_ascii=False, indent=2)
                os.replace(os.path.join(pdir, 'installed.json') + '.tmp', os.path.join(pdir, 'installed.json'))
                with _LOCK:
                    _STATUS_CACHE.pop(pid, None)
                v['runtimeReady'] = True
                v['runtimeNote'] = note_rt
        if not v.get('installed') or not v.get('runtimeReady', True):
            missing.append(pid)
            names.append('%s（%s）' % (v.get('name') or pid, v.get('statusLabel') or '未安装'))
    if missing:
        return {
            'ok': False, 'code': 'DEPENDENCY_MISSING', 'missingDeps': missing,
            'error': '%s需要以下依赖包，当前未安装或不完整：%s。请到「依赖中心」下载补全后再试。'
                     % (feature_label, '、'.join(names)),
            'depsAction': {'module': 'deps', 'highlightIds': missing},
        }
    return {}
