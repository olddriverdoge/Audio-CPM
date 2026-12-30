/* ---------------- 曲库：独立模块，先验证索引/搜索/目录引导 ---------------- */
function createLibraryPanel() {
  const tr = s => (typeof I18n !== 'undefined') ? I18n.t(s) : s;
  const fw = createFloatWin({
    winId: 'fw-library', headId: 'fw-library-head', resizeId: 'fw-library-resize',
    minId: 'fw-library-min', storeKey: 'ac3_win_library',
    defW: Math.min(760, Math.max(320, window.innerWidth - 24)),
    defH: Math.min(600, Math.max(360, window.innerHeight - 170)),
    minW: 300, minH: 280
  });
  const win = document.getElementById('fw-library');
  if (!win) return fw;
  const listEl = document.getElementById('lib-list');
  const footEl = document.getElementById('lib-foot');
  const headEl = document.getElementById('lib-head-state');
  const searchEl = document.getElementById('lib-search');
  const clearEl = document.getElementById('lib-search-clear');
  const fieldsEl = document.getElementById('lib-fields');
  const browseEl = document.getElementById('lib-browse');
  const crumbEl = document.getElementById('lib-crumb');
  const metaBannerEl = document.getElementById('lib-meta-banner');
  const metaTextEl = document.getElementById('lib-meta-text');
  const metaConfirmBtn = document.getElementById('lib-meta-confirm');
  const scanBtn = document.getElementById('lib-scan');
  const progressEl = document.getElementById('lib-progress');
  const progressText = document.getElementById('lib-progress-text');
  const cancelBtn = document.getElementById('lib-cancel');
  const setupEl = document.getElementById('lib-setup');
  const setupList = document.getElementById('lib-setup-list');
  const setupHint = document.getElementById('lib-setup-hint');
  const setupSave = document.getElementById('lib-setup-save');
  const pickerEl = document.getElementById('lib-picker');
  const pickerList = document.getElementById('lib-picker-list');
  const pickerPath = document.getElementById('lib-picker-path');
  const pickerChoose = document.getElementById('lib-picker-choose');
  const selToolsEl = document.getElementById('lib-sel-tools');
  const selInfoEl = document.getElementById('lib-sel-info');
  const selAllBtn = document.getElementById('lib-sel-all');
  const selClearBtn = document.getElementById('lib-sel-clear');

  const FIELD_DEFS = [
    ['title', '标题'],
    ['artist', '艺术家'],
    ['album', '专辑'],
    ['genre', '流派'],
    ['year', '年份'],
    ['composer', '作曲家'],
    ['folder', '文件夹'],
  ];
  const FIELD_LABEL = Object.fromEntries(FIELD_DEFS);
  const DEFAULT_FIELDS = ['title', 'artist', 'album', 'folder'];
  /* 聚合浏览维度：标题是"结果"不是"容器"，所以不出现在这里，与后端 GROUP_FIELDS 对齐。 */
  const GROUP_DEFS = [
    ['folder', '文件夹'],
    ['artist', '艺术家'],
    ['album', '专辑'],
    ['genre', '流派'],
    ['year', '年份'],
    ['composer', '作曲家'],
  ];
  const GROUP_LABEL = Object.fromEntries(GROUP_DEFS);

  let state = null;
  let selectedDirs = [];
  let pickPath = '';
  let pickParent = '';
  let searchTimer = 0;
  let pollTimer = 0;
  let autoTimer = 0;
  let searchSeq = 0;
  let lastQuery = null;
  let lastResults = [];
  let setupDirty = false;
  let wasScanning = false;
  let searching = false;
  let pendingMetaPaths = [];
  let metaFetchAt = 0;
  let metaBusy = false;
  /* 聚合浏览状态：dim='' 表示普通搜索结果；dim 有值时 list 展示该维度的分组，
     key 有值时下钻到组内曲目。搜索框一旦有内容就临时盖过聚合层。 */
  let browseDim = '';
  let browseKey = '';
  let browseLabel = '';
  /* 按文件夹浏览：目录层级单独记录（folder 维度不再走扁平分组），
     browseDir 使用接口返回的 local:/... 形式，便于缓存键与后端一致。 */
  let browseDir = '';
  let browseDirParent = '';
  let browseRoots = [];
  /* 曲库多选：与文件管理长期共用的 MoveMgr 联动，选中项为曲目路径 local:/... */
  let selMode = false;
  let sel = new Set();
  let libPress = null;
  let libSuppressClickUntil = 0;
  let fields = Store.get('ac3_library_fields', DEFAULT_FIELDS);
  if (!Array.isArray(fields) || !fields.length) fields = DEFAULT_FIELDS.slice();
  fields = fields.filter(f => FIELD_LABEL[f]);
  if (!fields.length) fields = DEFAULT_FIELDS.slice();

  const stripLocal = p => String(p || '').replace(/^local:/, '');
  const shortName = p => {
    const s = stripLocal(p).replace(/\/+$/, '');
    const parts = s.split('/').filter(Boolean);
    return parts.length ? parts[parts.length - 1] : s || '/';
  };
  const parentOf = p => {
    const s = stripLocal(p).replace(/\/+$/, '');
    const i = s.lastIndexOf('/');
    return i > 0 ? s.slice(0, i) : (i === 0 ? '/' : '');
  };
  const fmtTime = ts => {
    if (!ts) return '尚未扫描';
    const d = new Date(ts * 1000);
    if (!isFinite(d.getTime())) return '尚未扫描';
    const now = new Date();
    const hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    if (d.toDateString() === now.toDateString()) return '今天 ' + hm;
    return (d.getMonth() + 1) + '/' + d.getDate() + ' ' + hm;
  };
  const fmtDuration = s => {
    s = Number(s) || 0;
    if (!s) return '';
    const m = Math.floor(s / 60), sec = Math.floor(s % 60);
    return m + ':' + String(sec).padStart(2, '0');
  };
  const trackNum = s => String(s || '').split('/')[0].trim();

  function saveFields() {
    Store.set('ac3_library_fields', fields.slice());
  }
  function renderFields() {
    fieldsEl.innerHTML = FIELD_DEFS.map(([f, label]) =>
      '<button type="button" class="lib-field' + (fields.indexOf(f) >= 0 ? ' on' : '') +
      '" data-field="' + f + '" aria-pressed="' + (fields.indexOf(f) >= 0 ? 'true' : 'false') + '">' +
      Utils.escapeHtml(tr(label)) + '</button>').join('');
  }

  function renderBrowse() {
    if (!browseEl) return;
    browseEl.innerHTML = GROUP_DEFS.map(([f, label]) => {
      const inSub = f === 'folder' ? !!browseDir : !!browseKey;
      const on = browseDim === f;
      return '<button type="button" class="lib-field lib-browse-chip' +
        (on && !inSub ? ' on' : '') + (on && inSub ? ' on dim' : '') +
        '" data-group="' + f + '" aria-pressed="' + (on ? 'true' : 'false') + '">' +
        Utils.escapeHtml(tr(label)) + '</button>';
    }).join('');
  }

  /* 面包屑：普通维度下钻时回上一层分组；按文件夹浏览时展示可点击的多级目录路径。 */
  function renderCrumb() {
    if (!crumbEl) return;
    const q = String((searchEl && searchEl.value) || '').trim();
    if (browseDim === 'folder' && !q) {
      if (!browseDir) { crumbEl.classList.add('hidden'); crumbEl.innerHTML = ''; return; }
      const curPlain = stripLocal(browseDir).replace(/\/+$/, '') || '/';
      // 找到包含当前目录的曲库根，从根开始生成路径段（根名 + 各级子目录）
      let base = '';
      for (const r of browseRoots) {
        const rp = stripLocal(r).replace(/\/+$/, '');
        if (!rp) continue;
        if (curPlain === rp || curPlain.indexOf(rp + '/') === 0) {
          if (rp.length > base.length) base = rp;
        }
      }
      const segs = [];
      if (base) {
        segs.push({path: base, name: shortName(base)});
        const rest = curPlain.slice(base.length).split('/').filter(Boolean);
        let acc = base;
        rest.forEach(part => { acc += '/' + part; segs.push({path: acc, name: part}); });
      } else {
        const parts = curPlain.split('/').filter(Boolean);
        let acc = '';
        parts.forEach(part => { acc += '/' + part; segs.push({path: acc, name: part}); });
      }
      crumbEl.classList.remove('hidden');
      crumbEl.innerHTML = segs.map((sg, i) => {
        const isCur = i === segs.length - 1;
        return (i ? '<span class="lib-crumb-sep">›</span>' : '') +
          '<button type="button" class="lib-crumb-seg' + (isCur ? ' cur' : '') +
          '" data-crumb-dir="' + Utils.escapeHtml(sg.path) + '" title="' +
          Utils.escapeHtml(sg.path) + '">' + Utils.escapeHtml(sg.name) + '</button>';
      }).join('');
      return;
    }
    const show = browseDim !== 'folder' && !!browseDim && !!browseKey && !q;
    crumbEl.classList.toggle('hidden', !show);
    if (!show) { crumbEl.innerHTML = ''; return; }
    crumbEl.innerHTML =
      '<button type="button" class="lib-crumb-back" data-crumb="back" title="返回分组">‹ ' +
      Utils.escapeHtml(tr(GROUP_LABEL[browseDim] || browseDim)) + '</button>' +
      '<button type="button" class="lib-crumb-path" data-crumb="back" title="返回分组">' +
      Utils.escapeHtml(browseLabel || '（未知）') + '</button>';
  }

  function renderSetup() {
    if (!setupList) return;
    setupList.innerHTML = selectedDirs.length
      ? selectedDirs.map((p, i) =>
          '<div class="lib-setup-dir"><div class="lib-setup-dir-main"><b>' +
          Utils.escapeHtml(shortName(p)) + '</b><small>' + Utils.escapeHtml(p) + '</small></div>' +
          '<button type="button" class="small" data-rm-dir="' + i + '" title="移除目录">✕</button></div>').join('')
      : '<div class="lib-empty">还没有选择目录。点下方“添加目录”，或直接使用当前浏览目录。</div>';
    if (setupHint) {
      const broad = selectedDirs.some(p => stripLocal(p).replace(/\/+$/, '').split('/').filter(Boolean).length <= 2);
      setupHint.textContent = selectedDirs.length
        ? (broad ? '所选的目录层级很靠上，可能会扫描大量文件；建议只选音乐文件夹。'
                 : '只扫描以上目录；子目录会包含，其他位置不会扫描。')
        : '建议只选音乐文件夹，不要选整个存储根目录。';
    }
    if (setupSave) setupSave.disabled = !selectedDirs.length;
  }
  function showSetup(show) {
    if (!setupEl) return;
    setupEl.classList.toggle('hidden', !show);
    if (show) {
      // 打开目录编辑时以服务端已保存目录为草稿，避免把上一次取消的改动带回来。
      if (!setupDirty) selectedDirs = ((state && state.dirs) || []).slice();
      renderSetup();
      setupEl.scrollTop = 0;
    }
  }

  function closeSetup() {
    setupDirty = false;
    selectedDirs = ((state && state.dirs) || []).slice();
    showSetup(false);
  }

  async function refreshPendingMeta(force) {
    if (!metaBannerEl) return null;
    const now = Date.now();
    if (!force && now - metaFetchAt < 15000) return null;
    metaFetchAt = now;
    try {
      const out = await Api.libraryMetadataPending(200);
      const tracks = (out && out.tracks) || [];
      pendingMetaPaths = tracks.map(t => t && t.path).filter(Boolean);
      if (!pendingMetaPaths.length) {
        metaBannerEl.classList.add('hidden');
        return out;
      }
      if (metaTextEl) {
        metaTextEl.textContent = '有 ' + pendingMetaPaths.length +
          ' 首歌曲的标题/歌手来自文件名识别，确认后曲库会记住（仅保存在本机）';
      }
      metaBannerEl.classList.remove('hidden');
      return out;
    } catch (_) { return null; }
  }

  async function confirmPendingMeta() {
    if (metaBusy || !pendingMetaPaths.length) return;
    metaBusy = true;
    if (metaConfirmBtn) metaConfirmBtn.disabled = true;
    try {
      const out = await Api.libraryMetadataConfirm(pendingMetaPaths.slice());
      if (!out || out.ok === false) throw new Error((out && out.error) || '确认失败');
      Utils.toast(out.confirmed ? ('已确认 ' + out.confirmed + ' 首歌曲的元数据') : '已确认', 'ok');
      metaFetchAt = 0;
      await refreshPendingMeta(true);
      try { runSearch(true); } catch (_) {}
    } catch (e) {
      Utils.toast('确认失败：' + (e.message || e), 'err');
    } finally {
      metaBusy = false;
      if (metaConfirmBtn) metaConfirmBtn.disabled = false;
    }
  }

  function paintState() {
    const st = state || {};
    const scanning = !!st.scanning;
    const count = Number(st.count) || 0;
    if (headEl) headEl.textContent = selectedDirs.length ? (count ? count + ' 首' : '尚未扫描') : '未配置目录';
    if (progressEl) progressEl.classList.toggle('hidden', !scanning);
    if (scanBtn) { scanBtn.disabled = scanning; scanBtn.textContent = scanning ? '扫描中' : '扫描'; }
    if (progressText) {
      const p = st.progress || {};
      const total = Number(p.total) || 0, done = Number(p.done) || 0;
      if (scanning) {
        progressText.textContent = total
          ? ('扫描中 ' + done + '/' + total + ' · 新增 ' + (p.added || 0) + ' · 更新 ' + (p.updated || 0) +
             (p.current ? ' · ' + Utils.basename(p.current) : ''))
          : '正在统计文件…';
      } else if (p.lastError && p.lastError !== '扫描已取消') {
        progressText.textContent = '扫描结束：' + p.lastError;
      }
    }
    if (footEl) {
      if (!selectedDirs.length) footEl.textContent = '先选择曲库目录，再手动扫描';
      else if (scanning) footEl.textContent = '增量扫描进行中，播放和文件浏览不受影响';
      else footEl.textContent = '共 ' + count + ' 首 · 上次扫描 ' + fmtTime(st.lastScan) +
        ' · 打开时超过 30 分钟自动增量';
    }
  }

  async function loadState() {
    try {
      state = await Api.libraryState();
      // 目录编辑面板打开且用户已经改过草稿时，不能被 1.8 秒状态轮询把
      // 刚添加的第二个目录冲掉；保存后再以服务端结果为准。
      if (!setupDirty || !setupEl || setupEl.classList.contains('hidden')) {
        selectedDirs = (state.dirs || []).slice();
      }
      paintState();
      refreshPendingMeta(true);
      if (!selectedDirs.length || state.configured === false) {
        showSetup(true);
      } else {
        showSetup(false);
      }
      return state;
    } catch (e) {
      if (footEl) footEl.textContent = '曲库状态读取失败：' + (e.message || e);
      return null;
    }
  }

  async function saveDirs() {
    if (!selectedDirs.length) {
      setupHint.textContent = '至少选择一个目录。';
      return;
    }
    try {
      setupSave.disabled = true;
      const out = await Api.libraryConfig(selectedDirs);
      if (!out.ok) throw new Error(out.error || '保存失败');
      selectedDirs = (out.dirs || selectedDirs).slice();
      state = out.state || state;
      setupDirty = false;
      showSetup(false);
      paintState();
      Utils.toast('曲库目录已保存，开始建立索引');
      await startScan(false);
    } catch (e) {
      setupSave.disabled = false;
      setupHint.textContent = '保存失败：' + (e.message || e);
    }
  }

  async function startScan(force) {
    if (!selectedDirs.length) { showSetup(true); return; }
    try {
      const out = await Api.libraryScan(!!force);
      if (!out.ok) throw new Error(out.error || '无法开始扫描');
      if (out.state) { state = out.state; paintState(); }
      Utils.log('info', '曲库开始增量扫描');
    } catch (e) {
      Utils.toast('扫描失败: ' + (e.message || e), 'err');
    }
  }

  async function refreshState(silent) {
    try {
      const prevScan = !!(state && state.scanning);
      const next = await Api.libraryState();
      state = next;
      if (!setupDirty || !setupEl || setupEl.classList.contains('hidden')) {
        selectedDirs = (next.dirs || []).slice();
        if (setupEl && !setupEl.classList.contains('hidden')) renderSetup();
      }
      paintState();
      if (next.configured === false && setupEl && setupEl.classList.contains('hidden')) showSetup(true);
      if (next.scanning) {
        wasScanning = true;
      } else if (prevScan || wasScanning) {
        wasScanning = false;
        refreshPendingMeta(true);
        if (!silent) runSearch(true);
      }
      return next;
    } catch (_) { return null; }
  }

  function currentQuery() {
    return String((searchEl && searchEl.value) || '').trim();
  }

  /* ---- 视图记忆：重开浮窗回到上次的维度/搜索词/滚动位置 ---- */
  let lastListViewKey = '';

  function viewKey() {
    const q = currentQuery();
    if (q) return 'search:' + q + '|' + fields.join(',');
    if (browseDim === 'folder') return 'dir:' + browseDir;
    if (browseDim && browseKey) return 'group:' + browseDim + ':' + browseKey;
    if (browseDim) return 'groups:' + browseDim;
    return 'search:';
  }
  const listMemoKey = () => 'lib:' + lastListViewKey;
  const normPath = p => String(p || '').replace(/^local:/, '');
  /* 滚动保存策略：只跳过“加载占位中”和“值与 Memo 已存目标相同”的程序性事件，
     不按时间封窗；用户哪怕刚切目录就立刻滑动，也不会丢掉这一次入口位置。 */
  function guardLibScroll() {}
  function snapshotScroll() {
    if (!listEl || !lastListViewKey) return;
    if (listEl.classList.contains('lib-loading')) return;
    if (searching && listEl.querySelector('.lib-empty')) return;
    Memo.saveScroll(listMemoKey(), listEl.scrollTop);
  }
  function persistView() {
    Memo.setView('lib', {dim: browseDim, key: browseKey, label: browseLabel, dir: browseDir, q: currentQuery()});
  }
  function restoreView() {
    const v = Memo.view('lib', {dim: '', key: '', label: '', dir: '', q: ''});
    browseDim = GROUP_LABEL[v.dim] ? v.dim : '';
    if (browseDim === 'folder') {
      // 旧版本记忆里 folder 维度的 key 是扁平分组名，不是目录路径；只恢复有 dir 的层级状态
      browseDir = (v.dir && String(v.dir).startsWith('local:')) ? String(v.dir) : '';
      browseDirParent = '';
      browseKey = '';
      browseLabel = '';
    } else {
      browseDir = '';
      browseDirParent = '';
      browseKey = browseDim ? String(v.key || '') : '';
      browseLabel = browseKey ? String(v.label || v.key || '') : '';
    }
    if (v.q && searchEl) {
      searchEl.value = v.q;
      if (clearEl) clearEl.classList.remove('hidden');
    }
    renderBrowse();
    renderCrumb();
  }
  /* 快照直出：有缓存就立刻画，网络刷新随后静默进行。 */
  function paintCachedView() {
    if (!listEl) return false;
    const rec = Memo.get('libdata:' + viewKey());
    if (!rec) return false;
    lastListViewKey = viewKey();
    if (rec.kind === 'groups') renderGroups(rec.payload);
    else if (rec.kind === 'libdir') { applyFolderPayload(rec.payload); renderFolder(rec.payload); }
    else renderResults(rec.payload, rec.grp || null);
    return true;
  }

  /* ---- 层级导航唯一入口 ----
   * 手势、面包屑、分组行、维度 chips 最终都只调 go(next)：
   * 进/退的"保存旧滚动 → 改状态 → 重绘 → 持久化 → 取数"只有这一份实现，
   * 以后接右滑返回只要绑 go 就行，记忆不会被绕过。 */
  function go(next, opts) {
    const target = next || {};
    snapshotScroll();
    const prevDim = browseDim, prevDir = browseDir, prevKey = browseKey;
    browseDim = GROUP_LABEL[target.dim] ? target.dim : '';
    if (browseDim === 'folder') {
      browseDir = target.dir !== undefined ? String(target.dir || '') : '';
      browseDirParent = '';
      browseKey = '';
      browseLabel = browseDir ? shortName(browseDir) : '';
    } else {
      browseDir = '';
      browseDirParent = '';
      browseKey = browseDim ? String(target.key || '') : '';
      browseLabel = browseKey ? String(target.label || target.key || '') : '';
    }
    // 进入/切换目录或维度时清空上一视图的多选，避免隐藏选中项被误移动
    if (prevDim !== browseDim || prevDir !== browseDir || prevKey !== browseKey) clearSel();
    if (opts && opts.clearSearch && searchEl && searchEl.value) {
      searchEl.value = '';
      if (clearEl) clearEl.classList.add('hidden');
    }
    /* 切到新视图前先把 key 切过去并锁住滚动写入：加载占位/重绘归零的事件
       不会再覆盖旧视图或目标视图已记住的位置。 */
    lastListViewKey = viewKey();
    guardLibScroll();
    renderBrowse();
    renderCrumb();
    persistView();
    return runSearch();
  }
  /* 点同一个维度=退出聚合；点别的维度=切过去。文件夹维度进入的是层级目录根 */
  function goDim(f) {
    if (f === 'folder') {
      if (browseDim === 'folder') {
        if (!browseDir) return go({dim: ''}, {clearSearch: true});
        const curPlain = stripLocal(browseDir).replace(/\/+$/, '');
        const isRoot = browseRoots.some(r => stripLocal(r).replace(/\/+$/, '') === curPlain);
        // 只配置了一个曲库根且已在根目录：再点“文件夹”= 退出文件夹浏览，避免无意义地原地重进
        if (isRoot && browseRoots.length <= 1) return go({dim: ''}, {clearSearch: true});
        return go({dim: 'folder', dir: ''}, {clearSearch: true});
      }
      return go({dim: 'folder', dir: ''}, {clearSearch: true});
    }
    if (browseDim === f && !browseKey) return go({dim: ''});
    return go({dim: f}, {clearSearch: true});
  }
  function goGroup(key, label) { return go({dim: browseDim, key, label}); }
  function goFolder(path) {
    let p = String(path || '');
    if (p && p.indexOf('local:') !== 0 && p.indexOf('dav:') !== 0) p = 'local:' + p;
    return go({dim: 'folder', dir: p}, {clearSearch: true});
  }
  /* 上一级：文件夹层级 → 上级目录/曲库根列表/搜索层；普通维度：组内 → 分组层 → 搜索层 */
  function canBack() { return !!(browseDim && !currentQuery()); }
  function back() {
    if (!canBack()) return Promise.resolve(false);
    if (browseDim === 'folder') {
      if (!browseDir) return go({dim: ''}).then(() => true);
      if (browseDirParent) return goFolder(browseDirParent).then(() => true);
      if (browseRoots.length > 1) return goFolder('').then(() => true);
      return go({dim: ''}).then(() => true);
    }
    if (browseKey) return go({dim: browseDim}).then(() => true);
    return go({dim: ''}).then(() => true);
  }

  /* 统一入口：搜索框有词 → 搜索结果；否则按聚合状态决定显示分组还是组内曲目。 */
  function runSearch() {
    if (!selectedDirs.length) {
      lastResults = [];
      if (listEl && !paintCachedView()) {
        listEl.innerHTML = '<div class="lib-empty">先选择曲库目录，再建立索引。</div>';
      }
      return Promise.resolve();
    }
    const q = currentQuery();
    renderCrumb();
    persistView();
    if (browseDim === 'folder' && !q) return loadFolder(browseDir);
    if (browseDim && !q) {
      return browseKey ? loadGroupTracks(browseKey) : loadGroups();
    }
    return doSearch();
  }

  const sameJson = (a, b) => {
    try { return JSON.stringify(a) === JSON.stringify(b); } catch (_) { return false; }
  };

  async function doSearch() {
    const key = 'libdata:' + viewKey();
    const seq = ++searchSeq;
    const q = currentQuery();
    searching = true;
    const cached = Memo.get(key);
    lastListViewKey = viewKey();
    guardLibScroll();
    if (cached && cached.kind === 'results') {
      renderResults(cached.payload);
    } else if (listEl) {
      listEl.classList.add('lib-loading');
      listEl.innerHTML = '<div class="lib-empty">搜索中…</div>';
    }
    try {
      const r = await Api.librarySearch(q, fields);
      if (seq !== searchSeq) return;
      if (!r.ok) throw new Error(r.error || '搜索失败');
      lastQuery = q;
      lastResults = r.tracks || [];
      Memo.set(key, {kind: 'results', payload: r});
      if (cached && sameJson(cached.payload, r)) return;   // 内容没变：保留滚动，不重绘
      lastListViewKey = viewKey();
      renderResults(r);
    } catch (e) {
      if (seq === searchSeq && listEl && !cached) {
        guardLibScroll();
        listEl.classList.remove('lib-loading');
        listEl.innerHTML = '<div class="lib-empty" style="color:var(--err)">' +
          Utils.escapeHtml('搜索失败：' + (e.message || e)) + '</div>';
      }
    } finally {
      if (seq === searchSeq) searching = false;
    }
  }

  async function loadGroups() {
    const key = 'libdata:' + viewKey();
    const seq = ++searchSeq;
    const q = currentQuery();
    searching = true;
    const cached = Memo.get(key);
    lastListViewKey = viewKey();
    guardLibScroll();
    if (cached && cached.kind === 'groups') {
      renderGroups(cached.payload);
    } else if (listEl) {
      listEl.classList.add('lib-loading');
      listEl.innerHTML = '<div class="lib-empty">正在整理…</div>';
    }
    try {
      const r = await Api.libraryGroups(browseDim, q);
      if (seq !== searchSeq) return;
      if (!r.ok) throw new Error(r.error || '聚合失败');
      Memo.set(key, {kind: 'groups', payload: r});
      if (cached && sameJson(cached.payload, r)) return;
      lastListViewKey = viewKey();
      renderGroups(r);
    } catch (e) {
      if (seq === searchSeq && listEl && !cached) {
        guardLibScroll();
        listEl.classList.remove('lib-loading');
        listEl.innerHTML = '<div class="lib-empty" style="color:var(--err)">' +
          Utils.escapeHtml('聚合失败：' + (e.message || e)) + '</div>';
      }
    } finally {
      if (seq === searchSeq) searching = false;
    }
  }

  async function loadGroupTracks(key) {
    const cacheKey = 'libdata:' + viewKey();
    const seq = ++searchSeq;
    searching = true;
    const cached = Memo.get(cacheKey);
    lastListViewKey = viewKey();
    guardLibScroll();
    if (cached && cached.kind === 'group') {
      renderResults(cached.payload, cached.grp || null);
    } else if (listEl) {
      listEl.classList.add('lib-loading');
      listEl.innerHTML = '<div class="lib-empty">正在加载…</div>';
    }
    try {
      const r = await Api.libraryGroup(browseDim, key);
      if (seq !== searchSeq) return;
      if (!r.ok) throw new Error(r.error || '读取分组失败');
      browseLabel = r.label || key;
      renderCrumb();
      const payload = {tracks: r.tracks || [], total: Number(r.total) || 0, query: ''};
      Memo.set(cacheKey, {kind: 'group', payload: payload, grp: r});
      if (cached && sameJson(cached.payload, payload)) return;
      lastListViewKey = viewKey();
      renderResults(payload, r);
    } catch (e) {
      if (seq === searchSeq && listEl && !cached) {
        guardLibScroll();
        listEl.classList.remove('lib-loading');
        listEl.innerHTML = '<div class="lib-empty" style="color:var(--err)">' +
          Utils.escapeHtml('读取分组失败：' + (e.message || e)) + '</div>';
      }
    } finally {
      if (seq === searchSeq) searching = false;
    }
  }

  /* 列表里曲目行的封面位：单曲也出封面，无封面才退回图标。 */
  function trackIcon(t, on) {
    const p = t.path || '';
    if (t.hasCover) {
      return '<span class="lib-row-ico thumb"><img class="lib-thumb" data-thumb="' +
        Utils.escapeHtml(Api.thumbUrl(p, 48)) + '" alt="" ' +
        'onerror="ThumbMgr.onError(this)"></span>';
    }
    if (on) return '<span class="lib-row-ico">▶</span>';
    if (t.format && /^(flac|wav|aif|aiff)$/i.test(t.format)) {
      return '<span class="lib-row-ico">' + Utils.escapeHtml(String(t.format).slice(0, 1).toUpperCase()) + '</span>';
    }
    return '<span class="lib-row-ico">♪</span>';
  }

  /* 单曲行：搜索结果与文件夹视图共用（含多选勾选框、封面、标签与播放态） */
  function trackRowHtml(t) {
    const p = t.path || '';
    const cur = normPath((typeof Player !== 'undefined' && Player.current) || '');
    const on = normPath(p) === cur;
    const picked = sel.has(p);
    const artist = t.artist || t.albumArtist || '';
    const album = t.album || '';
    const fallback = t.folder || t.dir;
    const meta = [];
    if (artist) meta.push('<span class="lib-row-artist">' + Utils.escapeHtml(artist) + '</span>');
    if (album) meta.push('<span class="lib-row-album">' + Utils.escapeHtml(album) + '</span>');
    if (!meta.length && fallback) meta.push('<span class="lib-row-folder">' + Utils.escapeHtml(fallback) + '</span>');
    if (t.metadataPending) meta.push('<span class="lib-row-pending">待确认 · 来自文件名</span>');
    const side = [];
    if (trackNum(t.track)) side.push('#' + trackNum(t.track));
    // 年份换成码率 + 格式，列表展示对选歌更有用
    const br = Number(t.bitrate) || 0;
    if (br > 0) side.push(Math.round(br / 1000) + ' kbps');
    let fmt = String(t.format || '').trim();
    if (fmt.indexOf(',') >= 0 || /^(mov|mp4|matroska)$/i.test(fmt)) {
      const ext = (String(p).split('.').pop() || '').trim();
      if (ext && ext.length <= 5) fmt = ext;
    }
    if (fmt) side.push(fmt.toUpperCase());
    if (fmtDuration(t.duration)) side.push(fmtDuration(t.duration));
    return '<div class="lib-row' + (on ? ' on' : '') + (picked ? ' sel' : '') +
      '" data-path="' + Utils.escapeHtml(p) + '" title="' + Utils.escapeHtml(p) + '">' +
      '<input type="checkbox" class="lib-chk" tabindex="-1" aria-label="选择"' +
      (picked ? ' checked' : '') + '>' +
      trackIcon(t, on) +
      '<span class="lib-row-main"><span class="lib-row-title">' +
      Utils.escapeHtml(t.title || t.name) + '</span>' +
      (meta.length ? '<span class="lib-row-meta">' + meta.join('') + '</span>' : '') +
      '</span>' +
      '<span class="pref-row-badge" data-pref-badge-path="' + Utils.escapeHtml(p) + '"></span>' +
      '<span class="lib-row-side">' + (side.length ? '<b>' + Utils.escapeHtml(side[0]) + '</b>' +
      Utils.escapeHtml(side.slice(1).join(' · ')) : '') + '</span></div>';
  }

  /* ---- 超长文本低频走马灯（与文件管理同思路，但更慢、起播前有停顿） ----
   * 标题默认保留两行换行，只有超过两行被截断时才转成单行滚动；
   * 艺术家/专辑/目录这些单行省略号字段溢出时才挂 .mq。
   * 只包裹真正需要滚动的节点，避免每次重绘给所有行加一层 DOM。 */
  let libMqTimer = 0;
  function scheduleLibMarquee(keepScroll) {
    if (libMqTimer) clearTimeout(libMqTimer);
    libMqTimer = setTimeout(() => {
      libMqTimer = 0;
      const top = (keepScroll && listEl) ? listEl.scrollTop : 0;
      applyLibMarquee();
      if (keepScroll && listEl) listEl.scrollTop = top;
    }, 260);
  }
  function mqWrap(n) {
    let inner = n.querySelector(':scope > .cell-in');
    if (!inner) {
      inner = document.createElement('span');
      inner.className = 'cell-in';
      while (n.firstChild) inner.appendChild(n.firstChild);
      n.appendChild(inner);
    }
    return inner;
  }
  function mqUnwrap(n) {
    const inner = n.querySelector(':scope > .cell-in');
    if (inner) n.textContent = inner.textContent;
    n.classList.remove('mq');
    n.style.removeProperty('--mq-shift');
    n.style.removeProperty('--mq-dur');
  }
  function mqSet(n, over) {
    n.classList.add('mq');
    n.style.setProperty('--mq-shift', (-(over + 6)) + 'px');
    // 比文件管理更慢（≥14s），16% 首尾停顿 + 1.5s 延迟，降低滚动频率
    n.style.setProperty('--mq-dur', Math.max(14, Math.round(over / 14)) + 's');
  }
  function applyLibMarquee() {
    if (!listEl || listEl.offsetParent === null) return;
    const nodes = listEl.querySelectorAll('.lib-row-title, .lib-row-artist, .lib-row-album, .lib-row-folder');
    if (!nodes.length) return;
    const items = [];
    nodes.forEach(n => {
      mqUnwrap(n);
      items.push({n, title: n.classList.contains('lib-row-title')});
    });
    // 先测量：标题临时解除两行截断，量完整换行高度是否真的超过两行；
    // 元数据保持单行省略号，量 scrollWidth 是否溢出。只在必要时才挂走马灯。
    const plans = items.map(it => {
      if (it.title) {
        const n = it.n;
        const cs = getComputedStyle(n);
        const lh = parseFloat(cs.lineHeight) || (parseFloat(cs.fontSize) || 13) * 1.35;
        const prevDisplay = n.style.display;
        const prevClamp = n.style.getPropertyValue('-webkit-line-clamp');
        n.style.display = 'block';
        n.style.setProperty('-webkit-line-clamp', 'unset');
        const fullH = n.scrollHeight;
        if (prevDisplay) n.style.display = prevDisplay; else n.style.removeProperty('display');
        if (prevClamp) n.style.setProperty('-webkit-line-clamp', prevClamp);
        else n.style.removeProperty('-webkit-line-clamp');
        return {n, title: true, over: fullH > lh * 2 + 4 ? 1 : 0};
      }
      return {n: it.n, title: false, over: it.n.scrollWidth - it.n.clientWidth};
    });
    for (const pl of plans) {
      const n = pl.n;
      if (!pl.over) continue;
      if (pl.title) {
        mqWrap(n);
        n.classList.add('mq');
        const inner = n.querySelector(':scope > .cell-in');
        const over = inner ? inner.offsetWidth - n.clientWidth : 0;
        if (over < 6) { mqUnwrap(n); continue; }
        mqSet(n, over);
      } else {
        if (pl.over < 6) continue;
        const inner = mqWrap(n);
        const over = inner.offsetWidth - n.clientWidth;
        if (over < 6) { mqUnwrap(n); continue; }
        mqSet(n, over);
      }
    }
  }

  function afterListRender() {
    try { syncSelectionUI(); } catch (_) {}
    try { if (typeof Player !== 'undefined' && Player.paintRows) Player.paintRows(); } catch (_) {}
  }

  function renderResults(r, grp) {
    if (!listEl) return;
    lastListViewKey = viewKey();
    guardLibScroll();
    listEl.classList.remove('lib-loading');
    const total = Number(r.total) || 0;
    const tracks = r.tracks || [];
    if (!tracks.length) {
      listEl.innerHTML = '<div class="lib-empty">' +
        (lastQuery ? '没有匹配的音频。<br>可减少搜索字段或换关键词。' :
         (browseKey ? '这个分组里没有曲目。' : '曲库还没有音频。点“扫描”建立索引。')) + '</div>';
    } else {
      listEl.innerHTML = tracks.map(t => trackRowHtml(t)).join('');
      if (typeof ThumbMgr !== 'undefined') ThumbMgr.attach(listEl, 48);
    }
    applyLibMarquee();
    Memo.restoreScroll(listEl, listMemoKey());
    afterListRender();
    if (footEl) {
      const scanned = state ? fmtTime(state.lastScan) : '尚未扫描';
      if (grp) {
        footEl.textContent = (grp.label ? grp.label + ' · ' : '') + total + ' 首' +
          (grp.duration ? ' · ' + fmtTotal(grp.duration) : '') + ' · 上次扫描 ' + scanned;
      } else {
        footEl.textContent = (r.query ? '匹配 ' + total + ' 首' : '共 ' + total + ' 首') +
          ' · 上次扫描 ' + scanned + (total > tracks.length ? ' · 显示前 ' + tracks.length + ' 首' : '');
      }
    }
  }

  /* ---- 按文件夹浏览：调用曲库目录接口，按父子层级逐级进入 ---- */
  function applyFolderPayload(r) {
    if (!r) return;
    browseDir = r.path || '';
    browseDirParent = r.parent || '';
    browseRoots = Array.isArray(r.roots) ? r.roots.slice() : [];
    browseLabel = browseDir ? shortName(browseDir) : '';
  }

  async function loadFolder(path) {
    const targetPath = String(path || '');
    const cacheKey = 'libdata:' + viewKey();
    const seq = ++searchSeq;
    searching = true;
    const cached = Memo.get(cacheKey);
    lastListViewKey = viewKey();
    guardLibScroll();
    if (cached && cached.kind === 'libdir') {
      applyFolderPayload(cached.payload);
      lastListViewKey = viewKey();
      renderCrumb();
      renderFolder(cached.payload);
    } else if (listEl) {
      listEl.classList.add('lib-loading');
      listEl.innerHTML = '<div class="lib-empty">正在读取文件夹…</div>';
    }
    try {
      const r = await Api.libraryBrowse(targetPath);
      if (seq !== searchSeq) return;
      if (!r || !r.ok) {
        // 目录已失效（被移动/删除）：退到记录的上级目录；否则退到曲库根列表
        if (targetPath) {
          const parent = (browseDirParent && browseDirParent !== targetPath) ? browseDirParent : '';
          Utils.toast((r && r.error) || '目录不可用，已返回上级', 'warn');
          return go({dim: 'folder', dir: parent});
        }
        throw new Error((r && r.error) || '读取目录失败');
      }
      // 只有一个曲库根且请求根列表时直接进入该根，省一层无意义点击
      if (!targetPath && r.dirs && r.dirs.length === 1 && !((r.tracks || []).length)) {
        return go({dim: 'folder', dir: r.dirs[0].path});
      }
      Memo.set(cacheKey, {kind: 'libdir', payload: r});
      applyFolderPayload(r);
      renderCrumb();
      renderBrowse();
      if (cached && sameJson(cached.payload, r)) return;
      lastListViewKey = viewKey();
      renderFolder(r);
    } catch (e) {
      if (seq === searchSeq && listEl && !cached) {
        guardLibScroll();
        listEl.classList.remove('lib-loading');
        listEl.innerHTML = '<div class="lib-empty" style="color:var(--err)">' +
          Utils.escapeHtml('读取文件夹失败：' + (e.message || e)) + '</div>';
      }
    } finally {
      if (seq === searchSeq) searching = false;
    }
  }

  function renderFolder(r) {
    if (!listEl) return;
    lastListViewKey = viewKey();
    guardLibScroll();
    listEl.classList.remove('lib-loading');
    const dirs = (r && r.dirs) || [];
    const tracks = (r && r.tracks) || [];
    const roots = (r && r.roots) || [];
    const rows = [];
    const upTarget = (r && r.parent) || '';
    // 根目录没有上级，但存在多个曲库根时给一个回到根列表的入口
    if (upTarget || (browseDir && roots.length > 1)) {
      rows.push('<div class="lib-row lib-folder-row lib-up-row" data-dir-path="' +
        Utils.escapeHtml(upTarget) + '" title="返回上级目录">' +
        '<span class="lib-row-ico">⬆</span>' +
        '<span class="lib-row-main"><span class="lib-row-title">.. 上级目录</span></span>' +
        '<span class="lib-row-side"><b>返回</b></span></div>');
    }
    dirs.forEach(d => {
      const img = '<span class="lib-row-ico thumb"><img class="lib-thumb" data-thumb="' +
        Utils.escapeHtml(Api.folderCoverUrl(d.path)) + '" alt="" onerror="ThumbMgr.onError(this)"></span>';
      rows.push('<div class="lib-row lib-folder-row" data-dir-path="' + Utils.escapeHtml(d.path) +
        '" title="' + Utils.escapeHtml(stripLocal(d.path)) + '">' +
        img +
        '<span class="lib-row-main"><span class="lib-row-title">' + Utils.escapeHtml(d.name) + '</span>' +
        '<span class="lib-row-meta"><span class="lib-row-album">' + (Number(d.count) || 0) + ' 首' +
        (d.root ? ' · 曲库目录' : '') + '</span></span></span>' +
        '<span class="lib-row-side"><b>打开 ›</b></span></div>');
    });
    tracks.forEach(t => rows.push(trackRowHtml(t)));
    if (!rows.length) {
      listEl.innerHTML = '<div class="lib-empty">' +
        (browseDir ? '这个文件夹里没有已索引的音频。' : '曲库目录下还没有已索引的音频。点“扫描”建立索引。') +
        '</div>';
    } else {
      listEl.innerHTML = rows.join('');
      if (typeof ThumbMgr !== 'undefined') ThumbMgr.attach(listEl, 48);
    }
    applyLibMarquee();
    Memo.restoreScroll(listEl, listMemoKey());
    afterListRender();
    if (footEl) {
      const scanned = state ? fmtTime(state.lastScan) : '尚未扫描';
      if (!browseDir) {
        footEl.textContent = '曲库根目录 ' + dirs.length + ' 个 · 上次扫描 ' + scanned;
      } else {
        footEl.textContent = stripLocal(browseDir) + ' · 本目录 ' + tracks.length + ' 首 · ' +
          dirs.length + ' 个子文件夹 · 上次扫描 ' + scanned;
      }
    }
  }

  function fmtTotal(sec) {
    sec = Number(sec) || 0;
    if (!sec) return '';
    const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
    return h ? (h + ' 小时 ' + (m ? m + ' 分' : '')) : (m + ' 分');
  }

  /* 聚合层：一行一个"目录"。封面取该组第一首（后端已优先挑有内嵌封面的那首）。 */
  function renderGroups(r) {
    if (!listEl) return;
    lastListViewKey = viewKey();
    guardLibScroll();
    listEl.classList.remove('lib-loading');
    const groups = r.groups || [];
    const total = Number(r.total) || 0;
    if (!groups.length) {
      listEl.innerHTML = '<div class="lib-empty">' +
        (currentQuery() ? '没有匹配的分组。' : '曲库还没有音频。点“扫描”建立索引。') + '</div>';
    } else {
      listEl.innerHTML = groups.map(g => {
        const cover = String(g.coverPath || '');
        const thumb = cover
          ? '<span class="lib-row-ico thumb"><img class="lib-thumb" data-thumb="' +
            Utils.escapeHtml(Api.thumbUrl(cover, 48)) + '" alt="" onerror="ThumbMgr.onError(this)"></span>'
          : '<span class="lib-row-ico">▤</span>';
        const meta = '<span class="lib-row-meta"><span class="lib-row-album">' +
          g.count + ' 首' + (g.duration ? ' · ' + fmtTotal(g.duration) : '') + '</span></span>';
        return '<div class="lib-row lib-group-row" data-group-key="' + Utils.escapeHtml(g.key) +
          '" data-group-label="' + Utils.escapeHtml(g.label) + '" title="' +
          Utils.escapeHtml(g.label) + '">' +
          thumb +
          '<span class="lib-row-main"><span class="lib-row-title">' +
          Utils.escapeHtml(g.label) + '</span>' + meta + '</span>' +
          '<span class="lib-row-side"><b>打开 ›</b></span></div>';
      }).join('');
      if (typeof ThumbMgr !== 'undefined') ThumbMgr.attach(listEl, 48);
    }
    applyLibMarquee();
    Memo.restoreScroll(listEl, listMemoKey());
    afterListRender();
    if (footEl) {
      const scanned = state ? fmtTime(state.lastScan) : '尚未扫描';
      footEl.textContent = (currentQuery() ? '匹配 ' : '按' + tr(GROUP_LABEL[browseDim] || browseDim) +
        '聚合 ') + total + ' 组 · 共 ' + (state ? (Number(state.count) || 0) : 0) + ' 首 · 上次扫描 ' + scanned;
    }
  }

  async function beginPicker(start) {
    if (!pickerEl) return;
    const cur = (typeof App !== 'undefined' && App.path) ? App.path : '';
    const preferred = cur && cur.indexOf('dav:') !== 0 ? cur : (selectedDirs[0] || '');
    pickerEl.classList.remove('hidden');
    await pickerGo(start || stripLocal(preferred));
  }

  async function pickerGo(path) {
    if (!pickerEl) return;
    if (String(path).indexOf('dav:') === 0) {
      Utils.toast('曲库暂只支持本地目录', 'warn');
      return;
    }
    pickerList.innerHTML = '<div class="lib-empty">加载中…</div>';
    try {
      const d = await Api.browse(path || '');
      pickPath = d.path || path || '';
      pickParent = d.parent || parentOf(pickPath);
      if (pickerPath) pickerPath.textContent = stripLocal(pickPath);
      const dirs = d.dirs || [];
      pickerList.innerHTML = dirs.length
        ? dirs.map(x => '<div class="lib-picker-row dir" data-dir="' + Utils.escapeHtml(x.path) + '">' +
            '📁 ' + Utils.escapeHtml(x.name) + '</div>').join('')
        : '<div class="lib-empty">当前目录下没有子目录。可直接点右下角“选择当前目录”。</div>';
      pickerList.scrollTop = 0;
    } catch (e) {
      pickerList.innerHTML = '<div class="lib-empty" style="color:var(--err)">' +
        Utils.escapeHtml('读取目录失败：' + (e.message || e)) + '</div>';
    }
  }

  function closePicker() { if (pickerEl) pickerEl.classList.add('hidden'); }

  /* ---- 模型选曲勾选态：跨视图/文件夹累计勾选，回到训练面板一键导入 ---- */
  let pickMode = false;
  let pickTitle = '';
  function updatePickBar() {
    const bar = document.getElementById('lib-pick-bar');
    const info = document.getElementById('lib-pick-info');
    if (bar) bar.classList.toggle('hidden', !pickMode);
    if (info) info.textContent = '正在为「' + pickTitle + '」选曲 · 已勾选 ' + sel.size + ' 首';
  }
  function enterPick(paths, title) {
    pickMode = true;
    pickTitle = title || '模型';
    sel = new Set((paths || []).filter(Boolean));
    selMode = true; // 进入待勾选状态：行内显示勾选框
    syncSelectionUI();
  }
  function exitPick() {
    pickMode = false;
    pickTitle = '';
    clearSel();
  }
  function pickActive() { return pickMode; }

  /* ---- 曲库多选：长按进入；选中变化同步给 MoveMgr；0 选中自动退出多选 ---- */
  function syncSelectionUI() {
    if (listEl) {
      listEl.classList.toggle('sel-mode', selMode);
      listEl.querySelectorAll('.lib-row[data-path]').forEach(row => {
        const on = sel.has(row.dataset.path);
        row.classList.toggle('sel', on);
        const chk = row.querySelector('.lib-chk');
        if (chk) chk.checked = on;
      });
    }
    if (selToolsEl) selToolsEl.classList.toggle('hidden', !selMode);
    if (selInfoEl) selInfoEl.textContent = '已选 ' + sel.size + ' 首';
    updatePickBar();
    if (typeof MoveMgr !== 'undefined') { try { MoveMgr.update(); } catch (_) {} }
  }
  function clearSel() {
    sel.clear();
    selMode = !!pickMode; // 模型选曲态下保持待勾选状态
    syncSelectionUI();
  }
  function toggleSel(path) {
    if (!path) return;
    if (sel.has(path)) sel.delete(path); else sel.add(path);
    if (!sel.size) { clearSel(); return; }
    selMode = true;
    syncSelectionUI();
  }
  function enterSelWith(path) {
    if (!path) return;
    selMode = true;
    sel.add(path);
    syncSelectionUI();
    try { if (navigator.vibrate) navigator.vibrate(25); } catch (_) {}
  }
  function libContextPaths() {
    try {
      return Array.prototype.map.call(listEl.querySelectorAll('.lib-row[data-path]'),
        r => r.dataset.path || '').filter(Boolean);
    } catch (_) { return []; }
  }
  function playFromLib(path, ratio) {
    // 直接把当前曲库可见列表作为上下文队列传给原生/网页播放器：
    // 即使文件夹搜索过滤后只剩几首，也按用户眼前这个列表连播，不依赖异步 App.browse。
    const ctx = libContextPaths();
    PlayMgr.play(path, Number(ratio) || 0, {quiet: true, contextPaths: ctx}).catch(() => {});
  }

  function addDir(raw) {
    let p = stripLocal(raw).replace(/\/+$/, '');
    if (!p) return;
    if (p === '/' || p === '/sdcard' || p === '/storage/emulated/0') {
      Utils.toast('不建议索引整个存储根目录，请选择具体音乐文件夹', 'warn');
    }
    const exists = selectedDirs.some(d => stripLocal(d).replace(/\/+$/, '') === p);
    if (exists) { Utils.toast('该目录已经在曲库中'); return; }
    selectedDirs.push(p);
    setupDirty = true;
    renderSetup();
  }

  if (fieldsEl) {
    fieldsEl.addEventListener('click', e => {
      const b = e.target.closest('[data-field]');
      if (!b) return;
      const f = b.dataset.field;
      if (fields.indexOf(f) >= 0) {
        if (fields.length === 1) { Utils.toast('至少保留一个搜索字段', 'warn'); return; }
        fields = fields.filter(x => x !== f);
      } else {
        fields.push(f);
      }
      saveFields();
      renderFields();
      runSearch();
    });
  }

  if (searchEl) {
    searchEl.addEventListener('input', () => {
      if (clearEl) clearEl.classList.toggle('hidden', !searchEl.value);
      clearTimeout(searchTimer);
      snapshotScroll();
      searchTimer = setTimeout(() => { renderCrumb(); runSearch(); }, 260);
    });
    searchEl.addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); clearTimeout(searchTimer); runSearch(); }
    });
  }
  if (clearEl) clearEl.addEventListener('click', () => {
    searchEl.value = '';
    clearEl.classList.add('hidden');
    runSearch(true);
  });

  /* 切维度：再点一次同一个维度退出聚合，回到搜索结果。 */
  if (browseEl) {
    browseEl.addEventListener('click', e => {
      const b = e.target.closest('[data-group]');
      if (!b) return;
      goDim(b.dataset.group);
    });
  }
  if (crumbEl) {
    crumbEl.addEventListener('click', e => {
      // 文件夹视图：点任意一级路径段跳到该目录
      const seg = e.target.closest('[data-crumb-dir]');
      if (seg) {
        if (seg.classList.contains('cur')) return;
        goFolder(seg.dataset.crumbDir || '');
        return;
      }
      // 普通维度：整条面包屑都是返回热区：箭头和组名点了都回上一层
      if (!e.target.closest('[data-crumb="back"]') && !e.target.closest('.lib-crumb')) return;
      back();
    });
  }

  if (listEl) {
    /* 长按 500ms 进入多选：移动超过 10px 视为滚动/滑动取消；触发后抑制随后的 click */
    listEl.addEventListener('pointerdown', e => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      const row = e.target.closest('.lib-row[data-path]');
      if (!row) return;
      if (libPress) { clearTimeout(libPress.timer); libPress = null; }
      libPress = {id: e.pointerId, x: e.clientX, y: e.clientY, path: row.dataset.path, timer: 0, fired: false};
      libPress.timer = setTimeout(() => {
        if (!libPress || libPress.id !== e.pointerId) return;
        libPress.fired = true;
        enterSelWith(libPress.path);
      }, 500);
    }, {passive: true});
    listEl.addEventListener('pointermove', e => {
      if (!libPress || libPress.id !== e.pointerId || libPress.fired) return;
      if (Math.abs(e.clientX - libPress.x) > 10 || Math.abs(e.clientY - libPress.y) > 10) {
        clearTimeout(libPress.timer);
        libPress = null;
      }
    }, {passive: true});
    const cancelLibPress = e => {
      if (!libPress || (e && libPress.id !== e.pointerId)) return;
      clearTimeout(libPress.timer);
      if (libPress.fired) libSuppressClickUntil = Date.now() + 500;
      libPress = null;
    };
    listEl.addEventListener('pointerup', cancelLibPress);
    listEl.addEventListener('pointercancel', cancelLibPress);
    listEl.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') cancelLibPress(e); });
    // 防止移动端长按弹出系统文本选择/上下文菜单打断多选
    listEl.addEventListener('contextmenu', e => {
      if (e.target.closest('.lib-row[data-path]')) e.preventDefault();
    });

    listEl.addEventListener('click', e => {
      if (Date.now() < libSuppressClickUntil) { e.preventDefault(); e.stopPropagation(); return; }
      const folderRow = e.target.closest('.lib-folder-row[data-dir-path]');
      if (folderRow) {
        if (selMode && !pickMode) return; // 多选态不进入/返回目录，避免隐藏的选中项被误操作；模型选曲态允许跨目录
        goFolder(folderRow.dataset.dirPath || '');
        return;
      }
      const grp = e.target.closest('.lib-group-row');
      if (grp && grp.dataset.groupKey !== undefined) {
        if (selMode && !pickMode) return;
        goGroup(grp.dataset.groupKey, grp.dataset.groupLabel || grp.dataset.groupKey);
        return;
      }
      const row = e.target.closest('.lib-row[data-path]');
      if (!row || !row.dataset.path) {
        if (selMode && !pickMode) clearSel();
        return;
      }
      const path = row.dataset.path;
      if (selMode) { toggleSel(path); return; }
      // 点击封面：正在播放则从头播放，其它曲目从 0 起播
      if (e.target.closest('.lib-row-ico')) {
        if (Player.samePath ? Player.samePath(path, Player.current) : normPath(path) === normPath(Player.current)) {
          if (typeof Player !== 'undefined' && Player.replay) Player.replay();
        } else {
          playFromLib(path, 0);
        }
        return;
      }
      // 其余区域：与文件管理一致，按横向点击位置一键 seek（正在播放也支持）
      const box = row.querySelector('.row-wave') || row;
      const rect = box.getBoundingClientRect();
      const ratio = rect && rect.width > 0
        ? Math.max(0, Math.min(0.999, (e.clientX - rect.left) / rect.width)) : 0;
      if (Player.samePath ? Player.samePath(path, Player.current) : normPath(path) === normPath(Player.current)) {
        if (typeof Player !== 'undefined' && Player.seekRatio) Player.seekRatio(ratio);
        return;
      }
      playFromLib(path, ratio);
    });
  }
  if (selAllBtn) selAllBtn.addEventListener('click', e => {
    e.preventDefault(); e.stopPropagation();
    if (!listEl) return;
    const paths = Array.from(listEl.querySelectorAll('.lib-row[data-path]'))
      .map(r => r.dataset.path).filter(Boolean);
    paths.forEach(p => sel.add(p));
    if (sel.size) selMode = true;
    syncSelectionUI();
  });
  if (selClearBtn) selClearBtn.addEventListener('click', e => {
    e.preventDefault(); e.stopPropagation();
    clearSel();
  });
  const pickDoneBtn = document.getElementById('lib-pick-done');
  if (pickDoneBtn) pickDoneBtn.addEventListener('click', e => {
    e.preventDefault(); e.stopPropagation();
    // 回到模型训练面板：编辑器里的「一键导入曲库已选歌曲」负责导入
    if (typeof App !== 'undefined') { try { App.openModule('pref'); } catch (_) {} }
    if (typeof WinTiles !== 'undefined' && WinTiles.revealFromUserAction) {
      try { WinTiles.revealFromUserAction('pref'); } catch (_) {}
    }
  });

  if (scanBtn) scanBtn.addEventListener('click', () => startScan(false));
  const libPrefBtn = document.getElementById('lib-pref-btn');
  if (libPrefBtn) libPrefBtn.addEventListener('click', () => {
    if (typeof PrefUI === 'undefined') return;
    // 单曲库根目录直接展示曲目时 browseDir 可能为空，但当前范围明确就是该根目录。
    const targetDir = browseDir || (selectedDirs.length === 1 ? selectedDirs[0] : '');
    if (!targetDir) { Utils.toast('先进入一个曲库文件夹，再分析喜好', 'warn'); return; }
    PrefUI.openFolderAnalysis(targetDir, 'library');
  });
  const libSelPref = document.getElementById('lib-sel-pref');
  if (libSelPref) libSelPref.addEventListener('click', e => {
    e.preventDefault(); e.stopPropagation();
    if (typeof PrefUI === 'undefined') return;
    PrefUI.openBatch(Array.from(sel));
  });
  if (cancelBtn) cancelBtn.addEventListener('click', async () => {
    try { await Api.libraryCancel(); } catch (e) { Utils.toast('取消失败: ' + (e.message || e), 'warn'); }
    refreshState();
  });

  document.getElementById('lib-dirs-btn').addEventListener('click', () => { setupDirty = false; showSetup(true); });
  document.getElementById('lib-setup-close').addEventListener('click', closeSetup);
  document.getElementById('lib-setup-cancel').addEventListener('click', closeSetup);
  document.getElementById('lib-setup-save').addEventListener('click', saveDirs);
  document.getElementById('lib-use-current').addEventListener('click', () => {
    const p = (typeof App !== 'undefined' && App.path) ? App.path : '';
    if (!p || p.indexOf('dav:') === 0) { Utils.toast('当前目录不是本地目录', 'warn'); return; }
    addDir(p);
  });
  document.getElementById('lib-add-dir').addEventListener('click', () => beginPicker(
    (selectedDirs[0] || (typeof App !== 'undefined' && App.path) || '')));
  if (setupList) setupList.addEventListener('click', e => {
    const b = e.target.closest('[data-rm-dir]');
    if (!b) return;
    selectedDirs.splice(Number(b.dataset.rmDir), 1);
    setupDirty = true;
    renderSetup();
  });
  if (pickerEl) pickerEl.addEventListener('click', e => {
    if (e.target === pickerEl) { closePicker(); return; }
  });
  document.getElementById('lib-picker-close').addEventListener('click', closePicker);
  if (pickerChoose) pickerChoose.addEventListener('click', () => {
    if (pickPath) addDir(pickPath);
    closePicker();
  });
  if (pickerList) {
    /* 目录浏览左右滑动返回上级：保留纵向滚动，横向超过阈值才接管。 */
    let pickSwipe = null, pickSuppressClickUntil = 0;
    pickerList.addEventListener('pointerdown', e => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      pickSwipe = {id: e.pointerId, x: e.clientX, y: e.clientY};
    }, {passive: true});
    pickerList.addEventListener('pointermove', e => {
      if (!pickSwipe || pickSwipe.id !== e.pointerId) return;
      const dx = e.clientX - pickSwipe.x, dy = e.clientY - pickSwipe.y;
      if (Math.abs(dx) > 56 && Math.abs(dx) > Math.abs(dy) * 1.35) {
        e.preventDefault();
        try { pickerList.setPointerCapture(e.pointerId); } catch (_) {}
      }
    }, {passive: false});
    pickerList.addEventListener('pointerup', e => {
      if (!pickSwipe || pickSwipe.id !== e.pointerId) { pickSwipe = null; return; }
      const dx = e.clientX - pickSwipe.x, dy = e.clientY - pickSwipe.y;
      pickSwipe = null;
      if (Math.abs(dx) <= 56 || Math.abs(dx) <= Math.abs(dy) * 1.35) return;
      pickSuppressClickUntil = Date.now() + 450;
      if (pickParent) pickerGo(pickParent);
      else if (typeof Utils !== 'undefined') Utils.toast('已在最上层', 'warn');
    });
    pickerList.addEventListener('pointercancel', () => { pickSwipe = null; });
    pickerList.addEventListener('click', e => {
      if (Date.now() < pickSuppressClickUntil) { e.preventDefault(); e.stopPropagation(); return; }
      const row = e.target.closest('[data-dir]');
      if (row) pickerGo(row.dataset.dir);
    });
  }

  function maybeAutoScan() {
    if (!state || !selectedDirs.length) return;
    if (state.scanning) return;
    const last = Number(state.lastScan) || 0;
    if (!last || (Date.now() / 1000 - last) > 30 * 60) startScan(false);
  }

  if (listEl) {
    let libScrollRaf = 0;
    listEl.addEventListener('scroll', () => {
      if (libScrollRaf) return;
      libScrollRaf = requestAnimationFrame(() => {
        libScrollRaf = 0;
        if (!lastListViewKey || listEl.offsetParent === null) return;
        if (listEl.classList.contains('lib-loading')) return;
        if (searching && listEl.querySelector('.lib-empty')) return;
        const top = Math.round(listEl.scrollTop);
        // 程序性重绘归零/恢复目标值的事件不写回；用户滚到任意新位置都会立刻保存
        if (top === Math.round(Memo.scrollTop(listMemoKey()))) return;
        Memo.saveScroll(listMemoKey(), top);
      });
    }, {passive: true});
    if (typeof ResizeObserver !== 'undefined') {
      let forW = listEl.clientWidth;
      const ro = new ResizeObserver(() => {
        const w = listEl.clientWidth;
        if (!w || Math.abs(w - forW) < 2) return;
        forW = w;
        scheduleLibMarquee(true);
      });
      ro.observe(listEl);
    }
  }
  /* 右滑"返回深度"：档位由 NavHub 动态给出（返回分组 / 关闭曲库 / 退出），
     滑动中跨档震动，松手执行所在档。与面包屑、系统返回键共用同一份记忆逻辑。 */
  if (listEl && typeof SwipeBack !== 'undefined' && typeof NavHub !== 'undefined') {
    SwipeBack.bind(listEl, {levels: () => NavHub.levels()});
  }
  if (metaConfirmBtn) metaConfirmBtn.addEventListener('click', confirmPendingMeta);
  renderFields();
  renderBrowse();
  renderSetup();

  fw.onToggle(open => {
    if (open) {
      /* 沉浸式重入：先按上次的维度/搜索词把快照画出来（不闪 loading、不跳顶部），
         再等 state 回来静默刷新。首次打开没有快照时才走原来的空态引导。 */
      if (!state) restoreView();
      else persistView();
      paintCachedView();
      scheduleLibMarquee(true);
      loadState().then(() => {
        if (selectedDirs.length) {
          runSearch(true);
          maybeAutoScan();
        }
      });
      clearInterval(pollTimer);
      pollTimer = setInterval(refreshState, 1800);
      clearInterval(autoTimer);
      autoTimer = setInterval(maybeAutoScan, 60 * 1000);
    } else {
      snapshotScroll();
      clearInterval(pollTimer); pollTimer = 0;
      clearInterval(autoTimer); autoTimer = 0;
    }
  });

  /* 返回键/手势的档位文案 */
  function backLabel() {
    if (browseDim === 'folder') {
      if (!browseDir) return '返回搜索结果';
      if (browseDirParent || browseRoots.length > 1) return '返回上级目录';
      return '返回搜索结果';
    }
    return browseKey ? '返回分组' : '返回搜索结果';
  }

  /* 供 MoveMgr 联动：曲库选中的曲目路径（local:/...） */
  function selected() { return Array.from(sel); }
  /* 目标目录移动/复制完成后：清空选择，等增量扫描把旧路径从索引移除后再刷新当前视图。
     不能发完扫描就立刻重读：扫描可能还没跑到，列表会残留已移动的旧行。 */
  async function refreshAfterMove() {
    clearSel();
    try { await Api.libraryScan(false); } catch (_) {}
    const deadline = Date.now() + 6000;
    while (Date.now() < deadline) {
      let st = null;
      try { st = await Api.libraryState(); } catch (_) { break; }
      if (st) { state = st; paintState(); if (!st.scanning) break; }
      await new Promise(r => setTimeout(r, 200));
    }
    try { runSearch(true); } catch (_) {}
  }

  return Object.assign(fw, {back, canBack, backLabel, go, goFolder, selected,
    currentDir: () => browseDir,
    clearSelection: clearSel, refreshAfterMove,
    enterPick, exitPick, pickActive});
}
