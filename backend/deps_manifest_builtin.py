# -*- coding: utf-8 -*-
"""自动生成的依赖桶内置兜底清单（由 packaging/deps/build_deps.py 生成，勿手改）。

用途：App 首次启动或远端 manifest.json 暂时拉取失败时，仍可按内置的精确资产名、大小与
SHA-256 从 GitHub Release 直链下载并校验依赖包。
"""

BUILTIN_MANIFEST = {'schema': 1, 'updatedAt': 1798521416.0705502, 'releaseTag': 'deps-latest', 'repo': 'olddriverdoge/Audio-CPM', 'assetBase': 'https://github.com/olddriverdoge/Audio-CPM/releases/download/deps-latest/', 'packages': {'yamnet': {'id': 'yamnet', 'name': '音乐语义与音色引擎', 'subtitle': 'YAMNet 1024 维神经音色嵌入 + 521 类标签 + TFLite 推理引擎', 'version': '2.0.0', 'asset': 'deps-yamnet-2.0.0-72b98783ba.zip', 'size': 15585301, 'sha256': '72b98783badf6eb711932f9d15611582ab3045177ec903798ee95b04a0d70f2e', 'category': 'ai', 'usedBy': ['pref', 'analysis', 'pick'], 'usedByLabel': '模型训练、喜好分析、子模型风格挑歌', 'description': '核心音乐理解模型包：包含 YAMNet 1024 维神经音色嵌入与 521 类声音标签模型，以及 Android 端 TFLite C 推理运行库。未安装时模型训练与喜好分析会引导到此补全。', 'license': 'Apache-2.0 (Google YAMNet / TensorFlow Lite)'}, 'ffmpeg': {'id': 'ffmpeg', 'name': 'FFmpeg 多格式解码器', 'subtitle': 'FFmpeg 8.0.1 arm64 多格式解码与音频处理组件', 'version': '8.0.1', 'asset': 'deps-ffmpeg-8.0.1-194a2d88fd.zip', 'size': 1470280, 'sha256': '194a2d88fd7dc16d6a40461f3376fd93936c7d893ca798cf762c2bba086bb84f', 'category': 'codec', 'usedBy': ['pref', 'analysis', 'waveform', 'convert'], 'usedByLabel': '多格式解码、波形图、音频转换、音频特征提取', 'description': '用于 MP3/FLAC/AIFF/APE 等非 WAV 格式的解码、波形绘制与重采样。安装后以后台隔离子进程运行，异常不影响主程序。', 'license': 'FFmpeg (LGPL-2.1+/GPL per upstream build)'}}}
