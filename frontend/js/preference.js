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
      try { refreshPrefDepsBar(false); } catch (_) {}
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
  // 第一列徽标：手动评价（★N / 不喜欢）优先；模型评分只用大拇指 + 票数（👍 N / 👎 N / 待定），点击可查看是哪个模型投的
  function badgeText(path) {
    const lab = labelOf(path);
    const info = fileStatusMap.get(keyOf(path));
    const analyzed = !!(info && !info.pending && info.bucket);
    if (!analyzed) {
      if (lab.disliked) return {cls: 'dislike', text: '👎', title: '我的差评（所有模型共享此负样本；分析后显示各模型票数）'};
      if (Number(lab.rating) > 0) return {cls: 'like', text: '★' + lab.rating, title: '我的打星：' + lab.rating + ' 星（所有模型共享）'};
      return null;
    }
    const lv = Number(info.likedVotes) || 0;
    const dv = Number(info.dislikedVotes) || 0;
    const src = (info.inherited && info.sourceName)
      ? (' · 继承自上层目录「' + info.sourceName + '」的分析') : '';
    const stale = info.stale ? '（模型有更新，重新分析后刷新）' : '';
    const manualNote = lab.disliked ? ' · 含我的差评' : (Number(lab.rating) > 0 ? ' · 我的打星 ' + lab.rating + '★' : '');
    // 徽标颜色与大拇指方向严格跟随整体 bucket（👎 只由品味模型决定），
    // 即使某风格模型投了 👍，品味模型判 👎 时也不会显示成绿色推荐；点浮窗可看每个模型明细。
    if (info.bucket === 'disliked') {
      return {cls: 'dislike voteable', text: '👎 ' + dv, vote: true,
              title: '模型投票 👎 ' + dv + '（品味模型判不喜欢；点击查看各模型明细）' + manualNote + src + stale};
    }
    if (info.bucket === 'liked') {
      const sNames = info.styleOnly && Array.isArray(info.styleRecommenders)
        ? info.styleRecommenders.map(r => r.name).filter(Boolean).join('、') : '';
      return {cls: 'like voteable', text: '👍 ' + lv, vote: true,
              title: '模型投票 👍 ' + lv + (info.styleOnly ? '（风格推荐：' + (sNames || '风格模型') + '）' : '（点击查看各模型明细）') + manualNote + src + stale};
    }
    return {cls: 'uncertain voteable', text: '—', vote: true,
            title: '模型弃权（点击查看各模型真实分数）' + manualNote + src + stale};
  }

  function paintBadges() {
    if (badgeRaf) return;
    badgeRaf = requestAnimationFrame(() => {
      badgeRaf = 0;
      document.querySelectorAll('[data-pref-badge-path]').forEach(el => {
        const p = el.dataset.prefBadgePath || '';
        const b = badgeText(p);
        const cls = 'pref-row-badge' + (b ? ' ' + b.cls : '');
        const text = b ? b.text : '';
        if (el.className !== cls) el.className = cls;
        if (el.textContent !== text) el.textContent = text;
        const t = b ? (b.title || '') : '';
        if (t) { if (el.title !== t) el.title = t; }
        else if (el.title) el.removeAttribute('title');
        if (b && b.vote) {
          el.setAttribute('data-vote-badge', '1');
          el.setAttribute('role', 'button');
        } else {
          el.removeAttribute('data-vote-badge');
          el.removeAttribute('role');
        }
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
        if (items[p]) {
          fileStatusMap.set(k, items[p]);
          if (Array.isArray(items[p].voteDetail)) {
            const vo = {
              title: items[p].title || Utils.basename(p), artist: items[p].artist || '',
              detail: items[p].voteDetail,
              likedVotes: Number(items[p].likedVotes || 0),
              dislikedVotes: Number(items[p].dislikedVotes || 0),
              modelCount: Number(items[p].modelCount || items[p].voteDetail.length || 1)
            };
            vo.styleOnly = !!items[p].styleOnly;
            voteRowMap.set(p, vo);
            voteRowMap.set(plain(p), vo);
          }
        } else fileStatusMap.delete(k);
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
    return '<span class="pref-row-badge' + (b ? ' ' + b.cls : '') + '"' +
      (b && b.vote ? ' data-vote-badge="1" role="button"' : '') +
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
        const parts = pubList.map(m => esc((m && m.name) ? m.name : '未命名'));
        votersEl.innerHTML = '<b>正在打分</b>：' + parts.join('、') +
          '（共 ' + pubList.length + ' 个 · 风格模型只投👍，👎由品味模型决定）';
        votersEl.classList.remove('empty');
      } else {
        votersEl.innerHTML = '<b>参与打分</b>：暂无模型 · 给品味模型点「开始训练」（自动全选打星曲目，训完自动参与打分）';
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
          const nm = m.name || '品味模型';
          const kindWord = m.kind === 'sub' ? '风格模型' : '品味模型';
          fromEl.textContent = '来自模型：' + nm + (nm === kindWord ? '' : '（' + kindWord + '）');
        }
      } else {
        report.textContent = '完成一次训练后，这里会用文字写出模型目前对你喜好的理解。';
        report.classList.add('empty');
        if (fromEl) fromEl.textContent = '';
      }
    }
    const head = document.getElementById('pref-head-state');
    if (head && state) {
      head.textContent = pubList.length ? (pubList.length + ' 个模型投票中') : '暂无投票模型';
    }
  }

  function formatTrainingDiagnostic(d) {
    if (!d || d.ok === false) return '训练输入诊断失败：' + ((d && d.error) || '无返回');
    const engines = d.engines || {};
    const cache = d.cache || {};
    const labels = d.labels || {};
    const reasonLabels = {
      embeddingMissing: '缺声学特征', musicnnMissing: '缺 MusicNN 画像', yamnetMissing: '缺 YAMNet 画像',
      fileMissing: '文件缺失/已移动', engineUnavailable: '引擎运行时不可用', analysisFailed: '解码或分析失败'
    };
    const lines = ['训练输入诊断（只读，未触发重训）'];
    for (const pid of ['musicnn', 'yamnet']) {
      const e = engines[pid] || {};
      const status = [
        '依赖包=' + (e.installed ? '已安装' : '未安装'),
        '运行时=' + (e.available ? '可用' : '不可用'),
        '自检=' + (e.selfTest ? '通过' : '未通过')
      ].join('，');
      lines.push(`- ${pid}: ${status}${e.selfTestMessage ? '；' + e.selfTestMessage : ''}`);
    }
    lines.push(`- 缓存：声学 ${cache.embedding || 0}，MusicNN ${cache.musicnn || 0}，YAMNet ${cache.yamnet || 0}`);
    lines.push(`- 标签：总 ${labels.total || 0}，就绪 ${labels.ready || 0}，缺声学 ${labels.missingEmbedding || 0}，` +
      `缺 MusicNN ${labels.missingMusicnn || 0}，缺 YAMNet ${labels.missingYamnet || 0}，` +
      `文件缺失 ${labels.blockedNoFile || 0}，引擎不可用 ${labels.engineUnavailable || 0}，分析失败 ${labels.analysisFailed || 0}`);
    const probe = d.probe || {};
    if (probe.pathTail) {
      const probeStatus = probe.ok ? '成功' : '失败';
      lines.push(`- 单轨解码探针：${probe.pathTail}；解码=${probeStatus}（${probe.stage || 'unknown'}，采样 ${probe.samples || 0}）` +
        `${probe.stderr ? '：' + probe.stderr : ''}`);
      for (const pid of ['musicnn', 'yamnet']) {
        const p = probe[pid];
        if (p) {
          lines.push(`  · ${pid}：${p.ok ? '画像生成成功' : '失败'}` +
            `${p.stage ? '（' + p.stage + '）' : ''}${p.error ? '：' + p.error : ''}`);
        }
      }
    }
    const items = d.items || [];
    if (items.length) {
      lines.push('- 未就绪样例：');
      for (const it of items.slice(0, 5)) {
        const reasons = (it.reasons || []).map(x => reasonLabels[x] || x).join('、');
        const errParts = Object.values(it.errors || {}).filter(Boolean);
        lines.push(`  · ${it.title || it.pathTail || '未命名'}（${it.kind || '?'}）：${reasons || '画像不完整'}` +
          (errParts.length ? `；${errParts.join('；')}` : ''));
      }
    } else {
      lines.push('- 未就绪样例：无');
    }
    return lines.join('\n');
  }

  async function loadSemanticDebug() {
    const box = document.getElementById('pref-semantic-debug');
    if (!box) return;
    box.textContent = '正在读取语义诊断…';
    try {
      const [r, diag] = await Promise.all([
        Api.prefSemanticDebug(),
        Api.prefTrainingDiagnostic().catch(e => ({ok: false, error: e.message || String(e)}))
      ]);
      const semanticText = (r && r.ok && r.text) ? r.text : ('语义诊断失败：' + ((r && r.error) || '无返回'));
      box.textContent = semanticText + '\n\n' + formatTrainingDiagnostic(diag);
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
      if (isDepMissing(r)) { openDepsMissing(r); return; }
      if (r && r.state) applyState(r.state);
      else await refresh();
      startTrainingPoll();
    } catch (e) {
      if (isDepMissing(e)) { if (status) { status.textContent = '缺少外置依赖包，请到依赖中心补全'; status.classList.add('err'); } openDepsMissing(e); return; }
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

  /* ---------- 多模型管理（唯一品味模型 + 风格模型、文件夹歌单选曲、自动参与打分） ---------- */
  let modelsData = null;
  let modelPollTimer = 0;
  let modelKindFilter = 'all';
  let modelSearch = '';
  let modelSaveBusy = false;
  let modelPreviewSeq = 0;
  const modelEdit = {mode: 'create', id: 0, kind: 'sub', folders: [], manual: [], excluded: [], tracksMap: new Map(), lastTotal: 0};

  function modelDisplayName(m) {
    return (m && m.name) ? m.name : ((m && m.kind === 'sub') ? '风格模型' : '品味模型');
  }

  function fmtWhen(ts) {
    if (!ts) return '';
    try {
      const d = new Date(Number(ts) * 1000);
      return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    } catch (_) { return ''; }
  }

  function findModelById(id) {
    return ((modelsData && modelsData.models) || []).find(x => Number(x.id) === Number(id)) || null;
  }

  async function refreshModels() {
    try {
      const r = await Api.prefModels();
      if (r && r.ok) {
        modelsData = r;
        if (state) {
          state.publishedModels = r.publishedModels || (r.models || [])
            .filter(m => m.status === 'published' && m.hasWeights)
            .map(m => ({id: m.id, name: m.name, kind: m.kind}));
        }
        const model = (state && state.model) || null;
        const activeModel = (r.models || []).find(m => m.kind !== 'sub' && m.hasWeights) || null;
        if (model && activeModel && state) {
          state.model = Object.assign({}, model, {name: model.name || activeModel.name});
        }
      }
    } catch (_) {}
    renderModels();
  }

  let pendingDelConfirm = {id: 0, until: 0};

  /* ---------- v5：依赖状态条 / 严格度免重训切换 / 风格挑歌 ---------- */
  let prefDepsLast = 0;
  function ensurePrefV5Style() {
    if (document.getElementById('pref-v5-style')) return;
    const s = document.createElement('style');
    s.id = 'pref-v5-style';
    s.textContent = `
      #pref-deps-bar { flex-shrink: 0; margin: 8px 10px 0; padding: 7px 10px; border-radius: 9px; background: rgba(30,41,59,.75); border: 1px solid rgba(148,163,184,.22); font-size: 12px; color: #cbd5e1; display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; }
      #pref-deps-bar .pdb-ok { color: #4ade80; font-weight: 600; }
      #pref-deps-bar .pdb-miss { color: #f87171; font-weight: 600; }
      #pref-deps-bar button { border: 1px solid rgba(56,189,248,.45); background: rgba(2,132,199,.22); color: #bae6fd; border-radius: 6px; padding: 3px 8px; font-size: 11px; cursor: pointer; }
      .pref-strict-row { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-top: 8px; padding: 7px 8px; background: rgba(30,41,59,.55); border-radius: 8px; font-size: 12px; color: #cbd5e1; }
      .pref-strict-label { color: #94a3b8; font-size: 11.5px; }
      .pref-strict-btn { border: 1px solid rgba(148,163,184,.3) !important; background: rgba(51,65,85,.7) !important; color: #cbd5e1 !important; border-radius: 6px; padding: 4px 10px !important; font-size: 12px !important; }
      .pref-strict-btn.on { background: rgba(20,184,166,.3) !important; border-color: #2dd4bf !important; color: #5eead4 !important; font-weight: 700; }
      .pref-strict-ref { margin-left: auto; font-size: 11px; color: #94a3b8; }
      .pref-upgrade-note { margin-top: 6px; font-size: 11.5px; color: #fbbf24; background: rgba(217,119,6,.15); border-radius: 6px; padding: 5px 8px; }
      .pref-style-tag { display: inline-block; font-size: 11px; color: #5eead4; background: rgba(13,148,136,.2); border: 1px solid rgba(45,212,191,.38); border-radius: 999px; padding: 1px 8px; margin-right: 5px; margin-bottom: 3px; }
      .pref-vote-model small { font-weight: 400; font-size: 11px; color: inherit; opacity: .95; }
      .pref-style-toolbar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 8px; }
      .pref-style-dir-row { display: flex; gap: 6px; margin-bottom: 8px; }
      .pref-style-dir-row input { flex: 1; min-width: 0; }
      #pref-style-list { max-height: min(56vh, 540px); overflow-y: auto; -webkit-overflow-scrolling: touch; border-radius: 8px; }
      .pref-style-score { font-size: 13px; font-weight: 700; color: #5eead4; }
      .pref-style-rec-tag { font-size: 10.5px; color: #4ade80; border: 1px solid rgba(74,222,128,.4); border-radius: 5px; padding: 0 4px; margin-left: 5px; }
      .pref-style-ref-line { font-size: 11px; color: #94a3b8; margin-top: 2px; }
    `;
    document.head.appendChild(s);
  }

  function isDepMissing(x) {
    const code = (x && (x.code || (x.data && x.data.code))) || '';
    return code === 'DEPENDENCY_MISSING' || code === 'ENGINE_RUNTIME_UNAVAILABLE';
  }

  function openDepsMissing(x) {
    let ids = [];
    if (x && Array.isArray(x.missingDeps)) ids = x.missingDeps;
    if (!ids.length && x && x.data && Array.isArray(x.data.missingDeps)) ids = x.data.missingDeps;
    if (!ids.length && x && x.depsAction && Array.isArray(x.depsAction.highlightIds)) ids = x.depsAction.highlightIds;
    ids = ids.map(String).filter(Boolean);
    if (!ids.length) ids = ['musicnn'];
    Utils.toast('缺少外置依赖包，已打开「依赖中心」定位缺失项', 'warn');
    if (typeof DepsCenter !== 'undefined' && DepsCenter.openHighlight) {
      DepsCenter.openHighlight(ids);
    } else if (typeof App !== 'undefined' && App.openModule) {
      App.openModule('deps');
    }
    prefDepsLast = 0;
    refreshPrefDepsBar(true);
    return true;
  }

  async function refreshPrefDepsBar(force) {
    const bar = document.getElementById('pref-deps-bar');
    if (!bar || typeof Api === 'undefined' || !Api.depsStatus) return;
    const now = Date.now();
    if (!force && now - prefDepsLast < 5000 && bar.innerHTML) return;
    prefDepsLast = now;
    try {
      const st = await Api.depsStatus(false);
      const items = (st && st.items) || [];
      const yam = items.find(x => x.id === 'musicnn');
      const ffm = items.find(x => x.id === 'ffmpeg');
      const yamOk = !!(yam && yam.installed && yam.runtimeReady !== false);
      bar.innerHTML =
        '<span>音乐语义引擎：' + (yamOk ? '<span class="pdb-ok">已就绪</span>' : '<span class="pdb-miss">未安装</span>') + '</span>' +
        '<span>FFmpeg：' + (ffm && ffm.installed ? '<span class="pdb-ok">已安装</span>' : '<span style="color:#fbbf24">未下载</span>') + '</span>' +
        (yamOk
          ? '<button type="button" data-pref-deps-open="1">依赖中心</button>'
          : '<button type="button" data-pref-deps-go="musicnn">去下载音乐语义引擎</button>');
    } catch (_) {}
  }

  function bindPrefDepsBar() {
    if (document.documentElement.dataset.prefDepsBound) return;
    document.documentElement.dataset.prefDepsBound = '1';
    document.addEventListener('click', e => {
      const t = e.target;
      if (!t || !t.closest) return;
      const go = t.closest('[data-pref-deps-go]');
      if (go) {
        e.preventDefault(); e.stopPropagation();
        openDepsMissing({code: 'DEPENDENCY_MISSING', missingDeps: [go.getAttribute('data-pref-deps-go')]});
        return;
      }
      const op = t.closest('[data-pref-deps-open]');
      if (op) {
        e.preventDefault(); e.stopPropagation();
        if (typeof DepsCenter !== 'undefined' && DepsCenter.openHighlight) DepsCenter.openHighlight([]);
        else if (typeof App !== 'undefined' && App.openModule) App.openModule('deps');
      }
    });
  }

  const STRICT_LABELS = {loose: '宽松', standard: '标准', strict: '严格'};
  async function applyModelStrictness(mid, stVal) {
    if (!mid || ['loose', 'standard', 'strict'].indexOf(stVal) < 0) return false;
    try {
      const r = await Api.prefModelStrictness(mid, stVal);
      if (!r || !r.ok) throw new Error((r && r.error) || '切换失败');
      const m = findModelById(mid);
      if (m) m.strictness = stVal;
      if (modelsData && Array.isArray(modelsData.models)) {
        const mm = modelsData.models.find(x => Number(x.id) === Number(mid));
        if (mm) mm.strictness = stVal;
      }
      renderModels();
      Utils.toast('已切换为「' + (STRICT_LABELS[stVal] || stVal) + '」档，无需重训即时生效');
      try { if (bprefActive) bprefLoad(); } catch (_) {}
      if (stylePick.modelId === mid) {
        stylePick.strictness = stVal;
        renderStyleToolbar();
        loadStyleRank();
      }
      return true;
    } catch (e) {
      Utils.toast('切换严格度失败：' + (e.message || e), 'err');
      return false;
    }
  }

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
    const all = (d.models || []).slice().sort((a, b) => {
      const am = a.kind === 'sub' ? 1 : 0, bm = b.kind === 'sub' ? 1 : 0;
      return am !== bm ? am - bm : Number(b.updatedAt || 0) - Number(a.updatedAt || 0);
    });
    const models = all.filter(m =>
      (modelKindFilter === 'all' || (m.kind === 'sub' ? 'sub' : 'main') === modelKindFilter) &&
      (!kw || ((m.name || '') + ' ' + (modelDisplayName(m) || '')).toLowerCase().indexOf(kw) >= 0));
    const subsAll = all.filter(m => m.kind === 'sub');
    const mainModel = all.find(m => m.kind !== 'sub') || null;
    const pendN = Number(d.pendingTrain || 0);
    const pendingBar = mainModel ? (
      '<div class="pref-pending-bar' + (pendN > 0 ? ' has-pending' : '') + '">' +
      '<span class="pref-pending-txt">待训练 <b>' + pendN + '</b> 首' +
      '<span class="pref-pending-note">' + (pendN > 0
        ? ' · 只是提醒，随时可以点右边立即训练'
        : ' · 已经跟上你最新的打星') + '</span></span>' +
      '<button type="button" class="small primary" data-model-act="pendtrain" data-id="' + Number(mainModel.id) + '"' +
      (busy ? ' disabled' : '') + '>立即训练</button></div>'
    ) : '';
    if (!models.length) {
      el.innerHTML = pendingBar + '<div class="pref-models-empty">' + (all.length
        ? '没有匹配当前筛选的模型。'
        : '正在准备品味模型…') + '</div>' + (!all.length ? '' : '');
      paintTraining();
      return;
    }
    el.innerHTML = pendingBar + models.map(m => {
      const isMain = m.kind !== 'sub';
      const isTraining = busy && trainMid === Number(m.id);
      const isPub = m.status === 'published';
      const kindChip = isMain
        ? '<span class="pref-model-chip main">品味模型 · 唯一</span>'
        : '<span class="pref-model-chip sub">风格模型</span>';
      const statusChip = isPub && m.hasWeights
        ? '<span class="pref-model-chip pub">参与打分</span>'
        : (m.hasWeights
          ? '<span class="pref-model-chip off">已暂停打分</span>'
          : '<span class="pref-model-chip draft">待训练</span>');
      const nTracks = (m.trainTracks || []).length;
      const folders = m.sourceFolders || [];
      const prog = isTraining
        ? '<div class="pref-model-prog">' + esc(tr.message || '训练中…') + ' ' + Number(tr.done || 0) + '/' + Number(tr.total || 0) + '</div>'
        : '';
      const srcLine = !isMain
        ? (folders.length
            ? ('绑定歌单文件夹 ' + folders.length + ' 个 · 合并曲目 ' + nTracks + ' 首 · 共享差评 ' + dislikedTotal + ' 首（作负样本）')
            : ('已选曲目 ' + nTracks + ' 首 · 共享差评 ' + dislikedTotal + ' 首（作负样本）'))
        : ('训练曲目：自动全选全部打星喜欢 ' + likedTotal + ' 首 + 共享差评 ' + dislikedTotal + ' 首');
      const folderNames = (!isMain && folders.length)
        ? ('<div class="pref-model-fnames">' + folders.slice(0, 4).map(f => '<span class="pref-f-tag">📁 ' + esc(f.name || plain(f.path)) + '</span>').join('') +
            (folders.length > 4 ? '<span class="pref-f-tag">+' + (folders.length - 4) + '</span>' : '') + '</div>')
        : '';
      const voteLine = isPub && m.hasWeights
        ? '<div class="pref-model-vote on">● 正在参与打分：' + (isMain ? ((m.multimodal || (m.engines || []).length >= 2) ? '两种听感引擎融合判断整体 👍 / 👎' : '判定整体 👍 / 👎') : ('只投 👍 风格推荐或弃权，不投 👎' + (m.dualEngine ? ' · 两种听感引擎交叉核对' : ''))) + '</div>'
        : (m.hasWeights
          ? '<div class="pref-model-vote draft">○ 已暂停打分：点「恢复打分」重新加入投票</div>'
          : '<div class="pref-model-vote off">○ 尚未训练：训练完成后会自动开启打分</div>');
      const act = (a, label, cls, title) => '<button type="button" class="small' + (cls ? ' ' + cls : '') +
        '" data-model-act="' + a + '" data-id="' + Number(m.id) + '"' +
        (title ? ' title="' + esc(title) + '"' : '') + (busy ? ' disabled' : '') + '>' + label + '</button>';
      const trainBtn = act('train', m.hasWeights ? '重新训练' : '开始训练', (!isPub || !m.hasWeights) ? 'primary' : '',
        isMain ? '全选全部打星喜欢 + 共享差评重新训练' : '自动同步绑定文件夹新曲后重新训练');
      const pubBtn = isMain ? '' : act('publish', isPub && m.hasWeights ? '暂停打分' : (m.hasWeights ? '恢复打分' : '训练并打分'), '', '切换该模型是否参与打分投票');
      const strictRow = (!isMain && m.isV5 && m.hasWeights)
        ? ('<div class="pref-strict-row"><span class="pref-strict-label">风格松紧</span>' +
            [['loose', '宽松'], ['standard', '标准'], ['strict', '严格']].map(([k, lab]) =>
              '<button type="button" class="pref-strict-btn' + ((m.strictness || 'standard') === k ? ' on' : '') +
              '" data-strict-act="' + k + '" data-id="' + Number(m.id) + '">' + lab + '</button>').join('') +
            '<span class="pref-strict-ref">参考 ' + (Number(m.refCount) || nTracks) + ' 首' +
              (Number(m.clusterCount) ? (' · ' + m.clusterCount + ' 子风格') : '') +
              (Number(m.conflictCount) ? (' · 滤冲突 ' + m.conflictCount) : '') + '</span></div>')
        : '';
      const upgradeNote = m.needsUpgrade
        ? '<div class="pref-upgrade-note">旧版模型 · 后台自动升级中（或点「重新训练」立即升级为风格图鉴）</div>'
        : '';
      let resetBtn = '';
      if (isMain) {
        const confirmingMain = pendingDelConfirm.id === Number(m.id) && pendingDelConfirm.until > Date.now();
        resetBtn = act('del', confirmingMain ? '确认删除并重训?' : '删除并重新训练',
          confirmingMain ? 'danger-ghost pref-danger-solid' : 'danger-ghost',
          '清空旧品味模型的权重、旧簇骨架与改名，从全部打星记录从零重新训练（不会删除你的打星、不喜欢和曲库文件；需连点两次确认）');
      }
      const actions = isMain
        ? [trainBtn, resetBtn, act('tracks', '查看曲目', '')]
        : [trainBtn, pubBtn, act('tracks', '选曲/歌单', 'primary')];
      const cons = (m.consistency && !m.consistency.ok)
        ? m.consistency
        : ((tr.errorCode === 'REF_INCONSISTENT' && Number(tr.modelId || 0) === Number(m.id) && tr.consistency) ? tr.consistency : null);
      let consPanel = '';
      if (cons && cons.ok === false) {
        const isMixed = cons.reason === 'mixed';
        const list = isMixed ? (cons.weakest || []) : (cons.outliers || []);
        consPanel = '<div class="pref-cons-panel">' +
          '<div class="pref-cons-head">⚠ ' + (isMixed ? '参考集像是混了几种风格，暂时没法形成稳定模型' : '参考集里混进了听感明显不一样的曲目') + '</div>' +
          '<div class="pref-cons-desc">' + (isMixed
            ? '这些歌彼此差异比较大，不像是同一种风格。请回到选曲页，只保留风格相近的曲目再训练；下面几首最不像大部队，可以先看看是不是选错了。'
            : '这些歌和其余参考曲目听感差异明显，会把风格模型带偏。剔除它们后再训练就能通过。') + '</div>' +
          (list.length
            ? '<ul class="pref-cons-list">' + list.slice(0, 8).map(x => '<li>🎵 ' + esc(x.title || plain(x.path || '')) +
                (x.artist ? ' <span>' + esc(x.artist) + '</span>' : '') + '</li>').join('') +
              (list.length > 8 ? '<li class="more">…… 共 ' + list.length + ' 首</li>' : '') + '</ul>'
            : '') +
          '<div class="pref-cons-actions">' +
            (isMixed
              ? act('tracks', '去选曲页调整', 'primary', '回到选曲页只保留风格相近的曲目后再训练')
              : (act('dropoutliers', '一键剔除并重训', 'primary', '把这些离群曲目从参考集剔除，然后自动重新训练') +
                 act('tracks', '去选曲页', '', '手动调整参考曲目'))) +
          '</div></div>';
      }
      if (isMain && m.isTaste && m.hasWeights) {
        actions.splice(2, 0, act('clusters', '我的风格', '', '用列表和星图查看模型记住的几种风格，给风格改名或恢复自动名'));
      }
      if (!isMain) {
        actions.push('<button type="button" class="small" data-model-act="stylepick" data-id="' + Number(m.id) + '" title="用该风格模型的风格参考集给文件夹曲目挑歌排序"' +
          ((busy || !m.hasWeights) ? ' disabled' : '') + '>风格挑歌</button>');
      }
      if (!isMain && folders.length) actions.push(act('sync', '同步新曲', '', '把绑定文件夹里新增的歌曲追加进来并自动重训'));
      actions.push(act('rename', '改名'));
      if (!isMain) {
        const confirming = pendingDelConfirm.id === Number(m.id) && pendingDelConfirm.until > Date.now();
        actions.push(act('del', confirming ? '确认删除?' : '删除',
          confirming ? 'danger-ghost pref-danger-solid' : 'danger-ghost',
          confirming ? '再次点击确认删除该风格模型' : '删除风格模型（需连点两次确认）'));
      }
      return '<div class="pref-model-item' + (isMain ? ' is-main' : '') + (isPub && m.hasWeights ? ' is-pub' : '') +
        '" data-model-id="' + Number(m.id) + '" data-model-kind="' + (isMain ? 'main' : 'sub') + '" data-model-name="' + esc(m.name || '') + '">' +
        '<div class="pref-model-head"><b>' + esc(modelDisplayName(m)) + '</b>' + kindChip + statusChip +
        '<span class="pref-model-date">' + esc(fmtWhen(m.updatedAt)) + '</span></div>' +
        '<div class="pref-model-sub">' + esc(srcLine) + '</div>' + folderNames + voteLine + consPanel + strictRow + upgradeNote +
        prog +
        '<div class="pref-model-actions">' + actions.join('') + '</div></div>';
    }).join('') + (modelKindFilter === 'all' && !kw && subsAll.length === 0
      ? '<div class="pref-models-empty pref-sub-cta">还没有风格模型。点上方「新建风格模型」，按某个文件夹歌单/风格训练一个专门推荐这类歌的模型。</div>' : '');
    paintTraining();
  }

  /* ---------- 我的风格（风格图鉴：统一列表 + 听感距离星图） ---------- */
  let clusterModelId = 0;
  let clusterSheetData = null;
  let clusterRenaming = '';
  let clusterBusy = false;
  let atlasKindFilter = 'all';
  let atlasView = 'list';
  let atlasShowLoose = false;
  let atlasSelectedId = '';
  let atlasMapHits = [];

  function closeClusterSheet() {
    const ov = document.getElementById('pref-cluster-overlay');
    if (ov) ov.classList.add('hidden');
    clusterRenaming = '';
  }

  async function openClusterManager(mid) {
    clusterModelId = Number(mid || 0);
    clusterRenaming = '';
    atlasSelectedId = '';
    try {
      const r = await Api.prefTasteClusters(clusterModelId);
      if (!r || !r.ok) throw new Error((r && r.error) || '读取我的风格失败');
      clusterSheetData = r;
      renderClusterSheet();
    } catch (e) {
      Utils.toast('读取我的风格失败: ' + (e.message || e), 'err');
    }
  }

  function atlasKindWord(k) { return k === 'dislike' ? '避雷' : '偏爱'; }
  function atlasActionWord(a) {
    return ({new: '新听出来的风格', joined: '有新歌归进来', merged: '合并了很像的风格',
      split: '自动分成了两簇', kept: ''})[a] || '';
  }

  function atlasFilteredClusters() {
    const cs = (clusterSheetData && clusterSheetData.clusters) || [];
    return cs.filter(c => atlasKindFilter === 'all' ||
      (atlasKindFilter === 'like' ? c.kind !== 'dislike' : c.kind === 'dislike'));
  }

  function clusterCardHtml(c) {
    const k = c.kind === 'dislike' ? 'dislike' : 'like';
    const renaming = clusterRenaming === c.id;
    const actWord = atlasActionWord(c.lastAction);
    const head = renaming
      ? '<input type="text" class="pref-cluster-rename-input" id="pref-cluster-rename-input" maxlength="16" value="' + esc(c.name) + '">' +
        '<button type="button" class="small primary" data-cact="rename-save" data-cid="' + esc(c.id) + '">保存</button>' +
        '<button type="button" class="small" data-cact="rename-cancel">取消</button>'
      : '<b class="pref-cluster-name">' + esc(c.name || '未命名风格') + '</b>' +
        '<span class="pref-cluster-chip k-' + k + '">' + atlasKindWord(k) + '</span>' +
        '<span class="pref-cluster-count">' + Number(c.count || 0) + ' 首</span>' +
        (actWord ? '<span class="pref-cluster-act">' + esc(actWord) + '</span>' : '');
    const btns = renaming ? '' :
      '<div class="pref-cluster-btns">' +
      '<button type="button" class="small" data-cact="rename" data-cid="' + esc(c.id) + '">改名</button>' +
      (c.userNamed ? '<button type="button" class="small" data-cact="reset-name" data-cid="' + esc(c.id) + '">恢复自动名</button>' : '') +
      '</div>';
    const kws = (c.keywords || []).slice(0, 3).map(w => '<span class="pref-style-kw">' + esc(w) + '</span>').join('');
    const reps = (c.representatives || []).slice(0, 3).map(mm =>
      '<span class="pref-style-rep">' + esc(mm.title || '未命名曲目') + (mm.artist ? ' <i>' + esc(mm.artist) + '</i>' : '') + '</span>'
    ).join('');
    const members = (c.members || []).map(mm =>
      '<div class="pref-cluster-member">' +
      '<span class="pref-cluster-mtitle">' + esc(mm.title || '未命名曲目') + (mm.artist ? ' <i>' + esc(mm.artist) + '</i>' : '') + '</span>' +
      (Number(mm.rating) ? '<span class="pref-style-star">★' + Number(mm.rating) + '</span>' : '') + '</div>'
    ).join('') || '<div class="pref-cluster-member muted">这个风格里暂时没有曲目</div>';
    return '<div class="pref-cluster-card pref-style-card kind-' + k + '" data-cluster-id="' + esc(c.id) + '">' +
      '<div class="pref-cluster-head">' + head + '</div>' +
      (c.description ? '<div class="pref-style-desc">' + esc(c.description) + '</div>' : '') +
      (kws ? '<div class="pref-style-kws">' + kws + '</div>' : '') +
      (reps ? '<div class="pref-style-reps"><span class="pref-style-reps-label">代表曲目</span>' + reps + '</div>' : '') +
      btns +
      '<details class="pref-cluster-details"><summary>看看里面有哪些歌（' + Number(c.count || 0) + ' 首）</summary>' +
      '<div class="pref-cluster-members">' + members + '</div></details></div>';
  }

  function atlasMapDetailHtml() {
    const cs = atlasFilteredClusters();
    const sel = cs.find(c => c.id === atlasSelectedId);
    if (sel) return clusterCardHtml(sel);
    if (!cs.length) return '<div class="pref-style-empty">还没有形成成熟风格簇。模型会继续按共同点观察，至少 4 首彼此贴近的新歌才会长成新风格。</div>';
    return '<div class="pref-style-map-hint">点一下星图上的风格节点，查看它的名字、气质和代表曲目。</div>';
  }

  function renderClusterSheet() {
    const d = clusterSheetData || {clusters: [], map: {points: [], loose: []}};
    let ov = document.getElementById('pref-cluster-overlay');
    if (!ov) {
      ov = document.createElement('div');
      ov.id = 'pref-cluster-overlay';
      ov.className = 'pref-cluster-overlay';
      document.body.appendChild(ov);
    }
    const cs = d.clusters || [];
    const likesN = cs.filter(c => c.kind !== 'dislike').length;
    const negsN = cs.filter(c => c.kind === 'dislike').length;
    const shown = atlasFilteredClusters();
    const pend = Number(d.pendingTrain || 0);
    const looseLikes = Number(d.looseLikeCount || 0);
    const looseNegs = Number(d.looseDislikeCount || 0);
    const looseTotal = looseLikes + looseNegs;
    const tab = (v, label) => '<button type="button" class="pref-style-tab' + (atlasView === v ? ' on' : '') +
      '" data-cact="view" data-view="' + v + '">' + label + '</button>';
    const filter = (k, label, n) => '<button type="button" class="pref-style-filter' + (atlasKindFilter === k ? ' on' : '') +
      '" data-cact="filter" data-kind="' + k + '">' + label + ' ' + n + '</button>';
    let body;
    if (atlasView === 'map') {
      body = '<div class="pref-style-map-wrap">' +
        '<canvas id="pref-style-map" class="pref-style-map" aria-label="风格星图"></canvas>' +
        '<div class="pref-style-map-legend"><span><i class="pref-style-dot like"></i>偏爱</span>' +
        '<span><i class="pref-style-dot dislike"></i>避雷</span>' +
        '<span>节点越近，听感越像；越大，记住的歌越多</span></div>' +
        (looseTotal ? '<label class="pref-style-loose-toggle"><input type="checkbox" id="pref-style-show-loose"' +
          (atlasShowLoose ? ' checked' : '') + '> 显示零散收藏（' + looseTotal + ' 首，未成风格）</label>' : '') +
        '</div><div id="pref-style-map-detail" class="pref-style-map-detail">' + atlasMapDetailHtml() + '</div>';
    } else if (shown.length) {
      body = shown.map(clusterCardHtml).join('');
    } else {
      body = '<div class="pref-style-empty">' + (cs.length ? '这个倾向下还没有风格簇。' :
        '还没有形成成熟风格簇：至少 4 首彼此贴近、且和已有风格分得开的歌，模型才会把它当成一种新风格。') + '</div>';
    }
    ov.innerHTML =
      '<div class="pref-cluster-sheet" role="dialog" aria-modal="true" aria-label="我的风格">' +
      '<div class="pref-cluster-sheet-head"><b>我的风格</b>' +
      '<button type="button" class="small" data-cact="close">关闭</button></div>' +
      '<div class="pref-cluster-sheet-sub">这是模型自己听出来的几种风格：喜欢 / 不喜欢只是每种风格的倾向，不是两个分区。' +
      '名字来自声音气质与氛围；聚类由模型自己决定，你只能给它改名或恢复自动名。' +
      (pend > 0 ? (' 当前有 <b>' + pend + '</b> 首新变化待训练。') : '') + '</div>' +
      '<div class="pref-style-toolbar">' +
      '<div class="pref-style-tabs" role="tablist">' + tab('list', '列表') + tab('map', '星图') + '</div>' +
      '<div class="pref-style-filters">' + filter('all', '全部', cs.length) +
      filter('like', '偏爱', likesN) + filter('dislike', '避雷', negsN) + '</div></div>' +
      (looseTotal ? '<div class="pref-style-loose-note">另有 ' + looseLikes + ' 首偏爱的零散收藏、' + looseNegs +
        ' 首避雷的零散记录还没形成稳定风格，它们仍会作为个体记忆参与判断。</div>' : '') +
      '<div class="pref-style-body">' + body + '</div>' +
      '<div class="pref-cluster-foot"><button type="button" class="small" data-cact="refresh">刷新</button></div></div>';
    ov.classList.remove('hidden');
    if (atlasView === 'map') {
      const cv = document.getElementById('pref-style-map');
      if (cv) cv.addEventListener('click', onStyleMapClick);
      requestAnimationFrame(drawStyleMap);
    }
  }

  function drawStyleMap() {
    atlasMapHits = [];
    const cv = document.getElementById('pref-style-map');
    if (!cv) return;
    const W = Math.max(260, cv.clientWidth || 320);
    const H = 300;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(W * dpr);
    cv.height = Math.round(H * dpr);
    cv.style.height = H + 'px';
    const ctx = cv.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const d = clusterSheetData || {};
    const map = d.map || {};
    const shownIds = new Set(atlasFilteredClusters().map(c => c.id));
    const pts = (map.points || []).filter(p => shownIds.has(p.id));
    const loose = atlasShowLoose ? (map.loose || []).filter(p => {
      const k = p.kind === 'dislike' ? 'dislike' : 'like';
      return atlasKindFilter === 'all' || (atlasKindFilter === 'like' ? k === 'like' : k === 'dislike');
    }) : [];
    const pad = 46;
    const px = x => pad + Math.max(0, Math.min(1, Number(x) || 0.5)) * (W - 2 * pad);
    const py = y => pad + Math.max(0, Math.min(1, Number(y) || 0.5)) * (H - 2 * pad);
    // 淡淡的坐标底纹，提示这是一张听感距离图（越靠越近越像）
    ctx.save();
    ctx.strokeStyle = 'rgba(255,255,255,.05)';
    ctx.lineWidth = 1;
    for (let i = 1; i <= 3; i++) {
      ctx.beginPath();
      ctx.arc(W / 2, H / 2, Math.min(W, H) * 0.13 * i, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
    if (!pts.length) {
      ctx.fillStyle = 'rgba(226,232,240,.62)';
      ctx.font = '13px sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('还没有形成成熟风格簇', W / 2, H / 2 - 8);
      ctx.font = '11px sans-serif';
      ctx.fillStyle = 'rgba(148,163,184,.85)';
      ctx.fillText('至少 4 首彼此贴近的新歌才会长成一种新风格', W / 2, H / 2 + 14);
      return;
    }
    // 零散收藏：小点，不抢风格节点的视觉
    for (const lp of loose) {
      const x = px(lp.x), y = py(lp.y);
      ctx.beginPath();
      ctx.arc(x, y, 3.2, 0, Math.PI * 2);
      ctx.fillStyle = lp.kind === 'dislike' ? 'rgba(201,122,134,.6)' : 'rgba(240,179,84,.62)';
      ctx.fill();
    }
    const ordered = pts.slice().sort((a, b) => (a.id === atlasSelectedId ? 1 : 0) - (b.id === atlasSelectedId ? 1 : 0));
    for (const p of ordered) {
      const x = px(p.x), y = py(p.y);
      const count = Number(p.count || 1);
      const r = Math.max(12, Math.min(28, 8 + Math.sqrt(count) * 2.2));
      const isDis = p.kind === 'dislike';
      const sel = p.id === atlasSelectedId;
      ctx.beginPath();
      ctx.arc(x, y, r + (sel ? 5 : 0), 0, Math.PI * 2);
      ctx.fillStyle = sel ? 'rgba(255,255,255,.16)' : (isDis ? 'rgba(201,122,134,.10)' : 'rgba(240,179,84,.10)');
      ctx.fill();
      ctx.beginPath();
      ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.fillStyle = isDis ? 'rgba(201,122,134,.88)' : 'rgba(240,179,84,.9)';
      ctx.fill();
      ctx.lineWidth = sel ? 3 : 1.5;
      ctx.strokeStyle = sel ? '#ffffff' : (isDis ? 'rgba(255,214,220,.75)' : 'rgba(255,240,208,.8)');
      ctx.stroke();
      ctx.fillStyle = isDis ? '#2b161b' : '#2b2008';
      ctx.font = '600 11px sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(String(count), x, y);
      // 风格名标签（太长做截断，避免压到别的节点）
      let label = String(p.name || '未命名风格');
      if (label.length > 12) label = label.slice(0, 11) + '…';
      ctx.font = '600 11px sans-serif';
      ctx.textBaseline = 'top';
      ctx.lineWidth = 3;
      ctx.strokeStyle = 'rgba(8,12,24,.82)';
      ctx.strokeText(label, x, y + r + 5);
      ctx.fillStyle = '#eef2f8';
      ctx.fillText(label, x, y + r + 5);
      atlasMapHits.push({id: p.id, x, y, r: Math.max(r, 16)});
    }
  }

  function onStyleMapClick(e) {
    const cv = document.getElementById('pref-style-map');
    if (!cv || !atlasMapHits.length) return;
    const rect = cv.getBoundingClientRect();
    const x = e.clientX - rect.left, y = e.clientY - rect.top;
    let hit = null, best = 1e9;
    for (const h of atlasMapHits) {
      const dd = (h.x - x) * (h.x - x) + (h.y - y) * (h.y - y);
      if (dd <= h.r * h.r && dd < best) { best = dd; hit = h; }
    }
    if (!hit) return;
    atlasSelectedId = hit.id;
    renderClusterSheet();
  }

  async function clusterOp(payload, okMsg) {
    if (clusterBusy) return;
    clusterBusy = true;
    try {
      const r = await Api.prefTasteClusterOp(Object.assign({modelId: clusterModelId}, payload));
      if (!r || !r.ok) throw new Error((r && r.error) || '操作失败');
      clusterSheetData = r;
      clusterRenaming = '';
      renderClusterSheet();
      Utils.toast(okMsg || '已更新');
      refreshModels().catch(() => {});
      refresh().catch(() => {});
    } catch (e) {
      Utils.toast('操作失败: ' + (e.message || e), 'err');
    } finally {
      clusterBusy = false;
    }
  }

  document.addEventListener('click', e => {
    const b = e.target.closest ? e.target.closest('[data-cact]') : null;
    if (!b || b.disabled) return;
    const ov = document.getElementById('pref-cluster-overlay');
    if (!ov || !ov.contains(b)) return;
    e.preventDefault();
    e.stopPropagation();
    const act = b.dataset.cact;
    const cid = b.dataset.cid || '';
    if (act === 'close') { closeClusterSheet(); return; }
    if (act === 'refresh') { openClusterManager(clusterModelId); return; }
    if (act === 'view') { atlasView = b.dataset.view === 'map' ? 'map' : 'list'; renderClusterSheet(); return; }
    if (act === 'filter') { atlasKindFilter = b.dataset.kind || 'all'; atlasSelectedId = ''; renderClusterSheet(); return; }
    if (act === 'rename') {
      clusterRenaming = cid;
      renderClusterSheet();
      const inp = document.getElementById('pref-cluster-rename-input');
      if (inp) { inp.focus(); inp.select(); }
      return;
    }
    if (act === 'rename-cancel') { clusterRenaming = ''; renderClusterSheet(); return; }
    if (act === 'rename-save') {
      const inp = document.getElementById('pref-cluster-rename-input');
      const nm = inp ? String(inp.value || '').trim() : '';
      if (!nm) { Utils.toast('风格名不能为空', 'warn'); return; }
      clusterRenaming = '';
      clusterOp({action: 'rename', id: cid, name: nm}, '改好了，新名字会用在解释和重评结果里');
      return;
    }
    if (act === 'reset-name') {
      clusterOp({action: 'reset_name', id: cid}, '已恢复自动命名');
    }
  });

  document.addEventListener('change', e => {
    if (e.target && e.target.id === 'pref-style-show-loose') {
      atlasShowLoose = !!e.target.checked;
      renderClusterSheet();
    }
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      const ov = document.getElementById('pref-cluster-overlay');
      if (ov && !ov.classList.contains('hidden')) closeClusterSheet();
    }
  });

  /* ---------- 模型编辑弹窗（风格模型设置 / 品味模型曲目查看） ---------- */
  function openModelEditor(mode, model) {
    const ov = document.getElementById('pref-model-overlay');
    if (!ov) return;
    const titleEl = document.getElementById('pref-model-title');
    const nameIn = document.getElementById('pref-model-name');
    const subBox = document.getElementById('pref-model-sub-edit');
    const mainBox = document.getElementById('pref-model-main-view');
    const okBtn = document.getElementById('pref-model-confirm');
    const stEl = document.getElementById('pref-model-status');
    if (stEl) stEl.textContent = '';

    if (mode === 'edit' && model && model.kind !== 'sub') {
      modelEdit.mode = 'viewMain';
      modelEdit.id = Number(model.id);
      modelEdit.kind = 'main';
      if (titleEl) titleEl.textContent = '品味模型曲目来源';
      if (nameIn) { nameIn.value = modelDisplayName(model); nameIn.readOnly = true; }
      if (subBox) subBox.classList.add('hidden');
      if (mainBox) mainBox.classList.remove('hidden');
      if (okBtn) okBtn.textContent = '开始训练品味模型';
      const liked = (modelsData && modelsData.pools && modelsData.pools.liked) || [];
      const disliked = (modelsData && modelsData.pools && modelsData.pools.disliked) || [];
      const tip = document.getElementById('pref-model-main-tip');
      if (tip) tip.textContent = '品味模型全局唯一：每次训练自动全选当前全部 ' + liked.length + ' 首打星喜欢曲目 + 全部 ' + disliked.length + ' 首差评曲目，无需手动勾选。打分时负责整体👍/👎判断。';
      const box = document.getElementById('pref-model-main-liked');
      if (box) box.innerHTML = liked.map(l => '<div class="pref-model-picked-item"><span class="pref-model-picked-title">★' + Number(l.rating || 0) + ' ' + esc(l.title || '未命名') + (l.artist ? ' · ' + esc(l.artist) : '') + '</span></div>').join('') || '<div class="pref-models-empty">还没有打星喜欢曲目。</div>';
      if (titleEl && nameIn) nameIn.placeholder = '品味模型';
    } else {
      const editing = (mode === 'edit' && model && model.kind === 'sub');
      modelEdit.mode = editing ? 'edit' : 'create';
      modelEdit.id = editing ? Number(model.id) : 0;
      modelEdit.kind = 'sub';
      modelEdit.folders = editing ? (model.sourceFolders || []).map(f => ({
        path: plain(f.path), name: f.name || Utils.basename(plain(f.path)), includeSubdirs: !!f.includeSubdirs
      })) : [];
      let manual = editing && Array.isArray(model.manualPaths) && model.manualPaths.length
        ? model.manualPaths.map(plain)
        : (editing && !(model.sourceFolders || []).length ? (model.trainTracks || []).map(t => plain(t.path || '')).filter(Boolean) : []);
      manual = manual.filter((v, i) => v && manual.indexOf(v) === i);
      modelEdit.manual = manual;
      modelEdit.excluded = editing ? (model.excludedPaths || []).map(plain).filter(Boolean) : [];
      modelEdit.tracksMap = new Map();
      if (editing) {
        (model.trainTracks || []).forEach(t => {
          const p = plain(t.path || '');
          if (p) modelEdit.tracksMap.set(p, t.title || Utils.basename(p));
        });
      }
      if (titleEl) titleEl.textContent = editing ? ('风格模型「' + modelDisplayName(model) + '」选曲设置') : '新建风格模型';
      if (nameIn) { nameIn.value = editing ? modelDisplayName(model) : ''; nameIn.readOnly = false; }
      if (subBox) subBox.classList.remove('hidden');
      if (mainBox) mainBox.classList.add('hidden');
      if (okBtn) okBtn.textContent = editing ? '保存并重新训练' : '保存并训练';
    }
    const note = document.getElementById('pref-model-dislike-note');
    const disCount = ((modelsData && modelsData.pools && modelsData.pools.disliked) || []).length;
    if (note) {
      note.textContent = modelEdit.kind === 'main'
        ? '差评曲目所有模型共享；品味模型判定的「不喜欢」不会因为风格模型推荐而被推翻。'
        : '共享差评 ' + disCount + ' 首会自动作为负样本导入训练；风格模型打分时只投👍风格推荐或弃权（不投👎）。绑定歌单文件夹后，下次文件夹新增歌曲会在重新训练时自动追加（已手动排除的曲目不会被加回）。';
    }
    renderEditorLists();
    if (modelEdit.kind === 'sub') refreshEditorPreview();
    ov.classList.remove('picking');
    ov.classList.remove('hidden');
  }

  function closeModelEditor() {
    closeFolderPicker(false);
    const ov = document.getElementById('pref-model-overlay');
    if (ov) { ov.classList.remove('picking'); ov.classList.add('hidden'); }
  }

  function renderEditorLists() {
    const fbox = document.getElementById('pref-model-folders');
    const mbox = document.getElementById('pref-model-picked');
    const fc = document.getElementById('pref-model-folder-count');
    const mc = document.getElementById('pref-model-picked-count');
    if (fc) fc.textContent = modelEdit.folders.length + ' 个';
    if (mc) mc.textContent = modelEdit.manual.length + ' 首';
    if (fbox) {
      fbox.innerHTML = modelEdit.folders.length ? modelEdit.folders.map(f =>
        '<span class="pref-fchip"><span class="pref-fchip-name">📁 ' + esc(f.name || Utils.basename(f.path)) + '</span>' +
        '<span class="pref-fchip-meta">' + (f.includeSubdirs ? '含子目录' : '仅本层') + '</span>' +
        '<button type="button" class="pref-fchip-del" data-unbind-folder="' + esc(f.path) + '" title="解绑该文件夹歌单">✕</button></span>'
      ).join('') : '<div class="pref-f-empty">尚未绑定文件夹歌单：点下方「浏览文件夹歌单选曲」，勾选文件夹即可全选并自动同步。</div>';
    }
    if (mbox) {
      mbox.innerHTML = modelEdit.manual.length ? modelEdit.manual.map(p =>
        '<div class="pref-model-picked-item"><span class="pref-model-picked-title" title="' + esc(p) + '">' +
        esc(modelEdit.tracksMap.get(p) || Utils.basename(p)) + '</span>' +
        '<button type="button" class="small pref-model-picked-del" data-manual-del="' + esc(p) + '" title="移除">✕</button></div>'
      ).join('') : '<div class="pref-f-empty">没有单独勾选的曲目。</div>';
    }
  }

  function foldersPayload() {
    return modelEdit.folders.map(f => ({path: f.path, includeSubdirs: !!f.includeSubdirs}));
  }

  async function refreshEditorPreview() {
    if (modelEdit.kind === 'main') return;
    const seq = ++modelPreviewSeq;
    const sum = document.getElementById('pref-model-merge-sum');
    try {
      const r = await Api.prefPickPreview(foldersPayload(), modelEdit.manual, modelEdit.excluded, null);
      if (seq !== modelPreviewSeq || !r || !r.ok) return;
      modelEdit.lastTotal = Number(r.total || 0);
      (r.items || []).forEach(it => {
        const p = plain(it.path || '');
        if (p) modelEdit.tracksMap.set(p, it.title || it.name || Utils.basename(p));
      });
      if (sum) sum.textContent = '合并后共 ' + (r.total || 0) + ' 首曲目（文件夹歌曲 ' + (r.folderSongs || 0) + ' + 手动补充 ' +
        (r.manualCount || 0) + '，已排除 ' + (r.excludedCount || 0) + ' 首）' + (modelEdit.folders.length ? ' · 重训时自动带上歌单新增曲目' : '');
    } catch (e) {
      if (sum && seq === modelPreviewSeq) sum.textContent = '曲目合并预览失败：' + (e.message || e);
    }
  }

  async function syncEditorFoldersNow() {
    if (!modelEdit.folders.length) { Utils.toast('还没有绑定文件夹歌单，请先点「浏览文件夹歌单选曲」', 'warn'); return; }
    const r = await Api.prefPickPreview(foldersPayload(), modelEdit.manual, modelEdit.excluded, modelEdit.manual);
    if (r && r.ok) {
      (r.items || []).forEach(it => {
        const p = plain(it.path || '');
        if (p) modelEdit.tracksMap.set(p, it.title || it.name || Utils.basename(p));
      });
      Utils.toast('已按当前歌单同步选曲预览（共 ' + (r.total || 0) + ' 首）；点「保存并训练」即可训练这些曲目');
      refreshEditorPreview();
    }
  }

  async function saveModelEditor() {
    if (modelSaveBusy) return;
    const stEl = document.getElementById('pref-model-status');
    if (modelEdit.mode === 'viewMain') {
      const id = modelEdit.id;
      closeModelEditor();
      Utils.toast('品味模型开始训练（自动全选打星曲目），完成后自动参与打分');
      startModelTrain(id);
      return;
    }
    const folders = foldersPayload();
    const manual = modelEdit.manual.slice();
    if (!folders.length && !manual.length) {
      if (stEl) { stEl.textContent = '请先点「浏览文件夹歌单选曲」，至少绑定一个文件夹歌单或勾选曲目。'; stEl.classList.add('err'); }
      Utils.toast('请先选择文件夹歌单或勾选曲目', 'warn');
      return;
    }
    let name = (document.getElementById('pref-model-name') || {}).value || '';
    name = name.trim();
    if (!name) name = (modelEdit.folders[0] && modelEdit.folders[0].name) || '风格模型';
    modelSaveBusy = true;
    const btn = document.getElementById('pref-model-confirm');
    if (btn) btn.disabled = true;
    if (stEl) { stEl.textContent = '正在保存曲目来源…'; stEl.classList.remove('err'); }
    try {
      let mid = modelEdit.id;
      if (modelEdit.mode === 'edit' && mid) {
        const old = findModelById(mid);
        if (old && old.name !== name) {
          const rr = await Api.prefModelRename(mid, name);
          if (!rr || !rr.ok) throw new Error((rr && rr.error) || '改名失败');
        }
        const r = await Api.prefModelTracks(mid, manual, folders, modelEdit.excluded);
        if (!r || !r.ok) throw new Error((r && r.error) || '保存选曲失败');
      } else {
        const r = await Api.prefModelCreate(name, 'sub', manual, folders, modelEdit.excluded);
        if (!r || !r.ok) throw new Error((r && r.error) || '新建模型失败');
        mid = Number(r.model && r.model.id);
      }
      closeModelEditor();
      await refreshModels();
      try { await refresh(); } catch (_) {}
      Utils.toast('「' + name + '」开始训练，完成后自动参与打分');
      await startModelTrain(mid);
    } catch (e) {
      if (stEl) { stEl.textContent = e.message || String(e); stEl.classList.add('err'); }
      Utils.toast('保存失败: ' + (e.message || e), 'err');
    } finally {
      modelSaveBusy = false;
      if (btn) btn.disabled = false;
    }
  }

  /* ---------- 全屏独立文件夹歌单选曲页（不叠浮窗、不遮挡，返回键可退出） ---------- */
  const ppk = {
    folders: [], manual: [], excluded: [], tracksMap: new Map(), prevPaths: [],
    dirPath: '', parentPath: '', includeSubdirs: false, tab: 'folders',
    dirs: [], files: [], roots: [], preview: {total: 0, items: [], folderSongs: 0, manualCount: 0, excludedCount: 0},
    seq: 0, previewSeq: 0, prevSet: new Set(), suggestedName: ''
  };

  function ensurePickerDom() {
    let el = document.getElementById('pref-pick-screen');
    if (el) return el;
    el = document.createElement('div');
    el.id = 'pref-pick-screen';
    el.className = 'ppk-screen hidden';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-modal', 'true');
    el.setAttribute('aria-label', '文件夹歌单选曲');
    el.innerHTML =
      '<div class="ppk-top">' +
        '<button type="button" class="small ppk-back" id="ppk-cancel">✕ 取消</button>' +
        '<div class="ppk-title-wrap"><b>给「<span id="ppk-model-name">风格模型</span>」选歌单</b>' +
        '<span class="ppk-sub">勾选文件夹 = 全选并绑定，下次文件夹加曲自动同步</span></div>' +
        '<button type="button" class="small primary ppk-done" id="ppk-done">完成选曲 (0)</button>' +
      '</div>' +
      '<div class="ppk-tabs" role="tablist">' +
        '<button type="button" class="ppk-tab active" data-ppk-tab="folders" role="tab">📁 文件夹 / 曲目浏览</button>' +
        '<button type="button" class="ppk-tab" data-ppk-tab="selected" role="tab">✓ 已选曲目 <b id="ppk-sel-tab-n">0</b></button>' +
      '</div>' +
      '<div id="ppk-browse-pane" class="ppk-pane">' +
        '<div class="ppk-bar-row">' +
          '<button type="button" class="small" id="ppk-up">‹ 上一级</button>' +
          '<div class="ppk-crumb" id="ppk-crumb"></div>' +
          '<label class="ppk-subdir-opt"><input type="checkbox" id="ppk-subdirs"> 含子文件夹</label>' +
        '</div>' +
        '<div class="ppk-roots" id="ppk-roots"></div>' +
        '<div class="ppk-sel-bar">' +
          '<button type="button" class="ppk-bind-cur" id="ppk-bind-cur">✓ 全选并绑定本文件夹歌单</button>' +
          '<div class="ppk-sel-mini">' +
            '<button type="button" class="small" id="ppk-all-page">全选本页歌曲</button>' +
            '<button type="button" class="small" id="ppk-none-page">取消本页勾选</button>' +
          '</div>' +
        '</div>' +
        '<div class="ppk-list" id="ppk-list">' +
          '<div id="ppk-dirs" class="ppk-dirs"></div>' +
          '<div id="ppk-files" class="ppk-files"></div>' +
        '</div>' +
      '</div>' +
      '<div id="ppk-selected-pane" class="ppk-pane hidden">' +
        '<div class="ppk-sel-summary" id="ppk-sel-summary"></div>' +
        '<div class="ppk-list" id="ppk-sel-list"></div>' +
        '<div class="ppk-sel-foot">' +
          '<button type="button" class="small" id="ppk-clear-all">清空全部选曲与绑定</button>' +
          '<button type="button" class="small primary" id="ppk-done-2">完成选曲</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(el);

    el.querySelectorAll('[data-ppk-tab]').forEach(b => b.addEventListener('click', () => {
      ppk.tab = b.dataset.ppkTab || 'folders';
      ppkRenderTabs();
    }));
    document.getElementById('ppk-cancel').addEventListener('click', () => closeFolderPicker(false));
    document.getElementById('ppk-done').addEventListener('click', () => closeFolderPicker(true));
    document.getElementById('ppk-done-2').addEventListener('click', () => closeFolderPicker(true));
    document.getElementById('ppk-up').addEventListener('click', () => { if (ppk.parentPath) ppkLoadDir(ppk.parentPath); });
    document.getElementById('ppk-subdirs').addEventListener('change', e => {
      ppk.includeSubdirs = !!e.target.checked;
      // 若当前所在文件夹已绑定，同步更新它的含子目录设置
      ppk.folders.forEach(f => {
        if (plain(f.path) === ppk.dirPath) f.includeSubdirs = ppk.includeSubdirs;
      });
      ppkRenderRoots();
      ppkRenderBindCur();
      ppkLoadDir(ppk.dirPath);
      ppkRefreshPreview();
    });
    document.getElementById('ppk-bind-cur').addEventListener('click', () => {
      if (!ppk.dirPath) return;
      const idx = ppk.folders.findIndex(f => plain(f.path) === ppk.dirPath);
      if (idx >= 0) {
        ppk.folders.splice(idx, 1);
        Utils.toast('已解绑本文件夹歌单');
      } else {
        bindFolderInto(ppk.dirPath, ppk.includeSubdirs);
      }
      ppkRenderDirList();
      ppkRenderRoots();
      ppkRenderBindCur();
      ppkRefreshPreview();
    });
    document.getElementById('ppk-all-page').addEventListener('click', () => {
      let n = 0;
      ppk.files.forEach(f => {
        const p = plain(f.path || '');
        if (!p) return;
        ppk.excluded = ppk.excluded.filter(x => x !== p);
        if (ppk.manual.indexOf(p) < 0) { ppk.manual.push(p); n++; }
        ppk.tracksMap.set(p, f.title || f.name || Utils.basename(p));
      });
      el.querySelectorAll('.ppk-file-check').forEach(c => { c.checked = true; });
      Utils.toast('已勾选本页全部 ' + ppk.files.length + ' 首音频' + (n ? '' : '（之前已全部勾选）'));
      ppkRefreshPreview();
    });
    document.getElementById('ppk-none-page').addEventListener('click', () => {
      ppk.files.forEach(f => {
        const p = plain(f.path || '');
        if (!p) return;
        ppk.manual = ppk.manual.filter(x => x !== p);
        if (ppk.excluded.indexOf(p) < 0) ppk.excluded.push(p);
      });
      el.querySelectorAll('.ppk-file-check').forEach(c => { c.checked = false; });
      Utils.toast('已取消本页全部勾选');
      ppkRefreshPreview();
    });
    document.getElementById('ppk-clear-all').addEventListener('click', () => {
      ppk.folders = [];
      ppk.manual = [];
      ppk.excluded = [];
      ppkRefreshPreview().then(() => ppkRenderSelected());
      ppkRenderBindCur();
    });

    // 文件夹勾选（事件委托在 change，兼容触屏 label 点击与无障碍）
    el.addEventListener('change', e => {
      const t = e.target;
      if (!t || !t.matches) return;
      const bd = t.getAttribute('data-ppk-bind-dir');
      if (bd) {
        const fp = plain(bd);
        if (t.checked) bindFolderInto(fp, ppk.includeSubdirs);
        else ppk.folders = ppk.folders.filter(f => plain(f.path) !== fp);
        ppkRenderDirList();
        ppkRenderBindCur();
        ppkRefreshPreview();
        return;
      }
      const ff = t.getAttribute('data-ppk-file');
      if (ff) {
        togglePpkFile(plain(ff), !!t.checked);
        ppkRefreshPreview();
      }
    });
    el.addEventListener('click', e => {
      const t = e.target;
      if (!t || !t.closest) return;
      const crumb = t.closest('[data-ppk-crumb]');
      if (crumb) { ppkLoadDir(crumb.getAttribute('data-ppk-crumb') || ''); return; }
      const rootB = t.closest('[data-ppk-root]');
      if (rootB) { ppkLoadDir(rootB.getAttribute('data-ppk-root') || ''); return; }
      const ent = t.closest('[data-ppk-enter]');
      if (ent && !t.closest('label')) { ppkLoadDir(ent.getAttribute('data-ppk-enter') || ''); return; }
      const rm = t.closest('[data-ppk-rm]');
      if (rm) {
        const rp = plain(rm.getAttribute('data-ppk-rm') || '');
        ppk.manual = ppk.manual.filter(x => x !== rp);
        if (ppk.excluded.indexOf(rp) < 0) ppk.excluded.push(rp);
        ppkRefreshPreview().then(() => { ppkRenderSelected(); ppkSyncVisibleChecks(); });
      }
    });
    return el;
  }

  function bindFolderInto(p, includeSubdirs) {
    if (!p) return;
    if (ppk.folders.some(f => plain(f.path) === p)) return;
    const name = Utils.basename(p) || p;
    ppk.folders.push({path: p, name, includeSubdirs: !!includeSubdirs});
    // 用户明确勾选「全选该文件夹歌单」：清掉本文件夹下的旧排除记录，确保真全选
    ppk.excluded = ppk.excluded.filter(x => !(x === p || x.indexOf(p + '/') === 0));
    // 只在选曲草稿里生成建议名：点「完成选曲」才写入模型名输入框，取消时零副作用
    if (!ppk.suggestedName) {
      const nameIn = document.getElementById('pref-model-name');
      if (!nameIn || !nameIn.value.trim()) {
        const taken = ((modelsData && modelsData.models) || []).map(m => m.name);
        let cand = name;
        if (taken.indexOf(cand) >= 0) cand = name + '口味';
        let n = 2;
        const base = cand;
        while (taken.indexOf(cand) >= 0 && n < 50) { cand = base + n; n++; }
        ppk.suggestedName = cand.slice(0, 24);
        const headName = document.getElementById('ppk-model-name');
        if (headName) headName.textContent = ppk.suggestedName;
      }
    }
  }

  function togglePpkFile(p, checked) {
    if (!p) return;
    if (checked) {
      ppk.excluded = ppk.excluded.filter(x => x !== p);
      if (ppk.manual.indexOf(p) < 0) ppk.manual.push(p);
      const f = ppk.files.find(x => plain(x.path || '') === p);
      if (f) ppk.tracksMap.set(p, f.title || f.name || Utils.basename(p));
    } else {
      ppk.manual = ppk.manual.filter(x => x !== p);
      if (ppk.excluded.indexOf(p) < 0) ppk.excluded.push(p);
    }
  }

  function pickerIsOpen() {
    const el = document.getElementById('pref-pick-screen');
    return !!(el && !el.classList.contains('hidden'));
  }

  function openFolderPicker() {
    ensurePickerDom();
    ppk.folders = modelEdit.folders.map(f => ({path: plain(f.path), name: f.name, includeSubdirs: !!f.includeSubdirs}));
    ppk.manual = modelEdit.manual.slice();
    ppk.excluded = modelEdit.excluded.slice();
    ppk.tracksMap = new Map(modelEdit.tracksMap);
    ppk.includeSubdirs = ppk.folders.length ? !!ppk.folders[0].includeSubdirs : false;
    ppk.tab = 'folders';
    ppk.suggestedName = '';
    const prevList = [];
    (modelEdit.manual || []).forEach(p => prevList.push(p));
    ppk.prevSet = new Set(prevList);
    const nameIn = document.getElementById('pref-model-name');
    document.getElementById('ppk-model-name').textContent = (nameIn && nameIn.value.trim()) || '新口味';
    document.getElementById('ppk-subdirs').checked = ppk.includeSubdirs;
    ppkRenderTabs();
    document.getElementById('pref-pick-screen').classList.remove('hidden');
    const startDir = ppk.folders.length ? plain(ppk.folders[0].path) : (plain(App.path || '') || '');
    ppkLoadDir(startDir);
    ppkRefreshPreview();
  }

  function closeFolderPicker(apply) {
    const el = document.getElementById('pref-pick-screen');
    if (!el || el.classList.contains('hidden')) return;
    // 作废未完成的目录/预览响应，避免关闭后迟到响应污染下一次选曲
    ppk.seq++;
    ppk.previewSeq++;
    if (apply) {
      modelEdit.folders = ppk.folders.map(f => ({path: plain(f.path), name: f.name, includeSubdirs: !!f.includeSubdirs}));
      modelEdit.manual = ppk.manual.slice();
      modelEdit.excluded = ppk.excluded.slice();
      modelEdit.tracksMap = new Map(ppk.tracksMap);
      const nameIn = document.getElementById('pref-model-name');
      if (nameIn && !nameIn.value.trim() && modelEdit.folders.length) {
        nameIn.value = (ppk.suggestedName || modelEdit.folders[0].name || '风格模型').slice(0, 24);
      }
      renderEditorLists();
      refreshEditorPreview();
    }
    el.classList.add('hidden');
  }

  function ppkRenderTabs() {
    const el = document.getElementById('pref-pick-screen');
    if (!el) return;
    el.querySelectorAll('[data-ppk-tab]').forEach(b => b.classList.toggle('active', b.dataset.ppkTab === ppk.tab));
    document.getElementById('ppk-browse-pane').classList.toggle('hidden', ppk.tab !== 'folders');
    document.getElementById('ppk-selected-pane').classList.toggle('hidden', ppk.tab !== 'selected');
    if (ppk.tab === 'selected') ppkRenderSelected();
  }

  function ppkRenderCrumb() {
    const box = document.getElementById('ppk-crumb');
    if (!box) return;
    const cur = ppk.dirPath || '/';
    const parts = cur.split('/').filter(Boolean);
    let html = '<button type="button" class="ppk-crumb-btn" data-ppk-crumb="/">/</button>';
    let acc = '';
    parts.forEach(seg => {
      acc += '/' + seg;
      html += '<button type="button" class="ppk-crumb-btn" data-ppk-crumb="' + esc(acc) + '">' + esc(seg) + '</button>';
    });
    box.innerHTML = html;
    box.scrollLeft = box.scrollWidth;
    const up = document.getElementById('ppk-up');
    if (up) up.disabled = !ppk.parentPath || ppk.parentPath === ppk.dirPath;
  }

  function ppkRenderRoots() {
    const box = document.getElementById('ppk-roots');
    if (!box) return;
    box.innerHTML = (ppk.roots || []).map(r => {
      const rp = plain(r.path);
      const on = ppk.dirPath === rp || ppk.dirPath.indexOf(rp + '/') === 0;
      return '<button type="button" class="ppk-root-chip' + (on ? ' on' : '') + '" data-ppk-root="' + esc(rp) + '">🏠 ' + esc(r.name) + '</button>';
    }).join('');
  }

  function ppkRenderBindCur() {
    const b = document.getElementById('ppk-bind-cur');
    if (!b) return;
    const bound = ppk.folders.some(f => plain(f.path) === ppk.dirPath);
    b.classList.toggle('bound', bound);
    b.textContent = bound
      ? '✓ 本文件夹歌单已绑定（点按取消绑定）'
      : '✓ 全选并绑定本文件夹歌单' + (ppk.includeSubdirs ? '（含子文件夹）' : '');
  }

  function ppkRenderDirList() {
    const box = document.getElementById('ppk-dirs');
    if (!box) return;
    const boundPaths = new Set(ppk.folders.map(f => plain(f.path)));
    let html = '<div class="ppk-sec-h"><b>子文件夹歌单</b><span>勾选左边方框 = 全选并绑定 · ' + ppk.dirs.length + ' 个</span></div>';
    if (!ppk.dirs.length) {
      html += '<div class="ppk-empty">本层没有子文件夹</div>';
    } else {
      html += ppk.dirs.map(d => {
        const dp = plain(d.path || '');
        const bound = boundPaths.has(dp);
        return '<div class="ppk-dir-row' + (bound ? ' bound' : '') + '" data-dir-path="' + esc(dp) + '">' +
          '<label class="ppk-dir-check-wrap" title="勾选全选并绑定此文件夹歌单">' +
            '<input type="checkbox" class="ppk-dir-check" data-ppk-bind-dir="' + esc(dp) + '"' + (bound ? ' checked' : '') + '>' +
            '<span>' + (bound ? '已绑' : '全选') + '</span></label>' +
          '<div class="ppk-dir-main" data-ppk-enter="' + esc(dp) + '" role="button" tabindex="0">' +
            '<b>📁 ' + esc(d.name) + '</b><small>' + (Number(d.audioCount || 0) + ' 首音频') + (bound ? ' · 已加入训练集' : '') + '</small></div>' +
          '<button type="button" class="small ppk-enter-btn" data-ppk-enter="' + esc(dp) + '">进入 ›</button>' +
          '</div>';
      }).join('');
    }
    box.innerHTML = html;
  }

  function ppkRenderFileList() {
    const box = document.getElementById('ppk-files');
    if (!box) return;
    let html = '<div class="ppk-sec-h"><b>本层音频文件</b><span>可单首勾选或取消 · ' + ppk.files.length + ' 首</span></div>';
    if (!ppk.files.length) html += '<div class="ppk-empty">本层没有音频文件（可在上方勾选子文件夹歌单）</div>';
    box.innerHTML = html + '<div class="ppk-file-list" id="ppk-file-rows"></div>';
    ppkSyncVisibleChecks(true);
  }

  function ppkSyncVisibleChecks(rebuild) {
    const wrap = document.getElementById('ppk-file-rows');
    if (!wrap) return;
    const sel = new Set();
    (ppk.preview.items || []).forEach(it => sel.add(plain(it.path || '')));
    const excl = new Set(ppk.excluded);
    const folderSongSet = new Set();
    // 判断某文件是否已在绑定文件夹内：避免仅凭 manual 判断选中状态
    if (rebuild) {
      wrap.innerHTML = ppk.files.map(f => {
        const fp = plain(f.path || '');
        const chk = !excl.has(fp) && (ppk.manual.indexOf(fp) >= 0 || sel.has(fp) ||
          ppk.folders.some(fl => fp.indexOf(plain(fl.path) + '/') === 0 && (fl.includeSubdirs || fp.lastIndexOf('/') === plain(fl.path).length)));
        return '<label class="ppk-file-row' + (chk ? ' on' : '') + '">' +
          '<input type="checkbox" class="ppk-file-check" data-ppk-file="' + esc(fp) + '"' + (chk ? ' checked' : '') + '>' +
          '<span class="ppk-file-name">' + esc(f.name || Utils.basename(fp)) + '</span></label>';
      }).join('');
    } else {
      wrap.querySelectorAll('.ppk-file-check').forEach(c => {
        const fp = plain(c.getAttribute('data-ppk-file') || '');
        const chk = !excl.has(fp) && (ppk.manual.indexOf(fp) >= 0 || sel.has(fp) ||
          ppk.folders.some(fl => fp.indexOf(plain(fl.path) + '/') === 0 && (fl.includeSubdirs || fp.lastIndexOf('/') === plain(fl.path).length)));
        c.checked = chk;
        const row = c.closest('.ppk-file-row');
        if (row) row.classList.toggle('on', chk);
      });
    }
  }

  function ppkRenderSelected() {
    const sum = document.getElementById('ppk-sel-summary');
    const list = document.getElementById('ppk-sel-list');
    const p = ppk.preview || {};
    if (sum) sum.textContent = '合计 ' + (p.total || 0) + ' 首：来自文件夹歌单 ' + (p.folderSongs || 0) +
      ' 首 + 手动补充 ' + (p.manualCount || 0) + ' 首；手动排除 ' + (p.excludedCount || 0) + ' 首（重训时自动跳过）。';
    if (!list) return;
    const items = p.items || [];
    if (!items.length) {
      list.innerHTML = '<div class="ppk-empty">还没有选中曲目：回到「文件夹 / 曲目浏览」，勾选文件夹歌单或音频即可。</div>';
      return;
    }
    list.innerHTML = items.map(it => {
      const fp = plain(it.path || '');
      return '<div class="ppk-sel-row"><div class="ppk-sel-main"><b>' + esc(it.name || Utils.basename(fp)) + '</b>' +
        '<small>' + (it.fromFolder ? ('来自歌单：' + esc(it.fromFolder)) : '手动勾选') + '</small></div>' +
        '<button type="button" class="small" data-ppk-rm="' + esc(fp) + '">移除</button></div>';
    }).join('');
  }

  async function ppkLoadDir(path) {
    const seq = ++ppk.seq;
    try {
      const r = await Api.prefPickFolders(path || '', ppk.includeSubdirs);
      if (seq !== ppk.seq || !r || !r.ok) return;
      ppk.dirPath = plain(r.path || '');
      ppk.parentPath = plain(r.parent || '');
      ppk.dirs = r.dirs || [];
      ppk.files = r.files || [];
      ppk.roots = r.roots || [];
      ppkRenderCrumb();
      ppkRenderRoots();
      ppkRenderBindCur();
      ppkRenderDirList();
      ppkRenderFileList();
    } catch (e) {
      if (seq === ppk.seq) Utils.toast('读取目录失败：' + (e.message || e), 'err');
    }
  }

  async function ppkRefreshPreview() {
    const seq = ++ppk.previewSeq;
    try {
      const r = await Api.prefPickPreview(ppk.folders.map(f => ({path: f.path, includeSubdirs: !!f.includeSubdirs})),
        ppk.manual, ppk.excluded, null);
      if (seq !== ppk.previewSeq || !r || !r.ok) return;
      ppk.preview = r;
      (r.items || []).forEach(it => {
        const p = plain(it.path || '');
        if (p) ppk.tracksMap.set(p, it.title || it.name || Utils.basename(p));
      });
      const tot = Number(r.total || 0);
      const done = document.getElementById('ppk-done');
      if (done) done.textContent = '完成选曲 (' + tot + ')';
      const tabN = document.getElementById('ppk-sel-tab-n');
      if (tabN) tabN.textContent = String(tot);
      ppkSyncVisibleChecks(false);
      if (ppk.tab === 'selected') ppkRenderSelected();
      return r;
    } catch (_) { return null; }
  }

  /* ---------- 训练 / 参与打分开关 / 改名 / 删除 ---------- */
  async function startModelTrain(id) {
    try {
      const r = await Api.prefModelTrain(Number(id));
      if (isDepMissing(r)) { openDepsMissing(r); return false; }
      if (!r || !r.ok) throw new Error((r && r.error) || '训练启动失败');
      stopTrainingPoll();
      startModelPoll();
      return true;
    } catch (e) {
      if (isDepMissing(e)) { openDepsMissing(e); return false; }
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
            Utils.toast(t.message || '训练完成，已自动参与打分');
          } else if (t.phase === 'error' && t.error) {
            Utils.toast((t.errorCode === 'REF_INCONSISTENT' ? '' : '训练失败: ') + t.error, 'err');
          }
        }
      } catch (e) {
        modelPollTimer = setTimeout(tick, 900);
      }
    };
    tick();
  }

  async function publishModel(id, forceWant) {
    const m = findModelById(id);
    if (m && m.kind !== 'sub') {
      Utils.toast('品味模型不再支持暂停打分；如需清空旧模型从头训练，请点「删除并重新训练」', 'warn');
      return;
    }
    const want = typeof forceWant === 'boolean' ? forceWant : !(m && m.status === 'published');
    if (want && m && !m.hasWeights) {
      Utils.toast('「' + modelDisplayName(m) + '」尚未训练：先开始训练，完成后自动参与打分');
      await startModelTrain(id);
      return;
    }
    try {
      const r = await Api.prefModelPublish(id, want);
      if (!r || !r.ok) throw new Error((r && r.error) || '操作失败');
      Utils.toast(want ? '已开启打分：「' + modelDisplayName(m) + '」参与投票' : '已暂停打分：「' + modelDisplayName(m) + '」不再参与投票');
      await refreshModels();
      try { if (bprefActive) bprefLoad(); } catch (_) {}
    } catch (e) {
      Utils.toast('操作失败: ' + (e.message || e), 'err');
    }
  }

  function ensureRenameDom() {
    let ov = document.getElementById('pref-rename-overlay');
    if (ov) return ov;
    ov = document.createElement('div');
    ov.id = 'pref-rename-overlay';
    ov.className = 'pref-overlay pref-rename-overlay hidden';
    ov.setAttribute('role', 'dialog');
    ov.setAttribute('aria-modal', 'true');
    ov.innerHTML = '<div class="pref-sheet pref-rename-sheet">' +
      '<div class="pref-sheet-head"><b>模型改名</b><button type="button" class="small" id="pref-rename-x">✕</button></div>' +
      '<div class="pref-model-body"><div class="pref-model-name-row">' +
      '<input type="text" id="pref-rename-input" maxlength="24" placeholder="输入新的模型名称"></div>' +
      '<div class="pref-model-merge-sum">按命名可在上方搜索筛选模型，方便找回后重复训练。</div></div>' +
      '<div class="pref-sheet-actions"><button type="button" class="small" id="pref-rename-cancel">取消</button>' +
      '<button type="button" class="small primary" id="pref-rename-ok">保存名称</button></div></div>';
    document.body.appendChild(ov);
    return ov;
  }

  function openRenameDialog(id) {
    const m = findModelById(id);
    if (!m) return;
    const ov = ensureRenameDom();
    const input = document.getElementById('pref-rename-input');
    input.value = modelDisplayName(m);
    ov.classList.remove('hidden');
    const close = () => ov.classList.add('hidden');
    document.getElementById('pref-rename-x').onclick = close;
    document.getElementById('pref-rename-cancel').onclick = close;
    const ok = async () => {
      const nm = String(input.value || '').trim();
      if (!nm) { Utils.toast('名称不能为空', 'warn'); return; }
      try {
        const r = await Api.prefModelRename(id, nm);
        if (!r || !r.ok) throw new Error((r && r.error) || '改名失败');
        close();
        Utils.toast('已改名为「' + nm + '」');
        await refreshModels();
        try { if (bprefActive) bprefLoad(); } catch (_) {}
      } catch (e) {
        Utils.toast('改名失败: ' + (e.message || e), 'err');
      }
    };
    document.getElementById('pref-rename-ok').onclick = ok;
    input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); ok(); } };
    setTimeout(() => { try { input.focus(); input.select(); } catch (_) {} }, 30);
  }

  async function deleteModel(id, retrain) {
    const m = findModelById(id);
    if (!m) return;
    const isMain = m.kind !== 'sub';
    try {
      const r = await Api.prefModelDelete(id, !!(isMain && retrain));
      if (!r || !r.ok) throw new Error((r && r.error) || '删除失败');
      if (isMain) {
        Utils.toast('已清空旧品味模型，正在从全部打星记录从零重新训练');
        try { stopTrainingPoll(); } catch (_) {}
        startModelPoll();
      } else {
        Utils.toast('已删除风格模型「' + modelDisplayName(m) + '」');
        await refreshModels();
        try { if (bprefActive) bprefLoad(); } catch (_) {}
      }
    } catch (e) {
      if (isDepMissing(e)) { openDepsMissing(e); return; }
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
      const sb = e.target.closest ? e.target.closest('[data-strict-act]') : null;
      if (sb && !sb.disabled) {
        e.preventDefault();
        e.stopPropagation();
        applyModelStrictness(Number(sb.dataset.id || 0), sb.dataset.strictAct);
        return;
      }
      const b = e.target.closest ? e.target.closest('[data-model-act]') : null;
      if (!b || b.disabled) return;
      e.preventDefault();
      e.stopPropagation();
      const id = Number(b.dataset.id || 0);
      const act = b.dataset.modelAct;
      if (act === 'train' || act === 'pendtrain') startModelTrain(id);
      else if (act === 'clusters') openClusterManager(id);
      else if (act === 'publish') publishModel(id);
      else if (act === 'rename') openRenameDialog(id);
      else if (act === 'del') {
        const now = Date.now();
        if (pendingDelConfirm.id === id && pendingDelConfirm.until > now) {
          pendingDelConfirm = {id: 0, until: 0};
          const mDel = findModelById(id);
          deleteModel(id, !!(mDel && mDel.kind !== 'sub'));
          return;
        }
        pendingDelConfirm = {id: id, until: now + 3000};
        renderModels();
        setTimeout(() => {
          if (pendingDelConfirm.id === id && pendingDelConfirm.until <= Date.now()) {
            pendingDelConfirm = {id: 0, until: 0};
            try { renderModels(); } catch (_) {}
          }
        }, 3050);
      } else if (act === 'sync') {
        (async () => {
          try {
            const r = await Api.prefModelSync(id);
            if (!r || !r.ok) throw new Error((r && r.error) || '同步失败');
            await refreshModels();
            if (Number(r.added || 0) > 0 || Number(r.removed || 0) > 0) {
              Utils.toast('歌单有变化（新增 ' + (r.added || 0) + ' 首），开始同步训练…');
              startModelTrain(id);
            } else {
              Utils.toast('文件夹暂无新增曲目（当前共 ' + (r.total || 0) + ' 首），如需更新模型请点「重新训练」');
            }
          } catch (err) {
            Utils.toast('同步失败: ' + (err.message || err), 'err');
          }
        })();
      } else if (act === 'tracks') {
        openModelEditor('edit', findModelById(id));
      } else if (act === 'dropoutliers') {
        (async () => {
          const m = findModelById(id);
          const paths = ((m && m.consistency && m.consistency.outliers) || [])
            .map(x => x && x.path).filter(Boolean);
          if (!paths.length) { Utils.toast('没有可剔除的离群曲目'); return; }
          try {
            const r = await Api.prefModelDropOutliers(id, paths);
            if (!r || !r.ok) throw new Error((r && r.error) || '剔除失败');
            await refreshModels();
            Utils.toast('已剔除 ' + (Number(r.removed) || paths.length) + ' 首离群曲目，正在重新训练…');
            await startModelTrain(id);
          } catch (err) {
            Utils.toast('剔除失败: ' + (err.message || err), 'err');
          }
        })();
      } else if (act === 'stylepick') {
        openStyleRank(id);
      }
    });

    const ov = document.getElementById('pref-model-overlay');
    if (ov) {
      const close = document.getElementById('pref-model-close');
      if (close) close.addEventListener('click', closeModelEditor);
      const cancel = document.getElementById('pref-model-cancel');
      if (cancel) cancel.addEventListener('click', closeModelEditor);
      const confirmBtn = document.getElementById('pref-model-confirm');
      if (confirmBtn) confirmBtn.addEventListener('click', saveModelEditor);
      const browse = document.getElementById('pref-model-browse-pick');
      if (browse) browse.addEventListener('click', openFolderPicker);
      const syncNow = document.getElementById('pref-model-sync-now');
      if (syncNow) syncNow.addEventListener('click', syncEditorFoldersNow);
      const fbox = document.getElementById('pref-model-folders');
      if (fbox) fbox.addEventListener('click', e => {
        const b = e.target.closest ? e.target.closest('[data-unbind-folder]') : null;
        if (!b) return;
        const p = plain(b.getAttribute('data-unbind-folder') || '');
        modelEdit.folders = modelEdit.folders.filter(f => plain(f.path) !== p);
        renderEditorLists();
        refreshEditorPreview();
      });
      const mbox = document.getElementById('pref-model-picked');
      if (mbox) mbox.addEventListener('click', e => {
        const b = e.target.closest ? e.target.closest('[data-manual-del]') : null;
        if (!b) return;
        const p = plain(b.getAttribute('data-manual-del') || '');
        modelEdit.manual = modelEdit.manual.filter(x => x !== p);
        renderEditorLists();
        refreshEditorPreview();
      });
    }

    // 系统返回 / 键盘 Escape 依次关闭最上层浮层（均注册为 NavHub 组件层，按 z-index 排序压过曲库/播放浮窗）
    ensurePickerDom();
    ensureRenameDom();
    ensureVotePop();
    if (typeof NavHub !== 'undefined' && NavHub && typeof NavHub.register === 'function') {
      try {
        NavHub.register({
          name: 'pref-pick-screen', el: document.getElementById('pref-pick-screen'),
          title: '歌单选曲', priority: 900,
          canBack: () => true, back: () => closeFolderPicker(false),
          exit: () => closeFolderPicker(false), exitLabel: '关闭选曲页', label: '返回模型设置'
        });
        NavHub.register({
          name: 'pref-rename-overlay', el: document.getElementById('pref-rename-overlay'),
          title: '模型改名', priority: 910,
          canBack: () => true,
          back: () => document.getElementById('pref-rename-overlay').classList.add('hidden'),
          exit: () => document.getElementById('pref-rename-overlay').classList.add('hidden'),
          exitLabel: '取消改名'
        });
        NavHub.register({
          name: 'pref-vote-pop', el: document.getElementById('pref-vote-pop'),
          title: '投票明细', priority: 920,
          canBack: () => true, back: () => closeVotePop(),
          exit: () => closeVotePop(), exitLabel: '关闭投票明细'
        });
        if (ov) {
          NavHub.register({
            name: 'pref-model-overlay', el: ov,
            title: '模型设置', priority: 880,
            canBack: () => true, back: () => closeModelEditor(),
            exit: () => closeModelEditor(), exitLabel: '关闭模型设置', label: '关闭模型设置'
          });
        }
      } catch (_) {}
    }
    document.addEventListener('keydown', e => {
      if (e.key !== 'Escape') return;
      if (pickerIsOpen()) { closeFolderPicker(false); return; }
      const rn = document.getElementById('pref-rename-overlay');
      if (rn && !rn.classList.contains('hidden')) { rn.classList.add('hidden'); return; }
      const vp = document.getElementById('pref-vote-pop');
      if (vp && !vp.classList.contains('hidden')) { closeVotePop(); return; }
      if (ov && !ov.classList.contains('hidden')) closeModelEditor();
    });
    ensurePickerDom();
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
    // 分析结果行一律渲染封面缩略图（96px 适配高分屏）：优先内嵌封面，没有内嵌封面再回退目录封面图，
    // 两者都没有时 onCoverError 隐藏 <img> 露出底下的桶占位符，不再因 hasCover 缓存字段缺失直接显示色块。
    const fbChar = isPending ? '…' : (bucket === 'liked' ? '♪' : (bucket === 'disliked' ? '×' : '·'));
    let dirRef = '';
    try {
      if (p.indexOf('local:') === 0) {
        const pd = p.slice(6).replace(/\/[^/]*$/, '') || '/';
        dirRef = 'local:' + pd;
      } else if (p.indexOf('dav:') === 0) {
        dirRef = p.replace(/\/[^/]*$/, '');
      }
    } catch (_) {}
    const folderCover = dirRef ? Api.folderCoverUrl(dirRef) : '';
    const icon = '<span class="lib-row-ico thumb"><span class="lib-ico-fb">' + fbChar + '</span>' +
      '<img class="lib-thumb" data-thumb="' + esc(Api.thumbUrl(p, 96)) + '"' +
      (folderCover ? ' data-fbcover="' + esc(folderCover) + '"' : '') +
      ' alt="" loading="lazy" onerror="ThumbMgr.onCoverError(this)"></span>';
    const tagsHtml = ((styleOnlyTagOf(t, isPending)) + (tags.length
      ? '<span class="pref-result-tags">' + tags.map(x => '<span class="pref-tag" data-row-tag="' + esc(x) + '" title="点击按「' + esc(x) + '」筛选">' + esc(x) + '</span>').join('') + '</span>'
      : ''));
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
      const pills = [];
      if (lv > 0) pills.push('<span class="pv-num pv-l"><i>👍</i><b>' + lv + '</b></span>');
      if (dv > 0) pills.push('<span class="pv-num pv-d"><i>👎</i><b>' + dv + '</b></span>');
      if (!pills.length) pills.push('<span class="pv-num pv-none"><i>—</i></span>');
      voteHtml = '<span class="pref-vote-chip pv-' + (bucket || 'uncertain') + '" data-vote-path="' + esc(p) +
        '" title="点击查看每个模型的投票明细" role="button" aria-label="查看模型投票明细">' +
        pills.join('') + '</span>';
      const vrExtra = {title: title, artist: artist, detail: vd,
                       likedVotes: lv, dislikedVotes: dv,
                       modelCount: vd.length,
                       styleOnly: !!t.styleOnly};
      voteRowMap.set(p, vrExtra);
      voteRowMap.set(plain(p), vrExtra);
    }
    const sideHtml = (voteHtml || rateHtml)
      ? '<span class="pref-row-side">' + voteHtml + rateHtml + '</span>'
      : '';
    const metaAll = metaParts.concat(['<span class="pref-meta-score">' + esc(side.join(' · ')) + '</span>']);
    return '<div class="lib-row pref-result-row pv-bucket-' + (bucket || 'uncertain') + (bucket === 'disliked' ? ' pref-result-dislike' : '') +
      (isPending ? ' pref-row-pending' : '') +
      '" data-bucket="' + (bucket || 'uncertain') + '" data-path="' + esc(p) + '" data-pref-result-path="' + esc(p) + '" title="' + esc(plain(p) + (tags.length ? ' · ' + tags.join(' / ') : '')) + '">' +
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

  /* ---------- 投票明细浮窗（纯大拇指图标 + 模型归属，点开即看是谁投的） ---------- */
  function modelName(v) {
    return (v && v.name) ? v.name : ((v && v.kind === 'sub') ? '风格模型' : '品味模型');
  }

  function voteNames(list, iconCls) {
    const arr = (list || []).slice().sort((a, b) => {
      const am = (a.kind || 'main') === 'sub' ? 1 : 0, bm = (b.kind || 'main') === 'sub' ? 1 : 0;
      if (am !== bm) return am - bm;
      return (Number(b.likeScore || 0)) - (Number(a.likeScore || 0));
    });
    return arr.map(v => {
      const icon = v.vote === 'liked' ? '👍' : (v.vote === 'disliked' ? '👎' : '—');
      const nm = modelName(v);
      const isSub = (v.kind || 'main') === 'sub';
      const likeP = Math.round(Number(v.likeScore) || 0);
      const disP = Math.round(Number(v.dislikeScore) || 0);
      const sm = Math.round(Number(v.styleMatch != null ? v.styleMatch : v.likeScore) || 0);
      let scHtml, tip, explainCls = '';
      if (isSub) {
        // 风格模型：展示真实风格匹配百分比，弃权也说明具体差多少，绝不写「未达阈值」；永不出现排斥字样
        const subTag = v.vote === 'liked' ? (v.dualEngine ? ' · 双引擎认可' : '') : (v.engineMissing ? '（待细听感分析）' : '（未投）');
        scHtml = icon + ' <small>契合 ' + sm + '%' + subTag + '</small>';
        const ref0 = Array.isArray(v.refTop) && v.refTop[0] ? v.refTop[0] : null;
        tip = nm + '（风格模型）· 风格契合 ' + sm + '%' +
          (ref0 ? (' · 最接近参考曲《' + (ref0.title || '') + '》，相似度 ' + Math.round(Number(ref0.sim || 0)) + '%') : '');
        if (v.dualEngine && v.engines) {
          const engTxt = (e) => e
            ? ((e.vote === 'liked' ? '认可' : '没把握') + ' ' + Math.round(Number(e.styleMatch) || 0) + '%')
            : '还没分析';
          tip += ' · 两种听感引擎交叉核对：主听感 ' + engTxt(v.engines.musicnn) +
            ' / 细节听感 ' + engTxt(v.engines.yamnet) + '（两边都认可才投 👍）';
        }
      } else if (v.explain) {
        // 品味模型（多风格簇）：只展示意境化的风格簇与一句人话解释，不暴露阈值/百分比等技术细节
        scHtml = icon + ' <small>' + esc(v.explain) + '</small>';
        tip = nm + '（品味模型）· ' + v.explain;
        explainCls = ' em-explain';
      } else {
        // 旧版/兼容：展示推荐与排斥倾向
        scHtml = '<small>' + icon + '</small>';
        tip = nm + '（品味模型）· 当前结论 ' + icon;
      }
      const tagHtml = isSub
        ? (!/风格模型|口味/.test(nm) ? '<i class="k-sub">风格模型</i>' : '')
        : (nm !== '品味模型' ? '<i class="k-main">品味模型</i>' : '');
      return '<span class="pref-vote-model" title="' + esc(tip) + '">' +
        '<b>' + esc(nm) + '</b>' + tagHtml +
        '<em class="' + (iconCls || '') + explainCls + '">' + scHtml + '</em></span>';
    }).join('') || '<span class="pref-vote-none">无模型在这一组</span>';
  }

  function ensureVotePop() {
    if (document.getElementById('pref-vote-pop')) return;
    const pop = document.createElement('div');
    pop.id = 'pref-vote-pop';
    pop.className = 'pref-vote-pop hidden';
    pop.innerHTML =
      '<div class="pref-vote-pop-head"><b>模型投票明细</b>' +
      '<button type="button" class="pref-vote-pop-x" aria-label="关闭">×</button></div>' +
      '<div class="pref-vote-pop-title"></div>' +
      '<div class="pref-vote-pop-sec">' +
      '<div class="pref-vote-pop-cap like"><b>👍</b><span class="pref-vote-pop-n"></span><span class="pref-vote-cap-sub">票</span></div>' +
      '<div class="pref-vote-pop-names"></div></div>' +
      '<div class="pref-vote-pop-sec">' +
      '<div class="pref-vote-pop-cap dislike"><b>👎</b><span class="pref-vote-pop-n"></span><span class="pref-vote-cap-sub">票</span></div>' +
      '<div class="pref-vote-pop-names"></div></div>' +
      '<div class="pref-vote-pop-sec">' +
      '<div class="pref-vote-pop-cap abstain"><b>—</b><span class="pref-vote-pop-n"></span><span class="pref-vote-cap-sub">票</span></div>' +
      '<div class="pref-vote-pop-names"></div></div>' +
      '<div class="pref-vote-pop-legend">👍 推荐票（整体/风格） · 👎 排斥票（仅品味模型） · — 还没拿准（品味模型会说明最接近哪种风格）</div>';
    document.body.appendChild(pop);
  }

  function closeVotePop() {
    const pop = document.getElementById('pref-vote-pop');
    if (pop) pop.classList.add('hidden');
  }

  function openVotePop(chip, ev) {
    ensureVotePop();
    const pop = document.getElementById('pref-vote-pop');
    const p = chip.getAttribute('data-vote-path') ||
      chip.getAttribute('data-pref-badge-path') ||
      chip.getAttribute('data-vote-badge-path') || '';
    const row = voteRowMap.get(p) || voteRowMap.get(plain(p)) || {title: Utils.basename(plain(p)), detail: null, likedVotes: 0, dislikedVotes: 0, modelCount: 0};
    const detail = Array.isArray(row.detail) && row.detail.length ? row.detail : null;
    const liked = detail ? detail.filter(v => v.vote === 'liked') : [];
    const disliked = detail ? detail.filter(v => v.vote === 'disliked') : [];
    const abstain = detail ? detail.filter(v => v.vote !== 'liked' && v.vote !== 'disliked') : [];
    pop.querySelector('.pref-vote-pop-title').textContent =
      (row.title || '这首曲目') + (row.artist ? ' · ' + row.artist : '');
    const secs = pop.querySelectorAll('.pref-vote-pop-sec');
    const set = (i, count, names) => {
      secs[i].querySelector('.pref-vote-pop-n').textContent = String(count);
      secs[i].querySelector('.pref-vote-pop-names').innerHTML = names;
      secs[i].style.display = count > 0 ? '' : 'none';
    };
    set(0, detail ? liked.length : Number(row.likedVotes || 0),
        detail ? voteNames(liked, 'vc-like') : '<span class="pref-vote-none">—</span>');
    set(1, detail ? disliked.length : Number(row.dislikedVotes || 0),
        detail ? voteNames(disliked, 'vc-dislike') : '<span class="pref-vote-none">—</span>');
    set(2, detail ? abstain.length : 0,
        detail ? voteNames(abstain, 'vc-abstain') : '<span class="pref-vote-none">—</span>');

    pop.classList.remove('hidden');
    const satTop = Math.max(0, parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--sat')) || 0);
    const pad = 10, padTop = 10 + satTop;
    const r = chip.getBoundingClientRect();
    pop.style.left = '0px';
    pop.style.top = '0px';
    pop.style.visibility = 'hidden';
    const w = pop.offsetWidth || 300;
    let h = pop.offsetHeight || 220;
    let x = r.left, y = r.bottom + 8;
    if (ev && ev.clientX && (ev.type === 'click' || ev.clientY)) {
      x = ev.clientX - 20;
      y = ev.clientY + 12;
    }
    if (x + w > window.innerWidth - pad) x = window.innerWidth - pad - w;
    if (x < pad) x = pad;
    // 底部可用边界避开系统手势区 --sab、底坞与底部播放条（浮窗层级低于底坞，超出部分会被遮挡）
    const sabBot = Math.max(0, parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--sab')) || 0);
    let botLim = window.innerHeight - sabBot - pad;
    ['phone-module-dock', 'player-bar'].forEach(id => {
      const el = document.getElementById(id);
      if (el && !el.classList.contains('hidden') && getComputedStyle(el).display !== 'none') {
        const er = el.getBoundingClientRect();
        if (er.height > 0 && er.top > satTop + 60) botLim = Math.min(botLim, er.top - pad);
      }
    });
    if (botLim < padTop + 60) botLim = window.innerHeight - sabBot - pad;
    pop.style.boxSizing = 'border-box';
    pop.style.maxHeight = Math.max(150, botLim - padTop - 2) + 'px';
    pop.style.overflowY = 'auto';
    h = pop.offsetHeight || h;
    if (y + h <= botLim) {
      // 下方空间充足时保持芯片下方/触点下方，不遮挡所点芯片
    } else if (r.top - h - 8 >= padTop) {
      y = r.top - h - 8;
    } else {
      y = Math.min(Math.max(padTop, y), Math.max(padTop, botLim - h));
    }
    if (y < padTop) y = padTop;
    if (y + h > botLim && botLim - h >= padTop) y = Math.max(padTop, botLim - h);
    pop.style.left = Math.round(x) + 'px';
    pop.style.top = Math.round(y) + 'px';
    pop.style.visibility = '';
  }

  function bindVotePop() {
    // 捕获阶段拦截投票芯片与第一列分析徽标，防止点票数时误触发行播放/切目录
    document.addEventListener('click', e => {
      const t = e.target;
      if (!t || !t.closest) return;
      const chip = t.closest('.pref-vote-chip');
      if (chip) {
        e.preventDefault();
        e.stopPropagation();
        openVotePop(chip, e);
        return;
      }
      const badge = t.closest('.pref-row-badge[data-vote-badge="1"]');
      if (badge) {
        e.preventDefault();
        e.stopPropagation();
        openVotePop(badge, e);
      }
    }, true);

    document.addEventListener('click', e => {
      const t = e.target;
      if (!t) return;
      const popClose = t.closest ? t.closest('#pref-vote-pop .pref-vote-pop-x') : null;
      if (popClose) { closeVotePop(); return; }
      const rate = t.closest ? t.closest('.pref-row-rate button') : null;
      if (rate) {
        e.preventDefault(); e.stopPropagation();
        const p = rate.getAttribute('data-rate-path') || '';
        if (!p) return;
        if (rate.classList.contains('pref-row-like')) {
          openRateSheet(p);
        } else {
          applySingle(p, 'dislike', 0, '已标记不喜欢', true).then(ok => {
            if (!ok) return;
            try { if (bprefActive && bprefLast) renderBrowsePref(bprefLast); } catch (_) {}
            try { bprefLoad(); } catch (_) {}
            refreshModels().catch(() => {});
          });
        }
        return;
      }
      const pop = document.getElementById('pref-vote-pop');
      if (pop && !pop.classList.contains('hidden')) {
        if (t.closest && !t.closest('#pref-vote-pop')) closeVotePop();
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
    const pvKeep = document.getElementById('browse-pref-view');
    const keepScrollTop = pvKeep ? pvKeep.scrollTop : 0;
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
    const emptyLiked = filterTag ? ('「' + filterTag + '」下暂无 👍 结果') : (running ? '正在分析中…' : (cached ? '暂无 👍 分组结果' : '尚未分析，分析后显示 👍 结果'))
    const emptyDisliked = filterTag ? ('「' + filterTag + '」下暂无 👎 结果') : (running ? '正在分析中…' : (cached ? '暂无 👎 分组结果' : '尚未分析，分析后显示 👎 结果'))
    const emptyUncertain = filterTag ? ('「' + filterTag + '」下没有不确定的曲目') : (running ? '正在分析中…' : (total ? '没有不确定的曲目（未分析的曲目会归到这里）' : '这个文件夹没有音频'));
    renderResultList(document.getElementById('bpv-liked-list'), liked, 'liked', emptyLiked);
    renderResultList(document.getElementById('bpv-disliked-list'), disliked, 'disliked', emptyDisliked);
    renderResultList(document.getElementById('bpv-uncertain-list'), uncertain, 'uncertain', emptyUncertain);
    if (pvKeep) pvKeep.scrollTop = keepScrollTop;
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
      if (isDepMissing(r)) {
        bprefSetStatus('缺少外置依赖包，已跳转「依赖中心」补全', 'err');
        openDepsMissing(r);
        return;
      }
      if (!r || !r.ok) throw new Error((r && r.error) || '无法开始分析');
      bprefJob = r.job;
      bprefJobDir = bprefDir;
      bprefJobInclude = bprefInclude;
      bprefPoll(seq);
    } catch (e) {
      if (isDepMissing(e)) {
        if (seq === bprefSeq) bprefSetStatus('缺少外置依赖包，已跳转「依赖中心」补全', 'err');
        openDepsMissing(e);
        return;
      }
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
      if (isDepMissing(r)) { openDepsMissing(r); return; }
      if (!r || !r.ok) throw new Error((r && r.error) || '继续失败');
      const seq = ++bprefSeq;
      bprefStopPoll();
      if (r.job) { bprefJob = r.job; bprefJobDir = bprefDir; }
      bprefSetStatus('已从上次停止的位置继续分析…');
      if (bprefJob) bprefPoll(seq); else bprefLoad();
    } catch (e) {
      if (isDepMissing(e)) { openDepsMissing(e); return; }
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
    if (pv) {
      // 触屏上下滑浏览列表时若松手派发 click，抑制其触发播放/seek（鼠标点击完全不受影响）
      let pvTouchStart = null, pvSwipeSuppressUntil = 0;
      pv.addEventListener('touchstart', e => {
        const t = e.touches && e.touches[0];
        pvTouchStart = t ? {x: t.clientX, y: t.clientY} : null;
      }, {passive: true, capture: true});
      pv.addEventListener('touchmove', e => {
        if (!pvTouchStart) return;
        const t = e.touches && e.touches[0];
        if (!t) return;
        if (Math.hypot(t.clientX - pvTouchStart.x, t.clientY - pvTouchStart.y) > 10) {
          pvSwipeSuppressUntil = Date.now() + 450;
        }
      }, {passive: true, capture: true});
      pv.addEventListener('touchend', () => { pvTouchStart = null; }, {passive: true, capture: true});
      // 列表滚动时关闭投票明细小浮窗，避免浮窗悬空指着别的曲目
      pv.addEventListener('scroll', () => {
        const vp = document.getElementById('pref-vote-pop');
        if (vp && !vp.classList.contains('hidden')) closeVotePop();
      }, {passive: true});
      pv.addEventListener('click', e => {
      if (Date.now() < pvSwipeSuppressUntil) { e.preventDefault(); e.stopPropagation(); return; }
      // 行内风格标签筛选：原先被下面守卫里的 [data-row-tag] 提前 return 拦截成死代码，必须先处理
      const tagBtn = e.target.closest('[data-row-tag]');
      if (tagBtn && pv.contains(tagBtn)) {
        e.preventDefault(); e.stopPropagation();
        bprefTag = (bprefTag === tagBtn.dataset.rowTag) ? '' : tagBtn.dataset.rowTag;
        if (bprefLast) renderBrowsePref(bprefLast);
        return;
      }
      // 行内操作按钮（★/×）与投票芯片各自响应点击，绝不触发歌曲播放或 seek
      if (e.target.closest('.pref-vote-chip') || e.target.closest('.pref-row-rate') || e.target.closest('button')) {
        return;
      }
      const row = e.target.closest('[data-pref-result-path]');
      if (!row) return;
      const path = row.dataset.prefResultPath || row.dataset.path || '';
      if (!path) return;
      const curPath = (typeof Player !== 'undefined') ? Player.current : '';
      const same = (typeof Player !== 'undefined' && Player.samePath)
        ? Player.samePath(path, curPath) : (!!curPath && path === curPath);
      const ctxPaths = Array.prototype.map.call(pv.querySelectorAll('[data-pref-result-path]'),
        r => r.dataset.prefResultPath || r.dataset.path || '').filter(Boolean);
      // 点击封面图标：正在播放则从头重播，其它曲目从 0 起播（与曲库一致）
      if (e.target.closest('.lib-row-ico')) {
        if (same) { try { if (Player.replay) Player.replay(); } catch (_) {} }
        else { try { if (typeof PlayMgr !== 'undefined' && PlayMgr.play) PlayMgr.play(path, 0, {quiet: true, contextPaths: ctxPaths}); } catch (_) {} }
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
      try { if (typeof PlayMgr !== 'undefined' && PlayMgr.play) PlayMgr.play(path, ratio, {quiet: true, contextPaths: ctxPaths}); } catch (_) {}
      });
    }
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
      if (isDepMissing(r)) { openDepsMissing(r); return; }
      if (!r || !r.ok) throw new Error((r && r.error) || '继续失败');
      Utils.toast(r.message || '已从上次停止的位置继续分析');
      loadTaskCenter();
    } catch (e) {
      if (isDepMissing(e)) { openDepsMissing(e); return; }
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
    // 页面刷新后若后端仍有模型正在训练，恢复进度轮询
    Api.prefModels().then(r => {
      if (r && r.ok && r.training && r.training.running) startModelPoll();
    }).catch(() => {});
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

  function styleOnlyTagOf(t, isPending) {
    if (isPending || !t || !t.styleOnly || t.bucket === 'disliked') return '';
    const names = Array.isArray(t.styleRecommenders)
      ? t.styleRecommenders.map(r => r.name).filter(Boolean)
      : (t.bestSub && t.bestSub.name ? [t.bestSub.name] : []);
    const tip = names.length ? ('风格推荐 · 来自风格模型：' + names.join('、') + '（品味模型未强推，风格模型认为契合）')
                             : '风格推荐 · 由风格模型推荐';
    return '<span class="pref-style-tag" title="' + esc(tip) + '">风格推荐</span>';
  }

  /* ---------- 「用风格模型挑歌」专属歌单视图 ---------- */
  const stylePick = {
    modelId: 0, modelName: '', dir: '', items: [], strictness: 'standard',
    onlyRec: false, includeSubdirs: true, limit: 200, loading: false, seq: 0,
    summary: '', error: ''
  };

  function closeStyleRank() {
    stylePick.seq++;
    const ov = document.getElementById('pref-style-overlay');
    if (ov) ov.classList.add('hidden');
  }

  function renderStyleToolbar() {
    const bar = document.getElementById('pref-style-strict-btns');
    if (bar) {
      bar.innerHTML = [['loose', '宽松'], ['standard', '标准'], ['strict', '严格']].map(([k, lab]) =>
        '<button type="button" class="pref-strict-btn' + (stylePick.strictness === k ? ' on' : '') + '" data-style-strict="' + k + '">' + lab + '</button>').join('');
    }
    const title = document.getElementById('pref-style-title');
    if (title) title.textContent = '用「' + (stylePick.modelName || '风格模型') + '」风格挑歌';
  }

  function renderStyleList() {
    const sum = document.getElementById('pref-style-summary');
    const list = document.getElementById('pref-style-list');
    if (!list) return;
    if (stylePick.loading) {
      if (sum) sum.textContent = '正在按风格参考集给曲目排序（首次会补算少量未缓存曲目）…';
      return;
    }
    if (sum) sum.textContent = stylePick.error || stylePick.summary || '';
    if (stylePick.error) {
      list.innerHTML = '<div class="pref-models-empty">' + esc(stylePick.error) + '</div>';
      return;
    }
    if (!stylePick.items.length) {
      list.innerHTML = '<div class="pref-models-empty">暂无排序曲目。可先选好文件夹并点「开始挑歌」，或先在喜好分析里分析该目录以缓存全部特征。</div>';
      return;
    }
    list.innerHTML = stylePick.items.map((t, idx) => {
      const p = plain(t.path || '');
      const title = t.title || Utils.basename(p);
      const artist = t.artist || '';
      const match = Number(t.styleMatch != null ? t.styleMatch : (t.likeScore || 0)).toFixed(1);
      const isRec = t.bucket === 'liked';
      const refArr = Array.isArray(t.refTop) ? t.refTop : [];
      const baseNoExt = s => String(s || '').replace(/\.[a-z0-9]+$/i, '');
      // 优先展示最接近的「其它」参考曲（避免每一行都说“最像它自己”，对用户没有解释力）
      const selfBase = baseNoExt(title), selfFile = baseNoExt(Utils.basename(p));
      const otherRef = refArr.find(r => {
        const rb = baseNoExt(r && r.title), rf = baseNoExt(Utils.basename(r && r.title || ''));
        return rb !== selfBase && rb !== selfFile && rf !== selfBase && rf !== selfFile;
      });
      const ref0 = otherRef || refArr[0] || null;
      const sim = ref0 && ref0.sim != null ? Math.round(Number(ref0.sim)) : null;
      const dirRef = p.indexOf('local:') === 0
        ? ('local:' + (p.slice(6).replace(/\/[^/]*$/, '') || '/'))
        : '';
      const folderCover = dirRef ? Api.folderCoverUrl(dirRef) : '';
      return '<div class="lib-row pref-result-row pv-bucket-' + (isRec ? 'liked' : 'uncertain') + '" data-style-idx="' + idx + '" data-path="' + esc(p) + '">' +
        '<span class="lib-row-ico thumb"><span class="lib-ico-fb">♪</span>' +
        '<img class="lib-thumb" data-thumb="' + esc(Api.thumbUrl(p, 96)) + '"' +
        (folderCover ? ' data-fbcover="' + esc(folderCover) + '"' : '') + ' alt="" loading="lazy" onerror="ThumbMgr.onCoverError(this)"></span>' +
        '<span class="lib-row-main">' +
          '<span class="lib-row-title">' + (idx + 1) + '. ' + esc(title) + (isRec ? '<span class="pref-style-rec-tag">风格推荐</span>' : '') + '</span>' +
          (artist ? '<span class="lib-row-meta"><span class="lib-row-artist">' + esc(artist) + '</span></span>' : '') +
          '<div class="pref-style-ref-line">' + (ref0 ? ((otherRef ? '最接近参考曲《' : '参考曲：') + esc(ref0.title || '') + (otherRef ? '》' : '') + (sim != null ? (' · 相似 ' + sim + '%') : '')) : '按风格参考集排序') + '</div>' +
        '</span>' +
        '<span class="pref-row-side"><span class="pref-style-score">' + match + '%</span>' +
        '<span class="pref-row-rate"><button type="button" class="small pref-row-like" data-rate-path="' + esc(p) + '" title="给这首歌打星">★</button>' +
        '<button type="button" class="small pref-row-dislike" data-rate-path="' + esc(p) + '" title="标记不喜欢">×</button></span></span>' +
        '</div>';
    }).join('');
    // 使用全局 ThumbMgr 懒加载封面（自带目录封面兜底）
    try { ThumbMgr.attach(list, 96); } catch (_) {}
  }

  async function loadStyleRank() {
    if (!stylePick.modelId) return;
    const inp = document.getElementById('pref-style-dir');
    stylePick.dir = inp ? plain(inp.value || '') : stylePick.dir;
    if (!stylePick.dir) {
      stylePick.error = '请先填写或选择要挑歌的文件夹路径';
      stylePick.items = [];
      renderStyleList();
      return;
    }
    const seq = ++stylePick.seq;
    stylePick.loading = true;
    stylePick.error = '';
    renderStyleList();
    try {
      const r = await Api.prefStyleRank({
        modelId: stylePick.modelId, dir: stylePick.dir,
        limit: stylePick.limit, includeSubdirs: stylePick.includeSubdirs,
        onlyRecommended: stylePick.onlyRec
      });
      if (seq !== stylePick.seq) return;
      stylePick.loading = false;
      if (r && r.code === 'DEPENDENCY_MISSING') { openDepsMissing(r); return; }
      if (!r || !r.ok) throw new Error((r && r.error) || '挑歌失败');
      stylePick.items = Array.isArray(r.items) ? r.items : [];
      stylePick.strictness = r.strictness || stylePick.strictness;
      stylePick.summary = '目录共 ' + (r.total || 0) + ' 首 · 已参与排序 ' + (r.scored || 0) + ' 首 · 命中推荐 ' + (r.recommendedCount || 0) + ' 首' +
        (r.hint ? ('　' + r.hint) : '');
      renderStyleToolbar();
      renderStyleList();
    } catch (e) {
      if (seq !== stylePick.seq) return;
      stylePick.loading = false;
      if (isDepMissing(e)) { openDepsMissing(e); return; }
      stylePick.error = (e && e.message) || String(e);
      stylePick.items = [];
      renderStyleList();
    }
  }

  function ensureStyleOverlay() {
    if (document.getElementById('pref-style-overlay')) return;
    ensurePrefV5Style();
    const ov = document.createElement('div');
    ov.className = 'pref-overlay hidden';
    ov.id = 'pref-style-overlay';
    ov.setAttribute('role', 'dialog');
    ov.setAttribute('aria-modal', 'true');
    ov.innerHTML =
      '<div class="pref-sheet pref-model-sheet">' +
        '<div class="pref-sheet-head"><b id="pref-style-title">用风格模型风格挑歌</b>' +
        '<button type="button" class="small" id="pref-style-close" title="关闭">✕</button></div>' +
        '<div class="pref-model-body">' +
          '<div class="pref-style-dir-row">' +
            '<input type="text" id="pref-style-dir" placeholder="输入要挑歌的本地文件夹路径">' +
            '<button type="button" class="small primary" id="pref-style-load">开始挑歌</button>' +
          '</div>' +
          '<div class="pref-style-toolbar">' +
            '<button type="button" class="small" id="pref-style-use-cur" title="填入文件浏览当前所在文件夹">用当前浏览目录</button>' +
            '<span class="pref-strict-label">松紧：</span><span id="pref-style-strict-btns" style="display:inline-flex;gap:5px"></span>' +
          '</div>' +
          '<div class="pref-style-toolbar">' +
            '<label style="font-size:12px;color:#cbd5e1"><input type="checkbox" id="pref-style-only-rec"> 只看风格推荐</label>' +
            '<label style="font-size:12px;color:#cbd5e1;margin-left:8px"><input type="checkbox" id="pref-style-inc-sub" checked> 包含子文件夹</label>' +
            '<select id="pref-style-limit" class="small" style="margin-left:auto">' +
              '<option value="100">最多 100 首</option><option value="200" selected>最多 200 首</option><option value="500">最多 500 首</option>' +
            '</select>' +
          '</div>' +
          '<div class="pref-style-ref-line" id="pref-style-summary">点「开始挑歌」按风格契合度排序；点任意曲目即从该首开始顺序播放整个结果列表。</div>' +
          '<div id="pref-style-list" class="pref-result-list"></div>' +
        '</div>' +
      '</div>';
    document.body.appendChild(ov);

    ov.addEventListener('click', e => {
      const t = e.target;
      if (t === ov) { closeStyleRank(); return; }
      if (t.closest && t.closest('#pref-style-close')) { closeStyleRank(); return; }
      if (t.closest && t.closest('#pref-style-load')) { loadStyleRank(); return; }
      if (t.closest && t.closest('#pref-style-use-cur')) {
        let cur = '';
        try { cur = plain((typeof App !== 'undefined' && App.path) ? App.path : ''); } catch (_) {}
        if (!cur) { Utils.toast('当前还没有可取的浏览目录', 'warn'); return; }
        const inp = document.getElementById('pref-style-dir');
        if (inp) inp.value = cur;
        loadStyleRank();
        return;
      }
      const sb = t.closest ? t.closest('[data-style-strict]') : null;
      if (sb) {
        applyModelStrictness(stylePick.modelId, sb.getAttribute('data-style-strict'));
        return;
      }
      // 评价按钮冒泡给 bindVotePop 的全局处理（不打断当前行点击播放逻辑）
      if (t.closest && t.closest('.pref-row-rate')) return;
      const row = t.closest ? t.closest('#pref-style-list [data-style-idx]') : null;
      if (row) {
        const idx = Number(row.getAttribute('data-style-idx') || 0);
        const items = stylePick.items || [];
        const chosen = items[idx];
        if (!chosen) return;
        const ctxPaths = items.map(x => plain(x.path || '')).filter(Boolean);
        const p = plain(chosen.path || '');
        try { if (typeof App !== 'undefined' && App.setSessionQueue) App.setSessionQueue(ctxPaths); } catch (_) {}
        if (typeof PlayMgr !== 'undefined' && PlayMgr.play) {
          PlayMgr.play(p, 0, {quiet: true, contextPaths: ctxPaths});
        } else if (typeof Player !== 'undefined' && Player.open) {
          Player.open(p, 0, {quiet: true, contextPaths: ctxPaths});
        }
      }
    });
    ov.addEventListener('change', e => {
      const id = e.target && e.target.id;
      if (id === 'pref-style-only-rec') { stylePick.onlyRec = !!e.target.checked; loadStyleRank(); }
      else if (id === 'pref-style-inc-sub') { stylePick.includeSubdirs = !!e.target.checked; if (stylePick.dir) loadStyleRank(); }
      else if (id === 'pref-style-limit') { stylePick.limit = Number(e.target.value) || 200; if (stylePick.dir) loadStyleRank(); }
    });
    document.addEventListener('keydown', e => {
      if (e.key !== 'Escape') return;
      if (!ov.classList.contains('hidden')) { e.preventDefault(); closeStyleRank(); }
    }, true);
  }

  function openStyleRank(modelId, presetDir) {
    ensureStyleOverlay();
    const m = findModelById(Number(modelId));
    if (!m || m.kind === 'main') { Utils.toast('「风格挑歌」请选择一个风格模型', 'warn'); return; }
    if (m.needsUpgrade || !m.hasWeights) {
      Utils.toast('该风格模型需先完成新版模型训练后才能挑歌', 'warn');
      return;
    }
    closeVotePop();
    stylePick.modelId = Number(modelId);
    stylePick.modelName = m.name || modelDisplayName(m) || ('风格模型#' + modelId);
    stylePick.strictness = m.strictness || 'standard';
    stylePick.items = [];
    stylePick.error = '';
    stylePick.summary = '';
    let dir = plain(presetDir || '');
    if (!dir) {
      try {
        if (bprefActive && bprefDir) dir = plain(bprefDir);
        else if (typeof App !== 'undefined' && App.path) dir = plain(App.path);
      } catch (_) {}
    }
    stylePick.dir = dir;
    const inp = document.getElementById('pref-style-dir');
    if (inp) inp.value = dir;
    const ov = document.getElementById('pref-style-overlay');
    ov.classList.remove('hidden');
    renderStyleToolbar();
    renderStyleList();
    if (dir) loadStyleRank();
  }

  function init() {
    ensurePrefV5Style();
    bindPrefDepsBar();
    ensureStyleOverlay();
    refreshPrefDepsBar(true);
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
    init, refresh, refreshModels, applyState, openBatch, openRateSheet, openFolderAnalysis,
    closeAnalysis, initAnalysisWindow, analysisFloat: () => fwAnalysis,
    toggleBrowsePrefView, enterBrowsePref: bprefEnter, exitBrowsePref: bprefExit,
    addFolderToOfflineQueue, refreshBrowsePref: bprefLoad, openStyleRank,
    browsePrefActive: () => bprefActive, browsePrefDir: () => bprefDir,
    badgeHtml, paintBadges, labelOf, loadSemanticDebug, refreshDirBadges, refreshFileBadges,
    get state() { return state; }
  };
})();
