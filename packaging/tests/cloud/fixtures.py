"""Isolated fixtures for the cloud regression suite.

The suite never touches the user's real music directory.  Everything is
generated below a temporary root, and AC2_ROOT/AC2_DATA_DIR point there.
"""
from __future__ import annotations

import array
import math
import random
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Dict


def _run(cmd, *, check=True):
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def _ffmpeg(ffmpeg: str, *args: str):
    return _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args])


def _tone(ffmpeg: str, path: Path, freq: int, duration: float, tags: Dict[str, str] | None = None):
    args = ["-f", "lavfi", "-i", f"sine=frequency={freq}:duration={duration}"]
    for key, value in (tags or {}).items():
        args += ["-metadata", f"{key}={value}"]
    if path.suffix.lower() == ".flac":
        args += ["-c:a", "flac"]
    elif path.suffix.lower() == ".wav":
        args += ["-c:a", "pcm_s16le"]
    elif path.suffix.lower() == ".m4a":
        args += ["-c:a", "aac", "-b:a", "128k"]
    else:
        raise ValueError(f"unsupported fixture audio extension: {path.suffix}")
    args.append(str(path))
    _ffmpeg(ffmpeg, *args)


def _pref_style_tone(ffmpeg: str, path: Path, kind: str, variant: int, duration: float, tags: Dict[str, str] | None = None):
    """偏好测试曲目：生成 MusicNN 能清楚区分音色/风格的低音暖色原声与高频噪裂电子两类片段。

    纯正弦音在音乐语义模型里往往会被归到同一类音色，无法代表真实歌曲的风格差异；这里用
    低音和声分解（warm，近原声吉他/木质感）与高频方波+噪声门控（harsh，近噪裂电子）做确定性合成。
    """
    sr = 16000
    n = int(sr * duration)
    rng = random.Random(100 + variant)
    pcm = array.array("h")
    for i in range(n):
        t = i / float(sr)
        if kind == "warm":
            root = 110.0 * (1.0 + variant * 0.04)
            x = 0.0
            env = math.exp(-3.5 * (t % 0.5))
            for f in (root, root * 1.25, root * 1.5, root * 2.0):
                for h in range(1, 5):
                    x += 0.07 / h * math.sin(2.0 * math.pi * f * h * t) * env
        else:
            base = 900.0 + variant * 150.0
            gate = 1.0 if math.sin(2.0 * math.pi * 4.0 * t) > 0.15 else 0.0
            sq = 1.0 if math.sin(2.0 * math.pi * base * t) >= 0 else -1.0
            x = (0.18 * sq + 0.12 * rng.uniform(-1.0, 1.0)) * gate + 0.05 * math.sin(2.0 * math.pi * 65.0 * t)
        pcm.append(int(max(-1.0, min(1.0, x)) * 30000))
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        with wave.open(str(tmp_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm.tobytes())
        args = ["-i", str(tmp_path)]
        for key, value in (tags or {}).items():
            args += ["-metadata", f"{key}={value}"]
        args += ["-c:a", "flac", str(path)]
        _ffmpeg(ffmpeg, *args)
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def _color_image(ffmpeg: str, path: Path, color: str = "red", size: int = 640):
    _ffmpeg(
        ffmpeg,
        "-f", "lavfi", "-i", f"color=c={color}:s={size}x{size}:d=1",
        "-frames:v", "1", str(path),
    )


def _embed_cover(ffmpeg: str, audio: Path, image: Path, output: Path):
    _ffmpeg(
        ffmpeg,
        "-i", str(audio), "-i", str(image),
        "-map", "0:a", "-map", "1:v", "-c", "copy",
        "-disposition:v", "attached_pic", str(output),
    )


def build_fixture(root: Path, ffmpeg: str = "ffmpeg") -> Dict[str, str]:
    """Create deterministic API and UI fixtures and return their URI paths."""
    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)

    api = root / "api"
    ui = root / "ui"
    for p in (
        api / "in" / "Album A",
        api / "in" / "Album B",
        api / "in" / "Cover Only",
        api / "ops",
        api / "out",
        api / "work",
        api / "tasks",
        ui / "Album A",
        ui / "Album B",
        ui / "Trash",
        ui / "Convert In",
        ui / "out",
    ):
        p.mkdir(parents=True, exist_ok=True)

    cover = api / "in" / "Album A" / "cover.jpg"
    _color_image(ffmpeg, cover)

    # 个人喜好：单独的低/高频测试曲目，供 API/UI 回归训练和目录分析使用。
    pref = api / "pref"
    (pref / "like").mkdir(parents=True, exist_ok=True)
    (pref / "dislike").mkdir(parents=True, exist_ok=True)
    pref_like_a = pref / "like" / "Like Low.flac"
    pref_like_b = pref / "like" / "Like Mid.flac"
    pref_like_c = pref / "like" / "Like Low B.flac"
    pref_like_d = pref / "like" / "Like Mid B.flac"
    pref_dislike_a = pref / "dislike" / "Dislike High.flac"
    pref_dislike_b = pref / "dislike" / "Dislike Very High.flac"
    pref_dislike_c = pref / "dislike" / "Dislike High B.flac"
    pref_dislike_d = pref / "dislike" / "Dislike Very High B.flac"
    for i, (p, dur, title) in enumerate((
        (pref_like_a, 2.0, "Like Low"), (pref_like_b, 1.7, "Like Mid"),
        (pref_like_c, 1.6, "Like Low B"), (pref_like_d, 1.5, "Like Mid B"),
    )):
        _pref_style_tone(ffmpeg, p, "warm", i, dur, {"title": title, "artist": "Pref Artist"})
    for i, (p, dur, title) in enumerate((
        (pref_dislike_a, 2.0, "Dislike High"), (pref_dislike_b, 1.7, "Dislike Very High"),
        (pref_dislike_c, 1.6, "Dislike High B"), (pref_dislike_d, 1.5, "Dislike Very High B"),
    )):
        _pref_style_tone(ffmpeg, p, "harsh", i, dur, {"title": title, "artist": "Pref Artist"})
    pref_archive = pref / "Archive Dislike.flac"
    _tone(ffmpeg, pref_archive, 1200, 1.0, {"title": "Archive Dislike", "artist": "Pref Artist"})

    track1 = api / "in" / "Album A" / "Track One.flac"
    _tone(ffmpeg, track1, 440, 2.0, {
        "title": "Track One", "artist": "Test Artist", "album": "Test Album",
        "track": "1", "date": "2026", "composer": "Test Composer",
    })
    track2 = api / "in" / "Album A" / "Track Two.wav"
    _tone(ffmpeg, track2, 880, 1.0, {
        "title": "Track Two", "artist": "Test Artist", "album": "Test Album",
        "track": "2", "composer": "Test Composer",
    })
    covered = api / "in" / "Album B" / "Track With Cover.flac"
    _embed_cover(ffmpeg, track1, cover, covered)
    # 目录封面回落用：目录里只有带内嵌封面的音频，没有独立图片文件。
    shutil.copy2(covered, api / "in" / "Cover Only" / "Only Audio.flac")
    (api / "in" / "Album B" / "readme.txt").write_text("not audio", encoding="utf-8")
    (api / "in" / "Album A" / "cover.jpg").write_bytes(cover.read_bytes())
    # Copy the source image too; the task tests can use either path.
    (api / "in" / "Album B" / "cover.jpg").write_bytes(cover.read_bytes())

    for name, src in (("Move Me.flac", track1), ("Copy Me.flac", track1), ("Delete Me.flac", track1)):
        shutil.copy2(src, api / "ops" / name)

    # Separate copies for task tests, so task ordering can never consume another
    # test's source file.
    shutil.copy2(track1, api / "tasks" / "Track One.flac")
    # Generate a genuine second FLAC with its own title/track tags; do not
    # clone track1 under a misleading name or previews will look wrong.
    _tone(ffmpeg, api / "tasks" / "Track Two.flac", 880, 1.0, {
        "title": "Track Two", "artist": "Test Artist", "album": "Test Album",
        "track": "2", "composer": "Test Composer",
    })
    shutil.copy2(covered, api / "tasks" / "Track With Cover.flac")
    shutil.copy2(cover, api / "tasks" / "cover.jpg")
    # A file without composer: the default rename pattern should still be
    # usable.  Cover this explicitly because a hard "no composer data" error
    # would make ordinary library files impossible to rename.
    _ffmpeg(
        ffmpeg, "-i", str(track1), "-map", "0", "-c", "copy",
        "-metadata", "composer=", str(api / "tasks" / "No Composer.flac"),
    )

    # UI fixtures: intentionally simpler, no task tests mutate this branch.
    shutil.copy2(track1, ui / "Album A" / "Track One.flac")
    shutil.copy2(track2, ui / "Album A" / "Track Two.wav")
    # 10 秒无操作自动淡化需要一首比等待时间更长的音频；放最前面，
    # 不改变原有 Track One → Track Two 的顺序断言。带内嵌封面，
    # 用来验证自动淡化不能把背景封面一起压到 10%。
    long_plain = ui / "Album A" / "A Long Tone.flac"
    _tone(ffmpeg, long_plain, 523, 16.0)
    long_covered = ui / "Album A" / "A Long Tone Cover.flac"
    _embed_cover(ffmpeg, long_plain, cover, long_covered)
    shutil.copy2(cover, ui / "Album A" / "cover.jpg")
    shutil.copy2(covered, ui / "Album B" / "Track With Cover.flac")
    (ui / "Album B" / "notes.txt").write_text("hello", encoding="utf-8")
    shutil.copy2(track1, ui / "Trash" / "Delete Me.flac")
    shutil.copy2(track1, ui / "Convert In" / "Track To Convert.flac")

    # 个人喜好：文件管理/曲库入口与批量评价专用目录，不被既有用例移动或修改。
    ui_pref_dir = ui / "Pref Folder"
    ui_pref_dir.mkdir(parents=True, exist_ok=True)
    _tone(ffmpeg, ui_pref_dir / "Pref One.flac", 220, 2.0, {"title": "Pref One", "artist": "Pref Artist"})
    _tone(ffmpeg, ui_pref_dir / "Pref Two.flac", 440, 2.0, {"title": "Pref Two", "artist": "Pref Artist"})
    _tone(ffmpeg, ui_pref_dir / "Pref Three.flac", 1800, 2.0, {"title": "Pref Three", "artist": "Pref Artist"})

    # 曲库文件夹层级/多选移动专用目录树（与 Album A 隔离，避免影响播放管理目录用例）
    lib_tree = ui / "Lib Tree"
    lib_parent = lib_tree / "Parent"
    lib_child = lib_parent / "Child"
    lib_child.mkdir(parents=True, exist_ok=True)
    shutil.copy2(track1, lib_parent / "Direct One.flac")
    shutil.copy2(track2, lib_parent / "Direct Two.wav")
    shutil.copy2(long_covered, lib_parent / "Direct Long.flac")
    shutil.copy2(track1, lib_child / "Nested Three.flac")
    # 超长元数据（曲名/艺术家/专辑）专用目录：验证曲库低频走马灯与码率/格式展示，
    # 不放进 Parent/Child，避免改变既有层级用例的曲目计数。
    lib_long = lib_tree / "Long Meta"
    lib_long.mkdir(parents=True, exist_ok=True)
    long_meta = lib_long / "Long Metadata.flac"
    _tone(ffmpeg, long_meta, 330, 1.0, {
        "title": ("Marquee Song — 这是一首名字特别长特别长需要横向滚动才能完整显示的超长曲目，"
                  "第一段中文与 Second Segment English Words 一起测试两行以上截断后的低频走马灯，"
                  "第三段继续补充足够多的超长文字 Third Part More Words To Guarantee Overflow Beyond Two Lines，"
                  "最后再来一段收尾文字确保曲名一定超过两行而不是刚好两行 A Very Long Song Title For Library Overflow"),
        "artist": ("Long Artist Name — 超长艺术家名称用来测试元数据单行省略与低频横向滚动展示效果，"
                   "第二个长段落继续增加长度 Second Long Artist Segment，"
                   "第三个长段落确保在宽窗口下也一定超过单行可见宽度 Third Long Artist Segment"),
        "album": ("Long Album Name — 超长专辑名称同样需要走马灯而不是直接截断看不见后半段，"
                  "Extended Remastered Deluxe Collector Edition With More Descriptive Words，"
                  "再补充一段专辑说明文字确保横向滚动距离足够明显而不是只差几个像素"),
        "track": "9", "date": "2019", "composer": "Long Composer",
        "genre": "Test Genre",
    })

    # AIFF / AIFF-C 多编码素材（振幅包络变化明显，便于验证真实波形峰值而非全平）
    aiff_dir = api / "aiff"
    aiff_dir.mkdir(parents=True, exist_ok=True)
    aiff_specs = [
        ("s16", aiff_dir / "AIFF 16bit BE.aif", "pcm_s16be"),
        ("s32", aiff_dir / "AIFF 32bit BE.aif", "pcm_s32be"),
        ("f32", aiff_dir / "AIFC float32.aif", "pcm_f32be"),
        ("sowt", aiff_dir / "AIFC sowt LE.aiff", "pcm_s16le"),
    ]
    for _k, _p, _codec in aiff_specs:
        _ffmpeg(
            ffmpeg, "-f", "lavfi", "-i",
            "aevalsrc='0.5*sin(2*PI*330*t)*(0.3+0.7*abs(sin(2*PI*2.5*t)))':s=44100:d=2.4",
            "-c:a", _codec, str(_p),
        )

    # 无内嵌封面、但所在目录有 cover.jpg 的曲目目录：验证前端目录封面二次回退
    art_plain_dir = ui / "Folder Art Set"
    art_plain_dir.mkdir(parents=True, exist_ok=True)
    _tone(ffmpeg, art_plain_dir / "Folder Art Plain.flac", 392, 2.5, {"title": "Folder Art Plain", "artist": "Art Test"})
    shutil.copy2(cover, art_plain_dir / "cover.jpg")

    return {
        "root": str(root),
        "api_root": f"local:{api}",
        "ui_root": f"local:{ui}",
        "api_in": f"local:{api / 'in'}",
        "pref_dir": f"local:{pref}",
        "pref_like_a": f"local:{pref_like_a}",
        "pref_like_b": f"local:{pref_like_b}",
        "pref_like_c": f"local:{pref_like_c}",
        "pref_like_d": f"local:{pref_like_d}",
        "pref_dislike_a": f"local:{pref_dislike_a}",
        "pref_dislike_b": f"local:{pref_dislike_b}",
        "pref_dislike_c": f"local:{pref_dislike_c}",
        "pref_dislike_d": f"local:{pref_dislike_d}",
        "pref_archive": f"local:{pref_archive}",
        "album_a": f"local:{api / 'in' / 'Album A'}",
        "album_b": f"local:{api / 'in' / 'Album B'}",
        "cover_only": f"local:{api / 'in' / 'Cover Only'}",
        "track1": f"local:{track1}",
        "track2": f"local:{track2}",
        "covered": f"local:{covered}",
        "cover_jpg": f"local:{cover}",
        "ops": f"local:{api / 'ops'}",
        "out": f"local:{api / 'out'}",
        "work": f"local:{api / 'work'}",
        "tasks": f"local:{api / 'tasks'}",
        "ui_album_a": f"local:{ui / 'Album A'}",
        "ui_album_b": f"local:{ui / 'Album B'}",
        "ui_long": f"local:{ui / 'Album A' / 'A Long Tone Cover.flac'}",
        "ui_track1": f"local:{ui / 'Album A' / 'Track One.flac'}",
        "ui_covered": f"local:{ui / 'Album B' / 'Track With Cover.flac'}",
        "ui_track2": f"local:{ui / 'Album A' / 'Track Two.wav'}",
        "ui_trash": f"local:{ui / 'Trash'}",
        "ui_convert_in": f"local:{ui / 'Convert In'}",
        "ui_out": f"local:{ui / 'out'}",
        "ui_delete_me": f"local:{ui / 'Trash' / 'Delete Me.flac'}",
        "ui_convert_track": f"local:{ui / 'Convert In' / 'Track To Convert.flac'}",
        "ui_pref_dir": f"local:{ui_pref_dir}",
        "ui_pref_one": f"local:{ui_pref_dir / 'Pref One.flac'}",
        "ui_lib_tree": f"local:{lib_tree}",
        "ui_lib_parent": f"local:{lib_parent}",
        "ui_lib_child": f"local:{lib_child}",
        "ui_lib_direct_one": f"local:{lib_parent / 'Direct One.flac'}",
        "ui_lib_direct_two": f"local:{lib_parent / 'Direct Two.wav'}",
        "ui_lib_direct_long": f"local:{lib_parent / 'Direct Long.flac'}",
        "ui_lib_nested": f"local:{lib_child / 'Nested Three.flac'}",
        "ui_lib_long_dir": f"local:{lib_long}",
        "ui_lib_long_meta": f"local:{long_meta}",
        "aiff_dir": f"local:{aiff_dir}",
        "aiff_s16": f"local:{aiff_dir / 'AIFF 16bit BE.aif'}",
        "aiff_s32": f"local:{aiff_dir / 'AIFF 32bit BE.aif'}",
        "aiff_f32": f"local:{aiff_dir / 'AIFC float32.aif'}",
        "aiff_sowt": f"local:{aiff_dir / 'AIFC sowt LE.aiff'}",
        "folder_art_dir": f"local:{art_plain_dir}",
        "folder_art_track": f"local:{art_plain_dir / 'Folder Art Plain.flac'}",
    }
