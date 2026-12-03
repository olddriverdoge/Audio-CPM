# 0.5.33 按 AAudio 状态机重写写/启动/刷新

日期：2026-12-03
版本：0.5.33 / 113

## 用户反馈

0.5.32 安装后拖动进度条，几秒后卡住，向前向后都一样。状态接口显示：

- `positionMs` 停在拖动目标（113000），不再增长；
- `playbackState=2`（BUFFERING），`playing=false`；
- `aaudio.active=true`、`exclusive=true`。

这说明播放线程在 sink 里没有返回，不是位置算法问题。

## 对照 AAudio 文档发现的错误用法

官方文档与 `AAudio.h` 明确：

1. **数据只在 `STARTED` 状态流动**。在 `FLUSHED/PAUSED/FLUSHING` 上做阻塞写，会等满 timeout 后返回 0。
2. `AAudioStream_requestFlush()` **只能在 `PAUSING/PAUSED` 调用**；从 `STOPPED/FLUSHED` 调无效。
3. `requestStart()` 是异步的；不能因为调用返回 OK 就认为已经 `STARTED`。
4. flush **不会重置帧计数**，计数可能前进。
5. 启动前预填缓冲只能用 `timeoutNanos=0` 的非阻塞写。

旧代码的问题：

- `nativeWrite()` 用 **2 秒阻塞写**。seek 后流若还在 `FLUSHED/FLUSHING`，一次写等 2 秒，0 返回后重试 4 次，正好把播放线程挂住约 8 秒；之后抛可恢复写错误，ExoPlayer 再重试，表现就是永久 BUFFERING。
- `nativeStart()` 只要 `requestStart()` 返回 OK 就把 `playing=true`，即使流实际还在 `FLUSHED/PAUSED`；`nativeWrite()` 看到 `playing=true` 不再 auto-start，于是永远写不进去。
- `nativeFlush()` 从 `STOPPED/FLUSHED` 也调 `requestFlush`，失败后 `requestStop`，再在错误状态 `requestStart`。
- `nativeWrite()` 在 `paused` 时直接 `return bytes`，把 PCM 静默丢掉，ExoPlayer 以为写成功，不再补发。

## 修复

- `nativeWrite()` 改为 **timeout=0 非阻塞写**；写不进去返回 0，让 ExoPlayer 保留 buffer 下次重试。不再有 2 秒/8 秒阻塞。
- `playRequested` 表示“想播”，`play()` 置真、`pause()` 置假；`flush()` 不改。只有 `AAudioStream_getState()` 真正到 `STARTING/STARTED` 才算流已启动；没起来就返回 0，下次 write 再拉。
- `nativeStart()` 只从 `OPEN/PAUSED/FLUSHED/STOPPED` 启动；`STARTING/PAUSING/FLUSHING/STOPPING` 先等过渡结束；不再把 `PAUSED/STOPPED` 当成功。
- `nativeFlush()`：先从 `STARTED/STARTING` pause 到 `PAUSED`，再 `requestFlush`；flush 完成后**不在这里 start**，由下一帧 write 按 `playRequested` 拉起；`start` 没落定或 flush 不支持时，用 `requestStop` 兜底丢弃硬件缓冲（STOPPED 仍是合法 start 状态），不再把旧音频留在队列里。
- `nativeWrite()` 在 `FLUSHING/PAUSING/STOPPING/STARTING` 直接返回 0，不阻塞、不报错；只有 `STARTED` 才真正写。
- `paused` 时返回 0 而不是假装写成功，避免 PCM 被吞。
- `hasPendingData()` 加锁；pending 按 `framesWritten-framesRead` 并以实际 buffer capacity 截断；framesRead 被 ROM 归零时重新锚定。
- `playToEndOfStream()` 在收尾处做 500ms 有界重试；`isEnded()` 要求最后一块 PCM 已被硬件消费。
- `configure()` 复用同格式 AAudio 流时也先 `nativeFlush`，避免旧位置的硬件缓冲残留。
- `nativeFlush` 增加耗时日志（`flush done Xms state=N`），`nativeWrite` 自动启动时打印 `auto-start from state=N`，方便真机 logcat 定位。
- 状态接口新增诊断：`nativeState`、`pendingFrames`、`framesRead`、`framesWritten`、`playRequested`，下次复现可以直接看出流停在哪个状态。

## 为什么 seek 后必须由第一帧 write 拉起

Media3 1.5.1 的 `MediaCodecAudioRenderer.onPositionReset()` 只调用 `audioSink.flush()`，**不会**再调用 `audioSink.play()`；`play()` 只在 `onStarted()` 里调用。`DefaultAudioSink` 的做法是 flush 时保留 `playing` 标志，第一帧 `handleBuffer` 重新建 AudioTrack 后按 `playing` 调 `play()`。

本实现对应为：`playRequested` 在 `flush()` 中保持不变；`nativeFlush` 把流留在 `FLUSHED`；第一帧 `handleBuffer` 的 `nativeWrite` 看到 `playRequested=true` 就从 `FLUSHED` 自动 `requestStart`。

## 预期

- seek 后不再出现 8 秒级写入阻塞，播放线程不会被挂住。
- 反向 seek 的位置仍以拖动目标为临时基准，第一帧 PCM 到达后从新基准累计。
- 若某个 ROM 的 flush 不完成，写入保持 0 返回（不卡 UI），状态接口会显示 `nativeState=7/8`，可据此决定是否加重开兜底。

## 验证

- `node --check frontend/js/player.js`：通过。
- 云端回归 `run_cloud_suite.py --report /tmp/ac2_0533_round1.json`：API 60/60、UI 47/47、RESULT PASS。
- CI：run `47119213602`，commit `1c85d26`，success。
- APK：`Audio-CPM-0.5.33-113-dev-aaudio-sm.apk`，22,682,757 B，SHA256 `06edcb48ac15aabf43ba462d1fe4781083a67c54cad92962c9f95164c98fc3c3`，CDN `https://aka.doubaocdn.com/s/Rh4JnJG4I8`。
- 真机验收：待用户反馈；若仍卡，状态接口的 `nativeState`（7=FLUSHING、8=FLUSHED、4=STARTED、6=PAUSED）可直接定位。
