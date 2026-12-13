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

SCENE_VER = "1.1"
FFMPEG = os.environ.get("AC_FFMPEG", "ffmpeg")

# ---------------------------------------------------------------- recipes
# 槽位：role=前景/环境/氛围，element 引用元素库，档位 low/mid/high
RECIPES = {
    "forest": [
        {"role": "foreground", "element": "leaf", "count": "mid", "motion": "fall",
         "region": [0.0, 0.02, 0.62, 1.04], "color": [0.90, 0.82, 0.32], "audio": "mid"},
        {"role": "ambient", "element": "firefly", "count": "low", "motion": "wander",
         "region": [0.02, 0.22, 0.72, 0.86], "color": [1.0, 0.86, 0.45], "audio": "high"},
        {"role": "atmosphere", "element": "mote", "count": "mid", "motion": "rise",
         "region": [0.05, 0.30, 0.90, 0.95], "color": [1.0, 1.0, 1.0], "audio": "high"},
    ],
    "water": [
        {"role": "ambient", "element": "spark", "count": "low", "motion": "rise",
         "region": [0.10, 0.40, 0.90, 0.95], "color": [1.0, 0.72, 0.45], "audio": "high"},
        {"role": "atmosphere", "element": "mote", "count": "mid", "motion": "drift",
         "region": [0.0, 0.25, 1.0, 0.9], "color": [0.92, 0.96, 1.0], "audio": "high"},
    ],
    "sky": [
        {"role": "foreground", "element": "bird", "count": "low", "motion": "fly",
         "region": [0.10, 0.15, 0.90, 0.60], "color": [0.16, 0.15, 0.14], "audio": "mid"},
        {"role": "atmosphere", "element": "mote", "count": "mid", "motion": "drift",
         "region": [0.0, 0.10, 1.0, 0.95], "color": [1.0, 0.97, 0.90], "audio": "high"},
    ],
    "night": [
        {"role": "ambient", "element": "filament", "count": "low", "motion": "drift",
         "region": [0.0, 0.10, 1.0, 0.90], "color": [0.62, 0.82, 1.0], "audio": "mid"},
        {"role": "atmosphere", "element": "mote", "count": "mid", "motion": "wander",
         "region": [0.0, 0.05, 1.0, 0.95], "color": [0.95, 0.95, 1.0], "audio": "high"},
    ],
    "fire": [
        {"role": "foreground", "element": "spark", "count": "mid", "motion": "rise",
         "region": [0.05, 0.30, 0.95, 1.0], "color": [1.0, 0.60, 0.28], "audio": "onset"},
        {"role": "atmosphere", "element": "mote", "count": "low", "motion": "rise",
         "region": [0.0, 0.20, 1.0, 0.95], "color": [1.0, 0.85, 0.60], "audio": "high"},
    ],
    "character": [
        {"role": "atmosphere", "element": "mote", "count": "mid", "motion": "drift",
         "region": [0.0, 0.10, 1.0, 0.90], "color": [1.0, 0.98, 0.92], "audio": "high"},
        {"role": "ambient", "element": "spark", "count": "low", "motion": "rise",
         "region": [0.15, 0.45, 0.85, 0.98], "color": [1.0, 0.80, 0.55], "audio": "onset"},
    ],
    "minimal": [
        {"role": "atmosphere", "element": "mote", "count": "low", "motion": "drift",
         "region": [0.0, 0.10, 1.0, 0.90], "color": [1.0, 1.0, 1.0], "audio": "high"},
    ],
}

COUNT = {"low": 12, "mid": 26, "high": 42}
SIZE = {"low": 0.028, "mid": 0.040, "high": 0.055}


def _ffmpeg_pixels(path: str, w: int, h: int, gray: bool = False) -> Optional[bytes]:
    fmt = "gray" if gray else "rgb24"
    cmd = [FFMPEG, "-v", "error", "-i", path, "-vf",
           "scale=%d:%d:flags=area" % (w, h), "-f", "rawvideo", "-pix_fmt", fmt, "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=20)
        return out.stdout if out.returncode == 0 else None
    except Exception:
        return None


def detect_text_boxes(path: str, w: int = 96, h: int = 96) -> List[List[float]]:
    """启发式文字框：高亮 + 局部高对比 + 位于下三分之一或顶部条带。

    返回归一化 [x0,y0,x1,y1]，y 向下。找不到返回 []。
    """
    raw = _ffmpeg_pixels(path, w, h, gray=True)
    if not raw or len(raw) < w * h:
        return []
    px = list(raw[: w * h])

    def at(x, y):
        return px[y * w + x]

    bright = [[False] * w for _ in range(h)]
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            v = at(x, y)
            if v < 148:                      # 亮部（放宽，兼容亮背景上的白字）
                continue
            local = (at(x - 1, y) + at(x + 1, y) + at(x, y - 1) + at(x, y + 1)) * 0.25
            if v - local < 20:               # 比周围更亮才算笔画
                continue
            bright[y][x] = True

    seen = [[False] * w for _ in range(h)]
    boxes = []
    for y in range(h):
        for x in range(w):
            if not bright[y][x] or seen[y][x]:
                continue
            stack = [(x, y)]
            seen[y][x] = True
            xs = [x]
            ys = [y]
            n = 0
            while stack:
                cx, cy = stack.pop()
                n += 1
                xs.append(cx)
                ys.append(cy)
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < w and 0 <= ny < h and bright[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True
                            stack.append((nx, ny))
            if n < 28:                        # 太小的噪点丢掉
                continue
            bx0, bx1 = min(xs), max(xs)
            by0, by1 = min(ys), max(ys)
            bw = (bx1 - bx0) / w
            bh = (by1 - by0) / h
            if bw < 0.06 or bh < 0.012:
                continue
            if bw > 0.72 and bh > 0.42:      # 过大，多半是背景块
                continue
            cy = (by0 + by1) / 2.0 / h
            if not (cy > 0.45 or cy < 0.25):   # 文字通常在下部或顶部
                continue
            boxes.append([bx0 / w, by0 / h, (bx1 + 1) / w, (by1 + 1) / h])

    boxes.sort(key=lambda b: -(b[2] - b[0]) * (b[3] - b[1]))
    boxes = boxes[:3]
    pad = 0.008
    return [[max(0.0, b[0] - pad), max(0.0, b[1] - pad),
             min(1.0, b[2] + pad), min(1.0, b[3] + pad)] for b in boxes]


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
    lums = [(0.299 * r + 0.587 * g + 0.114 * b) / 255.0 for r, g, b in px]
    return {"green": green, "blue": blue, "warm": warm,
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
    size = SIZE.get(slot.get("count", "mid"), 0.040)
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
            "size_depth": round(size * 0.7, 4),
            "speed": 0.03,
            "sway": 0.06,
            "spin": 1.4 if slot["element"] == "leaf" else 0.0,
            "alpha": 0.82,
            "alpha_far": 0.22,
            "life": 12.0 if slot["element"] == "leaf" else 10.0,
        },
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
            "params": {"spot_k": 3.0, "relight": 0.35, "spec_amt": 0.05,
                       "shadow_bass": 0.03, "glint_high": 0.03,
                       "glint_onset": 0.06, "subject_breath": 0.12},
            "bindings": {
                "light_x": "0.30*sin(t*0.13)+0.48",
                "light_y": "0.22*sin(t*0.09+1.2)+0.46",
                "relight": "0.28+0.22*a.mid",
                "spec_amt": "0.03+0.08*a.onset",
                "shadow_bass": "0.02+0.03*a.bass",
                "glint_onset": "0.03+0.10*a.onset",
                "glint_high": "0.02+0.04*a.high",
                "subject_breath": "0.10+0.14*a.mid",
            },
        }]
        for i, s in enumerate(slots):
            layers.append(_layer_from_slot(s, i))
        return {"v": SCENE_VER, "canvas": [canvas, canvas],
                "tag": scene_tag, "layers": layers}
    except Exception:
        return None


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        out = build_scene(p)
        print(json.dumps(out, ensure_ascii=False)[:400] if out else "FAIL " + p)
