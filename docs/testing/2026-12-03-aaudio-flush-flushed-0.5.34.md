# 0.5.34 等 flush 真正到 FLUSHED 再返回

日期：2026-12-03
版本：0.5.34 / 114

## 背景

0.5.33 已按 AAudio 状态机重写写/启动/刷新（见 `2026-12-03-aaudio-state-machine-0.5.33.md`），CI run `47119213602` 构建成功。但在交付前复查 `nativeFlush()` 的等待条件时发现一个竞态：

`AAudioStream_requestFlush()` 返回 OK 是异步的。调用后流可能还停在 `PAUSED` 一小段时间，之后才进入 `FLUSHING`。0.5.33 的等待循环把 `PAUSED` 也当成完成条件，可能提前返回；下一帧 `nativeWrite()` 立刻对 `PAUSED` 流 `requestStart()`，与正在进行的 flush 撞成 `INVALID_STATE`，又回到“写入返回 0、BUFFERING”的老路。

AAudio 文档的状态图是：

```
Paused --requestFlush--> Flushing --flush 完成--> Flushed
Flushed --requestStart--> Starting --> Started
```

`Flushed` 才是 flush 完成的稳定态。

## 修复

- `nativeFlush()` 在 `requestFlush()` 返回 OK 后，只等 `FLUSHED` 或 `STOPPED`，不再把 `PAUSED` 当完成。
- 其余保持 0.5.33：非阻塞写（`timeoutNanos=0`）、`playRequested` 意图、只在 `STARTED` 写、flush 后不立即 start、由第一帧 write 自动拉起、暂停/flush 不支持时 `requestStop` 兜底。
- 版本号递增到 0.5.34 / 114（不复用 0.5.33 的构建产物）。

## 验证

- `node --check frontend/js/player.js`：通过。
- 云端回归 `run_cloud_suite.py --report /tmp/ac2_0534_round1.json`：API 60/60、UI 47/47、RESULT PASS。
- CI：run `47120515856`，commit `e22d2e2`，success。
- APK：`Audio-CPM-0.5.34-114-dev-flushed.apk`，22,682,961 B，SHA256 `b15db1f145caca16da8f4964eafcacf76a6ff57c9e7bdf58625339acf450b455`，CDN `https://aka.doubaocdn.com/s/3XFwq47pFk`。
- 真机：重点看
  - 正向/反向拖动后是否在 1 秒内恢复播放；
  - 状态接口 `positionMs` 是否随 `nativeState=4 (STARTED)` 继续增长；
  - 若卡住，记录 `nativeState`、`pendingFrames`、`framesRead`、`framesWritten`、`playRequested`。
