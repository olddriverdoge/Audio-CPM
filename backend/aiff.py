# -*- coding: utf-8 -*-
"""AIFF / AIFF-C → WAV（纯 Python 重封装，不重编码、不依赖 FFmpeg）。

播放走「分块惰性转换」：
  - parse_header 只读 chunk 表，不把 PCM 整段读进内存，大文件秒开；
  - 按 HTTP Range 请求把对应 PCM 块做字节序转换，写进稀疏 WAV 缓存；
  - 缓存逻辑上是一个完整 WAV，ExoPlayer 可按 Range 无缝 seek。

支持的压缩类型：NONE（大端 PCM）、sowt（小端 PCM）、fl32/FL32（float32）；其余报不支持。
"""
import array
import hashlib
import os
import re
import struct
import threading

from . import cache_policy
from .config import DATA_DIR

CACHE_DIR = os.path.join(DATA_DIR, 'cache', 'aiff')
try:
    os.makedirs(CACHE_DIR, exist_ok=True)
except Exception:
    pass

WAV_DATA_OFFSET = 44

_fill_lock = threading.Lock()


class AiffError(Exception):
    pass


def _extended_to_float(b: bytes) -> float:
    """COMM 里的 sampleRate 是 80-bit IEEE extended。"""
    if len(b) < 10:
        return 0.0
    exp = ((b[0] & 0x7F) << 8) | b[1]
    mant = int.from_bytes(b[2:10], 'big')
    sign = -1.0 if (b[0] & 0x80) else 1.0
    if exp == 0 and mant == 0:
        return 0.0
    if exp == 0x7FFF:
        return sign * float('inf')
    return sign * mant * 2.0 ** (exp - 16383 - 63)


def parse_header(path):
    """只读 chunk 表，返回 {channels, frames, bits, rate, compression, data_offset, data_size}。

    data_offset 是 SSND 中 PCM 数据在文件里的绝对偏移；data_size 是 PCM 字节数。
    不把 PCM 整段读进内存，大文件也能秒开。
    """
    try:
        size = os.path.getsize(path)
        if size < 12:
            raise AiffError('file too small')
        with open(path, 'rb') as f:
            head = f.read(12)
            if head[:4] != b'FORM' or head[8:12] not in (b'AIFF', b'AIFC'):
                raise AiffError('not an AIFF file')
            comm = None
            data_offset = None
            data_size = None
            while True:
                ch = f.read(8)
                if len(ch) < 8:
                    break
                cid = ch[:4]
                csz = struct.unpack('>I', ch[4:8])[0]
                body_start = f.tell()
                if cid == b'COMM':
                    comm = f.read(csz)
                elif cid == b'SSND':
                    hdr = f.read(min(csz, 8))
                    if len(hdr) < 8:
                        raise AiffError('bad SSND chunk')
                    off = struct.unpack('>I', hdr[0:4])[0]
                    data_offset = body_start + 8 + off
                    data_size = csz - 8 - off
                # 跳到下一 chunk（含奇数长度对齐 padding）
                f.seek(body_start + csz + (1 if csz & 1 else 0))
    except AiffError:
        raise
    except Exception as e:
        raise AiffError(str(e)[:200])
    if not comm or data_offset is None or data_size is None:
        raise AiffError('missing COMM/SSND chunk')
    if len(comm) < 18:
        raise AiffError('bad COMM chunk')
    channels = struct.unpack('>H', comm[0:2])[0]
    frames = struct.unpack('>I', comm[2:6])[0]
    bits = struct.unpack('>H', comm[6:8])[0]
    rate = _extended_to_float(comm[8:18])
    comp = comm[18:22] if len(comm) >= 22 else b'NONE'
    try:
        comp_s = comp.decode('ascii', 'ignore')
    except Exception:
        comp_s = ''
    if comp_s not in ('NONE', 'sowt', 'twos', 'in24', 'in32', 'fl32', 'FL32', 'fl64'):
        raise AiffError('压缩类型 %s 不支持' % (comp_s or '?'))
    if comp_s == 'fl64':
        raise AiffError('64-bit float AIFF 不支持')
    return {
        'channels': max(1, channels),
        'frames': frames,
        'bits': bits,
        'rate': int(round(rate)) or 44100,
        'compression': comp_s,
        'data_offset': data_offset,
        'data_size': data_size,
    }


def _sample_bytes(info):
    if info['compression'] in ('fl32', 'FL32'):
        return 4
    bits = info['bits']
    return 1 if bits == 8 else bits // 8


def _wav_header(info):
    bits = info['bits']
    is_float = info['compression'] in ('fl32', 'FL32')
    if is_float:
        fmt_tag, bits = 3, 32
    else:
        fmt_tag = 1
    channels = info['channels']
    rate = info['rate']
    data_size = info['data_size']
    block_align = channels * (bits // 8)
    byte_rate = rate * block_align
    return (b'RIFF' + struct.pack('<I', 36 + data_size) + b'WAVE'
            + b'fmt ' + struct.pack('<IHHIIHH', 16, fmt_tag, channels,
                                    rate, byte_rate, block_align, bits)
            + b'data' + struct.pack('<I', data_size))


def _to_little_endian(raw: bytes, bits: int, little: bool, is_float: bool) -> bytes:
    if bits == 8 and not is_float:
        # AIFF 8-bit 有符号 → WAV 8-bit 无符号
        return bytes((b + 128) & 0xFF for b in raw)
    if little:
        return raw
    if is_float and bits == 32:
        a = array.array('f')
        a.frombytes(raw[:len(raw) - (len(raw) % 4)])
        a.byteswap()
        return a.tobytes()
    if bits == 16:
        a = array.array('h')
        a.frombytes(raw[:len(raw) - (len(raw) % 2)])
        a.byteswap()
        return a.tobytes()
    if bits == 32:
        a = array.array('i')
        a.frombytes(raw[:len(raw) - (len(raw) % 4)])
        a.byteswap()
        return a.tobytes()
    if bits == 24:
        # 大端 [hi,mid,lo] → 小端 [lo,mid,hi]；用 C 级切片重组，逐字节循环太慢。
        n = len(raw) - (len(raw) % 3)
        out = bytearray(n)
        out[0::3] = raw[2:n:3]
        out[1::3] = raw[1:n:3]
        out[2::3] = raw[0:n:3]
        return bytes(out)
    raise AiffError('不支持的位深: %d' % bits)


def _convert_block(raw: bytes, info) -> bytes:
    is_float = info['compression'] in ('fl32', 'FL32')
    if is_float:
        return _to_little_endian(raw, 32, False, True)
    return _to_little_endian(raw, info['bits'], info['compression'] == 'sowt', False)


def _cache_key(path, st) -> str:
    return hashlib.md5(
        ('aiff|%s|%s|%s' % (path, st.st_mtime_ns, st.st_size)).encode('utf-8', 'ignore')
    ).hexdigest()


def _ensure_cache(path, info) -> str:
    st = os.stat(path)
    dst = os.path.join(CACHE_DIR, _cache_key(path, st) + '.wav')
    total = WAV_DATA_OFFSET + info['data_size']
    if os.path.isfile(dst) and os.path.getsize(dst) == total:
        cache_policy.touch(dst)
        return dst
    tmp = dst + '.part'
    with open(tmp, 'wb') as f:
        f.write(_wav_header(info))
        f.truncate(total)  # 稀疏：未转换区域读作 0，按需回填
    os.replace(tmp, dst)
    cache_policy.maintain("aiff", protect=dst)
    return dst


def _fill_range(path, info, cache_path, wav_lo, wav_hi):
    """把 WAV 字节区间 [wav_lo, wav_hi) 对应的 PCM 转换并写回缓存。

    区间会先对齐到采样帧边界，保证大端→小端的每样本转换不被截断。
    """
    data_off = WAV_DATA_OFFSET
    data_size = info['data_size']
    d_lo = max(wav_lo, data_off)
    d_hi = min(wav_hi, data_off + data_size)
    if d_lo >= d_hi:
        return
    fb = _sample_bytes(info) * info['channels']
    if fb <= 0:
        return
    a_lo = data_off + ((d_lo - data_off) // fb) * fb
    a_hi = data_off + ((d_hi - data_off + fb - 1) // fb) * fb
    a_hi = min(a_hi, data_off + data_size)
    if a_lo >= a_hi:
        return
    pcm_lo = a_lo - data_off
    pcm_hi = a_hi - data_off
    with open(path, 'rb') as src:
        src.seek(info['data_offset'] + pcm_lo)
        raw = src.read(pcm_hi - pcm_lo)
    if not raw:
        return
    converted = _convert_block(raw, info)
    with open(cache_path, 'r+b') as dst:
        dst.seek(a_lo)
        dst.write(converted)


def _parse_range(range_header: str, total: int):
    m = re.match(r'bytes=(\d*)-(\d*)$', (range_header or '').strip())
    if not m:
        raise AiffError('unsupported range: %s' % (range_header or ''))
    s, e = m.group(1), m.group(2)
    if s == '':
        n = int(e)
        lo = max(0, total - n)
        hi = total
    else:
        lo = int(s)
        hi = int(e) + 1 if e else total
    lo = max(0, min(lo, total))
    hi = max(0, min(hi, total))
    if lo >= hi:
        raise AiffError('empty range')
    return lo, hi


def stream_response(path, range_header):
    """惰性分块转换入口。

    返回 dict：
      有 Range：{'status': 206, 'body': bytes, 'headers': {...}}
      无 Range：{'status': 200, 'path': cache_path}（完整缓存文件）
    """
    info = parse_header(path)
    cache_path = _ensure_cache(path, info)
    total = WAV_DATA_OFFSET + info['data_size']
    if range_header:
        lo, hi = _parse_range(range_header, total)
        with _fill_lock:
            _fill_range(path, info, cache_path, lo, hi)
        with open(cache_path, 'rb') as f:
            f.seek(lo)
            data = f.read(hi - lo)
        return {
            'status': 206,
            'body': data,
            'headers': {
                'content-range': 'bytes %d-%d/%d' % (lo, hi - 1, total),
                'accept-ranges': 'bytes',
                'content-length': str(len(data)),
            },
        }
    with _fill_lock:
        _fill_range(path, info, cache_path, 0, total)
    return {'status': 200, 'path': cache_path}


def to_wav(path: str) -> str:
    """全量转换并返回缓存 WAV 路径（兼容旧接口；播放路径建议用 stream_response 惰性填充）。"""
    info = parse_header(path)
    cache_path = _ensure_cache(path, info)
    total = WAV_DATA_OFFSET + info['data_size']
    with _fill_lock:
        _fill_range(path, info, cache_path, 0, total)
    return cache_path
