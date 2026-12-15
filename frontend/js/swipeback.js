/* ---------------- SwipeBack：右滑"返回深度"手势 ----------------
 * 在容器上识别右滑（手指右移、横向明显大于纵向），按位移进档：
 *   未过第一档阈值 → 松手取消
 *   过第 N 档阈值    → 松手执行 NavHub.levels()[N-1]
 * 每跨一档（进档或回滑降档）震动一次，屏幕顶部给出档位文案。
 *
 * 档位阈值以容器宽度为基准（默认 18% 一档，最小 52px），
 * 所以三档大约是 18% / 36% / 54% 屏宽。
 *
 * 约定：execute 只走 NavHub 的档位动作，不直接改视图状态，
 * 保证手势 / 面包屑 / 系统返回键共用同一份导航与记忆。
 *
 * 参数：
 *   levels     返回当前档位数组的函数（默认 () => NavHub.levels()）
 *   onBack     兼容旧用法：不传 levels 时的单档回调
 *   stepRatio  每档占容器宽度的比例（默认 0.18）
 *   slope      横/纵比（默认 1.35）
 *   deadzone   判定"有位移"的最小距离（默认 12）
 *   ignore     起手忽略的子元素
 *   haptic     跨档震动（默认 true）
 *   hint       顶部档位提示（默认 true）
 *   move       内容跟手位移（默认 true）
 */
const SwipeBack = (() => {
  let hintEl = null;
  let hintTimer = 0;

  function haptic(ms) {
    const d = ms || 12;
    try {
      if (window.AudioCpmHost && typeof window.AudioCpmHost.haptic === 'function') {
        window.AudioCpmHost.haptic(d);
        return;
      }
    } catch (_) {}
    try { if (navigator.vibrate) navigator.vibrate(d); } catch (_) {}
  }

  function showHint(label, level, total) {
    if (!hintEl) {
      hintEl = document.createElement('div');
      hintEl.id = 'ac2-swipe-hint';
      hintEl.className = 'ac2-swipe-hint';
      document.body.appendChild(hintEl);
    }
    const dots = total > 1
      ? '<i class="ac2-swipe-dots">' + Array.from({length: total}, (_, i) =>
          '<b class="' + (i < level ? 'on' : '') + '"></b>').join('') + '</i>'
      : '';
    hintEl.innerHTML = '<span>' + label + '</span>' + dots;
    hintEl.classList.add('show');
    clearTimeout(hintTimer);
  }

  function hideHint(delay) {
    clearTimeout(hintTimer);
    hintTimer = setTimeout(() => {
      if (hintEl) hintEl.classList.remove('show');
    }, delay || 0);
  }

  function bind(el, opts) {
    if (!el) return () => {};
    const o = Object.assign({
      levels: null, onBack: null, stepRatio: 0.18, slope: 1.35, deadzone: 12,
      ignore: 'input, button, select, textarea, a', haptic: true, hint: true, move: true
    }, opts || {});
    let sw = null;
    let suppressClickUntil = 0;

    const getLevels = () => {
      if (typeof o.levels === 'function') {
        try { return o.levels() || []; } catch (_) { return []; }
      }
      return o.onBack ? [{key: 'back', label: '返回', run: o.onBack}] : [];
    };

    const down = e => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      if (o.ignore && e.target.closest && e.target.closest(o.ignore)) return;
      sw = {id: e.pointerId, x: e.clientX, y: e.clientY, dx: 0, locked: false, level: 0, lv: []};
    };

    const move = e => {
      if (!sw || sw.id !== e.pointerId) return;
      const dx = e.clientX - sw.x, dy = e.clientY - sw.y;
      sw.dx = dx;
      if (!sw.locked) {
        if (Math.abs(dx) <= o.deadzone || Math.abs(dx) <= Math.abs(dy) * o.slope) return;
        sw.locked = true;
        sw.lv = getLevels();
        if (!sw.lv.length) { sw.locked = false; return; }
        if (e.cancelable) e.preventDefault();
        try { el.setPointerCapture(e.pointerId); } catch (_) {}
        if (o.hint) showHint('松手取消', 0, sw.lv.length);
      }
      if (!sw.locked) return;
      if (e.cancelable) e.preventDefault();

      const w = el.clientWidth || el.getBoundingClientRect().width ||
                parseFloat(el.style.width) || (window.innerWidth || 360) * 0.6;
      /* 档位门槛按动作类型区分：返回 18%，退出组件 28%（避免轻滑就把整个浮窗关掉），退出 18% */
      const RATIO = {back: 0.18, exit: 0.28, app: 0.18};
      let acc = 0, lv = 0;
      for (let i = 0; i < sw.lv.length; i++) {
        if (o.threshold) { acc += o.threshold; }                 // 兼容旧参数：每档等宽
        else { acc += Math.max(52, w * (RATIO[sw.lv[i].key] || o.stepRatio)); }
        if (dx >= acc) lv = i + 1; else break;
      }

      if (lv !== sw.level) {
        const prev = sw.level;
        sw.level = lv;
        /* 跨档反馈：进档 12ms；从档位回滑到 0 用 8ms，区分"退回取消" */
        if (o.haptic && lv > 0) haptic(12);
        else if (o.haptic && lv === 0 && prev > 0) haptic(8);
        if (o.hint) {
          showHint(lv > 0 ? sw.lv[lv - 1].label : '松手取消', lv, sw.lv.length);
        }
      }
      if (o.move) {
        el.style.transition = 'none';
        el.style.transform = 'translateX(' + Math.min(dx * 0.4, 150) + 'px)';
      }
    };

    const reset = () => {
      if (o.move) {
        el.style.transition = 'transform .18s ease-out';
        el.style.transform = '';
      }
      if (o.hint) hideHint(120);
      sw = null;
    };

    const up = e => {
      if (!sw || sw.id !== e.pointerId) { sw = null; return; }
      const s = sw;
      const lv = s.level;
      sw = null;
      if (!s.locked) return;
      reset();
      if (lv > 0 && s.lv[lv - 1]) {
        suppressClickUntil = Date.now() + 450;   // 横滑那一下不算点击
        try { s.lv[lv - 1].run(); } catch (_) {}
      }
    };

    const cancel = () => { if (sw) reset(); };

    /* 捕获阶段吞掉横滑后的 click，避免"滑完顺手打开了第一行" */
    const swallow = e => {
      if (Date.now() < suppressClickUntil) {
        e.preventDefault();
        e.stopPropagation();
      }
    };

    el.addEventListener('pointerdown', down, {passive: true});
    el.addEventListener('pointermove', move, {passive: false});
    el.addEventListener('pointerup', up);
    el.addEventListener('pointercancel', cancel);
    el.addEventListener('click', swallow, true);

    return function unbind() {
      el.removeEventListener('pointerdown', down);
      el.removeEventListener('pointermove', move);
      el.removeEventListener('pointerup', up);
      el.removeEventListener('pointercancel', cancel);
      el.removeEventListener('click', swallow, true);
    };
  }

  return {bind};
})();
