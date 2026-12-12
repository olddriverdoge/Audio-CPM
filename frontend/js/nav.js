/* ---------------- NavHub：统一的"返回上一级"契约 ----------------
 * 目的：手势（右滑返回）/ 硬件返回键 / 面包屑 / 快捷键 都只调 NavHub.back()，
 * 各模块内部再决定"上一级"是什么，并顺手把滚动与层级记忆写进去。
 *
 * 这样以后加手势不需要在每个模块里再写一遍导航和记忆；
 * 只要模块注册了 back/canBack，手势就自动对它生效。
 *
 * 选择规则：在所有"已打开且可返回"的模块里，取最上层（z-index 大）的那个；
 * z-index 相同按 priority（模块级兜底，列表页 0 / 浮窗 20~40）。
 */
const NavHub = (() => {
  const mods = [];

  function register(mod) {
    if (!mod || !mod.name || typeof mod.back !== 'function') return mod;
    const i = mods.findIndex(m => m.name === mod.name);
    const rec = Object.assign({priority: 0}, mod);
    if (i >= 0) mods[i] = rec; else mods.push(rec);
    return rec;
  }

  function isOpen(el) {
    if (!el) return false;
    if (el.classList && el.classList.contains('hidden')) return false;
    try {
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') return false;
    } catch (_) {}
    return true;
  }

  function zOf(el) {
    try {
      const z = parseInt(getComputedStyle(el).zIndex, 10);
      return isFinite(z) ? z : 0;
    } catch (_) { return 0; }
  }

  function candidates() {
    return mods.filter(m => {
      if (!isOpen(m.el)) return false;
      try { return m.canBack ? !!m.canBack() : true; } catch (_) { return false; }
    });
  }

  function top() {
    const list = candidates();
    if (!list.length) return null;
    list.sort((a, b) => (zOf(b.el) - zOf(a.el)) || ((b.priority || 0) - (a.priority || 0)));
    return list[0];
  }

  function canBack() { return !!top(); }

  /* 返回上一级。返回 true 表示有模块消费了这次返回（手势据此决定是否做位移动画）。 */
  function back() {
    const m = top();
    if (!m) return false;
    try { m.back(); } catch (_) {}
    return true;
  }

  return {register, back, canBack, top, list: () => mods.slice()};
})();
