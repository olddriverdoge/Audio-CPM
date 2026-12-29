/* ---------------- ThumbMgr ---------------- */
const ThumbMgr = (() => {
  const obsMap = new WeakMap();
  function attach(container, size) {
    const old = obsMap.get(container);
    if (old) old.disconnect();
    const imgs = container.querySelectorAll('img[data-thumb]');
    if (!('IntersectionObserver' in window)) {
      imgs.forEach(img => { img.src = img.dataset.thumb; });
      return;
    }
    const obs = new IntersectionObserver((entries, o) => {
      for (const en of entries) {
        if (!en.isIntersecting) continue;
        o.unobserve(en.target);
        const img = en.target;
        if (img.dataset.failed) continue;
        img.src = img.dataset.thumb;
      }
    }, {rootMargin: '200px'});
    imgs.forEach(img => obs.observe(img));
    obsMap.set(container, obs);
  }
  function detach(container) {
    const o = obsMap.get(container);
    if (o) { o.disconnect(); obsMap.delete(container); }
  }
  function onError(img) {
    img.dataset.failed = '1';
    img.style.display = 'none';
  }
  /* 内嵌封面加载失败时先回退一次所在目录封面（data-fbcover），再失败才隐藏显示 ♪ 占位 */
  function onCoverError(img) {
    const fb = img.getAttribute('data-fbcover') || '';
    if (fb && !img.dataset.fbTried) {
      img.dataset.fbTried = '1';
      img.src = fb;
      return;
    }
    onError(img);
  }
  return {attach, detach, onError, onCoverError};
})();
