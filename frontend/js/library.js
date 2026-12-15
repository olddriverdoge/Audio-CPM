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
  /* 聚合浏览状态：dim='' 表示普通搜索结果；dim 有值时 list 展示该维度的分组，
     key 有值时下钻到组内曲目。搜索框一旦有内容就临时盖过聚合层。 */
  let browseDim = '';
  let browseKey = '';
  let browseLabel = '';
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
    browseEl.innerHTML = GROUP_DEFS.map(([f, label]) =>
      '<button type="button" class="lib-field lib-browse-chip' +
      (browseDim === f && !browseKey ? ' on' : '') + (browseDim === f && browseKey ? ' on dim' : '') +
      '" data-group="' + f + '" aria-pressed="' + (browseDim === f ? 'true' : 'false') + '">' +
      Utils.escapeHtml(tr(label)) + '</button>').join('');
  }

  /* 面包屑只在"下钻到组内"时出现，点它回上一层分组。 */
  function renderCrumb() {
    if (!crumbEl) return;
    const q = String((searchEl && searchEl.value) || '').trim();
    const show = !!browseDim && !!browseKey && !q;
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
    if (browseDim && browseKey) return 'group:' + browseDim + ':' + browseKey;
    if (browseDim) return 'groups:' + browseDim;
    return 'search:';
  }
  const listMemoKey = () => 'lib:' + lastListViewKey;
  function snapshotScroll() {
    if (listEl && lastListViewKey) Memo.saveScroll(listMemoKey(), listEl.scrollTop);
  }
  function persistView() {
    Memo.setView('lib', {dim: browseDim, key: browseKey, label: browseLabel, q: currentQuery()});
  }
  function restoreView() {
    const v = Memo.view('lib', {dim: '', key: '', label: '', q: ''});
    browseDim = GROUP_LABEL[v.dim] ? v.dim : '';
    browseKey = browseDim ? String(v.key || '') : '';
    browseLabel = browseKey ? String(v.label || v.key || '') : '';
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
    browseDim = GROUP_LABEL[target.dim] ? target.dim : '';
    browseKey = browseDim ? String(target.key || '') : '';
    browseLabel = browseKey ? String(target.label || target.key || '') : '';
    if (opts && opts.clearSearch && searchEl && searchEl.value) {
      searchEl.value = '';
      if (clearEl) clearEl.classList.add('hidden');
    }
    renderBrowse();
    renderCrumb();
    persistView();
    return runSearch();
  }
  /* 点同一个维度=退出聚合；点别的维度=切过去 */
  function goDim(f) {
    if (browseDim === f && !browseKey) return go({dim: ''});
    return go({dim: f}, {clearSearch: true});
  }
  function goGroup(key, label) { return go({dim: browseDim, key, label}); }
  /* 上一级：组内 → 分组层 → 搜索层 */
  function canBack() { return !!(browseDim && !currentQuery()); }
  function back() {
    if (!canBack()) return Promise.resolve(false);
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
    if (cached && cached.kind === 'results') {
      lastListViewKey = viewKey();
      renderResults(cached.payload);
    } else if (listEl) {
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
    if (cached && cached.kind === 'groups') {
      lastListViewKey = viewKey();
      renderGroups(cached.payload);
    } else if (listEl) {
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
    if (cached && cached.kind === 'group') {
      lastListViewKey = viewKey();
      renderResults(cached.payload, cached.grp || null);
    } else if (listEl) {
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

  function renderResults(r, grp) {
    if (!listEl) return;
    lastListViewKey = viewKey();
    const total = Number(r.total) || 0;
    const tracks = r.tracks || [];
    if (!tracks.length) {
      listEl.innerHTML = '<div class="lib-empty">' +
        (lastQuery ? '没有匹配的音频。<br>可减少搜索字段或换关键词。' :
         (browseKey ? '这个分组里没有曲目。' : '曲库还没有音频。点“扫描”建立索引。')) + '</div>';
    } else {
      const cur = String((typeof Player !== 'undefined' && Player.current) || '').replace(/^local:/, '');
      listEl.innerHTML = tracks.map(t => {
        const p = t.path || '';
        const on = String(p).replace(/^local:/, '') === cur;
        const artist = t.artist || t.albumArtist || '';
        const album = t.album || '';
        const fallback = t.folder || t.dir;
        const meta = [];
        if (artist) meta.push('<span class="lib-row-artist">' + Utils.escapeHtml(artist) + '</span>');
        if (album) meta.push('<span class="lib-row-album">' + Utils.escapeHtml(album) + '</span>');
        if (!meta.length && fallback) meta.push('<span class="lib-row-folder">' + Utils.escapeHtml(fallback) + '</span>');
        const side = [];
        if (trackNum(t.track)) side.push('#' + trackNum(t.track));
        if (t.year) side.push(t.year);
        if (fmtDuration(t.duration)) side.push(fmtDuration(t.duration));
        return '<div class="lib-row' + (on ? ' on' : '') + '" data-path="' + Utils.escapeHtml(p) +
          '" title="' + Utils.escapeHtml(p) + '">' +
          trackIcon(t, on) +
          '<span class="lib-row-main"><span class="lib-row-title">' +
          Utils.escapeHtml(t.title || t.name) + '</span>' +
          (meta.length ? '<span class="lib-row-meta">' + meta.join('') + '</span>' : '') +
          '</span>' +
          '<span class="lib-row-side">' + (side.length ? '<b>' + Utils.escapeHtml(side[0]) + '</b>' +
          Utils.escapeHtml(side.slice(1).join(' · ')) : '') + '</span></div>';
      }).join('');
      if (typeof ThumbMgr !== 'undefined') ThumbMgr.attach(listEl, 48);
    }
    Memo.restoreScroll(listEl, listMemoKey());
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
    Memo.restoreScroll(listEl, listMemoKey());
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
      // 整条面包屑都是返回热区：箭头和组名点了都回上一层
      if (!e.target.closest('[data-crumb="back"]') && !e.target.closest('.lib-crumb')) return;
      back();
    });
  }

  if (listEl) {
    listEl.addEventListener('click', e => {
      const grp = e.target.closest('.lib-group-row');
      if (grp && grp.dataset.groupKey !== undefined) {
        goGroup(grp.dataset.groupKey, grp.dataset.groupLabel || grp.dataset.groupKey);
        return;
      }
      const row = e.target.closest('.lib-row');
      if (!row || !row.dataset.path) return;
      PlayMgr.play(row.dataset.path, 0, {quiet: true}).catch(() => {});
    });
  }

  if (scanBtn) scanBtn.addEventListener('click', () => startScan(false));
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

  if (listEl) Memo.bindScroll(listEl, () => listMemoKey());
  /* 右滑"返回深度"：档位由 NavHub 动态给出（返回分组 / 关闭曲库 / 退出），
     滑动中跨档震动，松手执行所在档。与面包屑、系统返回键共用同一份记忆逻辑。 */
  if (listEl && typeof SwipeBack !== 'undefined' && typeof NavHub !== 'undefined') {
    SwipeBack.bind(listEl, {levels: () => NavHub.levels()});
  }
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
      clearInterval(pollTimer); pollTimer = 0;
      clearInterval(autoTimer); autoTimer = 0;
    }
  });

  /* 返回键/手势的档位文案：组内 → 分组层；分组层 → 搜索层 */
  function backLabel() { return browseKey ? '返回分组' : '返回搜索结果'; }

  return Object.assign(fw, {back, canBack, backLabel, go});
}
