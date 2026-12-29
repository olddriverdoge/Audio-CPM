/* ---------------- PlayMgr ---------------- */
const PlayMgr = (() => {
  let list = Store.get(K.played, []);
  if (!Array.isArray(list)) list = [];
  const set = new Set(list);

  function persist() { Store.set(K.played, list.slice(0, 200)); }
  function markPlayed(p) {
    if (!p) return;
    list = [p].concat(list.filter(x => x !== p)).slice(0, 200);
    set.add(p);
    persist();
  }
  function isPlayed(p) { return set.has(p); }
  function countIn(paths) {
    let n = 0;
    for (const p of paths) if (set.has(p)) n++;
    return n;
  }
  async function playExternal(path) {
    if (!path) return;
    /* 单一输出通道：交给系统播放器前，先停掉内部两路（网页 <audio> + 原生 ExoPlayer），
       否则会变成三方同时出声。 */
    try { if (typeof Player !== 'undefined' && Player.pause) Player.pause(); } catch (_) {}
    try { await Api.playbackStop(); } catch (_) {}
    try {
      const r = await Api.play(path, Settings.playerPkg(), Settings.playerActivity());
      if (r.status === 'ok') {
        Utils.toast('已发送播放请求');
        markPlayed(path);
        App.onPlayed(path);
      } else if (r.status === 'blocked') {
        Utils.toast('该文件不在公共存储，系统播放器无法访问', 'warn');
        Utils.log('warn', '播放被阻止（非公共存储）: ' + path);
      } else {
        Utils.toast('播放失败: ' + (r.message || '未知错误'), 'err');
        Utils.log('err', '播放失败: ' + (r.message || ''));
      }
    } catch (e) {
      Utils.toast('播放失败: ' + e.message, 'err');
    }
  }
  async function play(path, startRatio, opts) {
    if (!path) return;
    if (Settings.playMode() === 'system') return playExternal(path);
    opts = opts || {};
    if (Array.isArray(opts.contextPaths) && opts.contextPaths.length && typeof App !== 'undefined' && App.setSessionQueue) {
      App.setSessionQueue(opts.contextPaths);
    }
    const same = Player.current && (Player.samePath ? Player.samePath(Player.current, path) : Player.current === path);
    // quiet 静默模式（自动切下一首 / 风格挑歌连播）绝不把同曲自动重播变成暂停
    if (same && !startRatio && !opts.quiet) { Player.toggle(); return; }
    try {
      await Player.open(path, startRatio, opts);
      markPlayed(path);
      App.onPlayed(path, opts);
    } catch (e) {
      Utils.toast('播放失败: ' + e.message, 'err');
    }
  }
  return {play, playExternal, markPlayed, isPlayed, countIn, all: () => list.slice()};
})();
