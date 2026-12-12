/* ---------------- SwipeBack：右滑返回手势 ----------------
 * 只做一件事：在容器上识别"从右往左滑"（手指左移超过阈值、横向明显大于纵向），
 * 触发 onBack。纵向滚动优先，不会被抢；未达阈值不触发，避免误返回。
 *
 * 约定：onBack 里不要直接改视图状态，走 NavHub.back() 或模块自己的 back()。
 * 这样手势和按钮/面包屑共用同一份导航与记忆逻辑，不会出现"手势返回丢位置"。
 *
 * 参数：
 *   threshold  触发距离（px，默认 56）
 *   slope      横/纵比（默认 1.35，越大越不容易被斜滑误触）
 *   deadzone   判定"有位移"的最小距离（默认 12）
 *   ignore     忽略这些子元素上起手（如按钮、输入框、表头）
 *   onBack     触发回调
 */
const SwipeBack = (() => {
  function bind(el, opts) {
    if (!el) return () => {};
    const o = Object.assign({
      threshold: 56, slope: 1.35, deadzone: 12, ignore: 'input, button, select, textarea, a', onBack: null
    }, opts || {});
    let sw = null;
    let suppressClickUntil = 0;

    const down = e => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      if (o.ignore && e.target.closest && e.target.closest(o.ignore)) return;
      sw = {id: e.pointerId, x: e.clientX, y: e.clientY, captured: false};
    };
    const move = e => {
      if (!sw || sw.id !== e.pointerId) return;
      const dx = e.clientX - sw.x, dy = e.clientY - sw.y;
      if (Math.abs(dx) > o.threshold && Math.abs(dx) > Math.abs(dy) * o.slope) {
        if (e.cancelable) e.preventDefault();
        if (!sw.captured) {
          sw.captured = true;
          try { el.setPointerCapture(e.pointerId); } catch (_) {}
        }
      }
    };
    const up = e => {
      if (!sw || sw.id !== e.pointerId) { sw = null; return; }
      const dx = e.clientX - sw.x, dy = e.clientY - sw.y;
      const moved = Math.abs(dx) > o.deadzone || Math.abs(dy) > o.deadzone;
      const hit = moved && dx > o.threshold && Math.abs(dx) > Math.abs(dy) * o.slope;
      sw = null;
      if (!hit) return;
      suppressClickUntil = Date.now() + 450;   // 横滑结束的那一下不算点击
      try { if (o.onBack) o.onBack(); } catch (_) {}
    };
    const cancel = () => { sw = null; };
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
