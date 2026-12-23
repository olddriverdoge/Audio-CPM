#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""封面动效后端验收（不起 HTTP，直接调 coverfx 模块）。

覆盖：
 1) 封面字节哈希稳定，同封面不同文件命中同一缓存
 2) 超过计算上限的封面先降采样（输出长边 ≤ max_px）
 3) 第二次调用 cached=True，不重复生成
 4) 专辑标记"无需动效"后返回 none
 5) 清除缓存后资产与记录都消失
 6) 低分辨率封面不会被放大（min(max_px, iw)）
"""
import os
import subprocess
import sys
import tempfile
import shutil
import pathlib

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix='ac2fx_')
os.environ['AC2_DATA_DIR'] = TMP
sys.path.insert(0, ROOT)

from backend import coverfx  # noqa: E402

results = []


def check(name, ok, extra=''):
    results.append((bool(ok), name, extra))


def make_flac(path, freq, cover, album='FX Test'):
    subprocess.run(['ffmpeg', '-y', '-v', 'error',
                    '-f', 'lavfi', '-i', 'sine=frequency=%d:duration=2' % freq,
                    '-i', cover, '-map', '0:a', '-map', '1:v',
                    '-c:a', 'flac', '-c:v', 'mjpeg', '-disposition:v', 'attached_pic',
                    '-metadata', 'album=' + album, path], check=True)


def make_cover(path, size=1400):
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi',
                    '-i', 'testsrc2=size=%dx%d:duration=1' % (size, size),
                    '-frames:v', '1', path], check=True)


def jpeg_size(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.size


try:
    cover = os.path.join(TMP, 'cover.jpg')
    make_cover(cover, 1400)
    t1 = os.path.join(TMP, 't1.flac')
    t2 = os.path.join(TMP, 't2.flac')
    make_flac(t1, 440, cover)
    make_flac(t2, 660, cover)

    r1 = coverfx.ensure(t1, 'FX Test', 720)
    check('首次生成成功', r1.get('ok') and r1.get('mode') in ('parallax', 'breath'), str(r1.get('mode')))
    check('返回主体资产路径', bool(r1.get('subject')), r1.get('subject', ''))

    asset = os.path.join(coverfx.FX_DIR, r1['hash'][:2], r1['hash'], 'subject.jpg')
    check('主体资产落盘', os.path.exists(asset), asset)
    w, h = jpeg_size(asset)
    check('已降采样到上限内', max(w, h) <= 720 and max(w, h) >= 240, '%dx%d' % (w, h))

    r1b = coverfx.ensure(t1, 'FX Test', 720)
    check('第二次命中缓存', r1b.get('cached') is True)

    r2 = coverfx.ensure(t2, 'FX Test', 720)
    check('同封面不同文件复用同一哈希', r2.get('hash') == r1.get('hash') and r2.get('cached') is True)

    # 前端 Player.current 常带 local: 前缀，后端必须能解析
    r1c = coverfx.ensure('local:' + t1, 'FX Test', 720)
    check('local: URI 可解析', r1c.get('ok') is True and r1c.get('hash') == r1.get('hash'))

    peek1 = coverfx.ensure(t1, 'FX Test', 720, coverfx.EFFECT_VER, True)
    check('peek 命中返回模式', peek1.get('mode') in ('parallax', 'breath'), str(peek1.get('mode')))

    coverfx.mark_skip('FX Test', True)
    r3 = coverfx.ensure(t1, 'FX Test', 720)
    check('标记专辑不动效 → none', r3.get('mode') == 'none' and r3.get('skipped') is True)
    coverfx.mark_skip('FX Test', False)

    # 一站式诊断（/api/playback/diag 用的那个）：不传 path 也要给人读的错误
    d0 = coverfx.diag('', '', 720, False)
    check('diag 未播放 → no_playing', d0.get('error') == 'no_playing')
    d1 = coverfx.diag('local:' + t1, 'FX Test', 720, True)
    check('diag 路径解析为 local', d1.get('kind') == 'local' and d1.get('exists') is True)
    check('diag 报告内嵌封面', d1.get('has_cover') is True and d1.get('cover_bytes', 0) > 0)
    check('diag 直接给出模式', d1.get('mode') in ('parallax', 'breath'), str(d1.get('mode')))

    # 无内嵌封面的音频（AIFF 常见）
    bare = os.path.join(TMP, 'bare.flac')
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                    'sine=frequency=500:duration=1', bare], check=True)
    d2 = coverfx.diag(bare, '', 720, True)
    check('diag 无封面 → no_cover', d2.get('error') == 'no_cover', str(d2))

    # 探针失败不能判成"不动"：给保守 breath 兜底
    real_probe = coverfx._probe_raw
    coverfx._probe_raw = lambda *a, **k: (None, 'simulated failure')
    try:
        fbl = coverfx.ensure('local:' + t1, 'FX Fallback', 720, 'fx9-test', False, True)
    finally:
        coverfx._probe_raw = real_probe
    check('探针失败 → breath 兜底', fbl.get('mode') == 'breath', str(fbl.get('mode')))
    check('探针失败给可达分数', (fbl.get('score') or 0) > 0, str(fbl.get('score')))

    # 旧版本写坏的 mode=none 缓存要自动作废重算
    import sqlite3, hashlib as _h
    data, _m = coverfx.cover_bytes(t1)
    hh = _h.md5(data).hexdigest()
    c = sqlite3.connect(coverfx.DB_FILE)
    c.execute("INSERT OR REPLACE INTO cover_fx (cover_hash, effect_ver, album_key, mode, params,"
              " subject, bg, natural_score, width, height, bytes, status, last_used, created_at)"
              " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (hh, coverfx.EFFECT_VER, 'FX Test', 'none', '{}',
               coverfx._asset_path(hh, 'subject.jpg'), '', 0.0, 0, 0, 0, 0, 0, 0))
    c.commit(); c.close()
    fixed = coverfx.ensure('local:' + t1, 'FX Test', 720, coverfx.EFFECT_VER, False, False)
    check('none 缓存自动重算', fixed.get('mode') in ('parallax', 'breath'), str(fixed))

    st = coverfx.stats()
    check('统计有记录', st.get('rows', 0) >= 1 and st.get('mb', -1) >= 0, str(st))

    coverfx.clear('all')
    st2 = coverfx.stats()
    check('清除后无记录', st2.get('rows') == 0)
    check('清除后资产目录消失', not os.path.exists(os.path.join(coverfx.FX_DIR, r1['hash'][:2], r1['hash'])))

    # 小封面不放大
    small = os.path.join(TMP, 'small.jpg')
    make_cover(small, 200)
    t3 = os.path.join(TMP, 't3.flac')
    make_flac(t3, 300, small, 'Small')
    r4 = coverfx.ensure(t3, 'Small', 1440)
    a4 = os.path.join(coverfx.FX_DIR, r4['hash'][:2], r4['hash'], 'subject.jpg')
    sw, sh = jpeg_size(a4)
    check('小图不被放大', max(sw, sh) <= 240, '%dx%d' % (sw, sh))

    # max_px 钳制
    check('超范围钳制到 1440', coverfx._clamp_px(99999) == 1440)
    check('超下限钳制到 240', coverfx._clamp_px(10) == 240)

    # scene：粒子层、可选池、音频绑定、逐曲目 seed 差异化
    from backend import scene_gen
    sc = coverfx._scene_for(r4['hash'], os.path.join(coverfx.FX_DIR, r4['hash'][:2], r4['hash'], 'subject.jpg'), None)
    check('ensure 返回 scene 字段', 'scene' in r4, str(sorted(r4.keys())))
    check('scene 生成', bool(sc), scene_gen.LAST_ERROR)
    if sc:
        parts = [l for l in sc['layers'] if l.get('type') == 'particle']
        check('scene 有粒子层', len(parts) >= 1)
        check('粒子层带音频绑定', all('audio' in l for l in parts))
        check('scene 有可选池', len(sc.get('pool') or []) >= 1)
        check('scene 有分类标签', bool(sc.get('tag')), sc.get('tag'))
        # 光场：版本号用于让设备端旧缓存失效；绑定必须真的带时间/音频项
        base = sc['layers'][0]
        check('scene 版本为 1.8（双分辨率文字识别 + 去重上线，旧缓存失效）',
              str(sc.get('v')) == '1.8', str(sc.get('v')))
        bd = base.get('bindings') or {}
        check('光照绑定齐备', all(k in bd for k in
              ('light_x', 'light_y', 'relight', 'spec_amt', 'shadow_bass',
               'glint_high', 'glint_onset', 'subject_breath')), str(sorted(bd)))
        check('光源按时间扫动（静音也动，且是多谐波不是单频）',
              ('sin(t*' in bd.get('light_x', '')) and bd.get('light_x', '').count('sin(') >= 2,
              bd.get('light_x'))
        check('分层打光与阵风参数齐备',
              all(k in (base.get('params') or {}) for k in ('near_gain', 'far_gain', 'gust', 'contrast')) and
              all(k in bd for k in ('near_gain', 'far_gain', 'gust', 'contrast')),
              str(sorted(bd)))
        check('强度绑定接音频', 'a.mid' in bd.get('relight', '') and 'a.bass' in bd.get('shadow_bass', ''),
              bd.get('relight', '') + ' | ' + bd.get('shadow_bass', ''))
        check('微光层参数与绑定齐备',
              float(base['params'].get('shimmer') or 0) > 0.1 and 'shimmer' in bd,
              str(base['params'].get('shimmer')) + ' | ' + str(bd.get('shimmer')))
        check('微光层绑定接音频', 'a.high' in (bd.get('shimmer') or ''), bd.get('shimmer', ''))
        check('暗面强度有可见量级', float(base['params'].get('shadow_bass') or 0) >= 0.10,
              str(base['params'].get('shadow_bass')))
        # 前端按曲目 seed 抽层：同一 scene 不同 seed 应给出不同组合
        check('scene 稳定（同封面同结果）',
              [l.get('element') for l in coverfx._scene_for(
                  r4['hash'], os.path.join(coverfx.FX_DIR, r4['hash'][:2], r4['hash'], 'subject.jpg'), None)['layers']]
              == [l.get('element') for l in sc['layers']])

    # 分类：深底花朵特写（粉主体 + 金散景）不能被判成逆光森林
    from backend.scene_gen import classify, RECIPES, POOL
    bloom = classify(None, None, {'rose': 0.05, 'gold': 0.05, 'warm': 0.49, 'dark': 0.73,
                                  'bright': 0.03, 'green': 0.002, 'blue': 0.12, 'lum': 0.24})
    check('深底花朵特写分类为 bloom', bloom == 'bloom', bloom)
    forest = classify(None, None, {'rose': 0.0, 'gold': 0.10, 'warm': 0.30, 'dark': 0.55,
                                   'bright': 0.05, 'green': 0.30, 'blue': 0.05, 'lum': 0.30})
    check('暖调森林仍是 forest（不被 bloom 抢）', forest == 'forest', forest)
    check('bloom 有整套 recipe', len(RECIPES.get('bloom') or []) >= 3)
    check('bloom 元素池足够多', len(POOL.get('bloom') or []) >= 6,
          str(len(POOL.get('bloom') or [])))

    # ---- 0.7.19 电平通道解耦 ----
    root = pathlib.Path(__file__).resolve().parents[2]
    bridge = (root / 'packaging/android/app/src/main/java/com/github/olddriverdoge/audiocpm/AudioCpmBridge.java').read_text(encoding='utf-8')
    mainact = (root / 'packaging/android/app/src/main/java/com/github/olddriverdoge/audiocpm/MainActivity.java').read_text(encoding='utf-8')
    floatsvc = (root / 'packaging/android/app/src/main/java/com/github/olddriverdoge/audiocpm/FloatingPlayService.java').read_text(encoding='utf-8')
    covfx = (root / 'frontend/js/coverfx.js').read_text(encoding='utf-8')
    # 0.7.27 起渲染核心以压缩产物分发（frontend/js/coverfx.min.js），源码在私有仓库。
    # 这里优先用源码做静态断言；没有源码时这些断言标记为"跳过"，行为断言由
    # coverfx_ui_test.mjs / coverfx_scene_test.mjs 在真实产物上跑。
    _scn_paths = [root / 'frontend/js/scene2d.js']
    _env_core = os.environ.get('COVERFX_CORE')
    if _env_core:
        _scn_paths.append(pathlib.Path(_env_core) / 'core/scene2d.js')
    _scn_paths.append(root.parent / 'coverfx-standalone/core/scene2d.js')
    scn_src = None
    for _p in _scn_paths:
        if _p.exists():
            scn_src = _p.read_text(encoding='utf-8')
            break
    SCN_OK = scn_src is not None
    scn = scn_src or ''

    def jc(name, cond, extra=''):
        if not SCN_OK:
            check(name + '（渲染源码在私有仓库，跳过）', True)
        else:
            check(name, cond, extra)
    sink = (root / 'packaging/android/app/src/main/cpp/aaudio_sink.cpp').read_text(encoding='utf-8')

    check('原生桥提供独立 meter()（不经过 spectrum 的 seq 缓存）',
          'public static String meter()' in bridge and 'AaudioAudioSink.meterFrames()' in bridge)
    check('两个 WebView 都暴露 meter() 给 JS',
          mainact.count('public String meter()') >= 1 and floatsvc.count('public String meter()') >= 1)
    # JS 里 meter() 必须排在 spectrum() 之前
    i_meter = covfx.find("AudioCpmNative.meter === 'function'")
    i_spec = covfx.find("AudioCpmNative.spectrum() || '{}'")
    check('封面电平优先 meter()，spectrum() 只作回落', 0 <= i_meter < i_spec,
          'meter@%d spec@%d' % (i_meter, i_spec))
    check('电平衰减按秒（τ=0.10s），不随缓冲区大小变化',
          'kDecay' in sink and '/ 0.10f' in sink)
    check('分析步进按墙钟累计（调用次数不影响节奏）',
          'Scene2D.setClock = function' in scn and '_analyzeStep' in scn and 'if (acc < 0.025)' in scn)
    check('归一化窗口按时间淘汰（不是按帧数）',
          "HT.shift(); BE.shift()" in scn and 'WIN * 1000' in scn)
    # ---- 0.7.21 文字保护带加大 + 光点收敛 ----
    # ---- 0.7.22 镂空/反白字识别 + dB 触发 ----
    try:
        from PIL import Image, ImageDraw, ImageFont
        try:
            _f = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 64)
        except Exception:
            _f = ImageFont.load_default()

        # 白底方块里挖出来的深色字：笔画比周围更暗，只有"暗笔画"通道能抓到
        im = Image.new('RGB', (720, 720), (18, 20, 28))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([70, 470, 650, 585], radius=18, fill=(248, 248, 250))
        d.text((110, 492), 'KNOCKOUT', font=_f, fill=(20, 22, 30))
        pk = os.path.join(TMP, 'knock.png')
        im.save(pk)
        bk = scene_gen.detect_text_boxes(pk)
        hit = any(b[1] < 0.72 and b[3] > 0.74 and b[0] < 0.30 for b in bk)
        check('镂空/反白字（白底深笔画）能被识别成文字框', bool(bk) and hit, str(bk))

        # 亮牌匾上的深色字（没有方块底）也要抓到
        im2 = Image.new('RGB', (720, 720), (12, 14, 22))
        d2 = ImageDraw.Draw(im2)
        d2.ellipse([60, 420, 660, 660], fill=(235, 232, 226))
        d2.text((130, 505), 'WHITE CARD', font=_f, fill=(25, 25, 30))
        pc = os.path.join(TMP, 'card.png')
        im2.save(pc)
        bc = scene_gen.detect_text_boxes(pc)
        check('亮底深字（牌匾/标签）也能识别', bool(bc) and any(b[3] > 0.7 for b in bc), str(bc))
    except ImportError:
        check('跳过镂空字用例（无 PIL）', True)

    check('OCR 文字保护带基准 0.042、字多时下限 0.32（不把封面保护到没效果）',
          'var pad = 0.042 * pm' in scn and 'Math.max(0.32, Math.min(1, 1 - cov / 0.55))' in scn)
    jc('光点光晕半径减半（1.6 → 0.8）',
          'GF.r * base * 0.8 * sMul' in scn)
    jc('光点固定落在原图光源像素上（无 dr 漂移、无 shock 外推）',
          'D.dr' not in scn and 'D.sp * spMul' not in scn and 'GF.x * W - size' in scn and '(0.06 + 0.94 * tw2)' in scn)
    jc('shimmer-14：点光源成色闸门 + 全员参与按瞬时亮度限流（不再按 stride 固定抽子集）',
          'pMaxC < 0.40' in scn and 'contrast < 0.45' in scn and 'contrast < 0.46' in scn
          and 'sel.sort(function (m, n) { return aa[n] - aa[m]; })' in scn
          and 'stride' not in scn and "version: 'shimmer-14'" in scn)

    # 0.7.23：整体光晕与光点分成两条通道
    jc('整体光晕不吃拍点（低频呼吸 0.07）',
          '0.86 + 0.14 * Math.sin' in scn and '(1 + 0.02 * beat)' in scn)
    jc('光点随拍点跳动（beat 0.30 增益）',
          '(1 + 0.30 * beat) * (1 + 0.30 * shock)' in scn)
    jc('微光层走 glow 通道',
          "D.glow === undefined ? D.amt : D.glow" in scn)
    # 0.7.24：高潮→低谷的"剧场落幕" + 元素跨层遮挡
    # 0.7.34：收紧口径——先进过高潮段（段落响度高水位），再相对近期峰值骤降 ≥14dB；
    # 高水位快遗忘（1.2dB/s），25s 冷却、整曲最多 2 次；seek/切歌暖机窗内不触发。
    jc('落幕由"先响过 + 峰值骤降 ≥14dB"触发（不是拍点）',
          'this._dpk - dt * 1.2' in scn and '(dpk - lvlDb) >= 14.0' in scn and '_dpkLoud' in scn)
    jc('落幕持续 5s，0.8s 起幕、最后 2s 收幕',
          'if (dsince < 5)' in scn and 'dsince / 0.8' in scn and '1 - (dsince - 3) / 2' in scn)
    jc('落幕用近景质心做聚光灯（不是整幅压暗）',
          'B.spot' in scn and 'createRadialGradient(sx * W, sy * H' in scn)
    jc('落幕时近景提亮、远景压暗',
          'nearG *= (1 + 0.70 * dusk)' in scn and 'farG *= (1 - 0.60 * dusk)' in scn)
    # 0.7.35：离线波形 plan——setPlan 注入落幕点、setTime 注入歌曲进度，按进度查表触发
    jc('离线 plan：setPlan/setTime 注入落幕点与歌曲进度',
          'Scene2D.prototype.setPlan' in scn and 'Scene2D.prototype.setTime' in scn and 'plan.duskAt' in scn)
    jc('plan 按歌曲进度查表、提前 0.5s 起幕',
          'LEAD = 0.5' in scn and 'pts[pj] - LEAD' in scn and 'this._songT' in scn)
    jc('元素按深度分两趟画（远景可被遮挡）',
          "pass === 'far'" in scn and "pass === 'near'" in scn and "'destination-out'" in scn)
    # 0.7.25：深度不再用 rand+sin 那套（均值压在前景分界线上，看着全都浮在表面），
    # 改成加载时按槽位均分好的计划表，层内再小幅穿行。
    jc('元素深度走均分计划表（远/中/近各 1/3）',
          '_assignDepthPlan' in scn and '0.06 + 0.84 * ((i + 0.5) / n)' in scn)
    jc('元素深度层内仍随寿命小幅穿行',
          'dep0 + 0.09 * Math.sin(age * 6.2832 + dph)' in scn and 'DEP_SPLIT' in scn)
    jc('文字有独立图层，压在所有特效之上',
          '_bakeTextLayer' in scn and 'drawImage(this.textLayer' in scn)
    jc('元素不再被文字框硬剔除（改由文字层遮挡）',
          'inText' not in scn)
    # 0.7.26：元素"时隐时现"是因为数量跟着 _dyn 每帧变、亮度乘了瞬时频段/拍点。
    jc('元素数量写死（不再随能量每帧增减）',
          'Math.round(n0 * (0.55 + 0.85 * dyn))' not in scn and 'L.count || 18' in scn)
    jc('元素亮度只吃 τ≈1.2s 的慢包络（不吃 band/onset）',
          '_elemEnv' in scn and 'dtE / 1.2' in scn and '0.74 + 0.26 * env' in scn)
    jc('主体掩膜 = 近景 + 0.5×中景', 'subject: sub' in scn and 'sg.globalAlpha = 0.5' in scn)

    jc('触发阈值默认 20dB',
          'thr: 20.0' in scn and 'thr: [12, 28]' in scn and '=== undefined ? 20 : T.thr' in scn)

finally:
    shutil.rmtree(TMP, ignore_errors=True)

ok = sum(1 for r in results if r[0])
for r, name, extra in results:
    print(('OK  ' if r else 'FAIL') + name + (('  → ' + extra) if (extra and not r) else ''))
print('-----------------------------------------')
print('RESULT: ' + ('PASS' if ok == len(results) else 'FAIL') +
      ' (pass=%d fail=%d)' % (ok, len(results) - ok))
sys.exit(0 if ok == len(results) else 1)
