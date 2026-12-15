/* VfxTune v3 — 「调参 / 状态」页（0.7.18）
 *
 * 全自动化之后，"调呈现"没有意义了：亮度/速度/闪烁本来就该由电平决定。
 * 所以这一页只留两件事：
 *   1) 观察：通道状态、频段、E、拍点、实际绘制值、画面变化量；
 *   2) 两个真正影响"跟得紧不紧"的高级系数：灵敏度 sens、触发阈值 thr。
 * 呈现型的 5 个旋钮挪回「效果 → 主体自发光」，且只在关闭「跟随节奏」时出现。
 * 诊断信息也并进这一页（折叠），不再单独占一个标签。
 */
(function (root) {
  'use strict';

  var KNOBS = [
    {k: 'sens', label: '响度灵敏度', min: 0.2, max: 3.0, step: 0.05,
     desc: '段落能量被放大的倍数，只作用于"被驱动的那部分"，不抬高底光。1=标定值，调高会更早看到起伏。'},
    {k: 'thr', label: '高潮触发阈值 (dB)', min: 6, max: 16, step: 0.5,
     desc: '当前段落要比 20 秒内最安静的时刻响多少 dB 才算"从平缓跨到高潮"。10 = 功率差 10 倍（听感上很明显的一级台阶）；调高到 14~16 基本只有真正的爆点才会亮。'}
  ];

  var host = null, built = false, timer = 0, tune = null;

  function $(id) { return document.getElementById(id); }
  function clone(o) { return JSON.parse(JSON.stringify(o)); }
  function num(v, d) { v = Number(v); return isFinite(v) ? v : d; }

  function defaults() {
    return (root.Scene2D && Scene2D.tuneDefaults) ? clone(Scene2D.tuneDefaults)
      : {v: 2, amt: 1, speed: 1, sparkle: 1, depth: 1, smooth: 0.35};
  }
  function current() {
    if (!tune) {
      var opt = (root.CoverFx && CoverFx.options) ? CoverFx.options() : {};
      tune = (opt.tune && opt.tune.v >= 2) ? clone(opt.tune) : defaults();
    }
    return tune;
  }
  function apply() {
    if (root.CoverFx && CoverFx.setTune) CoverFx.setTune(clone(tune));
  }

  function tapInfo() {
    if (!(root.CoverFx && CoverFx.tapDiag)) return null;
    try { return CoverFx.tapDiag(); } catch (_) { return null; }
  }
  function autoInfo() {
    var c = (root.CoverFx && CoverFx.composition) ? CoverFx.composition() : null;
    return (c && c.auto) || null;
  }

  function bar(label, v, color, max) {
    var w = document.createElement('div');
    w.className = 'vt-bar';
    var pct = Math.round(Math.max(0, Math.min(1, v / (max || 1))) * 100);
    w.innerHTML = '<span>' + label + '</span><i><b style="width:' + pct +
      '%;background:' + (color || '#7fd4ff') + '"></b></i><em>' + Number(v).toFixed(2) + '</em>';
    return w;
  }

  function paintChan() {
    var box = $('vt-chan');
    if (!box) return;
    var d = tapInfo();
    var raw = (d && d.raw) || {};
    var rb = $('vt-raw');
    if (rb) {
      rb.innerHTML = '';
      rb.appendChild(bar('B 低频', raw.bass || 0, '#ffcf6a'));
      rb.appendChild(bar('M 中频', raw.mid || 0, '#7fe3b0'));
      rb.appendChild(bar('H 高频', raw.high || 0, '#7fd4ff'));
      rb.appendChild(bar('O 起音', raw.onset || 0, '#ff8fb0'));
    }
    var txt = '', cls = 'vt-chan';
    if (!d || !d.n) {
      txt = '✗ 一帧都没采到：VFX 没在跑，或音频 tap 没启动';
      cls += ' bad';
    } else if (!d.alive) {
      txt = '✗ 采样已停 ' + (d.age > 0 ? (d.age / 1000).toFixed(1) + 's' : '') + ' · 累计 ' + d.n + ' 帧';
      cls += ' bad';
    } else if (d.src === 'aaudio') {
      txt = '✓ AAudio 输出端在采 · ' + d.n + ' 帧 · 已写 ' +
        (d.meterFrames >= 0 ? d.meterFrames : '?') + ' 帧 PCM';
    } else if (d.src === 'none') {
      txt = '✗ 原生桥没返回数据' + (d.err ? '（' + d.err + '）' : '');
      cls += ' bad';
    } else if (d.zeroRatio > 0.9) {
      txt = '✗ bands 全为 0 且没有输出端计量（sink=' + (d.sink || '?') + '）';
      cls += ' bad';
    } else {
      txt = '✓ 在采：' + d.src + ' · ' + d.n + ' 帧';
      if (!d.renderer) cls += ' warn';
    }
    box.className = cls;
    box.textContent = txt;
  }

  function paintMeters() {
    paintChan();
    var a = autoInfo() || {};
    var dr = a.drive || {};
    var box = $('vt-live');
    if (box) {
      box.innerHTML = '';
      box.appendChild(bar('能量 E', a.E || 0, '#ffcf6a'));
      box.appendChild(bar('拍点', a.beat || 0, '#ff8fb0'));
      box.appendChild(bar('变化率', a.flux || 0, '#7fe3b0'));
      box.appendChild(bar('强度', dr.amt || 0, '#a99bff', 2.4));
      var bn = a.bn || {bass: 1, mid: 1, high: 1};
      box.appendChild(bar('低频（相对底噪）', Math.min(1.5, bn.bass || 0) / 1.5, '#6ec3ff', 1));
      box.appendChild(bar('中频（相对底噪）', Math.min(1.5, bn.mid || 0) / 1.5, '#6effd2', 1));
      box.appendChild(bar('高频（相对底噪）', Math.min(1.5, bn.high || 0) / 1.5, '#ffd76e', 1));
      var vis = null;
      try { var c = root.CoverFx && CoverFx.composition && CoverFx.composition(); vis = c && c.vis; } catch (_) {}
      if (vis) {
        box.appendChild(bar('实际绘制 amt', Math.min(3, vis.amt || 0) / 3, '#8fb6ff', 1));
        box.appendChild(bar('实际绘制 size', Math.min(2, vis.size || 0) / 2, '#c6a4ff', 1));
        box.appendChild(bar('拍点冲击', Math.min(1, vis.shock || 0), '#ff7d7d', 1));
      }
      var mo = (root.CoverFx && CoverFx.motion) ? CoverFx.motion() : 0;
      box.appendChild(bar('画面变化（应 >3）', Math.min(20, mo) / 20, '#ff9d6e', 1));
    }
    var info = $('vt-span');
    if (info && a.lo !== undefined) {
      info.textContent = '即时 ' + (a.E || 0).toFixed(2) +
        ' / 段落 ' + (a.slow || 0).toFixed(2) +
        ' / 抬升 ' + (a.rise || 0).toFixed(2) +
        '，闪烁频率 ' + (dr.speed || 0).toFixed(2) +
        '，强度 ' + (dr.amt || 0).toFixed(2) +
        '，响度差 ' + (a.db || 0).toFixed(1) + 'dB' +
        '，高潮 ' + (a.surgeN || 0) + '/2';
    }
    KNOBS.forEach(function (kb) {
      var el = $('vt-k-' + kb.k);
      if (el) el.textContent = kb.k === 'thr' ? Number(current()[kb.k]).toFixed(1)
                                          : Number(current()[kb.k]).toFixed(2);
    });
  }

  function knobRow(kb) {
    var row = document.createElement('div');
    row.className = 'vt-knob';
    var head = document.createElement('div');
    head.className = 'vt-knob-head';
    head.innerHTML = '<b>' + kb.label + '</b><em id="vt-k-' + kb.k + '">' +
      Number(current()[kb.k]).toFixed(2) + '</em>';
    row.appendChild(head);
    var r = document.createElement('input');
    r.type = 'range'; r.min = kb.min; r.max = kb.max; r.step = kb.step;
    r.value = current()[kb.k];
    r.dataset.knob = kb.k;
    r.oninput = function () {
      tune = current();
      tune[kb.k] = num(r.value, tune[kb.k]);
      apply();
      var el = $('vt-k-' + kb.k); if (el) el.textContent = Number(tune[kb.k]).toFixed(2);
    };
    row.appendChild(r);
    var hint = document.createElement('div');
    hint.className = 'vt-hint';
    hint.textContent = kb.desc;
    row.appendChild(hint);
    return row;
  }

  function paintKnobs() {
    var box = $('vt-knobs');
    if (!box) return;
    box.innerHTML = '';
    KNOBS.forEach(function (kb) { box.appendChild(knobRow(kb)); });
  }

  var PRESETS = {
    light: {label: '轻', amt: 0.80, speed: 0.85, sparkle: 0.75, depth: 0.80, smooth: 0.6},
    std: {label: '标准', amt: 1.00, speed: 1.00, sparkle: 1.00, depth: 1.00, smooth: 0.5},
    strong: {label: '强', amt: 1.12, speed: 1.12, sparkle: 1.25, depth: 1.20, smooth: 0.35}
  };
  function applyPreset(name) {
    var p = PRESETS[name] || PRESETS.std;
    tune = defaults();
    tune.amt = p.amt; tune.speed = p.speed; tune.sparkle = p.sparkle;
    tune.depth = p.depth; tune.smooth = p.smooth;
    apply(); paintKnobs();
  }

  function exportJson() {
    var opt = (root.CoverFx && CoverFx.options) ? CoverFx.options() : {};
    var a = autoInfo() || {};
    var pack = {
      app: 'Audio-CPM', kind: 'vfx-tune', ver: 4,
      createdAt: new Date().toISOString(),
      shim: opt.shim || null,
      tune: current(),
      sample: {E: a.E || 0, beat: a.beat || 0, flux: a.flux || 0,
               lo: a.lo, hi: a.hi, amt: (a.drive && a.drive.amt) || 0}
    };
    var txt = JSON.stringify(pack, null, 2);
    var ta = $('vt-json');
    if (ta) { ta.value = txt; ta.focus(); ta.select(); }
    try {
      if (navigator.clipboard) navigator.clipboard.writeText(txt);
      var b = $('vt-copy');
      if (b) { b.textContent = '已复制'; setTimeout(function () { b.textContent = '复制'; }, 1400); }
    } catch (_) {}
    return txt;
  }
  function importJson(txt) {
    var pack;
    try { pack = JSON.parse(txt); } catch (_) { return {ok: false, error: 'JSON 解析失败'}; }
    var t = (pack && pack.tune) ? pack.tune : pack;
    if (!t || t.amt === undefined) return {ok: false, error: '缺少 amt 等旋钮字段'};
    tune = t;
    if (pack.shim && root.CoverFx) CoverFx.setShimParams(pack.shim);
    apply(); paintKnobs();
    return {ok: true};
  }

  function build(el) {
    if (built && host === el) return;
    host = el; built = true;
    el.innerHTML = '';

    var ch = document.createElement('div');
    ch.className = 'vt-sec';
    ch.innerHTML = '<b>通道状态</b><div id="vt-chan" class="vt-chan">读取中…</div>' +
      '<div id="vt-raw" class="vt-meters"></div>' +
      '<div class="vt-hint">上面四条是原始读数，未经过任何换算。原始不动 = 通道没通，调旋钮没用。</div>';
    el.appendChild(ch);

    var live = document.createElement('div');
    live.className = 'vt-sec';
    live.innerHTML = '<b>现场读数</b><div id="vt-live" class="vt-meters"></div>' +
      '<div class="vt-hint" id="vt-span">—</div>';
    el.appendChild(live);

    var kn = document.createElement('div');
    kn.className = 'vt-sec';
    kn.innerHTML = '<details class="vt-adv"><summary>高级（灵敏度 / 触发阈值）</summary>' +
      '<div id="vt-knobs" class="vt-knobs"></div>' +
      '<div class="vt-hint">这两个直接改分析侧：灵敏度乘在"被音频驱动的那部分"上；' +
      '触发阈值决定多大的抬升才算一拍。改完立刻生效，不用重开面板。</div></details>';
    el.appendChild(kn);

    var tools = document.createElement('div');
    tools.className = 'vt-sec';
    tools.innerHTML =
      '<b>预设 / 导出</b>' +
      '<div class="vt-tools">' +
      '<button type="button" class="small" data-preset="light">轻</button>' +
      '<button type="button" class="small" data-preset="std">标准</button>' +
      '<button type="button" class="small" data-preset="strong">强</button>' +
      '<button type="button" class="small" id="vt-reset">恢复出厂</button>' +
      '</div>' +
      '<div class="vt-tools"><button type="button" class="small" id="vt-pulse">试打一拍</button>' +
      '<span class="vt-hint" style="margin:0">不碰音频，直接给画面注一拍：跳了=绘制通，没跳=绘制侧有问题</span></div>' +
      '<div class="vt-tools"><button type="button" class="small" id="vt-export">导出参数</button>' +
      '<button type="button" class="small" id="vt-copy">复制</button>' +
      '<button type="button" class="small" id="vt-import">导入</button></div>' +
      '<div class="vt-hint" id="vt-obs">切歌和拖进度会自动做 350ms 过渡，不会再"闪一下"。</div>' +
      '<details class="vt-adv" id="vt-diag-box"><summary>诊断信息（场景 / seed / 生效层）</summary>' +
      '<pre class="vfx-diag" id="vt-diag">展开时刷新</pre>' +
      '<button type="button" class="small" id="vt-diag-copy">复制诊断</button></details>' +
      '<textarea id="vt-json" class="vt-json" spellcheck="false" placeholder="导出后复制发我；也可把预设 JSON 粘进来点导入"></textarea>';
    el.appendChild(tools);

    paintKnobs(); paintMeters();

    $('vt-reset').onclick = function () { tune = defaults(); apply(); paintKnobs(); };
    var dbox = $('vt-diag-box');
    if (dbox) dbox.addEventListener('toggle', function () {
      if (!dbox.open) return;
      var pre = $('vt-diag');
      if (pre) pre.textContent = (root.VfxPanel && VfxPanel.diagText) ? VfxPanel.diagText() : '—';
    });
    var dcopy = $('vt-diag-copy');
    if (dcopy) dcopy.onclick = function () {
      var pre = $('vt-diag');
      try { navigator.clipboard.writeText(pre ? pre.textContent : ''); } catch (_) {}
      dcopy.textContent = '已复制';
      setTimeout(function () { dcopy.textContent = '复制诊断'; }, 1400);
    };
    $('vt-pulse').onclick = function () {
      var n = (root.CoverFx && CoverFx.pulse) ? CoverFx.pulse(4) : 0;
      var o = $('vt-obs');
      if (o) o.textContent = n ? '已注入 ' + n + ' 拍（不经过音频通道）' : '渲染器未就绪，先播放一曲';
    };
    $('vt-export').onclick = exportJson;
    $('vt-copy').onclick = exportJson;
    $('vt-import').onclick = function () {
      var r = importJson($('vt-json').value || '');
      var o = $('vt-obs'); if (o) o.textContent = r.ok ? '已导入并生效' : ('导入失败：' + r.error);
    };
    el.querySelectorAll('[data-preset]').forEach(function (b) {
      b.onclick = function () { applyPreset(b.dataset.preset); };
    });
    if (!timer) timer = setInterval(paintMeters, 160);
  }

  root.VfxTune = {
    build: build, exportJson: exportJson, importJson: importJson,
    tapInfo: tapInfo, presets: PRESETS, applyPreset: applyPreset, defaults: defaults,
    get tune() { return current(); },
    set tune(t) { tune = t; apply(); }
  };
})(window);
