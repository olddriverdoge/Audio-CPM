#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""运行期 C-API 推理回归（Android 外置 YAMNet 包的 ctypes 路径）。

背景：0.10.1 真机首跑 YAMNet 自检报 `TfLiteTensorCopyToBuffer 失败：1`。
根因：YAMNet 的频谱输出 [T,64] 是动态形状张量，AllocateTensors 时 dim0 只是占位下限（1 帧，
256 字节），Invoke 时由频谱算子按输入长度重算为 96 帧（24576 字节）；ctypes 封装把
Allocate 后读到的字节数缓存死，再拿旧字节数调 TfLiteTensorCopyToBuffer，C 运行库因
`tensor->bytes != output_data_size` 返回 kTfLiteError(1)。

云端测试用的是 ai_edge_litert 的 Python 引擎（每次 invoke 后动态查 shape），所以这条 ctypes
路径在 0.10.1 之前的云端回归里完全不可见。本模块用「契约级假 C 库」把 TFLite C API 的
动态输出语义（Allocate 后字节数小、Invoke 后变大）原样复刻，保证以后再改 ctypes 封装时
一定会被拦下；如果环境里提供了宿主可用的经典 TFLite C 库（AC2_TEST_TFLITE_C_SO），
还会拿真实 .so 与 ai_edge_litert 输出逐元素比对。
"""
from __future__ import annotations

import ctypes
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
    """按 TFLite 2.16 c_api.cc 语义实现的假 C 运行库（YAMNet 三输出：521 / 1024 / 动态频谱）。"""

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
        # 动态输出张量在 Invoke 内被重算为 96 帧：字节数与数据一起变化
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
        # 与 c_api.cc 一致：tensor->bytes != output_data_size 时返回 kTfLiteError(1)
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
            mp = os.path.join(td, 'yamnet.tflite')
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
                # 第二次推理同样走动态重查，不再复现字节数错位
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
        """走真 _CApiEngine + semantic.self_test()：Android 分支从装配到自检整链。"""
        from backend import semantic
        fake = FakeTfLiteLib()
        with tempfile.TemporaryDirectory(prefix='ac2_capi_android_') as td:
            so = os.path.join(td, 'libtflite.so')
            mp = os.path.join(td, 'yamnet.tflite')
            open(so, 'wb').write(b'\x7fELF' + b'\0' * 64)
            open(mp, 'wb').write(b'\0' * 100001)  # _find_model 要求 > 100000 字节
            old_env = {k: os.environ.get(k) for k in ('AC2_ANDROID', 'AC2_YAMNET_MODEL', 'AC2_TFLITE_SO')}
            os.environ['AC2_ANDROID'] = '1'
            os.environ['AC2_YAMNET_MODEL'] = mp
            os.environ['AC2_TFLITE_SO'] = so
            orig = _patch_cdll(fake)
            try:
                semantic.refresh()
                ok, msg = semantic.self_test()
                assert ok is True, f"self_test failed: {msg}"
                assert isinstance(semantic._ENGINE, semantic._CApiEngine), type(semantic._ENGINE)
                outs = semantic._ENGINE.invoke_frame([0.0] * FakeTfLiteLib.INPUT_LEN)
                assert len(outs[0]) == 521 and len(outs[1]) == 1024
                return f"self_test={msg}; engine={type(semantic._ENGINE).__name__}"
            finally:
                semantic.refresh()
                _unpatch_cdll(orig)
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def yamnet_dynamic_contract():
        """真实 YAMNet 模型契约：Allocate 后频谱输出 dim0=1，Invoke 后变为 96 帧。"""
        from backend import deps
        mp = ''
        try:
            mp = deps.installed_file('yamnet', 'yamnet.tflite') or ''
        except Exception:
            mp = ''
        if not (mp and os.path.isfile(mp)):
            envp = os.environ.get('AC2_YAMNET_MODEL') or ''
            mp = envp if os.path.isfile(envp) else ''
        if not mp:
            return 'skipped: yamnet model not installed in test env'
        from ai_edge_litert.interpreter import Interpreter
        import numpy as np
        it = Interpreter(model_path=mp, num_threads=2)
        it.resize_tensor_input(0, [FakeTfLiteLib.INPUT_LEN])
        it.allocate_tensors()
        pre = [list(d['shape']) for d in it.get_output_details()]
        it.set_tensor(it.get_input_details()[0]['index'],
                      np.zeros((FakeTfLiteLib.INPUT_LEN,), dtype=np.float32))
        it.invoke()
        post = [list(it.get_tensor(d['index']).shape) for d in it.get_output_details()]
        assert pre[2] != post[2] and post[2][1] == 64, f"pre={pre} post={post}"
        assert post[2][0] > 1, f"expected multi-frame spectrogram, post={post}"
        return f"allocate shapes={pre} -> invoke shapes={post}"

    def capi_real_library_parity():
        """可选：AC2_TEST_TFLITE_C_SO 指向宿主可加载的经典 TFLite C 库时，与 ai_edge_litert 输出比对。"""
        so = os.environ.get('AC2_TEST_TFLITE_C_SO') or ''
        if not (so and os.path.isfile(so)):
            return 'skipped: AC2_TEST_TFLITE_C_SO not provided'
        from backend import deps
        from backend.tflite_capi import TFLiteCInterpreter
        mp = deps.installed_file('yamnet', 'yamnet.tflite') or os.environ.get('AC2_YAMNET_MODEL') or ''
        if not os.path.isfile(mp):
            return 'skipped: yamnet model not installed in test env'
        import math
        n = FakeTfLiteLib.INPUT_LEN
        probe = [0.18 * math.sin(2 * math.pi * 330.0 * (i / 16000.0))
                 + 0.12 * math.sin(2 * math.pi * 660.0 * (i / 16000.0)) for i in range(n)]
        c = TFLiteCInterpreter(so, mp, input_len=n)
        dims = c.output_last_dims()
        assert dims == [521, 1024, 64], f"real lib last dims={dims}"
        outs = c.invoke(probe)
        assert [len(o) for o in outs] == [521, 1024, 96 * 64], [len(o) for o in outs]
        c.close()
        from ai_edge_litert.interpreter import Interpreter
        import numpy as np
        it = Interpreter(model_path=mp, num_threads=2)
        it.resize_tensor_input(0, [n])
        it.allocate_tensors()
        in_idx = it.get_input_details()[0]['index']
        it.set_tensor(in_idx, np.asarray(probe, dtype=np.float32))
        it.invoke()
        det = it.get_output_details()
        sc_ref = it.get_tensor(det[0]['index']).reshape(-1)
        em_ref = it.get_tensor(det[1]['index']).reshape(-1)
        sc_diff = max(abs(a - float(b)) for a, b in zip(outs[0], sc_ref))
        em_diff = max(abs(a - float(b)) for a, b in zip(outs[1], em_ref))
        assert sc_diff < 1e-3 and em_diff < 1e-3, f"parity mismatch scores={sc_diff} emb={em_diff}"
        return f"real .so vs ai_edge_litert: max|Δscore|={sc_diff:.2e} max|Δemb|={em_diff:.2e}"

    def deps_runtime_flag_self_heal():
        """旧版残留 runtimeReady=False 的已安装包：升级后 verify_package 现场重探自愈，无需重下整包。"""
        import json
        from backend import deps
        with tempfile.TemporaryDirectory(prefix='ac2_deps_heal_') as td:
            old = os.environ.get('AC2_DEPS_DIR')
            os.environ['AC2_DEPS_DIR'] = td
            pdir = os.path.join(td, 'yamnet')
            os.makedirs(pdir)
            files = [{'path': 'yamnet.tflite', 'size': 100, 'sha256': ''},
                     {'path': 'libtflite.so', 'size': 100, 'sha256': ''}]
            for f in files:
                open(os.path.join(pdir, f['path']), 'wb').write(b'\0' * 100)
            ip = os.path.join(pdir, 'installed.json')
            meta = {'id': 'yamnet', 'version': '2.0.0', 'installedAt': 1, 'files': files,
                    'runtimeReady': False, 'runtimeNote': 'TfLiteTensorCopyToBuffer 失败：1'}
            with open(ip, 'w', encoding='utf-8') as f:
                json.dump(meta, f)
            orig_probe = deps._post_install_runtime_probe
            calls = []
            deps._post_install_runtime_probe = lambda pid: (calls.append(pid) or (True, '模型与推理运行时自检通过'))
            deps._STATUS_CACHE.clear()
            deps._RUNTIME_REPROBE.clear()
            try:
                v1 = deps.verify_package('yamnet', force=True, do_hash=False)
                assert v1['runtimeReady'] is True and calls == ['yamnet'], (v1.get('runtimeReady'), calls)
                with open(ip, 'r', encoding='utf-8') as f:
                    saved = json.load(f)
                assert saved['runtimeReady'] is True and saved['runtimeNote'] == '模型与推理运行时自检通过', saved
                deps._STATUS_CACHE.clear()
                v2 = deps.verify_package('yamnet', force=True, do_hash=False)
                assert v2['runtimeReady'] is True and calls == ['yamnet'], calls
                # 失败分支：保持异常状态，且冷却期内不反复加载引擎
                with open(ip, 'w', encoding='utf-8') as f:
                    json.dump(meta, f)
                deps._STATUS_CACHE.clear()
                deps._RUNTIME_REPROBE.clear()
                deps._post_install_runtime_probe = lambda pid: (calls.append('fail') or (False, 'still broken'))
                v3 = deps.verify_package('yamnet', force=True, do_hash=False)
                v4 = deps.verify_package('yamnet', force=True, do_hash=False)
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

    check("capi ctypes keeps working when dynamic output tensor bytes change on invoke", capi_dynamic_outputs)
    check("android C-API engine assembles and passes semantic self_test (fake contract lib)", capi_android_semantic_chain)
    check("deps verify_package self-heals stale runtimeReady=False flag without redownload", deps_runtime_flag_self_heal)
    check("yamnet model contract: spectrogram output shape grows after invoke", yamnet_dynamic_contract)
    check("real TFLite C library parity with ai_edge_litert", capi_real_library_parity)

    passed = sum(1 for r in results if r['ok'])
    return {"results": results, "passed": passed, "failed": len(results) - passed}


if __name__ == '__main__':
    rep = run_runtime_capi()
    for r in rep['results']:
        print(('PASS ' if r['ok'] else 'FAIL ') + r['name'] + ' :: ' + r['detail'])
    print(f"runtime: {rep['passed']} passed, {rep['failed']} failed")
    raise SystemExit(0 if rep['failed'] == 0 else 1)