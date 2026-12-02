# AIF seek 仍卡死：AAudio flush 后未等 FLUSHED 就 start（0.5.29/109）

## 现象

0.5.27/0.5.28 上播放 AIF（本地 16bit WAV 缓存）时，拖动进度条后
`playbackState=2`（BUFFERING）、`playing=false`、`positionMs` 停在拖动目标，
`error` 为空。AIF 从头播放正常。

诊断字段：

- `outputMode=aaudio_exclusive`
- `inputEncoding=2`（PCM_16BIT）
- `aaudio.encoding=2`（I16）
- `sampleRate=48000`、`channels=2`、`bitDepth=16`

## 根因

数据源已经排除：`playable.resolve()` 生成的 WAV 头 `data` chunk 大小等于实际
PCM 数据长度（本地 5 秒单声道 44.1k 测试：`data=441000`），`FileDataSource`
的 `length` 也是完整文件长度，`WavExtractor` 的 seek 位置正确。

问题在 `aaudio_sink.cpp` 的 `nativeFlush()`：

1. `AAudioStream_requestFlush()` 是异步的，调用后流先进入 `FLUSHING`，
   真正到 `FLUSHED` 才能 `requestStart()`；
2. 旧代码调用 `requestFlush()` 后立刻 `requestStart()`，部分 ROM 的
   EXCLUSIVE 流会返回 `INVALID_STATE`；
3. `requestStart()` 失败后 `s->playing` 保持 false，后续 `nativeWrite()` 的
   auto-start 继续失败，`AAudioStream_write()` 喂不进去，ExoPlayer 一直停在
   BUFFERING。

0.5.27 把 AIF 从 HTTP 流改成本地缓存，只解决了数据源一侧；`nativeFlush`
的时序问题没有动，所以 seek 仍然卡死。

## 改动

`packaging/android/app/src/main/cpp/aaudio_sink.cpp`：

- `nativeFlush()` 调用 `requestPause()` 后等待 `PAUSED`；
- 调用 `requestFlush()` 后轮询等待 `FLUSHED` / `PAUSED` / `STOPPED`；
- `requestFlush()` 返回错误时，改用 `requestStop()` 清空硬件缓冲，并等待
  `STOPPED`；
- `requestStart()` 失败时，先 `requestStop()` 到稳定状态再重试一次；
- 仍失败则 `setError("AAudio start after flush failed: ...")`，让
  「音频输出」面板能看到真实错误，而不是空的 `error`。

## 测试

- 本地检查 `playable.resolve()` 输出的 WAV 头：`RIFF`、`fmt`、`data`
  大小与 PCM 长度一致。
- 云端完整回归：`python3 packaging/tests/cloud/run_cloud_suite.py --report
  /tmp/ac2_0529_round1.json`。
- CI 构建验证 C++ 编译。
- 真机验收：
  - AIF 从头播放正常；
  - 拖动到中段/接近结尾后能继续播放，`playbackState` 回到 3（READY）；
  - `aaudio.error` 为空；若设备不支持 flush，应走 stop/start 分支后继续播放；
  - 连续多次拖动不累积卡死。

## 构建

- CI run `46925001344`，commit `5f96228`，**success**。
- APK：`Audio-CPM-0.5.29-109-dev-aifseek.apk`，22,680,009 B。
- SHA256：`7d8d5e7a4ae54e2cfd7145316ecf02bd0c5b785a790e0a40d9e1f73351de8a8e`。
- GitHub：`https://github.com/olddriverdoge/Audio-CPM/releases/download/debug-latest/Audio-CPM-0.5.29-109-debug.apk`
- CDN：`https://aka.doubaocdn.com/s/p91q7LPSy3`
