"""Cloud-side API regression suite for Audio-CPM.

Run through run_cloud_suite.py; it starts the real Starlette backend with an
isolated AC2_ROOT/AC2_DATA_DIR.  The suite only deals with fixture files
below that temporary root.

Coverage is intentionally broad, but these are contract/smoke tests: they
exercise every API route family and the main task pipeline, not every
combinatorial UI state.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import struct
import time
import re
import wave
from pathlib import Path
from typing import Any, Dict, Optional

import httpx


class CheckFailure(AssertionError):
    pass


class ApiRegression:
    def __init__(self, base_url: str, fixture: Dict[str, str], timeout: float = 30.0):
        self.base = base_url.rstrip("/")
        self.fx = fixture
        self.client = httpx.Client(base_url=self.base, timeout=timeout)
        self.results = []
        self.task_ids = []

    # ---------- reporting ----------
    def ok(self, name: str, detail: str = ""):
        self.results.append({"name": name, "ok": True, "detail": detail})

    def fail(self, name: str, detail: str):
        self.results.append({"name": name, "ok": False, "detail": detail})

    def check(self, name: str, fn):
        try:
            detail = fn() or ""
            if isinstance(detail, dict):
                detail = json.dumps(detail, ensure_ascii=False)[:300]
            self.ok(name, str(detail))
        except Exception as exc:
            self.fail(name, f"{type(exc).__name__}: {exc}")

    def require(self, cond: bool, msg: str):
        if not cond:
            raise CheckFailure(msg)

    # ---------- request helpers ----------
    def get(self, url: str, **kw):
        return self.client.get(url, **kw)

    def post(self, url: str, payload: Any = None):
        return self.client.post(url, json=payload if payload is not None else {})

    def jget(self, url: str, **kw):
        r = self.get(url, **kw)
        self.require(r.status_code == 200, f"GET {url} -> {r.status_code}: {r.text[:160]}")
        try:
            return r.json()
        except Exception as exc:
            raise CheckFailure(f"GET {url} is not JSON: {exc}; {r.text[:160]}")

    def jpost(self, url: str, payload: Any = None):
        r = self.post(url, payload)
        self.require(r.status_code == 200, f"POST {url} -> {r.status_code}: {r.text[:160]}")
        try:
            return r.json()
        except Exception as exc:
            raise CheckFailure(f"POST {url} is not JSON: {exc}; {r.text[:160]}")

    @staticmethod
    def local_path(ref: str) -> str:
        return ref[6:] if ref.startswith("local:") else ref

    def wait_task(self, task_id: str, timeout: float = 90.0) -> Dict[str, Any]:
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            last = self.jget(f"/api/task/{task_id}/status")
            if last.get("status") in ("done", "error", "cancelled", "interrupted"):
                return last
            time.sleep(0.15)
        raise CheckFailure(f"task {task_id} did not finish in {timeout}s: {last}")

    def start_task(self, payload: Dict[str, Any]) -> str:
        out = self.jpost("/api/start", payload)
        tid = out.get("task_id")
        self.require(bool(tid), f"/api/start did not return task_id: {out}")
        self.task_ids.append(tid)
        return tid

    # ---------- static / capabilities / roots ----------
    def test_static_and_capabilities(self):
        def static():
            r = self.get("/")
            self.require(r.status_code == 200, f"/ -> {r.status_code}")
            self.require("Audio-CPM" in r.text and "<html" in r.text.lower(), "index.html not served")
            return f"{len(r.text)} bytes"
        self.check("static frontend is served", static)

        def caps():
            d = self.jget("/api/capabilities")
            self.require(d.get("ffmpeg") is True, f"ffmpeg unavailable: {d}")
            self.require(d.get("android") is False, "cloud host unexpectedly reports android")
            self.require(isinstance(d.get("formats"), list) and d["formats"], "no output formats")
            return {"formats": d["formats"], "mode": d.get("mode")}
        self.check("capabilities + ffmpeg formats", caps)

        def roots():
            d = self.jget("/api/roots")
            roots = d.get("roots") or []
            local = next((x for x in roots if x.get("id") == "local"), None)
            self.require(local is not None, f"no local root: {roots}")
            self.require(local.get("root") == self.fx["root"], f"root mismatch: {local}")
            self.require("browse" in (local.get("caps") or []), f"caps: {local}")
            return f"{len(roots)} root(s)"
        self.check("local root and capability metadata", roots)

        def sources():
            d = self.jget("/api/storage/sources")
            srcs = d.get("sources") or []
            self.require(any(s.get("id") == "local" for s in srcs), f"sources: {srcs}")
            return f"{len(srcs)} source(s)"
        self.check("storage sources list", sources)

    # ---------- browse / tree / metadata ----------
    def test_browse_and_metadata(self):
        def browse_root():
            d = self.jget("/api/browse", params={"path": self.fx["root"]})
            names = [x["name"] for x in (d.get("dirs") or [])]
            self.require("api" in names and "ui" in names, f"root dirs: {names}")
            return names
        self.check("browse root directory listing", browse_root)

        def browse_album():
            d = self.jget("/api/browse", params={"path": self.fx["album_a"]})
            files = d.get("files") or []
            names = {x["name"]: x for x in files}
            self.require("Track One.flac" in names and "Track Two.wav" in names, f"files: {list(names)}")
            self.require(names["Track One.flac"]["type"] == "media", "flac type")
            self.require("cover.jpg" in names and names["cover.jpg"]["type"] == "image", "jpg type")
            self.require(d.get("cover", "").startswith("/api/image?path="), f"cover: {d.get('cover')}")
            self.require(all(x.get("size", 0) > 0 for x in files), "zero-size fixture")
            return list(names)
        self.check("browse audio/image metadata", browse_album)

        def folder_cover():
            # 有图片：用目录内第一张图片；没有图片：回落第一个音频的内嵌封面。
            r = self.get("/api/folder_cover", params={"path": self.fx["album_a"]})
            self.require(r.status_code in (302, 307), f"image folder cover status: {r.status_code}")
            loc = r.headers.get("location", "")
            self.require(loc.startswith("/api/image?path="), f"image folder cover: {loc}")
            r = self.get("/api/folder_cover", params={"path": self.fx["cover_only"]})
            self.require(r.status_code in (302, 307), f"audio folder cover status: {r.status_code}")
            loc = r.headers.get("location", "")
            self.require(loc.startswith("/api/thumb?path="), f"audio folder cover: {loc}")
            r2 = self.get(loc)
            self.require(r2.status_code == 200, f"audio folder thumb: {r2.status_code}")
            empty = self.get("/api/folder_cover", params={"path": self.fx["out"]})
            self.require(empty.status_code == 404, f"empty folder cover: {empty.status_code}")
            return "/api/image + /api/thumb fallback"
        self.check("folder cover prefers image then audio embedded cover", folder_cover)

        def browse_missing_falls_back():
            # The backend deliberately falls back to DEFAULT_ROOT for a missing
            # directory; it must not return a half-empty response.
            d = self.jget("/api/browse", params={"path": "local:/definitely/not/here"})
            self.require(d.get("path") == f"local:{self.fx['root']}", f"fallback path: {d.get('path')}")
            return d.get("path")
        self.check("browse missing path falls back to root", browse_missing_falls_back)

        def tree():
            d = self.jget("/api/tree", params={"path": self.fx["root"]})
            children = {x["name"]: x for x in (d.get("children") or [])}
            self.require("api" in children and "ui" in children, f"tree: {children}")
            self.require(children["api"].get("path", "").startswith("local:"), "tree path prefix")
            return list(children)
        self.check("tree root and child paths", tree)

        def tree_missing():
            r = self.get("/api/tree", params={"path": "local:/definitely/not/here"})
            self.require(r.status_code == 400, f"missing tree -> {r.status_code}")
        self.check("tree missing directory gives 400", tree_missing)

        def probe():
            d = self.jget("/api/probe_file", params={"path": self.fx["track1"]})
            self.require(d.get("format", {}).get("format_name") == "flac", f"probe: {d.get('format')}")
            self.require(abs(float(d["format"]["duration"]) - 2.0) < 0.2, f"duration: {d['format'].get('duration')}")
            self.require(d.get("tags", {}).get("title") == "Track One", f"tags: {d.get('tags')}")
            return d.get("format", {}).get("format_name")
        self.check("probe FLAC tags and duration", probe)

        def probe_cover():
            d = self.jget("/api/probe_file", params={"path": self.fx["covered"]})
            self.require(d.get("has_cover") is True, f"has_cover: {d.get('has_cover')}")
            return d.get("has_cover")
        self.check("probe embedded cover", probe_cover)

        def probe_missing():
            r = self.get("/api/probe_file", params={"path": "local:/definitely/not/here.flac"})
            self.require(r.status_code == 404, f"missing probe -> {r.status_code}")
        self.check("probe missing file gives 404", probe_missing)

        def edit_tags():
            src = Path(self.local_path(self.fx["tasks"])) / "Track One.flac"
            dst = Path(self.local_path(self.fx["work"])) / "Edit Me.flac"
            dst.write_bytes(src.read_bytes())
            out = self.jpost("/api/edit_tags", {
                "path": f"local:{dst}", "tags": {"title": "Edited Title", "genre": "Test"},
            })
            self.require(out.get("ok") is True, f"edit_tags: {out}")
            probe = self.jget("/api/probe_file", params={"path": f"local:{dst}"})
            self.require(probe.get("tags", {}).get("title") == "Edited Title", f"tags after edit: {probe.get('tags')}")
            return "title/genre written"
        self.check("edit tags writes and reads back", edit_tags)

    # ---------- media ----------
    def test_media(self):
        def image():
            r = self.get("/api/image", params={"path": self.fx["cover_jpg"]})
            self.require(r.status_code == 200, f"image -> {r.status_code}")
            self.require(r.headers.get("content-type", "").startswith("image/"), f"content-type: {r.headers.get('content-type')}")
            self.require(len(r.content) > 100, "empty image")
            return r.headers.get("content-type")
        self.check("serve local image", image)

        def image_reject():
            p = Path(self.local_path(self.fx["album_b"])) / "readme.txt"
            r = self.get("/api/image", params={"path": f"local:{p}"})
            self.require(r.status_code == 400, f"non-image -> {r.status_code}")
        self.check("image rejects non-image", image_reject)

        def thumb_cover():
            r = self.get("/api/thumb", params={"path": self.fx["covered"], "size": "96"})
            self.require(r.status_code == 200, f"thumb -> {r.status_code}")
            self.require(len(r.content) > 100, "empty thumb")
            return f"{len(r.content)} bytes"
        self.check("embedded cover thumbnail", thumb_cover)

        def cover_no_cover():
            r = self.get("/api/cover", params={"path": self.fx["track1"]})
            self.require(r.status_code == 404, f"no cover -> {r.status_code}")
        self.check("cover endpoint 404 without cover", cover_no_cover)

        def waveform():
            d = self.jget("/api/waveform", params={"path": self.fx["track1"], "buckets": "32"})
            self.require(d.get("buckets") == 32 and len(d.get("peaks") or []) == 32, f"waveform: {d.get('buckets')}")
            self.require(int(d.get("durationMs") or 0) > 1000, f"durationMs: {d.get('durationMs')}")
            return f"{len(d['peaks'])} peaks, {d['ms']} ms"
        self.check("waveform peaks and duration", waveform)

        def waveform_aiff_multi():
            out = []
            for key in ("aiff_s16", "aiff_s32", "aiff_f32", "aiff_sowt"):
                d = self.jget("/api/waveform", params={"path": self.fx[key], "buckets": "160"})
                peaks = d.get("peaks") or []
                self.require(len(peaks) == 160, f"{key}: expected 160 peaks, got {len(peaks)} ({d})")
                self.require(int(d.get("durationMs") or 0) > 2000, f"{key}: durationMs {d.get('durationMs')}")
                self.require(max(peaks) >= 0.6 and (max(peaks) - min(peaks)) > 0.15,
                             f"{key}: peaks look empty/flat min={min(peaks)} max={max(peaks)}")
                out.append(f"{key}:{d.get('ms', '?')}ms")
            return "AIFF s16/s32/fl32/sowt all decoded: " + ", ".join(out)
        self.check("AIFF multi-codec waveform (s16/s32/fl32/sowt)", waveform_aiff_multi)

        def folder_cover_plain_track():
            # 无内嵌封面曲目 /api/thumb 404，但 /api/folder_cover 应返回目录 cover.jpg 图
            th = self.get("/api/thumb", params={"path": self.fx["folder_art_track"], "size": "96"})
            self.require(th.status_code == 404, f"expected 404 embedded thumb, got {th.status_code}")
            r = self.client.get("/api/folder_cover", params={"path": self.fx["folder_art_dir"]}, follow_redirects=True)
            self.require(r.status_code == 200 and r.headers.get("content-type", "").startswith("image/"),
                         f"folder_cover fallback failed: {r.status_code} {r.headers.get('content-type')}")
            return f"thumb 404 -> folder_cover 200 ({len(r.content)}B)"
        self.check("folder cover fallback for track without embedded cover", folder_cover_plain_track)

        def stream_full():
            r = self.get("/api/stream", params={"path": self.fx["track1"]})
            self.require(r.status_code == 200, f"stream -> {r.status_code}")
            self.require(len(r.content) > 1000, "stream too small")
            self.require("audio/" in r.headers.get("content-type", ""), f"content-type: {r.headers.get('content-type')}")
            return f"{len(r.content)} bytes, {r.headers.get('content-type')}"
        self.check("stream full audio", stream_full)

        def stream_range():
            r = self.get("/api/stream", params={"path": self.fx["track1"]}, headers={"Range": "bytes=0-99"})
            self.require(r.status_code == 206, f"range -> {r.status_code}")
            self.require(len(r.content) == 100, f"range length: {len(r.content)}")
            self.require(r.headers.get("content-range", "").startswith("bytes 0-99/"), f"content-range: {r.headers.get('content-range')}")
            return r.headers.get("content-range")
        self.check("stream HTTP Range", stream_range)

        def play_missing():
            d = self.jpost("/api/play", {"path": "local:/definitely/not/here.flac"})
            self.require(d.get("status") == "error", f"play missing: {d}")
        self.check("external play missing file is handled", play_missing)

        def play_outside():
            d = self.jpost("/api/play", {"path": "local:/etc/passwd"})
            self.require(d.get("status") == "blocked", f"play outside: {d}")
        self.check("external play blocks non-public path", play_outside)

    # ---------- filesystem ----------
    def test_filesystem(self):
        work = self.local_path(self.fx["work"])

        def mkdir():
            d = self.jpost("/api/mkdir", {"parent": self.fx["work"], "name": "newdir"})
            self.require(d.get("ok") is True, f"mkdir: {d}")
            self.require(Path(work, "newdir").is_dir(), "mkdir not on disk")
            dup = self.jpost("/api/mkdir", {"parent": self.fx["work"], "name": "newdir"})
            self.require(dup.get("ok") is False and "exists" in dup.get("error", ""), f"mkdir duplicate: {dup}")
            bad = self.jpost("/api/mkdir", {"parent": self.fx["work"], "name": "../x"})
            self.require(bad.get("ok") is False, f"mkdir invalid: {bad}")
            return "created + duplicate rejected"
        self.check("mkdir validation and duplicate", mkdir)

        def rmdir():
            d = self.jpost("/api/rmdir", {"path": f"local:{Path(work, 'newdir')}"})
            self.require(d.get("ok") is True, f"rmdir: {d}")
            self.require(not Path(work, "newdir").exists(), "rmdir left directory")
        self.check("rmdir empty directory", rmdir)

        def rename_dir():
            parent = Path(work, "rename_parent")
            parent.mkdir()
            d = self.jpost("/api/rename_dir", {"path": f"local:{parent}", "new_name": "renamed"})
            self.require(d.get("ok") is True, f"rename: {d}")
            self.require(d.get("path") == f"local:{Path(work, 'renamed')}", f"rename path: {d.get('path')}")
            self.require(Path(work, "renamed").is_dir(), "renamed directory absent")
            return d.get("path")
        self.check("rename directory", rename_dir)

        def copy_skip_rename():
            copy_src = Path(self.local_path(self.fx["ops"])) / "Copy Me.flac"
            out = Path(self.local_path(self.fx["out"]))
            first = self.jpost("/api/copy", {
                "sources": [f"local:{copy_src}"], "target": self.fx["out"], "conflict": "skip",
            })
            self.require(first.get("moved") == 1, f"copy: {first}")
            self.require((out / "Copy Me.flac").exists(), "copied file absent")
            second = self.jpost("/api/copy", {
                "sources": [f"local:{copy_src}"], "target": self.fx["out"], "conflict": "skip",
            })
            self.require(second.get("skipped") == 1 and second.get("failed") == 0, f"skip: {second}")
            third = self.jpost("/api/copy", {
                "sources": [f"local:{copy_src}"], "target": self.fx["out"], "conflict": "rename",
            })
            self.require(third.get("moved") == 1, f"rename: {third}")
            self.require((out / "Copy Me_1.flac").exists(), "renamed copy absent")
            return "copy + skip + rename"
        self.check("copy conflict policies", copy_skip_rename)

        def move_file():
            src = Path(self.local_path(self.fx["ops"])) / "Move Me.flac"
            target = Path(work, "move_target")
            target.mkdir(exist_ok=True)
            d = self.jpost("/api/move", {
                "sources": [f"local:{src}"], "target": f"local:{target}", "conflict": "skip",
            })
            self.require(d.get("moved") == 1, f"move: {d}")
            self.require(not src.exists() and (target / "Move Me.flac").exists(), "move did not move")
            return "source removed, target exists"
        self.check("move file", move_file)

        def move_target_resolver():
            # 真机问题：目录明明存在，但 /api/move 的 isdir 校验失败。
            # 这里覆盖大小写差异、名称首尾空白与诊断信息，防止再退化成一句无信息的 400。
            src_dir = Path(self.local_path(self.fx["ops"]))
            target = Path(work, "Giant Apes Music")
            target.mkdir(exist_ok=True)
            wrong_case = f"local:{Path(work, 'giant apes music')}"
            src = Path(self.local_path(self.fx["ops"])) / "Case Move.flac"
            src.write_bytes(b"abc")
            d = self.jpost("/api/move", {"sources": [f"local:{src}"], "target": wrong_case, "conflict": "skip"})
            self.require(d.get("moved") == 1 and (target / "Case Move.flac").exists(), f"fuzzy target: {d}")
            # 首尾空白
            src2 = src_dir / "Space Move.flac"
            src2.write_bytes(b"abc")
            d2 = self.jpost("/api/move", {"sources": [f"local:{src2}"], "target": f"local:{target} ", "conflict": "skip"})
            self.require(d2.get("moved") == 1 and (target / "Space Move.flac").exists(), f"space target: {d2}")
            # 真正不存在时返回 400，且错误里带排查信息（路径/父目录/errno 至少一项）
            missing = Path(work, "definitely-missing-dir")
            r = self.post("/api/move", {"sources": [f"local:{target / 'Case Move.flac'}"],
                                       "target": f"local:{missing}", "conflict": "skip"})
            self.require(r.status_code == 400, f"missing target status: {r.status_code}")
            text = r.text
            self.require("目标目录不存在" in text and any(k in text for k in ("路径不存在", "stat", "父目录")),
                         f"missing target detail: {text}")
            return "case/space variants resolved; missing target keeps diagnostic detail"
        self.check("move target path resolver + diagnostics", move_target_resolver)

        def move_into_self():
            Path(work, "move_target", "nested").mkdir(exist_ok=True)
            d = self.jpost("/api/move", {
                "sources": [self.fx["work"]], "target": f"local:{Path(work, 'move_target', 'nested')}",
                "conflict": "skip",
            })
            results = d.get("results") or []
            self.require(results and results[0].get("status") == "error" and results[0].get("reason") == "into_self",
                        f"into_self: {d}")
        self.check("move directory into itself is rejected", move_into_self)

        def delete():
            p = Path(self.local_path(self.fx["ops"])) / "Delete Me.flac"
            missing = Path(work) / "not-here.flac"
            d = self.jpost("/api/delete", {"paths": [f"local:{p}", f"local:{missing}"]})
            self.require(d.get("deleted") == 1 and d.get("failed") == 1, f"delete: {d}")
            self.require(not p.exists(), "delete left file")
            not_found = (d.get("results") or [])[1]
            self.require(not_found.get("reason") == "not_found", f"missing delete: {not_found}")
            return d
        self.check("delete existing + missing", delete)

        def rmdir_nonempty():
            d = self.jpost("/api/rmdir", {"path": f"local:{Path(work, 'move_target')}"})
            self.require(d.get("ok") is False and d.get("error") == "目录非空", f"rmdir nonempty: {d}")
        self.check("rmdir non-empty directory rejected", rmdir_nonempty)

    # ---------- storage sources ----------
    def test_storage_sources(self):
        def save_local():
            d = self.jpost("/api/storage/sources", {
                "id": "testlocal", "kind": "local", "name": "Test Local", "root": self.local_path(self.fx["work"]),
            })
            self.require(d.get("ok") is True, f"save source: {d}")
            roots = d.get("roots") or []
            self.require(any(r.get("id") == "testlocal" for r in roots), f"roots: {roots}")
            invalid = self.post("/api/storage/sources", {
                "id": "../bad", "kind": "local", "name": "Bad", "root": "/tmp",
            })
            self.require(invalid.status_code == 400, f"invalid source accepted: {invalid.status_code}: {invalid.text[:120]}")
            return "testlocal added"
        self.check("save local source and validate id", save_local)

        def test_bad_dav():
            d = self.jpost("/api/storage/test", {"url": "http://127.0.0.1:1/no-such-dav", "verify": False})
            self.require(d.get("ok") is False and d.get("error"), f"bad dav: {d}")
            return d.get("error", "")[:120]
        self.check("WebDAV connection failure is reported", test_bad_dav)

        def delete_source():
            d = self.jpost("/api/storage/sources/delete", {"id": "testlocal"})
            self.require(d.get("ok") is True, f"delete source: {d}")
            protected = self.post("/api/storage/sources/delete", {"id": "local"})
            self.require(protected.status_code == 400, f"local source deletion not blocked: {protected.status_code}")
            return "custom deleted; local protected"
        self.check("delete source and protect local", delete_source)

    # ---------- library ----------
    def test_library(self):
        def configure_and_scan():
            out = self.jpost("/api/library/config", {"dirs": [self.fx["album_a"]]})
            self.require(out.get("ok") is True, f"library config: {out}")
            self.require(out.get("dirs") == [self.local_path(self.fx["album_a"])],
                         f"library dir normalization: {out.get('dirs')}")
            started = self.jpost("/api/library/scan", {})
            self.require(started.get("ok") is True, f"library scan start: {started}")
            deadline = time.time() + 30
            state = None
            while time.time() < deadline:
                state = self.jget("/api/library/state")
                if not state.get("scanning"):
                    break
                time.sleep(0.1)
            self.require(state and not state.get("scanning"), f"library scan did not finish: {state}")
            self.require(state.get("count") == 2, f"library count: {state.get('count')} / {state}")
            self.require(state.get("lastScan", 0) > 0, f"last scan missing: {state}")
            return f"{state['count']} tracks, {state.get('dbBytes')} bytes"
        self.check("library selected-directory scan", configure_and_scan)

        def search_by_fields():
            rows = self.jget("/api/library/search", params={"q": "Track", "fields": "title"})
            self.require(rows.get("ok") is True and rows.get("total") == 2, f"title search: {rows}")
            rows = self.jget("/api/library/search", params={"q": "Test Artist", "fields": "artist"})
            self.require(rows.get("total") == 1, f"artist search: {rows}")
            rows = self.jget("/api/library/search", params={"q": "2026", "fields": "year"})
            self.require(rows.get("total") == 1, f"year search: {rows}")
            rows = self.jget("/api/library/search", params={"q": "Album A", "fields": "folder"})
            self.require(rows.get("total") == 2, f"folder search: {rows}")
            rows = self.jget("/api/library/search", params={"q": "Test Composer", "fields": "composer"})
            self.require(rows.get("total") == 1, f"composer search: {rows}")
            return "title/artist/year/folder/composer"
        self.check("library metadata-field search", search_by_fields)

        def browse_dirs():
            roots = self.jget("/api/library/browse")
            self.require(roots.get("ok") is True, f"library browse roots: {roots}")
            self.require(roots.get("path") == "" and len(roots.get("dirs") or []) == 1,
                         f"library browse root list: {roots}")
            root = roots["dirs"][0]
            self.require(root.get("path") == self.fx["album_a"],
                         f"library browse root path: {root}")
            self.require(root.get("count") == 2, f"library browse root count: {root}")
            d = self.jget("/api/library/browse", params={"path": root["path"]})
            self.require(d.get("ok") is True, f"library browse album: {d}")
            self.require(d.get("path") == self.fx["album_a"] and d.get("parent") == "",
                         f"library browse album path/parent: {d}")
            tracks = d.get("tracks") or []
            self.require(len(tracks) == 2 and not (d.get("dirs") or []),
                         f"library browse album content: {d}")
            self.require(tracks[0].get("name") == "Track One.flac",
                         f"library browse track order: {[t.get('name') for t in tracks]}")
            outside = self.jget("/api/library/browse", params={"path": self.fx["ui_root"]})
            self.require(outside.get("ok") is False, f"library browse outside root: {outside}")
            return f"{root.get('count')} tracks / roots {len(roots['dirs'])}"
        self.check("library browse stays inside selected dirs", browse_dirs)

        def album_page():
            d = self.jget("/api/library/album", params={"path": self.fx["track1"]})
            self.require(d.get("ok") is True and d.get("album") == "Test Album", f"album: {d}")
            tracks = d.get("tracks") or []
            # Track Two.wav 的 RIFF INFO 标签当前读不到，曲库里 album/artist 为空；
            # 按 album+artist 精确查询时不能把同目录的无标签音频混进来。
            self.require(len(tracks) == 1 and tracks[0].get("name") == "Track One.flac",
                         f"album tracks: {[t.get('name') for t in tracks]}")
            self.require(tracks[0].get("album") == "Test Album" and
                         tracks[0].get("artist") == "Test Artist",
                         f"album query metadata: {tracks[0]}")
            return f"{d.get('album')} / {len(tracks)} matching track"
        self.check("library album aggregation by album+artist", album_page)

        def album_unindexed_rejected():
            d = self.jget("/api/library/album", params={"path": self.fx["covered"]})
            self.require(d.get("ok") is False and d.get("error"),
                         f"unindexed album should be rejected: {d}")
            missing = self.jget("/api/library/album", params={"path": "local:/definitely-missing"})
            self.require(missing.get("ok") is False and missing.get("error"),
                         f"missing album should be soft failure: {missing}")
            return "unindexed tracks do not fall back to same-directory audio"
        self.check("library album requires indexed album+artist", album_unindexed_rejected)

        def incremental_scan():
            before = self.jget("/api/library/state")
            started = self.jpost("/api/library/scan", {})
            self.require(started.get("ok") is True, f"incremental start: {started}")
            deadline = time.time() + 20
            while time.time() < deadline:
                state = self.jget("/api/library/state")
                if not state.get("scanning"):
                    break
                time.sleep(0.1)
            self.require(state.get("count") == 2, f"incremental count: {state}")
            self.require(state.get("progress", {}).get("added", 1) == 0,
                         f"unchanged files re-added: {state.get('progress')}")
            self.require(state.get("lastScan", 0) >= before.get("lastScan", 0),
                         "last scan timestamp did not advance")
            return f"no-op incremental, {state.get('progress', {}).get('updated', 0)} updated"
        self.check("library incremental scan skips unchanged files", incremental_scan)

        def metadata_overlay_local_only():
            import hashlib
            t1 = Path(self.local_path(self.fx["track1"]))
            t2 = Path(self.local_path(self.fx["track2"]))
            # Track Two.wav 没有可读内嵌标签：曲库按文件名/目录给出待确认元数据
            pend = self.jget("/api/library/metadata/pending", params={"limit": 50})
            self.require(pend.get("ok") is True, f"metadata pending: {pend}")
            p_paths = [str(x.get("path") or "") for x in (pend.get("tracks") or [])]
            self.require(str(t2) in p_paths, f"filename-inferred track should await confirmation: {p_paths}")
            conf = self.jpost("/api/library/metadata/confirm", {"paths": [str(t2)]})
            self.require(conf.get("ok") is True and int(conf.get("confirmed") or 0) >= 1,
                         f"metadata confirm: {conf}")
            pend2 = self.jget("/api/library/metadata/pending", params={"limit": 50})
            p2 = [str(x.get("path") or "") for x in (pend2.get("tracks") or [])]
            self.require(str(t2) not in p2, f"confirmed track still pending: {p2}")

            h0 = hashlib.sha256(t1.read_bytes()).hexdigest()
            out = self.jpost("/api/edit_tags", {"path": f"local:{t1}",
                                                "tags": {"title": "Local Overlay Title", "artist": ""}})
            self.require(out.get("ok") is True and out.get("localOnly") is True,
                         f"edit_tags should be local-only: {out}")
            h1 = hashlib.sha256(t1.read_bytes()).hexdigest()
            self.require(h0 == h1, "local metadata edit must not rewrite audio file bytes")
            probe = self.jget("/api/probe_file", params={"path": f"local:{t1}"})
            self.require(probe.get("tags", {}).get("title") == "Local Overlay Title"
                         and "artist" not in probe.get("tags", {}),
                         f"overlay readback/tombstone failed: {probe.get('tags')}")
            rows = self.jget("/api/library/search", params={"q": "Local Overlay", "fields": "title"})
            self.require(rows.get("total") == 1 and (rows.get("tracks") or [{}])[0].get("metadataSource") == "manual",
                         f"library search should reflect local overlay: {rows}")
            back = self.jpost("/api/edit_tags", {"path": f"local:{t1}",
                                                 "tags": {"title": "Track One", "artist": "Test Artist"}})
            self.require(back.get("ok") is True, f"restore overlay: {back}")
            probe2 = self.jget("/api/probe_file", params={"path": f"local:{t1}"})
            self.require(probe2.get("tags", {}).get("title") == "Track One"
                         and probe2.get("tags", {}).get("artist") == "Test Artist",
                         f"overlay restore failed: {probe2.get('tags')}")
            return "pending confirm + local-only edit/tombstone + library sync, file bytes unchanged"
        self.check("metadata overlay stays local (pending confirm, edit, clear, search sync)", metadata_overlay_local_only)

        def upgrade_migration_resets_model_cache_state():
            # 模拟 0.12.x 老库：semantic_pipeline_version 仍是 YAMNet 时代；升级启动应清模型/缓存、
            # 保留打星/不喜欢/embedding、清训练游标并写 upgrade_retrain_pending。
            import subprocess, sys, tempfile, json as _json
            repo = str(Path(__file__).resolve().parents[3])
            seed = (
                "import sys, sqlite3, time; sys.path.insert(0, %r);\n"
                "from backend import preference; preference._init_db();\n"
                "c = sqlite3.connect(%r); now = time.time();\n"
                "c.execute(\"INSERT INTO feedback_events(fingerprint,action,rating,path,title,artist,album,source,created_at) VALUES('F1','like',5,'/tmp/a.flac','T','A','Al','ui',?)\", (now,));\n"
                "c.execute(\"INSERT INTO embeddings(fingerprint,encoder,dim,vec,profile,created_at) VALUES('F1','e',851,?, '{}', ?)\", (b'x', now));\n"
                "c.execute(\"INSERT INTO semantic_profiles(fingerprint,model,version,packed,created_at) VALUES('F1','musicnn','old',?,?)\", (b'x', now));\n"
                "c.execute(\"INSERT INTO models(id,version,encoder,weights,meta,summary_text,name,kind,status,train_tracks,updated_at,created_at) VALUES(1,'v','e','{}','{}','','old','main','published',1,?,?)\", (now, now));\n"
                "c.execute(\"INSERT INTO analysis_cache(cache_key,dir,include_subdirs,model_id,result,updated_at) VALUES('k','/tmp',1,1,'{}',?)\", (now,));\n"
                "c.execute(\"INSERT OR REPLACE INTO pref_meta(key,value) VALUES('semantic_pipeline_version','yamnet-embed-tflite-2')\");\n"
                "c.execute(\"INSERT OR REPLACE INTO pref_meta(key,value) VALUES('last_train_event_id','5')\");\n"
                "c.commit(); c.close()\n"
            )
            check = (
                "import sys, sqlite3, json; sys.path.insert(0, %r);\n"
                "from backend import preference; preference._init_db();\n"
                "c = sqlite3.connect(%r);\n"
                "counts = {t: c.execute('SELECT COUNT(*) FROM ' + t).fetchone()[0] for t in ('feedback_events','embeddings','semantic_profiles','models','analysis_cache')};\n"
                "meta = dict(c.execute('SELECT key,value FROM pref_meta').fetchall());\n"
                "print(json.dumps({'counts': counts, 'meta': meta}))\n"
            )
            with tempfile.TemporaryDirectory(prefix='ac2_mig_') as td:
                db = str(Path(td) / 'ac2_preference.db')
                env = dict(os.environ, AC2_DATA_DIR=td)
                r1 = subprocess.run([sys.executable, '-c', seed % (repo, db)], env=env,
                                    capture_output=True, text=True, timeout=30)
                self.require(r1.returncode == 0, f"seed old db failed: {r1.stderr[-400:]}")
                r2 = subprocess.run([sys.executable, '-c', check % (repo, db)], env=env,
                                    capture_output=True, text=True, timeout=30)
                self.require(r2.returncode == 0, f"migration run failed: {r2.stderr[-400:]}")
                out = _json.loads(r2.stdout.strip().splitlines()[-1])
            cts, meta = out["counts"], out["meta"]
            self.require(cts["feedback_events"] == 1 and cts["embeddings"] == 1,
                         f"migration must preserve feedback/embeddings: {cts}")
            self.require(cts["semantic_profiles"] == 0 and cts["models"] == 0 and cts["analysis_cache"] == 0,
                         f"migration must clear old models/semantic cache/analysis cache: {cts}")
            self.require(meta.get("semantic_pipeline_version") == "musicnn-dual-tflite-1"
                         and str(meta.get("upgrade_retrain_pending")).lower() == "true"
                         and "last_train_event_id" not in meta and "last_trained_at" not in meta,
                         f"migration metadata wrong: {meta}")
            return "old models/caches cleared, feedback kept, all-feedback pending retrain armed"

        self.check("upgrade migration clears old model/cache state and preserves feedback", upgrade_migration_resets_model_cache_state)

        def reject_invalid_dir():
            r = self.post("/api/library/config", {"dirs": ["local:/definitely-not-a-real-dir-xyz"]})
            self.require(r.status_code == 400, f"invalid dir accepted: {r.status_code}")
            return "invalid dir rejected"
        self.check("library rejects invalid directories", reject_invalid_dir)

    # ---------- tasks ----------
    def test_tasks(self):
        def preview():
            d = self.jpost("/api/tasks/rename-preview", {
                "path": self.fx["tasks"], "name_pattern": "{artist} - {title}", "limit": 10,
            })
            self.require(d.get("total", 0) >= 2, f"preview total: {d.get('total')}")
            self.require(all("new" in x for x in (d.get("items") or [])), f"preview items: {d.get('items')}")
            return d.get("items", [])[:3]
        self.check("rename preview", preview)

        def metadata_preview():
            d = self.jpost("/api/tasks/metadata-preview", {
                "path": self.fx["tasks"], "meta_mode": "filename",
                "filename_template": "auto", "limit": 10,
            })
            self.require(d.get("total", 0) >= 4, f"metadata preview total: {d.get('total')}")
            self.require(d.get("matched", 0) >= 4, f"metadata preview matched: {d.get('matched')}")
            self.require(d.get("template"), f"auto template not resolved: {d}")
            self.require(all(x.get("status") == "ok" for x in (d.get("items") or [])),
                         f"metadata preview errors: {d.get('items')}")
            fixed = self.jpost("/api/tasks/metadata-preview", {
                "path": self.fx["tasks"], "meta_mode": "fixed",
                "tags": {"genre": "Batch Genre"}, "limit": 3,
            })
            self.require(all((x.get("tags") or {}).get("genre") == "Batch Genre"
                             for x in (fixed.get("items") or [])), f"fixed preview: {fixed.get('items')}")
            return f"auto={d.get('template')} matched={d.get('matched')}/{d.get('total')}"
        self.check("metadata preview resolves friendly filename template", metadata_preview)

        def metadata_fixed_task():
            src = Path(self.local_path(self.fx["tasks"])) / "Track One.flac"
            dst = Path(self.local_path(self.fx["work"])) / "Meta Batch.flac"
            dst.write_bytes(src.read_bytes())
            tid = self.start_task({
                "task": "metadata", "path": self.fx["work"], "meta_mode": "fixed",
                "tags": {"genre": "Batch Genre", "comment": "Batch Comment"},
                "only_files": [f"local:{dst}"],
            })
            done = self.wait_task(tid)
            result = done.get("result") or {}
            self.require(done.get("status") == "done" and result.get("success") == 1,
                         f"metadata fixed task: {done}")
            probe = self.jget("/api/probe_file", params={"path": f"local:{dst}"})
            self.require(probe.get("tags", {}).get("genre") == "Batch Genre"
                         and probe.get("tags", {}).get("comment") == "Batch Comment",
                         f"metadata tags readback: {probe.get('tags')}")
            return "genre/comment written"
        self.check("metadata task writes fixed values", metadata_fixed_task)

        def metadata_filename_task():
            src = Path(self.local_path(self.fx["tasks"])) / "Track One.flac"
            dst = Path(self.local_path(self.fx["work"])) / "周杰伦 - 晴天.flac"
            dst.write_bytes(src.read_bytes())
            tid = self.start_task({
                "task": "metadata", "path": self.fx["work"], "meta_mode": "filename",
                "filename_template": "{artist} - {title}",
                "only_files": [f"local:{dst}"],
            })
            done = self.wait_task(tid)
            result = done.get("result") or {}
            self.require(done.get("status") == "done" and result.get("success") == 1,
                         f"metadata filename task: {done}")
            probe = self.jget("/api/probe_file", params={"path": f"local:{dst}"})
            tags = probe.get("tags", {})
            self.require(tags.get("artist") == "周杰伦" and tags.get("title") == "晴天",
                         f"metadata filename readback: {tags}")
            return "artist=周杰伦 title=晴天"
        self.check("metadata task extracts fields from filename template", metadata_filename_task)

        def convert():
            src = Path(self.local_path(self.fx["tasks"])) / "Track One.flac"
            tid = self.start_task({
                "task": "convert", "path": self.fx["tasks"], "format": "FLAC-16-44",
                "output_dir": self.fx["out"], "delete_source": False,
                "only_files": [f"local:{src}"],
            })
            done = self.wait_task(tid)
            self.require(done.get("status") == "done", f"convert status: {done}")
            result = done.get("result") or {}
            self.require(result.get("success") == 1 and result.get("failed") == 0, f"convert result: {result}")
            output = Path(result["files"][0].get("output") or "")
            self.require(output.is_file(), f"converted output missing: {output}")
            return f"{tid}: {output.name}"
        self.check("convert task completes", convert)

        def tags():
            src = Path(self.local_path(self.fx["tasks"])) / "Track Two.flac"
            tid = self.start_task({
                "task": "tags", "path": self.fx["tasks"], "name_pattern": "{artist} - {title}",
                "only_files": [f"local:{src}"],
            })
            done = self.wait_task(tid)
            self.require(done.get("status") == "done", f"tags status: {done}")
            result = done.get("result") or {}
            self.require(result.get("success") == 1 and result.get("failed") == 0, f"tags result: {result}")
            output = Path(result["files"][0].get("output") or "")
            self.require(output.is_file(), f"renamed file missing: {output}")
            # The legacy rename pipeline promotes composer into the artist field.
            self.require(output.name == "Test Composer - Track Two.flac", f"unexpected rename: {output.name}")
            return output.name
        self.check("tags/rename task with composer", tags)

        def tags_no_composer():
            src = Path(self.local_path(self.fx["tasks"])) / "No Composer.flac"
            tid = self.start_task({
                "task": "tags", "path": self.fx["tasks"], "name_pattern": "{artist} - {title}",
                "only_files": [f"local:{src}"],
            })
            done = self.wait_task(tid)
            result = done.get("result") or {}
            self.require(done.get("status") == "done" and result.get("success") == 1,
                        f"no-composer rename failed: {result}")
            output = result.get("files", [{}])[0].get("output") or ""
            self.require(Path(self.local_path(output)).is_file(), f"renamed file missing: {output}")
            self.require(" - " in Path(output).name, f"name pattern not applied: {output}")
            return Path(output).name
        self.check("tags/rename tolerates missing composer", tags_no_composer)

        def check_task():
            src = Path(self.local_path(self.fx["tasks"])) / "Track With Cover.flac"
            tid = self.start_task({
                "task": "check", "path": self.fx["tasks"], "format": "flac",
                "only_files": [f"local:{src}"],
            })
            done = self.wait_task(tid)
            self.require(done.get("status") == "done", f"check status: {done}")
            result = done.get("result") or {}
            self.require(result.get("total") == 1 and result.get("files"), f"check result: {result}")
            self.require(result["files"][0].get("has_cover") is True, "check did not see cover")
            return f"{result.get('total')} file checked"
        self.check("check tags task", check_task)

        def cover_task():
            src = Path(self.local_path(self.fx["tasks"])) / "Track One.flac"
            tid = self.start_task({
                "task": "cover", "path": self.fx["tasks"], "format": "flac",
                "cover_path": self.fx["cover_jpg"], "only_files": [f"local:{src}"],
            })
            done = self.wait_task(tid)
            self.require(done.get("status") == "done", f"cover status: {done}")
            result = done.get("result") or {}
            self.require(result.get("success") == 1 and result.get("failed") == 0, f"cover result: {result}")
            probe = self.jget("/api/probe_file", params={"path": f"local:{src}"})
            self.require(probe.get("has_cover") is True, "cover not embedded")
            image = self.get("/api/cover", params={"path": f"local:{src}"})
            self.require(image.status_code == 200, f"cover endpoint: {image.status_code}")
            return "cover embedded and served"
        self.check("replace cover task", cover_task)

        def task_presets():
            initial = self.jget("/api/task-presets")
            self.require(isinstance(initial.get("presets"), dict), f"presets: {initial}")
            payload = {"presets": dict(initial["presets"], **{
                "Cloud Regression": {
                    "task": "convert", "format": "FLAC-16-44",
                    "output_dir": "", "delete_source": False,
                }
            })}
            saved = self.jpost("/api/task-presets", payload)
            self.require(saved.get("ok") is True, f"save presets: {saved}")
            after = self.jget("/api/task-presets")
            self.require("Cloud Regression" in (after.get("presets") or {}), f"preset missing: {after}")
            return "save + reload"
        self.check("task presets persist", task_presets)

        def invalid_start():
            r = self.post("/api/start", {"task": "nope", "path": self.fx["tasks"]})
            self.require(r.status_code == 400, f"unknown task -> {r.status_code}")
            r = self.post("/api/start", {"task": "convert", "path": "local:/definitely/not/here"})
            self.require(r.status_code == 400, f"missing path -> {r.status_code}")
        self.check("start task validation", invalid_start)

        def task_list_and_status():
            d = self.jget("/api/tasks")
            self.require(isinstance(d.get("tasks"), list) and d["tasks"], f"tasks: {d}")
            missing = self.get("/api/task/not-a-real-id/status")
            self.require(missing.status_code == 404, f"missing task status -> {missing.status_code}")
            cancel = self.post("/api/task/not-a-real-id/cancel", {})
            self.require(cancel.status_code == 404, f"missing task cancel -> {cancel.status_code}")
            return f"{len(d['tasks'])} tasks persisted/listed"
        self.check("task list and missing status", task_list_and_status)

        def task_stream():
            if not self.task_ids:
                raise CheckFailure("no task id available")
            tid = self.task_ids[0]
            with self.client.stream("GET", f"/api/task/{tid}/stream") as r:
                self.require(r.status_code == 200, f"stream -> {r.status_code}")
                text = "".join(r.iter_text())
            self.require("data:" in text or ": ping" in text, f"SSE body: {text[:200]!r}")
            return f"{len(text)} bytes"
        self.check("task SSE stream", task_stream)

    # ---------- UI defaults export ----------
    def test_ui_defaults(self):
        def export_roundtrip():
            payload = {
                "schema": "audio-cpm-ui-defaults",
                "schemaVersion": 1,
                "defaultScenes": [{
                    "id": "builtin-convert",
                    "name": "文件转码",
                    "desc": "文件选择 · 批处理 · 日志",
                    "modules": ["browse", "task", "log"],
                    "geo": {},
                    "uiScale": 1,
                    "canvas": {"x": 0, "y": 0},
                }],
                "prefs": {"ac2_columns": {"ids": ["name", "size", "mtime"], "widths": {}}},
            }
            d = self.jpost("/api/ui/defaults/export", payload)
            self.require(d.get("ok") is True, f"export response: {d}")
            self.require(d.get("download") == "/api/ui/defaults/export", f"download path: {d}")
            self.require(d.get("scenes") == 1 and d.get("prefs") == 1, f"counts: {d}")
            r = self.get("/api/ui/defaults/export")
            self.require(r.status_code == 200, f"download -> {r.status_code}")
            self.require("application/json" in (r.headers.get("content-type") or ""),
                         f"download content-type: {r.headers.get('content-type')}")
            got = r.json()
            self.require(got.get("schema") == "audio-cpm-ui-defaults", f"roundtrip: {got}")
            self.require(got.get("defaultScenes", [{}])[0].get("id") == "builtin-convert", f"roundtrip scene: {got}")
            self.require(got.get("prefs", {}).get("ac2_columns", {}).get("ids") == ["name", "size", "mtime"],
                         f"roundtrip prefs: {got}")
            return f"{d['bytes']} bytes, 1 scene"
        self.check("UI defaults export round-trips JSON", export_roundtrip)

    # ---------- Android bridge fallbacks ----------
    def test_update_api(self):
        def release_channel():
            d = self.jget("/api/app_update?channel=release&force=1")
            self.require(d.get("ok") is True, f"release update endpoint: {d}")
            self.require(d.get("channel") == "release", f"channel: {d}")
            self.require(d.get("current_version") == "0.5.3", f"current: {d}")
            self.require(d.get("update_available") is False, f"same release should not update: {d}")
            return "release feed: 0.5.3, up to date"
        self.check("update check: release feed matches current", release_channel)

        def test_channel():
            d = self.jget("/api/app_update?channel=test&force=1")
            self.require(d.get("ok") is True, f"test update endpoint: {d}")
            self.require(d.get("channel") == "test", f"channel: {d}")
            self.require(d.get("update_available") is True, f"test build should update: {d}")
            self.require(d.get("latest_version") == "0.5.4", f"latest: {d}")
            self.require(d.get("latest_version_code") == 84, f"code: {d}")
            self.require((d.get("asset") or {}).get("name") == "Audio-CPM-0.5.4-84-debug.apk", f"asset: {d}")
            self.require(str((d.get("asset") or {}).get("url", "")).startswith(
                "https://github.com/olddriverdoge/Audio-CPM/releases/download/"), f"url: {d}")
            return "test feed: 0.5.4 / 84, update available"
        self.check("update check: test feed uses versioned debug APK", test_channel)

    def test_native_fallbacks(self):
        def audio():
            info = self.jget("/api/audio/info")
            self.require(info.get("ok") is False and info.get("error") == "not_supported", f"audio info: {info}")
            devices = self.jget("/api/audio/devices")
            self.require(devices == [], f"audio devices: {devices}")
            state = self.jget("/api/playback/state")
            self.require(state.get("ok") is False, f"playback state: {state}")
            return "not_supported/[]"
        self.check("native audio falls back cleanly on cloud", audio)

        def fx():
            d = self.jpost("/api/audio/fx", {"op": "bass", "a": 5, "b": 0})
            self.require(d.get("ok") is False, f"audio fx: {d}")
            dev = self.jpost("/api/audio/device", {"id": 1})
            self.require(dev.get("ok") is False, f"audio device: {dev}")
            focus = self.jpost("/api/audio/focus", {"enabled": True})
            self.require(focus.get("ok") is False and focus.get("error") == "not_supported",
                         f"audio focus: {focus}")
            return "fx + device + focus"
        self.check("native audio FX/device fall back cleanly", fx)

        def playback_routes():
            posts = [
                ("/api/playback/open", {"path": self.fx["track1"]}),
                ("/api/playback/pause", {}),
                ("/api/playback/resume", {}),
                ("/api/playback/stop", {}),
                ("/api/playback/seek", {"positionMs": 1000}),
                ("/api/playback/meta", {"path": self.fx["track1"]}),
                ("/api/playback/queue", {"paths": [self.fx["track1"]], "index": 0}),
                ("/api/playback/volume", {"volume": 0.5}),
                ("/api/playback/mode", {"repeat": 1, "shuffle": False}),
                ("/api/playback/skip", {"dir": 1}),
            ]
            for url, payload in posts:
                d = self.jpost(url, payload)
                self.require(d.get("ok") is False, f"{url} cloud fallback: {d}")
            spectrum = self.jget("/api/playback/spectrum")
            self.require(spectrum.get("ok") is False, f"spectrum: {spectrum}")
            diag = self.jget("/api/playback/diag")
            self.require(diag.get("ok") is True and diag.get("bridge") is False, f"diag: {diag}")
            return f"{len(posts)} control routes + spectrum/diag"
        self.check("all native playback routes have cloud fallbacks", playback_routes)

    def test_preference(self):
        fx = self.fx

        def feedback_and_archive():
            for ref, rating in ((fx["pref_like_a"], 5), (fx["pref_like_b"], 4),
                                (fx["pref_like_c"], 5), (fx["pref_like_d"], 3)):
                d = self.jpost("/api/preference/feedback", {
                    "path": ref, "action": "like", "rating": rating, "source": "api_test"})
                self.require(d.get("ok") is True, f"like failed {ref}: {d}")
            for ref in (fx["pref_dislike_a"], fx["pref_dislike_b"],
                        fx["pref_dislike_c"], fx["pref_dislike_d"]):
                d = self.jpost("/api/preference/feedback", {
                    "path": ref, "action": "dislike", "source": "api_test"})
                self.require(d.get("ok") is True, f"dislike failed {ref}: {d}")
            # 永久封存：对独立曲目点不喜欢后删除文件，封存计数和标签记录仍在。
            archive_file = Path(self.local_path(fx["pref_archive"]))
            d = self.jpost("/api/preference/feedback", {
                "path": str(archive_file), "action": "dislike", "source": "api_test"})
            self.require(d.get("ok") is True, f"archive dislike failed: {d}")
            st1 = self.jget("/api/preference/state")
            before = int(st1["counts"]["archiveCount"])
            archive_file.unlink()
            st2 = self.jget("/api/preference/state")
            self.require(int(st2["counts"]["archiveCount"]) == before,
                         f"archive count changed after delete: {before} -> {st2['counts']}")
            lab = (st2.get("labels") or {}).get(str(archive_file))
            self.require(lab and lab.get("disliked") is True and lab.get("pathExists") is False,
                         f"deleted dislike label missing: {lab}")
            self.require(int(st2["counts"]["unavailable"]) >= 1, f"unavailable count: {st2['counts']}")
            return f"likes=4 dislikes=4 archive={before} persists after file delete"

        self.check("preference explicit feedback + sealed dislike archive", feedback_and_archive)

        def train_and_report():
            d = self.jpost("/api/preference/train", {"force": True})
            self.require(d.get("ok") is True and d.get("started") is True, f"train start: {d}")
            deadline = time.time() + 45
            t = {}
            while time.time() < deadline:
                t = self.jget("/api/preference/train/state").get("training") or {}
                if not t.get("running"):
                    break
                time.sleep(0.1)
            self.require(not t.get("running") and t.get("phase") == "done", f"train state: {t}")
            st = self.jget("/api/preference/state")
            m = st.get("model") or {}
            summary = m.get("summary") or ""
            self.require(bool(m.get("version")), f"no active model: {m}")
            self.require("我目前对你的理解" in summary and "喜欢" in summary and "不喜欢" in summary,
                         f"natural-language summary missing: {summary[:160]}")
            for bad in ("AUC", "损失值", "准确率", "model comparison"):
                self.require(bad not in summary, f"technical metric leaked into summary: {bad}")
            for title in ("Like Low", "Like Mid", "Like Low B", "Like Mid B",
                          "Dislike High", "Dislike Very High", "Dislike High B", "Dislike Very High B"):
                self.require(title not in summary, f"report should not list track titles: {title}")
            self.require(any(word in summary for word in ("音色", "节奏", "调性", "和声", "器乐", "说唱")),
                         f"music-language report missing: {summary[:200]}")
            mm = m.get("meta") or {}
            self.require(mm.get("modelArch") == "v11-musicnn-yamnet-native-atlas" and mm.get("algo") == "taste_map_v6",
                         f"active main model should be v11 multimodal taste_map_v6: {mm.get('modelArch')}/{mm.get('algo')}")
            self.require(bool(mm.get("nativeMode")) and bool(mm.get("multimodalMode")) and
                         int(mm.get("featureDim") or 0) == 1966 and
                         (mm.get("engines") or []) == ["musicnn", "yamnet"],
                         f"active main model should fuse MusicNN+YAMNet 1966-dim features: "
                         f"{mm.get('nativeMode')}/{mm.get('multimodalMode')}/{mm.get('featureDim')}/{mm.get('engines')}")
            self.require(int(mm.get("clusterCount") or 0) >= 1 and
                         int(mm.get("negClusterCount") or 0) >= 1,
                         f"taste model should build like & dislike style clusters: {mm.get('clusterSummary')}")
            cs = mm.get("clusterSummary") or []
            self.require(all(c.get("name") and c.get("kind") in ("like", "dislike") for c in cs),
                         f"cluster summary missing natural names: {cs}")
            self.require(all("·" in (c.get("name") or "") and not any(ch.isdigit() for ch in (c.get("name") or ""))
                             for c in cs),
                         f"style clusters should be named in natural language: {cs}")
            self.require("风格簇" in summary and "喜欢的风格" in summary,
                         f"taste summary should explain style clusters: {summary[:240]}")
            self.require(mm.get("semantic_version") == "musicnn-dual-tflite-1" and
                         int(mm.get("concept_dim") or 0) >= 15,
                         f"semantic concept vector missing: {mm}")
            self.require(int((st.get("counts") or {}).get("semanticEmbedded") or 0) >= 4,
                         f"MusicNN semantic cache not populated: {st.get('counts')}")
            self.require("聚类由模型自己决定" in summary and "改名" in summary,
                         f"taste summary should state model-owned clustering + rename-only maintenance: {summary[-200:]}")
            self.require(int(mm.get("summaryVersion") or 0) >= 2, f"summary report version missing: {mm}")
            self.require("重新分配权重" not in summary and "较常见" not in summary,
                         f"misleading semantic wording should be gone: {summary[:400]}")
            if "MusicNN" in summary:
                sempart = summary[summary.index("MusicNN"):]
                self.require("构成占比" in sempart and "合计 100%" in sempart and
                             ("相对更突出" in sempart or "两组语义差异最明显" in sempart),
                             f"semantic report should explain composition shares: {sempart[:400]}")
            return f"{m['version']} · {len(summary)} chars · {mm.get('model_in_dim')}→{mm.get('hidden_dim')} + musicnn"

        self.check("local neural training produces plain-language understanding", train_and_report)

        def semantic_debug():
            d = self.jget("/api/preference/semantic_debug")
            self.require(d.get("ok") is True, f"semantic debug failed: {d}")
            c = d.get("counts") or {}
            self.require(int(c.get("withSemantic") or 0) >= 4, f"diagnostic semantic count: {c}")
            self.require(d.get("topTags") and (d.get("topTags") or {}).get("like") and
                         (d.get("topTags") or {}).get("dislike"),
                         f"diagnostic top tags missing: {d.get('topTags')}")
            self.require(len(d.get("concepts") or []) >= 15 and "语义模型" in (d.get("text") or ""),
                         f"diagnostic concept table missing: {str(d.get('text'))[:200]}")
            for g in ("like", "dislike"):
                labs = {x.get("label") for x in (d.get("topTags") or {}).get(g) or []}
                self.require(len(labs) >= 3, f"MusicNN top tags missing ({g}): {labs}")
                self.require(not (labs & {"Music", "Musical instrument", "Silence"}),
                             f"AudioSet generic tags leaked into MusicNN output ({g}): {labs}")
                gl = (d.get("genericTags") or {}).get(g) or []
                self.require(not gl, f"MusicNN has no AudioSet placeholder tags, genericTags should stay empty ({g}): {gl}")
            self.require("MusicNN 为音乐专用" in (d.get("text") or "") and
                         "MusicNN 直接输出" in (d.get("text") or ""),
                         f"diagnostic MusicNN explanation missing: {str(d.get('text'))[:260]}")
            self.require(any(int(x.get("rawLikeMean") is not None) for x in (d.get("concepts") or [])),
                         f"raw concept means missing: {d.get('concepts')}")
            self.require(int(c.get("allZeroTracks") or 0) == 0,
                         f"semantic inference returned all-zero tracks: {c}")
            dtext = d.get("text") or ""
            self.require("不相加为 100%" in dtext and "构成占比" in dtext and "合计 100%" in dtext,
                         f"diagnostic concept explanation missing: {dtext[-600:]}")
            comp = d.get("composition") or {}
            for g in ("like", "dislike"):
                rows = comp.get(g) or []
                self.require(len(rows) >= 15, f"report composition table missing ({g}): {comp}")
                tot = sum(float(x.get("share") or 0) for x in rows)
                self.require(abs(tot - 1.0) <= 0.02,
                             f"composition shares should sum to 100% ({g}): {tot}")
                labs = {x.get("label") for x in rows}
                for a, b in (("鼓组/打击乐", "强节奏打击感"), ("管弦/古典配乐", "古典"),
                             ("合成器/键盘音色", "合成器/电子音色"), ("合成器/键盘音色", "管风琴/风琴")):
                    self.require(not (a in labs and b in labs),
                                 f"overlapping concepts should be merged in composition ({g}): {a} / {b}")
            return f"debug: sem={c.get('withSemantic')}/{c.get('labeled')} modes={c.get('modes')}"

        self.check("semantic diagnostic endpoint reports cache and concepts", semantic_debug)

        def training_diagnostic():
            d = self.jget("/api/preference/training_diagnostic")
            self.require(d.get("ok") is True, f"training diagnostic failed: {d}")
            engines = d.get("engines") or {}
            for pid in ("musicnn", "yamnet"):
                e = engines.get(pid) or {}
                self.require("installed" in e and "available" in e and "selfTest" in e,
                             f"{pid} engine diagnostic missing fields: {e}")
            cache = d.get("cache") or {}
            for key in ("embedding", "musicnn", "yamnet"):
                self.require(int(cache.get(key) or 0) >= 0, f"cache count {key}: {cache}")
            labels = d.get("labels") or {}
            self.require(int(labels.get("total") or 0) >= 8, f"label count: {labels}")
            self.require(int(labels.get("ready") or 0) >= 8, f"ready label count: {labels}")
            self.require(int(labels.get("engineUnavailable") or 0) == 0,
                         f"fixture should not mark engine unavailable: {labels}")
            self.require(int(labels.get("analysisFailed") or 0) == 0,
                         f"fixture should not mark analysis failure: {labels}")
            self.require(isinstance(d.get("items") or [], list), f"items should be list: {d}")
            self.require(isinstance(d.get("probe") or {}, dict), f"probe should be dict: {d}")
            return f"diag: ready={labels.get('ready')}/{labels.get('total')}, cache={cache}"

        self.check("training diagnostic separates engine runtime, cache and missing-track reasons", training_diagnostic)

        def decode_env_passthrough():
            from backend import audiodecode, ffbin
            if not ffbin.available():
                return "skipped: ffmpeg unavailable"
            captured: Dict[str, Any] = {}
            pcm = b"\0" * 400
            wav = (b"RIFF\x00\x00\x00\x00WAVEfmt \x10\x00\x00\x00"
                   b"data" + len(pcm).to_bytes(4, "little") + pcm)
            class _Proc:
                returncode = 0
                stdout = wav
                stderr = b""
            old_run = audiodecode.subprocess.run
            def fake_run(cmd, **kwargs):
                captured["cmd"] = cmd
                captured.update(kwargs)
                return _Proc()
            audiodecode.subprocess.run = fake_run
            try:
                audiodecode.decode_pcm_mono_16k("/tmp/audio-cpm-env-probe.flac")
            finally:
                audiodecode.subprocess.run = old_run
            self.require(captured.get("env") is ffbin.ENV,
                         f"decode subprocess must inherit ffbin.ENV: {list(captured.keys())}")
            cmd = captured.get("cmd") or []
            self.require("-f" in cmd and "wav" in cmd and "s16le" not in cmd,
                         f"decode must use WAV pipe, not stripped raw PCM muxer: {cmd}")
            return "decode subprocess env and WAV pipe passed through"

        self.check("audiodecode passes Android FFmpeg runtime environment", decode_env_passthrough)

        def summary_regenerates_for_old_model():
            import sqlite3 as _sqlite3, json as _json
            st0 = self.jget("/api/preference/state")
            m0 = st0.get("model") or {}
            mid = int(m0.get("id") or 0)
            self.require(mid > 0, f"no active model for summary regeneration: {st0.get('model')}")
            ov = self.jget("/api/space/overview")
            dbp = Path(ov["dataDir"]) / "ac2_preference.db"
            con = _sqlite3.connect(str(dbp), timeout=8)
            try:
                row = con.execute("SELECT meta FROM models WHERE id=?", (mid,)).fetchone()
                old_meta = _json.loads((row[0] if row else "") or "{}")
                old_meta.pop("summaryVersion", None)
                con.execute("UPDATE models SET summary_text=?, meta=? WHERE id=?",
                            ("旧口径摘要：Music、Silence 等通用标签已剔除并重新分配权重", _json.dumps(old_meta, ensure_ascii=False), mid))
                con.commit()
            finally:
                con.close()
            st1 = self.jget("/api/preference/state")
            m1 = st1.get("model") or {}
            s1 = m1.get("summary") or ""
            self.require("我目前对你的理解" in s1 and "重新分配权重" not in s1 and
                         int((m1.get("meta") or {}).get("summaryVersion") or 0) >= 2,
                         f"old model summary should be regenerated on read: {s1[:200]} / {m1.get('meta')}")
            con = _sqlite3.connect(str(dbp), timeout=8)
            try:
                persisted = con.execute("SELECT summary_text FROM models WHERE id=?", (mid,)).fetchone()
            finally:
                con.close()
            self.require(bool(persisted) and "我目前对你的理解" in (persisted[0] or "") and
                         "重新分配权重" not in (persisted[0] or ""),
                         "regenerated summary should be written back to models.summary_text")
            st2 = self.jget("/api/preference/state")
            self.require(((st2.get("model") or {}).get("summary") or "") == s1,
                         "second read should return the same regenerated summary")
            return "old summary text regenerated with new composition wording (no retrain)"

        self.check("old model summary regenerates with new composition wording", summary_regenerates_for_old_model)

        def analyze_folder():
            d = self.jpost("/api/preference/analyze", {
                "dir": fx["pref_dir"], "includeSubdirs": True})
            self.require(d.get("ok") is True and d.get("job"), f"analyze start: {d}")
            job = d["job"]
            deadline = time.time() + 45
            out = {}
            while time.time() < deadline:
                out = self.jget("/api/preference/analysis_state", params={"job": job})
                if not out.get("running"):
                    break
                time.sleep(0.1)
            self.require(out.get("ok") and out.get("status") == "done", f"analysis state: {out}")
            liked = out.get("liked") or []
            disliked = out.get("disliked") or []
            self.require(len(liked) >= 2 and len(disliked) >= 2,
                         f"expected both groups, got {out.get('counts')}")
            ltitles = {x.get("title") for x in liked}
            dtitles = {x.get("title") for x in disliked}
            self.require("Like Low" in ltitles and "Like Mid" in ltitles, f"liked titles: {ltitles}")
            self.require("Dislike High" in dtitles and "Dislike Very High" in dtitles,
                         f"disliked titles: {dtitles}")
            self.require(not (ltitles & dtitles), "same track in liked and disliked")
            scores = [float(x.get("likeScore") or 0) for x in liked]
            self.require(scores == sorted(scores, reverse=True), f"liked not sorted desc: {scores}")
            self.require(all(x.get("bucket") == "liked" for x in liked), "liked bucket mismatch")
            self.require(all(x.get("bucket") == "disliked" for x in disliked), "disliked bucket mismatch")
            self.require(all(x.get("topConcepts") for x in (liked + disliked)),
                         "semantic topConcepts missing from analysis rows")
            self.require(all(isinstance(x.get("styleTags"), list) and len(x.get("styleTags") or []) >= 1
                             for x in (liked + disliked)),
                         f"natural-language styleTags missing from analysis rows: {[x.get('styleTags') for x in liked[:2]]}")
            all_tags = [str(t) for x in (liked + disliked + (out.get("uncertain") or []))
                        for t in (x.get("styleTags") or [])]
            self.require(all("bpm" not in t.lower() and not any(ch.isdigit() for ch in t) for t in all_tags),
                         f"styleTags must be natural language without BPM/numbers: {all_tags[:12]}")
            tc = out.get("tagCounts") or []
            self.require(bool(tc) and all(x.get("tag") and int(x.get("count") or 0) >= 1 for x in tc),
                         f"tagCounts missing/invalid: {tc}")
            counts_by_tag = {}
            for x in (liked + disliked + (out.get("uncertain") or [])):
                for t in (x.get("styleTags") or []):
                    counts_by_tag[t] = counts_by_tag.get(t, 0) + 1
            self.require({x["tag"]: x["count"] for x in tc} == counts_by_tag,
                         f"tagCounts mismatch: {tc} vs {counts_by_tag}")
            cache = self.jget("/api/preference/analysis_cache", params={
                "dir": fx["pref_dir"], "includeSubdirs": "1"})
            self.require(cache.get("hit") is True and (cache.get("state") or {}).get("cached") is True,
                         f"analysis cache should be restorable: {cache}")
            self.require(len((cache["state"].get("liked") or [])) == len(liked),
                         "cached analysis result count differs")
            self.require(bool((cache["state"].get("tagCounts") or [])), "cached result lost tagCounts")
            return f"liked={len(liked)} disliked={len(disliked)} uncertain={len(out.get('uncertain') or [])} tags={len(tc)} + cache"

        self.check("folder analysis returns ranked liked + disliked", analyze_folder)

        def _wait_analysis(dir_ref, include=True, timeout=60):
            d = self.jpost("/api/preference/analyze", {"dir": dir_ref, "includeSubdirs": bool(include)})
            self.require(d.get("ok") is True and d.get("job"), f"analyze start {dir_ref}: {d}")
            job = d["job"]
            deadline = time.time() + timeout
            out = {}
            while time.time() < deadline:
                out = self.jget("/api/preference/analysis_state", params={"job": job})
                if not out.get("running"):
                    break
                time.sleep(0.15)
            self.require(out.get("ok") and out.get("status") == "done", f"analysis not done: {out}")
            return out

        def cached_analysis_merges_pending():
            src = Path(self.local_path(fx["ui_pref_dir"]))
            work = src.parent / "Pending Merge Folder"
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True)
            try:
                names = ["Pref One.flac", "Pref Two.flac", "Pref Three.flac"]
                for name in names[:2]:
                    shutil.copy2(src / name, work / name)
                ref = "local:" + str(work)
                empty = self.jget("/api/preference/analysis_cache", params={"dir": ref, "includeSubdirs": "0"})
                st = empty.get("state") or {}
                self.require(empty.get("hit") is False and st.get("pendingOnly") is True and
                             int(st.get("pendingCount") or 0) == 2 and
                             len(st.get("uncertain") or []) == 2 and not (st.get("liked") or []) and
                             not (st.get("disliked") or []) and
                             (st.get("counts") or {}).get("pending") == 2 and
                             (st.get("counts") or {}).get("total") == 2,
                             f"uncached folder should return all pending rows in uncertain: {st}")
                self.require(all(x.get("pending") is True and x.get("analyzed") is False and
                                 x.get("bucket") == "uncertain" and x.get("likeScore") is None
                                 for x in (st.get("uncertain") or [])),
                             f"pending placeholders malformed: {st.get('uncertain')}")
                _wait_analysis(ref, False)
                cache = self.jget("/api/preference/analysis_cache", params={"dir": ref, "includeSubdirs": "0"})
                st = cache.get("state") or {}
                self.require(cache.get("hit") is True and st.get("pendingCount") == 0 and
                             st.get("pendingOnly") is False and st.get("hasResult") is True and
                             (st.get("counts") or {}).get("analyzed") == 2 and
                             (st.get("counts") or {}).get("total") == 2,
                             f"fully analyzed folder should have no pending rows: {st}")
                self.require(all(not x.get("pending") and x.get("analyzed") is True
                                 for b in ("liked", "disliked", "uncertain") for x in (st.get(b) or [])),
                             "analyzed rows should be marked analyzed")
                shutil.copy2(src / names[2], work / names[2])
                cache2 = self.jget("/api/preference/analysis_cache", params={"dir": ref, "includeSubdirs": "0"})
                st = cache2.get("state") or {}
                unc = st.get("uncertain") or []
                pend = [x for x in unc if x.get("pending") is True]
                self.require(cache2.get("hit") is True and st.get("pendingCount") == 1 and
                             (st.get("counts") or {}).get("pending") == 1 and
                             (st.get("counts") or {}).get("analyzed") == 2 and
                             (st.get("counts") or {}).get("total") == 3 and
                             unc and unc[-1].get("pending") is True and len(pend) == 1 and
                             pend[0].get("title") == "Pref Three" and
                             int((st.get("counts") or {}).get("uncertain") or 0) == len(unc),
                             f"new unanalyzed file should append pending row in uncertain: {st.get('counts')} {unc[-1:]}")
                self.require((st.get("counts") or {}).get("liked") == len(st.get("liked") or []) and
                             (st.get("counts") or {}).get("disliked") == len(st.get("disliked") or []),
                             "bucket counts inconsistent after merge")
                # 分析视图仅看当前目录：子目录里的音频不能进入这个目录的结果/待分析列表
                nested = work / "Sub Folder"
                nested.mkdir()
                shutil.copy2(src / names[1], nested / "Nested.flac")
                cache_nested = self.jget("/api/preference/analysis_cache", params={"dir": ref, "includeSubdirs": "0"})
                stn = cache_nested.get("state") or {}
                self.require((stn.get("counts") or {}).get("total") == 3 and
                             int(stn.get("pendingCount") or 0) == 1 and
                             all("Sub Folder" not in (x.get("path") or "") or "Nested" not in (x.get("path") or "")
                                 for b in ("liked", "disliked", "uncertain") for x in (stn.get(b) or [])),
                             f"includeSubdirs=false must ignore nested files: {stn.get('counts')}")
                shutil.rmtree(nested)
                (work / names[0]).unlink()
                cache3 = self.jget("/api/preference/analysis_cache", params={"dir": ref, "includeSubdirs": "0"})
                st = cache3.get("state") or {}
                allpaths = [x.get("path") for b in ("liked", "disliked", "uncertain") for x in (st.get(b) or [])]
                self.require((st.get("counts") or {}).get("total") == 2 and
                             (st.get("counts") or {}).get("analyzed") == 1 and
                             (st.get("counts") or {}).get("pending") == 1 and
                             all(names[0] not in (p or "") for p in allpaths),
                             f"deleted analyzed file should leave view and missing one stays pending: {st.get('counts')} {allpaths}")
                return "uncached→2 pending in uncertain; analyzed→0 pending; +1 file→pending row; -1 analyzed→removed"
            finally:
                shutil.rmtree(work, ignore_errors=True)

        self.check("cached analysis merges current folder files and puts unanalyzed tracks in uncertain", cached_analysis_merges_pending)

        def _find_tree_node_by_dir(nodes, target):
            target = target.replace("local:", "")
            for n in nodes or []:
                if n.get("dir") == target and n.get("cached") is True:
                    return n
                got = _find_tree_node_by_dir(n.get("children") or [], target)
                if got:
                    return got
            return None

        def analysis_tree_and_history():
            _wait_analysis(fx["ui_pref_dir"], True)
            r = self.jget("/api/preference/analysis_folders")
            self.require(r.get("ok") is True and int(r.get("count") or 0) >= 2, f"analysis folders: {r}")
            active = (self.jget("/api/preference/state").get("model") or {}).get("id")
            self.require(int(r.get("activeModelId") or 0) == int(active or 0), "activeModelId mismatch")
            roots = [n.get("name") for n in (r.get("tree") or [])]
            self.require(bool(roots), f"folder tree empty: {r.get('tree')}")
            ui_node = _find_tree_node_by_dir(r.get("tree") or [], fx["ui_pref_dir"])
            api_node = _find_tree_node_by_dir(r.get("tree") or [], fx["pref_dir"])
            self.require(ui_node and ui_node.get("cached") is True and
                         int((ui_node.get("counts") or {}).get("total") or 0) >= 3,
                         f"ui pref folder node invalid: {ui_node}")
            self.require(api_node and api_node.get("cached") is True and
                         int((api_node.get("counts") or {}).get("total") or 0) >= 2,
                         f"api pref folder node invalid: {api_node}")
            self.require(ui_node.get("stale") is False and api_node.get("stale") is False,
                         "fresh analysis unexpectedly marked stale")
            cache = self.jget("/api/preference/analysis_cache", params={
                "dir": fx["ui_pref_dir"], "includeSubdirs": "1"})
            self.require(cache.get("hit") is True and (cache.get("state") or {}).get("cached") is True and
                         (cache.get("state") or {}).get("stale") is False,
                         f"cached ui analysis should be fresh: {cache}")
            return f"tree roots={roots} → cached nodes by full dir with counts + fresh cache restore"

        self.check("analysis history builds a folder tree with cached counts", analysis_tree_and_history)

        def offline_queue_gate():
            st = self.jget("/api/preference/offline/status")
            sch = st.get("scheduler") or {}
            self.require(st.get("ok") is True and abs(float(sch.get("intervalSec") or 0) - 300.0) < 0.01,
                         f"offline interval should be 300s: {sch}")
            self.require(abs(float(sch.get("socMin") or 0) - 80.0) < 0.01 and "80" in (sch.get("gateText") or ""),
                         f"offline soc gate should be >80%: {sch}")
            self.require(float(sch.get("nextCheckAt") or 0) > 0 and sch.get("started") is True,
                         f"scheduler thread should be started with nextCheckAt: {sch}")
            add = self.jpost("/api/preference/offline/add", {"dir": fx["pref_dir"], "includeSubdirs": True, "force": True})
            self.require(add.get("ok") is True and add.get("id"), f"offline add: {add}")
            dup = self.jpost("/api/preference/offline/add", {"dir": fx["pref_dir"], "includeSubdirs": True, "force": True})
            self.require(dup.get("ok") is True and dup.get("existing") is True and dup.get("id") == add.get("id"),
                         f"duplicate offline add should reuse task: {dup}")
            add2 = self.jpost("/api/preference/offline/add", {"dir": fx["ui_pref_dir"], "includeSubdirs": False, "force": True})
            self.require(add2.get("ok") is True and add2.get("id"), f"offline add2: {add2}")
            for battery, why in (({"charging": False, "percent": 95}, "not charging"),
                                 ({"charging": True, "percent": 80}, "soc == 80")):
                chk = self.jpost("/api/preference/offline/check", {"battery": battery})
                tick = chk.get("tick") or {}
                self.require(chk.get("ok") is True and tick.get("eligible") is False and
                             not (tick.get("actions") or []), f"{why} should not trigger: {tick}")
                c = (chk.get("status") or {}).get("counts") or {}
                self.require(c.get("waiting") == 2 and c.get("done") == 0,
                             f"{why} changed queue: {c}")
                lc = ((chk.get("status") or {}).get("scheduler") or {}).get("lastCheck") or {}
                self.require(lc.get("charging") == battery["charging"] and
                             abs(float(lc.get("percent") or 0) - battery["percent"]) < 0.01,
                             f"lastCheck not persisted: {lc}")
            chk = self.jpost("/api/preference/offline/check", {"battery": {"charging": True, "percent": 81}})
            tick = chk.get("tick") or {}
            self.require(tick.get("eligible") is True and "analysis" in (tick.get("actions") or []),
                         f"charging + >80% should start offline analysis: {tick}")
            deadline = time.time() + 75
            st = {}
            while time.time() < deadline:
                st = self.jget("/api/preference/offline/status")
                c = st.get("counts") or {}
                if c.get("waiting") == 0 and c.get("running") == 0 and not (st.get("scheduler") or {}).get("workerRunning"):
                    break
                time.sleep(0.25)
            c = st.get("counts") or {}
            self.require(c.get("done") == 2 and c.get("waiting") == 0 and c.get("running") == 0,
                         f"offline worker did not finish both tasks: {c} tasks={st.get('tasks')}")
            tasks = st.get("tasks") or []
            self.require(all(t.get("status") == "done" and t.get("modelVersion") and
                             int((t.get("counts") or {}).get("total") or 0) > 0 for t in tasks),
                         f"offline done task payload invalid: {tasks}")
            cache2 = self.jget("/api/preference/analysis_cache", params={
                "dir": fx["ui_pref_dir"], "includeSubdirs": "0"})
            self.require(cache2.get("hit") is True and (cache2.get("state") or {}).get("cached") is True,
                         f"offline analysis result not cached: {cache2}")
            rem = self.jpost("/api/preference/offline/remove", {"id": add.get("id")})
            self.require(rem.get("ok") is True and len((rem.get("status") or {}).get("tasks") or []) == 1,
                         f"offline remove failed: {rem}")
            clr = self.jpost("/api/preference/offline/clear", {})
            self.require(clr.get("ok") is True and (clr.get("status") or {}).get("tasks") == [],
                         f"offline clear failed: {clr}")
            return "5min/80% gate: rejects off-power & ==80, runs both queued folders, caches results"

        self.check("offline queue only runs when charging and SOC > 80", offline_queue_gate)


        def analysis_status_and_dedup():
            base = Path(fx["pref_dir"].replace("local:", "")).parent
            work = base / "Status Folder"
            child = work / "Child"
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True)
            child.mkdir(parents=True)
            rate = 8000
            n = int(rate * 1.0)
            def mk(p: Path, freq: int):
                with wave.open(str(p), "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
                    w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * freq * k / rate))) for k in range(n)))
            mk(work / "A.wav", 220); mk(work / "B.wav", 440); mk(child / "C.wav", 880)
            ref = "local:" + str(work)
            child_ref = "local:" + str(child)
            try:
                fs = self.jpost("/api/preference/folders_status", {"dirs": [ref, child_ref]})
                items = {it.get("path"): it for it in (fs.get("items") or [])}
                self.require(fs.get("ok") is True and items.get(ref, {}).get("status") == "unanalyzed" and
                             items.get(child_ref, {}).get("status") == "unanalyzed",
                             f"folders_status should mark fresh dirs unanalyzed: {fs}")
                an = self.jpost("/api/preference/analyze", {"dir": ref, "includeSubdirs": False})
                self.require(an.get("ok") is True and an.get("job"), f"analyze status folder failed: {an}")
                job = an.get("job")
                st = {}
                deadline = time.time() + 40
                while time.time() < deadline:
                    st = self.jget("/api/preference/analysis_state", params={"job": job})
                    if not st.get("running"):
                        break
                    time.sleep(0.2)
                self.require(not st.get("running"), f"status folder analysis did not finish: {st}")
                # 已完成且结果最新 → redundant
                add = self.jpost("/api/preference/offline/add", {"dir": ref, "includeSubdirs": False})
                self.require(add.get("ok") is True and add.get("result") == "redundant",
                             f"fresh done folder should be redundant: {add}")
                # force 重新入队 → queued
                addf = self.jpost("/api/preference/offline/add", {"dir": ref, "includeSubdirs": False, "force": True})
                self.require(addf.get("ok") is True and addf.get("result") == "queued" and addf.get("id"),
                             f"force re-queue failed: {addf}")
                fs2 = self.jpost("/api/preference/folders_status", {"dirs": [ref]})
                it2 = {x.get("path"): x for x in (fs2.get("items") or [])}
                self.require(it2.get(ref, {}).get("status") == "queued",
                             f"folders_status should reflect queued after add: {fs2}")
                rem = self.jpost("/api/preference/offline/remove", {"id": addf.get("id")})
                self.require(rem.get("ok") is True, f"remove forced task failed: {rem}")
                # 父目录含子目录 → 子目录入队被覆盖
                par = self.jpost("/api/preference/offline/add", {"dir": ref, "includeSubdirs": True})
                self.require(par.get("ok") is True and par.get("result") == "queued", f"parent queue failed: {par}")
                ch = self.jpost("/api/preference/offline/add", {"dir": child_ref, "includeSubdirs": False})
                self.require(ch.get("ok") is True and ch.get("result") == "covered",
                             f"child under incl-subdir parent should be covered: {ch}")
                # 父级目录（含子目录）入队后，子文件夹徽标状态应继承为「队列中」
                fsc = self.jpost("/api/preference/folders_status", {"dirs": [child_ref]})
                itc = {x.get("path"): x for x in (fsc.get("items") or [])}.get(child_ref, {})
                self.require(itc.get("status") == "queued" and itc.get("inherited") is True and
                             itc.get("sourceName") == "Status Folder",
                             f"child should inherit parent queued state: {itc}")
                at = self.jget("/api/preference/analysis_tasks")
                self.require(at.get("ok") is True and isinstance(at.get("tasks"), list) and
                             any("Status Folder" in (t.get("dir") or "") for t in (at.get("tasks") or [])),
                             f"analysis_tasks should merge queue+cache: {at.get('tasks')}")
                rem2 = self.jpost("/api/preference/offline/remove", {"id": par.get("id")})
                self.require(rem2.get("ok") is True, f"cleanup parent task failed: {rem2}")
                # 父目录以「含子目录」范围实际分析 → 完成后子文件夹徽标继承「已分析」，结果视图只含子目录曲目
                an2 = self.jpost("/api/preference/analyze", {"dir": ref, "includeSubdirs": True})
                self.require(an2.get("ok") is True and an2.get("job"), f"parent incl-subdir analyze failed: {an2}")
                job2 = an2.get("job")
                st2 = {}
                deadline2 = time.time() + 60
                while time.time() < deadline2:
                    st2 = self.jget("/api/preference/analysis_state", params={"job": job2})
                    if not st2.get("running"):
                        break
                    time.sleep(0.2)
                self.require(not st2.get("running") and
                             int((st2.get("counts") or {}).get("total") or 0) == 3,
                             f"parent analysis should cover 3 files: {st2.get('counts')} {st2.get('error')}")
                fsp = self.jpost("/api/preference/folders_status", {"dirs": [ref, child_ref]})
                itp = {x.get("path"): x for x in (fsp.get("items") or [])}
                self.require(itp.get(ref, {}).get("status") == "done" and
                             itp.get(ref, {}).get("inherited") is False,
                             f"parent should be done: {itp.get(ref)}")
                self.require(itp.get(child_ref, {}).get("status") == "done" and
                             itp.get(child_ref, {}).get("inherited") is True and
                             itp.get(child_ref, {}).get("sourceName") == "Status Folder" and
                             int(itp.get(child_ref, {}).get("total") or 0) == 1 and
                             int(itp.get(child_ref, {}).get("done") or 0) == 1,
                             f"child should inherit parent done state (1/1): {itp.get(child_ref)}")
                cc = self.jget("/api/preference/analysis_cache", params={"dir": child_ref, "includeSubdirs": "0"})
                cst = cc.get("state") or {}
                crows = [r for b in ("liked", "disliked", "uncertain") for r in (cst.get(b) or [])]
                cpaths = [(r.get("path") or "") for r in crows]
                self.require(cc.get("hit") is True and cst.get("cached") is True and
                             cst.get("inheritedName") == "Status Folder" and
                             len(crows) == 1 and len(cpaths) == 1 and cpaths[0].endswith("C.wav") and
                             int((cst.get("counts") or {}).get("pending") or 0) == 0,
                             f"child view should inherit parent result with only its own track: {cst.get('counts')} {cpaths} {cc}")
                # analysis_state 带 dir：视图只呈现该目录自己的曲目；分析范围仍保留任务真实范围（含子目录=True）
                sc = self.jget("/api/preference/analysis_state", params={"job": job2, "dir": child_ref})
                scpaths = [r.get("path") or "" for b in ("liked", "disliked", "uncertain") for r in (sc.get(b) or [])]
                self.require(sc.get("ok") is True and sc.get("scopeDir") == child_ref and
                             sc.get("includeSubdirs") is True and sc.get("viewScoped") is True and
                             sc.get("inheritedFrom") == ref and
                             int((sc.get("counts") or {}).get("total") or 0) == 1 and
                             len(scpaths) == 1 and scpaths[0].endswith("C.wav"),
                             f"analysis_state scope_dir should filter to child tracks: {sc.get('counts')} {scpaths}")
                # 同一含子目录任务查看父目录自己的视图：运行中/完成后都只显示父目录直接文件（2 首），不含子目录曲目
                sr = self.jget("/api/preference/analysis_state", params={"job": job2, "dir": ref})
                srpaths = [r.get("path") or "" for b in ("liked", "disliked", "uncertain") for r in (sr.get(b) or [])]
                self.require(sr.get("ok") is True and sr.get("scopeDir") == ref and
                             sr.get("includeSubdirs") is True and sr.get("viewScoped") is True and
                             sr.get("inheritedFrom") in (None, "") and
                             int((sr.get("jobTotal") or 0)) == 3 and int((sr.get("jobDone") or 0)) == 3 and
                             int((sr.get("counts") or {}).get("total") or 0) == 2 and
                             len(srpaths) == 2 and all(not p.endswith("C.wav") for p in srpaths),
                             f"analysis_state root scope should show only direct files with job progress: {sr.get('counts')} {srpaths} job={sr.get('jobDone')}/{sr.get('jobTotal')}")
                return "folder_status + dedup + parent→child status/result inheritance"
            finally:
                shutil.rmtree(work, ignore_errors=True)

        self.check("preference: folder status and offline dedup (redundant/covered)", analysis_status_and_dedup)

        def analysis_inherit_enrich_and_file_badges():
            import os as _os, sqlite3 as _sqlite3, json as _json
            base = Path(fx["pref_dir"].replace("local:", "")).parent
            work = base / "Enrich Parent"
            child = work / "Child"
            deep = child / "Deep"
            if work.exists():
                shutil.rmtree(work)
            deep.mkdir(parents=True)
            rate = 8000
            n = int(rate * 1.0)
            def mk(pth: Path, freq: int):
                with wave.open(str(pth), "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
                    w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * freq * k / rate))) for k in range(n)))
            mk(work / "P.wav", 220); mk(child / "C.wav", 440); mk(deep / "D.wav", 880)
            ref = "local:" + str(work); child_ref = "local:" + str(child)
            f_p, f_c, f_d = str(work / "P.wav"), str(child / "C.wav"), str(deep / "D.wav")
            try:
                an = self.jpost("/api/preference/analyze", {"dir": ref, "includeSubdirs": True})
                job = an.get("job")
                self.require(an.get("ok") is True and job, f"enrich parent analyze failed: {an}")
                st = {}
                deadline = time.time() + 60
                while time.time() < deadline:
                    st = self.jget("/api/preference/analysis_state", params={"job": job})
                    if not st.get("running"):
                        break
                    time.sleep(0.2)
                self.require(not st.get("running") and int((st.get("counts") or {}).get("total") or 0) == 3,
                             f"enrich parent should cover 3 files: {st.get('counts')} {st.get('error')}")
                # 1) 文件徽标接口：返回每个已分析文件的分类与分数，子目录文件标记继承来源，未分析文件不返回
                fb = self.jpost("/api/preference/file_badges", {"paths": [f_p, f_c, f_d, str(work / "Missing.wav")]})
                items = fb.get("items") or {}
                self.require(fb.get("ok") is True and len(items) == 3 and str(work / "Missing.wav") not in items,
                             f"file_badges should return exactly 3 analyzed files: {fb}")
                for fpth in (f_p, f_c, f_d):
                    it = items.get(fpth) or {}
                    self.require(it.get("bucket") in ("liked", "disliked", "uncertain") and
                                 it.get("likeScore") is not None and it.get("dislikeScore") is not None,
                                 f"file badge missing bucket/scores: {fpth} -> {it}")
                self.require(not (items.get(f_p) or {}).get("inherited") and
                             (items.get(f_c) or {}).get("inherited") is True and
                             (items.get(f_c) or {}).get("sourceName") == "Enrich Parent" and
                             (items.get(f_d) or {}).get("inherited") is True and
                             (items.get(f_d) or {}).get("sourceName") == "Enrich Parent",
                             f"file_badges inheritance flags wrong: {items}")
                active_id = int(fb.get("activeModelId") or 0)
                self.require(active_id > 0, f"activeModelId missing: {fb}")
                # 2) 模拟旧版缓存（缺风格标签/概念/分类分数）→ 子目录继承视图应自动补齐标签与分类
                ov = self.jget("/api/space/overview")
                dbp = Path(ov["dataDir"]) / "ac2_preference.db"
                target_dir = _os.path.realpath(str(work))
                con = _sqlite3.connect(str(dbp), timeout=8)
                try:
                    rows = con.execute("SELECT cache_key,dir,result FROM analysis_cache WHERE include_subdirs=1").fetchall()
                    hit_rows = [r for r in rows if _os.path.realpath(r[1] or "") == target_dir]
                    self.require(len(hit_rows) >= 1, f"parent include-subdir cache row not found: {[r[1] for r in rows]}")
                    for ck, cdir, cresult in hit_rows:
                        try:
                            data = _json.loads(cresult or "{}")
                        except Exception:
                            continue
                        for b in ("liked", "disliked", "uncertain"):
                            for x in (data.get(b) or []):
                                if not isinstance(x, dict):
                                    continue
                                x.pop("styleTags", None); x.pop("topConcepts", None)
                                if (x.get("path") or "").endswith("C.wav"):
                                    for k2 in ("likeScore", "dislikeScore", "bucket", "confidence", "predictedRating"):
                                        x.pop(k2, None)
                        data.pop("tagCounts", None)
                        con.execute("UPDATE analysis_cache SET result=? WHERE cache_key=?",
                                    (_json.dumps(data, ensure_ascii=False), ck))
                    con.commit()
                    cc = self.jget("/api/preference/analysis_cache", params={"dir": child_ref, "includeSubdirs": "0"})
                    cst = cc.get("state") or {}
                    crow = None
                    for b in ("liked", "disliked", "uncertain"):
                        for r in (cst.get(b) or []):
                            if (r.get("path") or "").endswith("C.wav"):
                                crow = r
                    self.require(cc.get("hit") is True and cst.get("inheritedName") == "Enrich Parent" and crow is not None,
                                 f"child view should inherit parent result: {cst.get('counts')} {crow}")
                    self.require(bool(crow.get("styleTags")) and
                                 crow.get("bucket") in ("liked", "disliked", "uncertain") and
                                 crow.get("likeScore") is not None and crow.get("dislikeScore") is not None,
                                 f"old cached track should be enriched with tags and classification: {crow}")
                    self.require(len(cst.get("tagCounts") or []) >= 1,
                                 f"tagCounts should be rebuilt after enrichment: {cst.get('tagCounts')}")
                    # 3) 子目录自己的旧模型缓存（更新但过期）不应挡住父目录当前模型的新结果
                    stale_mid = active_id - 1 if active_id > 1 else active_id + 7
                    stale_key = "test-stale-own-" + str(int(time.time()))
                    empty = {"liked": [], "disliked": [], "uncertain": [], "partial": False}
                    con.execute("INSERT OR REPLACE INTO analysis_cache(cache_key,dir,include_subdirs,model_id,result,updated_at) "
                                "VALUES(?,?,?,?,?,?)",
                                (stale_key, _os.path.realpath(str(child)), 0, stale_mid,
                                 _json.dumps(empty), time.time() + 60))
                    con.commit()
                    cc2 = self.jget("/api/preference/analysis_cache", params={"dir": child_ref, "includeSubdirs": "0"})
                    cst2 = cc2.get("state") or {}
                    crows2 = [r for b in ("liked", "disliked", "uncertain") for r in (cst2.get(b) or [])]
                    self.require(cc2.get("hit") is True and cst2.get("stale") is False and
                                 cst2.get("inheritedName") == "Enrich Parent" and
                                 len(crows2) == 1 and (crows2[0].get("path") or "").endswith("C.wav"),
                                 f"stale own cache should not shadow fresh parent result: {cst2.get('stale')} {cst2.get('inheritedName')} {len(crows2)}")
                    # 4) cached 路径补齐标签后，文件徽标对旧缓存同样可用
                    fb2 = self.jpost("/api/preference/file_badges", {"paths": [f_c]})
                    it2 = (fb2.get("items") or {}).get(f_c) or {}
                    self.require(it2.get("bucket") in ("liked", "disliked", "uncertain") and it2.get("inherited") is True,
                                 f"file_badges should stay available after stale own cache insert: {fb2}")
                    con.execute("DELETE FROM analysis_cache WHERE cache_key=?", (stale_key,))
                    con.commit()
                finally:
                    con.close()
                return "file_badges api + old-cache tag/classification enrichment + stale own cache shadowing guard"
            finally:
                shutil.rmtree(work, ignore_errors=True)

        self.check("preference: file badges + inherited result enrichment", analysis_inherit_enrich_and_file_badges)

        def _make_wav_folder(parent: Path, name: str, count: int, seconds: float = 1.2):
            work = parent / name
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True)
            rate = 8000
            n = int(rate * seconds)
            for i in range(count):
                freq = 180 + i * 73
                path = work / f"Track {i + 1:02d}.wav"
                with wave.open(str(path), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(rate)
                    frames = bytearray()
                    for k in range(n):
                        val = int(9000 * math.sin(2 * math.pi * freq * k / rate))
                        frames += struct.pack("<h", val)
                    w.writeframes(bytes(frames))
            return "local:" + str(work), work

        def stop_and_resume_folder_analysis():
            base = Path(self.local_path(fx["pref_dir"])).parent
            ref, work = _make_wav_folder(base, "Stop Resume Folder", 18, 1.4)
            start = self.jpost("/api/preference/analyze", {"dir": ref, "includeSubdirs": False})
            self.require(start.get("ok") is True and start.get("job"), f"stop test start: {start}")
            job = start["job"]
            # 先等至少完成 1 首再请求停止，避免首曲未完成就收到停止信号导致 partial=0 的时序抖动
            warm = time.time() + 20
            while time.time() < warm:
                wst = self.jget("/api/preference/analysis_state", params={"job": job})
                if int(wst.get("done") or 0) > 0 or not wst.get("running"):
                    break
                time.sleep(0.05)
            stop = self.jpost("/api/preference/analysis_stop", {"job": job})
            self.require(stop.get("ok") is True and stop.get("stopped") is True,
                         f"analysis stop request failed: {stop}")
            deadline = time.time() + 45
            state = {}
            while time.time() < deadline:
                state = self.jget("/api/preference/analysis_state", params={"job": job})
                if not state.get("running"):
                    break
                time.sleep(0.1)
            self.require(state.get("ok") and state.get("status") == "stopped",
                         f"analysis did not stop cleanly: status={state.get('status')} done={state.get('done')}/{state.get('total')} err={state.get('error')}")
            self.require(state.get("canResume") is True and state.get("partial") is True,
                         f"stopped state should be resumable partial: canResume={state.get('canResume')} partial={state.get('partial')}")
            total = int(state.get("total") or 0)
            done = int(state.get("done") or 0)
            self.require(total == 18 and 0 < done < total, f"stop should keep partial progress: {done}/{total}")
            cache = self.jget("/api/preference/analysis_cache", params={"dir": ref, "includeSubdirs": "0"})
            cst = cache.get("state") or {}
            self.require(cache.get("hit") is True and cst.get("partial") is True and cst.get("canResume") is True,
                         f"partial cache should survive stop: hit={cache.get('hit')} partial={cst.get('partial')} canResume={cst.get('canResume')}")
            pending = int((cst.get("counts") or {}).get("pending") or 0)
            self.require(pending == total - done and int((cst.get("counts") or {}).get("analyzed") or 0) == done,
                         f"partial cache pending mismatch: pending={pending} done={done} counts={cst.get('counts')}")
            resume = self.jpost("/api/preference/analysis_resume", {"dir": ref, "includeSubdirs": False})
            self.require(resume.get("ok") is True and resume.get("job"), f"analysis resume failed: {resume}")
            rjob = resume["job"]
            deadline = time.time() + 60
            final = {}
            while time.time() < deadline:
                final = self.jget("/api/preference/analysis_state", params={"job": rjob})
                if not final.get("running"):
                    break
                time.sleep(0.15)
            self.require(final.get("ok") and final.get("status") == "done",
                         f"resumed analysis not done: status={final.get('status')} err={final.get('error')}")
            fcounts = final.get("counts") or {}
            self.require(int(fcounts.get("total") or 0) == 18 and int(fcounts.get("pending") or 0) == 0 and
                         int(fcounts.get("analyzed") or 0) == 18,
                         f"resumed analysis counts invalid: {fcounts}")
            rows = (final.get("liked") or []) + (final.get("disliked") or []) + (final.get("uncertain") or [])
            self.require(len(rows) == 18 and len({r.get("path") for r in rows}) == 18,
                         f"resumed analysis duplicated or lost rows: {len(rows)}")
            full = self.jget("/api/preference/analysis_cache", params={"dir": ref, "includeSubdirs": "0"})
            fst = full.get("state") or {}
            self.require(full.get("hit") is True and fst.get("partial") is False and
                         int((fst.get("counts") or {}).get("pending") or 0) == 0,
                         f"completed cache should be full, not partial: {fst.get('partial')} {fst.get('counts')}")
            return f"stopped at {done}/{total}, partial cached, resumed to {len(rows)}/{total} without duplicates"

        self.check("running folder analysis can stop with partial progress and resume", stop_and_resume_folder_analysis)

        def task_center_sees_running_job():
            base = Path(self.local_path(fx["pref_dir"])).parent
            ref, work = _make_wav_folder(base, "Task Center Running Job", 30, 1.6)
            try:
                start = self.jpost("/api/preference/analyze", {"dir": ref, "includeSubdirs": True})
                self.require(start.get("ok") is True and start.get("job"), f"running job start failed: {start}")
                job = start["job"]
                deadline = time.time() + 12
                row = None
                tc = {}
                while time.time() < deadline:
                    tc = self.jget("/api/preference/analysis_tasks")
                    for t in (tc.get("tasks") or []):
                        if t.get("jobId") == job and t.get("source") == "job":
                            row = t
                            break
                    if row:
                        break
                    time.sleep(0.05)
                self.require(row is not None and row.get("status") == "running",
                             f"task center should list running immediate job: job={job} row={row} tasks={(tc.get('tasks') or [])[:3]}")
                self.require(row.get("includeSubdirs") is True and int(row.get("total") or 0) == 30 and
                             row.get("taskId") == 0 and row.get("jobId") == job,
                             f"running job fields invalid: {row}")
                counts = tc.get("counts") or {}
                self.require(int(counts.get("running") or 0) >= 1, f"running count missing: {counts}")
                stop = self.jpost("/api/preference/analysis_stop", {"job": job})
                self.require(stop.get("ok") is True, f"stop running job via task center failed: {stop}")
                deadline = time.time() + 45
                st = {}
                while time.time() < deadline:
                    st = self.jget("/api/preference/analysis_state", params={"job": job})
                    if not st.get("running"):
                        break
                    time.sleep(0.1)
                self.require(st.get("ok") and st.get("status") == "stopped",
                             f"running job did not stop cleanly: {st}")
                return "task center merges running immediate-analysis job (source=job, jobId) and stops it"
            finally:
                shutil.rmtree(work, ignore_errors=True)

        self.check("task center lists running immediate analysis job", task_center_sees_running_job)

        def offline_task_stop_and_resume():
            base = Path(self.local_path(fx["pref_dir"])).parent
            ref, work = _make_wav_folder(base, "Offline Stop Folder", 24, 1.6)
            add = self.jpost("/api/preference/offline/add", {"dir": ref, "includeSubdirs": False})
            self.require(add.get("ok") is True and add.get("id"), f"offline stop add failed: {add}")
            tid = int(add["id"])
            chk = self.jpost("/api/preference/offline/check", {"battery": {"charging": True, "percent": 95}})
            self.require((chk.get("tick") or {}).get("eligible") is True and
                         "analysis" in ((chk.get("tick") or {}).get("actions") or []),
                         f"eligible check should start offline worker: {chk.get('tick')}")
            # 等任务真正进入 running 再点停止，覆盖运行中停止的实际路径
            deadline = time.time() + 10
            running = False
            while time.time() < deadline:
                st0 = self.jget("/api/preference/offline/status")
                t0 = next((t for t in (st0.get("tasks") or []) if int(t.get("id") or 0) == tid), None)
                if t0 and t0.get("status") == "running":
                    running = True
                    break
                time.sleep(0.02)
            self.require(running, "offline task never entered running state")
            stop = self.jpost("/api/preference/offline/stop", {"id": tid})
            self.require(stop.get("ok") is True, f"offline stop failed: {stop}")
            deadline = time.time() + 45
            task = None
            st = {}
            while time.time() < deadline:
                st = self.jget("/api/preference/offline/status")
                task = next((t for t in (st.get("tasks") or []) if int(t.get("id") or 0) == tid), None)
                if task and task.get("status") == "paused" and not (st.get("scheduler") or {}).get("workerRunning"):
                    break
                time.sleep(0.15)
            self.require(task and task.get("status") == "paused",
                         f"offline task should become paused: {task} counts={st.get('counts')}")
            self.require(int((st.get("counts") or {}).get("paused") or 0) == 1,
                         f"offline status counts should include paused: {st.get('counts')}")
            done = int(task.get("done") or 0)
            total = int(task.get("total") or 0)
            self.require(total == 24 and 0 < done < total, f"offline paused progress invalid: {done}/{total}")
            cache = self.jget("/api/preference/analysis_cache", params={"dir": ref, "includeSubdirs": "0"})
            cst = cache.get("state") or {}
            self.require(cst.get("partial") is True and cst.get("canResume") is True,
                         f"offline paused cache should be partial/resumable: {cst.get('partial')} {cst.get('canResume')}")
            resume = self.jpost("/api/preference/offline/resume", {"id": tid})
            self.require(resume.get("ok") is True and resume.get("queued") is True,
                         f"offline resume failed: {resume}")
            deadline = time.time() + 60
            task = None
            while time.time() < deadline:
                st = self.jget("/api/preference/offline/status")
                task = next((t for t in (st.get("tasks") or []) if int(t.get("id") or 0) == tid), None)
                if task and task.get("status") == "done" and not (st.get("scheduler") or {}).get("workerRunning"):
                    break
                time.sleep(0.2)
            self.require(task and task.get("status") == "done",
                         f"resumed offline task not done: {task} counts={st.get('counts')}")
            self.require(int(task.get("done") or 0) == 24 and int(task.get("total") or 0) == 24,
                         f"resumed offline progress invalid: {task.get('done')}/{task.get('total')}")
            full = self.jget("/api/preference/analysis_cache", params={"dir": ref, "includeSubdirs": "0"})
            fst = full.get("state") or {}
            self.require(full.get("hit") is True and fst.get("partial") is False and
                         int((fst.get("counts") or {}).get("analyzed") or 0) == 24,
                         f"resumed offline cache incomplete: {fst.get('partial')} {fst.get('counts')}")
            rem = self.jpost("/api/preference/offline/remove", {"id": tid})
            self.require(rem.get("ok") is True, f"offline remove failed: {rem}")
            return f"paused at {done}/{total}, resumed offline to 24/24 with full cache"

        self.check("offline analysis task can stop as paused and resume", offline_task_stop_and_resume)

        def history_survives_retrain_and_rescore():
            st0 = self.jget("/api/preference/state")
            m0 = st0.get("model") or {}
            d = self.jpost("/api/preference/train", {"force": True})
            self.require(d.get("ok") is True, f"retrain start: {d}")
            deadline = time.time() + 45
            t = {}
            while time.time() < deadline:
                t = self.jget("/api/preference/train/state").get("training") or {}
                if not t.get("running"):
                    break
                time.sleep(0.1)
            self.require(t.get("phase") == "done", f"retrain failed: {t}")
            m1 = self.jget("/api/preference/state").get("model") or {}
            # 0.8.36：统一命名主模型原地重训（id 不变，version 更新），不再制造无名新行
            self.require(int(m1.get("id") or 0) == int(m0.get("id") or 0) and int(m1.get("id") or 0) > 0,
                         f"retrain should update the same named model in place: {m0.get('id')} -> {m1.get('id')}")
            self.require(m1.get("version") and m1.get("version") != m0.get("version") and m1.get("name"),
                         f"retrain should refresh version and keep name: {m0.get('version')} -> {m1.get('version')}")
            cache = self.jget("/api/preference/analysis_cache", params={
                "dir": fx["pref_dir"], "includeSubdirs": "1"})
            state = cache.get("state") or {}
            self.require(cache.get("hit") is True and state.get("cached") is True,
                         f"history cache deleted after retrain: {cache}")
            # 0.10.4：重训完成前已用缓存特征同步重评历史分析，缓存直接是新权重结果，不再留旧标签等用户手动重新分析
            self.require(state.get("stale") is False and state.get("voteRefreshNeeded") in (False, None),
                         f"retrained weights should re-score cached history instead of leaving it stale: "
                         f"stale={state.get('stale')} voteRefreshNeeded={state.get('voteRefreshNeeded')}")
            self.require(int(state.get("cachedModelId") or 0) == int(m1.get("id") or 0),
                         f"cached history should stay bound to the retrained model: {state.get('cachedModelId')} vs {m1.get('id')}")
            vers = {(v.get("id"), v.get("ver")) for b in ("liked", "disliked", "uncertain")
                    for x in (state.get(b) or []) for v in (x.get("voteDetail") or []) if isinstance(v, dict)}
            self.require(any(int(vid or 0) == int(m1["id"]) and str(ver or "") == str(m1.get("version") or "")
                             for vid, ver in vers),
                         f"cached rows should carry the new model version votes after rescore: {vers} vs {m1.get('version')}")
            tree = self.jget("/api/preference/analysis_folders")
            api_node = _find_tree_node_by_dir(tree.get("tree") or [], fx["pref_dir"])
            self.require(api_node and api_node.get("cached") is True and api_node.get("stale") is False,
                         f"tree node should not be marked stale after auto rescore: {api_node}")
            return f"same model {m0.get('id')} retrained in place ({m1.get('name')}); history auto re-scored with new weights"

        self.check("training re-scores cached analysis history with new weights (no stale labels)", history_survives_retrain_and_rescore)

        def restarred_track_re_scored_after_retrain():
            """用户场景：某曲被模型判成不喜欢 → 补上打星 → 重训 → 不手动重新分析，缓存标签也应刷新成喜欢。"""
            cache = self.jget("/api/preference/analysis_cache", params={
                "dir": fx["pref_dir"], "includeSubdirs": "1"})
            st0 = cache.get("state") or {}
            disliked0 = [x for x in (st0.get("disliked") or []) if not x.get("pending")]
            self.require(len(disliked0) >= 1, f"need a disliked cached row first: {st0.get('counts')}")
            pick = next((x for x in disliked0 if "Dislike High" in str(x.get("title") or x.get("name") or x.get("path") or "")),
                        disliked0[0])
            p0 = self.local_path(pick.get("path") or "")
            old_ds = pick.get("dislikeScore")
            d = self.jpost("/api/preference/feedback", {
                "path": pick.get("path"), "action": "like", "rating": 5, "source": "api_test"})
            self.require(d.get("ok") is True, f"restar disliked track failed: {d}")
            d = self.jpost("/api/preference/train", {"force": True})
            self.require(d.get("ok") is True and d.get("started") is True, f"retrain after restar failed: {d}")
            deadline = time.time() + 45
            t = {}
            while time.time() < deadline:
                t = self.jget("/api/preference/train/state").get("training") or {}
                if not t.get("running"):
                    break
                time.sleep(0.1)
            self.require(t.get("phase") == "done", f"retrain after restar failed: {t}")
            # 训练 done 返回时重评已完成：直接读缓存，不调用 analyze
            cache2 = self.jget("/api/preference/analysis_cache", params={
                "dir": fx["pref_dir"], "includeSubdirs": "1"})
            st1 = cache2.get("state") or {}
            row = next((x for b in ("liked", "disliked", "uncertain") for x in (st1.get(b) or [])
                        if self.local_path(x.get("path") or "") == p0), None)
            self.require(row is not None, f"restarred track vanished from cached analysis: {st1.get('counts')}")
            self.require(row.get("bucket") == "liked",
                         f"restarred track should be re-scored as liked after retrain, got bucket={row.get('bucket')} "
                         f"like={row.get('likeScore')} dislike={row.get('dislikeScore')} (was dislike={old_ds})")
            self.require(st1.get("stale") is False, f"cache should not be stale right after retrain: {st1.get('stale')}")
            return f"restarred {os.path.basename(p0)} flipped disliked→liked in cached analysis (likeScore={row.get('likeScore')})"

        self.check("re-starring a disliked track refreshes cached analysis after retrain", restarred_track_re_scored_after_retrain)

        def taste_clusters_explain_and_manage():
            lst = self.jget("/api/preference/models")
            main = next(m for m in (lst.get("models") or []) if m.get("kind") != "sub")
            mid = int(main["id"])
            self.require(main.get("isTaste") is True,
                         f"main model should expose taste metadata: {main}")
            cl0 = self.jget("/api/preference/taste/clusters")
            self.require(cl0.get("ok") is True and len(cl0.get("clusters") or []) >= 1,
                         f"style clusters list missing: {cl0}")
            self.require(cl0.get("looseLikeCount", 0) >= 1,
                         f"restarred odd track should stay as individual anchor, not be forced into a cluster: {cl0}")
            mp = cl0.get("map") or {}
            self.require(isinstance(mp.get("points"), list) and len(mp.get("points") or []) == len(cl0["clusters"]),
                         f"style map should expose 2D coordinates for every cluster: {mp}")
            for c in cl0["clusters"]:
                nm = str(c.get("name") or "")
                self.require(bool(nm) and "bpm" not in nm.lower() and
                             not any(ch.isdigit() for ch in nm),
                             f"cluster name should be natural language without technical tokens: {nm}")
                self.require(bool(c.get("description")) and isinstance(c.get("keywords"), list) and
                             isinstance(c.get("xy"), list) and len(c.get("xy")) == 2,
                             f"cluster should expose description/keywords/map xy: {c}")
                self.require(0 <= float(c["xy"][0]) <= 1 and 0 <= float(c["xy"][1]) <= 1,
                             f"cluster map xy out of range: {c.get('xy')}")

            def cached_state():
                return self.jget("/api/preference/analysis_cache", params={
                    "dir": fx["pref_dir"], "includeSubdirs": "1"}).get("state") or {}

            def find_explained_row():
                stc = cached_state()
                for b in ("liked", "disliked", "uncertain"):
                    for row in stc.get(b) or []:
                        main_v = next((v for v in (row.get("voteDetail") or [])
                                       if v.get("kind") == "main"), None)
                        if main_v and main_v.get("explain") and main_v.get("clusterName"):
                            return row, main_v
                return None, None

            row0, mv0 = find_explained_row()
            self.require(row0 is not None and mv0 is not None,
                         "analysis cache rows should carry natural-language explanation from taste model")
            self.require("「" in mv0["explain"] and "「" in ("「%s」" % mv0["clusterName"]),
                         f"explanation should name the matched style cluster: {mv0}")
            self.require(not re.search(r"%|阈值|维度|相似度\d", str(mv0.get("explain") or "")),
                         f"explanation leaked technical tokens: {mv0.get('explain')}")
            target_cid = mv0["clusterId"]
            auto_name = next(c["autoName"] for c in cl0["clusters"] if c["id"] == target_cid)
            rename_to = "夜色温柔"
            r = self.jpost("/api/preference/taste/clusters/op", {
                "action": "rename", "id": target_cid, "name": rename_to})
            self.require(r.get("ok") is True and any(c["id"] == target_cid and c["name"] == rename_to and
                                                     c.get("userNamed") for c in r.get("clusters") or []),
                         f"rename cluster failed: {r}")
            row1, mv1 = find_explained_row()
            self.require(mv1 and any(v.get("clusterName") == rename_to and rename_to in (v.get("explain") or "")
                                     for v in (row1.get("voteDetail") or []) if v.get("kind") == "main"),
                         f"rename should immediately refresh cached explanation: {mv1}")

            # 模型自决：旧的手动拆分/合并/停用/移出接口必须拒绝
            for bad_payload in (
                {"action": "merge", "ids": [target_cid, target_cid]},
                {"action": "toggle", "id": target_cid, "disabled": True},
                {"action": "remove_track", "id": target_cid, "fingerprint": "x"},
                {"action": "split", "id": target_cid},
            ):
                resp = self.post("/api/preference/taste/clusters/op", bad_payload)
                try:
                    bad = resp.json()
                except Exception:
                    bad = {"text": resp.text[:160]}
                self.require(resp.status_code in (200, 400) and bad.get("ok") is False and
                             "模型" in str(bad.get("error") or ""),
                             f"manual cluster override must be rejected ({bad_payload}): {resp.status_code} {bad}")

            # 重训：人工改名保留（按簇 id 沿用），不产生手动锁定等旧状态
            tr = self.jpost("/api/preference/models/%d/train" % mid, {})
            self.require(tr.get("ok") is True, f"retrain main after rename failed to start: {tr}")
            deadline = time.time() + 60
            t = {}
            while time.time() < deadline:
                t = self.jget("/api/preference/train/state").get("training") or {}
                if not t.get("running"):
                    break
                time.sleep(0.15)
            self.require(t.get("phase") == "done", f"retrain after rename failed: {t}")
            cl1 = self.jget("/api/preference/taste/clusters")
            kept = next((c for c in (cl1.get("clusters") or []) if c["id"] == target_cid), None)
            self.require(kept is not None and kept.get("name") == rename_to and kept.get("userNamed") is True and
                         not kept.get("locked"),
                         f"cluster rename should persist across retrain without old manual lock: {kept}")
            rs = self.jpost("/api/preference/taste/clusters/op", {
                "action": "reset_name", "id": target_cid})
            rs_c = next((c for c in (rs.get("clusters") or []) if c["id"] == target_cid), None)
            self.require(rs.get("ok") is True and rs_c is not None and rs_c.get("userNamed") is False and
                         rs_c.get("name") == auto_name,
                         f"reset_name should restore automatic style name: {rs_c} / auto={auto_name}")
            # 还原后再改回夜色温柔，便于后续页面只做展示
            self.jpost("/api/preference/taste/clusters/op", {
                "action": "rename", "id": target_cid, "name": rename_to})
            return "style atlas: unified list + map xy, rename persists, reset auto name, manual overrides rejected"

        self.check("taste style atlas: explanation, rename/reset, map coords, model-owned clustering", taste_clusters_explain_and_manage)

        def taste_v7_algorithm_rules():
            """纯算法回归：个体锚点保留、保守成簇、自然拆分、旧 v6 改名迁移、星图距离合理。"""
            import sys as _sys
            from pathlib import Path as _P
            repo = _P(__file__).resolve().parents[3]
            if str(repo) not in _sys.path:
                _sys.path.insert(0, str(repo))
            from backend import taste_model as tm

            def vec(base, seed=0, noise=0.02):
                v = [0.0] * 96
                v[base] = 1.0
                for k in range(4):
                    v[(base + 1 + k + seed) % 96] = noise * (1 if (seed + k) % 2 == 0 else -1)
                return tm._unit(v)

            def like_sample(fp, v, concepts=None, rating=5):
                return {"fingerprint": fp, "kind": "like", "rating": rating,
                        "title": fp, "artist": "Algo", "concepts": concepts or [0.0] * 23,
                        "profile": {"energy": 0.5, "rhythm": 0.1, "brightness": 0.4},
                        "rep": {"mx": v}}

            samples = []
            for i in range(5):
                samples.append(like_sample("A%d" % i, vec(0, i), [0.8, 0.2] + [0.0] * 21))
            for i in range(5):
                samples.append(like_sample("B%d" % i, vec(10, i), [0.0] * 5 + [0.8] + [0.0] * 17, 4))
            for i, d in enumerate((30, 50)):
                samples.append(like_sample("U%d" % i, vec(d, 0), rating=3))
            for i in range(5):
                samples.append({"fingerprint": "D%d" % i, "kind": "dislike", "rating": 0,
                                "title": "D%d" % i, "artist": "Algo", "rep": {"mx": vec(60, i)}})
            samples.append({"fingerprint": "DU0", "kind": "dislike", "rating": 0,
                            "title": "DU0", "artist": "Algo", "rep": {"mx": vec(80, 0)}})
            w, meta = tm.train_taste_map(samples, {"algo": "taste_map_v1"}, "algo-v1")
            self.require(len(w["clusters"]) == 2 and len(w["negClusters"]) == 1,
                         f"5 cohesive songs should form a style cluster, odd songs stay loose: "
                         f"like={len(w['clusters'])} neg={len(w['negClusters'])} loose={len(w['looseLikes'])}/{len(w['looseDislikes'])}")
            self.require(len(w["looseLikes"]) == 2 and len(w["looseDislikes"]) == 1,
                         f"individual anchors should be preserved outside clusters: {len(w['looseLikes'])}/{len(w['looseDislikes'])}")
            names = [c["name"] for c in w["clusters"] + w["negClusters"]]
            self.require(len(names) == len(set(names)) and all("其二" not in n for n in names) and
                         all(not any(ch.isdigit() for ch in n) for n in names),
                         f"cluster names must be unique natural language without 其二/numbers: {names}")
            t_a = tm.score_taste(w, vec(0, 1))
            self.require(t_a["vote"] == "liked" and t_a["explainKind"] == "like" and t_a["clusterName"],
                         f"new song near style A should be liked with style name: {t_a}")
            t_u = tm.score_taste(w, vec(30, 0))
            self.require(t_u["vote"] == "liked" and t_u["explainKind"] == "individual" and
                         "固定风格" in t_u["explain"],
                         f"unique loose favorite should still be liked via individual anchor: {t_u}")
            t_d = tm.score_taste(w, vec(60, 1))
            self.require(t_d["vote"] == "disliked" and t_d["explainKind"] == "dislike",
                         f"new song near dislike style should be disliked: {t_d}")

            # 保守成簇：只新增 2 首相似新歌，不足以立新风格，仍留在个体池
            samples2 = list(samples) + [like_sample("C0", vec(20, 0)), like_sample("C1", vec(20, 1))]
            w2, _ = tm.train_taste_map(samples2, w, "algo-v2")
            self.require(len(w2["clusters"]) == 2 and len(w2["looseLikes"]) == 4,
                         f"2 extra similar songs must not create a new style cluster: {len(w2['clusters'])} / {len(w2['looseLikes'])}")
            # 再补 2 首（共 4 首）才保守地长成第三种风格
            samples3 = list(samples2) + [like_sample("C2", vec(20, 2)), like_sample("C3", vec(20, 3))]
            w3, meta3 = tm.train_taste_map(samples3, w2, "algo-v3")
            self.require(len(w3["clusters"]) == 3 and len(w3["looseLikes"]) == 2,
                         f"4 cohesive songs should grow a 3rd style cluster: {len(w3['clusters'])} / {len(w3['looseLikes'])}")

            # 旧 v6 人工改名按成员重合度迁移
            old_v6 = {
                "algo": "taste_map_v1", "clusters": [{
                    "id": "c1", "kind": "like", "name": "旧名也温柔", "autoName": "旧名",
                    "userNamed": True, "status": "formal",
                    "members": [{"fp": "A%d" % i, "v": vec(0, i)} for i in range(5)],
                }], "negClusters": [],
            }
            wm, _ = tm.train_taste_map(samples, old_v6, "algo-vm")
            self.require(any(c["userNamed"] and c["name"] == "旧名也温柔" for c in wm["clusters"]),
                         f"old v6 user-renamed cluster should migrate by member overlap: {[c['name'] for c in wm['clusters']]}")

            # 星图：同风格更近、异风格更远；坐标范围 0..1
            mp = tm.build_style_map(w)
            pts = {p["id"]: p for p in mp["points"]}
            cs = w["clusters"] + w["negClusters"]
            by_name = {c["name"]: pts[c["id"]] for c in cs}
            nA = next(c["name"] for c in w["clusters"] if any(m["fp"] == "A0" for m in c["members"]))
            nB = next(c["name"] for c in w["clusters"] if any(m["fp"] == "B0" for m in c["members"]))
            nD = next(c["name"] for c in w["negClusters"])

            def dd(a, b):
                return ((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2) ** 0.5
            self.require(dd(by_name[nA], by_name[nB]) < dd(by_name[nA], by_name[nD]),
                         f"map should put similar styles closer than unlike styles: {by_name}")
            self.require(all(0 <= p["x"] <= 1 and 0 <= p["y"] <= 1 for p in mp["points"] + mp["loose"]),
                         f"map coordinates should stay in 0..1: {mp}")
            return "v7 rules: conservative >=4 clustering, loose anchors scored, rename migration, map distance sane"

        self.check("taste model v7 conservative clustering + individual anchors + style map", taste_v7_algorithm_rules)

        def taste_v9_centered_rep_and_vote():
            """0.13.1 回归：去基线表征让带共同概率基线的多风格曲库能拆出多簇；投票不再把差评判成喜欢。"""
            import random as _random
            import sys as _sys
            from pathlib import Path as _P
            repo = _P(__file__).resolve().parents[3]
            if str(repo) not in _sys.path:
                _sys.path.insert(0, str(repo))
            from backend import pref_models as pm
            from backend import semantic as semlib
            from backend import taste_model as tm

            # 1) 投票边界：ds > ls 时必须绝不是 liked（旧版 0<=ds-ls<0.02 会误投 liked）
            th = {"tLike": 0.60, "tDislike": 0.60, "margin": 0.02}
            for diff in (0.001, 0.005, 0.01, 0.019, 0.03, 0.08):
                v = tm._vote_from_scores(0.70, 0.70 + diff, th, True, True)
                self.require(v != "liked", f"ds > ls must never be liked (diff={diff}): {v}")
            self.require(tm._vote_from_scores(0.70, 0.70, th, True, True) != "liked",
                         "tie with dislikes present should stay uncertain instead of liked")
            self.require(tm._vote_from_scores(0.70, 0.65, th, True, True) == "liked",
                         "clear like margin should still vote liked")
            self.require(tm._vote_from_scores(0.70, 0.72, th, True, True) == "disliked",
                         "clear dislike margin should vote disliked")

            # 2) 带共同概率基线的三风格合成画像：去基线后同风格更近、异风格更远
            keys = [c["key"] for c in semlib.CONCEPTS]
            styles = {
                "A": {"piano": .85, "strings": .75, "ensemble": .78, "classical_style": .85,
                      "ambient_chill": .60, "calm": .80, "melancholy": .65, "instrumental": .70},
                "B": {"guitar": .85, "drums": .80, "male_vocal": .75, "singing": .80,
                      "rock_metal": .85, "indie_alternative": .60, "energetic": .85, "raw_edgy": .80},
                "C": {"synth": .85, "drums": .75, "female_vocal": .60, "singing": .65,
                      "electronic_style": .85, "pop": .65, "energetic": .70, "dreamy": .70},
            }
            rng = _random.Random(42)
            items = []
            for st, peaks in styles.items():
                for i in range(4):
                    concepts = {k: 0.42 for k in keys}  # 所有歌共享正分基线
                    concepts.update(peaks)
                    for k in keys:
                        concepts[k] = round(max(.02, min(.98, concepts[k] + rng.uniform(-.05, .05))), 3)
                    emb = [0.05 + rng.uniform(0, .03) for _ in range(pm.EMB_DIM)]
                    base = {"A": 0, "B": 120, "C": 240}[st]
                    for j in range(base, base + 60):
                        emb[j] += 0.6 + rng.uniform(-.08, .08)
                    sem = {"concepts": concepts, "emb": [max(0.0, x) for x in emb], "scores": [0.0] * 100}
                    rep = pm.build_rep([0.0] * 66, {}, sem)
                    items.append((st, i, sem, rep))
            self.require(all(len(r["cv"]) == pm.CV_DIM and len(r["mx"]) == pm.MAIN_IN_DIM and
                             r.get("featureVersion") == pm.FEATURE_VERSION for _, _, _, r in items),
                         "centered representation shape/version mismatch")

            def cos(a, b):
                return sum(x * y for x, y in zip(a, b))
            for key in ("cv", "mx"):
                within = [cos(items[i][3][key], items[j][3][key]) for i in range(len(items))
                          for j in range(i + 1, len(items)) if items[i][0] == items[j][0]]
                cross = [cos(items[i][3][key], items[j][3][key]) for i in range(len(items))
                         for j in range(i + 1, len(items)) if items[i][0] != items[j][0]]
                self.require(min(within) > max(cross) + 0.25,
                             f"centered {key} should separate shared-baseline styles: "
                             f"within_min={min(within):.3f} cross_max={max(cross):.3f}")

            samples = []
            for st, i, sem, rep in items:
                samples.append({
                    "fingerprint": "%s%d" % (st, i), "kind": "like" if st in ("A", "B") else "dislike",
                    "rating": 5 if st in ("A", "B") else 0, "title": "%s%d" % (st, i),
                    "artist": "Algo", "rep": rep, "semantic": sem,
                    "concepts": semlib.model_concepts_from_profile(sem),
                })
            w4, meta4 = tm.train_taste_map(samples, None, "v9-test")
            self.require(meta4["clusterCount"] == 2 and meta4["negClusterCount"] == 1,
                         f"two like styles + one dislike style must form 3 clusters, not 1+1: "
                         f"like={meta4['clusterCount']} neg={meta4['negClusterCount']} "
                         f"loose={meta4['looseLikeCount']}/{meta4['looseDislikeCount']}")
            self.require(bool(meta4.get("nativeMode")) and bool(w4.get("native")) and
                         len(w4["native"]["embMean"]) == pm.EMB_DIM,
                         "native MusicNN stats should be stored with the taste model")
            self.require(meta4["selfCheck"].get("dislikeMisjudgedAsLike") == 0.0,
                         f"no disliked anchor should be misjudged as liked: {meta4['selfCheck']}")
            for st, i, sem, rep in items[::4]:
                qv = pm.build_native(sem, {}, [0.0] * 66, w4["native"])
                out = tm.score_taste(w4, qv)
                self.require(out["vote"] == ("disliked" if st == "C" else "liked"),
                             f"held-out style {st} should score correctly: {out}")

            # 旧 0.13.0 taste_map_v3 人工改名按成员重合度迁移
            old_v3 = {
                "algo": "taste_map_v3", "clusters": [{
                    "id": "c9", "kind": "like", "name": "我的旧夜色", "autoName": "旧名",
                    "userNamed": True, "status": "formal",
                    "members": [{"fp": "A%d" % i} for i in range(4)],
                }], "negClusters": [],
            }
            wm4, _ = tm.train_taste_map(samples, old_v3, "v9-mig")
            self.require(any(c.get("userNamed") and c.get("name") == "我的旧夜色" for c in wm4["clusters"]),
                         f"old v3 user-renamed cluster should migrate by member overlap: {[c.get('name') for c in wm4['clusters']]}")
            return "centered concepts separate multi-style library, symmetric vote never turns ds>ls into liked, v3 rename migrated"

        self.check("taste model v9 centered representation, adaptive clustering and symmetric vote", taste_v9_centered_rep_and_vote)


        def taste_v10_native_feature_space_and_uncertainty():
            """0.14.0 回归：919 维原生 MusicNN 表征 + 绝对语义相似度校准，必须出现真实待定且多风格可拆。"""
            import random as _random
            import sys as _sys
            from pathlib import Path as _P
            repo = _P(__file__).resolve().parents[3]
            if str(repo) not in _sys.path:
                _sys.path.insert(0, str(repo))
            from backend import pref_models as pm
            from backend import semantic as semlib
            from backend import taste_model as tm

            rng = _random.Random(202614)
            labels = semlib.load_labels()
            peaks_by_style = {
                "A": ["piano", "strings", "classical"],
                "B": ["guitar", "drums", "rock", "metal"],
                "C": ["synth", "electronic", "dance", "techno"],
                "D": ["flute", "folk", "acoustic", "country"],
            }
            base_idx = {"A": 0, "B": 120, "C": 240, "D": 360}

            def mk(style):
                scores = [max(0.0, min(1.0, 0.12 + rng.uniform(-0.02, 0.02))) for _ in range(pm.NATIVE_TAG_DIM)]
                for p in peaks_by_style[style]:
                    for idx, lab in enumerate(labels):
                        if lab == p:
                            scores[idx] = min(0.95, 0.65 + rng.uniform(-0.06, 0.06))
                emb = [0.2 + rng.uniform(0.0, 0.02) for _ in range(pm.EMB_DIM)]
                b0 = base_idx[style]
                for j in range(b0, b0 + 90):
                    emb[j] += 0.8 + rng.uniform(-0.08, 0.08)
                sem = {"scores": scores, "emb": emb, "concepts": semlib._scores_to_concepts(scores)}
                prof = {"energy": 0.5, "brightness": 0.4, "dynamics": 0.45, "rhythm": 0.1, "harmonicity": 0.5}
                return sem, prof

            samples = []
            for st, kind in (("A", "like"), ("B", "like"), ("C", "dislike")):
                for i in range(4):
                    sem, prof = mk(st)
                    samples.append({
                        "fingerprint": "%s%d" % (st, i), "kind": kind,
                        "rating": 5 if kind == "like" else 0, "title": "%s%d" % (st, i), "artist": "Algo",
                        "semantic": sem, "profile": prof, "vec": [0.1] * 128,
                        "concepts": semlib.model_concepts_from_profile(sem),
                    })
            background = []
            for i in range(16):
                sem, prof = mk("D" if i < 10 else rng.choice("ABCD"))
                background.append({"fingerprint": "BG%d" % i, "semantic": sem, "profile": prof, "vec": [0.1] * 128})

            w5, meta5 = tm.train_taste_map(samples, None, "v10-test", background=background)
            self.require(meta5["clusterCount"] == 2 and meta5["negClusterCount"] == 1,
                         f"native feature space must split 2 liked styles + 1 disliked style: {meta5}")
            self.require(bool(meta5.get("nativeMode")) and meta5["selfCheck"].get("featureDim") == pm.NATIVE_DIM,
                         f"native feature dim should be 919, not old 96: {meta5.get('selfCheck')}")
            anchors = [m for c in w5["clusters"] + w5["negClusters"] for m in c.get("members") or []]
            self.require(anchors and all(len(m.get("v") or []) == pm.NATIVE_DIM for m in anchors),
                         "all native anchors should be full 919-dim vectors (no 96-dim projection)")
            th5 = w5["thresholds"]
            self.require(th5.get("mode") == "raw" and not w5.get("scoreNorm") and th5.get("margin", 0) >= 0.03,
                         f"native absolute-similarity thresholds with symmetric margin required: {th5}")
            self.require(0.0 < float(meta5["selfCheck"].get("bgUncertainRate") or 0.0) < 1.0,
                         f"background songs should include a real uncertain band: {meta5['selfCheck']}")
            self.require(meta5["selfCheck"].get("dislikeMisjudgedAsLike") == 0.0,
                         f"disliked anchors must never be hard-voted liked: {meta5['selfCheck']}")
            self.require(len(w5.get("clusters") or []) == 2 and
                         len({c["name"] for c in w5["clusters"] + w5["negClusters"]}) == 3,
                         "each native style cluster should have a distinct natural name")

            def qvec(style):
                sem, prof = mk(style)
                return pm.build_native(sem, prof, [0.1] * 128, w5["native"])

            for style, want in (("A", "liked"), ("B", "liked"), ("C", "disliked"), ("D", "uncertain")):
                out = tm.score_taste(w5, qvec(style))
                self.require(out["vote"] == want,
                             f"native style {style} should be {want}, got {out}")
            # 未成风格/普通听感也必须能明确落到待定，而不是在喜欢/不喜欢里硬选
            self.require(tm.score_taste(w5, qvec("D"))["explainKind"] == "uncertain",
                         "neutral style should explain as uncertain")
            return ("native 919-dim multi-style split, absolute-similarity thresholds, real uncertain band, "
                    "old 96-dim projection bypassed")

        self.check("taste model v10 native MusicNN feature space and explicit uncertainty", taste_v10_native_feature_space_and_uncertainty)


        def taste_v11_multimodal_fused_and_recluster():
            """0.16.0 回归：MusicNN+YAMNet 融合 1966 维、从零重聚拆分多风格、旧大簇重训不粘附。"""
            import random as _random
            import sys as _sys
            from pathlib import Path as _P
            repo = _P(__file__).resolve().parents[3]
            if str(repo) not in _sys.path:
                _sys.path.insert(0, str(repo))
            from backend import pref_models as pm
            from backend import semantic as semlib
            from backend import taste_model as tm

            rng = _random.Random(202616)
            mn_idx = {c["key"]: i for i, c in enumerate(semlib._concept_defs())}
            yn_keys = list(pm.YAMNET_TASTE_CONCEPT_KEYS)
            styles = {
                "A": (["piano", "strings", "classical_style", "ensemble"],
                      ["orchestra", "strings", "piano", "classical"], 0),
                "B": (["guitar", "drums", "rock_metal", "male_vocal"],
                      ["guitar", "drums", "rock_metal", "bass_guitar"], 140),
                "C": (["synth", "electronic_style", "energetic", "drums"],
                      ["synth", "electronic", "percussive", "drums"], 280),
            }

            def mk(style):
                mn_peaks, yn_peaks, base = styles[style]
                scores = [0.06 + rng.uniform(-0.01, 0.01) for _ in range(100)]
                for pk in mn_peaks:
                    for k, idx in mn_idx.items():
                        if pk in k:
                            scores[idx] = min(0.95, 0.72 + rng.uniform(-0.04, 0.04))
                emb = [0.12 + rng.uniform(0.0, 0.02) for _ in range(pm.EMB_DIM)]
                for j in range(base, base + 80):
                    emb[j] += 0.85 + rng.uniform(-0.05, 0.05)
                sem = {"scores": scores, "emb": emb, "concepts": semlib._scores_to_concepts(scores)}
                ycp = {k: 0.08 + rng.uniform(-0.015, 0.015) for k in yn_keys}
                for pk in yn_peaks:
                    ycp[pk] = min(0.95, 0.78 + rng.uniform(-0.04, 0.04))
                yemb = [0.08 + rng.uniform(0.0, 0.015) for _ in range(pm.YAMNET_EMB_DIM)]
                for j in range(base, base + 100):
                    yemb[j] += 0.85 + rng.uniform(-0.05, 0.05)
                sy = {"scores": [0.02] * pm.YAMNET_TAG_DIM, "emb": yemb, "concepts": ycp}
                prof = {"energy": 0.5, "brightness": 0.4, "dynamics": 0.45, "rhythm": 0.1, "harmonicity": 0.5}
                return sem, sy, prof

            samples = []
            # 不均衡双喜欢风格：A 20 首 + B 5 首；另外 dislikes 4 首
            for st, kind, n in (("A", "like", 20), ("B", "like", 5), ("C", "dislike", 4)):
                for i in range(n):
                    sem, sy, prof = mk(st)
                    samples.append({
                        "fingerprint": "%s%d" % (st, i), "kind": kind,
                        "rating": 4 if kind == "like" else 0, "title": "%s%d" % (st, i),
                        "artist": "Algo", "semantic": sem, "semantic_y": sy,
                        "profile": prof, "vec": [0.1] * 66,
                    })
            bg = []
            for i in range(8):
                sem, sy, prof = mk("A" if i < 4 else "B")
                bg.append({"fingerprint": "BG%d" % i, "semantic": sem, "semantic_y": sy,
                           "profile": prof, "vec": [0.1] * 66})

            w6, m6 = tm.train_taste_map(samples, None, "v11-test", background=bg, require_fused=True)
            self.require(m6["multimodalMode"] is True and m6["featureDim"] == pm.TASTE_FUSED_DIM == 1966 and
                         m6["selfCheck"].get("engines") == ["musicnn", "yamnet"],
                         f"v11 must use fused 1966-dim features: {m6.get('featureDim')} {m6.get('engines')}")
            self.require(m6["clusterCount"] >= 2 and m6["negClusterCount"] == 1,
                         f"imbalanced two-like-style library must still split minority style: "
                         f"like={m6['clusterCount']} neg={m6['negClusterCount']} loose={m6['looseLikeCount']}/{m6['looseDislikeCount']}")
            anchors = [m for c in w6["clusters"] + w6["negClusters"] for m in c.get("members") or []]
            self.require(anchors and all(len(m.get("v") or []) == pm.TASTE_FUSED_DIM for m in anchors),
                         "all fused anchors must be full 1966-dim vectors")

            def qvec(style):
                sem, sy, prof = mk(style)
                return pm.build_taste_vector(sem, sy, prof, [0.1] * 66, w6["native"])
            for st, want in (("A", "liked"), ("B", "liked"), ("C", "disliked")):
                out = tm.score_taste(w6, qvec(st))
                self.require(out["vote"] == want, f"fused style {st} should be {want}, got {out}")

            # 旧单一大簇 + 人工改名：重训必须从零重聚，不能继续沿用旧簇成员；改名落到最大重叠子簇
            all_like_fps = [s["fingerprint"] for s in samples if s["kind"] == "like"]
            old_mega = {
                "algo": "taste_map_v5",
                "clusters": [{"id": "c9", "kind": "like", "name": "我的旧管弦夜", "userNamed": True,
                              "members": [{"fp": fp} for fp in all_like_fps]}],
                "negClusters": [],
            }
            w7, m7 = tm.train_taste_map(samples, old_mega, "v11-mig", background=bg, require_fused=True)
            self.require(m7["clusterCount"] >= 2 and m7["looseLikeCount"] < 25,
                         f"old merged mega cluster should re-partition from scratch: clusters={m7['clusterCount']} loose={m7['looseLikeCount']}")
            named = [c for c in w7["clusters"] if c.get("userNamed")]
            self.require(len(named) == 1 and named[0].get("name") == "我的旧管弦夜",
                         f"old user rename should follow the largest-overlap new cluster: {[c.get('name') for c in w7['clusters']]}")
            self.require(not any((c.get("lastAction") == "kept" and len(c.get("members") or []) == len(all_like_fps))
                                 for c in w7["clusters"]), "old mega cluster must not be carried as a single kept cluster")

            # 强制双引擎：缺少 YAMNet 画像必须拒绝，不能静默降级为单引擎
            bad = [dict(samples[0], semantic_y=None)]
            try:
                tm.train_taste_map(bad, None, "v11-bad", require_fused=True)
                self.require(False, "require_fused must reject samples missing YAMNet")
            except ValueError:
                pass
            return ("1966-dim MusicNN+YAMNet fused training splits imbalanced two-style likes, "
                    "legacy mega cluster re-partitions with rename migration, missing YAMNet rejected")

        self.check("taste model v11 multimodal fused features + fresh re-clustering", taste_v11_multimodal_fused_and_recluster)


        def auto_train_follows_same_gate():
            for ref, rating in ((fx["pref_like_a"], 4), (fx["pref_like_b"], 3)):
                d = self.jpost("/api/preference/feedback", {
                    "path": ref, "action": "like", "rating": rating, "source": "api_test"})
                self.require(d.get("ok") is True, f"new feedback before auto train: {d}")
            st = self.jpost("/api/preference/settings", {"auto_train": True, "auto_threshold": 2})
            self.require(st.get("ok") is True and st["auto"]["enabled"] is True, f"auto settings: {st}")
            # 用一份从未分析过的目录副本入队：重训会自动重评已有缓存，已分析目录不再需要重复入队
            auto_src = Path(self.local_path(fx["ui_pref_dir"]))
            auto_dir = auto_src.parent / "Auto Gate Queue"
            if auto_dir.exists():
                shutil.rmtree(auto_dir)
            shutil.copytree(auto_src, auto_dir)
            add = self.jpost("/api/preference/offline/add", {"dir": f"local:{auto_dir}", "includeSubdirs": True})
            self.require(add.get("ok") is True and add.get("id"), f"auto gate add: {add}")
            busy_cpu = {"idle": False, "perCpu": 0.92}
            idle_cpu = {"idle": True, "perCpu": 0.08}
            chk = self.jpost("/api/preference/offline/check", {
                "battery": {"charging": False, "percent": 99}, "cpu": idle_cpu})
            self.require((chk.get("tick") or {}).get("eligible") is False and
                         "train" not in ((chk.get("tick") or {}).get("actions") or []),
                         f"auto train should not run off-power: {chk.get('tick')}")
            self.require((self.jget("/api/preference/train/state").get("training") or {}).get("running") is False,
                         "training started without power gate")
            pend0 = self.jget("/api/preference/models").get("pendingTrain")
            self.require(int(pend0 or 0) >= 1, f"pending train reminder should show new changes: {pend0}")
            chk_busy = self.jpost("/api/preference/offline/check", {
                "battery": {"charging": True, "percent": 90}, "cpu": busy_cpu})
            tick_busy = chk_busy.get("tick") or {}
            self.require(tick_busy.get("eligible") is True and
                         "train" not in (tick_busy.get("actions") or []) and
                         (tick_busy.get("cpu") or {}).get("idle") is False,
                         f"auto train should wait when system CPU is busy: {tick_busy}")
            self.require((self.jget("/api/preference/train/state").get("training") or {}).get("running") is False,
                         "training started while system CPU was busy")
            chk = self.jpost("/api/preference/offline/check", {
                "battery": {"charging": True, "percent": 90}, "cpu": idle_cpu})
            tick = chk.get("tick") or {}
            self.require(tick.get("eligible") is True and "train" in (tick.get("actions") or []),
                         f"eligible should trigger auto training first: {tick}")
            self.require("analysis" not in (tick.get("actions") or []),
                         f"analysis should wait for training round: {tick}")
            deadline = time.time() + 45
            t = {}
            while time.time() < deadline:
                t = self.jget("/api/preference/train/state").get("training") or {}
                if not t.get("running"):
                    break
                time.sleep(0.1)
            self.require(t.get("phase") == "done", f"auto training failed: {t}")
            mid = self.jget("/api/preference/offline/status")
            self.require((mid.get("counts") or {}).get("waiting") == 1 and (mid.get("counts") or {}).get("done") == 0,
                         f"queue should stay waiting after train round: {mid.get('counts')}")
            self.require(int(self.jget("/api/preference/models").get("pendingTrain") or 0) == 0,
                         "pending train reminder should reset after training")
            chk2 = self.jpost("/api/preference/offline/check", {
                "battery": {"charging": True, "percent": 90}, "cpu": idle_cpu})
            tick2 = chk2.get("tick") or {}
            self.require(tick2.get("eligible") is True and "analysis" in (tick2.get("actions") or []),
                         f"next eligible tick should start queued analysis: {tick2}")
            deadline = time.time() + 60
            end = {}
            while time.time() < deadline:
                end = self.jget("/api/preference/offline/status")
                c = end.get("counts") or {}
                if c.get("waiting") == 0 and c.get("running") == 0 and not (end.get("scheduler") or {}).get("workerRunning"):
                    break
                time.sleep(0.25)
            c = end.get("counts") or {}
            self.require(c.get("done") == 1, f"queued analysis after auto training not done: {c} {end.get('tasks')}")
            self.jpost("/api/preference/offline/clear", {})
            return "auto training follows charging + SOC + system-CPU-idle gate, pending is reminder-only, wins the round, then queue runs next tick"

        self.check("auto training follows the same charging/SOC gate and yields to the queue", auto_train_follows_same_gate)

        def multi_model_lifecycle_and_vote():
            def names_of(m):
                return sorted(os.path.basename((t.get("path") or "").replace("local:", "")) for t in (m.get("trainTracks") or []))

            def ensure_main_ready():
                lst = self.jget("/api/preference/models")
                ms = lst.get("models") or []
                mains = [m for m in ms if m.get("kind") != "sub"]
                self.require(len(mains) == 1 and int(ms[0]["id"]) == int(mains[0]["id"]),
                             f"exactly one main model and it must be first in list: {[(m['id'], m.get('kind')) for m in ms]}")
                main = mains[0]
                if not main.get("hasWeights") or main.get("status") != "published":
                    tr = self.jpost("/api/preference/models/%d/train" % int(main["id"]), {})
                    self.require(tr.get("ok") is True, f"main train start failed: {tr}")
                    deadline = time.time() + 60
                    while time.time() < deadline:
                        t = self.jget("/api/preference/train/state").get("training") or {}
                        if not t.get("running"):
                            break
                        time.sleep(0.2)
                    self.require(t.get("phase") == "done", f"main train did not finish: {t}")
                    main = [m for m in self.jget("/api/preference/models")["models"] if m.get("kind") != "sub"][0]
                self.require(main.get("status") == "published" and main.get("hasWeights") is True,
                             f"main model must auto-publish after training: {main.get('status')}, hasWeights={main.get('hasWeights')}")
                return main, lst.get("pools") or {}

            main0, pools = ensure_main_ready()
            liked = pools.get("liked") or []
            disliked = pools.get("disliked") or []
            self.require(len(liked) >= 2 and len(disliked) >= 1,
                         f"main pools should have liked & shared disliked: {len(liked)}/{len(disliked)}")
            lib1 = fx["ui_pref_one"]
            lib2 = fx["ui_pref_dir"] + "/Pref Two.flac"

            # 1) 主模型全局唯一：再发 kind='main' 的新建请求只指向既有主模型，绝不创建第二个
            mm = self.jpost("/api/preference/models", {"name": "主模型", "kind": "main",
                                                       "tracks": [{"path": lib1}]})
            self.require(mm.get("ok") is True and mm.get("alreadyExists") is True and
                         int(mm["model"]["id"]) == int(main0["id"]) and mm["model"]["kind"] == "main",
                         f"kind=main create must reuse unique main model: {mm.get('model')}")
            self.require(len([m for m in mm["model"]["trainTracks"]]) == len(liked) and len(liked) > 0 and
                         sorted(t.get("fingerprint") for t in mm["model"]["trainTracks"]) ==
                         sorted(x.get("fingerprint") for x in liked),
                         f"main model create/tracks must always auto-select all starred likes: tt={len(mm['model']['trainTracks'])} liked={len(liked)}")
            # 主模型选曲更新也忽略手动列表，保持全选打星曲目
            mt_main = self.jpost("/api/preference/models/%d/tracks" % int(main0["id"]), {"tracks": [{"path": lib2}]})
            self.require(mt_main.get("ok") is True and len(mt_main["model"]["trainTracks"]) == len(liked),
                         f"main tracks endpoint must keep auto-select all likes: {mt_main.get('total')}")

            # 2) 子模型：绑定文件夹歌单 -> 排除记忆 -> 文件夹加曲追加
            vbase = Path(self.local_path(fx["pref_dir"])).parent
            sf_ref, sf_dir = _make_wav_folder(vbase, "Sub Style Folder", 3, 1.0)
            f1, f2, f3 = ["Track 01.wav", "Track 02.wav", "Track 03.wav"]
            # 从曲库/目录直接建子模型（手动 tracks 兼容）
            d = self.jpost("/api/preference/models", {"name": "测试手动子模型", "kind": "sub",
                                                      "tracks": [{"path": lib1}, {"path": lib2}]})
            self.require(d.get("ok") is True and d["model"]["status"] == "draft" and
                         len(d["model"]["trainTracks"]) == 2 and all(t.get("fingerprint") for t in d["model"]["trainTracks"]),
                         f"manual sub model create failed: {d}")
            self.client.delete("/api/preference/models/%d" % int(d["model"]["id"]))

            d = self.jpost("/api/preference/models", {
                "name": "测试歌单子模型", "kind": "sub", "tracks": [],
                "folders": [{"path": sf_ref, "includeSubdirs": False}], "excludePaths": []})
            self.require(d.get("ok") is True and d.get("model"), f"create folder-bound sub model: {d}")
            m0 = d["model"]
            mid = int(m0["id"])
            self.require(m0["status"] == "draft" and sorted(names_of(m0)) == sorted([f1, f2, f3]) and
                         len(m0.get("sourceFolders") or []) == 1,
                         f"folder-bound sub model should auto-import folder songs: {names_of(m0)}, folders={m0.get('sourceFolders')}")

            # 排除其中一首，排除记忆持久保存
            excl_path = str(sf_dir / f2)
            excl_uri = next((t["path"] for t in m0["trainTracks"] if (t["path"] or "").endswith(f2)), excl_path)
            up_ex = self.jpost("/api/preference/models/%d/tracks" % mid, {
                "tracks": [], "folders": [{"path": sf_ref, "includeSubdirs": False}], "excludePaths": [excl_uri]})
            self.require(up_ex.get("ok") is True and names_of(up_ex["model"]) == [f1, f3] and
                         any(str(x).endswith(f2) for x in (up_ex["model"].get("excludedPaths") or [])),
                         f"excludePaths should remove track from selection: {names_of(up_ex['model'])}, excl={up_ex['model'].get('excludedPaths')}")

            # 文件夹新增两首后同步：新增曲目追加进来，但已排除的 f2 绝不加回
            for nm, hz in (("Track 04.wav", 520), ("Track 05.wav", 590)):
                with wave.open(str(sf_dir / nm), "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
                    w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(2 * math.pi * hz * k / 8000))) for k in range(8000)))
            sy1 = self.jpost("/api/preference/models/%d/sync" % mid, {})
            self.require(sy1.get("ok") is True and sy1.get("added", 0) >= 2 and
                         sorted(names_of(sy1["model"])) == sorted([f1, f3, "Track 04.wav", "Track 05.wav"]),
                         f"sync must append new folder songs and keep excluded song out: added={sy1.get('added')} names={names_of(sy1['model'])}")
            sy2 = self.jpost("/api/preference/models/%d/sync" % mid, {})
            self.require(sy2.get("ok") is True and sy2.get("added", 0) == 0 and len(names_of(sy2["model"])) == 4,
                         f"repeat sync must be idempotent (no duplicates): {sy2.get('added')}, {names_of(sy2['model'])}")

            # 未训练前不能开启打分；重名保护与改名
            p0 = self.post("/api/preference/models/%d/publish" % mid, {"published": True})
            self.require(p0.status_code == 400, f"publish before training should be rejected: {p0.status_code}")
            rn = self.jpost("/api/preference/models/%d/rename" % mid, {"name": "重命名子模型"})
            self.require(rn.get("ok") is True and rn["model"]["name"] == "重命名子模型", f"rename: {rn}")
            dup_c = self.post("/api/preference/models", {"name": "重命名子模型", "kind": "sub", "tracks": [{"path": lib1}]})
            self.require(dup_c.status_code == 400 and "同名" in dup_c.text, f"duplicate name create must be 400: {dup_c.status_code}")
            main_nm = main0.get("name") or "主模型"
            dup_r = self.post("/api/preference/models/%d/rename" % mid, {"name": main_nm})
            self.require(dup_r.status_code == 400 and "同名" in dup_r.text, f"duplicate name rename must be 400: {dup_r.status_code}")

            # 训练完成后自动参与打分（status 直接为 published，无需手动发布）
            tr = self.jpost("/api/preference/models/%d/train" % mid, {})
            self.require(tr.get("ok") is True and (tr.get("started") or tr.get("alreadyRunning")), f"model train start: {tr}")
            deadline = time.time() + 60
            t = {}
            while time.time() < deadline:
                t = self.jget("/api/preference/train/state").get("training") or {}
                if not t.get("running"):
                    break
                time.sleep(0.15)
            self.require(t.get("phase") == "done" and int(t.get("modelId") or 0) == mid,
                         f"model training should finish on this model: {t}")
            lst_auto = self.jget("/api/preference/models")
            auto_m = next(m for m in lst_auto["models"] if int(m["id"]) == mid)
            self.require(auto_m["status"] == "published" and auto_m.get("hasWeights") is True,
                         f"trained sub model must automatically participate in voting: {auto_m['status']}, weights={auto_m.get('hasWeights')}")

            # 用全新目录做多模型投票分析：验证投票不变量
            vref, _vw = _make_wav_folder(vbase, "Vote Folder", 4, 1.2)
            a = self.jpost("/api/preference/analyze", {"dir": vref, "includeSubdirs": False})
            self.require(a.get("ok") is True and a.get("job"), f"analyze with voting: {a}")
            job = a["job"]
            deadline = time.time() + 90
            st = {}
            while time.time() < deadline:
                st = self.jget("/api/preference/analysis_state", params={"job": job})
                if not st.get("running"):
                    break
                time.sleep(0.2)
            self.require(st.get("status") == "done", f"voting analysis should finish: {st.get('error')}")
            mcount = int(st.get("modelCount") or 0)
            self.require(mcount >= 2, f"voting should use main + >=1 sub model: modelCount={mcount}")
            rows = (st.get("liked") or []) + (st.get("disliked") or []) + (st.get("uncertain") or [])
            self.require(len(rows) == 4, f"all 4 analyzed tracks should be in result buckets: {st.get('counts')}")
            for r in rows:
                vd = r.get("voteDetail") or []
                self.require(len(vd) == mcount, f"voteDetail must cover every voting model: {len(vd)} != {mcount}")
                lv = sum(1 for v in vd if v.get("vote") == "liked")
                dv = sum(1 for v in vd if v.get("vote") == "disliked")
                self.require(int(r.get("likedVotes") or 0) == lv and int(r.get("dislikedVotes") or 0) == dv,
                             f"likedVotes/dislikedVotes must match voteDetail counts: {r.get('likedVotes')},{r.get('dislikedVotes')} vs {lv},{dv}")
                subs = [v for v in vd if v.get("kind") == "sub"]
                mains_v = [v for v in vd if v.get("kind") != "sub"]
                self.require(len(mains_v) == 1 and len(subs) == mcount - 1,
                             f"voteDetail must contain exactly one main model voter: {[(v.get('kind'), v.get('vote')) for v in vd]}")
                self.require(all(v.get("vote") != "disliked" for v in subs),
                             f"sub models must NEVER vote disliked (style recommenders only vote liked or abstain): {subs}")
                # 👎 只由主模型决定；有 👎 则整体为 disliked（不被多个子模型 👍 推翻）
                if mains_v[0].get("vote") == "disliked":
                    self.require(r.get("dislikedVotes") >= 1 and r.get("bucket") == "disliked",
                                 f"main dislike must put track in disliked bucket: bucket={r.get('bucket')} dv={r.get('dislikedVotes')}")
                else:
                    self.require(r.get("dislikedVotes") == 0 and r.get("bucket") != "disliked",
                                 f"track without main dislike must NOT be in disliked bucket: bucket={r.get('bucket')} dv={r.get('dislikedVotes')}")
                if r.get("dislikedVotes") == 0:
                    expected_b = "liked" if r.get("likedVotes") >= 1 else "uncertain"
                    self.require(r.get("bucket") == expected_b,
                                 f"non-dislike bucket rule mismatch: expected {expected_b}, got {r.get('bucket')}")

            # 暂停打分（published=False）无需重跑分析即从缓存 voteDetail 和 publishedModels 剔除
            unpub = self.jpost("/api/preference/models/%d/publish" % mid, {"published": False})
            self.require(unpub.get("ok") is True and unpub["model"]["status"] == "draft" and unpub["model"].get("hasWeights") is True,
                         f"pause voting should set status=draft while keeping weights: {unpub['model']['status']}, {unpub['model'].get('hasWeights')}")
            cc = self.jget("/api/preference/analysis_cache", params={"dir": vref, "includeSubdirs": "0"})
            cst = cc.get("state") or {}
            crows = (cst.get("liked") or []) + (cst.get("disliked") or []) + (cst.get("uncertain") or [])
            self.require(cc.get("hit") is True and all(
                int(v.get("id") or 0) != mid
                for r in crows for v in (r.get("voteDetail") or [])),
                f"paused model must vanish from cached voteDetail immediately: {cst.get('counts')}")
            self.require(not any(int(m.get("id") or 0) == mid for m in (cst.get("publishedModels") or [])),
                         f"publishedModels in cache payload should exclude paused model: {cst.get('publishedModels')}")
            self.require(all(len(r.get("voteDetail") or []) < mcount for r in crows if crows),
                         "cached voteDetail length should shrink after pausing a voter")

            # 暂停态改选曲保持暂停（不会意外恢复投票）；恢复打分后再改选曲保持参与打分
            upd_paused = self.jpost("/api/preference/models/%d/tracks" % mid, {"tracks": [x["fingerprint"] for x in liked[:1]], "folders": []})
            self.require(upd_paused.get("ok") is True and upd_paused["model"]["status"] == "draft" and
                         len(upd_paused["model"]["trainTracks"]) == 1,
                         f"paused model updating tracks must stay paused and support legacy fingerprints: {upd_paused.get('model', {}).get('status')}")
            pub_again = self.jpost("/api/preference/models/%d/publish" % mid, {"published": True})
            self.require(pub_again.get("ok") and pub_again["model"]["status"] == "published", f"resume scoring: {pub_again}")
            upd_keep = self.jpost("/api/preference/models/%d/tracks" % mid, {"tracks": [{"path": lib1}, {"path": lib2}], "folders": []})
            self.require(upd_keep.get("ok") is True and upd_keep["model"]["status"] == "published",
                         f"participating model updating tracks must stay published: {upd_keep.get('model', {}).get('status')}")

            # v5 新增：依赖中心契约、子模型严格度免重训即时重算、风格挑歌排序接口
            ds = self.jget("/api/deps/status")
            self.require(ds.get("ok") is True, f"deps status failed: {ds}")
            by_id = ds.get("byId") or {}
            self.require(by_id.get("exoplayer", {}).get("builtin") is True and
                         by_id.get("musicnn", {}).get("installed") is True and
                         by_id.get("musicnn", {}).get("runtimeReady") is not False,
                         f"deps catalog should include builtin exoplayer and ready musicnn: {by_id}")
            str_st = self.jpost("/api/preference/models/%d/strictness" % mid, {"strictness": "strict"})
            self.require(str_st.get("ok") is True and str_st.get("strictness") == "strict", f"strictness switch failed: {str_st}")
            cc_s = self.jget("/api/preference/analysis_cache", params={"dir": vref, "includeSubdirs": "0"})
            crows_s = ((cc_s.get("state") or {}).get("liked") or []) + ((cc_s.get("state") or {}).get("disliked") or []) + ((cc_s.get("state") or {}).get("uncertain") or [])
            for r in crows_s:
                for v in (r.get("voteDetail") or []):
                    if v.get("kind") == "sub":
                        self.require(v.get("vote") in ("liked", "uncertain") and "likeScore" in v and "styleMatch" in v,
                                     f"sub vote entry must expose real styleMatch/likeScore: {v}")
            sr = self.jpost("/api/preference/style_rank", {"modelId": mid, "dir": vref, "includeSubdirs": False, "limit": 50})
            self.require(sr.get("ok") is True and len(sr.get("items") or []) == 4, f"style_rank failed: {str(sr)[:300]}")
            sitems = sr["items"]
            self.require(all(sitems[i].get("styleMatch", 0) >= sitems[i + 1].get("styleMatch", 0) - 1e-6 for i in range(len(sitems) - 1)) and
                         all((r.get("voteDetail") or [{}])[0].get("kind") == "sub" and r.get("bucket") in ("liked", "uncertain") for r in sitems),
                         f"style_rank must be sorted desc by styleMatch with sub voteDetail: {sitems[:1]}")
            str_rst = self.jpost("/api/preference/models/%d/strictness" % mid, {"strictness": "standard"})
            self.require(str_rst.get("ok") is True, f"strictness reset failed: {str_rst}")

            # 主模型删除不会删掉主模型位（收敛为唯一主模型保留）；子模型删除彻底移除
            dm_main = self.client.delete("/api/preference/models/%d" % int(main0["id"]))
            self.require(dm_main.status_code == 200 and dm_main.json().get("reset") is True,
                         f"delete main should reset/keep unique main rather than remove main slot: {dm_main.status_code}")
            ms_after_dm = self.jget("/api/preference/models")["models"]
            self.require(len([m for m in ms_after_dm if m.get("kind") != "sub"]) == 1,
                         "after delete-main request there must still be exactly one main model")

            dr = self.client.delete("/api/preference/models/%d" % mid)
            self.require(dr.status_code == 200 and dr.json().get("ok") is True, f"delete sub model: {dr.status_code}")
            lst2 = self.jget("/api/preference/models")
            self.require(not any(int(m["id"]) == mid for m in lst2["models"]), "deleted sub model should be gone")
            self.require(len([m for m in lst2["models"] if m.get("kind") != "sub"]) == 1, "main model still unique at end")
            shutil.rmtree(sf_dir, ignore_errors=True)
            # 若主模型刚才被 reset 清掉权重，末尾重新把主模型练回可用状态，避免影响后续 API 用例
            ensure_main_ready()
            return f"unique main + folder bind/exclude/incremental sync + auto-publish + vote invariants({mcount} models) + pause/resume"

        self.check("multi-model lifecycle: unique main, folder sync, vote invariants", multi_model_lifecycle_and_vote)

        def main_delete_and_true_retrain():
            lst = self.jget("/api/preference/models")
            main = [m for m in lst.get("models") or [] if (m.get("kind") or "main") != "sub"][0]
            mid = int(main["id"])
            old_ver = str(main.get("version") or "")
            self.require(main.get("hasWeights") is True and main.get("multimodal") is True and
                         str(main.get("status") or "") == "published",
                         f"main model should be published multimodal before reset: {main.get('status')}/"
                         f"{main.get('multimodal')}")
            rn = self.jpost("/api/preference/models/%d/rename" % mid, {"name": "旧品味名"})
            self.require(rn.get("ok") is True and rn["model"]["name"] == "旧品味名", f"rename main failed: {rn}")
            # 主模型不允许再暂停打分（暂停入口已换成删除并重新训练）
            pf = self.post("/api/preference/models/%d/publish" % mid, {"published": False})
            self.require(pf.status_code == 400 and "删除并重新训练" in pf.text,
                         f"main model pause should be rejected with reset guidance: {pf.status_code} {pf.text[:120]}")
            r = self.client.delete("/api/preference/models/%d?retrain=1" % mid)
            self.require(r.status_code == 200, f"main delete+retrain HTTP failed: {r.status_code} {r.text[:200]}")
            d = r.json()
            self.require(d.get("ok") is True and d.get("reset") is True and d.get("started") is True,
                         f"main delete+retrain should reset and start training: {d}")
            deadline = time.time() + 120
            t = {}
            while time.time() < deadline:
                t = self.jget("/api/preference/train/state").get("training") or {}
                if not t.get("running"):
                    break
                time.sleep(0.2)
            self.require(t.get("phase") == "done" and int(t.get("modelId") or 0) == mid,
                         f"main true retrain should finish on same main id: {t}")
            after = [m for m in self.jget("/api/preference/models")["models"] if int(m["id"]) == mid][0]
            self.require(after.get("name") == "品味模型" and after.get("hasWeights") is True and
                         str(after.get("status") or "") == "published" and
                         str(after.get("version") or "") != old_ver and after.get("multimodal") is True and
                         int((after.get("selfCheck") or {}).get("featureDim") or 0) == 1966,
                         f"reset+retrain should clear old name/weights and rebuild multimodal model: {after}")
            # 旧缓存最后必须按新主模型版本刷新，不能保留已删除旧模型的票
            cc = self.jget("/api/preference/analysis_cache", params={"dir": fx["ui_pref_dir"], "includeSubdirs": "1"})
            if cc.get("hit") is True:
                st = cc.get("state") or {}
                rows = (st.get("liked") or []) + (st.get("disliked") or []) + (st.get("uncertain") or [])
                stale = []
                for row in rows:
                    for v in row.get("voteDetail") or []:
                        if v.get("kind") == "main" and str(v.get("ver") or "") != str(after.get("version") or ""):
                            stale.append((v.get("name"), v.get("ver")))
                self.require(not stale, f"cached main votes kept old version after true retrain: {stale[:3]}")
            return f"main DELETE?retrain=1 cleared name/weights ({old_ver} -> {after.get('version')}), rebuilt 1966-dim multimodal model"

        self.check("main taste model delete + true retrain resets old model and refreshes cached votes", main_delete_and_true_retrain)

        def style_consistency_and_dual_engine():
            """0.15.0：风格模型训练前参考集一致性校验（离群/混杂拦截+一键剔除重训）+ 双引擎（MusicNN+YAMNet）交叉校验。"""
            import random
            base = Path(self.local_path(fx["pref_dir"])).parent
            rate = 16000

            def _write(path: Path, fn, sec: float = 2.0):
                n = int(rate * sec)
                frames = bytearray()
                for k in range(n):
                    val = int(max(-1.0, min(1.0, fn(k / rate))) * 14000)
                    frames += struct.pack("<h", val)
                with wave.open(str(path), "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
                    w.writeframes(bytes(frames))

            def _chord(root, phase):
                def fn(t):
                    v = 0.0
                    for mult, amp in ((1, 0.5), (1.25, 0.35), (1.5, 0.3), (2, 0.22)):
                        v += amp * math.sin(2 * math.pi * root * mult * t + phase * mult)
                    return v * 0.35 * (0.55 + 0.2 * math.sin(2 * math.pi * 0.6 * t + phase))
                return fn

            def _noise(seed):
                rnd = random.Random(seed)
                def fn(t):
                    return rnd.uniform(-1, 1) * 0.35 * (0.5 + 0.5 * math.sin(2 * math.pi * 3.0 * t))
                return fn

            def _wait_train(timeout=90.0):
                deadline = time.time() + timeout
                t = {}
                while time.time() < deadline:
                    t = self.jget("/api/preference/train/state").get("training") or {}
                    if not t.get("running"):
                        break
                    time.sleep(0.15)
                self.require(not t.get("running"), f"training did not stop in {timeout}s: {t}")
                return t

            # 依赖中心：0.15.0 起应内置可选依赖 yamnet（精细听感引擎）
            ds = self.jget("/api/deps/status")
            yst = (ds.get("byId") or {}).get("yamnet") or {}
            self.require(yst.get("id") == "yamnet" and yst.get("installed") is True and
                         yst.get("runtimeReady") is not False,
                         f"deps status should expose ready yamnet package: {yst}")
            self.require("yamnet" not in (ds.get("missingRequired") or []),
                         "yamnet is optional and must never be listed as missingRequired")

            # ---- 场景 A：6 首同风格 + 1 首明显异类噪声 → 离群清单拦截，一键剔除后可训练成双引擎模型 ----
            work = base / "Consistency Style Folder"
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True)
            for i in range(6):
                _write(work / ("Coherent %02d.wav" % (i + 1)), _chord(196 + i * 3, i * 0.4))
            outlier = work / "Outlier Noise.wav"
            _write(outlier, _noise(7))
            ref = "local:" + str(work)
            c1 = self.jpost("/api/preference/models", {"name": "一致性离群测试模型", "kind": "sub",
                                                       "tracks": [], "folders": [{"path": ref, "includeSubdirs": False}],
                                                       "excludePaths": []})
            self.require(c1.get("ok") is True and len(c1["model"]["trainTracks"]) == 7, f"create consistency model: {c1}")
            mid1 = int(c1["model"]["id"])
            tr1 = self.jpost("/api/preference/models/%d/train" % mid1, {})
            self.require(tr1.get("ok") is True and (tr1.get("started") or tr1.get("alreadyRunning")), f"consistency train start: {tr1}")
            t1 = _wait_train()
            self.require(t1.get("phase") == "error" and t1.get("errorCode") == "REF_INCONSISTENT",
                         f"inconsistent refs must block training with REF_INCONSISTENT: {t1}")
            cons = t1.get("consistency") or {}
            self.require(cons.get("ok") is False and cons.get("reason") == "outliers" and
                         any("Outlier Noise" in str(x.get("title") or "") for x in (cons.get("outliers") or [])),
                         f"outlier list should name the noise track: {cons}")
            lst1 = self.jget("/api/preference/models")
            m1 = next(m for m in lst1["models"] if int(m["id"]) == mid1)
            self.require(m1.get("hasWeights") is False and (m1.get("consistency") or {}).get("reason") == "outliers",
                         f"failed consistency must NOT create/overwrite weights, only persist report: hasWeights={m1.get('hasWeights')}")
            drop = self.jpost("/api/preference/models/%d/exclude-outliers" % mid1,
                              {"paths": [x.get("path") for x in cons.get("outliers") or []]})
            self.require(drop.get("ok") is True and int(drop.get("removed") or 0) == 1 and
                         int(drop.get("total") or 0) == 6,
                         f"exclude-outliers should remove exactly the noise track: {drop}")
            m1b = drop.get("model") or {}
            self.require(len(m1b.get("trainTracks") or []) == 6 and m1b.get("consistency") is None,
                         f"after exclusion train tracks=6 and old warning cleared: {len(m1b.get('trainTracks') or [])}, {m1b.get('consistency')}")
            tr2 = self.jpost("/api/preference/models/%d/train" % mid1, {})
            self.require(tr2.get("ok") is True, f"retrain after exclusion start: {tr2}")
            t2 = _wait_train(120.0)
            self.require(t2.get("phase") == "done" and int(t2.get("modelId") or 0) == mid1,
                         f"clean coherent refs should train successfully: {t2}")
            lst2 = self.jget("/api/preference/models")
            m2 = next(m for m in lst2["models"] if int(m["id"]) == mid1)
            self.require(m2.get("hasWeights") is True and m2.get("status") == "published" and
                         m2.get("algo") == "sub_style_metric_v4" and m2.get("dualEngine") is True and
                         "yamnet" in (m2.get("engines") or []) and int(m2.get("refCount") or 0) == 6,
                         f"trained style model must be v4 dual-engine with 6 refs: algo={m2.get('algo')} dual={m2.get('dualEngine')} engines={m2.get('engines')} refs={m2.get('refCount')}")

            # ---- 场景 B：参考集整体混杂（3 首和弦 + 3 首噪声）→ mixed 不给一键剔除名单，只给最弱线索，不形成模型 ----
            work2 = base / "Consistency Mixed Folder"
            if work2.exists():
                shutil.rmtree(work2)
            work2.mkdir(parents=True)
            for i in range(3):
                _write(work2 / ("Mix Chord %02d.wav" % (i + 1)), _chord(196 + i * 3, i * 0.4))
                _write(work2 / ("Mix Noise %02d.wav" % (i + 1)), _noise(20 + i))
            c2 = self.jpost("/api/preference/models", {"name": "一致性混杂测试模型", "kind": "sub",
                                                       "tracks": [], "folders": [{"path": "local:" + str(work2), "includeSubdirs": False}],
                                                       "excludePaths": []})
            self.require(c2.get("ok") is True, f"create mixed model: {c2}")
            mid2 = int(c2["model"]["id"])
            tr3 = self.jpost("/api/preference/models/%d/train" % mid2, {})
            self.require(tr3.get("ok") is True, f"mixed model train start: {tr3}")
            t3 = _wait_train(120.0)
            self.require(t3.get("phase") == "error" and t3.get("errorCode") == "REF_INCONSISTENT",
                         f"mixed refs must be blocked: {t3}")
            cons3 = t3.get("consistency") or {}
            self.require(cons3.get("reason") == "mixed" and not (cons3.get("outliers") or []) and
                         len(cons3.get("weakest") or []) >= 1,
                         f"mixed set should give weakest hints only (no one-click outlier list): {cons3}")
            self.client.delete("/api/preference/models/%d" % mid2)
            self.client.delete("/api/preference/models/%d" % mid1)
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(work2, ignore_errors=True)
            return ("outliers blocked + exclude-outliers(1) + dual v4 trained (refs=6); "
                    "mixed blocked with weakest hints; yamnet optional dep ready")

        self.check("style model consistency gate (outliers/mixed) + exclude-outliers + dual-engine training",
                   style_consistency_and_dual_engine)

        def settings_and_errors():
            st = self.jpost("/api/preference/settings", {"auto_train": False, "auto_threshold": 6})
            self.require(st.get("ok") is True and st["auto"]["enabled"] is False, f"settings: {st}")
            st = self.jpost("/api/preference/settings", {"auto_train": True})
            self.require(st["auto"]["enabled"] is True, f"settings restore: {st}")
            bad = self.post("/api/preference/analyze", {"dir": "/definitely/not/here"})
            self.require(bad.status_code == 400, f"bad dir should be 400: {bad.status_code}")
            bad2 = self.post("/api/preference/feedback", {"path": fx["pref_like_a"], "action": "like", "rating": 9})
            self.require(bad2.status_code == 400, f"bad rating should be 400: {bad2.status_code}")
            return "settings + invalid dir/rating rejected"

        self.check("preference settings and validation", settings_and_errors)


    def test_space_management(self):
        def overview_and_protection():
            ov = self.jget("/api/space/overview")
            self.require(ov.get("ok") is True and int(ov.get("totalBytes") or 0) > 0,
                         f"space overview invalid: {ov}")
            caches = ov.get("caches") or []
            dbs = ov.get("databases") or []
            self.require(len(caches) >= 6 and len(dbs) == 2, f"space groups missing: {len(caches)}/{len(dbs)}")
            ids = {c.get("id") for c in caches}
            for need in ("cache_covers", "cache_wave", "cache_coverfx", "cache_aiff", "log", "update_cache"):
                self.require(need in ids, f"cache category missing: {need}")
            by_id = {c.get("id"): c for c in caches}
            self.require("3 天" in (by_id["cache_covers"].get("policy") or "") and
                         "150 MB" in (by_id["cache_covers"].get("policy") or ""),
                         f"cover cache policy missing: {by_id['cache_covers']}")
            self.require("3 天" in (by_id["cache_aiff"].get("policy") or "") and
                         "150 MB" in (by_id["cache_aiff"].get("policy") or ""),
                         f"aiff cache policy missing: {by_id['cache_aiff']}")
            self.require("14 天" in (by_id["cache_coverfx"].get("policy") or "") and
                         "150 MB" in (by_id["cache_coverfx"].get("policy") or ""),
                         f"coverfx cache policy missing: {by_id['cache_coverfx']}")
            self.require("14 天" in (by_id["cache_wave"].get("policy") or "") and
                         "30 MB" in (by_id["cache_wave"].get("policy") or ""),
                         f"wave cache policy missing: {by_id['cache_wave']}")
            pref = next((d for d in dbs if d.get("id") == "preference"), {})
            tables = {t.get("id"): t for t in (pref.get("tables") or [])}
            for prot in ("feedback_events", "dislike_archive"):
                self.require(tables.get(prot) and tables[prot].get("protected") is True and
                             not tables[prot].get("action"), f"protected table should not be deletable: {prot}")
            st = self.jget("/api/preference/state")
            before_counts = st.get("counts") or {}
            models = ov.get("models") or []
            self.require(int((pref.get("tables") or [{}])[0].get("rows") or 0) >= 0, "pref table rows invalid")
            self.require(isinstance(ov.get("chart"), list) and len(ov.get("chart") or []) >= 1,
                         "space chart missing")
            # 非空数据库表不得再统计成 0 B（安卓 SQLite 可能无 dbstat，需回退到内容估算）
            table_rows = []
            for db in dbs:
                for t in (db.get("tables") or []):
                    if t.get("id") == "models":
                        continue
                    table_rows.append((db.get("id"), t.get("id"), int(t.get("rows") or 0),
                                       int(t.get("bytes") or 0), bool(t.get("bytesEstimated"))))
            nonempty = [x for x in table_rows if x[2] > 0]
            self.require(len(nonempty) >= 4 and all(x[3] > 0 for x in nonempty),
                         f"non-empty db tables should have non-zero bytes: {table_rows}")
            for c in caches:
                if int(c.get("bytes") or 0) == 0 and int(c.get("files") or 0) > 0:
                    self.require(bool(c.get("zeroHint")),
                                 f"0-byte cache with files should explain zero-byte temp files: {c}")
            return f"{ov.get('totalBytes')} bytes · {len(caches)} cache groups · models={len(models)}"

        self.check("space overview lists caches/databases and protects sealed data", overview_and_protection)

        def fine_clean_and_vacuum():
            st0 = self.jget("/api/preference/state")
            c0 = st0.get("counts") or {}
            # 清理可重算的分析缓存：不动评价和封存记录
            d = self.jpost("/api/space/clean", {"action": "pref_analysis_cache"})
            self.require(d.get("ok") is True and d.get("overview", {}).get("ok") is True,
                         f"clean analysis cache failed: {d}")
            st1 = self.jget("/api/preference/state")
            c1 = st1.get("counts") or {}
            self.require(c1.get("archiveCount") == c0.get("archiveCount"),
                         f"sealed dislikes changed after clean: {c0} -> {c1}")
            self.require(c1.get("labels") == c0.get("labels") or
                         int((st1.get("feedback") or {}).get("total") or 0) == int((st0.get("feedback") or {}).get("total") or 0),
                         f"feedback changed after clean: {st0.get('feedback')} -> {st1.get('feedback')}")
            # 删除旧的/全部模型不能动封存与评价
            d2 = self.jpost("/api/space/clean", {"action": "pref_models_old"})
            self.require(d2.get("ok") is True, f"clean old models failed: {d2}")
            d3 = self.jpost("/api/space/vacuum", {"db": "preference"})
            self.require(d3.get("ok") is True and d3.get("overview", {}).get("ok") is True,
                         f"vacuum preference failed: {d3}")
            st2 = self.jget("/api/preference/state")
            self.require((st2.get("counts") or {}).get("archiveCount") == c0.get("archiveCount"),
                         "sealed dislikes changed after model cleanup/vacuum")
            bad = self.jpost("/api/space/clean", {"action": "not_an_action"})
            self.require(bad.get("ok") is False and "不支持" in (bad.get("error") or ""),
                         f"invalid action should be rejected: {bad}")
            return "pref_analysis_cache clean + old model cleanup + vacuum; sealed labels untouched"

        self.check("space fine cleanup preserves stars and sealed dislikes", fine_clean_and_vacuum)


        def cache_policy_ttl_and_cap():
            import os as _os
            from pathlib import Path as _Path
            ov = self.jget("/api/space/overview")
            data_dir = _Path(ov["dataDir"])
            covers = data_dir / "cache" / "covers"
            aiff = data_dir / "cache" / "aiff"
            covers.mkdir(parents=True, exist_ok=True)
            aiff.mkdir(parents=True, exist_ok=True)
            # 清掉前面浏览测试留下的小封面缓存，确保容量断言可确定
            for f in covers.iterdir():
                if f.is_file():
                    try:
                        f.unlink()
                    except OSError:
                        pass
            now = time.time()
            old_cover = covers / "old-ttl.jpg"
            old_cover.write_bytes(b"old")
            _os.utime(old_cover, (now - 4 * 86400, now - 4 * 86400))
            lru = [covers / "lru-a.jpg", covers / "lru-b.jpg", covers / "lru-c.jpg"]
            ages = [2 * 86400, 86400, 0]
            try:
                for f, age in zip(lru, ages):
                    with open(f, "wb") as fh:
                        fh.truncate(60 * 1024 * 1024)  # 稀疏文件：只占逻辑大小
                    _os.utime(f, (now - age, now - age))
                old_aif = aiff / "old-ttl.wav"
                recent_aif = aiff / "recent.wav"
                old_aif.write_bytes(b"old")
                recent_aif.write_bytes(b"new")
                _os.utime(old_aif, (now - 4 * 86400, now - 4 * 86400))
                d = self.jpost("/api/space/prune", {})
                self.require(d.get("ok") is True and d.get("overview", {}).get("ok") is True,
                             f"prune failed: {d}")
                self.require(not old_cover.exists(), f"cover older than 3 days not removed: {d}")
                self.require(not old_aif.exists(), f"aiff older than 3 days not removed: {d}")
                self.require(recent_aif.exists(), "recent aiff should remain")
                self.require(not lru[0].exists(), f"LRU oldest cover not evicted over cap: {d}")
                self.require(lru[1].exists() and lru[2].exists(), "recent covers should remain")
                cc = next((c for c in d["overview"]["caches"] if c["id"] == "cache_covers"), {})
                self.require(int(cc.get("bytes") or 0) <= 150 * 1024 * 1024,
                             f"cover cache over 150MB cap after prune: {cc}")
                self.require("covers" in (d.get("results") or {}) and
                             "coverfx" in (d.get("results") or {}), "prune results missing groups")
                return "cover/aiff TTL 3d, 150MB LRU eviction, prune endpoint"
            finally:
                for f in [old_cover, old_aif, recent_aif] + lru:
                    try:
                        f.unlink()
                    except OSError:
                        pass

        self.check("cache policy TTL + size cap + prune endpoint", cache_policy_ttl_and_cap)


        def cache_policy_configurable():
            import os as _os
            from pathlib import Path as _Path
            pol = self.jget("/api/space/policy")
            specs = {p.get("name"): p for p in (pol.get("policies") or [])}
            self.require(pol.get("ok") is True and set(specs) == {"covers", "aiff", "wave", "coverfx"},
                         f"space policy specs missing: {pol}")
            self.require((specs["covers"].get("ttlDays"), specs["covers"].get("capMB")) == (3, 150) and
                         (specs["aiff"].get("ttlDays"), specs["aiff"].get("capMB")) == (3, 150) and
                         (specs["wave"].get("ttlDays"), specs["wave"].get("capMB")) == (14, 30) and
                         (specs["coverfx"].get("ttlDays"), specs["coverfx"].get("capMB")) == (14, 150) and
                         specs["covers"].get("minTtlDays") == 1 and specs["covers"].get("maxCapMB") >= 4096,
                         f"default cache policy specs unexpected: {specs}")
            # 非法值必须被拒绝且不污染现有配置
            for bad_body, word in (
                ({"policies": {"covers": {"ttlDays": 0, "capMB": 150}}}, "清理天数"),
                ({"policies": {"covers": {"ttlDays": 3, "capMB": 0}}}, "上限"),
                ({"policies": {"covers": {"ttlDays": 3, "capMB": 99999}}}, "上限"),
                ({"policies": {"covers": {"ttlDays": "abc", "capMB": 150}}}, "清理天数"),
                ({"policies": {"nope": {"ttlDays": 3, "capMB": 150}}}, "未知"),
                ({"policies": {}}, "没有需要保存"),
            ):
                b = self.jpost("/api/space/policy", bad_body)
                self.require(b.get("ok") is False and word in (b.get("error") or ""),
                             f"invalid cache policy should be rejected with {word}: {bad_body} -> {b}")
            still = self.jget("/api/space/policy")
            still_map = {p.get("name"): p for p in (still.get("policies") or [])}
            self.require(still_map["covers"].get("ttlDays") == 3 and still_map["covers"].get("capMB") == 150,
                         f"invalid policy changed saved values: {still_map.get('covers')}")
            ov0 = self.jget("/api/space/overview")
            data_dir = _Path(ov0["dataDir"])
            covers = data_dir / "cache" / "covers"
            covers.mkdir(parents=True, exist_ok=True)
            created = []
            try:
                save = self.jpost("/api/space/policy", {"policies": {
                    "covers": {"ttlDays": 2, "capMB": 4},
                    "aiff": {"ttlDays": 7, "capMB": 80},
                }})
                self.require(save.get("ok") is True and save.get("overview", {}).get("ok") is True,
                             f"save cache policy failed: {save}")
                cby = {c.get("id"): c for c in (save["overview"].get("caches") or [])}
                self.require("2 天" in (cby["cache_covers"].get("policy") or "") and
                             "4 MB" in (cby["cache_covers"].get("policy") or "") and
                             "7 天" in (cby["cache_aiff"].get("policy") or "") and
                             "80 MB" in (cby["cache_aiff"].get("policy") or ""),
                             f"overview cache policy text did not update: {cby['cache_covers'].get('policy')} / {cby['cache_aiff'].get('policy')}")
                sv = {p.get("name"): p for p in (save.get("policies") or [])}
                self.require(sv["covers"]["ttlDays"] == 2 and sv["covers"]["capMB"] == 4 and
                             sv["aiff"]["ttlDays"] == 7 and sv["aiff"]["capMB"] == 80 and
                             sv["wave"]["ttlDays"] == 14 and sv["wave"]["capMB"] == 30,
                             f"saved policy values mismatch: {sv}")
                pfile = data_dir / "ac2_cache_policy.json"
                self.require(pfile.is_file(), f"cache policy file not persisted: {pfile}")
                # 运行时新策略生效：封面 TTL 改成 2 天、上限 4 MB
                now = time.time()
                oldc = covers / "cfg-old-ttl.jpg"
                keep = covers / "cfg-keep.jpg"
                big_old = covers / "cfg-big-old.jpg"
                big_new = covers / "cfg-big-new.jpg"
                oldc.write_bytes(b"old")
                keep.write_bytes(b"keep")
                for f, age, sz in ((oldc, 3 * 86400, 0), (big_old, 7200, 3 * 1024 * 1024),
                                   (big_new, 0, 3 * 1024 * 1024)):
                    created.append(f)
                    with open(f, "wb") as fh:
                        if sz:
                            fh.truncate(sz)
                    _os.utime(f, (now - age, now - age))
                d = self.jpost("/api/space/prune", {})
                self.require(d.get("ok") is True, f"prune with custom policy failed: {d}")
                self.require(not oldc.exists(), f"custom TTL 2d did not remove 3d-old cover: {d.get('results')}")
                self.require(keep.exists() and big_new.exists(), f"recent covers removed by custom cap: {d.get('results')}")
                self.require(not big_old.exists(), f"oldest big cover should be evicted by custom 4MB cap: {d.get('results')}")
                cr = d.get("results", {}).get("covers") or {}
                self.require(cr.get("ttlDays") == 2 and cr.get("capMB") == 4,
                             f"prune result should report custom policy: {cr}")
                cc = next((c for c in (d.get("overview", {}).get("caches") or []) if c.get("id") == "cache_covers"), {})
                self.require(int(cc.get("bytes") or 0) <= 4 * 1024 * 1024,
                             f"cover cache over custom 4MB cap after prune: {cc}")
            finally:
                for f in created:
                    try:
                        f.unlink()
                    except OSError:
                        pass
                rst = self.jpost("/api/space/policy", {"reset": True})
                self.require(rst.get("ok") is True, f"reset cache policy failed: {rst}")
                rmap = {p.get("name"): p for p in (rst.get("policies") or [])}
                self.require((rmap["covers"].get("ttlDays"), rmap["covers"].get("capMB")) == (3, 150) and
                             (rmap["aiff"].get("ttlDays"), rmap["aiff"].get("capMB")) == (3, 150) and
                             (rmap["wave"].get("ttlDays"), rmap["wave"].get("capMB")) == (14, 30) and
                             (rmap["coverfx"].get("ttlDays"), rmap["coverfx"].get("capMB")) == (14, 150),
                             f"reset did not restore default policies: {rmap}")
                self.require(not (data_dir / "ac2_cache_policy.json").exists(),
                             "reset should remove persisted cache policy file")
            return "runtime TTL/cap policy config validated, persisted, applied to prune, and reset to defaults"

        self.check("cache policy configurable from space management", cache_policy_configurable)

    def test_deps_center(self):
        """覆盖真实 HTTP /api/deps/install 与 install_missing（0.10.0 曾因只测 install_sync 漏掉队列自锁）。"""
        def _wait_dep(pid: str, timeout: float = 30.0):
            deadline = time.time() + timeout
            last = {}
            while time.time() < deadline:
                st = self.jget("/api/deps/status")
                item = (st.get("byId") or {}).get(pid) or {}
                prog = item.get("progress") or {}
                last = {"installed": item.get("installed"), "phase": prog.get("phase"),
                        "running": prog.get("running"), "message": prog.get("message"), "error": prog.get("error")}
                if not prog.get("running") and prog.get("phase") in ("done", "error", "idle"):
                    return last
                time.sleep(0.1)
            raise AssertionError(f"deps {pid} did not settle within {timeout}s: {last}")

        def deps_async_install():
            r = self.jpost("/api/deps/refresh_manifest", {})
            self.require(r.get("manifestOk") is True, f"refresh deps manifest failed: {r}")
            st0 = self.jget("/api/deps/status")
            self.require("ac2_test_dep_a" in (st0.get("byId") or {}), "test dep A missing from remote catalog")
            start = self.jpost("/api/deps/install", {"id": "ac2_test_dep_a"})
            self.require(start.get("ok") is True, f"/api/deps/install rejected: {start}")
            fin = _wait_dep("ac2_test_dep_a")
            self.require(fin["phase"] == "done" and fin["installed"] is True and fin["running"] is False,
                         f"async install did not complete (queue deadlock regression?): {fin}")
            # 幂等保护：内置 exoplayer 不可下载且立即返回明确错误，不产生 running 残留
            bi = self.jpost("/api/deps/install", {"id": "exoplayer"})
            self.require(bi.get("ok") is False and "内置" in str(bi.get("error") or ""), f"builtin install should refuse cleanly: {bi}")
            return f"/api/deps/install reached done (progress seen), builtin guard={bi.get('error')}"

        def deps_failover_on_bad_sha():
            start = self.jpost("/api/deps/install", {"id": "ac2_test_dep_bad"})
            self.require(start.get("ok") is True, f"failover install start failed: {start}")
            fin = _wait_dep("ac2_test_dep_bad")
            self.require(fin["phase"] == "done" and fin["installed"] is True and fin["running"] is False,
                         f"did not fail over from tampered primary to mirror: {fin}")
            return "primary SHA mismatch auto-switched to mirror and installed cleanly"

        def deps_install_missing_http():
            un = self.jpost("/api/deps/uninstall", {"id": "ac2_test_dep_b"})
            self.require(un.get("ok") is True, f"uninstall test dep B failed: {un}")
            r = self.jpost("/api/deps/install_missing", {})
            self.require(r.get("ok") is True and "ac2_test_dep_b" in (r.get("queued") or []),
                         f"install_missing did not queue missing test dep B: {r.get('queued')}")
            fin = _wait_dep("ac2_test_dep_b")
            self.require(fin["phase"] == "done" and fin["installed"] is True and fin["running"] is False,
                         f"install_missing left queued item undownloaded: {fin}")
            for pid in ("ac2_test_dep_a", "ac2_test_dep_b", "ac2_test_dep_bad"):
                self.jpost("/api/deps/uninstall", {"id": pid})
            return f"install_missing queued={r.get('queued')} and completed to installed=True"

        self.check("deps center async /api/deps/install completes without queue deadlock", deps_async_install)
        self.check("deps center auto-switches to mirror on SHA-256 mismatch", deps_failover_on_bad_sha)
        self.check("deps center /api/deps/install_missing downloads queued packages", deps_install_missing_http)

    def run(self):
        self.test_static_and_capabilities()
        self.test_browse_and_metadata()
        self.test_library()
        self.test_preference()
        self.test_deps_center()
        self.test_space_management()
        self.test_media()
        self.test_filesystem()
        self.test_storage_sources()
        self.test_tasks()
        self.test_ui_defaults()
        self.test_update_api()
        self.test_native_fallbacks()
        self.client.close()
        return self.results


def run_api(base_url: str, fixture: Dict[str, str]) -> Dict[str, Any]:
    suite = ApiRegression(base_url, fixture)
    results = suite.run()
    passed = sum(1 for r in results if r["ok"])
    return {
        "results": results,
        "passed": passed,
        "failed": len(results) - passed,
    }
