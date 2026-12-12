/* ---------------- Memo：沉浸式记忆层 ----------------
 * 三件事，全部围绕"回到上次的位置"：
 *  1) 滚动位置：按 key 记住，进程内 + 落盘（跨重启），带 LRU 上限
 *  2) 视图快照：列表数据按 key 缓存在内存，浮窗重开时先画快照再静默刷新
 *     （大对象不进 localStorage，避免写放大）
 *  3) 视图参数：维度/子目录/标签页等小对象持久化，重开直接回到原层级
 *
 * 约定：key 用 '模块:层级:标识'，例如 'browse:/sdcard/Music'、'lib:groups:album'。
 */
const Memo = (() => {
  const SKEY = 'ac3_memo_v1';
  const MAX_SCROLL = 160;
  const MAX_DATA = 48;

  const data = new Map();      // 视图快照（仅内存）
  const scroll = new Map();    // key -> scrollTop（内存镜像）
  const persisting = new Set();// 正在被真实滚动改写的 key，防止 restore 写回旧值
  let stored = null;           // 落盘的 {scroll: {...}, views: {...}}
  let flushTimer = 0;
  let booting = true;

  function boot() {
    if (stored) return stored;
    try {
      stored = Store.get(SKEY, null) || {};
    } catch (_) { stored = {}; }
    if (!stored || typeof stored !== 'object' || Array.isArray(stored)) stored = {};
    if (!stored.scroll || typeof stored.scroll !== 'object') stored.scroll = {};
    if (!stored.views || typeof stored.views !== 'object') stored.views = {};
    for (const k of Object.keys(stored.scroll)) scroll.set(k, Number(stored.scroll[k]) || 0);
    booting = false;
    return stored;
  }

  function flush() {
    flushTimer = 0;
    const st = boot();
    // 只保留最近 MAX_SCROLL 个 key（对象属性顺序即插入顺序）
    const keys = Object.keys(st.scroll);
    if (keys.length > MAX_SCROLL) {
      for (const k of keys.slice(0, keys.length - MAX_SCROLL)) delete st.scroll[k];
    }
    try { Store.set(SKEY, st); } catch (_) {}
  }
  function flushSoon() {
    if (flushTimer) return;
    flushTimer = setTimeout(flush, 420);
  }

  const keyOf = k => (typeof k === 'function' ? String(k() || '') : String(k || ''));

  /* ---- 快照 ---- */
  function get(k) {
    const key = keyOf(k);
    if (!key || !data.has(key)) return null;
    const v = data.get(key);
    data.delete(key); data.set(key, v);   // LRU：命中即置尾
    return v;
  }
  function set(k, v) {
    const key = keyOf(k);
    if (!key) return v;
    data.delete(key); data.set(key, v);
    if (data.size > MAX_DATA) data.delete(data.keys().next().value);
    return v;
  }
  function drop(k) { data.delete(keyOf(k)); }

  /* ---- 滚动 ---- */
  function saveScroll(k, top) {
    const key = keyOf(k);
    if (!key) return;
    const v = Math.max(0, Math.round(Number(top) || 0));
    scroll.set(key, v);
    boot().scroll[key] = v;
    flushSoon();
  }
  function scrollTop(k) {
    const key = keyOf(k);
    if (!key) return 0;
    if (scroll.has(key)) return scroll.get(key);
    return Number(boot().scroll[key]) || 0;
  }

  /* 绑定真实滚动：只在用户滚动时记录，程序性赋值（restore）不写回。 */
  function bindScroll(el, k, opts) {
    if (!el) return () => {};
    let raf = 0;
    const onScroll = () => {
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        if (booting) return;
        saveScroll(k, el.scrollTop);
      });
    };
    el.addEventListener('scroll', onScroll, {passive: true});
    if (opts && opts.now) onScroll();
    return () => el.removeEventListener('scroll', onScroll);
  }

  /* 恢复滚动：内容刚 innerHTML 完时高度可能还没定，双帧后再落一次。
     用户在这个间隙已经开始滚了就尊重用户，不再覆盖。 */
  function restoreScroll(el, k, extraDelay) {
    if (!el) return 0;
    const key = keyOf(k);
    const target = scrollTop(key);
    if (!key) return 0;
    if (!target) { el.scrollTop = 0; return 0; }
    el.scrollTop = target;
    const fix = () => {
      if (Math.abs(el.scrollTop - target) > 2) el.scrollTop = target;
    };
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(fix);
      requestAnimationFrame(() => requestAnimationFrame(fix));
    }
    if (extraDelay) setTimeout(fix, extraDelay);
    return target;
  }

  /* ---- 视图参数（小对象持久化） ---- */
  function view(k, dflt) {
    const key = keyOf(k);
    const st = boot();
    const v = st.views[key];
    if (v && typeof v === 'object') return Object.assign({}, dflt || {}, v);
    return dflt ? Object.assign({}, dflt) : null;
  }
  function setView(k, obj) {
    const key = keyOf(k);
    if (!key) return;
    const st = boot();
    st.views[key] = Object.assign({}, obj || {});
    flushSoon();
  }

  return {get, set, drop, saveScroll, scrollTop, bindScroll, restoreScroll, view, setView, flush};
})();
