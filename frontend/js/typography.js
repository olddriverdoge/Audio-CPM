/* ---------------- Typography（列表字号自适应） ----------------
 * 问题：列表行里原来并存四套字号/字体——文件名继承 body 14px 无衬线、
 * 大小/时间 11px 等宽、自定义列 11px 继承字体、表头 12px。14 ↔ 11 的断层
 * 加上字体族跳变，同一行看起来像东拼西凑。
 *
 * 做法：把"行高"当成唯一自变量。行高定了，字号、缩略图、等宽列宽全部按
 * 比例推出来，用 CSS 变量下发；CSS 只负责消费，不再各写一套 px。
 * 好处：
 *   1) 字号天然成阶梯（name > meta > head），不会再有断层；
 *   2) 窄屏 / 横屏只改行高一个数，其余自动跟随，不会出现"名字缩小了、元数据还那么大";
 *   3) 用户换密度档位时，列宽一起变，时间列不会被文字撑破。
 *
 * 字体族仍按语义区分：数字列（大小/时间）用等宽便于纵向对齐，文本列用无衬线。
 * 字号统一之后，这种区分是"有意的排版"，而不是"两个模块拼起来"。
 */
const Typography = (() => {
  /* 档位：行高（px）。用户只选这一维，其余全是推导值。 */
  const DENSITIES = { compact: 44, standard: 52, large: 60, xlarge: 68 };
  const ORDER = ['compact', 'standard', 'large', 'xlarge'];
  const LABELS = { compact: '紧凑', standard: '标准', large: '宽松', xlarge: '超大' };

  const clamp = (lo, v, hi) => Math.min(hi, Math.max(lo, v));
  const r2 = n => Math.round(n * 100) / 100;

  /* 纯函数：行高 → 全套尺寸。无副作用，便于单测。 */
  function compute(rowH) {
    const h = clamp(34, Number(rowH) || DENSITIES.standard, 96);
    // 字号三个层级：比例系数按 52px 行高标定（14.56 / 12.38 / 12.22）
    const name = clamp(13.0, h * 0.280, 18.0);
    const meta = clamp(11.0, h * 0.238, 15.0);
    const head = clamp(10.5, h * 0.235, 13.5);
    const tile = clamp(11.0, h * 0.235, 14.0);
    const thumb = clamp(24.0, h * 0.650, 44.0);
    /* 等宽列宽按字符数推（等宽字体单字符宽约 0.6em）：
       修改时间固定 16 字符（YYYY-MM-DD HH:MM），大小最长 9 字符（1023.9 MB），5.6 留 3% 余量防四舍五入。 */
    const wSize = Math.round(meta * 5.6);
    const wMtime = Math.round(meta * 9.6) + 6;
    const wCol = Math.round(meta * 8.4);
    const wColMax = Math.round(meta * 13.6);
    return {
      row: r2(h), name: r2(name), meta: r2(meta), head: r2(head),
      tile: r2(tile), thumb: r2(thumb),
      wSize: wSize, wMtime: wMtime, wCol: wCol, wColMax: wColMax
    };
  }

  /* 视口收窄时的整体收缩系数：只影响推导出的行高，不写死在 CSS 媒体查询里，
     避免"媒体查询改了行高、字号变量还是旧值"的错位。 */
  function viewportFactor(w, h) {
    let f = 1;
    if (w <= 360) f *= 0.85;
    else if (w <= 430) f *= 0.93;
    if (w > 0 && h > 0 && h <= 520 && w > h) f *= 0.82;   // 横屏矮视口
    return f;
  }

  function densityName() {
    const v = String((typeof Store !== 'undefined' ? Store.get(K.rowDensity, 'standard') : 'standard') || '');
    return DENSITIES[v] ? v : 'standard';
  }

  function effectiveRow() {
    const base = DENSITIES[densityName()];
    let f = 1;
    try {
      f = viewportFactor(window.innerWidth || 0, window.innerHeight || 0);
    } catch (_) {}
    return base * f;
  }

  function apply() {
    const t = compute(effectiveRow());
    const root = document.documentElement;
    if (!root) return t;
    const set = (k, v) => root.style.setProperty(k, v);
    set('--row-h', t.row + 'px');
    set('--fs-list-name', t.name + 'px');
    set('--fs-list-meta', t.meta + 'px');
    set('--fs-list-head', t.head + 'px');
    set('--fs-tile', t.tile + 'px');
    set('--thumb', t.thumb + 'px');
    set('--w-size', t.wSize + 'px');
    set('--w-mtime', t.wMtime + 'px');
    set('--w-col', t.wCol + 'px');
    set('--w-col-max', t.wColMax + 'px');
    try { document.body.dataset.rowDensity = densityName(); } catch (_) {}
    return t;
  }

  function setDensity(name) {
    const v = DENSITIES[name] ? name : 'standard';
    try { Store.set(K.rowDensity, v); } catch (_) {}
    return apply();
  }

  let resizeTimer = 0;
  function init() {
    apply();
    window.addEventListener('resize', () => {
      if (resizeTimer) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => { resizeTimer = 0; apply(); }, 160);
    });
    window.addEventListener('orientationchange', () => {
      setTimeout(apply, 240);
    });
  }

  return { init, apply, setDensity, densityName, effectiveRow,
           compute, viewportFactor, DENSITIES, ORDER, LABELS };
})();
