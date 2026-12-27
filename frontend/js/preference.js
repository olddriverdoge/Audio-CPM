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
  let analysisTree = null;
  let offlineStatus = null;
  let offlinePollTimer = 0;
  let offlinePanelOpen = false;
  let historyPanelOpen = false;
  // 文件管理内嵌的当前文件夹喜好视图
  let bprefActive = false;
  let bprefDir = '';
  let bprefInclude = true;
  let bprefJob = '';
  let bprefJobDir = '';
  let bprefJobInclude = true;
  let bprefTimer = 0;
  let bprefSeq = 0;
  let bprefTag = '';
  let bprefLast = null;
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
          trainingTimer = setTimeout(tick, 1200);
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

  function rowTags(t) {
    if (!t) return [];
    const raw = Array.isArray(t.styleTags) ? t.styleTags : [];
    const out = [];
    for (const x of raw) {
      const s = String(x || '').trim();
      if (s && out.indexOf(s) < 0) out.push(s);
    }
    if (out.length) return out;
    for (const c of (t.topConcepts || [])) {
      const lab = String((c && c.label) || c || '').trim();
      if (lab && out.indexOf(lab) < 0) out.push(lab);
    }
    return out.slice(0, 6);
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
    const isPending = !!t.pending;
    const side = [];
    if (isPending) side.push('待分析');
    else if (bucket === 'liked') side.push('匹配 ' + Math.round(Number(t.likeScore) || 0));
    else if (bucket === 'disliked') side.push('排斥 ' + Math.round(Number(t.dislikeScore) || 0));
    else side.push('待定');
    const fmt = String(t.format || '').trim();
    if (fmt) side.push(fmt.toUpperCase());
    const tags = isPending ? [] : rowTags(t);
    const icon = t.hasCover
      ? '<span class="lib-row-ico thumb"><img class="lib-thumb" data-thumb="' +
        esc(Api.thumbUrl(p, 48)) + '" alt="" onerror="ThumbMgr.onError(this)"></span>'
      : '<span class="lib-row-ico">' + (isPending ? '…' : (bucket === 'liked' ? '♪' : (bucket === 'disliked' ? '×' : '·'))) + '</span>';
    const tagsHtml = tags.length
      ? '<span class="pref-result-tags">' + tags.map(x => '<span class="pref-tag" data-row-tag="' + esc(x) + '" title="点击按「' + esc(x) + '」筛选">' + esc(x) + '</span>').join('') + '</span>'
      : '';
    return '<div class="lib-row pref-result-row' + (bucket === 'disliked' ? ' pref-row-dislike' : '') +
      (isPending ? ' pref-row-pending' : '') +
      '" data-pref-result-path="' + esc(p) + '" title="' + esc(plain(p) + (tags.length ? ' · ' + tags.join(' / ') : '')) + '">' +
      icon +
      '<span class="lib-row-main"><span class="lib-row-title">' + esc(title) + '</span>' +
      (metaParts.length ? '<span class="lib-row-meta">' + metaParts.join('') + '</span>' : '') +
      tagsHtml +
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
    const viewBtn = document.getElementById('pref-analysis-view');
    const stopBtn = document.getElementById('pref-analysis-stop');
    const resumeBtn = document.getElementById('pref-analysis-resume');
    if (!data) return;
    const p = plain(data.dir || analysisDir || '');
    if (dirEl) dirEl.textContent = p || '尚未选择文件夹';
    if (viewBtn) viewBtn.disabled = !p;
    const running = !!data.running;
    const stopping = !!data.stopping;
    const stopped = !!data.canResume || data.status === 'stopped' || (!!data.partial && !running);
    if (stopBtn) {
      stopBtn.classList.toggle('hidden', !running);
      stopBtn.disabled = stopping;
      stopBtn.textContent = stopping ? '正在停止…' : '停止';
    }
    if (resumeBtn) resumeBtn.classList.toggle('hidden', !(stopped && !running));
    const counts0 = data.counts || {};
    const pendingHint = Number(counts0.pending != null ? counts0.pending : (data.pendingCount || 0)) || 0;
    const total = Number(data.total != null ? data.total : (counts0.total || 0)) || 0;
    const scope = data.includeSubdirs ? '包含子目录' : '仅当前目录';
    if (meta) {
      let txt = '范围：' + scope;
      if (data.modelVersion) txt += ' · 模型 ' + data.modelVersion;
      txt += ' · 已分析 ' + (data.done || counts0.analyzed || 0) + '/' + total + ' 首';
      if (pendingHint > 0) txt += ' · 待分析 ' + pendingHint + ' 首';
      meta.textContent = txt;
    }
    if (prog) {
      prog.classList.remove('hidden');
      if (running) {
        prog.textContent = stopping ? '正在停止：处理完当前曲目后停下并保留进度…' :
          ('正在分析' + (data.current ? '：' + data.current : '…') + '（' + (data.done || 0) + '/' + total + ' 首）');
      } else if (data.status === 'error') {
        prog.textContent = '分析失败：' + (data.error || '未知错误') + '。可在文件管理「喜好分析」视图里点「继续」重试。';
      } else if (stopped) {
        prog.textContent = '已停止：已分析 ' + (data.done || counts0.analyzed || 0) + '/' + total +
          ' 首，进度已保留。点「继续」可接着分析，或点顶部「查看」到文件管理的「喜好分析」视图浏览。';
      } else if (data.cached && data.stale) {
        prog.textContent = '已恢复上次分析结果（由旧模型 ' + (data.modelVersion || '') +
          ' 生成，可能已过期）' + (pendingHint > 0 ? '；还有 ' + pendingHint + ' 首未分析，已放入「不确定（待分析）」' : '') +
          '。点顶部「查看」进入文件管理 → 喜好分析，可用当前模型重新分析。';
      } else if (data.cached) {
        prog.textContent = '已恢复上次分析结果' + (pendingHint > 0 ? '；还有 ' + pendingHint + ' 首未分析' : '') +
          '。点顶部「查看」到文件管理的「喜好分析」视图浏览全部曲目结果。';
      } else if (total) {
        prog.textContent = '这个文件夹还没有分析结果：' + pendingHint + ' 首待分析。点顶部「查看」进入文件管理 → 喜好分析，再点「立即分析」开始。';
      } else {
        prog.textContent = '这个文件夹里没有可分析的音频。';
      }
    }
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
    stopOfflinePoll();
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
    const viewBtn = document.getElementById('pref-analysis-view');
    if (dirEl) dirEl.textContent = '尚未选择文件夹';
    if (meta) meta.textContent = '';
    if (viewBtn) viewBtn.disabled = true;
    const stopBtn = document.getElementById('pref-analysis-stop');
    const resumeBtn = document.getElementById('pref-analysis-resume');
    if (stopBtn) stopBtn.classList.add('hidden');
    if (resumeBtn) resumeBtn.classList.add('hidden');
    if (prog) { prog.classList.remove('hidden'); prog.textContent = text || '在曲库或文件管理进入文件夹后点顶部的「查看」，即可到文件管理的「喜好分析」视图浏览或立即分析。'; }
  }

  function withActiveJobState(st) {
    if (!st) return st;
    const aj = st.activeJob;
    if (aj && aj.running) {
      st.running = true;
      st.status = 'running';
      st.stopping = !!aj.stopping;
      st.done = aj.done || 0;
      st.total = aj.total || st.total || 0;
      st.current = aj.current || '';
    } else if (aj && aj.status === 'stopped' && !st.running) {
      st.partial = true;
      st.canResume = true;
    }
    return st;
  }

  async function jumpToBrowsePref(dir, includeSubdirs) {
    const p = plain(dir || '');
    if (!p) { Utils.toast('先进入一个本地文件夹', 'warn'); return false; }
    try { Store.set(LAST_ANALYSIS_KEY, {dir: p, includeSubdirs: includeSubdirs !== false}); } catch (_) {}
    try { if (typeof App !== 'undefined' && App.openModule) App.openModule('browse'); } catch (_) {}
    try { if (typeof App !== 'undefined' && App.browse) await App.browse(p); } catch (_) {}
    try { bprefEnter(p); } catch (_) {}
    return true;
  }

  function restoreLastAnalysis() {
    let last = null;
    try { last = Store.get(LAST_ANALYSIS_KEY, null); } catch (_) {}
    if (last && last.dir) {
      openFolderAnalysis(last.dir, 'restore', {restore: true, include: last.includeSubdirs !== false});
      return;
    }
    showAnalysisEmpty('在曲库或文件管理进入文件夹后点「喜好分析」；这里只管理进度/历史/离线任务，实际结果在文件管理的「喜好分析」视图里查看。');
  }

  async function openFolderAnalysis(dir, entry, opts) {
    const plainDir = plain(dir || '');
    if (!plainDir) { Utils.toast('先进入一个本地文件夹', 'warn'); return; }
    const include = !(opts && opts.include === false);
    const restore = !!(opts && opts.restore);
    if (!restore) {
      // 曲库、历史文件夹、离线任务里的「查看」统一跳到文件管理内嵌分析视图，不再在浮窗里展示曲目。
      closeAnalysis();
      await jumpToBrowsePref(plainDir, include);
      return;
    }
    if (!openAnalysisWindow()) return;
    const refreshBtn = document.getElementById('pref-analysis-refresh');
    if (refreshBtn) refreshBtn.disabled = false;
    stopAnalysisPoll();
    const seq = ++analysisSeq;
    analysisDir = plainDir;
    analysisInclude = include;
    analysisJob = '';
    const dirEl = document.getElementById('pref-analysis-dir');
    if (dirEl) dirEl.textContent = plainDir;
    try { Store.set(LAST_ANALYSIS_KEY, {dir: plainDir, includeSubdirs: include}); } catch (_) {}
    try {
      const cached = await Api.prefAnalysisCache(plainDir, include);
      if (seq !== analysisSeq) return;
      if (cached && cached.ok && cached.state) {
        const st = withActiveJobState(cached.state);
        paintAnalysis(st);
        const aj = st.activeJob;
        if (st.running && aj && aj.job) {
          analysisJob = aj.job;
          pollAnalysis(seq);
        }
        return;
      }
    } catch (_) {}
    if (seq !== analysisSeq) return;
    paintAnalysis({dir: plainDir, includeSubdirs: include, cached: false, total: 0, done: 0,
      liked: [], disliked: [], uncertain: [], counts: {liked: 0, disliked: 0, uncertain: 0, pending: 0, analyzed: 0, total: 0}});
  }

  async function refreshPopupState() {
    const p = plain(analysisDir || '');
    if (!p) { restoreLastAnalysis(); return; }
    const seq = ++analysisSeq;
    stopAnalysisPoll();
    try {
      const cached = await Api.prefAnalysisCache(p, analysisInclude);
      if (seq !== analysisSeq) return;
      if (cached && cached.state) {
        const st = withActiveJobState(cached.state);
        paintAnalysis(st);
        if (st.running && st.activeJob && st.activeJob.job) {
          analysisJob = st.activeJob.job;
          pollAnalysis(seq);
        } else if (analysisJob) {
          pollAnalysis(seq);
        }
      }
    } catch (e) {
      if (seq === analysisSeq) Utils.toast('刷新状态失败：' + (e.message || e), 'err');
    }
  }

  async function stopPopupAnalysis() {
    const p = plain(analysisDir || '');
    if (!p && !analysisJob) { Utils.toast('没有正在运行的分析任务', 'warn'); return; }
    const btn = document.getElementById('pref-analysis-stop');
    if (btn) btn.disabled = true;
    try {
      const r = await Api.prefAnalysisStop(analysisJob ? {job: analysisJob} : {dir: p, includeSubdirs: analysisInclude});
      if (!r || !r.ok) throw new Error((r && r.error) || '停止失败');
      if (r.stopped) {
        Utils.toast('正在停止：处理完当前曲目后停下并保留进度');
        if (r.job) analysisJob = r.job;
        const seq = ++analysisSeq;
        pollAnalysis(seq);
      } else {
        Utils.toast(r.message || '当前没有运行中的分析任务');
        refreshPopupState();
      }
    } catch (e) {
      Utils.toast('停止失败：' + (e.message || String(e)), 'err');
      refreshPopupState();
    }
  }

  async function resumePopupAnalysis() {
    const p = plain(analysisDir || '');
    if (!p && !analysisJob) { Utils.toast('先选择文件夹', 'warn'); return; }
    const btn = document.getElementById('pref-analysis-resume');
    if (btn) btn.disabled = true;
    try {
      const r = await Api.prefAnalysisResume(analysisJob ? {job: analysisJob, dir: p, includeSubdirs: analysisInclude}
        : {dir: p, includeSubdirs: analysisInclude});
      if (!r || !r.ok) throw new Error((r && r.error) || '继续失败');
      Utils.toast(r.resumed === false && r.running ? '任务正在运行' : '已继续分析');
      if (r.job) analysisJob = r.job;
      if (r.state) paintAnalysis(r.state);
      const seq = ++analysisSeq;
      pollAnalysis(seq);
      loadAnalysisTree();
      if (offlinePanelOpen) loadOfflineStatus();
    } catch (e) {
      Utils.toast('继续失败：' + (e.message || String(e)), 'err');
      refreshPopupState();
    } finally {
      if (btn) btn.disabled = false;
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
          const cached = await Api.prefAnalysisCache(analysisDir, analysisInclude).catch(() => null);
          if (seq !== analysisSeq) return;
          if (cached && cached.state) {
            analysisJob = '';
            paintAnalysis(withActiveJobState(cached.state));
            loadAnalysisTree();
            if (offlinePanelOpen) loadOfflineStatus();
            return;
          }
          throw new Error((d && d.error) || '分析任务丢失');
        }
        paintAnalysis(d);
        if (d.running) analysisTimer = setTimeout(tick, 1000);
        else {
          analysisJob = '';
          loadAnalysisTree();
          if (offlinePanelOpen) loadOfflineStatus();
          try {
            const cached = await Api.prefAnalysisCache(analysisDir, analysisInclude);
            if (seq === analysisSeq && cached && cached.state) paintAnalysis(withActiveJobState(cached.state));
          } catch (_) {}
        }
      } catch (e) {
        if (seq !== analysisSeq) return;
        const prog = document.getElementById('pref-analysis-progress');
        if (prog) { prog.classList.remove('hidden'); prog.textContent = '分析失败：' + (e.message || e); }
      }
    };
    tick();
  }

  /* ---------- 文件管理内嵌：当前文件夹在「正常浏览」与「喜好分析视图」间切换 ---------- */
  function bprefStopPoll() {
    if (bprefTimer) { clearTimeout(bprefTimer); bprefTimer = 0; }
  }

  function bprefSetStatus(text, cls) {
    const el = document.getElementById('browse-pref-status');
    if (!el) return;
    el.textContent = text || '';
    el.className = 'bpv-status' + (cls ? ' ' + cls : '');
  }

  function renderBrowsePref(data) {
    const d = Object.assign({}, data || {});
    const aj = d.activeJob || {};
    if (aj.running) {
      d.running = true;
      d.status = 'running';
      d.stopping = !!aj.stopping;
      d.done = aj.done || 0;
      d.total = aj.total || d.total || 0;
      d.current = aj.current || '';
    } else if (aj.status === 'stopped' && !d.running) {
      d.partial = true;
      d.canResume = true;
    }
    bprefLast = d;
    const counts = d.counts || {};
    const running = !!d.running;
    const stopping = !!d.stopping;
    const cached = !!d.cached;
    const stopped = !running && (!!d.canResume || d.status === 'stopped' || !!d.partial);
    const stopBtn = document.getElementById('browse-pref-stop');
    const resumeBtn = document.getElementById('browse-pref-resume');
    if (stopBtn) {
      stopBtn.classList.toggle('hidden', !running);
      stopBtn.disabled = stopping;
      stopBtn.textContent = stopping ? '正在停止…' : '停止';
    }
    if (resumeBtn) resumeBtn.classList.toggle('hidden', !stopped);
    const pending = Number(counts.pending != null ? counts.pending : (d.pendingCount || 0)) || 0;
    const total = Number(counts.total != null ? counts.total : (d.total || 0)) || 0;
    const analyzed = Number(counts.analyzed != null ? counts.analyzed :
      Math.max(0, (counts.liked || 0) + (counts.disliked || 0) + Math.max(0, (counts.uncertain || 0) - pending))) || 0;
    const allLiked = d.liked || [];
    const allDisliked = d.disliked || [];
    const allUncertain = d.uncertain || [];
    // 风格标签计数：后端已给出展示用统计；旧缓存缺失时前端按行内标签兜底统计
    let tagRows = [];
    if (Array.isArray(d.tagCounts) && d.tagCounts.length) {
      tagRows = d.tagCounts.filter(x => x && x.tag).map(x => ({tag: String(x.tag), count: Number(x.count) || 0}));
    } else {
      const map = {};
      for (const row of allLiked.concat(allDisliked, allUncertain)) {
        if (!row || row.pending) continue;
        for (const tag of rowTags(row)) map[tag] = (map[tag] || 0) + 1;
      }
      tagRows = Object.keys(map).map(tag => ({tag, count: map[tag]}))
        .sort((a, b) => (b.count - a.count) || a.tag.localeCompare(b.tag, 'zh'));
    }
    if (bprefTag && !tagRows.some(x => x.tag === bprefTag)) bprefTag = '';
    const filterTag = bprefTag;
    const matches = row => !filterTag || (rowTags(row).indexOf(filterTag) >= 0);
    const liked = filterTag ? allLiked.filter(matches) : allLiked;
    const disliked = filterTag ? allDisliked.filter(matches) : allDisliked;
    const uncertain = filterTag ? allUncertain.filter(matches) : allUncertain;
    const meta = document.getElementById('browse-pref-meta');
    if (meta) {
      let txt = '范围：' + (d.includeSubdirs === false ? '仅当前目录（不含子目录）' : '含子目录');
      if (running) txt += ' · ' + (stopping ? '正在停止' : '正在分析') + ' ' + (d.done || 0) + '/' + (d.total || 0) + ' 首';
      else if (stopped) txt += ' · 已停止 · 已分析 ' + (d.done || analyzed) + '/' + total + ' 首' + (pending > 0 ? ' · 待分析 ' + pending + ' 首' : '');
      else if (d.status === 'error') txt += ' · 分析失败';
      else if (cached) {
        txt += ' · 模型 ' + (d.modelVersion || '未知') + ' · 已分析 ' + analyzed + '/' + total + ' 首';
        if (pending > 0) txt += ' · 待分析 ' + pending + ' 首';
      } else {
        txt += ' · 尚未分析 · 共 ' + total + ' 首 · 待分析 ' + pending + ' 首';
      }
      meta.textContent = txt;
    }
    if (running) {
      bprefSetStatus(stopping ? '正在停止：处理完当前曲目后停下并保留已分析进度…' :
        ('正在分析' + (d.current ? '：' + d.current : '…') +
        '（' + (d.done || 0) + '/' + (d.total || 0) + ' 首）；结果会按这个文件夹保存。'));
    } else if (stopped) {
      bprefSetStatus('已停止：已分析 ' + (d.done || analyzed) + '/' + total +
        ' 首，进度已保留；点「继续」接着分析，已分析完的曲目不会重复计算。', 'warn');
    } else if (d.status === 'error') {
      bprefSetStatus('分析失败：' + (d.error || '未知错误'), 'err');
    } else if (cached && d.stale) {
      bprefSetStatus('已加载该文件夹最近一次分析结果（由旧模型 ' + (d.modelVersion || '') +
        ' 生成，可能已过期）；未分析或新增的曲目已放入「不确定（待分析）」。可点「立即分析」用当前模型重算。', 'warn');
    } else if (cached && pending > 0) {
      bprefSetStatus('已加载该文件夹分析结果；还有 ' + pending +
        ' 首没有分析，已全部放在「不确定（待分析）」。可点「立即分析」或「加入离线队列」。', 'warn');
    } else if (cached) {
      bprefSetStatus('已加载该文件夹的全部分析结果；当前文件夹的 ' + total + ' 首曲目都已分析。');
    } else if (total === 0) {
      bprefSetStatus('这个文件夹没有可分析的音频文件。');
    } else {
      bprefSetStatus('这个文件夹还没有分析结果：全部 ' + pending +
        ' 首暂列为「不确定（待分析）」。点「立即分析」立即计算，或点「加入离线队列」等充电且电量>80% 时自动分析。', 'warn');
    }
    const tagsEl = document.getElementById('browse-pref-tags');
    if (tagsEl) {
      if (!tagRows.length) {
        tagsEl.innerHTML = '<span class="bpv-tags-empty">' + (running ? '分析完成后可在这里按风格标签筛选' : (analyzed ? '这些曲目还没有可用的风格标签' : '分析完成后这里会出现带数量的风格标签筛选')) + '</span>';
      } else {
        const chips = ['<button type="button" class="bpv-tag-btn' + (!filterTag ? ' on' : '') + '" data-bpv-tag="">全部 <em>' + analyzed + '</em></button>'];
        for (const x of tagRows) {
          chips.push('<button type="button" class="bpv-tag-btn' + (filterTag === x.tag ? ' on' : '') +
            '" data-bpv-tag="' + esc(x.tag) + '" title="只看带「' + esc(x.tag) + '」标签的曲目（' + x.count + ' 首）">' +
            esc(x.tag) + ' <em>' + x.count + '</em></button>');
        }
        tagsEl.innerHTML = chips.join('');
      }
    }
    const setText = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
    setText('bpv-liked-count', (filterTag ? liked.length : (counts.liked || 0)) + ' 首');
    setText('bpv-disliked-count', (filterTag ? disliked.length : (counts.disliked || 0)) + ' 首');
    setText('bpv-uncertain-count', (filterTag ? uncertain.length : (counts.uncertain || 0)) + ' 首' +
      (!filterTag && pending > 0 ? '（待分析 ' + pending + ' 首）' : ''));
    const emptyLiked = filterTag ? ('「' + filterTag + '」下没有可能喜欢的曲目') : (running ? '正在分析中…' : (cached ? '暂时没有明显可能喜欢的曲目' : '尚未分析，暂无喜欢判断'));
    const emptyDisliked = filterTag ? ('「' + filterTag + '」下没有可能不喜欢的曲目') : (running ? '正在分析中…' : (cached ? '暂时没有明显可能不喜欢的曲目' : '尚未分析，暂无不喜欢判断'));
    const emptyUncertain = filterTag ? ('「' + filterTag + '」下没有不确定的曲目') : (running ? '正在分析中…' : (total ? '没有不确定的曲目（未分析的曲目会归到这里）' : '这个文件夹没有音频'));
    renderResultList(document.getElementById('bpv-liked-list'), liked, 'liked', emptyLiked);
    renderResultList(document.getElementById('bpv-disliked-list'), disliked, 'disliked', emptyDisliked);
    renderResultList(document.getElementById('bpv-uncertain-list'), uncertain, 'uncertain', emptyUncertain);
    try { Store.set(LAST_ANALYSIS_KEY, {dir: plain(bprefDir), includeSubdirs: bprefInclude}); } catch (_) {}
  }

  async function bprefLoad() {
    if (!bprefActive || !bprefDir) return;
    if (bprefJob && bprefJobDir === bprefDir && bprefJobInclude === bprefInclude) {
      if (!bprefTimer) bprefPoll(bprefSeq);
      return;
    }
    const seq = ++bprefSeq;
    bprefStopPoll();
    bprefSetStatus('正在读取当前文件夹的分析状态…');
    try {
      const cached = await Api.prefAnalysisCache(bprefDir, bprefInclude);
      if (seq !== bprefSeq || !bprefActive) return;
      if (cached && cached.state) {
        const st = cached.state;
        const aj = st.activeJob || {};
        if (aj.running && aj.job) {
          bprefJob = aj.job;
          bprefJobDir = bprefDir;
          bprefJobInclude = bprefInclude;
        }
        renderBrowsePref(st);
        if (bprefJob && bprefJobDir === bprefDir && bprefJobInclude === bprefInclude) bprefPoll(seq);
      } else {
        renderBrowsePref({dir: bprefDir, includeSubdirs: bprefInclude, cached: false,
          liked: [], disliked: [], uncertain: [], counts: {liked: 0, disliked: 0, uncertain: 0, pending: 0, analyzed: 0, total: 0}});
      }
    } catch (e) {
      if (seq === bprefSeq) bprefSetStatus('读取分析状态失败：' + (e.message || e), 'err');
    }
  }

  function bprefPoll(seq) {
    if (seq !== bprefSeq || !bprefJob) return;
    const tick = async () => {
      bprefTimer = 0;
      if (seq !== bprefSeq || !bprefJob) return;
      try {
        const d = await Api.prefAnalysisState(bprefJob);
        if (seq !== bprefSeq) return;
        if (!d || !d.ok) {
          bprefJob = '';
          await bprefLoad();
          return;
        }
        renderBrowsePref(d);
        if (d.running) {
          bprefTimer = setTimeout(tick, 1000);
        } else {
          bprefJob = '';
          loadAnalysisTree();
          if (offlinePanelOpen) loadOfflineStatus();
          await bprefLoad();
        }
      } catch (e) {
        if (seq === bprefSeq) bprefSetStatus('分析失败：' + (e.message || e), 'err');
      }
    };
    tick();
  }

  async function bprefStartAnalyze() {
    if (!bprefActive || !bprefDir) return;
    const seq = ++bprefSeq;
    bprefStopPoll();
    bprefJob = '';
    bprefSetStatus('正在启动分析…');
    try {
      const r = await Api.prefAnalyze(bprefDir, bprefInclude);
      if (seq !== bprefSeq) return;
      if (!r || !r.ok) throw new Error((r && r.error) || '无法开始分析');
      bprefJob = r.job;
      bprefJobDir = bprefDir;
      bprefJobInclude = bprefInclude;
      if (r.state) renderBrowsePref(r.state);
      bprefPoll(seq);
    } catch (e) {
      if (seq === bprefSeq) {
        bprefSetStatus('无法开始分析：' + (e.message || e), 'err');
        Utils.toast((e.message || String(e)), 'err');
      }
    }
  }

  async function addFolderToOfflineQueue(dir, includeSubdirs) {
    const rawDir = String(dir || '');
    if (!plain(rawDir) || rawDir.indexOf('dav:') === 0) {
      Utils.toast('先进入一个本地文件夹再添加离线任务', 'warn');
      return null;
    }
    try {
      const r = await Api.prefOfflineAdd(plain(rawDir), includeSubdirs !== false);
      if (!r || !r.ok) throw new Error((r && r.error) || '加入队列失败');
      if (r.existing) Utils.toast('这个文件夹已经在离线队列中');
      else Utils.toast('已加入离线队列（仅当前目录）：充电且电量>80% 时每 5 分钟调度一次');
      if (bprefActive && plain(rawDir) === bprefDir) {
        const st = document.getElementById('browse-pref-status');
        if (st) {
          const old = st.textContent || '';
          const tip = r.existing ? '已在离线队列中等待调度。' : '已加入离线队列，等待充电且电量>80% 时自动分析。';
          bprefSetStatus(old ? (tip + ' ' + old) : tip, 'warn');
        }
      }
      if (offlinePanelOpen) loadOfflineStatus();
      return r;
    } catch (e) {
      Utils.toast('加入离线队列失败：' + (e.message || String(e)), 'err');
      return null;
    }
  }

  function bprefEnter(dir) {
    const plainDir = plain(dir || '');
    if (!plainDir || String(dir || '').indexOf('dav:') === 0) {
      Utils.toast('当前不是本地目录', 'warn');
      return false;
    }
    if (bprefActive && bprefDir === plainDir) {
      if (!bprefJob) bprefLoad();
      return true;
    }
    bprefStopPoll();
    bprefActive = true;
    bprefDir = plainDir;
    bprefInclude = false;  // 分析视图只呈现当前目录下的文件，不纳入任何子目录，与曲库文件夹视图一致
    bprefTag = '';
    bprefLast = null;
    bprefJob = '';
    bprefJobDir = '';
    bprefJobInclude = bprefInclude;
    bprefSeq++;
    const view1 = document.getElementById('view1');
    const pv = document.getElementById('browse-pref-view');
    const sortbar = document.querySelector('#fw-browse .sortbar');
    if (view1) view1.classList.add('hidden');
    if (sortbar) sortbar.classList.add('hidden');
    if (pv) pv.classList.remove('hidden');
    const btn = document.getElementById('browse-pref-btn');
    if (btn) btn.classList.add('on');
    const hbtn = document.getElementById('fw-browse-pref-head-btn');
    if (hbtn) { hbtn.classList.add('on'); hbtn.textContent = '返回浏览'; hbtn.title = '返回普通文件浏览'; }
    const meta = document.getElementById('browse-pref-meta');
    if (meta) meta.textContent = plainDir;
    bprefSetStatus('正在读取当前文件夹的分析状态…');
    bprefLoad();
    return true;
  }

  function bprefExit() {
    bprefActive = false;
    bprefSeq++;
    bprefStopPoll();
    bprefJob = '';
    bprefJobDir = '';
    const pv = document.getElementById('browse-pref-view');
    const view1 = document.getElementById('view1');
    const sortbar = document.querySelector('#fw-browse .sortbar');
    if (pv) pv.classList.add('hidden');
    if (view1) view1.classList.remove('hidden');
    if (sortbar) sortbar.classList.remove('hidden');
    const btn = document.getElementById('browse-pref-btn');
    if (btn) btn.classList.remove('on');
    const hbtn = document.getElementById('fw-browse-pref-head-btn');
    if (hbtn) { hbtn.classList.remove('on'); hbtn.textContent = '喜好分析'; hbtn.title = '打开当前文件夹的喜好分析视图'; }
    try { if (typeof bv !== 'undefined' && bv && bv.render) bv.render(); } catch (_) {}
  }

  async function bprefStopAnalyze() {
    if (!bprefActive || !bprefDir) return;
    const btn = document.getElementById('browse-pref-stop');
    if (btn) btn.disabled = true;
    try {
      const opts = (bprefJob && bprefJobDir === bprefDir) ? {job: bprefJob}
        : {dir: bprefDir, includeSubdirs: bprefInclude};
      const r = await Api.prefAnalysisStop(opts);
      if (!r || !r.ok) throw new Error((r && r.error) || '停止失败');
      if (r.stopped) {
        Utils.toast('正在停止：处理完当前曲目后停下并保留进度');
        if (r.job) { bprefJob = r.job; bprefJobDir = bprefDir; bprefJobInclude = bprefInclude; }
        if (r.state) renderBrowsePref(r.state);
        if (!bprefTimer) bprefPoll(++bprefSeq);
        else { bprefStopPoll(); bprefPoll(++bprefSeq); }
      } else {
        Utils.toast(r.message || '当前没有运行中的分析任务');
        bprefLoad();
      }
    } catch (e) {
      Utils.toast('停止失败：' + (e.message || String(e)), 'err');
      bprefLoad();
    }
  }

  async function bprefResumeAnalyze() {
    if (!bprefActive || !bprefDir) return;
    const btn = document.getElementById('browse-pref-resume');
    if (btn) btn.disabled = true;
    try {
      const r = await Api.prefAnalysisResume({dir: bprefDir, includeSubdirs: bprefInclude});
      if (!r || !r.ok) throw new Error((r && r.error) || '继续失败');
      const seq = ++bprefSeq;
      bprefStopPoll();
      if (r.job) { bprefJob = r.job; bprefJobDir = bprefDir; bprefJobInclude = bprefInclude; }
      if (r.state) renderBrowsePref(r.state);
      bprefSetStatus('已从上次停止的位置继续分析…');
      if (bprefJob) bprefPoll(seq); else bprefLoad();
    } catch (e) {
      Utils.toast('继续失败：' + (e.message || String(e)), 'err');
      bprefLoad();
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function toggleBrowsePrefView(dir) {
    if (bprefActive) {
      if (plain(dir || '') === bprefDir) { bprefExit(); return false; }
      bprefExit();
    }
    return bprefEnter(dir);
  }

  function bindBrowsePref() {
    const byId = id => document.getElementById(id);
    const back = byId('browse-pref-back');
    if (back) back.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); bprefExit(); });
    const reload = byId('browse-pref-reload');
    if (reload) reload.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); bprefLoad(); });
    const run = byId('browse-pref-run');
    if (run) run.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); bprefStartAnalyze(); });
    const stop = byId('browse-pref-stop');
    if (stop) stop.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); bprefStopAnalyze(); });
    const resume = byId('browse-pref-resume');
    if (resume) resume.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); bprefResumeAnalyze(); });
    const queue = byId('browse-pref-queue');
    if (queue) queue.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation();
      addFolderToOfflineQueue(bprefDir, bprefInclude);
    });
    const tagsEl = byId('browse-pref-tags');
    if (tagsEl) tagsEl.addEventListener('click', e => {
      const btn = e.target.closest('[data-bpv-tag]');
      if (!btn || !tagsEl.contains(btn)) return;
      e.preventDefault(); e.stopPropagation();
      bprefTag = btn.dataset.bpvTag || '';
      if (bprefLast) renderBrowsePref(bprefLast);
    });
    const pv = byId('browse-pref-view');
    if (pv) pv.addEventListener('click', e => {
      const tagBtn = e.target.closest('[data-row-tag]');
      if (tagBtn && pv.contains(tagBtn)) {
        e.preventDefault(); e.stopPropagation();
        bprefTag = (bprefTag === tagBtn.dataset.rowTag) ? '' : tagBtn.dataset.rowTag;
        if (bprefLast) renderBrowsePref(bprefLast);
        return;
      }
      const row = e.target.closest('[data-pref-result-path]');
      if (!row) return;
      try {
        if (typeof PlayMgr !== 'undefined' && PlayMgr.play) PlayMgr.play(row.dataset.prefResultPath);
      } catch (_) {}
    });
    document.addEventListener('ac2:browse-changed', e => {
      if (!bprefActive) return;
      const p = e && e.detail && e.detail.path;
      if (!p || p.indexOf('dav:') === 0) return;
      if (plain(p) === bprefDir && !bprefJob) return;
      bprefEnter(p);
    });
  }

  /* ---------- 已分析文件夹：按目录层级浏览历史结果 ---------- */
  function fmtClock(ts) {
    const n = Number(ts) || 0;
    if (!n) return '—';
    const d = new Date(n * 1000);
    const now = new Date();
    const hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    if (d.toDateString() === now.toDateString()) return hm;
    return (d.getMonth() + 1) + '-' + d.getDate() + ' ' + hm;
  }

  function baseName(p) {
    const s = plain(p);
    const parts = s.split(/[\\/]+/).filter(Boolean);
    return parts.length ? parts[parts.length - 1] : s;
  }

  function treeOpenBtnHtml(node) {
    const c = node.counts || {};
    const badge = (node.stale ? '旧模型 · ' : '') + '喜欢' + (c.liked || 0) + ' / 不喜欢' + (c.disliked || 0);
    return '<button type="button" class="pref-tree-open" data-tree-dir="' + esc(node.dir) +
      '" data-tree-include="' + (node.includeSubdirs === false ? '0' : '1') +
      '" title="' + esc(node.dir) + '"><span class="pref-tree-name">' + esc(node.name || baseName(node.dir)) +
      '</span><span class="pref-tree-badge' + (node.stale ? ' stale' : '') + '">' + esc(badge) + '</span></button>';
  }

  function treeNodeHtml(node, depth) {
    // 把“只有一个未分析子节点”的路径链折叠成一行（如 storage / emulated / 0 / Music），
    // 避免单文件夹在深层绝对路径下展开出一长串无意义层级。
    let cur = node;
    let label = cur.name || baseName(cur.dir);
    while (!cur.cached && (cur.children || []).length === 1 && !cur.children[0].cached) {
      cur = cur.children[0];
      label += ' / ' + (cur.name || baseName(cur.dir));
    }
    const kids = cur.children || [];
    if (kids.length) {
      const open = depth < 2 ? ' open' : '';
      return '<details class="pref-tree-details"' + open + '><summary>' + esc(label) +
        (cur.cached ? ' <span class="pref-tree-badge' + (cur.stale ? ' stale' : '') + '">已分析</span>' : '') +
        '</summary><div class="pref-tree-children">' +
        (cur.cached ? treeOpenBtnHtml(cur) : '') +
        kids.map(ch => treeNodeHtml(ch, depth + 1)).join('') +
        '</div></details>';
    }
    return cur.cached ? ('<div class="pref-tree-node">' + treeOpenBtnHtml(cur) + '</div>') : '';
  }

  function renderAnalysisTree(r) {
    const treeEl = document.getElementById('pref-analysis-tree');
    const cnt = document.getElementById('pref-analysis-history-count');
    analysisTree = r || null;
    if (cnt) cnt.textContent = String((r && (r.count || (r.folders || []).length)) || 0);
    if (!treeEl) return;
    const tree = (r && r.tree) || [];
    if (!r || !r.ok || !tree.length) {
      treeEl.innerHTML = '<div class="pref-result-empty">还没有分析记录。在文件管理进入一个文件夹后点「喜好分析」视图里的「立即分析」，或在视图里把它加入离线任务，完成后会按文件夹结构显示在这里。</div>';
      return;
    }
    treeEl.innerHTML = tree.map(n => treeNodeHtml(n, 0)).join('');
    treeEl.querySelectorAll('[data-tree-dir]').forEach(btn => {
      if (keyOf(btn.dataset.treeDir) === keyOf(analysisDir)) btn.classList.add('on');
    });
  }

  async function loadAnalysisTree() {
    try {
      const r = await Api.prefAnalysisFolders();
      renderAnalysisTree(r);
      return r;
    } catch (e) {
      const treeEl = document.getElementById('pref-analysis-tree');
      if (treeEl) treeEl.innerHTML = '<div class="pref-result-empty">读取已分析文件夹失败：' + esc(e.message || e) + '</div>';
      return null;
    }
  }

  /* ---------- 离线分析队列与 5 分钟充电门槛调度 ---------- */
  function offlineTaskHtml(t) {
    const p = t.path || plain(t.dir || '');
    const status = t.status || 'waiting';
    const chip = {waiting: '等待条件', running: '分析中', paused: '已停止', done: '已完成', error: '失败'}[status] || status;
    const sub = [];
    sub.push(t.includeSubdirs === false ? '仅当前目录' : '包含子目录');
    if (status === 'waiting') sub.push('等待：充电且电量>80%');
    else if (status === 'running') sub.push('进度 ' + (t.done || 0) + '/' + (t.total || 0));
    else if (status === 'paused') sub.push('已分析 ' + (t.done || 0) + '/' + (t.total || 0) + ' 首 · 进度已保留，可继续');
    else if (status === 'done') {
      const c = t.counts || null;
      sub.push('已分析 ' + (t.total || 0) + ' 首' + (c ? (' · 可能喜欢 ' + (c.liked || 0) + ' / 可能不喜欢 ' + (c.disliked || 0)) : ''));
    } else if (status === 'error') sub.push('失败：' + (t.error || '未知错误'));
    if (t.modelVersion) sub.push('模型 ' + t.modelVersion);
    sub.push('加入 ' + fmtClock(t.createdAt));
    const actions = [];
    if (status === 'done' || status === 'paused') {
      actions.push('<button type="button" class="small" data-offline-view="' + t.id + '">查看</button>');
    }
    if (status === 'running') {
      actions.push('<button type="button" class="small" data-offline-stop="' + t.id + '">停止</button>');
    } else if (status === 'paused' || status === 'error') {
      actions.push('<button type="button" class="small" data-offline-resume="' + t.id + '">继续</button>');
    }
    if (status !== 'running') {
      actions.push('<button type="button" class="small" data-offline-remove="' + t.id + '">移除</button>');
    }
    return '<div class="pref-offline-row" data-offline-id="' + t.id + '">' +
      '<div class="pref-offline-main"><span class="pref-offline-path" title="' + esc(p) + '">' + esc(baseName(p)) + '</span>' +
      '<span class="pref-offline-sub" title="' + esc(sub.join(' · ')) + '">' + esc(sub.join(' · ')) + '</span></div>' +
      '<span class="pref-offline-chip ' + esc(status) + '">' + esc(chip) + '</span>' +
      '<span class="pref-offline-actions">' + actions.join('') + '</span></div>';
  }

  function stopOfflinePoll() {
    if (offlinePollTimer) { clearTimeout(offlinePollTimer); offlinePollTimer = 0; }
  }

  function scheduleOfflinePoll() {
    stopOfflinePoll();
    if (!offlinePanelOpen || !offlineStatus) return;
    const c = offlineStatus.counts || {};
    const sch = offlineStatus.scheduler || {};
    let ms = 0;
    if ((c.running || 0) > 0 || sch.trainingRunning) ms = 5000;      // 只有任务真正在跑才 5 秒刷新进度
    else if ((c.waiting || 0) > 0) ms = 30000;                         // 仅等待时低频刷新，避免高频探测
    if (ms) offlinePollTimer = setTimeout(() => { offlinePollTimer = 0; loadOfflineStatus(); }, ms);
  }

  function renderOffline(st) {
    offlineStatus = st || null;
    const sch = (st && st.scheduler) || {};
    const counts = (st && st.counts) || {};
    const pending = (counts.waiting || 0) + (counts.running || 0) + (counts.paused || 0);
    const cnt = document.getElementById('pref-analysis-offline-count');
    if (cnt) cnt.textContent = String(pending || ((st && st.tasks) || []).length || 0);
    const box = document.getElementById('pref-offline-status');
    if (box) {
      if (!st) box.textContent = '正在读取离线任务状态…';
      else {
        const lines = [];
        const intervalMin = Math.max(1, Math.round(Number(sch.intervalSec || 300) / 60));
        lines.push('规则：' + (sch.gateText || '正在充电且电量高于 80%') + ' · 每 ' + intervalMin + ' 分钟检查一次');
        const next = Number(sch.nextCheckAt) || 0;
        if (next) {
          const mins = Math.max(0, Math.ceil((next * 1000 - Date.now()) / 60000));
          lines.push('下次检查：' + fmtClock(next) + '（约 ' + mins + ' 分钟后）');
        } else {
          lines.push('下次检查：调度线程尚未启动');
        }
        const lc = sch.lastCheck;
        if (lc) {
          lines.push('上次检查：' + fmtClock(lc.at) + ' · ' + (lc.charging ? '充电中' : '未充电') +
            ' · 电量 ' + Math.round(Number(lc.percent) || 0) + '% · ' + (lc.eligible ? '满足条件' : '未满足'));
        } else {
          lines.push('上次检查：尚未检查（打开界面不会探测电池）');
        }
        if (sch.lastOutcome) lines.push('最近结果：' + sch.lastOutcome);
        if (sch.trainingRunning) lines.push('模型训练正在运行…');
        if (sch.workerRunning) lines.push('离线分析正在运行…');
        if (!sch.started) lines.push('提示：后台调度线程未启动，可点「立即检查」手动判断一次。');
        box.textContent = lines.join('\n');
      }
    }
    const list = document.getElementById('pref-offline-list');
    if (list) {
      const tasks = (st && st.tasks) || [];
      list.innerHTML = tasks.length ? tasks.map(offlineTaskHtml).join('') :
        '<div class="pref-result-empty">队列为空：请到文件管理的「喜好分析」视图或文件夹操作栏，把文件夹加入离线任务。</div>';
    }
    scheduleOfflinePoll();
  }

  async function loadOfflineStatus() {
    try {
      const st = await Api.prefOfflineStatus();
      renderOffline(st);
      return st;
    } catch (e) {
      const box = document.getElementById('pref-offline-status');
      if (box) box.textContent = '读取离线任务状态失败：' + (e.message || e);
    }
  }

  function setHistoryPanel(open) {
    historyPanelOpen = !!open;
    const panel = document.getElementById('pref-analysis-history');
    const btn = document.getElementById('pref-analysis-history-toggle');
    if (panel) panel.classList.toggle('hidden', !historyPanelOpen);
    if (btn) btn.classList.toggle('on', historyPanelOpen);
    if (historyPanelOpen) loadAnalysisTree();
  }

  function setOfflinePanel(open) {
    offlinePanelOpen = !!open;
    const panel = document.getElementById('pref-analysis-offline');
    const btn = document.getElementById('pref-analysis-offline-toggle');
    if (panel) panel.classList.toggle('hidden', !offlinePanelOpen);
    if (btn) btn.classList.toggle('on', offlinePanelOpen);
    if (offlinePanelOpen) loadOfflineStatus();
    else stopOfflinePoll();
  }

  async function addCurrentToOfflineQueue() {
    if (!analysisDir) { Utils.toast('先进入一个本地文件夹再添加离线任务', 'warn'); return; }
    try {
      const r = await Api.prefOfflineAdd(analysisDir, analysisInclude);
      if (!r || !r.ok) throw new Error((r && r.error) || '加入队列失败');
      if (r.status) renderOffline(r.status);
      setOfflinePanel(true);
      Utils.toast(r.existing ? '这个文件夹已经在离线队列中' : '已加入离线队列（仅当前目录）：充电且电量>80% 时每 5 分钟调度一次');
    } catch (e) {
      Utils.toast((e.message || String(e)), 'err');
    }
  }

  async function removeOfflineTask(id) {
    try {
      const r = await Api.prefOfflineRemove(id);
      if (!r || !r.ok) throw new Error((r && r.error) || '移除失败');
      if (r.status) renderOffline(r.status);
    } catch (e) {
      Utils.toast((e.message || String(e)), 'err');
    }
  }

  async function stopOfflineTask(id) {
    try {
      const r = await Api.prefOfflineStop(id);
      if (!r || !r.ok) throw new Error((r && r.error) || '停止失败');
      if (r.status) renderOffline(r.status);
      Utils.toast(r.message || '正在停止离线分析任务');
    } catch (e) {
      Utils.toast('停止离线任务失败：' + (e.message || String(e)), 'err');
    }
  }

  async function resumeOfflineTask(id) {
    try {
      const r = await Api.prefOfflineResume(id);
      if (!r || !r.ok) throw new Error((r && r.error) || '继续失败');
      if (r.status) renderOffline(r.status);
      Utils.toast(r.message || '已恢复排队');
      if (r.started) loadOfflineStatus();
    } catch (e) {
      Utils.toast('继续离线任务失败：' + (e.message || String(e)), 'err');
    }
  }

  async function clearDoneOffline() {
    if (!window.confirm('清除已完成和失败的离线任务记录？等待中/运行中的任务不受影响。')) return;
    try {
      const r = await Api.prefOfflineClear();
      if (!r || !r.ok) throw new Error((r && r.error) || '清除失败');
      renderOffline(r.status);
    } catch (e) {
      Utils.toast((e.message || String(e)), 'err');
    }
  }

  async function checkOfflineNow() {
    const btn = document.getElementById('pref-offline-check');
    if (btn) btn.disabled = true;
    try {
      const r = await Api.prefOfflineCheck();
      if (!r || !r.ok) throw new Error((r && r.error) || '检查失败');
      const tick = r.tick || {};
      if (r.status) renderOffline(r.status);
      if (tick.eligible) {
        const acts = tick.actions || [];
        if (acts.indexOf('train') >= 0) Utils.toast('满足条件，已开始自动训练；离线队列稍后继续');
        else if (acts.indexOf('analysis') >= 0) Utils.toast('满足条件，已开始处理离线分析队列');
        else Utils.toast(tick.reason || '满足条件，但没有待处理任务');
      } else {
        Utils.toast(tick.reason || '当前不满足充电且电量>80%的条件');
      }
    } catch (e) {
      Utils.toast('检查失败：' + (e.message || e), 'err');
    } finally {
      if (btn) btn.disabled = false;
    }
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
        loadAnalysisTree();
        loadOfflineStatus();
        if (pendingAnalysisOpen) { pendingAnalysisOpen = false; return; }
        restoreLastAnalysis();
      }
    });
    fwAnalysis.onToggle(open => {
      if (!open) { stopAnalysisPoll(); stopOfflinePoll(); analysisSeq++; }
    });
    const refresh = document.getElementById('pref-analysis-refresh');
    if (refresh) refresh.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation();
      refreshPopupState();
      loadAnalysisTree();
      if (offlinePanelOpen) loadOfflineStatus();
    });
    const viewBtn = document.getElementById('pref-analysis-view');
    if (viewBtn) viewBtn.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation();
      if (!analysisDir) { Utils.toast('先进入一个本地文件夹再看结果', 'warn'); return; }
      openFolderAnalysis(analysisDir, 'popup', {include: analysisInclude});
    });
    const popupStop = document.getElementById('pref-analysis-stop');
    if (popupStop) popupStop.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); stopPopupAnalysis(); });
    const popupResume = document.getElementById('pref-analysis-resume');
    if (popupResume) popupResume.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); resumePopupAnalysis(); });
    const htoggle = document.getElementById('pref-analysis-history-toggle');
    if (htoggle) htoggle.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation(); setHistoryPanel(!historyPanelOpen);
    });
    const hreload = document.getElementById('pref-analysis-history-reload');
    if (hreload) hreload.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation(); loadAnalysisTree();
    });
    const otoggle = document.getElementById('pref-analysis-offline-toggle');
    if (otoggle) otoggle.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation(); setOfflinePanel(!offlinePanelOpen);
    });
    const oreload = document.getElementById('pref-offline-reload');
    if (oreload) oreload.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation(); loadOfflineStatus();
    });
    const oclear = document.getElementById('pref-offline-clear');
    if (oclear) oclear.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation(); clearDoneOffline();
    });
    const ocheck = document.getElementById('pref-offline-check');
    if (ocheck) ocheck.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation(); checkOfflineNow();
    });
    win.addEventListener('click', e => {
      const row = e.target.closest('[data-pref-result-path]');
      if (row) {
        try { PlayMgr.play(row.dataset.prefResultPath); } catch (_) {}
        return;
      }
      const tbtn = e.target.closest('[data-tree-dir]');
      if (tbtn) {
        e.preventDefault(); e.stopPropagation();
        openFolderAnalysis(tbtn.dataset.treeDir, 'history', {
          include: tbtn.dataset.treeInclude !== '0', cachedOnly: true
        });
        return;
      }
      const vbtn = e.target.closest('[data-offline-view]');
      if (vbtn && offlineStatus) {
        const id = Number(vbtn.dataset.offlineView);
        const task = (offlineStatus.tasks || []).find(t => Number(t.id) === id);
        if (task) openFolderAnalysis(task.path || plain(task.dir), 'offline', {
          include: task.includeSubdirs !== false, cachedOnly: true
        });
        return;
      }
      const rbtn = e.target.closest('[data-offline-remove]');
      if (rbtn) {
        e.preventDefault(); e.stopPropagation();
        removeOfflineTask(Number(rbtn.dataset.offlineRemove));
        return;
      }
      const sbtn = e.target.closest('[data-offline-stop]');
      if (sbtn) {
        e.preventDefault(); e.stopPropagation();
        stopOfflineTask(Number(sbtn.dataset.offlineStop));
        return;
      }
      const resbtn = e.target.closest('[data-offline-resume]');
      if (resbtn) {
        e.preventDefault(); e.stopPropagation();
        resumeOfflineTask(Number(resbtn.dataset.offlineResume));
        return;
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
    bindBrowsePref();
    observeBadges();
    refresh();
    loadSemanticDebug();
    loadAnalysisTree();
    // 播放页评价控件由 Player.onMeta（切歌/清空/同步）和 applyState（评价变化）事件驱动，
    // 不再每 900ms 定时刷新。
  }

  return {
    init, refresh, applyState, openBatch, openRateSheet, openFolderAnalysis,
    closeAnalysis, initAnalysisWindow, analysisFloat: () => fwAnalysis,
    toggleBrowsePrefView, enterBrowsePref: bprefEnter, exitBrowsePref: bprefExit,
    addFolderToOfflineQueue, refreshBrowsePref: bprefLoad,
    browsePrefActive: () => bprefActive, browsePrefDir: () => bprefDir,
    restoreLastAnalysis, badgeHtml, paintBadges, labelOf, loadSemanticDebug,
    get state() { return state; }
  };
})();