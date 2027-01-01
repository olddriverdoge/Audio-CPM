"""封面 → 动态场景（scene.json v1.1）

只产出数据，不碰渲染。规则式决策：统计特征 → 场景标签 → recipe 槽位 → 具体层。
不依赖任何神经网络，纯 ffmpeg + 标准库，可在 Chaquopy 下运行。

用法：
    from backend.scene_gen import build_scene
    scene = build_scene("/path/cover.jpg")   # 失败返回 None
"""

import json
import os
import subprocess
from typing import Dict, List, Optional

SCENE_VER = "1.8"
FFMPEG = os.environ.get("AC_FFMPEG", "ffmpeg")
ENV = None
_BUILD = None          # 由 coverfx 注入：参数列表 → 可执行 argv（Android 需 libffmpegbin.so / linker64）
LAST_ERROR = ''


def set_runner(builder=None, env=None):
    """注入 ffmpeg 路径解析（Android 下 ffbin.cmd），否则退回 PATH 里的 ffmpeg。"""
    global _BUILD, ENV
    _BUILD = builder
    ENV = env


def _argv(args):
    if _BUILD:
        try:
            return list(_BUILD(*args))
        except Exception:
            pass
    return [FFMPEG] + list(args)

# ---------------------------------------------------------------- recipes
# 槽位：role=前景/环境/氛围，element 引用元素库，档位 low/mid/high
RECIPES = {
    # 森林/草木：叶片为主角，萤火与浮尘做氛围，花粉/蒲公英做轻盈层
    "forest": [
        {"role": "foreground", "element": "leaf", "count": "mid", "motion": "fall",
         "region": [0.0, 0.02, 0.62, 1.04], "color": [0.90, 0.82, 0.32], "audio": "mid",
         "size_mul": 1.25},
        {"role": "ambient", "element": "firefly", "count": "low", "motion": "wander",
         "region": [0.02, 0.22, 0.72, 0.86], "color": [1.0, 0.86, 0.45], "audio": "high"},
        {"role": "atmosphere", "element": "pollen", "count": "mid", "motion": "rise",
         "region": [0.05, 0.28, 0.92, 0.95], "color": [1.0, 0.97, 0.86], "audio": "high",
         "size_mul": 0.9},
    ],
    # 水面：气泡、水沫、涟漪，加蜻蜓/鱼跃意象的低空飞行
    "water": [
        {"role": "foreground", "element": "bubble", "count": "mid", "motion": "rise",
         "region": [0.05, 0.35, 0.95, 1.02], "color": [0.88, 0.96, 1.0], "audio": "mid"},
        {"role": "ambient", "element": "foam", "count": "low", "motion": "drift",
         "region": [0.0, 0.62, 1.0, 1.0], "color": [0.92, 0.97, 1.0], "audio": "high",
         "size_mul": 0.9},
        {"role": "atmosphere", "element": "mist", "count": "low", "motion": "drift",
         "region": [0.0, 0.30, 1.0, 0.85], "color": [0.94, 0.98, 1.0], "audio": "low",
         "size_mul": 1.4},
    ],
    # 天空：鸟/蒲公英/花瓣，暖光下的尘
    "sky": [
        {"role": "foreground", "element": "bird", "count": "low", "motion": "fly",
         "region": [0.08, 0.12, 0.92, 0.55], "color": [0.20, 0.18, 0.16], "audio": "mid",
         "size_mul": 0.9},
        {"role": "ambient", "element": "dandelion", "count": "mid", "motion": "rise",
         "region": [0.0, 0.25, 1.0, 0.95], "color": [0.98, 0.98, 0.94], "audio": "high",
         "size_mul": 0.85},
        {"role": "atmosphere", "element": "dust", "count": "mid", "motion": "drift",
         "region": [0.0, 0.10, 1.0, 0.95], "color": [1.0, 0.98, 0.92], "audio": "high",
         "size_mul": 0.8},
    ],
    # 夜：星点、飞蛾、余烬，薄雾打底
    "night": [
        {"role": "foreground", "element": "star", "count": "mid", "motion": "wander",
         "region": [0.0, 0.05, 1.0, 0.70], "color": [0.92, 0.96, 1.0], "audio": "high",
         "size_mul": 0.7},
        {"role": "ambient", "element": "moth", "count": "low", "motion": "wander",
         "region": [0.05, 0.30, 0.95, 0.92], "color": [0.96, 0.90, 0.78], "audio": "mid"},
        {"role": "atmosphere", "element": "mist", "count": "low", "motion": "drift",
         "region": [0.0, 0.45, 1.0, 1.0], "color": [0.74, 0.84, 1.0], "audio": "low",
         "size_mul": 1.5},
    ],
    # 火/暖：余烬上升、烟、火星
    "fire": [
        {"role": "foreground", "element": "ember", "count": "mid", "motion": "rise",
         "region": [0.10, 0.35, 0.90, 1.02], "color": [1.0, 0.72, 0.36], "audio": "onset"},
        {"role": "ambient", "element": "spark", "count": "low", "motion": "rise",
         "region": [0.15, 0.45, 0.85, 1.0], "color": [1.0, 0.90, 0.62], "audio": "onset",
         "size_mul": 0.8},
        {"role": "atmosphere", "element": "smoke", "count": "low", "motion": "rise",
         "region": [0.05, 0.20, 0.95, 0.95], "color": [0.86, 0.84, 0.82], "audio": "low",
         "size_mul": 1.3},
    ],
    # 花/绽放（深底特写 + 暖金散景）：花瓣下落 + 金火星 + 浮尘，粉与金对撞
    "bloom": [
        {"role": "foreground", "element": "petal", "count": "low", "motion": "fall",
         "region": [0.0, -0.04, 1.0, 1.0], "color": [1.0, 0.80, 0.86], "audio": "mid",
         "size_mul": 1.1},
        {"role": "ambient", "element": "spark", "count": "mid", "motion": "rise",
         "region": [0.04, 0.30, 0.96, 1.0], "color": [1.0, 0.84, 0.44], "audio": "onset",
         "size_mul": 0.8},
        {"role": "atmosphere", "element": "pollen", "count": "mid", "motion": "drift",
         "region": [0.02, 0.10, 0.98, 0.95], "color": [1.0, 0.95, 0.78], "audio": "high",
         "size_mul": 0.85},
    ],
    # 人物/机甲：尘、花瓣、雾，克制
    "character": [
        {"role": "foreground", "element": "dust", "count": "mid", "motion": "drift",
         "region": [0.0, 0.15, 1.0, 0.95], "color": [1.0, 0.98, 0.92], "audio": "high",
         "size_mul": 0.9},
        {"role": "ambient", "element": "petal", "count": "low", "motion": "fall",
         "region": [0.0, 0.05, 1.0, 1.0], "color": [1.0, 0.88, 0.90], "audio": "mid"},
        {"role": "atmosphere", "element": "mist", "count": "low", "motion": "drift",
         "region": [0.0, 0.50, 1.0, 1.0], "color": [0.86, 0.88, 0.92], "audio": "low",
         "size_mul": 1.4},
    ],
    # 极简抽象：尘 + 星 + 一丝电丝
    "minimal": [
        {"role": "foreground", "element": "dust", "count": "mid", "motion": "drift",
         "region": [0.0, 0.12, 1.0, 0.94], "color": [1.0, 1.0, 1.0], "audio": "high",
         "size_mul": 0.85},
        {"role": "ambient", "element": "star", "count": "low", "motion": "wander",
         "region": [0.05, 0.10, 0.95, 0.85], "color": [0.94, 0.98, 1.0], "audio": "mid",
         "size_mul": 0.7},
        {"role": "atmosphere", "element": "filament", "count": "low", "motion": "drift",
         "region": [0.0, 0.20, 1.0, 0.90], "color": [0.84, 0.94, 1.0], "audio": "mid",
         "size_mul": 0.9},
    ],
}

# 可选元素池：同专辑不同曲目按 seed 抽取，保证"基调一致、细节不同"
POOL = {
    "forest": [
        {"element": "seed", "count": "low", "motion": "fall",
         "region": [0.05, -0.05, 0.95, 1.0], "color": [0.96, 0.94, 0.88], "audio": "high"},
        {"element": "sakura", "count": "low", "motion": "fall",
         "region": [0.08, -0.05, 0.92, 1.0], "color": [1.0, 0.88, 0.92], "audio": "mid"},
        {"element": "ash", "count": "low", "motion": "fall",
         "region": [0.05, 0.1, 0.95, 1.0], "color": [0.78, 0.76, 0.72], "audio": "low"},
        {"element": "petal", "count": "low", "motion": "fall",
         "region": [0.10, -0.05, 0.95, 1.0], "color": [1.0, 0.90, 0.92], "audio": "mid"},
        {"element": "feather", "count": "low", "motion": "fall",
         "region": [0.0, -0.05, 0.85, 1.0], "color": [0.96, 0.95, 0.92], "audio": "mid"},
        {"element": "dandelion", "count": "mid", "motion": "rise",
         "region": [0.05, 0.15, 0.95, 0.95], "color": [0.99, 0.99, 0.95], "audio": "high"},
        {"element": "butterfly", "count": "low", "motion": "fly",
         "region": [0.05, 0.25, 0.95, 0.90], "color": [1.0, 0.94, 0.84], "audio": "mid"},
        {"element": "bird", "count": "low", "motion": "fly",
         "region": [0.05, 0.05, 0.95, 0.45], "color": [0.18, 0.16, 0.14], "audio": "mid"},
        {"element": "spark", "count": "low", "motion": "rise",
         "region": [0.10, 0.35, 0.90, 0.92], "color": [1.0, 0.86, 0.52], "audio": "onset"},
        {"element": "snow", "count": "low", "motion": "fall",
         "region": [0.0, -0.10, 1.0, 0.95], "color": [0.95, 0.97, 1.0], "audio": "mid"},
        {"element": "mist", "count": "low", "motion": "drift",
         "region": [0.0, 0.55, 1.0, 1.0], "color": [0.92, 0.96, 1.0], "audio": "low"},
    ],
    "water": [
        {"element": "bead", "count": "mid", "motion": "fall",
         "region": [0.05, 0.3, 0.95, 1.0], "color": [0.92, 0.97, 1.0], "audio": "high"},
        {"element": "plankton", "count": "mid", "motion": "drift",
         "region": [0.02, 0.25, 0.98, 0.92], "color": [0.8, 0.96, 1.0], "audio": "high"},
        {"element": "streak", "count": "low", "motion": "fly",
         "region": [0.0, 0.35, 1.0, 0.75], "color": [0.9, 0.97, 1.0], "audio": "mid"},
        {"element": "ripple", "count": "low", "motion": "drift",
         "region": [0.0, 0.60, 1.0, 1.0], "color": [0.90, 0.96, 1.0], "audio": "mid"},
        {"element": "spark", "count": "low", "motion": "rise",
         "region": [0.10, 0.40, 0.90, 0.95], "color": [1.0, 0.80, 0.50], "audio": "onset"},
        {"element": "moth", "count": "low", "motion": "wander",
         "region": [0.05, 0.20, 0.95, 0.80], "color": [0.94, 0.90, 0.82], "audio": "mid"},
        {"element": "bird", "count": "low", "motion": "fly",
         "region": [0.05, 0.08, 0.95, 0.42], "color": [0.20, 0.22, 0.24], "audio": "mid"},
        {"element": "dust", "count": "mid", "motion": "drift",
         "region": [0.0, 0.20, 1.0, 0.90], "color": [0.96, 0.99, 1.0], "audio": "high"},
    ],
    "sky": [
        {"element": "seed", "count": "mid", "motion": "fall",
         "region": [0.02, -0.05, 0.98, 1.0], "color": [0.98, 0.96, 0.9], "audio": "high"},
        {"element": "streak", "count": "low", "motion": "fly",
         "region": [0.0, 0.18, 1.0, 0.62], "color": [1.0, 0.98, 0.92], "audio": "mid"},
        {"element": "wisp", "count": "low", "motion": "rise",
         "region": [0.05, 0.3, 0.95, 1.0], "color": [0.96, 0.97, 1.0], "audio": "low"},
        {"element": "petal", "count": "mid", "motion": "fall",
         "region": [0.0, -0.05, 1.0, 1.0], "color": [1.0, 0.92, 0.90], "audio": "mid"},
        {"element": "butterfly", "count": "low", "motion": "fly",
         "region": [0.05, 0.30, 0.95, 0.92], "color": [1.0, 0.95, 0.86], "audio": "mid"},
        {"element": "bird", "count": "low", "motion": "fly",
         "region": [0.05, 0.10, 0.95, 0.55], "color": [0.16, 0.15, 0.14], "audio": "mid"},
        {"element": "snow", "count": "low", "motion": "fall",
         "region": [0.0, -0.10, 1.0, 0.95], "color": [0.96, 0.98, 1.0], "audio": "high"},
        {"element": "star", "count": "low", "motion": "wander",
         "region": [0.0, 0.02, 1.0, 0.50], "color": [1.0, 0.98, 0.92], "audio": "high"},
    ],
    "night": [
        {"element": "spore", "count": "mid", "motion": "rise",
         "region": [0.02, 0.2, 0.98, 0.95], "color": [0.72, 0.98, 0.82], "audio": "high"},
        {"element": "plankton", "count": "mid", "motion": "drift",
         "region": [0.02, 0.18, 0.98, 0.92], "color": [0.76, 0.94, 1.0], "audio": "high"},
        {"element": "streak", "count": "low", "motion": "fly",
         "region": [0.0, 0.3, 1.0, 0.8], "color": [0.9, 0.96, 1.0], "audio": "onset"},
        {"element": "firefly", "count": "mid", "motion": "wander",
         "region": [0.0, 0.25, 1.0, 0.92], "color": [1.0, 0.90, 0.56], "audio": "high"},
        {"element": "dust", "count": "mid", "motion": "drift",
         "region": [0.0, 0.10, 1.0, 0.95], "color": [0.92, 0.96, 1.0], "audio": "high"},
        {"element": "ember", "count": "low", "motion": "rise",
         "region": [0.10, 0.45, 0.90, 1.0], "color": [1.0, 0.78, 0.44], "audio": "onset"},
        {"element": "snow", "count": "low", "motion": "fall",
         "region": [0.0, -0.10, 1.0, 0.95], "color": [0.92, 0.96, 1.0], "audio": "mid"},
        {"element": "smoke", "count": "low", "motion": "rise",
         "region": [0.0, 0.40, 1.0, 1.0], "color": [0.72, 0.78, 0.92], "audio": "low"},
    ],
    "fire": [
        {"element": "ash", "count": "mid", "motion": "fall",
         "region": [0.02, -0.05, 0.98, 1.0], "color": [0.86, 0.82, 0.78], "audio": "mid"},
        {"element": "wisp", "count": "low", "motion": "rise",
         "region": [0.05, 0.2, 0.95, 0.95], "color": [0.98, 0.92, 0.84], "audio": "low"},
        {"element": "streak", "count": "low", "motion": "fly",
         "region": [0.0, 0.35, 1.0, 0.85], "color": [1.0, 0.82, 0.52], "audio": "onset"},
        {"element": "spark", "count": "high", "motion": "rise",
         "region": [0.05, 0.30, 0.95, 1.0], "color": [1.0, 0.62, 0.28], "audio": "onset"},
        {"element": "smoke", "count": "mid", "motion": "rise",
         "region": [0.0, 0.15, 1.0, 0.95], "color": [0.82, 0.80, 0.78], "audio": "low"},
        {"element": "dust", "count": "mid", "motion": "drift",
         "region": [0.0, 0.20, 1.0, 0.95], "color": [1.0, 0.92, 0.76], "audio": "high"},
        {"element": "ember", "count": "low", "motion": "rise",
         "region": [0.15, 0.50, 0.85, 1.0], "color": [1.0, 0.66, 0.30], "audio": "onset"},
    ],
    "bloom": [
        {"element": "seed", "count": "mid", "motion": "fall",
         "region": [0.02, -0.05, 0.98, 1.0], "color": [0.98, 0.95, 0.88], "audio": "high"},
        {"element": "sakura", "count": "low", "motion": "fall",
         "region": [0.05, -0.05, 0.95, 1.0], "color": [1.0, 0.88, 0.92], "audio": "mid"},
        {"element": "spore", "count": "mid", "motion": "rise",
         "region": [0.02, 0.18, 0.98, 0.95], "color": [0.8, 0.98, 0.86], "audio": "high"},
        {"element": "bead", "count": "low", "motion": "fall",
         "region": [0.08, 0.3, 0.92, 1.0], "color": [0.94, 0.98, 1.0], "audio": "high"},
        {"element": "plankton", "count": "mid", "motion": "drift",
         "region": [0.02, 0.22, 0.98, 0.92], "color": [0.8, 0.96, 1.0], "audio": "high"},
        {"element": "streak", "count": "low", "motion": "fly",
         "region": [0.0, 0.28, 1.0, 0.78], "color": [1.0, 0.96, 0.88], "audio": "onset"},
        {"element": "wisp", "count": "low", "motion": "rise",
         "region": [0.05, 0.25, 0.95, 1.0], "color": [0.96, 0.95, 0.92], "audio": "low"},
        {"element": "ash", "count": "low", "motion": "fall",
         "region": [0.02, 0.12, 0.98, 1.0], "color": [0.8, 0.78, 0.74], "audio": "low"},
        {"element": "feather", "count": "low", "motion": "fall",
         "region": [0.0, 0.02, 1.0, 1.0], "color": [1.0, 0.92, 0.94], "audio": "mid"},
        {"element": "ember", "count": "low", "motion": "rise",
         "region": [0.10, 0.45, 0.90, 1.0], "color": [1.0, 0.74, 0.40], "audio": "onset"},
        {"element": "bubble", "count": "low", "motion": "rise",
         "region": [0.05, 0.40, 0.95, 1.0], "color": [0.82, 0.96, 1.0], "audio": "high",
         "size_mul": 0.9},
        {"element": "dust", "count": "mid", "motion": "drift",
         "region": [0.0, 0.05, 1.0, 0.95], "color": [1.0, 0.96, 0.86], "audio": "high"},
        {"element": "moth", "count": "low", "motion": "wander",
         "region": [0.05, 0.25, 0.95, 0.85], "color": [1.0, 0.94, 0.84], "audio": "mid"},
        {"element": "star", "count": "low", "motion": "wander",
         "region": [0.02, 0.02, 0.98, 0.45], "color": [1.0, 0.96, 0.90], "audio": "high",
         "size_mul": 0.6},
        {"element": "petal", "count": "low", "motion": "fall",
         "region": [0.0, -0.05, 1.0, 1.0], "color": [1.0, 0.84, 0.90], "audio": "mid"},
        {"element": "smoke", "count": "low", "motion": "rise",
         "region": [0.0, 0.55, 1.0, 1.0], "color": [0.90, 0.88, 0.92], "audio": "low"},
    ],
    "character": [
        {"element": "streak", "count": "low", "motion": "fly",
         "region": [0.0, 0.12, 1.0, 0.78], "color": [0.96, 0.94, 0.9], "audio": "mid"},
        {"element": "ash", "count": "low", "motion": "fall",
         "region": [0.02, 0.1, 0.98, 1.0], "color": [0.8, 0.78, 0.74], "audio": "low"},
        {"element": "bead", "count": "low", "motion": "fall",
         "region": [0.1, 0.35, 0.9, 1.0], "color": [0.92, 0.96, 1.0], "audio": "high"},
        {"element": "ember", "count": "low", "motion": "rise",
         "region": [0.15, 0.55, 0.85, 1.0], "color": [1.0, 0.80, 0.52], "audio": "onset"},
        {"element": "petal", "count": "low", "motion": "fall",
         "region": [0.0, 0.0, 1.0, 1.0], "color": [1.0, 0.90, 0.90], "audio": "mid"},
        {"element": "bird", "count": "low", "motion": "fly",
         "region": [0.02, 0.05, 0.98, 0.40], "color": [0.22, 0.22, 0.24], "audio": "mid"},
        {"element": "snow", "count": "low", "motion": "fall",
         "region": [0.0, -0.10, 1.0, 0.95], "color": [0.94, 0.96, 1.0], "audio": "mid"},
        {"element": "feather", "count": "low", "motion": "fall",
         "region": [0.0, 0.05, 1.0, 1.0], "color": [0.96, 0.95, 0.92], "audio": "mid"},
    ],
    "minimal": [
        {"element": "streak", "count": "low", "motion": "fly",
         "region": [0.0, 0.25, 1.0, 0.8], "color": [1.0, 0.98, 0.94], "audio": "mid"},
        {"element": "bead", "count": "low", "motion": "fall",
         "region": [0.1, 0.3, 0.9, 1.0], "color": [0.94, 0.98, 1.0], "audio": "high"},
        {"element": "plankton", "count": "mid", "motion": "drift",
         "region": [0.02, 0.2, 0.98, 0.92], "color": [0.82, 0.96, 1.0], "audio": "high"},
        {"element": "pollen", "count": "mid", "motion": "rise",
         "region": [0.0, 0.15, 1.0, 0.95], "color": [1.0, 0.98, 0.92], "audio": "high"},
        {"element": "spark", "count": "low", "motion": "rise",
         "region": [0.10, 0.35, 0.90, 0.95], "color": [1.0, 0.94, 0.80], "audio": "onset"},
        {"element": "bubble", "count": "low", "motion": "rise",
         "region": [0.05, 0.40, 0.95, 1.0], "color": [0.90, 0.97, 1.0], "audio": "mid"},
        {"element": "mist", "count": "low", "motion": "drift",
         "region": [0.0, 0.50, 1.0, 1.0], "color": [0.92, 0.96, 1.0], "audio": "low"},
        # 极简封面也要有"可换的元素"：以前只有 7 个候选，抽两次就总是同几样
        {"element": "dust", "count": "mid", "motion": "drift",
         "region": [0.0, 0.05, 1.0, 0.95], "color": [1.0, 0.99, 0.96], "audio": "high",
         "size_mul": 0.7},
        {"element": "star", "count": "low", "motion": "wander",
         "region": [0.02, 0.05, 0.98, 0.9], "color": [0.95, 0.98, 1.0], "audio": "mid",
         "size_mul": 0.75},
        {"element": "leaf", "count": "low", "motion": "fall",
         "region": [0.05, -0.05, 0.95, 1.0], "color": [0.98, 0.94, 0.86], "audio": "mid"},
        {"element": "feather", "count": "low", "motion": "fall",
         "region": [0.0, -0.05, 0.9, 1.0], "color": [0.97, 0.96, 0.93], "audio": "mid"},
    ],
}

COUNT = {"low": 12, "mid": 26, "high": 42}
SIZE = {"low": 0.028, "mid": 0.040, "high": 0.055}


def _ffmpeg_pixels(path: str, w: int, h: int, gray: bool = False) -> Optional[bytes]:
    fmt = "gray" if gray else "rgb24"
    cmd = _argv(["-v", "error", "-i", path, "-vf",
                 "scale=%d:%d:flags=area" % (w, h), "-f", "rawvideo", "-pix_fmt", fmt, "-"])
    global LAST_ERROR
    try:
        out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=20, env=ENV)
        if out.returncode != 0:
            LAST_ERROR = 'ffmpeg rc=%s' % out.returncode
            return None
        return out.stdout
    except Exception as e:
        LAST_ERROR = str(e)[:160]
        return None


def _row_bands(mask, w: int, h: int) -> List[List[float]]:
    """行投影取"文字行"框：又宽又扁、笔画细、每行有十来段独立笔画。

    判据来自真封面上的实测：文字行的中位横向游程只有 1~2px（竖笔画），
    每行的笔画段数 ≥8（一排字母）；散景环/光带是整片宽弧（游程大、段数少），
    主体边缘是长连通块，都被这几条挡掉。
    """
    rowcnt = []
    for y in range(h):
        row = mask[y]
        rowcnt.append(row.count(1))
    mx = max(rowcnt) if rowcnt else 0
    out = []
    if mx < 8:
        return out
    lim = max(3, mx * 0.16)
    y = 0
    while y < h:
        if rowcnt[y] < lim:
            y += 1
            continue
        y2 = y
        while y2 + 1 < h and rowcnt[y2 + 1] >= lim:
            y2 += 1
        bh = y2 - y + 1
        strokes = 0
        x0, x1 = w, -1
        runs = []
        for yy in range(y, y2 + 1):
            row = mask[yy]
            run = 0
            for x in range(w):
                if row[x]:
                    strokes += 1
                    run += 1
                    if x < x0:
                        x0 = x
                    if x > x1:
                        x1 = x
                elif run:
                    runs.append(run)
                    run = 0
            if run:
                runs.append(run)
        span = (x1 - x0 + 1) if x1 >= x0 else 0
        # 小字号行（副标题）在缩略图上只有几像素高：笔画段数、跨度、每行段数
        # 都要按行高同比放宽，否则整类小字都被挡在门外。
        small = bh <= max(6.0, 0.030 * h)
        min_span = (0.12 if small else 0.20) * w
        min_strokes = 14 if small else 40
        min_rpr = 5.0 if small else 8.0
        if bh >= 2 and bh <= 0.075 * h and span >= min_span and strokes >= 8:
            dens = strokes / float(max(1, span * bh))
            runs.sort()
            med_run = runs[len(runs) // 2] if runs else 0
            rpr = len(runs) / float(max(1, bh))
            # dens 下限是"文字 vs 光带"最关键的一道：标题行实测 0.13~0.30，
            # 散景横带/曝光过渡带只有 0.03~0.08。放宽到 0.03 会整条光带被当文字保护起来。
            min_dens = 0.075 if small else 0.095
            if min_dens <= dens <= 0.62 and med_run <= max(2.5, 0.45 * bh) \
                    and rpr >= min_rpr and strokes >= min_strokes:
                out.append([x0, y, x1 + 1, y2 + 1])
        y = y2 + 1
    return out


def _boxes_px(px, w: int, h: int) -> List[List[float]]:
    """单分辨率下的文字框检测（归一化坐标，不含外扩 pad）。

    与 0.16.3 的判定逻辑和遍历顺序完全一致；仅去掉逐像素闭包调用、改用
    bytes/bytearray 直接下标访问，减少纯 Python 循环的调用开销。
    """
    bright = [bytearray(w) for _ in range(h)]
    for y in range(1, h - 1):
        off = y * w
        up = off - w
        dn = off + w
        for x in range(1, w - 1):
            v = px[off + x]
            if v < 120:                      # 亮部（放宽，兼容亮背景上的白字）
                continue
            local = (px[off + x - 1] + px[off + x + 1] + px[up + x] + px[dn + x]) * 0.25
            if v - local < 13:               # 比周围更亮才算笔画
                continue
            bright[y][x] = 1

    seen = [bytearray(w) for _ in range(h)]
    boxes = []
    for y in range(h):
        brow = bright[y]
        srow = seen[y]
        for x in range(w):
            if not brow[x] or srow[x]:
                continue
            stack = [(x, y)]
            srow[x] = 1
            xs = [x]
            ys = [y]
            n = 0
            while stack:
                cx, cy = stack.pop()
                n += 1
                xs.append(cx)
                ys.append(cy)
                for dx in (-1, 0, 1):
                    nx = cx + dx
                    if nx < 0 or nx >= w:
                        continue
                    for dy in (-1, 0, 1):
                        ny = cy + dy
                        if 0 <= ny < h and bright[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = 1
                            stack.append((nx, ny))
            if n < 12:                        # 太小的噪点丢掉（细笔画在缩略图上只有几个像素）
                continue
            bx0, bx1 = min(xs), max(xs)
            by0, by1 = min(ys), max(ys)
            if bx1 - bx0 < 1 or by1 - by0 < 2:
                continue
            boxes.append([bx0, by0, bx1 + 1, by1 + 1])

    # ---- 行投影补一遍：宽字距大标题（LOTUS A W A K E N I N G S 这种）----
    # 逐字母的连通块之间空得比字高还宽，靠"合并相邻块"永远连不成一行。
    # 这里改用行投影：按行统计笔画像素，密度成峰的连续行就是一行字，
    # 再取这些行的横向跨度当框。对字距不敏感，比凑块稳得多。
    bands = _row_bands(bright, w, h)

    # ---- 镂空/反白字：白底方块里挖出来的暗笔画 ----
    # 这类封面（标题做成"白底块 + 镂空字"，或整块亮牌匾上的深色字）里，
    # 笔画比周围更暗，上面那套"比周围更亮"的判据一个像素都抓不到。
    # 所以再建一张"暗笔画"掩膜：像素比四邻更暗、且四邻本身是亮的（亮底），
    # 然后用同一套行投影判据（高度/跨度/笔画段数/中位游程）取框。
    dark = [bytearray(w) for _ in range(h)]
    for y in range(1, h - 1):
        off = y * w
        up = off - w
        dn = off + w
        for x in range(1, w - 1):
            v = px[off + x]
            if v > 170:                      # 笔画本身得是暗的
                continue
            local = (px[off + x - 1] + px[off + x + 1] + px[up + x] + px[dn + x]) * 0.25
            if local < 105:                  # 必须在亮底上（否则深色封面整体都算笔画）
                continue
            if local - v < 10:               # 比周围更暗才算笔画（低对比的镂空字也收）
                continue
            dark[y][x] = 1
    bands += _row_bands(dark, w, h)

    # 同基线合并：高度相近、纵向重叠过半、横向间隙很小 → 视为同一行文字
    boxes.sort(key=lambda b: (b[1], b[0]))
    merged = []
    cnt = []                                   # 每行由几个笔画块合并而来
    for b in boxes:
        hh = b[3] - b[1]
        drop = False
        for mi, m in enumerate(merged):
            mh = m[3] - m[1]
            if min(hh, mh) < 0.55 * max(hh, mh):
                continue                       # 字高差太多，不是一行
            ov = min(b[3], m[3]) - max(b[1], m[1])
            if ov < 0.45 * min(hh, mh):
                continue                       # 纵向不重叠
            gap = max(b[0], m[0]) - min(b[2], m[2])
            # 字距允许的横向空隙：大标题常做宽字距（LOTUS 那种），固定 4px 会让
            # 每个字母各成一块、最后被 cnt<3 全丢掉。按字高给足余量。
            if gap > max(0.022 * w, 0.62 * min(hh, mh)):
                continue
            m[0] = min(m[0], b[0]); m[1] = min(m[1], b[1])
            m[2] = max(m[2], b[2]); m[3] = max(m[3], b[3])
            cnt[mi] += 1
            drop = True
            break
        if not drop:
            merged.append(list(b))
            cnt.append(1)

    # 行投影框并入候选（cnt 记为 4，天然过"至少两块"的门槛）
    for b in bands:
        merged.append(list(b))
        cnt.append(4)

    out = []
    for mi, b in enumerate(merged):
        bw = (b[2] - b[0]) / w
        bh = (b[3] - b[1]) / h
        if bw < 0.10 or bh < 0.010 or bh > 0.22:
            continue                          # 文字行是"宽而扁"的
        if bw / max(bh, 1e-3) < 2.0:
            continue                          # 方形块是散景/主体，不是文字行
        if cnt[mi] < 2:
            continue                          # 至少 2 个笔画块才像一行字（宽字距标题常只有两三块）
        if bw * bh > 0.20:
            continue
        out.append([b[0] / w, b[1] / h, b[2] / w, b[3] / h])

    out.sort(key=lambda b: -(b[2] - b[0]) * (b[3] - b[1]))
    dedup = []
    for b in out:
        keep = True
        for d in dedup:
            ix = min(b[2], d[2]) - max(b[0], d[0])
            iy = min(b[3], d[3]) - max(b[1], d[1])
            if ix > 0 and iy > 0:
                inter = ix * iy
                uni = (b[2] - b[0]) * (b[3] - b[1]) + (d[2] - d[0]) * (d[3] - d[1]) - inter
                if uni > 0 and inter / uni > 0.45:
                    keep = False
                    break
        if keep:
            dedup.append(b)
    return out


def detect_text_boxes(path: str, w: int = 192, h: int = 192) -> List[List[float]]:
    """启发式文字框：高亮/暗笔画双通道 + 行投影 + 同基线合并，多分辨率各跑一遍。

    两遍的原因：小字号（副标题那种）在 192px 缩略图上笔画只有 1px，抗锯齿后
    基本消失在阈值里；384px 上还有 2~3px，判据才成立。192 负责大字与版式，
    384 负责小字，最后按 IoU 合并。返回归一化 [x0,y0,x1,y1]，y 向下。
    """
    boxes: List[List[float]] = []
    for rw in (w, w * 2):
        raw = _ffmpeg_pixels(path, rw, rw, gray=True)
        if not raw or len(raw) < rw * rw:
            continue
        try:
            boxes += _boxes_px(raw[: rw * rw], rw, rw)
        except Exception:
            pass
    # 贴边的横带基本是曝光过渡/暗角，不是文字行
    boxes = [b for b in boxes if b[1] > 0.008 and b[3] < 0.992]
    if not boxes:
        return []
    # 按面积从大到小，IoU 去重（两遍分辨率会给出几乎同一个框）
    boxes.sort(key=lambda b: -((b[2] - b[0]) * (b[3] - b[1])))
    out: List[List[float]] = []
    for b in boxes:
        keep = True
        for d in out:
            ix = min(b[2], d[2]) - max(b[0], d[0])
            iy = min(b[3], d[3]) - max(b[1], d[1])
            if ix > 0 and iy > 0:
                inter = ix * iy
                ab = (b[2] - b[0]) * (b[3] - b[1])
                ad = (d[2] - d[0]) * (d[3] - d[1])
                uni = ab + ad - inter
                # IoU 合并 + "被包含"合并（小框落在大框内部 = 同一行文字的两遍结果）
                if (uni > 0 and inter / uni > 0.40) or inter / max(1e-9, min(ab, ad)) > 0.55:
                    keep = False
                    break
        if keep:
            out.append(b)
    out = out[:4]
    pad = 0.010
    return [[max(0.0, b[0] - pad), max(0.0, b[1] - pad),
             min(1.0, b[2] + pad), min(1.0, b[3] + pad)] for b in out]


def _mean_rgb(path: str) -> tuple:
    raw = _ffmpeg_pixels(path, 24, 24)
    if not raw or len(raw) < 24 * 24 * 3:
        return (128, 128, 128)
    r = raw[0::3]
    g = raw[1::3]
    b = raw[2::3]
    n = max(1, len(r))
    return (sum(r) / n, sum(g) / n, sum(b) / n)


def colour_ratios(path: str, n: int = 32) -> Optional[Dict]:
    raw = _ffmpeg_pixels(path, n, n)
    if not raw or len(raw) < n * n * 3:
        return None
    px = [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]
    N = float(len(px)) or 1.0
    green = sum(1 for r, g, b in px if g > r * 1.08 and g > b * 1.08) / N
    blue = sum(1 for r, g, b in px if b > r * 1.05 and b > g * 1.01) / N
    warm = sum(1 for r, g, b in px if r > g * 1.12 and g > b * 1.02) / N
    # 粉/品红（花瓣、霓虹）与金色（散景、金属）——用来把"深底花朵特写"从森林/夜景里分出来
    rose = sum(1 for r, g, b in px if r > 140 and r > g * 1.28 and b > g * 1.02 and b > 90) / N
    gold = sum(1 for r, g, b in px if r > 170 and g > 130 and b < g * 0.86) / N
    lums = [(0.299 * r + 0.587 * g + 0.114 * b) / 255.0 for r, g, b in px]
    return {"green": green, "blue": blue, "warm": warm, "rose": rose, "gold": gold,
            "dark": sum(1 for l in lums if l < 0.28) / N,
            "bright": sum(1 for l in lums if l > 0.68) / N,
            "lum": sum(lums) / N}


def classify(mean_rgb: tuple, stats: Optional[Dict] = None,
             ratios: Optional[Dict] = None) -> str:
    rr = ratios or {}
    green = rr.get("green", 0.0)
    blue = rr.get("blue", 0.0)
    warm = rr.get("warm", 0.0)
    dark = rr.get("dark", 0.4)
    bright = rr.get("bright", 0.1)
    lum = rr.get("lum", 0.35)
    rose = rr.get("rose", 0.0)
    gold = rr.get("gold", 0.0)

    # 深底花朵特写（粉/品红主体 + 金色散景）优先，否则会被 warm+dark 判成逆光森林
    if rose > 0.02 and dark > 0.40 and green < 0.20:
        return "bloom"
    if gold > 0.06 and dark > 0.55 and green < 0.10 and blue < 0.20:
        return "bloom"                        # 金调散景特写
    if green > 0.35 and blue > 0.18 and dark < 0.5:
        return "minimal"                      # 青绿平缓渐变，抽象封面
    if green > 0.25:
        return "forest"
    if blue > 0.40:
        return "night"
    if blue > 0.28 and green < 0.18:
        return "night" if dark > 0.5 else "water"
    if warm > 0.30 and bright > 0.18:
        return "fire"
    if warm > 0.18 and dark > 0.42:
        return "forest"                       # 暖调逆光森林
    if lum > 0.62:
        return "sky"
    if green > 0.10 or blue > 0.10:
        return "character"
    return "minimal"


def _layer_from_slot(slot: Dict, idx: int) -> Dict:
    cnt = COUNT.get(slot.get("count", "mid"), 26)
    size = SIZE.get(slot.get("count", "mid"), 0.040) * float(slot.get("size_mul", 1.0))
    audio = slot.get("audio", "mid")
    alpha_expr = {
        "bass": "0.45 + 0.45*a.bass",
        "mid": "0.55 + 0.40*a.mid",
        "high": "0.50 + 0.45*a.high",
        "onset": "0.45 + 0.50*a.onset",
    }.get(audio, "0.55 + 0.40*a.mid")
    return {
        "id": "%s%d" % (slot["element"], idx + 1),
        "type": "particle",
        "element": slot["element"],
        "count": cnt,
        "motion": slot.get("motion", "drift"),
        "region": slot.get("region", [0, 0, 1, 1]),
        "color": slot.get("color", [1, 1, 1]),
        "aspect": 0.60 if slot["element"] == "leaf" else 1.0,
        "params": {
            "size": round(size, 4),
            # 0.7.25：尺寸的深浅差从 0.7 收到 0.45。原来远景元素比近景小 45% 面积，
            # 加上 alpha 差，远景几乎不可见；近大远小留 1.6 倍面积差就够读出景深了。
            "size_depth": round(size * 0.45, 4),
            "speed": 0.03,
            "sway": 0.06,
            "spin": 1.4 if slot["element"] == "leaf" else 0.0,
            "alpha": 0.82,
            # 0.7.25：远景 alpha 抬到 0.46。旧的 0.22 再乘前端的深度系数后，
            # 远景只有近景约 1/5 的亮度，等于"看不见"，观感就是元素全浮在最上层。
            # 远近的差别改由尺寸（size_depth）、半分辨率柔化和主体遮挡来表现。
            "alpha_far": 0.46,
            "life": 12.0 if slot["element"] == "leaf" else 10.0,
        },
        "audio": audio,
        "bindings": {"alpha": alpha_expr},
    }


def build_scene(cover_path: str, stats: Optional[Dict] = None,
                canvas: int = 720, tags: Optional[str] = None) -> Optional[Dict]:
    if not cover_path or not os.path.exists(cover_path):
        return None
    try:
        rgb = _mean_rgb(cover_path)
        scene_tag = tags or classify(rgb, stats, colour_ratios(cover_path))
        slots = RECIPES.get(scene_tag) or RECIPES["minimal"]
        boxes = detect_text_boxes(cover_path)
        layers = [{
            "id": "ground",
            "type": "base",
            "src": os.path.basename(cover_path),
            "text_boxes": boxes,
            # 光照：光源以 18~24s 为周期扫过封面（静音时也能看出光在走），
            # 幅度/镜面/暗面再叠音频，保证"随旋律起伏"和"一直在动"两件事同时成立
            "params": {"spot_k": 3.0, "relight": 0.34, "spec_amt": 0.07,
                       "shadow_bass": 0.16, "glint_high": 0.05,
                       "glint_onset": 0.08, "subject_breath": 0.14,
                       # 微光层：封面自身点状/线状高光的三层羽化漂移，独立于光场和元素
                       "shimmer": 0.52,
                       # 分层打光：近/中/远三盏灯 + 阵风（明暗与虚化交替）
                       "near_gain": 0.42, "far_gain": 0.30,
                       "gust": 0.35, "contrast": 0.18},
            "bindings": {
                # 光位改成多谐波叠加：不再是一条匀速正弦（那看起来像机械臂在扫）
                "light_x": "0.5+0.26*sin(t*0.21)+0.12*sin(t*0.53+1.1)+0.07*sin(t*1.31+2.3)",
                "light_y": "0.46+0.20*sin(t*0.17+0.7)+0.10*sin(t*0.47+2.0)+0.05*sin(t*1.07)",
                "relight": "0.30+0.22*a.mid+0.10*a.bass",
                "spec_amt": "0.05+0.10*a.onset+0.04*a.high",
                "shadow_bass": "0.12+0.26*a.bass",
                "glint_onset": "0.04+0.14*a.onset",
                "glint_high": "0.03+0.06*a.high",
                "subject_breath": "0.12+0.16*a.mid+0.06*a.bass",
                "shimmer": "0.34+0.18*a.high+0.14*a.mid+0.10*a.onset",
                # 分层打光强度：近景点亮得更快（起音），远景跟低频
                "near_gain": "0.40+0.20*a.onset+0.10*a.high",
                "far_gain": "0.26+0.16*a.bass+0.10*a.mid",
                # 阵风：~20s 一次的尖峰，叠加高频 → 明暗与虚化交替
                # 阵风是"一阵一阵"的：平时几乎为 0（画面保持清晰），只有峰值时才糊一下
                "gust": "max(0, pow(0.5+0.5*sin(t*0.19+0.6),3)*(0.55+0.45*a.high) - 0.30) * 1.7",
                "contrast": "0.16+0.16*a.bass+0.06*a.onset",
            },
        }]
        for i, s in enumerate(slots):
            layers.append(_layer_from_slot(s, i))
        pool = [_layer_from_slot(dict(sl), 10 + i)
                for i, sl in enumerate(POOL.get(scene_tag) or POOL["minimal"])]
        return {"v": SCENE_VER, "canvas": [canvas, canvas],
                "tag": scene_tag, "layers": layers, "pool": pool}
    except Exception as e:
        global LAST_ERROR
        LAST_ERROR = 'build:%s' % str(e)[:140]
        return None


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        out = build_scene(p)
        print(json.dumps(out, ensure_ascii=False)[:400] if out else "FAIL " + p)
