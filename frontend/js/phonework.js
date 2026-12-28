/* ---------------- PhoneWork：手机单主窗、场景模块栏与分组模块坞 ----------------
 * 设计契约：
 * 1) 窄屏（innerWidth <= 820，非原生全局浮窗 float-mode）同屏只显示 1 个主工作窗；
 *    其它模块窗收起但保留 DOM 与内部状态，底部场景模块栏一键切换。
 * 2) 全部 11 个模块完整保留；分组模块坞按场景/任务语义分组展示，并保留场景配置能力。
 * 3) 底部迷你播放条：任何模块下都能看见当前播放、暂停/切歌，点歌不再把用户从当前窗口硬拽走。
 * 4) 窗口严格落在安全视口内（顶部场景栏以下、底部模块栏/播放条以上），canvas pan 归零。
 */
const PhoneWork = (() => {
  const LABELS = {
    browse: '文件浏览', task: '批处理', tree: '目标目录', library: '曲库',
    pref: '个人喜好模型', analysis: '分析任务', play: '播放管理', audio: '音频输出',
    space: '空间管理', meta: '元数据', log: '日志'
  };
  const SHORT = {
    browse: '文件', task: '批处理', tree: '目标', library: '曲库',
    pref: '喜好模型', analysis: '分析任务', play: '播放', audio: '声音',
    space: '空间', meta: '元数据', log: '日志'
  };
  /* 分组顺序覆盖全部 11 个模块，另提供「文件夹喜好分析」直达入口（browse 内嵌视图） */
  const GROUPS = [
    {title: '浏览与曲库', items: ['browse', 'library']},
    {title: '播放与声音', items: ['play', 'audio']},
    {title: '喜好与分析', items: ['pref', 'analysis', {jump: 'prefview', label: '文件夹喜好分析'}]},
    {title: '文件与整理', items: ['task', 'tree', 'meta', 'space']},
    {title: '系统与日志', items: ['log']}
  ];

  let REG = {};
  let opts = {};
  let dock = null;
  let inited = false;
  let wasSingle = null;
  let mainMod = 'browse';
  let sceneId = null;
  let sceneMods = [];
  let extraMods = [];
  let lastSceneAllMods = [];
  let miniTimer = 0;
  let phoneListInitDone = false;

  function isPhoneSingle() {
    if (window.__AC2_FLOAT_MODE) return false;
    try { if (document.body.classList.contains('float-mode')) return false; } catch (_) {}
    return window.innerWidth > 0 && window.innerWidth <= 820;
  }

  function winOf(k) {
    const m = REG[k];
    return m ? document.getElementById(m.win) : null;
  }

  function winVisible(k) {
    const w = winOf(k);
    return !!(w && !w.classList.contains('hidden'));
  }

  function isMainVisible(k) { return winVisible(k == null ? mainMod : k); }

  function closeWinOnly(k) {
    const m = REG[k];
    const w = winOf(k);
    if (!m || !w) return;
    try {
      if (m.fw && typeof m.fw.close === 'function') m.fw.close();
      else if (m.min && document.getElementById(m.min)) document.getElementById(m.min).click();
    } catch (_) {}
    if (!w.classList.contains('hidden')) w.classList.add('hidden');
  }

  function openWinOnly(k) {
    const m = REG[k];
    const w = winOf(k);
    if (!m || !w) return;
    try {
      if (m.fw && typeof m.fw.open === 'function') m.fw.open();
      else if (m.fab && document.getElementById(m.fab)) document.getElementById(m.fab).click();
    } catch (_) {}
    if (w.classList.contains('hidden')) w.classList.remove('hidden');
  }

  function playerBarVisible() {
    const pb = document.getElementById('player-bar');
    if (!pb || pb.classList.contains('hidden')) return false;
    try { return getComputedStyle(pb).display !== 'none'; } catch (_) { return true; }
  }

  /* 屏幕坐标下的安全矩形（与 WinMgr.viewportBounds 保持一致） */
  function safeScreenRect() {
    const vw = window.innerWidth, vh = window.innerHeight;
    const bar = document.getElementById('scene-bar') || document.getElementById('modbar') || document.getElementById('app-hdr');
    let top = bar ? Math.round(bar.getBoundingClientRect().bottom) + 6 : 60;
    let bottom = vh - 6;
    if (playerBarVisible()) {
      const t = Math.round(document.getElementById('player-bar').getBoundingClientRect().top);
      if (t > top + 60) bottom = Math.min(bottom, t - 6);
    }
    if (isPhoneSingle() && dock) {
      layoutDockBottom();
      const dt = Math.round(dock.getBoundingClientRect().top);
      if (dt > top + 60) bottom = Math.min(bottom, dt - 6);
    }
    return {left: 6, top, right: vw - 6, bottom, w: Math.max(160, vw - 12), h: Math.max(120, bottom - top)};
  }

  function layoutDockBottom() {
    if (!dock) return;
    const pb = document.getElementById('player-bar');
    let b = 0;
    if (pb && !pb.classList.contains('hidden') && playerBarVisible()) {
      b = Math.max(0, Math.round(vh() - pb.getBoundingClientRect().top));
    }
    dock.style.bottom = Math.round(b) + 'px';
    const menu = document.getElementById('module-menu');
    if (menu && !menu.classList.contains('hidden') && isPhoneSingle()) {
      menu.style.bottom = Math.round(window.innerHeight - dock.getBoundingClientRect().top + 6) + 'px';
    }
  }
  function vh() { return window.innerHeight; }

  function placeMain() {
    if (!isPhoneSingle()) return;
    const w = winOf(mainMod);
    if (!w || w.classList.contains('hidden')) return;
    w.style.setProperty('--win-scale', '1');
    try {
      const pan = (typeof App !== 'undefined' && App.canvasPan) ? App.canvasPan() : {x: 0, y: 0};
      if (Math.abs(pan.x || 0) > 0.5 || Math.abs(pan.y || 0) > 0.5) {
        if (App.applyCanvasPan) App.applyCanvasPan(0, 0, false);
      }
    } catch (_) {}
    const r = safeScreenRect();
    try {
      const ctl = WinMgr.find(w);
      if (ctl) ctl.place({x: r.left, y: r.top, w: r.w, h: r.h}, true);
    } catch (_) {}
  }

  function syncSceneHome() {
    const home = document.getElementById('scene-home');
    if (!home) return;
    if (isPhoneSingle()) {
      // 手机单主窗：有主窗打开时隐藏背景场景卡片层，避免背景文字从浮窗间隙透出造成杂乱
      const anyOpen = Object.keys(REG).some(k => winVisible(k));
      home.classList.toggle('phone-covered', anyOpen);
    } else {
      home.classList.remove('phone-covered');
    }
  }

  function refreshMenuState() {
    const menu = document.getElementById('module-menu');
    if (!menu) return;
    menu.querySelectorAll('[data-mod]').forEach(b => {
      const k = b.dataset.mod;
      b.classList.toggle('on', isPhoneSingle() ? (k === mainMod && winVisible(k)) : winVisible(k));
    });
  }

  function dockOrder() {
    const out = [];
    const push = k => { if (REG[k] && out.indexOf(k) < 0) out.push(k); };
    (sceneMods.length ? sceneMods : ['browse']).forEach(push);
    extraMods.forEach(push);
    return out;
  }

  function refreshDock() {
    document.body.classList.toggle('phone-single', isPhoneSingle());
    if (!dock) return;
    layoutDockBottom();
    const chips = document.getElementById('pd-chips');
    if (chips) {
      const list = dockOrder();
      const active = mainMod && winVisible(mainMod) ? mainMod : '';
      chips.innerHTML = list.map(k =>
        '<button type="button" class="pd-chip' + (k === active ? ' on' : '') + '" data-phone-mod="' + k + '" title="' +
        escAttr(LABELS[k] || k) + '" aria-label="' + escAttr(LABELS[k] || k) + '">' +
        escHtml(SHORT[k] || LABELS[k] || k) + '</button>').join('');
    }
    const activeChip = chips ? chips.querySelector('.pd-chip.on') : null;
    if (activeChip && chips.scrollWidth > chips.clientWidth) {
      try { chips.scrollLeft = Math.max(0, Math.round(activeChip.offsetLeft - chips.clientWidth / 2 + activeChip.offsetWidth / 2)); } catch (_) {}
    }
    refreshMenuState();
    syncSceneHome();
    syncMiniPlayer();
    if (typeof SceneStore !== 'undefined' && SceneStore.renderTabs) {
      try { SceneStore.renderTabs(); } catch (_) {}
    }
  }

  function escHtml(s) { return (typeof Utils !== 'undefined' && Utils.escapeHtml) ? Utils.escapeHtml(String(s)) : String(s); }
  function escAttr(s) { return escHtml(s).replace(/"/g, '&quot;'); }

  function syncMiniPlayer() {
    if (!dock) return;
    const mini = document.getElementById('pd-mini');
    if (!mini) return;
    const cur = (typeof Player !== 'undefined' && Player.current) ? String(Player.current) : '';
    // 用户选择了底部播放条（纯标题/波形）时，原生底部条已在显示，避免上下两条重复迷你条
    const show = !!cur && !playerBarVisible() && isPhoneSingle();
    mini.style.display = show ? 'flex' : 'none';
    if (show) {
      const title = document.getElementById('pd-mini-title');
      const dot = document.getElementById('pd-mini-dot');
      const tg = document.getElementById('pd-toggle');
      const base = cur.replace(/^local:/, '').split('/').pop().replace(/\.[a-z0-9]+$/i, '');
      let playing = false;
      try { playing = !!(Player.isPlaying && Player.isPlaying()); } catch (_) {}
      if (title) title.textContent = (playing ? '' : '⏸ ') + base;
      if (dot) dot.classList.toggle('playing', playing);
      if (tg) tg.textContent = playing ? '⏸' : '▶';
    }
    layoutDockBottom();
  }

  function closeAll() {
    Object.keys(REG).forEach(k => closeWinOnly(k));
    closeMenu();
    refreshDock();
  }

  function closeMenu() {
    const menu = document.getElementById('module-menu');
    if (menu) menu.classList.add('hidden');
    const fab = document.getElementById('module-fab');
    if (fab) fab.classList.remove('on');
    if (typeof opts.closeMenu === 'function') { try { opts.closeMenu(); } catch (_) {} }
  }

  function openMain(name) {
    if (!REG[name]) return;
    if (!isPhoneSingle()) {
      const m = REG[name];
      const w = winOf(name);
      if (w && w.classList.contains('hidden')) openWinOnly(name);
      if (w) { try { WinMgr.raise(w); } catch (_) {} }
      return;
    }
    mainMod = name;
    if (!phoneListInitDone) {
      phoneListInitDone = true;
      try { if (App.applyPhoneListDefault) App.applyPhoneListDefault(); } catch (_) {}
    }
    try { if (App.setUiScale) App.setUiScale(1, false); } catch (_) {}
    if (sceneMods.indexOf(name) < 0 && extraMods.indexOf(name) < 0) extraMods.push(name);
    // 同屏只显示 1 个主工作窗：先收起其它所有已展开模块（保留 DOM 与内部状态）
    Object.keys(REG).forEach(k => { if (k !== name) closeWinOnly(k); });
    openWinOnly(name);
    placeMain();
    const w = winOf(name);
    if (w) { try { WinMgr.raise(w); } catch (_) {} }
    closeMenu();
    refreshDock();
  }

  function toggleMain(name) {
    if (!REG[name]) return;
    if (!winVisible(name)) { openMain(name); return; }
    // 当前已显示再点一次：收起该主窗回到场景首页（底部模块栏仍在，随时一键回来）
    if (name === mainMod) {
      closeWinOnly(name);
      closeMenu();
      refreshDock();
    } else {
      openMain(name);
    }
  }

  function openScene(mods, id) {
    sceneId = id || null;
    sceneMods = (mods || []).filter(m => REG[m]);
    if (!sceneMods.length) sceneMods = ['browse'];
    extraMods = [];
    lastSceneAllMods = sceneMods.slice();
    openMain(sceneMods[0]);
    sceneMods = (mods || []).filter(m => REG[m]);
    refreshDock();
  }

  function ensureDock() {
    if (dock && document.body.contains(dock)) return dock;
    dock = document.getElementById('phone-module-dock');
    if (!dock) {
      dock = document.createElement('div');
      dock.id = 'phone-module-dock';
      dock.className = 'phone-dock';
      dock.innerHTML =
        '<div class="pd-mini" id="pd-mini" style="display:none">' +
          '<button type="button" class="pd-mini-main" id="pd-mini-open" title="打开播放管理">' +
            '<span class="pd-dot" id="pd-mini-dot"></span><span class="pd-mini-title" id="pd-mini-title">未在播放</span>' +
          '</button>' +
          '<button type="button" class="pd-btn" id="pd-prev" title="上一首" aria-label="上一首">⏮</button>' +
          '<button type="button" class="pd-btn pd-play-btn" id="pd-toggle" title="播放 / 暂停" aria-label="播放或暂停">▶</button>' +
          '<button type="button" class="pd-btn" id="pd-next" title="下一首" aria-label="下一首">⏭</button>' +
        '</div>' +
        '<div class="pd-bar">' +
          '<div class="pd-chips" id="pd-chips"></div>' +
          '<button type="button" class="pd-all-btn" id="pd-all" title="全部功能模块" aria-label="全部功能模块">☰ 模块</button>' +
        '</div>';
      document.body.appendChild(dock);
    }
    const openB = document.getElementById('pd-mini-open');
    if (openB) openB.addEventListener('click', () => openMain('play'));
    const tg = document.getElementById('pd-toggle');
    if (tg) tg.addEventListener('click', e => {
      e.stopPropagation();
      try {
        if (typeof Player !== 'undefined' && Player.current) Player.toggle();
        else if (typeof Utils !== 'undefined') Utils.toast('先在文件浏览或曲库点一首歌播放', 'warn');
      } catch (_) {}
      setTimeout(syncMiniPlayer, 120);
    });
    const pv = document.getElementById('pd-prev');
    if (pv) pv.addEventListener('click', e => { e.stopPropagation(); try { App.playPrev({quiet: true}); } catch (_) {} });
    const nx = document.getElementById('pd-next');
    if (nx) nx.addEventListener('click', e => { e.stopPropagation(); try { App.playNext(false, {quiet: true}); } catch (_) {} });
    const allB = document.getElementById('pd-all');
    if (allB) allB.addEventListener('click', e => {
      e.stopPropagation();
      const menu = document.getElementById('module-menu');
      if (!menu) return;
      if (!menu.classList.contains('hidden')) { closeMenu(); return; }
      renderMenu(menu);
      if (typeof opts.openMenu === 'function') { try { opts.openMenu(); } catch (_) {} }
      menu.classList.remove('hidden');
      const fab = document.getElementById('module-fab');
      if (fab) fab.classList.add('on');
    });
    const chips = document.getElementById('pd-chips');
    if (chips) chips.addEventListener('click', e => {
      const b = e.target.closest ? e.target.closest('[data-phone-mod]') : null;
      if (b) { const k = b.getAttribute('data-phone-mod'); openMain(k); try { if (typeof App !== 'undefined' && App.wakeModule) App.wakeModule(k); } catch (_) {} }
    });
    return dock;
  }

  /* 分组模块坞 HTML：桌面与手机共用分组结构；data-mod 保持 11 个不变 */
  function renderMenu(menu) {
    const el = menu || document.getElementById('module-menu');
    if (!el) return;
    const html = GROUPS.map(g => {
      const items = g.items.map(it => {
        if (typeof it === 'string') {
          if (!REG[it]) return '';
          return '<button type="button" class="module-item" data-mod="' + it + '">' + escHtml(LABELS[it] || it) + '</button>';
        }
        return '<button type="button" class="module-item module-jump-item" data-jump="' + escAttr(it.jump) + '">' + escHtml(it.label) + '</button>';
      }).join('');
      return '<div class="module-group"><div class="module-group-title">' + escHtml(g.title) + '</div><div class="module-group-items">' + items + '</div></div>';
    }).join('');
    if (el.innerHTML !== html) el.innerHTML = html;
    refreshMenuState();
  }

  /* 宽屏/横屏（>820）：把一组模块按非重叠网格落进当前安全视口 */
  function arrangeMulti(mods) {
    try { if (App.setUiScale) App.setUiScale(1, false); } catch (_) {}
    const list = (mods || []).filter(m => REG[m]);
    if (!list.length) return;
    list.forEach(k => { openWinOnly(k); const w = winOf(k); if (w) w.style.setProperty('--win-scale', '1'); });
    try { if (App.applyCanvasPan) App.applyCanvasPan(0, 0, false); } catch (_) {}
    const r = safeScreenRect();
    const gap = 6;
    const W = r.right - r.left, H = r.bottom - r.top;
    const rects = {};
    if (list.length === 1) {
      rects[list[0]] = {x: r.left, y: r.top, w: W, h: H};
    } else if (W > H * 1.15) {
      const primary = list.indexOf('browse') >= 0 ? 'browse' : list[0];
      const rest = list.filter(m => m !== primary);
      const lw = rest.length ? Math.round((W - gap) * (rest.length === 1 ? 0.5 : 0.56)) : W;
      rects[primary] = {x: r.left, y: r.top, w: lw, h: H};
      const rn = rest.length;
      if (rn) {
        rest.forEach((m, i) => {
          // 用累积比例 + 间隙精确切分，保证相邻行严格隔 gap 像素、绝不重叠
          const rowTop = r.top + Math.round((H - gap * (rn - 1)) * i / rn) + gap * i;
          const rowBot = r.top + Math.round((H - gap * (rn - 1)) * (i + 1) / rn) + gap * i;
          rects[m] = {x: r.left + lw + gap, y: rowTop, w: W - lw - gap, h: Math.max(60, rowBot - rowTop)};
        });
      }
    } else {
      const cols = 2, rows = Math.ceil(list.length / cols);
      list.forEach((m, idx) => {
        const c = idx % cols, row = Math.floor(idx / cols);
        const x0 = r.left + Math.round((W - gap * (cols - 1)) * c / cols) + gap * c;
        const x1 = r.left + Math.round((W - gap * (cols - 1)) * (c + 1) / cols) + gap * c;
        const y0 = r.top + Math.round((H - gap * (rows - 1)) * row / rows) + gap * row;
        const y1 = r.top + Math.round((H - gap * (rows - 1)) * (row + 1) / rows) + gap * row;
        rects[m] = {x: x0, y: y0, w: Math.max(80, x1 - x0), h: Math.max(60, y1 - y0)};
      });
    }
    list.forEach(k => {
      const w = winOf(k);
      const ctl = w && WinMgr.find(w);
      if (ctl && rects[k]) ctl.place(rects[k], true);
    });
  }

  function onViewportChange() {
    document.body.classList.toggle('phone-single', isPhoneSingle());
    const nowSingle = isPhoneSingle();
    if (wasSingle !== null && wasSingle !== nowSingle) {
      if (nowSingle) {
        const vis = Object.keys(REG).find(k => winVisible(k));
        if (vis) mainMod = vis;
        openMain(mainMod || 'browse');
      } else {
        // 切到宽屏/横屏多窗：把场景模块完整摆出来并排在安全视口内
        const mods = (lastSceneAllMods.length ? lastSceneAllMods : (sceneMods.length ? sceneMods : [mainMod])).filter(k => REG[k]);
        Object.keys(REG).forEach(k => { if (mods.indexOf(k) < 0) closeWinOnly(k); });
        arrangeMulti(mods);
        refreshDock();
      }
    } else if (nowSingle) {
      if (!winVisible(mainMod)) {
        const vis = Object.keys(REG).find(k => winVisible(k));
        if (vis) mainMod = vis; else return;
      }
      placeMain();
      refreshDock();
    } else {
      syncSceneHome();
    }
    wasSingle = nowSingle;
  }

  function init(registry, options) {
    if (inited) return;
    inited = true;
    REG = registry || {};
    opts = options || {};
    ensureDock();
    renderMenu(document.getElementById('module-menu'));
    document.body.classList.toggle('phone-single', isPhoneSingle());
    wasSingle = isPhoneSingle();

    if (typeof NavHub !== 'undefined') {
      const menuEl = document.getElementById('module-menu');
      if (menuEl) {
        NavHub.register({name: 'module-menu', el: menuEl, priority: 60, title: '模块菜单',
          label: '关闭模块菜单', canBack: () => false, back: closeMenu, exit: closeMenu});
      }
      NavHub.register({name: 'phone-main', el: document.body, priority: 10, title: '当前模块',
        label: '返回文件浏览',
        canBack: () => isPhoneSingle() && mainMod !== 'browse' && mainMod !== 'library' && mainMod !== 'play' && winVisible(mainMod),
        back: () => openMain('browse'), exit: () => openMain('browse')});
    }

    document.addEventListener('pointerdown', e => {
      const menu = document.getElementById('module-menu');
      if (menu && !menu.classList.contains('hidden') && !menu.contains(e.target) &&
          !(e.target.closest && (e.target.closest('#pd-all') || e.target.closest('#module-fab')))) {
        closeMenu();
      }
    }, true);

    const onResize = () => { onViewportChange(); };
    window.addEventListener('resize', onResize);
    window.addEventListener('orientationchange', () => setTimeout(onViewportChange, 120));
    if (window.visualViewport) window.visualViewport.addEventListener('resize', onResize);

    // 轻量同步迷你播放状态（播放中 1s 刷新进度文案，暂停时低频保活）
    if (miniTimer) clearInterval(miniTimer);
    miniTimer = setInterval(() => { if (isPhoneSingle()) syncMiniPlayer(); }, 1000);
    const audio = document.getElementById('audio-el');
    if (audio) {
      audio.addEventListener('play', syncMiniPlayer);
      audio.addEventListener('pause', syncMiniPlayer);
    }

    refreshDock();
    // 初始若已恢复打开了模块，收束到单主窗
    if (isPhoneSingle()) {
      const vis = Object.keys(REG).find(k => winVisible(k));
      if (vis) openMain(vis);
    }
  }

  return {
    LABELS, GROUPS, isPhoneSingle, init, openMain, toggleMain, openScene,
    placeMain, arrangeMulti, refreshDock, renderMenu, closeMenu, syncMiniPlayer,
    isMainVisible, sceneId: () => sceneId, safeScreenRect, closeAll
  };
})();
