# 回滚 24/32bit 转 float，PCM 容器统一 16bit（0.5.26/106）

## 0.5.25 的真机回归

- FLAC（24bit/48k）整首破音噪声；诊断显示 `outputMode=aaudio_exclusive`、
  `aaudio.encoding=4`（FLOAT）、`inputEncoding=21`（PCM_24BIT），即走了新增的
  `PcmToFloatProcessor`。
- AIF 快进到中间进度后播放几秒即停住，`playbackState=2`（BUFFERING），
  `positionMs` 停在 79859/154421，播放器不再前进。AIF 同样是 24bit WAV +
  `PcmToFloatProcessor` 链路。

## 回滚内容

1. 删除 `PcmToFloatProcessor.java`，`AaudioAudioSink.newPipeline()` 恢复只装
   `SpectrumProcessor` + `SoftwareEqProcessor`，不再插入转换器。
2. `AaudioAudioSink.nativeUsable()` 恢复只接受 `PCM_16BIT` 与 `PCM_FLOAT`；
   24/32bit 重新交给 `DefaultAudioSink` 共享混音（0.5.24 行为）。
3. `supportsFormat()` / `getFormatSupport()` 恢复直接使用 `DefaultAudioSink`
   的结果，不再在 renderer 层放行 24/32bit。
4. `playable.resolve()` 转码目标从 `pcm_s24le` 改为 `pcm_s16le`，缓存 key
   加入 `s16`，避免复用 0.5.25 的 24bit 缓存。AIF/APE/WV/DSD 转出的 WAV 统一
   16bit，直接进入 AAudio 的 I16 独占链路，不再经过整型转 float。

保留 0.5.25 中与本次故障无关的部分：AIF/APE/WV/DSD 经 `/api/stream` 转 WAV、
`mediaId` 保留原路径、Range 支持、前端软/硬错误分级、频谱与 AAudio 状态复位。

## 测试

- `python3 -m py_compile` 通过；`AaudioAudioSink.java` 用 `javalang` 解析通过。
- `playable.resolve('/tmp/ac2_play_test/t24.aif')` 输出 16bit WAV：
  `ch=1 rate=44100 width=2 frames=88200`，耗时 36ms。
- 154 秒 48k 双声道 24bit AIF（44,352,054 字节）转 16bit WAV
  29,568,078 字节，耗时 139ms。
- `/api/stream` 对长 AIF 的 Range：
  - `bytes=0-` → 206，`content-range: bytes 0-29568077/29568078`
  - `bytes=10000000-` → 206，长度 19,568,078
  - `bytes=25000000-` → 206，长度 4,568,078
  - `bytes=29500000-` → 206，长度 68,078
  - `HEAD` → 200，`content-length: 29568078`，`accept-ranges: bytes`
- 云端完整回归：`python3 packaging/tests/cloud/run_cloud_suite.py --report
  /tmp/ac2_0526_round1.json`，**API 60/60、UI 47/47、pass=true、
  console errors 0、page errors 0**，耗时 116.89 秒。

## 构建

- CI run `46900370403`，提交 `56faee8`，`main_package=false`，`.dev` 测试包
  `com.github.olddriverdoge.audiocpm.dev`，版本 0.5.26/106。
- 产物 `Audio-CPM-0.5.26-106-dev-rollback.apk`：22,678,413 字节，
  SHA256 `8fe3292b49a28ea11b0e9f89bb57660678be21c0fda7cc5697aec9a448626824`。
- 仅含 `arm64-v8a`。
- 下载：https://aka.doubaocdn.com/s/HVm6IZCWVF
- GitHub：https://github.com/olddriverdoge/Audio-CPM/releases/download/debug-latest/Audio-CPM-0.5.26-106-debug.apk
