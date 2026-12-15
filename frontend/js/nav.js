/* ---------------- NavHub：统一"返回深度"契约 ----------------
 * 三档模型（手势和系统返回键共用）：
 *   档 1  back  组件内返回一层（组内→分组层、子目录→上级目录）
 *   档 2  exit  退出组件（关闭当前浮窗）
 *   档 3  app   退出 App
 *
 * 档位按"当前实际还能退多少"动态生成：
 *   曲库组内   → [返回分组, 关闭曲库, 退出]
 *   曲库搜索层 → [关闭曲库, 退出]
 *   无浮窗、在子目录 → [返回上级, 退出]
 *   已无处可退 → [退出]
 *
 * 手势（swipeback.js）滑动中按位移进档并震动，松手执行所在档；
 * 系统返回键没有位移，所以每次按键消费一档（NavHub.step）。
 */
const NavHub = (() => {
  const mods = [];

  function register(mod) {
    if (!mod || !mod.name || typeof mod.back !== 'function') return mod;
    const i = mods.findIndex(m => m.name === mod.name);
    const rec = Object.assign({priority: 0, title: ''}, mod);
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

  function sortTop(list) {
    return list.sort((a, b) => (zOf(b.el) - zOf(a.el)) || ((b.priority || 0) - (a.priority || 0)))[0] || null;
  }

  /* 最上层的"组件型"模块（注册了 exit 的浮窗）。它决定当前栈顶，
     底层主视图不能越级抢返回：曲库开着的时候按返回不该去退文件浏览的目录。 */
  function topLayer() {
    return sortTop(mods.filter(m => m.el !== document.body && isOpen(m.el) && typeof m.exit === 'function'));
  }

  /* 能退一层的目标：栈顶组件可退就用它；栈顶组件不可退则没有档1（直接关闭它）。
     没有组件型浮窗时，才轮到主视图（文件浏览）。 */
  function backTarget() {
    const tl = topLayer();
    if (tl) {
      try { return (tl.canBack ? !!tl.canBack() : true) ? tl : null; } catch (_) { return null; }
    }
    return sortTop(mods.filter(m => {
      if (!isOpen(m.el)) return false;
      try { return m.canBack ? !!m.canBack() : true; } catch (_) { return false; }
    }));
  }

  /* 能被"关闭"的组件：栈顶的组件型浮窗 */
  function exitTarget() { return topLayer(); }

  function exitApp() {
    try {
      if (window.AudioCpmHost && typeof window.AudioCpmHost.finishApp === 'function') {
        window.AudioCpmHost.finishApp();
        return true;
      }
    } catch (_) {}
    try { window.close(); } catch (_) {}
    return false;
  }

  /* 当前可用档位，从浅到深 */
  function labelOf(mod, key, fallback) {
    const v = mod && mod[key];
    try { return (typeof v === 'function' ? v() : v) || fallback; } catch (_) { return fallback; }
  }

  function levels() {
    const out = [];
    const b = backTarget();
    if (b) out.push({key: 'back', label: labelOf(b, 'label', '返回'), run: () => b.back()});
    const e = exitTarget();
    if (e) out.push({key: 'exit', label: labelOf(e, 'exitLabel', '关闭' + (e.title || '')), run: () => e.exit()});
    out.push({key: 'app', label: '退出', run: () => exitApp()});
    return out;
  }

  function canBack() { return !!backTarget() || !!exitTarget(); }

  /* 退一档（旧调用方与单次返回键）。true = 还有后续层级 */
  function back() {
    const b = backTarget();
    if (b) { try { b.back(); } catch (_) {} return true; }
    const e = exitTarget();
    if (e) { try { e.exit(); } catch (_) {} return true; }
    return false;
  }

  /* 系统返回键：消费一档。'1' = 还在 App，'0' = 该退出了 */
  function step() {
    const b = backTarget();
    if (b) { try { b.back(); } catch (_) {} return 1; }
    const e = exitTarget();
    if (e) { try { e.exit(); } catch (_) {} return 1; }
    return 0;
  }

  function top() { return backTarget() || exitTarget(); }

  return {register, back, step, canBack, levels, top, exitApp, list: () => mods.slice()};
})();
