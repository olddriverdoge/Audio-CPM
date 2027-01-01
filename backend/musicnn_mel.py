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
from array import array
from operator import mul as _mul
from typing import Dict, List, Optional, Sequence, Tuple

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
# 实数 FFT(512) 复用 256 点复数 FFT：位逆序/每级旋转因子/合并旋转因子全部预计算
_FFT_M = N_FFT // 2
_FFT_BITREV: List[int] = []
_FFT_STAGES: List[List[Tuple[int, int, complex]]] = []
_FFT_ROT: List[complex] = []
_DENSE_FB: List[Tuple[int, Tuple[float, ...]]] = []
_READY = False


def _prepare() -> None:
    global _READY, _WIN, _SPARSE_FB, _BITREV, _TW, _FFT_BITREV, _FFT_STAGES, _FFT_ROT, _DENSE_FB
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
        # 稠密连续滤波权重：与 sparse 行覆盖的 [首,尾] 区间完全一致（区间内补 0），
        # 计算时用 C 级 map(mul)+sum 代替 Python 双层循环，保持逐项加法顺序。
        dense: List[Tuple[int, Tuple[float, ...]]] = []
        for row in sparse:
            if not row:
                dense.append((0, ()))
                continue
            lo = row[0][0]
            hi = row[-1][0]
            wmap = dict(row)
            dense.append((lo, tuple(wmap.get(inv, 0.0) for inv in range(lo, hi + 1))))
        _DENSE_FB = dense
        # 512 点实输入 FFT 的 256 点复数 FFT 预计算
        m = _FFT_M
        mbits = int(math.log2(m))
        _FFT_BITREV = [int(format(i, '0%db' % mbits)[::-1], 2) for i in range(m)]
        stages: List[List[Tuple[int, int, complex]]] = []
        length = 2
        while length <= m:
            half = length >> 1
            tw = [cmath.exp(-2j * math.pi * j / length) for j in range(half)]
            pairs: List[Tuple[int, int, complex]] = []
            for st in range(0, m, length):
                for j in range(half):
                    pairs.append((st + j, st + j + half, tw[j]))
            stages.append(pairs)
            length <<= 1
        _FFT_STAGES = stages
        _FFT_ROT = [cmath.exp(-2j * math.pi * k / N_FFT) for k in range(_FFT_M)]
        _READY = True


def _fft256_power(a: List[complex]) -> List[float]:
    """原地 256 点基-2 复数 FFT，再由共轭对称还原 512 点实 FFT 的 257 个 |X|^2。"""
    m = _FFT_M
    for pairs in _FFT_STAGES:
        for i, j, wj in pairs:
            u = a[i]
            t = a[j] * wj
            a[i] = u + t
            a[j] = u - t
    out = [0.0] * (m + 1)
    z0 = a[0]
    p0 = z0.real + z0.imag
    pm = z0.real - z0.imag
    out[0] = p0 * p0
    out[m] = pm * pm
    rot = _FFT_ROT
    for k in range(1, m):
        zk = a[k]
        zm = a[m - k].conjugate()
        e = (zk + zm) * 0.5
        o = (zk - zm) * (-0.5j)
        x = e + rot[k] * o
        out[k] = x.real * x.real + x.imag * x.imag
    return out


def _power_spectrum(frame: Sequence[float]) -> List[float]:
    """512 点实输入 FFT，返回 257 个频点的 |X|^2（实数打包成 256 点复数 FFT）。"""
    bitrev = _FFT_BITREV
    a = [complex(frame[2 * br], frame[2 * br + 1]) for br in bitrev]
    return _fft256_power(a)


def _power_spectrum_windowed(x: Sequence[float], start: int,
                             win: Sequence[float]) -> List[float]:
    """边加窗边打包进 256 点复数 FFT，省去整帧临时列表与额外扫描。"""
    bitrev = _FFT_BITREV
    a = [complex(x[start + 2 * br] * win[2 * br],
                 x[start + 2 * br + 1] * win[2 * br + 1]) for br in bitrev]
    return _fft256_power(a)


def _normalize_samples(samples) -> List[float]:
    """与旧实现逐值等价的归一化：16-bit 量纲（|x|>1.5）统一除以 32768。"""
    if isinstance(samples, array) and samples.typecode == 'h':
        # 解码链路直接返回 int16 array：max/min 由 C 循环完成，且 int16 值域天然
        # 满足 [-32768, 32767]；典型音频最大绝对值 >1.5，直接乘 2^-15 与除以 32768 等价。
        if len(samples) == 0:
            return []
        if max(samples) > 1.5 or min(samples) < -1.5:
            scale = 1.0 / 32768.0
            return [v * scale for v in samples]
        return [float(v) for v in samples]
    try:
        arr = list(samples)
    except Exception:
        arr = [float(x) for x in samples]
    arr = [float(x) for x in arr]
    if not arr:
        return arr
    mx = max(map(abs, arr))
    if mx > 1.5:
        arr = [v / 32768.0 for v in arr]
    return arr


def _log_mel_core(arr: List[float], max_frames: Optional[int] = None) -> List[List[float]]:
    if not arr:
        rows = PATCH_FRAMES if max_frames is None else max(0, min(PATCH_FRAMES, max_frames))
        return [[0.0] * N_MELS for _ in range(rows)]
    pad = N_FFT // 2
    x = [0.0] * pad + arr + [0.0] * pad
    if len(x) < N_FFT:
        x += [0.0] * (N_FFT - len(x))
    n_frames = 1 + (len(x) - N_FFT) // HOP
    if max_frames is not None and max_frames >= 0:
        n_frames = min(n_frames, int(max_frames))
    win = _WIN
    dense = _DENSE_FB
    log10 = math.log10
    out: List[List[float]] = []
    for f in range(n_frames):
        st = f * HOP
        spec = _power_spectrum_windowed(x, st, win)
        row = [log10(10000.0 * sum(map(_mul, spec[lo:lo + len(weights)], weights)) + 1.0)
               for lo, weights in dense]
        out.append(row)
    return out


def log_mel(samples, max_frames: Optional[int] = None) -> List[List[float]]:
    """输入 [-1,1] 浮点波形（或 int16 序列），返回 (T,96) 的 log-mel 行列表。

    max_frames 非空时只计算前 max_frames 帧（每帧完全独立，结果与算完整段后切片一致）。
    """
    _prepare()
    if not samples:
        rows = PATCH_FRAMES if max_frames is None else max(0, min(PATCH_FRAMES, max_frames))
        return [[0.0] * N_MELS for _ in range(rows)]
    arr = _normalize_samples(samples)
    return _log_mel_core(arr, max_frames=max_frames)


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
    _prepare()
    arr = _normalize_samples(samples)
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
    # 只计算 make_patches 实际会用到的帧：4s 窗口共约 251 帧，而单 patch 仅需前 187 帧，
    # 提前截断可省约 25% FFT/滤波；每帧独立计算，前 187 帧与完整计算逐值一致。
    total_frames = 1 + (len(arr) + N_FFT - N_FFT) // HOP if arr else 0
    needed = total_frames
    if max_patches > 0 and total_frames > PATCH_FRAMES:
        count = 1 + (total_frames - PATCH_FRAMES) // 94
        if count > max_patches:
            count = max_patches
        needed = PATCH_FRAMES + 94 * (count - 1)
    mel = _log_mel_core(arr, max_frames=needed)
    return make_patches(mel, max_patches=max_patches)
