# AIF 起播卡死：埋点结论与回退记录

- 日期：2026-12-07
- 回退基线：0.5.26（sink 代码取自 `56faee8`）
- 当前版本：0.5.45 / versionCode 125（音频链路 = 0.5.26，仅保留只读埋点）

## 1. 现象

AIF（pcm_s24be / 48000 / 2ch / 154.4s）经 `/api/stream` 转 WAV 后交给 AAudio 独占输出，
播放约 5.5 秒后无声，状态永久 `playing=false / playbackState=2 (BUFFERING)`，
`positionMs` 不再前进；随后 `POST /api/playback/resume` 会把后端拖住十几秒。
FLAC 同路径播放正常，说明转码/Range 链路没问题，问题在原生 sink。

## 2. 埋点证据（0.5.39 事件环，0.5.26 语义）

```
configure 48000/2/2
play        MediaCodecAudioRenderer.onStarted / BaseRenderer.start / ExoPlayerImplInternal.startRenderers
pause(2ms后) MediaCodecAudioRenderer.onStopped / BaseRenderer.stop / ExoPlayerImplInternal.ensureStopped
flush(intent=false, 111ms后) MediaCodecAudioRenderer.onPositionReset / BaseRenderer.resetPosition
```

计数器：`evPlay=1 evPause=1 evFlush=1 evBuf=605 evZero=0 evErr=0`，
`framesRead=263040 framesWritten=264000 pendingFrames=0`，
`nativeState=5 (STARTED) nativePaused=true`。

## 3. 根因判断

1. ExoPlayer 起播握手是「start 渲染器 → 立即 stop → positionReset」，之后不再调用
   `AudioSink.play()`，但会继续 `handleBuffer`。
2. 0.5.26 的 `nativePause` 把 `paused=true`；`nativeFlush` 因为 `wasPlaying=false` 不做重启，
   `paused` 一直保持 true。
3. 于是后续 605 次 `handleBuffer` 写入全被当 preroll 丢弃（`evZero=0` 说明连写都没发生，
   直接在 sink 内部 return），`framesWritten` 停在 264000，`hasPendingData()` 恒 false，
   ExoPlayer 判定无数据可播 → 永久 BUFFERING。
4. `nativeWrite` 内部是 `while(total<frames)` 的自旋阻塞写，配合 `synchronized` 的
   `handleBuffer/pause`，在状态被卡在 FLUSHED 时把 sink 与 ExoPlayer 内部锁占死，
   表现为 resume/state 接口超时。

## 4. 已否决的方向（不再尝试）

- 24bit→float 预处理（0.5.25 破音链路）
- AIF 回退 `DefaultAudioSink` 共享混音
- 主机侧 fake AAudio 单测
- 0.5.40~0.5.43 的「AAudio 数据回调 + 环形缓冲」改造：真机上回调在 flush 后停摆，
  `framesRead` 只走到 0.22s 就不动，环形缓冲长期顶满，Media3 空转 38 万次 → 彻底不可用

## 5. 回退内容

`aaudio_sink.cpp` 与 `AaudioAudioSink.java` 的播放逻辑逐字节恢复为 `56faee8`（0.5.26），
唯一的增量是**只读**诊断：

- Java 静态事件环 `sEvents`（≤60 条，`elapsedRealtime%1e8 + 线程名 + 事件 + 调用栈摘要`）
  与计数 `evPlay/evPause/evFlush/evBuf/evZero/evErr/evConfigure`
- native 只读 getter：`nativeState / nativeIsPaused / nativeFramesRead / nativeFramesWritten`
- 全部并入 `describe()`，随 `GET /api/playback/diag` 输出，不参与任何播放决策

## 6. 下一步可选方向（未实施）

- 在 0.5.26 语义下把 `paused` 与「播放意图」解耦：`pause()` 只停硬件，`handleBuffer`
  在 `paused` 时仍写入（preroll），避免丢弃；这是最小改动、风险最低的候选。
- 若确认 flush 后不再需要重启，可在 `nativeFlush` 里忽略 `wasPlaying` 直接 `requestStart`，
  但需要真机验证 FLAC 不哑。
