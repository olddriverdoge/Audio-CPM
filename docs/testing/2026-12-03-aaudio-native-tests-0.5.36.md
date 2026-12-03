# 0.5.36：AAudio 主机侧状态机测试与起播修复

日期：2026-12-03

## 背景

0.5.35 修复了 0.5.34 “在 STARTING 上调 requestPause 永久卡 PAUSING”的回归，但真机验收仍然无法正常起播。用户要求先补本地测试用例，不允许继续盲改。

本机没有 Android NDK / 真机，因此新增 **主机侧 fake AAudio 测试**：用 g++ 直接编译真实的 `aaudio_sink.cpp`，用假 AAudio 驱动状态机。不需要 NDK、不需要设备，CI 每次构建前都会跑。

## 测试用例

目录：`packaging/tests/native/`

```sh
packaging/tests/native/run.sh
```

覆盖场景：

1. `open -> play -> start -> write` 正常起播。
2. STARTED 上 flush：`pause -> PAUSED -> flush -> FLUSHED`，下一帧写自动拉起。
3. 回归：STARTING 上 flush，必须原样返回 3，不能把流 pause 成 PAUSING。
4. 已经卡在 PAUSING：`nativeFlush` 只等待并返回 5，由 Java 重开。
5. ROM 不支持 `requestFlush`：停在 PAUSED，下一帧写仍能从 PAUSED 拉起。
6. `playRequested=false` 时 write 返回 0，不吞 PCM；置真后可写。
7. FLUSHING/FLUSHED 过渡：不报负错误，FLUSHED 后自动 start。
8. STARTING 上 `pause()` 不能把流卡成 PAUSING。
9. **play() 后第一帧到来时流还在 STARTING：write 必须等 STARTED 再写，不能返回 0。**

第 9 条是这次测试真正抓到的缺陷：旧 `nativeWrite` 在 STARTING 上直接 `return 0`，而 `handleBuffer` 已经把输入吞进管线并返回 `true`，Media3 认为数据已被接收，整条管线空转。

## 修复内容

### native（`aaudio_sink.cpp`）

- `nativeWrite` 遇到 STARTING 不再立即返回 0：最多等 40ms 到 STARTED，到了就写；等不到才返回 0 让上层重试。
- 其余过渡态（PAUSING/FLUSHING/STOPPING）仍立即返回 0，绝不阻塞播放线程。
- 写仍然是 `timeoutNanos=0` 非阻塞，保留 0.5.33 的“只在 STARTED 写”约束。

### Java（`AaudioAudioSink.java`）

- `handleBuffer` 先尝试把管线里已有的输出写掉；**完全没有进展时返回 `false`**，让 Media3 用同一块 buffer 重试，不再“写 0 也把输入吞掉”。
- `hasPendingData()` 除硬件 pending 外，也统计软件管线里还没写出去的 PCM。旧实现只看 `framesWritten - framesRead`，流没起来时会误报空。
- 写 0 的 watchdog 增加 `STARTING`：连续 800ms 起不来就 `reopenNativeStream()`；PAUSING/FLUSHING 仍是 300ms。
- `reopenNativeStream()` 保留 `playRequested`，第一帧 write 自动拉起新流。

## 验证

- 主机侧：`packaging/tests/native/run.sh`，9 个场景全部 PASS。
- 后端/UI 回归：`python3 packaging/tests/cloud/run_cloud_suite.py --report /tmp/ac2_0536_native.json`，API 60/60、UI 47/47，PASS。
- 真机：待 0.5.36 APK 验收。重点看 `writeCalls / zeroWrites / reopenCount / lastFlushState / nativeState / framesWritten`：
  - 正常起播：`framesWritten` 持续增长，`zeroWrites` 只在启动瞬间少量出现。
  - 仍失败：`reopenCount` 是否增长、`nativeState` 卡在哪个状态、`zeroWrites` 是否等于 `writeCalls`。

## 版本

- 0.5.36 / 116
- 代码提交与 CI 构建号见仓库提交记录。

## 构建记录

- 代码提交：`d3d4763`（0.5.36: host-side AAudio state tests + fix STARTING write stall）
- CI：run `47142499195`，success；`Native AAudio state-machine tests` 步骤已跑通。
- APK：`Audio-CPM-0.5.36-116-dev-native-tests.apk`
  - 22,684,113 B
  - SHA256 `45be94724fdce13caa88ff97e5b7832ea0d871bdcd8891f49f174dbf765f04ea`
  - CDN `https://aka.doubaocdn.com/s/zfTO2NQCe5`
