/* ---------------- 播放管理（播放列表 / 封面 / 频谱声谱 / 目录导航） ---------------- */
function createPlayPanel() {
  const tr = s => (typeof I18n !== 'undefined') ? I18n.t(s) : s;
  const fw = createFloatWin({
    winId: 'play-float', headId: 'pf-head', resizeId: 'pf-resize', minId: 'pf-min',
    minW: 280, minH: 320
  });
  const win = document.getElementById('play-float');
  const titleEl = document.getElementById('pf-title');
  const subEl = document.getElementById('pf-sub');
  const trackEl = document.getElementById('pf-track');   // 顶部不再展示文件名（可为空）
  const coverBox = document.getElementById('pf-cover');
  const coverImg = document.getElementById('pf-cover-img');
  const bgEl = document.getElementById('pf-bg');
  const qToggle = document.getElementById('pf-q-toggle');
  const qTools = document.getElementById('pf-queue-tools');
  const favBar = document.getElementById('pf-fav-bar');
  const seek = document.getElementById('pf-seek');
  const curEl = document.getElementById('pf-cur');
  const durEl = document.getElementById('pf-dur');
  const playBtn = document.getElementById('pf-play');
  const modeBtn = document.getElementById('pf-mode');
  const waveBox = document.getElementById('pf-wave');
  const waveBase = document.getElementById('pf-wave-base');
  const waveHi = document.getElementById('pf-wave-hi');
  const qEl = document.getElementById('pf-queue');
  const qCount = document.getElementById('pf-qcount');
  const qViewLabel = document.getElementById('pf-qview-label');
  const albumBtn = document.getElementById('pf-album-btn');
  const sfSec = document.getElementById('pf-sf-sec');
  const sfToggle = document.getElementById('pf-sf-toggle');
  const sfBody = document.getElementById('pf-sf-body');
  const sfHost = document.getElementById('pf-sf-host');
  const sfMeta = document.getElementById('pf-sf-meta');
  const idleGuard = document.getElementById('pf-idle-guard');
  if (!win) return fw;

  const MODE_LABEL = {order: '顺序', all: '列表循环', one: '单曲循环', shuffle: '随机'};
  let timer = 0, seeking = false;
  let coverPath = '', coverSrc = '', coverFailed = '', coverFolderTried = false;
  let queueCollapsed = Store.get('ac3_play_queue_collapsed', false) === true;
  // 默认收起：只有用户自己点 频谱/声谱 才展开（VFX 才是自动生效的那个）
  // 声谱/频谱每次打开播放管理都从收起开始：只有用户主动点，或打开 VFX 面板时才展开
  let sfCollapsed = true;
  let favHold = null, favHoldEl = null, favHoldStart = null, suppressFavClickUntil = 0;
  let idleTimer = 0, idleDimmed = false, lastPlaying = false, wakeSuppressUntil = 0;
  /* 沉浸式记忆：上次待在哪个曲库目录、看的是目录还是专辑页。
     曲库目录走持久化（跨重启），专辑页只在有当前曲目时恢复。 */
  const savedPlayView = (typeof Memo !== 'undefined')
    ? Memo.view('play', {view: 'browse', path: ''}) : {view: 'browse', path: ''};
  let queueView = 'browse';
  let restoreAlbumOnOpen = savedPlayView.view === 'album';
  let albumSeq = 0, albumCachePath = '', albumCacheData = null;
  /* 播放管理的“目录”只来自曲库索引：libPath 是当前曲库目录，和文件浏览的
     App.path 解耦，避免从播放管理绕进任意文件系统目录。 */
  let libPath = String(savedPlayView.path || ''), libData = null, libSeq = 0, libLoading = false;
  let lastActive = false;

  const queueMemoKey = () => 'play:' + queueView + ':' +
    (queueView === 'album' ? stripUri(Player.current || '') : libPath);
  function persistPlayView() {
    if (typeof Memo === 'undefined') return;
    Memo.setView('play', {view: queueView, path: libPath});
  }

  function cssUrl(url) {
    return 'url("' + String(url || '').replace(/"/g, '%22').replace(/\)/g, '%29') + '")';
  }

  /* 封面背景：只画一整张，不复制 extra <img>；失败时回到纯色渐变。 */
  function setCoverBackground(url) {
    if (!bgEl) return;
    if (url) {
      bgEl.style.backgroundImage = cssUrl(url);
      win.classList.add('has-cover');
    } else {
      bgEl.style.backgroundImage = '';
      win.classList.remove('has-cover');
    }
  }

  function paintQueueState() {
    if (!qToggle) return;
    win.classList.toggle('queue-collapsed', queueCollapsed);
    qToggle.setAttribute('aria-expanded', queueCollapsed ? 'false' : 'true');
    qToggle.title = tr(queueCollapsed ? '展开播放列表' : '收起播放列表');
    const label = qToggle.querySelector('.pf-qtitle');
    if (label) label.textContent = tr('播放列表');
    if (qTools) qTools.classList.toggle('hidden', queueCollapsed);
  }

  function paintSfState() {
    if (!sfSec) return;
    sfSec.classList.toggle('collapsed', sfCollapsed);
    sfToggle.setAttribute('aria-expanded', sfCollapsed ? 'false' : 'true');
    sfToggle.title = tr(sfCollapsed ? '展开声谱/频谱' : '收起声谱/频谱');
    const caret = sfToggle.querySelector('.pf-sf-caret');
    if (caret) caret.style.transform = sfCollapsed ? 'rotate(180deg)' : '';
    // 频谱只在播放列表收起后有空间显示；这里同步把真实频谱模块挂进来/放回去。
    try {
      // 浮窗里没有工作台画布，播放列表和声谱要同时可见；普通模式仍然
      // 只在列表收起时给声谱腾空间（VFx 面板展开时让位给 VFx）。
      const active = (queueCollapsed || window.__AC2_FLOAT_MODE) && !sfCollapsed && !vfxOpen()
        && !win.classList.contains('hidden');
      win.classList.toggle('pf-sf-live', active);
      if (active && typeof Spectrum !== 'undefined' && Spectrum.setEmbedded) {
        Spectrum.setEmbedded(true, sfHost);
      } else if (typeof Spectrum !== 'undefined' && Spectrum.setEmbedded) {
        Spectrum.setEmbedded(false);
      }
    } catch (_) {}
  }

  /* 进入目录/专辑视图时：收起频谱声谱、展开播放列表区。 */
  function expandQueueForView() {
    const sfWas = sfCollapsed, queueWas = queueCollapsed;
    if (vfxOpen() && typeof VfxPanel !== 'undefined') VfxPanel.open(false);
    sfCollapsed = true;
    queueCollapsed = false;
    if (sfWas !== sfCollapsed) Store.set('ac3_play_sf_collapsed', true);
    if (queueWas !== queueCollapsed) Store.set('ac3_play_queue_collapsed', false);
    paintQueueState();
    paintSfState();
    setModeButtonState();
  }

  /* 外部入口（起播自动展开）用：收起列表、展开声谱区，并指定模式 */
  function showSpectrum(mode) {
    if (sfCollapsed) { sfCollapsed = false; Store.set('ac3_play_sf_collapsed', false); }
    if (!queueCollapsed) { queueCollapsed = true; Store.set('ac3_play_queue_collapsed', true); }
    paintQueueState();
    paintSfState();
    if (mode && typeof Spectrum !== 'undefined' && Spectrum.setMode) {
      try { Spectrum.setMode(mode); } catch (_) {}
    }
    setModeButtonState();
  }

  /* 播放开始后 10 秒无操作：整个播放管理降到 10% 并锁住；
     点一下/滑一下只负责唤醒，不触发下面的按钮。频谱声谱展开时
     内部的 canvas 不受影响（仍是默认 50% 透明度）。 */
  const IDLE_MS = 10000;
  function clearIdleTimer() {
    if (idleTimer) { clearTimeout(idleTimer); idleTimer = 0; }
  }
  function armIdleTimer() {
    clearIdleTimer();
    /* 已进入全封面沉浸态：倒计时不再重开，只有用户点/滑播放管理页才退出。
       VFx 选项面板打开时也不进降暗：VFx 用的是 .pf-sf-head，降暗会隐藏其标题/页签并盖全屏拦截层。 */
    if (idleDimmed || vfxOpen()) return;
    if (!Player.isPlaying() || win.classList.contains('hidden')) return;
    idleTimer = setTimeout(() => {
      idleTimer = 0;
      if (vfxOpen() || !Player.isPlaying() || win.classList.contains('hidden')) return;
      idleDimmed = true;
      win.classList.add('pf-idle-dim');
      /* 淡出后整块界面透明，只留谱面数据：连坐标轴和网格一起收掉 */
      try { if (typeof Spectrum !== 'undefined' && Spectrum.setBare) Spectrum.setBare(true); } catch (_) {}
    }, IDLE_MS);
  }
  function wakeFromIdle() {
    if (!idleDimmed) return;
    idleDimmed = false;
    win.classList.remove('pf-idle-dim');
    try { if (typeof Spectrum !== 'undefined' && Spectrum.setBare) Spectrum.setBare(false); } catch (_) {}
    wakeSuppressUntil = Date.now() + 400;
    armIdleTimer();
  }

  function vfxOpen() {
    const sec = document.getElementById('pf-vfx-sec');
    return !!(sec && !sec.classList.contains('hidden'));
  }

  function setModeButtonState() {
    const mode = (typeof Spectrum !== 'undefined' && Spectrum.mode) ? Spectrum.mode : 'spectrum';
    const vx = vfxOpen();
    document.querySelectorAll('#pf-sf-sec .pf-sf-mode[data-sf-mode]').forEach(b => {
      b.classList.toggle('active', !vx && b.dataset.sfMode === mode);
    });
    if (sfMeta) sfMeta.textContent = tr('长按调整');
  }

  function fmt(t) {
    if (!isFinite(t) || t < 0) t = 0;
    t = Math.floor(t);
    return Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0');
  }

  function renderMeta() {
    const m = Player.meta || {title: tr('未在播放'), artist: '', album: ''};
    const rawTitle = m.title || Utils.basename(Player.current) || '未在播放';
    titleEl.textContent = (rawTitle === '未在播放') ? tr('未在播放') : rawTitle;
    const sub = [m.artist, m.composer, m.album].filter(Boolean).join(' · ');
    subEl.textContent = sub || (Player.current ? '' : tr('从文件浏览里点一首开始'));
    if (trackEl) trackEl.textContent = Player.current ? Utils.basename(Player.current) : tr('未在播放');
    const p = Player.current || '';
    if (p && p.indexOf('dav:') !== 0) {
      if (p !== coverPath && p !== coverFailed) {
        coverPath = p;
        coverFailed = '';
        coverFolderTried = false;
        coverSrc = Api.coverUrl(p);
        coverBox.classList.remove('on');
        coverImg.src = coverSrc;
        setCoverBackground(coverSrc);
        /* 动态封面：切歌先 peek 缓存（命中即出，未命中保持静态，不在这里算） */
        if (typeof CoverFx !== 'undefined') {
          CoverFx.setTrack(p, m.album || '');
          /* 队列里的下一首：60s 空闲后预计算它，切过去直接有动效 */
          try {
            const list = (typeof App !== 'undefined' && App.playbackQueueList) ? App.playbackQueueList() : [];
            const i = list.findIndex(x => x && (x.path === p || String(x.path).replace(/^local:/, '') === stripUri(p)));
            CoverFx.setNext(i >= 0 && i + 1 < list.length ? String(list[i + 1].path).replace(/^local:/, '') : '');
          } catch (_) { CoverFx.setNext(''); }
        }
      }
    } else {
      coverPath = '';
      coverSrc = '';
      coverFailed = '';
      coverImg.removeAttribute('src');
      coverBox.classList.remove('on');
      setCoverBackground('');
      if (typeof CoverFx !== 'undefined') CoverFx.setTrack('', '');
    }
  }

  /* 曲库目录页：文件夹与音频都来自 /api/library/browse。
     播放管理不再借用文件浏览的 App.path，避免进入未勾选曲库的目录。 */
  const stripUri = p => String(p || '').replace(/^local:/, '');
  const asUri = p => p && !String(p).startsWith('local:') ? 'local:' + p : String(p || '');
  const isUnder = (p, root) => {
    const a = stripUri(p).replace(/\/+$/, ''), b = stripUri(root).replace(/\/+$/, '');
    return !!a && !!b && (a === b || a.indexOf(b + '/') === 0);
  };

  function libraryStartPath() {
    const cur = stripUri(Player.current || '');
    if (!cur || cur.indexOf('dav:') === 0) return '';
    return Utils.dirname(cur) || '';
  }

  function loadLibraryDir(path, opts) {
    const seq = ++libSeq;
    const start = String(path || '');
    libLoading = true;
    Api.libraryBrowse(start).then(d => {
      if (seq !== libSeq) return;
      libLoading = false;
      if (!d || !d.ok) {
        // 当前曲目不在曲库/目录被移除：退回曲库根目录；根目录也失败时显示提示。
        if (start && !(opts && opts.noFallback)) { loadLibraryDir('', {noFallback: true}); return; }
        libPath = '';
        libData = null;
        qCount.textContent = tr('曲库不可用');
        qEl.innerHTML = '<div class="detail-empty">' +
          Utils.escapeHtml((d && d.error) || tr('曲库尚未配置目录')) +
          '<br><span style="font-size:var(--fs-small)">' + Utils.escapeHtml(tr('先在曲库模块选择目录')) + '</span></div>';
        qEl.dataset.view = 'browse';
        return;
      }
      // 只有一个勾选目录时直接进入它；多个目录时先显示曲库根目录列表。
      if (!start && (d.dirs || []).length === 1) {
        loadLibraryDir(stripUri(d.dirs[0].path), opts);
        return;
      }
      libPath = stripUri(d.path || start);
      libData = d;
      persistPlayView();
      paintLibraryDir();
    }).catch(e => {
      if (seq !== libSeq) return;
      libLoading = false;
      qCount.textContent = tr('读取失败');
      qEl.innerHTML = '<div class="detail-empty" style="color:var(--err)">' +
        Utils.escapeHtml(tr('目录读取失败：') + ((e && e.message) || e)) + '</div>';
    });
  }

  function paintLibraryDir() {
    const d = libData || {};
    const dirs = d.dirs || [];
    const tracks = d.tracks || [];
    const cur = stripUri(Player.current || '');
    /* 内容没变就别重建列表：ac2:browse-changed 每次切目录都会打进来，
       重建会把用户滚动位置顶掉。 */
    const sig = libPath + '|' + dirs.length + '|' + tracks.length + '|' + cur + '|' +
      tracks.map(t => t.path).join(',');
    if (qEl.dataset.sig === sig && qEl.dataset.view === 'browse') {
      if (typeof Memo !== 'undefined') Memo.restoreScroll(qEl, queueMemoKey());
      return;
    }
    qEl.dataset.sig = sig;
    const where = libPath ? Utils.basename(libPath) : tr('曲库');
    qCount.textContent = where + ' · ' + dirs.length + ' ' + tr('个文件夹') + ' · ' +
      tracks.length + ' ' + tr('首音频');
    let html = '';
    html += dirs.map(f => {
      const p = f.path || '';
      const thumb = p ? Api.folderCoverUrl(p) : '';
      return '<div class="pf-q pf-qdir" data-dir="' + Utils.escapeHtml(p) + '" title="' + Utils.escapeHtml(p) + '">' +
        '<span class="pf-q-cover dir"><span class="pf-q-ph">📁</span>' +
        (thumb ? '<img data-thumb="' + Utils.escapeHtml(thumb) + '" alt="" onerror="ThumbMgr.onError(this)">' : '') +
        '</span>' +
        '<span class="pf-q-name">' + Utils.escapeHtml(f.name || Utils.basename(p)) + '</span>' +
        (Number(f.count) ? '<span class="pf-q-time">' + Number(f.count) + '</span>' : '') + '</div>';
    }).join('');
    html += tracks.map(t => {
      const p = t.path || '';
      const on = stripUri(p) === cur;
      const by = [t.artist || t.albumArtist || '', t.album || ''].filter(Boolean).join(' · ');
      const thumb = p ? Api.thumbUrl(p, 48) : '';
      return '<div class="pf-q' + (on ? ' on' : '') + '" data-path="' + Utils.escapeHtml(p) +
        '" title="' + Utils.escapeHtml(p) + '">' +
        '<span class="pf-q-cover"><span class="pf-q-ph">' + (on ? '▶' : '♪') + '</span>' +
        (thumb ? '<img data-thumb="' + Utils.escapeHtml(thumb) + '" alt="" onerror="ThumbMgr.onError(this)">' : '') +
        '</span>' +
        '<span class="pf-q-name">' + Utils.escapeHtml(t.title || t.name) +
        (by ? '<small class="pf-q-sub">' + Utils.escapeHtml(by) + '</small>' : '') + '</span>' +
        (t.duration ? '<span class="pf-q-time">' + fmt(t.duration) + '</span>' : '') +
        '</div>';
    }).join('');
    if (!html) html = '<div class="detail-empty">' + Utils.escapeHtml(tr('这个曲库目录还没有索引音频')) + '</div>';
    qEl.innerHTML = html;
    qEl.dataset.view = 'browse';
    qEl.dataset.cur = cur;
    try { if (typeof ThumbMgr !== 'undefined') ThumbMgr.attach(qEl, 40); } catch (_) {}
    if (typeof Memo !== 'undefined') Memo.restoreScroll(qEl, queueMemoKey());
    renderFavorites();
  }

  function renderBrowseQueue() {
    if (!libData && !libLoading) {
      loadLibraryDir(libPath || libraryStartPath());
      return;
    }
    if (libData) paintLibraryDir();
  }

  /* 播放/暂停状态：维持当前音频队列，不混入文件夹。 */
  function renderAudioQueue() {
    const list = (typeof App !== 'undefined' && App.playbackQueueList) ? App.playbackQueueList() : [];
    qCount.textContent = list.length + ' ' + tr('首音频');
    if (!list.length) {
      qEl.innerHTML = '<div class="detail-empty">' + Utils.escapeHtml(tr('播放列表暂无音频')) + '</div>';
      qEl.dataset.view = 'queue';
      return;
    }
    // 原生队列的当前曲目是 local:/...，比较时去掉前缀
    const cur = String(Player.current || '').replace(/^local:/, '');
    // 浮窗里点列表 = 跳原生队列下标，不重建队列
    const nativeQueue = !!(window.__AC2_FLOAT_MODE && Player.queueList && Player.queueList().length);
    qEl.innerHTML = list.map((f, i) => {
      const p = f.path || '';
      return '<div class="pf-q' + (p === cur ? ' on' : '') + '" data-i="' + i + '"'
        + (nativeQueue ? ' data-qi="' + i + '"' : '')
        + ' data-path="' + Utils.escapeHtml(p) + '" title="' + Utils.escapeHtml(p) + '">' +
        '<span class="pf-q-ico">' + (p === cur ? '▶' : '♪') + '</span>' +
        '<span class="pf-q-name">' + Utils.escapeHtml(Utils.basename(p)) + '</span></div>';
    }).join('');
    qEl.dataset.view = 'queue';
  }

  /* 专辑页：读取当前曲目所属专辑；曲库未索引时后端回退到同目录音频。
     播放列表不再作为页签，专辑页承担“当前播放上下文”的展示。 */
  function renderAlbumQueue() {
    const path = Player.current || '';
    const seq = ++albumSeq;
    if (!path) {
      qEl.dataset.view = 'album';
      qCount.textContent = '未在播放';
      qEl.innerHTML = '<div class="detail-empty">' + Utils.escapeHtml(tr('播放一首歌后，这里显示它所属的专辑')) + '</div>';
      albumCachePath = '';
      albumCacheData = null;
      return;
    }
    if (albumCachePath === path && albumCacheData) {
      paintAlbumData(albumCacheData, path);
      return;
    }
    qEl.dataset.view = 'album';
    qCount.textContent = '读取专辑…';
    qEl.innerHTML = '<div class="detail-empty">读取专辑…</div>';
    Api.libraryAlbum(path).then(d => {
      if (seq !== albumSeq || Player.current !== path) return;
      if (!d || !d.ok) {
        qCount.textContent = '未在曲库';
        qEl.innerHTML = '<div class="detail-empty">' + Utils.escapeHtml(tr('当前曲目不在曲库中')) +
          '<br><span style="font-size:var(--fs-small)">' + Utils.escapeHtml((d && d.error) || '') + '</span></div>';
        return;
      }
      albumCachePath = path;
      albumCacheData = d;
      paintAlbumData(d, path);
    }).catch(e => {
      if (seq !== albumSeq) return;
      qCount.textContent = '读取失败';
      qEl.innerHTML = '<div class="detail-empty" style="color:var(--err)">' +
        Utils.escapeHtml('专辑读取失败：' + (e.message || e)) + '</div>';
    });
  }

  function paintAlbumData(d, path) {
    const tracks = d.tracks || [];
    const cur = String((typeof Player !== 'undefined' && Player.current) || '').replace(/^local:/, '');
    const sig = 'album|' + path + '|' + tracks.length + '|' + cur;
    const album = d.album || tr('未命名专辑');
    const by = d.artist || '';
    const side = [by, d.year || '', tracks.length + ' ' + tr('首')].filter(Boolean).join(' · ');
    qCount.textContent = tracks.length + ' ' + tr('首') + (d.indexed === false ? ' · ' + tr('目录回退') : '');
    let html = '<div class="pf-album-head"><b>' + Utils.escapeHtml(album) + '</b><span>' +
      Utils.escapeHtml(side) + '</span></div>';
    html += tracks.map((t, i) => {
      const p = t.path || '';
      const on = String(p).replace(/^local:/, '') === cur;
      const no = String(t.track || '').split('/')[0].trim();
      return '<div class="pf-q' + (on ? ' on' : '') + '" data-i="' + i + '" data-path="' +
        Utils.escapeHtml(p) + '" title="' + Utils.escapeHtml(p) + '">' +
        '<span class="pf-q-ico">' + (on ? '▶' : (no || '♪')) + '</span>' +
        '<span class="pf-q-name">' + Utils.escapeHtml(t.title || t.name) + '</span>' +
        (t.duration ? '<span class="pf-q-time">' + fmt(t.duration) + '</span>' : '') +
        '</div>';
    }).join('');
    if (!tracks.length) html = '<div class="detail-empty">' + Utils.escapeHtml(tr('这张专辑没有音频')) + '</div>';
    if (qEl.dataset.sig === sig && qEl.dataset.view === 'album') {
      if (typeof Memo !== 'undefined') Memo.restoreScroll(qEl, queueMemoKey());
      return;
    }
    qEl.dataset.sig = sig;
    qEl.innerHTML = html;
    qEl.dataset.view = 'album';
    try { if (typeof ThumbMgr !== 'undefined') ThumbMgr.detach(qEl); } catch (_) {}
    if (typeof Memo !== 'undefined') Memo.restoreScroll(qEl, queueMemoKey());
  }

  function paintQueueView() {
    if (qViewLabel) {
      qViewLabel.textContent = queueView === 'album' ? tr('专辑详情') : tr('目录');
      qViewLabel.title = tr('跳到当前播放曲目所在目录');
    }
    if (albumBtn) {
      albumBtn.textContent = queueView === 'album' ? tr('返回目录 ‹') : tr('专辑 ›');
      albumBtn.title = queueView === 'album' ? tr('返回曲库目录') : tr('查看当前曲目的专辑');
      albumBtn.classList.toggle('on', queueView === 'album');
    }
  }

  function setQueueView(view) {
    if (typeof Memo !== 'undefined') Memo.saveScroll(queueMemoKey(), qEl.scrollTop);
    restoreAlbumOnOpen = false;
    queueView = view === 'album' ? 'album' : 'browse';
    if (queueView === 'album') { albumCachePath = ''; albumCacheData = null; libSeq++; }
    persistPlayView();
    paintQueueView();
    renderQueue();
  }

  /* 目录入口：跳到当前播放曲目所在的曲库目录并展开列表，展示该目录的全部歌曲。
     不沿用之前浏览过的 libPath，专辑页/别的目录里点“目录”或返回都直接定位到当前曲目目录；
     当前曲目不在曲库（WebDAV/未播放）时按曲库根目录处理，由 loadLibraryDir 决定根层级。 */
  function openCurrentDir() {
    if (typeof Memo !== 'undefined') Memo.saveScroll(queueMemoKey(), qEl.scrollTop);
    restoreAlbumOnOpen = false;
    expandQueueForView();
    queueView = 'browse';
    paintQueueView();
    loadLibraryDir(libraryStartPath());
  }

  function renderQueue() {
    if (queueView === 'browse') renderBrowseQueue();
    else renderAlbumQueue();
  }

  /* 列表签名：格式必须和 paintLibraryDir / paintAlbumData 写入 dataset.sig 的一致，
     否则 500ms 的 tick 每次都误判“内容变了”，整块列表会被反复重建（点击/滚动被打断）。 */
  function queueSig() {
    const cur = stripUri(Player.current || '');
    if (queueView === 'album') {
      const path = Player.current || '';
      const cached = albumCacheData && albumCachePath === path;
      return 'album|' + path + '|' + (cached ? (albumCacheData.tracks || []).length : -1) + '|' + cur;
    }
    if (!libData) return 'b|' + libPath + '|load|' + cur;
    const dirs = libData.dirs || [], tracks = libData.tracks || [];
    return libPath + '|' + dirs.length + '|' + tracks.length + '|' + cur + '|' +
      tracks.map(t => t.path).join(',');
  }

  /* 收藏只显示落在曲库根目录内的项；+ 收藏当前曲库目录。 */
  function renderFavorites() {
    if (!favBar) return;
    const roots = (libData && libData.roots) || [];
    const list = (typeof App !== 'undefined' && App.favoriteList) ? App.favoriteList() : [];
    const shown = roots.length ? list.filter(p => roots.some(r => isUnder(p, r))) : [];
    const cur = asUri(libPath);
    favBar.innerHTML =
      '<button type="button" class="pf-fav-add" id="pf-fav-add" title="' + Utils.escapeHtml(tr('收藏当前目录')) + '">+</button>' +
      '<div class="pf-fav-scroll">' +
      shown.map((p, i) => '<button type="button" class="pf-fav-chip' + (stripUri(p) === stripUri(cur) ? ' active' : '') +
        '" data-fav="' + list.indexOf(p) + '" title="' + Utils.escapeHtml(p) + '">' +
        '<b>' + Utils.escapeHtml(Utils.basename(stripUri(p)) || p) + '</b></button>').join('') +
      '</div>';
  }

  /* 返回上一级：目录页回父目录、专辑页回目录。手势/返回键统一走这里。 */
  function canBack() {
    if (queueView === 'album') return true;
    if (!libPath) return false;
    const parent = stripUri((libData && libData.parent) || '');
    if (parent) return true;
    return !!(libData && (libData.roots || []).length > 1);
  }
  function back() { return goParent(); }

  async function goParent() {
    if (queueView === 'album') {
      openCurrentDir();
      return;
    }
    const parent = stripUri((libData && libData.parent) || '');
    if (!parent) {
      // 多个曲库根目录时，从某个根目录返回的是“曲库根目录列表”这个虚拟层。
      if (libPath && libData && (libData.roots || []).length > 1) {
        queueView = 'browse';
        paintQueueView();
        libPath = ''; libData = null; libSeq++;
        loadLibraryDir('');
        return;
      }
      Utils.toast(tr('已在曲库最上层'), 'warn');
      return;
    }
    queueView = 'browse';
    paintQueueView();
    loadLibraryDir(parent);
  }

  /* 进入曲库目录；同时把文件浏览同步到同目录，保证下一首/上一首仍有目录上下文。 */
  async function openDir(path) {
    if (!path) return;
    queueView = 'browse';
    paintQueueView();
    const local = stripUri(path);
    if (typeof App !== 'undefined' && App.browse) {
      try { await App.browse(local); } catch (_) {}
    }
    loadLibraryDir(path);
  }

  let wavePath = '';

  async function setWave(path) {
    wavePath = path || '';
    waveBase.style.backgroundImage = '';
    waveHi.style.backgroundImage = '';
    if (!path) { waveBox.classList.add('time-only'); return; }
    if (path.indexOf('dav:') === 0) { waveBox.classList.add('time-only'); return; }
    waveBox.classList.remove('time-only');
    let url = '';
    try { url = await Wave.get(path); } catch (_) { url = ''; }
    if (!url || wavePath !== path) return;
    const css = 'url("' + url + '")';
    waveBase.style.backgroundImage = css;
    waveHi.style.backgroundImage = css;
  }

  function renderState() {
    const d = Player.duration(), p = Player.position();
    const curPath = Player.current || '';
    if (curPath !== wavePath) setWave(curPath);
    if (d > 0) { durEl.textContent = fmt(d); seek.max = String(d); }
    if (!seeking) { seek.value = String(Math.min(p, d || p)); curEl.textContent = fmt(p); }
    const pct = d > 0 ? Math.max(0, Math.min(100, p / d * 100)) : 0;
    waveBox.style.setProperty('--pf-pct', pct + '%');
    waveHi.style.clipPath = 'inset(0 ' + (100 - pct) + '% 0 0)';
    const on = Player.isPlaying();
    playBtn.innerHTML = on
      ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>'
      : '<svg viewBox="0 0 24 24" aria-hidden="true"><polygon points="6,3 20,12 6,21"/></svg>';
    modeBtn.textContent = tr(MODE_LABEL[(App.playMode && App.playMode()) || 'order'] || '顺序');
    // 当前目录变了 / 当前曲目变了 → 队列高亮跟着走
    const cur = stripUri(Player.current || '');
    if (qEl.dataset.cur !== cur) {
      qEl.dataset.cur = cur;
      renderQueue();
    }
  }

  function tick() {
    if (win.classList.contains('hidden')) return;
    const active = !!Player.current;
    if (!active && queueView !== 'browse') { queueView = 'browse'; paintQueueView(); }
    // 从播放状态回到停止时回到曲库目录顶层，不在某首歌的目录里停住。
    if (!active && lastActive) { libPath = ''; libData = null; libSeq++; }
    lastActive = active;
    // 目录页只看曲库目录状态；不再被文件浏览的 App.path/队列牵着走。
    const sig = queueSig();
    if (qEl.dataset.sig !== sig) { qEl.dataset.sig = sig; renderQueue(); }
    renderState();
    const playing = Player.isPlaying();
    if (playing && !lastPlaying) armIdleTimer();
    /* 切歌/暂停/续播只停倒计时，绝不退出沉浸态：全封面隐藏只由用户在本页
       点击或滑动来唤醒（半透明护栏上的 pointerdown 会走 wakeFromIdle） */
    if (!playing) clearIdleTimer();
    lastPlaying = playing;
    /* 动效跟随播放状态：暂停/停止立即停帧，恢复从当前相位继续 */
    if (typeof CoverFx !== 'undefined') CoverFx.setPlaying(playing);
  }

  coverImg.addEventListener('load', () => {
    coverBox.classList.add('on');
    if (coverSrc) win.classList.add('has-cover');
  });
  coverImg.addEventListener('error', () => {
    /* 单曲没有内嵌封面时，退一步用所在文件夹的封面（目录里的 cover.jpg
       或同目录第一首带封面的音频）。这样播放管理背景不会直接掉成黑色。 */
    if (coverPath && !coverFolderTried) {
      const dir = Utils.dirname(coverPath);
      if (dir && dir !== '/' && dir !== coverPath) {
        coverFolderTried = true;
        coverSrc = Api.folderCoverUrl(dir);
        coverImg.src = coverSrc;
        setCoverBackground(coverSrc);
        return;
      }
    }
    coverFailed = coverPath;
    coverImg.removeAttribute('src');
    coverBox.classList.remove('on');
    coverPath = '';
    coverSrc = '';
    setCoverBackground('');
  });
  /* 左上角封面已隐藏，元数据入口改到标题文字上。 */
  const openMeta = () => {
    const p = Player.current;
    if (!p) return;
    if (p.indexOf('dav:') === 0) { Utils.toast('WebDAV 文件暂不支持元数据详情', 'warn'); return; }
    if (typeof App !== 'undefined' && App.openMeta) App.openMeta(p);
  };
  if (titleEl) {
    titleEl.title = '点击查看元数据';
    titleEl.setAttribute('role', 'button');
    titleEl.setAttribute('tabindex', '0');
    titleEl.addEventListener('click', openMeta);
    titleEl.addEventListener('keydown', e => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openMeta(); }
    });
  }
  if (coverBox) {
    coverBox.addEventListener('click', openMeta);
  }

  playBtn.addEventListener('click', () => {
    if (typeof CoverFx !== 'undefined') CoverFx.userTouched();
    // 播放管理第一次打开时不一定已经选中过文件。以前这里直接 Player.toggle()，
    // cur 为空会立即 return，看起来就是“点播放没反应”。
    if (!Player.current) {
      const list = (typeof App !== 'undefined' && App.playbackQueueList) ? App.playbackQueueList() : [];
      if (!list.length) { Utils.toast(tr('播放列表暂无音频'), 'warn'); return; }
      PlayMgr.play(list[0].path, 0, {quiet: true, contextPaths: list});
      return;
    }
    Player.toggle();
  });
  document.getElementById('pf-prev').addEventListener('click', () => {
    if (typeof CoverFx !== 'undefined') CoverFx.userTouched();
    if (App.playPrev) App.playPrev({quiet: true});
  });
  document.getElementById('pf-next').addEventListener('click', () => {
    if (typeof CoverFx !== 'undefined') CoverFx.userTouched();
    if (App.playNext) App.playNext(false, {quiet: true});
  });
  document.getElementById('pf-stop').addEventListener('click', () => {
    try { Player.close(); } catch (_) {}
    queueView = 'browse';
    libPath = ''; libData = null; libSeq++;
    paintQueueView();
    renderQueue();
  });
  modeBtn.addEventListener('click', () => {
    if (App.cyclePlayMode) App.cyclePlayMode();
    renderState();
  });

  seek.addEventListener('input', () => {
    seeking = true;
    if (typeof CoverFx !== 'undefined') CoverFx.userTouched();
    const d = Player.duration();
    curEl.textContent = fmt(Number(seek.value));
    seek.max = String(d || 0);
  });
  const commitSeek = () => {
    if (!seeking) return;
    if (typeof CoverFx !== 'undefined') CoverFx.userTouched();
    seeking = false;
    if (typeof CoverFx !== 'undefined' && CoverFx.onSeek) CoverFx.onSeek();
    const d = Player.duration();
    if (d > 0) Player.seekSec(Number(seek.value));
  };
  seek.addEventListener('change', commitSeek);
  seek.addEventListener('pointerup', commitSeek);

  if (albumBtn) {
    albumBtn.addEventListener('click', e => {
      e.stopPropagation();
      if (queueView === 'album') {
        // “返回目录”同样回到当前播放曲目所在目录，而不是之前浏览过的目录。
        openCurrentDir();
        return;
      }
      if (!Player.current) { Utils.toast(tr('先播放一首歌再查看专辑'), 'warn'); return; }
      expandQueueForView();
      setQueueView('album');
    });
  }
  if (qViewLabel) {
    qViewLabel.addEventListener('click', e => {
      e.stopPropagation();
      // 点“目录”：不管当前在专辑详情还是别的目录，都跳到当前播放曲目所在目录并展开列表。
      openCurrentDir();
    });
  }
  if (qToggle) {
    qToggle.addEventListener('click', () => {
      queueCollapsed = !queueCollapsed;
      Store.set('ac3_play_queue_collapsed', queueCollapsed);
      paintQueueState();
      paintSfState();
    });
  }
  if (sfToggle) {
    sfToggle.addEventListener('click', () => {
      // 点「声谱/频谱」展开是一个完整动作：收起播放列表 + 展开声谱区，
      // 避免用户点了却因列表还占着空间而看不到频谱。
      if (sfCollapsed) {
        showSpectrum();
      } else {
        sfCollapsed = true;
        Store.set('ac3_play_sf_collapsed', true);
        paintSfState();
        setModeButtonState();
      }
    });
  }
  document.querySelectorAll('#pf-sf-sec .pf-sf-mode[data-sf-mode]').forEach(b => {
    b.addEventListener('click', e => {
      e.stopPropagation();
      // 切回 频谱/声谱：收起 VFx 面板并展示对应谱面，三个标签互斥切换
      if (vfxOpen() && typeof VfxPanel !== 'undefined') VfxPanel.open(false);
      try { if (typeof Spectrum !== 'undefined' && Spectrum.setMode) Spectrum.setMode(b.dataset.sfMode); } catch (_) {}
      if (sfCollapsed) showSpectrum(b.dataset.sfMode);
      setModeButtonState();
      syncVfxBtn();
    });
  });

  /* VFX：与 频谱/声谱 平级的主体展示区；按钮高亮代表「当前展示 VFx 面板」，与总开关解耦 */
  document.addEventListener('ac2:sfcollapse', () => {
    if (!sfCollapsed) { sfCollapsed = true; Store.set('ac3_play_sf_collapsed', true); paintSfState(); }
  });
  let vfxSavedHeight = null;
  document.addEventListener('ac2:vfxpanel', e => {
    if (vfxOpen() && e.detail && e.detail.opened) {
      sfCollapsed = true;
      if (!queueCollapsed) { queueCollapsed = true; Store.set('ac3_play_queue_collapsed', true); paintQueueState(); }
      // 默认 440px 窗口放不下几行效果选项：展开 VFx 时自动撑高，并同步上移 top 保证完整落在视口内
      try {
        if (!(typeof WinTiles !== 'undefined' && WinTiles.tiledActive())) {
          if (vfxSavedHeight === null) vfxSavedHeight = win.style.height || '';
          const r = win.getBoundingClientRect();
          const targetH = Math.min(600, Math.max(0, window.innerHeight - 170));
          if (targetH >= 420 && r.height < targetH - 16) {
            const maxTop = Math.max(64, window.innerHeight - targetH - 84);
            win.style.height = targetH + 'px';
            win.style.bottom = 'auto';
            win.style.top = Math.max(64, Math.min(r.top, maxTop)) + 'px';
          }
        }
      } catch (_) {}
    } else if (!vfxOpen() && vfxSavedHeight !== null) {
      try {
        if (vfxSavedHeight) win.style.height = vfxSavedHeight;
        else win.style.removeProperty('height');
      } catch (_) {}
      vfxSavedHeight = null;
    }
    paintSfState();
    setModeButtonState();
    syncVfxBtn();
  });

  const vfxBtn = document.getElementById('pf-vfx-btn');
  let lastVfxOpenState = false;
  function syncVfxBtn() {
    if (!vfxBtn) return;
    const open = vfxOpen();
    const on = (typeof CoverFx === 'undefined') || CoverFx.options().on !== false;
    vfxBtn.classList.toggle('active', open);
    vfxBtn.classList.toggle('vfx-off', !on);
    vfxBtn.setAttribute('aria-pressed', open ? 'true' : 'false');
    vfxBtn.title = 'VFX 选项面板（当前动效总开关：' + (on ? '开' : '关') + '；长按快速开关）';
    win.classList.toggle('pf-vfx-open', open);
    // 桌面多窗模式下刚展开 VFx 时，若窗口偏矮（默认 484px）自动给到舒适高度，避免参数区只露两行
    if (open && !lastVfxOpenState &&
        !(typeof WinTiles !== 'undefined' && WinTiles.tiledActive()) &&
        !document.body.classList.contains('float-mode') && !window.__AC2_FLOAT_MODE) {
      const wr = win.getBoundingClientRect();
      const bar = document.getElementById('modbar') || document.getElementById('scene-bar');
      const pb = document.getElementById('player-bar');
      const topSafe = bar ? Math.round(bar.getBoundingClientRect().bottom) + 8 : 8;
      let botSafe = window.innerHeight - 12;
      if (pb && !pb.classList.contains('hidden')) {
        const pt = Math.round(pb.getBoundingClientRect().top) - 8;
        if (pt > topSafe + 160) botSafe = Math.min(botSafe, pt);
      }
      const targetH = Math.min(580, botSafe - wr.top);
      if (targetH >= 360 && wr.height < Math.min(540, targetH)) {
        win.style.height = Math.round(Math.min(targetH, Math.max(360, wr.height))) + 'px';
        if (targetH - wr.height >= 40) win.style.height = Math.round(targetH) + 'px';
      }
      if (wr.top < topSafe - 2) {
        win.style.top = topSafe + 'px';
        win.style.height = Math.round(botSafe - topSafe) + 'px';
      }
    }
    lastVfxOpenState = open;
    // 展开 VFx：立即唤醒并暂停闲置降暗；收起 VFx：恢复正常闲置计时
    if (open && idleDimmed) wakeFromIdle(); else armIdleTimer();
  }
  if (vfxBtn) {
    // 点 VFX = 打开/收起播放管理里的 VFx 选项面板（与频谱/声谱平级切换）
    vfxBtn.addEventListener('click', e => {
      e.stopPropagation();
      if (typeof VfxPanel !== 'undefined') VfxPanel.open();
      syncVfxBtn();
      setModeButtonState();
      if (idleDimmed) wakeFromIdle(); else armIdleTimer();
    });
    // 长按 = 快速开关动效（保留肌肉记忆）
    let holdTimer = null, held = false;
    vfxBtn.addEventListener('pointerdown', () => {
      held = false;
      holdTimer = setTimeout(() => {
        held = true;
        if (typeof CoverFx === 'undefined') return;
        CoverFx.setOptions({on: CoverFx.options().on === false});
        syncVfxBtn();
        if (typeof VfxPanel !== 'undefined') VfxPanel.sync();
      }, 550);
    });
    ['pointerup', 'pointerleave', 'pointercancel'].forEach(ev =>
      vfxBtn.addEventListener(ev, () => { clearTimeout(holdTimer); if (held) e_stopNext = true; }));
    vfxBtn.addEventListener('click', e => { if (e_stopNext) { e_stopNext = false; e.stopPropagation(); } }, true);
    document.addEventListener('ac2:coverfx', () => { syncVfxBtn(); if (typeof VfxPanel !== 'undefined') VfxPanel.sync(); });
    syncVfxBtn();
  }
  let e_stopNext = false;

  /* 频谱/声谱展开时，在画布上左右滑切换两种模式；长按配置仍归 Spectrum 自己处理。 */
  let sfSwipe = null;
  sfBody.addEventListener('pointerdown', e => {
    if (Date.now() < wakeSuppressUntil) return;
    if (e.target.closest('button')) return;
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    sfSwipe = {id: e.pointerId, x: e.clientX, y: e.clientY, moved: false, captured: false};
    // 这里也不能立刻捕获：否则 Spectrum 的长按 pointerup 被重定向，松开后还会弹配置。
  }, {passive: true});
  sfBody.addEventListener('pointermove', e => {
    if (!sfSwipe || sfSwipe.id !== e.pointerId) return;
    const dx = e.clientX - sfSwipe.x, dy = e.clientY - sfSwipe.y;
    if (Math.abs(dx) > 12 || Math.abs(dy) > 12) sfSwipe.moved = true;
    if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 1.35) {
      e.preventDefault();
      if (!sfSwipe.captured) {
        sfSwipe.captured = true;
        try { sfBody.setPointerCapture(e.pointerId); } catch (_) {}
      }
    }
  }, {passive: false});
  sfBody.addEventListener('pointerup', e => {
    if (!sfSwipe || sfSwipe.id !== e.pointerId) { sfSwipe = null; return; }
    const dx = e.clientX - sfSwipe.x, dy = e.clientY - sfSwipe.y;
    sfSwipe = null;
    if (Math.abs(dx) <= 48 || Math.abs(dx) <= Math.abs(dy) * 1.35) return;
    const cur = (typeof Spectrum !== 'undefined' && Spectrum.mode) ? Spectrum.mode : 'spectrum';
    const next = cur === 'spectrum' ? 'waterfall' : 'spectrum';
    try { if (typeof Spectrum !== 'undefined' && Spectrum.setMode) Spectrum.setMode(next); } catch (_) {}
    setModeButtonState();
  });
  sfBody.addEventListener('pointercancel', () => { sfSwipe = null; });

  /* 播放列表左右滑动：两个方向都返回上一级；纵向仍然正常滚动。
     pointerdown 不能立刻 setPointerCapture，否则 click 会重定向到 #pf-queue，
     行内按钮就永远点不中了；只在确认横向滑动后再捕获。 */
  let swipe = null, pressRow = null, suppressQueueClickUntil = 0;
  qEl.addEventListener('pointerdown', e => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    pressRow = e.target.closest('.pf-q');
    swipe = {id: e.pointerId, x: e.clientX, y: e.clientY, moved: false, captured: false};
  }, {passive: true});
  qEl.addEventListener('pointermove', e => {
    if (!swipe || swipe.id !== e.pointerId) return;
    const dx = e.clientX - swipe.x, dy = e.clientY - swipe.y;
    if (Math.abs(dx) > 12 || Math.abs(dy) > 12) swipe.moved = true;
    if (Math.abs(dx) > 56 && Math.abs(dx) > Math.abs(dy) * 1.35) {
      e.preventDefault();
      if (!swipe.captured) {
        swipe.captured = true;
        try { qEl.setPointerCapture(e.pointerId); } catch (_) {}
      }
    }
  }, {passive: false});
  qEl.addEventListener('pointerup', e => {
    if (!swipe || swipe.id !== e.pointerId) { swipe = null; return; }
    const dx = e.clientX - swipe.x, dy = e.clientY - swipe.y;
    const done = swipe.moved || Math.abs(dx) > 56;
    swipe = null;
    if (!done || Math.abs(dx) <= 56 || Math.abs(dx) <= Math.abs(dy) * 1.35) return;
    pressRow = null;
    suppressQueueClickUntil = Date.now() + 450;
    /* 走统一返回入口：手势、专辑按钮、目录返回共享同一套记忆逻辑 */
    back();
  });
  qEl.addEventListener('pointercancel', () => { swipe = null; pressRow = null; });
  qEl.addEventListener('click', e => {
    if (Date.now() < suppressQueueClickUntil) { e.preventDefault(); e.stopPropagation(); return; }
    const row = e.target.closest('.pf-q') || pressRow;
    pressRow = null;
    if (!row) return;
    if (row.dataset.dir) { openDir(row.dataset.dir); return; }
    if (row.dataset.qi) { Player.playQueueIndex(Number(row.dataset.qi)); return; }
    if (row.dataset.path) {
      const p = row.dataset.path;
      const ctxPaths = Array.prototype.map.call(
        qEl.querySelectorAll('.pf-q[data-path]:not([data-dir])'),
        el => el.dataset.path || '').filter(Boolean);
      PlayMgr.play(p, 0, {quiet: true, contextPaths: ctxPaths});
    }
  }, true);

  if (favBar) {
    favBar.addEventListener('click', e => {
      if (Date.now() < suppressFavClickUntil) { e.preventDefault(); e.stopPropagation(); return; }
      if (e.target.closest('#pf-fav-add')) {
        if (!libPath) { Utils.toast(tr('先进入一个曲库目录'), 'warn'); return; }
        if (typeof App !== 'undefined' && App.addFavorite) App.addFavorite(asUri(libPath));
        return;
      }
      const chip = e.target.closest('.pf-fav-chip');
      if (chip) {
        const p = (App.favoriteList ? App.favoriteList() : [])[Number(chip.dataset.fav)];
        if (p) openDir(p);
      }
    }, true);
    favBar.addEventListener('pointerdown', e => {
      const chip = e.target.closest('.pf-fav-chip[data-fav]');
      if (!chip) return;
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      favHoldStart = {x: e.clientX, y: e.clientY};
      favHoldEl = chip;
      clearTimeout(favHold);
      favHold = setTimeout(() => {
        favHold = null;
        if (!favHoldStart || !favHoldEl) return;
        suppressFavClickUntil = Date.now() + 500;
        const i = Number(favHoldEl.dataset.fav);
        if (typeof App !== 'undefined' && App.removeFavorite) App.removeFavorite(i);
        try { if (navigator.vibrate) navigator.vibrate(30); } catch (_) {}
      }, 500);
    });
    favBar.addEventListener('pointermove', e => {
      if (!favHoldStart) return;
      if (Math.abs(e.clientX - favHoldStart.x) > 10 || Math.abs(e.clientY - favHoldStart.y) > 10) {
        clearTimeout(favHold); favHold = null; favHoldStart = null; favHoldEl = null;
      }
    });
    ['pointerup', 'pointercancel', 'pointerleave'].forEach(t => favBar.addEventListener(t, () => {
      clearTimeout(favHold); favHold = null; favHoldStart = null; favHoldEl = null;
    }));
    favBar.addEventListener('contextmenu', e => {
      if (e.target.closest('.pf-fav-chip')) e.preventDefault();
    });
  }


  /* ---- 显示模式菜单：底部简约纯标题 / 底部波形图 / 展开窗口组件 / 全局浮窗 ---- */
  const viewBtn = document.getElementById('pf-view');
  const viewMenu = document.getElementById('pf-view-menu');
  const VIEW_LABEL = {
    'bar-title': '底部·简约纯标题',
    'bar-wave': '底部·波形图',
    'window': '展开窗口组件'
  };
  function curViewMode() {
    try { return (typeof App !== 'undefined' && App.playViewMode) ? App.playViewMode() : 'window'; }
    catch (_) { return 'window'; }
  }
  function closeViewMenu() {
    if (viewMenu) viewMenu.classList.add('hidden');
    if (viewBtn) viewBtn.setAttribute('aria-expanded', 'false');
  }
  function paintViewMenu() {
    if (!viewMenu) return;
    const mode = window.__AC2_FLOAT_MODE ? 'float' : curViewMode();
    viewMenu.querySelectorAll('.pf-view-item').forEach(b => {
      const on = b.dataset.playview === mode;
      b.classList.toggle('on', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
    });
    if (viewBtn) {
      const label = window.__AC2_FLOAT_MODE ? '全局浮窗' : (VIEW_LABEL[mode] || '展开窗口组件');
      viewBtn.title = tr('切换显示模式') + '：' + tr(label);
    }
  }
  if (viewBtn && viewMenu) {
    viewBtn.addEventListener('click', e => {
      e.preventDefault();
      e.stopPropagation();
      const open = viewMenu.classList.toggle('hidden') === false;
      viewBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) paintViewMenu();
      if (idleDimmed) wakeFromIdle();
    });
    viewMenu.addEventListener('click', e => {
      const item = e.target.closest('.pf-view-item');
      if (!item) return;
      e.preventDefault();
      e.stopPropagation();
      const mode = item.dataset.playview;
      closeViewMenu();
      try {
        if (typeof App !== 'undefined' && App.setPlayViewMode) App.setPlayViewMode(mode);
      } catch (_) {}
      paintViewMenu();
    });
    viewBtn.addEventListener('pointerdown', e => e.stopPropagation());
    viewMenu.addEventListener('pointerdown', e => e.stopPropagation());
    document.addEventListener('pointerdown', e => {
      if (viewMenu.classList.contains('hidden')) return;
      if (e.target.closest('#pf-view-menu, #pf-view')) return;
      closeViewMenu();
    }, true);
    document.addEventListener('ac2:playview', () => paintViewMenu());
  }
  paintViewMenu();

  Player.onMeta(() => { renderMeta(); renderState(); });

  /* 只有播放管理内部的第一次操作会重置 10 秒倒计时；如果是淡化锁定状态，
     任意一次点击/滑动都只负责唤醒，并吞掉本次 click，避免误触按钮。 */
  /* 只有播放管理内部的交互才唤醒/重置倒计时；其它模块的操作完全放行，
     不会打断淡出，也不会被吞事件。 */
  document.addEventListener('pointerdown', e => {
    if (!win.contains(e.target)) return;
    if (idleDimmed) {
      e.preventDefault();
      e.stopPropagation();
      wakeFromIdle();
      return;
    }
    armIdleTimer();
  }, true);
  document.addEventListener('keydown', e => {
    if (!win.contains(e.target)) return;
    if (idleDimmed) {
      e.preventDefault();
      e.stopPropagation();
      wakeFromIdle();
      return;
    }
    armIdleTimer();
  }, true);
  document.addEventListener('click', e => {
    if (Date.now() < wakeSuppressUntil && win.contains(e.target)) {
      e.preventDefault();
      e.stopPropagation();
    }
  }, true);

  fw.onToggle(open => {
    /* 播放管理打开时，元数据浮窗不再重复展示封面（样式 body.play-open 负责） */
    try { document.body.classList.toggle('play-open', !!open); } catch (_) {}
    if (open) {
      /* 上次停在专辑页且还在放同一首：直接回专辑页，不再默认弹回目录。 */
      if (restoreAlbumOnOpen) {
        restoreAlbumOnOpen = false;
        if (Player.current) { queueView = 'album'; albumCachePath = ''; albumCacheData = null; }
      }
      renderMeta(); paintQueueView(); renderQueue(); renderFavorites(); renderState(); paintSfState();
      clearInterval(timer);
      timer = setInterval(tick, 500);
      armIdleTimer();
    } else {
      clearInterval(timer);
      timer = 0;
      clearIdleTimer();
      closeViewMenu();
      wakeFromIdle();
      try { if (typeof Spectrum !== 'undefined' && Spectrum.setEmbedded) Spectrum.setEmbedded(false); } catch (_) {}
    }
  });

  /* 浮窗版布局：播放列表常驻（可点选切歌）+ 内嵌声谱，
     不再走 showSpectrum()（那会把列表收起、只剩声谱）。 */
  function showFloatLayout() {
    queueCollapsed = false;
    sfCollapsed = false;  // 浮窗版：播放列表 + 内嵌声谱同时可见
    // 上次停在专辑页就继续停在专辑页；其余情况回目录（默认入口）。
    if (restoreAlbumOnOpen && Player.current) {
      restoreAlbumOnOpen = false;
      queueView = 'album';
      albumCachePath = ''; albumCacheData = null;
    } else {
      queueView = 'browse';
    }
    // 不写 Store：浮窗和主页面共用同一个 localStorage，写这里会把主页面
    // 的“列表收起/声谱展开”偏好改掉，回到 App 就会自动弹出声谱。
    paintQueueState();
    paintSfState();
    if (typeof Spectrum !== 'undefined' && Spectrum.setMode) {
      try { Spectrum.setMode('waterfall'); } catch (_) {}
    }
    setModeButtonState();
  }
  if (window.__AC2_FLOAT_MODE) setTimeout(showFloatLayout, 300);

  document.addEventListener('ac2:queue-changed', () => {
    // 专辑是当前曲目的详情入口，不随队列变化自动跳到专辑页。
    renderQueue();
  });
  document.addEventListener('ac2:fav-changed', renderFavorites);
  document.addEventListener('ac2:browse-changed', () => { renderQueue(); renderFavorites(); });

  if (qEl && typeof Memo !== 'undefined') Memo.bindScroll(qEl, queueMemoKey);
  paintQueueState();
  paintQueueView();
  paintSfState();
  setModeButtonState();
  renderMeta();
  renderQueue();
  renderFavorites();
  renderState();
  return Object.assign(fw, {
    back, canBack,
    wakeIdle: () => { if (idleDimmed) wakeFromIdle(); },
    showSpectrum,
    showFloatLayout,
    startLive: () => {
      renderMeta(); paintQueueView(); renderQueue(); renderFavorites(); renderState(); paintSfState();
      clearInterval(timer);
      timer = setInterval(tick, 500);
    },
    refresh: () => { renderMeta(); paintQueueView(); renderQueue(); renderFavorites(); renderState(); paintQueueState(); paintSfState(); setModeButtonState(); paintViewMenu(); }
  });
}
