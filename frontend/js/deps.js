/* ---------------- DepsCenter：统一外部依赖包中心（第 12 个功能模块） ----------------
 * 职责：
 * 1) 集中管理外置依赖包（MusicNN 双词表音乐语义引擎含 TFLite C 运行时、FFmpeg 解码器），
 *    并把 ExoPlayer 作为「内置核心」如实展示及解释为何不能热插拔；
 * 2) 资产存储桶在仓库自身 GitHub Release（deps-latest），版本、大小、SHA-256 透明可查；
 * 3) 支持单包下载/修复/卸载、一键补齐缺失、拉取最新清单、手动校验完整性，实时显示下载进度；
 * 4) 各业务模块遇到 DEPENDENCY_MISSING 时跳到这里并滚动高亮缺失项（DepsCenter.openHighlight）。
 */
const DepsCenter = (() => {
  let st = null;
  let pollTimer = 0;
  let highlightIds = [];
  let highlightUntil = 0;
  let loading = false;

  function esc(s) { return Utils.escapeHtml(String(s == null ? '' : s)); }

  function fmtMB(n) {
    const v = Number(n || 0) / 1048576;
    return v >= 10 ? v.toFixed(1) : v.toFixed(2);
  }

  function ensureStyle() {
    if (document.getElementById('deps-center-style')) return;
    const s = document.createElement('style');
    s.id = 'deps-center-style';
    s.textContent = `
      #fw-deps .deps-body { padding: 10px 12px 16px; overflow-y: auto; -webkit-overflow-scrolling: touch; color: #e5eefb; font-size: 13px; }
      #fw-deps .deps-top { background: rgba(30,41,59,.72); border: 1px solid rgba(148,163,184,.2); border-radius: 10px; padding: 10px 11px; margin-bottom: 10px; }
      #fw-deps .deps-summary { font-size: 13px; font-weight: 600; color: #f1f5f9; margin-bottom: 4px; }
      #fw-deps .deps-bucket-line { font-size: 11px; color: #94a3b8; margin-top: 4px; word-break: break-all; }
      #fw-deps .deps-toolbar { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 9px; }
      #fw-deps .deps-btn { border: 1px solid rgba(148,163,184,.32); background: rgba(51,65,85,.85); color: #f1f5f9; border-radius: 8px; padding: 7px 11px; font-size: 12px; cursor: pointer; min-height: 34px; }
      #fw-deps .deps-btn.primary { background: linear-gradient(135deg,#0ea5e9,#2563eb); border-color: #38bdf8; font-weight: 600; }
      #fw-deps .deps-btn.warn { background: rgba(180,83,9,.32); border-color: rgba(251,191,36,.55); color: #fde68a; }
      #fw-deps .deps-btn.danger { background: rgba(127,29,29,.28); border-color: rgba(248,113,113,.4); color: #fca5a5; }
      #fw-deps .deps-btn:disabled { opacity: .45; cursor: default; }
      #fw-deps .deps-note { font-size: 12px; color: #fca5a5; background: rgba(127,29,29,.2); border-radius: 8px; padding: 8px 10px; margin-bottom: 10px; }
      #fw-deps .deps-ok-note { font-size: 12px; color: #4ade80; background: rgba(20,83,45,.22); border-radius: 8px; padding: 7px 10px; margin-bottom: 10px; }
      #fw-deps .deps-card { background: rgba(15,23,42,.82); border: 1px solid rgba(148,163,184,.22); border-radius: 11px; padding: 11px 12px; margin-bottom: 10px; transition: border-color .2s, box-shadow .2s, background .2s; }
      #fw-deps .deps-card.hl { border-color: #38bdf8 !important; box-shadow: 0 0 0 2px rgba(56,189,248,.55), 0 0 18px rgba(56,189,248,.35); background: rgba(8,47,73,.92); }
      #fw-deps .deps-card-head { display: flex; align-items: center; gap: 6px 8px; flex-wrap: wrap; }
      #fw-deps .deps-card-title { flex: 1 1 100%; font-size: 14px; font-weight: 700; color: #f8fafc; line-height: 1.35; word-break: break-word; }
      #fw-deps .deps-badge { font-size: 11px; padding: 2px 8px; border-radius: 999px; font-weight: 600; }
      #fw-deps .deps-badge.ok { color: #4ade80; background: rgba(22,163,74,.2); border: 1px solid rgba(74,222,128,.4); }
      #fw-deps .deps-badge.builtin { color: #7dd3fc; background: rgba(2,132,199,.2); border: 1px solid rgba(125,211,252,.38); }
      #fw-deps .deps-badge.miss { color: #fca5a5; background: rgba(220,38,38,.2); border: 1px solid rgba(248,113,113,.4); }
      #fw-deps .deps-badge.warn { color: #fbbf24; background: rgba(217,119,6,.2); border: 1px solid rgba(251,191,36,.4); }
      #fw-deps .deps-ver { margin-left: auto; font-size: 11px; color: #94a3b8; }
      #fw-deps .deps-sub { font-size: 11.5px; color: #94a3b8; margin-top: 4px; }
      #fw-deps .deps-desc { font-size: 12px; color: #cbd5e1; line-height: 1.55; margin-top: 7px; }
      #fw-deps .deps-usedby { font-size: 11.5px; color: #a5b4fc; margin-top: 5px; }
      #fw-deps .deps-rt { font-size: 11.5px; color: #cbd5e1; margin-top: 5px; }
      #fw-deps .deps-prog-wrap { margin-top: 8px; background: rgba(2,6,23,.7); border-radius: 7px; height: 8px; overflow: hidden; }
      #fw-deps .deps-prog-bar { height: 100%; background: linear-gradient(90deg,#0ea5e9,#4ade80); width: 0%; transition: width .25s; }
      #fw-deps .deps-prog-msg { font-size: 11.5px; color: #7dd3fc; margin-top: 4px; }
      #fw-deps .deps-card-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
      #fw-deps .deps-sha { font-size: 10.5px; color: #64748b; font-family: monospace; margin-top: 6px; word-break: break-all; }
    `;
    document.head.appendChild(s);
  }

  function cardBadge(it) {
    const p = it.progress || {};
    if (p.running) {
      const ph = p.phase;
      if (ph === 'queued') return '<span class="deps-badge warn">排队准备中…</span>';
      if (ph === 'download') return '<span class="deps-badge warn">下载中 ' + Number(p.percent || 0) + '%</span>';
      return '<span class="deps-badge warn">校验安装中…</span>';
    }
    if (it.builtin) return '<span class="deps-badge builtin">内置核心</span>';
    if (it.installed && it.integrity === 'ok' && it.runtimeReady !== false) {
      return it.versionMismatch
        ? '<span class="deps-badge warn">有新版本</span>'
        : '<span class="deps-badge ok">已安装 · 就绪</span>';
    }
    if (p.phase === 'error') return '<span class="deps-badge miss">上次安装失败</span>';
    if (it.installed && it.runtimeReady === false) return '<span class="deps-badge miss">运行异常 · 可修复</span>';
    return '<span class="deps-badge miss">' + esc(it.statusLabel || '未安装') + '</span>';
  }

  function render() {
    const body = document.getElementById('fw-deps-body');
    if (!body) return;
    const headSt = document.getElementById('deps-head-state');
    ensureStyle();
    if (!st) {
      body.innerHTML = '<div class="deps-top"><div class="deps-summary">' + (loading ? '正在读取依赖状态…' : '依赖状态尚未加载') + '</div></div>';
      return;
    }
    const items = st.items || [];
    const yam = items.find(x => x.id === 'musicnn');
    const ffm = items.find(x => x.id === 'ffmpeg');
    const yamOk = !!(yam && yam.installed && yam.runtimeReady !== false);
    if (headSt) headSt.textContent = yamOk ? '音乐语义引擎就绪' : '待补全依赖';
    const miss = items.filter(x => !x.builtin && (!x.installed || x.runtimeReady === false));
    const anyRunning = items.some(x => (x.progress || {}).running);
    const totalBytes = Number(st.totalInstalledBytes || 0);

    let html = '<div class="deps-top">' +
      '<div class="deps-summary">音乐 AI 引擎：' + (yamOk ? '<span style="color:#4ade80">已就绪</span>' : '<span style="color:#f87171">未就绪</span>') +
      '　·　FFmpeg：' + (ffm && (ffm.installed || (ffm.progress || {}).phase === 'done') ? '<span style="color:#4ade80">已安装</span>' : '<span style="color:#fbbf24">未下载</span>') + '</div>' +
      '<div style="font-size:11.5px;color:#94a3b8">已安装外置包占用 ' + fmtMB(totalBytes) + ' MB · 安装包保持轻量，不预装这些大包</div>' +
      '<div class="deps-bucket-line">存储桶：GitHub Releases · 标签 deps-latest · 优先 GitHub 直连，不通自动切中转 · 强制 SHA-256 校验' +
      (st.remoteFetched && st.remoteSource ? ('<br>远端清单来源：' + esc(st.remoteSource)) : '') + '</div>' +
      '<div class="deps-toolbar">' +
      '<button type="button" class="deps-btn primary" data-deps-top="install_missing"' + ((!miss.length || anyRunning) ? ' disabled' : '') + '>一键补齐缺失' + (miss.length ? '（' + miss.length + '）' : '') + '</button>' +
      '<button type="button" class="deps-btn" data-deps-top="refresh_manifest"' + (anyRunning ? ' disabled' : '') + '>刷新远端清单</button>' +
      '<button type="button" class="deps-btn" data-deps-top="recheck"' + (anyRunning ? ' disabled' : '') + '>重新巡检</button>' +
      '</div>' +
      (st.remoteError ? '<div class="deps-sub" style="margin-top:6px;color:#fbbf24">远端清单暂不可达（不影响使用内置直链下载）：' + esc(st.remoteError) + '</div>' : '') +
      '</div>';

    if (miss.length && !miss.some(x => x.id === 'musicnn')) {
      html += '<div class="deps-ok-note">音乐训练与分析核心引擎已就绪。FFmpeg 未下载时 WAV/FLAC 播放仍可用，遇到特殊格式解码或波形需求可按提示回来补装。</div>';
    }

    html += items.map(it => {
      const p = it.progress || {};
      const pct = Math.max(0, Math.min(100, Number(p.percent || 0)));
      const hl = (highlightIds.indexOf(it.id) >= 0 && Date.now() < highlightUntil) ? ' hl' : '';
      let acts = '';
      if (it.builtin) {
        acts = '<span class="deps-sub" style="color:#7dd3fc">随 APK 内置提供 · 无需下载</span>';
      } else if (p.running) {
        const btnTxt = p.phase === 'queued' ? '排队中…' : (p.phase === 'download' ? '下载中 ' + Number(p.percent || 0) + '%' : '安装中…');
        acts = '<button type="button" class="deps-btn" disabled>' + btnTxt + '</button>';
      } else {
        if (!it.installed) {
          acts += '<button type="button" class="deps-btn primary" data-deps-act="install" data-id="' + esc(it.id) + '">下载安装</button>';
        } else if (it.versionMismatch || it.integrity !== 'ok' || it.runtimeReady === false) {
          acts += '<button type="button" class="deps-btn warn" data-deps-act="install" data-id="' + esc(it.id) + '">修复 / 更新重装</button>';
          acts += '<button type="button" class="deps-btn danger" data-deps-act="uninstall" data-id="' + esc(it.id) + '">卸载</button>';
        } else {
          acts += '<button type="button" class="deps-btn" data-deps-act="verify" data-id="' + esc(it.id) + '">深度校验</button>';
          acts += '<button type="button" class="deps-btn danger" data-deps-act="uninstall" data-id="' + esc(it.id) + '">卸载</button>';
        }
      }
      const progHtml = (p.running || (p.phase === 'error' && p.error)) ? (
        '<div class="deps-prog-wrap"><div class="deps-prog-bar" style="width:' + pct + '%"></div></div>' +
        '<div class="deps-prog-msg"' + (p.error ? ' style="color:#f87171"' : '') + '>' + esc(p.error || p.message || '') + '</div>'
      ) : (p.phase === 'done' && p.message ? '<div class="deps-prog-msg" style="color:#4ade80">' + esc(p.message) + '</div>' : '');
      return '<div class="deps-card' + hl + '" data-deps-card="' + esc(it.id) + '" id="deps-card-' + esc(it.id) + '">' +
        '<div class="deps-card-head"><span class="deps-card-title">' + esc(it.name || it.id) + '</span>' + cardBadge(it) +
        '<span class="deps-ver">版本 ' + esc(it.installedVersion || it.version || '') + '</span></div>' +
        (it.subtitle ? '<div class="deps-sub">' + esc(it.subtitle) + '</div>' : '') +
        (it.description ? '<div class="deps-desc">' + esc(it.description) + '</div>' : '') +
        '<div class="deps-usedby">服务于：' + esc(it.usedByLabel || '') + '</div>' +
        (!it.builtin
          ? '<div class="deps-rt">安装包大小 ' + fmtMB(it.expectedSize) + ' MB' +
            (it.installed ? (' · 已安装文件 ' + fmtMB(it.installedSize) + ' MB') : '') +
            (it.integrity && it.integrity !== 'ok' && it.installed ? (' · 完整性：' + esc(it.integrity)) : '') + '</div>'
          : '') +
        (it.runtimeNote && !p.running ? '<div class="deps-rt">运行自检：' + esc(it.runtimeNote) + '</div>' : '') +
        progHtml +
        '<div class="deps-card-actions">' + acts + '</div>' +
        (it.expectedSha256 && !it.builtin ? '<div class="deps-sha">SHA-256: ' + esc(String(it.expectedSha256).slice(0, 24)) + '…</div>' : '') +
        '</div>';
    }).join('');

    body.innerHTML = html;

    if (highlightIds.length && Date.now() < highlightUntil) {
      setTimeout(() => {
        for (const id of highlightIds) {
          const c = document.getElementById('deps-card-' + id);
          if (c) { try { c.scrollIntoView({block: 'nearest', behavior: 'smooth'}); } catch (_) {} break; }
        }
      }, 80);
    }

    clearTimeout(pollTimer);
    if (anyRunning || (highlightIds.length && Date.now() < highlightUntil)) {
      pollTimer = setTimeout(() => { refresh(false); }, 800);
    }
  }

  async function refresh(force) {
    loading = true;
    try {
      const r = await Api.depsStatus(!!force);
      if (r && r.ok) st = r;
    } catch (e) {
      console.warn('deps status failed', e);
    } finally {
      loading = false;
      render();
    }
  }

  async function doInstall(id) {
    try {
      const r = await Api.depsInstall(id);
      if (!r || !r.ok) { Utils.toast((r && r.error) || '无法启动下载', 'err'); return; }
      if (r.state) st = r.state;
      Utils.toast('已开始下载（优先 GitHub 直连，不通自动切换中转，卡片上看线路和速度）');
      render();
      clearTimeout(pollTimer);
      pollTimer = setTimeout(() => refresh(false), 500);
    } catch (e) {
      Utils.toast('启动下载失败：' + (e.message || e), 'err');
    }
  }

  async function doUninstall(id) {
    if (!confirm('确定卸载该依赖包？卸载后相关功能会提示补全下载（可随时重新安装）。')) return;
    try {
      const r = await Api.depsUninstall(id);
      if (!r || !r.ok) { Utils.toast((r && r.error) || '卸载失败', 'err'); return; }
      Utils.toast('已卸载');
      await refresh(true);
    } catch (e) {
      Utils.toast('卸载失败：' + (e.message || e), 'err');
    }
  }

  function bind() {
    ensureStyle();
    const body = document.getElementById('fw-deps-body');
    if (body && !body.dataset.depsBound) {
      body.dataset.depsBound = '1';
      body.addEventListener('click', e => {
        const t = e.target;
        if (!t || !t.closest || t.disabled) return;
        const top = t.closest('[data-deps-top]');
        if (top) {
          const act = top.dataset.depsTop;
          (async () => {
            try {
              if (act === 'install_missing') {
                const r = await Api.depsInstallMissing();
                if (r && r.state) st = r.state;
                const q = (r && r.queued) || [];
                Utils.toast(q.length ? ('已加入下载队列：' + q.length + ' 个依赖包，自动直连/中转下载') : (r && r.queued && !r.queued.length ? '相关依赖已在安装中或已就绪' : '当前没有缺失的依赖包'));
                render();
                clearTimeout(pollTimer);
                pollTimer = setTimeout(() => refresh(false), 500);
              } else if (act === 'refresh_manifest') {
                top.disabled = true;
                const r = await Api.depsRefreshManifest();
                Utils.toast(r && r.manifestOk ? ('远端依赖清单已同步（' + (r.source || (r.state && r.state.remoteSource) || 'GitHub 直连') + '）') : ('使用内置清单（' + ((r && (r.manifestError || r.error)) || '离线') + '）'), r && r.manifestOk ? '' : 'warn');
                await refresh(true);
              } else if (act === 'recheck') {
                await refresh(true);
                Utils.toast('已重新检查所有依赖完整性');
              }
            } catch (err) {
              Utils.toast('操作失败：' + (err.message || err), 'err');
            }
          })();
          return;
        }
        const b = t.closest('[data-deps-act]');
        if (!b || b.disabled) return;
        const act = b.dataset.depsAct, id = b.dataset.id;
        if (act === 'install') doInstall(id);
        else if (act === 'uninstall') doUninstall(id);
        else if (act === 'verify') {
          b.disabled = true;
          Api.depsVerify(id).then(async r => {
            const it = r && r.item;
            if (it && it.installed && it.integrity === 'ok') Utils.toast('校验通过：' + (it.name || id) + ' 文件完整');
            else Utils.toast('校验发现问题：' + ((it && it.statusLabel) || '文件缺失或损坏') + '，可点修复', 'warn');
            await refresh(true);
          }).catch(err => Utils.toast('校验失败：' + (err.message || err), 'err'));
        }
      });
    }
  }

  /* 供其它模块在缺失依赖时调用：打开依赖中心、置顶并高亮定位对应依赖卡。 */
  function openHighlight(ids) {
    highlightIds = Array.isArray(ids) ? ids.map(String).filter(Boolean) : [];
    highlightUntil = Date.now() + 18000;
    try {
      if (typeof App !== 'undefined' && App.openModule) App.openModule('deps');
    } catch (_) {}
    bind();
    refresh(false);
    setTimeout(() => refresh(false), 450);
    try { if (typeof WinTiles !== 'undefined' && WinTiles.revealFromUserAction) WinTiles.revealFromUserAction('deps'); } catch (_) {}
  }

  return {init: bind, refresh, openHighlight};
})();
window.DepsCenter = DepsCenter;
