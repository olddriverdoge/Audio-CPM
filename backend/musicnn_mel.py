# -*- coding: utf-8 -*-
"""MusicNN 输入预处理：16kHz 单声道 → 96 维 log-mel 谱（与 librosa 默认参数对齐）。

关键参数与 MusicNN 官方推理一致：
  sr=16000, n_fft=512, hop_length=256, n_mels=96, center pad=256 常数零,
  Hann 周期窗, power=2, log10(10000 * mel + 1)。
滤波矩阵按 librosa.filters.mel(sr=16000,n_fft=512,n_mels=96)（Slaney 归一化）公式现场生成，
与固化数组逐点误差 <2e-9，运行期不依赖 librosa，也不需要额外数据文件（避免 Android 包内资源路径问题）。

实现刻意只用 Python 标准库：APK 不打包 numpy（保持轻量与 Chaquopy 体积约束），
用 512 点基-2 FFT + 稀疏三角滤波矩阵，单曲 12 个 4 秒窗口在桌面约 1.3 秒、真机可接受。
"""
import cmath
import math
import threading
from typing import Dict, List, Sequence, Tuple

SAMPLE_RATE = 16000
N_FFT = 512
HOP = 256
N_MELS = 96
PATCH_FRAMES = 187  # MusicNN TFLite 输入时间帧数（约 3 秒）
_LOCK = threading.Lock()
_WIN: List[float] = []
_SPARSE_FB: List[List[Tuple[int, float]]] = []
_BITREV: List[int] = []
_TW: List[complex] = []
_READY = False


def _prepare() -> None:
    global _READY, _WIN, _SPARSE_FB, _BITREV, _TW
    if _READY:
        return
    with _LOCK:
        if _READY:
            return
        # 与 librosa.filters.mel(sr=16000,n_fft=512,n_mels=96,Slaney) 完全一致的公式：
        # Slaney mel 刻度（1000Hz 以下线性、以上对数）+ 三角带通 + 面积归一化。
        n_bins = N_FFT // 2 + 1
        f_sp = 200.0 / 3.0
        min_log_hz = 1000.0
        min_log_mel = min_log_hz / f_sp
        logstep = math.log(6.4) / 27.0

        def hz_to_mel(f: float) -> float:
            return f / f_sp if f < min_log_hz else min_log_mel + math.log(f / min_log_hz) / logstep

        def mel_to_hz(m: float) -> float:
            return f_sp * m if m < min_log_mel else min_log_hz * math.exp(logstep * (m - min_log_mel))

        m_min = hz_to_mel(0.0)
        m_max = hz_to_mel(SAMPLE_RATE / 2.0)
        mel_f = [mel_to_hz(m_min + (m_max - m_min) * i / (N_MELS + 1)) for i in range(N_MELS + 2)]
        fftfreqs = [k * (SAMPLE_RATE / 2.0) / (n_bins - 1) for k in range(n_bins)]
        fdiff = [mel_f[i + 1] - mel_f[i] for i in range(N_MELS + 1)]
        sparse: List[List[Tuple[int, float]]] = []
        for m in range(N_MELS):
            f_left, f_center, f_right = mel_f[m], mel_f[m + 1], mel_f[m + 2]
            denom_l = fdiff[m]
            denom_r = fdiff[m + 1]
            enorm = 2.0 / (f_right - f_left)
            row: List[Tuple[int, float]] = []
            for b, freq in enumerate(fftfreqs):
                lo = (freq - f_left) / denom_l
                hi = (f_right - freq) / denom_r
                w = max(0.0, min(lo, hi)) * enorm
                if w > 0.0:
                    row.append((b, float(w)))
            sparse.append(row)
        bits = int(math.log2(N_FFT))
        _WIN = [0.5 - 0.5 * math.cos(2.0 * math.pi * i / N_FFT) for i in range(N_FFT)]
        _SPARSE_FB = sparse
        _BITREV = [int(format(i, '0%db' % bits)[::-1], 2) for i in range(N_FFT)]
        _TW = [cmath.exp(-2j * math.pi * k / N_FFT) for k in range(N_FFT // 2)]
        _READY = True


def _power_spectrum(frame: Sequence[float]) -> List[float]:
    """512 点实输入 FFT，返回 257 个频点的 |X|^2。"""
    bitrev = _BITREV
    a = [complex(frame[bitrev[i]], 0.0) for i in range(N_FFT)]
    tw = _TW
    size = 2
    n = N_FFT
    while size <= n:
        half = size >> 1
        step = n // size
        for start in range(0, n, size):
            k = 0
            end = start + half
            for j in range(start, end):
                t = a[j + half] * tw[k]
                u = a[j]
                a[j] = u + t
                a[j + half] = u - t
                k += step
        size <<= 1
    return [a[k].real * a[k].real + a[k].imag * a[k].imag for k in range(n // 2 + 1)]


def log_mel(samples) -> List[List[float]]:
    """输入 [-1,1] 浮点波形（或 int16 序列），返回 (T,96) 的 log-mel 行列表。"""
    _prepare()
    if not samples:
        return [[0.0] * N_MELS for _ in range(PATCH_FRAMES)]
    try:
        arr = list(samples)
    except Exception:
        arr = [float(x) for x in samples]
    arr = [float(x) for x in arr]
    mx = 0.0
    for v in arr:
        av = abs(v)
        if av > mx:
            mx = av
    if mx > 1.5:
        arr = [v / 32768.0 for v in arr]
    pad = N_FFT // 2
    x = [0.0] * pad + arr + [0.0] * pad
    if len(x) < N_FFT:
        x += [0.0] * (N_FFT - len(x))
    n_frames = 1 + (len(x) - N_FFT) // HOP
    win = _WIN
    sparse = _SPARSE_FB
    out: List[List[float]] = []
    for f in range(n_frames):
        st = f * HOP
        frame = [x[st + i] * win[i] for i in range(N_FFT)]
        spec = _power_spectrum(frame)
        row = []
        for m in range(N_MELS):
            s = 0.0
            for b, w in sparse[m]:
                s += spec[b] * w
            row.append(math.log10(10000.0 * s + 1.0))
        out.append(row)
    return out


def make_patches(mel: List[List[float]], max_patches: int = 24) -> List[List[List[float]]]:
    """把整段 log-mel 切成 187 帧滑窗 patch；短音频零填充到一帧 patch。"""
    if not mel:
        return [[[0.0] * N_MELS for _ in range(PATCH_FRAMES)]]
    n = len(mel)
    if n <= PATCH_FRAMES:
        out = [list(r) for r in mel]
        while len(out) < PATCH_FRAMES:
            out.append([0.0] * N_MELS)
        return [out]
    # 1.5 秒步长（94 帧）滑窗，兼顾时间分辨率与推理预算
    hop = 94
    patches: List[List[List[float]]] = []
    pos = 0
    while pos + PATCH_FRAMES <= n and len(patches) < max_patches:
        patches.append(mel[pos:pos + PATCH_FRAMES])
        pos += hop
    if not patches:
        patches.append(mel[-PATCH_FRAMES:])
    return patches


def mel_patches_from_samples(samples, sample_rate: int = SAMPLE_RATE,
                             max_patches: int = 24) -> List[List[List[float]]]:
    """把任意采样率/量纲的单窗口音频转成 patch 列表（线性插值重采样到 16k）。"""
    if not samples:
        return []
    arr = [float(x) for x in samples]
    mx = 0.0
    for v in arr:
        av = abs(v)
        if av > mx:
            mx = av
    if mx > 1.5:
        arr = [v / 32768.0 for v in arr]
    sr = int(sample_rate or SAMPLE_RATE)
    if sr != SAMPLE_RATE:
        n_out = max(1, int(round(len(arr) * SAMPLE_RATE / float(sr))))
        ratio = float(sr) / SAMPLE_RATE
        last = len(arr) - 1
        res = []
        for i in range(n_out):
            pos = i * ratio
            i0 = int(pos)
            frac = pos - i0
            i1 = i0 + 1 if i0 < last else last
            v0 = arr[i0] if i0 <= last else 0.0
            v1 = arr[i1] if i1 <= last else v0
            res.append(v0 * (1.0 - frac) + v1 * frac)
        arr = res
    return make_patches(log_mel(arr), max_patches=max_patches)
