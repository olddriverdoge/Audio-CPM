# 0.5.31 AIF seek：AAudio 原生 flush/write 修复

日期：2026-12-03
版本：0.5.31 / 111

## 真实文件验证（先排除后端/转码）

之前的版本一直只在改 WAV 头和 HTTP 路径，这次直接用完整真实歌曲跑同一条转码链路：

- 下载完整歌曲 `sample.mp3`：182.0 秒，44.1kHz，双声道，7,373,059 B。
- 用 ffmpeg 生成测试 AIF：`real_192s_24bit.aif`，192.75 秒，24bit / 44.1kHz / 双声道，51,002,698 B。
- 调用 `backend/playable.py` 的 `resolve()` 转 16bit WAV：34,001,914 B。
- WAV chunk 实测：
  - `fmt ` 16 B，`audio_format=1`、`channels=2`、`sample_rate=44100`、`byte_rate=176400`、`block_align=4`、`bits=16`
  - `LIST` 242 B
  - `data` 34,001,620 B，数据起点 offset 294
  - `data_size / byte_rate = 192.75294784580498s`，与 AIF 实际时长一致
- 逐样本对齐：把 AIF 整段解码成 s16le，和 WAV 的 `data` 比较：
  - 0s、5.44s、30s、90s、150s 的 PCM 片段在整段 AIF 解码中的偏移全部为 **0**
  - 开头 4000 字节 `head_equal=True`
- 结论：**转码、WAV 头、`dataStartOffset + time*byteRate` 的 seek 映射全部正确，后端不是根因。**

## 根因（AAudio 原生层）

`aaudio_sink.cpp` 的 `nativeFlush()` 在 `wasPlaying` 时如果 `requestStart` 失败，会把 `s->paused` 置为 `true`。而 `nativeWrite()` 开头有：

```cpp
if (s->paused) return bytes;   // 假装写入成功，实际丢弃
```

于是 seek 后会出现：

- ExoPlayer 仍然 `state=3`（READY）、`playing=true`
- 频谱处理器仍收到 PCM，频谱有数据
- 但 AAudio 的 `framesRead` 不增长，`getCurrentPositionUs()` 停在旧位置
- 听感上是“没有跳到目标位置/没有声音”，UI 上是进度条卡住

另外两个同层问题：

1. `nativeWrite()` 在 `AAudioStream_write()` 返回 0 时直接 `continue`，没有重试上限；流处于 STARTING/FLUSHING 时可能无限循环，挂住 ExoPlayer 播放线程。
2. `nativePendingFrames()` 用累计的 `framesWritten - framesRead`；flush 后部分 ROM 只归零一个计数器，差值会变成几十万帧，`hasPendingData()` 长期为 true，渲染器被错误阻塞。

## 修复

- `nativeFlush()`：
  - `requestStart` 失败时保持 `s->paused=false`，让 `nativeWrite()` 的 auto-start 继续重试，不再静默丢弃 PCM。
  - flush 完成后用 `readAfterFlush` 作为 `baseFrames/baseRead`，同时记录 `baseWritten`。
  - `requestStart` 后等待 STARTED/STARTING；`requestFlush` 未到 FLUSHED 时先用 `requestStop` 清空，不在 FLUSHING 状态 start。
  - 只在 STARTED/STARTING 时才 requestPause，避免在 STOPPED/FLUSHED 上白等。
- `nativeWrite()`：
  - auto-start 失败返回 `-3`，让上层看到写失败，而不是静默丢帧。
  - `AAudioStream_write()` 返回 0 时最多重试 3 次，之后返回 `-2`，不再死循环。
- `nativePendingFrames()`：
  - 用 `framesWritten - baseWritten` 和 `framesRead - baseRead` 的差值，clamp 到 `0 ~ sampleRate`（最多 1 秒），避免 flush 后的脏计数器让 `hasPendingData()` 恒 true。
- `AaudioAudioSink.handleDiscontinuity()`：native 激活时清 `startMediaTimeUs`，让 seek 后下一帧重新锚定。
- 保留 0.5.30 的 `sPendingSeekUs`：flush 后到第一帧 PCM 之前，进度先用拖动目标，避免前端 250ms 轮询把滑块拉回旧位置。

## 验证

- 真实 AIF/WAV 逐样本对齐：通过（0/5.44/30/90/150s 偏移 0）。
- `node --check frontend/js/player.js`：通过。
- 云端回归：API 60/60、UI 47/47（`/tmp/ac2_0531_round1.json`）。
- CI：run `46995269568`，commit `4505841`，success。
- APK：22,681,029 B，SHA256 `2c75e741533dbfda3bcf6d1b5572253091d72381e8ad684110a96ddd4294239f`。
- GitHub Release：`https://github.com/olddriverdoge/Audio-CPM/releases/download/debug-latest/Audio-CPM-0.5.31-111-debug.apk`
- CDN：`https://aka.doubaocdn.com/s/DueBLOznix`
- 交付副本：`https://aka.doubaocdn.com/s/kJSo7ZSHRV`
