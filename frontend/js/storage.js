/* 空间管理浮窗：展示缓存、数据库、偏好模型占用；支持分类清理、删除旧/指定模型与压缩数据库。 */
(function () {
  'use strict';

  const COLORS = ['#4aa8ff', '#57d6a1', '#f6b84b', '#e878d1', '#8b93ff', '#f28b82',
                  '#65d2e0', '#b6e06a', '#d4a373', '#9aa7b8', '#6f87a8'];
  let _busy = false;
  let _overview = null;
  let _status = null;
  let _inited = false;
  let _fxBusy = false;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, ch => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[ch]));
  }

  function fmtBytes(n) {
    n = Math.max(0, Number(n) || 0);
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    if (n < 1024 * 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
    return (n / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
  }

  function fmtTime(ts) {
    ts = Number(ts) || 0;
    if (!ts) return '';
    try {
      return new Date(ts * 1000).toLocaleString('zh-CN', {
        month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'
      });
    } catch (_) { return ''; }
  }

  function el(id) { return document.getElementById(id); }

  function setStatus(text, kind) {
    _status = text ? {text, kind: kind || ''} : null;
    const s = el('space-status');
    if (!s) return;
    s.textContent = text || '';
    s.className = 'space-status' + (kind ? ' ' + kind : '');
  }

  function renderSummary(ov) {
    const sum = el('space-summary');
    if (sum) {
      const disk = ov.diskTotal ? ' · 磁盘可用 ' + fmtBytes(ov.diskFree) + ' / ' + fmtBytes(ov.diskTotal) : '';
      sum.innerHTML = '<b>应用总占用 ' + esc(fmtBytes(ov.totalBytes)) + '</b>'
        + '<span>' + Number(ov.totalFiles || 0) + ' 个文件' + esc(disk) + '</span>';
    }
    const bar = el('space-bar');
    const legend = el('space-legend');
    const items = (ov.chart || []).filter(x => Number(x.bytes) > 0);
    const total = items.reduce((a, x) => a + Number(x.bytes || 0), 0) || 1;
    if (bar) {
      bar.innerHTML = items.map((x, i) =>
        '<span title="' + esc(x.label + ' ' + fmtBytes(x.bytes)) + '" style="width:' +
        (Number(x.bytes) / total * 100).toFixed(2) + '%;background:' + COLORS[i % COLORS.length] + '"></span>'
      ).join('');
    }
    if (legend) {
      legend.innerHTML = items.map((x, i) =>
        '<span><i style="background:' + COLORS[i % COLORS.length] + '"></i>' +
        esc(x.label) + ' <b>' + esc(fmtBytes(x.bytes)) + '</b> (' +
        (Number(x.bytes) / total * 100).toFixed(1) + '%)</span>'
      ).join('');
    }
  }

  function renderPolicyEditor(ov) {
    const list = ov.policies || [];
    if (!list.length) return '';
    const items = list.map(p => {
      const name = esc(p.name || '');
      const label = esc(p.label || p.name || '');
      return '<div class="space-policy-item" data-policy-row="' + name + '">'
        + '<span class="space-policy-name" title="' + esc(p.desc || '') + '">' + label + '</span>'
        + '<label class="space-policy-field">TTL <input type="number" inputmode="numeric" step="1"'
        + ' min="' + Number(p.minTtlDays || 1) + '" max="' + Number(p.maxTtlDays || 365) + '"'
        + ' data-policy-ttl="' + name + '" data-policy-label="' + label + '"'
        + ' value="' + Number(p.ttlDays || 0) + '" aria-label="' + label + '未使用清理天数"> 天</label>'
        + '<label class="space-policy-field">上限 <input type="number" inputmode="numeric" step="1"'
        + ' min="' + Number(p.minCapMB || 1) + '" max="' + Number(p.maxCapMB || 8192) + '"'
        + ' data-policy-cap="' + name + '" data-policy-label="' + label + '"'
        + ' value="' + Number(p.capMB || 0) + '" aria-label="' + label + '上限 MB"> MB</label>'
        + '</div>';
    }).join('');
    return '<div class="space-policy-box">'
      + '<div class="space-policy-head"><b>缓存自动清理策略</b>'
      + '<span>超过 TTL 天数未使用会清理；超过上限时按最久未使用优先淘汰。保存后用于启动整理、访问缓存与手动整理。</span></div>'
      + items
      + '<div class="space-actions-row">'
      + '<button type="button" class="space-btn wide" data-space-policy-save="1">保存策略</button>'
      + '<button type="button" class="space-btn wide" data-space-policy-reset="1">恢复默认</button>'
      + '<span class="space-sec-hint">保存不会立即删除文件，可点下方「按策略立即整理缓存」</span>'
      + '</div></div>';
  }

  function renderCaches(ov) {
    const box = el('space-caches');
    if (!box) return;
    const list = ov.caches || [];
    const toolbar = '<div class="space-actions-row" style="margin-bottom:6px">'
      + '<button type="button" class="space-btn wide" data-space-prune="1">按策略立即整理缓存</button>'
      + '<span class="space-sec-hint">启动时和访问缓存时也会自动按策略整理</span></div>';
    box.innerHTML = renderPolicyEditor(ov) + toolbar + list.map(c => {
      const meta = fmtBytes(c.bytes) + (c.files ? ' · ' + c.files + ' 个文件' : '') + ' · ' + c.path
        + (c.zeroHint ? ' · ' + c.zeroHint : '');
      const btn = c.deletable
        ? '<button type="button" class="space-btn" data-space-action="' + esc(c.action) +
          '" data-space-title="' + esc(c.title) + '" data-space-bytes="' + Number(c.bytes || 0) +
          '" data-space-files="' + Number(c.files || 0) + '" data-space-note="' + esc(c.note || '') + '">清理</button>'
        : '';
      return '<div class="space-row">'
        + '<div class="space-row-main"><div class="space-row-title">' + esc(c.title) + '</div>'
        + '<div class="space-row-desc">' + esc(c.desc) + '</div>'
        + (c.policy ? '<div class="space-row-policy">自动策略：' + esc(c.policy) + '</div>' : '')
        + '<div class="space-row-meta">' + esc(meta) + '</div></div>'
        + '<div class="space-row-side"><span class="space-size">' + esc(fmtBytes(c.bytes)) + '</span>' + btn + '</div>'
        + '</div>';
    }).join('') || '<div class="space-empty">暂无缓存目录信息</div>';
  }

  function renderModelRows(models) {
    if (!models || !models.length) {
      return '<div class="space-row-desc">还没有训练好的偏好模型；完成训练后会显示在这里。</div>';
    }
    return '<div class="space-models">' + models.map(m => {
      const isPub = m.status === 'published';
      const kindTxt = m.kind === 'sub' ? '风格模型' : '品味模型';
      const title = m.name || m.version || ('模型 #' + m.id);
      const meta = kindTxt + ' · ' + (m.encoder || '') + (m.createdAt ? ' · ' + fmtTime(m.createdAt) : '');
      const delBtn = '<button type="button" class="space-btn danger" data-space-action="pref_model" data-model-id="' +
        Number(m.id) + '" data-space-title="' + esc(title) + '" data-space-bytes="' + Number(m.bytes || 0) +
        '" data-model-active="' + (isPub ? '1' : '0') + '">删除</button>';
      return '<div class="space-model"><div class="space-model-main">'
        + '<div class="space-model-title">' + esc(title)
        + ' <span class="space-badge">' + (isPub ? '已发布 · 参与打分' : '草稿 · 不投票') + '</span>' + '</div>'
        + '<div class="space-model-meta">' + esc(meta) + ' · ' + esc(fmtBytes(m.bytes)) + '</div></div>'
        + delBtn + '</div>';
    }).join('') + '</div>';
  }

  function renderDbs(ov) {
    const box = el('space-dbs');
    if (!box) return;
    box.innerHTML = (ov.databases || []).map(db => {
      const rows = (db.tables || []).map(t => {
        const sizeText = (t.bytesEstimated && Number(t.bytes || 0) > 0 ? '约 ' : '') + fmtBytes(t.bytes);
        if (t.id === 'models') {
          const models = t.models || [];
          const extra = [];
          const drafts = models.filter(m => m.status !== 'published').length;
          if (drafts > 0) {
            extra.push('<button type="button" class="space-btn danger" data-space-action="pref_models_old" data-space-title="未发布的草稿模型">删除草稿模型</button>');
          }
          if (models.length) {
            extra.push('<button type="button" class="space-btn danger" data-space-action="pref_models_all" data-space-title="全部偏好模型">删除全部模型</button>');
          }
          return '<div class="space-row" style="flex-wrap:wrap">'
            + '<div class="space-row-main"><div class="space-row-title">' + esc(t.title) + '</div>'
            + '<div class="space-row-desc">' + esc(t.note) + '</div>'
            + '<div class="space-row-meta">' + Number(t.rows || 0) + ' 个模型 · ' + esc(fmtBytes(t.bytes)) + '</div></div>'
            + '</div>' + renderModelRows(models)
            + (extra.length ? '<div class="space-actions-row">' + extra.join('') + '</div>' : '');
        }
        let btn = '';
        if (t.deletable && t.action) {
          const label = t.action === 'library_tracks' ? '清空索引' : '清理';
          btn = '<button type="button" class="space-btn danger" data-space-action="' + esc(t.action) +
            '" data-space-title="' + esc(t.title) + '" data-space-bytes="' + Number(t.bytes || 0) +
            '" data-space-note="' + esc(t.note || '') + '">' + label + '</button>';
        }
        return '<div class="space-row">'
          + '<div class="space-row-main"><div class="space-row-title">' + esc(t.title)
          + (t.protected ? ' <span class="space-badge lock">受保护</span>' : '') + '</div>'
          + '<div class="space-row-desc">' + esc(t.note || '') + '</div>'
          + '<div class="space-row-meta">' + Number(t.rows || 0) + ' 行 · ' + esc(sizeText) + '</div></div>'
          + '<div class="space-row-side">' + (btn || '<span class="space-size">' + esc(sizeText) + '</span>') + '</div>'
          + '</div>';
      }).join('');
      return '<div class="space-card" style="margin-bottom:7px">'
        + '<div class="space-row-title" style="font-size:var(--fs-ui)">' + esc(db.title)
        + ' <span class="space-badge" style="border-color:var(--glass-16);color:var(--muted)">' + esc(db.file) + '</span>'
        + '<span class="space-size" style="margin-left:auto">' + esc(fmtBytes(db.bytes)) + '</span></div>'
        + rows
        + '<div class="space-actions-row"><button type="button" class="space-btn wide" data-vacuum="' + esc(db.id) +
          '" data-space-title="' + esc(db.title) + '">压缩数据库（回收已删除空间）</button></div>'
        + '</div>';
    }).join('');
  }

  function renderAll(ov) {
    _overview = ov;
    renderSummary(ov);
    renderCaches(ov);
    renderDbs(ov);
    const notes = el('space-notes');
    if (notes) {
      const list = (ov.protectedNotes || []).map(x => '· ' + esc(x)).join('<br>');
      notes.innerHTML = list + '<br>· 清理操作不可恢复；缓存与 embedding 会在下次使用时重新生成，模型删除后需重新训练。';
    }
    if (_status) setStatus(_status.text, _status.kind);
  }

  /* ---------------- 封面动效维护（从设置页迁入空间管理） ---------------- */
  function fxSay(msg) {
    const s = el('fx-status');
    if (s) s.textContent = msg || '';
  }

  async function refreshFxStats(suffix) {
    if (_fxBusy) return;
    if (typeof CoverFx === 'undefined') {
      fxSay('封面动效模块不可用');
      return;
    }
    const badge = el('fx-badge');
    const status = el('fx-status');
    let opts = {on: false};
    try { opts = CoverFx.options() || opts; } catch (_) {}
    if (badge) badge.textContent = opts.on ? '已开启' : '已关闭';
    try {
      const st = await CoverFx.stats();
      if (!status) return;
      if (!st) { status.textContent = '统计读取失败'; return; }
      status.textContent = (opts.on ? '已开启' : '默认关闭') +
        ' · 已缓存 ' + (st.active || 0) + ' 张 / ' + (st.mb || 0) + 'MB' +
        ' · 上限 ' + (st.limit_mb || '—') + 'MB' +
        (st.skipped_albums ? ' · ' + st.skipped_albums + ' 张专辑已标记不动效' : '') +
        (suffix || '');
    } catch (_) {
      if (status) status.textContent = '统计读取失败';
    }
  }

  async function runFxCompute(btn) {
    if (_fxBusy || typeof CoverFx === 'undefined') return;
    const cur = CoverFx.current() || {};
    fxSay('正在计算…（' + (cur.path ? Utils.basename(cur.path) : '未播放') + '）');
    _fxBusy = true;
    if (btn) btn.disabled = true;
    try {
      const d = await CoverFx.force();
      _fxBusy = false;
      if (!d) { fxSay('请求失败：后端没有响应'); return; }
      if (d.error === 'no_track') { fxSay('没有正在播放的曲目；先播一首再点计算'); return; }
      if (d.error === 'unsupported_source') { fxSay('WebDAV 曲目暂不支持动效'); return; }
      if (d.error === 'no_cover') { fxSay('这首没有内嵌封面（AIFF/WAV 常见），无法生成动效'); return; }
      if (d.error === 'request_failed') { fxSay('请求超时或被中断，稍后再试'); return; }
      if (!d.ok) { fxSay('生成失败：' + (d.error || 'unknown')); return; }
      if (!d.mode || d.mode === 'none') { fxSay('已跳过：这张专辑被标记为无需动效'); return; }
      const detail = ' · 已生成 ' + d.mode + (d.cached ? '（缓存命中）' : '') +
        (d.params && d.params.period ? ' · ' + d.params.period + 's' : '');
      await refresh(false);
      _fxBusy = false;
      await refreshFxStats(detail);
    } catch (e) {
      fxSay('生成失败：' + ((e && e.message) || e));
    } finally {
      _fxBusy = false;
      if (btn) btn.disabled = false;
    }
  }

  async function runFxSkip(btn) {
    if (_fxBusy || typeof CoverFx === 'undefined') return;
    const album = (typeof Player !== 'undefined' && Player.meta && Player.meta.album) || '';
    if (!album) { fxSay('当前曲目没有专辑标签，无法按专辑标记'); return; }
    _fxBusy = true;
    if (btn) btn.disabled = true;
    try {
      await CoverFx.skipAlbum(album, true);
      _fxBusy = false;
      await refreshFxStats(' · 已标记《' + album + '》不动效；恢复需清除缓存');
    } catch (e) {
      fxSay('标记失败：' + ((e && e.message) || e));
    } finally {
      _fxBusy = false;
      if (btn) btn.disabled = false;
    }
  }

  async function runFxClear(btn) {
    if (_fxBusy || typeof CoverFx === 'undefined') return;
    _fxBusy = true;
    if (btn) btn.disabled = true;
    try {
      const r = await CoverFx.clearCache('all');
      const removed = r && r.removed ? '（' + r.removed + ' 张）' : '';
      _fxBusy = false;
      await refresh(false);
      _fxBusy = false;
      await refreshFxStats(' · 动效缓存已清除' + removed);
    } catch (e) {
      fxSay('清除失败：' + ((e && e.message) || e));
    } finally {
      _fxBusy = false;
      if (btn) btn.disabled = false;
    }
  }

  function applyResult(res, fallbackMsg) {
    if (res && res.ok) {
      const freed = Number(res.freedBytes != null ? res.freedBytes : res.estimatedBytes) || 0;
      const msg = (res.message || fallbackMsg || '操作完成') + (freed ? '，释放 ' + fmtBytes(freed) : '');
      _status = {text: msg, kind: 'ok'};
      if (res.overview) renderAll(res.overview);
      else refresh(false);
      setStatus(msg, 'ok');
    } else {
      setStatus((res && res.error) || '操作失败', 'err');
    }
  }

  async function refresh(showLoading) {
    if (_busy) return;
    if (showLoading !== false) {
      const sum = el('space-summary');
      if (sum && !_overview) sum.textContent = '正在统计应用空间占用…';
    }
    try {
      const ov = await Api.spaceOverview();
      if (!ov || !ov.ok) {
        setStatus((ov && ov.error) || '读取空间占用失败', 'err');
        return;
      }
      renderAll(ov);
      await refreshFxStats();
    } catch (e) {
      setStatus('读取空间占用失败：' + ((e && e.message) || e), 'err');
    }
  }

  async function runClean(action, btn) {
    if (_busy) return;
    const title = btn ? (btn.dataset.spaceTitle || '') : '';
    const bytes = btn ? Number(btn.dataset.spaceBytes || 0) : 0;
    const files = btn ? Number(btn.dataset.spaceFiles || 0) : 0;
    const note = btn ? (btn.dataset.spaceNote || '') : '';
    const active = btn ? btn.dataset.modelActive === '1' : false;
    let msg = '确认清理“' + title + '”吗？';
    if (bytes) msg += '\n约 ' + fmtBytes(bytes) + (files ? '（' + files + ' 个文件）' : '');
    if (note) msg += '\n' + note;
    if (active) msg += '\n这是当前正在使用的模型，删除后需要重新训练。';
    if (action === 'pref_models_all') msg += '\n将删除全部偏好模型与分析缓存，需要重新训练；星级评价和不喜欢封存记录仍会保留。';
    if (action === 'library_tracks') msg += '\n只清空曲库索引，不会删除音乐文件，之后可重新扫描。';
    if (action === 'pref_embeddings' || action === 'pref_semantic') msg += '\n清理后下次训练/分析会重新计算，耗时会更长。';
    msg += '\n此操作不可恢复，确认继续？';
    let ok = false;
    try { ok = window.confirm(msg); } catch (_) { ok = false; }
    if (!ok) return;
    _busy = true;
    if (btn) btn.disabled = true;
    setStatus('正在清理…', '');
    try {
      const res = await Api.spaceClean(action, btn ? Number(btn.dataset.modelId || 0) : 0);
      applyResult(res, '已清理');
    } catch (e) {
      setStatus('清理失败：' + ((e && e.message) || e), 'err');
    } finally {
      _busy = false;
      if (btn) btn.disabled = false;
    }
  }

  async function runPrune(btn) {
    if (_busy) return;
    let ok = false;
    const pols = (_overview && _overview.policies) || [];
    const policyText = pols.length
      ? pols.map(p => (p.label || p.name) + '：' + Number(p.ttlDays || 0) + ' 天未使用清理 / 上限 ' +
          Number(p.capMB || 0) + ' MB').join('\n')
      : '封面/AIF：3 天未使用清理，上限 150 MB；波形：14 天/30 MB；封面动效：14 天/150 MB。';
    try {
      ok = window.confirm('按当前自动清理策略整理缓存？\n' + policyText +
        '\n超过上限时按最久未使用优先淘汰，清理后可按需重新生成。');
    } catch (_) { ok = false; }
    if (!ok) return;
    _busy = true;
    if (btn) btn.disabled = true;
    setStatus('正在按策略整理缓存…', '');
    try {
      const res = await Api.spacePrune();
      applyResult(res, '已按策略整理缓存');
    } catch (e) {
      setStatus('整理缓存失败：' + ((e && e.message) || e), 'err');
    } finally {
      _busy = false;
      if (btn) btn.disabled = false;
    }
  }

  function collectPolicyInputs() {
    const out = {};
    const readInt = (inp, label, unit) => {
      const raw = String(inp.value == null ? '' : inp.value).trim();
      const min = Number(inp.min || 0), max = Number(inp.max || 999999);
      if (!/^[0-9]+$/.test(raw)) throw new Error(label + '需为整数');
      const v = Number(raw);
      if (!Number.isInteger(v) || v < min || v > max) {
        throw new Error(label + '需在 ' + min + '–' + max + ' ' + unit + '之间');
      }
      return v;
    };
    document.querySelectorAll('#space-caches [data-policy-ttl]').forEach(inp => {
      const name = inp.dataset.policyTtl;
      if (!name) return;
      const label = inp.dataset.policyLabel || name;
      out[name] = out[name] || {};
      out[name].ttlDays = readInt(inp, '「' + label + '」清理天数', '天');
    });
    document.querySelectorAll('#space-caches [data-policy-cap]').forEach(inp => {
      const name = inp.dataset.policyCap;
      if (!name) return;
      const label = inp.dataset.policyLabel || name;
      out[name] = out[name] || {};
      out[name].capMB = readInt(inp, '「' + label + '」上限', 'MB');
    });
    return out;
  }

  async function savePolicies(btn) {
    if (_busy) return;
    let policies;
    try {
      policies = collectPolicyInputs();
    } catch (e) {
      setStatus((e && e.message) || '策略参数不合法', 'err');
      return;
    }
    _busy = true;
    if (btn) btn.disabled = true;
    setStatus('正在保存缓存策略…', '');
    try {
      const res = await Api.spacePolicySave({policies});
      applyResult(res, '缓存策略已保存');
    } catch (e) {
      setStatus('保存缓存策略失败：' + ((e && e.message) || e), 'err');
    } finally {
      _busy = false;
      if (btn) btn.disabled = false;
    }
  }

  async function resetPolicies(btn) {
    if (_busy) return;
    _busy = true;
    if (btn) btn.disabled = true;
    setStatus('正在恢复默认缓存策略…', '');
    try {
      const res = await Api.spacePolicySave({reset: true});
      applyResult(res, '已恢复默认缓存策略');
    } catch (e) {
      setStatus('恢复默认策略失败：' + ((e && e.message) || e), 'err');
    } finally {
      _busy = false;
      if (btn) btn.disabled = false;
    }
  }

  async function runVacuum(dbId, btn) {
    if (_busy) return;
    const title = btn ? (btn.dataset.spaceTitle || '数据库') : '数据库';
    let ok = false;
    try { ok = window.confirm('确认压缩“' + title + '”？\nSQLite 会重建数据文件并回收已删除数据占用的磁盘空间，期间请勿关闭应用。'); } catch (_) { ok = false; }
    if (!ok) return;
    _busy = true;
    if (btn) btn.disabled = true;
    setStatus('正在压缩数据库…', '');
    try {
      const res = await Api.spaceVacuum(dbId);
      applyResult(res, '数据库已压缩');
    } catch (e) {
      setStatus('压缩失败：' + ((e && e.message) || e), 'err');
    } finally {
      _busy = false;
      if (btn) btn.disabled = false;
    }
  }

  function init() {
    if (_inited) return;
    _inited = true;
    const body = el('fw-space-body');
    if (body) {
      body.addEventListener('click', e => {
        const policySave = e.target.closest('[data-space-policy-save]');
        if (policySave) { savePolicies(policySave); return; }
        const policyReset = e.target.closest('[data-space-policy-reset]');
        if (policyReset) { resetPolicies(policyReset); return; }
        const pruneBtn = e.target.closest('[data-space-prune]');
        if (pruneBtn) { runPrune(pruneBtn); return; }
        const actBtn = e.target.closest('[data-space-action]');
        if (actBtn) { runClean(actBtn.dataset.spaceAction, actBtn); return; }
        const vacBtn = e.target.closest('[data-vacuum]');
        if (vacBtn) { runVacuum(vacBtn.dataset.vacuum, vacBtn); return; }
      });
    }
    const rb = el('space-refresh-btn');
    if (rb) rb.addEventListener('click', () => { setStatus('', ''); refresh(true); });
    const fxc = el('fx-compute');
    if (fxc) fxc.onclick = () => runFxCompute(fxc);
    const fxs = el('fx-skip');
    if (fxs) fxs.onclick = () => runFxSkip(fxs);
    const fxcl = el('fx-clear');
    if (fxcl) fxcl.onclick = () => runFxClear(fxcl);
  }

  window.StorageUI = { init, refresh, fmtBytes };
})();
