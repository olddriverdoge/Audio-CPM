# AIF 拖动进度条卡死：播放地址改回本地转码缓存（0.5.27/107）

## 现象

0.5.26 播放正常、FLAC 可正常拖动，但 AIF 一拖进度条就停止，诊断停在
`playbackState=2`（BUFFERING）、`positionMs=103711/192778`，`error` 为空。
AIF 从头播放正常。

## 根因

FLAC 与 AIF 走的是两条不同链路：

- FLAC 24bit 在 0.5.26 回滚后走 `DefaultAudioSink` 共享混音，播放地址是本地
  文件 `file://`，`FileDataSource.length` 是完整文件长度，seek 正常。
- AIF 16bit 走 AAudio 独占，播放地址是 `http://127.0.0.1:8765/api/stream`。
  HTTP 206 的 `Content-Length` 是“当前 Range 段长度”，ExoPlayer 把它当成
  整个文件长度；`WavExtractor` 的 `dataSize` 与 `dataStartOffset` 随之算错，
  拖动后请求的 Range 位置对不上，播放器一直停在 BUFFERING。

## 改动

1. `playable.play_target()` 对 AIF/APE/WV/DSD 不再返回 `/api/stream` URL，
   改为先 `resolve()` 转成 16bit WAV 缓存，返回 **本地缓存文件路径**。
   ExoPlayer 用 `FileDataSource` 打开，`length` 是完整文件长度，WAV 的
   `dataSize`/seek 位置正确。
2. `native_bridge.playback_queue()` 只转码 `startIndex` 当前曲目，队列其他项
   保留原路径。避免几十首 AIF 同步转码让起播等十几秒；真正点播某一首时会
   重新走 `playback_open` 转码。
3. `/api/stream` 继续保留给网页 `<audio>` 与外部浏览器播放；网页播放器自己
   处理 Range，不受 ExoPlayer 的 `Content-Length` 语义影响。

## 测试

- `python3 -m py_compile backend/playable.py backend/native_bridge.py` 通过。
- Mock `native_bridge._playback`：
  - `playback_open('/tmp/ac2_play_test/t16.aif')` →
    `play_resolved(原路径, /tmp/ac2_play_test/data5/play_cache/<hash>.wav)`
  - `playback_queue([aif, flac], 0)` → 当前 AIF 为本地缓存 WAV，FLAC 原路径
  - `playback_queue([aif, flac], 1)` → AIF 保留原路径，FLAC 原路径
- 云端完整回归：`python3 packaging/tests/cloud/run_cloud_suite.py --report
  /tmp/ac2_0527_round1.json`，**API 60/60、UI 47/47、pass=true、
  console errors 0、page errors 0**，耗时 116.48 秒。

## 构建

- CI run `46903497171`，commit `dd300a1`，**success**。
- APK：`Audio-CPM-0.5.27-107-dev-aif-local.apk`，22,678,525 B。
- SHA256：`2a647c7101e8c7d5fa5ad08d6a329767c14735973e5db47cb42b71a294de33cd`。
- GitHub：`https://github.com/olddriverdoge/Audio-CPM/releases/download/debug-latest/Audio-CPM-0.5.27-107-debug.apk`
- CDN：`https://aka.doubaocdn.com/s/q7Imf05BkZ`。
