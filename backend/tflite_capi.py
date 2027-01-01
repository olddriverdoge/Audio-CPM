# -*- coding: utf-8 -*-
"""TFLite C API（tensorflow/lite/c/c_api.h）纯 ctypes 封装。

用途：在 Android 端直接 dlopen 依赖包中的 `libtflite.so`（官方 tensorflow-lite AAR 中的
libtensorflowlite_jni.so，包含完整 TfLite* C API 导出符号，STL 静态链接，只依赖系统库），
不需要把 TFLite Java 库打进 APK，也不需要在 Chaquopy 里装 numpy/torch。

ABI 约定（官方 c_api.h 稳定签名，全部通过指针/整型传递，无按值传结构体）：
  const char* TfLiteVersion(void);
  TfLiteModel* TfLiteModelCreateFromFile(const char* model_path);
  void TfLiteModelDelete(TfLiteModel*);
  TfLiteInterpreterOptions* TfLiteInterpreterOptionsCreate(void);
  void TfLiteInterpreterOptionsSetNumThreads(TfLiteInterpreterOptions*, int);
  void TfLiteInterpreterOptionsDelete(TfLiteInterpreterOptions*);
  TfLiteInterpreter* TfLiteInterpreterCreate(const TfLiteModel*, const TfLiteInterpreterOptions*);
  void TfLiteInterpreterDelete(TfLiteInterpreter*);
  TfLiteStatus TfLiteInterpreterResizeInputTensor(TfLiteInterpreter*, int, const int*, int);
  TfLiteStatus TfLiteInterpreterAllocateTensors(TfLiteInterpreter*);
  TfLiteStatus TfLiteInterpreterInvoke(TfLiteInterpreter*);
  int TfLiteInterpreterGetInputTensorCount(const TfLiteInterpreter*);
  int TfLiteInterpreterGetOutputTensorCount(const TfLiteInterpreter*);
  TfLiteTensor* TfLiteInterpreterGetInputTensor(const TfLiteInterpreter*, int);
  const TfLiteTensor* TfLiteInterpreterGetOutputTensor(const TfLiteInterpreter*, int);
  size_t TfLiteTensorByteSize(const TfLiteTensor*);
  TfLiteStatus TfLiteTensorCopyFromBuffer(TfLiteTensor*, const void*, size_t);
  TfLiteStatus TfLiteTensorCopyToBuffer(const TfLiteTensor*, void*, size_t);
"""
import ctypes
import os
from array import array

_TF_OK = 0


class TFLiteCError(RuntimeError):
    pass


class TFLiteCInterpreter:
    """固定输入长度（[input_len] float32）的 TFLite 模型推理器。

    只持有 C 指针与数组缓冲，使用线程锁由调用方串行化（YAMNet 每帧推理在语义模块加锁）。
    """

    def __init__(self, so_path: str, model_path: str, input_len: int = 15600,
                 num_threads: int = 2, input_shape=None):
        self._lib = None
        self._model = None
        self._opts = None
        self._interp = None
        self._closed = False
        if input_shape is None:
            shape = [int(input_len)]
        else:
            shape = [int(x) for x in input_shape]
        input_len = 1
        for d in shape:
            input_len *= max(0, d)
        self.input_shape = shape
        if not so_path or not os.path.isfile(so_path):
            raise TFLiteCError('TFLite 运行库文件不存在：%s' % so_path)
        if not model_path or not os.path.isfile(model_path):
            raise TFLiteCError('TFLite 模型文件不存在：%s' % model_path)
        try:
            lib = ctypes.CDLL(so_path, mode=os.RTLD_NOW | os.RTLD_LOCAL)
        except OSError:
            lib = ctypes.CDLL(so_path)
        self._lib = lib
        self._bind()

        model_p = lib.TfLiteModelCreateFromFile(os.fsencode(model_path))
        if not model_p:
            raise TFLiteCError('TfLiteModelCreateFromFile 返回空指针')
        self._model = model_p
        opts_p = lib.TfLiteInterpreterOptionsCreate()
        if not opts_p:
            raise TFLiteCError('TfLiteInterpreterOptionsCreate 返回空指针')
        self._opts = opts_p
        lib.TfLiteInterpreterOptionsSetNumThreads(opts_p, int(max(1, num_threads)))
        interp_p = lib.TfLiteInterpreterCreate(model_p, opts_p)
        if not interp_p:
            raise TFLiteCError('TfLiteInterpreterCreate 返回空指针')
        self._interp = interp_p

        # 按模型声明形状 reshape 输入（MusicNN: [1,96,187]；YAMNet 旧契约兼容 [input_len]）
        dims = (ctypes.c_int * len(shape))(*shape)
        st = lib.TfLiteInterpreterResizeInputTensor(interp_p, 0, dims, len(shape))
        if st != _TF_OK:
            # 模型本身固定形状时部分版本对 resize 返回非 0 但无需 resize，下面 Allocate 与 ByteSize 会兜底校验
            pass
        st = lib.TfLiteInterpreterAllocateTensors(interp_p)
        if st != _TF_OK:
            self.close()
            raise TFLiteCError('TfLiteInterpreterAllocateTensors 失败，状态码 %d' % st)
        self._in_ptr = lib.TfLiteInterpreterGetInputTensor(interp_p, 0)
        if not self._in_ptr:
            self.close()
            raise TFLiteCError('获取输入张量指针失败')
        self.input_bytes = int(lib.TfLiteTensorByteSize(self._in_ptr))
        if self.input_bytes != input_len * 4:
            self.close()
            raise TFLiteCError('输入张量字节数异常：期望 %d，实际 %d' % (input_len * 4, self.input_bytes))

        # 输出张量字节数不能在 Allocate 后缓存死：YAMNet 的频谱输出是动态形状张量，
        # Allocate 时 dim0 只是占位下限（1 帧），Invoke 里由频谱算子按实际输入长度重算为
        # 96 帧，tensor->bytes 随之从 256 变成 24576；再拿旧字节数调 TfLiteTensorCopyToBuffer
        # 会因 bytes 不匹配直接返回 kTfLiteError(1)。所以每次 Invoke 后都重新取指针和字节数。
        n_out = int(lib.TfLiteInterpreterGetOutputTensorCount(interp_p))
        self._out_count = max(0, n_out)
        self._out_ptrs = []
        self._out_sizes = []
        for i in range(self._out_count):
            p = lib.TfLiteInterpreterGetOutputTensor(interp_p, i)
            self._out_ptrs.append(p)
            self._out_sizes.append(int(lib.TfLiteTensorByteSize(p)) if p else 0)

        self._in_buf = array('f', [0.0]) * input_len
        self._in_view = (ctypes.c_float * input_len).from_buffer(self._in_buf)
        # 自检跑一次静音帧，确认 invoke 与输出可读
        self.invoke(self._in_buf)

    def _bind(self) -> None:
        lib = self._lib
        c_vp, c_ip, c_sp, c_up, c_sz = (ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t,
                                        ctypes.POINTER(ctypes.c_int), ctypes.c_size_t)
        spec = {
            'TfLiteVersion': (ctypes.c_char_p, []),
            'TfLiteModelCreateFromFile': (c_vp, [ctypes.c_char_p]),
            'TfLiteModelDelete': (None, [c_vp]),
            'TfLiteInterpreterOptionsCreate': (c_vp, []),
            'TfLiteInterpreterOptionsSetNumThreads': (None, [c_vp, c_ip]),
            'TfLiteInterpreterOptionsDelete': (None, [c_vp]),
            'TfLiteInterpreterCreate': (c_vp, [c_vp, c_vp]),
            'TfLiteInterpreterDelete': (None, [c_vp]),
            'TfLiteInterpreterResizeInputTensor': (c_ip, [c_vp, c_ip, c_up, c_ip]),
            'TfLiteInterpreterAllocateTensors': (c_ip, [c_vp]),
            'TfLiteInterpreterInvoke': (c_ip, [c_vp]),
            'TfLiteInterpreterGetInputTensorCount': (c_ip, [c_vp]),
            'TfLiteInterpreterGetOutputTensorCount': (c_ip, [c_vp]),
            'TfLiteInterpreterGetInputTensor': (c_vp, [c_vp, c_ip]),
            'TfLiteInterpreterGetOutputTensor': (c_vp, [c_vp, c_ip]),
            'TfLiteTensorByteSize': (c_sz, [c_vp]),
            'TfLiteTensorCopyFromBuffer': (c_ip, [c_vp, c_vp, c_sz]),
            'TfLiteTensorCopyToBuffer': (c_ip, [c_vp, c_vp, c_sz]),
        }
        for name, (res, args) in spec.items():
            fn = getattr(lib, name, None)
            if fn is None:
                raise TFLiteCError('TFLite 运行库缺少符号 %s' % name)
            fn.restype = res
            fn.argtypes = args
        # 维度查询符号（用于按静态最后一维定位输出，避免动态维影响）；旧版运行库可能没有，按可选绑定
        for name, (res, args) in (('TfLiteTensorNumDims', (c_ip, [c_vp])),
                                  ('TfLiteTensorDim', (c_ip, [c_vp, c_ip]))):
            fn = getattr(lib, name, None)
            if fn is not None:
                fn.restype = res
                fn.argtypes = args

    def output_shapes_floats(self) -> list:
        """各输出最近一次观测到的 float 元素个数（会随动态输出帧数变化）。"""
        return [sz // 4 for sz in self._out_sizes]

    def output_last_dims(self) -> list:
        """各输出张量的最后一维长度（静态特征维，如 521 / 1024；拿不到时为 0）。"""
        dims = []
        nd_fn = getattr(self._lib, 'TfLiteTensorNumDims', None)
        dm_fn = getattr(self._lib, 'TfLiteTensorDim', None)
        for i in range(self._out_count):
            p = self._lib.TfLiteInterpreterGetOutputTensor(self._interp, i)
            last = 0
            if p and nd_fn is not None and dm_fn is not None:
                n = int(nd_fn(p))
                if n >= 1:
                    last = int(dm_fn(p, n - 1))
            dims.append(last)
        return dims

    def invoke(self, floats) -> list:
        """输入长度必须等于初始化 input_len 的 float 序列；返回各输出 float 列表。"""
        if self._closed or not self._interp:
            raise TFLiteCError('TFLite 解释器已关闭')
        n = self.input_bytes // 4
        if len(floats) != n:
            raise TFLiteCError('输入长度不符：期望 %d，收到 %d' % (n, len(floats)))
        if isinstance(floats, array) and floats.typecode == 'f':
            self._in_buf[:] = floats
        else:
            try:
                self._in_buf[:] = array('f', floats)
            except Exception:
                for i in range(n):
                    self._in_buf[i] = floats[i]
        st = self._lib.TfLiteTensorCopyFromBuffer(self._in_ptr, self._in_view, self.input_bytes)
        if st != _TF_OK:
            raise TFLiteCError('TfLiteTensorCopyFromBuffer 失败：%d' % st)
        st = self._lib.TfLiteInterpreterInvoke(self._interp)
        if st != _TF_OK:
            raise TFLiteCError('TfLiteInterpreterInvoke 失败：%d' % st)
        outs = []
        for i in range(self._out_count):
            # Invoke 后重新取指针与字节数：动态输出张量的 dims/bytes/数据缓冲在 Invoke 里才会确定
            p = self._lib.TfLiteInterpreterGetOutputTensor(self._interp, i)
            if not p:
                raise TFLiteCError('获取第 %d 个输出张量指针失败' % i)
            sz = int(self._lib.TfLiteTensorByteSize(p))
            self._out_ptrs[i] = p
            self._out_sizes[i] = sz
            if sz <= 0:
                outs.append([])
                continue
            buf = (ctypes.c_char * sz)()
            st = self._lib.TfLiteTensorCopyToBuffer(p, buf, sz)
            if st != _TF_OK:
                raise TFLiteCError('TfLiteTensorCopyToBuffer 失败：%d（输出 %d，字节数 %d）'
                                   % (st, i, sz))
            arr = array('f')
            raw = buf.raw
            if len(raw) % 4:
                raw = raw[:len(raw) - (len(raw) % 4)]
            arr.frombytes(raw)
            outs.append(arr.tolist())
        return outs

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        lib = self._lib
        if lib is not None:
            try:
                if self._interp:
                    lib.TfLiteInterpreterDelete(self._interp)
            except Exception:
                pass
            try:
                if self._opts:
                    lib.TfLiteInterpreterOptionsDelete(self._opts)
            except Exception:
                pass
            try:
                if self._model:
                    lib.TfLiteModelDelete(self._model)
            except Exception:
                pass
        self._interp = self._opts = self._model = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
