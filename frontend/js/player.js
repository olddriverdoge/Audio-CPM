/* ---------------- Player（网页内播放，后端 Range 流） ---------------- */
const Player = (() => {
  const audio = document.getElementById('audio-el');
  const bar = document.getElementById('player-bar');
  const barMainWrap = document.getElementById('pb-main-wrap');
  const barMain = document.getElementById('pb-main');
  const barPeek = document.getElementById('pb-swipe-peek');
  const btnToggle = document.getElementById('pb-toggle');
  const seek = document.getElementById('pb-seek');
  const curEl = document.getElementById('pb-cur');
  const durEl = document.getElementById('pb-dur');
  const titleEl = document.getElementById('pb-title');
  const metaEl = document.getElementById('pb-meta');
  const vol = document.getElementById('pb-vol');
  const coverEl = document.getElementById('pb-cover');
  const coverImg = document.createElement('img');
  const waveBase = document.getElementById('pb-wave-base');
  const waveHi = document.getElementById('pb-wave-hi');
  let cur = '';
  let curWave = '';
  let curWavePath = '';
  let curInfo = null;
  /* 曲库/文件管理里同一条目可能带或不带 local: 前缀，比较/高亮必须统一规范化。 */
  function pathKey(p) { return String(p || '').replace(/^local:/, ''); }
  const metaSubs = [];
  coverImg.alt = '';
  coverImg.addEventListener('load', () => coverEl.classList.add('on'));
  coverImg.addEventListener('error', () => {
    coverEl.classList.remove('on');
    coverImg.removeAttribute('src');
  });
  coverEl.appendChild(coverImg);
  let seeking = false;
  let hifi = false, hifiPlaying = false, hifiPos = 0, hifiDur = 0, hifiTimer = 0;
  let hifiWantPlay = false;  // 原生播放意图（playWhenReady）：缓冲中也是 true，按钮与暂停判定以它为准
  let openSeq = 0;           // 起播序号：在途 open 的迟到回调不得覆盖用户随后点的暂停/切歌
  let userPaused = false;    // 用户明确暂停意图：切前后台/进度条定位不得擅自续播
  let pauseHoldUntil = 0;    // 暂停后 1.5s 保护窗：发现原生未停立即补发暂停，绝不让它继续响
  let wasPlaying = false;
  let hifiEndedPath = '';
  /* 原生 ExoPlayer 队列（浮窗里选曲用；主页面仍以当前目录为队列） */
  let remoteQueue = [], remoteIndex = 0, remoteQueueTimer = 0;
  /* 点击文件行时带了比例但时长未知：等原生返回 durationMs 后补一次 seek */
  let pendingRatio = 0;
  let reportedError = '';
  let handledErrSeq = 0;          // 已处理的 ExoPlayer errorSeq：每个原生错误只处理一次
  let handlingNativeErr = false;  // 正在执行“停原生→回退网页”流程，避免重入
  let resumeSeq = 0;              // 恢复播放代次：迟到的 resume 回调不得覆盖随后的暂停
  let localCmdAtMs = 0;           // 本 WebView 最近一次本地播放/暂停意图时间（过滤自己旧指令的回声）
  let lastNativeIntentAtMs = 0;   // 已消费的原生 userIntentAtMs（单调递增，绝不回退）
  let nativeIntentInit = false;
  let lastHoldPauseAt = 0;
  let webPauseGuardUntil = 0;     // 代码主动停网页 <audio> 的保护窗（区分代码停与系统外部暂停）

  function reportPlaybackError(err) {
    if (!err || err === reportedError) return;
    reportedError = err;
    // 单首文件解码错误只记日志，绝不永久置 __ac2HifiBroken（以前一首坏歌导致整次会话所有 FLAC 都退回网页、频谱失效）。
    window.__ac2LastHifiError = String(err);
    Utils.log('err', '播放错误: ' + err, 'workbench');
  }

  function pauseWebSilently() {
    // audio 'pause' 事件是异步派发的，用时间窗忽略本次代码触发的 pause 事件；
    // 慢手机/切歌 await 后端 stop 时事件派发可能超过 450ms，放宽到 1500ms 防误判为用户主动暂停。
    webPauseGuardUntil = Date.now() + 1500;
    try { audio.pause(); } catch (_) {}
  }

  // 客户端控制指令串行链：open/queue/resume/seek/stop 严格按调用顺序发到后端。
  // pause 不进这条链排队（不被慢 open 拖住），直接发送并由 Java intentEpoch 拦截过期 play。
  let ctrlChain = Promise.resolve();
  function enqueueCtrl(fn) {
    const run = ctrlChain.then(() => fn(), () => fn());
    ctrlChain = run.then(() => {}, () => {});
    return run;
  }
  function sendPauseCmd() {
    try { if (typeof Api !== 'undefined' && Api.playbackPause) return Api.playbackPause(); } catch (_) {}
    return Promise.resolve();
  }

  /**
   * 跨入口、跨 WebView 播放意图同步：
   * 原生 ExoPlayer 把每次用户级 play/pause（通知栏、锁屏、蓝牙耳机、系统浮窗、主页面）记录为单调递增的
   * userIntentAtMs（设备墙钟毫秒）。本页读到比上次更新且晚于本页最近本地操作的时间戳时，就把它当作
   * 权威用户意图：外部点了暂停就置 userPaused=true（任何回前台/错误兜底都不再自动放），外部点了播放
   * 就撤掉 userPaused 并接管到原生通道（绝不另起网页 <audio> 造成双路同时发声）。
   */
  function syncExternalIntent(s) {
    if (!s || typeof s !== 'object') return;
    const iat = Number(s.userIntentAtMs) || 0;
    if (!nativeIntentInit) {
      nativeIntentInit = true;
      lastNativeIntentAtMs = iat;
      return;
    }
    if (iat <= lastNativeIntentAtMs) return;
    lastNativeIntentAtMs = iat;
    if (iat < localCmdAtMs - 30) return; // 本页先前指令的迟到回声，忽略
    localCmdAtMs = Math.max(localCmdAtMs, iat);
    const want = (typeof s.playWhenReady === 'boolean') ? s.playWhenReady : !!s.playing;
    if (want) {
      userPaused = false;
      pauseHoldUntil = 0;
      if (!hifi) {
        hifi = true;
        hifiPos = Number(s.positionMs) || 0;
        hifiDur = Number(s.durationMs) || 0;
        pauseWebSilently();
        try { audio.removeAttribute('src'); audio.load(); } catch (_) {}
        const np = s.path ? ('local:' + s.path) : cur;
        if (np && pathKey(np) !== pathKey(cur)) { cur = null; adoptNative(np); }
        startHifiPoll();
      }
    } else {
      userPaused = true;
      wasPlaying = false;
      openSeq++;
      resumeSeq++;
      pauseHoldUntil = Date.now() + 1200;
      hifiPlaying = false;
      hifiWantPlay = false;
      pauseWebSilently();
      setToggle(false);
      paintButtons(cur);
      syncMediaState(false);
    }
  }

  function fmt(t) {
    if (!isFinite(t) || t < 0) t = 0;
    t = Math.floor(t);
    return Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0');
  }
  const ICONS = {'play': '<svg viewBox="0 0 24 24" aria-hidden="true"><polygon points="6,3 20,12 6,21"/></svg>', 'pause': '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>', 'stop': '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="5" width="14" height="14"/></svg>', 'prev': '<svg viewBox="0 0 24 24" aria-hidden="true"><polygon points="19,4 9,12 19,20"/><rect x="4" y="4" width="3" height="16"/></svg>', 'next': '<svg viewBox="0 0 24 24" aria-hidden="true"><polygon points="5,4 15,12 5,20"/><rect x="17" y="4" width="3" height="16"/></svg>'};
  function setToggle(playing) { btnToggle.innerHTML = playing ? ICONS.pause : ICONS.play; }
  function hifiAvailable() {
    if (window.__ac2HifiBroken) return false;   // 本会话已确认 HiFi 起不来，别再反复失败
    try {
      const r = (typeof Sources !== 'undefined') ? Sources.currentRoot() : null;
      return !!(r && r.caps && r.caps.indexOf('hifi_play') >= 0);
    } catch (_) { return false; }
  }
  /* ExoPlayer/Media3 不支持 AIFF 容器。把 .aif 交给原生会触发 onPlayerError，
     而 reportPlaybackError 会把 __ac2HifiBroken 永久置位——此后整个会话所有格式
     都静默退回网页播放，频谱/声谱也全部消失（真机现象：播完 AIF 后再没频谱）。
     所以 AIF 一律不进 HiFi，直接走网页 <audio> + /api/stream 的 WAV 中间态。 */
  function hifiCanOpen(path) {
    const p = String(path || '').toLowerCase();
    return !(p.endsWith('.aif') || p.endsWith('.aiff') || p.endsWith('.aifc'));
  }
  function stopHifiPoll() {
    if (hifiTimer) { clearInterval(hifiTimer); hifiTimer = 0; }
    if (remoteQueueTimer) { clearInterval(remoteQueueTimer); remoteQueueTimer = 0; }
  }
  /** 原生播放器切歌后，把界面同步到新曲目（不重新发起播放）。 */
  function adoptNative(p) {
    if (!p || p === cur) return;
    cur = p;
    try { if (typeof Spectrum !== 'undefined') Spectrum.onTrackChange(); } catch (_) {}
    /* 单一输出通道：原生接管后网页那路彻底释放，避免两路同时出声 */
    pauseWebSilently();
    try { audio.removeAttribute('src'); } catch (_) {}
    try { audio.load(); } catch (_) {}
    titleEl.textContent = Utils.basename(p);
    titleEl.title = p;
    if (metaEl) metaEl.textContent = '';
    curInfo = {title: Utils.basename(p), artist: '', composer: '', album: ''};
    notifyMeta();
    applyMeta(p);
    setCover(p);
    setWave(p);
    paintRows();
    try { syncBar(); } catch (_) {}
    // 原生队列切歌同步只刷新界面信息（含自动切歌、通知栏切歌），一律 quiet，禁止弹出播放管理窗口抢占当前 focusMod。
    try { if (typeof App !== 'undefined' && App.onPlayed) App.onPlayed(p, {quiet: true}); } catch (_) {}
    refreshRemoteQueue();
  }

  async function refreshRemoteQueue() {
    try {
      const q = await Api.playbackQueueList();
      if (q && q.ok && Array.isArray(q.paths)) {
        const sig = remoteQueue.join('|') + '#' + remoteIndex;
        remoteQueue = q.paths.slice();
        remoteIndex = Number(q.index) || 0;
        if (sig !== remoteQueue.join('|') + '#' + remoteIndex) {
          document.dispatchEvent(new CustomEvent('ac2:queue-changed'));
        }
      }
    } catch (_) {}
  }

  function paintNativeProgress() {
    const d = hifiDur / 1000, p = hifiPos / 1000;
    if (d > 0) { seek.max = String(d); durEl.textContent = fmt(d); }
    if (!seeking) { seek.value = String(p); curEl.textContent = fmt(p); }
    setPct(d > 0 ? p / d * 100 : 0);
  }

  async function handleNativePlaybackError(err) {
    if (handlingNativeErr) return;
    handlingNativeErr = true;
    try {
      reportPlaybackError(err);
      const fallbackPath = cur;
      const resumeSec = hifiPos / 1000;
      // 关键顺序：先把原生 ExoPlayer 停干净，确认停稳后再决定是否回退网页 <audio>。
      // 旧逻辑不停原生直接 audio.play()，原生若仍在解码就是两路同时混音（听起来重音/一卡一卡）。
      try { if (typeof Api !== 'undefined' && Api.playbackStop) await Api.playbackStop(); } catch (_) {}
      hifi = false;
      hifiPlaying = false;
      hifiWantPlay = false;
      stopHifiPoll();
      pauseWebSilently();
      try { audio.removeAttribute('src'); audio.load(); } catch (_) {}
      const stillWant = !userPaused && Date.now() >= pauseHoldUntil
        && !!fallbackPath && cur === fallbackPath;
      if (stillWant) {
        Utils.log('warn', '原生播放中断，已停原生并回退网页单路播放（不影响后续 HiFi）');
        audio.src = '/api/stream?path=' + encodeURIComponent(fallbackPath);
        if (resumeSec > 1) {
          audio.addEventListener('loadedmetadata', () => {
            try {
              if (!userPaused && isFinite(audio.duration)) {
                audio.currentTime = Math.min(resumeSec, Math.max(0, audio.duration - 0.5));
              }
            } catch (_) {}
          }, { once: true });
        }
        show();
        try {
          await audio.play();
          setToggle(true); paintButtons(cur);
        } catch (_) {
          setToggle(false); paintButtons(cur);
        }
      } else {
        setToggle(false);
        paintButtons(cur);
        syncMediaState(false);
      }
    } finally {
      handlingNativeErr = false;
    }
  }

  function startHifiPoll() {
    stopHifiPoll();
    if (!remoteQueueTimer) {
      refreshRemoteQueue();
      remoteQueueTimer = setInterval(refreshRemoteQueue, 4000);
    }
    let pollBusy = false;
    hifiTimer = setInterval(async () => {
      if (!hifi || pollBusy) return;
      pollBusy = true;
      try {
        const s = await Api.playbackState();
        if (!s || !s.ok) return;
        syncExternalIntent(s);
        hifiPos = Number(s.positionMs) || 0;
        hifiDur = Number(s.durationMs) || 0;
        if (pendingRatio > 0 && hifiDur > 0 && !userPaused) {
          const ms = Math.round(pendingRatio * hifiDur);
          pendingRatio = 0;
          enqueueCtrl(() => Api.playbackSeek(ms)).catch(() => {});
        }
        if (s.error && Number(s.errorSeq || 0) > 0 && Number(s.errorSeq) !== handledErrSeq) {
          handledErrSeq = Number(s.errorSeq);
          handleNativePlaybackError(s.error);
          return;
        }
        if (userPaused) {
          // 用户明确暂停期间：保护窗内若发现原生仍想播立即补停（节流 400ms），
          // 保护窗外也绝不把 hifiPlaying/hifiWantPlay 覆盖成 true。
          if (Date.now() < pauseHoldUntil && (s.playing || s.playWhenReady)) {
            const now = Date.now();
            if (now - lastHoldPauseAt > 400) { lastHoldPauseAt = now; sendPauseCmd().catch(() => {}); }
          }
          hifiPlaying = false;
          hifiWantPlay = false;
        } else {
          hifiPlaying = !!s.playing;
          hifiWantPlay = (typeof s.playWhenReady === 'boolean') ? s.playWhenReady : hifiPlaying;
        }
        // ExoPlayer STATE_ENDED=4：原生队列真正播完进入 ENDED。
        // 不限定 playMode==='order'：App.autoplayNext 内部自己会区分顺序/列表循环/随机/单曲循环，
        // 统一委托它能保证即使原生队列因单首回退等原因只给了一首，也能继续推进到下一首而不是卡死不动。
        const ended = Number(s.playbackState) === 4;
        if (ended && s.path) {
          const ref = 'local:' + s.path;
          if (s.path && pathKey(ref) !== pathKey(cur)) adoptNative(ref);
          if (hifiEndedPath !== ref) {
            hifiEndedPath = ref;
            if (typeof App !== 'undefined' && App.autoplayNext && !userPaused) {
              setTimeout(() => {
                try { if (!userPaused && !hifiPlaying) App.autoplayNext(); } catch (_) {}
              }, 120);
            }
          }
        } else {
          // 离开 ENDED（例如用户重播最后一首、seek、重新起播）立即复位，避免最后一首第二次播完不再触发跨目录
          hifiEndedPath = '';
        }
        // seek 后恢复由真实播放状态驱动（替代频谱模块里的定时盲试）
        if (hifiPlaying && typeof Spectrum !== 'undefined' && Spectrum.isWaitingResume
            && Spectrum.isWaitingResume()) {
          try { Spectrum.resumeStream(); } catch (_) {}
        }
        // 原生队列自动下一首后，前端要跟着换标题/封面/波形
        if (s.path) {
          const ref = 'local:' + s.path;
          if (pathKey(ref) !== pathKey(cur)) adoptNative(ref);
        }
        paintNativeProgress();
        setToggle(!userPaused && (hifiWantPlay || hifiPlaying));
        paintButtons(cur);
      } catch (_) {} finally {
        pollBusy = false;
      }
    }, 250);
  }
  function syncMediaState(playing) {
    try { if ('mediaSession' in navigator) navigator.mediaSession.playbackState = playing ? 'playing' : 'paused'; }
    catch (_) {}
  }
  // 行内/磁贴播放按钮：当前曲目在播时显示 ⏸，其余 ▶（避免"点了没反应"的错觉）
  function paintButtons(path) {
    const on = !!path && !!cur && (hifi ? hifiPlaying : !audio.paused);
    document.querySelectorAll('[data-act="play"]').forEach(b => {
      const row = b.closest('[data-path]');
      const active = !!(row && path && pathKey(row.dataset.path) === pathKey(path)) && on;
      const state = active ? 'on' : 'off';
      if (b.dataset.state === state) return;
      b.dataset.state = state;
      b.innerHTML = active ? ICONS.pause : ICONS.play;
      b.title = active ? '暂停' : '播放';
    });
  }
  // 播放条封面：有内嵌封面则显示，没有则保留占位图（♪）
  function setCover(path) {
    coverEl.classList.remove('on');
    coverEl.title = path ? '所在文件封面' : '暂无封面';
    if (!path || String(path).indexOf('dav:') === 0) { coverImg.removeAttribute('src'); return; }
    coverImg.src = Api.thumbUrl(path, 96);
  }
  // 读取标签后填充播放条的标题 / 专辑 / 艺术家，并同步媒体通知
  function applyMeta(path) {
    Api.probe(path).then(d => {
      if (cur !== path || !d) return;
      const t = d.tags || {};
      const title = String(t.title || '').trim() || Utils.basename(path);
      const artist = String(t.artist || t.album_artist || '').trim();
      const composer = String(t.composer || '').trim();
      const album = String(t.album || '').trim();
      curInfo = {title, artist: artist || composer, composer, album,
        audio: (d && d.audio) ? d.audio : null};
      if (titleEl) { titleEl.textContent = title; titleEl.title = path; }
      if (metaEl) {
        const sub = [artist || composer, album].filter(Boolean).join(' · ');
        metaEl.textContent = sub || '—';
        metaEl.title = [artist, composer, album].filter(Boolean).join(' / ');
      }
      updateMediaSession(path, {title, artist, album, composer}, d.has_cover);
      // HiFi 原生通知栏优先用这里的标签：FLAC 的 composer 在部分 ROM 上
      // MediaMetadataRetriever 读不到，前端 probe 能稳定拿到。
      if (hifiAvailable() && String(path).indexOf('dav:') !== 0) {
        try { Api.playbackMeta(path, {title, artist, composer, album}).catch(() => {}); } catch (_) {}
      }
      notifyMeta();
    }).catch(() => {});
  }
  function notifyMeta() {
    const info = curInfo ? Object.assign({}, curInfo) : null;
    for (const cb of metaSubs) { try { cb(cur, info); } catch (_) {} }
  }
  function onMeta(cb) { if (typeof cb === 'function') metaSubs.push(cb); }
  function clearWebMediaSession() {
    // HiFi 播放走原生 MediaSession，WebView 的 navigator.mediaSession
    // 不能再挂一份 metadata，否则系统媒体卡片可能选到 WebView 这一路，
    // 表现就是通知栏状态和 app 内部不一致、按钮也控制不到 ExoPlayer。
    try {
      if ('mediaSession' in navigator) {
        navigator.mediaSession.metadata = null;
        navigator.mediaSession.playbackState = 'none';
      }
    } catch (_) {}
  }
  function updateMediaSession(path, tags, hasCover) {
    if (hifi) { clearWebMediaSession(); return; }
    if (!('mediaSession' in navigator) || !window.MediaMetadata) return;
    try {
      const art = [];
      if (hasCover) {
        try { art.push({src: new URL(Api.coverUrl(path), location.href).href, type: 'image/jpeg'}); } catch (_) {}
      }
      navigator.mediaSession.metadata = new window.MediaMetadata({
        title: tags.title || Utils.basename(path),
        artist: [tags.artist, tags.composer].filter(Boolean).join(' / '),
        album: tags.album || '',
        artwork: art
      });
    } catch (_) {}
  }
  // 当前进度百分比（0~100）
  function pct() {
    if (hifi && hifiDur > 0) return Math.max(0, Math.min(100, hifiPos / hifiDur * 100));
    const d = audio.duration;
    if (!isFinite(d) || d <= 0) return 0;
    return Math.max(0, Math.min(100, (audio.currentTime || 0) / d * 100));
  }
  function clipCss(p) { return 'inset(0 ' + (100 - p).toFixed(2) + '% 0 0)'; }
  // 同步“已播放段”裁剪：播放条 + 列表行内波形
  function setPct(p) {
    p = Math.max(0, Math.min(100, Number(p) || 0));
    if (waveHi) waveHi.style.clipPath = clipCss(p);
    const waveBox = document.getElementById('pb-wave');
    if (waveBox) waveBox.style.setProperty('--pb-pct', p.toFixed(2) + '%');
    document.querySelectorAll('.row-wave .rw-hi').forEach(el => { el.style.clipPath = clipCss(p); });
  }
  function isGrid() {
    try { return !!(typeof App !== 'undefined' && App.isGridView && App.isGridView()); }
    catch (_) { return false; }
  }
  // 底部播放条按「播放管理 → 显示模式」决定是否出现：
  // bar-title = 底部简约纯标题；bar-wave = 底部波形图；window = 只在展开窗口组件里显示。
  function playViewMode() {
    try { return (typeof App !== 'undefined' && App.playViewMode) ? App.playViewMode() : 'window'; }
    catch (_) { return 'window'; }
  }
  function syncBar() {
    const mode = playViewMode();
    const isBar = (mode === 'bar-title' || mode === 'bar-wave') && !!cur && !window.__AC2_FLOAT_MODE;
    bar.classList.toggle('hidden', !isBar);
    bar.classList.toggle('mini-title', mode === 'bar-title');
    document.body.classList.toggle('has-player', isBar);
  }
  async function setWave(path) {
    curWave = '';
    curWavePath = '';
    waveBase.removeAttribute('src');
    waveHi.removeAttribute('src');
    setPct(0);
    const waveBox = document.getElementById('pb-wave');
    const isDav = String(path || '').indexOf('dav:') === 0;
    if (waveBox) waveBox.classList.toggle('time-only', isDav);
    if (!path) return;
    // WebDAV 不请求波形（也不画占位），进度条用时间/range
    if (isDav) { paintRows(); return; }
    const url = await Wave.get(path);
    if (!url || pathKey(cur) !== pathKey(path)) return;
    curWave = url;
    curWavePath = path;
    waveBase.src = url;
    waveHi.src = url;
    setPct(pct());
    paintRows();
  }
  // 列表视图：给正在播放的行铺虚化波形背景（每次重渲染后要重画）
  function paintRows() {
    const active = pathKey(cur);
    document.querySelectorAll('.row-wave').forEach(n => n.remove());
    document.querySelectorAll('.item.file.playing,.lib-row.playing').forEach(n => n.classList.remove('playing'));
    document.querySelectorAll('.lib-row[data-path]').forEach(n => {
      n.classList.toggle('on', !!active && pathKey(n.dataset.path) === active);
    });
    paintButtons(cur);
    if (!cur || !curWave || !curWavePath || pathKey(curWavePath) !== active) return;
    /* 文件管理列表与曲库列表共用同一套播放行波形：正在播放的行铺虚化波形，
       已播放段由 setPct() 统一裁剪同一个 .rw-hi。 */
    document.querySelectorAll('.item.file[data-path], .lib-row[data-path]').forEach(row => {
      if (pathKey(row.dataset.path) !== active) return;
      const box = document.createElement('div');
      box.className = 'row-wave';
      box.innerHTML = '<img class="rw-base" alt=""><img class="rw-hi" alt="">';
      box.querySelectorAll('img').forEach(img => { img.src = curWave; });
      row.insertBefore(box, row.firstChild);
      row.classList.add('playing');
    });
    setPct(pct());
  }
  function show() {
    syncBar();
  }
  function close() {
    openSeq++;
    resumeSeq++;
    userPaused = true;
    localCmdAtMs = Date.now();
    wasPlaying = false;
    pauseHoldUntil = Date.now() + 2500;
    // 无条件停原生与网页两路（即使前端 hifi 标志已错位，也绝不让后台继续出声）
    try { if (typeof Api !== 'undefined' && Api.playbackStop) enqueueCtrl(() => Api.playbackStop()).catch(() => {}); } catch (_) {}
    hifi = false; hifiPlaying = false; hifiWantPlay = false; stopHifiPoll();
    pauseWebSilently();
    audio.removeAttribute('src');
    try { audio.load(); } catch (_) {}
    cur = '';
    curWave = '';
    curWavePath = '';
    waveBase.removeAttribute('src');
    waveHi.removeAttribute('src');
    setPct(0);
    paintRows();
    syncBar();
    titleEl.textContent = '未在播放';
    if (metaEl) { metaEl.textContent = ''; metaEl.title = ''; }
    curInfo = null;
    notifyMeta();
    clearWebMediaSession();
    setToggle(false);
    setCover('');
    paintButtons('');
  }
  async function open(path, startRatio, opts) {
    if (!path) throw new Error('空路径');
    const ctxPaths = (opts && Array.isArray(opts.contextPaths)) ? opts.contextPaths : null;
    try { if (typeof App !== 'undefined' && App.rememberSessionQueue) App.rememberSessionQueue(path, ctxPaths); } catch (_) {}
    const seq = ++openSeq;
    resumeSeq++;
    userPaused = false;
    localCmdAtMs = Date.now();
    pauseHoldUntil = 0;
    const ratio = Math.max(0, Math.min(0.999, Number(startRatio) || 0));
    cur = path;
    hifiEndedPath = '';
    /* 先立即清掉上一首的 .on/.playing/波形，别等原生 open 返回；
       否则切歌悬停瞬间会看到两首同时高亮。 */
    try { paintRows(); } catch (_) {}
    try { if (typeof Spectrum !== 'undefined') Spectrum.onTrackChange(); } catch (_) {}
    // 切歌前先停掉 WebView 那一路，避免 HiFi 与网页播放同时出声（爆音/叠音）
    pauseWebSilently();
    titleEl.textContent = Utils.basename(path);
    titleEl.title = path;
    if (metaEl) metaEl.textContent = '';
    curInfo = {title: Utils.basename(path), artist: '', composer: '', album: ''};
    notifyMeta();
    applyMeta(path);
    setCover(path);
    if (hifiAvailable() && String(path).indexOf('dav:') !== 0 && hifiCanOpen(path)) {
      try {
        // “点文件行 = 从点击位置起播”：时长来自波形接口缓存的 durationMs，
        // 已知则直接换算 startMs 交给原生；未知则先记比例，等 state 回 duration 再 seek。
        const durMs = (typeof Wave !== 'undefined' && Wave.durationMs) ? Wave.durationMs(path) : 0;
        const startMs = (durMs > 0 && ratio > 0) ? Math.round(ratio * durMs) : 0;
        pendingRatio = (startMs > 0 || ratio <= 0) ? 0 : ratio;
        const q = (typeof App !== 'undefined' && App.hifiQueue) ? App.hifiQueue(path, ctxPaths) : null;
        const r = (q && q.paths && q.paths.length >= 1)
          ? await enqueueCtrl(() => (seq !== openSeq || userPaused) ? null : Api.playbackQueue(q.paths, q.index, startMs))
          : await enqueueCtrl(() => (seq !== openSeq || userPaused) ? null : Api.playbackOpen(path, startMs, 0, 0, 0));
        if (!r) {
          // 在排队期间用户已点了暂停或切了别的歌：本请求根本未发给原生，直接退出。
          if (userPaused || seq !== openSeq) { setToggle(false); paintButtons(cur); return false; }
          return false;
        }
        if (seq !== openSeq || userPaused) {
          // 请求发出后用户已点暂停：撤掉刚起来的原生播放，绝不让迟到的响应把歌放出来
          sendPauseCmd().catch(() => {});
          hifi = false; hifiPlaying = false; hifiWantPlay = false;
          setToggle(false); paintButtons(cur);
          return false;
        }
        if (r && r.ok) {
          hifi = true; hifiPlaying = true; hifiWantPlay = true; hifiPos = 0; hifiDur = 0;
          clearWebMediaSession();
          /* 单一输出通道：原生 ExoPlayer(AAudio) 与网页 <audio> 是两条独立音频通路，
             AudioFlinger 会把它们混音后同时出声，系统不做互斥。这里必须把网页那路
             彻底停掉并释放 MediaPlayer，只 pause 不清 src 仍可能残留解码器。 */
          pauseWebSilently();
          try { audio.removeAttribute('src'); } catch (_) {}
          try { audio.load(); } catch (_) {}
          try { if (typeof App !== 'undefined' && App.applyPlayMode) App.applyPlayMode(); } catch (_) {}
          setWave(path); paintRows(); show(); startHifiPoll(); setToggle(true);
          return;
        }
        // 失败不静默：写日志 + 一次性提示，便于真机排查（否则只会"悄悄退回网页播放"）
        const why = (r && (r.error || r.message)) || 'unknown';
        if (String(why) === 'not_supported') window.__ac2HifiBroken = true;
        // 若失败原因可能是原生已起流但响应超时，先确保停掉原生，杜绝后面两路同时放
        try { await enqueueCtrl(() => Api.playbackStop ? Api.playbackStop() : null); } catch (_) {}
        Utils.log('warn', 'HiFi 打开失败，已回退网页播放: ' + why);
        if (!window.__ac2HifiWarned) {
          window.__ac2HifiWarned = true;
          Utils.toast('HiFi 未启用，已回退网页播放：' + why, 'warn');
        }
      } catch (e) {
        Utils.log('warn', 'HiFi 打开异常，已回退网页播放: ' + (e && e.message || e));
      }
    }
    hifi = false;
    stopHifiPoll();            // 不再轮询原生状态（否则 hifiTimer 空转）
    pendingRatio = 0;          // 回退网页播放：比例由 audio.currentTime 处理
    /* 单一输出通道：只要这一首走网页 <audio>（AIF、dav、HiFi 未启用/失败），
       原生 ExoPlayer 必须停掉。原来只在 dav 分支停，导致“HiFi 曲目 → AIF”时
       ExoPlayer 还在放上一首，两路同时出声。系统不会替你互斥，必须显式停；
       这里 await 一下，确保停干净后再起网页音频，避免几十毫秒的叠音。 */
    try { if (typeof Api !== 'undefined' && Api.playbackStop) await enqueueCtrl(() => Api.playbackStop()); } catch (_) {}
    if (seq !== openSeq || userPaused) { setToggle(false); paintButtons(cur); return false; }
    setWave(path);
    paintRows();
    audio.src = '/api/stream?path=' + encodeURIComponent(path);
    show();
    seek.value = '0';
    curEl.textContent = '0:00';
    durEl.textContent = '0:00';
    seek.max = '0';
    // 一次点击就落到点击位置：元数据就绪后按比例跳转
    if (ratio > 0) {
      const applySeek = () => {
        const d = audio.duration;
        if (isFinite(d) && d > 0) {
          audio.currentTime = ratio * d;
          setPct(ratio * 100);
          seek.value = String(audio.currentTime);
          curEl.textContent = fmt(audio.currentTime);
        }
      };
      audio.addEventListener('loadedmetadata', applySeek, { once: true });
      applySeek();
    }
    try {
      if (seq !== openSeq || userPaused) { setToggle(false); return false; }
      await audio.play();
      if (seq !== openSeq || userPaused) { pauseWebSilently(); setToggle(false); return false; }
      setToggle(true);
    } catch (e) {
      setToggle(false);
      if (seq !== openSeq || userPaused) return false;
      throw new Error('浏览器无法播放该格式，或需要先点击页面再播放');
    }
    if ('mediaSession' in navigator && window.MediaMetadata) {
      try {
        navigator.mediaSession.setActionHandler('play', () => {
          userPaused = false;
          if (hifi) { toggle(); } else { audio.play().catch(() => {}); }
        });
        navigator.mediaSession.setActionHandler('pause', () => pause());
        navigator.mediaSession.setActionHandler('seekto', d => {
          if (d && typeof d.seekTime === 'number') audio.currentTime = d.seekTime;
        });
        // 通知栏 / 锁屏的上一首·下一首（后台播放时可用）
        try {
          navigator.mediaSession.setActionHandler('nexttrack', () => {
            if (typeof App !== 'undefined' && App.playNext) App.playNext();
          });
          navigator.mediaSession.setActionHandler('previoustrack', () => {
            audio.currentTime = 0;
          });
        } catch (_) {}
      } catch (_) {}
    }
    syncMediaState(true);
  }
  /* 播放管理面板用：位置/时长/播放状态/音量/重播 */
  function positionSec() { return hifi ? hifiPos / 1000 : (audio.currentTime || 0); }
  function durationSec() { return hifi ? (hifiDur > 0 ? hifiDur / 1000 : 0) : (isFinite(audio.duration) ? audio.duration : 0); }
  function isPlaying() { return hifi ? (!userPaused && (hifiPlaying || hifiWantPlay)) : !audio.paused; }
  function getVolume() {
    try { return Math.max(0, Math.min(1, Number(audio.volume))) || 0; } catch (_) { return 0; }
  }
  function setVolume(v) {
    const x = Math.max(0, Math.min(1, Number(v) || 0));
    try { audio.volume = x; } catch (_) {}
    if (vol) vol.value = String(x);
    try { if (typeof Api !== 'undefined' && Api.playbackVolume) Api.playbackVolume(x).catch(() => {}); } catch (_) {}
    try { document.dispatchEvent(new CustomEvent('ac2-volume', {detail:{volume:x}})); } catch (_) {}
  }
  function seekSec(t) {
    const d = durationSec();
    if (!(d > 0)) return;
    seekRatio(Math.max(0, Math.min(1, Number(t) / d)));
  }
  function replay() {
    const rs = ++resumeSeq;
    userPaused = false; pauseHoldUntil = 0;
    localCmdAtMs = Date.now();
    if (hifi) {
      hifiPlaying = true; hifiWantPlay = true;
      setToggle(true); paintButtons(cur);
      enqueueCtrl(() => Api.playbackSeek(0)).catch(() => {});
      enqueueCtrl(() => Api.playbackResume()).then(() => {
        if (rs !== resumeSeq || userPaused) sendPauseCmd().catch(() => {});
      }).catch(() => {});
      startHifiPoll();
      return;
    }
    try { audio.currentTime = 0; audio.play().catch(() => {}); } catch (_) {}
  }

  // 按横向比例跳转（整理页点击行/磁贴一步到位）
  function seekRatio(r) {
    const d = hifi ? hifiDur / 1000 : audio.duration;
    if (!isFinite(d) || d <= 0) return;
    const t = Math.max(0, Math.min(1, Number(r) || 0)) * d;
    if (hifi) {
      const ms = Math.round(t * 1000);
      enqueueCtrl(() => Api.playbackSeek(ms)).catch(() => {});
      hifiPos = ms; seek.value = String(t); curEl.textContent = fmt(t);
      setPct(d > 0 ? t / d * 100 : 0);
      return;
    }
    audio.currentTime = t;
    seek.value = String(t);
    curEl.textContent = fmt(t);
    setPct(d > 0 ? t / d * 100 : 0);
    // 拖动进度条只做定位：原本暂停就保持暂停，绝不把暂停的歌自动放起来
  }
  function pause() {
    // 取消一切在途 open / 队列切换 / resume 的后续起播动作
    openSeq++;
    resumeSeq++;
    userPaused = true;
    localCmdAtMs = Date.now();
    wasPlaying = false;
    pauseHoldUntil = Date.now() + 2500;
    hifiPlaying = false;
    hifiWantPlay = false;
    // 双路齐停：不依赖前端缓存的 hifi/cur 判断，两路通道全部发停，杜绝另一路后台继续响。
    // pause 请求立即发出（不排在慢 open 后面），迟到/乱序的 play 由 Java intentEpoch 拦截。
    pauseWebSilently();
    sendPauseCmd().catch(() => {});
    setToggle(false);
    paintButtons(cur);
    syncMediaState(false);
  }
  /* 从本机 HiFi 服务接管当前播放状态：全局浮窗是另一个页面，
     不能依赖主工作台页面“起播过”的内存状态；但也绝不覆盖本页明确的用户暂停意图。 */
  async function hydrateNative() {
    try {
      if (!Api.playbackState) return false;
      const s = await Api.playbackState();
      if (!s || !s.ok || !s.path) return false;
      syncExternalIntent(s);
      const want = (typeof s.playWhenReady === 'boolean') ? s.playWhenReady : !!s.playing;
      // 本页用户已明确暂停且保护窗未过：原生若还没停稳就补停，绝不撤销 userPaused 去跟着播
      if (userPaused) {
        if (s.playWhenReady || s.playing) {
          pauseHoldUntil = Math.max(pauseHoldUntil, Date.now() + 800);
          sendPauseCmd().catch(() => {});
        }
        hifiPlaying = false; hifiWantPlay = false;
        setToggle(false); paintButtons(cur);
        return false;
      }
      // 原生里只是一个已暂停残留的旧曲目时，不要劫持当前网页播放或切走状态
      if (!want && !s.playing) {
        if (hifi) {
          hifiPlaying = false; hifiWantPlay = false;
          setToggle(false); paintButtons(cur);
        }
        return false;
      }
      const ref = 'local:' + s.path;
      hifi = true;
      hifiPlaying = !!s.playing;
      hifiWantPlay = want;
      hifiPos = Number(s.positionMs) || 0;
      hifiDur = Number(s.durationMs) || 0;
      pauseHoldUntil = 0;
      pauseWebSilently();
      if (pathKey(cur) !== pathKey(ref)) { cur = null; adoptNative(ref); }
      startHifiPoll();
      await refreshRemoteQueue();
      setToggle(hifiPlaying || hifiWantPlay);
      if (hifiDur > 0) { seek.max = String(hifiDur / 1000); durEl.textContent = fmt(hifiDur / 1000); }
      seek.value = String(hifiPos / 1000);
      curEl.textContent = fmt(hifiPos / 1000);
      return true;
    } catch (_) { return false; }
  }

  async function playQueueIndex(i) {
    const idx = Number(i);
    if (!isFinite(idx) || idx < 0) return;
    const seq = ++openSeq;
    const rs = ++resumeSeq;
    userPaused = false; pauseHoldUntil = 0; localCmdAtMs = Date.now();
    try {
      /* 单一输出通道：切到原生队列前，先把网页那路停干净 */
      pauseWebSilently();
      try { audio.removeAttribute('src'); } catch (_) {}
      try { audio.load(); } catch (_) {}
      await enqueueCtrl(() => (seq !== openSeq || userPaused) ? null : Api.playbackQueuePlay(idx));
      if (seq !== openSeq || rs !== resumeSeq || userPaused) {
        sendPauseCmd().catch(() => {});
        return;
      }
      remoteIndex = idx;
      const path = remoteQueue[idx];
      if (path) { cur = null; adoptNative('local:' + path); }
      hifi = true;
      hifiPlaying = true; hifiWantPlay = true;
      setToggle(true);
      startHifiPoll();
    } catch (_) {}
  }

  function toggle() {
    if (!cur) return;
    if (hifi) {
      // 播放意图判断同时看 userPaused（含通知栏同步过来的暂停）：只要用户意图是暂停就恢复，否则暂停。
      if (userPaused || (!hifiWantPlay && !hifiPlaying)) {
        const rs = ++resumeSeq;
        userPaused = false;
        pauseHoldUntil = 0;
        localCmdAtMs = Date.now();
        hifiWantPlay = true;
        setToggle(true); paintButtons(cur);
        startHifiPoll();
        enqueueCtrl(() => Api.playbackResume()).then(() => {
          if (rs !== resumeSeq || userPaused) sendPauseCmd().catch(() => {});
        }).catch(() => {});
      } else {
        pause();
      }
      return;
    }
    if (audio.paused) {
      userPaused = false; localCmdAtMs = Date.now();
      audio.play().catch(() => {});
    } else pause();
  }
  function external() {
    if (cur) PlayMgr.playExternal(cur);
  }

  audio.addEventListener('loadedmetadata', () => {
    const d = audio.duration;
    if (isFinite(d) && d > 0) { seek.max = String(d); durEl.textContent = fmt(d); }
  });
  audio.addEventListener('durationchange', () => {
    const d = audio.duration;
    if (isFinite(d) && d > 0) { seek.max = String(d); durEl.textContent = fmt(d); }
  });
  audio.addEventListener('timeupdate', () => {
    if (seeking) return;
    seek.value = String(audio.currentTime || 0);
    curEl.textContent = fmt(audio.currentTime);
    setPct(pct());
  });
  audio.addEventListener('play', () => {
    // 单一输出通道保险丝：HiFi 模式下网页 <audio> 若因迟到回调漏出 play 事件，立即压停
    if (hifi) { pauseWebSilently(); return; }
    userPaused = false;
    setToggle(true); paintButtons(cur); syncMediaState(true);
  });
  audio.addEventListener('pause', () => {
    if (hifi) return;   // HiFi 模式下不由网页 audio 事件覆盖按钮状态
    setToggle(false); paintButtons(cur); syncMediaState(false);
    // 浏览器自然播到末尾时会先派 pause（此时 audio.ended=true）再派 ended：
    // 绝不能把这种自然结束 pause 当成外部主动暂停去置 userPaused=true，否则紧随的 ended 被拦截、列表永远不会连播下一首！
    if (audio.ended) return;
    // 非代码主动停的 pause（蓝牙耳机断开、系统媒体键、浏览器后台策略暂停）同样记入 userPaused，
    // 否则回前台 visibilitychange 会看到 wasPlaying=true && !userPaused 把歌又放出来。
    if (Date.now() >= webPauseGuardUntil && !userPaused && audio.getAttribute('src')) {
      userPaused = true;
      wasPlaying = false;
    }
  });
  audio.addEventListener('ended', () => {
    if (hifi) return;   // HiFi 模式下由原生队列推进，网页残留 ended 不得重复触发跳曲
    setToggle(false); paintButtons(cur);
    // 用户已暂停时绝不自动起下一首；正常自然播完走统一 autoplayNext（内部按 quiet 处理，不抢焦点）
    if (!userPaused && typeof App !== 'undefined' && App.autoplayNext) App.autoplayNext();
  });
  audio.addEventListener('error', () => {
    if (!cur) return;
    Utils.toast('网页播放失败：浏览器可能不支持该格式，可点 ↗ 用系统播放器', 'err');
    setToggle(false);
  });

  /* 切后台 / 切页签：浏览器若把播放暂停，回到前台自动续播（网页播放模式）。
     前提：切后台后用户没有在通知栏/系统媒体键手动暂停（userPaused 为 true 绝不自动续播）。 */
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      wasPlaying = !userPaused && !audio.paused && !!cur;
      stopHifiPoll();          // 熄屏期间别每 250ms 打一次 HTTP，回来时统一补一次
      return;
    }
    const wasHifi = !!hifi;
    if (wasHifi) {
      // 先同步拉一次状态，再恢复轮询：亮度回归时不会再堆一堆请求
      Api.playbackState().then(s => {
        if (s && s.ok) {
          syncExternalIntent(s); // 后台期间若在通知栏/耳机按过暂停或播放，在这里同步进 userPaused
          hifiPos = Number(s.positionMs) || 0;
          hifiDur = Number(s.durationMs) || 0;
          const want = (typeof s.playWhenReady === 'boolean') ? s.playWhenReady : !!s.playing;
          if (s.path && (want || s.playing || ('local:' + s.path) === cur)) {
            const ref = 'local:' + s.path;
            if (pathKey(ref) !== pathKey(cur) && !userPaused) adoptNative(ref);
          }
          if (userPaused) {
            if (Date.now() < pauseHoldUntil && (s.playing || want)) {
              sendPauseCmd().catch(() => {});
            }
            hifiPlaying = false; hifiWantPlay = false;
          } else {
            hifiPlaying = !!s.playing;
            hifiWantPlay = want;
          }
          paintNativeProgress();
          setToggle(!userPaused && (hifiWantPlay || hifiPlaying));
          paintButtons(cur);
        }
      }).catch(() => {});
      startHifiPoll();
    }
    // Visibility is not a user play command. A system/route pause must remain paused
    // until an explicit play action; never restart a stale web audio element here.
    wasPlaying = false;
  });

  seek.addEventListener('input', () => {
    seeking = true;
    curEl.textContent = fmt(Number(seek.value));
    const d = audio.duration;
    if (isFinite(d) && d > 0) setPct(Number(seek.value) / d * 100);
  });
  const commitSeek = () => {
    if (!seeking) return;
    const t = Number(seek.value);
    if (isFinite(t)) {
      if (hifi) {
        // 只清前端历史（不停链）：切歌那套 suspend/resume 用在 seek 上会因重试超时把频谱卡死
        try { if (typeof Spectrum !== 'undefined') Spectrum.onSeek(); } catch (_) {}
        // 轮询不再停 500ms：保留轮询能立即看到 seek 后真实暂停/播放状态，用户暂停不会被盲区吞掉
        enqueueCtrl(() => Api.playbackSeek(Math.round(t * 1000))).catch(() => {});
        hifiPos = t * 1000;
      }
      else audio.currentTime = t;
    }
    seeking = false;
  };
  seek.addEventListener('change', commitSeek);
  seek.addEventListener('pointerup', commitSeek);

  vol.addEventListener('input', () => { setVolume(Number(vol.value)); });
  btnToggle.addEventListener('click', toggle);
  document.getElementById('pb-ext').addEventListener('click', external);
  document.getElementById('pb-close').addEventListener('click', close);
  const pbExpand = document.getElementById('pb-expand');
  if (pbExpand) pbExpand.addEventListener('click', () => {
    // 展开窗口组件：回到工作台 inner 的播放管理浮窗
    try { if (typeof App !== 'undefined' && App.setPlayViewMode) App.setPlayViewMode('window'); } catch (_) {}
  });

  /* 底部播放条左右滑动切歌：只响应非波形区域，波形/进度条仍负责拖动进度。
     左滑下一首，右滑上一首。横向手势锁定后先预计算左右两个目标（App.swipeTarget），
     拖动期间当前内容随手势位移、目标曲目从反方向滑入；松手只提交预计算结果。 */
  let barSwipe = null, barSwipeSuppressUntil = 0, barSwipeBusy = false, barSwipeTimer = 0;
  const BAR_SWIPE_MIN = 48;
  function barPeekHtml(dir, target) {
    const arrow = dir === 'next' ? '下一首 ›' : '‹ 上一首';
    let name = '';
    if (target && target.path) {
      name = Utils.basename(String(target.path).replace(/^local:/, ''));
    } else {
      name = dir === 'next' ? '已是最后一首' : '已是第一首';
    }
    return '<b>' + arrow + '</b><span class="pb-swipe-name">' + Utils.escapeHtml(name || '') + '</span>';
  }
  function resetBarSwipe() {
    bar.classList.remove('pb-dragging');
    if (barMain) { barMain.style.transform = ''; barMain.style.opacity = ''; }
    if (barPeek) { barPeek.style.transform = ''; barPeek.style.opacity = ''; }
  }
  bar.addEventListener('pointerdown', e => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    if (barSwipeBusy || bar.classList.contains('hidden')) return;
    if (e.target.closest('.pb-wave, input, textarea, select')) return;
    barSwipe = {id: e.pointerId, x: e.clientX, y: e.clientY, axis: '', dir: '', targets: null};
  }, {passive: true});
  bar.addEventListener('pointermove', e => {
    if (!barSwipe || barSwipe.id !== e.pointerId) return;
    const dx = e.clientX - barSwipe.x, dy = e.clientY - barSwipe.y;
    if (!barSwipe.axis) {
      if (Math.abs(dx) < 10 && Math.abs(dy) < 10) return;
      barSwipe.axis = (Math.abs(dx) > Math.abs(dy) * 1.25) ? 'x' : 'y';
      if (barSwipe.axis === 'x') {
        try { bar.setPointerCapture(e.pointerId); } catch (_) {}
        bar.classList.add('pb-dragging');
        /* 提前算好左滑/右滑将切到哪一首，松手时不再重新决策（随机模式也不会变卦） */
        let t = null;
        try { if (typeof App !== 'undefined' && App.swipeTarget) t = {next: App.swipeTarget(1), prev: App.swipeTarget(-1)}; } catch (_) {}
        barSwipe.targets = t || {next: null, prev: null};
      }
    }
    if (barSwipe.axis !== 'x') return;
    if (e.cancelable) e.preventDefault();
    const dir = dx < 0 ? 'next' : 'prev';
    const target = barSwipe.targets ? (dir === 'next' ? barSwipe.targets.next : barSwipe.targets.prev) : null;
    if (barSwipe.dir !== dir) {
      barSwipe.dir = dir;
      if (barPeek) barPeek.innerHTML = barPeekHtml(dir, target);
    }
    const w = (barMainWrap && barMainWrap.clientWidth) || 220;
    const clamped = Math.max(-w * 0.72, Math.min(w * 0.72, dx));
    const prog = Math.min(1, Math.abs(dx) / 96);
    if (barMain) {
      barMain.style.transform = 'translateX(' + (clamped * 0.62).toFixed(1) + 'px)';
      barMain.style.opacity = Math.max(0.28, 1 - prog * 0.55).toFixed(3);
    }
    if (barPeek) {
      barPeek.style.transform = 'translateX(' + ((dir === 'next' ? 1 : -1) * (1 - prog) * 48).toFixed(1) + 'px)';
      barPeek.style.opacity = prog.toFixed(3);
    }
  }, {passive: false});
  const endBarSwipe = (e, cancelled) => {
    if (!barSwipe || barSwipe.id !== e.pointerId) return;
    const s = barSwipe;
    barSwipe = null;
    if (cancelled || s.axis !== 'x') { resetBarSwipe(); return; }
    const dx = e.clientX - s.x, dy = e.clientY - s.y;
    if (Math.abs(dx) > 16) barSwipeSuppressUntil = Date.now() + 450;
    const dir = dx < 0 ? 'next' : 'prev';
    const far = Math.abs(dx) >= BAR_SWIPE_MIN && Math.abs(dx) > Math.abs(dy) * 1.25;
    if (!far) { resetBarSwipe(); return; }
    const target = s.targets ? (dir === 'next' ? s.targets.next : s.targets.prev) : null;
    if (!target || !target.path) {
      resetBarSwipe();
      try { Utils.toast(dir === 'next' ? '已是最后一首' : '已是第一首', 'warn'); } catch (_) {}
      return;
    }
    barSwipeBusy = true;
    const w = (barMainWrap && barMainWrap.clientWidth) || 240;
    if (barMain) {
      barMain.style.transform = 'translateX(' + (dir === 'next' ? -w * 0.72 : w * 0.72).toFixed(1) + 'px)';
      barMain.style.opacity = '0.12';
    }
    if (barPeek) { barPeek.style.transform = 'translateX(0px)'; barPeek.style.opacity = '1'; }
    clearTimeout(barSwipeTimer);
    barSwipeTimer = setTimeout(() => {
      try { if (typeof App !== 'undefined' && App.swipePlay) App.swipePlay(target.path); } catch (_) {}
      setTimeout(() => { resetBarSwipe(); barSwipeBusy = false; }, 80);
    }, 150);
  };
  bar.addEventListener('pointerup', e => endBarSwipe(e, false));
  bar.addEventListener('pointercancel', e => { endBarSwipe(e, true); resetBarSwipe(); });
  bar.addEventListener('click', e => {
    if (Date.now() < barSwipeSuppressUntil) { e.preventDefault(); e.stopPropagation(); }
  }, true);

  // 行内点击（含播放行按横向比例跳转）统一由 BrowseView.onRowClick → App.playRowClick 处理

  // 即使当前不是 HiFi（例如已回退网页、或用户在别的模块），也持续检查原生错误。
  // 这样 ExoPlayer 的 Source error 不会只落在 player_error.txt 里。
  // 错误巡检：页面不可见 / 已交给系统浮窗时不要继续每 2 秒打一次后端。
  // 固定高频 HTTP 会在后台周期性唤醒进程，是“隔几秒卡一下”的一个来源。
  setInterval(async () => {
    if (document.hidden || hifi) return; // HiFi 活跃期已由 startHifiPoll 处理 errorSeq
    if (document.body && document.body.classList.contains('float-handoff')) return;
    try {
      const s = await Api.playbackState();
      if (!s || !s.ok || !s.error) return;
      reportPlaybackError(s.error); // 只记日志，不碰 __ac2HifiBroken，绝不干扰播放状态
    } catch (_) {}
  }, 15000);

  return {open, toggle, pause, close, external, syncBar, paintRows, pct, seekRatio, onMeta, hydrateNative,
          samePath: (a, b) => pathKey(a) === pathKey(b), pathKey,
          refreshRemoteQueue, playQueueIndex,
          pausePolling: stopHifiPoll,
          resumePolling: () => { if (hifi) startHifiPoll(); },
          queueList: () => remoteQueue.slice(), get remoteIndex() { return remoteIndex; },
          position: positionSec, duration: durationSec, isPlaying, getVolume, setVolume, seekSec, replay,
          hifiActive: () => hifi, hifiPlaying: () => hifiPlaying,
          isUserPaused: () => userPaused,
          intentSnapshot: () => ({userPaused, hifi, hifiPlaying, hifiWantPlay,
            pauseHoldMs: Math.max(0, pauseHoldUntil - Date.now()), lastNativeIntentAtMs}),
          get current() { return cur; },
          get meta() { return curInfo ? Object.assign({}, curInfo) : null; },
          audio};
})();
