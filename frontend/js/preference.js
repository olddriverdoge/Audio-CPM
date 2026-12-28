/* ---------------- PrefUI：显式喜好评价、训练模块、文件夹喜好分析 ---------------- */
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
  let badgeRaf = 0;
  let fwAnalysis = null;
  let offlineStatus = null;
  let offlinePollTimer = 0;
  let taskFilter = '';
  // 目录行分析状态徽标（统一状态机）
  const dirStatusMap = new Map();
  let dirBadgeTimer = 0;
  // 文件行喜好分析标签（来自 /api/preference/file_badges，只读已分析结果）
  const fileStatusMap = new Map();
  let fileBadgeTimer = 0;
  let fileBadgeForce = false;
  let fileBadgeSig = '';
  // 投票明细：结果行渲染时记录 path -> {title, detail}
  const voteRowMap = new Map();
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
  const GUIDE_KEY = 'ac3_pref_guide_dismissed';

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
  // 第一列标签优先级：手动评价（★N / 不喜欢）> 喜好分析结果（👍 N / 👎 N / 待定）
  function badgeText(path) {
    const lab = labelOf(path);
    if (lab.disliked) return {cls: 'dislike', text: '不喜欢', title: '手动评价：不喜欢'};
    if (Number(lab.rating) > 0) return {cls: 'like', text: '★' + lab.rating, title: '手动评价：' + lab.rating + ' 星'};
    const info = fileStatusMap.get(keyOf(path));
    if (!info || info.pending || !info.bucket) return null;
    const src = (info.inherited && info.sourceName)
      ? (' · 继承自上层目录「' + info.sourceName + '」的含子目录分析') : ' · 来自当前文件夹的喜好分析';
    const stale = info.stale ? '（旧模型结果，重新分析后会更新）' : '';
    const score = info.bucket === 'liked' ? info.likeScore : (info.bucket === 'disliked' ? info.dislikeScore : null);
    const sc = (score != null && isFinite(Number(score))) ? ' ' + Math.round(Number(score)) : '';
    if (info.bucket === 'liked') {
      const v = Number(info.likedVotes) > 0 ? Number(info.likedVotes) : 1;
      const tot = Number(info.modelCount) > 0 ? Number(info.modelCount) : 1;
      return {cls: 'like', text: '👍 ' + v,
              title: '喜好分析：可能喜欢（匹配' + sc + ' · 喜欢 ' + v + '/' + tot + ' 票）' + src + stale};
    }
    if (info.bucket === 'disliked') {
      const v = Number(info.dislikedVotes) > 0 ? Number(info.dislikedVotes) : 1;
      const tot = Number(info.modelCount) > 0 ? Number(info.modelCount) : 1;
      return {cls: 'dislike', text: '👎 ' + v,
              title: '喜好分析：可能不喜欢（排斥' + sc + ' · 不喜欢 ' + v + '/' + tot + ' 票）' + src + stale};
    }
    return {cls: 'uncertain', text: '待定', title: '喜好分析：待定（两组特征边界附近）' + src + stale};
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
        const t = b ? (b.title || '') : '';
        if (t) { if (el.title !== t) el.title = t; }
        else if (el.title) el.removeAttribute('title');
      });
    });
  }

  async function refreshFileBadges(force) {
    const paths = [];
    document.querySelectorAll('#view1 [data-pref-badge-path], #lib-list [data-pref-badge-path]').forEach(el => {
      const p = el.dataset.prefBadgePath || '';
      if (p && p.indexOf('dav:') !== 0 && paths.indexOf(p) < 0 && paths.length < 600) paths.push(p);
    });
    const sig = paths.join('|');
    if (!force && sig === fileBadgeSig) { paintBadges(); return; }
    fileBadgeSig = sig;
    if (!paths.length) { paintBadges(); return; }
    try {
      const r = await Api.prefFileBadges(paths);
      const items = (r && r.items) || {};
      paths.forEach(p => {
        const k = keyOf(p);
        if (items[p]) fileStatusMap.set(k, items[p]);
        else fileStatusMap.delete(k);
      });
    } catch (_) {}
    paintBadges();
  }

  function scheduleFileBadges(force) {
    if (force) fileBadgeForce = true;
    if (fileBadgeTimer) return;
    fileBadgeTimer = setTimeout(() => {
      fileBadgeTimer = 0;
      const f = fileBadgeForce;
      fileBadgeForce = false;
      refreshFileBadges(f);
    }, 90);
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

  /* ---------- 个人喜好模型：训练与理解 ---------- */
  function currentPublishedModels() {
    if (state && Array.isArray(state.publishedModels)) return state.publishedModels;
    if (modelsData && Array.isArray(modelsData.publishedModels)) return modelsData.publishedModels;
    return [];
  }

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
    const status = document.getElementById('pref-train-status');
    if (status) {
      let text = '';
      if (running) {
        text = (trState.message || '准备训练…');
        if (trState.total) text += '（' + (trState.done || 0) + '/' + trState.total + '）';
      } else if (trState.phase === 'error' && trState.error) {
        text = '训练失败：' + trState.error;
      }
      status.textContent = text;
      status.classList.toggle('hidden', !text);
      status.classList.toggle('err', trState.phase === 'error' && !!trState.error);
    }
    const pubList = currentPublishedModels();
    const votersEl = document.getElementById('pref-voters');
    if (votersEl) {
      if (pubList.length) {
        const names = pubList.map(m => (m && m.name) ? m.name : '未命名').join('、');
        votersEl.innerHTML = '<b>参与打分</b>：' + esc(names) + '（' + pubList.length + ' 个已发布模型）';
        votersEl.classList.remove('empty');
      } else {
        votersEl.innerHTML = '<b>参与打分</b>：暂无已发布模型 · 训练后点模型卡「发布」加入投票';
        votersEl.classList.add('empty');
      }
    }
    const auto = document.getElementById('pref-auto-train');
    if (auto && state && state.auto) auto.checked = !!state.auto.enabled;
    const report = document.getElementById('pref-report');
    const fromEl = document.getElementById('pref-report-from');
    if (report) {
      if (state && state.model && state.model.summary) {
        report.textContent = state.model.summary;
        report.classList.remove('empty');
        if (fromEl) {
          const m = state.model;
          fromEl.textContent = '来自模型：' + (m.name || '未命名') +
            (m.kind ? '（' + (m.kind === 'sub' ? '子模型' : '主模型') + '）' : '');
        }
      } else {
        report.textContent = '完成一次训练后，这里会用文字写出模型目前对你喜好的理解。';
        report.classList.add('empty');
        if (fromEl) fromEl.textContent = '';
      }
    }
    const head = document.getElementById('pref-head-state');
    if (head && state) {
      head.textContent = pubList.length ? ('已发布 ' + pubList.length + ' 个模型') : '暂无已发布模型';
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
        refreshModels().catch(() => {});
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

  /* ---------- 多模型管理（主模型 / 子模型、发布、追加重训） ---------- */
  let modelsData = null;
  let modelPollTimer = 0;
  const modelEdit = {mode: 'create', id: 0, kind: 'main', fps: new Set(), tracks: new Map()};

  function modelDisplayName(m) {
    return (m && m.name) ? m.name : ((m && m.kind === 'sub') ? '子模型' : '主模型');
  }

  function fmtWhen(ts) {
    if (!ts) return '';
    try {
      const d = new Date(Number(ts) * 1000);
      return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    } catch (_) { return ''; }
  }

  async function refreshModels() {
    try {
      const r = await Api.prefModels();
      if (r && r.ok) {
        modelsData = r;
        // 保持顶部「参与打分」名单与列表「已发布」徽标即时同步（即使 state 还没重新拉）
        if (state) {
          state.publishedModels = (r.publishedModels || (r.models || []).filter(m => m.status === 'published' && m.hasWeights).map(m => ({id: m.id, name: m.name, kind: m.kind})));
        }
      }
    } catch (_) {}
    renderModels();
  }

  let modelKindFilter = 'all';
  let modelSearch = '';

  function renderModels() {
    const el = document.getElementById('pref-models-list');
    if (!el) return;
    const d = modelsData || {models: [], pools: {liked: [], disliked: []}, training: {}};
    const tr = d.training || {};
    const likedTotal = (d.pools && d.pools.liked) ? d.pools.liked.length : 0;
    const dislikedTotal = (d.pools && d.pools.disliked) ? d.pools.disliked.length : 0;
    const busy = !!tr.running;
    const trainMid = busy ? Number(tr.modelId || 0) : 0;
    const kw = modelSearch.trim().toLowerCase();
    let models = (d.models || []).filter(m =>
      (modelKindFilter === 'all' || (m.kind || 'main') === modelKindFilter) &&
      (!kw || ((m.name || '') + ' ' + (modelDisplayName(m) || '')).toLowerCase().indexOf(kw) >= 0));
    if (!models.length) {
      el.innerHTML = '<div class="pref-models-empty">' + ((d.models || []).length
        ? '没有匹配当前筛选的模型。'
        : '还没有模型。点「新建模型」按不同喜好类别分别建主模型或子模型，训练后点「发布」即可参与打分；打星曲目 ' + likedTotal +
          ' 首，共享不喜欢 ' + dislikedTotal + ' 首。') + '</div>';
      paintTraining();
      return;
    }
    el.innerHTML = models.map(m => {
      const isTraining = busy && trainMid === Number(m.id);
      const isPub = m.status === 'published';
      const kindChip = m.kind === 'sub'
        ? '<span class="pref-model-chip">子模型</span>'
        : '<span class="pref-model-chip main">主模型</span>';
      const statusChip = isPub
        ? '<span class="pref-model-chip pub">已发布</span>'
        : '<span class="pref-model-chip draft">草稿</span>';
      const nTracks = (m.trainTracks || []).length;
      const prog = isTraining
        ? '<div class="pref-model-prog">' + esc(tr.message || '训练中…') + ' ' + Number(tr.done || 0) + '/' + Number(tr.total || 0) + '</div>'
        : '';
      const srcLine = m.kind === 'sub'
        ? ('训练曲目：曲库已选 ' + nTracks + ' 首；共享不喜欢 ' + dislikedTotal + ' 首')
        : ('训练曲目：全部打星喜欢 ' + likedTotal + ' 首；共享不喜欢 ' + dislikedTotal + ' 首');
      const voteLine = isPub
        ? '<div class="pref-model-vote on">● 正在参与打分投票（已发布模型全部投票）</div>'
        : (m.hasWeights
          ? '<div class="pref-model-vote draft">○ 草稿不参与打分：点「发布」立即加入投票</div>'
          : '<div class="pref-model-vote off">○ 尚未训练：点「训练」或「发布」（会自动先训练、完成后自动发布）</div>');
      const act = (a, label, cls) => '<button type="button" class="small' + (cls ? ' ' + cls : '') + '" data-model-act="' + a + '" data-id="' +
        Number(m.id) + '"' + (busy ? ' disabled' : '') + '>' + label + '</button>';
      const trainBtn = act('train', m.hasWeights ? '重新训练' : '训练', !m.hasWeights && !isPub ? 'primary' : '');
      const pubBtn = act('publish', isPub ? '取消发布' : '发布', (!isPub && m.hasWeights) ? 'primary' : '');
      return '<div class="pref-model-item' + (isPub ? ' is-pub' : '') + '">' +
        '<div class="pref-model-head"><b>' + esc(modelDisplayName(m)) + '</b>' + kindChip + statusChip +
        '<span class="pref-model-date">' + esc(fmtWhen(m.updatedAt)) + '</span></div>' +
        '<div class="pref-model-sub">' + esc(srcLine) + '</div>' + voteLine +
        prog +
        '<div class="pref-model-actions">' +
        trainBtn + pubBtn +
        act('tracks', m.kind === 'sub' ? '选曲' : '查看曲目') +
        act('rename', '改名') +
        act('del', '删除') +
        '</div></div>';
    }).join('');
    paintTraining();
  }

  function renderModelPool() {
    const box = document.getElementById('pref-model-pool');
    const poolHead = box ? box.closest('.pref-model-sheet').querySelector('.pref-model-pool-head') : null;
    const libflow = document.getElementById('pref-model-libflow');
    const poolTitle = document.getElementById('pref-model-pool-title');
    const note = document.getElementById('pref-model-dislike-note');
    const liked = (modelsData && modelsData.pools && modelsData.pools.liked) || [];
    const disliked = (modelsData && modelsData.pools && modelsData.pools.disliked) || [];
    if (note) note.textContent = '不喜欢曲目所有模型共享：' + disliked.length + ' 首，训练时自动带上';
    const main = modelEdit.kind === 'main';
    if (poolHead) poolHead.classList.toggle('hidden', !main);
    if (box) box.classList.toggle('hidden', !main);
    if (libflow) libflow.classList.toggle('hidden', main);
    if (poolTitle) poolTitle.textContent = '喜欢曲目（打星曲目，主模型一键全选）';
    if (main) {
      const ov = document.getElementById('pref-model-overlay');
      if (ov) ov.classList.remove('picking');
    }
    if (!main) { renderPicked(); updatePoolCount(); return; }
    if (!box) return;
    if (!liked.length) {
      box.innerHTML = '<div class="pref-models-empty">还没有打星的曲目。先到播放页或曲库给喜欢的歌打星，再来建主模型。</div>';
      modelEdit.fps = new Set();
      updatePoolCount();
      return;
    }
    box.innerHTML = liked.map(l => {
      const chk = main || modelEdit.fps.has(l.fingerprint);
      const sub = [l.artist, l.album].filter(Boolean).join(' · ');
      return '<label class="pref-model-track' + (chk ? ' on' : '') + '">' +
        '<input type="checkbox" data-fp="' + esc(l.fingerprint) + '"' + (chk ? ' checked' : '') + ' disabled>' +
        '<span class="pref-model-track-main"><b>' + esc(l.title || '未命名曲目') + '</b>' +
        (sub ? '<i>' + esc(sub) + '</i>' : '') + '</span>' +
        '<span class="pref-model-track-star">★' + Number(l.rating || 0) + '</span></label>';
    }).join('');
    modelEdit.fps = new Set(liked.map(l => l.fingerprint));
    updatePoolCount();
  }

  function renderPicked() {
    const box = document.getElementById('pref-model-picked');
    if (!box) return;
    const arr = Array.from(modelEdit.tracks.values());
    if (!arr.length) {
      box.innerHTML = '<div class="pref-models-empty">还没有同步曲目：点「去曲库勾选」，在曲库任意视图/文件夹勾选歌曲，再回来点「一键导入曲库已选歌曲」。</div>';
      updatePoolCount();
      return;
    }
    box.innerHTML = arr.map(t => {
      return '<div class="pref-model-picked-item" data-pick-path="' + esc(t.path) + '">' +
        '<span class="pref-model-picked-title">' + esc(t.title || Utils.basename(t.path)) + '</span>' +
        '<button type="button" class="small pref-model-picked-del" data-pick-path="' + esc(t.path) + '" title="移除">✕</button></div>';
    }).join('');
    updatePoolCount();
  }

  function updatePoolCount() {
    const n = document.getElementById('pref-model-pool-count');
    if (n) n.textContent = modelEdit.kind === 'main' ? '已选 ' + modelEdit.fps.size : '已同步 ' + modelEdit.tracks.size;
  }

  function libPanel() {
    try { return (typeof App !== 'undefined' && App.libraryPanel) ? App.libraryPanel() : null; } catch (_) { return null; }
  }

  function startLibPick() {
    // 选中子模型训练/选曲：自动拉起曲库并进入待勾选状态（跨文件夹累计）
    const lp = libPanel();
    if (!lp || typeof lp.enterPick !== 'function') { Utils.toast('曲库未初始化', 'warn'); return; }
    const ov = document.getElementById('pref-model-overlay');
    if (ov) ov.classList.add('picking');
    const name = (document.getElementById('pref-model-name') || {}).value || modelEdit.title || '子模型';
    const paths = Array.from(modelEdit.tracks.keys());
    try { App.openModule('library'); } catch (_) {}
    lp.enterPick(paths, name.trim() || '子模型');
  }

  function importLibPick() {
    const lp = libPanel();
    if (!lp || typeof lp.selected !== 'function') { Utils.toast('曲库未初始化', 'warn'); return; }
    const paths = lp.selected() || [];
    if (!paths.length) { Utils.toast('曲库里还没有勾选歌曲，先点「去曲库勾选」', 'warn'); return; }
    let added = 0;
    paths.forEach(p => {
      if (!modelEdit.tracks.has(p)) {
        modelEdit.tracks.set(p, {path: p, title: ''});
        added++;
      }
    });
    renderPicked();
    Utils.toast('已导入曲库勾选的 ' + paths.length + ' 首（新增 ' + added + ' 首），点击「保存并训练」生效');
  }

  async function openModelEditor(mode, model) {
    // 曲目池随时会变（新打星），打开编辑器前总是拉取最新池
    await refreshModels().catch(() => {});
    modelEdit.mode = mode || 'create';
    modelEdit.id = model ? Number(model.id) : 0;
    modelEdit.kind = model ? (model.kind || 'sub') : 'main';
    modelEdit.title = model ? (model.name || '') : '';
    modelEdit.fps = new Set();
    modelEdit.tracks = new Map();
    if (model && model.trainTracks) {
      model.trainTracks.forEach(t => {
        if (t && t.path) modelEdit.tracks.set(t.path, {path: t.path, title: t.title || ''});
      });
    }
    const ov = document.getElementById('pref-model-overlay');
    const title = document.getElementById('pref-model-title');
    const nameBox = document.getElementById('pref-model-name');
    const nameRow = nameBox ? nameBox.closest('.pref-model-name-row') : null;
    const kindEl = document.getElementById('pref-model-kind');
    const edit = modelEdit.mode === 'edit';
    if (title) title.textContent = edit ? '编辑训练曲目' : '新建模型';
    if (nameRow) nameRow.classList.toggle('hidden', edit);
    if (nameBox && !edit) nameBox.value = '';
    if (kindEl) {
      kindEl.classList.toggle('locked', edit);
      kindEl.querySelectorAll('input[type=radio]').forEach(r => {
        r.checked = (r.value === modelEdit.kind);
        r.disabled = edit;
      });
      kindEl.querySelectorAll('.pref-model-kind-opt').forEach(l => {
        l.classList.toggle('on', l.querySelector('input').value === modelEdit.kind);
      });
    }
    renderModelPool();
    if (ov) ov.classList.remove('hidden');
    if (modelEdit.kind === 'sub') startLibPick();
  }

  function closeModelEditor() {
    const ov = document.getElementById('pref-model-overlay');
    if (ov) { ov.classList.add('hidden'); ov.classList.remove('picking'); }
    const lp = libPanel();
    if (lp && typeof lp.exitPick === 'function' && lp.pickActive()) lp.exitPick();
  }

  async function saveModelEditor() {
    const nameBox = document.getElementById('pref-model-name');
    const payload = modelEdit.kind === 'main'
      ? []   // 主模型：后端一键全选全部打星曲目
      : Array.from(modelEdit.tracks.values()).map(t => ({path: t.path, title: t.title || ''}));
    let id = modelEdit.id;
    try {
      if (modelEdit.mode === 'create') {
        const name = ((nameBox && nameBox.value) || '').trim();
        if (!name) { Utils.toast('请先给模型起个名字', 'warn'); return; }
        if (modelEdit.kind !== 'main' && !payload.length) { Utils.toast('请先到曲库勾选歌曲并「一键导入」', 'warn'); return; }
        const r = await Api.prefModelCreate(name, modelEdit.kind, payload);
        if (!r || !r.ok || !r.model) throw new Error((r && r.error) || '创建失败');
        id = Number(r.model.id);
      } else {
        if (modelEdit.kind !== 'main' && !payload.length) { Utils.toast('请先到曲库勾选歌曲并「一键导入」', 'warn'); return; }
        const r = await Api.prefModelTracks(id, payload);
        if (!r || !r.ok) throw new Error((r && r.error) || '保存失败');
      }
      closeModelEditor();
      await refreshModels();
      Utils.toast('已保存，开始训练…');
      await startModelTrain(id);
    } catch (e) {
      Utils.toast('保存失败: ' + (e.message || e), 'err');
    }
  }

  const AUTO_PUB_KEY = 'ac2_auto_publish_after_train';
  function _autoPubSet() {
    try { return new Set(JSON.parse(sessionStorage.getItem(AUTO_PUB_KEY) || '[]').map(Number)); }
    catch (_) { return new Set(); }
  }
  function _saveAutoPub(s) {
    try { sessionStorage.setItem(AUTO_PUB_KEY, JSON.stringify(Array.from(s || []))); } catch (_) {}
  }

  async function startModelTrain(id) {
    try {
      const r = await Api.prefModelTrain(Number(id));
      if (!r || !r.ok) throw new Error((r && r.error) || '训练启动失败');
      stopTrainingPoll();
      startModelPoll();
      return true;
    } catch (e) {
      Utils.toast('训练失败: ' + (e.message || e), 'err');
      refreshModels();
      return false;
    }
  }

  function startModelPoll() {
    if (modelPollTimer) clearTimeout(modelPollTimer);
    const tick = async () => {
      modelPollTimer = 0;
      try {
        const r = await Api.prefTrainState();
        if (r && r.state) applyState(r.state);
        const t = (r && r.training) || {};
        if (modelsData) modelsData.training = t;
        renderModels();
        if (t.running) {
          modelPollTimer = setTimeout(tick, 900);
        } else {
          await refreshModels();
          try { await refresh(); } catch (_) {}
          try { if (bprefActive) bprefLoad(); } catch (_) {}
          if (t.phase === 'done') {
            const autoIds = _autoPubSet();
            const tid = Number(t.modelId || 0);
            if (tid && autoIds.has(tid)) {
              autoIds.delete(tid);
              _saveAutoPub(autoIds);
              await publishModel(tid, true);
            } else {
              Utils.toast(t.message || '模型训练完成');
            }
          } else {
            const tid = Number(t.modelId || 0);
            if (tid) { const s = _autoPubSet(); s.delete(tid); _saveAutoPub(s); }
            if (t.phase === 'error' && t.error) Utils.toast('训练失败: ' + t.error, 'err');
          }
        }
      } catch (e) {
        modelPollTimer = setTimeout(tick, 900);
      }
    };
    tick();
  }

  async function publishModel(id, forceWant) {
    const m = (modelsData && modelsData.models || []).find(x => Number(x.id) === Number(id));
    const want = typeof forceWant === 'boolean' ? forceWant : !(m && m.status === 'published');
    if (want && m && !m.hasWeights) {
      if (m.kind === 'sub' && !(m.trainTracks || []).length) {
        Utils.toast('「' + modelDisplayName(m) + '」还没有训练曲目：请先点「选曲」勾选曲目并保存训练。', 'err');
        return;
      }
      const s = _autoPubSet();
      s.add(Number(id));
      _saveAutoPub(s);
      Utils.toast('「' + modelDisplayName(m) + '」尚未训练：先开始训练，完成后自动发布并参与打分');
      const started = await startModelTrain(id);
      if (!started) {
        const s2 = _autoPubSet(); s2.delete(Number(id)); _saveAutoPub(s2);
      }
      return;
    }
    try {
      const r = await Api.prefModelPublish(id, want);
      if (!r || !r.ok) throw new Error((r && r.error) || '操作失败');
      Utils.toast(want ? '已发布，开始参与打分投票' : '已取消发布，不再参与打分投票');
      await refreshModels();
      try { if (bprefActive) bprefLoad(); } catch (_) {}
    } catch (e) {
      Utils.toast('操作失败: ' + (e.message || e), 'err');
    }
  }

  async function renameModel(id) {
    const m = (modelsData && modelsData.models || []).find(x => Number(x.id) === Number(id));
    const name = prompt('新的模型名称：', modelDisplayName(m));
    if (!name || !String(name).trim()) return;
    try {
      const r = await Api.prefModelRename(id, String(name).trim());
      if (!r || !r.ok) throw new Error((r && r.error) || '改名失败');
      Utils.toast('已改名');
      await refreshModels();
      try { if (bprefActive) bprefLoad(); } catch (_) {}
    } catch (e) {
      Utils.toast('改名失败: ' + (e.message || e), 'err');
    }
  }

  async function deleteModel(id) {
    const m = (modelsData && modelsData.models || []).find(x => Number(x.id) === Number(id));
    if (!confirm('删除模型「' + modelDisplayName(m) + '」？删除后不再参与打分投票。')) return;
    try {
      const r = await Api.prefModelDelete(id);
      if (!r || !r.ok) throw new Error((r && r.error) || '删除失败');
      Utils.toast('已删除模型');
      await refreshModels();
      try { if (bprefActive) bprefLoad(); } catch (_) {}
    } catch (e) {
      Utils.toast('删除失败: ' + (e.message || e), 'err');
    }
  }

  function bindModels() {
    const add = document.getElementById('pref-model-add-btn');
    if (add) add.addEventListener('click', () => openModelEditor('create'));
    const kf = document.getElementById('pref-models-kind-filter');
    if (kf) kf.addEventListener('click', e => {
      const b = e.target.closest ? e.target.closest('[data-mf-kind]') : null;
      if (!b) return;
      modelKindFilter = b.dataset.mfKind || 'all';
      kf.querySelectorAll('[data-mf-kind]').forEach(x => x.classList.toggle('active', x === b));
      renderModels();
    });
    const se = document.getElementById('pref-models-search');
    if (se) se.addEventListener('input', () => { modelSearch = se.value || ''; renderModels(); });
    const list = document.getElementById('pref-models-list');
    if (list) list.addEventListener('click', e => {
      const b = e.target.closest ? e.target.closest('[data-model-act]') : null;
      if (!b || b.disabled) return;
      e.preventDefault();
      e.stopPropagation();
      const id = Number(b.dataset.id || 0);
      const act = b.dataset.modelAct;
      if (act === 'train') startModelTrain(id);
      else if (act === 'publish') publishModel(id);
      else if (act === 'rename') renameModel(id);
      else if (act === 'del') deleteModel(id);
      else if (act === 'tracks') {
        const m = (modelsData && modelsData.models || []).find(x => Number(x.id) === id);
        openModelEditor('edit', m);
      }
    });
    const ov = document.getElementById('pref-model-overlay');
    if (ov) {
      const close = document.getElementById('pref-model-close');
      if (close) close.addEventListener('click', closeModelEditor);
      const confirmBtn = document.getElementById('pref-model-confirm');
      if (confirmBtn) confirmBtn.addEventListener('click', saveModelEditor);
      const kindEl = document.getElementById('pref-model-kind');
      if (kindEl) kindEl.addEventListener('change', e => {
        modelEdit.kind = e.target.value === 'sub' ? 'sub' : 'main';
        kindEl.querySelectorAll('.pref-model-kind-opt').forEach(l => {
          l.classList.toggle('on', l.querySelector('input').value === modelEdit.kind);
        });
        renderModelPool();
        // 选中子模型训练：自动拉起曲库进入待勾选状态
        if (modelEdit.kind === 'sub') startLibPick();
      });
      const pool = document.getElementById('pref-model-pool');
      if (pool) pool.addEventListener('change', e => {
        const fp = e.target.getAttribute('data-fp');
        if (!fp) return;
        if (e.target.checked) modelEdit.fps.add(fp);
        else modelEdit.fps.delete(fp);
        updatePoolCount();
      });
      const gopick = document.getElementById('pref-model-gopick');
      if (gopick) gopick.addEventListener('click', startLibPick);
      const imp = document.getElementById('pref-model-import');
      if (imp) imp.addEventListener('click', importLibPick);
      const picked = document.getElementById('pref-model-picked');
      if (picked) picked.addEventListener('click', e => {
        const del = e.target.closest('[data-pick-path]');
        if (!del) return;
        modelEdit.tracks.delete(del.dataset.pickPath);
        renderPicked();
      });
    }
  }

  /* ---------- 文件管理内嵌结果行 ---------- */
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
    // 快捷评价：★ 打星（喜欢）、× 不喜欢，放在右侧独立操作区；已评状态高亮给即时确认
    const _lab = labelOf(p) || {};
    const _rated = !_lab.disliked && Number(_lab.rating || 0) > 0 ? Number(_lab.rating) : 0;
    const _dis = !!_lab.disliked;
    const rateHtml = isPending ? '' :
      '<span class="pref-row-rate">' +
      '<button type="button" class="small pref-row-like' + (_rated ? ' on-like' : '') + '" data-rate-path="' + esc(p) + '" title="' + (_rated ? ('已打 ' + _rated + ' 星（点击修改）') : '给这首歌打星（喜欢）') + '">★</button>' +
      '<button type="button" class="small pref-row-dislike' + (_dis ? ' on-disc' : '') + '" data-rate-path="' + esc(p) + '" title="' + (_dis ? '已标记不喜欢（再次打星可覆盖）' : '标记不喜欢') + '">×</button>' +
      '</span>';
    // 多模型投票：大拇指图标 + 票数（不写「喜欢/不喜欢/票」字样），点击弹出逐模型明细浮窗。
    // 平票归「不确定」的已分析行同样显示两组票数，方便直接看各投了几票。
    let voteHtml = '';
    const vd = Array.isArray(t.voteDetail) ? t.voteDetail : null;
    if (!isPending && vd && vd.length) {
      const lv = Number(t.likedVotes || 0);
      const dv = Number(t.dislikedVotes || 0);
      voteHtml = '<span class="pref-vote-chip pv-' + (bucket || 'uncertain') + '" data-vote-path="' + esc(p) +
        '" title="点击查看每个模型的投票明细" role="button" aria-label="查看模型投票明细">' +
        '<span class="pv-num pv-l"><i>👍</i><b>' + lv + '</b></span>' +
        '<span class="pv-num pv-d"><i>👎</i><b>' + dv + '</b></span>' +
        '</span>';
      voteRowMap.set(p, {title: title, artist: artist, detail: vd,
                         likedVotes: lv, dislikedVotes: dv,
                         modelCount: vd.length});
    }
    const sideHtml = (voteHtml || rateHtml)
      ? '<span class="pref-row-side">' + voteHtml + rateHtml + '</span>'
      : '';
    const metaAll = metaParts.concat(['<span class="pref-meta-score">' + esc(side.join(' · ')) + '</span>']);
    return '<div class="lib-row pref-result-row pv-bucket-' + (bucket || 'uncertain') + (bucket === 'disliked' ? ' pref-row-dislike' : '') +
      (isPending ? ' pref-row-pending' : '') +
      '" data-path="' + esc(p) + '" data-pref-result-path="' + esc(p) + '" title="' + esc(plain(p) + (tags.length ? ' · ' + tags.join(' / ') : '')) + '">' +
      icon +
      '<span class="lib-row-main"><span class="lib-row-title">' + esc(title) + '</span>' +
      '<span class="lib-row-meta pref-inline-meta">' + metaAll.join('<i class="pm-sep">·</i>') + '</span>' +
      tagsHtml +
      '</span>' +
      sideHtml + '</div>';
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
    // 与文件管理/曲库一致：重绘后让正在播放的曲目行重新铺上波形
    try { if (typeof Player !== 'undefined' && Player.paintRows) Player.paintRows(); } catch (_) {}
  }

  /* ---------- 投票明细浮窗 ---------- */
  function modelName(v) {
    return (v && v.name) ? v.name : ((v && v.kind === 'sub') ? '子模型' : '主模型');
  }

  function voteNames(list) {
    return (list || []).map(v => {
      const sc = v.vote === 'liked' ? ('匹配 ' + Math.round(Number(v.likeScore) || 0))
               : (v.vote === 'disliked' ? ('排斥 ' + Math.round(Number(v.dislikeScore) || 0)) : '未达判定阈值');
      return '<span class="pref-vote-model"><b>' + esc(modelName(v)) + '</b>' +
        '<i>' + esc(v.kind === 'sub' ? '子模型' : '主模型') + '</i><em>' + esc(sc) + '</em></span>';
    }).join('') || '<span class="pref-vote-none">无</span>';
  }

  function ensureVotePop() {
    if (document.getElementById('pref-vote-pop')) return;
    const pop = document.createElement('div');
    pop.id = 'pref-vote-pop';
    pop.className = 'pref-vote-pop hidden';
    pop.innerHTML =
      '<div class="pref-vote-pop-head"><b>投票明细</b>' +
      '<button type="button" class="pref-vote-pop-x" aria-label="关闭">×</button></div>' +
      '<div class="pref-vote-pop-title"></div>' +
      '<div class="pref-vote-pop-sec">' +
      '<div class="pref-vote-pop-cap like"><b>👍</b><span class="pref-vote-pop-n"></span></div>' +
      '<div class="pref-vote-pop-names"></div></div>' +
      '<div class="pref-vote-pop-sec">' +
      '<div class="pref-vote-pop-cap dislike"><b>👎</b><span class="pref-vote-pop-n"></span></div>' +
      '<div class="pref-vote-pop-names"></div></div>' +
      '<div class="pref-vote-pop-sec">' +
      '<div class="pref-vote-pop-cap abstain"><b>弃权</b><span class="pref-vote-pop-n"></span></div>' +
      '<div class="pref-vote-pop-names"></div></div>';
    document.body.appendChild(pop);
  }

  function closeVotePop() {
    const pop = document.getElementById('pref-vote-pop');
    if (pop) pop.classList.add('hidden');
  }

  function openVotePop(chip, ev) {
    ensureVotePop();
    const pop = document.getElementById('pref-vote-pop');
    const p = chip.getAttribute('data-vote-path') || '';
    const row = voteRowMap.get(p) || {title: '', detail: null, likedVotes: 0, dislikedVotes: 0, modelCount: 1};
    const detail = Array.isArray(row.detail) && row.detail.length ? row.detail : null;
    const liked = detail ? detail.filter(v => v.vote === 'liked') : [];
    const disliked = detail ? detail.filter(v => v.vote === 'disliked') : [];
    const abstain = detail ? detail.filter(v => v.vote !== 'liked' && v.vote !== 'disliked') : [];
    const tot = detail ? detail.length : (Number(row.modelCount) || 1);
    pop.querySelector('.pref-vote-pop-title').textContent =
      (row.title || '这首曲目') + (row.artist ? ' · ' + row.artist : '') +
      (detail ? '' : '（旧结果，无逐模型明细）');
    const secs = pop.querySelectorAll('.pref-vote-pop-sec');
    const set = (i, count, names) => {
      secs[i].querySelector('.pref-vote-pop-n').textContent = String(count);
      secs[i].querySelector('.pref-vote-pop-names').innerHTML = names;
      secs[i].style.display = (count > 0 || detail === null) ? '' : 'none';
    };
    set(0, detail ? liked.length : row.likedVotes,
       detail ? voteNames(liked) : '<span class="pref-vote-none">—</span>');
    set(1, detail ? disliked.length : row.dislikedVotes,
       detail ? voteNames(disliked) : '<span class="pref-vote-none">—</span>');
    set(2, detail ? abstain.length : (tot - Number(row.likedVotes || 0) - Number(row.dislikedVotes || 0)),
       detail ? voteNames(abstain) : '<span class="pref-vote-none">—</span>');
    pop.classList.remove('hidden');
    const pad = 10;
    const r = chip.getBoundingClientRect();
    pop.style.left = '0px';
    pop.style.top = '0px';
    pop.style.visibility = 'hidden';
    const w = pop.offsetWidth || 300;
    const h = pop.offsetHeight || 220;
    let x, y;
    if (ev && ev.clientX) {
      x = ev.clientX + pad;
      y = ev.clientY + pad;
      if (x + w > window.innerWidth - pad) x = Math.max(pad, ev.clientX - w - pad);
    } else {
      // 键盘回车 / 程序触发（无鼠标坐标）时贴着芯片展示
      x = r.right + 8;
      y = r.top - 6;
      if (x + w > window.innerWidth - pad) x = r.left - w - 8;
    }
    if (x + w > window.innerWidth - pad) x = Math.max(pad, window.innerWidth - pad - w);
    x = Math.max(pad, x);
    if (y + h > window.innerHeight - pad) y = Math.max(pad, (ev && ev.clientY ? ev.clientY : r.bottom) - h - pad);
    y = Math.max(pad, y);
    pop.style.left = x + 'px';
    pop.style.top = y + 'px';
    pop.style.visibility = '';
  }

  function bindVotePop() {
    document.addEventListener('click', e => {
      const t = e.target;
      const chip = t && t.closest ? t.closest('.pref-vote-chip') : null;
      if (chip) { e.preventDefault(); e.stopPropagation(); openVotePop(chip, e); return; }
      const rate = t && t.closest ? t.closest('.pref-row-rate button') : null;
      if (rate) {
        e.preventDefault(); e.stopPropagation();
        const p = rate.getAttribute('data-rate-path') || '';
        if (!p) return;
        if (rate.classList.contains('pref-row-like')) {
          openRateSheet(p); // 打星喜欢：走既有星级浮窗
        } else {
          applySingle(p, 'dislike', 0, '已标记不喜欢', true).then(ok => {
            if (!ok) return;
            try { if (bprefLast) renderBrowsePref(bprefLast); } catch (_) {}
            try { bprefLoad(); } catch (_) {}
            refreshModels().catch(() => {});
          });
        }
        return;
      }
      const pop = document.getElementById('pref-vote-pop');
      if (pop && !pop.classList.contains('hidden')) {
        if (t && t.closest && !t.closest('#pref-vote-pop')) closeVotePop();
      }
    });
  }

  /* ---------- 统一跳转：文件管理内嵌「喜好分析」视图 ---------- */
  async function jumpToBrowsePref(dir, includeSubdirs) {
    const p = plain(dir || '');
    if (!p) { Utils.toast('先进入一个本地文件夹', 'warn'); return false; }
    try { Store.set(LAST_ANALYSIS_KEY, {dir: p, includeSubdirs: includeSubdirs !== false}); } catch (_) {}
    try { if (typeof App !== 'undefined' && App.openModule) App.openModule('browse'); } catch (_) {}
    try { if (typeof App !== 'undefined' && App.browse) await App.browse(p); } catch (_) {}
    try { bprefEnter(p, {include: includeSubdirs !== false}); } catch (_) {}
    return true;
  }

  function closeAnalysis() {
    stopOfflinePoll();
    if (fwAnalysis) fwAnalysis.close();
    else {
      const box = document.getElementById('pref-analysis');
      if (box) box.classList.add('hidden');
    }
  }

  async function openFolderAnalysis(dir, entry, opts) {
    // 曲库、任务中心、目录徽标等入口统一跳到文件管理内嵌分析视图，不再在浮窗里展示曲目。
    const plainDir = plain(dir || '');
    if (!plainDir) { Utils.toast('先进入一个本地文件夹', 'warn'); return; }
    const include = !(opts && opts.include === false);
    closeAnalysis();
    await jumpToBrowsePref(plainDir, include);
  }

  /* ---------- 目录行分析状态徽标（统一状态机） ---------- */
  function dirBadgeInfo(path) {
    if (!path || path.indexOf('dav:') === 0) return null;
    const s = dirStatusMap.get(keyOf(path));
    // 未分析（或还没有状态）默认隐藏徽标：目录第一列只给「有分析状态」的文件夹让位
    if (!s || !s.status || s.status === 'unanalyzed') return null;
    const conf = {
      queued: {cls: 'queued', text: '队列中'},
      running: {cls: 'running', text: '分析中'},
      stopped: {cls: 'stopped', text: '已停止'},
      done: {cls: 'done', text: '已分析'},
      stale: {cls: 'stale', text: '旧模型'},
    };
    let c = conf[s.status];
    if (!c && s.status === 'failed') c = {cls: 'stopped', text: '失败'};
    if (!c) return null;
    let cls = c.cls, text = c.text;
    if (s.error && (s.status === 'stopped' || s.status === 'failed')) { cls = 'stopped'; text = '失败'; }
    const src = s.inherited ? String(s.sourceName || '') : '';
    let title = text;
    if (Number(s.total) > 0) title += ' ' + (Number(s.done) || 0) + '/' + Number(s.total) + ' 首';
    if (src) title += ' · 继承自上层目录「' + src + '」';
    if (s.status === 'queued') title += ' · 点击打开任务中心';
    else if (s.status === 'running') title += ' · 点击进入该文件夹查看分析进度';
    else title += ' · 点击进入该文件夹的分析视图';
    return {cls: cls, text: text, status: s.status, path: path, title: title,
      inherited: !!s.inherited, sourceName: src};
  }

  function paintDirBadges() {
    document.querySelectorAll('[data-pref-dir-badge-path]').forEach(el => {
      const b = dirBadgeInfo(el.dataset.prefDirBadgePath);
      const cls = 'pref-dir-badge' + (b ? ' ' + b.cls : '');
      const text = b ? b.text : '';
      if (el.className !== cls) el.className = cls;
      if (el.textContent !== text) el.textContent = text;
      el.style.display = b ? '' : 'none';
      el.hidden = !b;
      el.title = b ? b.title : '';
    });
  }

  function scheduleDirBadges() {
    if (dirBadgeTimer) return;
    dirBadgeTimer = setTimeout(() => { dirBadgeTimer = 0; refreshDirBadges(); }, 60);
  }

  async function refreshDirBadges() {
    const paths = [];
    document.querySelectorAll('[data-pref-dir-badge-path]').forEach(el => {
      const p = el.dataset.prefDirBadgePath || '';
      if (p && p.indexOf('dav:') !== 0 && paths.indexOf(p) < 0) paths.push(p);
    });
    if (!paths.length) { paintDirBadges(); return; }
    try {
      const r = await Api.prefFoldersStatus(paths);
      const items = (r && r.items) || [];
      for (const it of items) dirStatusMap.set(keyOf(it.path || ''), it);
    } catch (_) {}
    paintDirBadges();
    scheduleFileBadges(false);
  }

  function onDirBadgeClick(path) {
    if (!path || path.indexOf('dav:') === 0) return;
    const info = dirStatusMap.get(keyOf(path));
    const status = info ? info.status : 'unanalyzed';
    if (status === 'queued') {
      Utils.toast(info && info.inherited && info.sourceName
        ? ('已由上层目录「' + info.sourceName + '」的离线任务排队中') : '该文件夹已在离线队列中');
      try { if (typeof App !== 'undefined' && App.openModule) App.openModule('analysis'); } catch (_) {}
      return;
    }
    // 分析中 / 已停止 / 已完成 / 旧模型（含继承父级状态）→ 进入该目录的分析视图（只显示当前目录文件，发起分析默认含子目录）
    openFolderAnalysis(path, 'badge');
  }

  /* ---------- 文件管理内嵌：当前文件夹在「正常浏览」与「喜好分析视图」间切换 ---------- */
  function bprefStopPoll() {
    if (bprefTimer) { clearTimeout(bprefTimer); bprefTimer = 0; }
  }

  function setBrowseTab(tab) {
    const sf = document.getElementById('browse-seg-files');
    const sp = document.getElementById('browse-seg-pref');
    if (sf) { sf.classList.toggle('active', tab === 'files'); sf.setAttribute('aria-selected', tab === 'files' ? 'true' : 'false'); }
    if (sp) { sp.classList.toggle('active', tab === 'pref'); sp.setAttribute('aria-selected', tab === 'pref' ? 'true' : 'false'); }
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
    const inherited = !!d.inheritedFrom;
    const inheritedName = String(d.inheritedName || '上层目录');
    const pubVoters = Array.isArray(d.publishedModels) && d.publishedModels.length
      ? d.publishedModels
      : (d.publishedModelCount === 0 ? [] : currentPublishedModels());
    const voterNames = pubVoters.map(x => (x && x.name) ? x.name : '').filter(Boolean);
    const voterText = voterNames.length ? voterNames.join('、') + '（' + voterNames.length + ' 个）' : '暂无已发布模型';
    const meta = document.getElementById('browse-pref-meta');
    if (meta) {
      let txt = '视图：仅当前目录（不含子目录） · 分析范围：' + (bprefInclude ? '含子目录' : '仅当前目录');
      if (inherited) txt += ' · 来自上层目录「' + inheritedName + '」的含子目录分析';
      if (running) txt += ' · ' + (stopping ? '正在停止' : '正在分析');
      else if (stopped) txt += ' · 已停止 · 已分析 ' + (d.done || analyzed) + '/' + total + ' 首' + (pending > 0 ? ' · 待分析 ' + pending + ' 首' : '');
      else if (d.status === 'error') txt += ' · 分析失败';
      else if (cached) {
        txt += ' · 已分析 ' + analyzed + '/' + total + ' 首';
        if (pending > 0) txt += ' · 待分析 ' + pending + ' 首';
      } else {
        txt += ' · 尚未分析 · 共 ' + total + ' 首 · 待分析 ' + pending + ' 首';
      }
      meta.textContent = txt + ' · 打分模型：' + voterText;
    }
    // 进度条：整任务进度（含子目录任务）只在这里出现一次；本目录进度在状态行单独显示
    const prog = document.getElementById('browse-pref-progress');
    if (prog) {
      if (running) {
        const jobDone = Number(d.jobDone != null ? d.jobDone : d.done) || 0;
        const jobTotal = Number(d.jobTotal != null ? d.jobTotal : d.total) || 0;
        let bar = '';
        let note = '';
        if (jobTotal > 0) {
          const pct = Math.max(0, Math.min(100, Math.round(jobDone / jobTotal * 100)));
          bar = '<div class="ac-progress" role="progressbar" aria-valuemin="0" aria-valuemax="' + jobTotal +
                '" aria-valuenow="' + jobDone + '"><i style="width:' + pct + '%"></i></div>';
          note = '<span class="bpv-progress-text">' + jobDone + ' / ' + jobTotal + ' 首</span>';
        } else {
          bar = '<div class="ac-progress ac-progress-ind"><i></i></div>';
        }
        prog.innerHTML = bar + note;
        prog.classList.remove('hidden');
      } else {
        prog.classList.add('hidden');
      }
    }
    if (running) {
      const scopeNote = (d.includeSubdirs !== false && Number(d.jobTotal) > total)
        ? ' · 含子目录任务，这里只显示当前文件夹的曲目' : '';
      bprefSetStatus(stopping ? '正在停止：处理完当前曲目后停下并保留已分析进度…' :
        ('本目录 ' + (d.done || 0) + '/' + (d.total || 0) + ' 首' +
        (d.current ? ' · 正在分析 ' + d.current : ' · 正在分析…') + scopeNote));
    } else if (stopped) {
      bprefSetStatus('已停止：已分析 ' + (d.done || analyzed) + '/' + total +
        ' 首，进度已保留；点「继续」接着分析，已分析完的曲目不会重复计算。', 'warn');
    } else if (d.status === 'error') {
      bprefSetStatus('分析失败：' + (d.error || '未知错误'), 'err');
    } else if (cached && !voterNames.length && analyzed > 0) {
      bprefSetStatus('当前没有已发布的模型参与打分（已取消发布的模型票已撤下）。到「个人喜好」给模型点「发布」后，点「立即分析」重新打分。', 'warn');
    } else if (cached && (d.voteRefreshNeeded || d.stale)) {
      bprefSetStatus('部分结果来自之前的模型组合（当前打分模型：' + voterNames.join('、') +
        '）。已取消发布的模型票已撤下；点「立即分析」让当前全部已发布模型刷新所有票数' + (pending > 0 ? '（另有 ' + pending + ' 首待分析）' : '') + '。', 'warn');
    } else if (cached && pending > 0) {
      bprefSetStatus((inherited ? ('已继承上层目录「' + inheritedName + '」的分析结果；本文件夹还有 ') : '已加载该文件夹分析结果（打分模型：' + voterNames.join('、') + '）；还有 ') + pending +
        ' 首没有分析，已全部放在「不确定（待分析）」。可点「立即分析」或「加入离线队列」。', 'warn');
    } else if (cached) {
      bprefSetStatus(inherited
        ? ('已继承上层目录「' + inheritedName + '」的分析结果：本文件夹的 ' + total + ' 首曲目都已有结果，只展示当前文件夹的曲目。打分模型：' + voterNames.join('、'))
        : ('已加载该文件夹的全部分析结果；当前文件夹的 ' + total + ' 首曲目都已分析。打分模型：' + voterNames.join('、')));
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
      // 视图永远只读取当前目录自己的文件（includeSubdirs=0）；分析范围由 bprefInclude 单独控制
      const cached = await Api.prefAnalysisCache(bprefDir, false);
      if (seq !== bprefSeq || !bprefActive) return;
      if (cached && cached.state) {
        const st = cached.state;
        const aj = st.activeJob || {};
        if (aj && aj.job && aj.includeSubdirs != null) bprefJobInclude = aj.includeSubdirs !== false;
        if (aj.running && aj.job) {
          bprefJob = aj.job;
          bprefJobDir = bprefDir;
        }
        renderBrowsePref(st);
        if (bprefJob && bprefJobDir === bprefDir) bprefPoll(seq);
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
        const d = await Api.prefAnalysisState(bprefJob, bprefDir);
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
          refreshDirBadges();
          scheduleFileBadges(true);
          if (fwAnalysis && fwAnalysis.isOpen()) loadTaskCenter();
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
      bprefPoll(seq);
    } catch (e) {
      if (seq === bprefSeq) {
        bprefSetStatus('无法开始分析：' + (e.message || e), 'err');
        Utils.toast((e.message || String(e)), 'err');
      }
    }
  }

  async function addFolderToOfflineQueue(dir, includeSubdirs, opts) {
    const rawDir = String(dir || '');
    if (!plain(rawDir) || rawDir.indexOf('dav:') === 0) {
      Utils.toast('先进入一个本地文件夹再添加离线任务', 'warn');
      return null;
    }
    const force = !!(opts && opts.force);
    try {
      const r = await Api.prefOfflineAdd(plain(rawDir), includeSubdirs !== false, force);
      if (!r || !r.ok) throw new Error((r && r.error) || '加入队列失败');
      const result = r.result || (r.existing ? 'existing' : 'queued');
      if (result === 'redundant') {
        Utils.toast(r.message || '该文件夹的结果已是最新模型，无需重复入队', 'warn');
      } else if (result === 'covered') {
        Utils.toast(r.message || '已被上层目录的离线任务覆盖，无需重复入队', 'warn');
      } else if (result === 'existing') {
        Utils.toast(r.message || '这个文件夹已经在离线队列中');
      } else {
        Utils.toast(r.message || '已加入离线队列：充电且电量>80% 时每 5 分钟调度一次');
      }
      refreshDirBadges();
      if (fwAnalysis && fwAnalysis.isOpen()) loadTaskCenter();
      return r;
    } catch (e) {
      Utils.toast('加入离线队列失败：' + (e.message || String(e)), 'err');
      return null;
    }
  }

  function bprefEnter(dir, opts) {
    const plainDir = plain(dir || '');
    if (!plainDir || String(dir || '').indexOf('dav:') === 0) {
      Utils.toast('当前不是本地目录', 'warn');
      return false;
    }
    const nextInclude = !(opts && opts.include === false);
    if (bprefActive && bprefDir === plainDir) {
      bprefInclude = nextInclude;
      if (!bprefJob) bprefLoad();
      return true;
    }
    bprefStopPoll();
    bprefActive = true;
    bprefDir = plainDir;
    // 视图始终只显示当前目录自己的曲目；bprefInclude 是「立即分析 / 继续 / 加入离线队列」的分析范围（默认含子目录）
    bprefInclude = nextInclude;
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
    setBrowseTab('pref');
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
    setBrowseTab('files');
    try { if (typeof bv !== 'undefined' && bv && bv.render) bv.render(); } catch (_) {}
    // 回到文件列表时强制刷新第一列的分析标签（分析可能刚刚完成）
    scheduleFileBadges(true);
    scheduleDirBadges();
  }

  async function bprefStopAnalyze() {
    if (!bprefActive || !bprefDir) return;
    const btn = document.getElementById('browse-pref-stop');
    if (btn) btn.disabled = true;
    try {
      const opts = (bprefJob && bprefJobDir === bprefDir) ? {job: bprefJob}
        : {dir: bprefDir, includeSubdirs: bprefJobInclude};
      const r = await Api.prefAnalysisStop(opts);
      if (!r || !r.ok) throw new Error((r && r.error) || '停止失败');
      if (r.stopped) {
        Utils.toast('正在停止：处理完当前曲目后停下并保留进度');
        if (r.job) { bprefJob = r.job; bprefJobDir = bprefDir; }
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
      const r = await Api.prefAnalysisResume({dir: bprefDir, includeSubdirs: bprefJobInclude});
      if (!r || !r.ok) throw new Error((r && r.error) || '继续失败');
      const seq = ++bprefSeq;
      bprefStopPoll();
      if (r.job) { bprefJob = r.job; bprefJobDir = bprefDir; }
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
      // 行内操作按钮（★/×）与投票芯片、标签各自响应点击，绝不触发歌曲播放或 seek
      if (e.target.closest('.pref-vote-chip') || e.target.closest('.pref-row-rate') ||
          e.target.closest('[data-row-tag]') || e.target.closest('button')) {
        return;
      }
      const tagBtn = e.target.closest('[data-row-tag]');
      if (tagBtn && pv.contains(tagBtn)) {
        e.preventDefault(); e.stopPropagation();
        bprefTag = (bprefTag === tagBtn.dataset.rowTag) ? '' : tagBtn.dataset.rowTag;
        if (bprefLast) renderBrowsePref(bprefLast);
        return;
      }
      const row = e.target.closest('[data-pref-result-path]');
      if (!row) return;
      const path = row.dataset.prefResultPath || row.dataset.path || '';
      if (!path) return;
      const curPath = (typeof Player !== 'undefined') ? Player.current : '';
      const same = (typeof Player !== 'undefined' && Player.samePath)
        ? Player.samePath(path, curPath) : (!!curPath && path === curPath);
      // 点击封面图标：正在播放则从头重播，其它曲目从 0 起播（与曲库一致）
      if (e.target.closest('.lib-row-ico')) {
        if (same) { try { if (Player.replay) Player.replay(); } catch (_) {} }
        else { try { if (typeof PlayMgr !== 'undefined' && PlayMgr.play) PlayMgr.play(path, 0); } catch (_) {} }
        return;
      }
      // 其余区域与文件管理/曲库一致：按横向点击位置一键 seek（正在播放也支持；行内铺有波形时按波形区域换算）
      const box = row.querySelector('.row-wave') || row;
      const rect = box.getBoundingClientRect();
      const ratio = rect && rect.width > 0
        ? Math.max(0, Math.min(0.999, (e.clientX - rect.left) / rect.width)) : 0;
      if (same) {
        try { if (Player.seekRatio) Player.seekRatio(ratio); } catch (_) {}
        return;
      }
      try { if (typeof PlayMgr !== 'undefined' && PlayMgr.play) PlayMgr.play(path, ratio); } catch (_) {}
    });
    document.addEventListener('ac2:browse-changed', e => {
      if (!bprefActive) return;
      const p = e && e.detail && e.detail.path;
      if (!p || p.indexOf('dav:') === 0) return;
      if (plain(p) === bprefDir && !bprefJob) return;
      bprefEnter(p);
    });
  }

  /* ---------- 任务中心：合并离线队列 + 已分析文件夹 ---------- */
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

  const TASK_STATUS = {
    queued: {chip: '队列中', cls: 'queued'},
    running: {chip: '分析中', cls: 'running'},
    stopped: {chip: '已停止', cls: 'stopped'},
    failed: {chip: '失败', cls: 'failed'},
    done: {chip: '已完成', cls: 'done'},
  };

  function tcProgressBar(t) {
    const done = Number(t.done || 0);
    const total = Number(t.total || 0);
    if (total <= 0) return '<div class="ac-progress ac-progress-ind"><i></i></div>';
    const pct = Math.max(0, Math.min(100, Math.round(done / total * 100)));
    return '<div class="ac-progress" role="progressbar" aria-valuemin="0" aria-valuemax="' + total +
      '" aria-valuenow="' + done + '"><i style="width:' + pct + '%"></i></div>';
  }

  function taskRowHtml(t) {
    const p = plain(t.dir || t.path || '');
    const st = t.status || 'queued';
    const stopping = !!t.stopping;
    const info = TASK_STATUS[st] || {chip: st, cls: 'queued'};
    const jobId = String(t.jobId || '');
    const taskId = Number(t.taskId || 0);
    const sub = [];
    sub.push(t.includeSubdirs === false ? '仅当前目录' : '含子目录');
    if (st === 'queued') sub.push('等待：充电且电量>80%');
    else if (st === 'running') sub.push(stopping ? '正在停止…' : (t.current ? ('正在分析 ' + t.current) : '正在分析'));
    else if (st === 'stopped') sub.push('已停止 · 已分析 ' + (t.done || 0) + '/' + (t.total || 0) + ' 首 · 可继续');
    else if (st === 'failed') sub.push(t.error ? ('失败：' + t.error) : '失败');
    else if (st === 'done') sub.push('已分析 ' + (t.total || t.done || 0) + ' 首');
    if (t.stale) sub.push('旧模型');
    if (t.modelVersion) sub.push('模型 ' + t.modelVersion);
    sub.push('更新 ' + fmtClock(t.updatedAt || t.createdAt));
    const actions = [];
    if (st === 'running') {
      if (jobId) actions.push('<button type="button" class="small" data-tc-stop-job="' + esc(jobId) + '" data-tc-dir="' + esc(p) + '">停止</button>');
      else if (taskId) actions.push('<button type="button" class="small" data-tc-stop="' + taskId + '">停止</button>');
    }
    if ((st === 'queued' || st === 'stopped' || st === 'failed') && taskId) {
      actions.push('<button type="button" class="small" data-tc-remove="' + taskId + '">移除</button>');
    }
    if (st === 'stopped' || st === 'failed') {
      if (jobId) actions.push('<button type="button" class="small" data-tc-resume-job="' + esc(jobId) + '" data-tc-dir="' + esc(p) + '">继续</button>');
      else if (taskId) actions.push('<button type="button" class="small" data-tc-resume="' + taskId + '">继续</button>');
    }
    if (st === 'done' || (st === 'stopped' && t.done > 0)) {
      actions.push('<button type="button" class="small" data-tc-view="' + esc(p) + '" data-tc-include="' + (t.includeSubdirs === false ? '0' : '1') + '">查看</button>');
    }
    if (st === 'done' || st === 'stopped' || st === 'failed' || t.stale) {
      actions.push('<button type="button" class="small" data-tc-reanalyze="' + esc(p) + '" data-tc-include="' + (t.includeSubdirs === false ? '0' : '1') + '">重新分析</button>');
    }
    const prog = (st === 'running') ? tcProgressBar(t) : '';
    const countNote = (st === 'running' && Number(t.total || 0) > 0)
      ? '<span class="pref-tc-count">' + (t.done || 0) + ' / ' + (t.total || 0) + '</span>' : '';
    return '<div class="pref-tc-row" data-tc-status="' + esc(st) + '">' +
      '<span class="ac-chip ' + esc(info.cls) + '">' + esc(stopping ? '停止中' : info.chip) + '</span>' +
      '<div class="pref-tc-main"><span class="pref-tc-path" title="' + esc(p) + '">' + esc(baseName(p)) + '</span>' +
      '<span class="pref-tc-sub" title="' + esc(sub.join(' · ')) + '">' + esc(sub.join(' · ')) + '</span>' +
      prog + '</div>' + countNote +
      '<span class="pref-tc-actions">' + actions.join('') + '</span></div>';
  }

  function renderTaskCenter(st) {
    offlineStatus = st || null;
    const tasks = (st && st.tasks) || [];
    const counts = (st && st.counts) || {};
    const setCnt = (id, n) => { const el = document.getElementById(id); if (el) el.textContent = String(n || 0); };
    setCnt('pref-tc-count-all', tasks.length);
    setCnt('pref-tc-count-queued', counts.queued || 0);
    setCnt('pref-tc-count-running', counts.running || 0);
    setCnt('pref-tc-count-stopped', counts.stopped || 0);
    setCnt('pref-tc-count-done', counts.done || 0);
    setCnt('pref-tc-count-failed', counts.failed || 0);
    const visible = taskFilter ? tasks.filter(t => t.status === taskFilter) : tasks;
    const list = document.getElementById('pref-tc-list');
    if (list) {
      list.innerHTML = visible.length ? visible.map(taskRowHtml).join('') :
        '<div class="pref-result-empty">' + (taskFilter ? '该状态下没有任务' : '还没有任何分析任务。到文件管理点目录行的状态徽标，或进入目录后在「喜好分析」页签里「加入离线队列」/「立即分析」。') + '</div>';
    }
    const gate = document.getElementById('pref-offline-status');
    if (gate) {
      const sch = (st && st.scheduler) || {};
      if (!sch || !sch.gateText) {
        gate.textContent = '正在读取任务状态…';
      } else {
        const lines = [];
        const intervalMin = Math.max(1, Math.round(Number(sch.intervalSec || 300) / 60));
        lines.push('调度：' + (sch.gateText || '充电且电量高于 80%') + ' · 每 ' + intervalMin + ' 分钟检查一次');
        const next = Number(sch.nextCheckAt) || 0;
        if (next) lines.push('下次检查：' + fmtClock(next));
        if (sch.lastOutcome) lines.push('最近：' + sch.lastOutcome);
        if (sch.trainingRunning) lines.push('模型训练正在运行…');
        if (sch.workerRunning) lines.push('离线分析正在运行…');
        gate.textContent = lines.join(' · ');
      }
    }
    scheduleTaskPoll();
  }

  function stopOfflinePoll() {
    if (offlinePollTimer) { clearTimeout(offlinePollTimer); offlinePollTimer = 0; }
  }

  function scheduleTaskPoll() {
    stopOfflinePoll();
    if (!fwAnalysis || !fwAnalysis.isOpen()) return;
    const c = (offlineStatus && offlineStatus.counts) || {};
    const sch = (offlineStatus && offlineStatus.scheduler) || {};
    let ms = 0;
    if ((c.running || 0) > 0 || sch.trainingRunning) ms = 5000;
    else if ((c.queued || c.waiting || 0) > 0 || (c.stopped || 0) > 0) ms = 30000;
    if (ms) offlinePollTimer = setTimeout(() => { offlinePollTimer = 0; loadTaskCenter(); }, ms);
  }

  async function loadTaskCenter() {
    try {
      const tc = await Api.prefAnalysisTasks();
      const os = await Api.prefOfflineStatus();
      renderTaskCenter(Object.assign({}, tc || {}, {scheduler: (os && os.scheduler) || {}}));
    } catch (e) {
      const list = document.getElementById('pref-tc-list');
      if (list) list.innerHTML = '<div class="pref-result-empty">读取任务失败：' + esc(e.message || e) + '</div>';
    }
  }

  async function removeOfflineTask(id) {
    try {
      const r = await Api.prefOfflineRemove(id);
      if (!r || !r.ok) throw new Error((r && r.error) || '移除失败');
      loadTaskCenter();
      refreshDirBadges();
    } catch (e) {
      Utils.toast((e.message || String(e)), 'err');
    }
  }

  async function stopOfflineTask(id) {
    try {
      const r = await Api.prefOfflineStop(id);
      if (!r || !r.ok) throw new Error((r && r.error) || '停止失败');
      loadTaskCenter();
      Utils.toast(r.message || '正在停止离线分析任务');
    } catch (e) {
      Utils.toast('停止离线任务失败：' + (e.message || String(e)), 'err');
    }
  }

  async function resumeOfflineTask(id) {
    try {
      const r = await Api.prefOfflineResume(id);
      if (!r || !r.ok) throw new Error((r && r.error) || '继续失败');
      loadTaskCenter();
      Utils.toast(r.message || '已恢复排队');
    } catch (e) {
      Utils.toast('继续离线任务失败：' + (e.message || String(e)), 'err');
    }
  }

  async function stopJobTask(jobId) {
    try {
      const r = await Api.prefAnalysisStop({job: jobId});
      if (!r || !r.ok) throw new Error((r && r.error) || '停止失败');
      Utils.toast(r.message || '正在停止：处理完当前曲目后停下并保留进度');
      loadTaskCenter();
    } catch (e) {
      Utils.toast('停止分析任务失败：' + (e.message || String(e)), 'err');
    }
  }

  async function resumeJobTask(jobId) {
    try {
      const r = await Api.prefAnalysisResume({job: jobId});
      if (!r || !r.ok) throw new Error((r && r.error) || '继续失败');
      Utils.toast(r.message || '已从上次停止的位置继续分析');
      loadTaskCenter();
    } catch (e) {
      Utils.toast('继续分析任务失败：' + (e.message || String(e)), 'err');
    }
  }

  async function clearDoneOffline() {
    if (!window.confirm('清除已完成和失败的离线任务记录？等待中/运行中的任务不受影响。')) return;
    try {
      const r = await Api.prefOfflineClear();
      if (!r || !r.ok) throw new Error((r && r.error) || '清除失败');
      loadTaskCenter();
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
      loadTaskCenter();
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
    const dbg = document.getElementById('pref-debug-btn');
    if (dbg) dbg.addEventListener('click', loadSemanticDebug);
    // 页面刷新后若有「训练后自动发布」待办且训练仍在运行，恢复轮询
    if (_autoPubSet().size) {
      Api.prefTrainState().then(r => { if (r && r.training && r.training.running) startModelPoll(); }).catch(() => {});
    }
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

  function bindGuide() {
    const guide = document.getElementById('pref-guide');
    if (!guide) return;
    let dismissed = false;
    try { dismissed = !!Store.get(GUIDE_KEY, false); } catch (_) {}
    if (dismissed) guide.classList.add('hidden');
    else guide.classList.remove('hidden');
    const btn = document.getElementById('pref-guide-close');
    if (btn) btn.addEventListener('click', () => {
      guide.classList.add('hidden');
      try { Store.set(GUIDE_KEY, true); } catch (_) {}
    });
  }

  function bindDirBadges() {
    const view1 = document.getElementById('view1');
    if (view1) view1.addEventListener('click', e => {
      const badge = e.target.closest('[data-pref-dir-badge-path]');
      if (!badge) return;
      e.preventDefault();
      e.stopPropagation();
      onDirBadgeClick(badge.dataset.prefDirBadgePath || '');
    }, true);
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
        taskFilter = '';
        document.querySelectorAll('#pref-tc-filters [data-tc-filter]').forEach(x =>
          x.classList.toggle('active', x.dataset.tcFilter === ''));
        loadTaskCenter();
      }
    });
    fwAnalysis.onToggle(open => {
      if (!open) stopOfflinePoll();
    });
    const refresh = document.getElementById('pref-analysis-refresh');
    if (refresh) refresh.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation(); loadTaskCenter();
    });
    const filters = document.getElementById('pref-tc-filters');
    if (filters) filters.addEventListener('click', e => {
      const b = e.target.closest('[data-tc-filter]');
      if (!b) return;
      e.preventDefault(); e.stopPropagation();
      taskFilter = b.dataset.tcFilter || '';
      filters.querySelectorAll('[data-tc-filter]').forEach(x => x.classList.toggle('active', x === b));
      if (offlineStatus) renderTaskCenter(offlineStatus);
    });
    const ocheck = document.getElementById('pref-offline-check');
    if (ocheck) ocheck.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation(); checkOfflineNow();
    });
    const oclear = document.getElementById('pref-offline-clear');
    if (oclear) oclear.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation(); clearDoneOffline();
    });
    win.addEventListener('click', e => {
      const view = e.target.closest('[data-tc-view]');
      if (view) {
        e.preventDefault(); e.stopPropagation();
        openFolderAnalysis(view.dataset.tcView, 'tc', {include: view.dataset.tcInclude !== '0'});
        return;
      }
      const re = e.target.closest('[data-tc-reanalyze]');
      if (re) {
        e.preventDefault(); e.stopPropagation();
        openFolderAnalysis(re.dataset.tcReanalyze, 'tc', {include: re.dataset.tcInclude !== '0'});
        return;
      }
      const rm = e.target.closest('[data-tc-remove]');
      if (rm) {
        e.preventDefault(); e.stopPropagation();
        removeOfflineTask(Number(rm.dataset.tcRemove));
        return;
      }
      const st = e.target.closest('[data-tc-stop]');
      if (st) {
        e.preventDefault(); e.stopPropagation();
        stopOfflineTask(Number(st.dataset.tcStop));
        return;
      }
      const rs = e.target.closest('[data-tc-resume]');
      if (rs) {
        e.preventDefault(); e.stopPropagation();
        resumeOfflineTask(Number(rs.dataset.tcResume));
        return;
      }
      const sj = e.target.closest('[data-tc-stop-job]');
      if (sj) {
        e.preventDefault(); e.stopPropagation();
        stopJobTask(sj.dataset.tcStopJob);
        return;
      }
      const rj = e.target.closest('[data-tc-resume-job]');
      if (rj) {
        e.preventDefault(); e.stopPropagation();
        resumeJobTask(rj.dataset.tcResumeJob);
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
      closeVotePop();
      const win = document.getElementById('pref-analysis');
      if (win && !win.classList.contains('hidden')) closeAnalysis();
      const rate = document.getElementById('pref-rate-overlay');
      if (rate && !rate.classList.contains('hidden')) closeRateSheet();
      const batch = document.getElementById('pref-batch-overlay');
      if (batch && !batch.classList.contains('hidden')) closeBatch();
      const modelOv = document.getElementById('pref-model-overlay');
      if (modelOv && !modelOv.classList.contains('hidden')) closeModelEditor();
    });
    bindVotePop();
  }

  function observeBadges() {
    if (typeof MutationObserver === 'undefined') return;
    let timer = 0;
    const schedule = () => {
      if (timer) return;
      timer = setTimeout(() => { timer = 0; paintBadges(); scheduleDirBadges(); scheduleFileBadges(false); }, 50);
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
    bindModels();
    if (!fwAnalysis) initAnalysisWindow();
    bindAnalysisGlobal();
    bindBrowsePref();
    bindGuide();
    bindDirBadges();
    observeBadges();
    refresh();
    refreshModels();
    loadSemanticDebug();
    scheduleDirBadges();
  }

  return {
    init, refresh, applyState, openBatch, openRateSheet, openFolderAnalysis,
    closeAnalysis, initAnalysisWindow, analysisFloat: () => fwAnalysis,
    toggleBrowsePrefView, enterBrowsePref: bprefEnter, exitBrowsePref: bprefExit,
    addFolderToOfflineQueue, refreshBrowsePref: bprefLoad,
    browsePrefActive: () => bprefActive, browsePrefDir: () => bprefDir,
    badgeHtml, paintBadges, labelOf, loadSemanticDebug, refreshDirBadges, refreshFileBadges,
    get state() { return state; }
  };
})();
