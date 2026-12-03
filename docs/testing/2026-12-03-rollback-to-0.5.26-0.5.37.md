# 0.5.37：音频链路回退到 0.5.26

日期：2026-12-03

## 原因

0.5.27–0.5.36 连续在自定义 AAudio sink 上改 seek / flush / 起播，结果越改越不可用。用户明确要求：回到 0.5.26，那一版解决了破音，只是没解决 AIF 播放。

## 处理

- 代码整体恢复为 0.5.26（提交 `fcab21f`）的音频链路：
  - `AaudioAudioSink.java`
  - `aaudio_sink.cpp`
  - `AudioCpmBridge.java`
  - `SoftwareEqProcessor.java`
  - `backend/playable.py`
  - `backend/native_bridge.py`
  - `frontend/js/player.js`
  - 构建脚本 / `.gitignore`
- 删除 0.5.36 的主机侧 fake AAudio 测试目录，CI 恢复为 0.5.26 的构建流程（不再跑该测试）。
- 版本号改为 **0.5.37 / 117**，保证能覆盖安装 0.5.36（116），不需要先卸载。
- 历史文档保留，便于追溯，不影响运行。

## 结果

- FLAC / MP3 / WAV 等恢复 0.5.26 的播放与破音表现。
- AIF 播放/seek 仍保持 0.5.26 的状态（未解决），不再带入 0.5.27–0.5.36 的 AAudio 实验性改动。
- 后端/UI 回归：API 60/60、UI 47/47，PASS。

## 版本

- 0.5.37 / 117
- 构建记录见后续提交。

## 构建记录

- 提交：`98a5695`（0.5.37: roll audio stack back to 0.5.26 for usable playback）
- CI：run `47145492679`，success。
- APK：`Audio-CPM-0.5.37-117-dev-rollback-0526.apk`
  - 22,678,677 B
  - SHA256 `389ce80827d80d17bd63eb4257912a31d042a7c7d11e13d201256295a86b287d`
  - CDN `https://aka.doubaocdn.com/s/wGPM5UUpzU`
