/* ---------------- WinTiles：多窗口自适应工作台 + 底部窗口坞 ----------------
 * 设计原则（替代旧单主窗方案，不限制只能开一个窗口）：
 * 1) 打开几个窗口就同时显示几个，按数量自适应排布：
 *    1 个满铺（播放管理在 auto/grid 模式下取方形，封面完整）；
 *    2 个竖屏上下分层、横屏左右分层；
 *    3 个竖屏上中下三层全宽、横屏三列；
 *    4 个竖屏四宫格 2×2（横屏四列防扁条）；更多继续 2 列网格。
 * 2) 用户可切换布局模式：自适应 / 上下分层 / 宫格 / 自由浮窗（保留拖动叠放）。
 * 3) 底部窗口坞芯片与“当前打开的窗口”一一对应：开窗即增、关窗即删（含点窗口 — 按钮、
 *    点芯片 × 按钮、场景切换、返回手势关闭等所有途径）；每个模块有专属配色与短标签。
 * 4) 底部不再放自造的无波形迷你播放条：底部播放条只由播放管理「模式 → 底部」控制，
 *    底坞自动抬到播放条上方，互不遮挡，波形图与拖动进度完整可用。
 */
const WinTiles = (() => {
  const GAP = 6;
  const NARROW_MAX = 820;
  const MODE_KEY = 'ac2_win_tile_mode';

  const WIN_ID = {
    browse: 'fw-browse', task: 'fw-task', tree: 'fw-tree', library: 'fw-library',
    pref: 'fw-pref', space: 'fw-space', analysis: 'pref-analysis', play: 'play-float',
    audio: 'audio-float', meta: 'meta-float', log: 'log-float'
  };
  const LABELS = {
    browse: '文件浏览', task: '批处理', tree: '目标目录', library: '曲库', pref: '个人喜好模型',
    space: '空间管理', analysis: '分析任务', play: '播放管理', audio: '音频输出', meta: '元数据', log: '日志'
  };
  const SHORT = {
    browse: '文件', task: '批处理', tree: '目标', library: '曲库', pref: '喜好',
    space: '空间', analysis: '分析', play: '播放', audio: '音频', meta: '元数据', log: '日志'
  };
  /* 11 个模块各自独立色相，深色底上区分度拉满，避免一排同色文字 */
  const COLOR = {
    browse: '#38bdf8',   // 天青
    task: '#fbbf24',     // 琥珀黄
    tree: '#34d399',     // 翠绿
    library: '#a78bfa',  // 紫
    pref: '#f472b6',     // 粉
    space: '#fb923c',    // 橙
    analysis: '#a3e635', // 青柠
    play: '#60a5fa',     // 蓝
    audio: '#2dd4bf',    // 青绿
    meta: '#fb7185',     // 玫瑰红
    log: '#c4b5fd'       // 淡紫灰（与 library 拉开明度）
  };
  const MODE_TEXT = {auto: '自适应', rows: '分层', grid: '宫格', free: '自由'};
  const MODE_DESC = {
    auto: '自适应（按打开数量自动满铺/分层/宫格）',
    rows: '上下分层（竖屏等高分行、横屏左右分栏）',
    grid: '宫格（两列四宫格网格）',
    free: '自由浮窗（自由拖动、叠放、点选置顶）'
  };

  let registry = {};
  let opts = {closeMenu: null, openMenu: null};
  let dockEl = null, chipsEl = null, modeBtnEl = null;
  let inited = false;
  let layoutTimer = 0, followTimer = 0;
  let lastRenderedSig = '';
  let activeMod = '';
  let focusMod = '';           // 非空表示在“临时铺满某窗口”状态；空串为全部窗口平铺总览
  const focusOpenedAt = {};    // 点芯片拉起新窗口时不被“新开窗回总览”逻辑清掉 focusMod
  const wasHiddenMap = {};     // 只响应 hidden 显隐变化，不响应 has-cover / pf-idle-dim 等内部 class 变化
  const openOrder = [];   // 芯片稳定顺序：按开窗先后入列，关窗移出；点芯片不换位

  function isFloatPage() {
    try {
      if (window.__AC2_FLOAT_MODE || document.body.classList.contains('float-mode')) return true;
      return new URLSearchParams(location.search).get('float') === '1';
    } catch (_) { return false; }
  }

  function isNarrow() {
    const w = window.innerWidth, h = window.innerHeight;
    return w > 0 && (w <= NARROW_MAX || (h <= 520 && w <= 1100));
  }

  function dockOn() {
    return isNarrow() && !isFloatPage() && !document.body.classList.contains('float-handoff');
  }

  function mode() {
    const m = Store.get(MODE_KEY, 'auto');
    return (m === 'auto' || m === 'rows' || m === 'grid' || m === 'free') ? m : 'auto';
  }

  function tiledActive() { return dockOn() && mode() !== 'free'; }

  function satPx() {
    try {
      const v = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--sat'));
      return Number.isFinite(v) && v > 0 ? v : 0;
    } catch (_) { return 0; }
  }

  function cssVarPx(name) {
    try {
      const v = parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name));
      return isFinite(v) && v > 0 ? v : 0;
    } catch (_) { return 0; }
  }

  function elVisible(el) {
    if (!el || el.classList.contains('hidden')) return false;
    try {
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') return false;
      const r = el.getBoundingClientRect();
      return r.width > 10 && r.height > 10;
    } catch (_) { return false; }
  }

  function winVisible(mod) {
    const id = WIN_ID[mod] || (registry[mod] && registry[mod].win);
    return elVisible(id && document.getElementById(id));
  }

  /* 当前真正打开的 11 个功能模块（按本坞稳定开窗顺序） */
  function openMods() {
    const live = Object.keys(WIN_ID).filter(m => winVisible(m));
    // 同步 openOrder：移掉已关的、补上新开的
    for (let i = openOrder.length - 1; i >= 0; i--) {
      if (live.indexOf(openOrder[i]) < 0) openOrder.splice(i, 1);
    }
    live.forEach(m => { if (openOrder.indexOf(m) < 0) openOrder.push(m); });
    return openOrder.slice();
  }

  /* 顶部/底部安全可视区（与 WinMgr.viewportBounds 完全共用同一数据源） */
  function safeArea() {
    const vw = window.innerWidth, vh = window.innerHeight;
    let topBarBottom = 0;
    ['scene-bar', 'app-hdr'].forEach(id => {
      const el = document.getElementById(id);
      if (!el) return;
      try {
        const cs = getComputedStyle(el);
        if (cs.display === 'none') return;
        const r = el.getBoundingClientRect();
        if (r.height > 0 && r.bottom > topBarBottom) topBarBottom = r.bottom;
      } catch (_) {}
    });
    const top = Math.max(Math.round(topBarBottom), Math.round(satPx())) + GAP;
    let bottom = vh - GAP;
    const pb = document.getElementById('player-bar');
    if (elVisible(pb)) {
      const t = Math.round(pb.getBoundingClientRect().top);
      if (t > top + 60) bottom = Math.min(bottom, t - GAP);
    }
    if (dockEl && dockOn()) {
      try {
        if (getComputedStyle(dockEl).display !== 'none') {
          const dt = Math.round(dockEl.getBoundingClientRect().top);
          if (dt > top + 40) bottom = Math.min(bottom, dt - GAP);
        }
      } catch (_) {}
    }
    if (bottom < top + 120) bottom = Math.max(top + 120, Math.min(vh - GAP, bottom));
    const sal = Math.max(0, cssVarPx('--sal')), sar = Math.max(0, cssVarPx('--sar'));
    const left = GAP + sal, right = vw - GAP - sar;
    return {left, top, right, bottom, w: Math.max(120, right - left), h: Math.max(120, bottom - top)};
  }

  function hexToRgb(hex) {
    const s = String(hex || '').replace('#', '');
    const n = parseInt(s.length === 3 ? s.split('').map(c => c + c).join('') : s, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  function rgba(hex, a) { const c = hexToRgb(hex); return 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + a + ')'; }

  /* play 窗口在 auto/grid 宫格内取方形，使封面完整不裁切；VFx 调参面板展开时给足高度 */
  function fitPlaySquare(rect, allowSquare) {
    if (!allowSquare) return rect;
    const win = document.getElementById('play-float');
    if (win && win.classList.contains('pf-vfx-open')) return rect;
    const side = Math.min(rect.w, rect.h);
    if (side < 240) return rect;
    return {
      x: Math.round(rect.x + (rect.w - side) / 2),
      y: Math.round(rect.y + (rect.h - side) / 2),
      w: side, h: side
    };
  }

  function gridCells(mods, s, cols, rows, allowSquare) {
    const out = [];
    const n = mods.length;
    const cw = (s.w - GAP * (cols - 1)) / cols;
    const ch = (s.h - GAP * (rows - 1)) / rows;
    mods.forEach((m, i) => {
      const r = Math.floor(i / cols), c = i % cols;
      let x = Math.round(s.left + c * (cw + GAP));
      let y = Math.round(s.top + r * (ch + GAP));
      let w = Math.round(Math.min(cw, s.right - x));
      let h = Math.round(Math.min(ch, s.bottom - y));
      if (w < 40) { x = s.left; w = s.w; }
      if (h < 40) { y = s.top; h = s.h; }
      let rect = {x, y, w, h};
      if (m === 'play') rect = fitPlaySquare(rect, allowSquare);
      out.push(Object.assign({mod: m}, rect));
    });
    return out;
  }

  function computeLayout(mods, s, m) {
    const n = mods.length;
    if (!n) return [];
    if (m === 'free') return [];
    const portrait = s.h >= s.w * 0.95;
    if (m === 'rows') {
      return portrait ? gridCells(mods, s, 1, n, false) : gridCells(mods, s, n, 1, false);
    }
    if (m === 'grid') {
      if (n === 1) {
        const r = mods[0] === 'play' ? fitPlaySquare({x: s.left, y: s.top, w: s.w, h: s.h}, true)
                                     : {x: s.left, y: s.top, w: s.w, h: s.h};
        return [Object.assign({mod: mods[0]}, r)];
      }
      const rows = Math.ceil(n / 2);
      return gridCells(mods, s, 2, rows, portrait);
    }
    // auto 自适应
    if (n === 1) {
      const base = {x: s.left, y: s.top, w: s.w, h: s.h};
      const r = mods[0] === 'play' ? fitPlaySquare(base, true) : base;
      return [Object.assign({mod: mods[0]}, r)];
    }    if (!portrait) {
      // 横屏：2 个左右分栏，3 个三列，4 个四列；更多 4 列多行
      const cols = Math.min(4, n);
      return gridCells(mods, s, cols, Math.ceil(n / cols), false);
    }
    if (n === 2) return gridCells(mods, s, 1, 2, true);      // 上下分层
    if (n === 3) return gridCells(mods, s, 1, 3, false);     // 上中下三层全宽
    if (n === 4) return gridCells(mods, s, 2, 2, true);      // 四宫格 2×2
    return gridCells(mods, s, 2, Math.ceil(n / 2), false);   // 2 列多行网格
  }

  function applyLayout() {
    if (!inited) return;
    // 底部播放条实际高度同步给底坞抬升偏移，底坞永远贴在播放条上方或屏幕底部
    const pb = document.getElementById('player-bar');
    const pbVisible = elVisible(pb);
    const pbH = pbVisible ? Math.round(pb.getBoundingClientRect().height) : 0;
    document.documentElement.style.setProperty('--wt-pb-h', pbH + 'px');
    document.body.classList.toggle('wt-dock-on', dockOn());
    document.body.classList.remove('phone-single');
    document.body.classList.toggle('wt-has-wins', openMods().length > 0);

    try {

        if (tiledActive()) {
          // 平铺模式下工作画布归零、单窗捏合缩放归 1，确保矩形严丝合缝落在安全区内
          try {
            const pan = (typeof App !== 'undefined' && App.canvasPan) ? App.canvasPan() : window.AUDIOCPM_CANVAS;
            if (pan && (Math.abs(pan.x || 0) > 0.5 || Math.abs(pan.y || 0) > 0.5)) App.setCanvasPan(0, 0, false);
          } catch (_) {}
          // 清掉各浮窗自带 CSS min-width/max-height 对格位的撑破（如 log-float min-width:220、meta-float min-width:230）
          Object.keys(WIN_ID).forEach(m => {
            const el = document.getElementById(WIN_ID[m]);
            if (!el) return;
            el.style.minWidth = '0px'; el.style.minHeight = '0px';
            el.style.maxWidth = 'none'; el.style.maxHeight = 'none';
          });
          const allOpen = openMods();
          // focusMod 只在临时铺满模式下收窄为单窗排布；被聚焦窗口一旦关闭自动回到其余窗口总览
          if (focusMod && allOpen.indexOf(focusMod) < 0) focusMod = '';
          const mods = focusMod ? [focusMod] : allOpen;
          const s = safeArea();
          const cells = computeLayout(mods, s, mode());
          cells.forEach(c => {
            const id = WIN_ID[c.mod];
            const el = id && document.getElementById(id);
            if (!el) return;
            el.style.minWidth = '0px'; el.style.minHeight = '0px';
            el.style.maxWidth = 'none'; el.style.maxHeight = 'none';
            try { el.style.setProperty('--win-scale', '1'); } catch (_) {}
            if (typeof WinMgr !== 'undefined') {
              const ctl = WinMgr.find(el);
              if (ctl && ctl.place) { ctl.place({x: c.x, y: c.y, w: c.w, h: c.h}, true); return; }
            }
            el.style.left = c.x + 'px'; el.style.top = c.y + 'px';
            el.style.width = c.w + 'px'; el.style.height = c.h + 'px';
            el.style.right = 'auto'; el.style.bottom = 'auto';
          });
        } else {
          focusMod = '';
          // 回到自由浮窗 / 桌面多窗时恢复各窗口原本的最小/最大尺寸约束
          Object.keys(WIN_ID).forEach(m => {
            const el = document.getElementById(WIN_ID[m]);
            if (!el) return;
            el.style.minWidth = ''; el.style.minHeight = '';
            el.style.maxWidth = ''; el.style.maxHeight = '';
          });
        }
    
    } catch (_) {
      focusMod = '';
    } finally {
      try { renderDock(); } catch (_) {}
    }
  }

  function scheduleLayout(delay) {
    if (layoutTimer) clearTimeout(layoutTimer);
    layoutTimer = setTimeout(() => { layoutTimer = 0; applyLayout(); }, delay == null ? 40 : delay);
  }

  function syncChipActive() {
    if (!chipsEl) return;
    if (!activeMod || !winVisible(activeMod)) {
      // 默认高亮 z-index 最上层（最近置顶）的打开窗口
      let bestZ = -1, bestM = '';
      openMods().forEach(m => {
        const el = document.getElementById(WIN_ID[m]);
        const z = el ? (parseInt(getComputedStyle(el).zIndex, 10) || 0) : 0;
        if (z >= bestZ) { bestZ = z; bestM = m; }
      });
      activeMod = bestM;
    }
    chipsEl.querySelectorAll('.wt-chip').forEach(ch => {
      ch.classList.toggle('on', ch.getAttribute('data-phone-mod') === activeMod);
    });
  }

  function renderDock() {
    if (!chipsEl) return;
    const mods = openMods();
    const sig = mods.join(',');
    if (sig !== lastRenderedSig) {
      lastRenderedSig = sig;
      chipsEl.innerHTML = mods.map(m => {
        const col = COLOR[m] || '#60a5fa';
        const style = '--mc:' + col + ';border-color:' + rgba(col, .5) + ';background:' + rgba(col, .13);
        return '<div class="wt-chip" role="group" data-phone-mod="' + m + '" style="' + style + '" title="' + LABELS[m] + '">' +
          '<button type="button" class="wt-chip-focus" data-wt-focus="' + m + '" title="切换/置顶：' + LABELS[m] + '">' +
            '<i class="wt-dot" style="background:' + col + '"></i><span>' + (SHORT[m] || LABELS[m]) + '</span>' +
          '</button>' +
          '<button type="button" class="wt-chip-x" data-wt-close="' + m + '" aria-label="关闭' + LABELS[m] + '" title="关闭 ' + LABELS[m] + '">×</button>' +
        '</div>';
      }).join('');
      if (!mods.length) activeMod = '';
    }
    if (modeBtnEl) {
      const m = mode();
      modeBtnEl.textContent = (focusMod && tiledActive()) ? '多窗总览' : (MODE_TEXT[m] || '自适应');
      modeBtnEl.setAttribute('data-wt-cur-mode', m);
      modeBtnEl.title = (focusMod && tiledActive())
        ? '当前为「' + (LABELS[focusMod] || '') + '」单窗铺满，点击回到全部已开窗口的多窗总览'
        : '窗口布局：' + MODE_DESC[m] + '（点击切换）';
    }
    syncChipActive();
    syncMenuModeButtons();
  }

  function focusFromChip(mod) {
    if (!mod) return;
    activeMod = mod;
    if (mode() === 'free' || !tiledActive()) {
      focusMod = '';
      if (typeof App !== 'undefined' && App.openModule) App.openModule(mod);
      if (typeof App !== 'undefined' && App.wakeModule) App.wakeModule(mod);
      applyLayout();
      return;
    }
    const wasOpen = winVisible(mod);
    // 平铺总览下点未铺满窗口的芯片 → 临时铺满它（其余窗口仍保持打开、芯片都在）；
    // 再点一次同一个芯片 → 回到多窗总览。
    if (focusMod === mod && wasOpen) focusMod = '';
    else focusMod = mod;
    if (!wasOpen) {
      focusOpenedAt[mod] = Date.now();
      if (typeof App !== 'undefined' && App.openModule) App.openModule(mod);
    } else {
      if (typeof App !== 'undefined' && App.openModule) App.openModule(mod);
    }
    if (typeof App !== 'undefined' && App.wakeModule) App.wakeModule(mod);
    applyLayout();
  }

  function closeFromChip(mod) {
    if (!mod) return;
    if (activeMod === mod) activeMod = '';
    if (typeof App !== 'undefined' && typeof App.closeModule === 'function') App.closeModule(mod);
    else {
      const r = (registry && registry[mod]) || {};
      if (r.fw && r.fw.close) r.fw.close();
      else {
        const id = WIN_ID[mod];
        const el = id && document.getElementById(id);
        const btn = (r.min && document.getElementById(r.min)) ||
          (el && el.querySelector('.mf-head button[id$="-min"], #mf-min, #lf-min'));
        if (btn) btn.click();
        else if (el) el.classList.add('hidden');
      }
    }
    syncMenuOpenStates();
    applyLayout();
  }

  function cycleMode() {
    if (focusMod && tiledActive()) {
      focusMod = '';
      applyLayout();
      try { Utils.toast('已回到多窗总览（全部已开窗口同屏显示）'); } catch (_) {}
      return;
    }
    const order = ['auto', 'rows', 'grid', 'free'];
    const cur = order.indexOf(mode());
    const next = order[(cur + 1) % order.length];
    setMode(next);
    try { Utils.toast('窗口布局：' + MODE_DESC[next]); } catch (_) {}
  }

  function setMode(m) {
    focusMod = '';
    if (['auto', 'rows', 'grid', 'free'].indexOf(m) < 0) m = 'auto';
    Store.set(MODE_KEY, m);
    if (m === 'free' && typeof WinMgr !== 'undefined') {
      // 切到自由浮窗时把当前屏幕内已打开的窗口收回安全可视区，便于直接拖动
      try { WinMgr.reclampAll(false); } catch (_) {}
    }
    applyLayout();
    if (m !== 'free') setTimeout(applyLayout, 90);
  }

  function syncMenuModeButtons() {
    const m = mode();
    document.querySelectorAll('#module-menu [data-wt-mode]').forEach(b => {
      b.classList.toggle('on', b.getAttribute('data-wt-mode') === m);
    });
  }

  function syncMenuOpenStates() {
    document.querySelectorAll('#module-menu [data-mod]').forEach(b => {
      const mod = b.getAttribute('data-mod');
      const on = mod && winVisible(mod);
      b.classList.toggle('on', !!on);
    });
  }

  function renderMenu(menu) {
    if (!menu) return;
    const layoutBtns = ['auto', 'rows', 'grid', 'free'].map(m =>
      '<button type="button" class="wt-mode-pill' + (m === mode() ? ' on' : '') + '" data-wt-mode="' + m + '">' +
      MODE_TEXT[m] + '</button>').join('');
    const items = Object.keys(WIN_ID).map(k => {
      const col = COLOR[k] || '#60a5fa';
      return '<button type="button" class="module-item wt-menu-item" data-mod="' + k + '">' +
        '<i class="wt-dot" style="background:' + col + '"></i><span>' + LABELS[k] + '</span></button>';
    }).join('');
    menu.innerHTML =
      '<div class="wt-menu-sec">窗口布局（当前同屏多窗）</div>' +
      '<div class="wt-mode-row">' + layoutBtns + '</div>' +
      '<div class="wt-menu-sec">功能模块（点击打开/置顶）</div>' +
      '<div class="wt-menu-grid">' + items + '</div>';
    syncMenuOpenStates();
  }

  function buildDock() {
    dockEl = document.getElementById('phone-module-dock');
    if (!dockEl) {
      dockEl = document.createElement('div');
      dockEl.id = 'phone-module-dock';
      document.body.appendChild(dockEl);
    }
    dockEl.className = 'wt-dock';
    dockEl.innerHTML =
      '<button type="button" class="wt-add" id="wt-add" title="打开功能模块" aria-label="打开功能模块">＋</button>' +
      '<div class="wt-chips" id="pd-chips"></div>' +
      '<button type="button" class="wt-mode-btn" id="wt-mode" title="切换窗口布局方式">自适应</button>';
    chipsEl = document.getElementById('pd-chips');
    modeBtnEl = document.getElementById('wt-mode');
    try { localStorage.removeItem('ac2_phone_last_main'); } catch (_) {}

    dockEl.addEventListener('click', e => {
      const closeBtn = e.target.closest('[data-wt-close]');
      if (closeBtn) { e.preventDefault(); e.stopPropagation(); closeFromChip(closeBtn.getAttribute('data-wt-close')); return; }
      const f = e.target.closest('[data-wt-focus]');
      if (f) { e.preventDefault(); e.stopPropagation(); focusFromChip(f.getAttribute('data-wt-focus')); return; }
      if (e.target.closest('#wt-add')) {
        e.preventDefault(); e.stopPropagation();
        if (typeof opts.openMenu === 'function') opts.openMenu();
        syncMenuOpenStates();
        syncMenuModeButtons();
        return;
      }
      if (e.target.closest('#wt-mode')) { e.preventDefault(); e.stopPropagation(); cycleMode(); }
    });
  }

  function observeWindows() {
    Object.keys(WIN_ID).forEach(m => {
      const id = WIN_ID[m];
      const el = document.getElementById(id);
      if (!el) return;
      wasHiddenMap[m] = el.classList.contains('hidden');
      // 只在窗口 hidden 显隐真正变化时增删芯片并重排；换封面/进出沉浸态等内部 class 变化绝不触发重排
      new MutationObserver(() => {
        const hidden = el.classList.contains('hidden');
        if (hidden === wasHiddenMap[m]) return;
        wasHiddenMap[m] = hidden;
        if (!hidden) {
          activeMod = m;
          // 新打开窗口时回到全部窗口多窗总览（点底部芯片拉起的除外），让用户看到窗口按数量增多
          if (focusMod && Date.now() - (focusOpenedAt[m] || 0) > 500) focusMod = '';
        } else if (activeMod === m) {
          activeMod = '';
        }
        applyLayout();
        syncMenuOpenStates();
      }).observe(el, {attributes: true, attributeFilter: ['class']});
      el.addEventListener('pointerdown', () => {
        if (!winVisible(m)) return;
        activeMod = m;
        syncChipActive();
      }, true);
    });
    const pb = document.getElementById('player-bar');
    if (pb) new MutationObserver(() => scheduleLayout(20)).observe(pb, {attributes: true, attributeFilter: ['class']});
  }

  function onViewportChange() {
    scheduleLayout(60);
    if (followTimer) clearTimeout(followTimer);
    followTimer = setTimeout(() => { followTimer = 0; applyLayout(); }, 280);
  }

  function init(reg, o) {
    registry = reg || {};
    opts = Object.assign(opts, o || {});
    if (inited) { applyLayout(); return; }
    inited = true;
    buildDock();
    observeWindows();
    // 模块菜单内直接选择 4 种布局模式 + 带彩点模块网格
    const menu = document.getElementById('module-menu');
    if (menu) {
      renderMenu(menu);
      menu.addEventListener('click', e => {
        const mb = e.target.closest('[data-wt-mode]');
        if (mb) {
          e.preventDefault(); e.stopPropagation();
          setMode(mb.getAttribute('data-wt-mode'));
          renderMenu(menu);
          if (typeof opts.closeMenu === 'function') opts.closeMenu();
          try { Utils.toast('窗口布局：' + MODE_DESC[mode()]); } catch (_) {}
        }
      }, true);
    }
    window.addEventListener('resize', onViewportChange);
    window.addEventListener('orientationchange', onViewportChange);
    document.addEventListener('ac2:playview', () => { scheduleLayout(30); setTimeout(applyLayout, 220); });
    document.addEventListener('ac2:vfxpanel', () => { scheduleLayout(60); setTimeout(applyLayout, 240); });
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') scheduleLayout(100);
    });
    // 等 App.init 首次打开模块完成后落一次布局
    applyLayout();
    setTimeout(applyLayout, 120);
    setTimeout(applyLayout, 450);
  }

  function refreshMenu() {
    const menu = document.getElementById('module-menu');
    if (menu && !menu.querySelector('.wt-menu-grid')) renderMenu(menu);
    else { syncMenuOpenStates(); syncMenuModeButtons(); }
  }

  return {
    init,
    isNarrow,
    mode,
    setMode,
    tiledActive,
    safeArea,
    layoutAll: applyLayout,
    scheduleLayout,
    openMods,
    renderMenu,
    refreshMenu,
    LABELS,
    COLOR
  };
})();
