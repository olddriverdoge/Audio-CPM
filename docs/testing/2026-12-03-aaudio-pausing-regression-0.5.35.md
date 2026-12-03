# 0.5.35 修复 0.5.34 的 PAUSING 卡死回归

日期：2026-12-03
版本：0.5.35 / 115

## 用户反馈

0.5.34 安装后，连正常 FLAC 都不出声。状态接口：

- `playing=true`、`playbackState=3`，`positionMs=80928` 不动；
- `nativeState=5`（**PAUSING**）；
- `framesRead=0`、`framesWritten=0`、`pendingFrames=0`、`playRequested=true`；
- `aaudio.active=true`、`exclusive=true`。

流被永久卡在 `PAUSING`，`nativeWrite()` 看到 PAUSING 就一直返回 0，所以一帧都没写进去。

## 根因

0.5.34 为了让 flush 等到真正完成，把 `nativeFlush()` 的 pause 条件从 `STARTED` 放宽成了 `STARTED || STARTING`：

```cpp
if (st == STARTED || st == STARTING) {
    AAudioStream_requestPause(...);
}
```

AAudio 状态图里 `requestPause()` 只从 `STARTED` 发出。这个 ROM 在 `STARTING` 上接受 pause 后，流永久停在 `PAUSING`，既不回 `PAUSED` 也不回 `STARTED`；随后对 PAUSING 流 `requestFlush()` / `requestStop()` 都无效，就把整条流锁死了。

0.5.33 没有这个问题，因为它的条件只有 `if (st == STARTED)`。

## 修复

1. **pause 只从 STARTED 发出**。`nativeFlush()` 如果进来是 `STARTING`，先等 300ms 落定；仍是 `STARTING` 就直接返回，不做 pause/flush——此时还没有旧音频需要丢。
2. 进来已经是 `PAUSING` 时，只等它到 `PAUSED`（最多 500ms），**不在 PAUSING 上再调 `requestFlush/requestStop`**。
3. 只有到 `PAUSED` 才 `requestFlush()`，并等 `FLUSHED/STOPPED`。
4. `nativeFlush()` 改为返回最终状态。Java 侧 `flush()` 收到 **5（PAUSING）或 7（FLUSHING）** 就关流重开（沿用原输出参数，仍优先 AAudio 独占），保证下一次写入一定能 start；只有独占重开失败才回退共享混音。
5. 版本号递增到 0.5.35 / 115。

## 验证

- `node --check frontend/js/player.js`：通过。
- 云端回归 `run_cloud_suite.py --report /tmp/ac2_0535_round1.json`：API 60/60、UI 47/47、RESULT PASS。
- CI：run `47139582036`，commit `1d9f452`，success。
- APK：`Audio-CPM-0.5.35-115-dev-pausing.apk`，22,683,873 B，SHA256 `b463bebfc20ce7bea0be9f4a8a97c2bd3bfdc86649868151ae4277a9c972b33a`，CDN `https://aka.doubaocdn.com/s/wgSDcuz04n`。
- 真机：
  - FLAC 正常起播，`nativeState` 应为 4，`framesRead` 持续增长；
  - AIF 正反向拖动后能恢复，且 `outputMode` 仍是 `aaudio_exclusive`；
  - 若再卡，记录 `nativeState` 与 `framesRead/framesWritten`。
