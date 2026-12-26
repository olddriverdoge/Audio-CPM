/* ---------------- PrefUI：显式喜好评价、训练模块、只读文件夹分析 ---------------- */
const PrefUI = (() => {
  const tr = s => (typeof I18n !== 'undefined' && I18n.tr) ? I18n.tr(s) : s;
  const esc = s => Utils.escapeHtml(String(s == null ? '' : s));
  const AUDIO_EXT = /\.(flac|wav|aif|aiff|mp3|m4a|aac|ogg|opus|ape|wv|dsf|dff)$/i;
  const plain = p => String(p || '').replace(/^local:/, '').replace(/\/+$/, '');
  const keyOf = p => plain(p);

  let state = null;
  const labels = new Map();
  let currentRatePath = '';
  let batchPaths = [];
  let batchKind = 'like';
  let batchStar = 5;
  let trainingTimer = 0;
  let analysisTimer = 0;
  let analysisJob = '';
  let analysisSeq = 0;
  let analysisDir = '';
  let analysisInclude = true;
  let fwAnalysis = null;
  let pendingAnalysisOpen = false;
  let badgeRaf = 0;
  const LAST_ANALYSIS_KEY = 'ac3_pref_analysis_last';

  function labelOf(path) {
    return labels.get(keyOf(path)) || {rating: 0, disliked: false};
  }

  function applyState(st) {
    if (!st || !st.ok) return;
    state = st;
    labels.clear();
    const raw = st.labels || {};
    Object.keys(raw).forEach(k => labels.set(keyOf(k), raw[k] || {}));
    paintPlayer();
    paintBadges();
    paintTraining();
    paintRateSheet();
  }

  async function refresh() {
    try {
      const st = await Api.prefState();
      applyState(st);
      if (st && st.training && st.training.running) startTrainingPoll();
      return st;
    } catch (e) {
      const status = document.getElementById('pref-train-status');
      if (status) status.textContent = '读取本地喜好数据失败：' + (e.message || e);
      return null;
    }
  }

  /* ---------- 播放器评价控件 ---------- */
  function paintStars(box, rating, disliked) {
    if (!box) return;
    box.querySelectorAll('[data-pref-star]').forEach(b => {
      const n = Number(b.dataset.prefStar) || 0;
      b.classList.toggle('on', !disliked && n <= rating);
      b.classList.toggle('off', disliked);
    });
  }

  function paintPlayer() {
    const p = (typeof Player !== 'undefined') ? (Player.current || '') : '';
    const lab = labelOf(p);
    const pfStars = document.getElementById('pf-pref-stars');
    paintStars(pfStars, Number(lab.rating) || 0, !!lab.disliked);
    const pfDis = document.getElementById('pf-pref-dislike');
    if (pfDis) {
      pfDis.classList.toggle('on', !!lab.disliked);
      pfDis.textContent = lab.disliked ? '已不喜欢' : '不喜欢';
      pfDis.disabled = !p;
    }
    if (pfStars) pfStars.querySelectorAll('button').forEach(b => { b.disabled = !p; });
    const barBtn = document.getElementById('pb-pref');
    if (barBtn) {
      barBtn.classList.toggle('on', !!(Number(lab.rating) > 0 && !lab.disliked));
      barBtn.classList.toggle('disliked', !!lab.disliked);
      barBtn.textContent = lab.disliked ? '不' : (Number(lab.rating) > 0 ? ('★' + lab.rating) : '☆');
      barBtn.title = lab.disliked ? '已标记不喜欢' : (Number(lab.rating) > 0 ? ('已打 ' + lab.rating + ' 星') : '喜好评价');
    }
    paintRateSheet();
  }

  function paintRateSheet() {
    const ov = document.getElementById('pref-rate-overlay');
    if (!ov || ov.classList.contains('hidden')) return;
    const lab = labelOf(currentRatePath);
    paintStars(document.getElementById('pref-rate-stars'), Number(lab.rating) || 0, !!lab.disliked);
    const dis = document.getElementById('pref-rate-dislike');
    if (dis) {
      dis.classList.toggle('on', !!lab.disliked);
      dis.textContent = lab.disliked ? '取消不喜欢' : '不喜欢';
    }
    const clear = document.getElementById('pref-rate-clear');
    if (clear) clear.disabled = !(Number(lab.rating) > 0 || lab.disliked);
  }

  function openRateSheet(path) {
    if (!path) { Utils.toast('先播放一首歌', 'warn'); return; }
    currentRatePath = path;
    const pathEl = document.getElementById('pref-rate-path');
    if (pathEl) pathEl.textContent = plain(path);
    paintRateSheet();
    const ov = document.getElementById('pref-rate-overlay');
    if (ov) ov.classList.remove('hidden');
  }

  function closeRateSheet() {
    const ov = document.getElementById('pref-rate-overlay');
    if (ov) ov.classList.add('hidden');
    currentRatePath = '';
  }

  function notifyUndo(message, undoFn) {
    const wrap = document.getElementById('toast-wrap');
    if (!wrap) { Utils.toast(message); return; }
    const el = document.createElement('div');
    el.className = 'toast pref-undo-toast';
    const span = document.createElement('span');
    span.textContent = tr(message);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.textContent = '撤销';
    btn.addEventListener('click', () => {
      clearTimeout(timer);
      el.remove();
      try { undoFn(); } catch (_) {}
    });
    el.appendChild(span);
    el.appendChild(btn);
    wrap.appendChild(el);
    const timer = setTimeout(() => {
      el.classList.add('out');
      setTimeout(() => el.remove(), 320);
    }, 5200);
  }

  async function applySingle(path, action, rating, message, recordUndo) {
    if (!path) return false;
    const prev = Object.assign({rating: 0, disliked: false}, labelOf(path));
    try {
      const res = await Api.prefFeedback(path, action, rating, 'ui');
      if (res && res.state) applyState(res.state); else await refresh();
      if (recordUndo) {
        notifyUndo(message, async () => {
          try {
            let r;
            if (prev.disliked) r = await Api.prefFeedback(path, 'dislike', 0, 'undo');
            else if (Number(prev.rating) > 0) r = await Api.prefFeedback(path, 'like', Number(prev.rating), 'undo');
            else r = await Api.prefFeedback(path, 'clear', 0, 'undo');
            if (r && r.state) applyState(r.state);
          } catch (e) { Utils.toast('撤销失败: ' + (e.message || e), 'err'); }
        });
      }
      return true;
    } catch (e) {
      Utils.toast('保存评价失败: ' + (e.message || e), 'err');
      return false;
    }
  }

  async function clickStar(path, star) {
    if (!path) { Utils.toast('先播放一首歌', 'warn'); return; }
    const lab = labelOf(path);
    if (!lab.disliked && Number(lab.rating) === Number(star)) {
      const ok = await applySingle(path, 'clear', 0, '已清除 ' + star + ' 星评价', true);
      if (ok) closeRateSheet();
      return;
    }
    const ok = await applySingle(path, 'like', Number(star), '已打 ' + star + ' 星', true);
    if (ok) closeRateSheet();
  }

  async function clickDislike(path) {
    if (!path) { Utils.toast('先播放一首歌', 'warn'); return; }
    const lab = labelOf(path);
    if (lab.disliked) {
      const ok = await applySingle(path, 'clear', 0, '已取消不喜欢', true);
      if (ok) closeRateSheet();
      return;
    }
    const ok = await applySingle(path, 'dislike', 0, '已标记不喜欢，记录会永久封存', true);
    if (ok) closeRateSheet();
  }

  async function clickClear(path) {
    if (!path) return;
    const ok = await applySingle(path, 'clear', 0, '已清除评价', true);
    if (ok) closeRateSheet();
  }

  /* ---------- 列表中的状态标记 ---------- */
  function badgeText(path) {
    const lab = labelOf(path);
    if (lab.disliked) return {cls: 'dislike', text: '不喜欢'};
    if (Number(lab.rating) > 0) return {cls: 'like', text: '★' + lab.rating};
    return null;
  }

  function paintBadges() {
    if (badgeRaf) return;
    badgeRaf = requestAnimationFrame(() => {
      badgeRaf = 0;
      document.querySelectorAll('[data-pref-badge-path]').forEach(el => {
        const b = badgeText(el.dataset.prefBadgePath);
        const cls = 'pref-row-badge' + (b ? ' ' + b.cls : '');
        const text = b ? b.text : '';
        if (el.className !== cls) el.className = cls;
        if (el.textContent !== text) el.textContent = text;
      });
    });
  }

  function badgeHtml(path) {
    const b = badgeText(path);
    return '<span class="pref-row-badge' + (b ? ' ' + b.cls : '') +
      '" data-pref-badge-path="' + esc(path) + '">' + (b ? esc(b.text) : '') + '</span>';
  }

  /* ---------- 批量评价 ---------- */
  function openBatch(paths) {
    const list = (paths || []).filter(p => AUDIO_EXT.test(plain(p)));
    if (!list.length) { Utils.toast('请选择音频文件后再评价', 'warn'); return; }
    batchPaths = list;
    batchKind = 'like';
    batchStar = 5;
    const info = document.getElementById('pref-batch-info');
    if (info) info.textContent = '已选 ' + list.length + ' 首音频';
    paintBatchChoices();
    const ov = document.getElementById('pref-batch-overlay');
    if (ov) ov.classList.remove('hidden');
  }

  function closeBatch() {
    const ov = document.getElementById('pref-batch-overlay');
    if (ov) ov.classList.add('hidden');
    batchPaths = [];
  }

  function paintBatchChoices() {
    document.querySelectorAll('#pref-batch-choices [data-batch-kind]').forEach(b => {
      const same = b.dataset.batchKind === batchKind &&
        (batchKind !== 'like' || Number(b.dataset.star) === batchStar);
      b.classList.toggle('on', same);
    });
    const btn = document.getElementById('pref-batch-confirm');
    if (btn) {
      btn.textContent = '确认应用到 ' + batchPaths.length + ' 项';
      btn.disabled = !batchPaths.length;
    }
  }

  async function confirmBatch() {
    if (!batchPaths.length) return;
    const btn = document.getElementById('pref-batch-confirm');
    if (btn) { btn.disabled = true; btn.textContent = '正在保存…'; }
    try {
      const res = await Api.prefBatch(batchPaths.slice(), batchKind, batchKind === 'like' ? batchStar : 0, 'batch');
      if (res && res.state) applyState(res.state); else await refresh();
      const n = res && res.updated ? res.updated : batchPaths.length;
      Utils.toast('已更新 ' + n + ' 首评价');
      closeBatch();
    } catch (e) {
      Utils.toast('批量评价失败: ' + (e.message || e), 'err');
      paintBatchChoices();
    }
  }

  /* ---------- 独立训练模块 ---------- */
  function paintTraining() {
    const counts = document.getElementById('pref-counts');
    if (counts) {
      if (!state) counts.textContent = '正在读取本地数据…';
      else {
        const c = state.counts || {};
        counts.innerHTML =
          '<span>喜欢 <b>' + (c.liked || 0) + '</b> 首</span>' +
          '<span>不喜欢 <b>' + (c.disliked || 0) + '</b> 首</span>' +
          '<span>待分析 <b>' + (c.pendingEmbedding || 0) + '</b> 首</span>' +
          '<span>封存记录 <b>' + (c.archiveCount || 0) + '</b> 条</span>';
      }
    }
    const trState = (state && state.training) || {};
    const running = !!trState.running;
    const btn = document.getElementById('pref-train-btn');
    if (btn) {
      btn.disabled = running;
      btn.textContent = running ? '训练中…' : '开始训练';
    }
    const rb = document.getElementById('pref-rollback-btn');
    if (rb) {
      const can = !running && state && Number(state.modelCount) > 1;
      rb.classList.toggle('hidden', !can);
      rb.disabled = !can;
    }
    const status = document.getElementById('pref-train-status');
    if (status) {
      let text = '';
      if (running) {
        text = (trState.message || '准备训练…');
        if (trState.total) text += '（' + (trState.done || 0) + '/' + trState.total + '）';
      } else if (trState.phase === 'error' && trState.error) {
        text = '训练失败：' + trState.error;
      } else if (trState.phase === 'done') {
        text = '训练完成' + (state && state.model ? ' · ' + state.model.version : '');
      } else if (state && state.model) {
        text = '当前模型：' + state.model.version;
      } else {
        text = '还没有训练好的本地模型。先在播放页给歌曲打星或点“不喜欢”。';
      }
      status.textContent = text;
      status.classList.toggle('err', trState.phase === 'error' && !!trState.error);
    }
    const auto = document.getElementById('pref-auto-train');
    if (auto && state && state.auto) auto.checked = !!state.auto.enabled;
    const report = document.getElementById('pref-report');
    if (report) {
      if (state && state.model && state.model.summary) {
        report.textContent = state.model.summary;
        report.classList.remove('empty');
      } else {
        report.textContent = '完成一次训练后，这里会用文字写出模型目前对你喜好的理解。';
        report.classList.add('empty');
      }
    }
    const head = document.getElementById('pref-head-state');
    if (head && state) {
      const m = state.model;
      head.textContent = m ? ('模型 ' + m.version) : '尚未训练';
    }
  }

  async function loadSemanticDebug() {
    const box = document.getElementById('pref-semantic-debug');
    if (!box) return;
    box.textContent = '正在读取语义诊断…';
    try {
      const r = await Api.prefSemanticDebug();
      box.textContent = (r && r.ok && r.text) ? r.text : ('语义诊断失败：' + ((r && r.error) || '无返回'));
    } catch (e) {
      box.textContent = '读取语义诊断失败：' + (e.message || e);
    }
  }

  function stopTrainingPoll() {
    if (trainingTimer) { clearTimeout(trainingTimer); trainingTimer = 0; }
  }

  function startTrainingPoll() {
    stopTrainingPoll();
    const tick = async () => {
      trainingTimer = 0;
      try {
        const r = await Api.prefTrainState();
        if (r && r.state) applyState(r.state);
        const t = (r && r.training) || {};
        if (t.running) {
          trainingTimer = setTimeout(tick, 700);
        } else {
          await refresh();
          loadSemanticDebug();
          if (t.phase === 'done') Utils.toast('训练完成，已更新“AI 对我的理解”');
          else if (t.phase === 'error' && t.error) Utils.toast('训练失败: ' + t.error, 'err');
        }
      } catch (e) {
        trainingTimer = setTimeout(tick, 1200);
      }
    };
    tick();
  }

  async function startTraining() {
    const status = document.getElementById('pref-train-status');
    if (status) status.textContent = '正在准备训练…';
    try {
      const r = await Api.prefTrain(true);
      if (r && r.state) applyState(r.state);
      else await refresh();
      startTrainingPoll();
    } catch (e) {
      if (status) { status.textContent = '无法训练：' + (e.message || e); status.classList.add('err'); }
      Utils.toast('无法训练: ' + (e.message || e), 'err');
    }
  }

  async function rollbackModel() {
    if (!confirm('回滚到上一版模型？当前模型会保留，可以再次切换回来。')) return;
    try {
      const r = await Api.prefRollback();
      if (r && r.state) applyState(r.state); else await refresh();
      Utils.toast('已回滚到上一版模型');
    } catch (e) {
      Utils.toast('回滚失败: ' + (e.message || e), 'err');
    }
  }

  /* ---------- 文件夹分析（独立只读结果页） ---------- */
  function stopAnalysisPoll() {
    if (analysisTimer) { clearTimeout(analysisTimer); analysisTimer = 0; }
  }

  function resultRowHtml(t, bucket) {
    const p = t.path || '';
    const title = t.title || t.name || Utils.basename(p);
    const artist = t.artist || '';
    const album = t.album || '';
    const metaParts = [];
    if (artist) metaParts.push('<span class="lib-row-artist">' + esc(artist) + '</span>');
    if (album) metaParts.push('<span class="lib-row-album">' + esc(album) + '</span>');
    if (!metaParts.length && t.folder) metaParts.push('<span class="lib-row-folder">' + esc(t.folder) + '</span>');
    const side = [];
    if (bucket === 'liked') side.push('匹配 ' + Math.round(Number(t.likeScore) || 0));
    else if (bucket === 'disliked') side.push('排斥 ' + Math.round(Number(t.dislikeScore) || 0));
    else side.push('待定');
    const fmt = String(t.format || '').trim();
    if (fmt) side.push(fmt.toUpperCase());
    const icon = t.hasCover
      ? '<span class="lib-row-ico thumb"><img class="lib-thumb" data-thumb="' +
        esc(Api.thumbUrl(p, 48)) + '" alt="" onerror="ThumbMgr.onError(this)"></span>'
      : '<span class="lib-row-ico">' + (bucket === 'liked' ? '♪' : (bucket === 'disliked' ? '×' : '·')) + '</span>';
    return '<div class="lib-row pref-result-row' + (bucket === 'disliked' ? ' pref-row-dislike' : '') +
      '" data-pref-result-path="' + esc(p) + '" title="' + esc(plain(p)) + '">' +
      icon +
      '<span class="lib-row-main"><span class="lib-row-title">' + esc(title) + '</span>' +
      (metaParts.length ? '<span class="lib-row-meta">' + metaParts.join('') + '</span>' : '') +
      '</span>' +
      '<span class="lib-row-side"><b>' + esc(side[0]) + '</b>' +
      esc(side.slice(1).join(' · ')) + '</span></div>';
  }

  function renderResultList(el, items, bucket, emptyText) {
    if (!el) return;
    if (!items.length) {
      el.innerHTML = '<div class="pref-result-empty">' + esc(emptyText) + '</div>';
      return;
    }
    el.innerHTML = items.map(t => resultRowHtml(t, bucket)).join('');
    if (typeof ThumbMgr !== 'undefined') {
      try { ThumbMgr.attach(el, 48); } catch (_) {}
    }
  }

  function paintAnalysis(data) {
    const meta = document.getElementById('pref-analysis-meta');
    const prog = document.getElementById('pref-analysis-progress');
    const dirEl = document.getElementById('pref-analysis-dir');
    if (!data) return;
    if (dirEl) dirEl.textContent = plain(data.dir || '');
    const scope = data.includeSubdirs ? '包含子目录' : '仅当前目录';
    if (meta) {
      meta.textContent = '范围：' + scope + ' · 模型 ' + (data.modelVersion || '') +
        ' · 已分析 ' + (data.done || 0) + '/' + (data.total || 0) + ' 首' +
        ((data.errors || 0) ? (' · 跳过 ' + data.errors + ' 首') : '');
    }
    if (prog) {
      if (data.running) {
        prog.textContent = '正在分析' + (data.current ? '：' + data.current : '…');
        prog.classList.remove('hidden');
      } else if (data.status === 'error') {
        prog.textContent = '分析失败：' + (data.error || '未知错误');
        prog.classList.remove('hidden');
      } else if (data.cached) {
        prog.textContent = '已恢复上次分析结果；点右上角「刷新」可重新分析。';
        prog.classList.remove('hidden');
      } else {
        prog.textContent = data.total ? '分析完成，可点击曲目直接播放；窗口可拖动/缩放，不影响其他操作。' : '这个文件夹里没有可分析的音频。';
        prog.classList.remove('hidden');
      }
    }
    const counts = data.counts || {};
    const lc = document.getElementById('pref-liked-count');
    const dc = document.getElementById('pref-disliked-count');
    const uc = document.getElementById('pref-uncertain-count');
    if (lc) lc.textContent = (counts.liked || 0) + ' 首';
    if (dc) dc.textContent = (counts.disliked || 0) + ' 首';
    if (uc) uc.textContent = (counts.uncertain || 0) + ' 首';
    const running = !!data.running;
    renderResultList(document.getElementById('pref-liked-list'), data.liked || [], 'liked',
      running ? '正在分析中…' : (data.total ? '暂时没有明显可能喜欢的曲目' : '目录里没有音频'));
    renderResultList(document.getElementById('pref-disliked-list'), data.disliked || [], 'disliked',
      running ? '正在分析中…' : (data.total ? '暂时没有明显可能不喜欢的曲目' : ''));
    renderResultList(document.getElementById('pref-uncertain-list'), data.uncertain || [], 'uncertain',
      running ? '正在分析中…' : '没有不确定的曲目');
  }

  function openAnalysisWindow() {
    if (!fwAnalysis) initAnalysisWindow();
    if (!fwAnalysis) return false;
    if (fwAnalysis.isOpen()) { try { fwAnalysis.raise(); } catch (_) {} return true; }
    pendingAnalysisOpen = true;
    fwAnalysis.open();
    return true;
  }

  function closeAnalysis() {
    stopAnalysisPoll();
    analysisSeq++;
    if (fwAnalysis) fwAnalysis.close();
    else {
      const box = document.getElementById('pref-analysis');
      if (box) box.classList.add('hidden');
    }
  }

  function showAnalysisEmpty(text) {
    const meta = document.getElementById('pref-analysis-meta');
    const prog = document.getElementById('pref-analysis-progress');
    const dirEl = document.getElementById('pref-analysis-dir');
    if (dirEl) dirEl.textContent = '尚未选择文件夹';
    if (meta) meta.textContent = '';
    if (prog) { prog.classList.remove('hidden'); prog.textContent = text || '在曲库或文件管理进入文件夹后点「喜好分析」。'; }
    ['pref-liked-list', 'pref-disliked-list', 'pref-uncertain-list'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.innerHTML = '<div class="pref-result-empty">暂无分析结果</div>';
    });
    ['pref-liked-count', 'pref-disliked-count', 'pref-uncertain-count'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.textContent = '0 首';
    });
  }

  function restoreLastAnalysis() {
    let last = null;
    try { last = Store.get(LAST_ANALYSIS_KEY, null); } catch (_) {}
    if (last && last.dir) {
      openFolderAnalysis(last.dir, 'restore', {restore: true});
      return;
    }
    showAnalysisEmpty('在曲库或文件管理进入文件夹后点「喜好分析」；结果会按文件夹保存，下次可直接打开。');
  }

  async function openFolderAnalysis(dir, entry, opts) {
    const plainDir = plain(dir || '');
    if (!plainDir) { Utils.toast('先进入一个本地文件夹', 'warn'); return; }
    if (!openAnalysisWindow()) return;
    const force = !!(opts && opts.force);
    const include = true;
    const same = analysisDir === plainDir && analysisInclude === include;
    const refreshBtn = document.getElementById('pref-analysis-refresh');
    if (refreshBtn) refreshBtn.disabled = false;

    // 同一目录的后台分析仍在跑：收起后再打开直接接着轮询，不重新起任务。
    if (same && analysisJob && !force) {
      const dirEl0 = document.getElementById('pref-analysis-dir');
      if (dirEl0) dirEl0.textContent = plainDir;
      stopAnalysisPoll();
      const seq0 = ++analysisSeq;
      pollAnalysis(seq0);
      return;
    }

    stopAnalysisPoll();
    const seq = ++analysisSeq;
    analysisDir = plainDir;
    analysisInclude = include;
    analysisJob = '';
    try { Store.set(LAST_ANALYSIS_KEY, {dir: plainDir, includeSubdirs: include}); } catch (_) {}
    const dirEl = document.getElementById('pref-analysis-dir');
    if (dirEl) dirEl.textContent = plainDir;

    if (!force) {
      // 先恢复该文件夹上次保存的分析结果，直接打开；需要刷新时再点右上角“刷新”。
      try {
        const cached = await Api.prefAnalysisCache(plainDir, include);
        if (seq !== analysisSeq) return;
        if (cached && cached.ok && cached.hit && cached.state) {
          paintAnalysis(cached.state);
          return;
        }
      } catch (_) {}
    }
    if (seq !== analysisSeq) return;
    const meta = document.getElementById('pref-analysis-meta');
    const prog = document.getElementById('pref-analysis-progress');
    if (meta) meta.textContent = '范围：包含子目录 · 正在准备模型…';
    if (prog) { prog.classList.remove('hidden'); prog.textContent = '正在分析…'; }
    const empty = '<div class="pref-result-empty">正在分析中…</div>';
    ['pref-liked-list', 'pref-disliked-list', 'pref-uncertain-list'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.innerHTML = empty;
    });
    ['pref-liked-count', 'pref-disliked-count', 'pref-uncertain-count'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.textContent = '0 首';
    });
    try {
      const r = await Api.prefAnalyze(plainDir, include);
      if (seq !== analysisSeq) return;
      if (!r || !r.ok) throw new Error((r && r.error) || '无法开始分析');
      analysisJob = r.job;
      if (r.state) paintAnalysis(r.state);
      pollAnalysis(seq);
    } catch (e) {
      if (seq !== analysisSeq) return;
      if (meta) meta.textContent = '范围：包含子目录';
      if (prog) { prog.classList.remove('hidden'); prog.textContent = (e.message || String(e)); }
      ['pref-liked-list', 'pref-disliked-list', 'pref-uncertain-list'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.innerHTML = '<div class="pref-result-empty">暂时无法分析</div>';
      });
      Utils.toast((e.message || String(e)), 'err');
    }
  }

  function pollAnalysis(seq) {
    if (seq !== analysisSeq || !analysisJob) return;
    const tick = async () => {
      analysisTimer = 0;
      if (seq !== analysisSeq || !analysisJob) return;
      try {
        const d = await Api.prefAnalysisState(analysisJob);
        if (seq !== analysisSeq) return;
        if (!d || !d.ok) {
          // 后台任务丢失（例如服务重启）时回退到该目录的缓存结果。
          const cached = await Api.prefAnalysisCache(analysisDir, analysisInclude).catch(() => null);
          if (seq !== analysisSeq) return;
          if (cached && cached.ok && cached.hit && cached.state) {
            analysisJob = '';
            paintAnalysis(cached.state);
            return;
          }
          throw new Error((d && d.error) || '分析任务丢失');
        }
        paintAnalysis(d);
        if (d.running) analysisTimer = setTimeout(tick, 550);
        else analysisJob = '';
      } catch (e) {
        if (seq !== analysisSeq) return;
        const prog = document.getElementById('pref-analysis-progress');
        if (prog) { prog.classList.remove('hidden'); prog.textContent = '分析失败：' + (e.message || e); }
      }
    };
    tick();
  }

  /* ---------- 事件绑定 ---------- */
  function bindPlayer() {
    const pfStars = document.getElementById('pf-pref-stars');
    if (pfStars) pfStars.addEventListener('click', e => {
      const b = e.target.closest('[data-pref-star]');
      if (!b) return;
      clickStar(Player.current || '', Number(b.dataset.prefStar));
    });
    const pfDis = document.getElementById('pf-pref-dislike');
    if (pfDis) pfDis.addEventListener('click', () => clickDislike(Player.current || ''));
    const pbPref = document.getElementById('pb-pref');
    if (pbPref) pbPref.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation();
      openRateSheet(Player.current || '');
    });
    if (typeof Player !== 'undefined' && Player.onMeta) {
      Player.onMeta(() => paintPlayer());
    }
  }

  function bindRatingOverlay() {
    const ov = document.getElementById('pref-rate-overlay');
    if (!ov) return;
    ov.addEventListener('click', e => {
      if (e.target === ov) { closeRateSheet(); return; }
      const b = e.target.closest('[data-pref-star]');
      if (b) { clickStar(currentRatePath, Number(b.dataset.prefStar)); return; }
    });
    const close = document.getElementById('pref-rate-close');
    if (close) close.addEventListener('click', closeRateSheet);
    const dis = document.getElementById('pref-rate-dislike');
    if (dis) dis.addEventListener('click', () => clickDislike(currentRatePath));
    const clr = document.getElementById('pref-rate-clear');
    if (clr) clr.addEventListener('click', () => clickClear(currentRatePath));
  }

  function bindBatchOverlay() {
    const ov = document.getElementById('pref-batch-overlay');
    if (!ov) return;
    ov.addEventListener('click', e => {
      if (e.target === ov) { closeBatch(); return; }
      const b = e.target.closest('[data-batch-kind]');
      if (!b) return;
      batchKind = b.dataset.batchKind;
      batchStar = Number(b.dataset.star) || (batchKind === 'like' ? 5 : 0);
      paintBatchChoices();
    });
    const close = document.getElementById('pref-batch-close');
    if (close) close.addEventListener('click', closeBatch);
    const ok = document.getElementById('pref-batch-confirm');
    if (ok) ok.addEventListener('click', confirmBatch);
  }

  function bindTraining() {
    const btn = document.getElementById('pref-train-btn');
    if (btn) btn.addEventListener('click', startTraining);
    const rb = document.getElementById('pref-rollback-btn');
    if (rb) rb.addEventListener('click', rollbackModel);
    const dbg = document.getElementById('pref-debug-btn');
    if (dbg) dbg.addEventListener('click', loadSemanticDebug);
    const auto = document.getElementById('pref-auto-train');
    if (auto) auto.addEventListener('change', async () => {
      try {
        const st = await Api.prefSettings({auto_train: !!auto.checked});
        applyState(st);
      } catch (e) {
        Utils.toast('保存设置失败: ' + (e.message || e), 'err');
        auto.checked = !auto.checked;
      }
    });
  }

  function initAnalysisWindow() {
    if (fwAnalysis) return fwAnalysis;
    const win = document.getElementById('pref-analysis');
    if (!win) return null;
    fwAnalysis = createFloatWin({
      winId: 'pref-analysis', headId: 'pref-analysis-head',
      resizeId: 'pref-analysis-resize', minId: 'pref-analysis-close',
      storeKey: 'ac3_win_pref_analysis',
      defW: Math.min(760, Math.max(360, window.innerWidth - 60)),
      defH: Math.min(560, Math.max(300, window.innerHeight - 170)),
      minW: 320, minH: 240,
      onOpen: () => {
        if (pendingAnalysisOpen) { pendingAnalysisOpen = false; return; }
        restoreLastAnalysis();
      }
    });
    fwAnalysis.onToggle(open => {
      if (!open) { stopAnalysisPoll(); analysisSeq++; }
    });
    const refresh = document.getElementById('pref-analysis-refresh');
    if (refresh) refresh.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation();
      if (!analysisDir) { Utils.toast('先进入一个本地文件夹再分析', 'warn'); return; }
      openFolderAnalysis(analysisDir, 'refresh', {force: true});
    });
    win.addEventListener('click', e => {
      const row = e.target.closest('[data-pref-result-path]');
      if (row) {
        try { PlayMgr.play(row.dataset.prefResultPath); } catch (_) {}
      }
    });
    if (typeof NavHub !== 'undefined') {
      NavHub.register({
        name: 'pref-analysis', el: win, priority: 90, title: '喜好分析',
        exitLabel: '收起喜好分析', label: '收起分析浮窗',
        canBack: () => false,
        back: () => false,
        exit: () => closeAnalysis()
      });
    }
    return fwAnalysis;
  }

  function bindAnalysisGlobal() {
    document.addEventListener('keydown', e => {
      if (e.key !== 'Escape') return;
      const win = document.getElementById('pref-analysis');
      if (win && !win.classList.contains('hidden')) closeAnalysis();
      const rate = document.getElementById('pref-rate-overlay');
      if (rate && !rate.classList.contains('hidden')) closeRateSheet();
      const batch = document.getElementById('pref-batch-overlay');
      if (batch && !batch.classList.contains('hidden')) closeBatch();
    });
  }

  function observeBadges() {
    if (typeof MutationObserver === 'undefined') return;
    let timer = 0;
    const schedule = () => {
      if (timer) return;
      timer = setTimeout(() => { timer = 0; paintBadges(); }, 50);
    };
    ['view1', 'lib-list'].forEach(id => {
      const el = document.getElementById(id);
      if (el) new MutationObserver(schedule).observe(el, {childList: true, subtree: true});
    });
  }

  function init() {
    bindPlayer();
    bindRatingOverlay();
    bindBatchOverlay();
    bindTraining();
    if (!fwAnalysis) initAnalysisWindow();
    bindAnalysisGlobal();
    observeBadges();
    refresh();
    loadSemanticDebug();
    // 原生队列/浮窗切歌时同步一次播放页控件
    setInterval(paintPlayer, 900);
  }

  return {
    init, refresh, applyState, openBatch, openRateSheet, openFolderAnalysis,
    closeAnalysis, initAnalysisWindow, analysisFloat: () => fwAnalysis,
    restoreLastAnalysis, badgeHtml, paintBadges, labelOf, loadSemanticDebug,
    get state() { return state; }
  };
})();