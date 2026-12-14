/* VfxTune — 音频驱动链路调参台（0.7.12）
 *
 * 目的：让用户能在真机上把"音频 → 特征 → 自发光参数"整条链路的所有系数调出来，
 * 调满意后一键导出 JSON 发回来做预设，而不是靠盲猜。
 *
 * 三层：
 *   输入侧  in.*   怎么从频谱里读 onset / 变化率 / 响度 / BPM
 *   输出侧  out.*  每个参数 min/max + 用哪些特征、权重多少
 *   工具    标定/预设/导出导入
 *
 * 输出公式：value = min + (max-min) * Σ(w·feature)/Σw
 * 默认让 (max-min) = Σw，于是和早期加法式完全等价；调大 max 就会更夸张。
 */
(function (root) {
  'use strict';

  var IN_CN = {
    peakDecay: ['拍点保持', 0.30, 0.98, 0.02, 'onset 峰保持衰减，越大越不容易漏拍'],
    peakFloor: ['灵敏度下限', 0.04, 0.60, 0.02, '自适应峰值下限，越小越灵敏'],
    trigRatio: ['触发阈值', 0.10, 0.90, 0.02, '相对近期峰值的触发阈值，越小越容易触发'],
    minGap: ['最小拍距', 0.08, 0.60, 0.01, '两次拍点最小间隔（秒）'],
    ioiMin: ['BPM 下限间隔', 0.15, 0.60, 0.01, '计入 BPM 的最短间隔（秒）'],
    ioiMax: ['BPM 上限间隔', 0.60, 3.00, 0.05, '最长间隔（秒）'],
    bpmLo: ['BPM 折算下限', 50, 100, 1, '低于该值 ×2'],
    bpmHi: ['BPM 折算上限', 140, 220, 1, '高于该值 ÷2'],
    bpmRef: ['速度参考 BPM', 80, 200, 1, '速度归一化用的 BPM'],
    bpmSmooth: ['BPM 平滑', 0.02, 0.60, 0.01, '越小越稳、越大越跟手'],
    fluxGain: ['变化率增益', 0.10, 2.00, 0.05, '电平差分放大，越大越敏感'],
    fluxSmooth: ['变化率平滑', 0.02, 0.80, 0.01, ''],
    dynLevel: ['响度权重·电平', 0, 1, 0.02, ''],
    dynBass: ['响度权重·低频', 0, 1, 0.02, ''],
    dynOnset: ['响度权重·拍点', 0, 1, 0.02, ''],
    dynSmooth: ['响度平滑', 0.02, 0.60, 0.01, ''],
    beatDecay: ['拍点衰减', 1.0, 12.0, 0.2, '越大拍点消失越快'],
    beatSmooth: ['拍点平滑', 0.05, 0.90, 0.02, '越大越"跳"']
  };
  var VIS_CN = {
    gain: ['总增益', 0.20, 3.00, 0.05, '最直接的一档：觉得淡就往 1.6 试，觉得糊就往 0.8'],
    base: ['基础亮度', 0.10, 1.50, 0.05, '没声音时的底亮度'],
    high: ['高频贡献', 0, 1.50, 0.05, '高频越多越亮，适合镲片/弦乐'],
    onset: ['拍点贡献', 0, 1.50, 0.05, '鼓点越强越亮'],
    zoom: ['柔化放大', 1.00, 1.30, 0.01, '越小越锐利，越大越柔（太大会糊）']
  };
  var OUT_CN = {
    amt: ['强度', 0.05, 2.20],
    speed: ['速度', 0.10, 3.00],
    size: ['尺寸', 0.30, 2.00],
    density: ['密度', 0.10, 2.40],
    twinkle: ['闪烁', 0.10, 4.00]
  };
  var FEAT_CN = {dyn: '响度', beat: '拍点', flux: '变化率', bpm: 'BPM'};

  var host = null, built = false, timer = 0, observing = null, obsBuf = null;
  var tune = null;

  function $(id) { return document.getElementById(id); }
  function clone(o) { return JSON.parse(JSON.stringify(o)); }
  function num(v, d) { v = Number(v); return isFinite(v) ? v : d; }

  function defaults() {
    return (root.Scene2D && Scene2D.tuneDefaults) ? clone(Scene2D.tuneDefaults) : null;
  }
  function current() {
    if (!tune) {
      var opt = (root.CoverFx && CoverFx.options) ? CoverFx.options() : {};
      tune = opt.tune ? clone(opt.tune) : defaults();
    }
    return tune;
  }
  function apply() {
    if (root.CoverFx && CoverFx.setTune) CoverFx.setTune(tune);
    paintValues();
  }

  /* ---------- 现场读数 ---------- */
  function meters() {
    var c = (root.CoverFx && CoverFx.composition) ? CoverFx.composition() : null;
    var a = (c && c.auto) || null;
    var d = tapInfo && tapInfo();
    var raw = (d && d.raw) || (a && a.raw) || {};
    if (!a) {
      // 渲染器没建（还没开始播/封面还没加载）：拿原始信号换算一个粗略响度，
      // 至少能看出"音频到底有没有进来"，而不是四条全 0 让人误判成参数不灵
      var lvl = Math.max((raw.bass || 0) * 0.95, raw.mid || 0, (raw.high || 0) * 0.8, (raw.onset || 0) * 0.55);
      return {dyn: lvl, flux: 0, beat: raw.onset || 0, bpm: 0, drive: null};
    }
    return {
      bass: raw.bass || 0, mid: raw.mid || 0, high: raw.high || 0, onset: raw.onset || 0,
      dyn: a.dyn || 0, flux: a.flux || 0, beat: a.beat || 0, bpm: a.bpm || 0,
      drive: a.drive || null
    };
  }

  function bar(label, v, color) {
    var w = document.createElement('div');
    w.className = 'vt-bar';
    w.innerHTML = '<span>' + label + '</span><i><b style="width:' + Math.round(Math.max(0, Math.min(1, v)) * 100) +
      '%;background:' + (color || '#7fd4ff') + '"></b></i><em>' + v.toFixed(2) + '</em>';
    return w;
  }

  function tapInfo() {
    if (!(root.CoverFx && CoverFx.tapDiag)) return null;
    try { return CoverFx.tapDiag(); } catch (_) { return null; }
  }

  function paintChan() {
    var box = $('vt-chan');
    if (!box) return;
    var d = tapInfo();
    var m = meters();
    var raw = (d && d.raw) || {};
    // 原始四条：直接来自 audioTap，不经过 _analyze，用来判断"通道通不通"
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
      txt = '✗ 一帧都没采到：VFX 没在跑，或音频 tap 没启动（先播一首歌，再打开 VFX）';
      cls += ' bad';
    } else if (!d.alive) {
      txt = '✗ 采样已停 ' + (d.age > 0 ? (d.age / 1000).toFixed(1) + 's' : '') +
            '（播放暂停，或后台服务被系统回收）· 累计 ' + d.n + ' 帧';
      cls += ' bad';
    } else if (d.src === 'aaudio') {
      txt = '✓ 在采：AAudio 输出端 · ' + d.n + ' 帧 · ' + (d.age >= 0 ? d.age + 'ms 前' : '') +
            ' · 已写 ' + (d.meterFrames >= 0 ? d.meterFrames : '?') + ' 帧 PCM' +
            (d.renderer ? '' : ' · 渲染器未建');
      if (!d.renderer) cls += ' warn';
    } else if (d.src === 'none') {
      txt = '✗ 原生桥没返回数据：AudioCpmNative.spectrum 不可用或报错' + (d.err ? '（' + d.err + '）' : '');
      cls += ' bad';
    } else if (d.zeroRatio > 0.9) {
      txt = '✗ bands/linbars/bars 全为 0（占 ' + Math.round(d.zeroRatio * 100) + '%），' +
            '且输出端计量也没拿到（sink=' + (d.sink || '?') + '）';
      cls += ' bad';
    } else {
      txt = '✓ 通道在采：' + d.src + ' · ' + d.n + ' 帧 · ' + (d.age >= 0 ? d.age + 'ms 前' : '') +
            ' · Σbands ' + d.bandsSum + ' · 渲染器' + (d.renderer ? '在跑' : '未建');
      if (!d.renderer) cls += ' warn';
    }
    if (m.bpm > 0) txt += ' · BPM ' + m.bpm.toFixed(0);
    box.className = cls;
    box.textContent = txt;
  }

  function paintMeters() {
    paintChan();
    var m = meters();
    var box = $('vt-meters');
    if (!box) return;
    box.innerHTML = '';
    box.appendChild(bar('响度', m.dyn, '#ffcf6a'));
    box.appendChild(bar('拍点', m.beat, '#ff8fb0'));
    box.appendChild(bar('变化率', m.flux, '#7fe3b0'));
    var b = document.createElement('div');
    b.className = 'vt-bar';
    b.innerHTML = '<span>BPM</span><i><b style="width:' + Math.round(Math.max(0, Math.min(1, m.bpm / 180)) * 100) +
      '%;background:#a99bff"></b></i><em>' + (m.bpm ? m.bpm.toFixed(0) : '—') + '</em>';
    box.appendChild(b);
    if (observing && obsBuf) {
      obsBuf.push({dyn: m.dyn, beat: m.beat, flux: m.flux, bpm: m.bpm});
      var left = Math.max(0, 8 - (Date.now() - obsBuf.t0) / 1000);
      if ($('vt-obs')) $('vt-obs').textContent = '采集中… 还剩 ' + left.toFixed(1) + 's（' + obsBuf.length + ' 帧）';
      if (left <= 0) finishObserve();
    }
    // 输出侧当前生效值
    var d = m.drive;
    if (d) {
      Object.keys(d).forEach(function (k) {
        var el = $('vt-live-' + k);
        if (el) el.textContent = Number(d[k]).toFixed(2);
      });
    }
  }

  /* ---------- 输入侧 ---------- */
  function inputRow(key, grp, table) {
    grp = grp || 'in';
    var T = (current()[grp] || {}), meta = (table || IN_CN)[key] || [key, 0, 1, 0.01, ''];
    var row = document.createElement('label');
    row.className = 'vt-row';
    row.title = meta[4] || '';
    row.innerHTML = '<span>' + meta[0] + '</span>';
    var inp = document.createElement('input');
    inp.type = 'number';
    inp.step = meta[3]; inp.min = meta[1]; inp.max = meta[2];
    inp.value = T[key];
    inp.dataset.in = key; inp.dataset.grp = grp;
    inp.onchange = function () {
      T[key] = Math.max(meta[1], Math.min(meta[2], num(inp.value, T[key])));
      inp.value = T[key];
      apply();
    };
    var s = document.createElement('input');
    s.type = 'range'; s.min = meta[1]; s.max = meta[2]; s.step = meta[3]; s.value = T[key];
    s.oninput = function () { inp.value = s.value; inp.onchange(); };
    row.appendChild(s); row.appendChild(inp);
    return row;
  }

  /* ---------- 输出侧 ---------- */
  function outRow(key) {
    var T = current().out[key], meta = OUT_CN[key] || [key, 0, 2];
    var row = document.createElement('div');
    row.className = 'vt-out';
    var head = document.createElement('div');
    head.className = 'vt-out-head';
    head.innerHTML = '<b>' + meta[0] + '</b><em id="vt-live-' + key + '">—</em>';
    row.appendChild(head);

    var rg = document.createElement('div');
    rg.className = 'vt-out-range';
    ['min', 'max'].forEach(function (k) {
      var w = document.createElement('label');
      w.innerHTML = '<span>' + (k === 'min' ? '最小' : '最大') + '</span>';
      var inp = document.createElement('input');
      inp.type = 'number'; inp.step = 0.02; inp.min = meta[1]; inp.max = meta[2];
      inp.value = T[k]; inp.dataset.out = key; inp.dataset.k = k;
      inp.onchange = function () {
        T[k] = Math.max(meta[1], Math.min(meta[2], num(inp.value, T[k])));
        inp.value = T[k]; apply();
      };
      w.appendChild(inp); rg.appendChild(w);
    });
    row.appendChild(rg);

    var wg = document.createElement('div');
    wg.className = 'vt-out-weights';
    Object.keys(FEAT_CN).forEach(function (f) {
      var w = document.createElement('label');
      w.innerHTML = '<span>' + FEAT_CN[f] + '</span>';
      var inp = document.createElement('input');
      inp.type = 'number'; inp.step = 0.02; inp.min = 0; inp.max = 2.5;
      inp.value = T[f]; inp.dataset.out = key; inp.dataset.k = f;
      inp.onchange = function () {
        T[f] = Math.max(0, Math.min(2.5, num(inp.value, T[f])));
        inp.value = T[f]; apply();
      };
      w.appendChild(inp); wg.appendChild(w);
    });
    row.appendChild(wg);
    return row;
  }

  /* ---------- 标定：按真实播放的分布把范围铺满 ---------- */
  function startObserve() {
    observing = true;
    obsBuf = [];
    obsBuf.t0 = Date.now();
    if ($('vt-obs')) $('vt-obs').textContent = '采集中… 8s';
  }
  function finishObserve() {
    observing = false;
    var buf = (obsBuf || []).filter(function (x) { return x.bpm || x.dyn || x.beat; });
    obsBuf = null;
    if (!buf || buf.length < 8) { if ($('vt-obs')) $('vt-obs').textContent = '样本不足，先播一段有鼓点的音乐'; return; }
    var pct = function (arr, p) { var a = arr.slice().sort(function (x, y) { return x - y; }); return a[Math.min(a.length - 1, Math.max(0, Math.floor(a.length * p)))]; };
    var T = current();
    Object.keys(T.out).forEach(function (k) {
      var o = T.out[k];
      var ws = o.dyn + o.beat + o.flux + o.bpm;
      if (ws <= 0) return;
      var vals = buf.map(function (f) {
        var bpmN = Math.max(0, Math.min(1, (f.bpm || 0) / Math.max(1, T.in.bpmRef)));
        return Math.max(0, Math.min(1, (o.dyn * f.dyn + o.beat * f.beat + o.flux * f.flux + o.bpm * bpmN) / ws));
      });
      var lo = pct(vals, 0.05), hi = pct(vals, 0.95);
      if (hi - lo < 0.15) return;                     // 这一段太平，不动它的范围
      o.min = Math.max(0.05, +(o.min + (o.max - o.min) * lo).toFixed(2));
      o.max = Math.min(4, +(o.min + (o.max - o.min) * (hi - lo)).toFixed(2));
    });
    apply();
    paintInputs();
    if ($('vt-obs')) $('vt-obs').textContent = '标定完成：已按这段音乐的实际起伏重排各参数范围';
  }

  /* ---------- 预设 ---------- */
  var PRESETS = {
    soft: {label: '克制', k: 0.7},
    std: {label: '标准', k: 1.0},
    strong: {label: '强烈', k: 1.5}
  };
  function applyPreset(k) {
    var d = defaults();
    if (!d) return;
    Object.keys(d.out).forEach(function (key) {
      var o = d.out[key];
      var mid = (o.min + o.max) / 2, half = (o.max - o.min) / 2 * k;
      o.min = Math.max(0.05, mid - half);
      o.max = Math.min(4, mid + half);
    });
    // 外观一并跟着档位走：否则强度拉满也会被总增益压住，看起来"还是不明显"
    d.vis.gain = +(1 + (k - 1) * 0.9).toFixed(2);
    d.vis.high = +(0.34 + (k - 1) * 0.30).toFixed(2);
    d.vis.onset = +(0.30 + (k - 1) * 0.30).toFixed(2);
    tune = d;
    apply();
    paintInputs();
  }

  /* ---------- 导出 / 导入 ---------- */
  function exportJson() {
    var opt = (root.CoverFx && CoverFx.options) ? CoverFx.options() : {};
    var pack = {
      app: 'Audio-CPM', kind: 'vfx-tune', ver: 1,
      createdAt: new Date().toISOString(),
      shim: opt.shim || null,
      tune: current()
    };
    var txt = JSON.stringify(pack, null, 2);
    var ta = $('vt-json');
    if (ta) { ta.value = txt; ta.focus(); ta.select(); }
    try {
      if (navigator.clipboard) navigator.clipboard.writeText(txt);
      var b = $('vt-copy'); if (b) { b.textContent = '已复制'; setTimeout(function () { b.textContent = '复制'; }, 1400); }
    } catch (_) {}
    return txt;
  }
  function importJson(txt) {
    var pack;
    try { pack = JSON.parse(txt); } catch (_) { return {ok: false, error: 'JSON 解析失败'}; }
    var t = (pack && pack.tune) ? pack.tune : pack;
    if (!t || !t.in || !t.out) return {ok: false, error: '缺少 in/out'};
    tune = t;
    if (pack.shim && root.CoverFx) CoverFx.setShimParams(pack.shim);
    apply();
    paintInputs();
    return {ok: true};
  }

  /* ---------- 渲染 ---------- */
  function paintInputs() {
    var box = $('vt-in');
    if (!box) return;
    box.innerHTML = '';
    var T = current().in;
    Object.keys(IN_CN).forEach(function (k) { if (T[k] !== undefined) box.appendChild(inputRow(k)); });
    var vb = $('vt-vis');
    if (vb) {
      vb.innerHTML = '';
      var V = current().vis || {};
      Object.keys(VIS_CN).forEach(function (k) { if (V[k] !== undefined) vb.appendChild(inputRow(k, 'vis', VIS_CN)); });
    }
  }
  function paintOutputs() {
    var box = $('vt-out');
    if (!box) return;
    box.innerHTML = '';
    Object.keys(OUT_CN).forEach(function (k) { if (current().out[k]) box.appendChild(outRow(k)); });
  }
  function paintValues() { /* 数值由 input 自身持有，这里只保证 live 刷新 */ }

  function build(el) {
    if (built && host === el) return;
    host = el; built = true;
    el.innerHTML = '';

    var ch = document.createElement('div');
    ch.className = 'vt-sec';
    ch.innerHTML = '<b>通道状态</b><div id="vt-chan" class="vt-chan">读取中…</div>' +
      '<div id="vt-raw" class="vt-meters"></div>' +
      '<div class="vt-tools">' +
      '<button type="button" class="small" id="vt-sense">灵敏度拉满（测通道）</button>' +
      '<button type="button" class="small" id="vt-sense-off">恢复正常</button></div>' +
      '<div class="vt-hint">上面四条是**原始**读数（未经过任何换算）。原始不动 = 通道没通，调下面任何系数都没用。</div>';
    el.appendChild(ch);

    var m = document.createElement('div');
    m.className = 'vt-sec';
    m.innerHTML = '<b>派生特征 + 生效值</b><div id="vt-meters" class="vt-meters"></div>' +
      '<div class="vt-hint">先播一段副歌，看这四个条是否在动；不动就是音频链路没进来。</div>';
    el.appendChild(m);

    var inSec = document.createElement('div');
    inSec.className = 'vt-sec';
    inSec.innerHTML = '<b>输入侧（怎么读音频）</b><div id="vt-in" class="vt-rows"></div>';
    el.appendChild(inSec);

    var outSec = document.createElement('div');
    outSec.className = 'vt-sec';
    outSec.innerHTML = '<b>输出侧（参数范围与权重）</b><div id="vt-out" class="vt-outs"></div>' +
      '<div class="vt-hint">公式：值 = 最小 + (最大−最小) × Σ(权重×特征)/Σ权重。默认 最大−最小 等于权重之和，和旧版加法式等价。</div>';
    el.appendChild(outSec);

    var tools = document.createElement('div');
    tools.className = 'vt-sec';
    tools.innerHTML =
      '<b>工具</b>' +
      '<div class="vt-tools">' +
      '<button type="button" class="small" id="vt-obs-btn">一键标定（播 8s）</button>' +
      '<button type="button" class="small" data-preset="soft">克制</button>' +
      '<button type="button" class="small" data-preset="std">标准</button>' +
      '<button type="button" class="small" data-preset="strong">强烈</button>' +
      '<button type="button" class="small" id="vt-reset">恢复出厂</button>' +
      '</div>' +
      '<div class="vt-hint" id="vt-obs">标定会在你正在播的段落上采样，按 p5~p95 把范围铺满，避免"永远只用到半程"。</div>' +
      '<div class="vt-tools"><button type="button" class="small" id="vt-export">导出参数</button>' +
      '<button type="button" class="small" id="vt-copy">复制</button>' +
      '<button type="button" class="small" id="vt-import">导入</button></div>' +
      '<textarea id="vt-json" class="vt-json" spellcheck="false" placeholder="导出后可复制发我；也可把预设 JSON 粘进来点导入"></textarea>';
    el.appendChild(tools);

    paintInputs(); paintOutputs(); paintMeters();

    $('vt-sense').onclick = function () {
      tune = current();
      Object.assign(tune.in, {peakFloor: 0.04, trigRatio: 0.10, minGap: 0.08, peakDecay: 0.95,
        fluxGain: 2.00, fluxSmooth: 0.60, dynSmooth: 0.50, beatSmooth: 0.90, beatDecay: 1.20});
      tune.vis.gain = 2.0;
      apply(); paintInputs();
      var o = $('vt-obs'); if (o) o.textContent = '灵敏度已拉满：原始读数仍在 0 就说明通道没通，与系数无关';
    };
    $('vt-sense-off').onclick = function () {
      tune = defaults(); apply(); paintInputs(); paintOutputs();
      var o = $('vt-obs'); if (o) o.textContent = '已恢复正常参数';
    };
    $('vt-obs-btn').onclick = startObserve;
    $('vt-reset').onclick = function () { tune = defaults(); apply(); paintInputs(); paintOutputs(); };
    $('vt-export').onclick = exportJson;
    $('vt-copy').onclick = exportJson;
    $('vt-import').onclick = function () {
      var r = importJson($('vt-json').value || '');
      var o = $('vt-obs'); if (o) o.textContent = r.ok ? '已导入并生效' : ('导入失败：' + r.error);
      paintOutputs();
    };
    el.querySelectorAll('[data-preset]').forEach(function (b) {
      b.onclick = function () { applyPreset((PRESETS[b.dataset.preset] || PRESETS.std).k); };
    });
    if (!timer) timer = setInterval(paintMeters, 160);
  }

  root.VfxTune = {
    build: build, exportJson: exportJson, importJson: importJson,
    tapInfo: tapInfo, get tune() { return current(); },
    set tune(t) { tune = t; if (root.CoverFx && CoverFx.setTune) CoverFx.setTune(t); },
    defaults: defaults, startObserve: startObserve, finishObserve: finishObserve,
    applyPreset: applyPreset
  };
})(window);