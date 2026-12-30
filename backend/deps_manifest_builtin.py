# -*- coding: utf-8 -*-
"""自动生成的依赖桶内置兜底清单（由 packaging/deps/build_deps.py 生成，勿手改）。

用途：App 首次启动或远端 manifest.json 暂时拉取失败时，仍可按内置的精确资产名、大小与
SHA-256 从 GitHub Release 直链下载并校验依赖包。
"""

BUILTIN_MANIFEST = {'schema': 1, 'updatedAt': 1798615516.0212622, 'releaseTag': 'deps-latest', 'repo': 'olddriverdoge/Audio-CPM', 'assetBase': 'https://github.com/olddriverdoge/Audio-CPM/releases/download/deps-latest/', 'packages': {'musicnn': {'id': 'musicnn', 'name': '音乐语义与音色引擎', 'subtitle': 'MusicNN 双词表（MTT+MSD）100 类音乐标签 + 32 维乐器/人声/风格/情绪概念 + TFLite 推理引擎', 'version': '1.0.0', 'asset': 'deps-musicnn-1.0.0-8b8190f89c.zip', 'size': 7304575, 'sha256': '8b8190f89caf92f8740b7de4167d550404618b635a0e5581120b4400af427359', 'category': 'ai', 'usedBy': ['pref', 'analysis', 'pick'], 'usedByLabel': '模型训练、喜好分析、风格子模型挑歌', 'description': '音乐专用本地识别模型包：MTT/MSD 双词表 MusicNN 输出乐器、人声、流派、情绪和 753 维音色表征，语义主导品味模型与风格模型；含 Android TFLite C 推理运行库。', 'license': 'MusicNN (Apache-2.0 PyTorch conversion; MTT/MSD datasets) + TensorFlow Lite (Apache-2.0)'}, 'ffmpeg': {'id': 'ffmpeg', 'name': 'FFmpeg 多格式解码器', 'subtitle': 'FFmpeg 8.0.1 arm64 多格式解码与音频处理组件', 'version': '8.0.1', 'asset': 'deps-ffmpeg-8.0.1-5fbdcf6ef5.zip', 'size': 1470280, 'sha256': '5fbdcf6ef5144492c48078f1bfcc65260111e1bc3aad04f69397af5096be2a8b', 'category': 'codec', 'usedBy': ['pref', 'analysis', 'waveform', 'convert'], 'usedByLabel': '多格式解码、波形图、音频转换、音频特征提取', 'description': '用于 MP3/FLAC/AIFF/APE 等非 WAV 格式的解码、波形绘制与重采样。安装后以后台隔离子进程运行，异常不影响主程序。', 'license': 'FFmpeg (LGPL-2.1+/GPL per upstream build)'}}}
