/* 空间管理浮窗：展示缓存、数据库、偏好模型占用；支持分类清理、删除旧/指定模型与压缩数据库。 */
(function () {
  'use strict';

  const COLORS = ['#4aa8ff', '#57d6a1', '#f6b84b', '#e878d1', '#8b93ff', '#f28b82',
                  '#65d2e0', '#b6e06a', '#d4a373', '#9aa7b8', '#6f87a8'];
  let _busy = false;
  let _overview = null;
  let _status = null;
  let _inited = false;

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

  function renderCaches(ov) {
    const box = el('space-caches');
    if (!box) return;
    const list = ov.caches || [];
    const toolbar = '<div class="space-actions-row" style="margin-bottom:6px">'
      + '<button type="button" class="space-btn wide" data-space-prune="1">按策略立即整理缓存</button>'
      + '<span class="space-sec-hint">启动时和访问缓存时也会自动按策略整理</span></div>';
    box.innerHTML = toolbar + list.map(c => {
      const meta = fmtBytes(c.bytes) + (c.files ? ' · ' + c.files + ' 个文件' : '') + ' · ' + c.path;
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
      const meta = '模型 #' + m.id + ' · ' + (m.encoder || '') + (m.createdAt ? ' · ' + fmtTime(m.createdAt) : '');
      const delBtn = '<button type="button" class="space-btn danger" data-space-action="pref_model" data-model-id="' +
        Number(m.id) + '" data-space-title="模型 #' + Number(m.id) + '" data-space-bytes="' + Number(m.bytes || 0) +
        '" data-model-active="' + (m.active ? '1' : '0') + '">删除</button>';
      return '<div class="space-model"><div class="space-model-main">'
        + '<div class="space-model-title">' + esc(m.version || ('模型 #' + m.id))
        + (m.active ? ' <span class="space-badge">当前使用</span>' : '') + '</div>'
        + '<div class="space-model-meta">' + esc(meta) + ' · ' + esc(fmtBytes(m.bytes)) + '</div></div>'
        + delBtn + '</div>';
    }).join('') + '</div>';
  }

  function renderDbs(ov) {
    const box = el('space-dbs');
    if (!box) return;
    box.innerHTML = (ov.databases || []).map(db => {
      const rows = (db.tables || []).map(t => {
        if (t.id === 'models') {
          const models = t.models || [];
          const extra = [];
          if (models.length > 1) {
            extra.push('<button type="button" class="space-btn danger" data-space-action="pref_models_old" data-space-title="旧的偏好模型版本">删除旧模型</button>');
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
          + '<div class="space-row-meta">' + Number(t.rows || 0) + ' 行 · ' + esc(fmtBytes(t.bytes)) + '</div></div>'
          + '<div class="space-row-side">' + (btn || '<span class="space-size">' + esc(fmtBytes(t.bytes)) + '</span>') + '</div>'
          + '</div>';
      }).join('');
      return '<div class="space-card" style="margin-bottom:7px">'
        + '<div class="space-row-title" style="font-size:12.5px">' + esc(db.title)
        + ' <span class="space-badge" style="border-color:rgba(255,255,255,.18);color:var(--muted)">' + esc(db.file) + '</span>'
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
    try {
      ok = window.confirm('按自动策略整理缓存？\n封面/AIF：3 天未使用清理，上限 150 MB；波形：14 天/30 MB；封面动效：14 天/150 MB。\n超过上限时按最久未使用优先淘汰，清理后可按需重新生成。');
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
  }

  window.StorageUI = { init, refresh, fmtBytes };
})();
