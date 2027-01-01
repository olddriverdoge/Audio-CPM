# -*- coding: utf-8 -*-
"""16kHz 单声道逐窗口 PCM 解码（声学特征与 MusicNN 神经推理共用一次解码）。

设计要点：
- 返回「按窗口分开」的采样序列列表 List[array('h')]，绝不跨窗硬拼 WAV/PCM，杜绝跨窗接缝假瞬态；
- 优先用 Python wave 直接读 16kHz 单声道 WAV；非 16kHz/单声道 WAV 或其它编码格式走 FFmpeg
  一次性解码为 16kHz WAV 管道输出（无多线程 numpy 依赖，纯 Python array + wave + subprocess）；
- 长音频按窗口均匀抽样，短视频/短音频从头截段；每个窗口记录真实 (startSec, endSec) 时间范围。
"""
import math
import os
import subprocess
import wave
from array import array
from typing import Any, Dict, List, Tuple

from . import ffbin


class DecodeError(RuntimeError):
    """音频解码失败；保留返回码与 FFmpeg stderr，供训练诊断区分解码/推理阶段。"""

    def __init__(self, message: str, returncode: Any = None, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


def _make_windows(duration: float, sample_secs: float, max_windows: int, dense_max_sec: float) -> List[Tuple[float, float]]:
    if duration <= 0:
        return [(0.0, max(0.1, min(sample_secs, duration or sample_secs)))]
    seg = min(sample_secs, max(0.2, duration))
    if duration <= dense_max_sec:
        n = max(1, min(int(math.ceil(duration / max(0.5, seg))) or 1, 48))
        step = duration / n if n > 1 else 0.0
        out = []
        for i in range(n):
            st = i * step if duration > seg else 0.0
            if duration > seg:
                st = min(st, max(0.0, duration - seg))
            en = min(duration, st + seg)
            out.append((round(st, 4), round(max(st + 0.05, en), 4)))
        return out
    m = max(1, min(max_windows, 32))
    margin = min(2.0, duration * 0.05)
    usable = max(1.0, duration - 2 * margin - seg)
    if m == 1:
        starts = [(margin + duration * 0.35 - margin) * 0.5 + margin]
    else:
        starts = [margin + usable * (i / (m - 1.0)) for i in range(m)]
    return [(round(st, 4), round(min(duration, st + seg), 4)) for st in starts]


def _pcm_from_wav_bytes(raw: bytes, returncode: Any, stderr: str) -> array:
    """从 FFmpeg WAV 管道里剥离 RIFF data 块；裁剪版 FFmpeg 不一定包含 s16le muxer。"""
    idx = raw.find(b'data')
    if idx < 0 or idx + 8 > len(raw):
        raise DecodeError('WAV 管道缺少 data 块: %s' % (stderr or returncode), returncode, stderr)
    pcm = raw[idx + 8:]
    pcm = pcm[:len(pcm) - (len(pcm) % 2)]
    a = array('h')
    a.frombytes(pcm)
    return a


def decode_pcm_mono_16k(path: str, sample_rate: int = 16000) -> array:
    """整文件解码为 16kHz 单声道 16-bit array('h')；失败抛异常。"""
    ext = os.path.splitext(path)[1].lower()
    sr = int(sample_rate or 16000)
    if ext == '.wav':
        try:
            with wave.open(path, 'rb') as w:
                ch = w.getnchannels()
                wsr = w.getframerate()
                sw = w.getsampwidth()
                n = w.getnframes()
                raw = w.readframes(n)
            if ch == 1 and wsr == sr and sw == 2:
                a = array('h')
                a.frombytes(raw)
                return a
            if sw == 2:
                a = array('h')
                a.frombytes(raw)
                # 多声道取均值混单声道
                if ch > 1:
                    mono = array('h', [0]) * (len(a) // ch)
                    for i in range(len(mono)):
                        mono[i] = int(sum(a[i * ch:(i + 1) * ch]) / ch)
                    a = mono
                if wsr and wsr != sr:
                    # 线性插值重采样到目标采样率（纯 Python）
                    ratio = sr / float(wsr)
                    out_len = max(1, int(len(a) * ratio))
                    out = array('h', [0]) * out_len
                    for i in range(out_len):
                        pos = i / ratio
                        i0 = int(pos)
                        frac = pos - i0
                        i1 = min(len(a) - 1, i0 + 1)
                        if i0 < len(a):
                            out[i] = int(a[i0] * (1.0 - frac) + a[i1] * frac)
                    a = out
                return a
        except Exception:
            pass
    if not ffbin.available():
        raise DecodeError('缺少 FFmpeg 解码依赖，无法解码非 WAV 音频；请到「依赖中心」下载 FFmpeg')
    # 裁剪版 Android FFmpeg 不一定编入 raw PCM s16le muxer；WAV muxer 是播放/波形链路
    # 一直保留的组件。只多 44 字节头，Python 侧按 data 块剥离即可。
    cmd = ffbin.cmd('-v', 'error', '-nostdin', '-i', path, '-vn',
                    '-ac', '1', '-ar', str(sr), '-f', 'wav', '-')
    # Android 私有目录/linker64 模式下必须复用 ffbin.ENV；否则会丢掉 LD_LIBRARY_PATH，
    # 导致 -version 自检通过、真实解码子进程却加载不到依赖库。
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=180, env=ffbin.ENV)
    err = (r.stderr or b'').decode('utf-8', 'ignore')[:240]
    if r.returncode != 0 or not r.stdout:
        raise DecodeError('音频解码失败: %s' % (err or r.returncode), r.returncode, err)
    return _pcm_from_wav_bytes(r.stdout, r.returncode, err)


def probe_decode(path: str, sample_rate: int = 16000, probe_secs: float = 1.0) -> Dict[str, Any]:
    """只读诊断：只解码前 probe_secs 秒，快速区分 FFmpeg 启动/解码失败与神经推理失败。"""
    sr = int(sample_rate or 16000)
    secs = max(0.2, min(5.0, float(probe_secs or 1.0)))
    if not path or not os.path.isfile(path):
        return {"ok": False, "stage": "file", "samples": 0, "returncode": None,
                "stderr": "文件不存在或不可访问"}
    if path.lower().endswith('.wav'):
        try:
            with wave.open(path, 'rb') as w:
                frames = min(w.getnframes(), int(secs * w.getframerate()))
                raw = w.readframes(frames)
            return {"ok": True, "stage": "wav", "samples": len(raw) // 2,
                    "returncode": 0, "stderr": ""}
        except Exception as e:
            return {"ok": False, "stage": "wav", "samples": 0, "returncode": None,
                    "stderr": str(e)[:240]}
    if not ffbin.available():
        return {"ok": False, "stage": "ffmpeg", "samples": 0, "returncode": None,
                "stderr": "FFmpeg 不可用"}
    cmd = ffbin.cmd('-v', 'error', '-nostdin', '-t', str(secs), '-i', path, '-vn',
                    '-ac', '1', '-ar', str(sr), '-f', 'wav', '-')
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=30, env=ffbin.ENV)
        err = (r.stderr or b'').decode('utf-8', 'ignore')[:240]
        pcm_samples = 0
        ok = r.returncode == 0 and bool(r.stdout)
        if ok:
            try:
                pcm = _pcm_from_wav_bytes(r.stdout, r.returncode, err)
                pcm_samples = len(pcm)
            except DecodeError as e:
                ok = False
                err = str(e)[:240]
        return {"ok": ok, "stage": "ffmpeg",
                "samples": pcm_samples, "returncode": r.returncode, "stderr": err}
    except Exception as e:
        return {"ok": False, "stage": "ffmpeg", "samples": 0, "returncode": None,
                "stderr": str(e)[:240]}


def sample_windows_from_pcm(pcm: array, sample_rate: int = 16000, sample_secs: float = 4.0,
                            max_windows: int = 12, dense_max_sec: float = 45.0
                            ) -> Tuple[List[array], List[Tuple[float, float]], str]:
    """把已解码的整曲 PCM 按同一规则切成抽样窗口；与 decode_sample_windows 输出逐值一致。"""
    sr = int(sample_rate or 16000)
    n = len(pcm)
    dur = (n / float(sr)) if sr > 0 else 0.0
    wins = _make_windows(dur, sample_secs, max_windows, dense_max_sec)
    out: List[array] = []
    times: List[Tuple[float, float]] = []
    for st, en in wins:
        i0 = max(0, min(n, int(st * sr)))
        i1 = max(i0, min(n, int(en * sr)))
        seg = pcm[i0:i1]
        if len(seg) < int(0.15 * sr):
            continue
        out.append(seg)
        times.append((i0 / float(sr), i1 / float(sr)))
    if not out and n > 0:
        cut = min(n, int(sample_secs * sr))
        out.append(pcm[:cut])
        times.append((0.0, cut / float(sr)))
    if not out:
        raise RuntimeError('音频长度不足，无法提取特征')
    mode = 'dense' if dur <= dense_max_sec else 'sampled'
    return out, times, mode


def decode_sample_windows(path: str, sample_rate: int = 16000, sample_secs: float = 4.0,
                          max_windows: int = 12, dense_max_sec: float = 45.0) -> Tuple[List[array], List[Tuple[float, float]], str]:
    """解码整曲并切出互不重叠拼接的窗口列表；返回 (windows_samples, windows_times, mode)。"""
    sr = int(sample_rate or 16000)
    pcm = decode_pcm_mono_16k(path, sr)
    return sample_windows_from_pcm(pcm, sample_rate=sr, sample_secs=sample_secs,
                                   max_windows=max_windows, dense_max_sec=dense_max_sec)
