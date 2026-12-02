# PCM 容器 HiFi 播放与频谱恢复（0.5.25/105）

## 问题

真机诊断 `/api/playback/diag` 显示：播放 `SB015_20_Realm Of Infinite.aif` 时
ExoPlayer 报 `ERROR_CODE_PARSING_CONTAINER_UNSUPPORTED /
UnrecognizedInputFormatException`，`positionMs=0`、`durationMs=0`、
`sampleRate=0`，频谱 `seq=5` 且全部 bands 为 0；同文件 FFmpeg 波形生成成功。

两个问题同源：

1. Media3 标准 extractor 不含 AIFF，原生 HiFi 把 `.aif` 的 `file://` 直接交给
   ExoPlayer 必然解析失败。网页 `<audio>` 走 `/api/stream` 的纯 Python AIFF
   重封装，所以网页能播、HiFi 不能。
2. 前端 `reportPlaybackError()` 原来无条件置 `window.__ac2HifiBroken = true`，
   一次单文件失败就把整个会话的 HiFi 判死；后续播放全部回退网页 `<audio>`，
   本地 WebView 播放不接管 WebAudio，频谱/声谱因此永久空白。

另外，`AaudioAudioSink.nativeUsable()` 只放行 16bit 与 float，24/32bit PCM
整首回退共享混音；播放报错不触发 `onMediaItemTransition`，频谱停在最后一帧。

## 修复

### 播放地址与显示路径分离

- 新增 `backend/playable.py`：
  - `PASSTHROUGH`：flac/wav/mp3/m4a/aac/ogg/opus 原文件直出；
  - `NEEDS_TRANSCODE`：aif/aiff/ape/wv/dsf/dff；
  - `play_target(path)` 返回 `http://127.0.0.1:8765/api/stream?path=<quote>`，
    队列只构造 URL，播到哪首才转哪首；
  - `resolve(path)` 用 FFmpeg 转 `pcm_s24le` WAV，按 `路径+mtime+size` 缓存到
    `DATA_DIR/play_cache/`，上限 800MB、30 天未访问清理；临时文件用
    `tempfile.mkstemp` 唯一命名，避免网页与原生并发转码互相覆盖。
- `backend/native_bridge.py`：`playback_open` / `playback_queue` 把原路径作为
  显示路径、转码 URL 作为播放地址，分别调用 `playResolved` /
  `setQueueResolved`；无对应方法时回退旧接口。
- `AudioCpmBridge.java`：`MediaItem` 的 URI 用播放地址、`mediaId` 存原路径；
  `state()`、`queueList()`、通知栏优先读 `mediaId`，UI 不泄漏缓存文件名。
- `backend/routers/media_api.py`：`/api/stream` 对 aif/aiff/ape/wv 先
  `playable.resolve`，AIF 失败再回退 `aiff.to_wav`；`FileResponse` 支持 Range。

### 24/32bit 走 HiFi

- 新增 `PcmToFloatProcessor.java`：24/32bit 整型 PCM → float。
- `AaudioAudioSink.java`：
  - `newPipeline()` 在 `SpectrumProcessor` 之后插入转换器；
  - `nativeUsable()` 放行 `PCM_24BIT` / `PCM_32BIT`；
  - `getFormatSupport()` 对 24/32bit 线性 PCM 返回 `FORMAT_HANDLED`，避免
    ExoPlayer 在 renderer 层就以“AudioTrack 不支持”拒绝；
  - 新增 `resetStatus()`。

### 频谱与 HiFi 恢复

- `SpectrumProcessor.resetStatus()`：清数据并把 `configured`、`sampleRate`
  复位，错误后不再显示上一首格式。
- `PlaybackService.onPlayerError`：复位频谱与 AAudio 状态。
- `frontend/js/player.js`：
  - `isSoftPlaybackError()` 把容器/解码/单文件 HTTP 错误归为软错误，只把当前
    路径加入 `__ac2HifiSoftFails`，不判死 HiFi；
  - 硬错误连续 3 次才置 broken，并给 60 秒冷却，到期自动恢复；
  - `open()` 对软失败路径跳过 HiFi，避免重复失败；
  - 报错时调用 `Spectrum.onTrackChange()` 清残留帧，toast 区分“格式不支持”
    与“输出链路失败”。

## 测试

- `python3 -m py_compile backend/playable.py backend/native_bridge.py
  backend/routers/media_api.py` 通过；`node --check frontend/js/player.js`、
  `node --check frontend/js/spectrum.js` 通过；五个改动 Java 文件用
  `javalang` 解析通过。
- AIF 转码：`ffmpeg` 生成 `t16.aif`（pcm_s16be）与 `t24.aif`（pcm_s24be），
  `playable.resolve()` 均输出 264,702 字节 WAV，头 `RIFF....WAVE`，
  `fmt=65534`（WAVE_FORMAT_EXTENSIBLE）、`ch=1`、`rate=44100`、`bits=24`。
- `playable.play_target('/tmp/ac2_play_test/t16.aif')` 返回
  `http://127.0.0.1:8765/api/stream?path=%2Ftmp%2Fac2_play_test%2Ft16.aif`；
  `.flac` 原样返回。
- `TestClient` 请求 `/api/stream?path=/tmp/ac2_play_test/t24.aif`：`200
  audio/wav`、264,702 字节、头 `RIFF`；`Range: bytes=0-99` 返回 `206`、
  100 字节、`content-range: bytes 0-99/264702`；4 线程并发请求全部 `200`
  且长度一致。
- Mock `native_bridge._playback`：`playback_open` 传
  `(原路径, http://127.0.0.1:8765/api/stream?...)`；`playback_queue` 中
  AIF 项转 URL、FLAC 项保持原路径。
- 云端完整回归：`python3 packaging/tests/cloud/run_cloud_suite.py --report
  /tmp/ac2_0525_round1.json`，**API 60/60、UI 47/47、pass=true、
  console errors 0、page errors 0**，耗时 117.76 秒。

## 构建

- CI run `46897295319`，提交 `1fba07e`，`main_package=false`，`.dev` 测试包
  `com.github.olddriverdoge.audiocpm.dev`，版本 0.5.25/105。
- 首次 run `46896401893` 的 Gradle 编译与 `assembleDebug` 均成功，最后一步包名
  校验失败：main 分支被旧策略判为稳定包名，而 CI 预期 `.dev`。已把包名策略改
  为“只有 tag 或显式 `AC2_FORCE_STABLE_PACKAGE=true` 才用稳定包名”，main 的
  普通提交构建统一 `.dev`，未发布正式 Release 前不占用稳定包名。
- 产物 `Audio-CPM-0.5.25-105-dev-pcmhifi.apk`：22,678,969 字节，
  SHA256 `d6c67115f7e1db611aa673e27a1d1842a53d706762491a2cda923244fa2a5441`。
- 仅含 `arm64-v8a`。
- 下载：https://aka.doubaocdn.com/s/W7yGYvpsC5
- GitHub：https://github.com/olddriverdoge/Audio-CPM/releases/download/debug-latest/Audio-CPM-0.5.25-105-debug.apk

