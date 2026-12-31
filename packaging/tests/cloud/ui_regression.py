"""Browser interaction regression suite for Audio-CPM.

This runs the real frontend in Chromium against the real backend, using the
isolated fixture tree.  It deliberately avoids Android-only bridge calls;
those are covered by the API fallback tests and must still be verified on a
real device.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import struct
import time
import traceback
import wave
from pathlib import Path
from typing import Any, Dict

from playwright.sync_api import sync_playwright


class CheckFailure(AssertionError):
    pass


class UiRegression:
    def __init__(self, base_url: str, fixture: Dict[str, str], shot_dir: Path):
        self.base = base_url.rstrip("/")
        self.fx = fixture
        self.shot_dir = Path(shot_dir)
        self.shot_dir.mkdir(parents=True, exist_ok=True)
        self.results = []
        self.console_errors = []
        self.page_errors = []
        self._idx = 0
        # 默认不截图：日常回归用 DOM/文本断言，报告里只保留结构化结果。
        self.screenshots = os.environ.get("AC2_UI_SCREENSHOTS", "0") == "1"

    def require(self, cond: bool, msg: str):
        if not cond:
            raise CheckFailure(msg)

    def ok(self, name: str, detail: str = ""):
        self.results.append({"name": name, "ok": True, "detail": detail})

    def fail(self, name: str, detail: str):
        self.results.append({"name": name, "ok": False, "detail": detail})

    def shot(self, stem: str) -> str:
        if not self.screenshots:
            return ""
        self._idx += 1
        path = self.shot_dir / f"{self._idx:02d}-{stem}.png"
        try:
            self.page.screenshot(path=str(path), full_page=False)
        except Exception:
            return ""
        return str(path)

    def check(self, name: str, fn, shot: str = ""):
        try:
            detail = fn() or ""
            if isinstance(detail, dict):
                detail = str(detail)[:300]
            self.ok(name, str(detail))
        except Exception as exc:
            tb = traceback.extract_tb(exc.__traceback__)
            our = [f.lineno for f in tb if f.filename.endswith("ui_regression.py")]
            loc = ":" + str(our[-1]) if our else ""
            detail = f"{type(exc).__name__}{loc}: {exc}"
            if shot:
                try:
                    self.shot(shot)
                except Exception:
                    pass
            self.fail(name, detail)

    def fresh_page(self, context=None):
        if context is not None:
            self.context.close()
            self.context = context
        self.page = self.context.new_page()
        self.page.set_default_timeout(9000)
        self.page.on("console", self._on_console)
        self.page.on("pageerror", self._on_pageerror)
        try:
            self.page.on("response", self._on_response)
        except Exception:
            pass
        self.page.goto(self.base + "/?defaults=0", wait_until="load", timeout=20000)
        self.page.evaluate("localStorage.clear()")
        self.page.reload(wait_until="load", timeout=20000)
        self.page.wait_for_function(
            "typeof App !== 'undefined' && document.querySelectorAll('#scene-tabs .scene-chip').length > 0",
            timeout=15000,
        )
        self.page.wait_for_timeout(900)

    def _on_console(self, msg):
        if msg.type == "error":
            text = msg.text or ""
            # Auditioning a directory with no embedded cover intentionally gets
            # a 404 from /api/thumb; a missing favicon is equally harmless.
            if "favicon" in text.lower() or "404 (Not Found)" in text:
                return
            try:
                loc = msg.location
                if loc and loc.get("url"):
                    text = text + " @ " + str(loc["url"])
            except Exception:
                pass
            self.console_errors.append(text)

    def _on_response(self, resp):
        try:
            if resp.status == 500:
                self.console_errors.append("HTTP 500: " + (resp.url or "") + " " + (resp.text() or "")[:200])
        except Exception:
            pass

    def _on_pageerror(self, err):
        self.page_errors.append(str(err))

    def click_scene(self, scene_id: str):
        self.page.locator(f'.sh-card[data-id="{scene_id}"]').click()
        self.page.wait_for_timeout(650)

    def raise_browse(self):
        # In multi-window scenes the target/task windows can cover the left
        # side of the browser.  Clicking the visible right side of the title
        # bar is the same gesture a user uses to bring a window forward.
        head = self.page.locator("#fw-browse-head")
        box = head.bounding_box()
        x = max(4, (box["width"] if box else 800) - 90)
        head.click(position={"x": x, "y": 8})
        self.page.wait_for_timeout(250)

    def open_dir(self, uri: str):
        self.raise_browse()
        loc = self.page.locator(f'#view1 .item.dir[data-dir-path="{uri}"]')
        loc.wait_for(state="visible", timeout=8000)
        loc.click()
        self.page.wait_for_timeout(650)

    def wait_file(self, uri: str):
        loc = self.page.locator(f'#view1 .item.file[data-path="{uri}"]')
        loc.wait_for(state="visible", timeout=8000)
        return loc

    # ---------- tests ----------
    def test_home_and_settings(self):
        def home():
            self.require(self.page.locator("#scene-home").is_visible(), "scene home hidden")
            self.require(self.page.locator("#sh-grid .sh-card").count() == 3, "expected 3 built-in scenes")
            self.require(self.page.locator("#btn-player-cfg").is_visible(), "settings button missing")
            return "3 scene cards"
        self.check("home renders built-in scenes", home, "home")

        def settings_hint():
            self.page.locator("#btn-player-cfg").click()
            self.page.locator("#player-sheet").wait_for(state="visible", timeout=5000)
            hint = self.page.locator(".lang-hint").inner_text().strip()
            self.require(hint.startswith("Can't find your language?"), f"hint: {hint}")
            self.require("http://127.0.0.1:8765/" in hint, "URL missing from hint")
            self.require("auto-translate" in hint, "auto-translate missing")
            link = self.page.locator("#lang-hint-open")
            self.require(link.count() == 1, "language hint link missing")
            self.require(link.get_attribute("href") == "http://127.0.0.1:8765/",
                         f"language link href: {link.get_attribute('href')!r}")
            self.require(link.get_attribute("target") == "_blank", "language link should open a browser tab")
            bg = self.page.locator("#bg-status").inner_text().strip()
            self.require("仅 Android App 内可配置后台运行" in bg, f"browser background status: {bg!r}")
            self.require(self.page.locator("#bg-allow").is_disabled(), "browser background action should be disabled")
            return hint
        self.check("settings language hint is English", settings_hint, "settings-hint")

        def hint_survives_locale():
            before = self.page.locator(".lang-hint").inner_text().strip()
            # Changing the locale reloads the page by design (I18n.setLocale).
            # Dispatch through the DOM and wait for the reload rather than
            # expecting select_option to survive it.
            self.page.evaluate(
                "() => { const s = document.getElementById('lang-select'); "
                "s.value = 'ja-JP'; s.dispatchEvent(new Event('change')); }"
            )
            self.page.wait_for_timeout(1200)
            self.page.wait_for_load_state("load", timeout=10000)
            if not self.page.locator("#player-sheet").is_visible():
                self.page.locator("#btn-player-cfg").click()
                self.page.locator("#player-sheet").wait_for(state="visible", timeout=5000)
            after = self.page.locator(".lang-hint").inner_text().strip()
            self.require(after == before, f"hint changed after locale switch: {after!r}")
            # The surrounding UI should actually switch languages.
            heading = self.page.locator("#player-sheet h3").first.inner_text()
            self.require(heading != "设置", f"settings heading did not translate: {heading!r}")
            self.page.evaluate(
                "() => { const s = document.getElementById('lang-select'); "
                "s.value = 'zh-CN'; s.dispatchEvent(new Event('change')); }"
            )
            self.page.wait_for_timeout(1200)
            self.page.wait_for_load_state("load", timeout=10000)
            return f"{heading} -> hint unchanged"
        self.check("hint stays English after language switch", hint_survives_locale, "locale-switch")

        if self.page.locator("#player-sheet").is_visible():
            self.page.locator("#cfg-cancel").click()
            self.page.wait_for_timeout(250)

    def test_update_ui(self):
        def settings_update():
            if not self.page.locator("#player-sheet").is_visible():
                self.page.locator("#btn-player-cfg").click()
                self.page.locator("#player-sheet").wait_for(state="visible", timeout=5000)
            current = self.page.locator("#upd-current").inner_text().strip()
            channel = self.page.locator("#upd-channel-badge").inner_text().strip()
            self.require(current == "v0.5.3", f"current version: {current!r}")
            self.require("正式版" in channel, f"channel: {channel!r}")
            self.page.locator("#upd-check").click()
            self.page.wait_for_function(
                "() => { const b=document.querySelector('#upd-check'); "
                "return b && !b.disabled && document.querySelector('#upd-status').textContent.includes('已是最新版本'); }",
                timeout=10000,
            )
            status = self.page.locator("#upd-status").inner_text().strip()
            self.require("0.5.3" in status, f"status: {status!r}")
            # 模拟 Android 桥，验证语言链接走外部浏览器、后台状态与按钮可用；
            # 这里只做 DOM/返回值断言，不截图。
            self.page.evaluate("""() => {
                window.__langUrl = '';
                window.AudioCpmNative = {
                    openExternalUrl: url => { window.__langUrl = url; return '{"ok":true}'; },
                    backgroundStatus: () => '{"ok":true,"battery_optimized":true,"ignoring_battery":false,"manufacturer":"Xiaomi"}',
                    requestBackground: () => '{"ok":true}',
                    openAppSettings: () => '{"ok":true}',
                    openBatterySettings: () => '{"ok":true}',
                    downloadUpdate: () => '{"ok":false}'
                };
                BackgroundKeeper.refresh();
            }""")
            self.page.locator("#lang-hint-open").click()
            self.require(self.page.evaluate("window.__langUrl") == "http://127.0.0.1:8765/",
                         "language link did not reach native browser bridge")
            bg = self.page.locator("#bg-status").inner_text().strip()
            self.require("电池优化未关闭" in bg, f"battery status: {bg!r}")
            self.require("受限" in self.page.locator("#bg-badge").inner_text(), "battery badge")
            self.require(not self.page.locator("#bg-allow").is_disabled(), "background action should be enabled with bridge")
            # 配置导出：只断言 POST 成功与下载链接，不截图。
            self.page.locator("#cfg-export").click()
            self.page.wait_for_function(
                "() => !document.querySelector('#cfg-export-link').classList.contains('hidden')",
                timeout=8000,
            )
            state = self.page.locator("#cfg-export-state").inner_text().strip()
            self.require("已导出" in state, f"export state: {state!r}")
            href = self.page.locator("#cfg-export-link").get_attribute("href") or ""
            self.require(href.endswith("/api/ui/defaults/export"), f"export link: {href!r}")
            if self.page.locator("#player-sheet").is_visible():
                self.page.locator("#cfg-cancel").click()
                self.page.locator("#player-sheet").wait_for(state="hidden", timeout=3000)
            return f"{current} / {channel} / {status}"
        self.check("update settings shows current version and up-to-date", settings_update, "update-settings")

        def banner_component():
            self.page.evaluate(
                """() => UpdateChecker.paint({
                    ok: true, channel: 'test', current_version: '0.5.3',
                    latest_version: '0.5.4', latest_version_code: 84,
                    update_available: true,
                    asset: {name: 'Audio-CPM-0.5.4-84-debug.apk',
                      url: 'https://github.com/olddriverdoge/Audio-CPM/releases/download/debug-latest/Audio-CPM-0.5.4-84-debug.apk'},
                    release: {body: 'fixture notes', published_at: '2026-11-20T10:00:00Z'}
                })"""
            )
            banner = self.page.locator("#update-banner")
            self.require(banner.is_visible(), "update banner hidden")
            self.require("0.5.4" in banner.inner_text(), f"banner: {banner.inner_text()!r}")
            self.page.locator("#ub-close").click()
            self.require(not banner.is_visible(), "update banner did not dismiss")
            return "banner shown and dismissed"
        self.check("update banner renders and dismisses", banner_component, "update-banner")

    def test_scene_modules_and_task_panels(self):
        def modules():
            self.click_scene("builtin-convert")
            for sel in ("#fw-browse", "#fw-task", "#log-float"):
                self.page.locator(sel).wait_for(state="visible", timeout=5000)
            return "browse + task + log visible"
        self.check("convert scene opens expected modules", modules, "convert-scene")

        def task_tabs():
            self.require(self.page.locator("#ui-convert").is_visible(), "convert panel hidden")
            self.page.locator('input[name="task"][value="tags"]').check()
            self.page.wait_for_timeout(150)
            self.require(self.page.locator("#ui-tags").is_visible(), "tags panel not shown")
            self.require(self.page.locator("#ui-convert").is_visible() is False, "convert panel stayed visible")
            self.page.locator('input[name="task"][value="metadata"]').check()
            self.page.wait_for_timeout(150)
            self.require(self.page.locator("#ui-metadata").is_visible(), "metadata panel not shown")
            self.require(self.page.locator("#meta-fixed").is_visible(), "metadata fixed fields hidden")
            self.page.locator("#meta-mode").select_option("filename")
            self.page.wait_for_timeout(150)
            self.require(self.page.locator("#meta-filename").is_visible(), "filename template panel hidden")
            self.require(self.page.locator("#meta-template").is_disabled(), "auto template should disable raw input")
            self.page.locator("#meta-template-preset").select_option("{artist} - {title}")
            self.require(self.page.locator("#meta-template").is_enabled(), "custom template input stayed disabled")
            self.page.locator('input[name="task"][value="cover"]').check()
            self.page.wait_for_timeout(150)
            self.require(self.page.locator("#ui-cover").is_visible(), "cover panel not shown")
            self.page.locator('input[name="task"][value="convert"]').check()
            return "convert/tags/metadata/cover panels toggle"
        self.check("task type switches panels", task_tabs)

        def columns_sheet():
            # The column editor is part of the browsing header; it used to be
            # easy to leave unbound after refactors.
            self.raise_browse()
            edit = self.page.locator("#view1 .col-edit")
            self.require(edit.count() > 0, "column edit button missing")
            edit.first.click()
            self.page.locator("#cols-sheet").wait_for(state="visible", timeout=3000)
            self.page.locator("#cols-close").click()
            self.page.wait_for_timeout(200)
            self.require(self.page.locator("#cols-sheet").is_visible() is False, "columns sheet did not close")
            return "open/close"
        self.check("column settings sheet opens", columns_sheet)

    def test_browse_play_meta_spectrum(self):
        self.click_scene("builtin-listen")
        self.page.locator("#fw-browse").wait_for(state="visible", timeout=5000)

        def navigate():
            self.open_dir(self.fx["ui_root"])
            # 文件夹图标优先显示目录内第一张图，而不是固定的 📁。
            icon = self.page.locator(
                f'#view1 .item.dir[data-dir-path="{self.fx["ui_album_a"]}"] .dir-icon img'
            )
            icon.wait_for(state="attached", timeout=3000)
            src = icon.evaluate("e => e.currentSrc || e.src || e.getAttribute('data-thumb')")
            self.require("/api/folder_cover" in (src or ""), f"folder cover src: {src!r}")
            self.open_dir(self.fx["ui_album_a"])
            self.wait_file(self.fx["ui_track1"])
            return "ui/Album A visible"
        self.check("browse nested directories", navigate, "browse-album")

        def play():
            # Click near the left edge so this is "start from 0", not seek to
            # the middle of the row (which can finish a short fixture quickly).
            self.wait_file(self.fx["ui_track1"]).locator('.name').click()
            self.page.wait_for_timeout(350)
            cur = self.page.evaluate("typeof Player !== 'undefined' ? Player.current : null")
            self.require(cur == self.fx["ui_track1"], f"Player.current: {cur}")
            title = self.page.locator("#pb-title").inner_text()
            self.require("Track One" in title, f"player title: {title}")
            self.require(self.page.locator(f'#view1 .item.file.playing[data-path="{self.fx["ui_track1"]}"]').count() == 1,
                        "playing row not highlighted")
            return title
        self.check("click audio row starts playback", play, "playback")

        def grid_bar():
            self.page.locator("#s1-view-btn").click()
            self.page.wait_for_timeout(450)
            self.require(self.page.locator("#view1 .grid").count() > 0, "grid view did not render")
            # 底部播放条已经剔除，网格视图也不能再冒出来。
            self.require(self.page.locator("#player-bar").is_visible() is False,
                        "bottom player bar reappeared in grid view")
            self.require(self.page.locator("#pb-title").inner_text().lower().find("track one") >= 0,
                        "grid player title mismatch")
            self.shot("grid")
            # Return to list for the metadata/spectrum checks.
            self.page.locator("#s1-view-btn").click()
            self.page.wait_for_timeout(350)
            return "grid + bottom player bar removed"
        self.check("grid view keeps bottom player bar removed", grid_bar)

        def folder_grid():
            # 网格模式的目录封面也走 /api/folder_cover；没有图片时回落到音频封面。
            self.page.evaluate("(p) => App.browse(p)", self.fx["ui_root"])
            self.page.wait_for_timeout(500)
            self.page.locator("#s1-view-btn").click()
            self.page.wait_for_timeout(450)
            imgs = self.page.locator(
                f'.tile[data-dir-path="{self.fx["ui_album_a"]}"] .tile-cover.dir img'
            )
            self.require(imgs.count() == 1, "grid folder cover image missing")
            src = imgs.first.evaluate("e => e.currentSrc || e.src || e.getAttribute('data-thumb')")
            self.require("/api/folder_cover" in (src or ""), f"grid folder cover src: {src!r}")
            self.page.locator("#s1-view-btn").click()
            self.page.wait_for_timeout(300)
            return "grid folder cover"
        self.check("grid directory uses folder cover", folder_grid)

        def meta():
            # 前面的播放/网格操作可能让 2 秒的测试音频自动切到下一首；
            # 打开元数据前重新播放 Track One，断言针对确定的文件。
            self.page.evaluate("(p) => PlayMgr.play(p)", self.fx["ui_track1"])
            self.page.wait_for_timeout(350)
            self.page.locator("#module-fab").click()
            self.page.locator("#module-menu").wait_for(state="visible", timeout=3000)
            self.page.locator('#module-menu [data-mod="meta"]').click()
            self.page.locator("#meta-float").wait_for(state="visible", timeout=5000)
            self.page.wait_for_timeout(500)
            body = self.page.locator("#meta3").inner_text()
            self.require("Track One" in body or "Track One.flac" in body, f"metadata body: {body[:160]}")
            self.require("Test Artist" in body, "artist metadata missing")
            return "metadata visible"
        self.check("metadata float opens for played track", meta, "metadata")

        def spectrum():
            # 独立频谱/声谱浮窗已移除，声谱只在播放管理内嵌展示。
            self.require(self.page.locator("#sf-fab").count() == 0, "standalone spectrum fab still exists")
            self.require(self.page.locator("#sf-head").count() == 0, "standalone spectrum head still exists")
            self.require(self.page.locator("#sf-resize").count() == 0, "standalone spectrum resize handle still exists")
            self.require(self.page.locator("#spectrum-float .sf-tab").count() == 0,
                         "standalone mode tabs still exist")
            # 现行约定：声谱/频谱默认收起，起播只拉起播放管理，用户点「声谱/频谱」
            # 才展开（展开动作同时收起播放列表）；这里显式点开再断言内嵌。
            self.page.locator("#play-float").wait_for(state="visible", timeout=5000)
            sf_toggle = self.page.locator("#pf-sf-toggle")
            if sf_toggle.get_attribute("aria-expanded") == "false":
                sf_toggle.click()
                self.page.wait_for_timeout(400)
            self.page.locator("#pf-sf-host #spectrum-float").wait_for(state="visible", timeout=5000)
            self.page.wait_for_timeout(500)
            self.require(self.page.locator("#pf-sf-host #sf-canvas").is_visible(), "embedded spectrum canvas hidden")
            cls = self.page.evaluate("document.querySelector('#play-float').className")
            self.require("queue-collapsed" in cls and "pf-sf-live" in cls,
                         f"playing did not expand the embedded spectrum: {cls}")
            canvas_bg = self.page.evaluate("getComputedStyle(document.querySelector('#sf-canvas')).backgroundColor")
            self.require(canvas_bg in ("rgba(0, 0, 0, 0)", "transparent"),
                         f"embedded spectrum canvas still has a black fill: {canvas_bg}")
            return "embedded only + no standalone module"
        self.check("playing opens embedded spectrum, standalone module removed", spectrum, "spectrum")

        def play_style():
            # 切到 Album B 的带内嵌封面文件，确保背景图不是依赖目录 cover.jpg。
            self.page.evaluate("(p) => App.browse(p)", self.fx["ui_album_b"])
            self.raise_browse()
            self.wait_file(self.fx["ui_covered"]).locator('.name').click()
            self.page.wait_for_timeout(400)
            self.page.evaluate("() => App.openModule('play')")
            self.page.locator("#play-float").wait_for(state="visible", timeout=5000)
            self.page.wait_for_function(
                "() => document.querySelector('#play-float').classList.contains('has-cover')"
                " && document.querySelector('#pf-cover').classList.contains('on')",
                timeout=10000,
            )
            bg = self.page.evaluate(
                "() => getComputedStyle(document.querySelector('#pf-bg')).backgroundImage"
            )
            self.require("api/cover" in bg, f"cover backdrop: {bg[:160]}")
            pf = self.page.evaluate(
                "() => { const s = getComputedStyle(document.querySelector('#pf-bg'));"
                " return {opacity: s.opacity, filter: s.filter, inset: s.inset}; }"
            )
            self.require(float(pf["opacity"]) >= 0.95, f"cover backdrop too transparent: {pf}")
            self.require("blur(24px)" not in (pf["filter"] or ""), f"cover backdrop still heavily blurred: {pf}")
            toggle = self.page.locator("#pf-q-toggle")
            # 声谱默认收起、不干扰列表；这条用例先确保播放列表处于展开基线
            if toggle.get_attribute("aria-expanded") == "false":
                toggle.click()
                self.page.wait_for_timeout(400)
            self.require(toggle.get_attribute("aria-expanded") == "true", "queue should start expanded")
            toggle.click()
            self.page.wait_for_function(
                "() => document.querySelector('#play-float').classList.contains('queue-collapsed')",
                timeout=3000,
            )
            self.require(not self.page.locator("#pf-queue").is_visible(), "queue still visible after collapse")
            self.require(toggle.get_attribute("aria-expanded") == "false", "aria-expanded after collapse")
            self.require(self.page.evaluate("localStorage.getItem('ac3_play_queue_collapsed')") == "true",
                         "queue collapse state not persisted")
            toggle.click()
            self.page.wait_for_timeout(200)
            self.require(self.page.locator("#pf-queue").is_visible(), "queue did not expand")
            self.require(toggle.get_attribute("aria-expanded") == "true", "aria-expanded after expand")
            return "cover backdrop + persisted queue toggle"
        self.check("play panel cover backdrop and collapsible queue", play_style, "play-style")

    def test_library_module(self):
        # 曲库测试放在播放管理之前：先把它指向 UI 目录并扫描，后面的专辑页
        # 就能同时覆盖“已索引”路径。API 测试先前配置的是 api/ 目录，这里重置。
        self.page.evaluate("""async () => {
          await fetch('/api/library/config', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({dirs: []})
          });
        }""")
        self.page.evaluate("(p) => App.browse(p)", self.fx["ui_album_a"])
        self.page.wait_for_function(
            f"() => App.path === {self.fx['ui_album_a']!r}", timeout=5000)
        self.page.evaluate("() => App.openModule('library')")
        self.page.locator("#fw-library").wait_for(state="visible", timeout=5000)
        self.page.locator("#lib-setup").wait_for(state="visible", timeout=5000)

        def setup_and_scan():
            self.require(self.page.locator("#lib-setup").is_visible(), "first-run setup missing")
            self.require(self.page.locator("#lib-setup-list .lib-setup-dir").count() == 0,
                         "setup should start empty")
            hint = self.page.locator("#lib-setup-hint").inner_text()
            self.require("不会全盘" in hint or "不要选整个存储" in hint, f"setup hint: {hint}")
            self.page.locator("#lib-use-current").click()
            self.page.wait_for_timeout(250)
            self.require(self.page.locator("#lib-setup-list .lib-setup-dir").count() == 1,
                         "current directory was not added")
            text = self.page.locator("#lib-setup-list").inner_text()
            self.require("Album A" in text, f"setup dir: {text}")
            self.page.locator("#lib-setup-save").click()
            self.page.wait_for_function(
                "() => document.querySelector('#lib-setup').classList.contains('hidden')",
                timeout=8000)
            self.page.wait_for_function(
                "() => document.querySelectorAll('#lib-list .lib-row').length >= 4",
                timeout=10000)
            self.page.wait_for_function(
                "() => document.querySelector('#lib-foot').textContent.includes('共 ')",
                timeout=10000)
            chips = self.page.locator("#lib-fields .lib-field").count()
            self.require(chips == 7, f"search field chips: {chips}")
            rows = self.page.locator("#lib-list .lib-row").count()
            # 无内嵌标签音频会按文件名识别并进入待确认列表：横幅可见，点「全部确认」后隐藏且后端清零。
            pend = self.page.evaluate(
                "async () => (await (await fetch('/api/library/metadata/pending?limit=50')).json()).tracks || []")
            self.require(len(pend) >= 1, f"expected filename-inferred pending metadata: {pend}")
            self.page.locator("#lib-meta-banner").wait_for(state="visible", timeout=5000)
            btxt = self.page.locator("#lib-meta-text").inner_text()
            self.require("文件名识别" in btxt and "本机" in btxt, f"metadata banner copy: {btxt!r}")
            self.page.locator("#lib-meta-confirm").click()
            self.page.wait_for_function(
                "() => document.querySelector('#lib-meta-banner').classList.contains('hidden')", timeout=6000)
            after = self.page.evaluate(
                "async () => (await (await fetch('/api/library/metadata/pending?limit=50')).json()).tracks || []")
            self.require(len(after) == 0, f"metadata confirm did not clear pending: {after}")
            return f"{rows} indexed rows, {chips} search fields, pending metadata confirmed"
        self.check("library first-run directory guide and scan", setup_and_scan, "library-setup")

        def search_and_fields():
            self.page.locator("#lib-search").fill("Test Artist")
            self.page.wait_for_function(
                "() => document.querySelectorAll('#lib-list .lib-row').length === 1",
                timeout=6000)
            # 标题允许换行；artist / album 各自单独一行，不能挤在标题同一行。
            row = self.page.locator("#lib-list .lib-row").first
            title_ws = row.locator(".lib-row-title").evaluate(
                "el => getComputedStyle(el).whiteSpace + '|' + getComputedStyle(el).webkitLineClamp")
            self.require("nowrap" not in title_ws, f"library title still single-line: {title_ws}")
            artist = row.locator(".lib-row-artist").inner_text().strip()
            album = row.locator(".lib-row-album").inner_text().strip()
            self.require(artist == "Test Artist", f"library artist line: {artist!r}")
            self.require(album == "Test Album", f"library album line: {album!r}")
            # 元数据必须去掉年份，改为展示码率 + 格式。
            side_txt = row.locator(".lib-row-side").inner_text().strip()
            self.require("2026" not in side_txt, f"library row still shows year: {side_txt!r}")
            self.require("kbps" in side_txt.lower(), f"library row missing bitrate: {side_txt!r}")
            self.require("FLAC" in side_txt.upper(), f"library row missing format: {side_txt!r}")
            # 字段多选：流派按钮可打开/关闭。
            genre = self.page.locator('#lib-fields [data-field="genre"]')
            genre.click()
            self.page.wait_for_timeout(150)
            self.require("on" in (genre.get_attribute("class") or ""), "genre chip did not turn on")
            genre.click()
            self.page.wait_for_timeout(150)
            self.require("on" not in (genre.get_attribute("class") or ""), "genre chip did not turn off")
            self.page.locator("#lib-search").fill("Track")
            self.page.wait_for_function(
                "() => document.querySelectorAll('#lib-list .lib-row').length === 2",
                timeout=6000)
            return "2 / 2 results across title and artist; title wraps + artist/album lines"
        self.check("library fuzzy search honors field chips", search_and_fields, "library-search")

        def album_page():
            self.page.evaluate("() => PlayMgr.play(%r, 0, {quiet: true})" % self.fx["ui_track1"])
            self.page.wait_for_timeout(700)
            self.require(self.page.evaluate("Player.current") == self.fx["ui_track1"],
                         "album fixture track did not open")
            self.page.evaluate("() => App.openModule('play')")
            self.page.locator("#play-float").wait_for(state="visible", timeout=5000)
            # 上一条起播路径可能把播放列表收起（声谱展开），页签会跟着隐藏。
            if self.page.locator("#pf-q-toggle").get_attribute("aria-expanded") == "false":
                self.page.locator("#pf-q-toggle").click()
                self.page.wait_for_timeout(250)
            self.require(self.page.locator('#pf-qview [data-qview]').count() == 0,
                         "old directory/album tabs still present")
            self.require(self.page.locator('#pf-album-btn').count() == 1,
                         "album detail entry missing")
            self.require(self.page.locator('#pf-qview-label').inner_text().strip() == "目录",
                         "directory label missing")
            # 先把频谱展开、再点专辑，验证会自动收起声谱并展开播放列表。
            sf_cls = self.page.locator("#pf-sf-sec").get_attribute("class") or ""
            if "collapsed" in sf_cls:
                self.page.locator("#pf-sf-toggle").click()
                self.page.wait_for_timeout(220)
            if self.page.evaluate("document.querySelector('#play-float').classList.contains('queue-collapsed')"):
                self.page.locator("#pf-q-toggle").click()
                self.page.wait_for_timeout(250)
            self.page.locator('#pf-album-btn').click()
            self.page.locator("#pf-queue .pf-album-head").wait_for(state="visible", timeout=6000)
            self.page.wait_for_timeout(250)
            self.require(not self.page.evaluate(
                "document.querySelector('#play-float').classList.contains('queue-collapsed')"),
                "album entry did not expand the queue")
            self.require("collapsed" in (self.page.locator("#pf-sf-sec").get_attribute("class") or ""),
                         "album entry did not collapse the spectrum")
            head = self.page.locator("#pf-queue .pf-album-head").inner_text()
            self.require("Test Album" in head and "1 首" in head, f"album header: {head}")
            rows = self.page.locator("#pf-queue .pf-q[data-path]").count()
            self.require(rows == 1, f"album tracks mixed from other albums: {rows}")
            names = self.page.locator("#pf-queue .pf-q[data-path] .pf-q-name").all_inner_texts()
            self.require(all("A Long Tone" not in n and "Track Two" not in n for n in names),
                         f"album contains untagged same-directory tracks: {names}")
            self.require(self.page.locator('#pf-qview-label').inner_text().strip() == "专辑详情",
                         "album detail label missing")
            self.require(self.page.locator("#pf-queue .pf-q-cover").count() == 0,
                         "album view should not show cover previews")
            # 目录标签可点，回到曲库目录；频谱保持收起、列表保持展开。
            self.page.locator('#pf-qview-label').click()
            self.page.wait_for_timeout(300)
            self.require(self.page.locator('#pf-qview-label').inner_text().strip() == "目录",
                         "directory label did not return to directory")
            self.require("collapsed" in (self.page.locator("#pf-sf-sec").get_attribute("class") or ""),
                         "directory view expanded the spectrum again")
            return f"{head.strip()} / {rows} same album tracks"
        self.check("play manager album entry opens current track album", album_page, "album-page")

    def test_library_multiple_dirs(self):
        # 目录草稿不能被 1.8 秒状态轮询刷掉：选完第一个目录后等过一轮，
        # 再加第二个目录，保存时两个都必须还在。
        self.page.evaluate("""async () => {
          await fetch('/api/library/config', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({dirs: []})
          });
        }""")
        self.page.evaluate("(p) => App.browse(p)", self.fx["ui_album_a"])
        self.page.wait_for_function(
            f"() => App.path == {self.fx['ui_album_a']!r}", timeout=5000)
        self.page.evaluate("() => App.openModule('library')")
        self.page.locator("#fw-library").wait_for(state="visible", timeout=5000)
        self.page.locator("#lib-setup").wait_for(state="visible", timeout=5000)

        def run():
            # 首次引导遮罩从标题栏下方开始，标题栏仍然可以拖动/收起。
            hit = self.page.evaluate("""() => {
              const h = document.querySelector('#fw-library-head').getBoundingClientRect();
              const el = document.elementFromPoint(h.x + h.width / 2, h.y + h.height / 2);
              const title = document.querySelector('#fw-library-head .mf-title');
              return {inHead: !!(el && el.closest('#fw-library-head')), title: title && title.textContent};
            }""")
            self.require(hit["inHead"], f"setup overlay covers library title: {hit}")
            self.require("曲库" in (hit.get("title") or ""), f"library title missing: {hit}")
            self.page.locator("#lib-use-current").click()
            self.page.wait_for_timeout(2400)
            self.require(self.page.locator("#lib-setup-list .lib-setup-dir").count() == 1,
                         "first directory disappeared during status polling")
            self.page.locator("#lib-add-dir").click()
            self.page.locator("#lib-picker").wait_for(state="visible", timeout=4000)
            self.require(self.page.locator("#lib-picker-up").count() == 0,
                         "old parent button still present")
            self.require(self.page.evaluate(
                "() => getComputedStyle(document.querySelector('#lib-picker-list')).touchAction") == "pan-y",
                "picker list does not reserve horizontal touch gestures")
            box = self.page.locator("#lib-picker-list").bounding_box()
            self.require(bool(box), "picker list has no box")
            y = box["y"] + min(70, box["height"] / 2)
            self.page.mouse.move(box["x"] + box["width"] - 26, y)
            self.page.mouse.down()
            self.page.mouse.move(box["x"] + 26, y, steps=8)
            self.page.mouse.up()
            self.page.wait_for_timeout(700)
            expected_parent = self.fx["ui_root"].replace("local:", "", 1)
            self.require(self.page.evaluate("() => document.querySelector('#lib-picker-path').textContent")
                         == expected_parent,
                         f"swipe did not go to parent: {self.page.evaluate('() => document.querySelector(\'#lib-picker-path\').textContent')}")
            self.page.locator(f'#lib-picker-list [data-dir="{self.fx["ui_album_b"]}"]').click()
            self.page.wait_for_timeout(250)
            self.page.locator("#lib-picker-choose").click()
            self.page.wait_for_timeout(250)
            self.require(self.page.locator("#lib-setup-list .lib-setup-dir").count() == 2,
                         "second directory not added")
            self.page.wait_for_timeout(2400)
            self.require(self.page.locator("#lib-setup-list .lib-setup-dir").count() == 2,
                         "selected directories were reset by status polling")
            self.page.locator("#lib-setup-save").click()
            self.page.wait_for_function(
                "() => document.querySelector('#lib-setup').classList.contains('hidden')",
                timeout=8000)
            self.page.wait_for_function("""async () => {
              const s = await fetch('/api/library/state').then(r => r.json());
              return !s.scanning && s.count >= 5;
            }""", timeout=15000)
            dirs = self.page.evaluate("() => fetch('/api/library/state').then(r => r.json()).then(s => s.dirs)")
            self.require(len(dirs) == 2, f"saved dirs: {dirs}")
            self.require(any('Album A' in d for d in dirs) and any('Album B' in d for d in dirs),
                         f"saved dirs missing albums: {dirs}")
            return f"2 dirs / {self.page.locator('#lib-setup-list .lib-setup-dir').count()} kept"
        self.check("library keeps multiple selected dirs", run, "library-multi")

    def test_play_manager_navigation(self):
        self.click_scene("builtin-listen")
        self.page.locator("#fw-browse").wait_for(state="visible", timeout=5000)
        self.page.evaluate("(p) => App.browse(p)", self.fx["ui_album_a"])
        self.raise_browse()
        self.wait_file(self.fx["ui_track2"]).locator('.name').click()
        self.page.wait_for_timeout(350)
        self.require(self.page.evaluate("Player.current") == self.fx["ui_track2"], "track2 not playing")

        def next_folder():
            self.page.evaluate("() => App.playNext(false)")
            self.page.wait_for_timeout(700)
            cur = self.page.evaluate("Player.current")
            path = self.page.evaluate("App.path")
            self.require(path == self.fx["ui_album_b"], f"next folder path: {path}")
            self.require(cur == self.fx["ui_covered"], f"next folder current: {cur}")
            return "order continues in next folder"
        self.check("order mode continues into next folder", next_folder)

        def open_panel():
            self.page.evaluate("() => App.openModule('play')")
            self.page.locator("#play-float").wait_for(state="visible", timeout=5000)
            self.page.wait_for_function(
                "() => document.querySelector('#play-float').classList.contains('has-cover')",
                timeout=10000,
            )
            title = self.page.locator("#pf-q-toggle .pf-qtitle").inner_text()
            self.require(title == "播放列表", f"playlist title: {title}")
            self.require(self.page.locator("#pf-vol").count() == 0, "old play-manager volume slider still present")
            self.require(self.page.locator("#af-vol").count() == 1, "audio output gain slider missing")
            btn_bg = self.page.evaluate("getComputedStyle(document.querySelector('#pf-play')).backgroundColor")
            wave_bg = self.page.evaluate("getComputedStyle(document.querySelector('#pf-wave')).backgroundColor")
            self.require("0.3" in (btn_bg or ""), f"transport button not 30% glass: {btn_bg}")
            self.require("0.3" in (wave_bg or ""), f"waveform box not 30% glass: {wave_bg}")
            self.require(self.page.locator("#player-bar").is_visible() is False, "bottom progress bar visible")
            self.require(not self.page.locator("#pf-cover").is_visible(), "top-left cover thumbnail still visible")
            # 封面缩略图隐藏后，原“点封面进元数据”的入口改到标题。
            self.page.locator("#pf-title").click()
            self.page.wait_for_timeout(250)
            self.require(self.page.locator("#meta-float").is_visible(), "title did not open metadata")
            if self.page.locator("#mf-min").is_visible():
                self.page.locator("#mf-min").click()
                self.page.wait_for_timeout(150)
            return "playlist title + 30% glass + gain moved + no cover thumb + title meta entry"
        self.check("play manager uses playlist label and 30% glass controls", open_panel)

        def stopped_folder_view():
            # 停止状态：目录只显示曲库根目录；点目录进入曲库数据，不借用文件浏览。
            self.page.evaluate("() => Player.close()")
            self.page.wait_for_timeout(900)
            if not self.page.locator("#pf-queue").is_visible():
                self.page.locator("#pf-q-toggle").click()
                self.page.wait_for_timeout(250)
            folder_rows = self.page.locator("#pf-queue .pf-qdir").count()
            self.require(folder_rows == 2, f"stopped library roots: {folder_rows}")
            # 目录视图的文件夹也带左侧封面预览，和文件浏览一致。
            folder_covers = self.page.locator("#pf-queue .pf-qdir .pf-q-cover.dir").count()
            self.require(folder_covers == folder_rows,
                         f"folder cover previews missing: {folder_covers}/{folder_rows}")
            # 预览图不只是占位标签，至少要有一张确实加载出来。
            self.page.wait_for_function(
                "() => [...document.querySelectorAll('#pf-queue .pf-qdir .pf-q-cover img')].some(i => i.complete && i.naturalWidth > 0)",
                timeout=6000)
            count = self.page.locator("#pf-qcount").inner_text()
            self.require("文件夹" in count, f"stopped count missing folders: {count!r}")
            self.require(self.page.locator("#pf-q-up").count() == 0, "old up button still present")
            self.require(self.page.locator("#pf-q-pick").count() == 0, "old folder-pick button still present")
            self.require(self.page.locator("#pf-dir-picker").count() == 0, "old folder picker still present")
            # 点曲库目录直接进入，点音频直接播放，不依赖文件浏览模块的额外点击。
            self.page.locator(f'#pf-queue .pf-qdir[data-dir="{self.fx["ui_album_a"]}"]').click()
            self.page.wait_for_function(
                f"() => App.path === {self.fx['ui_album_a']!r}", timeout=5000)
            self.page.wait_for_timeout(250)
            self.require(self.page.locator("#pf-queue .pf-qdir").count() == 0,
                         "subfolder rows should be empty in Album A")
            track_rows = self.page.locator("#pf-queue .pf-q[data-path]").count()
            self.require(track_rows >= 2, "stopped library view missing audio rows")
            track_covers = self.page.locator("#pf-queue .pf-q[data-path] .pf-q-cover").count()
            self.require(track_covers == track_rows,
                         f"track cover previews missing: {track_covers}/{track_rows}")
            first_is_cover = self.page.evaluate(
                "() => document.querySelector('#pf-queue .pf-q[data-path]').firstElementChild.className.includes('pf-q-cover')")
            self.require(first_is_cover, "track cover is not the first element in the row")
            self.page.wait_for_function(
                "() => [...document.querySelectorAll('#pf-queue .pf-q[data-path] .pf-q-cover img')].some(i => i.complete && i.naturalWidth > 0)",
                timeout=6000)
            # 固定一个非默认窗口尺寸，后面点击/自动淡化都不能把它读回预设尺寸。
            self.page.evaluate("""() => {
              const c = WinMgr.find(document.querySelector('#play-float'));
              if (c) c.place({x: 30, y: 120, w: 520, h: 620}, true);
            }""")
            self.page.wait_for_timeout(200)
            size0 = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            # 顶部不再有曲目名，收起按钮必须贴右
            boxes = self.page.evaluate("""() => {
              const h = document.querySelector('#pf-head').getBoundingClientRect();
              const b = document.querySelector('#pf-min').getBoundingClientRect();
              return {headRight: h.right, btnRight: b.right, btnLeft: b.left, headLeft: h.left};
            }""")
            self.require(boxes["headRight"] - boxes["btnRight"] <= 10
                         and boxes["btnRight"] - boxes["btnLeft"] >= 18,
                         f"minimize button is not right-aligned: {boxes}")
            sp_before = self.page.evaluate("document.querySelector('#spectrum-float').classList.contains('hidden')")
            self.page.locator(f'#pf-queue .pf-q[data-path="{self.fx["ui_track1"]}"]').click()
            self.page.wait_for_timeout(500)
            self.require(self.page.evaluate("Player.current") == self.fx["ui_track1"], "audio click did not play")
            size1 = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            self.require(size1 == size0, f"play window size changed after track click: {size0} -> {size1}")
            self.require(self.page.evaluate("document.querySelector('#spectrum-float').classList.contains('hidden')") == sp_before,
                         "playlist track click opened a second spectrum window")
            # 播放中右滑回曲库根目录，再进另一个曲库目录。
            def swipe_back():
                box = self.page.locator("#pf-queue").bounding_box()
                self.require(box and box["width"] > 120, f"queue box: {box}")
                y = box["y"] + min(18, box["height"] - 1)
                self.page.mouse.move(box["x"] + 70, y)
                self.page.mouse.down()
                self.page.mouse.move(box["x"] + 200, y, steps=6)
                self.page.mouse.up()
                self.page.wait_for_timeout(500)
            swipe_back()
            self.require(self.page.locator("#pf-queue .pf-qdir").count() == 2,
                         "playing directory view did not return to library roots")
            self.page.locator(f'#pf-queue .pf-qdir[data-dir="{self.fx["ui_album_b"]}"]').click()
            self.page.wait_for_timeout(500)
            self.require(self.page.evaluate("App.path") == self.fx["ui_album_b"],
                         "playing state could not open another library folder")
            self.page.locator('#pf-album-btn').click()
            self.page.wait_for_timeout(700)
            self.require(self.page.locator("#pf-queue .pf-qdir").count() == 0,
                         "album view mixed with folders")
            self.require(self.page.locator("#pf-queue .pf-q[data-path]").count() >= 1,
                         "album view empty while playing")
            self.require(self.page.locator("#pf-queue .pf-album-head").count() == 1,
                         "album header missing")
            self.require(self.page.locator("#pf-queue .pf-q-cover").count() == 0,
                         "album view should not show cover previews")
            self.require(self.page.locator("#pf-queue .pf-q-cover img").count() == 0,
                         "album view should not load cover thumbnails")
            self.page.locator('#pf-album-btn').click()
            self.page.wait_for_timeout(300)
            if self.page.evaluate("Player.isPlaying()"):
                self.page.evaluate("Player.toggle()")
            self.page.wait_for_timeout(200)
            # 暂停不会强制切视图；目录视图里仍可继续浏览。
            self.require(self.page.locator("#pf-queue .pf-q[data-path]").count() >= 1,
                         "pause should not lock the library directory view")
            # 停止后回到曲库根目录，而不是停在某首歌的目录。
            self.page.evaluate("Player.close()")
            self.page.wait_for_timeout(900)
            self.require(self.page.locator("#pf-queue .pf-qdir").count() == 2,
                         "stopped state did not return to library roots")
            return "stopped/playing folder tabs + direct actions + size kept"
        self.check("stopped playlist shows folders and direct actions", stopped_folder_view)

        def dir_jump():
            # 点“目录”应跳到当前播放曲目所在的目录（Album A）并展示该目录全部歌曲，
            # 而不是停在之前浏览的 Album B 或专辑页；“返回目录”也回到当前曲目目录。
            self.page.evaluate("(p) => PlayMgr.play(p, 0, {quiet: true})", self.fx["ui_track1"])
            self.page.wait_for_timeout(700)
            self.require(self.page.evaluate("Player.current") == self.fx["ui_track1"],
                         "dir-jump fixture track did not open")
            # 短测试音频几秒后会自动切下一首，先暂停，固定“当前曲目”为 Album A 的 Track One。
            self.page.evaluate("() => { if (Player.isPlaying()) Player.toggle(); }")
            if not self.page.locator("#pf-queue").is_visible() or \
                    self.page.locator("#pf-q-toggle").get_attribute("aria-expanded") == "false":
                if self.page.locator("#pf-q-toggle").get_attribute("aria-expanded") == "false":
                    self.page.locator("#pf-q-toggle").click()
                self.page.wait_for_timeout(250)
            self.page.wait_for_function(
                "() => document.querySelectorAll('#pf-queue .pf-qdir').length === 2",
                timeout=5000)
            # 先浏览到另一个目录 Album B，再进当前曲目的专辑页。
            self.page.locator(f'#pf-queue .pf-qdir[data-dir="{self.fx["ui_album_b"]}"]').click()
            self.page.wait_for_timeout(600)
            self.require(self.page.evaluate("App.path") == self.fx["ui_album_b"],
                         "could not browse Album B before directory jump")
            self.page.locator('#pf-album-btn').click()
            self.page.locator("#pf-queue .pf-album-head").wait_for(state="visible", timeout=6000)
            self.page.wait_for_timeout(200)
            self.page.locator('#pf-qview-label').click()
            self.page.wait_for_function(
                "() => document.querySelectorAll('#pf-queue .pf-q[data-path]').length === 4 && "
                "!!document.querySelector('#pf-queue .pf-q.on')",
                timeout=6000)
            self.require(self.page.locator('#pf-qview-label').inner_text().strip() == "目录",
                         "directory label missing after jump")
            self.require(self.page.locator("#pf-queue .pf-qdir").count() == 0,
                         "current track directory mixed with folders")
            cur_row = self.page.evaluate(
                "() => { const r = document.querySelector('#pf-queue .pf-q.on'); return r && r.dataset.path; }")
            self.require(cur_row == self.fx["ui_track1"], f"current row not highlighted: {cur_row}")
            cur_text = self.page.evaluate(
                "() => document.querySelector('#pf-queue .pf-q.on .pf-q-name').innerText")
            self.require("Track One" in cur_text, f"current row wrong: {cur_text}")
            count_text = self.page.locator("#pf-qcount").inner_text()
            self.require("Album A" in count_text and "4" in count_text,
                         f"directory count did not jump to current track dir: {count_text}")
            self.require(not self.page.evaluate(
                "document.querySelector('#play-float').classList.contains('queue-collapsed')"),
                "directory jump did not expand the queue")
            self.require("collapsed" in (self.page.locator("#pf-sf-sec").get_attribute("class") or ""),
                         "directory jump expanded the spectrum")
            # 从专辑页点“返回目录 ‹”同样回到当前曲目目录（即使之前浏览的是 Album B）。
            box = self.page.locator("#pf-queue").bounding_box()
            self.require(box and box["width"] > 120, f"queue box: {box}")
            y = box["y"] + min(18, box["height"] - 1)
            self.page.mouse.move(box["x"] + 70, y)
            self.page.mouse.down()
            self.page.mouse.move(box["x"] + 200, y, steps=6)
            self.page.mouse.up()
            self.page.wait_for_timeout(600)
            self.page.locator(f'#pf-queue .pf-qdir[data-dir="{self.fx["ui_album_b"]}"]').click()
            self.page.wait_for_timeout(600)
            self.require(self.page.evaluate("App.path") == self.fx["ui_album_b"],
                         "could not browse Album B before album return")
            self.page.locator('#pf-album-btn').click()
            self.page.locator("#pf-queue .pf-album-head").wait_for(state="visible", timeout=6000)
            self.page.wait_for_timeout(200)
            self.require("collapsed" in (self.page.locator("#pf-sf-sec").get_attribute("class") or ""),
                         "album view expanded the spectrum")
            self.page.locator('#pf-album-btn').click()
            self.page.wait_for_function(
                "() => document.querySelectorAll('#pf-queue .pf-q[data-path]').length === 4 && "
                "!!document.querySelector('#pf-queue .pf-q.on')",
                timeout=6000)
            self.require(self.page.locator('#pf-qview-label').inner_text().strip() == "目录",
                         "return-to-directory label missing")
            cur_row = self.page.evaluate(
                "() => { const r = document.querySelector('#pf-queue .pf-q.on'); return r && r.dataset.path; }")
            self.require(cur_row == self.fx["ui_track1"], f"return-to-directory row: {cur_row}")
            # 恢复为下一项用例期待的“已停止 + 曲库根目录”状态。
            self.page.evaluate("() => Player.close()")
            self.page.wait_for_timeout(900)
            self.require(self.page.locator("#pf-queue .pf-qdir").count() == 2,
                         "dir-jump cleanup did not return to library roots")
            return "directory button jumps to current track folder and lists all songs"
        self.check("playlist directory button jumps to current track directory", dir_jump)

        def swipe_nav():
            if not self.page.locator("#pf-queue").is_visible():
                self.page.locator("#pf-q-toggle").click()
                self.page.wait_for_timeout(200)
            def swipe_queue(dx):
                box = self.page.locator("#pf-queue").bounding_box()
                self.require(box and box["width"] > 120, f"queue box: {box}")
                x0 = box["x"] + (70 if dx > 0 else box["width"] - 70)
                y0 = box["y"] + min(18, box["height"] - 1)
                self.page.mouse.move(x0, y0)
                self.page.mouse.down()
                self.page.mouse.move(x0 + dx, y0, steps=6)
                self.page.mouse.up()
                self.page.wait_for_timeout(600)
            # 从曲库根进入 Album A 后右滑回根；进 Album B 后左滑也回根。
            self.page.locator(f'#pf-queue .pf-qdir[data-dir="{self.fx["ui_album_a"]}"]').click()
            self.page.wait_for_timeout(500)
            self.require(self.page.locator("#pf-queue .pf-q[data-path]").count() >= 2,
                         "library Album A rows missing before swipe")
            swipe_queue(130)
            self.require(self.page.locator("#pf-queue .pf-qdir").count() == 2,
                         "swipe-right did not return to library roots")
            self.page.locator(f'#pf-queue .pf-qdir[data-dir="{self.fx["ui_album_b"]}"]').click()
            self.page.wait_for_timeout(500)
            self.require(self.page.evaluate("App.path") == self.fx["ui_album_b"],
                         "could not open Album B from library roots")
            swipe_queue(-140)
            self.require(self.page.locator("#pf-queue .pf-qdir").count() == 2,
                         "swipe-left did not return to library roots")
            return "swipe right/left both return library roots"
        self.check("playlist swipe navigation returns parent in both directions", swipe_nav)

        def favorite_sync():
            if not self.page.locator("#pf-queue").is_visible():
                self.page.locator("#pf-q-toggle").click()
                self.page.wait_for_timeout(200)
            if self.page.locator("#pf-queue .pf-qdir").count() == 2:
                self.page.locator(f'#pf-queue .pf-qdir[data-dir="{self.fx["ui_album_b"]}"]').click()
                self.page.wait_for_timeout(500)
            self.page.locator("#pf-fav-add").click()
            self.page.wait_for_timeout(250)
            favs = self.page.evaluate("App.favoriteList()")
            self.require(self.fx["ui_album_b"] in favs, f"favorite not added: {favs}")
            self.require(self.page.locator("#pf-fav-bar .pf-fav-chip").count() >= 1, "favorite chip missing")
            # 播放管理可见时，元数据浮窗不再重复展示封面（封面已经是播放管理背景）
            self.page.evaluate("() => App.openModule('meta')")
            self.page.wait_for_timeout(400)
            self.require(self.page.evaluate("document.body.classList.contains('play-open')"),
                         "play-open marker missing while play manager is visible")
            disp = self.page.evaluate(
                "() => ['#meta3 .mv-sec-cover', '#meta3 .cover-box', '#meta3 .cover-actions']"
                ".map(s => { const el = document.querySelector(s); return el ? getComputedStyle(el).display : 'absent'; })"
            )
            self.require(all(v in ("none", "absent") for v in disp),
                         f"metadata still shows the cover while play manager is open: {disp}")
            return "favorite still synced from library directory"
        self.check("playlist favorite sync", favorite_sync)

        def embedded_spectrum():
            # 固定一首带封面的短曲，展开频谱后再做交互断言。
            self.page.evaluate("(p) => PlayMgr.play(p)", self.fx["ui_covered"])
            self.page.wait_for_timeout(300)
            if self.page.evaluate("Player.isPlaying()"):
                self.page.evaluate("Player.toggle()")
            self.page.wait_for_timeout(250)
            self.page.wait_for_function(
                "() => document.querySelector('#play-float').classList.contains('has-cover')",
                timeout=8000,
            )
            # 现行约定：声谱默认收起；点「声谱/频谱」才展开（会自动收起列表），
            # 再断言内嵌展示与透明画布。
            sf_toggle = self.page.locator("#pf-sf-toggle")
            if sf_toggle.get_attribute("aria-expanded") == "false":
                sf_toggle.click()
                self.page.wait_for_timeout(650)
            self.require(self.page.evaluate("document.querySelector('#spectrum-float').parentElement.id") == "pf-sf-host",
                        "spectrum not embedded in play manager")
            self.require(self.page.locator("#pf-sf-sec").is_visible(), "spectrum section hidden")
            self.require(self.page.locator("#sf-canvas").is_visible(), "embedded spectrum canvas hidden")
            # 内嵌声谱的透明必须由画布自身 alpha 承担；整块再乘 0.5 会让彩色像素
            # 变成一层薄雾盖在封面上。同时整块 backdrop 滤镜必须被清掉，
            # 否则等于在"糊过的封面"上作画，静音区也会看到均匀的灰。
            self.require(self.page.evaluate("getComputedStyle(document.querySelector('#sf-canvas')).opacity") == "1",
                        "embedded canvas should use its own alpha instead of a global opacity")
            self.require(self.page.evaluate("getComputedStyle(document.querySelector('#spectrum-float')).backdropFilter") == "none",
                        "embedded spectrum still applies backdrop blur to the cover")
            self.require(self.page.evaluate("getComputedStyle(document.querySelector('#play-float'), '::after').display") == "none",
                        "play window still paints a full-window scrim over the spectrum")
            bg = self.page.evaluate("getComputedStyle(document.querySelector('#pf-bg')).opacity")
            self.require(float(bg) >= 0.95, f"cover background lost behind spectrum: {bg}")
            bg_img = self.page.evaluate("getComputedStyle(document.querySelector('#pf-bg')).backgroundImage")
            self.require("/api/cover" in (bg_img or "") or "/api/folder_cover" in (bg_img or ""),
                         f"cover image not loaded behind spectrum: {bg_img[:120]}")
            for sel in ("#spectrum-float", "#pf-sf-body", "#pf-sf-host", "#sf-canvas"):
                b = self.page.evaluate("(s) => getComputedStyle(document.querySelector(s)).backgroundColor", sel)
                self.require(b in ("rgba(0, 0, 0, 0)", "transparent"),
                             f"{sel} still paints an opaque backdrop: {b}")
            self.require(self.page.locator("#pf-sf-sec .pf-sf-mode[data-sf-mode]").count() == 2, "spectrum mode tabs missing")
            self.page.locator('#pf-sf-sec .pf-sf-mode[data-sf-mode="spectrum"]').click()
            self.page.wait_for_timeout(200)
            box = self.page.locator("#sf-canvas").bounding_box()
            self.require(box and box["width"] > 120, f"embedded canvas box: {box}")
            # 频谱/声谱展开时，左右滑切换两种模式。
            self.page.mouse.move(box["x"] + box["width"] * .72, box["y"] + box["height"] * .55)
            self.page.mouse.down()
            self.page.mouse.move(box["x"] + box["width"] * .22, box["y"] + box["height"] * .55, steps=6)
            self.page.mouse.up()
            self.page.wait_for_timeout(300)
            self.require(self.page.evaluate("Spectrum.mode") == "waterfall", "swipe-left did not switch to waterfall")
            self.page.mouse.move(box["x"] + box["width"] * .25, box["y"] + box["height"] * .55)
            self.page.mouse.down()
            self.page.mouse.move(box["x"] + box["width"] * .75, box["y"] + box["height"] * .55, steps=6)
            self.page.mouse.up()
            self.page.wait_for_timeout(250)
            self.require(self.page.evaluate("Spectrum.mode") == "spectrum", "swipe-right did not switch back to spectrum")
            # 长按配置：背景必须半透明，不再是 90% 纯黑。
            self.page.mouse.move(box["x"] + box["width"] * .7, box["y"] + box["height"] * .6)
            self.page.mouse.down()
            self.page.wait_for_timeout(650)
            self.page.mouse.up()
            self.page.wait_for_timeout(200)
            self.require(self.page.locator("#sf-sub").is_visible(), "long-press config not shown")
            chips = self.page.locator("#sf-sub .sf-chip").count()
            self.require(chips >= 8, f"long-press config chips: {chips}")
            sub_bg = self.page.evaluate("getComputedStyle(document.querySelector('#sf-sub')).backgroundColor")
            self.require("0.38" in (sub_bg or ""), f"long-press config still opaque black: {sub_bg}")

            # 用原生桥的假帧验证柱子真的画进 canvas；CSS opacity 再把它压到 50%。
            self.page.evaluate("""() => {
              window.__ac2OrigHifiActive = Player.hifiActive;
              window.__ac2OrigHifiPlaying = Player.hifiPlaying;
              Player.hifiActive = () => true;
              Player.hifiPlaying = () => true;
              const mk = n => Array.from({length:n}, (_, i) => 0.15 + 0.85 * Math.abs(Math.sin(i * 0.31)));
              window.AudioCpmNative = {spectrum: () => JSON.stringify({
                ok: true, sampleRate: 48000,
                bands: mk(96), levels: mk(96), bars: mk(48), linbars: mk(48), spec: mk(128)
              })};
              Spectrum.setMode('spectrum');
              Spectrum.resumeStream();
            }""")
            self.page.wait_for_timeout(900)
            pixels = self.page.evaluate("""() => {
              const c = document.querySelector('#sf-canvas');
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              let n = 0, max = 0;
              for (let i = 0; i < d.length; i += 4) { if (d[i+3] > 0) n++; if (d[i+3] > max) max = d[i+3]; }
              return {w: c.width, h: c.height, n, max};
            }""")
            self.require(pixels["n"] > 100, f"spectrum bars did not draw pixels: {pixels}")
            self.page.locator('#pf-sf-sec .pf-sf-mode[data-sf-mode="waterfall"]').click()
            self.page.wait_for_timeout(700)
            self.require(self.page.evaluate("getComputedStyle(document.querySelector('#sf-canvas')).opacity") == "1",
                        "waterfall canvas should not be globally dimmed")
            # 声谱空背景必须透明，不能再在 canvas 里铺黑色底。
            bg_alpha = self.page.evaluate("""() => {
              const c = document.querySelector('#sf-canvas');
              const x = Math.max(40, Math.round(c.width * 0.35));
              const y = Math.max(20, Math.round(c.height * 0.12));
              return c.getContext('2d').getImageData(x, y, 1, 1).data[3];
            }""")
            self.require(bg_alpha <= 4, f"waterfall top margin is not transparent: alpha={bg_alpha}")
            # 静音帧：瀑布绘图区内部也必须是透明，而不是 palette[0] 的纯黑
            # 加 alpha=255。这里直接换一帧全零原生数据，再重建声谱缓冲。
            self.page.evaluate("""() => {
              window.AudioCpmNative = {spectrum: () => JSON.stringify({
                ok: true, sampleRate: 48000,
                bands: new Array(96).fill(0), levels: new Array(96).fill(0),
                bars: new Array(48).fill(0), linbars: new Array(48).fill(0),
                spec: new Array(128).fill(0)
              })};
              Spectrum.setMode('waterfall');
              Spectrum.resumeStream();
            }""")
            self.page.wait_for_timeout(900)
            silence = self.page.evaluate("""() => {
              const c = document.querySelector('#sf-canvas');
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              const out = [];
              for (const fx of [0.38, 0.5, 0.62, 0.74, 0.86]) {
                for (const fy of [0.28, 0.5, 0.72]) {
                  out.push(d[(Math.round(c.height * fy) * c.width + Math.round(c.width * fx)) * 4 + 3]);
                }
              }
              return out;
            }""")
            self.require(sum(1 for a in silence if a == 0) >= 12,
                         f"silent waterfall still paints opaque black pixels: {silence}")
            # 收尾：还原本用例伪造的 HiFi 状态，避免影响后续面板。
            self.page.evaluate("""() => {
              Player.hifiActive = window.__ac2OrigHifiActive;
              Player.hifiPlaying = window.__ac2OrigHifiPlaying;
              delete window.AudioCpmNative;
              Spectrum.setMode('spectrum');
            }""")
            return "embedded spectrum + swipe mode + 50% bars/waterfall + transparent long-press config"
        self.check("spectrum embedded, swipe mode, 50% visuals and config", embedded_spectrum)

        def cover_fallback():
            # 单曲没有内嵌封面时，要退到所在目录的 cover.jpg，避免声谱后面
            # 直接掉成纯黑。Album A 里有 cover.jpg，Track One 本身没有内嵌图。
            self.page.evaluate("(p) => PlayMgr.play(p, 0, {quiet:true})", self.fx["ui_track1"])
            self.page.wait_for_timeout(300)
            self.page.evaluate("() => App.openModule('play')")
            self.page.wait_for_function(
                "() => getComputedStyle(document.querySelector('#pf-bg')).backgroundImage.includes('/api/folder_cover')",
                timeout=8000,
            )
            self.page.wait_for_function(
                "() => document.querySelector('#play-float').classList.contains('has-cover')",
                timeout=5000,
            )
            return "folder cover fallback for track without embedded art"
        self.check("track without cover falls back to folder image", cover_fallback)

        def idle_dim():
            # 用 16 秒长音轨撑过 10 秒倒计时；展开频谱，验证内部保持默认 50%。
            # 先把窗口落成一个非默认尺寸，再等自动淡化；淡化/点击都不能把尺寸
            # 重新读成预设默认（WinMgr 只应在可见性变化时 apply）。
            self.page.evaluate("""() => {
              const c = WinMgr.find(document.querySelector('#play-float'));
              if (c) c.place({x: 30, y: 120, w: 520, h: 620}, true);
            }""")
            self.page.wait_for_timeout(200)
            size0 = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            self.page.evaluate("(p) => PlayMgr.play(p)", self.fx["ui_long"])
            self.page.wait_for_timeout(500)
            bg0 = self.page.evaluate("() => getComputedStyle(document.querySelector('#pf-bg')).opacity")
            # 现行约定：声谱默认收起；点「声谱/频谱」展开后再等 10 秒淡化，
            # 断言内部 canvas 保持默认 50% 透明度。
            sf_toggle = self.page.locator("#pf-sf-toggle")
            if sf_toggle.get_attribute("aria-expanded") == "false":
                sf_toggle.click()
                self.page.wait_for_timeout(300)
            self.page.wait_for_timeout(10600)
            self.require(self.page.evaluate("document.querySelector('#play-float').classList.contains('pf-idle-dim')"),
                         "play manager did not dim after 10 seconds")
            for sel in ("#pf-head", ".pf-now", ".pf-transport", "#pf-qhead", ".pf-sf-head"):
                op = self.page.evaluate("(s) => getComputedStyle(document.querySelector(s)).opacity", sel)
                self.require(float(op) <= 0.11, f"{sel} not at 10% opacity: {op}")
            self.require(self.page.evaluate("getComputedStyle(document.querySelector('#sf-canvas')).opacity") == "0.5",
                         "idle spectrum data should sit at 50% opacity")
            # 淡出后必须只剩封面：任何铺底层都不能留在画面上，否则就是"控件淡了但还蒙层灰"。
            self.require(self.page.evaluate("(getComputedStyle(document.querySelector('.pf-body')).backgroundImage)") == "none",
                         "control scrim survived the idle dim")
            self.require(self.page.evaluate("(getComputedStyle(document.querySelector('#pf-head')).backgroundImage)") == "none",
                         "header scrim survived the idle dim")
            self.require(self.page.evaluate("getComputedStyle(document.querySelector('#play-float'), '::after').display") == "none",
                         "full-window scrim survived the idle dim")
            # 淡出＝只剩谱面数据：坐标轴/网格关掉，画布铺满整个窗口
            self.require(self.page.evaluate("Spectrum.bare") is True, "spectrum axes were not disabled on idle")
            geom = self.page.evaluate("""() => {
              const c = document.querySelector('#sf-canvas').getBoundingClientRect();
              const w = document.querySelector('#play-float').getBoundingClientRect();
              return {cw: c.width, ch: c.height, ww: w.width, wh: w.height, dx: Math.abs(c.x - w.x), dy: Math.abs(c.y - w.y)};
            }""")
            self.require(geom["cw"] >= geom["ww"] - 8 and geom["ch"] >= geom["wh"] - 8
                         and geom["dx"] <= 4 and geom["dy"] <= 4,
                         f"idle spectrum does not fill the window: {geom}")
            bg1 = self.page.evaluate("() => getComputedStyle(document.querySelector('#pf-bg')).opacity")
            self.require(bg1 == bg0 and float(bg1) >= 0.9,
                         f"cover background was dimmed with the chrome: {bg0} -> {bg1}")
            size1 = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            self.require(size1 == size0, f"play window size changed after idle dim: {size0} -> {size1}")
            self.require(self.page.locator("#pf-idle-guard").is_visible(), "idle guard not visible")
            # 其它模块交互不打断淡出：往浏览窗口派发 pointerdown，播放管理必须
            # 仍然处于淡化锁定；只有打进播放管理内部才唤醒。
            self.page.evaluate("() => App.openModule('browse')")
            self.page.wait_for_timeout(300)
            self.require(self.page.evaluate("""() => {
              const b = document.querySelector('#fw-browse');
              const ev = new PointerEvent('pointerdown', {bubbles: true, cancelable: true});
              b.dispatchEvent(ev);
              return document.querySelector('#play-float').classList.contains('pf-idle-dim');
            }"""), "interacting with another module woke the play manager")
            self.require(self.page.evaluate("""() => {
              const w = document.querySelector('#play-float');
              w.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, cancelable: true}));
              return !w.classList.contains('pf-idle-dim');
            }"""), "pointerdown inside the play manager did not wake it")
            # 淡出时控件整块隐藏，只剩谱面；唤醒后不触发任何按钮。
            self.page.wait_for_timeout(450)
            self.require(not self.page.evaluate("document.querySelector('#play-float').classList.contains('pf-idle-dim')"),
                         "wake did not restore play manager")
            self.require(self.page.locator("#pf-idle-guard").is_visible() is False, "idle guard stayed visible")
            self.require(self.page.evaluate("Spectrum.bare") is False, "spectrum axes were not restored on wake")
            op = self.page.evaluate("getComputedStyle(document.querySelector('#pf-head')).opacity")
            self.require(float(op) >= 0.9, f"play manager did not restore opacity: {op}")

            # 顶部不再展示曲目文件名
            self.require(self.page.evaluate("document.querySelectorAll('#pf-track').length") == 0,
                         "play manager header still shows the track name")

            # 尺寸不被自适应改回默认：转屏抖动 / fitCurrent 都不应覆盖用户尺寸；
            # 关掉再打开也应保持。
            self.page.evaluate("""() => {
              const c = WinMgr.find(document.querySelector('#play-float'));
              c.place({x: 24, y: 110, w: 340, h: 520}, true);
            }""")
            self.page.wait_for_timeout(200)
            keep = [340, 520]
            cur = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            self.require(cur == keep, f"place did not stick: {cur}")
            self.page.evaluate("() => window.dispatchEvent(new Event('resize'))")
            self.page.wait_for_timeout(700)
            self.page.evaluate("() => SceneStore.fitCurrent()")
            self.page.wait_for_timeout(300)
            cur = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            self.require(cur == keep, f"adaptive layout reset the window size: {keep} -> {cur}")
            self.page.evaluate("() => App.openModule('play')")   # 关闭
            self.page.wait_for_timeout(300)
            self.page.evaluate("() => App.openModule('play')")   # 重新打开
            self.page.wait_for_timeout(400)
            cur = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            self.require(cur == keep, f"reopening the window lost the user size: {keep} -> {cur}")

            # 停止播放 / 后台切换回来（WebView 会先报极小视口）都不能改尺寸
            self.page.evaluate("() => document.querySelector('#pf-stop').click()")
            self.page.wait_for_timeout(700)
            cur = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            self.require(cur == keep, f"stop playback reset the window size: {keep} -> {cur}")
            self.page.evaluate("() => PlayMgr.play(Player.current || '%s')" % self.fx["ui_long"])
            self.page.wait_for_timeout(900)
            before_bg = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            self.page.set_viewport_size({"width": 1280, "height": 160})    # 桌面 WebView 后台过渡态极小视口高度（保持桌面宽度，不进入手机单主窗）
            self.page.wait_for_timeout(600)
            self.page.evaluate("() => window.dispatchEvent(new Event('resize'))")
            self.page.wait_for_timeout(300)
            self.page.set_viewport_size({"width": 1280, "height": 900})
            self.page.wait_for_timeout(900)
            self.page.evaluate("() => window.dispatchEvent(new Event('resize'))")
            self.page.wait_for_timeout(600)
            after_bg = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            self.require(after_bg == before_bg, f"background/resume changed the window size: {before_bg} -> {after_bg}")

            # 双指缩放（内容+窗口一起放大）后停止/再播，尺寸和 --win-scale
            # 不能退回上一次（那正是“改回默认”的观感）。
            self.page.evaluate("""() => {
              const w = document.querySelector('#play-float');
              const c = WinMgr.find(w);
              WinMgr.zoomWindow(w, c.rect, 1.32, 200, 400, c.scale);
            }""")
            self.page.wait_for_timeout(700)
            zoom_size = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            zoom_scale = self.page.evaluate("() => parseFloat(document.querySelector('#play-float').style.getPropertyValue('--win-scale'))")
            self.require(zoom_scale >= 1.15, f"zoom scale not applied: {zoom_scale}")
            self.page.evaluate("() => document.querySelector('#pf-stop').click()")
            self.page.wait_for_timeout(700)
            self.page.evaluate("(p) => PlayMgr.play(p, 0)", self.fx["ui_long"])
            self.page.wait_for_timeout(1100)
            after_zoom_play = self.page.evaluate("() => { const r = document.querySelector('#play-float').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")
            after_zoom_scale = self.page.evaluate("() => parseFloat(document.querySelector('#play-float').style.getPropertyValue('--win-scale'))")
            self.require(all(abs(a - b) <= 3 for a, b in zip(zoom_size, after_zoom_play)),
                         f"playback reset the zoomed size: {zoom_size} -> {after_zoom_play}")
            self.require(abs(after_zoom_scale - zoom_scale) <= 0.05,
                         f"playback reset the zoom scale: {zoom_scale} -> {after_zoom_scale}")
            return "10s idle: only spectrum data, no axes/grid; outside clicks keep dim; size survives reopen"
        self.check("play manager 10s idle dim and lock", idle_dim)

        def gain_panel():
            self.page.evaluate("() => App.openModule('audio')")
            self.page.locator("#audio-float").wait_for(state="visible", timeout=5000)
            self.require(self.page.locator("#af-vol").is_visible(), "audio gain slider not visible")
            self.page.locator("#af-vol").fill("0.35")
            self.page.locator("#af-vol").dispatch_event("input")
            self.page.wait_for_timeout(200)
            vol = self.page.evaluate("Player.getVolume()")
            self.require(abs(float(vol) - 0.35) < 0.02, f"Player volume: {vol}")
            self.require(self.page.locator("#af-vol-val").inner_text().strip() == "35%", "gain label mismatch")
            return "gain slider controls playback volume"
        self.check("audio output gain controls volume", gain_panel)

    def test_library_folder_wave_selection(self):
        # 曲库按文件夹浏览：先配成专用的 Lib Tree 目录树（Parent/Child），
        # 后续用例不依赖曲库配置，因此这里可以独立验证目录层级、波形 seek 与多选移动。
        self.page.evaluate("""async (dirs) => {
          await fetch('/api/library/config', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({dirs})
          });
          await fetch('/api/library/scan', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({force: true})
          });
        }""", [self.fx["ui_lib_tree"]])
        self.page.evaluate("(p) => App.browse(p)", self.fx["ui_lib_tree"])
        clean = False
        for _ in range(80):
            st = self.page.evaluate("() => fetch('/api/library/state').then(r => r.json())")
            if st.get("configured") and not st.get("scanning") and st.get("lastScan") and (st.get("count") or 0) >= 4:
                clean = True
                break
            self.page.wait_for_timeout(200)
        self.require(clean, f"library force scan did not finish: {st}")
        self.page.evaluate("() => App.openModule('library')")
        self.page.locator("#fw-library").wait_for(state="visible", timeout=5000)
        self.page.locator("#lib-setup").wait_for(state="hidden", timeout=6000)
        self.page.wait_for_function(
            "() => document.querySelectorAll('#lib-list .lib-row').length >= 4", timeout=8000)
        self.page.locator('#lib-browse [data-group="folder"]').click()
        self.page.wait_for_function(
            "() => document.querySelectorAll('#lib-list .lib-folder-row').length >= 1", timeout=8000)

        def folder_hierarchy():
            parent = self.page.locator(
                f'#lib-list .lib-folder-row[data-dir-path="{self.fx["ui_lib_parent"]}"]')
            parent.wait_for(state="visible", timeout=6000)
            root_crumb = self.page.locator("#lib-crumb .lib-crumb-seg").first.inner_text().strip()
            self.require(root_crumb == "Lib Tree", f"root crumb: {root_crumb!r}")
            parent.click()
            self.page.locator(
                f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_long"]}"]').wait_for(
                    state="visible", timeout=6000)
            child = self.page.locator(
                f'#lib-list .lib-folder-row[data-dir-path="{self.fx["ui_lib_child"]}"]')
            child.wait_for(state="visible", timeout=6000)
            self.require(self.page.locator("#lib-list .lib-row[data-path]").count() == 3,
                         "Parent should show its 3 direct tracks only (child tracks stay nested)")
            crumbs = [x.strip() for x in self.page.locator("#lib-crumb .lib-crumb-seg").all_inner_texts()]
            self.require(crumbs == ["Lib Tree", "Parent"], f"parent crumbs: {crumbs}")
            child.click()
            self.page.locator(
                f'#lib-list .lib-row[data-path="{self.fx["ui_lib_nested"]}"]').wait_for(
                    state="visible", timeout=6000)
            crumbs = [x.strip() for x in self.page.locator("#lib-crumb .lib-crumb-seg").all_inner_texts()]
            self.require(crumbs == ["Lib Tree", "Parent", "Child"], f"child crumbs: {crumbs}")
            self.require(self.page.locator('#lib-list .lib-row[data-path]').count() == 1,
                         "Child should show only its own nested track")
            # 上级目录行返回 Parent，面包屑根段再返回 Lib Tree
            self.page.locator("#lib-list .lib-up-row").click()
            self.page.locator(
                f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_long"]}"]').wait_for(
                    state="visible", timeout=6000)
            self.page.locator("#lib-crumb .lib-crumb-seg").first.click()
            parent.wait_for(state="visible", timeout=6000)
            self.require(self.page.locator(
                f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_long"]}"]').count() == 0,
                "root crumb did not leave Parent")
            parent.click()
            self.page.locator(
                f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_long"]}"]').wait_for(
                    state="visible", timeout=6000)
            return "Lib Tree > Parent > Child; up row + clickable breadcrumb navigate back"
        self.check("library folder browser follows directory hierarchy", folder_hierarchy, "library-folders")

        def scroll_memory_across_folder_playback():
            # 父目录先滚到中间；进入子目录播放一首，再用“上级目录”/返回回到父目录，
            # 必须恢复进入前的滚动位置，而不是回到顶部重新滑动。
            self.page.evaluate("""() => {
              const l = document.querySelector('#lib-list');
              l.style.flex = '0 0 140px';
              l.style.height = '140px';
              l.style.maxHeight = '140px';
              l.scrollTop = Math.min(Math.max(0, l.scrollHeight - l.clientHeight), 90);
            }""")
            self.page.wait_for_timeout(480)   # 等 scroll 事件落盘，也等 marquee/layout 稳定
            saved = self.page.evaluate("() => document.querySelector('#lib-list').scrollTop")
            self.require(saved > 8, f"Parent list did not become scrollable in test: {saved}")
            memo_key = 'lib:dir:' + self.fx["ui_lib_parent"]
            memo_before = self.page.evaluate("(k) => Memo.scrollTop(k)", memo_key)
            self.require(abs(memo_before - saved) <= 4,
                         f"scroll position not saved before leaving Parent: memo={memo_before} live={saved}")
            # 用 DOM click 避免 Playwright 自动滚动父列表，破坏入口位置采样
            self.page.evaluate("""(p) => {
              const r = document.querySelector('#lib-list .lib-folder-row[data-dir-path="' + p + '"]');
              if (r) r.click();
            }""", self.fx["ui_lib_child"])
            self.page.locator(
                f'#lib-list .lib-row[data-path="{self.fx["ui_lib_nested"]}"]').wait_for(
                    state="visible", timeout=6000)
            self.page.evaluate("""(p) => {
              const r = document.querySelector('#lib-list .lib-row[data-path="' + p + '"]');
              if (r) r.click();
            }""", self.fx["ui_lib_nested"])
            self.page.wait_for_function(
                """(p) => !!(Player.current && String(Player.current).replace(/^local:/, '')
                           === String(p).replace(/^local:/, ''))""",
                arg=self.fx["ui_lib_nested"], timeout=6000)
            # 点“上级目录”返回 Parent
            self.page.evaluate("() => { const r = document.querySelector('#lib-list .lib-up-row'); if (r) r.click(); }")
            self.page.locator(
                f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_long"]}"]').wait_for(
                    state="visible", timeout=6000)
            self.page.wait_for_timeout(260)   # 让 restoreScroll 双帧修正落定
            restored = self.page.evaluate("() => document.querySelector('#lib-list').scrollTop")
            memo_after = self.page.evaluate("(k) => Memo.scrollTop(k)", memo_key)
            self.require(abs(restored - saved) <= 4,
                         f"returning to Parent lost scroll position: saved={saved} restored={restored} memo={memo_after}")
            self.require(abs(memo_after - saved) <= 4,
                         f"scroll Memo overwritten during folder load: saved={saved} memo={memo_after}")
            # 清掉测试用矮列表，恢复 Parent 正常布局供后续用例使用
            self.page.evaluate("""() => {
              const l = document.querySelector('#lib-list');
              l.style.flex = ''; l.style.height = ''; l.style.maxHeight = '';
              l.scrollTop = 0;
              try { Player.pause(); } catch (_) {}
            }""")
            self.page.wait_for_timeout(120)
            return f"Parent scroll {saved}px saved and restored after Child playback + back"
        self.check("library remembers scroll position across folder playback and back",
                   scroll_memory_across_folder_playback, "library-scroll-memory")

        def long_metadata_and_marquee():
            # 回到 Lib Tree 根，进入 Long Meta：验证超长曲名/艺术家/专辑使用低频走马灯，
            # 且侧栏显示码率 + 格式而非年份。
            self.page.locator("#lib-crumb .lib-crumb-seg").first.click()
            long_dir = self.page.locator(
                f'#lib-list .lib-folder-row[data-dir-path="{self.fx["ui_lib_long_dir"]}"]')
            long_dir.wait_for(state="visible", timeout=6000)
            long_dir.click()
            row_sel = f'#lib-list .lib-row[data-path="{self.fx["ui_lib_long_meta"]}"]'
            self.page.locator(row_sel).wait_for(state="visible", timeout=6000)
            self.page.wait_for_timeout(180)
            row = self.page.locator(row_sel)
            side_txt = row.locator(".lib-row-side").inner_text().strip()
            self.require("2019" not in side_txt, f"long metadata row still shows year: {side_txt!r}")
            self.require("kbps" in side_txt.lower(), f"long metadata row missing bitrate: {side_txt!r}")
            self.require("FLAC" in side_txt.upper(), f"long metadata row missing format: {side_txt!r}")
            mq = self.page.evaluate("""(p) => {
              const row = document.querySelector('#lib-list .lib-row[data-path="' + p + '"]');
              if (!row) return null;
              const info = {};
              for (const k of ['title', 'artist', 'album']) {
                const el = row.querySelector('.lib-row-' + k);
                if (!el) { info[k] = null; continue; }
                const inner = el.querySelector(':scope > .cell-in');
                const cs = inner ? getComputedStyle(inner) : null;
                info[k] = {
                  mq: el.classList.contains('mq'),
                  shift: el.style.getPropertyValue('--mq-shift'),
                  dur: el.style.getPropertyValue('--mq-dur'),
                  anim: cs ? cs.animationName : '',
                  animDur: cs ? parseFloat(cs.animationDuration) : 0,
                  animDelay: cs ? parseFloat(cs.animationDelay) : 0,
                  white: getComputedStyle(el).whiteSpace,
                };
              }
              return info;
            }""", self.fx["ui_lib_long_meta"])
            self.require(bool(mq), "long metadata row missing")
            for field in ("title", "artist", "album"):
                info = mq.get(field) or {}
                self.require(info.get("mq") is True,
                             f"long {field} was not marked for marquee: {info}")
                self.require(info.get("anim") == "mqLibScroll",
                             f"long {field} marquee animation missing: {info}")
                self.require(float(info.get("animDur") or 0) >= 13.5,
                             f"long {field} marquee too fast (not low-frequency): {info}")
                self.require(float(info.get("animDelay") or 0) >= 1.0,
                             f"long {field} marquee starts without calm delay: {info}")
                self.require(str(info.get("shift") or "").strip().startswith("-"),
                             f"long {field} marquee shift missing: {info}")
            # 返回 Parent 给后面的波形/多选用例使用
            self.page.locator("#lib-crumb .lib-crumb-seg").first.click()
            parent = self.page.locator(
                f'#lib-list .lib-folder-row[data-dir-path="{self.fx["ui_lib_parent"]}"]')
            parent.wait_for(state="visible", timeout=6000)
            parent.click()
            self.page.locator(
                f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_long"]}"]').wait_for(
                    state="visible", timeout=6000)
            return "long title/artist/album use slow delayed marquee; side shows bitrate + format, no year"
        self.check("library long metadata marquee and bitrate/format side",
                   long_metadata_and_marquee, "library-marquee")

        def waveform_seek_and_replay():
            row_sel = f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_long"]}"]'
            row = self.page.locator(row_sel)
            row.wait_for(state="visible", timeout=5000)
            box = row.bounding_box()
            self.require(bool(box), "library row has no box")
            # 点非封面区域起播：按横向位置 seek 到约 60%
            self.page.mouse.click(box["x"] + box["width"] * 0.62, box["y"] + box["height"] / 2)
            self.page.wait_for_function(
                "(p) => Player.current === p", arg=self.fx["ui_lib_direct_long"], timeout=6000)
            self.page.wait_for_function(
                """() => {
                  const r = document.querySelector('#lib-list .lib-row.playing');
                  return !!(r && r.querySelector('.row-wave .rw-hi'));
                }""", timeout=8000)
            self.page.wait_for_function("() => Player.pct() > 30", timeout=4000)
            self.require(self.page.locator(row_sel + " .row-wave .rw-hi").count() == 1,
                         "playing library row missing waveform highlight layer")
            on_paths = self.page.evaluate(
                "() => [...document.querySelectorAll('#lib-list .lib-row.on')].map(r => r.dataset.path)")
            self.require(on_paths == [self.fx["ui_lib_direct_long"]],
                         f"playing row should be the only highlighted row: {on_paths}")
            clip = self.page.evaluate(
                "() => getComputedStyle(document.querySelector('#lib-list .lib-row.playing .row-wave .rw-hi')).clipPath")
            # 当前曲目点非封面 25% 位置：一键 seek 到对应位置
            box = row.bounding_box()
            self.page.mouse.click(box["x"] + box["width"] * 0.25, box["y"] + box["height"] / 2)
            self.page.wait_for_function("() => Math.abs(Player.pct() - 25) < 14", timeout=3000)
            # 点封面例外：从头开始播放
            row.locator(".lib-row-ico").click()
            self.page.wait_for_function("() => Player.pct() < 8", timeout=3000)
            self.require("inset" in clip, f"clip-path not applied: {clip}")
            # 点击切歌到另一首：点击后必须立刻只有新曲目高亮，不能新旧两首同时高亮
            row_one = self.page.locator(
                f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_one"]}"]')
            box1 = row_one.bounding_box()
            self.require(bool(box1), "second library row has no box")
            self.page.mouse.click(box1["x"] + box1["width"] * 0.42, box1["y"] + box1["height"] / 2)
            on_now = self.page.evaluate(
                "() => [...document.querySelectorAll('#lib-list .lib-row.on')].map(r => r.dataset.path)")
            self.require(on_now == [self.fx["ui_lib_direct_one"]],
                         f"switch left stale/dual highlight immediately after click: {on_now}")
            self.page.wait_for_function(
                """(p) => !!(Player.current && String(Player.current).replace(/^local:/, '')
                           === String(p).replace(/^local:/, ''))""",
                arg=self.fx["ui_lib_direct_one"], timeout=6000)
            self.page.wait_for_timeout(380)
            on_after = self.page.evaluate(
                "() => [...document.querySelectorAll('#lib-list .lib-row.on')].map(r => r.dataset.path)")
            self.require(on_after == [self.fx["ui_lib_direct_one"]],
                         f"switch settled with dual/stale highlight: {on_after}")
            self.require(self.page.locator('#lib-list .lib-row.playing').count() == 1,
                         "more than one library row marked playing after switch")
            return "playing row shows waveform; click seeks, cover replays from 0; switching highlights only current"
        self.check("library playing row waveform and seek/replay", waveform_seek_and_replay, "library-wave")

        def selection_and_move():
            self.page.evaluate("() => { try { Player.pause(); } catch (_) {} }")
            r1 = self.page.locator(f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_one"]}"]')
            r2 = self.page.locator(f'#lib-list .lib-row[data-path="{self.fx["ui_lib_direct_two"]}"]')
            r1.wait_for(state="visible", timeout=5000)
            # 长按进入多选
            r1.click(position={"x": 80, "y": 16}, delay=650)
            self.page.locator("#lib-sel-tools").wait_for(state="visible", timeout=3000)
            self.require("1" in self.page.locator("#lib-sel-info").inner_text(),
                         f"long press selection count: {self.page.locator('#lib-sel-info').inner_text()}")
            self.require("1 项" in self.page.locator("#mv-count").inner_text(),
                         f"MoveMgr did not receive library selection: {self.page.locator('#mv-count').inner_text()}")
            self.page.wait_for_timeout(650)   # 等长按后的 click 抑制窗口
            # 选择态点另一首 → 累加；再点一次 → 取消
            r2.click(position={"x": 80, "y": 16})
            self.page.wait_for_timeout(300)
            self.require("2" in self.page.locator("#lib-sel-info").inner_text() and
                         "2 项" in self.page.locator("#mv-count").inner_text(),
                         "click in sel-mode did not add second library track")
            r2.click(position={"x": 80, "y": 16})
            self.page.wait_for_timeout(300)
            self.require("1" in self.page.locator("#lib-sel-info").inner_text(),
                         "second click did not deselect library track")
            # 取消到 0 自动退出多选
            r1.click(position={"x": 80, "y": 16})
            self.page.wait_for_timeout(350)
            self.require(self.page.evaluate("() => document.querySelector('#lib-list').classList.contains('sel-mode')") is False,
                         "library stayed in sel-mode at 0 selected")
            self.require(not self.page.locator("#lib-sel-tools").is_visible(), "lib sel tools visible at 0")
            self.require("0 项" in self.page.locator("#mv-count").inner_text(),
                         f"MoveMgr count not cleared: {self.page.locator('#mv-count').inner_text()}")
            # 重新长按选中两首，联动目标目录移动
            r1.click(position={"x": 80, "y": 16}, delay=650)
            self.page.wait_for_timeout(650)
            r2.click(position={"x": 80, "y": 16})
            self.page.wait_for_timeout(350)
            self.require("2 项" in self.page.locator("#mv-count").inner_text(),
                         "library selection not reflected in MoveMgr before move")
            self.page.evaluate("() => App.openModule('tree')")
            self.page.locator("#fw-tree").wait_for(state="visible", timeout=4000)
            root_node = self.page.locator("#tree .tree-node").first
            root_node.wait_for(state="visible", timeout=5000)
            target_root = root_node.get_attribute("data-path")
            self.require(target_root != self.fx["ui_lib_parent"], "target root equals source parent")
            root_node.locator(".tree-row").first.click()
            self.page.wait_for_function("() => !document.querySelector('#mv-btn').disabled", timeout=3000)
            self.page.locator("#mv-btn").click()
            self.page.wait_for_function(
                "() => document.querySelector('#lib-sel-tools').classList.contains('hidden')",
                timeout=10000)
            self.page.wait_for_function(
                """([a, b]) => !document.querySelector('#lib-list .lib-row[data-path="' + a + '"]') &&
                                !document.querySelector('#lib-list .lib-row[data-path="' + b + '"]')""",
                arg=[self.fx["ui_lib_direct_one"], self.fx["ui_lib_direct_two"]], timeout=15000)
            names = self.page.evaluate("""async (p) => {
              const r = await fetch('/api/browse?path=' + encodeURIComponent(p)).then(x => x.json());
              return (r.files || []).map(f => f.name);
            }""", target_root)
            self.require("Direct One.flac" in names and "Direct Two.wav" in names,
                         f"moved library files missing in target: {names}")
            return "long-press multi-select, 0 exits sel-mode, MoveMgr moves library tracks to target"
        self.check("library multi-select and MoveMgr target move", selection_and_move, "library-move")

    def test_selection_and_delete(self):
        self.click_scene("builtin-organize")
        self.page.locator("#fw-browse").wait_for(state="visible", timeout=5000)

        def select_row():
            # 前一个用例可能在 Album B；直接回到 ui 根目录，再让真实点击
            # 目录行进入 Trash。避免把测试的随机当前路径当成产品回归。
            self.page.evaluate("(p) => App.browse(p)", self.fx["ui_root"])
            self.page.wait_for_timeout(500)
            self.open_dir(self.fx["ui_trash"])
            target = self.page.locator(f'#view1 .item.file[data-path="{self.fx["ui_delete_me"]}"]')
            target.wait_for(state="visible", timeout=5000)
            # The checkbox is intentionally invisible until selection mode.
            # A long press is the real touch gesture that enters that mode.
            target.click(position={"x": 4, "y": 15}, delay=650)
            self.page.locator("#sel-tools").wait_for(state="visible", timeout=3000)
            self.require("1" in self.page.locator("#sel-info").inner_text(), "selection count")
            self.shot("selection")
            return self.page.locator("#sel-info").inner_text()
        self.check("checkbox selects file and reveals tools", select_row, "selection")

        def sel_mode_toggle_only():
            # 长按进入选择态后：点文件夹/文件只切换选中，不进入目录、不播放；
            # 取消到 0 项自动退出选择态；工具栏按钮间距要留得够开。
            self.page.wait_for_timeout(850)   # 等长按后的 suppressClick 窗口过去
            gap_sel = self.page.evaluate("() => parseFloat(getComputedStyle(document.querySelector('#sel-tools')).gap)")
            gap_mv = self.page.evaluate("() => parseFloat(getComputedStyle(document.querySelector('.mv-bar')).gap)")
            self.require(gap_sel >= 9 and gap_mv >= 9, f"toolbar gaps too tight: sel={gap_sel} mv={gap_mv}")
            self.page.evaluate("(p) => App.browse(p)", self.fx["ui_root"])
            self.page.wait_for_timeout(600)
            self.raise_browse()
            a = self.page.locator(f'#view1 .item.dir[data-dir-path="{self.fx["ui_album_a"]}"]')
            b = self.page.locator(f'#view1 .item.dir[data-dir-path="{self.fx["ui_album_b"]}"]')
            b.wait_for(state="visible", timeout=6000)
            a.click(position={"x": 40, "y": 15}, delay=650)     # 长按文件夹 → 选择态 + 选中
            self.page.locator("#sel-tools").wait_for(state="visible", timeout=3000)
            self.page.wait_for_timeout(800)
            cur0 = self.page.evaluate("() => App.path")
            n0 = self.page.evaluate("() => App.selection().length")
            self.require(n0 == 1 and cur0 == self.fx["ui_root"], f"long-press folder selection failed: n={n0} path={cur0}")
            b.click(position={"x": 40, "y": 15})                 # 选择态点另一文件夹 → 多选，不进入
            self.page.wait_for_timeout(350)
            n1 = self.page.evaluate("() => App.selection().length")
            self.require(n1 == 2 and self.page.evaluate("() => App.path") == cur0,
                         f"click folder in sel-mode navigated or did not toggle: n={n1} path={self.page.evaluate('() => App.path')}")
            b.click(position={"x": 40, "y": 15})                 # 再点一次取消
            self.page.wait_for_timeout(300)
            n2 = self.page.evaluate("() => App.selection().length")
            self.require(n2 == 1, f"second click did not deselect: n={n2}")
            # 回到 Trash 长按文件，再点文件本身取消 → 退出选择态，不触发播放
            self.page.evaluate("(p) => App.browse(p)", self.fx["ui_trash"])
            self.page.wait_for_timeout(600)
            self.raise_browse()
            target = self.page.locator(f'#view1 .item.file[data-path="{self.fx["ui_delete_me"]}"]')
            target.wait_for(state="visible", timeout=5000)
            cur_before = self.page.evaluate("() => Player.current")
            target.click(position={"x": 4, "y": 15}, delay=650)
            self.page.wait_for_timeout(850)
            self.require(self.page.evaluate("() => App.selection().length") == 1, "file long-press did not select")
            target.click(position={"x": 80, "y": 15})             # 选择态点文件 → 只取消选中
            self.page.wait_for_timeout(350)
            self.require(self.page.evaluate("() => App.selection().length") == 0, "click file did not deselect")
            self.require(self.page.evaluate("() => Player.current") == cur_before, "click in sel-mode started playback")
            self.require(not self.page.locator("#sel-tools").is_visible(), "sel tools still visible at 0 selected")
            # 重新长按选中，供后续删除用例使用
            target.click(position={"x": 4, "y": 15}, delay=650)
            self.page.wait_for_timeout(850)
            self.require(self.page.evaluate("() => App.selection().length") == 1, "re-select failed")
            return "folder/file clicks toggle only; 0 items exits sel-mode; gaps ok"
        self.check("selection mode click toggles only (no open/play)", sel_mode_toggle_only, "selection")

        def delete():
            self.page.once("dialog", lambda d: d.accept())
            self.page.locator("#btn-del").click()
            self.page.wait_for_timeout(1200)
            path = Path(self.fx["ui_delete_me"][6:])
            self.require(not path.exists(), f"file still on disk: {path}")
            self.require(self.page.locator(f'#view1 .item.file[data-path="{self.fx["ui_delete_me"]}"]').count() == 0,
                        "deleted row still rendered")
            self.shot("deleted")
            return "disk and DOM removed"
        self.check("delete selected file with confirmation", delete, "deleted")

    def test_play_view_modes_and_immersion(self):
        self.click_scene("builtin-listen")
        self.page.locator("#fw-browse").wait_for(state="visible", timeout=5000)
        self.page.evaluate("(p) => App.browse(p)", self.fx["ui_album_a"])
        self.wait_file(self.fx["ui_long"]).locator('.name').click()
        self.page.wait_for_timeout(500)
        self.page.evaluate("() => App.openModule('play')")
        self.page.locator("#play-float").wait_for(state="visible", timeout=5000)

        def menu_items():
            self.page.locator("#pf-view").click()
            self.page.wait_for_timeout(200)
            self.require(self.page.locator("#pf-view-menu").is_visible(), "view menu not visible")
            labels = self.page.locator("#pf-view-menu .pf-view-item").all_inner_texts()
            for kw in ("简约纯标题", "波形图", "展开窗口组件", "全局浮窗"):
                self.require(any(kw in t for t in labels), f"menu missing {kw}: {labels}")
            return " | ".join(t.strip() for t in labels)
        self.check("play manager view menu lists 4 modes", menu_items)

        def bar_title():
            self.page.locator('#pf-view-menu [data-playview="bar-title"]').click()
            self.page.wait_for_timeout(400)
            self.require(not self.page.locator("#play-float").is_visible(), "window still visible in bar-title")
            self.require(self.page.locator("#player-bar").is_visible(), "bottom title bar not visible")
            self.require(self.page.evaluate("document.body.classList.contains('play-view-bar-title')"), "body class missing")
            self.require(self.page.locator("#player-bar .pb-wave").is_visible() is False, "wave visible in title mode")
            self.require(bool(self.page.locator("#pb-title").inner_text().strip()), "title empty")
            self.require(self.page.locator("#pb-view-mode").count() == 0, "old 纯标题 toggle button still present")
            self.require(self.page.locator("#player-bar #pb-cover").is_visible(), "bar cover hidden in title mode")
            visual = self.page.evaluate("""() => {
              const t = document.querySelector('#pb-toggle');
              const cs = getComputedStyle(t);
              const btn = t.getBoundingClientRect();
              const svg = t.querySelector('svg');
              const sb = svg ? svg.getBoundingClientRect() : null;
              return {bg: cs.backgroundColor, opacity: Number(cs.opacity),
                svg: sb ? {w: sb.width, h: sb.height,
                  cx: Math.abs((sb.left + sb.width / 2) - (btn.left + btn.width / 2)),
                  cy: Math.abs((sb.top + sb.height / 2) - (btn.top + btn.height / 2))} : null};
            }""")
            self.require(visual["bg"].startswith("rgba("), f"toggle not translucent: {visual}")
            self.require(visual["opacity"] < 0.95, f"toggle opacity not reduced: {visual}")
            exp = self.page.evaluate("""() => {
              const b = document.querySelector('#pb-expand').getBoundingClientRect();
              const s = document.querySelector('#pb-expand svg').getBoundingClientRect();
              return {w: s.width, h: s.height,
                cx: Math.abs((s.left + s.width / 2) - (b.left + b.width / 2)),
                cy: Math.abs((s.top + s.height / 2) - (b.top + b.height / 2))};
            }""")
            self.require(exp["w"] >= 18 and exp["h"] >= 18, f"expand icon too small: {exp}")
            self.require(exp["cx"] <= 1.5 and exp["cy"] <= 1.5, f"expand icon not centered: {exp}")
            return "title bar with cover, translucent toggle, centered large expand icon, no text toggle"
        self.check("view mode: bottom simple title bar", bar_title)

        def bar_wave():
            self.page.evaluate("() => App.setPlayViewMode('bar-wave')")
            self.page.wait_for_timeout(350)
            self.require(self.page.evaluate("document.body.classList.contains('play-view-bar-wave')"), "wave body class missing")
            self.require(self.page.locator("#player-bar .pb-wave").is_visible(), "wave not visible in wave mode")
            self.require(self.page.locator("#player-bar").is_visible(), "bar hidden in wave mode")
            self.require(self.page.locator("#player-bar #pb-cover").is_visible(), "bar cover hidden in wave mode")
            # 底部波形必须全局置顶：z-index 高于全部浮窗与模块坞，且底边命中元素属于播放条
            layering = self.page.evaluate("""() => {
              const bar = document.querySelector('#player-bar');
              const bz = Number(getComputedStyle(bar).zIndex) || 0;
              const others = [...document.querySelectorAll('.fw-win,.play-float,.audio-float,.meta-float,.spectrum-float,.log-float,#module-fab,#module-menu')]
                .map(el => Number(getComputedStyle(el).zIndex) || 0);
              const hit = document.elementFromPoint(window.innerWidth / 2, window.innerHeight - 20);
              return {bz, maxOther: Math.max(0, ...others), hitInBar: !!(hit && hit.closest('#player-bar'))};
            }""")
            self.require(layering["bz"] > layering["maxOther"], f"bar not topmost: {layering}")
            self.require(layering["hitInBar"], f"bar not hit at bottom edge: {layering}")
            return f"wave bar visible; z={layering['bz']} > {layering['maxOther']}"
        self.check("view mode: bottom waveform bar", bar_wave)

        def bar_wave_no_auto_window():
            self.raise_browse()
            self.wait_file(self.fx["ui_track1"]).locator('.name').click()
            self.page.wait_for_timeout(800)
            self.require(self.page.evaluate("Player.current") == self.fx["ui_track1"], "song click did not start playback")
            self.require(not self.page.locator("#play-float").is_visible(), "play window auto-opened in bar-wave mode")
            self.require(self.page.evaluate("document.body.classList.contains('play-view-bar-wave')"), "bar-wave mode lost")
            self.require(self.page.locator("#player-bar").is_visible(), "bar hidden after song click")
            return "song click keeps window closed in bar-wave"
        self.check("bottom wave: song click does not auto-open window", bar_wave_no_auto_window)

        def bar_swipe_track_change():
            def drag_x(selector, dx, expected):
                box = self.page.locator(selector).bounding_box()
                self.require(bool(box), f"missing drag target {selector}")
                x = box["x"] + min(box["width"] / 2, 60)
                y = box["y"] + box["height"] / 2
                self.page.mouse.move(x, y)
                self.page.mouse.down()
                self.page.mouse.move(x + dx * 0.55, y, steps=5)
                self.page.wait_for_timeout(60)
                # 拖动中：当前内容跟手位移，目标曲目预览层已显示预计算结果
                mid = self.page.evaluate("""() => {
                  const m = document.querySelector('#pb-main'), k = document.querySelector('#pb-swipe-peek');
                  const mb = m.getBoundingClientRect();
                  return {transform: getComputedStyle(m).transform, opacity: Number(getComputedStyle(k).opacity),
                    text: k.textContent, mainLeft: mb.left};
                }""")
                self.require(mid["transform"] not in ("none", ""), f"drag did not move content: {mid}")
                self.require(mid["opacity"] > 0.08, f"swipe preview not shown during drag: {mid}")
                self.require(expected in mid["text"], f"preview missing target name: expected={expected} got={mid['text']}")
                self.page.mouse.move(x + dx, y, steps=5)
                self.page.wait_for_timeout(60)
                self.page.mouse.up()
                self.page.wait_for_timeout(950)
            # 非波形区域左滑 → 下一首；先取预计算结果，松手后必须与预览一致
            exp_next = self.page.evaluate("() => App.swipeTarget(1) && App.swipeTarget(1).path")
            self.require(exp_next == self.fx["ui_track2"], f"precomputed next target: {exp_next}")
            drag_x("#pb-title", -130, "Track Two")
            after_next = self.page.evaluate("Player.current")
            self.require(after_next == exp_next, f"left swipe did not go precomputed next: {after_next}")
            # 非波形区域右滑 → 上一首
            exp_prev = self.page.evaluate("() => App.swipeTarget(-1) && App.swipeTarget(-1).path")
            self.require(exp_prev == self.fx["ui_track1"], f"precomputed prev target: {exp_prev}")
            drag_x("#pb-title", 130, "Track One")
            after_prev = self.page.evaluate("Player.current")
            self.require(after_prev == exp_prev, f"right swipe did not go precomputed prev: {after_prev}")
            self.require(not self.page.locator("#play-float").is_visible(), "swipe opened play window")
            return "drag-follow preview + left->next, right->prev use precomputed targets"
        self.check("bottom bar: drag non-wave area to switch tracks", bar_swipe_track_change)

        def expand_window():
            self.page.locator("#pb-expand").click()
            self.page.wait_for_timeout(450)
            self.require(self.page.locator("#play-float").is_visible(), "window not restored from bottom bar")
            self.require(self.page.locator("#player-bar").is_visible() is False, "bar still visible after expand")
            self.require(self.page.evaluate("App.playViewMode()") == "window", "view mode not persisted as window")
            self.page.evaluate("() => App.openModule('play')")   # 重开，刷新 10 秒倒计时起点
            # 前面的滑动切歌用例把当前曲切到了 1~2 秒的短曲，这里切回 16 秒长曲，
            # 保证后续 10 秒无操作沉浸态测试期间音乐仍在播放。
            self.page.evaluate("(p) => PlayMgr.play(p, 0, {quiet: true})", self.fx["ui_long"])
            self.page.wait_for_timeout(500)
            return "expanded to window component"
        self.check("view mode: expand window component", expand_window)

        def immersive_survives_track_change():
            self.page.wait_for_timeout(10600)
            self.require(self.page.evaluate("document.querySelector('#play-float').classList.contains('pf-idle-dim')"),
                         "play manager did not enter full-cover immersive state")
            # 切歌（切到同目录另一首）后沉浸态必须保持：不能因为切歌/短暂暂停打断
            self.page.evaluate("(p) => PlayMgr.play(p)", self.fx["ui_track2"])
            self.page.wait_for_timeout(1200)
            still = self.page.evaluate("document.querySelector('#play-float').classList.contains('pf-idle-dim')")
            self.require(still, "track change exited full-cover immersive state")
            # 只有用户在播放管理页内点击/滑动才退出
            self.page.evaluate("""() => {
              const w = document.querySelector('#play-float');
              w.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, cancelable: true}));
            }""")
            self.page.wait_for_timeout(300)
            self.require(not self.page.evaluate("document.querySelector('#play-float').classList.contains('pf-idle-dim')"),
                         "user pointerdown in play manager did not exit immersive state")
            return "immersive kept across track change; exits on page interaction"
        self.check("full-cover immersive not interrupted by track change", immersive_survives_track_change)

    def test_convert_task(self):
        self.click_scene("builtin-convert")
        self.page.locator("#fw-browse").wait_for(state="visible", timeout=5000)

        def setup():
            # 新页面会继承上一次浏览路径；先直接回根，再进入输入目录。
            self.page.evaluate("(p) => App.browse(p)", self.fx["ui_root"])
            self.page.wait_for_timeout(450)
            self.open_dir(self.fx["ui_convert_in"])
            # Browsing raises the file browser, which can fully cover the task
            # window in the built-in convert scene.  Raise the task window
            # before touching its controls, just like using the module dock.
            self.page.evaluate("App.openModule('task')")
            self.page.wait_for_timeout(250)
            self.page.locator("#fw-task").wait_for(state="visible", timeout=4000)
            self.require(self.page.locator("#ui-convert").is_visible(), "convert panel hidden")
            self.page.select_option("#fmt-select", "FLAC-16-44")
            self.page.fill("#output-dir", self.fx["ui_out"])
            self.page.locator("#delete-source").uncheck()
            return self.page.locator("#fmt-select").input_value()
        self.check("convert task setup", setup)

        out = Path(self.fx["ui_out"][6:]) / "Track To Convert.flac"

        def confirm_gate():
            # 每次点“开始执行”都必须先弹全局置顶确认；取消不能启动任务。
            self.page.locator("#start-btn").click()
            self.page.locator("#batch-confirm").wait_for(state="visible", timeout=3000)
            info = self.page.evaluate("""() => {
              const b = document.querySelector('#batch-confirm');
              const cs = getComputedStyle(b);
              const txt = document.querySelector('#batch-confirm-body').textContent;
              const others = [...document.querySelectorAll('.fw-win,.play-float,.audio-float,.meta-float,.spectrum-float,.log-float,#module-fab,#module-menu,#player-bar')]
                .map(el => Number(getComputedStyle(el).zIndex) || 0);
              return {z: Number(cs.zIndex) || 0, maxOther: Math.max(0, ...others), text: txt};
            }""")
            self.require(info["z"] > info["maxOther"], f"confirm not topmost: {info}")
            for kw in ("转换格式", "FLAC", "输出目录", "整个当前目录"):
                self.require(kw in info["text"], f"confirm missing {kw}: {info['text']}")
            self.page.locator("#batch-confirm-cancel").click()
            self.page.wait_for_timeout(350)
            self.require(not self.page.locator("#batch-confirm").is_visible(), "cancel did not close confirm")
            self.require(not out.exists(), "task ran despite cancelling confirm")
            self.require("完成" not in self.page.locator("#progress-status").inner_text(),
                         "cancelled task changed progress status")
            return f"z={info['z']} > {info['maxOther']}, cancel leaves task idle"
        self.check("batch confirm dialog is topmost and cancel does not run", confirm_gate)

        def start():
            self.page.locator("#start-btn").click()
            self.page.locator("#batch-confirm").wait_for(state="visible", timeout=3000)
            self.page.locator("#batch-confirm-ok").click()
            # Wait for the actual SSE-driven finish, not a fixed sleep.
            self.page.wait_for_function(
                "(() => { const t = document.querySelector('#progress-status'); "
                "return t && (t.textContent.includes('完成') || t.textContent.includes('出错')); })()",
                timeout=30000,
            )
            status = self.page.locator("#progress-status").inner_text()
            self.require("完成" in status, f"task did not finish: {status}")
            self.require(out.is_file(), f"converted file missing: {out}")
            self.require(self.page.locator("#task-status").inner_text().strip() in ("✔", "✓"), "task-status not success")
            self.shot("convert-result")
            return out.name
        self.check("convert task via UI completes after confirm", start, "convert-result")

    def test_audio_panel(self):
        def open_panel():
            self.page.locator("#module-fab").click()
            self.page.locator("#module-menu").wait_for(state="visible", timeout=3000)
            self.page.locator('#module-menu [data-mod="audio"]').click()
            self.page.locator("#audio-float").wait_for(state="visible", timeout=5000)
            self.page.wait_for_timeout(600)
            body = self.page.locator("#af-body").inner_text()
            self.require("网页" in body or "原生" in body or "不可用" in body, f"audio panel body: {body[:200]}")
            self.require(self.page.locator("#af-focus-on").count() == 1, "audio focus switch missing")
            self.require(self.page.locator("#af-focus-on").is_checked() is False,
                         "audio focus should default off")
            self.require("音频焦点" in body, f"audio focus section missing: {body[:300]}")
            return "panel shows web/native limitation + focus switch"
        self.check("audio panel opens on cloud", open_panel, "audio-panel")

    def test_scene_save(self):
        self.click_scene("builtin-convert")
        self.page.locator("#scene-add").click()
        self.page.locator("#scene-save-overlay").wait_for(state="visible", timeout=4000)

        def save():
            self.page.once("dialog", lambda d: d.accept("Cloud Regression Scene"))
            self.page.locator(".ss-new").click()
            self.page.wait_for_timeout(500)
            # createScene() intentionally caps names at 20 chars.
            self.require(
                self.page.locator("#scene-tabs .scene-chip", has_text="Cloud Regression Sce").count() == 1,
                "saved scene chip missing",
            )
            # 不再有单独的「覆盖」按钮，但点已有场景行必须能用当前布局更新它。
            sid = self.page.evaluate("() => JSON.parse(localStorage.getItem('ac3_scenes') || '[]')[0].id")
            # 临时改窗口几何让场景快照拿到新尺寸；更新完立刻还原，避免后续
            # 用例的按钮被这个临时尺寸挡住。
            orig = self.page.evaluate("() => JSON.parse(localStorage.getItem('ac3_geo_fw-browse') || 'null')")
            self.page.evaluate("() => WinMgr.find(document.querySelector('#fw-browse')).place({x:42,y:96,w:488,h:360}, true)")
            self.page.wait_for_timeout(250)
            self.page.locator("#scene-add").click()
            self.page.locator("#scene-save-overlay").wait_for(state="visible", timeout=4000)
            self.require(self.page.locator(".ss-overwrite").count() == 0, "overwrite button came back")
            self.page.once("dialog", lambda d: d.accept())
            self.page.locator(f'.ss-row[data-id="{sid}"]').click()
            self.page.wait_for_timeout(400)
            self.require(self.page.locator("#scene-save-overlay").is_hidden(),
                         "scene update did not close the save sheet")
            updated = self.page.evaluate("(id) => JSON.parse(localStorage.getItem('ac3_scenes') || '[]').find(x => x.id === id)", sid)
            self.page.evaluate("(g) => { if (g) WinMgr.find(document.querySelector('#fw-browse')).place(g, true); }", orig)
            self.require(updated and updated.get("geo", {}).get("fw-browse", {}).get("w") == 488,
                         f"scene row click did not update geometry: {updated}")
            self.require(updated.get("updatedAt", 0) > 0, "scene update did not stamp updatedAt")
            return "scene persisted + row click updates geometry"
        self.check("save current layout and update via scene row", save, "scene-save")

    def test_scene_keeps_play_geometry(self):
        def run():
            self.click_scene("builtin-listen")
            self.page.wait_for_timeout(500)
            orig = self.page.evaluate("() => localStorage.getItem('ac3_geo_play-float')")
            self.page.evaluate("""() => {
              WinMgr.find(document.querySelector('#play-float')).place({x: 24, y: 96, w: 300, h: 480}, true);
            }""")
            self.page.wait_for_timeout(300)
            self.page.evaluate("() => { App.playPanel().close(); App.closeAllModules(); }")
            self.page.wait_for_timeout(300)
            self.click_scene("builtin-listen")
            self.page.wait_for_timeout(700)
            g = self.page.evaluate("""() => {
              const r = document.querySelector('#play-float').getBoundingClientRect();
              return {w: r.width, h: r.height};
            }""")
            self.page.evaluate("(g) => { if (g) localStorage.setItem('ac3_geo_play-float', g); else localStorage.removeItem('ac3_geo_play-float'); }", orig)
            self.require(abs(g["w"] - 300) <= 6 and abs(g["h"] - 480) <= 6,
                         f"scene shortcut reset play window geometry: {g}")
            return f"play window kept {g['w']:.0f}x{g['h']:.0f} across scene shortcut"
        self.check("scene shortcut keeps saved play window size", run, "scene-play-geo")

    def test_play_size_survives_reflow(self):
        def run():
            self.click_scene("builtin-listen")
            self.page.wait_for_timeout(500)
            self.page.evaluate("""() => {
              WinMgr.find(document.querySelector('#play-float')).place({x: 24, y: 96, w: 300, h: 480}, true);
            }""")
            self.page.wait_for_timeout(250)
            # 模拟一次普通操作带来的全局重排；以前 apply() 会重新读旧存档，
            # 把刚拖好的窗口弹回默认尺寸。
            self.page.evaluate("() => { WinMgr.reclampAll(); }")
            self.page.wait_for_timeout(250)
            g = self.page.evaluate("""() => {
              const r = document.querySelector('#play-float').getBoundingClientRect();
              return {w: r.width, h: r.height};
            }""")
            self.page.evaluate("() => { App.playPanel().close(); App.closeAllModules(); }")
            self.require(abs(g["w"] - 300) <= 6 and abs(g["h"] - 480) <= 6,
                         f"reflow reset play window geometry: {g}")
            return f"play window kept {g['w']:.0f}x{g['h']:.0f} across reflow"
        self.check("reflow keeps current play window size", run, "reflow-play-geo")

    def test_defaults_import(self):
        def run():
            bundle = {
                "schema": "audio-cpm-ui-defaults",
                "schemaVersion": 1,
                "exportedAt": "2026-11-21T00:00:00.000Z",
                "defaultScenes": [{
                    "id": "builtin-convert",
                    "name": "文件转码",
                    "desc": "文件选择 · 批处理 · 日志",
                    "modules": ["browse", "task", "log"],
                    "geo": {"fw-browse": {"x": 4, "y": 70, "w": 420, "h": 300, "scale": 1}},
                    "uiScale": 1,
                    "canvas": {"x": 12, "y": -8},
                }],
                "prefs": {"ac2_autoplay": True},
            }
            # 模拟刚安装：没有场景覆盖、没有偏好、没有注入标记。
            self.page.evaluate("""() => {
              localStorage.removeItem('ac3_scene_overrides');
              localStorage.removeItem('ac2_autoplay');
              localStorage.removeItem('ac3_defaults_applied');
            }""")
            changed = self.page.evaluate("""async (b) => {
              const realFetch = window.fetch;
              window.fetch = (url, opts) => String(url).includes('/defaults.json')
                ? Promise.resolve(new Response(JSON.stringify(b), {
                    status: 200, headers: {'Content-Type': 'application/json'}
                  }))
                : realFetch(url, opts);
try { return await Defaults.apply(true); } finally { window.fetch = realFetch; }
            }""", bundle)
            self.require(changed >= 2, f"defaults changed {changed}")
            ov = self.page.evaluate("() => JSON.parse(localStorage.getItem('ac3_scene_overrides') || '{}')")
            self.require("builtin-convert" in ov, "default scene not injected")
            self.require(ov["builtin-convert"]["geo"]["fw-browse"]["w"] == 420, "default scene geo lost")
            self.require(self.page.evaluate("() => localStorage.getItem('ac2_autoplay')") == "true",
                         "default pref not injected")
            again = self.page.evaluate("""async (b) => {
              const realFetch = window.fetch;
              window.fetch = (url, opts) => String(url).includes('/defaults.json')
                ? Promise.resolve(new Response(JSON.stringify(b), {
                    status: 200, headers: {'Content-Type': 'application/json'}
                  }))
                : realFetch(url, opts);
try { return await Defaults.apply(true); } finally { window.fetch = realFetch; }
            }""", bundle)
            self.require(again == 0, f"defaults applied twice: {again}")
            return "scene geo + pref injected once"
        self.check("UI defaults import is one-shot and non-destructive", run)

    def test_real_defaults_and_orientation(self):
        """真实仓库 defaults.json + 390x844 竖屏 -> 844x390 横屏。

        不截屏：只用 DOM 矩形判断模块是否都在视口内、是否互相重叠，
        以及默认网格/列宽/场景覆盖是否真的来自 defaults.json。
        """
        ctx = self.browser.new_context(
            locale="zh-CN", viewport={"width": 390, "height": 844}, device_scale_factor=1
        )
        self.context = ctx
        self.page = ctx.new_page()
        self.page.set_default_timeout(9000)
        page = self.page

        def boot():
            page.goto(self.base + "/", wait_until="load", timeout=20000)
            page.evaluate("localStorage.clear()")
            page.reload(wait_until="load", timeout=20000)
            page.wait_for_function(
                "typeof App !== 'undefined' && document.querySelectorAll('#scene-tabs .scene-chip').length > 0",
                timeout=15000,
            )
            page.wait_for_timeout(900)
            return "loaded real defaults"
        self.check("real defaults bundle loads", boot)

        def defaults():
            marker = page.evaluate("() => localStorage.getItem('ac3_defaults_applied')")
            self.require(bool(marker), "defaults marker missing")
            ov = page.evaluate("() => JSON.parse(localStorage.getItem('ac3_scene_overrides') || '{}')")
            self.require(len([k for k in ov if k.startswith('builtin-')]) == 3,
                         f"builtin overrides: {list(ov)}")
            self.require(any(k.get('viewport') for k in ov.values()), "scene viewport not recorded")
            self.require(page.evaluate("() => JSON.parse(localStorage.getItem('ac2_view_mode') || 'null')") == "grid",
                         "default view mode not grid")
            cols = page.evaluate("() => JSON.parse(localStorage.getItem('ac2_columns') || '{}')")
            self.require(cols.get("widths", {}).get("name") == 167, f"column widths: {cols}")
            return "3 scenes + grid + name=167"
        self.check("real defaults populate scenes and prefs", defaults)

        WIN_MAP_JS = "{'browse':'fw-browse','task':'fw-task','tree':'fw-tree','library':'fw-library','pref':'fw-pref','space':'fw-space','analysis':'pref-analysis','play':'play-float','audio':'audio-float','meta':'meta-float','log':'log-float'}"

        def geometry_ok(label, expect_phone=None):
            st = page.evaluate(
                """(winMapStr) => {
                const WM = eval('(' + winMapStr + ')');
                const phoneSingle = document.body.classList.contains('phone-single');
                const wtOn = document.body.classList.contains('wt-dock-on');
                const isVis = el => { if (!el || el.classList.contains('hidden')) return false; const cs = getComputedStyle(el); if (cs.display === 'none' || cs.visibility === 'hidden') return false; const r = el.getBoundingClientRect(); return r.width > 20 && r.height > 20; };
                const ids = {};
                Object.keys(WM).forEach(m => { const el = document.getElementById(WM[m]); if (isVis(el)) ids[m] = WM[m]; });
                const openKeys = App.openModules ? App.openModules() : Object.keys(ids);
                const openVis = openKeys.filter(m => ids[m]);
                const rs = openVis.map(m => ({m, r: document.getElementById(ids[m]).getBoundingClientRect()}));
                let topSafe = 0;
                const bar = document.getElementById('modbar') || document.getElementById('scene-bar') || document.getElementById('app-hdr');
                if (bar && getComputedStyle(bar).display !== 'none') topSafe = Math.round(bar.getBoundingClientRect().bottom);
                let bottomSafe = window.innerHeight;
                const pb = document.getElementById('player-bar');
                if (isVis(pb)) { const t = Math.round(pb.getBoundingClientRect().top); if (t > topSafe + 40) bottomSafe = Math.min(bottomSafe, t); }
                const dock = document.getElementById('phone-module-dock');
                if (wtOn && isVis(dock)) { const dt = Math.round(dock.getBoundingClientRect().top); if (dt > topSafe + 40) bottomSafe = Math.min(bottomSafe, dt); }
                const outside = [];
                for (const x of rs) {
                  if (x.r.left < -2 || x.r.right > window.innerWidth + 2 || x.r.top < topSafe - 3 || x.r.bottom > bottomSafe + 3) {
                    outside.push({m: x.m, l: Math.round(x.r.left), r: Math.round(x.r.right), t: Math.round(x.r.top), b: Math.round(x.r.bottom), topSafe, bottomSafe, w: window.innerWidth, h: window.innerHeight});
                  }
                }
                const overlaps = [];
                for (let i = 0; i < rs.length; i++) for (let j = i + 1; j < rs.length; j++) {
                  const a = rs[i].r, b = rs[j].r;
                  const iw = Math.min(a.right, b.right) - Math.max(a.left, b.left);
                  const ih = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
                  if (iw > 6 && ih > 6) overlaps.push(rs[i].m + '/' + rs[j].m);
                }
                const dockVis = isVis(document.getElementById('phone-module-dock'));
                const chipCount = document.querySelectorAll('#pd-chips .wt-chip').length;
                return {phoneSingle, wtOn, count: rs.length, mods: rs.map(x => x.m), outside, overlaps, topSafe, bottomSafe, dockVis, chipCount, vw: window.innerWidth, vh: window.innerHeight};
            }""",
                WIN_MAP_JS,
            )
            if expect_phone is True:
                self.require(st["wtOn"] is True and st["phoneSingle"] is False and st["dockVis"] is True,
                             f"{label}: phone viewport must use WinTiles wt-dock-on with dock (never phone-single): {st}")
                self.require(st["count"] >= 1 and not st["outside"] and not st["overlaps"],
                             f"{label}: phone open windows must be inside safe viewport and non-overlapping: {st}")
            elif expect_phone is False:
                self.require(st["phoneSingle"] is False, f"{label}: landscape should keep multi-window workbench: {st}")
                self.require(st["count"] >= 2 and not st["overlaps"] and not st["outside"],
                             f"{label}: landscape multi-window overlap/geometry failure: {st}")
            return st

        def focus_existing_via_chip():
            chips = page.locator("#pd-chips .wt-chip[data-phone-mod] .wt-chip-focus")
            n = chips.count()
            if n == 0:
                return None
            picked = chips.nth(n - 1).evaluate("el => el.getAttribute('data-wt-focus')")
            chips.nth(n - 1).click()
            page.wait_for_timeout(320)
            # 点「多窗总览」回到全部窗口平铺视图
            if page.locator("#wt-mode").inner_text() == "多窗总览":
                page.locator("#wt-mode").click()
                page.wait_for_timeout(320)
            return picked

        def portrait():
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(450)
            # 选「文件转码」(browse+task+log 多模块)验证场景全部有效模块同时同屏，不再只留第一个
            chip = page.locator('#scene-tabs .scene-chip[data-scene="builtin-convert"]').first
            if chip.count() == 0:
                chip = page.locator('#scene-tabs .scene-chip:not([data-scene="builtin-play"])').first
            if chip.count() > 0 and chip.is_visible():
                chip.click()
            else:
                sh = page.locator('.sh-card[data-id="builtin-convert"]').first
                if sh.count() and sh.is_visible():
                    sh.click()
            page.wait_for_timeout(650)
            st1 = geometry_ok("portrait multi-module scene", expect_phone=True)
            self.require(st1["count"] >= 2 and st1["chipCount"] == st1["count"],
                         f"portrait scene must open multiple modules simultaneously with matching chips: {st1}")
            # 从底部 ＋ 再打开一个尚未打开的模块，验证窗口按数量增多而不是替换旧窗口
            opened_more = False
            if page.locator("#module-menu").evaluate("el => el.classList.contains('hidden')"):
                page.locator("#wt-add").click()
            page.wait_for_timeout(150)
            for mod in ("library", "pref", "space", "meta"):
                if mod not in st1["mods"]:
                    page.locator(f'#module-menu [data-mod="{mod}"]').click()
                    page.wait_for_timeout(450)
                    opened_more = True
                    break
            if not opened_more and not page.locator("#module-menu").evaluate("el => el.classList.contains('hidden')"):
                page.keyboard.press("Escape")
            st2 = geometry_ok("portrait after adding window", expect_phone=True)
            if opened_more:
                self.require(st2["count"] == st1["count"] + 1 and st2["chipCount"] == st2["count"],
                             f"opening extra module must add a window (multi-window workbench), not replace: before={st1['count']} after={st2['count']}")
            focus_existing_via_chip()
            st3 = geometry_ok("portrait after chip focus/overview roundtrip", expect_phone=True)
            return f"phone WinTiles multi-window OK: scene {st1['count']} -> open more {st2['count']}, chips match"

        def landscape():
            page.set_viewport_size({"width": 844, "height": 390})
            page.wait_for_timeout(350)
            chip = page.locator('#scene-tabs .scene-chip:not([data-scene="builtin-play"])').first
            chip.click()
            page.wait_for_timeout(300)
            st = geometry_ok("landscape", expect_phone=False)
            return f"landscape 844x390 keeps {st['count']} non-overlapping windows in safe viewport"



        def no_play_or_overwrite():
            self.require(page.locator("#view1 .play-btn").count() == 0, "list play button still present")
            page.locator("#scene-add").click()
            page.locator("#scene-save-overlay").wait_for(state="visible", timeout=4000)
            self.require(page.locator(".ss-overwrite").count() == 0, "overwrite button still present")
            text = page.locator("#scene-save-overlay").inner_text()
            self.require("覆盖" not in text, f"overwrite wording still present: {text[:120]}")
            page.locator("#ss-cancel").click()
            return "play button + overwrite button removed"
        self.check("file list play button and save-scene overwrite removed", no_play_or_overwrite)

    def test_phone_091_regressions(self):
        """0.9.1 七项真机回归：状态栏安全区、WinTiles 多窗同屏、底坞芯片联动、
        播放封面方形/底部波形不冲突、喜好分析封面、AIFF 波形。"""
        import httpx
        ctx = self.browser.new_context(
            locale="zh-CN", viewport={"width": 390, "height": 844}, device_scale_factor=1, has_touch=True
        )
        page = ctx.new_page()
        page.set_default_timeout(8000)
        page.on("console", self._on_console)
        page.on("pageerror", self._on_pageerror)
        fx = self.fx

        def ck(name, fn):
            try:
                d = fn() or ""
                self.ok(name, str(d)[:300])
            except Exception as exc:
                tb = traceback.extract_tb(exc.__traceback__)
                our = [f.lineno for f in tb if f.filename.endswith("ui_regression.py")]
                loc = ":" + str(our[-1]) if our else ""
                self.fail(name, f"{type(exc).__name__}{loc}: {str(exc)[:1400]}")

        def geom():
            return page.evaluate("""() => {
              const WM = {'browse':'fw-browse','task':'fw-task','tree':'fw-tree','library':'fw-library','pref':'fw-pref','space':'fw-space','analysis':'pref-analysis','play':'play-float','audio':'audio-float','meta':'meta-float','log':'log-float'};
              const vis = el => { if (!el || el.classList.contains('hidden')) return false; const cs = getComputedStyle(el); if (cs.display==='none'||cs.visibility==='hidden') return false; const r = el.getBoundingClientRect(); return r.width>5 && r.height>5; };
              const open = [];
              for (const m of ['browse','task','tree','library','pref','space','analysis','play','audio','meta','log']) {
                const el = document.getElementById(WM[m]); if (!vis(el)) continue; const r = el.getBoundingClientRect();
                open.push({m, x:Math.round(r.left), y:Math.round(r.top), w:Math.round(r.width), h:Math.round(r.height), r:Math.round(r.right), b:Math.round(r.bottom)});
              }
              const chips = [...document.querySelectorAll('#pd-chips .wt-chip')].map(c => ({m:c.getAttribute('data-phone-mod'), mc:c.style.getPropertyValue('--mc')}));
              const dock = document.getElementById('phone-module-dock').getBoundingClientRect();
              const pb = document.getElementById('player-bar');
              const pbVis = vis(pb);
              const pbr = pb.getBoundingClientRect();
              return {open, chips, sbTop:Math.round(document.getElementById('scene-bar').getBoundingClientRect().top),
                      sbBottom:Math.round(document.getElementById('scene-bar').getBoundingClientRect().bottom),
                      dockTop:Math.round(dock.top), dockBottom:Math.round(dock.bottom),
                      pbVis, pbTop:Math.round(pbr.top), wtOn:document.body.classList.contains('wt-dock-on'), mode:WinTiles.mode(), vw:innerWidth, vh:innerHeight};
            }""")

        def assert_safe(g, allow_overlap=False):
            top_lim = g['sbBottom']
            bot_lim = min(g['dockTop'] if g['wtOn'] else g['vh'], g['pbTop'] if g['pbVis'] else g['vh'])
            assert g['sbTop'] >= 31, f"scene-bar under fake statusbar: {g}"
            for w in g['open']:
                assert w['x'] >= -2 and w['r'] <= g['vw'] + 2, f"{w['m']} out of horizontal viewport: {w}"
                assert w['y'] >= top_lim - 3 and w['b'] <= bot_lim + 4, f"{w['m']} out of safe vertical bounds: {w} top={top_lim} bot={bot_lim}"
            if not allow_overlap:
                for i in range(len(g['open'])):
                    for j in range(i + 1, len(g['open'])):
                        a, b = g['open'][i], g['open'][j]
                        iw = min(a['r'], b['r']) - max(a['x'], b['x'])
                        ih = min(a['b'], b['b']) - max(a['y'], b['y'])
                        assert not (iw > 3 and ih > 3), f"overlap {a['m']}/{b['m']}: {g['open']}"
            assert sorted(c['m'] for c in g['chips']) == sorted(w['m'] for w in g['open']), f"chips != open windows: {g}"
            assert len(set(c['mc'] for c in g['chips'])) == len(g['chips']), f"chip colors duplicated: {g['chips']}"

        def close_all_real():
            for _ in range(15):
                if page.locator('#pd-chips .wt-chip .wt-chip-x').count() == 0:
                    break
                page.locator('#pd-chips .wt-chip .wt-chip-x').first.click()
                page.wait_for_timeout(90)

        def open_via_menu(mod):
            if page.locator('#module-menu').evaluate("el => el.classList.contains('hidden')"):
                page.locator('#wt-add').click()
                page.wait_for_timeout(120)
            page.locator(f'#module-menu [data-mod="{mod}"]').click()
            page.wait_for_timeout(380)

        try:
            page.goto(self.base + '/?defaults=0', wait_until='load', timeout=20000)
            page.evaluate("localStorage.clear(); localStorage.setItem('ac3_defaults_applied','1'); localStorage.setItem('ac2_win_tile_mode', JSON.stringify('auto'));")
            page.goto(self.base + '/?defaults=0', wait_until='load', timeout=20000)
            page.wait_for_function("typeof App !== 'undefined' && document.querySelectorAll('#scene-tabs .scene-chip').length > 0", timeout=15000)
            page.wait_for_timeout(1000)
            page.evaluate("""() => {
              let sb = document.getElementById('fake-android-statusbar');
              if (!sb) {
                sb = document.createElement('div');
                sb.id = 'fake-android-statusbar';
                sb.style.cssText = 'position:fixed;left:0;right:0;top:0;height:32px;z-index:2147483647;background:rgba(20,28,40,0.95);color:#fff;display:flex;align-items:center;justify-content:space-between;padding:0 14px;font:12px sans-serif;pointer-events:auto;';
                sb.innerHTML = '<span>09:41</span><span>5G 100%</span>';
                document.body.appendChild(sb);
              }
              document.documentElement.style.setProperty('--sat', '32px');
            }""")
            page.wait_for_timeout(200)

            def statusbar_safe():
                b = page.locator('#btn-player-cfg').bounding_box()
                self.require(b and b['y'] >= 32, f"settings button under statusbar: {b}")
                page.locator('#btn-player-cfg').click()
                page.locator('#player-sheet').wait_for(state='visible', timeout=4000)
                srect = page.locator('#player-sheet').bounding_box()
                self.require(srect and srect['y'] >= 32, f"settings sheet under statusbar: {srect}")
                page.keyboard.press("Escape")
                page.wait_for_timeout(350)
                self.require(page.locator('#player-sheet').evaluate("el => { const o = el.closest('.sheet-overlay') || el; return el.classList.contains('hidden') || getComputedStyle(o).display === 'none' || o.classList.contains('hidden'); }"),
                             "settings sheet still visible after real Escape")
                self.require(page.locator('.sheet-overlay:not(.hidden)').count() == 0, "sheet backdrop still blocking screen")
                open_via_menu('pref')
                page.locator('#pref-model-add-btn').click()
                page.locator('#pref-model-overlay:not(.hidden)').wait_for(state='visible', timeout=5000)
                page.locator('#pref-model-browse-pick').click()
                page.locator('#pref-pick-screen:not(.hidden)').wait_for(state='visible', timeout=5000)
                page.wait_for_timeout(200)
                cb = page.locator('#ppk-cancel').bounding_box()
                db = page.locator('#ppk-done').bounding_box()
                self.require(cb['y'] >= 32 and db['y'] >= 32, f"picker buttons under statusbar: {cb} {db}")
                page.locator('#ppk-cancel').click()
                page.wait_for_timeout(200)
                self.require(not page.locator('#pref-pick-screen').is_visible(), "picker did not close via real cancel click")
                if page.locator('#pref-model-overlay').is_visible():
                    page.keyboard.press('Escape')
                    page.wait_for_timeout(250)
                self.require(not page.locator('#pref-model-overlay').is_visible(), "model overlay still visible after Escape")
                # 收藏按钮文案不被窄宽度挤压成竖排
                page.locator('#browse-seg-files').click()
                page.wait_for_timeout(150)
                fa_h = page.locator('#fav-add').bounding_box() if page.locator('#fav-add').is_visible() else {'height': 28}
                self.require(fa_h and fa_h['height'] <= 32, f"fav-add button wrapped into multi-line: {fa_h}")
                return f"settings y={srect['y']:.0f}, picker cancel/done y={cb['y']:.0f}/{db['y']:.0f}, fav-add h={fa_h['height']:.0f}"
            ck("① 状态栏遮挡：顶栏/设置弹窗/全屏选曲页在拦截指针的状态栏下真点可达", statusbar_safe)

            def multitile():
                close_all_real()
                g0 = geom()
                self.require(len(g0['open']) == 0 and len(g0['chips']) == 0, f"chip x did not close all: {g0}")
                for idx, target in enumerate((['browse'], ['browse', 'task'], ['browse', 'task', 'play'], ['browse', 'task', 'play', 'log'])):
                    open_via_menu(target[-1])
                    g = geom()
                    assert_safe(g)
                    self.require(len(g['open']) == len(target), f"expected {len(target)} open windows, got {g['open']}")
                    if len(target) == 2:
                        self.require(len(set(w['y'] for w in g['open'])) == 2 and len(set(w['w'] for w in g['open'])) == 1,
                                     f"2-window not stacked rows: {g['open']}")
                    if len(target) == 4:
                        self.require(len(set(w['x'] for w in g['open'])) == 2 and len(set(w['y'] for w in g['open'])) == 2 and len(set(w['w'] for w in g['open'])) == 1,
                                     f"4-window not 2x2 equal grid: {g['open']}")
                return "1→2→3→4 auto tiling: 2 rows stacked, 4 = equal 2x2 grid, chips match 1:1"
            ck("② 多窗自适应：随打开数量分层/四宫格同屏、不重叠、芯片一一对应", multitile)

            def grid_rows_first():
                close_all_real()
                for _ in range(6):
                    if geom()['mode'] == 'grid':
                        break
                    page.locator('#wt-mode').click()
                    page.wait_for_timeout(300)
                self.require(geom()['mode'] == 'grid', f"could not switch to grid mode: {geom()['mode']}")
                summary = []
                for mods in (['browse'], ['browse', 'task'], ['browse', 'task', 'play'], ['browse', 'task', 'play', 'log']):
                    open_via_menu(mods[-1])
                    page.wait_for_timeout(320)
                    g = geom()
                    assert_safe(g)
                    ws = g['open']
                    self.require(len(ws) == len(mods), f"grid window count mismatch: {g}")
                    xs = set(round(w['x'] / 4) for w in ws)
                    ys = set(round(w['y'] / 4) for w in ws)
                    if len(mods) in (2, 3):
                        self.require(len(set(w['w'] for w in ws)) == 1 and len(ys) == len(mods) and len(xs) == 1,
                                     f"grid mode not stacked vertically on portrait for {len(mods)} windows: {ws}")
                    elif len(mods) == 4:
                        self.require(len(xs) == 2 and len(ys) == 2, f"grid 4-window not 2x2: {ws}")
                    summary.append(len(mods))
                # 恢复 auto 自适应且保持与 multitile 结束时一致的 4 个窗口，避免干扰后续用例
                for _ in range(5):
                    if geom()['mode'] == 'auto':
                        break
                    page.locator('#wt-mode').click()
                    page.wait_for_timeout(250)
                self.require(geom()['mode'] == 'auto' and len(geom()['open']) == 4,
                             f"failed to restore auto + 4 windows after grid check: {geom()['mode']}, {len(geom()['open'])}")
                return f"grid portrait stacked {summary} windows (2/3 vertical rows, 4 = 2x2), restored auto"
            ck("②b 宫格布局：竖屏 2–3 个窗优先上下分屏、4 个四宫格且不压安全区", grid_rows_first)

            def chip_sync_and_modes():
                open_via_menu('meta')
                page.locator('#mf-min').click()
                page.wait_for_timeout(300)
                self.require(page.locator('.wt-chip[data-phone-mod="meta"]').count() == 0, "header — did not remove chip")
                page.locator('.wt-chip[data-phone-mod="task"] .wt-chip-focus').click()
                page.wait_for_timeout(350)
                tw = [w for w in geom()['open'] if w['m'] == 'task'][0]
                self.require(tw['w'] >= 370 and tw['h'] >= 620, f"chip focus did not maximize task: {tw}")
                self.require(page.locator('#wt-mode').inner_text() == '多窗总览', "mode button should offer 多窗总览 in focus")
                page.locator('#wt-mode').click()
                page.wait_for_timeout(350)
                assert_safe(geom())
                # 分层 / 宫格 / 自由 / 菜单胶囊回自适应
                page.locator('#wt-mode').click()
                page.wait_for_timeout(350)
                gr = geom()
                self.require(gr['mode'] == 'rows' and len(set(w['w'] for w in gr['open'])) == 1, f"rows mode failed: {gr}")
                assert_safe(gr)
                page.locator('#wt-mode').click()
                page.wait_for_timeout(350)
                assert_safe(geom())
                page.locator('#wt-mode').click()
                page.wait_for_timeout(350)
                self.require(geom()['mode'] == 'free' and page.locator('#phone-module-dock').is_visible(), "free mode/dock missing")
                page.locator('#wt-add').click()
                page.wait_for_timeout(120)
                page.locator('#module-menu [data-wt-mode="auto"]').click()
                page.wait_for_timeout(350)
                self.require(geom()['mode'] == 'auto', "menu mode pill did not switch to auto")
                return "header — removes chip; chip focus <-> 多窗总览 works; auto/rows/grid/free/pill all verified"
            ck("③ 底坞联动与布局切换：关窗删芯片、点芯片铺满/总览、四种布局模式", chip_sync_and_modes)

            def play_square_and_bar():
                close_all_real()
                open_via_menu('play')
                page.wait_for_timeout(450)
                pw = geom()['open'][0]
                self.require(pw['m'] == 'play' and abs(pw['w'] - pw['h']) <= 2, f"play window not square: {pw}")
                bgsz = page.evaluate("getComputedStyle(document.getElementById('pf-bg')).backgroundSize")
                self.require(bgsz and all(x.strip() == 'contain' for x in bgsz.split(',')), f"pf-bg not contain: {bgsz}")
                open_via_menu('browse')
                page.evaluate("(p) => App.browse(p)", fx['ui_album_b'])
                page.wait_for_timeout(600)
                page.locator('#browse-seg-files').click()
                page.wait_for_timeout(150)
                page.locator(f'#view1 .item.file[data-path="{fx["ui_covered"]}"]').scroll_into_view_if_needed()
                page.locator(f'#view1 .item.file[data-path="{fx["ui_covered"]}"] .name').click()
                page.wait_for_function(f"() => Player.current === {json.dumps(fx['ui_covered'])}", timeout=8000)
                page.wait_for_timeout(600)
                page.locator('#fw-browse-min').click()
                page.wait_for_function("() => { const w = document.getElementById('play-float'); const bg = document.getElementById('pf-bg'); return w && w.classList.contains('has-cover') && bg && (bg.style.backgroundImage || '').indexOf('url(') >= 0; }", timeout=15000)
                page.wait_for_timeout(400)
                pw2 = geom()['open'][0]
                self.require(abs(pw2['w'] - pw2['h']) <= 2, f"play window not square with cover: {pw2}")
                page.locator('#pf-view').click()
                page.wait_for_timeout(200)
                page.locator('.pf-view-item[data-playview="bar-wave"]').click()
                page.wait_for_timeout(600)
                gw = geom()
                self.require(page.locator('#play-float').evaluate("el => el.classList.contains('hidden')"), "play window not closed in bar-wave")
                self.require(gw['pbVis'] and gw['dockBottom'] <= gw['pbTop'] + 1, f"dock/playerbar geometry wrong: {gw}")
                hit = page.evaluate("() => { const el = document.elementFromPoint(Math.floor(innerWidth/2), innerHeight - 20); return !!(el && el.closest('#player-bar')); }")
                self.require(hit, "bottom 20px does not hit #player-bar")
                sk = page.locator('#pb-seek').bounding_box()
                self.require(sk and sk['width'] > 40, f"seek range missing: {sk}")
                page.locator('#pb-expand').click()
                page.wait_for_timeout(500)
                self.require(page.locator('#player-bar').evaluate("el => el.classList.contains('hidden')") and page.locator('#play-float').is_visible(),
                             "expand did not switch back to single window component")
                self.require(page.locator('.pd-mini').count() == 0, "legacy mini player bar exists")
                return f"square {pw2['w']}x{pw2['h']} contain+cover; bar-wave seek {sk['width']:.0f}px, dock above bar, expand OK"
            ck("④⑤ 播放封面与底条：窗口方形+封面contain，模式菜单底部波形不叠不冲突", play_square_and_bar)

            def pref_covers():
                page.evaluate("App.setPlayViewMode('window')")
                try:
                    for dkey, expect_path in (('folder_art_dir', 'folder_cover'), ('ui_album_b', 'thumb')):
                        open_via_menu('browse')
                        page.evaluate("(p) => App.browse(p)", fx[dkey])
                        page.wait_for_timeout(500)
                        page.locator('#browse-seg-pref').click()
                        page.wait_for_function("document.querySelectorAll('.pref-result-row img.lib-thumb').length > 0", timeout=8000)
                        # 用户真实滚轮在结果列表里向下滚动几屏，触发 IntersectionObserver 懒加载
                        box = page.locator('#browse-pref-view').bounding_box()
                        if box:
                            page.mouse.move(box['x'] + min(150, box['width'] / 2), box['y'] + min(120, box['height'] / 2))
                            for _ in range(6):
                                page.mouse.wheel(0, 180)
                                page.wait_for_timeout(180)
                        page.wait_for_function(
                            """(kind) => [...document.querySelectorAll('.pref-result-row img.lib-thumb')].some(i => i.complete && i.naturalWidth > 0 && getComputedStyle(i).display !== 'none' && (kind === 'thumb' ? (i.currentSrc || i.src).indexOf('/api/thumb') >= 0 : (i.currentSrc || i.src).indexOf('/api/folder_cover') >= 0 || (i.dataset.fbTried && i.naturalWidth > 0)))""",
                            arg=expect_path, timeout=10000
                        )
                finally:
                    if page.locator('#browse-seg-files').is_visible():
                        page.locator('#browse-seg-files').click()
                return "folder_cover fallback and embedded thumb both load naturalWidth>0 via real wheel scrolling"
            ck("⑥ 喜好分析封面：无内嵌封面回退目录封面、内嵌封面直接加载均成功", pref_covers)

            def aiff_all():
                out = []
                for k in ('aiff_s16', 'aiff_s32', 'aiff_f32', 'aiff_sowt'):
                    d = httpx.get(self.base + '/api/waveform', params={'path': fx[k], 'buckets': 160}, timeout=15).json()
                    pk = d.get('peaks') or []
                    self.require(len(pk) == 160 and max(pk) > 0.5, f"{k} API peaks bad: {len(pk)}")
                    out.append(k)
                open_via_menu('browse')
                page.evaluate("App.setPlayViewMode('window')")
                page.evaluate("(p) => App.browse(p)", fx['aiff_dir'])
                page.wait_for_timeout(500)
                if page.locator('#browse-seg-files').is_visible():
                    page.locator('#browse-seg-files').click()
                    page.wait_for_timeout(150)
                for key in ('aiff_s16', 'aiff_s32', 'aiff_f32'):
                    pth = fx[key]
                    row_loc = page.locator(f'#view1 .item.file[data-path="{pth}"]')
                    row_loc.scroll_into_view_if_needed()
                    page.wait_for_timeout(100)
                    row_loc.locator('.name').click()
                    page.wait_for_function(f"() => Player.current === {json.dumps(pth)}", timeout=8000)
                    page.wait_for_function("() => { const b = document.getElementById('pf-wave-base'); return b && (b.style.backgroundImage||'').indexOf('url(') >= 0; }", timeout=10000)
                    page.wait_for_timeout(450)
                    self.require(page.locator(f'.item.file[data-path="{pth}"] .row-wave').count() == 1, f"row-wave missing for {key}")
                    if page.evaluate("() => Player.isPlaying && Player.isPlaying()"):
                        if page.locator('#pf-play').is_visible():
                            page.locator('#pf-play').click()
                        elif page.locator('#pb-toggle').is_visible():
                            page.locator('#pb-toggle').click()
                if page.locator('#browse-seg-files').is_visible():
                    page.locator('#browse-seg-files').click()
                    page.wait_for_timeout(150)
                page.evaluate("App.setPlayViewMode('bar-wave')")
                page.locator(f'#view1 .item.file[data-path="{fx["aiff_s32"]}"] .name').click()
                page.wait_for_function("""() => { const i = document.getElementById('pb-wave-base'); return i && i.complete && i.naturalWidth > 0; }""", timeout=10000)
                if page.evaluate("() => Player.isPlaying && Player.isPlaying()"):
                    page.locator('#pb-toggle').click()
                page.evaluate("App.setPlayViewMode('window')")
                return f"API 160 peaks for {out}; win-wave + row-wave + bottom-bar img naturalWidth>0"
            ck("⑦ AIFF 波形：四种编码接口160峰值，窗口/行内/底部三处波形真实出图", aiff_all)

            def orient_and_desktop():
                page.evaluate("App.closeAllModules(); WinTiles.setMode('auto');")
                page.set_viewport_size({'width': 844, 'height': 390})
                page.evaluate("document.documentElement.style.setProperty('--sat','0px'); document.documentElement.style.setProperty('--sal','44px'); document.documentElement.style.setProperty('--sar','0px');")
                page.wait_for_timeout(500)
                for m in ('browse', 'task', 'play'):
                    open_via_menu(m)
                gl = geom()
                assert_safe(gl)
                self.require(all(w['x'] >= 43 for w in gl['open']), f"left cutout --sal ignored: {gl['open']}")
                page.set_viewport_size({'width': 1280, 'height': 900})
                page.evaluate("document.documentElement.style.setProperty('--sal','0px'); document.getElementById('fake-android-statusbar').remove();")
                page.wait_for_timeout(600)
                gd = geom()
                self.require(not gd['wtOn'] and page.locator('#phone-module-dock').evaluate("el => getComputedStyle(el).display === 'none'"),
                             "desktop should not show bottom window dock")
                return "landscape 844x390 3-window side-by-side respecting --sal; desktop 1280x900 free multi-window + dock hidden"
            ck("② 横屏挖孔安全区多窗同屏 + 桌面宽屏保持自由多窗、不显示手机底坞", orient_and_desktop)
        finally:
            ctx.close()

    def test_touch_092_regressions(self):
        """0.9.2 真实触屏回归：全部使用 CDP Input.dispatchTouchEvent 派发带触点 id 的真实手指滑动，
        覆盖本轮彻查发现的隐藏 bug（inset 自动重排、喜好分析嵌套滚动拦截/回不到顶、行内标签死代码、
        平铺拖拽错位、单窗铺满碎片、转屏 WinMgr minW 撑破网格、模型弹窗顶状态栏、日志强制吸底）。"""
        import httpx
        import tempfile
        ctx = self.browser.new_context(
            locale="zh-CN", viewport={"width": 390, "height": 844},
            has_touch=True, is_mobile=True, device_scale_factor=1,
        )
        page = ctx.new_page()
        page.set_default_timeout(10000)
        cdp = ctx.new_cdp_session(page)
        tstate = [90000]

        def ck(name, fn):
            try:
                d = fn() or ""
                self.ok(name, str(d)[:300])
            except Exception as exc:
                tb = traceback.extract_tb(exc.__traceback__)
                our = [f.lineno for f in tb if f.filename.endswith("ui_regression.py")]
                loc = ":" + str(our[-1]) if our else ""
                self.fail(name, f"{type(exc).__name__}{loc}: {str(exc)[:1400]}")

        def swipe(x, y0, y1, steps=12):
            tstate[0] += 1
            tid = tstate[0]
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y0, "id": tid}]})
            for i in range(1, steps + 1):
                y = y0 + (y1 - y0) * (i / steps)
                cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x, "y": y, "id": tid}]})
                time.sleep(0.018)
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            page.wait_for_timeout(420)

        def touch_scroll_cycle(sel, btn_sel=None, label=""):
            """真实手指上推浏览（直到接近底部或最多 24 次），再下拉回到顶部。"""
            def visible_band():
                return page.evaluate("""(sel) => {
                  const el = document.querySelector(sel);
                  if (!el) return null;
                  const r = el.getBoundingClientRect();
                  let botLim = innerHeight;
                  const sa = (window.WinTiles && WinTiles.safeArea) ? WinTiles.safeArea() : null;
                  if (sa) botLim = Math.min(botLim, sa.bottom);
                  const vTop = Math.max(r.top, 48), vBot = Math.min(r.bottom, botLim - 4);
                  const x = Math.round(Math.max(r.left + 30, Math.min(r.right - 30, r.left + r.width * 0.5)));
                  return {x, vTop, vBot, visH: vBot - vTop, st: Math.round(el.scrollTop), maxST: Math.round(el.scrollHeight - el.clientHeight)};
                }""", sel)
            b0 = visible_band()
            self.require(b0 and b0["visH"] >= 60, f"{label} scroll band too small: {b0}")
            down_traj = []
            peak = 0
            for _ in range(24):
                bb = visible_band()
                if not bb or bb["visH"] < 50:
                    break
                span = bb["vBot"] - bb["vTop"]
                y0 = bb["vTop"] + span * 0.78
                y1 = bb["vTop"] + span * 0.25
                swipe(bb["x"], y0, y1)
                st = page.evaluate("(s) => Math.round(document.querySelector(s).scrollTop)", sel)
                down_traj.append(st)
                peak = max(peak, st)
                if bb["maxST"] > 30 and st >= bb["maxST"] - 35:
                    break
            # 下拉回顶
            for _ in range(26):
                bb = visible_band()
                if not bb or bb["visH"] < 50:
                    break
                span = bb["vBot"] - bb["vTop"]
                y0 = bb["vTop"] + span * 0.22
                y1 = bb["vTop"] + span * 0.75
                swipe(bb["x"], y0, y1)
                st = page.evaluate("(s) => Math.round(document.querySelector(s).scrollTop)", sel)
                if st <= 3:
                    break
            final = page.evaluate("""([sel, btnSel]) => {
              const el = document.querySelector(sel);
              const st = Math.round(el ? el.scrollTop : -1);
              let btnOk = null;
              if (btnSel) {
                const btn = document.querySelector(btnSel);
                if (btn) {
                  const b = btn.getBoundingClientRect();
                  const hit = b.width > 0 ? document.elementFromPoint((b.left + b.right) / 2, (b.top + b.bottom) / 2) : null;
                  btnOk = !!(b.width > 0 && b.height > 0 && b.top >= 34 && b.bottom <= innerHeight && hit && (btn === hit || btn.contains(hit)));
                }
              }
              return {st, playCalls: window.__tPlayCalls || 0, btnOk};
            }""", [sel, btn_sel])
            self.require(peak > 120 or (b0["maxST"] > 0 and peak >= b0["maxST"] * 0.8),
                         f"{label} touch push barely moved scrollTop (peak={peak}, maxST={b0['maxST']}, traj={down_traj})")
            self.require(final["st"] <= 5,
                         f"{label} touch pull-back stuck at scrollTop={final['st']} (downPeak={peak}, maxST={b0['maxST']}) — cannot return to top!")
            if btn_sel:
                self.require(final["btnOk"], f"{label} key button {btn_sel} unreachable after scrolling back to top: {final}")
            self.require(final["playCalls"] == 0, f"{label} swiping list accidentally triggered playback {final['playCalls']} times")
            return f"peak={peak}/{b0['maxST']} -> back to {final['st']}, playCalls=0, btnOk={final['btnOk']}"

        tmp_dir = None
        try:
            page.goto(self.base + "/?defaults=0", wait_until="load", timeout=20000)
            page.evaluate("localStorage.clear(); localStorage.setItem('ac3_defaults_applied','1');")
            page.reload(wait_until="load", timeout=20000)
            page.wait_for_function("typeof App !== 'undefined' && typeof WinTiles !== 'undefined'", timeout=15000)
            page.wait_for_timeout(1000)
            # 模拟 Android 状态栏 32px 覆盖层 + 原生 evaluateJavascript 异步 setProperty
            page.evaluate("""() => {
              const sb = document.createElement('div');
              sb.id = 'fake-android-statusbar-092';
              sb.style.cssText = 'position:fixed;left:0;right:0;top:0;height:32px;z-index:2147483647;background:#131c28;pointer-events:auto;';
              document.body.appendChild(sb);
              document.documentElement.style.setProperty('--sat', '32px');
            }""")
            page.wait_for_timeout(400)

            def ck_inset():
                page.evaluate("() => { ['browse','play'].forEach(m => App.openModule(m)); WinTiles.setMode('auto'); WinTiles.layoutAll(); }")
                page.wait_for_timeout(300)
                # 仅模拟原生 setProperty 修改 --sat（不手动调用 WinTiles），验证自动监听重排
                page.evaluate("() => { document.documentElement.style.setProperty('--sat', '32px'); document.documentElement.style.setProperty('--sat', '36px'); }")
                page.wait_for_timeout(300)
                info = page.evaluate("""() => {
                  const sbBottom = Math.round(document.getElementById('scene-bar').getBoundingClientRect().bottom);
                  const wins = ['fw-browse', 'play-float'].map(id => { const el = document.getElementById(id); if (!el || el.classList.contains('hidden')) return null; const r = el.getBoundingClientRect(); return {id, top: Math.round(r.top), bottom: Math.round(r.bottom)}; }).filter(Boolean);
                  const add = document.getElementById('scene-add');
                  let addOk = false;
                  if (add) { const b = add.getBoundingClientRect(); const h = document.elementFromPoint((b.left+b.right)/2, (b.top+b.bottom)/2); addOk = !!(h && (add === h || add.contains(h))); }
                  return {sbBottom, wins, addOk};
                }""")
                for w in info["wins"]:
                    self.require(w["top"] >= info["sbBottom"] - 3, f"window under scene bar after --sat change without manual layout: {w} sceneBottom={info['sbBottom']}")
                self.require(info["addOk"], f"#scene-add save-scene button still occluded by window after --sat change: {info}")
                page.evaluate("() => document.documentElement.style.setProperty('--sat', '32px')")
                page.wait_for_timeout(200)
                return f"sceneBar.bottom={info['sbBottom']}, wins={info['wins']}, scene-add clickable"
            ck("0.9.2触屏① 原生异步改--sat自动触发重排，窗口不压场景栏/保存场景按钮", ck_inset)

            # 准备 36 首不同频率 WAV（内容不同避免指纹去重）并完成后端喜好分析缓存
            music_dir = Path(self.fx["root"]) / "Touch092Music"
            music_dir.mkdir(parents=True, exist_ok=True)
            for i in range(36):
                f = music_dir / f"touch_track_{i:02d}.wav"
                with wave.open(str(f), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(22050)
                    freq = 190 + i * 41
                    amp = 9000 + (i % 7) * 1300
                    frames = bytearray()
                    for n in range(11025):
                        v = int(amp * math.sin(2 * math.pi * freq * n / 22050) * (0.4 + 0.6 * math.sin(2 * math.pi * 2.0 * n / 22050) ** 2))
                        frames += struct.pack("<h", v)
                    wf.writeframes(bytes(frames))
            cli = httpx.Client(base_url=self.base, timeout=30.0)
            # 自包含前置：确保有带权重的已发布模型参与打分（单独运行本测试、无 test_preference_ui 前置时自动打标训练发布）
            if not (cli.get("/api/preference/models").json().get("publishedModels") or []):
                for i in range(6):
                    lp = str(music_dir / f"touch_track_{i:02d}.wav")
                    dp = str(music_dir / f"touch_track_{i + 6:02d}.wav")
                    cli.post("/api/preference/feedback", json={"path": lp, "action": "like", "rating": 5, "source": "touch_092"})
                    cli.post("/api/preference/feedback", json={"path": dp, "action": "dislike", "source": "touch_092"})
                rt = cli.post("/api/preference/train", json={"force": True})
                self.require(rt.status_code == 200, f"self-contained train HTTP {rt.status_code}: {rt.text[:200]}")
                for _ in range(120):
                    st_t = cli.get("/api/preference/train/state").json().get("training") or {}
                    if not st_t.get("running"):
                        break
                    time.sleep(0.5)
                self.require(st_t.get("phase") == "done", f"self-contained train state: {st_t}")
                ms = cli.get("/api/preference/models").json().get("models") or []
                target = next((m for m in ms if m.get("kind") == "main" and m.get("hasWeights")), None) or (ms[0] if ms else None)
                if target is not None:
                    cli.post("/api/preference/models/" + str(target["id"]) + "/publish", json={"publish": True})
            pub_after = cli.get("/api/preference/models").json()
            self.require(len(pub_after.get("publishedModels") or []) >= 1,
                         f"self-contained published model missing: {pub_after}")
            r_an = cli.post("/api/preference/analyze", json={"dir": "local:" + str(music_dir), "includeSubdirs": False})
            self.require(r_an.status_code == 200, f"analyze HTTP {r_an.status_code}: {r_an.text[:200]}")
            job_id = str(r_an.json().get("job") or "")
            import urllib.parse
            for _ in range(120):
                st_r = cli.get("/api/preference/analysis_state", params={"dir": "local:" + str(music_dir), "job": job_id}).json()
                if not st_r.get("running"):
                    break
                time.sleep(0.5)

            def ck_pref_touch():
                page.evaluate("""(d) => {
                  window.__tPlayCalls = 0;
                  if (window.PlayMgr && typeof PlayMgr.play === 'function' && !window.__tPlayWrapped) {
                    const op = PlayMgr.play;
                    PlayMgr.play = function(){ window.__tPlayCalls++; return op.apply(this, arguments); };
                    window.__tPlayWrapped = true;
                  }
                  App.openModule('browse');
                  App.browse('local:' + d);
                }""", str(music_dir))
                page.wait_for_timeout(500)
                page.locator("#browse-seg-pref").click()
                page.wait_for_function("""() => {
                  const v = document.getElementById('browse-pref-view');
                  return v && !v.classList.contains('hidden') && v.querySelectorAll('.pref-result-row').length >= 30 &&
                    (document.getElementById('browse-pref-meta').textContent || '').indexOf('已分析') >= 0;
                }""", timeout=15000)
                page.evaluate("() => document.querySelectorAll('#browse-pref-view details').forEach(d => { d.open = true; })")
                page.wait_for_timeout(400)
                # 先验证内层无独立滚动 + 行内 [data-row-tag] 筛选已激活（非死代码）
                tag_test = page.evaluate("""() => {
                  const styles = [...document.querySelectorAll('#browse-pref-view .pref-result-list')].map(el => getComputedStyle(el).maxHeight + '/' + getComputedStyle(el).overflowY);
                  const tagEl = document.querySelector('#browse-pref-view [data-row-tag]');
                  if (!tagEl) return {styles, tagFound: false};
                  const want = tagEl.getAttribute('data-row-tag');
                  tagEl.click();
                  const activeBtn = document.querySelector('#browse-pref-tags .bpv-tag-btn.on');
                  const onTag = activeBtn ? activeBtn.getAttribute('data-bpv-tag') : null;
                  const filteredCount = document.querySelectorAll('#browse-pref-view .pref-result-row').length;
                  // 还原“全部”筛选
                  const allBtn = document.querySelector('#browse-pref-tags [data-bpv-tag=""]');
                  if (allBtn) allBtn.click();
                  return {styles, tagFound: true, want, onTag, filteredCount};
                }""")
                self.require(all(s.startswith("none/visible") for s in tag_test["styles"]), f"inner lists still independently scrollable: {tag_test}")
                self.require(tag_test.get("tagFound") and tag_test.get("onTag") == tag_test.get("want"),
                             f"inline [data-row-tag] filter is still dead code: {tag_test}")

                # 场景 A：与 play 双窗分层（半高浏览窗，最贴近用户默认场景）
                page.evaluate("() => { App.openModule('play'); WinTiles.setMode('auto'); WinTiles.layoutAll(); }")
                page.wait_for_timeout(500)
                ra = touch_scroll_cycle("#browse-pref-view", "#browse-pref-back", "半高双窗喜好分析")

                # 场景 B：点芯片单窗铺满喜好分析（铺满态不套 fitPlaySquare）
                page.evaluate("""() => { document.querySelector('.wt-chip [data-wt-focus="browse"]').click(); }""")
                page.wait_for_timeout(450)
                rb = touch_scroll_cycle("#browse-pref-view", "#browse-pref-back", "单窗铺满喜好分析")
                page.evaluate("() => { const b = document.getElementById('wt-mode'); if (b && b.textContent.indexOf('多窗') >= 0) b.click(); }")
                page.wait_for_timeout(350)
                return f"half-height[{ra}], full[{rb}], inlineTagFilterOK"
            ck("0.9.2触屏② 喜好分析半高/铺满真实手指滑到底再回顶部、零误播放、行内标签可筛选", ck_pref_touch)

            def ck_tiling_and_focus():
                # 平铺下拖标题栏窗口不动
                page.evaluate("() => { App.openModule('browse'); WinTiles.setMode('auto'); WinTiles.layoutAll(); }")
                page.wait_for_timeout(450)
                before = page.evaluate("() => { const r = document.getElementById('fw-browse').getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; }")
                head = page.evaluate("""() => {
                  const h = document.getElementById('fw-browse-head');
                  const r = h.getBoundingClientRect();
                  const b = [...h.querySelectorAll('button')].find(x => { const br = x.getBoundingClientRect(); return br.width > 0; });
                  const y = Math.round(r.top + r.height / 2);
                  // 取标题栏文字左侧区域（避开按钮）
                  const x = Math.min(Math.round(r.right - 24), Math.round(r.left + 55));
                  return {x, y};
                }""")
                tstate[0] += 1
                tid = tstate[0]
                cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": head["x"], "y": head["y"], "id": tid}]})
                for i in range(1, 13):
                    cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": head["x"], "y": head["y"] + 180 * i / 12, "id": tid}]})
                    time.sleep(0.018)
                cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                page.wait_for_timeout(450)
                after = page.evaluate("() => { const r = document.getElementById('fw-browse').getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; }")
                self.require(before == after, f"tiled window moved by header drag: {before} -> {after}")

                # 点 play 芯片单窗铺满：真铺满安全区且屏幕中心命中 play 内部（无其它窗口碎片露出）
                page.evaluate("""() => { document.querySelector('.wt-chip [data-wt-focus="play"]').click(); }""")
                page.wait_for_timeout(450)
                foc = page.evaluate("""() => {
                  const r = document.getElementById('play-float').getBoundingClientRect();
                  const hit = document.elementFromPoint(Math.round(innerWidth / 2), Math.round(innerHeight / 2));
                  const sbB = document.getElementById('scene-bar').getBoundingClientRect().bottom;
                  return {x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height),
                          sbB: Math.round(sbB), inPlay: !!(hit && hit.closest('#play-float')),
                          qH: Math.round((document.getElementById('pf-queue') || {getBoundingClientRect:()=>({height:0})}).getBoundingClientRect().height)};
                }""")
                self.require(foc["w"] >= 365 and foc["h"] >= 560 and foc["y"] >= foc["sbB"] - 3 and foc["inPlay"],
                             f"chip focus on play is not a clean full-bleed window: {foc}")
                # 回到多窗总览：不重叠、芯片与窗口 1:1
                page.locator("#wt-mode").click()
                page.wait_for_timeout(450)
                overview = page.evaluate("""() => {
                  const ids = ['fw-browse','fw-task','fw-tree','fw-library','fw-pref','fw-space','pref-analysis','play-float','audio-float','meta-float','log-float'];
                  const open = ids.map(id => { const e = document.getElementById(id); if (!e || e.classList.contains('hidden')) return null; const cs = getComputedStyle(e); if (cs.display === 'none' || cs.opacity === '0') return null; const r = e.getBoundingClientRect(); return {id, x:r.left, y:r.top, r:r.right, b:r.bottom}; }).filter(Boolean);
                  let overlaps = 0;
                  for (let i=0;i<open.length;i++) for (let j=i+1;j<open.length;j++) {
                    const a=open[i], b=open[j];
                    if (Math.min(a.r,b.r)-Math.max(a.x,b.x) > 3 && Math.min(a.b,b.b)-Math.max(a.y,b.y) > 3) overlaps++;
                  }
                  const chips = document.querySelectorAll('#pd-chips .wt-chip').length;
                  return {openCount: open.length, overlaps, chips};
                }""")
                self.require(overview["overlaps"] == 0 and overview["chips"] == overview["openCount"],
                             f"back to overview broken: {overview}")
                return f"header drag no-op; play focus full {foc['w']}x{foc['h']} (queue {foc['qH']}px); overview clean {overview['openCount']} windows"
            ck("0.9.2触屏③ 平铺标题栏拖拽不破坏网格、点芯片单窗真铺满无碎片、回总览正常", ck_tiling_and_focus)

            def ck_rotate_dialog_logs():
                # 横竖转屏不重叠（验证 WinMgr minW 不再撑破 WinTiles 格位）
                page.evaluate("() => { ['browse','task','tree','library','play'].forEach(m => App.openModule(m)); WinTiles.setMode('auto'); WinTiles.layoutAll(); }")
                page.wait_for_timeout(300)
                res = {}
                for name, wh in (("landscape", {"width": 844, "height": 390}), ("portrait", {"width": 390, "height": 844})):
                    page.set_viewport_size(wh)
                    page.wait_for_timeout(480)
                    res[name] = page.evaluate("""() => {
                      const ids = ['fw-browse','fw-task','fw-tree','fw-library','play-float'];
                      const ws = ids.map(id => { const e = document.getElementById(id); if (!e || e.classList.contains('hidden')) return null; const r = e.getBoundingClientRect(); return {id, x:r.left, y:r.top, r:r.right, b:r.bottom, w:r.width, h:r.height}; }).filter(Boolean);
                      let overlaps = 0;
                      for (let i=0;i<ws.length;i++) for (let j=i+1;j<ws.length;j++) {
                        const a=ws[i], b=ws[j];
                        if (Math.min(a.r,b.r)-Math.max(a.x,b.x) > 3 && Math.min(a.b,b.b)-Math.max(a.y,b.y) > 3) overlaps++;
                      }
                      const sbB = document.getElementById('scene-bar').getBoundingClientRect().bottom;
                      const outSafe = ws.filter(w => w.y < sbB - 3 || w.x < -3 || w.r > innerWidth + 3).length;
                      return {overlaps, outSafe, ws};
                    }""")
                    self.require(res[name]["overlaps"] == 0 and res[name]["outSafe"] == 0, f"{name} windows overlap/out of safe area: {res[name]}")

                # 模型弹窗不顶状态栏
                page.evaluate("() => { App.openModule('pref'); }")
                page.wait_for_timeout(350)
                page.locator("#pref-model-add-btn").click()
                page.wait_for_selector("#pref-model-overlay:not(.hidden)", state="visible", timeout=5000)
                dlg = page.evaluate("""() => {
                  const c = document.getElementById('pref-model-close');
                  const r = c.getBoundingClientRect();
                  const h = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
                  return {top: Math.round(r.top), bottom: Math.round(r.bottom), hitSelf: !!(h && (c === h || c.contains(h)))};
                }""")
                self.require(dlg["top"] >= 32 and dlg["hitSelf"], f"model dialog close button under statusbar: {dlg}")
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
                self.require(page.locator("#pref-model-overlay").evaluate("el => el.classList.contains('hidden')"), "model dialog did not close via Escape")

                # 日志往上翻不被新日志强制吸底
                page.evaluate("() => { Logs.toggle(true); for (let i=0;i<90;i++) Logs.add('info', 'touch092 history line ' + i); }")
                page.wait_for_timeout(300)
                lbox = page.evaluate("""() => {
                  const e = document.getElementById('lf-body');
                  const r = e.getBoundingClientRect();
                  return {x: Math.round((r.left + r.right) / 2), t: Math.round(r.top), b: Math.round(r.bottom), st: Math.round(e.scrollTop)};
                }""")
                # 手指下拉向上翻历史 4 次
                for _ in range(4):
                    swipe(lbox["x"], min(lbox["b"] - 40, lbox["t"] + 60), min(lbox["b"] - 10, lbox["t"] + 200))
                before_new = page.evaluate("() => Math.round(document.getElementById('lf-body').scrollTop)")
                page.evaluate("() => { for (let i=0;i<6;i++) Logs.add('info', 'touch092 new incoming ' + i); }")
                page.wait_for_timeout(150)
                after_new = page.evaluate("() => Math.round(document.getElementById('lf-body').scrollTop)")
                page.evaluate("() => Logs.toggle(false)")
                self.require(before_new > 40 and abs(after_new - before_new) < 50,
                             f"reading old logs got yanked by new log lines: before={before_new}, after={after_new}")
                return f"rotate overlap=0; model close y={dlg['top']} (>=32); log scrollTop {before_new}->{after_new} kept"
            ck("0.9.2触屏④ 横竖转屏不重叠、模型弹窗避让状态栏、日志上翻不被新日志吸底", ck_rotate_dialog_logs)
        finally:
            try:
                ctx.close()
            except Exception:
                pass
            try:
                shutil.rmtree(Path(self.fx["root"]) / "Touch092Music", ignore_errors=True)
            except Exception:
                pass

    def test_touch_093_regressions(self):
        """0.9.3 独立深度触屏回归：在模拟 Android 32px 顶部状态栏 + 20px 底部手势导航区（--sab，env 清零）双重遮挡下，
        用真实 CDP touchStart/touchMove/touchEnd 惯性流与 locator.tap() 真触屏点击验证底部安全链、Toast/抽屉不藏底坞后、
        投票小浮窗避让底坞、曲库 64 首滑到底回顶部与右滑提示胶囊位置、任务中心多任务滚动链与芯片 × 真点关闭。"""
        import httpx
        ctx = self.browser.new_context(
            locale="zh-CN", viewport={"width": 390, "height": 844},
            has_touch=True, is_mobile=True, device_scale_factor=1,
        )
        page = ctx.new_page()
        page.set_default_timeout(8000)
        cdp = ctx.new_cdp_session(page)
        tstate = [130000]
        music_dir = Path(self.fx["root"]) / "Touch093Music"
        cli = httpx.Client(base_url=self.base, timeout=45.0)
        orig_lib_dirs = []
        try:
            orig_lib_dirs = list((cli.get("/api/library/state").json() or {}).get("dirs") or [])
        except Exception:
            orig_lib_dirs = []
        orig_off_ids = []
        added_off_dirs = []
        for i in range(10):
            added_off_dirs.append(music_dir.parent / f"Touch093Sub{i:02d}")

        def ck(name, fn):
            try:
                d = fn() or ""
                self.ok(name, str(d)[:300])
            except Exception as exc:
                try:
                    page.evaluate("""() => {
                      ['sheet-overlay', 'module-menu', 'menu-overlay', 'pref-model-overlay',
                       'pref-pick-screen', 'pref-vote-pop'].forEach(id => {
                        const el = document.getElementById(id);
                        if (el) el.classList.add('hidden');
                      });
                      if (window.WinTiles && WinTiles.setMode) WinTiles.setMode('auto');
                    }""")
                    page.wait_for_timeout(250)
                except Exception:
                    pass
                tb = traceback.extract_tb(exc.__traceback__)
                our = [f.lineno for f in tb if f.filename.endswith("ui_regression.py")]
                loc = ":" + str(our[-1]) if our else ""
                self.fail(name, f"{type(exc).__name__}{loc}: {str(exc)[-2200:]}")

        def swipe(x, y0, y1, steps=12, dt=0.016, settle=300, dx=0.0):
            tstate[0] += 1
            tid = tstate[0]
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y0, "id": tid}]})
            for i in range(1, steps + 1):
                cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [
                    {"x": x + dx * (i / steps), "y": y0 + (y1 - y0) * (i / steps), "id": tid}]})
                time.sleep(dt)
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            page.wait_for_timeout(settle)

        def band(sel):
            return page.evaluate("""(sel) => {
              const el = document.querySelector(sel);
              if (!el) return null;
              const r = el.getBoundingClientRect();
              const sat = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--sat')) || 0;
              const sab = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--sab')) || 0;
              let botLim = innerHeight - sab - 4;
              ['phone-module-dock', 'player-bar'].forEach(id => {
                const b = document.getElementById(id);
                if (b && !b.classList.contains('hidden') && getComputedStyle(b).display !== 'none') {
                  const br = b.getBoundingClientRect();
                  if (br.height > 0 && br.top > sat + 60) botLim = Math.min(botLim, br.top - 6);
                }
              });
              const vTop = Math.max(r.top, sat + 6), vBot = Math.min(r.bottom, botLim);
              return {x: Math.round(r.left + r.width * 0.5), vTop, vBot, visH: vBot - vTop,
                st: Math.round(el.scrollTop), maxST: Math.round(el.scrollHeight - el.clientHeight),
                topLim: sat, botLim, rect: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)]};
            }""", sel)

        def touch_cycle(sel, label, min_vis=40):
            b0 = band(sel)
            self.require(b0 and b0["visH"] >= min_vis, f"{label}: touch band too small or missing: {b0}")
            peak = 0
            for _ in range(20):
                bb = band(sel)
                span = max(30.0, bb["vBot"] - bb["vTop"])
                swipe(bb["x"], bb["vTop"] + span * 0.80, bb["vTop"] + span * 0.24, steps=10, dt=0.016, settle=170)
                st = page.evaluate("(s) => Math.round(document.querySelector(s).scrollTop)", sel)
                peak = max(peak, st)
                if bb["maxST"] > 20 and st >= bb["maxST"] - 25:
                    break
            for _ in range(6):
                bb = band(sel)
                span = max(30.0, bb["vBot"] - bb["vTop"])
                swipe(bb["x"], bb["vTop"] + span * 0.82, bb["vTop"] + span * 0.18, steps=5, dt=0.004, settle=360)
                st = page.evaluate("(s) => Math.round(document.querySelector(s).scrollTop)", sel)
                peak = max(peak, st)
                if bb["maxST"] > 20 and st >= bb["maxST"] - 25:
                    break
            bottom_st = page.evaluate("(s) => Math.round(document.querySelector(s).scrollTop)", sel)
            for _ in range(24):
                bb = band(sel)
                span = max(30.0, bb["vBot"] - bb["vTop"])
                swipe(bb["x"], bb["vTop"] + span * 0.20, bb["vTop"] + span * 0.78, steps=10, dt=0.016, settle=170)
                st = page.evaluate("(s) => Math.round(document.querySelector(s).scrollTop)", sel)
                if st <= 3:
                    break
            for _ in range(5):
                bb = band(sel)
                span = max(30.0, bb["vBot"] - bb["vTop"])
                swipe(bb["x"], bb["vTop"] + span * 0.18, bb["vTop"] + span * 0.85, steps=5, dt=0.004, settle=360)
                st = page.evaluate("(s) => Math.round(document.querySelector(s).scrollTop)", sel)
                if st <= 3:
                    break
            fin = page.evaluate("(s) => Math.round(document.querySelector(s).scrollTop)", sel)
            if b0["maxST"] > 80:
                self.require(peak >= min(120, b0["maxST"] * 0.6),
                             f"{label}: touch push barely scrolled peak={peak} maxST={b0['maxST']}")
            self.require(fin <= 5, f"{label}: cannot pull back to top via touch: final scrollTop={fin}, bottom={bottom_st}, maxST={b0['maxST']}")
            return f"visH={b0['visH']:.0f} maxST={b0['maxST']} peak={peak} bottom={bottom_st}->top {fin}"

        def hit_ok(sel, label=""):
            info = page.evaluate("""(sel) => {
              const b = document.querySelector(sel);
              if (!b) return {ok: false, why: 'missing'};
              const r = b.getBoundingClientRect();
              const cx = Math.round((r.left + r.right) / 2), cy = Math.round((r.top + r.bottom) / 2);
              const h = document.elementFromPoint(cx, cy);
              return {ok: r.width > 0 && r.height > 0 && !!h && (b === h || b.contains(h)),
                rect: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)].map(Math.round),
                hit: h ? (h.id || h.tagName + '.' + String(h.className || '').slice(0, 30)) : null};
            }""", sel)
            self.require(info["ok"], f"{label or sel} not touchable by elementFromPoint: {info}")
            return info

        def tap(sel):
            page.locator(sel).first.tap(timeout=6000)
            page.wait_for_timeout(220)

        mod_map = {'browse': 'fw-browse', 'task': 'fw-task', 'library': 'fw-library', 'pref': 'fw-pref',
                   'analysis': 'pref-analysis', 'play': 'play-float'}

        def win_open(mod):
            return page.evaluate("(id) => { const e = document.getElementById(id); return !!(e && !e.classList.contains('hidden')); }", mod_map[mod])

        def is_full(mod):
            return page.evaluate("""(id) => {
              const e = document.getElementById(id);
              if (!e || e.classList.contains('hidden')) return false;
              const r = e.getBoundingClientRect();
              const s = WinTiles.safeArea();
              return parseFloat(getComputedStyle(e).opacity) > 0.5
                && Math.abs(r.width - s.w) <= 2 && Math.abs(r.left - s.left) <= 2
                && Math.abs(r.top - s.top) <= 2 && Math.abs(r.height - s.h) <= 4;
            }""", mod_map[mod])

        def open_mod(mod):
            if not win_open(mod):
                tap("#wt-add")
                page.wait_for_selector(f'#module-menu [data-mod="{mod}"]', state="visible", timeout=6000)
                tap(f'#module-menu [data-mod="{mod}"]')
            page.wait_for_timeout(350)

        def focus_mod(mod):
            open_mod(mod)
            if not is_full(mod):
                pt = page.evaluate("""(m) => {
                  const c = document.querySelector('.wt-chip [data-wt-focus="' + m + '"]');
                  if (!c) return null;
                  const chip = c.closest('.wt-chip');
                  if (chip) chip.scrollIntoView({inline: 'center', block: 'nearest'});
                  const r = c.getBoundingClientRect();
                  const cx = Math.round(r.left + r.width / 2), cy = Math.round(r.top + r.height / 2);
                  const h = document.elementFromPoint(cx, cy);
                  const hb = h ? h.closest('[data-wt-focus]') : null;
                  return {x: cx, y: cy, hit: hb ? hb.getAttribute('data-wt-focus') : null};
                }""", mod)
                self.require(pt is not None and pt["hit"] == mod,
                             f"focus chip for {mod} not directly touchable at its center: {pt}")
                page.touchscreen.tap(pt["x"], pt["y"])
                page.wait_for_timeout(300)
            dbg = page.evaluate("(id) => { const e = document.getElementById(id); const r = e.getBoundingClientRect(); return {rect: [r.left, r.top, r.width, r.height].map(Math.round), op: getComputedStyle(e).opacity, wtMode: document.getElementById('wt-mode').textContent, sa: WinTiles.safeArea()}; }", mod_map[mod])
            self.require(is_full(mod), f"{mod} did not enter single-window fullscreen after chip tap: {dbg}")

        try:
            # ---------- 准备自包含数据 ----------
            music_dir.mkdir(parents=True, exist_ok=True)
            for i in range(64):
                f = music_dir / f"touch093_track_{i:02d}.wav"
                with wave.open(str(f), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(22050)
                    freq = 190 + i * 41
                    frames = bytearray()
                    for n in range(8820):
                        env = 0.4 + 0.6 * math.sin(2 * math.pi * 2.0 * n / 22050) ** 2
                        v = int(9000 * env * math.sin(2 * math.pi * freq * n / 22050))
                        frames += struct.pack("<h", v)
                    wf.writeframes(bytes(frames))
            for sub in added_off_dirs:
                sub.mkdir(parents=True, exist_ok=True)
                for j in range(3):
                    f = sub / f"sub_track_{j}.wav"
                    with wave.open(str(f), "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(22050)
                        frames = bytearray()
                        for n in range(8820):
                            v = int(8000 * math.sin(2 * math.pi * (230 + j * 110) * n / 22050))
                            frames += struct.pack("<h", v)
                        wf.writeframes(bytes(frames))
            try:
                for off in (cli.get("/api/preference/offline/status").json() or {}).get("tasks") or []:
                    orig_off_ids.append(off.get("id"))
            except Exception:
                orig_off_ids = []
            for sub in added_off_dirs:
                cli.post("/api/preference/offline/add", json={"dir": str(sub), "includeSubdirs": False, "force": True})
            cli.post("/api/library/config", json={"dirs": [str(music_dir)]})
            cli.post("/api/library/scan", json={})
            for _ in range(100):
                ls = cli.get("/api/library/state").json()
                if ls.get("scanning") is False and ls.get("count", 0) >= 60:
                    break
                time.sleep(0.3)

            page.goto(self.base + "/?defaults=0", wait_until="load", timeout=20000)
            page.evaluate("localStorage.clear(); localStorage.setItem('ac3_defaults_applied','1');")
            page.reload(wait_until="load", timeout=20000)
            page.wait_for_function("typeof App !== 'undefined' && typeof WinTiles !== 'undefined' && typeof Utils !== 'undefined'", timeout=15000)
            page.wait_for_timeout(1100)
            page.evaluate("""() => {
              const sb = document.createElement('div');
              sb.style.cssText = 'position:fixed;left:0;right:0;top:0;height:32px;z-index:2147483647;background:#111b29;pointer-events:auto;';
              document.body.appendChild(sb);
              const gb = document.createElement('div');
              gb.id = 'fake-gesture-bar-093';
              gb.style.cssText = 'position:fixed;left:0;right:0;bottom:0;height:20px;z-index:2147483647;background:#0b111c;pointer-events:auto;display:flex;align-items:center;justify-content:center;';
              gb.innerHTML = '<div style="width:96px;height:4px;border-radius:2px;background:#64748b"></div>';
              document.body.appendChild(gb);
              document.documentElement.style.setProperty('--sat', '32px');
              document.documentElement.style.setProperty('--sab', '20px');
            }""")
            page.wait_for_timeout(500)

            def ck_bottom_safe_and_toast():
                open_mod("browse")
                d = page.evaluate("""() => {
                  const dock = document.getElementById('phone-module-dock');
                  const dr = dock.getBoundingClientRect();
                  const chip = document.querySelector('.wt-chip[data-phone-mod="browse"]');
                  const cr = chip.getBoundingClientRect();
                  const xb = chip.querySelector('[data-wt-close]').getBoundingClientRect();
                  const hChip = document.elementFromPoint((cr.left + cr.right) / 2, (cr.top + cr.bottom) / 2);
                  const hX = document.elementFromPoint((xb.left + xb.right) / 2, (xb.top + xb.bottom) / 2);
                  return {dockBottom: Math.round(dr.bottom), dockTop: Math.round(dr.top), vh: innerHeight,
                    chipHit: !!(hChip && (chip === hChip || chip.contains(hChip))),
                    xHit: !!(hX && (chip.querySelector('[data-wt-close]') === hX || chip.querySelector('[data-wt-close]').contains(hX)))};
                }""")
                self.require(abs(d["vh"] - d["dockBottom"] - 20) <= 2 and d["chipHit"] and d["xHit"],
                             f"dock not resting above 20px gesture bar or chip/x untouchable: {d}")
                # Toast 真显示时必须浮在底坞上方，不被底坞盖住
                page.evaluate("() => Utils.toast('测试Toast离线队列已加入')")
                page.wait_for_timeout(160)
                t = page.evaluate("""() => {
                  const list = document.querySelectorAll('#toast-wrap .toast');
                  const el = list[list.length - 1];
                  const dr = document.getElementById('phone-module-dock').getBoundingClientRect();
                  const r = el.getBoundingClientRect();
                  return {text: el.textContent, top: Math.round(r.top), bottom: Math.round(r.bottom), dockTop: Math.round(dr.top), h: Math.round(r.height)};
                }""")
                self.require(t["bottom"] <= t["dockTop"] - 2 and t["top"] >= 32 and t["h"] >= 18 and "离线队列" in t["text"],
                             f"toast hidden behind dock or statusbar: {t}")
                # 模块抽屉不压底坞
                tap("#wt-add")
                page.wait_for_selector("#module-menu", state="visible", timeout=4000)
                mm = page.evaluate("""() => {
                  const m = document.getElementById('module-menu').getBoundingClientRect();
                  const d = document.getElementById('phone-module-dock').getBoundingClientRect();
                  return {mBottom: Math.round(m.bottom), mTop: Math.round(m.top), dockTop: Math.round(d.top)};
                }""")
                self.require(mm["mBottom"] <= mm["dockTop"] - 2 and mm["mTop"] >= 32, f"module menu overlaps dock/statusbar: {mm}")
                page.evaluate("""() => {
                  const m = document.getElementById('module-menu');
                  const o = document.getElementById('menu-overlay');
                  if (m) m.classList.add('hidden');
                  if (o) o.classList.add('hidden');
                }""")
                page.wait_for_timeout(150)
                # 设置弹窗真入口 #btn-player-cfg -> 滚动回顶 + 底部按钮避 --sab + 真点遮罩关闭
                hit_ok("#btn-player-cfg", "顶栏设置按钮")
                tap("#btn-player-cfg")
                page.wait_for_selector("#sheet-overlay:not(.hidden)", state="visible", timeout=5000)
                s0 = page.evaluate("() => { const r = document.getElementById('player-sheet').getBoundingClientRect(); return {top: Math.round(r.top), bottom: Math.round(r.bottom), vh: innerHeight}; }")
                self.require(s0["top"] >= 32 and s0["bottom"] <= s0["vh"] - 20 + 1, f"settings sheet crosses --sat/--sab: {s0}")
                res = touch_cycle("#player-sheet", "设置弹窗")
                # 滚到底看底部可见按钮是否被手势区遮住
                page.evaluate("() => { const e = document.getElementById('player-sheet'); e.scrollTop = e.scrollHeight; }")
                page.wait_for_timeout(200)
                bb = page.evaluate("""() => {
                  const s = document.getElementById('player-sheet').getBoundingClientRect();
                  const btns = [...document.querySelectorAll('#player-sheet button')].filter(b => {
                    const r = b.getBoundingClientRect(); return r.width > 0 && r.top >= s.top && r.bottom <= s.bottom;
                  });
                  const last = btns.sort((a, b) => b.getBoundingClientRect().bottom - a.getBoundingClientRect().bottom)[0];
                  if (!last) return null;
                  const r = last.getBoundingClientRect();
                  const h = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
                  return {id: last.id, bottom: Math.round(r.bottom), lim: innerHeight - 20, hitOk: !!h && (last === h || last.contains(h))};
                }""")
                self.require(bb is None or (bb["bottom"] <= bb["lim"] and bb["hitOk"]),
                             f"bottom button inside settings sheet under gesture bar: {bb}")
                # 回到顶部并真点遮罩空白处关闭
                page.evaluate("() => { document.getElementById('player-sheet').scrollTop = 0; }")
                page.wait_for_timeout(150)
                pos = page.evaluate("""() => {
                  const r = document.getElementById('player-sheet').getBoundingClientRect();
                  const limB = innerHeight - 20;
                  return {x: Math.max(2, Math.round(r.left / 2)), y: Math.round((r.top + Math.min(r.bottom, limB)) / 2),
                    left: Math.round(r.left), top: Math.round(r.top)};
                }""")
                page.touchscreen.tap(pos["x"], pos["y"])
                page.wait_for_timeout(300)
                closed = page.evaluate("() => document.getElementById('sheet-overlay').classList.contains('hidden')")
                self.require(closed, "tapping settings backdrop via touch did not close settings sheet")
                return f"dock.bottom={d['dockBottom']} (vh-20), toastBottom={t['bottom']}<dockTop={t['dockTop']}, menuAboveDock={mm['mBottom']}, sheet[{res}, bottomBtn={bb and bb['id']}]"

            ck("0.9.3触屏① --sab底部安全链：底坞/芯片真点、抽屉不压底坞、Toast浮在底坞上、设置弹窗避手势区且真点遮罩可关", ck_bottom_safe_and_toast)

            def player_bar_shown():
                return page.evaluate("() => { const b = document.getElementById('player-bar'); return !b.classList.contains('hidden') && getComputedStyle(b).display !== 'none' && b.getBoundingClientRect().height > 10; }")

            def expand_bar_to_window_real():
                # 底部条模式真实用户切回窗口：点底部条上的「展开为窗口组件」#pb-expand
                self.require(player_bar_shown(), "expected bottom player-bar shown before tapping #pb-expand")
                hit_ok("#pb-expand", "#pb-expand 展开为窗口按钮")
                tap("#pb-expand")
                page.wait_for_timeout(500)
                self.require(not player_bar_shown(), "#player-bar still shown after tapping #pb-expand")
                focus_mod("play")

            def ck_player_bar_sab_chain():
                focus_mod("browse")
                page.evaluate(f"() => App.browse('local:{music_dir}')")
                page.wait_for_timeout(500)
                tap("#browse-seg-files")
                page.wait_for_selector("#view1 .item.file .name", state="visible", timeout=6000)
                page.locator("#view1 .item.file .name").first.tap()
                page.wait_for_timeout(1100)
                if player_bar_shown():
                    expand_bar_to_window_real()
                else:
                    focus_mod("play")
                details = []
                for view in ["bar-wave", "bar-title"]:
                    if player_bar_shown():
                        expand_bar_to_window_real()
                    tap("#pf-view")
                    page.wait_for_selector("#pf-view-menu:not(.hidden)", state="visible", timeout=4000)
                    tap(f'[data-playview="{view}"]')
                    page.wait_for_selector("#player-bar:not(.hidden)", state="visible", timeout=5000)
                    page.wait_for_timeout(700)
                    info = page.evaluate("""() => {
                      const bar = document.getElementById('player-bar');
                      const br = bar.getBoundingClientRect();
                      const dr = document.getElementById('phone-module-dock').getBoundingClientRect();
                      const tog = document.getElementById('pb-toggle').getBoundingClientRect();
                      const seek = document.getElementById('pb-seek').getBoundingClientRect();
                      const hTog = document.getElementById('pb-toggle');
                      const hitTog = document.elementFromPoint((tog.left + tog.right) / 2, (tog.top + tog.bottom) / 2);
                      const hitSeek = document.elementFromPoint(seek.left + seek.width / 2, seek.top + seek.height / 2);
                      return {barBottom: Math.round(br.bottom), barTop: Math.round(br.top), dockBottom: Math.round(dr.bottom),
                        togBottom: Math.round(tog.bottom), seekBottom: Math.round(seek.bottom), seekH: Math.round(seek.height),
                        lim: innerHeight - 20,
                        togOk: !!hitTog && hTog.contains(hitTog),
                        seekOk: !!hitSeek && (hitSeek.id === 'pb-seek' || hitSeek.contains(document.getElementById('pb-seek')))};
                    }""")
                    self.require(abs(info["barBottom"] - info["lim"]) <= 2,
                                 f"player-bar bottom not flush above gesture bar in {view}: {info}")
                    self.require(info["togBottom"] <= info["lim"] and info["togOk"],
                                 f"pb-toggle under gesture bar in {view}: {info}")
                    if view == "bar-wave":
                        self.require(info["seekH"] > 0 and info["seekBottom"] <= info["lim"] and info["seekOk"],
                                     f"#pb-seek range input under gesture bar in bar-wave: {info}")
                    self.require(abs(info["dockBottom"] - info["barTop"]) <= 2 and info["dockBottom"] <= info["barTop"] + 1,
                                 f"dock not flush above player-bar in {view} (gap/overlap): {info}")
                    details.append(f"{view}[barB={info['barBottom']},seekB={info['seekBottom']},dockB={info['dockBottom']},barT={info['barTop']}]")
                expand_bar_to_window_real()
                after = page.evaluate("""() => {
                  const pbHidden = document.getElementById('player-bar').classList.contains('hidden');
                  const d = document.getElementById('phone-module-dock').getBoundingClientRect();
                  return {pbHidden, vh: innerHeight, dockBottom: Math.round(d.bottom), playOpen: !document.getElementById('play-float').classList.contains('hidden')};
                }""")
                self.require(after["pbHidden"] and after["playOpen"] and abs(after["vh"] - after["dockBottom"] - 20) <= 2,
                             f"after #pb-expand returning to window mode dock did not settle back on --sab or play window not open: {after}")
                return " + ".join(details) + f" -> #pb-expand back to window dockBottom={after['dockBottom']}"

            ck("0.9.3触屏② 底部波形/标题播放条及进度条整体避开手势区、底坞零缝贴合、切回窗口模式自动回落至--sab", ck_player_bar_sab_chain)

            def ck_vote_pop_and_pref():
                focus_mod("browse")
                # 确保已发布模型并分析 Touch093Music
                pub = cli.get("/api/preference/models").json().get("publishedModels") or []
                if not pub:
                    for i in range(6):
                        lp = str(music_dir / f"touch093_track_{i:02d}.wav")
                        dp = str(music_dir / f"touch093_track_{i + 8:02d}.wav")
                        cli.post("/api/preference/feedback", json={"path": lp, "action": "like", "rating": 5, "source": "touch093"})
                        cli.post("/api/preference/feedback", json={"path": dp, "action": "dislike", "source": "touch093"})
                    cli.post("/api/preference/train", json={"force": True})
                    for _ in range(120):
                        st_t = cli.get("/api/preference/train/state").json().get("training") or {}
                        if not st_t.get("running"):
                            break
                        time.sleep(0.5)
                    ms = cli.get("/api/preference/models").json().get("models") or []
                    target = next((m for m in ms if m.get("kind") == "main" and m.get("hasWeights")), ms[0] if ms else None)
                    if target:
                        cli.post(f"/api/preference/models/{target['id']}/publish", json={"publish": True})
                r_an = cli.post("/api/preference/analyze", json={"dir": "local:" + str(music_dir), "includeSubdirs": False})
                self.require(r_an.status_code == 200, f"analyze http {r_an.status_code}: {r_an.text[:150]}")
                job = str(r_an.json().get("job") or "")
                for _ in range(120):
                    st_r = cli.get("/api/preference/analysis_state", params={"dir": "local:" + str(music_dir), "job": job}).json()
                    if not st_r.get("running"):
                        break
                    time.sleep(0.4)

                page.evaluate(f"() => {{ App.browse('local:{music_dir}'); }}")
                page.wait_for_timeout(400)
                tap("#browse-seg-pref")
                page.wait_for_function("document.querySelectorAll('#browse-pref-view .pref-result-row').length >= 55", timeout=15000)
                page.evaluate("() => document.querySelectorAll('#browse-pref-view details').forEach(d => { d.open = true; })")
                open_mod("browse")
                focus_mod("browse")
                page.wait_for_timeout(300)

                # 把一个投票芯片定位到靠近底坞上方的位置（下方放不下浮窗），验证浮窗向上避让且不越底坞/手势区
                pos_info = page.evaluate("""() => {
                  const pv = document.getElementById('browse-pref-view');
                  const dock = document.getElementById('phone-module-dock').getBoundingClientRect();
                  const targetBottom = dock.top - 22;
                  const chips = [...pv.querySelectorAll('.pref-vote-chip')];
                  if (!chips.length) return {count: 0};
                  // 二分粗找 scrollTop 使某个 chip 落在 targetBottom 附近
                  const r0 = chips[20] || chips[0];
                  pv.scrollTop = Math.max(0, pv.scrollTop + (r0.getBoundingClientRect().bottom - targetBottom));
                  const pr = pv.getBoundingClientRect();
                  let best = null, bestD = 1e9, bestIdx = 0;
                  chips.forEach((c, i) => {
                    const r = c.getBoundingClientRect();
                    if (r.top < pr.top + 40 || r.bottom > pr.bottom - 8) return;
                    const d = Math.abs(r.bottom - targetBottom);
                    if (d < bestD) { bestD = d; best = c; bestIdx = i; }
                  });
                  if (!best) return {count: chips.length, noneInView: true};
                  const br = best.getBoundingClientRect();
                  return {count: chips.length, idx: bestIdx, chipBottom: Math.round(br.bottom), dockTop: Math.round(dock.top), chipTop: Math.round(br.top)};
                }""")
                self.require(pos_info.get("count", 0) >= 50 and pos_info.get("chipBottom") is not None,
                             f"failed to position vote chip near bottom: {pos_info}")
                page.locator("#browse-pref-view .pref-vote-chip").nth(pos_info["idx"]).tap()
                page.wait_for_selector("#pref-vote-pop:not(.hidden)", state="visible", timeout=4000)
                pop = page.evaluate("""() => {
                  const p = document.getElementById('pref-vote-pop');
                  const r = p.getBoundingClientRect();
                  const d = document.getElementById('phone-module-dock').getBoundingClientRect();
                  return {top: Math.round(r.top), bottom: Math.round(r.bottom), dockTop: Math.round(d.top),
                    lim: Math.min(d.top, innerHeight - 20)};
                }""")
                self.require(pop["bottom"] <= pop["lim"] - 1 and pop["top"] >= 31,
                             f"vote popover extends behind dock/gesture bar or statusbar: {pop}")
                hit_ok("#pref-vote-pop .pref-vote-pop-x", "投票浮窗关闭×")
                tap("#pref-vote-pop .pref-vote-pop-x")
                self.require(page.evaluate("() => document.getElementById('pref-vote-pop').classList.contains('hidden')"),
                             "vote popover did not close after real touch tap on ×")
                # 回顶部真手指滑动回归（专注铺满态）
                res1 = touch_cycle("#browse-pref-view", "铺满喜好分析64首")
                return f"chipBottom={pos_info['chipBottom']} -> popTop={pop['top']},popBottom={pop['bottom']}<=lim{pop['lim']}, closeX OK; {res1}"

            ck("0.9.3触屏③ 投票明细小浮窗贴底坞行点击不被底坞遮挡且×真点可关、64首喜好分析滑到底回顶部", ck_vote_pop_and_pref)

            def ck_library_and_hint():
                open_mod("library")
                focus_mod("library")
                page.wait_for_function("document.querySelectorAll('#lib-list .lib-row').length >= 55", timeout=8000)
                res = touch_cycle("#lib-list", "曲库64首列表")
                # 行内非按钮位置横滑 +45px（< 返回档阈值 ~68px，松手取消不触发返回）
                pt = page.evaluate("""() => {
                  const l = document.getElementById('lib-list');
                  const lr = l.getBoundingClientRect();
                  const row = [...l.querySelectorAll('.lib-row')].find(r => {
                    const b = r.getBoundingClientRect(); return b.top >= lr.top + 5 && b.bottom <= lr.bottom - 10;
                  });
                  const tEl = row.querySelector('.lib-row-title') || row;
                  const tr = tEl.getBoundingClientRect();
                  return {x: Math.round(tr.left + tr.width * 0.5), y: Math.round(tr.top + tr.height * 0.5)};
                }""")
                tstate[0] += 1
                tid = tstate[0]
                cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": pt["x"], "y": pt["y"], "id": tid}]})
                for i in range(1, 10):
                    cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": pt["x"] + i * 5, "y": pt["y"], "id": tid}]})
                    time.sleep(0.024)
                page.wait_for_timeout(60)
                hint = page.evaluate("""() => {
                  const h = document.getElementById('ac2-swipe-hint');
                  if (!h) return {found: false};
                  const r = h.getBoundingClientRect();
                  const cs = getComputedStyle(h);
                  return {found: true, show: h.classList.contains('show'), top: Math.round(r.top), bottom: Math.round(r.bottom),
                    opacity: parseFloat(cs.opacity), z: parseInt(cs.zIndex, 10), text: h.textContent.trim().slice(0, 24)};
                }""")
                cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                page.wait_for_timeout(350)
                self.require(hint["found"] and hint["show"] and hint["top"] >= 31 and hint["opacity"] > 0.5,
                             f"swipe-back hint capsule hidden or inside statusbar while swiping: {hint}")
                self.require(hint["z"] >= 2147483000, f"swipe-back hint z-index below overlays/sheets: {hint}")
                still = page.evaluate("""() => {
                  const w = document.getElementById('fw-library');
                  return {winShown: !!(w && !w.classList.contains('hidden')), rows: document.querySelectorAll('#lib-list .lib-row').length,
                    tf: document.getElementById('lib-list').style.transform || ''};
                }""")
                self.require(still["winShown"] and still["rows"] >= 50, f"small horizontal swipe accidentally triggered back navigation: {still}")
                return f"{res}; swipe hint top={hint['top']} (>=32), text='{hint['text']}', level0 release kept library ({still['rows']} rows)"

            ck("0.9.3触屏④ 曲库64首滑到底回顶部 + 横滑右滑提示胶囊落在状态栏下方且高层级可见、小滑松手不误退", ck_library_and_hint)

            def ck_task_center_and_chip_x():
                # 先收起多余窗口只留 analysis 与 browse 形成分层，再测任务中心触屏滚动链与芯片 × 真点关闭
                page.evaluate("() => { App.openModule('analysis'); WinTiles.setMode('auto'); }")
                page.wait_for_selector("#pref-analysis:not(.hidden)", state="visible", timeout=5000)
                # 关闭非 browse/analysis 的窗口让任务中心在半高分层中也有充足高度
                page.evaluate("""() => {
                  ['library', 'task'].forEach(m => { if (App.closeModule) App.closeModule(m); });
                }""")
                page.wait_for_timeout(400)
                res = touch_cycle("#pref-analysis-body", "任务中心body（半高分层）", min_vis=40)
                page.evaluate("() => { const e = document.getElementById('pref-analysis-body'); e.scrollTop = e.scrollHeight; }")
                page.wait_for_timeout(200)
                hit_ok("#pref-offline-check", "任务中心底部立即检查按钮")
                page.evaluate("() => { document.getElementById('pref-analysis-body').scrollTop = 0; }")
                page.wait_for_timeout(150)
                hit_ok("#pref-analysis-refresh", "任务中心顶部刷新按钮")
                # 用底坞芯片 × 真点关闭 analysis（检验芯片 × 不在手势热区被吞）
                xloc = page.locator('.wt-chip[data-phone-mod="analysis"] [data-wt-close]').first
                page.evaluate("""() => {
                  const x = document.querySelector('.wt-chip[data-phone-mod="analysis"] [data-wt-close]');
                  if (x) x.closest('.wt-chip').scrollIntoView({inline: 'center', block: 'nearest'});
                }""")
                page.wait_for_timeout(150)
                xloc.tap()
                page.wait_for_timeout(300)
                closed = page.evaluate("() => document.getElementById('pref-analysis').classList.contains('hidden')")
                self.require(closed, "analysis window did not close after real touch tap on dock chip ×")
                return f"{res}; bottom bar & top refresh touchable; dock chip × closed analysis window"

            ck("0.9.3触屏⑤ 任务中心分层滚动到底部操作条/回顶刷新可达、底坞芯片×真点关闭窗口", ck_task_center_and_chip_x)

            def ck_menu_open_already_opened_while_focused():
                # 单窗铺满 browse 时，从模块菜单打开已在后台开启（opacity:0）的 library：
                # 按 0.9.1 多窗契约回到多窗总览，library 立即可见可点；同时后台程序化 openModule 不应抢走 focusMod。
                focus_mod("play")
                open_mod("pref")
                focus_mod("library")
                focus_mod("browse")
                self.require(win_open("pref"), "pref should be open in background before programmatic openModule test")
                lib_before = page.evaluate("() => ({open: !document.getElementById('fw-library').classList.contains('hidden'), op: getComputedStyle(document.getElementById('fw-library')).opacity})")
                self.require(lib_before["open"] and float(lib_before["op"]) < 0.1,
                             f"precondition failed: library should be open in background under browse focus: {lib_before}")
                tap("#wt-add")
                page.wait_for_selector('#module-menu [data-mod="library"]', state="visible", timeout=6000)
                tap('#module-menu [data-mod="library"]')
                page.wait_for_timeout(350)
                after_menu = page.evaluate("""() => {
                  const el = document.getElementById('fw-library');
                  const r = el.getBoundingClientRect();
                  const h = document.elementFromPoint(r.left + r.width * 0.5, r.top + r.height * 0.4);
                  return {hidden: el.classList.contains('hidden'), op: parseFloat(getComputedStyle(el).opacity),
                    rect: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)],
                    hitSelf: !!(h && (h === el || el.contains(h))), menuHidden: document.getElementById('module-menu').classList.contains('hidden')};
                }""")
                self.require((not after_menu["hidden"]) and after_menu["op"] > 0.5 and after_menu["hitSelf"] and after_menu["menuHidden"],
                             f"open already-open background module from menu while another is focused still invisible: {after_menu}")
                # 反向验证纯程序化 App.openModule（pref 已在后台开着）不劫持当前 browse 的 focusMod
                focus_mod("browse")
                page.evaluate("() => { App.openModule('pref'); }")
                page.wait_for_timeout(350)
                self.require(is_full("browse"), "programmatic App.openModule('pref') for already-open pref stole focusMod from browse")
                return f"focused browse(op(library)={lib_before['op']}) -> menu tap library visible {after_menu['rect']} hitSelf=True; programmatic openModule keeps browse focus"

            ck("0.9.3触屏⑥ 单窗铺满态下从模块菜单打开另一已开后台窗口回总览立即可见", ck_menu_open_already_opened_while_focused)

            def ck_autonext_quiet_no_focus_steal():
                # 真实自动切歌（App.autoplayNext，与 <audio> ended / 原生 hifi ended 定时器同一入口）：
                # 歌曲必须真的切到下一首，但绝不能把已关闭的 play 播放管理窗弹出，也不能抢走用户正铺满的 browse 窗口。
                open_mod("play")
                focus_mod("browse")
                page.evaluate(f"() => App.browse('local:{music_dir}')")
                page.wait_for_timeout(500)
                tap("#browse-seg-files")
                page.wait_for_selector("#view1 .item.file .name", state="visible", timeout=6000)
                page.locator("#view1 .item.file .name").first.tap(timeout=6000)
                cur0 = ""
                for _ in range(20):
                    page.wait_for_timeout(300)
                    cur0 = page.evaluate("() => (typeof Player !== 'undefined' ? Player.current : '')")
                    if cur0:
                        break
                self.require(bool(cur0), "tap on file row did not start playback (Player.current still empty after 6s)")
                focus_mod("browse")
                # 用底坞芯片 × 真点关闭 play 播放管理窗口（底坞常驻可见，模拟用户听歌时关掉播放窗口）
                page.evaluate("""() => {
                  const x = document.querySelector('.wt-chip[data-phone-mod="play"] [data-wt-close]');
                  if (x) x.closest('.wt-chip').scrollIntoView({inline: 'center', block: 'nearest'});
                }""")
                page.wait_for_timeout(150)
                page.locator('.wt-chip[data-phone-mod="play"] [data-wt-close]').first.tap(timeout=6000)
                page.wait_for_timeout(300)
                play_closed = page.evaluate("() => document.getElementById('play-float').classList.contains('hidden')")
                self.require(play_closed, "play window did not close via dock chip × before auto-next test")
                focus_mod("browse")
                # 连续触发 2 次生产环境 autoplayNext（模拟连续自动切下一首），验证切歌真实发生且不抢焦点
                page.evaluate("() => App.autoplayNext()")
                page.wait_for_timeout(600)
                page.evaluate("() => App.autoplayNext()")
                page.wait_for_timeout(1500)
                st = page.evaluate("""() => ({
                  cur: (typeof Player !== 'undefined' ? Player.current : ''),
                  playHidden: document.getElementById('play-float').classList.contains('hidden'),
                  wtMode: document.getElementById('wt-mode').textContent
                })""")
                self.require(st["cur"] and st["cur"] != cur0,
                             f"autoplayNext did not actually advance to another track: cur0={cur0}, after={st}")
                self.require(st["playHidden"] and is_full("browse") and st["wtMode"] == "多窗总览",
                             f"auto-next stole focus / popped play window over user's focused browse: {st}")
                return f"auto-next advanced track ({str(cur0)[-24:]} -> {str(st['cur'])[-24:]}), play window stayed hidden & browse stayed fullscreen"

            ck("0.9.3触屏⑦ 自动切下一首只换歌不弹播放管理窗不抢用户铺满窗口", ck_autonext_quiet_no_focus_steal)
        finally:
            try:
                cli.post("/api/library/config", json={"dirs": orig_lib_dirs})
                if orig_lib_dirs:
                    cli.post("/api/library/scan", json={})
            except Exception:
                pass
            try:
                now_off = (cli.get("/api/preference/offline/status").json() or {}).get("tasks") or []
                for t in now_off:
                    tid = t.get("id")
                    if tid is not None and tid not in orig_off_ids and t.get("status") != "running":
                        try:
                            cli.post("/api/preference/offline/remove", json={"id": tid})
                        except Exception:
                            pass
            except Exception:
                pass
            try:
                cli.close()
            except Exception:
                pass
            try:
                ctx.close()
            except Exception:
                pass
            try:
                shutil.rmtree(music_dir, ignore_errors=True)
                for sub in added_off_dirs:
                    shutil.rmtree(sub, ignore_errors=True)
            except Exception:
                pass

    def test_mobile_layout(self):
        def run():
            mobile = self.browser.new_context(
                locale="zh-CN", viewport={"width": 390, "height": 844}, device_scale_factor=1
            )
            old_page = self.page
            self.context = mobile
            self.page = mobile.new_page()
            self.page.set_default_timeout(9000)
            self.page.on("console", self._on_console)
            self.page.on("pageerror", self._on_pageerror)
            self.page.goto(self.base + "/?defaults=0", wait_until="load", timeout=20000)
            self.page.wait_for_function("typeof App !== 'undefined'", timeout=15000)
            self.page.wait_for_timeout(800)
            self.page.locator("#btn-player-cfg").click()
            self.page.locator("#player-sheet").wait_for(state="visible", timeout=5000)
            hint = self.page.locator(".lang-hint").inner_text().strip()
            self.require("http://127.0.0.1:8765/" in hint, "hint missing on mobile")
            rect = self.page.locator("#player-sheet").bounding_box()
            self.require(rect and rect["x"] >= -1 and rect["x"] + rect["width"] <= 391,
                        f"settings sheet outside viewport: {rect}")
            self.shot("mobile")
            return f"sheet width {rect['width']:.0f}px"
        self.check("mobile viewport settings fits", run)

    def test_float_queue_controls(self):
        def run():
            ctx = self.browser.new_context(locale="zh-CN", viewport={"width": 390, "height": 844}, device_scale_factor=1)
            page = ctx.new_page()
            page.set_default_timeout(9000)
            page.on("console", self._on_console)
            page.on("pageerror", self._on_pageerror)
            page.goto(self.base + "/?float=1&defaults=0", wait_until="load", timeout=20000)
            page.wait_for_function("typeof App !== 'undefined'", timeout=15000)
            page.wait_for_function("() => App.directories().length > 0", timeout=15000)
            page.wait_for_timeout(500)
            page.evaluate("""async () => {
              const ui = App.directories().find(d => d.name === 'ui');
              if (ui) await App.browse(ui.path);
              const album = App.directories().find(d => d.name === 'Album A');
              if (album) await App.browse(album.path);
            }""")
            page.wait_for_timeout(300)
            calls = page.evaluate("""() => {
              window.__idx = 0; window.__calls = [];
              Object.defineProperty(Player, 'remoteIndex', {configurable: true, get: () => window.__idx});
              Player.hifiActive = () => true;
              Player.queueList = () => ['a.flac', 'b.flac', 'c.flac'];
              Player.playQueueIndex = (i) => { window.__idx = i; window.__calls.push(i); };
              App.playNext(false, {quiet: true});
              App.playPrev({quiet: true});
              return window.__calls;
            }""")
            self.require(calls == [1, 0], f"float prev/next did not step native queue: {calls}")
            after_stop = page.evaluate("""() => {
              Player.hifiActive = () => false;
              Player.queueList = () => ['native-only.flac'];
              return App.playbackQueueList().map(x => x.path || x);
            }""")
            self.require(any('native-only' not in p for p in after_stop) and any('Track One' in p for p in after_stop),
                         f"stopped float still uses stale native queue: {after_stop}")
            ctx.close()
            return f"native queue steps {calls}; stopped list {len(after_stop)} items"
        self.check("float prev/next and stopped directory list", run, "float-queue-controls")

    def test_float_page(self):
        def run():
            ctx = self.browser.new_context(locale="zh-CN", viewport={"width": 390, "height": 844}, device_scale_factor=1)
            page = ctx.new_page()
            page.set_default_timeout(9000)
            page.on("console", self._on_console)
            page.on("pageerror", self._on_pageerror)
            page.goto(self.base + "/?float=1&defaults=0", wait_until="load", timeout=20000)
            page.wait_for_function("typeof App !== 'undefined'", timeout=15000)
            page.wait_for_timeout(1000)
            self.require(page.evaluate("document.body.classList.contains('float-mode')"), "float mode class missing")
            box = page.evaluate("""() => {
              const w = document.querySelector('#play-float').getBoundingClientRect();
              return {w: w.width, h: w.height, iw: innerWidth, ih: innerHeight,
                      head: !!document.querySelector('#pf-head'),
                      workbench: getComputedStyle(document.querySelector('.app')).display};
            }""")
            self.require(abs(box["w"] - box["iw"]) <= 2 and abs(box["h"] - box["ih"]) <= 2,
                         f"float play window does not fill overlay: {box}")
            self.require(box["head"], "play header missing in float mode")
            self.require(box["workbench"] == "none", f"workbench still visible in float mode: {box}")
            q = page.evaluate("""() => {
              const q = document.querySelector('#pf-queue');
              const s = document.querySelector('#pf-sf-sec');
              if (!q || !s) return null;
              const qr = q.getBoundingClientRect(), sr = s.getBoundingClientRect();
              return {qdisp: getComputedStyle(q).display, sdisp: getComputedStyle(s).display,
                      qh: qr.height, sh: sr.height, qtop: qr.top, stop: sr.top};
            }""")
            self.require(q and q["qdisp"] != "none" and q["qh"] >= 40,
                         f"queue list missing in float mode: {q}")
            self.require(q["sdisp"] != "none" and q["sh"] >= 80,
                         f"embedded spectrum missing in float mode: {q}")
            self.require(q["qtop"] < q["stop"], f"queue should sit above spectrum: {q}")
            cv = page.evaluate("""() => { const c = document.querySelector('#sf-canvas');
              const r = c.getBoundingClientRect(); const b = document.querySelector('#spectrum-float');
              return {cw: r.width, ch: r.height, display: getComputedStyle(b).display}; }""")
            self.require(cv["display"] != "none" and cv["cw"] >= 100 and cv["ch"] >= 100,
                         f"embedded spectrum canvas collapsed in float mode: {cv}")
            nav = page.evaluate("""async () => {
              const start = App.path;
              const dirs = App.directories ? App.directories() : [];
              let opened = false;
              if (dirs[0]) opened = await App.browse(dirs[0].path);
              return {start, dirCount: dirs.length, opened,
                      now: App.path, parent: App.currentParent ? App.currentParent() : ''};
            }""")
            self.require(nav["dirCount"] > 0 and nav["opened"] and nav["now"] != nav["start"],
                         f"float play manager cannot browse/open folders: {nav}")
            self.require(bool(nav["parent"]), f"float play manager cannot go to parent dir: {nav}")
            b = page.evaluate("""() => {
              const h = document.querySelector('#pf-head').getBoundingClientRect();
              const m = document.querySelector('#pf-min').getBoundingClientRect();
              return {headRight: h.right, btnRight: m.right};
            }""")
            self.require(b["headRight"] - b["btnRight"] <= 10, f"min button not right aligned in float: {b}")
            ctx.close()
            return "float page: only play manager, fills overlay"
        self.check("float page runs play manager only", run)

    def test_float_handoff(self):
        def run():
            ctx = self.browser.new_context(locale="zh-CN", viewport={"width": 390, "height": 844}, device_scale_factor=1)
            ctx.add_init_script("""window.AudioCpmNative = {
              floatPlayStatus: () => JSON.stringify({ok:true, permission:true, running:false}),
              floatPlayStart: () => JSON.stringify({ok:true}),
              floatPlayStop: () => JSON.stringify({ok:true})
            };""")
            page = ctx.new_page()
            page.set_default_timeout(9000)
            page.on("console", self._on_console)
            page.on("pageerror", self._on_pageerror)
            page.goto(self.base + "/?defaults=0", wait_until="load", timeout=20000)
            page.wait_for_function("typeof App !== 'undefined'", timeout=15000)
            page.wait_for_timeout(700)
            page.evaluate("App.openModule('play')")
            page.wait_for_timeout(500)
            page.evaluate("document.getElementById('pf-float').click()")
            page.wait_for_timeout(400)
            state = page.evaluate("""() => ({
              handoff: document.body.classList.contains('float-handoff'),
              playHidden: document.getElementById('play-float').classList.contains('hidden'),
              spectrumHidden: document.getElementById('spectrum-float').classList.contains('hidden'),
              freezeApi: typeof App.freezeForFloat
            })""")
            self.require(state["freezeApi"] == "function", "freeze API missing")
            self.require(state["handoff"], f"float handoff did not freeze main app: {state}")
            self.require(state["playHidden"], f"play manager not closed on float start: {state}")
            self.require(state["spectrumHidden"], f"embedded spectrum not closed on float start: {state}")
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            page.wait_for_timeout(250)
            thawed = page.evaluate("document.body.classList.contains('float-handoff')")
            self.require(not thawed, "main app did not thaw after returning")
            ctx.close()
            return "float start freezes main app; return thaws it"
        self.check("float start freezes main app and return thaws", run)

    def test_float_progress(self):
        def run():
            import json, time
            ctx = self.browser.new_context(locale="zh-CN", viewport={"width": 390, "height": 844}, device_scale_factor=1)
            ctx.add_init_script("""window.AudioCpmNative = { spectrum: () => JSON.stringify({ok:true,seq:1,bands:new Array(96).fill(8),levels:new Array(96).fill(20),bars:new Array(48).fill(30),linbars:new Array(48).fill(30),spec:[]}) };""")
            page = ctx.new_page()
            page.set_default_timeout(9000)
            page.on("console", self._on_console)
            page.on("pageerror", self._on_pageerror)
            t0 = time.time()
            page.route("**/api/playback/state", lambda r: r.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": True, "path": "/sdcard/a.flac", "playing": True,
                                 "positionMs": int((time.time() - t0) * 1000), "durationMs": 20000})))
            page.route("**/api/playback/queue/list", lambda r: r.fulfill(
                status=200, content_type="application/json",
                body='{"ok":true,"index":0,"paths":["/sdcard/a.flac"]}'))
            page.goto(self.base + "/?float=1&defaults=0", wait_until="load", timeout=20000)
            page.wait_for_function("typeof App !== 'undefined'", timeout=15000)
            page.wait_for_timeout(900)
            first = float(page.evaluate("document.querySelector('#pf-seek').value"))
            page.wait_for_timeout(1200)
            second = float(page.evaluate("document.querySelector('#pf-seek').value"))
            self.require(second > first, f"float progress bar did not advance: {first} -> {second}")
            ctx.close()
            return f"float progress {first:.1f}s -> {second:.1f}s"
        self.check("float overlay progress advances", run)

    def test_preference_ui(self):
        page = self.page
        fx = self.fx

        def prepare_model():
            # 直接跑 UI 套件时也能自给自足：通过同源 fetch 写入显式评价并训练一次。
            res = page.evaluate("""async (fx) => {
              let st = await (await fetch('/api/preference/state')).json();
              if (!st.model) {
                const post = (url, body) => fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)}).then(r => r.json());
                await post('/api/preference/feedback', {path: fx.pref_like_a, action: 'like', rating: 5, source: 'ui_test'});
                await post('/api/preference/feedback', {path: fx.pref_like_b, action: 'like', rating: 4, source: 'ui_test'});
                await post('/api/preference/feedback', {path: fx.pref_like_c, action: 'like', rating: 5, source: 'ui_test'});
                await post('/api/preference/feedback', {path: fx.pref_like_d, action: 'like', rating: 3, source: 'ui_test'});
                await post('/api/preference/feedback', {path: fx.pref_dislike_a, action: 'dislike', source: 'ui_test'});
                await post('/api/preference/feedback', {path: fx.pref_dislike_b, action: 'dislike', source: 'ui_test'});
                await post('/api/preference/feedback', {path: fx.pref_dislike_c, action: 'dislike', source: 'ui_test'});
                await post('/api/preference/feedback', {path: fx.pref_dislike_d, action: 'dislike', source: 'ui_test'});
                await post('/api/preference/train', {force: true});
                for (let i = 0; i < 120; i++) {
                  const t = await (await fetch('/api/preference/train/state')).json();
                  if (!t.training.running) break;
                  await new Promise(r => setTimeout(r, 150));
                }
                st = await (await fetch('/api/preference/state')).json();
              }
              await PrefUI.refresh();
              return {ok: !!st.model, version: st.model && st.model.version, summary: st.model && st.model.summary};
            }""", fx)
            self.require(res.get("ok") and res.get("version"), f"preference model not prepared: {res}")
            self.require("我目前对你的理解" in (res.get("summary") or ""), f"plain summary missing: {res}")
            return res["version"]

        self.check("preference: prepare local model", prepare_model)

        def bottom_bar_rating_and_dislike():
            page.evaluate("App.setPlayViewMode('bar-wave')")
            page.evaluate("() => PlayMgr.play(%s)" % json.dumps(fx["ui_track1"]))
            page.wait_for_function("() => Player.current && document.getElementById('pb-pref') && document.getElementById('player-bar').classList.contains('hidden') === false", timeout=12000)
            # Track One.flac 只有 2 秒：0.10.0 已修复自然连播，不打暂停的话测试中曲会播完自动切走，
            # 导致后续 dislike / 徽标检查作用到别的曲目。这里先暂停保持 Player.current 固定为目标曲目。
            page.evaluate("() => Player.pause()")
            page.wait_for_timeout(450)
            page.click("#pb-pref")
            page.wait_for_function("() => !document.getElementById('pref-rate-overlay').classList.contains('hidden')", timeout=4000)
            self.require(fx["ui_track1"].replace("local:", "") in page.inner_text("#pref-rate-path"),
                         "rate sheet should show current path")
            page.click('#pref-rate-stars [data-pref-star="3"]')
            page.wait_for_function("() => document.getElementById('pref-rate-overlay').classList.contains('hidden')", timeout=6000)
            lab = page.evaluate("() => PrefUI.labelOf(Player.current)")
            self.require(int(lab.get("rating") or 0) == 3 and not lab.get("disliked"), f"star not saved: {lab}")
            self.require(page.inner_text("#pb-pref").strip() == "★3", f"bottom badge text: {page.inner_text('#pb-pref')}")
            page.click("#pb-pref")
            page.wait_for_function("() => !document.getElementById('pref-rate-overlay').classList.contains('hidden')", timeout=4000)
            page.click("#pref-rate-dislike")
            page.wait_for_function("() => document.getElementById('pref-rate-overlay').classList.contains('hidden')", timeout=6000)
            lab = page.evaluate("() => PrefUI.labelOf(Player.current)")
            self.require(lab.get("disliked") is True and int(lab.get("rating") or 0) == 0, f"dislike not saved: {lab}")
            self.require("disliked" in (page.get_attribute("#pb-pref", "class") or ""), "bottom dislike state missing")
            return "bottom bar sheet: 3 stars -> dislike"

        self.check("preference: bottom bar rating sheet", bottom_bar_rating_and_dislike)

        def play_manager_rating_and_row_badge():
            page.evaluate("App.openModule('play')")
            page.wait_for_function("() => !document.getElementById('play-float').classList.contains('hidden')", timeout=4000)
            # 显式定位回 Track One.flac 并暂停：前序曲目可能在 2 秒音频结束后已自动连播切到别的歌，
            # 不能假设 Player.current 仍停留在上一个测试开头的曲目。
            page.evaluate("() => PlayMgr.play(%s, 0, {quiet: true})" % json.dumps(fx["ui_track1"]))
            page.wait_for_function("() => Player.current && Player.current.indexOf('Track One.flac') >= 0", timeout=8000)
            page.evaluate("() => Player.pause()")
            page.wait_for_timeout(300)
            page.click('#pf-pref-stars [data-pref-star="4"]')
            page.wait_for_function("() => Number(PrefUI.labelOf(Player.current).rating) === 4", timeout=8000)
            self.require(page.inner_text("#pf-pref-dislike").strip() == "不喜欢",
                         f"dislike button should reset: {page.inner_text('#pf-pref-dislike')}")
            page.click("#pf-pref-dislike")
            page.wait_for_function("() => PrefUI.labelOf(Player.current).disliked === true", timeout=8000)
            self.require(page.inner_text("#pf-pref-dislike").strip() == "已不喜欢", "dislike state text missing")
            # 收起到曲库/文件管理可复用的状态：恢复 4 星，用于检查列表行徽标
            page.click("#pf-pref-dislike")
            page.wait_for_function("() => PrefUI.labelOf(Player.current).disliked === false", timeout=8000)
            page.click('#pf-pref-stars [data-pref-star="4"]')
            page.wait_for_function("() => Number(PrefUI.labelOf(Player.current).rating) === 4", timeout=8000)
            page.evaluate("App.openModule('browse')")
            page.evaluate("() => App.browse(%s)" % json.dumps(fx["ui_album_a"]))
            page.wait_for_function("() => App.path && App.path.indexOf('Album A') >= 0", timeout=10000)
            page.wait_for_timeout(600)
            badge = page.evaluate("""() => {
              const el = Array.from(document.querySelectorAll('#view1 [data-pref-badge-path]'))
                .find(x => x.dataset.prefBadgePath.indexOf('Track One.flac') >= 0);
              return el ? el.textContent : '';
            }""")
            self.require(badge.strip() == "★4", f"row badge not updated: {badge!r}")
            return "play manager stars/dislike + file row badge"

        self.check("preference: play manager rating and row badge", play_manager_rating_and_row_badge)

        def batch_confirmation():
            page.evaluate("() => App.browse(%s)" % json.dumps(fx["ui_pref_dir"]))
            page.wait_for_function("() => App.path && App.path.indexOf('Pref Folder') >= 0 && document.querySelectorAll('#view1 .item.file').length >= 3", timeout=10000)
            page.wait_for_timeout(400)
            first = page.locator("#view1 .item.file").first
            target = first.get_attribute("data-path")
            box = first.bounding_box()
            self.require(box is not None, "first file row has no box")
            page.mouse.move(box["x"] + min(120, box["width"] / 3), box["y"] + box["height"] / 2)
            page.mouse.down()
            page.wait_for_timeout(650)
            page.mouse.up()
            page.wait_for_function("() => !document.getElementById('sel-tools').classList.contains('hidden')", timeout=4000)
            page.click("#btn-pref-batch")
            page.wait_for_function("() => !document.getElementById('pref-batch-overlay').classList.contains('hidden')", timeout=4000)
            self.require("1" in page.inner_text("#pref-batch-info"), "batch sheet count mismatch")
            page.click('#pref-batch-choices [data-batch-kind="like"][data-star="5"]')
            self.require(page.is_enabled("#pref-batch-confirm"), "batch confirm button disabled")
            with page.expect_response(lambda r: "/api/preference/feedback" in r.url and r.request.method == "POST", timeout=10000) as resp_info:
                page.click("#pref-batch-confirm")
            resp = resp_info.value
            self.require(resp.status == 200, f"batch HTTP {resp.status}: {resp.text()[:200]}")
            page.wait_for_function("() => document.getElementById('pref-batch-overlay').classList.contains('hidden')", timeout=10000)
            lab = page.evaluate("p => PrefUI.labelOf(p)", target)
            self.require(int(lab.get("rating") or 0) == 5 and not lab.get("disliked"), f"batch rating not saved: {lab}")
            return f"batch 5-star applied to {target.rsplit('/', 1)[-1]}"

        self.check("preference: batch rating requires confirmation", batch_confirmation)

        def training_module():
            page.evaluate("App.openModule('pref')")
            page.wait_for_function("() => !document.getElementById('fw-pref').classList.contains('hidden')", timeout=4000)
            page.wait_for_timeout(500)
            page.wait_for_function("() => (document.getElementById('pref-semantic-debug').textContent || '').indexOf('语义模型') >= 0", timeout=8000)
            counts = page.inner_text("#pref-counts")
            self.require("喜欢" in counts and "不喜欢" in counts and "封存记录" in counts, f"counts missing: {counts}")
            report = page.inner_text("#pref-report")
            self.require("我目前对你的理解" in report, f"summary not shown before train: {report[:80]}")
            # 顶部旧「当前模型 + 独立开始训练/回滚」双轨入口已拆除，统一在「我的模型」里管理
            self.require(page.locator("#pref-train-btn").count() == 0 and page.locator("#pref-rollback-btn").count() == 0,
                         "legacy top-level train/rollback buttons must be removed")
            r_train = page.evaluate("() => fetch('/api/preference/train', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'}).then(r => r.json())")
            self.require(r_train.get("ok") is not False, f"start default main training failed: {r_train}")
            deadline = time.time() + 45
            while time.time() < deadline:
                running = page.evaluate(
                    "() => fetch('/api/preference/train/state').then(r => r.json()).then(j => !!(j.training || {}).running)")
                if not running:
                    break
                time.sleep(0.4)
            self.require(not running, "default main model training should finish within 45s")
            # 若默认主模型尚未发布则发布它，确保后续分析有已发布模型参与投票
            pub_state = page.evaluate("""async () => {
              const r = await fetch('/api/preference/models').then(r => r.json());
              const ms = r.models || [];
              if (!ms.some(m => m.status === 'published')) {
                const target = ms.find(m => m.kind === 'main' && m.trained !== false) || ms[0];
                if (target) {
                  await fetch('/api/preference/models/' + encodeURIComponent(target.id) + '/publish', {
                    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({publish: true})
                  }).then(r => r.json());
                }
              }
              if (typeof bprefLoad === 'function') bprefLoad();
              const after = await fetch('/api/preference/models').then(r => r.json());
              return after.publishedModels || [];
            }""")
            self.require(len(pub_state) >= 1, f"at least one published model after train: {pub_state}")
            page.evaluate("App.openModule('pref')")
            page.wait_for_timeout(600)
            panel_txt = page.inner_text("#fw-pref")
            voters_txt = page.inner_text("#pref-voters")
            self.require("pref-" not in panel_txt and "当前模型" not in panel_txt,
                         f"internal model id or stale '当前模型' leaked: {panel_txt[:160]}")
            self.require(any(m.get("name") and m["name"] in voters_txt for m in pub_state),
                         f"top voters line should list published model names: {voters_txt}")
            report = page.inner_text("#pref-report")
            self.require("我目前对你的理解" in report and "喜欢" in report, f"summary missing after train: {report[:100]}")
            for bad in ("AUC", "损失值", "准确率"):
                self.require(bad not in report, f"technical metric leaked: {bad}")
            page.wait_for_function("""() => {
              const t = document.getElementById('pref-semantic-debug').textContent || '';
              return t.indexOf('语义缓存') >= 0 && t.indexOf('音乐概念') >= 0;
            }""", timeout=8000)
            dbg = page.evaluate("() => document.getElementById('pref-semantic-debug').textContent || ''")
            self.require("语义缓存" in dbg and "音乐概念" in dbg, f"semantic debug text missing: {dbg[:120]}")
            return "unified pool/voters header + named main train + published voters + plain report"

        self.check("preference: standalone training module", training_module)

        def multi_model_manager_and_vote_pop():
            page = self.page
            lib_dir = Path(fx["ui_pref_dir"].replace("local:", ""))
            style_dir = lib_dir.parent / "UI风格歌单"
            src_flacs = sorted([p for p in lib_dir.glob("*.flac") if p.is_file()])[:3]
            self.require(len(src_flacs) == 3, f"need 3 flac fixtures for folder model test, found {len(src_flacs)}")
            # 0.15.0 风格模型训练前要做参考集一致性校验（MusicNN + YAMNet）：3 个夹具音调里 220Hz 与 1800Hz 能通过、440Hz 最容易把两首残留参考集拉到混杂；
            # 本用例验证「排除一首后保留 2 首」的选曲/同步/重训链路，所以固定排除 440Hz 的 Pref Two，保留同风格可过门禁的 Pref One + Pref Three。
            s0_name = "Pref Two.flac"
            self.require(any(p.name == s0_name for p in src_flacs), f"expected Pref Two.flac in UI pref fixtures, got {[p.name for p in src_flacs]}")
            shutil.rmtree(style_dir, ignore_errors=True)
            style_dir.mkdir(parents=True, exist_ok=True)
            for sp in src_flacs:
                shutil.copy2(sp, style_dir / sp.name)
            style_path = str(style_dir.resolve())
            created_ids = []

            WIN_ID = {'browse':'fw-browse','task':'fw-task','tree':'fw-tree','library':'fw-library','pref':'fw-pref',
                      'space':'fw-space','analysis':'pref-analysis','play':'play-float','audio':'audio-float','meta':'meta-float','log':'log-float'}

            def open_mod(mod):
                wid = WIN_ID[mod]
                # 统一真点模块菜单（未开则开、已开则置顶），手机端再确保不被“单窗铺满”遮住
                if page.locator("#module-menu").evaluate("el => el.classList.contains('hidden')"):
                    if page.locator("#wt-add").is_visible():
                        page.locator("#wt-add").click()
                    else:
                        page.locator("#module-fab").click()
                    page.wait_for_timeout(120)
                mi = page.locator('#module-menu [data-mod="%s"]' % mod).first
                mi.wait_for(state="visible", timeout=5000)
                mi.click()
                page.wait_for_function("wid => { const el = document.getElementById(wid); return el && !el.classList.contains('hidden'); }", arg=wid, timeout=8000)
                page.wait_for_timeout(200)
                is_dock = page.evaluate("document.body.classList.contains('wt-dock-on')")
                if is_dock:
                    # 平铺模式下若正处于其他窗口“临时铺满”，点该窗口芯片将它铺到前台方便后续操作
                    mb_txt = page.locator("#wt-mode").inner_text()
                    chip = page.locator('#pd-chips .wt-chip[data-phone-mod="%s"] .wt-chip-focus' % mod)
                    if mb_txt == "多窗总览" and chip.count() and chip.first.is_visible():
                        chip.first.click()
                        page.wait_for_timeout(250)

            def browse_to(target_uri):
                target_local = str(target_uri).replace("local:", "").rstrip("/")
                page.locator("#browse-seg-files").click()
                page.wait_for_timeout(150)
                for _ in range(28):
                    cur_path = page.evaluate("() => { const b = document.getElementById('pb1-crumbs'); return (b && b.dataset.path) || ''; }")
                    cur_local = str(cur_path).replace("local:", "").rstrip("/")
                    if cur_local == target_local:
                        break
                    crumb_locs = page.locator('#pb1-crumbs a.crumb[data-crumb]')
                    crumbs = crumb_locs.evaluate_all("els => els.map(e => e.getAttribute('data-crumb') || '')")
                    best_idx = -1
                    for i, c in enumerate(crumbs):
                        cl = str(c).replace("local:", "").rstrip("/") or "/"
                        if target_local == cl or target_local.startswith(("/" if cl == "/" else cl + "/")):
                            best_idx = i
                    clicked = False
                    if best_idx >= 0:
                        c_local = str(crumbs[best_idx]).replace("local:", "").rstrip("/") or "/"
                        if c_local != cur_local:
                            crumb_locs.nth(best_idx).click()
                            clicked = True
                    if not clicked:
                        next_seg = target_local[len(cur_local) + 1:].split("/")[0] if cur_local else target_local.lstrip("/").split("/")[0]
                        dir_locs = page.locator('#view1 .item.dir[data-dir-path]')
                        dirs = dir_locs.evaluate_all("els => els.map(e => e.getAttribute('data-dir-path') || '')")
                        expect_local = (cur_local.rstrip("/") + "/" + next_seg) if cur_local else ("/" + next_seg)
                        match_i = next((i for i, d in enumerate(dirs) if str(d).replace("local:", "").rstrip("/") == expect_local), -1)
                        if match_i >= 0:
                            dir_locs.nth(match_i).click()
                        else:
                            crumb_locs.first.click()
                    page.wait_for_timeout(240)
                page.wait_for_function("tl => { const b = document.getElementById('pb1-crumbs'); let p = ((b && b.dataset.path) || '').replace('local:', ''); while (p.length > 1 && p.charAt(p.length - 1) === '/') p = p.slice(0, -1); return p === tl; }", arg=target_local, timeout=10000)

            def picker_path_str(p):
                return str(p).replace("local:", "").rstrip("/")

            def picker_crumb_jump(target_plain):
                target_plain = target_plain.rstrip("/") or "/"
                for _ in range(28):
                    vals = page.locator('#ppk-crumb [data-ppk-crumb]').evaluate_all("els => els.map(e => e.getAttribute('data-ppk-crumb') || '')")
                    cur = (vals[-1] if vals else "/").rstrip("/") or "/"
                    if cur == target_plain:
                        return
                    best = -1
                    for i, v in enumerate(vals):
                        vp = v.rstrip("/") or "/"
                        if target_plain == vp or target_plain.startswith(("/" if vp == "/" else vp + "/")):
                            best = i
                    if best >= 0 and ((vals[best].rstrip("/") or "/") != cur):
                        page.locator('#ppk-crumb [data-ppk-crumb]').nth(best).click()
                    else:
                        seg = target_plain[len(cur):].strip("/").split("/")[0]
                        ents = page.locator('.ppk-dir-main[data-ppk-enter]')
                        dvals = ents.evaluate_all("els => els.map(e => e.getAttribute('data-ppk-enter') || '')")
                        want = (cur.rstrip("/") + "/" + seg) if cur != "/" else ("/" + seg)
                        mi = next((i for i, d in enumerate(dvals) if picker_path_str(d) == want), -1)
                        self.require(mi >= 0, f"picker cannot find child dir {want} under {cur}; dirs={dvals}")
                        ents.nth(mi).click()
                    page.wait_for_timeout(280)
                raise AssertionError("picker failed to reach " + target_plain)

            def api_models():
                r = page.request.get(self.base + "/api/preference/models", timeout=20000)
                return r.json().get("models") or []

            def wait_train_idle(timeout_s=90):
                page.wait_for_function("async () => { try { const r = await fetch('/api/preference/train/state'); const d = await r.json(); return !((d.training || {}).running); } catch (e) { return false; } }", timeout=timeout_s * 1000)
                page.wait_for_timeout(350)

            try:
                # 1. 唯一主模型置顶 + 类型筛选芯片真点
                open_mod("pref")
                page.wait_for_selector(".pref-model-item", timeout=12000)
                m_init = page.evaluate("""() => {
                  const cards = Array.from(document.querySelectorAll('.pref-model-item'));
                  const mains = cards.filter(c => c.dataset.modelKind === 'main');
                  const first = cards[0];
                  const delBtn = mains[0] && mains[0].querySelector('[data-model-act="del"]');
                  return {total: cards.length, mainCount: mains.length,
                          firstIsMain: !!(first && first.dataset.modelKind === 'main'),
                          mainTxt: mains[0] ? mains[0].textContent : '',
                          mainHasDel: !!delBtn,
                          mainDelText: delBtn ? delBtn.textContent.trim() : '',
                          mainHasPublish: !!(mains[0] && mains[0].querySelector('[data-model-act="publish"]')),
                          mainTracksBtn: mains[0] && mains[0].querySelector('[data-model-act="tracks"]') ? mains[0].querySelector('[data-model-act="tracks"]').textContent : ''};
                }""")
                self.require(m_init["mainCount"] == 1 and m_init["firstIsMain"], f"exactly one main model and must be first card: {m_init}")
                self.require("品味模型 · 唯一" in m_init["mainTxt"] and m_init["mainHasDel"] and
                             "删除并重新训练" in m_init["mainDelText"] and not m_init["mainHasPublish"],
                             f"main card must show 品味模型·唯一 + 删除并重新训练 and no pause button: {m_init}")
                self.require("查看曲目" in m_init["mainTracksBtn"], f"main card tracks button must be 查看曲目: {m_init}")

                page.locator('#pref-models-kind-filter [data-mf-kind="sub"]').click()
                page.wait_for_timeout(150)
                sub_only = page.evaluate("Array.from(document.querySelectorAll('.pref-model-item')).every(c => c.dataset.modelKind === 'sub')")
                self.require(sub_only, "sub filter must only render sub model cards")
                page.locator('#pref-models-kind-filter [data-mf-kind="main"]').click()
                page.wait_for_timeout(150)
                self.require(page.locator('.pref-model-item[data-model-kind="main"]').count() == 1 and page.locator('.pref-model-item[data-model-kind="sub"]').count() == 0,
                             "main filter must show only the single main card")
                page.locator('#pref-models-kind-filter [data-mf-kind="all"]').click()
                page.wait_for_timeout(150)
                self.check("unique main model pinned first with 品味模型·唯一 badge and kind filters work via real clicks", lambda: "main=1, delete+retrain instead of pause, filters OK")

                # 1b. v7 品味模型：待训练提醒条 + 立即训练按钮 + 「我的风格」图鉴（统一列表 / 星图 / 只改名）
                pend_info = page.evaluate("""() => {
                  const bar = document.querySelector('.pref-pending-bar');
                  const btn = document.querySelector('.pref-model-item[data-model-kind="main"] [data-model-act="clusters"]');
                  return {exists: !!bar, txt: bar ? bar.textContent : '',
                          btn: !!(bar && bar.querySelector('[data-model-act="pendtrain"]')),
                          clusterBtn: !!btn, clusterTxt: btn ? btn.textContent : ''};
                }""")
                self.require(pend_info["exists"] and pend_info["btn"] and "待训练" in pend_info["txt"],
                             f"pending-train reminder bar with manual train button missing: {pend_info}")
                self.require(pend_info["clusterBtn"] and "我的风格" in pend_info["clusterTxt"],
                             f"main taste model card must expose 我的风格 button: {pend_info}")
                page.locator('.pref-model-item[data-model-kind="main"] [data-model-act="clusters"]').click()
                page.wait_for_selector('#pref-cluster-overlay:not(.hidden) .pref-cluster-card', timeout=6000)
                page.wait_for_timeout(250)
                csheet = page.evaluate("""async () => {
                  const ov = document.getElementById('pref-cluster-overlay');
                  const cards = Array.from(ov.querySelectorAll('.pref-cluster-card'));
                  const r = ov.querySelector('.pref-cluster-sheet').getBoundingClientRect();
                  const cl = await (await fetch('/api/preference/taste/clusters')).json();
                  const btnTxt = Array.from(ov.querySelectorAll('button')).map(b => b.textContent || '').join('|');
                  const names = cards.map(c => (c.querySelector('.pref-cluster-name') || {}).textContent || '');
                  const chips = cards.map(c => (c.querySelector('.pref-cluster-chip') || {}).textContent || '');
                  return {n: cards.length, txt: ov.textContent || '', names: names, chips: chips,
                          tabs: Array.from(ov.querySelectorAll('.pref-style-tab')).map(b => b.textContent),
                          filters: Array.from(ov.querySelectorAll('.pref-style-filter')).map(b => b.textContent),
                          hasOldOps: /选来合并|停用|移出/.test(btnTxt) && !btnTxt.includes('移出视野'),
                          inView: r.left >= -1 && r.right <= innerWidth + 1 && r.top >= -1 && r.bottom <= innerHeight + 2,
                          api: {clusters: (cl.clusters || []).length, likes: (cl.clusters || []).filter(c => c.kind !== 'dislike').length,
                                negs: (cl.clusters || []).filter(c => c.kind === 'dislike').length,
                                looseL: cl.looseLikeCount || 0, looseD: cl.looseDislikeCount || 0,
                                points: ((cl.map || {}).points || []).length}};
                }""")
                api_c = csheet["api"]
                self.require(csheet["n"] == api_c["clusters"] and csheet["n"] >= 1,
                             f"style atlas unified list should render all clusters: {csheet}")
                self.require("我的风格" in csheet["txt"] and "不是两个分区" in csheet["txt"] and
                             "聚类由模型自己决定" in csheet["txt"] and "改名或恢复自动名" in csheet["txt"],
                             f"style atlas copy should explain tendency tags + model-owned clustering: {csheet['txt'][:220]}")
                self.require(csheet["tabs"] == ["列表", "星图"] and len(csheet["filters"]) == 3,
                             f"style atlas should expose 列表/星图 tabs and 全部/偏爱/避雷 filters: {csheet}")
                self.require(not csheet["hasOldOps"],
                             f"old manual cluster operations (merge/disable/remove) must be gone: {csheet['txt'][:400]}")
                self.require(csheet["inView"] and all(not any(ch.isdigit() for ch in n) for n in csheet["names"]),
                             f"style atlas should fit viewport and use natural style names: {csheet}")
                self.require(all(ch in ("偏爱", "避雷") for ch in csheet["chips"]),
                             f"each style card should carry a 偏爱/避雷 tendency chip, not a separate section: {csheet['chips']}")
                if api_c["looseL"] + api_c["looseD"] > 0:
                    self.require("零散收藏" in csheet["txt"] and "个体记忆" in csheet["txt"],
                                 f"style atlas should explain loose individual anchors: {csheet['txt'][:300]}")
                # 倾向筛选 + 星图
                if api_c["likes"]:
                    page.locator('#pref-cluster-overlay .pref-style-filter[data-kind="like"]').click()
                    page.wait_for_timeout(150)
                    n_like = page.locator('#pref-cluster-overlay .pref-cluster-card').count()
                    self.require(n_like == api_c["likes"], f"like filter should show only like-tendency styles: {n_like} vs {api_c['likes']}")
                if api_c["negs"]:
                    page.locator('#pref-cluster-overlay .pref-style-filter[data-kind="dislike"]').click()
                    page.wait_for_timeout(150)
                    n_neg = page.locator('#pref-cluster-overlay .pref-cluster-card').count()
                    self.require(n_neg == api_c["negs"], f"dislike filter should show only dislike-tendency styles: {n_neg} vs {api_c['negs']}")
                else:
                    page.locator('#pref-cluster-overlay .pref-style-filter[data-kind="dislike"]').click()
                    page.wait_for_timeout(120)
                    self.require(page.locator('#pref-cluster-overlay .pref-style-empty').count() == 1,
                                 "empty dislike filter should explain instead of faking clusters")
                page.locator('#pref-cluster-overlay .pref-style-filter[data-kind="all"]').click()
                page.wait_for_timeout(120)
                page.locator('#pref-cluster-overlay .pref-style-tab[data-view="map"]').click()
                page.wait_for_selector('#pref-style-map', timeout=3000)
                page.wait_for_timeout(300)
                map_info = page.evaluate("""() => {
                  const cv = document.getElementById('pref-style-map');
                  if (!cv) return {ok: false};
                  const r = cv.getBoundingClientRect();
                  const ctx = cv.getContext('2d');
                  let painted = 0;
                  try {
                    const data = ctx.getImageData(0, 0, cv.width, cv.height).data;
                    for (let i = 3; i < data.length; i += 4) if (data[i] > 0) painted++;
                  } catch (e) {}
                  const legend = (document.querySelector('.pref-style-map-legend') || {}).textContent || '';
                  const looseT = document.getElementById('pref-style-show-loose');
                  return {ok: true, w: r.width, h: r.height, inView: r.left >= -1 && r.right <= innerWidth + 1 &&
                          r.top >= -1 && r.bottom <= innerHeight + 2, painted: painted, legend: legend,
                          hasLooseToggle: !!looseT, cvW: cv.clientWidth};
                }""")
                self.require(map_info.get("ok") and map_info["w"] > 150 and map_info["h"] > 150 and map_info["inView"],
                             f"style map canvas should be visible inside viewport: {map_info}")
                self.require(map_info["painted"] > 500 and "节点越近，听感越像" in map_info["legend"],
                             f"style map should be painted with distance legend: {map_info}")
                if api_c["looseL"] + api_c["looseD"] > 0:
                    self.require(map_info["hasLooseToggle"] and map_info["painted"] > 0,
                                 f"loose anchors toggle should appear when loose tracks exist: {map_info}")
                # 点星图节点 → 底部出现对应风格详情卡
                page.evaluate("""async () => {
                  const cl = await (await fetch('/api/preference/taste/clusters')).json();
                  const p = ((cl.map || {}).points || [])[0];
                  window.__uiMapPick = p;
                }""")
                pick = page.evaluate("() => window.__uiMapPick")
                if pick:
                    W = page.evaluate("() => document.getElementById('pref-style-map').clientWidth")
                    px = 46 + float(pick["x"]) * (W - 92)
                    py = 46 + float(pick["y"]) * (300 - 92)
                    page.locator('#pref-style-map').click(position={"x": px, "y": py})
                    page.wait_for_timeout(200)
                    detail = page.evaluate("""() => {
                      const d = document.getElementById('pref-style-map-detail');
                      const card = d ? d.querySelector('.pref-cluster-card') : null;
                      return {hasCard: !!card, txt: d ? d.textContent : '',
                              name: card ? ((card.querySelector('.pref-cluster-name') || {}).textContent || '') : ''};
                    }""")
                    self.require(detail["hasCard"] and detail["name"] == pick["name"],
                                 f"clicking a map node should show that style's detail card: pick={pick} detail={detail}")
                # 管理只允许改名 / 恢复自动名（真实点击走通）
                page.locator('#pref-cluster-overlay .pref-style-tab[data-view="list"]').click()
                page.wait_for_timeout(150)
                first_card = page.locator('#pref-cluster-overlay .pref-style-card').first
                auto_name = first_card.locator('.pref-cluster-name').inner_text()
                first_card.locator('[data-cact="rename"]').click()
                page.wait_for_selector('#pref-cluster-rename-input', timeout=2000)
                page.locator('#pref-cluster-rename-input').fill("夜色温柔")
                page.locator('#pref-cluster-overlay [data-cact="rename-save"]').click()
                page.wait_for_function("""() => {
                  const n = document.querySelector('#pref-cluster-overlay .pref-style-card .pref-cluster-name');
                  return n && n.textContent === '夜色温柔';
                }""", timeout=2500)
                renamed = page.evaluate("""() => {
                  const ov = document.getElementById('pref-cluster-overlay');
                  const card = Array.from(ov.querySelectorAll('.pref-style-card')).find(c =>
                    ((c.querySelector('.pref-cluster-name') || {}).textContent || '') === '夜色温柔');
                  return !!card && !!(card.querySelector('[data-cact="reset-name"]'));
                }""")
                self.require(renamed, "renamed style should expose 恢复自动名 button")
                page.locator('#pref-cluster-overlay .pref-style-card [data-cact="reset-name"]').click()
                page.wait_for_function("""(auto) => {
                  const names = Array.from(document.querySelectorAll('#pref-cluster-overlay .pref-style-card .pref-cluster-name')).map(n => n.textContent);
                  return names.indexOf(auto) >= 0 && names.indexOf('夜色温柔') < 0;
                }""", arg=auto_name, timeout=2500)
                page.locator('#pref-cluster-overlay [data-cact="close"]').click()
                page.wait_for_selector("#pref-cluster-overlay", state="hidden", timeout=3000)
                self.check("taste model panel: pending reminder + 我的风格 atlas (list/map/filter/rename-reset, no manual merge)",
                           lambda: f"cards={csheet['n']} points={api_c['points']} loose={api_c['looseL']}+{api_c['looseD']}")

                # 2. 全屏选曲页：层级最顶、全选绑定、全选本页、单首排除记忆、取消零副作用
                page.locator("#pref-model-add-btn").click()
                page.locator("#pref-model-overlay:not(.hidden)").wait_for(state="visible", timeout=5000)
                page.locator("#pref-model-browse-pick").click()
                page.locator("#pref-pick-screen:not(.hidden)").wait_for(state="visible", timeout=5000)
                page.wait_for_timeout(300)
                top_ok = page.evaluate("""() => {
                  const sc = document.getElementById('pref-pick-screen');
                  const sr = sc.getBoundingClientRect();
                  const done = document.getElementById('ppk-done');
                  const dr = done.getBoundingClientRect();
                  const hit = document.elementFromPoint(dr.left + dr.width / 2, dr.top + dr.height / 2);
                  return {inViewport: sr.left >= -1 && sr.right <= window.innerWidth + 1 && sr.top >= -1 && sr.bottom <= window.innerHeight + 1,
                          doneClickable: !!(hit && (done === hit || done.contains(hit) || sc.contains(hit)))};
                }""")
                self.require(top_ok["inViewport"] and top_ok["doneClickable"], f"full-screen picker must be on top and inside viewport: {top_ok}")

                picker_crumb_jump(style_path)
                page.locator("#ppk-bind-cur").click()
                page.wait_for_function("document.getElementById('ppk-sel-tab-n').textContent.trim() === '3'", timeout=10000)
                self.require("3" in page.locator("#ppk-done").text_content(), "done button must show 3 selected songs after binding folder")

                file_boxes = page.locator(".ppk-file-check[data-ppk-file]")
                fvals = file_boxes.evaluate_all("els => els.map(e => e.getAttribute('data-ppk-file') || '')")
                idx_ex = next((i for i, v in enumerate(fvals) if v.endswith("/" + s0_name)), -1)
                self.require(idx_ex >= 0, f"picker must list {s0_name}: {fvals}")
                file_boxes.nth(idx_ex).click()
                page.wait_for_function("document.getElementById('ppk-sel-tab-n').textContent.trim() === '2'", timeout=10000)
                page.locator('[data-ppk-tab="selected"]').click()
                page.wait_for_selector("#ppk-selected-pane:not(.hidden)", state="visible", timeout=3000)
                page.wait_for_function("document.querySelectorAll('.ppk-sel-row').length === 2", timeout=10000)
                sel_summary = page.locator("#ppk-sel-summary").text_content()
                self.require("合计 2 首" in sel_summary and "手动排除 1 首" in sel_summary, f"selected summary wrong: {sel_summary}")
                page.locator('[data-ppk-tab="folders"]').click()
                page.locator("#ppk-all-page").click()
                page.wait_for_function("document.getElementById('ppk-sel-tab-n').textContent.trim() === '3'", timeout=10000)
                file_boxes = page.locator(".ppk-file-check[data-ppk-file]")
                idx_ex2 = next(i for i in range(file_boxes.count()) if (file_boxes.nth(i).get_attribute("data-ppk-file") or "").endswith("/" + s0_name))
                file_boxes.nth(idx_ex2).click()
                page.wait_for_function("document.getElementById('ppk-sel-tab-n').textContent.trim() === '2'", timeout=10000)

                page.locator("#ppk-done").click()
                page.wait_for_selector("#pref-pick-screen", state="hidden", timeout=5000)
                page.locator("#pref-model-overlay:not(.hidden)").wait_for(state="visible", timeout=5000)
                auto_name = page.locator("#pref-model-name").input_value()
                self.require(len(auto_name.strip()) >= 1, "finishing picker should auto-fill folder-based model name")
                page.wait_for_function("document.getElementById('pref-model-merge-sum').textContent.indexOf('合并后共 2 首') >= 0", timeout=10000)
                merge_txt = page.locator("#pref-model-merge-sum").text_content()
                self.require("已排除 1 首" in merge_txt and page.locator("#pref-model-folder-count").text_content().strip() == "1 个",
                             f"editor merge summary must show 2 merged / 1 excluded / 1 bound folder: {merge_txt}")

                page.locator("#pref-model-browse-pick").click()
                page.locator("#pref-pick-screen:not(.hidden)").wait_for(state="visible", timeout=5000)
                picker_crumb_jump(style_path)
                page.wait_for_function("(name) => Array.from(document.querySelectorAll('.ppk-file-check')).some(c => (c.getAttribute('data-ppk-file')||'').endsWith(name))", arg=s0_name, timeout=8000)
                ex_state = page.evaluate("""(name) => {
                  const cs = Array.from(document.querySelectorAll('.ppk-file-check'));
                  const t = cs.find(c => (c.getAttribute('data-ppk-file')||'').endsWith(name));
                  const others = cs.filter(c => !(c.getAttribute('data-ppk-file')||'').endsWith(name));
                  return {found: !!t, exChecked: t ? t.checked : null, othersAllChecked: others.every(c => c.checked)};
                }""", s0_name)
                self.require(ex_state["found"] and ex_state["exChecked"] is False and ex_state["othersAllChecked"], f"excluded song must stay unchecked on reopen: {ex_state}")
                page.locator("#ppk-cancel").click()
                page.wait_for_selector("#pref-pick-screen", state="hidden", timeout=5000)
                page.wait_for_function("document.getElementById('pref-model-merge-sum').textContent.indexOf('合并后共 2 首') >= 0", timeout=10000)
                self.check("full-screen folder picker: bind/all-page/single-exclude memory/cancel & topmost layering", lambda: "exclusion memory preserved, picker topmost")

                # 3. 保存即自动训练、训完自动参与打分（去掉手动发布门槛）
                page.fill("#pref-model-name", "UI 风格口味")
                page.locator("#pref-model-confirm").click()
                page.wait_for_selector("#pref-model-overlay", state="hidden", timeout=10000)
                add_hit_ok = page.evaluate("""() => {
                  const b = document.getElementById('pref-model-add-btn');
                  b.scrollIntoView({block: 'center'});
                  const r = b.getBoundingClientRect();
                  const h = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                  return !!(h && (h === b || b.contains(h)));
                }""")
                self.require(add_hit_ok, "training module must remain interactive (not blocked/pinned) right after launching training")
                wait_train_idle(90)
                card = page.locator('.pref-model-item[data-model-kind="sub"]', has_text="UI 风格口味").first
                card.wait_for(state="visible", timeout=10000)
                page.wait_for_function("""(nm) => {
                  const c = Array.from(document.querySelectorAll('.pref-model-item')).find(x => (x.dataset.modelName || '') === nm);
                  return c && c.textContent.indexOf('参与打分') >= 0 && c.textContent.indexOf('只投 👍') >= 0;
                }""", arg="UI 风格口味", timeout=30000)
                c_txt = card.text_content()
                self.require("绑定歌单文件夹 1 个" in c_txt and "合并曲目 2 首" in c_txt and "不投 👎" in c_txt, f"sub card status/merge info wrong: {c_txt}")
                created_models = [m for m in api_models() if m.get("name") == "UI 风格口味"]
                self.require(len(created_models) == 1 and created_models[0]["status"] == "published" and created_models[0]["hasWeights"] is True,
                             f"model must auto-publish to voting right after training: {created_models}")
                mid = int(created_models[0]["id"])
                created_ids.append(mid)
                self.require(len([m for m in api_models() if m.get("kind") != "sub"]) == 1, "creating sub model must never create another main model")

                page.wait_for_function("""(nm) => {
                  const c = Array.from(document.querySelectorAll('.pref-model-item')).find(x => (x.dataset.modelName || '') === nm);
                  const b = c && c.querySelector('[data-model-act="publish"]');
                  return b && !b.disabled;
                }""", arg="UI 风格口味", timeout=30000)
                card.locator('[data-model-act="publish"]').click()
                page.wait_for_function("""(nm) => {
                  const c = Array.from(document.querySelectorAll('.pref-model-item')).find(x => (x.dataset.modelName || '') === nm);
                  const b = c && c.querySelector('[data-model-act="publish"]');
                  return c && c.textContent.indexOf('已暂停打分') >= 0 && b && b.textContent.trim() === '恢复打分';
                }""", arg="UI 风格口味", timeout=15000)
                voters_paused = page.locator("#pref-voters").text_content()
                self.require("UI 风格口味" not in voters_paused, f"paused model must leave scoring banner: {voters_paused}")
                page.wait_for_function("""(nm) => {
                  const c = Array.from(document.querySelectorAll('.pref-model-item')).find(x => (x.dataset.modelName || '') === nm);
                  const b = c && c.querySelector('[data-model-act="publish"]');
                  return b && !b.disabled;
                }""", arg="UI 风格口味", timeout=10000)
                card.locator('[data-model-act="publish"]').click()
                page.wait_for_function("""(nm) => {
                  const c = Array.from(document.querySelectorAll('.pref-model-item')).find(x => (x.dataset.modelName || '') === nm);
                  const b = c && c.querySelector('[data-model-act="publish"]');
                  return c && c.textContent.indexOf('参与打分') >= 0 && b && b.textContent.trim() === '暂停打分';
                }""", arg="UI 风格口味", timeout=15000)
                voters_resumed = page.locator("#pref-voters").text_content()
                self.require("UI 风格口味" in voters_resumed, f"resumed model must join scoring banner: {voters_resumed}")
                self.check("sub model auto-joins voting after training + 暂停打分/恢复打分 toggles voters live", lambda: voters_resumed.strip())

                # 4. 文件夹加曲：同步新曲 + 重新训练自动带上新增歌、跳过排除项；命名搜索筛选
                shutil.copy2(src_flacs[0], style_dir / "ZZExtra1.flac")
                shutil.copy2(src_flacs[0], style_dir / "ZZExtra2.flac")
                page.wait_for_function("""(nm) => {
                  const c = Array.from(document.querySelectorAll('.pref-model-item')).find(x => (x.dataset.modelName || '') === nm);
                  const b = c && c.querySelector('[data-model-act="sync"]');
                  return b && !b.disabled;
                }""", arg="UI 风格口味", timeout=30000)
                card.locator('[data-model-act="sync"]').click()
                page.wait_for_timeout(800)
                wait_train_idle(90)
                page.wait_for_function("""(args) => {
                  return fetch('/api/preference/models').then(r => r.json()).then(d => {
                    const m = (d.models || []).find(x => x.name === args[0]);
                    return !!(m && (m.trainTracks || []).length === args[1] && !(d.training || {}).running);
                  }).catch(() => false);
                }""", arg=["UI 风格口味", 4], timeout=60000)
                m_sync = next(m for m in api_models() if int(m["id"]) == mid)
                names_sync = [os.path.basename((t.get("path") or "").replace("local:", "")) for t in m_sync["trainTracks"]]
                self.require(s0_name not in names_sync and "ZZExtra1.flac" in names_sync and "ZZExtra2.flac" in names_sync and len(names_sync) == 4,
                             f"sync must append new folder songs and keep excluded song out: {names_sync}")

                shutil.copy2(src_flacs[0], style_dir / "ZZExtra3.flac")
                page.wait_for_function("""(nm) => {
                  const c = Array.from(document.querySelectorAll('.pref-model-item')).find(x => (x.dataset.modelName || '') === nm);
                  const b = c && c.querySelector('[data-model-act="train"]');
                  return b && !b.disabled;
                }""", arg="UI 风格口味", timeout=30000)
                card.locator('[data-model-act="train"]').click()
                page.wait_for_timeout(800)
                wait_train_idle(90)
                m_re = next(m for m in api_models() if int(m["id"]) == mid)
                names_re = [os.path.basename((t.get("path") or "").replace("local:", "")) for t in m_re["trainTracks"]]
                self.require(s0_name not in names_re and "ZZExtra3.flac" in names_re and len(names_re) == 5 and m_re["status"] == "published",
                             f"retrain must auto-merge newly added folder songs and still exclude removed one: {names_re}, status={m_re['status']}")
                self.check("submodel folder auto-append on 同步新曲 & 重新训练 with persistent exclusion memory", lambda: f"{len(names_sync)} -> {len(names_re)} songs")

                page.locator("#pref-models-search").fill("UI 风格口味")
                page.wait_for_timeout(150)
                self.require(page.locator(".pref-model-item").count() == 1 and "UI 风格口味" in page.locator(".pref-model-item").first.text_content(),
                             "model name search must isolate target sub model")
                page.locator("#pref-models-search").fill("")
                page.wait_for_timeout(150)

                # 5. 投票打分 + 大拇指票数标签 + 点开浮窗看哪个模型投的 + 文件徽标高对比色
                open_mod("browse")
                browse_to(fx["pref_dir"] + "/like")
                page.locator("#browse-seg-pref").click()
                page.wait_for_timeout(200)
                browse_run = page.locator("#browse-pref-run")
                try:
                    with page.expect_response(lambda r: "/api/preference/analyze" in r.url and r.request.method == "POST", timeout=6000):
                        browse_run.click()
                except Exception:
                    if browse_run.is_visible():
                        browse_run.click()
                page.wait_for_function("() => document.querySelectorAll('.pref-result-row .pref-vote-chip').length >= 1", timeout=120000)
                _t0 = time.time()
                while time.time() - _t0 < 120:
                    try:
                        _cc = page.request.get(self.base + "/api/preference/analysis_cache", params={"dir": fx["pref_dir"] + "/like", "includeSubdirs": "0"}, timeout=15000).json()
                        _st = _cc.get("state") or {}
                        _rows = [r for k in ("liked", "disliked", "uncertain") for r in (_st.get(k) or [])]
                        # 0.15.0 起分析会顺带补算 YAMNet 精细听感画像，耗时略增；必须等全部曲目真正分析完（非 pending 且带 voteDetail），不能把占位行当结果。
                        if len(_rows) >= 3 and all((not r.get("pending")) and r.get("voteDetail") for r in _rows):
                            break
                    except Exception:
                        pass
                    page.wait_for_timeout(500)
                page.wait_for_timeout(400)

                chips_info = page.evaluate("""() => {
                  const chips = Array.from(document.querySelectorAll('.pref-result-row .pref-vote-chip'));
                  return {n: chips.length,
                          bad: chips.map(c => c.textContent.trim()).filter(t => /喜欢|不喜欢|票/.test(t) || !/[👍👎—]/.test(t)),
                          samples: chips.slice(0, 4).map(c => c.textContent.trim())};
                }""")
                self.require(chips_info["n"] >= 1 and not chips_info["bad"], f"vote chips must show only 👍/👎/— + counts: {chips_info}")

                cc = page.request.get(self.base + "/api/preference/analysis_cache", params={"dir": fx["pref_dir"] + "/like", "includeSubdirs": "0"}, timeout=15000).json()
                cstate = cc.get("state") or {}
                crows = (cstate.get("liked") or []) + (cstate.get("disliked") or []) + (cstate.get("uncertain") or [])
                expected_names = sorted(set(str(v.get("name")) for r in crows for v in (r.get("voteDetail") or []) if v.get("name")))
                self.require(len(expected_names) >= 2, f"expected multiple voting models in voteDetail, got {expected_names}")

                page.locator(".pref-result-row .pref-vote-chip").first.click()
                page.wait_for_selector("#pref-vote-pop:not(.hidden)", state="visible", timeout=5000)
                page.wait_for_timeout(200)
                pop = page.evaluate("""() => {
                  const pop = document.getElementById('pref-vote-pop');
                  const r = pop.getBoundingClientRect();
                  const rows = Array.from(pop.querySelectorAll('.pref-vote-model')).map(el => ({
                    name: (el.querySelector('b') || {}).textContent || '',
                    isSub: !!(el.querySelector('i.k-sub')),
                    text: el.textContent || ''
                  }));
                  return {n: rows.length, names: rows.map(x => x.name.trim()), rows,
                          secCount: pop.querySelectorAll('.pref-vote-pop-sec').length,
                          txt: pop.textContent || '',
                          rect: {l: r.left, t: r.top, r: r.right, b: r.bottom, w: innerWidth, h: innerHeight}};
                }""")
                self.require(pop["n"] >= 2 and pop["secCount"] == 3, f"popover should list voter rows in 3 sections (👍/👎/—): {pop}")
                self.require(sorted(pop["names"]) == expected_names, f"popover model names must match actual voting models: pop={sorted(pop['names'])} expected={expected_names}")
                self.require("不喜欢" not in pop["txt"] and "喜欢" not in pop["txt"], f"popover must not use Chinese 喜欢/不喜欢: {pop['txt'][:240]}")
                explain_rows = page.evaluate("""() => Array.from(document.querySelectorAll('#pref-vote-pop .pref-vote-model em.em-explain')).map(e => e.textContent || '')""")
                self.require(len(explain_rows) >= 1 and all("「" in t for t in explain_rows) and
                             all(not re.search(r"%|阈值|维度", t) for t in explain_rows),
                             f"taste model popover should explain with natural style cluster, no technical tokens: {explain_rows}")
                self.require(pop["rect"]["l"] >= -1 and pop["rect"]["t"] >= -1 and pop["rect"]["r"] <= pop["rect"]["w"] + 1 and pop["rect"]["b"] <= pop["rect"]["h"] + 1,
                             f"vote popover must stay inside viewport: {pop['rect']}")
                sub_dislike_rows = [x for x in pop["rows"] if x["isSub"] and "排斥" in x["text"]]
                self.require(len(sub_dislike_rows) == 0, f"sub models must never appear as dislike voters in popover: {sub_dislike_rows}")
                page.locator("#pref-vote-pop .pref-vote-pop-x").click()
                page.wait_for_selector("#pref-vote-pop", state="hidden", timeout=3000)

                page.locator("#browse-seg-files").click()
                page.wait_for_selector('#view1 .pref-row-badge[data-vote-badge="1"]', timeout=15000)
                page.wait_for_timeout(200)
                binfo = page.evaluate("""() => {
                  const bs = Array.from(document.querySelectorAll('#view1 .pref-row-badge[data-vote-badge="1"]'));
                  const bad = bs.map(b => b.textContent.trim()).filter(t => /喜欢|不喜欢|待定/.test(t) || !/^(👍 [0-9]+|👎 [0-9]+|—)$/.test(t));
                  const likeB = bs.find(b => b.classList.contains('like'));
                  const disB = bs.find(b => b.classList.contains('dislike'));
                  return {n: bs.length, bad, likeColor: likeB ? getComputedStyle(likeB).color : null,
                          disColor: disB ? getComputedStyle(disB).color : null};
                }""")
                self.require(binfo["n"] >= 1 and not binfo["bad"], f"file list badges must be 👍 N / 👎 N / — only: {binfo}")
                if binfo["likeColor"]:
                    self.require(binfo["likeColor"] == "rgb(74, 222, 128)", f"like badge must use high-contrast green #4ade80: {binfo}")
                if binfo["disColor"]:
                    self.require(binfo["disColor"] == "rgb(248, 113, 113)", f"dislike badge must use high-contrast coral #f87171: {binfo}")
                page.locator('#view1 .pref-row-badge[data-vote-badge="1"]').first.click()
                page.wait_for_selector("#pref-vote-pop:not(.hidden)", state="visible", timeout=5000)
                page.locator("#pref-vote-pop .pref-vote-pop-x").click()
                page.wait_for_selector("#pref-vote-pop", state="hidden", timeout=3000)
                self.check("model vote results: 👍/👎 counts on chips & badges (#4ade80/#f87171), click opens per-model popover, sub models never dislike", lambda: "badges+popover OK")

                page.locator("#browse-seg-pref").click()
                page.wait_for_selector(".pref-result-row .pref-row-like", timeout=10000)
                page.locator(".pref-result-row .pref-row-like").first.click()
                page.wait_for_selector("#pref-rate-overlay:not(.hidden)", state="visible", timeout=5000)
                page.keyboard.press("Escape")
                page.wait_for_selector("#pref-rate-overlay", state="hidden", timeout=3000)
                page.locator("#browse-seg-files").click()

                # 6. 真点删除测试子模型，主模型仍唯一
                open_mod("pref")
                page.locator("#pref-models-search").fill("UI 风格口味")
                page.wait_for_timeout(200)
                dc = page.locator('.pref-model-item[data-model-name="UI 风格口味"]')
                if dc.count():
                    dc.first.locator('[data-model-act="del"]').click()
                    page.wait_for_timeout(250)
                    dc2 = page.locator('.pref-model-item[data-model-name="UI 风格口味"] [data-model-act="del"]')
                    self.require(dc2.count() > 0 and '确认删除' in (dc2.first.inner_text() or ''), "first del click must show inline confirm label")
                    dc2.first.click()
                    page.wait_for_function("() => !Array.from(document.querySelectorAll('.pref-model-item')).some(c => c.dataset.modelName === 'UI 风格口味')", timeout=10000)
                    if mid in created_ids:
                        created_ids.remove(mid)
                self.require(len([m for m in api_models() if m.get("kind") != "sub"]) == 1, "after deleting sub model there must still be exactly 1 main model")
                page.locator("#pref-models-search").fill("")
                return "unique main + picker exclusion memory + auto-scoring + pause/resume + folder append/retrain + vote popover & badges"
            finally:
                try:
                    ms = api_models()
                    for m in ms:
                        if m.get("kind") == "sub" and (m.get("name") == "UI 风格口味" or int(m.get("id") or 0) in created_ids):
                            try:
                                page.request.delete(self.base + "/api/preference/models/%d" % int(m["id"]), timeout=10000)
                            except Exception:
                                pass
                except Exception:
                    pass
                shutil.rmtree(style_dir, ignore_errors=True)

        self.check("preference: multi-model manager + vote popup", multi_model_manager_and_vote_pop)


        def playback_pause_and_vfx_ui():
            # 1) VFx 面板：真实点击展开、无假开关、可见开关充足、普通开关原地联动不销毁节点、跟随节奏切换后手动滑杆可用、分组折叠与页签互斥
            before_errs = len(self.page_errors)
            if page.locator("#module-menu").evaluate("el => el.classList.contains('hidden')"):
                page.locator("#module-fab").click()
            page.locator('#module-menu [data-mod="play"]').first.click()
            page.wait_for_function("() => { const w = document.getElementById('play-float'); return !!w && !w.classList.contains('hidden'); }", timeout=6000)
            page.wait_for_function("() => !document.getElementById('play-float').classList.contains('pf-idle-dim')", timeout=3000)
            page.evaluate("""() => {
              window.__vfxDiag = {opens: [], clicks: 0};
              const b = document.getElementById('pf-vfx-btn');
              b.addEventListener('click', () => { window.__vfxDiag.clicks++; }, true);
              if (window.VfxPanel && !VfxPanel.__diagWrapped) {
                VfxPanel.__diagWrapped = true;
                const orig = VfxPanel.open;
                VfxPanel.open = function(on) {
                  const r = orig.apply(this, arguments);
                  const s = document.getElementById('pf-vfx-sec');
                  window.__vfxDiag.opens.push({arg: on === undefined ? 'undef' : on, ret: r, hiddenAfter: s ? s.classList.contains('hidden') : null, sw: s ? s.querySelectorAll('.vfx-switch').length : -1, tab: VfxPanel.tab});
                  return r;
                };
              }
            }""")
            vfx_open_now = page.evaluate("() => { const s = document.getElementById('pf-vfx-sec'); return !!(s && !s.classList.contains('hidden')); }")
            if vfx_open_now:
                # 先真点收起，确保从已知的关闭态起步验证一次点击能展开
                page.locator("#pf-vfx-btn").click(timeout=5000)
                page.wait_for_function("() => document.getElementById('pf-vfx-sec').classList.contains('hidden')", timeout=4000)
            page.locator("#pf-vfx-btn").click(timeout=5000)
            try:
                page.wait_for_function("() => { const s = document.getElementById('pf-vfx-sec'); return !!(s && !s.classList.contains('hidden')) && s.querySelectorAll('.vfx-switch').length >= 4; }", timeout=3000)
            except Exception:
                page.locator("#pf-vfx-btn").click(timeout=5000)
                try:
                    page.wait_for_function("() => { const s = document.getElementById('pf-vfx-sec'); return !!(s && !s.classList.contains('hidden')) && s.querySelectorAll('.vfx-switch').length >= 4; }", timeout=8000)
                except Exception as ve:
                    snap = page.evaluate("""() => ({diag: window.__vfxDiag, vfxHidden: document.getElementById('pf-vfx-sec').classList.contains('hidden'),
                      swCount: document.querySelectorAll('#pf-vfx-sec .vfx-switch').length,
                      fxHtmlLen: (document.getElementById('vfx-tab-fx') || {innerHTML: ''}).innerHTML.length,
                      tab: (window.VfxPanel ? VfxPanel.tab : null), vfxOpenNow: """ + ("true" if vfx_open_now else "false") + """})""")
                    raise AssertionError(f"VFx open timeout snapshot: {snap}") from ve
            page.wait_for_timeout(350)
            vfx = page.evaluate("""() => {
              const sec = document.getElementById('pf-vfx-sec');
              const body = document.getElementById('pf-vfx-body') || sec;
              const r = sec.getBoundingClientRect();
              const br = body.getBoundingClientRect();
              const fxPane = document.getElementById('vfx-tab-fx') || sec;
              const sw = Array.from(fxPane.querySelectorAll('.vfx-switch')).filter(x => {
                const b = x.getBoundingClientRect();
                return b.width > 8 && b.height > 8 && b.top >= br.top - 2 && b.bottom <= br.bottom + 2 && b.top >= 0 && b.bottom <= window.innerHeight;
              });
              const advHead = document.querySelector('.vfx-group[data-grp="adv"] .vfx-group-head');
              const shimHead = document.querySelector('.vfx-group[data-grp="shim"] .vfx-group-head');
              return {open: !sec.classList.contains('hidden'), h: r.height, bodyH: br.height,
                      visSwitches: sw.length, totalSw: fxPane.querySelectorAll('.vfx-switch').length,
                      groupCount: fxPane.querySelectorAll('.vfx-group').length,
                      advFakeSwitch: advHead ? advHead.querySelectorAll('.vfx-switch').length : -1,
                      shimRealSwitch: shimHead ? shimHead.querySelectorAll('.vfx-switch').length : -1,
                      activeSf: document.querySelectorAll('#pf-sf-sec .pf-sf-mode[data-sf-mode].active').length,
                      vfxActive: document.getElementById('pf-vfx-btn').classList.contains('active')};
            }""")
            self.require(vfx["open"] and vfx["h"] >= 220 and vfx["bodyH"] >= 170 and vfx["visSwitches"] >= 3 and vfx["totalSw"] >= 5 and vfx["groupCount"] >= 3,
                         f"VFx panel must be tall enough to show multiple groups and >=3 visible switches: {vfx}")
            self.require(vfx["advFakeSwitch"] == 0 and vfx["shimRealSwitch"] == 1,
                         f"adv group must not show fake toggle switch while real group heads keep working switches: {vfx}")
            self.require(vfx["activeSf"] == 0 and vfx["vfxActive"], f"opening VFx must clear spectrum mode active highlight: {vfx}")

            # 普通开关原地同步：light 开关真实点击后 CoverFx.options().fx.light 变化且原 DOM 节点不被重建销毁
            light_cb = page.locator('#vfx-tab-fx input[data-fx="light"]').first
            light_label = page.locator('#vfx-tab-fx label.vfx-switch:has(input[data-fx="light"])').first
            light_label.scroll_into_view_if_needed()
            light_before = page.evaluate("() => CoverFx.options().fx.light !== false")
            before_handle = light_cb.element_handle()
            light_label.click()
            page.wait_for_timeout(250)
            light_after = page.evaluate("() => CoverFx.options().fx.light !== false")
            survived = before_handle.evaluate("(el) => el.isConnected")
            self.require(light_after != light_before and survived, f"toggling light switch must update CoverFx and not rebuild DOM node: {light_before}->{light_after}, connected={survived}")
            light_label.click()  # 还原
            page.wait_for_timeout(150)

            # 「跟随节奏」切换：先真点 shim 分组折叠箭头展开其内容体，再切「跟随节奏」出现手调滑杆
            shim_body = page.locator('.vfx-group[data-grp="shim"] .vfx-group-body').first
            if shim_body.evaluate("el => el.classList.contains('hidden')"):
                shim_caret = page.locator('.vfx-group[data-grp="shim"] .vfx-caret').first
                shim_caret.scroll_into_view_if_needed()
                shim_caret.click()
                page.wait_for_function("() => !document.querySelector('.vfx-group[data-grp=\"shim\"] .vfx-group-body').classList.contains('hidden')", timeout=4000)
            sa1 = page.locator('#vfx-tab-fx label.vfx-switch:has(input[data-fx="shimAuto"])').first
            sa1.scroll_into_view_if_needed()
            auto_before = page.evaluate("() => CoverFx.options().fx.shimAuto !== false")
            sa1.click()
            page.wait_for_timeout(350)
            auto_after = page.evaluate("() => CoverFx.options().fx.shimAuto !== false")
            self.require(auto_after != auto_before, f"shimAuto switch must toggle CoverFx shimAuto: {auto_before}->{auto_after}")
            amt_loc = page.locator('.vfx-group[data-grp="shim"] input[data-shim="amt"]').first
            amt_w = 0
            if not auto_after:
                amt_loc.wait_for(state="visible", timeout=5000)
                amt_w = amt_loc.bounding_box()["width"]
                self.require(amt_w >= 90, f"manual shimmer slider must not be squeezed: width={amt_w}")
            sa2 = page.locator('#vfx-tab-fx label.vfx-switch:has(input[data-fx="shimAuto"])').first
            sa2.scroll_into_view_if_needed()
            sa2.click()
            page.wait_for_timeout(350)
            self.require(page.evaluate("() => CoverFx.options().fx.shimAuto !== false") == auto_before,
                         "restoring shimAuto must restore original CoverFx shimAuto state")

            # 分组折叠箭头真点 + 元素页签切换渲染正常
            caret = page.locator('.vfx-group[data-grp="light"] .vfx-caret').first
            caret.scroll_into_view_if_needed()
            lb_was_hid = page.locator('.vfx-group[data-grp="light"] .vfx-group-body').first.evaluate("el => el.classList.contains('hidden')")
            caret.click()
            page.wait_for_timeout(120)
            lb_now_hid = page.locator('.vfx-group[data-grp="light"] .vfx-group-body').first.evaluate("el => el.classList.contains('hidden')")
            self.require(lb_now_hid != lb_was_hid, "clicking group caret must collapse/expand group body")

            page.locator('[data-vfx-tab="elems"]').click()
            page.wait_for_timeout(250)
            elems_ok = page.evaluate("() => { const t = document.getElementById('vfx-tab-elems'); return !!t && !t.classList.contains('hidden') && t.children.length >= 1; }")
            self.require(elems_ok, "VFx elements tab must render element cards without errors")
            page.locator('[data-vfx-tab="fx"]').click()
            page.wait_for_timeout(200)
            self.require(page.evaluate("() => !document.getElementById('vfx-tab-fx').classList.contains('hidden')"), "switching back to VFx fx tab failed")

            # 点频谱模式按钮互斥收起 VFx，再打开后关闭恢复
            sf_mode = page.locator('#pf-sf-sec .pf-sf-mode[data-sf-mode]').first
            if sf_mode.count() and sf_mode.is_visible():
                sf_mode.click()
                page.wait_for_timeout(200)
            else:
                page.locator("#pf-vfx-btn").click(timeout=5000)
                page.wait_for_timeout(200)
            self.require(page.evaluate("() => document.getElementById('pf-vfx-sec').classList.contains('hidden') && !document.getElementById('pf-vfx-btn').classList.contains('active')"),
                         "switching to spectrum must hide VFx and clear VFx active highlight")
            self.require(len(self.page_errors) == before_errs, f"VFx interaction raised page errors: {self.page_errors[before_errs:]}")

            # 2) 暂停语义（隔离 mock，finally 恢复原 Api，零副作用）：
            #    a) 暂停后 seekRatio 拖动进度条不自动起播/续播；
            #    b) HiFi open 在途期间点暂停，迟到的起播响应绝不能把歌放出来
            res = page.evaluate("""async () => {
              const origPause = Api.playbackPause, origResume = Api.playbackResume;
              const origSeek = Api.playbackSeek, origQueue = Api.playbackQueue, origOpen = Api.playbackOpen;
              const origRoot = Sources.currentRoot;
              let seekPlayCalls = 0, resumeCalls = 0;
              const pauseCalls = [];
              const origAudioPlay = Player.audio.play;
              Player.audio.play = () => { seekPlayCalls++; return Promise.resolve(); };
              Api.playbackPause = () => { pauseCalls.push('pause'); return Promise.resolve({ok:true}); };
              Api.playbackResume = () => { resumeCalls++; return Promise.resolve({ok:true}); };
              Api.playbackSeek = () => Promise.resolve({ok:true});
              try {
                Player.pause();
                Player.seekRatio(0.5);
                Player.audio.play = origAudioPlay;  // 先还原，只保留计数后的状态
                const seekCheck = {seekPlayCalls, resumeCalls};
                // b) 模拟 HiFi 起播接口慢响应（250ms）：起播发出 60ms 后用户点暂停
                Api.playbackQueue = () => new Promise(r => setTimeout(() => r({ok:true}), 250));
                Api.playbackOpen = () => new Promise(r => setTimeout(() => r({ok:true}), 250));
                Sources.currentRoot = () => ({caps: ['hifi_play']});
                const before = pauseCalls.length;
                const p = Player.open(Player.current || '/tmp/uitest_inflight.flac', 0);
                setTimeout(() => Player.pause(), 60);
                await p;
                await new Promise(r => setTimeout(r, 450));
                return {seekCheck, cancelPauses: pauseCalls.length - before,
                        resumeAfterOpen: resumeCalls, isPlaying: Player.isPlaying()};
              } finally {
                Api.playbackPause = origPause; Api.playbackResume = origResume;
                Api.playbackSeek = origSeek; Api.playbackQueue = origQueue; Api.playbackOpen = origOpen;
                Sources.currentRoot = origRoot;
                Player.audio.play = origAudioPlay;
                try { Player.pause(); } catch (_) {}
              }
            }""")
            self.require(res["seekCheck"]["seekPlayCalls"] == 0 and res["seekCheck"]["resumeCalls"] == 0 and
                         res["cancelPauses"] >= 1 and res["resumeAfterOpen"] == 0 and not res["isPlaying"],
                         f"pause intent must win over seekRatio and in-flight open callbacks: {res}")
            return "VFx panel visible/tabs + seek keeps pause + in-flight open cancel"

        self.check("playback: pause intent & VFx panel layout", playback_pause_and_vfx_ui)

        def folder_analysis_both_entries():
            src_dir = Path(fx["ui_pref_dir"].replace("local:", ""))
            nested_dir = src_dir / "Sub Folder"
            nested_dir.mkdir(exist_ok=True)
            shutil.copy2(src_dir / "Pref One.flac", nested_dir / "Nested Deep.flac")
            try:
                page.evaluate("App.openModule('browse')")
                page.evaluate("() => App.browse(%s)" % json.dumps(fx["ui_pref_dir"]))
                page.wait_for_function("() => App.path && App.path.indexOf('Pref Folder') >= 0", timeout=10000)
                page.wait_for_function("() => document.querySelectorAll('#view1 .item.file').length >= 3", timeout=10000)
                page.wait_for_function("() => document.querySelectorAll('#view1 .item.dir[data-dir-path]').length >= 1", timeout=8000)
                page.wait_for_timeout(500)
                before_path = page.evaluate("() => App.path")
                before_rows = page.locator("#view1 .item.file").count()

                # 0) 分段页签：文件默认激活；标题栏/工具栏的重复入口已移除；旧提示文案已删除
                seg = page.evaluate("""() => ({
                  filesActive: document.getElementById('browse-seg-files').classList.contains('active'),
                  prefActive: document.getElementById('browse-seg-pref').classList.contains('active'),
                  oldHeadBtn: !!document.getElementById('fw-browse-pref-head-btn'),
                  oldSortBtn: !!document.getElementById('browse-pref-btn'),
                  oldQueueBtn: !!document.getElementById('browse-pref-queue-btn'),
                  hintEl: !!document.getElementById('browse-seg-hint'),
                  segText: (document.getElementById('browse-seg') || {}).textContent || ''
                })""")
                self.require(seg["filesActive"] and not seg["prefActive"] and
                             not seg["oldHeadBtn"] and not seg["oldSortBtn"] and not seg["oldQueueBtn"],
                             f"browse seg / removed duplicate entries invalid: {seg}")
                self.require(not seg["hintEl"] and "在目录行可直接看到分析状态" not in seg["segText"] and
                             "直接看到分析状态" not in seg["segText"],
                             f"old seg hint text should be removed: {seg}")

                # 1) 目录行第一列放分析状态徽标；未分析默认隐藏（空且不显示），不再出现「未分析」标签
                page.wait_for_timeout(700)
                badge0 = page.evaluate("""() => {
                  const row = document.querySelector('#view1 .item.dir[data-dir-path]');
                  if (!row) return {row: false};
                  const kids = [...row.children];
                  const slot = row.querySelector(':scope > .pref-badge-slot');
                  const b = row.querySelector('.pref-dir-badge');
                  const icon = row.querySelector('.icon');
                  return {
                    row: true,
                    chkFirst: !!kids[0] && kids[0].classList.contains('chk'),
                    slotIndex: slot ? kids.indexOf(slot) : -1,
                    iconIndex: icon ? kids.indexOf(icon) : -1,
                    badgeInSlot: !!(slot && b && slot.contains(b)),
                    text: b ? (b.textContent || '') : 'n/a',
                    display: b ? getComputedStyle(b).display : 'n/a',
                    hidden: b ? !!b.hidden : false,
                    anyBadgeText: [...document.querySelectorAll('#view1 .item.dir .pref-dir-badge')].map(x => (x.textContent || '').trim()),
                    headSlot: !!document.querySelector('#view1 .item.head .pref-badge-slot')
                  };
                }""")
                self.require(badge0.get("row") and badge0["chkFirst"] and badge0["slotIndex"] == 1 and
                             badge0["iconIndex"] >= 2 and badge0["badgeInSlot"] and badge0["text"] == "" and
                             badge0["display"] == "none" and badge0["hidden"] and badge0["headSlot"],
                             f"dir badge should sit in first column and stay hidden when unanalyzed: {badge0}")
                self.require(all(t == "" for t in badge0["anyBadgeText"]),
                             f"unanalyzed dirs must not show any badge text: {badge0['anyBadgeText']}")

                # 2) 分段页签切到「喜好分析」：内联切换、不弹浮窗、不自动分析；只列当前目录
                page.click("#browse-seg-pref")
                page.wait_for_function("() => !document.getElementById('browse-pref-view').classList.contains('hidden')", timeout=5000)
                page.wait_for_function("() => document.getElementById('view1').classList.contains('hidden')", timeout=3000)
                self.require(page.evaluate("() => document.getElementById('pref-analysis').classList.contains('hidden')"),
                             "browse analysis should be inline view, not popup")
                page.wait_for_function("""() => {
                  const s = document.getElementById('browse-pref-status').textContent || '';
                  return s.indexOf('还没有分析结果') >= 0 || s.indexOf('已加载该文件夹') >= 0;
                }""", timeout=10000)
                info = page.evaluate("""() => {
                  const num = id => parseInt((((document.getElementById(id) || {}).textContent || '0').match(/[0-9]+/) || ['0'])[0], 10) || 0;
                  const rows = sel => [...document.querySelectorAll(sel)];
                  return {
                    meta: document.getElementById('browse-pref-meta').textContent || '',
                    status: document.getElementById('browse-pref-status').textContent || '',
                    liked: num('bpv-liked-count'), disliked: num('bpv-disliked-count'), uncertain: num('bpv-uncertain-count'),
                    likedRows: rows('#bpv-liked-list .pref-result-row').length,
                    dislikedRows: rows('#bpv-disliked-list .pref-result-row').length,
                    uncertainRows: rows('#bpv-uncertain-list .pref-result-row').length,
                    pendingRows: rows('#bpv-uncertain-list .pref-row-pending').length,
                    nestedRows: rows('#browse-pref-view .pref-result-row').filter(r => (r.title || '').indexOf('Nested Deep') >= 0).length,
                    uncertainText: document.getElementById('bpv-uncertain-list').innerText || '',
                    tagsText: document.getElementById('browse-pref-tags').innerText || '',
                    sortHidden: document.querySelector('#fw-browse .sortbar').classList.contains('hidden'),
                    segPrefActive: document.getElementById('browse-seg-pref').classList.contains('active')
                  };
                }""")
                self.require(info["sortHidden"] and info["segPrefActive"] and "仅当前目录" in info["meta"] and "不含子目录" in info["meta"],
                             f"analysis view should replace browse list and stay current-folder only: {info}")
                self.require(info["liked"] == 0 and info["disliked"] == 0 and info["uncertain"] == 3 and
                             info["likedRows"] == 0 and info["dislikedRows"] == 0 and
                             info["uncertainRows"] == 3 and info["pendingRows"] == 3 and info["nestedRows"] == 0,
                             f"unanalyzed current folder files should all sit in uncertain as pending (no subdir files): {info}")
                self.require("待分析" in info["uncertainText"] and "待分析" in info["status"] and "3" in info["status"],
                             f"pending hint missing: {info}")
                self.require("分析完成后" in info["tagsText"] or "风格标签" in info["tagsText"],
                             f"empty style tag hint missing: {info['tagsText']}")

                # 3) 显式点「立即分析」才计算，完成后按文件夹保存结果
                with page.expect_response(
                        lambda r: "/api/preference/analyze" in r.url and r.request.method == "POST",
                        timeout=10000) as ari:
                    page.click("#browse-pref-run")
                self.require(ari.value.status == 200, f"inline analyze HTTP {ari.value.status}: {ari.value.text()[:200]}")
                try:
                    req_body = json.loads(ari.value.request.post_data or "{}")
                except Exception:
                    req_body = {}
                self.require(req_body.get("includeSubdirs") is True,
                             f"inline analyze from a folder must default to include subdirs: {req_body}")
                page.wait_for_function("""() => {
                  const m = document.getElementById('browse-pref-meta').textContent || '';
                  const s = document.getElementById('browse-pref-status').textContent || '';
                  return m.indexOf('已分析 3/3') >= 0 && s.indexOf('正在') < 0 && s.indexOf('读取') < 0;
                }""", timeout=45000)
                res = page.evaluate("""() => {
                  const num = id => parseInt((((document.getElementById(id) || {}).textContent || '0').match(/[0-9]+/) || ['0'])[0], 10) || 0;
                  const rows = sel => [...document.querySelectorAll(sel)];
                  const all = rows('#browse-pref-view .pref-result-row');
                  return {
                    meta: document.getElementById('browse-pref-meta').textContent || '',
                    likedRows: rows('#bpv-liked-list .pref-result-row').length,
                    dislikedRows: rows('#bpv-disliked-list .pref-result-row').length,
                    uncertainRows: rows('#bpv-uncertain-list .pref-result-row').length,
                    pendingRows: rows('#bpv-uncertain-list .pref-row-pending').length,
                    likedText: num('bpv-liked-count'), dislikedText: num('bpv-disliked-count'), uncertainText: num('bpv-uncertain-count'),
                    tagButtons: [...document.querySelectorAll('#browse-pref-tags [data-bpv-tag]')].map(b => ({
                      tag: b.dataset.bpvTag || '', text: b.textContent || '', on: b.classList.contains('on')})),
                    rowTagCounts: all.map(r => r.querySelectorAll('.pref-tag').length),
                    hasBpm: /bpm/i.test(document.getElementById('browse-pref-view').innerText || ''),
                    listMaxH: [...document.querySelectorAll('#browse-pref-view .pref-result-list')].map(el => getComputedStyle(el).maxHeight),
                    listOverflowY: [...document.querySelectorAll('#browse-pref-view .pref-result-list')].map(el => getComputedStyle(el).overflowY),
                    pvOverflowY: getComputedStyle(document.getElementById('browse-pref-view')).overflowY,
                    rowH: all.length ? Math.round(all[0].getBoundingClientRect().height) : 0,
                    tagsBar: document.getElementById('browse-pref-tags').innerText || ''
                  };
                }""")
                total_rows = res["likedRows"] + res["dislikedRows"] + res["uncertainRows"]
                total_text = res["likedText"] + res["dislikedText"] + res["uncertainText"]
                self.require(total_rows == 3 and total_text == 3 and res["pendingRows"] == 0 and res["likedRows"] >= 1,
                             f"analyzed inline result mismatch: {res}")
                self.require(len(res["tagButtons"]) >= 2 and res["tagButtons"][0].get("tag") == "" and
                             all(any(ch.isdigit() for ch in b["text"]) for b in res["tagButtons"]),
                             f"tag filter buttons with counts missing: {res['tagButtons']}")
                self.require(all(n >= 1 for n in res["rowTagCounts"]),
                             f"result rows should show natural-language style tags: {res['rowTagCounts']}")
                self.require(not res["hasBpm"], "analysis view must not show BPM")
                self.require("视图：仅当前目录" in res["meta"] and "不含子目录" in res["meta"] and
                             "分析范围：含子目录" in res["meta"],
                             f"analysis view meta should separate view scope and analysis scope: {res['meta']}")
                self.require(all(h == "none" for h in res["listMaxH"]) and
                             all(oy == "visible" for oy in res["listOverflowY"]) and
                             res["pvOverflowY"] in ("auto", "scroll") and 65 <= res["rowH"] <= 74,
                             f"0.9.2 single-scroll contract: inner .pref-result-list must not scroll independently (maxHeight=none, overflowY=visible), outer #browse-pref-view scrolls: {res['listMaxH']} {res['listOverflowY']} rowH={res['rowH']}")
                # 含子目录分析应让子文件夹直接继承结果（含自己的 1 首曲目），而不是漏算子目录
                nested_cache = page.evaluate("""async (dir) => {
                  const r = await fetch('/api/preference/analysis_cache?dir=' + encodeURIComponent(dir) + '&includeSubdirs=0');
                  return r.json();
                }""", "local:" + str(nested_dir))
                nst = nested_cache.get("state") or {}
                nrows = [r for b in ("liked", "disliked", "uncertain") for r in (nst.get(b) or [])]
                self.require(nested_cache.get("hit") is True and nst.get("inheritedName") == "Pref Folder" and
                             nst.get("cached") is True and len(nrows) == 1 and
                             int((nst.get("counts") or {}).get("total") or 0) == 1 and
                             int((nst.get("counts") or {}).get("pending") or 0) == 0,
                             f"subfolder should inherit parent incl-subdir analysis result: hit={nested_cache.get('hit')} counts={nst.get('counts')} name={nst.get('inheritedName')} rows={len(nrows)}")

                # 4) 顶部风格标签按钮筛选 + 取消筛选
                real_btn = next(b for b in res["tagButtons"] if b.get("tag"))
                active_tag = real_btn["tag"]
                page.locator('#browse-pref-tags [data-bpv-tag]').filter(has_text=active_tag).first.click()
                page.wait_for_function("(tag) => { const b = document.querySelector('#browse-pref-tags [data-bpv-tag].on'); return !!(b && b.dataset.bpvTag === tag); }",
                                       arg=active_tag, timeout=3000)
                filt = page.evaluate("""tag => {
                  const rows = [...document.querySelectorAll('#browse-pref-view .pref-result-row')];
                  return {n: rows.length,
                          allMatch: rows.every(r => [...r.querySelectorAll('.pref-tag')].some(x => (x.textContent || '') === tag))};
                }""", active_tag)
                self.require(filt["n"] >= 1 and filt["allMatch"], f"tag filter mismatch for {active_tag}: {filt}")
                page.locator('#browse-pref-tags [data-bpv-tag=""]').click()
                page.wait_for_function("() => document.querySelectorAll('#browse-pref-view .pref-result-row').length === 3", timeout=3000)

                # 4b) 分析视图曲目行：正在播放的行铺波形，点行内横向位置调整进度（与文件管理/曲库一致）
                first_res = page.evaluate("() => { const r = document.querySelector('#browse-pref-view .pref-result-row'); return r ? (r.dataset.prefResultPath || '') : ''; }")
                self.require(bool(first_res), "analysis result rows missing data path")
                page.evaluate("""() => {
                  window.__seekLog = [];
                  window.__playRatioLog = [];
                  if (!window.__origSeekRatio) {
                    window.__origSeekRatio = Player.seekRatio;
                    Player.seekRatio = function(r) { window.__seekLog.push(Number(r)); return window.__origSeekRatio.apply(this, arguments); };
                  }
                  if (!window.__origPlayMgrPlay) {
                    window.__origPlayMgrPlay = PlayMgr.play;
                    PlayMgr.play = function(p, ratio) { window.__playRatioLog.push({p: String(p || ''), ratio: Number(ratio) || 0});
                      return window.__origPlayMgrPlay.apply(this, arguments); };
                  }
                }""")
                page.evaluate("p => PlayMgr.play(p)", first_res)
                page.wait_for_function("""() => {
                  const r = document.querySelector('#browse-pref-view .pref-result-row.playing');
                  return !!(r && r.querySelector('.row-wave .rw-hi'));
                }""", timeout=12000)
                wave_state = page.evaluate("""() => {
                  const r = document.querySelector('#browse-pref-view .pref-result-row.playing');
                  const w = r.querySelector('.row-wave');
                  const cs = getComputedStyle(w);
                  return {path: r.dataset.prefResultPath || '', w: Math.round(r.getBoundingClientRect().width),
                          wi: Math.round(w.getBoundingClientRect().width),
                          pos: cs.position, pe: cs.pointerEvents};
                }""")
                self.require(wave_state["w"] > 100 and wave_state["wi"] >= wave_state["w"] - 2 and
                             wave_state["pos"] == "absolute" and wave_state["pe"] == "none",
                             f"playing result row should be covered by row waveform: {wave_state}")
                row_loc = page.locator("#browse-pref-view .pref-result-row.playing").first
                rbox = row_loc.bounding_box()
                self.require(rbox and rbox["width"] > 100, f"result row bbox invalid: {rbox}")
                page.evaluate("() => window.__seekLog.splice(0)")
                row_loc.click(position={"x": int(rbox["width"] * 0.62), "y": int(rbox["height"] * 0.5)})
                page.wait_for_timeout(450)
                seek_log = page.evaluate("() => window.__seekLog.slice()")
                self.require(len(seek_log) >= 1 and 0.5 <= float(seek_log[-1]) <= 0.75,
                             f"clicking playing result row should seek by horizontal ratio: {seek_log}")
                # 点击另一首曲目行：按相同横向比例起播
                other = page.evaluate("""p => {
                  const r = [...document.querySelectorAll('#browse-pref-view .pref-result-row')].find(x => (x.dataset.prefResultPath || '') !== p);
                  return r ? r.dataset.prefResultPath : '';
                }""", first_res)
                self.require(bool(other), "need a second result row to verify play-from-ratio")
                page.evaluate("() => window.__playRatioLog.splice(0)")
                other_loc = page.locator('#browse-pref-view .pref-result-row[data-pref-result-path="%s"]' % other.replace("\\", "\\\\").replace('"', '\\"'))
                obox = other_loc.bounding_box()
                self.require(obox and obox["width"] > 100, f"second result row bbox invalid: {obox}")
                other_loc.click(position={"x": int(obox["width"] * 0.4), "y": int(obox["height"] * 0.5)})
                page.wait_for_timeout(500)
                plog = page.evaluate("() => window.__playRatioLog.slice()")
                hitp = [x for x in plog if x.get("p") == other]
                self.require(len(hitp) >= 1 and 0.3 <= float(hitp[0].get("ratio") or 0) <= 0.55,
                             f"clicking another result row should start playback at clicked ratio: {plog}")

                # 5) 返回文件：不改变当前路径/文件列表，可再次切回且直接读缓存不重算
                page.click("#browse-seg-files")
                page.wait_for_function("() => !document.getElementById('view1').classList.contains('hidden') && document.getElementById('browse-pref-view').classList.contains('hidden')", timeout=3000)
                self.require(page.evaluate("() => App.path") == before_path, "analysis changed App.path")
                # 5b) 回到文件列表：模型评分结果一律用大拇指+票数（👍 N / 👎 N / —），点击可看各模型明细；配色高对比
                page.wait_for_function("""() => {
                  const rows = [...document.querySelectorAll('#view1 .item.file')];
                  if (rows.length < 3) return false;
                  return rows.every(r => {
                    const el = r.querySelector('.pref-badge-slot .pref-row-badge');
                    if (!el) return false;
                    const t = (el.textContent || '').trim();
                    return /^(👍 [0-9]+|👎 [0-9]+|—)$/.test(t);
                  });
                }""", timeout=8000)
                badges = page.evaluate("""() => {
                  const rows = [...document.querySelectorAll('#view1 .item.file')];
                  return rows.map(r => {
                    const slot = r.querySelector(':scope > .pref-badge-slot');
                    const el = r.querySelector('.pref-badge-slot .pref-row-badge');
                    const kids = [...r.children].filter(x => !x.classList.contains('row-wave'));
                    const path = el ? (el.dataset.prefBadgePath || '') : '';
                    const manual = PrefUI.labelOf(path);
                    return {path: path.split('/').pop(), slotIndex: slot ? kids.indexOf(slot) : -1,
                            cls: el ? el.className : '', text: el ? (el.textContent || '').trim() : '',
                            title: el ? (el.title || '') : '', display: el ? getComputedStyle(el).display : '',
                            vote: el ? el.getAttribute('data-vote-badge') : '',
                            color: el ? getComputedStyle(el).color : '',
                            manual: !!(manual.disliked || Number(manual.rating) > 0)};
                  });
                }""")
                self.require(len(badges) >= 3 and all(b["slotIndex"] == 1 for b in badges),
                             f"file analysis badge should sit in first column: {badges}")
                self.require(all((re.match(r"^(👍 [0-9]+|👎 [0-9]+|—)$", b["text"]) is not None) and
                                 b["vote"] == "1" and b["display"] != "none" and
                                 ("模型投票" in b["title"] or "模型弃权" in b["title"]) for b in badges),
                             f"analyzed file badges must be thumb votes only: {badges}")
                self.require(all(("我的" in b["title"]) for b in badges if b["manual"]),
                             f"manual rating/dislike note should appear in analyzed badge title: {badges}")
                for b in badges:
                    if "like" in b["cls"].split():
                        self.require(b["color"] == "rgb(74, 222, 128)", f"like badge must be #4ade80 green: {b}")
                    if "dislike" in b["cls"].split():
                        self.require(b["color"] == "rgb(248, 113, 113)", f"dislike badge must be #f87171 coral: {b}")
                page.locator('#view1 .item.file .pref-badge-slot .pref-row-badge[data-vote-badge="1"]').first.click()
                page.wait_for_selector("#pref-vote-pop:not(.hidden)", state="visible", timeout=5000)
                self.require(page.evaluate("() => App.path") == before_path, "clicking vote badge must not change browse path")
                page.locator("#pref-vote-pop .pref-vote-pop-x").click()
                page.wait_for_selector("#pref-vote-pop", state="hidden", timeout=3000)
                self.require(page.locator("#view1 .item.file").count() == before_rows, "returning from analysis changed browse rows")
                self.require(not page.evaluate("() => document.querySelector('#fw-browse .sortbar').classList.contains('hidden')"),
                             "sortbar should return with normal browse view")
                page.evaluate("""() => {
                  window.__bpvAnalyzeCalls = 0;
                  if (!window.__bpvOrigAnalyze) {
                    window.__bpvOrigAnalyze = Api.prefAnalyze;
                    Api.prefAnalyze = function() { window.__bpvAnalyzeCalls++; return window.__bpvOrigAnalyze.apply(this, arguments); };
                  }
                }""")
                page.click("#browse-seg-pref")
                page.wait_for_function("() => !document.getElementById('browse-pref-view').classList.contains('hidden')", timeout=3000)
                page.wait_for_function("() => (document.getElementById('browse-pref-meta').textContent || '').indexOf('已分析 3/3') >= 0", timeout=8000)
                self.require(page.evaluate("() => window.__bpvAnalyzeCalls") == 0,
                             "re-entering analysis view should restore cached folder result without re-analyzing")
                self.require(page.locator("#browse-pref-view .pref-result-row").count() == 3,
                             "cached inline analysis rows missing")
                page.click("#browse-seg-files")
                page.wait_for_function("() => !document.getElementById('view1').classList.contains('hidden')", timeout=3000)

                # 6) 曲库入口「喜好分析」：跳到文件管理的「喜好分析」视图（分段页签切到喜好分析）
                page.evaluate("""async (dir) => {
                  const post = (url, body) => fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)}).then(r => r.json());
                  await post('/api/library/config', {dirs:[dir]});
                  await post('/api/library/scan', {force: false});
                  for (let i = 0; i < 80; i++) {
                    const st = await (await fetch('/api/library/state')).json();
                    if (!st.scanning) break;
                    await new Promise(r => setTimeout(r, 150));
                  }
                }""", fx["ui_pref_dir"].replace("local:", ""))
                page.reload(wait_until="load", timeout=20000)
                page.wait_for_function("typeof App !== 'undefined' && typeof PrefUI !== 'undefined'", timeout=15000)
                page.wait_for_timeout(800)
                page.evaluate("App.openModule('library')")
                page.wait_for_function("() => !document.getElementById('fw-library').classList.contains('hidden')", timeout=4000)
                page.wait_for_function("() => document.querySelectorAll('#lib-list .lib-row[data-path]').length >= 2", timeout=12000)
                lib_rows_before = page.locator("#lib-list .lib-row[data-path]").count()
                page.click("#lib-pref-btn")
                page.wait_for_function("() => !document.getElementById('browse-pref-view').classList.contains('hidden') && !document.getElementById('fw-browse').classList.contains('hidden')", timeout=8000)
                self.require(page.evaluate("() => document.getElementById('pref-analysis').classList.contains('hidden')"),
                             "library analysis entry should jump to browse inline view, not popup results")
                page.wait_for_function("() => (document.getElementById('browse-pref-meta').textContent || '').indexOf('已分析 3/3') >= 0", timeout=8000)
                lib_view = page.evaluate("""() => ({
                  rows: document.querySelectorAll('#browse-pref-view .pref-result-row').length,
                  segPrefActive: document.getElementById('browse-seg-pref').classList.contains('active'),
                  tags: document.getElementById('browse-pref-tags').innerText || ''
                })""")
                self.require(lib_view["rows"] == 3 and lib_view["segPrefActive"] and lib_view["tags"].strip(),
                             f"library jump should show cached tagged inline view with seg switched: {lib_view}")
                # 分段页签「文件」返回普通浏览
                page.click("#browse-seg-files")
                page.wait_for_function("() => !document.getElementById('view1').classList.contains('hidden') && document.getElementById('browse-pref-view').classList.contains('hidden')", timeout=4000)
                # 任务中心只做管理：没有曲目结果区，点「查看」跳回内嵌视图
                page.evaluate("App.openModule('analysis')")
                page.wait_for_function("() => !document.getElementById('pref-analysis').classList.contains('hidden')", timeout=5000)
                page.wait_for_function("() => document.querySelectorAll('#pref-tc-list .pref-tc-row').length >= 1", timeout=8000)
                manage = page.evaluate("""() => ({
                  resultLists: document.querySelectorAll('#pref-analysis .pref-result-list').length,
                  filters: document.querySelectorAll('#pref-tc-filters [data-tc-filter]').length,
                  gate: document.getElementById('pref-offline-status').textContent || ''
                })""")
                self.require(manage["resultLists"] == 0 and manage["filters"] >= 5,
                             f"analysis task center layout invalid: {manage}")
                with page.expect_response(lambda r: "/api/preference/analysis_cache" in r.url and r.request.method == "GET", timeout=8000):
                    # 点「Pref Folder」自己的行：任务中心按缓存更新时间排序，前面可能有其他用例新分析的行
                    page.wait_for_function("() => [...document.querySelectorAll('#pref-tc-list .pref-tc-row')].some(r => (r.textContent || '').indexOf('Pref Folder') >= 0)", timeout=8000)
                    page.locator("#pref-tc-list .pref-tc-row", has_text="Pref Folder").locator("[data-tc-view]").first.click()
                page.wait_for_function("() => document.getElementById('pref-analysis').classList.contains('hidden') && !document.getElementById('browse-pref-view').classList.contains('hidden')", timeout=6000)
                page.wait_for_function("() => document.querySelectorAll('#browse-pref-view .pref-result-row').length === 3", timeout=6000)
                # 底栏播放条不被文件管理浮窗遮挡
                page.evaluate("() => PlayMgr.play(%s)" % json.dumps(fx["ui_pref_one"]))
                page.wait_for_timeout(650)
                page.evaluate("App.setPlayViewMode('bar-wave')")
                page.wait_for_timeout(350)
                bar_hit = page.evaluate("""() => {
                  const hit = document.elementFromPoint(innerWidth / 2, innerHeight - 20);
                  return {visible: !document.getElementById('player-bar').classList.contains('hidden'),
                          inBar: !!(hit && hit.closest('#player-bar'))};
                }""")
                self.require(bar_hit["visible"] and bar_hit["inBar"], f"browse analysis float blocked bottom playback bar: {bar_hit}")
                page.click("#browse-seg-files")
                page.evaluate("App.openModule('library')")
                page.wait_for_function("() => !document.getElementById('fw-library').classList.contains('hidden')", timeout=4000)
                page.wait_for_timeout(250)
                self.require(page.locator("#lib-list .lib-row[data-path]").count() == lib_rows_before,
                             "library list changed after jumping to browse analysis view")
                return "seg tab + first-col dir badges (unanalyzed hidden, hint removed); pending 3 -> analyzed 3 with tags/filter; row waveform + click-seek in analysis view; task-center view jumps to inline"
            finally:
                shutil.rmtree(nested_dir, ignore_errors=True)

        self.check("preference: folder analysis from browse and library", folder_analysis_both_entries)


        def analysis_task_center_ui():
            page.evaluate("App.openModule('analysis')")
            page.wait_for_function("() => !document.getElementById('pref-analysis').classList.contains('hidden')", timeout=5000)
            page.wait_for_function("() => (document.getElementById('pref-offline-status').textContent || '').indexOf('调度') >= 0", timeout=8000)
            gate = page.inner_text("#pref-offline-status")
            self.require("80%" in gate and "每 5 分钟" in gate, f"task center gate text incomplete: {gate}")
            filters = page.evaluate("() => [...document.querySelectorAll('#pref-tc-filters [data-tc-filter]')].map(b => ({f: b.dataset.tcFilter, text: b.textContent || ''}))")
            self.require(any(f["f"] == "" for f in filters) and any(f["f"] == "queued" for f in filters) and
                         any(f["f"] == "running" for f in filters) and any(f["f"] == "done" for f in filters),
                         f"task center filters missing: {filters}")
            # 上一用例分析过的 ui_pref_dir 应作为「已完成」出现在合并列表里
            page.wait_for_function("() => [...document.querySelectorAll('#pref-tc-list .pref-tc-row')].some(r => (r.textContent || '').indexOf('Pref Folder') >= 0 && r.dataset.tcStatus === 'done')", timeout=8000)
            # 筛选「已完成」只留下 done 行
            page.locator('#pref-tc-filters [data-tc-filter="done"]').click()
            page.wait_for_function("() => document.querySelectorAll('#pref-tc-list .pref-tc-row').length >= 1 && [...document.querySelectorAll('#pref-tc-list .pref-tc-row')].every(r => r.dataset.tcStatus === 'done')", timeout=8000)
            # 用一个新的未分析文件夹入队，验证「队列中」筛选与移除
            base = Path(fx["ui_pref_dir"].replace("local:", "")).parent
            work = base / "Task Center Queue Folder"
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True)
            rate = 8000
            n = int(rate * 1.0)
            for i in range(2):
                freq = 300 + i * 120
                with wave.open(str(work / f"Q{i + 1}.wav"), "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
                    w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * freq * k / rate))) for k in range(n)))
            ref = "local:" + str(work)
            try:
                page.evaluate("App.openModule('browse')")
                page.evaluate("(p) => App.browse(p)", ref)
                page.wait_for_function("() => App.path && App.path.indexOf('Task Center Queue Folder') >= 0", timeout=10000)
                page.wait_for_function("() => document.querySelectorAll('#view1 .item.file').length >= 2", timeout=10000)
                page.wait_for_timeout(300)
                page.click("#browse-seg-pref")
                page.wait_for_function("() => !document.getElementById('browse-pref-view').classList.contains('hidden')", timeout=5000)
                with page.expect_response(lambda r: "/api/preference/offline/add" in r.url and r.request.method == "POST", timeout=8000) as qai:
                    page.click("#browse-pref-queue")
                qaj = qai.value.json()
                self.require(qaj.get("ok") is True and qaj.get("result") == "queued", f"fresh folder queue add failed: {qaj}")
                page.evaluate("App.openModule('analysis')")
                page.wait_for_function("() => !document.getElementById('pref-analysis').classList.contains('hidden')", timeout=5000)
                page.locator('#pref-tc-filters [data-tc-filter="queued"]').click()
                page.wait_for_function("() => [...document.querySelectorAll('#pref-tc-list .pref-tc-row')].some(r => (r.textContent || '').indexOf('Task Center Queue Folder') >= 0 && r.dataset.tcStatus === 'queued')", timeout=8000)
                page.click("#pref-tc-list [data-tc-remove]")
                page.wait_for_function("() => ![...document.querySelectorAll('#pref-tc-list .pref-tc-row')].some(r => (r.textContent || '').indexOf('Task Center Queue Folder') >= 0)", timeout=8000)
                page.click("#pref-analysis-close")
                page.wait_for_function("() => document.getElementById('pref-analysis').classList.contains('hidden')", timeout=4000)
                return "task center merges queue + analyzed folders; status filter; gate 5min/80%; queue remove"
            finally:
                shutil.rmtree(work, ignore_errors=True)

        self.check("preference: analysis task center (merged queue + analyzed folders)", analysis_task_center_ui)


        def analysis_stop_resume_ui():
            base = Path(fx["pref_dir"].replace("local:", "")).parent
            work = base / "Stop UI Folder"
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True)
            rate = 8000
            n = int(rate * 1.6)
            try:
                for i in range(16):
                    freq = 210 + i * 67
                    path = work / f"Stop UI {i + 1:02d}.wav"
                    with wave.open(str(path), "wb") as w:
                        w.setnchannels(1)
                        w.setsampwidth(2)
                        w.setframerate(rate)
                        frames = bytearray()
                        for k in range(n):
                            frames += struct.pack("<h", int(9000 * math.sin(2 * math.pi * freq * k / rate)))
                        w.writeframes(bytes(frames))
                ref = "local:" + str(work)
                page.evaluate("App.openModule('browse')")
                page.evaluate("(p) => App.browse(p)", ref)
                page.wait_for_function("() => App.path && App.path.indexOf('Stop UI Folder') >= 0", timeout=10000)
                # 上一个用例可能把文件管理留在分析视图；这里先回到普通浏览
                page.evaluate("() => { if (PrefUI.browsePrefActive()) PrefUI.exitBrowsePref(); }")
                page.wait_for_function("() => !document.getElementById('view1').classList.contains('hidden')", timeout=5000)
                page.wait_for_function("() => document.querySelectorAll('#view1 .item.file').length >= 16", timeout=10000)
                page.wait_for_timeout(300)
                # 用分段页签的显眼入口进入
                page.click("#browse-seg-pref")
                page.wait_for_function("() => !document.getElementById('browse-pref-view').classList.contains('hidden')", timeout=5000)
                page.wait_for_function("() => (document.getElementById('browse-pref-status').textContent || '').indexOf('还没有分析结果') >= 0", timeout=10000)
                initial = page.evaluate("""() => ({
                  stopHidden: document.getElementById('browse-pref-stop').classList.contains('hidden'),
                  resumeHidden: document.getElementById('browse-pref-resume').classList.contains('hidden')
                })""")
                self.require(initial["stopHidden"] and initial["resumeHidden"],
                             f"stop/resume should be hidden before analysis starts: {initial}")
                with page.expect_response(lambda r: "/api/preference/analyze" in r.url and r.request.method == "POST", timeout=10000) as ari:
                    page.click("#browse-pref-run")
                self.require(ari.value.status == 200, f"stop/resume analyze start failed: {ari.value.text()[:200]}")
                page.wait_for_function("() => !document.getElementById('browse-pref-stop').classList.contains('hidden')", timeout=5000)
                page.click("#browse-pref-stop")
                page.wait_for_function("""() => !document.getElementById('browse-pref-resume').classList.contains('hidden') &&
                  !document.getElementById('browse-pref-resume').disabled &&
                  (document.getElementById('browse-pref-status').textContent || '').indexOf('已停止') >= 0""", timeout=30000)
                stopped = page.evaluate("""() => {
                  const rows = document.querySelectorAll('#browse-pref-view .pref-result-row').length;
                  const pending = document.querySelectorAll('#browse-pref-view .pref-row-pending').length;
                  return {
                    rows, pending,
                    meta: document.getElementById('browse-pref-meta').textContent || '',
                    status: document.getElementById('browse-pref-status').textContent || '',
                    stopHidden: document.getElementById('browse-pref-stop').classList.contains('hidden'),
                    resumeVisible: !document.getElementById('browse-pref-resume').classList.contains('hidden')
                  };
                }""")
                self.require(stopped["stopHidden"] and stopped["resumeVisible"] and stopped["rows"] > 0 and
                             stopped["pending"] > 0 and "已停止" in stopped["meta"] and "已停止" in stopped["status"],
                             f"stopped inline view should show partial progress + resume: {stopped}")
                with page.expect_response(lambda r: "/api/preference/analysis_resume" in r.url and r.request.method == "POST", timeout=10000) as rri:
                    page.click("#browse-pref-resume")
                self.require(rri.value.status == 200, f"resume HTTP failed: {rri.value.text()[:200]}")
                page.wait_for_function("""() => {
                  const m = document.getElementById('browse-pref-meta').textContent || '';
                  const s = document.getElementById('browse-pref-status').textContent || '';
                  const r = document.getElementById('browse-pref-resume');
                  return m.indexOf('已分析 16/16') >= 0 && s.indexOf('已停止') < 0 && s.indexOf('正在') < 0 &&
                    r.classList.contains('hidden');
                }""", timeout=60000)
                final = page.evaluate("""() => ({
                  rows: document.querySelectorAll('#browse-pref-view .pref-result-row').length,
                  pending: document.querySelectorAll('#browse-pref-view .pref-row-pending').length,
                  meta: document.getElementById('browse-pref-meta').textContent || '',
                  status: document.getElementById('browse-pref-status').textContent || ''
                })""")
                self.require(final["rows"] == 16 and final["pending"] == 0 and "已分析 16/16" in final["meta"],
                             f"resumed inline view incomplete: {final}")
                cache = page.evaluate("""async (dir) => {
                  const r = await fetch('/api/preference/analysis_cache?dir=' + encodeURIComponent(dir) + '&includeSubdirs=0');
                  return r.json();
                }""", ref)
                cst = cache.get("state") or {}
                self.require(cache.get("hit") is True and cst.get("partial") is False and
                             int((cst.get("counts") or {}).get("pending") or 0) == 0,
                             f"resumed UI analysis cache incomplete: {cst.get('partial')} {cst.get('counts')}")
                page.click("#browse-seg-files")
                page.wait_for_function("() => !document.getElementById('view1').classList.contains('hidden')", timeout=4000)
                return f"inline stop kept {stopped['rows']} analyzed + {stopped['pending']} pending; resume finished 16/16"
            finally:
                shutil.rmtree(work, ignore_errors=True)

        self.check("preference: inline analysis can stop and resume from the UI", analysis_stop_resume_ui)

        def task_center_running_job_ui():
            base = Path(fx["pref_dir"].replace("local:", "")).parent
            work = base / "Task Center Running UI"
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True)
            rate = 8000
            n = int(rate * 1.6)
            try:
                for i in range(30):
                    freq = 220 + i * 71
                    with wave.open(str(work / f"Run {i + 1:02d}.wav"), "wb") as w:
                        w.setnchannels(1)
                        w.setsampwidth(2)
                        w.setframerate(rate)
                        w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * freq * k / rate))) for k in range(n)))
                ref = "local:" + str(work)
                page.evaluate("App.openModule('browse')")
                page.evaluate("(p) => App.browse(p)", ref)
                page.wait_for_function("() => App.path && App.path.indexOf('Task Center Running UI') >= 0", timeout=10000)
                page.wait_for_function("() => document.querySelectorAll('#view1 .item.file').length >= 30", timeout=10000)
                page.click("#browse-seg-pref")
                page.wait_for_function("() => !document.getElementById('browse-pref-view').classList.contains('hidden')", timeout=5000)
                with page.expect_response(lambda r: "/api/preference/analyze" in r.url and r.request.method == "POST", timeout=10000) as ari:
                    page.click("#browse-pref-run")
                self.require(ari.value.status == 200, f"inline analyze HTTP {ari.value.status}")
                # 进度条出现 + 本目录进度单独一行，不再重复整任务数字
                page.wait_for_function("() => !document.getElementById('browse-pref-progress').classList.contains('hidden')", timeout=6000)
                page.wait_for_function("() => (document.getElementById('browse-pref-status').textContent || '').indexOf('本目录') >= 0", timeout=6000)
                running_view = page.evaluate("""() => ({
                  progressHidden: document.getElementById('browse-pref-progress').classList.contains('hidden'),
                  progressText: document.getElementById('browse-pref-progress').innerText || '',
                  meta: document.getElementById('browse-pref-meta').textContent || '',
                  status: document.getElementById('browse-pref-status').textContent || ''
                })""")
                self.require(not running_view["progressHidden"] and "/" in running_view["progressText"],
                             f"inline running progress bar missing: {running_view}")
                self.require("本目录" in running_view["status"] and "/" in running_view["status"],
                             f"inline running status should show current-dir progress: {running_view['status']}")
                self.require("正在分析" in running_view["meta"] and "首" not in running_view["meta"],
                             f"running meta should not repeat progress numbers: {running_view['meta']}")
                # 任务中心可见 running 任务（进度条 + 按 job 停止）
                page.evaluate("App.openModule('analysis')")
                page.wait_for_function("() => !document.getElementById('pref-analysis').classList.contains('hidden')", timeout=5000)
                page.wait_for_function("""() => [...document.querySelectorAll('#pref-tc-list .pref-tc-row')]
                  .some(r => r.dataset.tcStatus === 'running' && r.querySelector('[data-tc-stop-job]'))""", timeout=8000)
                running_row = page.evaluate("""() => {
                  const r = [...document.querySelectorAll('#pref-tc-list .pref-tc-row')]
                    .find(x => x.dataset.tcStatus === 'running' && x.querySelector('[data-tc-stop-job]'));
                  return r ? {bar: !!r.querySelector('.ac-progress'), stop: !!r.querySelector('[data-tc-stop-job]')} : null;
                }""")
                self.require(running_row and running_row["bar"] and running_row["stop"],
                             f"task center running row should have progress bar and job stop: {running_row}")
                with page.expect_response(lambda r: "/api/preference/analysis_stop" in r.url and r.request.method == "POST", timeout=8000):
                    page.locator('#pref-tc-list [data-tc-stop-job]').first.click()
                page.wait_for_function("""() => [...document.querySelectorAll('#pref-tc-list .pref-tc-row')]
                  .some(r => r.dataset.tcStatus === 'stopped') || [...document.querySelectorAll('#pref-tc-list .pref-tc-row')].length === 0""", timeout=30000)
                return "inline progress bar without duplicate numbers; task center lists running job and stops it"
            finally:
                shutil.rmtree(work, ignore_errors=True)

        self.check("preference: running job visible in task center + inline progress bar", task_center_running_job_ui)

        def main_model_delete_retrain_ui():
            def wait_idle():
                page.wait_for_function("""async () => {
                  try { const r = await fetch('/api/preference/train/state'); const d = await r.json(); return !((d.training || {}).running); }
                  catch (e) { return false; }
                }""", timeout=120000)
                page.wait_for_timeout(350)

            def models_now():
                r = page.request.get(self.base + "/api/preference/models", timeout=20000)
                return r.json().get("models") or []

            page.evaluate("App.openModule('pref')")
            wait_idle()
            page.wait_for_function("""() => {
              const b = document.querySelector('.pref-model-item[data-model-kind="main"] [data-model-act="del"]');
              return !!(b && b.textContent.trim() === '删除并重新训练' && !b.disabled);
            }""", timeout=10000)
            before = next(m for m in models_now() if (m.get("kind") or "main") != "sub")
            info0 = page.evaluate("""() => {
              const c = document.querySelector('.pref-model-item[data-model-kind="main"]');
              const v = c.querySelector('.pref-model-vote');
              return {vote: v ? v.textContent : '', publish: !!c.querySelector('[data-model-act="publish"]')};
            }""")
            self.require("融合" in info0["vote"] and not info0["publish"],
                         f"main card should show fused dual-engine line and no pause button: {info0}")
            first = page.locator('.pref-model-item[data-model-kind="main"] [data-model-act="del"]').first
            first.scroll_into_view_if_needed()
            first.click()
            page.wait_for_function("""() => {
              const b = document.querySelector('.pref-model-item[data-model-kind="main"] [data-model-act="del"]');
              return !!(b && b.textContent.trim() === '确认删除并重训?');
            }""", timeout=4000)
            with page.expect_response(lambda r: "/api/preference/models/" in r.url and r.request.method == "DELETE" and "retrain=1" in r.url, timeout=10000) as del_resp:
                page.locator('.pref-model-item[data-model-kind="main"] [data-model-act="del"]').first.click()
            self.require(del_resp.value.status == 200, f"main delete+retrain HTTP {del_resp.value.status}: {del_resp.value.text()[:160]}")
            deadline = time.time() + 150
            after = None
            while time.time() < deadline:
                try:
                    ms = models_now()
                    cur = next(m for m in ms if (m.get("kind") or "main") != "sub")
                    if (cur.get("hasWeights") is True and str(cur.get("status") or "") == "published" and
                            str(cur.get("version") or "") and str(cur.get("version") or "") != str(before.get("version") or "") and
                            cur.get("name") == "品味模型" and cur.get("multimodal") is True):
                        st = page.request.get(self.base + "/api/preference/train/state", timeout=20000).json()
                        if not (st.get("training") or {}).get("running"):
                            after = cur
                            break
                except Exception:
                    pass
                time.sleep(0.35)
            self.require(after is not None, "main delete+retrain UI did not finish into a fresh multimodal model")
            page.wait_for_function("""() => {
              const c = document.querySelector('.pref-model-item[data-model-kind="main"]');
              const b = c && c.querySelector('[data-model-act="del"]');
              const v = c && c.querySelector('.pref-model-vote');
              return !!(b && b.textContent.trim() === '删除并重新训练' && v && v.textContent.indexOf('融合') >= 0);
            }""", timeout=12000)
            return (f"UI double-confirm delete+retrain: {before.get('version')} -> {after.get('version')}, "
                    "old name cleared, fused voting card restored")
        self.check("preference: main model delete + retrain via double-confirm UI", main_model_delete_retrain_ui)


    def test_space_ui(self):
        page = self.page

        def space_ui():
            page.evaluate("App.openModule('space')")
            page.wait_for_function("() => !document.getElementById('fw-space').classList.contains('hidden')", timeout=5000)
            page.wait_for_function("""() => {
              const c = document.querySelectorAll('#space-caches .space-row').length;
              const d = document.querySelectorAll('#space-dbs .space-card').length;
              return c >= 6 && d >= 2;
            }""", timeout=8000)
            summary = page.inner_text("#space-summary")
            self.require("应用总占用" in summary and "文件" in summary, f"space summary missing: {summary}")
            legend = page.inner_text("#space-legend")
            self.require("封面缓存" in legend or "曲库数据库" in legend or "喜好数据库" in legend,
                         f"space legend missing: {legend}")
            caches_text = page.inner_text("#space-caches")
            self.require("自动策略" in caches_text and "3 天" in caches_text and "150 MB" in caches_text,
                         f"cache policy text missing: {caches_text[:200]}")
            self.require(page.locator("[data-space-prune]").count() == 1,
                         "prune policy button missing")
            # 策略参数编辑区：4 类自动缓存都能改 TTL / 上限，校验、保存、恢复默认
            pol_ui = page.evaluate("""() => {
              const out = {};
              for (const inp of document.querySelectorAll('#space-caches [data-policy-ttl]')) {
                const name = inp.dataset.policyTtl;
                const cap = document.querySelector('#space-caches [data-policy-cap="' + name + '"]');
                out[name] = {ttl: inp.value, cap: cap ? cap.value : '', ttlMin: inp.min, ttlMax: inp.max,
                             capMin: cap ? cap.min : '', capMax: cap ? cap.max : ''};
              }
              return out;
            }""")
            self.require(set(pol_ui) == {"covers", "aiff", "wave", "coverfx"} and
                         pol_ui["covers"]["ttl"] == "3" and pol_ui["covers"]["cap"] == "150" and
                         pol_ui["aiff"]["ttl"] == "3" and pol_ui["aiff"]["cap"] == "150" and
                         pol_ui["wave"]["ttl"] == "14" and pol_ui["wave"]["cap"] == "30" and
                         pol_ui["coverfx"]["ttl"] == "14" and pol_ui["coverfx"]["cap"] == "150",
                         f"policy editor defaults missing: {pol_ui}")
            # 非法值在界面侧被拦截，不发保存请求
            sent_policy = []
            page.on("request", lambda r: sent_policy.append(r.url) if "/api/space/policy" in r.url else None)
            page.fill('#space-caches [data-policy-ttl="covers"]', "0")
            page.click("[data-space-policy-save]")
            page.wait_for_function("() => (document.getElementById('space-status').textContent || '').indexOf('清理天数') >= 0", timeout=3000)
            self.require(not sent_policy, f"invalid policy should be rejected before request: {sent_policy}")
            bad_status = page.inner_text("#space-status")
            self.require("1–365" in bad_status, f"invalid policy message missing range: {bad_status}")
            # 合法值：修改封面缓存 5 天 / 200 MB、AIF 6 天 / 220 MB 并保存
            page.fill('#space-caches [data-policy-ttl="covers"]', "5")
            page.fill('#space-caches [data-policy-cap="covers"]', "200")
            page.fill('#space-caches [data-policy-ttl="aiff"]', "6")
            page.fill('#space-caches [data-policy-cap="aiff"]', "220")
            with page.expect_response(lambda r: "/api/space/policy" in r.url and r.request.method == "POST", timeout=8000) as psi:
                page.click("[data-space-policy-save]")
            saved_pol = psi.value.json()
            self.require(psi.value.status == 200 and saved_pol.get("ok") is True,
                         f"save policy via UI failed: {saved_pol}")
            page.wait_for_function("""() => {
              const t = document.getElementById('space-caches').innerText || '';
              return t.indexOf('5 天未使用自动清理') >= 0 && t.indexOf('上限 200 MB') >= 0 &&
                     t.indexOf('6 天未使用自动清理') >= 0 && t.indexOf('上限 220 MB') >= 0;
            }""", timeout=6000)
            page.wait_for_function("() => (document.getElementById('space-status').textContent || '').indexOf('缓存策略已保存') >= 0", timeout=4000)
            saved_inputs = page.evaluate("""() => ({
              c: document.querySelector('#space-caches [data-policy-ttl="covers"]').value,
              cc: document.querySelector('#space-caches [data-policy-cap="covers"]').value,
              a: document.querySelector('#space-caches [data-policy-ttl="aiff"]').value,
              ac: document.querySelector('#space-caches [data-policy-cap="aiff"]').value
            })""")
            self.require(saved_inputs == {"c": "5", "cc": "200", "a": "6", "ac": "220"},
                         f"saved policy inputs not refreshed: {saved_inputs}")
            # 恢复默认
            with page.expect_response(lambda r: "/api/space/policy" in r.url and r.request.method == "POST", timeout=8000) as pri:
                page.click("[data-space-policy-reset]")
            reset_pol = pri.value.json()
            self.require(pri.value.status == 200 and reset_pol.get("ok") is True,
                         f"reset policy via UI failed: {reset_pol}")
            page.wait_for_function("""() => {
              const t = document.getElementById('space-caches').innerText || '';
              return t.indexOf('3 天未使用自动清理') >= 0 && t.indexOf('上限 150 MB') >= 0 &&
                     document.querySelector('#space-caches [data-policy-ttl="covers"]').value === '3';
            }""", timeout=6000)
            page.wait_for_function("() => (document.getElementById('space-status').textContent || '').indexOf('已恢复默认缓存策略') >= 0", timeout=4000)
            dbs_text = page.inner_text("#space-dbs")
            for need in ("曲库索引数据库", "个人喜好数据库", "不喜欢永久封存", "星级评价记录",
                         "MusicNN 语义画像", "声学 embedding", "文件夹分析缓存", "压缩数据库"):
                self.require(need in dbs_text, f"space db card missing text {need}: {dbs_text[:300]}")
            # 非空表不得显示 0 B：若无 dbstat 则以「约 X」估算展示
            tbl_stats = page.evaluate("""() => [...document.querySelectorAll('#space-dbs .space-row')].map(r => ({
              title: ((r.querySelector('.space-row-title') || {}).textContent || '').trim(),
              meta: ((r.querySelector('.space-row-meta') || {}).textContent || '').trim()
            })).filter(x => x.meta.indexOf(' 行 · ') >= 0)""")
            nonempty_ui = [x for x in tbl_stats if not x["meta"].startswith("0 行") and "个模型" not in x["meta"]]
            self.require(len(nonempty_ui) >= 4 and
                         all("· 0 B" not in x["meta"] for x in nonempty_ui),
                         f"non-empty db tables should not display 0 B: {nonempty_ui[:8]}")
            # 受保护行没有清理按钮
            prot_btns = page.evaluate("""() => {
              const rows = [...document.querySelectorAll('#space-dbs .space-row')];
              const out = {};
              for (const r of rows) {
                const title = (r.querySelector('.space-row-title') || {}).textContent || '';
                if (title.indexOf('不喜欢永久封存') >= 0 || title.indexOf('星级评价记录') >= 0) {
                  out[title] = r.querySelectorAll('[data-space-action]').length;
                }
              }
              return out;
            }""")
            self.require(len(prot_btns) >= 2 and all(v == 0 for v in prot_btns.values()),
                         f"protected rows must not have delete buttons: {prot_btns}")
            menus = page.evaluate("() => [...document.querySelectorAll('#module-menu [data-mod]')].map(x => x.dataset.mod)")
            menu_text = page.locator("#module-menu").text_content() or ""
            self.require("space" in menus and "空间管理" in menu_text,
                         f"space module menu entry missing: {menus}")
            # 封面动效维护区块已从设置页迁入空间管理（保留计算当前/此专辑不动效/清除缓存）
            fx_dom = page.evaluate("""() => ({
              inSpace: !!document.querySelector('#fw-space #fx-section'),
              outsideCount: document.querySelectorAll('#fx-section').length,
              buttons: ['fx-compute', 'fx-skip', 'fx-clear'].every(id => !!document.querySelector('#fw-space #' + id)),
              badge: (document.getElementById('fx-badge') || {}).textContent || '',
              status: (document.getElementById('fx-status') || {}).textContent || ''
            })""")
            self.require(fx_dom["inSpace"] and fx_dom["outsideCount"] == 1 and fx_dom["buttons"] and
                         fx_dom["badge"] in ("已开启", "已关闭"),
                         f"coverfx maintenance block should live only in space management: {fx_dom}")
            page.wait_for_function("() => (document.getElementById('fx-status').textContent || '').indexOf('已缓存') >= 0 && (document.getElementById('fx-status').textContent || '').indexOf('上限') >= 0",
                                   timeout=6000)
            page.evaluate("() => { if (typeof Player !== 'undefined') Player.meta = {}; }")
            page.click("#fx-skip")
            page.wait_for_function("() => (document.getElementById('fx-status').textContent || '').indexOf('没有专辑标签') >= 0", timeout=4000)
            with page.expect_response(lambda r: "/api/coverfx/clear" in r.url and r.request.method == "POST", timeout=8000) as fcr:
                page.click("#fx-clear")
            self.require(fcr.value.status == 200, f"space coverfx clear HTTP {fcr.value.status}")
            page.wait_for_function("() => (document.getElementById('fx-status').textContent || '').indexOf('动效缓存已清除') >= 0", timeout=6000)

            # 取消确认时不得发送清理请求
            sent = []
            page.on("request", lambda r: sent.append(r.url) if "/api/space/clean" in r.url else None)
            page.evaluate("() => { window.__origConfirm = window.confirm; window.confirm = () => false; }")
            page.click('[data-space-action="pref_analysis_cache"]')
            page.wait_for_timeout(350)
            self.require(not sent, f"cancelled clean still sent request: {sent}")
            # 确认后先按策略整理缓存，再执行精细清理并刷新卡片
            page.evaluate("() => { window.confirm = () => true; }")
            with page.expect_response(lambda r: "/api/space/prune" in r.url and r.request.method == "POST", timeout=8000) as rp:
                page.click('[data-space-prune]')
            self.require(rp.value.status == 200, f"space prune HTTP {rp.value.status}")
            page.wait_for_function("() => (document.getElementById('space-status').textContent || '').indexOf('整理缓存') >= 0", timeout=6000)
            with page.expect_response(lambda r: "/api/space/clean" in r.url and r.request.method == "POST", timeout=8000) as ri:
                page.click('[data-space-action="pref_analysis_cache"]')
            self.require(ri.value.status == 200, f"space clean HTTP {ri.value.status}")
            page.wait_for_function("() => (document.getElementById('space-status').textContent || '').indexOf('已清空文件夹分析缓存') >= 0", timeout=6000)
            status = page.inner_text("#space-status")
            self.require("已清空" in status or "释放" in status, f"space status missing: {status}")
            page.evaluate("() => { if (window.__origConfirm) window.confirm = window.__origConfirm; }")
            return "usage summary + cards + protected rows + confirm-gated clean"

        self.check("space: window cards, protection and confirm-gated cleanup", space_ui)

    def run(self):
        with sync_playwright() as p:
            launch_kwargs = {"headless": True}
            chromium = os.environ.get("AC2_CHROMIUM") or shutil.which("chromium")
            if chromium:
                launch_kwargs["executable_path"] = chromium
            self.browser = p.chromium.launch(**launch_kwargs)
            self.context = self.browser.new_context(locale="zh-CN", viewport={"width": 1280, "height": 900})
            self.fresh_page()
            try:
                self.test_home_and_settings()
                self.fresh_page()
                self.test_update_ui()
                self.fresh_page()
                self.test_scene_modules_and_task_panels()
                self.fresh_page()
                self.test_browse_play_meta_spectrum()
                self.fresh_page()
                self.test_library_module()
                self.fresh_page()
                self.test_library_multiple_dirs()
                self.fresh_page()
                self.test_play_manager_navigation()
                self.fresh_page()
                self.test_library_folder_wave_selection()
                self.fresh_page()
                self.test_selection_and_delete()
                self.fresh_page()
                self.test_preference_ui()
                self.fresh_page()
                self.test_space_ui()
                self.fresh_page()
                self.test_play_view_modes_and_immersion()
                self.fresh_page()
                self.test_convert_task()
                self.fresh_page()
                self.test_audio_panel()
                self.fresh_page()
                self.test_scene_save()
                self.fresh_page()
                self.test_scene_keeps_play_geometry()
                self.fresh_page()
                self.test_play_size_survives_reflow()
                self.fresh_page()
                self.test_defaults_import()
                self.fresh_page()
                self.test_real_defaults_and_orientation()
                self.fresh_page()
                self.test_phone_091_regressions()
                self.fresh_page()
                self.test_touch_092_regressions()
                self.fresh_page()
                self.test_touch_093_regressions()
                self.fresh_page()
                self.test_mobile_layout()
                self.fresh_page()
                self.test_float_page()
                self.fresh_page()
                self.test_float_queue_controls()
                self.fresh_page()
                self.test_float_handoff()
                self.fresh_page()
                self.test_float_progress()
            finally:
                try:
                    self.context.close()
                except Exception:
                    pass
                self.browser.close()
        passed = sum(1 for r in self.results if r["ok"])
        return {
            "results": self.results,
            "passed": passed,
            "failed": len(self.results) - passed,
            "console_errors": self.console_errors,
            "page_errors": self.page_errors,
        }


def run_ui(base_url: str, fixture: Dict[str, str], shot_dir: Path) -> Dict[str, Any]:
    suite = UiRegression(base_url, fixture, shot_dir)
    return suite.run()
