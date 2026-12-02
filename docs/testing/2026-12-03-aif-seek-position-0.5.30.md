# 0.5.30 AIF seek 位置基准修复

日期：2026-12-03
版本：0.5.30 / 110

## 现象

0.5.29 修复 `nativeFlush` 时序后，真机 AIF seek 仍表现为：

- `playbackState=3`（`Player.STATE_READY`）
- `playing=true`
- `positionMs=5440 / durationMs=192778`
- `outputMode=aaudio_exclusive`
- `inputEncoding=2`、`aaudio.encoding=2`
- `error=""`
- 频谱有数据（`enabled=true`、`configured=true`、bands 非 0）

`state=3` + `playing=true` + 频谱有数据说明 AAudio 独占链路已经出音，问题不在“AAudio 播放失败”。

## 根因

`AaudioAudioSink.flush()` 在 seek 后把 `startMediaTimeUs` 置为 `C.TIME_UNSET`，但第一帧 PCM 还没到。此时 `getCurrentPositionUs()` 返回 `CURRENT_POSITION_NOT_SET`，ExoPlayer 会继续用 seek 前的旧位置（5.4s）。前端 `startHifiPoll()` 每 250ms 轮询一次，`commitSeek()` 又只停 500ms 就重启轮询，旧位置在 seek 完成前把进度条拉回去，看起来像“seek 卡住”。

## 修复

### 原生位置基准

- `AaudioAudioSink` 增加静态 `sPendingSeekUs`。
- `AudioCpmBridge.seek(ms)` 在主线程外调用 `AaudioAudioSink.setPendingSeekMs(ms)`。
- `getCurrentPositionUs()`：当 `sPendingSeekUs != TIME_UNSET` 且 `startMediaTimeUs == TIME_UNSET` 时，返回 `sPendingSeekUs + nativePositionUs`，不再返回 `CURRENT_POSITION_NOT_SET`。
- `handleBuffer()` 第一帧设置 `startMediaTimeUs` 后清除 `sPendingSeekUs`。
- `configure()` / `reset()` 清 `sPendingSeekUs`；`flush()` 保留它，保证 seek 触发 flush 后仍以拖动目标为临时基准。

### 前端进度条联动

- `player.js` 增加 `seekHoldUntil` / `seekHoldTarget`。
- `commitSeek()` 和 `seekRatio()` 在发起 seek 时设置 2.5 秒 hold。
- `startHifiPoll()` 轮询时，如果原生位置离目标仍超过 1.2 秒且 hold 未超时，保持拖动目标显示；位置接近或超时后再交回原生位置。
- 只影响显示，不改变音频 seek 目标。

### 撤销强制共享混音

0.5.30 工作区里曾加入 `AaudioAudioSink.sForceShared` / `setForceShared()` / `isPcmContainer()`，让 AIF 等 PCM 容器强制走 `DefaultAudioSink` 共享混音。该方向已被用户明确否决（“aif这类pcm走回共享混音不能接受”），本次全部撤销，AIF/APE/WV/DSD 继续走 AAudio 独占。

## 验证

- `node --check frontend/js/player.js` 通过。
- 云端回归：API 60/60、UI 47/47，`RESULT: PASS`（`/tmp/ac2_0530_round1.json`）。
- CI：run `46932874957`，commit `089ba9f`，success。
- APK：22,680,673 B，SHA256 `88c14617f5cf010a8eefe1c0f1229b6055e325b1462478b0d44b242a112d5b25`。
- GitHub Release：`https://github.com/olddriverdoge/Audio-CPM/releases/download/debug-latest/Audio-CPM-0.5.30-110-debug.apk`
- CDN：`https://aka.doubaocdn.com/s/SCvyDhgvgd`
- 交付副本：`https://aka.doubaocdn.com/s/SJQWeV2X4r`
