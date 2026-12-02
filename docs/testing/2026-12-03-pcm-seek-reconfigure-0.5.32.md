# 0.5.32 PCM seek 不再重开 AAudio 流

日期：2026-12-03
版本：0.5.32 / 112

## 现象

0.5.31 修复 `nativeFlush` 的 `paused` 静默丢帧后，播放稳定性好了一点，但：

- 往回去 seek（从后面拖回更早位置）仍会位置不对/回退。
- AIF 这类转 WAV 的 PCM，seek 响应明显比 FLAC 等常见格式慢。
- seek 后频谱、声谱恢复很慢。

## 根因

PCM(WAV) 走 `WavExtractor` + `MediaCodec`，seek 后比 FLAC 更容易重新触发 `MediaCodecAudioRenderer` 的 `AudioSink.configure()`。而 `AaudioAudioSink.configure()` 原来的逻辑是：

- 无条件 `nativeClose(nativeHandle)`；
- 再 `nativeOpen()` 一条新的 AAudio EXCLUSIVE 流；
- 开头把 `sPendingSeekUs = C.TIME_UNSET` 清掉。

结果是：

1. 每次 PCM seek 多一次 `nativeClose/nativeOpen`，独占流重开通常 100~500ms；这段时间频谱/声谱管线也停住，所以 PCM 比 FLAC 慢很多。
2. `configure()` 清掉 `sPendingSeekUs`，反向 seek 时 `getCurrentPositionUs()` 失去临时目标，ExoPlayer 用回旧位置。
3. 之前 pending 分支返回 `sPendingSeekUs + nativePositionUs`；如果 configure 复用了流、`framesRead` 还停在旧位置，会算成“拖动目标 + 旧位置”（例如 30s + 90s）。

## 修复

- `AaudioAudioSink.configure()`：
  - 输出格式（采样率/声道/编码）与当前 native 流一致时，直接复用现有 AAudio 流，只 `pipeline.flush()` + `nativeResetPosition()`，不再 `nativeClose/nativeOpen`。
  - 不再在 configure 开头清 `sPendingSeekUs`；seek 触发的 reconfigure 保留目标。
  - 只有格式变化、nativeUsable 失败、变速/变调时才关闭旧流并走 fallback/open。
- `AaudioAudioSink.getCurrentPositionUs()`：pending 分支只返回 `sPendingSeekUs`，不再叠加旧 `framesRead`。
- 新增 native `nativeResetPosition()`：把当前 `framesRead/framesWritten` 设为新 0 点；在 configure 复用流和第一帧 PCM 到达时调用。
- `AudioCpmBridge.playResolved()` / `setQueueResolved()`：切歌/新起播时显式 `clearPendingSeek()`；带 `startMs` 起播时设置 pending。
- `AaudioAudioSink.handleDiscontinuity()` 继续清 `startMediaTimeUs`，下一帧重新锚定。

## 预期

- PCM seek 不再重开 AAudio 独占流，响应接近 FLAC。
- 反向 seek 的位置以拖动目标为临时基准，第一帧 PCM 到达后从 0 点重新累计。
- 频谱/声谱不再等待独占流重开，只受 `pipeline.flush()` 的 2048 样本窗口影响（约 46ms）。

## 验证

- 真实 AIF/WAV 逐样本对齐（0/5.44/30/90/150s 偏移 0）：沿用 0.5.31 的真实文件测试。
- `node --check frontend/js/player.js`：通过。
- 云端回归 `run_cloud_suite.py`：API 60/60、UI 47/47、RESULT PASS（`/tmp/ac2_0532_round1.json`）。
- CI：run `46996902271`，commit `8676d59`，success。
- APK：`Audio-CPM-0.5.32-112-dev-pcm-seek.apk`，22,681,081 B，SHA256 `9ed27361c932751ec5bd48c26efc4dc92502b6311703b4046d192d5947162870`。
- 下载：`https://aka.doubaocdn.com/s/HC0Sd11jrH`
