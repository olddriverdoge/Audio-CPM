/* ---------------- CoverFx：封面动效（一次性计算，动画纯 CSS） ----------------
 *
 * 分工边界：
 *   后端 /api/coverfx/*  只负责"算一次"——降采样、分类、生成 subject/bg 资产、写 SQLite
 *   这里                  只负责"放动画"——三层（背景光晕 / 主体 / 光效）+ CSS keyframes
 *   原生 AudioCpmHost     只提供设备档位（低端机判定）
 *
 * 三条硬约束（按需求定的）：
 *   1. 只有"播放中 + 界面可见 + 开关打开 + 非低端机"才跑动画，其余一律暂停（paused，保留相位）
 *   2. 切歌不触发计算；只有"播放无人工操作满 60s"才预计算下一首；手动播放/拖动进度不算
 *   3. 计算过的结果按封面字节哈希缓存，同一张专辑换歌直接命中，不再解码
 *
 * 渲染层不碰模型、不碰解码：subject/bg 都是后端预生成的小图（≤720 / 96），
 * 前端只做 background-image + transform，走合成器，不逐帧重绘。
 */
const CoverFx = (() => {
  const KEY = 'ac3_coverfx';
  const DEFAULTS = {
    on: true, tier: 'standard', maxPx: 720, forceLow: false, shimmer: true, v: 12,
    tune: null,   // 调参表：null = 用 Scene2D 出厂值；用户调过就整份存下来
    // 0.7.10：实测"主体自发光"最好，其余默认关（总闸关掉 = 原封不动的封面）
    fx: {light: false, relight: false, bands: false, gust: false, contrast: false,
         elements: false, shimAuto: true},
    // 自发光参数
    shim: {amt: 1, speed: 1, size: 1, density: 1, twinkle: 1}
  };
  const TIERS = {
    calm: {period: 14, amp: 0.65},
    standard: {period: 10, amp: 1.0},
    lively: {period: 6, amp: 1.4}
  };
  const IDLE_MS = 60 * 1000;
  const TICK_MS = 15 * 1000;

  let cfg = load();
  const st = {
    path: '', album: '', next: '', mode: 'none',
    playing: false, visible: !document.hidden, lastUser: 0,
    computing: false, lowRam: false, tickTimer: 0, lastPeek: '', forcedOnce: false,
    renderer: null, sceneTag: '', audioTimer: 0, lastLow: 0
  };

  function load() {
    var o;
    try { o = Object.assign({}, DEFAULTS, JSON.parse(localStorage.getItem(KEY) || '{}')); }
    catch (_) { o = Object.assign({}, DEFAULTS); }
    // 0.7.4 起 VFX 成为播放管理里的常驻选项，默认开启：老配置里 on=false 是旧的"默认关"，
    // 迁移一次（之后用户在播放管理里关掉就会按用户的选择保存）
    if (!o.v) { o.on = true; o.v = 4; try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (_) {} }
    if (o.shimmer === undefined) { o.shimmer = true; o.v = 4; }
    // v<6：老配置里打光/分层/阵风/元素都是"全开"（早期默认），实测不如只留自发光，
    // 迁移一次成"只开自发光"，之后用户自己改了会按 v=6 保存，不再覆盖
    if ((o.v || 0) < 6) {
      o.fx = Object.assign({}, DEFAULTS.fx, {shimAuto: (o.fx && o.fx.shimAuto) === undefined ? true : !!o.fx.shimAuto});
      o.v = 6;
      try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (_) {}
    }
    // v<8：调参表从"18 个分析系数"重做成四个旋钮，旧表整份丢弃（结构不兼容）
    if ((o.v || 0) < 8) { o.tune = null; o.v = 8; try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (_) {} }
    // v<9：0.7.17 把"跟随节奏"从"乘子"改成唯一来源。老配置里 shimAuto 可能被关过，
    // 一旦关着，音频就完全不参与 -> 表现就是"怎么调都没区别"。这里强制打开一次。
    if ((o.v || 0) < 9) {
      o.fx = Object.assign({}, DEFAULTS.fx, o.fx || {}, {shimAuto: true});
      o.shim = Object.assign({}, DEFAULTS.shim, o.shim || {});
      o.v = 9;
      try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (_) {}
    }
    // v<10：0.7.20 把驱动量从"拍点强度"换成"段落能量"，thr 的语义也从拍点余量
    // 变成高潮触发阈值（0.004~0.08 → 0.08~0.45）。旧表照搬只会把阈值顶到量程外，
    // 表现是"一次都不触发"，所以整份丢弃回到标定值。
    if ((o.v || 0) < 10) {
      o.tune = null;
      o.fx = Object.assign({}, DEFAULTS.fx, o.fx || {}, {shimAuto: true});
      o.shim = Object.assign({}, DEFAULTS.shim, o.shim || {});
      o.v = 10;
      try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (_) {}
    }
    // v<11：0.7.22 起触发口径改用 dB（前后响度差 ≥10dB），thr 从 0.08~0.45 换成 6~16。
    // 旧值照搬会被 clamp 到 6dB —— 那就变成"太容易触发"，所以整份丢弃回标定值 10dB。
    if ((o.v || 0) < 11) {
      o.tune = null;
      o.v = 11;
      try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (_) {}
    }
    // v<12：0.7.23 把阈值从 10dB 抬到 20dB（量程 12~28）。旧 10 会被 clamp 到 12 —— 太容易触发。
    if ((o.v || 0) < 12) {
      o.tune = null;
      o.v = 12;
      try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (_) {}
    }
    o.fx = Object.assign({}, DEFAULTS.fx, o.fx || {});
    return o;
  }
  function save() {
    try { localStorage.setItem(KEY, JSON.stringify(cfg)); } catch (_) {}
  }

  function winEl() { return document.getElementById('play-float'); }
  function bgEl() { return document.getElementById('pf-bg'); }
  function panelOpen() {
    const w = winEl();
    return !!w && !w.classList.contains('hidden');
  }

  function layers() {
    const bg = bgEl();
    if (!bg) return null;
    let sub = bg.querySelector('.pfx-sub');
    let glow = bg.querySelector('.pfx-glow');
    if (!sub) { sub = document.createElement('div'); sub.className = 'pfx-sub'; bg.appendChild(sub); }
    if (!glow) { glow = document.createElement('div'); glow.className = 'pfx-glow'; bg.appendChild(glow); }
    return {bg, sub, glow};
  }

  function enabled() {
    if (!cfg.on) return false;
    if (st.lowRam && !cfg.forceLow) return false;
    return true;
  }

  /* 三层就位：bg 周期/幅度变量 → sub 主体图 → glow 光晕 */
  function paint(d) {
    const L = layers();
    if (!L) return;
    if (d && d.scene && sceneSupported() && paintScene(d.scene, d.subject || '')) {
      L.bg.dataset.pfxMode = 'scene';
      st.mode = 'scene';
      return;
    }
    // 场景已生效时，一次没带 scene 的探测结果（后端 ffmpeg 抖动等）不该拆掉画面
    if (paintScene.live && st.mode === 'scene' && d && (d.subject || '') === st.sceneSubject) {
      return;
    }
    stopScene();
    const p = (d && d.params) || {};
    const tier = TIERS[cfg.tier] || TIERS.standard;
    const period = Number(p.period || tier.period);
    const amp = Number(p.amp || 3) * tier.amp;
    L.bg.style.setProperty('--pfx-period', period + 's');
    const w = winEl();
    if (w) w.style.setProperty('--pfx-period', period + 's');
    L.bg.style.setProperty('--pfx-amp', amp.toFixed(2));
    L.bg.style.setProperty('--pfx-scale', (p.scale || 1.06).toFixed(3));
    L.bg.style.setProperty('--pfx-light', (p.light || 0.12).toFixed(3));
    L.bg.style.setProperty('--pfx-blur', (p.blur || 18) + 'px');
    L.sub.style.backgroundImage = d.subject ? 'url("' + d.subject + '")' : '';
    L.glow.style.backgroundImage = d.bg ? 'url("' + d.bg + '")' : '';
    const on = !!d && d.mode && d.mode !== 'none';
    L.bg.classList.toggle('pfx-on', on);
    L.bg.classList.toggle('pfx-breath', on && d.mode === 'breath');
    L.bg.dataset.pfxMode = on ? d.mode : '';
    st.mode = on ? d.mode : 'none';
    syncRun();
  }

  function clear() {
    stopScene();
    const L = layers();
    if (!L) return;
    L.bg.classList.remove('pfx-on', 'pfx-breath', 'pfx-pause');
    L.bg.dataset.pfxMode = '';
    L.sub.style.backgroundImage = '';
    L.glow.style.backgroundImage = '';
    st.mode = 'none';
  }

  /* ---------- scene 模式（WebGL2） ---------- */
  if (document.readyState !== 'loading') setTimeout(reportCaps, 1200);
  else document.addEventListener('DOMContentLoaded', function () { setTimeout(reportCaps, 1200); });

  function sceneCanvas() {
    const bg = bgEl();
    if (!bg) return null;
    let cv = bg.querySelector('.pfx-scene');
    if (!cv) {
      cv = document.createElement('canvas');
      cv.className = 'pfx-scene';
      bg.appendChild(cv);
    }
    return cv;
  }

  function pickRenderer() {
    // 默认走 Canvas2D：元素形状/轨迹与预览完全一致（WebGL 路径只做形状族近似，
    // 在手机上反而"预览好看、本地变差"）。WebGL 只在 2D 不可用时顶替。
    if (typeof window.Scene2D === 'function' && window.Scene2D.supports()) return 'scene2d';
    if (typeof window.SceneRenderer === 'function' && window.SceneRenderer.supports()) return 'scene';
    return '';
  }

  function sceneSupported() {
    return !!pickRenderer();
  }

  function reportCaps() {
    if (st._capsSent) return;
    st._capsSent = true;
    var p = (typeof window.SceneRenderer === 'function' && window.SceneRenderer.probe)
      ? window.SceneRenderer.probe() : {webgl2: false};
    p.canvas2d = (typeof window.Scene2D === 'function') && window.Scene2D.supports();
    p.picked = pickRenderer();
    p.report = 'caps';
    report(p);
  }

  /* 任意长度数组重采样到 96 段，用于 bands 全 0 时回退到 bars/linbars */
  function resample(arr, n) {
    const out = new Array(n);
    const m = arr.length;
    for (let i = 0; i < n; i++) {
      const a = Math.floor(i / n * m), b = Math.max(a + 1, Math.floor((i + 1) / n * m));
      let mx = 0;
      for (let j = a; j < b && j < m; j++) mx = Math.max(mx, Number(arr[j]) || 0);
      out[i] = mx;
    }
    return out;
  }

  /* 音频特征：优先原生桥（本地播放），其次 WebAudio analyser（WebDAV），都没有则 0 */
  function audioTap() {
    const out = {bass: 0, mid: 0, high: 0, onset: 0, dt: 0.048};
    const nowMs = Date.now();
    const tdiag = (st.tap = st.tap || {n: 0, at: 0, src: 'none', raw: out, seq: -1, seqMove: 0, bandsN: 0, bandsSum: 0, err: null, native: false, zero: 0});
    try {
      const nat = (typeof window.AudioCpmNative === 'object' && window.AudioCpmNative
                  && typeof window.AudioCpmNative.spectrum === 'function');
      if (nat) {
        /* 电平走 meter()：只读输出端 atomics，永远新鲜。
         * spectrum() 的 JSON 按 seq 缓存，而"没展开声谱 → 分析不跑 → seq 不涨 → 缓存永不失效"，
         * 封面就会拿到冻结的 meter —— 这正是"收起声谱就迟钝、展开就狂闪"的根。 */
        let r, via = 'spectrum';
        if (typeof window.AudioCpmNative.meter === 'function') {
          try { r = JSON.parse(window.AudioCpmNative.meter() || '{}'); } catch (_) { r = null; }
          if (r && r.ok === false) r = null;
          if (r) via = 'meter';
        }
        if (!r) r = JSON.parse(window.AudioCpmNative.spectrum() || '{}');
        tdiag.via = via;
        // ---- 输出端计量优先：AAudio 直出/offload 时 ExoPlayer 的 AudioProcessor 可能整段不跑，
        // bands 会一直是 0（"读不动"的根因）。meter 是 nativeWrite 里对真实 PCM 的统计，
        // 只要耳朵有声音，它就一定在动。
        const mf = (typeof r.meterFrames === 'number') ? r.meterFrames : -1;
        const mPrev = (typeof tdiag.meterFrames === 'number') ? tdiag.meterFrames : -1;
        if (mf >= 0) tdiag.meterFrames = mf;
        tdiag.sink = r.sink || '';
        const meterMoving = (mf >= 0 && mf !== mPrev);
        const meter = (r.meter && r.meter.length >= 5) ? r.meter : null;
        tdiag.meter = meter;
        if (meter && (meterMoving || (meter[0] || 0) > 0.004)) {
          out.bass = Math.min(1, Math.max(0, meter[2] || 0));
          out.mid = Math.min(1, Math.max(0, meter[3] || 0));
          out.high = Math.min(1, Math.max(0, meter[4] || 0));
          // 采样间隔用"实际写进 DAC 的帧数"换算，而不是看调用方多久问一次。
          // 这样无论谁在轮询（封面 48ms / 声谱 rAF 60Hz），时间基准都一样。
          if (mf >= 0 && mPrev >= 0 && mf > mPrev) {
            const dtA = (mf - mPrev) / 48000;
            out.dt = Math.max(0.004, Math.min(0.20, dtA));
          } else {
            out.dt = st.lastTapAt ? Math.max(0.004, Math.min(0.20, (nowMs - st.lastTapAt) / 1000)) : 0.048;
          }
          st.lastTapAt = nowMs;
          const low = (meter[0] || 0) * 0.70 + (meter[1] || 0) * 0.30;
          // 包络按"秒"衰减，与轮询频率无关；否则声谱一开（高频轮询）onset 就会被算爆
          const kEnv = st.env === undefined ? 1 : Math.min(1, out.dt * 4.0);
          st.env = (st.env === undefined) ? low : st.env + (low - st.env) * kEnv;
          out.onset = Math.max(0, Math.min(1, (low - st.env) * 8));
          st.lastLow = low;
          st.audioSrc = 'aaudio';
          st.lastOut = {bass: out.bass, mid: out.mid, high: out.high, onset: out.onset};
          stampTap(tdiag, out, 'aaudio', null);
          return out;
        }
        // 帧计数没推进 = 这一瞬没有新数据（暂停/直出空档）。用上一次的值顶上，
        // 绝不能返回 0：那会让"归一化"把 0 当底噪，随后一有数据就炸成一个假拍点。
        if (st.audioSrc === 'aaudio' && st.lastOut && meter) {
          out.bass = st.lastOut.bass; out.mid = st.lastOut.mid;
          out.high = st.lastOut.high; out.onset = Math.min(0.5, st.lastOut.onset * 0.6);
          out.dt = st.lastTapAt ? Math.max(0.004, Math.min(0.2, (nowMs - st.lastTapAt) / 1000)) : 0.048;
          st.lastTapAt = nowMs;
          stampTap(tdiag, out, 'aaudio', null);
          return out;
        }
        let bands = r && r.ok !== false && r.bands;
        // 只有"没有电平链"的场景（ExoPlayer 网页播放）才需要真去取频段
        if (!bands && typeof window.AudioCpmNative.spectrum === 'function') {
          try {
            const rs = JSON.parse(window.AudioCpmNative.spectrum() || '{}');
            if (rs && rs.bands) { bands = rs.bands; r.bars = rs.bars; r.linbars = rs.linbars; r.seq = rs.seq; }
          } catch (_) {}
        }
        tdiag.native = true;
        if (bands && bands.length) {
          tdiag.bandsN = bands.length;
          // HiFi/AAudio 直出时 bands 可能是全 0（音频没过 ExoPlayer 的 processor），
          // 用 bars/linbars 顶上，别让光场彻底失去音频响应
          let sum = 0;
          for (let i = 0; i < bands.length; i++) sum += Math.abs(bands[i] || 0);
          if (sum < 0.004) {
            const alt = (r.linbars && r.linbars.length) ? r.linbars
                      : ((r.bars && r.bars.length) ? r.bars : null);
            if (alt) {
              bands = resample(alt, 96);
              st.audioBandsSrc = 'bars';
            } else st.audioBandsSrc = 'zero';
          } else st.audioBandsSrc = 'bands';
          // seq 不变说明处理器没在推进（停播/直出），保持上次值即可
          if (typeof r.seq === 'number') st.audioSeq = r.seq;
        }
        if (bands && bands.length >= 32) {
          const n = bands.length;
          const avg = (a, b) => {
            let sum = 0, c = 0;
            for (let i = Math.floor(a * n); i < Math.floor(b * n); i++) { sum += bands[i] || 0; c++; }
            return c ? sum / c : 0;
          };
          out.bass = Math.min(1, avg(0, 0.10) * 1.15);
          out.mid = Math.min(1, avg(0.10, 0.45) * 1.25);
          out.high = Math.min(1, avg(0.45, 0.95) * 1.5);
          const low = out.bass * 0.65 + out.mid * 0.50 + out.high * 0.15;
          // 相对"慢包络"的上升量：鼓点来了给正值，稳定音量给 0，比纯帧差稳定
          out.dt = st.lastTapAt ? Math.max(0.004, Math.min(0.2, (nowMs - st.lastTapAt) / 1000)) : 0.048;
          st.lastTapAt = nowMs;
          st.env = (st.env === undefined) ? low : st.env + (low - st.env) * Math.min(1, out.dt * 4.0);
          out.onset = Math.max(0, Math.min(1, (low - st.env) * 8));
          st.lastLow = low;
          st.audioSrc = 'native';
          stampTap(tdiag, out, 'native', bands);
          return out;
        }
      }
      const core = window.__ac2WebAudioCore;
      if (core && core.analyser && !core.native && core.ctx) {
        const a = new Uint8Array(core.analyser.frequencyBinCount || 1024);
        core.analyser.getByteFrequencyData(a);
        const n = a.length, nyq = (core.ctx.sampleRate || 48000) / 2;
        const band = (lo, hi) => {
          const i0 = Math.max(0, Math.floor(lo / nyq * n));
          const i1 = Math.min(n, Math.ceil(hi / nyq * n));
          let sum = 0, c = 0;
          for (let i = i0; i < i1; i++) { sum += a[i]; c++; }
          return c ? sum / c / 255 : 0;
        };
        out.bass = band(20, 150);
        out.mid = band(150, 2000);
        out.high = band(2000, 16000);
        const low = out.bass * 0.65 + out.mid * 0.50 + out.high * 0.15;
        out.dt = st.lastTapAt ? Math.max(0.004, Math.min(0.2, (nowMs - st.lastTapAt) / 1000)) : 0.048;
        st.lastTapAt = nowMs;
        st.env = (st.env === undefined) ? low : st.env + (low - st.env) * Math.min(1, out.dt * 4.0);
        out.onset = Math.max(0, Math.min(1, (low - st.env) * 8));
        st.lastLow = low;
        st.audioSrc = 'webaudio';
        stampTap(tdiag, out, 'webaudio', null);
        return out;
      }
    } catch (e) { tdiag.err = String(e && e.message || e).slice(0, 80); }
    stampTap(tdiag, out, 'none', null);
    return out;
  }

  // 把这一帧的原始读数记下来：面板靠它判断"通道通不通"，不依赖渲染器在不在跑
  function stampTap(d, out, src, bands) {
    d.n++;
    d.at = Date.now();
    d.src = src;
    d.raw = {bass: out.bass, mid: out.mid, high: out.high, onset: out.onset};
    if (bands) {
      var sum = 0;
      for (var i = 0; i < bands.length; i++) sum += Math.abs(bands[i] || 0);
      d.bandsSum = sum;
      if (sum < 0.004) d.zero++;
    }
  }

  function tapDiag() {
    var d = st.tap || null;
    if (!d) return {alive: false, n: 0, src: 'none', raw: {bass: 0, mid: 0, high: 0, onset: 0}, age: -1,
                    renderer: !!st.renderer, playing: !!st.playing, native: false, zeroRatio: 0};
    return {
      n: d.n, src: d.src, raw: d.raw, age: d.at ? (Date.now() - d.at) : -1,
      alive: !!(d.at && Date.now() - d.at < 600 && d.n > 2),
      renderer: !!st.renderer, playing: !!st.playing, native: !!d.native,
      bandsN: d.bandsN, bandsSum: +(d.bandsSum || 0).toFixed(4),
      zeroRatio: d.n ? +(d.zero / d.n).toFixed(2) : 0,
      err: d.err || null, seq: (typeof d.seq === 'number' ? d.seq : -1),
      sink: d.sink || '', via: d.via || '', meterFrames: (typeof d.meterFrames === 'number' ? d.meterFrames : -1),
      meter: d.meter || null
    };
  }

  // 手动采一帧（诊断用：不依赖渲染器与定时器是否在跑）
  /* 链路自检：注入一拍，完全不碰音频通道。点"试打一拍"应该看到画面明显一跳；
   * 如果注入了还没反应，问题在绘制侧（掩膜/开关）；如果有反应但听歌不跳，问题在音频通道。 */
  function pulse(times) {
    var r = st.renderer;
    if (!r || typeof r.injectBeat !== 'function') return 0;
    var n = times || 1, i = 0;
    (function step() {
      try { r.injectBeat(0.45); } catch (_) {}
      if (++i < n) setTimeout(step, 320);
    })();
    return n;
  }

  function tapOnce() {
    const a = audioTap();
    if (st.renderer) { try { st.renderer.setAudio(a); } catch (_) {} }
    return a;
  }

  function startAudio(stop) {
    if (stop) {
      if (st.audioTimer) clearInterval(st.audioTimer);
      st.audioTimer = 0;
      return;
    }
    if (st.audioTimer) return;
    var tick = 0;
    st.audioTimer = setInterval(() => {
      var a = audioTap();
      if (st.renderer) st.renderer.setAudio(a);
      if (st.renderer && typeof st.renderer.setTime === 'function') {
        try { if (typeof Player !== 'undefined' && Player.position) st.renderer.setTime(Player.position()); } catch (_) {}
      }
      tick++;
      if (tick === 60) report({audio: st.audioSrc || 'none', bass: Math.round(a.bass * 100),
                               mid: Math.round(a.mid * 100), high: Math.round(a.high * 100)});
    }, 48);
  }

  function report(d) {
    try {
      if (d && d.rendered !== undefined) {
        var k = JSON.stringify(d);
        if (st._lastReport === k) return;
        st._lastReport = k;
      }
      fetch('/api/coverfx/client', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(d || {})
      }).catch(function () {});
    } catch (_) {}
  }

  function paintScene(scene, subject) {
    const cv = sceneCanvas();
    if (!cv) return false;
    const bg = bgEl();
    if (bg) bg.classList.add('pfx-scene-on');
    st.sceneSubject = subject || st.sceneSubject || '';
    var token = (st.sceneToken = (st.sceneToken || 0) + 1);
    try {
      var kind = st.rendererKind || pickRenderer();
      if (!kind) { report({webgl2: false, canvas2d: false, rendered: false, why: 'no_renderer'}); return false; }
      if (!st.renderer || st.rendererKind !== kind) {
        if (st.renderer) { try { st.renderer.destroy(); } catch (_) {} }
        st.renderer = (kind === 'scene')
          ? new window.SceneRenderer(cv)
          : new window.Scene2D(cv);
        st.rendererKind = kind;
      }
      if (!st.renderer.ok) { report({webgl2: kind === 'scene', rendered: false, why: 'renderer_not_ok'}); return false; }
      var seed = window.SceneRenderer.fnv((st.path || '') + '|' + (scene.tag || ''));
      st.seed = seed;
      st.renderer.load(scene, scene.layers[0].src, {seed: seed, shimmer: cfg.shimmer !== false}).then(function () {
        if (token !== st.sceneToken) return;          // 已被更新的请求取代
        applyFx();
        loadPlan(st.path);
        st.sceneTag = (scene.tag || '') + '/' + st.renderer.layers.length + 'L';
        paintScene.live = true;
        syncRun();
        startAudio(false);
        report({webgl2: kind === 'scene', canvas2d: kind === 'scene2d', rendered: true,
                tag: scene.tag, elements: st.renderer.layers.map(function (l) { return l.element; }),
                layers: st.renderer.layers.length, seed: seed});
      }).catch(function (e) {
        if (token !== st.sceneToken) return;
        report({webgl2: kind === 'scene', rendered: false, why: String(e && e.message || e).slice(0, 120)});
        // WebGL 装载/编译失败 → 立刻降级到 Canvas2D 再试一次
        if (kind === 'scene' && typeof window.Scene2D === 'function' && window.Scene2D.supports()) {
          try { st.renderer.destroy(); } catch (_) {}
          st.renderer = null;
          st.rendererKind = 'scene2d';
          paintScene(scene, st.sceneSubject);
          return;
        }
        paintScene.live = false;
      });
      return true;
    } catch (_) {
      return false;
    }
  }
  paintScene.live = false;

  function stopScene() {
    paintScene.live = false;
    st.sceneTag = '';
    st.sceneSubject = '';
    st.sceneToken = (st.sceneToken || 0) + 1;
    if (st.renderer) { try { st.renderer.stop(); } catch (_) {} }
    startAudio(true);
    const bg = bgEl();
    if (bg) bg.classList.remove('pfx-scene-on');
  }

  /* 播放中 + 面板可见 + 开关 → 跑；否则 paused（保留当前相位，恢复不跳帧） */
  function syncRun() {
    const L = layers();
    if (!L) return;
    const visible = st.visible && panelOpen();
    const run = (enabled() || st.forcedOnce) && st.playing && visible && st.mode !== 'none';
    L.bg.classList.toggle('pfx-pause', !run);
    if (st.renderer && paintScene.live) {
      try {
        if (run) { st.renderer.start(); startAudio(false); }
        else { st.renderer.pause(true); }
        if (run) st.renderer.pause(false);
      } catch (_) {}
    }
  }

  function apiUrl(path, album, peek, force) {
    return '/api/coverfx/get?path=' + encodeURIComponent(path) +
      '&album=' + encodeURIComponent(album || '') +
      '&max_px=' + (cfg.maxPx || 720) + (peek ? '&peek=1' : '') +
      (force ? '&force=1' : '');
  }

  async function fetchFx(url, timeoutMs) {
    const ac = new AbortController();
    const t = setTimeout(() => ac.abort(), timeoutMs || 20000);
    try {
      const r = await fetch(url, {signal: ac.signal});
      if (!r.ok) return null;
      return await r.json();
    } catch (_) {
      return null;
    } finally {
      clearTimeout(t);
    }
  }

  async function peek(path, album) {
    const d = await fetchFx(apiUrl(path, album, true), 6000);
    if (!d || !d.ok) return null;
    return d.mode && d.mode !== 'none' ? d : null;
  }

  async function compute(path, album, force) {
    // 另一个计算（预计算下一首 / 设置页手动计算）在跑时，等它结束再算，
    // 不能直接返回 null —— 否则切歌会静默没有动效，正是"有些曲目没反应"的成因之一
    for (var i = 0; i < 12 && st.computing; i++) {
      await new Promise(function (r) { setTimeout(r, 250); });
    }
    if (st.computing) return null;
    st.computing = true;
    try { return await fetchFx(apiUrl(path, album, false, force), 30000); }
    finally { st.computing = false; }
  }

  /* 基于整曲峰值包络离线标注"高潮 → 收尾"的落幕点（秒）。
   * 只看相对形态（高簇 → 簇后下台阶），不依赖绝对 dB；播放期不再做流式阈值判定。
   * 整曲最多取 2 个最显著的回落点，间距过近合并。peaks 为 0~1 峰值幅度。 */
  function analyzeDuskPlan(peaks, durationMs) {
    var n = (peaks || []).length;
    if (!n || !(durationMs > 0)) return null;
    var raw = peaks.map(function (v) { return Math.max(0, Math.min(1, Number(v) || 0)); });
    // 移动平均抹平瞬态毛刺；平滑窗口按时长比例随桶数缩放，
    // 桶数翻倍后窗口不缩成 1.5 桶，否则鼓点瞬态毛刺会被保留下来。
    var half = Math.max(1, Math.round(1.5 * n / 160));
    var sm = [];
    for (var i = 0; i < n; i++) {
      var s = 0, c = 0;
      for (var k = -half; k <= half; k++) { var j = i + k; if (j >= 0 && j < n) { s += raw[j]; c++; } }
      sm.push(s / c);
    }
    var sorted = sm.slice().sort(function (a, b) { return a - b; });
    var pct = function (q) { return sorted[Math.min(n - 1, Math.floor(q * n))]; };
    var med = pct(0.5), hi = Math.max(pct(0.70), med * 1.35);
    var bucketSec = durationMs / 1000 / n;
    // 找高簇：连续 >= hi 的桶；一旦跌破 hi 立即断簇（副歌间的安静段不再被并进高潮簇）
    var clusters = [], i = 0;
    while (i < n) {
      if (sm[i] >= hi) {
        var j = i, pk = sm[i], pkIdx = i;
        while (j < n && sm[j] >= hi) {
          if (sm[j] > pk) { pk = sm[j]; pkIdx = j; }
          j++;
        }
        clusters.push({start: i, end: j - 1, pk: pk, pkIdx: pkIdx});
        i = j;
      } else i++;
    }
    var totalSec = durationMs / 1000, pts = [];
    clusters.forEach(function (cl) {
      // 回落点：峰值之后、簇尾再放宽 2 桶内，包络下台阶到 ≤ 峰值 62% 的位置
      var fall = -1;
      var last = Math.min(n - 1, cl.end + 2);
      for (var k = cl.pkIdx + 1; k <= last; k++) {
        if (sm[k] <= cl.pk * 0.62) { fall = k; break; }
      }
      if (fall < 0) fall = cl.end;
      var sec = fall * bucketSec;
      pts.push({sec: sec, score: cl.pk});
    });
    // 剔除开头铺陈与结尾收束段
    pts = pts.filter(function (p) { return p.sec > 6 && p.sec < totalSec - 8; });
    // 显著度排序取前 2，相邻过近合并
    pts.sort(function (a, b) { return b.score - a.score; });
    var picked = [];
    pts.forEach(function (p) {
      if (picked.length >= 2) return;
      if (picked.some(function (q) { return Math.abs(q.sec - p.sec) < 8; })) return;
      picked.push(p);
    });
    picked.sort(function (a, b) { return a.sec - b.sec; });
    if (!picked.length) return null;
    return { duskAt: picked.map(function (p) { return Math.round(p.sec * 10) / 10; }), durationMs: durationMs };
  }

  /* 拉整曲波形（后端已有内存/磁盘双缓存），离线算好落幕点交给渲染器；
   * 波形解码失败或拿不到进度时，渲染器自动回退流式判定。 */
  async function loadPlan(path) {
    var plan = null;
    try {
      if (path && typeof Api !== 'undefined' && Api.waveform) {
        var d = await Api.waveform(path, 320);
        if (d && d.peaks && d.durationMs > 0) plan = analyzeDuskPlan(d.peaks, d.durationMs);
      }
    } catch (_) { plan = null; }
    if (st.path !== path) return;   // 等待期间已切到别的曲，旧结果作废
    if (st.renderer && typeof st.renderer.setPlan === 'function') {
      try { st.renderer.setPlan(plan); } catch (_) {}
    }
  }

  /* ---------- 对外：切歌 ---------- */
  /* 命中缓存立刻出；没有缓存就当场算（本来 60s 预计算只是省电，用户已明确要"打开即有"）。
     预算失败也不阻塞播放：paint 会回落静态封面。 */
  async function setTrack(path, album) {
    if (st.renderer && typeof st.renderer.resetEnv === 'function') {
      try { st.renderer.resetEnv(); } catch (_) {}
    }
    if (st.renderer && typeof st.renderer.setPlan === 'function') {
      try { st.renderer.setPlan(null); } catch (_) {}
    }
    st.path = path || '';
    st.album = album || '';
    st.lastPeek = '';
    st.forcedOnce = false;
    clear();
    if (!path || !enabled()) { syncRun(); return; }
    const hit = await peek(path, st.album);
    if (hit && st.path === path) { paint(hit); syncRun(); return; }
    if (st.path !== path) return;
    const d = await compute(path, st.album);
    if (d && d.ok && d.mode && d.mode !== 'none' && st.path === path) paint(d);
    syncRun();
  }

  /* 拖动进度：AGC 窗口必须清掉，否则旧段落的电平分布会把新段落"压平"；
     同时记下当前幅度作为过渡起点，画面不会突然跳一下。 */
  function onSeek() {
    if (st.renderer && typeof st.renderer.resetEnv === 'function') {
      try { st.renderer.resetEnv(); } catch (_) {}
    }
    st.lastUser = Date.now();
  }

  /* 用户任何播放控制：暂停/播放/seek/手动切歌。重置 60s 静默期 */
  function userTouched() {
    st.lastUser = Date.now();
  }

  function setPlaying(b) {
    st.playing = !!b;
    syncRun();
  }

  function setNext(path) { st.next = path || ''; }
  function setVisible(v) { st.visible = !!v; syncRun(); }

  /* ---------- 60s 空闲 → 预计算下一首 ---------- */
  async function tick() {
    if (!enabled() || !st.playing || !st.visible || !panelOpen()) return;
    if (st.computing) return;
    if (Date.now() - st.lastUser < IDLE_MS) return;
    const next = st.next;
    if (!next || next === st.path) return;
    // 先 peek，已缓存就不用再算（也顺手把下一首预热好，切过去立即有）
    const cached = await peek(next, st.album);
    if (cached) { st.lastPeek = next; return; }
    const d = await compute(next, st.album);
    if (d && d.ok && d.mode !== 'none') st.lastPeek = next;
  }

  /* 手动点"计算动效"：忽略 60s，直接算当前曲并播放。
     失败也返回结构化原因，设置页据此给出可读提示，避免"点了没反应"。 */
  async function force() {
    /* 设置页可能在播放管理面板没打开时点进来：直接从播放器取当前曲目 */
    if (!st.path) {
      try {
        if (typeof Player !== 'undefined' && Player.current) {
          st.path = String(Player.current);
          st.album = (Player.meta && Player.meta.album) || '';
        }
      } catch (_) {}
    }
    if (!st.path) return {ok: false, error: 'no_track', mode: 'none'};
    /* 手动点"计算"是显式意图：即使开关关着/低端机也允许算一次看效果 */
    /* force：覆盖 0.6.3 及以前写坏的 mode=none 缓存 */
    const d = await compute(st.path, st.album, true);
    if (!d) return {ok: false, error: 'request_failed', mode: 'none'};
    if (d.ok && d.mode && d.mode !== 'none') { st.forcedOnce = true; paint(d); syncRun(); }
    return d;
  }

  /* 元素库变更后重装当前曲目（不重新计算后端，只重跑 buildLayers） */
  function reload() {
    if (!st.path || !enabled()) return false;
    const p = st.path, a = st.album;
    stopScene();
    setTrack(p, a);
    return true;
  }

  /* 当前这一帧到底生效了什么（给 VFX 管理模块做实时展示） */
  function composition() {
    var ls = (st.renderer && st.renderer.layers) || [];
    return {
      tag: st.sceneTag || '',
      seed: st.seed || 0,
      mode: st.mode,
      on: enabled(),
      bands: (st.renderer && window.Scene2D && Scene2D.bandsOf) ? Scene2D.bandsOf(st.renderer) : null,
      shimmer: (st.renderer && window.Scene2D && Scene2D.shimmerOf) ? Scene2D.shimmerOf(st.renderer) : null,
      fx: (st.renderer && st.renderer.fxOf) ? st.renderer.fxOf() : (cfg.fx || {}),
      shimP: (st.renderer && st.renderer.shimP) ? st.renderer.shimP : (cfg.shim || {}),
      auto: (st.renderer && typeof st.renderer.autoOf === 'function') ? st.renderer.autoOf() : null,
      vis: (st.renderer && st.renderer._vis) ? st.renderer._vis : null,
      tune: (st.renderer && typeof st.renderer.tuneOf === 'function') ? st.renderer.tuneOf() : (cfg.tune || null),
      layers: ls.filter(function (L) { return L && L.type === 'particle'; }).map(function (L) {
        var p = L.params || {};
        return {element: L.element, custom: L.custom || '', count: L.count || 0,
                size: p.size || 0, life: p.life || 0, alpha: p.alpha || 0, tint: L.tint || ''};
      })
    };
  }

  /* 画面变化量（0~255 的平均像素差）：给调参台一个不靠肉眼、不靠截图的可观测量。
   * 发声时应在 3 以上；静音或效果没生效时接近 0。 */
  var mst = {c: null, g: null, prev: null, v: 0};
  function motion() {
    var r = st.renderer;
    if (!r || !r.canvas) return 0;
    try {
      if (!mst.c) {
        mst.c = document.createElement('canvas');
        mst.c.width = 48; mst.c.height = 48;
        mst.g = mst.c.getContext('2d', {willReadFrequently: true});
      }
      mst.g.drawImage(r.canvas, 0, 0, 48, 48);
      var d = mst.g.getImageData(0, 0, 48, 48).data;
      if (!mst.prev) { mst.prev = new Uint8ClampedArray(d); return mst.v; }
      var sum = 0, n = 0;
      for (var i = 0; i < d.length; i += 4) { sum += Math.abs(d[i] - mst.prev[i]) + Math.abs(d[i + 1] - mst.prev[i + 1]) + Math.abs(d[i + 2] - mst.prev[i + 2]); n += 3; }
      mst.prev.set(d);
      mst.v = mst.v * 0.5 + (sum / n) * 0.5;
      return +mst.v.toFixed(2);
    } catch (_) { return 0; }
  }

  /* 当前曲目信息（给设置页展示诊断） */
  function current() {
    return {path: st.path, album: st.album, mode: st.mode, enabled: enabled(), lowRam: st.lowRam, scene: st.sceneTag};
  }

  /* ---------- 设置/维护 ---------- */
  function options() { return Object.assign({}, cfg); }

  function applyFx() {
    if (!st.renderer) return;
    try {
      if (typeof st.renderer.setFx === 'function') st.renderer.setFx(cfg.fx || {});
      if (typeof st.renderer.setShimmerParams === 'function') st.renderer.setShimmerParams(cfg.shim || {});
      if (typeof st.renderer.setTune === 'function') st.renderer.setTune(cfg.tune);
      if (typeof st.renderer.setShimmer === 'function') st.renderer.setShimmer(cfg.shimmer !== false);
    } catch (_) {}
  }

  function setFx(patch) {
    cfg.fx = Object.assign({}, cfg.fx || {}, patch || {});
    save(); applyFx();
    try { document.dispatchEvent(new CustomEvent('ac2:coverfx', {detail: {fx: cfg.fx, shim: cfg.shim}})); } catch (_) {}
    return Object.assign({}, cfg.fx);
  }

  function setTune(t) {
    cfg.tune = t ? JSON.parse(JSON.stringify(t)) : null;
    save(); applyFx();
    try { document.dispatchEvent(new CustomEvent('ac2:coverfx', {detail: {tune: cfg.tune}})); } catch (_) {}
    return cfg.tune;
  }

  function setShimParams(patch) {
    cfg.shim = Object.assign({}, cfg.shim || {}, patch || {});
    save(); applyFx();
    try { document.dispatchEvent(new CustomEvent('ac2:coverfx', {detail: {fx: cfg.fx, shim: cfg.shim}})); } catch (_) {}
    return Object.assign({}, cfg.shim);
  }

  function setOptions(patch) {
    cfg = Object.assign({}, cfg, patch || {});
    if (patch && patch.fx) cfg.fx = Object.assign({}, (cfg.fx || {}), patch.fx);
    if (patch && patch.shim) cfg.shim = Object.assign({}, (cfg.shim || {}), patch.shim);
    if (cfg.maxPx) cfg.maxPx = Math.max(240, Math.min(1440, parseInt(cfg.maxPx, 10) || 720));
    save();
    applyFx();
    if (!cfg.on) { st.forcedOnce = false; clear(); }
    else if (st.path) {
      // 同一首里关掉再打开：scene 已经被 clear() 拆掉了，必须重新装载，否则永远回不来
      var p = st.path, a = st.album;
      setTimeout(function () { if (st.path === p && enabled()) setTrack(p, a); }, 0);
    }
    syncRun();
    try {
      document.dispatchEvent(new CustomEvent('ac2:coverfx', {detail: Object.assign({}, cfg)}));
    } catch (_) {}
    return Object.assign({}, cfg);
  }

  async function stats() { return (await fetchFx('/api/coverfx/stats', 6000)) || null; }

  async function clearCache(scope, album) {
    return postJson('/api/coverfx/clear', {scope: scope || 'all', album: album || ''});
  }

  async function postJson(url, data) {
    const ac = new AbortController();
    const t = setTimeout(() => ac.abort(), 15000);
    try {
      const r = await fetch(url, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(data || {}), signal: ac.signal
      });
      return await r.json();
    } catch (_) { return null; }
    finally { clearTimeout(t); }
  }

  async function skipAlbum(album, skip) {
    return postJson('/api/coverfx/skip', {album: album, skip: skip !== false});
  }

  /* ---------- 设备档位 ---------- */
  function detectDevice() {
    try {
      if (window.AudioCpmHost && typeof window.AudioCpmHost.deviceProfile === 'function') {
        const j = JSON.parse(window.AudioCpmHost.deviceProfile() || '{}');
        st.lowRam = !!j.lowRam;
      }
    } catch (_) { st.lowRam = false; }
  }

  function init() {
    detectDevice();
    const cb = document.getElementById('pf-cover');
    if (cb) cb.classList.add('pfx-cover');
    document.addEventListener('visibilitychange', () => setVisible(!document.hidden));
    document.addEventListener('ac2:user-touch', () => userTouched());
    st.tickTimer = setInterval(tick, TICK_MS);
    // 启动后如果已经在播放，立刻把当前曲目的动效拉起来（不等用户切歌）
    if (!st.path) {
      try {
        const cur = (typeof Player !== 'undefined' && Player.current) ? String(Player.current) : '';
        if (cur && cur.indexOf('dav:') !== 0) setTrack(cur, (Player.meta && Player.meta.album) || '');
      } catch (_) {}
    }
    // 面板开关也要同步"可不可见"
    if (typeof MutationObserver !== 'undefined') {
      const w = winEl();
      if (w) new MutationObserver(() => syncRun()).observe(w, {attributes: true, attributeFilter: ['class']});
    }
    syncRun();
  }

  return {
    init, setTrack, setPlaying, setNext, setVisible, userTouched, onSeek, force,
    options, setOptions, setFx, setShimParams, setTune, stats, tapDiag, tapOnce, motion, pulse, clearCache, skipAlbum, detectDevice, current, reload, composition,
    get mode() { return st.mode; },
    get config() { return Object.assign({}, cfg); },
    _tickOnce: tick
  };
})();
/* 顶层 const 只产生词法绑定，不会挂到 window 上；
 * 播放管理/VFX 面板等别处要用 window.CoverFx 判断，这里显式挂一次。 */
if (typeof window !== 'undefined') window.CoverFx = CoverFx;
