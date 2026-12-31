#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""运行期 C-API 推理回归（MusicNN 双词表 + Android libtflite.so ctypes 路径）。

覆盖两类契约：
1) TFLite C API 动态输出：Allocate 后字节数较小、Invoke 后变大，ctypes 封装必须每次重新读取，
   不能缓存死字节数（YAMNet 时代真机曾因 TfLiteTensorCopyToBuffer 字节数不匹配失败）。
2) MusicNN 多维输入 [1,96,187] → 单输出 [1,1556] 的 Android 装配、双模型推理与自检。
环境提供宿主可加载的 TFLite C 库（AC2_TEST_TFLITE_C_SO）时，还会与 ai_edge_litert 输出逐元素比对。
"""
from __future__ import annotations

import ctypes
import math
import os
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


class FakeTfLiteLib:
    """按 TFLite 2.16 c_api.cc 语义实现的假 C 运行库（动态输出三张量：521 / 1024 / 动态频谱）。"""

    INPUT_LEN = 15600
    TAG_COUNT = 521
    EMB_DIM = 1024
    SPECTRO_COLS = 64
    SPECTRO_ALLOC_T = 1      # Allocate 时的占位帧数
    SPECTRO_INVOKE_T = 96    # Invoke 按 15600 采样重算出的帧数

    def __init__(self):
        self.model_p = 3001
        self.opts_p = 4001
        self.interp_p = 5001
        self.in_p = 1001
        self.out_ps = [2001, 2002, 2003]
        self.out_bytes = [self.TAG_COUNT * 4, self.EMB_DIM * 4,
                          self.SPECTRO_ALLOC_T * self.SPECTRO_COLS * 4]
        self.out_floats = [
            [0.5] * self.TAG_COUNT,
            [0.1] * self.EMB_DIM,
            [0.25] * (self.SPECTRO_ALLOC_T * self.SPECTRO_COLS),
        ]
        self.copy_to_calls = 0
        self.invoke_calls = 0
        self._by_name = {
            'TfLiteVersion': lambda: b'fake-tflite-2.16.1',
            'TfLiteModelCreateFromFile': lambda path: self.model_p,
            'TfLiteModelDelete': lambda p: None,
            'TfLiteInterpreterOptionsCreate': lambda: self.opts_p,
            'TfLiteInterpreterOptionsSetNumThreads': lambda p, n: None,
            'TfLiteInterpreterOptionsDelete': lambda p: None,
            'TfLiteInterpreterCreate': lambda m, o: self.interp_p,
            'TfLiteInterpreterDelete': lambda p: None,
            'TfLiteInterpreterResizeInputTensor': lambda ip, idx, dims, rank: 0,
            'TfLiteInterpreterAllocateTensors': lambda ip: 0,
            'TfLiteInterpreterInvoke': self._invoke,
            'TfLiteInterpreterGetInputTensorCount': lambda ip: 1,
            'TfLiteInterpreterGetOutputTensorCount': lambda ip: len(self.out_ps),
            'TfLiteInterpreterGetInputTensor': lambda ip, idx: self.in_p,
            'TfLiteInterpreterGetOutputTensor': lambda ip, idx: self.out_ps[int(idx)],
            'TfLiteTensorByteSize': self._byte_size,
            'TfLiteTensorCopyFromBuffer': self._copy_from,
            'TfLiteTensorCopyToBuffer': self._copy_to,
            'TfLiteTensorNumDims': self._num_dims,
            'TfLiteTensorDim': self._dim,
        }

    def __getattr__(self, name):
        fn = self._by_name.get(name)
        if fn is None:
            raise AttributeError(name)

        def wrapped(*a, **k):
            return fn(*a, **k)

        wrapped.__name__ = name
        return wrapped

    def _invoke(self, ip):
        self.invoke_calls += 1
        n = self.SPECTRO_INVOKE_T * self.SPECTRO_COLS
        self.out_bytes[2] = n * 4
        self.out_floats[2] = [0.25] * n
        return 0

    def _byte_size(self, p):
        p = int(p)
        if p == self.in_p:
            return self.INPUT_LEN * 4
        idx = self.out_ps.index(p)
        return self.out_bytes[idx]

    def _copy_from(self, p, buf, sz):
        return 0 if int(p) == self.in_p and int(sz) == self.INPUT_LEN * 4 else 1

    def _copy_to(self, p, buf, sz):
        self.copy_to_calls += 1
        idx = self.out_ps.index(int(p))
        sz = int(sz)
        if self.out_bytes[idx] != sz:
            return 1
        vals = (ctypes.c_float * (sz // 4))(*self.out_floats[idx][:sz // 4])
        ctypes.memmove(buf, vals, sz)
        return 0

    def _num_dims(self, p):
        return 1 if int(p) == self.in_p else 2

    def _dim(self, p, d):
        p = int(p)
        if p == self.in_p:
            return self.INPUT_LEN
        idx = self.out_ps.index(p)
        d = int(d)
        if idx == 0:
            return [1, self.TAG_COUNT][d]
        if idx == 1:
            return [1, self.EMB_DIM][d]
        t = self.out_bytes[2] // 4 // self.SPECTRO_COLS
        return [t, self.SPECTRO_COLS][d]


class FakeMusicNNLib:
    """MusicNN 单模型 TFLite C 契约：输入 [1,96,187]，输出 [1,1556]（50 logits + 753 mean + 753 max）。"""

    IN_SHAPE = (1, 96, 187)
    IN_FLOATS = 1 * 96 * 187
    OUT_FLOATS = 1556

    def __init__(self):
        self.model_p = 6001
        self.opts_p = 7001
        self.interp_p = 8001
        self.in_p = 1101
        self.out_p = 2101
        self.invoke_calls = 0
        self.resize_shapes = []
        self.out_vals = [0.5] * self.OUT_FLOATS
        self._by_name = {
            'TfLiteVersion': lambda: b'fake-tflite-2.16.1',
            'TfLiteModelCreateFromFile': lambda path: self.model_p,
            'TfLiteModelDelete': lambda p: None,
            'TfLiteInterpreterOptionsCreate': lambda: self.opts_p,
            'TfLiteInterpreterOptionsSetNumThreads': lambda p, n: None,
            'TfLiteInterpreterOptionsDelete': lambda p: None,
            'TfLiteInterpreterCreate': lambda m, o: self.interp_p,
            'TfLiteInterpreterDelete': lambda p: None,
            'TfLiteInterpreterResizeInputTensor': self._resize,
            'TfLiteInterpreterAllocateTensors': lambda ip: 0,
            'TfLiteInterpreterInvoke': self._invoke,
            'TfLiteInterpreterGetInputTensorCount': lambda ip: 1,
            'TfLiteInterpreterGetOutputTensorCount': lambda ip: 1,
            'TfLiteInterpreterGetInputTensor': lambda ip, idx: self.in_p,
            'TfLiteInterpreterGetOutputTensor': lambda ip, idx: self.out_p,
            'TfLiteTensorByteSize': self._byte_size,
            'TfLiteTensorCopyFromBuffer': self._copy_from,
            'TfLiteTensorCopyToBuffer': self._copy_to,
            'TfLiteTensorNumDims': self._num_dims,
            'TfLiteTensorDim': self._dim,
        }

    def __getattr__(self, name):
        fn = self._by_name.get(name)
        if fn is None:
            raise AttributeError(name)

        def wrapped(*a, **k):
            return fn(*a, **k)

        wrapped.__name__ = name
        return wrapped

    def _resize(self, ip, idx, dims, rank):
        self.resize_shapes.append([int(dims[i]) for i in range(int(rank))])
        return 0

    def _invoke(self, ip):
        self.invoke_calls += 1
        return 0

    def _byte_size(self, p):
        return self.IN_FLOATS * 4 if int(p) == self.in_p else self.OUT_FLOATS * 4

    def _copy_from(self, p, buf, sz):
        return 0 if int(p) == self.in_p and int(sz) == self.IN_FLOATS * 4 else 1

    def _copy_to(self, p, buf, sz):
        if int(p) != self.out_p or int(sz) != self.OUT_FLOATS * 4:
            return 1
        vals = (ctypes.c_float * self.OUT_FLOATS)(*self.out_vals)
        ctypes.memmove(buf, vals, int(sz))
        return 0

    def _num_dims(self, p):
        return 3 if int(p) == self.in_p else 2

    def _dim(self, p, d):
        if int(p) == self.in_p:
            return [self.IN_SHAPE[i] for i in range(3)][int(d)]
        return [1, self.OUT_FLOATS][int(d)]


def _patch_cdll(fake):
    import ctypes as _ct
    orig = _ct.CDLL
    _ct.CDLL = lambda *a, **k: fake
    return orig


def _unpatch_cdll(orig):
    import ctypes as _ct
    _ct.CDLL = orig


def run_runtime_capi() -> dict:
    results = []

    def check(name, fn):
        try:
            detail = fn() or ''
            results.append({"name": name, "ok": True, "detail": detail})
        except Exception as exc:
            results.append({"name": name, "ok": False,
                            "detail": f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-800:]}"})

    def capi_dynamic_outputs():
        """契约假库：动态输出字节数在 Invoke 后变大，ctypes 封装必须每次重新读取。"""
        from backend.tflite_capi import TFLiteCInterpreter
        fake = FakeTfLiteLib()
        with tempfile.TemporaryDirectory(prefix='ac2_capi_') as td:
            so = os.path.join(td, 'libtflite.so')
            mp = os.path.join(td, 'dynamic.tflite')
            open(so, 'wb').write(b'\x7fELF' + b'\0' * 64)
            open(mp, 'wb').write(b'\0' * 64)
            orig = _patch_cdll(fake)
            try:
                c = TFLiteCInterpreter(so, mp, input_len=FakeTfLiteLib.INPUT_LEN)
                dims = c.output_last_dims()
                assert dims == [521, 1024, 64], f"output_last_dims={dims}"
                outs = c.invoke([0.0] * FakeTfLiteLib.INPUT_LEN)
                assert [len(o) for o in outs] == [521, 1024, 96 * 64], [len(o) for o in outs]
                assert outs[2][-1] == 0.25 and outs[0][0] == 0.5
                outs2 = c.invoke([0.1] * FakeTfLiteLib.INPUT_LEN)
                assert [len(o) for o in outs2] == [521, 1024, 96 * 64]
                assert c.output_shapes_floats() == [521, 1024, 96 * 64], c.output_shapes_floats()
                try:
                    c.invoke([0.0] * 100)
                    raise AssertionError('输入长度不符应报错')
                except Exception as e:
                    assert '输入长度不符' in str(e), str(e)
                c.close()
                return f"invoke x2 ok, copy_to calls={fake.copy_to_calls}, last dims={dims}"
            finally:
                _unpatch_cdll(orig)

    def capi_android_semantic_chain():
        """走真 _DualEngine + _CMusicNNModel + semantic.self_test()：Android 多维输入整链。"""
        from backend import semantic
        with tempfile.TemporaryDirectory(prefix='ac2_capi_android_') as td:
            so = os.path.join(td, 'libtflite.so')
            mtt = os.path.join(td, 'musicnn_mtt.tflite')
            msd = os.path.join(td, 'musicnn_msd.tflite')
            open(so, 'wb').write(b'\x7fELF' + b'\0' * 64)
            open(mtt, 'wb').write(b'\0' * 100001)
            open(msd, 'wb').write(b'\0' * 100001)
            keys = ('AC2_ANDROID', 'AC2_MUSICNN_MTT', 'AC2_MUSICNN_MSD', 'AC2_TFLITE_SO')
            old_env = {k: os.environ.get(k) for k in keys}
            os.environ['AC2_ANDROID'] = '1'
            os.environ['AC2_MUSICNN_MTT'] = mtt
            os.environ['AC2_MUSICNN_MSD'] = msd
            os.environ['AC2_TFLITE_SO'] = so
            fake = FakeMusicNNLib()
            orig = _patch_cdll(fake)
            try:
                semantic.refresh()
                ok, msg = semantic.self_test()
                assert ok is True, f"self_test failed: {msg}"
                assert isinstance(semantic._ENGINE, semantic._DualEngine), type(semantic._ENGINE)
                assert isinstance(semantic._ENGINE.mtt, semantic._CMusicNNModel)
                assert isinstance(semantic._ENGINE.msd, semantic._CMusicNNModel)
                assert fake.resize_shapes == [[1, 96, 187], [1, 96, 187]], fake.resize_shapes
                import numpy as np
                probs, emb, _ = semantic._ENGINE.invoke_patch(np.zeros((187, 96), dtype=np.float32))
                assert len(probs) == 100 and len(emb) == 753, (len(probs), len(emb))
                assert all(math.isfinite(x) for x in probs[:4] + emb[:4])
                return f"self_test={msg}; C-API resize={fake.resize_shapes[0]}; out=100+753"
            finally:
                semantic.refresh()
                _unpatch_cdll(orig)
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def deps_runtime_flag_self_heal():
        """旧版残留 runtimeReady=False 的已安装 MusicNN 包：升级后 verify_package 现场重探自愈。"""
        import json
        from backend import deps
        with tempfile.TemporaryDirectory(prefix='ac2_deps_heal_') as td:
            old = os.environ.get('AC2_DEPS_DIR')
            os.environ['AC2_DEPS_DIR'] = td
            pdir = os.path.join(td, 'musicnn')
            os.makedirs(pdir)
            files = [{'path': 'musicnn_mtt.tflite', 'size': 100, 'sha256': ''},
                     {'path': 'musicnn_msd.tflite', 'size': 100, 'sha256': ''},
                     {'path': 'libtflite.so', 'size': 100, 'sha256': ''}]
            for f in files:
                open(os.path.join(pdir, f['path']), 'wb').write(b'\0' * 100)
            ip = os.path.join(pdir, 'installed.json')
            meta = {'id': 'musicnn', 'version': '1.0.0', 'installedAt': 1, 'files': files,
                    'runtimeReady': False, 'runtimeNote': 'TfLiteTensorCopyToBuffer 失败：1'}
            with open(ip, 'w', encoding='utf-8') as f:
                json.dump(meta, f)
            orig_probe = deps._post_install_runtime_probe
            calls = []
            deps._post_install_runtime_probe = lambda pid: (calls.append(pid) or (True, '模型与推理运行时自检通过'))
            deps._STATUS_CACHE.clear()
            deps._RUNTIME_REPROBE.clear()
            try:
                v1 = deps.verify_package('musicnn', force=True, do_hash=False)
                assert v1['runtimeReady'] is True and calls == ['musicnn'], (v1.get('runtimeReady'), calls)
                with open(ip, 'r', encoding='utf-8') as f:
                    saved = json.load(f)
                assert saved['runtimeReady'] is True and saved['runtimeNote'] == '模型与推理运行时自检通过', saved
                deps._STATUS_CACHE.clear()
                v2 = deps.verify_package('musicnn', force=True, do_hash=False)
                assert v2['runtimeReady'] is True and calls == ['musicnn'], calls
                with open(ip, 'w', encoding='utf-8') as f:
                    json.dump(meta, f)
                deps._STATUS_CACHE.clear()
                deps._RUNTIME_REPROBE.clear()
                deps._post_install_runtime_probe = lambda pid: (calls.append('fail') or (False, 'still broken'))
                v3 = deps.verify_package('musicnn', force=True, do_hash=False)
                v4 = deps.verify_package('musicnn', force=True, do_hash=False)
                assert v3['runtimeReady'] is False and len(calls) == 2, (v3.get('runtimeReady'), calls)
                assert v4['runtimeReady'] is False and len(calls) == 2, calls
                return 'stale runtimeReady=False healed by one re-probe; failure branch respects cooldown'
            finally:
                deps._post_install_runtime_probe = orig_probe
                deps._STATUS_CACHE.clear()
                deps._RUNTIME_REPROBE.clear()
                if old is None:
                    os.environ.pop('AC2_DEPS_DIR', None)
                else:
                    os.environ['AC2_DEPS_DIR'] = old

    def musicnn_model_contract():
        """真实 MusicNN 双模型契约：输入 [1,96,187]，输出 [1,1556]（50+753+753），有限值。"""
        from backend import deps, semantic
        mtt, msd = semantic._find_models()
        if not (mtt and msd and os.path.isfile(mtt) and os.path.isfile(msd)):
            mtt = mtt or deps.installed_file('musicnn', 'musicnn_mtt.tflite') or ''
            msd = msd or deps.installed_file('musicnn', 'musicnn_msd.tflite') or ''
            mtt = mtt if (mtt and os.path.isfile(mtt)) else (os.environ.get('AC2_MUSICNN_MTT') or '')
            msd = msd if (msd and os.path.isfile(msd)) else (os.environ.get('AC2_MUSICNN_MSD') or '')
        if not (mtt and msd and os.path.isfile(mtt) and os.path.isfile(msd)):
            return 'skipped: musicnn models not installed in test env'
        from ai_edge_litert.interpreter import Interpreter
        import numpy as np
        details = []
        for label, mp in (('mtt', mtt), ('msd', msd)):
            it = Interpreter(model_path=mp, num_threads=2)
            it.allocate_tensors()
            ind = it.get_input_details()[0]
            outd = it.get_output_details()[0]
            ins = [int(x) for x in ind['shape']]
            outs = [int(x) for x in outd['shape']]
            assert ins == [1, 96, 187], f"{label} input shape={ins}"
            assert outs == [1, 1556], f"{label} output shape={outs}"
            it.set_tensor(ind['index'], np.zeros((1, 96, 187), dtype=np.float32))
            it.invoke()
            y = np.asarray(it.get_tensor(outd['index'])).reshape(-1)
            assert y.size == 1556 and bool(np.isfinite(y).all()), f"{label} output invalid"
            details.append(f"{label}: {ins}->{outs}")
        return '; '.join(details)

    def capi_real_library_parity():
        """可选：AC2_TEST_TFLITE_C_SO 指向宿主可加载的经典 TFLite C 库时，与 ai_edge_litert 比对 MusicNN 输出。"""
        so = os.environ.get('AC2_TEST_TFLITE_C_SO') or ''
        if not (so and os.path.isfile(so)):
            return 'skipped: AC2_TEST_TFLITE_C_SO not provided'
        from backend import semantic
        from backend.tflite_capi import TFLiteCInterpreter
        mtt, _msd = semantic._find_models()
        mtt = mtt or os.environ.get('AC2_MUSICNN_MTT') or ''
        if not (mtt and os.path.isfile(mtt)):
            return 'skipped: musicnn model not installed in test env'
        import numpy as np
        from ai_edge_litert.interpreter import Interpreter
        rng = np.random.default_rng(123)
        patch = rng.standard_normal((96, 187)).astype(np.float32)
        c = TFLiteCInterpreter(so, mtt, input_shape=(1, 96, 187), num_threads=2)
        assert c.output_last_dims() == [1556], c.output_last_dims()
        outs = c.invoke(patch.reshape(-1).tolist())
        assert len(outs) == 1 and len(outs[0]) == 1556, [len(o) for o in outs]
        c.close()
        it = Interpreter(model_path=mtt, num_threads=2)
        it.allocate_tensors()
        ind = it.get_input_details()[0]
        outd = it.get_output_details()[0]
        it.set_tensor(ind['index'], patch.reshape(1, 96, 187))
        it.invoke()
        ref = np.asarray(it.get_tensor(outd['index'])).reshape(-1)
        diff = max(abs(a - float(b)) for a, b in zip(outs[0], ref))
        assert diff < 1e-3, f"parity mismatch max|Δ|={diff}"
        return f"real .so vs ai_edge_litert MusicNN: max|Δ|={diff:.2e}"

    def capi_android_yamnet_chain():
        """0.15.0 精细听感引擎（YAMNet）Android C-API 整链：三输出模型 521/1024/动态频谱，self_test 通过。"""
        from backend import semantic_yamnet
        with tempfile.TemporaryDirectory(prefix='ac2_capi_yamnet_') as td:
            so = os.path.join(td, 'libtflite.so')
            mp = os.path.join(td, 'yamnet.tflite')
            open(so, 'wb').write(b'\x7fELF' + b'\0' * 64)
            open(mp, 'wb').write(b'\0' * 100001)
            keys = ('AC2_ANDROID', 'AC2_YAMNET_MODEL', 'AC2_YAMNET_SO', 'AC2_TFLITE_SO')
            old_env = {k: os.environ.get(k) for k in keys}
            os.environ['AC2_ANDROID'] = '1'
            os.environ['AC2_YAMNET_MODEL'] = mp
            os.environ['AC2_YAMNET_SO'] = so
            os.environ['AC2_TFLITE_SO'] = so
            fake = FakeTfLiteLib()
            orig = _patch_cdll(fake)
            try:
                semantic_yamnet.refresh()
                assert semantic_yamnet.available() is True
                ok, msg = semantic_yamnet.self_test()
                assert ok is True, f"yamnet self_test failed: {msg}"
                assert isinstance(semantic_yamnet._ENGINE, semantic_yamnet._CApiEngine), type(semantic_yamnet._ENGINE)
                eng = semantic_yamnet._ENGINE
                assert hasattr(eng, '_score_i') and hasattr(eng, '_emb_i')
                prof = semantic_yamnet.analyze_windows([[0.0] * 15600], sample_rate=16000)
                assert len(prof['scores']) == 521 and len(prof['emb']) == 1024, (len(prof['scores']), len(prof['emb']))
                return f"self_test={msg}; C-API yamnet scores=521 emb=1024"
            finally:
                semantic_yamnet.refresh()
                _unpatch_cdll(orig)
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def style_model_requires_yamnet_dep_gate():
        """0.16.0：主品味模型与风格子模型训练都必须携带 yamnet 精细听感引擎（强制全部安装）；缺失返回结构化 DEPENDENCY_MISSING。"""
        import shutil
        from backend import deps as deps_mod, ffbin
        from backend.preference import preference
        if not ffbin.available():
            return 'skipped: ffmpeg not available in test runner'
        src_musicnn = os.path.join(os.environ.get('AC2_DEPS_DIR') or os.path.expanduser('~/.cache/audio-cpm-test-deps'), 'musicnn')
        if not os.path.isdir(src_musicnn):
            return 'skipped: musicnn not installed in test deps cache'
        with tempfile.TemporaryDirectory(prefix='ac2_deps_gate_') as td:
            old = os.environ.get('AC2_DEPS_DIR')
            shutil.copytree(src_musicnn, os.path.join(td, 'musicnn'))
            os.environ['AC2_DEPS_DIR'] = td
            try:
                deps_mod._STATUS_CACHE.clear()
                g_main = preference._require_model_deps("品味模型训练", require_yamnet=True)
                assert g_main.get('code') == 'DEPENDENCY_MISSING' and 'yamnet' in (g_main.get('missingDeps') or []), g_main
                assert 'musicnn' not in (g_main.get('missingDeps') or []), g_main
                assert (g_main.get('depsAction') or {}).get('highlightIds') == ['yamnet'], g_main
                g_sub = preference._require_model_deps("风格模型训练", require_yamnet=True)
                assert g_sub.get('code') == 'DEPENDENCY_MISSING' and 'yamnet' in (g_sub.get('missingDeps') or []), g_sub
                assert 'musicnn' not in (g_sub.get('missingDeps') or []), g_sub
                assert (g_sub.get('depsAction') or {}).get('highlightIds') == ['yamnet'], g_sub
                return 'main taste + sub style training -> DEPENDENCY_MISSING yamnet (forced dual-engine install)'
            finally:
                if old is None:
                    os.environ.pop('AC2_DEPS_DIR', None)
                else:
                    os.environ['AC2_DEPS_DIR'] = old
                deps_mod._STATUS_CACHE.clear()

    check("capi ctypes keeps working when dynamic output tensor bytes change on invoke", capi_dynamic_outputs)
    check("main taste + sub style training require yamnet dependency with structured guide", style_model_requires_yamnet_dep_gate)
    check("android MusicNN C-API engine assembles and passes semantic self_test (fake contract lib)", capi_android_semantic_chain)
    check("android YAMNet C-API engine 521+1024 outputs and self_test (fake contract lib)", capi_android_yamnet_chain)
    check("deps verify_package self-heals stale runtimeReady=False flag without redownload", deps_runtime_flag_self_heal)
    check("musicnn model contract: input [1,96,187] -> output [1,1556] finite", musicnn_model_contract)
    check("real TFLite C library parity with ai_edge_litert", capi_real_library_parity)

    passed = sum(1 for r in results if r['ok'])
    return {"results": results, "passed": passed, "failed": len(results) - passed}


if __name__ == '__main__':
    rep = run_runtime_capi()
    for r in rep['results']:
        print(('PASS ' if r['ok'] else 'FAIL ') + r['name'] + ' :: ' + r['detail'])
    print(f"runtime: {rep['passed']} passed, {rep['failed']} failed")
    raise SystemExit(0 if rep['failed'] == 0 else 1)
