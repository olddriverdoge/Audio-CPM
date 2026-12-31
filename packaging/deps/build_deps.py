#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建并发布 Audio-CPM 外部依赖包到仓库自身的 GitHub Release 存储桶（tag: deps-latest）。

特性：
- 资产文件名含内容 SHA-256 前 10 位（不可变资产名，重发新版本不会覆盖旧 URL，杜绝半更新竞态）；
- 先上传全部包 zip，最后上传 manifest.json；App 内置兜底清单 backend/deps_manifest_builtin.py 同步刷新；
- `--only-ffmpeg` 供 CI 使用：只更新 ffmpeg 包并保留远端 manifest 中已有的 musicnn 等其它包条目；
- `make_latest=False`：不会抢占正式版 APK 的 GitHub latest release 标记。

本地全量构建并上传：
  python3 packaging/deps/build_deps.py --upload
CI 只更新 ffmpeg 包：
  python3 packaging/deps/build_deps.py --ffmpeg-so deps-input/libffmpegbin.so --only-ffmpeg --upload --token "$GH_TOKEN"
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import time
import urllib.request
import zipfile

REPO = 'olddriverdoge/Audio-CPM'
RELEASE_TAG = 'deps-latest'
RELEASE_NAME = 'Audio-CPM 外部依赖存储桶 (deps-latest)'
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))

DEFAULT_TFLITE_SO_APK = os.path.join(os.path.dirname(ROOT), 'dist', 'Audio-CPM-0.9.3-211.apk')
DEFAULT_MUSICNN_MTT_CANDIDATES = (
    '/tmp/mnn/build/saved_mtt/MTT_musicnn_float32.tflite',
)
DEFAULT_MUSICNN_MSD_CANDIDATES = (
    '/tmp/mnn/build/saved_msd/MSD_musicnn_float32.tflite',
)
DEFAULT_YAMNET_CANDIDATES = (
    os.path.expanduser('~/.cache/audio-cpm-test-deps/yamnet/yamnet.tflite'),
    '/tmp/audio-cpm-deps-build/src/yamnet.tflite',
)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1024 * 256), b''):
            h.update(b)
    return h.hexdigest()


def _token(cli_token: str = '') -> str:
    t = cli_token or os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN') or ''
    if t:
        return t
    cred = os.path.expanduser('~/.git-credentials')
    if os.path.isfile(cred):
        txt = open(cred, encoding='utf-8').read()
        m = re.search(r'https://[^:@\n]+:([^@\n]+)@', txt)
        if m:
            return m.group(1)
    raise RuntimeError('未找到 GitHub Token（--token / GH_TOKEN / ~/.git-credentials）')


def _api(method: str, url: str, tok: str, body=None, raw: bytes = None, ctype: str = 'application/json'):
    headers = {
        'Authorization': 'Bearer ' + tok,
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'Audio-CPM-Deps-Publisher',
        'X-GitHub-Api-Version': '2022-11-28',
    }
    data = raw
    if body is not None:
        data = json.dumps(body).encode('utf-8')
    if data is not None:
        headers['Content-Type'] = ctype
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            b = r.read()
            return json.loads(b.decode('utf-8')) if b else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', 'ignore')[:400]
        raise RuntimeError('GitHub API %s %s -> %d: %s' % (method, url, e.code, detail))


def _get_release_id(tok: str) -> int:
    base = 'https://api.github.com/repos/' + REPO
    try:
        r = _api('GET', base + '/releases/tags/' + RELEASE_TAG, tok)
        return int(r['id'])
    except Exception as e:
        if '404' not in str(e):
            raise
        rel = _api('POST', base + '/releases', tok, body={
            'tag_name': RELEASE_TAG, 'target_commitish': 'main',
            'name': RELEASE_NAME, 'draft': False, 'prerelease': False,
            'make_latest': 'false',
            'body': (
                '本 Release 是 Audio-CPM 的**外部依赖存储桶**（非安装包版本），供 App 内「依赖中心」按需下载：\n'
                '- `deps-musicnn-*.zip`：音乐语义与音色引擎（MusicNN 双词表 MTT+MSD、100 类音乐标签、753 维音色表征，以及 Android TFLite C API 运行时 `libtflite.so`）；\n'
                '- `deps-ffmpeg-*.zip`：Android arm64 FFmpeg 多格式音频解码器（子进程隔离运行）；\n'
                '- `manifest.json`：依赖包版本、大小与 SHA-256 清单（App 会强校验大小与 SHA-256 后才安装）。\n\n'
                'ExoPlayer / Media3 播放核心随 APK 内置以保障通知栏与后台播放稳定，不在此桶。'
            ),
        })
        return int(rel['id'])


def _upload_asset(rid: int, path: str, name: str, tok: str, ctype: str):
    url = 'https://uploads.github.com/repos/%s/releases/%d/assets?name=%s' % (REPO, rid, name)
    with open(path, 'rb') as f:
        data = f.read()
    a = _api('POST', url, tok, raw=data, ctype=ctype)
    if int(a.get('size') or 0) != len(data):
        raise RuntimeError('上传资产大小校验失败: %s' % name)
    print('  uploaded asset: %s (%d bytes)' % (name, len(data)))
    return a


def _download_url(url: str, dst: str) -> str:
    class StripAuth(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            r = super().redirect_request(req, fp, code, msg, headers, newurl)
            if r is not None:
                r.headers.pop('Authorization', None)
                if getattr(r, 'unredirected_hdrs', None):
                    r.unredirected_hdrs.pop('Authorization', None)
            return r
    op = urllib.request.build_opener(StripAuth)
    req = urllib.request.Request(url, headers={'User-Agent': 'Audio-CPM-Deps-Publisher'})
    with op.open(req, timeout=120) as resp, open(dst, 'wb') as f:
        shutil.copyfileobj(resp, f)
    return dst


def _extract_from_apk(apk_path: str, entry: str, dst: str) -> str:
    with zipfile.ZipFile(apk_path) as z:
        data = z.read(entry)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, 'wb') as f:
        f.write(data)
    return dst


def _write_pkg_zip(zip_path: str, pid: str, version: str, src_files: dict, extra_notes: str) -> tuple:
    """src_files: {arcname: local_path}。返回 (zip_path, size, sha256)。"""
    files_meta = []
    pkg_json_files = []
    for arc, local in src_files.items():
        sz = os.path.getsize(local)
        sha = sha256_file(local)
        pkg_json_files.append({'path': arc, 'size': sz, 'sha256': sha})
    pkg_obj = {'id': pid, 'version': version, 'files': pkg_json_files}
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for arc, local in src_files.items():
            zi = zipfile.ZipInfo.from_file(local, arcname=arc)
            if arc.endswith('.so'):
                zi.external_attr = 0o100755 << 16
            with open(local, 'rb') as f:
                z.writestr(zi, f.read(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
        z.writestr('pkg.json', json.dumps(pkg_obj, ensure_ascii=False, indent=2).encode('utf-8'))
        z.writestr('NOTICE.txt', extra_notes.encode('utf-8'))
    return zip_path, os.path.getsize(zip_path), sha256_file(zip_path)


def _asset_name(stem: str, version: str, sha: str) -> str:
    return '%s-%s-%s.zip' % (stem, version, sha[:10])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workdir', default='/tmp/audio-cpm-deps-build')
    ap.add_argument('--musicnn-mtt', default='')
    ap.add_argument('--musicnn-msd', default='')
    ap.add_argument('--tflite-so', default='')
    ap.add_argument('--yamnet-model', default='')
    ap.add_argument('--ffmpeg-so', default='')
    ap.add_argument('--only-ffmpeg', action='store_true')
    ap.add_argument('--upload', action='store_true')
    ap.add_argument('--token', default='')
    ap.add_argument('--out-dir', default='')
    args = ap.parse_args()

    out_dir = args.out_dir or args.workdir
    os.makedirs(out_dir, exist_ok=True)
    asset_base = 'https://github.com/%s/releases/download/%s/' % (REPO, RELEASE_TAG)

    # 准备 ffmpeg arm64 ELF
    ffmpeg_so = args.ffmpeg_so
    if not ffmpeg_so:
        ffmpeg_so = _extract_from_apk(DEFAULT_TFLITE_SO_APK, 'lib/arm64-v8a/libffmpegbin.so',
                                      os.path.join(out_dir, 'src', 'libffmpegbin.so'))
    with open(ffmpeg_so, 'rb') as f:
        hdr = f.read(20)
    if hdr[:4] != b'\x7fELF':
        raise RuntimeError('ffmpeg 文件不是 ELF 二进制: %s' % ffmpeg_so)
    os.chmod(ffmpeg_so, 0o755)

    ffmpeg_ver = '8.0.1'
    ffmpeg_zip = os.path.join(out_dir, 'deps-ffmpeg-%s.zip' % ffmpeg_ver)
    _, ff_sz, ff_sha = _write_pkg_zip(
        ffmpeg_zip, 'ffmpeg', ffmpeg_ver, {'libffmpegbin.so': ffmpeg_so},
        'FFmpeg 8.0.1 (arm64, audio-only static build). Built by project CI from FFmpeg source (LGPL/GPL build flags per build_ffmpeg_android.sh).\n'
        'Packaged as an external downloadable dependency so the base APK stays lightweight.\n')

    ffmpeg_entry = {
        'id': 'ffmpeg', 'name': 'FFmpeg 多格式解码器',
        'subtitle': 'FFmpeg %s arm64 多格式解码与音频处理组件' % ffmpeg_ver,
        'version': ffmpeg_ver, 'asset': _asset_name('deps-ffmpeg', ffmpeg_ver, ff_sha),
        'size': ff_sz, 'sha256': ff_sha, 'category': 'codec',
        'usedBy': ['pref', 'analysis', 'waveform', 'convert'],
        'usedByLabel': '多格式解码、波形图、音频转换、音频特征提取',
        'description': '用于 MP3/FLAC/AIFF/APE 等非 WAV 格式的解码、波形绘制与重采样。安装后以后台隔离子进程运行，异常不影响主程序。',
        'license': 'FFmpeg (LGPL-2.1+/GPL per upstream build)',
    }

    packages = {'ffmpeg': ffmpeg_entry}
    zip_paths = {ffmpeg_entry['asset']: ffmpeg_zip}

    if not args.only_ffmpeg:
        mtt = args.musicnn_mtt
        if not mtt:
            mtt = os.path.join(out_dir, 'src', 'musicnn_mtt.tflite')
            if not os.path.isfile(mtt):
                for cand in DEFAULT_MUSICNN_MTT_CANDIDATES:
                    if os.path.isfile(cand):
                        mtt = cand
                        break
        msd = args.musicnn_msd
        if not msd:
            msd = os.path.join(out_dir, 'src', 'musicnn_msd.tflite')
            if not os.path.isfile(msd):
                for cand in DEFAULT_MUSICNN_MSD_CANDIDATES:
                    if os.path.isfile(cand):
                        msd = cand
                        break
        if not (os.path.isfile(mtt) and os.path.isfile(msd)):
            raise RuntimeError(
                '缺少 MusicNN TFLite 模型：请用 --musicnn-mtt/--musicnn-msd 指定已由 musicnn-pytorch '
                '导出的 MTT_musicnn_float32.tflite 与 MSD_musicnn_float32.tflite（见 backend/semantic.py 说明）')
        tso = args.tflite_so
        if not tso:
            tso = _extract_from_apk(DEFAULT_TFLITE_SO_APK, 'lib/arm64-v8a/libtensorflowlite_jni.so',
                                    os.path.join(out_dir, 'src', 'libtflite.so'))
        m_ver = '1.0.0'
        m_zip = os.path.join(out_dir, 'deps-musicnn-%s.zip' % m_ver)
        _, m_sz, m_sha = _write_pkg_zip(
            m_zip, 'musicnn', m_ver,
            {'musicnn_mtt.tflite': mtt, 'musicnn_msd.tflite': msd, 'libtflite.so': tso},
            'Components:\n'
            '1. musicnn_mtt.tflite: MTT_musicnn (MagnaTagATune 50-tag MusicNN, 790k params), converted from oriyonay/musicnn-pytorch (Apache-2.0).\n'
            '2. musicnn_msd.tflite: MSD_musicnn (Million Song Dataset 50-tag MusicNN, 790k params), converted from oriyonay/musicnn-pytorch (Apache-2.0).\n'
            '3. libtflite.so: TensorFlow Lite C runtime from official org.tensorflow:tensorflow-lite:2.16.1 (Apache-2.0).\n'
            'MusicNN original architecture: Jordi Pons et al., musicnn. Training datasets: MagnaTagATune / Million Song Dataset.\n')
        musicnn_entry = {
            'id': 'musicnn', 'name': '音乐语义与音色引擎',
            'subtitle': 'MusicNN 双词表（MTT+MSD）100 类音乐标签 + 32 维乐器/人声/风格/情绪概念 + TFLite 推理引擎',
            'version': m_ver, 'asset': _asset_name('deps-musicnn', m_ver, m_sha),
            'size': m_sz, 'sha256': m_sha, 'category': 'ai',
            'usedBy': ['pref', 'analysis', 'pick'],
            'usedByLabel': '模型训练、喜好分析、风格子模型挑歌',
            'description': '音乐专用本地识别模型包：MTT/MSD 双词表 MusicNN 输出乐器、人声、流派、情绪和 753 维音色表征，语义主导品味模型与风格模型；含 Android TFLite C 推理运行库。',
            'license': 'MusicNN (Apache-2.0 PyTorch conversion; MTT/MSD datasets) + TensorFlow Lite (Apache-2.0)',
        }
        # YAMNet 精细听感引擎（0.16.0 起主品味模型融合 + 风格子模型双引擎均强制要求；由依赖中心下载不内置 APK；全量构建必须一并产出，避免刷新 manifest 时丢包）
        ymodel = args.yamnet_model
        if not ymodel:
            ymodel = os.path.join(out_dir, 'src', 'yamnet.tflite')
            if not os.path.isfile(ymodel):
                for cand in DEFAULT_YAMNET_CANDIDATES:
                    if os.path.isfile(cand):
                        ymodel = cand
                        break
        if not os.path.isfile(ymodel):
            raise RuntimeError(
                '缺少 YAMNet TFLite 模型：请用 --yamnet-model 指定官方 YAMNet Lite 模型 yamnet.tflite'
                '（0.16.0 起主品味模型与风格子模型双引擎必须随全量依赖桶一起发布，可复用本地缓存 ~/.cache/audio-cpm-test-deps/yamnet/yamnet.tflite）')
        y_ver = '2.0.0'
        y_zip = os.path.join(out_dir, 'deps-yamnet-%s.zip' % y_ver)
        _, y_sz, y_sha = _write_pkg_zip(
            y_zip, 'yamnet', y_ver,
            {'yamnet.tflite': ymodel, 'libtflite.so': tso},
            'Components:\n'
            '1. yamnet.tflite: Official Google YAMNet Lite model (outputs 521-class scores + 1024-d embeddings + spectrogram), Apache-2.0.\n'
            '2. libtflite.so: TensorFlow Lite C runtime (libtensorflowlite_jni.so from official org.tensorflow:tensorflow-lite:2.16.1), Apache-2.0.\n')
        yamnet_entry = {
            'id': 'yamnet', 'name': '精细听感引擎',
            'subtitle': 'YAMNet 521 类细粒度听感标签 + 1024 维声学嵌入（风格模型双引擎交叉校验）',
            'version': y_ver, 'asset': _asset_name('deps-yamnet', y_ver, y_sha),
            'size': y_sz, 'sha256': y_sha, 'category': 'ai',
            'usedBy': ['pref', 'analysis'],
            'usedByLabel': '风格模型双引擎交叉校验、喜好分析细节听感',
            'description': '可选下载的精细听感引擎：为风格模型训练与打分提供第二条独立听感通道（MusicNN 与 YAMNet 两边都认可才投推荐）。未安装时不影响品味模型训练和使用，但训练/更新风格模型前必须安装。',
            'license': 'YAMNet (Apache-2.0, TensorFlow Hub) + TensorFlow Lite (Apache-2.0)',
        }
        packages = {'musicnn': musicnn_entry, 'yamnet': yamnet_entry, 'ffmpeg': ffmpeg_entry}
        zip_paths = {musicnn_entry['asset']: m_zip, yamnet_entry['asset']: y_zip, ffmpeg_entry['asset']: ffmpeg_zip}

    manifest = {
        'schema': 1,
        'updatedAt': time.time(),
        'releaseTag': RELEASE_TAG,
        'repo': REPO,
        'assetBase': asset_base,
        'packages': packages,
    }

    # 保存仓库内可追溯清单副本
    manifest_repo_path = os.path.join(ROOT, 'packaging', 'deps', 'manifest.deps-latest.json')
    builtin_py_path = os.path.join(ROOT, 'backend', 'deps_manifest_builtin.py')

    if args.upload:
        tok = _token(args.token)
        rid = _get_release_id(tok)
        existing_manifest_url = asset_base + 'manifest.json'
        if args.only_ffmpeg:
            try:
                tmp_m = os.path.join(out_dir, 'remote-manifest-prev.json')
                _download_url(existing_manifest_url, tmp_m)
                prev = json.loads(open(tmp_m, encoding='utf-8').read())
                if isinstance(prev, dict) and isinstance(prev.get('packages'), dict):
                    merged = dict(prev['packages'])
                    merged.update(packages)
                    packages = merged
                    manifest['packages'] = packages
            except Exception as e:
                print('  (warn) 读取远端 manifest 失败，按本地包清单继续:', e)

        m_path = os.path.join(out_dir, 'manifest.json')
        with open(m_path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        # 1) 先传不可变包 zip 资产（若远端已有同名且大小一致则复用，否则上传新名）
        assets_list = _api('GET', 'https://api.github.com/repos/%s/releases/%d/assets?per_page=100' % (REPO, rid), tok)
        by_name = {a['name']: a for a in assets_list}
        for asset_name, zpath in zip_paths.items():
            sz = os.path.getsize(zpath)
            ex = by_name.get(asset_name)
            if ex and int(ex.get('size') or 0) == sz:
                print('  reuse existing asset: %s' % asset_name)
            else:
                _upload_asset(rid, zpath, asset_name, tok, 'application/zip')
        # 2) 最后更新 manifest.json（先删旧再传新，保证 manifest 永远指向已上传完成的不可变资产）
        old_m = by_name.get('manifest.json')
        if old_m:
            _api('DELETE', 'https://api.github.com/repos/%s/releases/assets/%d' % (REPO, old_m['id']), tok)
        _upload_asset(rid, m_path, 'manifest.json', tok, 'application/json')
        print('Published deps bucket manifest: %s' % (asset_base + 'manifest.json'))
    else:
        with open(manifest_repo_path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        print('Built packages in %s (no upload)' % out_dir)

    # 更新仓库内清单副本与 App 内置兜底 manifest
    if not args.only_ffmpeg or os.path.isfile(manifest_repo_path):
        if args.only_ffmpeg and os.path.isfile(manifest_repo_path):
            # CI only-ffmpeg 场景不回写仓库工作区，避免脏文件
            pass
        else:
            with open(manifest_repo_path, 'w', encoding='utf-8') as f:
                json.dump(manifest, f, ensure_ascii=False, indent=2)
            with open(builtin_py_path, 'w', encoding='utf-8') as f:
                f.write('# -*- coding: utf-8 -*-\n"""自动生成的依赖桶内置兜底清单（由 packaging/deps/build_deps.py 生成，勿手改）。\n\n'
                        '用途：App 首次启动或远端 manifest.json 暂时拉取失败时，仍可按内置的精确资产名、大小与\n'
                        'SHA-256 从 GitHub Release 直链下载并校验依赖包。\n"""\n\n')
                f.write('BUILTIN_MANIFEST = ')
                f.write(repr(manifest))
                f.write('\n')
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
