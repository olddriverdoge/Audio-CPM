/* ---------------- Settings（播放器配置） ---------------- */
const Settings = (() => {
  const DEFAULT_PKG = 'com.maxmpz.audioplayer';

  function playerPkg() {
    const v = Store.get(K.playerPkg, null);
    if (v === null || v === undefined) return DEFAULT_PKG;
    return String(v || '').trim();
  }
  function playerActivity() {
    return String(Store.get(K.playerAct, '') || '').trim();
  }
  function playMode() {
    return Store.get(K.playMode, 'web') === 'system' ? 'system' : 'web';
  }
  function hint(msg) {
    const el = document.getElementById('cfg-hint');
    if (el) el.textContent = msg || '';
  }
  function open() {
    if (typeof BackgroundKeeper !== 'undefined') BackgroundKeeper.refresh();
    const cs = document.getElementById('cols-sheet');
    if (cs) cs.classList.add('hidden');
    const ps = document.getElementById('player-sheet');
    if (ps) ps.classList.remove('hidden');
    document.getElementById('sheet-overlay').classList.remove('hidden');
  }
  function close() {
    document.getElementById('sheet-overlay').classList.add('hidden');
  }
  function save() {
    // 这里只负责关闭设置页；播放器配置在「音频输出」模块内保存
    close();
  }
  function reset() {}
  function init() {
    document.getElementById('btn-player-cfg').onclick = open;
    document.getElementById('cfg-save').onclick = save;
    document.getElementById('cfg-cancel').onclick = close;
    const rst = document.getElementById('cfg-reset');
    if (rst) rst.onclick = reset;
    const lang = document.getElementById('lang-select');
    if (lang && typeof I18n !== 'undefined') {
      lang.value = I18n.mode;
      lang.onchange = () => I18n.setLocale(lang.value);
    }
    /* 列表字号档位：只存一个档位名，字号/行高/列宽由 Typography 推导 */
    const den = document.getElementById('row-density');
    if (den && typeof Typography !== 'undefined') {
      den.value = Typography.densityName();
      den.onchange = () => {
        Typography.setDensity(den.value);
        hint('列表字号已切换：' + (Typography.LABELS[den.value] || den.value));
      };
    }
    /* ---------------- 封面动效 ---------------- */
    if (typeof CoverFx !== 'undefined') {
      const on = document.getElementById('fx-on');
      const tier = document.getElementById('fx-tier');
      const maxPx = document.getElementById('fx-max');
      const shimmer = document.getElementById('fx-shimmer');
      const status = document.getElementById('fx-status');
      const badge = document.getElementById('fx-badge');
      const paintFx = () => {
        const o = CoverFx.options();
        if (on) on.checked = !!o.on;
        if (tier) tier.value = o.tier || 'standard';
        if (maxPx) maxPx.value = String(o.maxPx || 720);
        if (shimmer) shimmer.checked = o.shimmer !== false;
        if (badge) badge.textContent = o.on ? '已开启' : '默认关闭';
      };
      const refreshStats = async (suffix) => {
        const st = await CoverFx.stats();
        if (!status) return;
        if (!st) { status.textContent = '统计读取失败'; return; }
        status.textContent = (CoverFx.options().on ? '已开启' : '默认关闭') +
          ' · 已缓存 ' + (st.active || 0) + ' 张 / ' + (st.mb || 0) + 'MB' +
          ' · 上限 ' + (st.limit_mb || 300) + 'MB' +
          (st.skipped_albums ? ' · ' + st.skipped_albums + ' 张专辑已标记不动效' : '') +
          (suffix || '');
      };
      paintFx();
      refreshStats();
      if (on) on.onchange = () => {
        CoverFx.setOptions({on: !!on.checked});
        paintFx(); refreshStats();
        hint(on.checked ? '动态封面已开启：只在播放中且界面可见时运行' : '动态封面已关闭');
      };
      if (tier) tier.onchange = () => { CoverFx.setOptions({tier: tier.value}); paintFx(); };
      if (shimmer) shimmer.onchange = () => {
        CoverFx.setOptions({shimmer: !!shimmer.checked});
        paintFx();
        hint(shimmer.checked ? '微光层已开启：封面高光会自己流动闪烁' : '微光层已关闭：封面完全静止，只剩光场与元素');
      };
      if (maxPx) maxPx.onchange = () => {
        CoverFx.setOptions({maxPx: parseInt(maxPx.value, 10) || 720});
        hint('超过 ' + maxPx.value + 'px 的封面会先降采样再计算');
        paintFx();
      };
      /* 状态必须显示在本区块里：Settings.hint() 写的是音频输出面板的 #cfg-hint，
         在设置页看不见，点了就像"没反应"。 */
      const say = msg => { if (status) status.textContent = msg; };
      const cp = document.getElementById('fx-compute');
      if (cp) cp.onclick = async () => {
        const cur = CoverFx.current();
        say('正在计算…（' + (cur.path ? Utils.basename(cur.path) : '未播放') + '）');
        cp.disabled = true;
        const d = await CoverFx.force();
        cp.disabled = false;
        if (!d) { say('请求失败：后端没有响应'); return; }
        if (d.error === 'no_track') { say('没有正在播放的曲目；先播一首再点计算'); return; }
        if (d.error === 'unsupported_source') { say('WebDAV 曲目暂不支持动效'); return; }
        if (d.error === 'no_cover') { say('这首没有内嵌封面（AIFF/WAV 常见），无法生成动效'); return; }
        if (d.error === 'request_failed') { say('请求超时或被中断，稍后再试'); return; }
        if (!d.ok) { say('生成失败：' + (d.error || 'unknown')); return; }
        if (!d.mode || d.mode === 'none') { say('已跳过：这张专辑被标记为无需动效'); return; }
        await refreshStats(' · 已生成 ' + d.mode + (d.cached ? '（缓存命中）' : '') +
            (d.params && d.params.period ? ' · ' + d.params.period + 's' : ''));
      };
      /* ---------- 元素库管理 ---------- */
      if (typeof FxLib !== 'undefined') {
        const elems = document.getElementById('fx-elems');
        const cnt = document.getElementById('fx-elem-count');
        const shapeSel = document.getElementById('fxc-shape');
        const sceneSel = document.getElementById('fxc-scene');
        const motionSel = document.getElementById('fxc-motion');
        const listEl = document.getElementById('fxc-list');
        if (shapeSel) {
          shapeSel.innerHTML = FxLib.builtinIds().map(id =>
            '<option value="' + id + '">' + Utils.escapeHtml(FxLib.labelOf(id)) + '</option>').join('');
        }
        if (sceneSel) {
          sceneSel.innerHTML = '<option value="any">全部场景</option>' +
            FxLib.SCENES.map(t => '<option value="' + t + '">' + t + '</option>').join('');
        }
        const paintLib = () => {
          if (elems) {
            elems.innerHTML = FxLib.builtinIds().map(id =>
              '<button type="button" class="fx-elem ' + (FxLib.isOn(id) ? 'on' : 'off') +
              '" data-el="' + id + '">' + Utils.escapeHtml(FxLib.labelOf(id)) + '</button>').join('');
            elems.querySelectorAll('.fx-elem').forEach(b => {
              b.onclick = () => {
                const on = !FxLib.isOn(b.dataset.el);
                FxLib.setOn(b.dataset.el, on);
                paintLib();
                if (typeof CoverFx !== 'undefined') CoverFx.reload();
              };
            });
          }
          const total = FxLib.builtinIds().length + FxLib.custom.length;
          const on = FxLib.builtinIds().filter(FxLib.isOn).length +
            FxLib.custom.filter(c => FxLib.customOn(c)).length;
          if (cnt) cnt.textContent = '已启用 ' + on + ' / ' + total + ' 种';
          if (listEl) {
            listEl.innerHTML = FxLib.custom.map(c =>
              '<div class="fx-custom-item"><b>' + Utils.escapeHtml(c.name) + '</b>' +
              '<span>' + Utils.escapeHtml(FxLib.labelOf(c.shape)) + ' · ' + c.motion +
              ' · ' + (c.scenes.indexOf('any') >= 0 ? '全部场景' : c.scenes.join('/')) + '</span>' +
              '<button type="button" class="small" data-del="' + c.id + '">删除</button></div>').join('') ||
              '<div class="hint">还没有自定义元素</div>';
            listEl.querySelectorAll('[data-del]').forEach(b => {
              b.onclick = () => {
                FxLib.removeCustom(b.dataset.del);
                paintLib();
                if (typeof CoverFx !== 'undefined') CoverFx.reload();
              };
            });
          }
        };
        paintLib();
        const addBtn = document.getElementById('fxc-add');
        if (addBtn) addBtn.onclick = () => {
          const nameEl = document.getElementById('fxc-name');
          const colorEl = document.getElementById('fxc-color');
          const sizeEl = document.getElementById('fxc-size');
          const scenes = sceneSel && sceneSel.value !== 'any' ? [sceneSel.value] : ['any'];
          const c = FxLib.addCustom({
            name: (nameEl && nameEl.value) || (shapeSel ? FxLib.labelOf(shapeSel.value) : '自定义'),
            shape: shapeSel ? shapeSel.value : 'petal',
            motion: motionSel ? motionSel.value : undefined,
            color: colorEl ? colorEl.value : '#ffd9a0',
            size: sizeEl ? parseFloat(sizeEl.value) : 0.032,
            scenes
          });
          if (nameEl) nameEl.value = '';
          paintLib();
          const cand = FxLib.candidatesFor((CoverFx.current().scene || '').split('/')[0] || 'minimal');
          say('已添加「' + c.name + '」，进入候选池' +
              (cand.some(x => x.id === c.id) ? '（当前场景可用）' : '（当前场景不匹配，换到 ' + c.scenes.join('/') + ' 场景才会出现）'));
          if (typeof CoverFx !== 'undefined') CoverFx.reload();
        };
        document.addEventListener('ac2:fxlib', paintLib);
      }

      /* VFX 管理与参数面板已搬到「播放管理 → VFX」（vfxpanel.js），这里只保留添加自定义元素 */
      const sk = document.getElementById('fx-skip');
      if (sk) sk.onclick = async () => {
        const album = (Player && Player.meta && Player.meta.album) || '';
        if (!album) { say('当前曲目没有专辑标签，无法按专辑标记'); return; }
        await CoverFx.skipAlbum(album, true);
        say('已标记《' + album + '》不动效；恢复需清除缓存');
        refreshStats();
      };
      const cl = document.getElementById('fx-clear');
      if (cl) cl.onclick = async () => {
        const r = await CoverFx.clearCache('all');
        say('动效缓存已清除' + (r && r.removed ? '（' + r.removed + ' 张）' : ''));
        refreshStats();
      };
    }

    const langLink = document.getElementById('lang-hint-open');    if (langLink) {
      langLink.addEventListener('click', e => {
        const b = window.AudioCpmNative;
        if (!b || typeof b.openExternalUrl !== 'function') return;
        e.preventDefault();
        try {
          const r = JSON.parse(b.openExternalUrl(langLink.href) || '{}');
          if (!r.ok) Utils.toast(I18n.tr('无法打开浏览器，请手动访问 ') + langLink.href, 'warn');
        } catch (_) {
          Utils.toast(I18n.tr('无法打开浏览器，请手动访问 ') + langLink.href, 'warn');
        }
      });
    }
    document.getElementById('sheet-overlay').addEventListener('click', e => {
      if (e.target.id === 'sheet-overlay') close();
    });
  }
  return {init, open, close, save, playerPkg, playerActivity, playMode};
})();
