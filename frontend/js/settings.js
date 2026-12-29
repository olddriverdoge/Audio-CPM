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
    // 播放通道（web=内置播放 / system=外部系统播放器）与播放顺序模式（order/all/one/shuffle）分键存储。
    // 历史版本两者共用 ac2_play_mode 互相污染；此处优先读独立键，仅对历史遗留的 web/system 值做兼容。
    let v = Store.get(K.audioOutMode || 'ac3_audio_out_mode', null);
    if (v !== 'system' && v !== 'web') {
      const legacy = Store.get(K.playMode, null);
      v = (legacy === 'system' || legacy === 'web') ? legacy : 'web';
    }
    return v === 'system' ? 'system' : 'web';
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
