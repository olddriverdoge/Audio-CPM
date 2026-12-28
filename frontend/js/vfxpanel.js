/* VfxPanel — 播放管理里的 VFX 面板（0.7.8）
 *
 * 为什么放在这里：VFX 是"播放时看的东西"，和频谱/声谱同一层级；
 * 放在设置页要来回跳转，也看不到"当前这一首到底在画什么"。
 *
 * 面板分三页：
 *   fx    — 效果开关 + 参数（动态打光总闸 / 伪法线 / 分层打光 / 阵风 / 暗面 / 元素 / 自发光）
 *   elems — 29 种元素，每个带缩略图、开关、参数、以及"场景适配/排名"（排查为什么没出现）
 *   diag  — 当前 tag/seed/生效层/三层覆盖率，一键复制
 */
(function (root) {
  'use strict';

  var BUILT = false;
  var curTab = 'fx';
  var shimLive = null;
  var liveTimer = 0;
  var openGroups = {};   // 参数分组默认折叠（首屏全是清爽的效果开关），展开状态记忆不丢

  /* 跟随节奏时，把当前真实生效的 5 个参数刷到滑杆旁（只读展示） */
  function tickShimLive() {
    var box = document.querySelector('[data-live="shim"]');
    if (box) {
      var c0 = (root.CoverFx && CoverFx.composition) ? CoverFx.composition() : null;
      var D0 = c0 && c0.auto && c0.auto.drive;
      var vis = c0 && c0.vis;
      box.textContent = D0
        ? ('当前：强度 ' + D0.amt.toFixed(2) + ' · 速度 ' + D0.speed.toFixed(2) +
           ' · 尺寸 ' + D0.size.toFixed(2) + ' · 密度 ' + D0.density.toFixed(2) +
           ' · 闪烁 ' + D0.twinkle.toFixed(2) + (vis ? (' · 冲击 ' + (vis.shock || 0).toFixed(2)) : ''))
        : '当前：未播放';
    }
    if (!shimLive) return;
    var c = (root.CoverFx && CoverFx.composition) ? CoverFx.composition() : null;
    var D = c && c.auto && c.auto.drive;
    if (!D) return;
    Object.keys(shimLive).forEach(function (k) {
      if (shimLive[k] && D[k] !== undefined) shimLive[k].textContent = Number(D[k]).toFixed(2);
    });
  }

  var MOTION_CN = {fall: '下落', rise: '上升', drift: '漂移', wander: '游走', fly: '横飞'};
  var PARAM_CN = {size: '尺寸', count: '数量', alpha: '透明度', life: '寿命'};
  var SHIM_CN = {amt: '强度', speed: '速度', size: '尺寸', density: '密度', twinkle: '闪烁'};

  function $(id) { return document.getElementById(id); }
  function fxOn() { return (root.CoverFx && CoverFx.options().on !== false); }

  /* ---------- 缩略图：全部本地画，不额外请求 ---------- */
  function thumbEl(kind, size) {
    var n = size || 34;
    var c = document.createElement('canvas');
    c.width = n; c.height = n;
    var g = c.getContext('2d');
    // jsdom 或无 canvas 环境：只留一个空 canvas，不抛错（测试/降级都能过）
    if (!g || typeof g.createRadialGradient !== 'function') return c;
    g.fillStyle = '#10141a'; g.fillRect(0, 0, n, n);
    if (kind.indexOf('el:') === 0) {
      var id = kind.slice(3);
      if (root.Scene2D && Scene2D.thumbOf) {
        try { g.drawImage(Scene2D.thumbOf(id, n, null), 0, 0, n, n); } catch (_) {}
      }
      return c;
    }
    if (kind === 'light') {
      // 两层色系灯：说明"是彩色对比，不是白光"
      var r1 = g.createRadialGradient(n * 0.3, n * 0.3, 0, n * 0.3, n * 0.3, n * 0.7);
      r1.addColorStop(0, 'rgba(255,206,140,0.95)');
      r1.addColorStop(1, 'rgba(255,206,140,0)');
      g.fillStyle = r1; g.fillRect(0, 0, n, n);
      var r2 = g.createRadialGradient(n * 0.78, n * 0.76, 0, n * 0.78, n * 0.76, n * 0.6);
      r2.addColorStop(0, 'rgba(90,150,240,0.75)');
      r2.addColorStop(1, 'rgba(90,150,240,0)');
      g.fillStyle = r2; g.fillRect(0, 0, n, n);
      return c;
    }
    if (kind === 'relight') {
      g.strokeStyle = 'rgba(255,255,255,0.85)'; g.lineWidth = 2;
      for (var i = 1; i < 4; i++) {
        g.beginPath(); g.arc(n / 2, n / 2, i * n / 8, -0.9, 0.9); g.stroke();
      }
      return c;
    }
    if (kind === 'bands') {
      var cols = ['#ffd9a0', '#c8e0ff', '#8fa8c8'];
      for (var b = 0; b < 3; b++) {
        var gr = g.createRadialGradient(n * (0.2 + b * 0.3), n * 0.5, 0, n * (0.2 + b * 0.3), n * 0.5, n * 0.38);
        gr.addColorStop(0, cols[b]); gr.addColorStop(1, 'rgba(0,0,0,0)');
        g.globalAlpha = 0.55; g.fillStyle = gr; g.fillRect(0, 0, n, n);
      }
      g.globalAlpha = 1;
      return c;
    }
    if (kind === 'gust') {
      var lg = g.createLinearGradient(0, 0, n, n);
      lg.addColorStop(0, 'rgba(240,245,255,0.55)');
      lg.addColorStop(0.5, 'rgba(240,245,255,0.08)');
      lg.addColorStop(1, 'rgba(240,245,255,0.45)');
      g.fillStyle = lg; g.fillRect(0, 0, n, n);
      g.strokeStyle = 'rgba(255,255,255,0.35)';
      for (var k = 0; k < 4; k++) {
        g.beginPath(); g.moveTo(0, n * (0.2 + k * 0.2));
        g.bezierCurveTo(n * 0.35, n * (0.12 + k * 0.2), n * 0.65, n * (0.3 + k * 0.2), n, n * (0.18 + k * 0.2));
        g.stroke();
      }
      return c;
    }
    if (kind === 'contrast') {
      g.fillStyle = '#1a1f27'; g.fillRect(0, 0, n, n);
      var cg = g.createRadialGradient(n * 0.75, n * 0.75, 0, n * 0.75, n * 0.75, n * 0.9);
      cg.addColorStop(0, 'rgba(0,0,0,0.85)'); cg.addColorStop(1, 'rgba(0,0,0,0)');
      g.fillStyle = cg; g.fillRect(0, 0, n, n);
      return c;
    }
    if (kind === 'elements') {
      ['leaf', 'seed', 'streak'].forEach(function (id, i) {
        if (root.Scene2D && Scene2D.thumbOf) {
          try { g.drawImage(Scene2D.thumbOf(id, n, null), i * n / 3.2, 0, n / 2.6, n / 2.6); } catch (_) {}
        }
      });
      return c;
    }
    if (kind === 'shimmer') {
      for (var s = 0; s < 9; s++) {
        var cx = (s % 3 + 0.5) * n / 3, cy = (Math.floor(s / 3) + 0.5) * n / 3;
        var rr = n * (0.05 + 0.04 * ((s * 7) % 3));
        var rg = g.createRadialGradient(cx, cy, 0, cx, cy, rr * 3);
        rg.addColorStop(0, 'rgba(255,250,235,0.95)');
        rg.addColorStop(1, 'rgba(255,240,210,0)');
        g.fillStyle = rg; g.beginPath(); g.arc(cx, cy, rr * 3, 0, 6.284); g.fill();
      }
      return c;
    }
    return c;
  }

  /* ---------- 行构建 ---------- */
  function row(opt) {
    var d = document.createElement('div');
    d.className = 'vfx-row';
    d.dataset.kind = opt.kind || '';
    var th = thumbEl(opt.thumb || opt.kind, 34);
    th.className = 'vfx-thumb';
    var txt = document.createElement('div');
    txt.className = 'vfx-row-txt';
    txt.innerHTML = '<b>' + opt.label + '</b>' + (opt.desc ? '<span>' + opt.desc + '</span>' : '');
    if (opt.desc) d.title = opt.desc;
    var ctl = null;
    var cb = null;
    if (typeof opt.change === 'function') {
      ctl = document.createElement('label');
      ctl.className = 'vfx-switch';
      cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = opt.on !== false;
      cb.dataset.fx = opt.kind || '';
      cb.onchange = function () { opt.change(cb.checked); };
      var knob = document.createElement('i');
      ctl.appendChild(cb); ctl.appendChild(knob);
    }
    d.appendChild(th); d.appendChild(txt);
    if (ctl) d.appendChild(ctl);
    if (opt.params && opt.params.length) {
      var ps = document.createElement('div');
      ps.className = 'vfx-params';
      opt.params.forEach(function (p) {
        var w = document.createElement('label');
        w.className = 'vfx-param';
        w.innerHTML = '<span>' + p.label + '</span>';
        var inp = document.createElement('input');
        inp.type = 'range';
        inp.min = p.min; inp.max = p.max; inp.step = p.step;
        inp.value = p.value;
        inp.dataset.pkey = p.key;
        var val = document.createElement('em');
        val.textContent = fmt(p.value, p.step);
        inp.oninput = function () {
          val.textContent = fmt(inp.value, p.step);
          p.change && p.change(parseFloat(inp.value));
        };
        w.appendChild(inp); w.appendChild(val);
        ps.appendChild(w);
      });
      d.appendChild(ps);
    }
    return d;
  }

  function fmt(v, step) { return (step >= 1) ? String(Math.round(v)) : Number(v).toFixed(2); }

  /* ---------- 效果页（父子分组，不把开关平铺） ---------- */
  /* 分组：父行 + 折叠的子弹。子项默认收起，点父行右侧箭头展开。
   * 目的：9 个开关平铺会让人看不出"谁管谁"（打光下面才有分层/阵风）。 */
  function group(host, opt) {
    var wrap = document.createElement('div');
    wrap.className = 'vfx-group';
    wrap.dataset.grp = opt.id || '';
    var isOpen = (opt.id && Object.prototype.hasOwnProperty.call(openGroups, opt.id))
      ? !!openGroups[opt.id] : (!opt.id && !!opt.open);
    var head = document.createElement('div');
    head.className = 'vfx-group-head';
    var pr = row({
      kind: opt.kind, thumb: opt.thumb || opt.kind, label: opt.label, desc: opt.desc,
      on: opt.on, change: opt.change
    });
    head.appendChild(pr);
    var caret = document.createElement('button');
    caret.type = 'button';
    caret.className = 'vfx-caret';
    caret.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
    caret.textContent = isOpen ? '▾' : '▸';
    head.appendChild(caret);
    wrap.appendChild(head);
    var body = document.createElement('div');
    body.className = 'vfx-group-body' + (isOpen ? '' : ' hidden');
    (opt.children || []).forEach(function (n) { body.appendChild(n); });
    wrap.appendChild(body);
    var toggle = function () {
      var hid = body.classList.toggle('hidden');
      caret.textContent = hid ? '▸' : '▾';
      caret.setAttribute('aria-expanded', hid ? 'false' : 'true');
      if (opt.id) openGroups[opt.id] = !hid;
    };
    caret.onclick = toggle;
    head.addEventListener('click', function (e) {
      if (e.target.closest('.vfx-switch')) return;   // 点开关不要同时展开
      if (e.target === caret) return;
      toggle();
    });
    host.appendChild(wrap);
    return {wrap: wrap, body: body, caret: caret};
  }

  function subRow(opt) {
    var r = row(opt);
    r.classList.add('vfx-subrow');
    return r;
  }

  function selectRow(label, hintTxt, value, options, onChange) {
    var d = document.createElement('div');
    d.className = 'vfx-row vfx-subrow';
    var txt = document.createElement('div');
    txt.className = 'vfx-row-txt';
    txt.innerHTML = '<b>' + label + '</b>' + (hintTxt ? '<span>' + hintTxt + '</span>' : '');
    var sel = document.createElement('select');
    sel.className = 'vfx-select';
    options.forEach(function (o) {
      var op = document.createElement('option');
      op.value = o[0]; op.textContent = o[1];
      if (String(o[0]) === String(value)) op.selected = true;
      sel.appendChild(op);
    });
    sel.onchange = function () { onChange(sel.value); };
    d.appendChild(txt); d.appendChild(sel);
    return d;
  }

  function paintFx() {
    var host = $('vfx-tab-fx');
    if (!host) return;
    // 正在拖动参数滑杆时不要整表重建 DOM，否则滑块会被销毁导致拖拽中断
    var ae = document.activeElement;
    if (ae && host.contains(ae) && ae.tagName === 'INPUT' && ae.type === 'range') return;
    var scroller = $('pf-vfx-body');
    var prevTop = scroller ? scroller.scrollTop : 0;
    var o = (root.CoverFx && CoverFx.options()) || {};
    var F = o.fx || {};
    var P = o.shim || {};
    var autoOn = F.shimAuto !== false;
    host.innerHTML = '';

    host.appendChild(row({
      kind: 'master', thumb: 'shimmer', label: '封面动效总开关',
      desc: '关掉就是静止封面（省电）',
      on: o.on !== false,
      change: function (v) { root.CoverFx && CoverFx.setOptions({on: v}); syncAll(); }
    }));

    /* ---- 主体自发光（父）：跟随节奏是它的二级；手调参数只在关闭跟随时出现 ---- */
    var shimKids = [];
    shimKids.push(subRow({
      kind: 'shimAuto', label: '跟随节奏',
      desc: '亮多少、闪多快全跟着音乐走；想微调去「调参」页',
      on: autoOn,
      change: function (v) {
        root.CoverFx && CoverFx.setFx({shimAuto: v});
        paintFx();
      }
    }));
    if (autoOn) {
      var live = document.createElement('div');
      live.className = 'vfx-live-mini';
      live.dataset.live = 'shim';
      shimKids.push(live);
      var tipA = document.createElement('div');
      tipA.className = 'vfx-hint';
      tipA.textContent = '全自动：这里没有可调参数，只有当前生效值。想手调就关掉「跟随节奏」。';
      shimKids.push(tipA);
    } else {
      var sp = document.createElement('div');
      sp.className = 'vfx-subparams';
      shimLive = {};
      Object.keys(SHIM_CN).forEach(function (k) {
        var w = document.createElement('label');
        w.className = 'vfx-param';
        w.innerHTML = '<span>' + SHIM_CN[k] + '</span>';
        var inp = document.createElement('input');
        inp.type = 'range';
        var rng = ({amt: [0, 1.6, 0.05], speed: [0.2, 3, 0.05], size: [0.4, 2, 0.05],
                    density: [0.2, 2, 0.05], twinkle: [0.3, 3, 0.05]})[k];
        inp.min = rng[0]; inp.max = rng[1]; inp.step = rng[2];
        inp.value = (P[k] === undefined ? 1 : P[k]);
        inp.dataset.shim = k;
        var val = document.createElement('em');
        val.textContent = Number(inp.value).toFixed(2);
        inp.oninput = function () {
          val.textContent = Number(inp.value).toFixed(2);
          root.CoverFx && CoverFx.setShimParams(JSON.parse('{"' + k + '":' + inp.value + '}'));
        };
        w.appendChild(inp); w.appendChild(val);
        sp.appendChild(w);
      });
      var tipM = document.createElement('div');
      tipM.className = 'vfx-hint';
      tipM.textContent = '手动：强度=整体亮度；速度=漂移快慢；尺寸=光斑大小；密度=光点多少；闪烁=明灭节奏。';
      sp.appendChild(tipM);
      shimKids.push(sp);
    }
    var shimGroup = group(host, {
      id: 'shim', kind: 'shimmer', label: '主体自发光',
      desc: '封面自己的亮部长出的点点星光，越响越活跃，高潮时整片亮一下',
      on: o.shimmer !== false,
      open: true,
      change: function (v) { root.CoverFx && CoverFx.setOptions({shimmer: v}); },
      children: shimKids
    });
    if (autoOn) shimLive = null;

    /* ---- 动态打光（父）：总闸 + 4 个子效果 ---- */
    var lightKids = [
      subRow({kind: 'relight', label: '立体明暗', desc: '让画面有凹凸和光感，不是平的一片',
        on: F.relight !== false, change: function (v) { root.CoverFx && CoverFx.setFx({relight: v}); }}),
      subRow({kind: 'bands', label: '分层打光（近/中/远）', desc: '近景、远景分开打灯，颜色取自画面本身',
        on: F.bands !== false, change: function (v) { root.CoverFx && CoverFx.setFx({bands: v}); }}),
      subRow({kind: 'gust', label: '阵风', desc: '平时清晰，起风时画面短暂发虚',
        on: F.gust !== false, change: function (v) { root.CoverFx && CoverFx.setFx({gust: v}); }}),
      subRow({kind: 'contrast', label: '背景压暗', desc: '背景压暗一些，前后更分明',
        on: F.contrast !== false, change: function (v) { root.CoverFx && CoverFx.setFx({contrast: v}); }})
    ];
    group(host, {
      id: 'light', kind: 'light', label: '动态打光',
      desc: '关掉后下面这些全部停止，画面回到原图',
      on: F.light !== false,
      change: function (v) { root.CoverFx && CoverFx.setFx({light: v}); },
      children: lightKids
    });

    host.appendChild(row({
      kind: 'elements', label: '动态元素',
      desc: '落叶、光斑、飞鸟这些会飘的东西；挑哪种、多大，在「元素」页',
      on: F.elements !== false,
      change: function (v) { root.CoverFx && CoverFx.setFx({elements: v}); }
    }));

    /* ---- 高级：计算上限 / 节奏档（原来在设置页，统一收进来） ---- */
    group(host, {
      id: 'adv', kind: 'adv', thumb: 'contrast', label: '高级',
      desc: '计算上限与动效节奏档；一般不用动',
      on: true, open: false,
      children: [
        selectRow('计算上限', '超过该尺寸的封面先降采样再计算', String(o.maxPx || 720),
          [['480', '480px（最省内存）'], ['720', '720px（默认）'], ['1080', '1080px'], ['1440', '1440px（旗舰）']],
          function (v) { root.CoverFx && CoverFx.setOptions({maxPx: parseInt(v, 10) || 720}); }),
        selectRow('动效节奏', '未启用音频驱动时的兜底节奏', o.tier || 'standard',
          [['calm', '舒缓 · 14s'], ['standard', '标准 · 10s'], ['lively', '轻快 · 6s']],
          function (v) { root.CoverFx && CoverFx.setOptions({tier: v}); })
      ]
    });

    if (autoOn) tickShimLive();
    if (scroller) scroller.scrollTop = prevTop;
  }

  /* ---------- 元素页 ---------- */
  var openEl = null;

  function paintElems() {
    var host = $('vfx-tab-elems');
    if (!host || !root.FxLib) return;
    var comp = (root.CoverFx && CoverFx.composition) ? CoverFx.composition() : null;
    var tag = (comp && comp.tag) ? String(comp.tag).split('/')[0] : '';
    var live = {};
    if (comp && comp.layers) comp.layers.forEach(function (L) {
      var k = L.custom ? ('c:' + L.custom) : L.element;
      live[k] = (live[k] || 0) + 1;
    });
    var rankList = (tag && FxLib.rankFor) ? FxLib.rankFor(tag, {textBoxes: true}) : [];
    var rank = {};
    rankList.forEach(function (r, i) { rank[r.id] = {pos: i + 1, of: rankList.length, score: r.score, why: r.why}; });

    host.innerHTML = '';
    var head = document.createElement('div');
    head.className = 'vfx-hint';
    head.textContent = tag
      ? ('当前场景 ' + tag + '：元素按"场景/色温/能量"语义打分排序，✓ 表示这一帧真的在画。点一项展开参数。')
      : '未取到当前场景；起播后这里会显示排序与命中情况。';
    host.appendChild(head);

    var grid = document.createElement('div');
    grid.className = 'vfx-grid';
    // 0.7.18：自定义元素入口已剔除，只展示内置元素库
    var ids = FxLib.builtinIds();
    ids.forEach(function (id) {
      var custom = id.indexOf('c:') === 0;
      var cid = custom ? id.slice(2) : '';
      var obj = custom ? FxLib.custom.filter(function (x) { return x.id === cid; })[0] : null;
      var label = custom ? (obj ? obj.name : '自定义') : FxLib.labelOf(id);
      var on = custom ? FxLib.customOn(obj) : FxLib.isOn(id);
      var info = custom ? null : FxLib.bindingInfo(id, tag);
      var chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'vfx-chip' + (on ? '' : ' off') + (live[id] ? ' live' : '');
      chip.dataset.el = id; chip.dataset.id = id;
      var th = thumbEl('el:' + (custom ? (obj ? obj.shape : 'dust') : id), 40);
      var nm = document.createElement('span');
      nm.textContent = label + (live[id] ? ' ✓' : '');
      chip.appendChild(th); chip.appendChild(nm);
      if (info) {
        var sub = document.createElement('i');
        sub.textContent = info.inScene ? ('#' + info.rank) : ('#' + info.rank + ' 非本场景');
        chip.appendChild(sub);
      }
      chip.onclick = function () { openEl = (openEl === id) ? null : id; paintElems(); };
      grid.appendChild(chip);
      if (openEl === id) grid.appendChild(elCard(id, obj, info, live[id] || 0));
    });
    host.appendChild(grid);
    var add = document.createElement('div');
    add.className = 'vfx-hint';
    add.textContent = '关闭某个元素后它立刻退出候选池；点要素可按场景排名查看为什么出现/不出现。';
    host.appendChild(add);
  }

  function elCard(id, obj, info, hit) {
    var d = document.createElement('div');
    d.className = 'vfx-elcard';
    var custom = id.indexOf('c:') === 0;
    var ov = FxLib.overrideOf(id) || {};
    var base = custom ? {size: obj.size, count: obj.count, alpha: 0.9, life: 10}
                      : {size: 0.030, count: 16, alpha: 0.86, life: 10};
    var title = document.createElement('b');
    title.textContent = (custom ? obj && obj.name : FxLib.labelOf(id)) +
      ' · ' + (custom ? (obj && MOTION_CN[obj.motion]) || '' : (MOTION_CN[(FxLib.BUILTIN[id] || {}).motion] || ''));
    d.appendChild(title);

    Object.keys(PARAM_CN).forEach(function (k) {
      if (custom && (k === 'size' || k === 'count') && obj == null) return;
      var w = document.createElement('label');
      w.className = 'vfx-param';
      w.innerHTML = '<span>' + PARAM_CN[k] + '</span>';
      var inp = document.createElement('input');
      inp.type = 'range';
      var rng = FxLib.OVER_KEYS[k];
      if (!rng || !rng.length) return;
      inp.min = rng[0]; inp.max = rng[1];
      inp.step = (k === 'count') ? 1 : (k === 'size' ? 0.002 : 0.02);
      inp.dataset.key = k; inp.dataset.id = id;
      inp.value = (ov[k] !== undefined) ? ov[k] : base[k];
      var val = document.createElement('em');
      val.textContent = (k === 'count') ? Math.round(inp.value) : Number(inp.value).toFixed(3);
      inp.oninput = function () {
        val.textContent = (k === 'count') ? Math.round(inp.value) : Number(inp.value).toFixed(3);
        FxLib.setParam(id, k, parseFloat(inp.value));
        if (root.CoverFx) CoverFx.reload();
      };
      w.appendChild(inp); w.appendChild(val);
      d.appendChild(w);
    });

    var why = document.createElement('div');
    why.className = 'vfx-hint';
    if (custom) {
      why.textContent = '自定义元素：适用场景 ' + (obj ? (obj.scenes || []).join('/') : '—') + '；当前' +
        (hit ? '正在画 ' + hit + ' 层' : '没被抽到（可在元素页把其他元素关掉，让兜底补进来）');
    } else {
      var si = info || {};
      why.textContent = '适用场景：' + ((si.tags && si.tags.length) ? si.tags.join('/') : '全部场景') +
        '；色温 ' + (si.tone || '通用') + ' · 能量 ' + Number(si.energy || 0).toFixed(2) +
        '；当前场景排名 #' + (si.rank || '-') + '/' + (si.of || '-') +
        (si.inScene ? '（匹配）' : '（非本场景或未指定场景，需兜底或手动启用才会出现）') +
        '；' + (hit ? '正在画 ' + hit + ' 层' : '这一帧没有');
    }
    d.appendChild(why);

    // 启用/停用：元素库是"管理"的地方，关闭立刻退出候选池
    var tg = document.createElement('button');
    tg.type = 'button';
    tg.className = 'small';
    tg.dataset.toggle = id;
    tg.textContent = FxLib.isOn(id) ? '停用此元素' : '启用此元素';
    tg.onclick = function () {
      FxLib.setOn(id, !FxLib.isOn(id));
      if (root.CoverFx) CoverFx.reload();
      paintElems();
    };
    d.appendChild(tg);

    var reset = document.createElement('button');
    reset.type = 'button';
    reset.className = 'small';
    reset.textContent = '复位参数';
    reset.dataset.reset = id;
    reset.onclick = function () { FxLib.resetParam(id); if (root.CoverFx) CoverFx.reload(); paintElems(); };
    d.appendChild(reset);
    return d;
  }

  /* ---------- 诊断文本（合并进「调参 / 状态」页） ---------- */
  function diagText() {
    var c = (root.CoverFx && CoverFx.composition) ? CoverFx.composition() : null;
    var lines = [];
    if (!c) { lines.push('尚未取到当前场景（未播放或动效关闭）。'); return lines.join('\n'); }
    lines.push('场景：' + (c.tag || '—') + '   seed：' + c.seed + '   渲染器：' + (c.mode || '—'));
    lines.push('效果：动效' + (c.on ? '开' : '关') +
      ' · 打光' + (c.fx && c.fx.light === false ? '关' : '开') +
      ' · 分层' + (c.fx && c.fx.bands === false ? '关' : '开') +
      ' · 阵风' + (c.fx && c.fx.gust === false ? '关' : '开') +
      ' · 元素' + (c.fx && c.fx.elements === false ? '关' : '开') +
      ' · 自发光' + (c.shimmer ? '开' : '关') +
      (c.fx && c.fx.shimAuto === false ? '（手动）' : '（跟随节奏）'));
    if (c.auto) {
      lines.push('段落：即时 ' + (c.auto.E || 0).toFixed(2) +
        '   段落(6s) ' + (c.auto.slow || 0).toFixed(2) +
        '   全曲水位 ' + (c.auto.song || 0).toFixed(2) +
        '   响度差 ' + (c.auto.db || 0).toFixed(1) + 'dB（阈值 ' +
        Number((window.VfxTune && VfxTune.tune && VfxTune.tune.thr) || 20).toFixed(1) + 'dB）');
      lines.push('拍点 ' + (c.auto.beat || 0).toFixed(2) +
        '   变化率 ' + (c.auto.flux || 0).toFixed(2) +
        '   高潮脉冲 ' + (c.auto.surge || 0).toFixed(2) +
        '（本曲已触发 ' + (c.auto.surgeN || 0) + '/2）');
      if (c.auto.bn) {
        lines.push('频段（相对底噪）：低 ' + (c.auto.bn.bass || 0).toFixed(2) +
          '  中 ' + (c.auto.bn.mid || 0).toFixed(2) + '  高 ' + (c.auto.bn.high || 0).toFixed(2));
      }
      if (c.auto.drive) {
        var D = c.auto.drive;
        lines.push('自发光生效值：强度 ' + D.amt.toFixed(2) + '  速度 ' + D.speed.toFixed(2) +
          '  尺寸 ' + D.size.toFixed(2) + '  密度 ' + D.density.toFixed(2) + '  闪烁 ' + D.twinkle.toFixed(2));
      }
    }
    if (c.vis) {
      lines.push('实际绘制：amt ' + c.vis.amt + '  size ' + c.vis.size + '  冲击 ' + c.vis.shock +
        '  拍点 ' + c.vis.beat + '  gate ' + c.vis.gate);
    }
    if (c.tune) {
      lines.push('高级：灵敏度 ' + (c.tune.sens === undefined ? 1 : c.tune.sens) +
        '  触发阈值 ' + (c.tune.thr === undefined ? 0.012 : c.tune.thr));
    }
    if (c.bands && c.bands.cov) {
      lines.push('三层覆盖率：近 ' + (c.bands.cov[0] * 100).toFixed(1) + '% / 中 ' +
        (c.bands.cov[1] * 100).toFixed(1) + '% / 远 ' + (c.bands.cov[2] * 100).toFixed(1) + '%');
    }
    lines.push('生效层（' + (c.layers || []).length + '）：' + (c.layers || []).map(function (L) {
      return (L.custom || L.element) + '×' + Math.round(L.count) + '@' + Number(L.size).toFixed(3);
    }).join('，'));
    if (root.FxLib && c.tag) {
      var r = FxLib.rankFor(String(c.tag).split('/')[0], {}).slice(0, 8);
      lines.push('语义排序前 8：' + r.map(function (x) { return x.id + '(' + x.score.toFixed(2) + ')'; }).join(' '));
    }
    return lines.join('\n');
  }

  function paintDiag() { /* 兼容旧调用：诊断页已并入调参页 */ }

  /* ---------- 收尾：标签切换 / 同步 ---------- */
  function showTab(t) {
    var changed = (curTab !== t);
    curTab = t;
    ['fx', 'elems', 'tune'].forEach(function (k) {
      var el = $('vfx-tab-' + k);
      if (el) el.classList.toggle('hidden', k !== t);
    });
    document.querySelectorAll('[data-vfx-tab]').forEach(function (b) {
      b.classList.toggle('active', b.dataset.vfxTab === t);
    });
    if (t === 'fx') paintFx();
    if (t === 'elems') paintElems();
    if (t === 'tune') {
      var el = $('vfx-tab-tune');
      if (el && root.VfxTune) root.VfxTune.build(el);
    }
    if (changed) { var sc = $('pf-vfx-body'); if (sc) sc.scrollTop = 0; }
  }

  /* 外部参数变化（封面切换、音频驱动、其它入口改开关）只原地同步 checkbox 状态，
     绝不整表重建 DOM：否则拖动滑杆或点击开关后节点被销毁，手感断、拖拽中断、焦点丢失。 */
  function syncFxControls() {
    var host = $('vfx-tab-fx');
    if (!host) return;
    var o = (root.CoverFx && CoverFx.options()) || {};
    var F = o.fx || {};
    var map = {
      master: o.on !== false,
      shim: o.shimmer !== false,
      shimAuto: F.shimAuto !== false,
      light: F.light !== false,
      relight: F.relight !== false,
      bands: F.bands !== false,
      gust: F.gust !== false,
      contrast: F.contrast !== false,
      elements: F.elements !== false
    };
    var nodes = host.querySelectorAll('input[data-fx]');
    for (var i = 0; i < nodes.length; i++) {
      var cb = nodes[i];
      var k = cb.dataset.fx;
      if (Object.prototype.hasOwnProperty.call(map, k) && cb.checked !== map[k]) cb.checked = map[k];
    }
    // 「调参」页未激活时不要重建 VfxTune，拖动其中的滑杆同理不被打断
    if (curTab === 'tune' && root.VfxTune && VfxTune.sync) {
      try { VfxTune.sync(); } catch (_) {}
    }
  }

  function syncAll() {
    var meta = $('pf-vfx-meta');
    var c = (root.CoverFx && CoverFx.composition) ? CoverFx.composition() : null;
    if (meta) {
      meta.textContent = (root.CoverFx && !fxOn()) ? '已关闭'
        : (c && c.tag ? (String(c.tag).split('/')[0] + ' · ' + (c.layers || []).length + ' 层') : '未播放');
    }
    if (curTab === 'fx') syncFxControls();
  }

  function open(on) {
    var sec = $('pf-vfx-sec');
    if (!sec) return;
    var want = (on === undefined) ? sec.classList.contains('hidden') : !!on;
    sec.classList.toggle('hidden', !want);
    var tg = $('pf-vfx-toggle');
    if (tg) {
      tg.setAttribute('aria-expanded', want ? 'true' : 'false');
      tg.title = want ? '收起 VFX 面板' : '展开 VFX 面板';
    }
    if (want) {
      // 声谱/频谱收起让位：开 VFX 时自动收掉，避免两块抢高度
      document.dispatchEvent(new CustomEvent('ac2:sfcollapse'));
      showTab(curTab);
      syncAll();
      if (!liveTimer) liveTimer = setInterval(tickShimLive, 320);
    } else if (liveTimer) {
      clearInterval(liveTimer); liveTimer = 0; shimLive = null;
    }
    try { document.dispatchEvent(new CustomEvent('ac2:vfxpanel', {detail: {opened: want}})); } catch (_) {}
    return want;
  }

  function build() {
    if (BUILT) return;
    BUILT = true;
    document.addEventListener('click', function (e) {
      var t = e.target && e.target.closest ? e.target.closest('[data-vfx-tab]') : null;
      if (t) { showTab(t.dataset.vfxTab); }
    });
    var tg = $('pf-vfx-toggle');
    if (tg) tg.onclick = function () { open(); };
    document.addEventListener('ac2:coverfx', function () { setTimeout(syncAll, 60); });
    document.addEventListener('ac2:fxlib', function () { if (curTab === 'elems') paintElems(); });
    showTab('fx');
    syncAll();
  }

  root.VfxPanel = {build: build, open: open, showTab: showTab, sync: syncAll, diagText: diagText,
                   paintFx: paintFx, paintElems: paintElems, paintDiag: paintDiag,
                   get tab() { return curTab; }};

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', build);
  } else {
    setTimeout(build, 0);
  }
})(typeof window !== 'undefined' ? window : globalThis);