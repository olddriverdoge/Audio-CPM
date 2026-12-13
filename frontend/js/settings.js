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
      const status = document.getElementById('fx-status');
      const badge = document.getElementById('fx-badge');
      const paintFx = () => {
        const o = CoverFx.options();
        if (on) on.checked = !!o.on;
        if (tier) tier.value = o.tier || 'standard';
        if (maxPx) maxPx.value = String(o.maxPx || 720);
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
