# -*- coding: utf-8 -*-
"""HiFi 播放前转码：ExoPlayer 不支持的容器先转成 PCM WAV 缓存。

ExoPlayer 的标准 extractor 不含 AIFF、APE、WavPack、DSD，直接交给原生播放器
会报 UnrecognizedInputFormatException。这里用内置 FFmpeg 一次性转成 WAV：

- AIFF / APE / WV：保持源采样率与声道，统一输出 pcm_s16le。16bit 是 AAudio
  独占链路唯一在所有 ROM 上稳定的整型格式；24bit 转 float 曾在真机出现破音、
  长文件播放中途卡死，0.5.26 起不再尝试。
- DSF / DFF：按 DSD 播放惯例降到 48kHz 双声道 pcm_s16le。

缓存按 路径+mtime+size 命中，切歌/重新播放不会重复转。调用方拿到的仍然是
原始路径（MediaItem 的 mediaId），UI、封面、波形、标签都不受影响。
"""
import hashlib
import os
import tempfile
import time

from . import ffbin
from .config import DATA_DIR
from .ffmpeg import execute

CACHE_DIR = os.path.join(DATA_DIR, 'play_cache')
CACHE_LIMIT_BYTES = 800 * 1024 * 1024
CACHE_MAX_AGE_SEC = 30 * 24 * 3600

# 这些容器 ExoPlayer 能直接解，保持原文件播放，避免无谓转码与等待。
PASSTHROUGH = {'.flac', '.wav', '.mp3', '.m4a', '.aac', '.ogg', '.opus'}
NEEDS_TRANSCODE = {'.aif', '.aiff', '.ape', '.wv', '.dsf', '.dff'}


class PlayableError(Exception):
    pass


def needs(path):
    return os.path.splitext(str(path or ''))[1].lower() in NEEDS_TRANSCODE


def play_target(path):
    """给原生 ExoPlayer 的本地播放路径。

    ExoPlayer 对 AIF/APE/WV/DSD 没有对应 extractor，直接给 file:// 会报
    UnrecognizedInputFormatException。这里先用 ffmpeg 转成 16bit WAV 缓存，
    再把缓存文件的本地路径交给 ExoPlayer。

    不走 /api/stream：HTTP 206 的 Content-Length 是“当前 Range 段长度”，
    ExoPlayer 会把它当成整个文件长度，WAV 的 dataSize/seek 位置随之算错，
    真机表现就是拖动进度条后停在 BUFFERING。本地 FileDataSource 的 length
    是完整文件长度，seek 正常。
    """
    path = str(path or '')
    if not path or not needs(path):
        return path
    return resolve(path)


def _prune():
    """缓存超过上限时按最后访问时间删最旧的文件；正在播放的文件由系统句柄保护。"""
    try:
        entries = []
        total = 0
        now = time.time()
        for name in os.listdir(CACHE_DIR):
            if not name.endswith('.wav'):
                continue
            p = os.path.join(CACHE_DIR, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if now - st.st_mtime > CACHE_MAX_AGE_SEC:
                try:
                    os.remove(p)
                except OSError:
                    pass
                continue
            entries.append((st.st_mtime, st.st_size, p))
            total += st.st_size
        if total <= CACHE_LIMIT_BYTES:
            return
        entries.sort()
        for _, size, p in entries:
            if total <= CACHE_LIMIT_BYTES:
                break
            try:
                os.remove(p)
                total -= size
            except OSError:
                pass
    except Exception:
        pass


def resolve(path):
    """返回 ExoPlayer 可直接播放的本地路径；不需要转码时原样返回。"""
    path = str(path or '')
    if not path or not needs(path):
        return path
    try:
        st = os.stat(path)
    except OSError as e:
        raise PlayableError('无法读取文件: %s' % e)
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
    except Exception as e:
        raise PlayableError('缓存目录不可写: %s' % e)
    # key 带编码：0.5.25 的 24bit 缓存不能被复用。
    key = hashlib.md5(('%s|%d|%d|s16' % (path, st.st_mtime_ns, st.st_size))
                      .encode('utf-8', 'ignore')).hexdigest()
    out = os.path.join(CACHE_DIR, key + '.wav')
    if os.path.isfile(out) and os.path.getsize(out) > 44:
        try:
            os.utime(out, None)
        except OSError:
            pass
        return out
    ext = os.path.splitext(path)[1].lower()
    # 唯一临时文件：网页 <audio> 与 ExoPlayer 可能同时请求同一首，
    # 固定 .part 名会让两个 ffmpeg 互相覆盖，产出坏 WAV。
    fd, tmp = tempfile.mkstemp(prefix='ac2pc_', suffix='.part', dir=CACHE_DIR)
    os.close(fd)
    args = ['-y', '-v', 'error', '-i', path, '-map', '0:a:0']
    if ext in ('.dsf', '.dff'):
        args += ['-ar', '48000', '-ac', '2']
    args += ['-c:a', 'pcm_s16le', '-f', 'wav', tmp]
    ok, msg = execute(ffbin.cmd(*args), timeout=600)
    if not ok or not os.path.isfile(tmp) or os.path.getsize(tmp) <= 44:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        tail = (msg or '').strip().splitlines()
        raise PlayableError('转码失败: ' + (tail[-1] if tail else 'ffmpeg error'))
    try:
        os.replace(tmp, out)
    except Exception as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise PlayableError('缓存写入失败: %s' % e)
    _prune()
    return out
