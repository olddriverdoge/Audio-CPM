/* Scene2D — 场景渲染器的 Canvas2D 兜底实现（设备没有 WebGL2 时使用）
 *
 * 与 SceneRenderer 同契约：load(scene, url, {seed}) / start / stop / pause /
 * setAudio / drawAt / destroy，数据完全来自同一份 scene.json。
 * 主体只做光场（径向渐变叠加），元素用预渲染 sprite（一次成型，逐帧只 drawImage）。
 */
(function (root) {
  'use strict';

  var ELEMENTS = ['leaf', 'firefly', 'mote', 'spark', 'rain', 'snow', 'bird', 'filament'];
  var MOTION = {fall: 0, rise: 1, drift: 2, wander: 3, fly: 4};

  function hash2(x, y) {
    var s = Math.sin(x * 127.1 + y * 311.7) * 43758.5453123;
    return s - Math.floor(s);
  }
  function h11(x) {
    var s = Math.sin(x * 127.1 + 7.0) * 43758.5453;
    return s - Math.floor(s);
  }

  /* ---------- sprite 预渲染：每种元素一张，逐帧只做变换 ---------- */
  var spriteCache = {};

  function makeCanvas(w, h) {
    var c = document.createElement('canvas');
    c.width = w; c.height = h;
    return c;
  }

  function sprite(el) {
    if (spriteCache[el]) return spriteCache[el];
    var S = 96, c = makeCanvas(S, S), g = c.getContext('2d');
    g.clearRect(0, 0, S, S);
    var cx = S / 2, cy = S / 2;
    if (el === 'leaf') {
      // 叶形：两条二次曲线围出，主脉 + 渐变
      var grad = g.createLinearGradient(cx - 18, cy - 40, cx + 18, cy + 40);
      grad.addColorStop(0, 'rgba(226,214,120,0.96)');
      grad.addColorStop(0.55, 'rgba(178,168,72,0.94)');
      grad.addColorStop(1, 'rgba(120,112,44,0.92)');
      g.fillStyle = grad;
      g.beginPath();
      g.moveTo(cx, cy - 40);
      g.quadraticCurveTo(cx + 26, cy - 6, cx, cy + 38);
      g.quadraticCurveTo(cx - 26, cy - 6, cx, cy - 40);
      g.closePath();
      g.fill();
      g.strokeStyle = 'rgba(96,88,34,0.55)';
      g.lineWidth = 1.6;
      g.beginPath(); g.moveTo(cx, cy - 38); g.lineTo(cx, cy + 34); g.stroke();
      // 柔边：整体做一次羽化（内缩 alpha）
      feather(g, S);
    } else if (el === 'mote') {
      var r = S * 0.30;
      var rg = g.createRadialGradient(cx, cy, 0, cx, cy, r);
      rg.addColorStop(0, 'rgba(255,252,240,0.85)');
      rg.addColorStop(0.45, 'rgba(255,246,220,0.35)');
      rg.addColorStop(1, 'rgba(255,244,210,0)');
      g.fillStyle = rg;
      g.fillRect(0, 0, S, S);
    } else if (el === 'firefly' || el === 'spark') {
      var warm = el === 'spark' ? ['rgba(255,236,180,1)', 'rgba(255,150,40,0.45)']
                                : ['rgba(255,246,200,1)', 'rgba(255,196,90,0.40)'];
      var rg2 = g.createRadialGradient(cx, cy, 0, cx, cy, S * 0.34);
      rg2.addColorStop(0, warm[0]);
      rg2.addColorStop(0.28, warm[1]);
      rg2.addColorStop(1, 'rgba(255,170,60,0)');
      g.fillStyle = rg2;
      g.fillRect(0, 0, S, S);
    } else if (el === 'snow') {
      g.strokeStyle = 'rgba(245,250,255,0.92)';
      g.lineWidth = 2.2;
      g.lineCap = 'round';
      for (var k = 0; k < 3; k++) {
        var a = k * Math.PI / 3;
        g.beginPath();
        g.moveTo(cx - Math.cos(a) * 13, cy - Math.sin(a) * 13);
        g.lineTo(cx + Math.cos(a) * 13, cy + Math.sin(a) * 13);
        g.stroke();
      }
      feather(g, S);
    } else if (el === 'rain') {
      g.strokeStyle = 'rgba(200,220,240,0.75)';
      g.lineWidth = 2;
      g.beginPath(); g.moveTo(cx, cy - 26); g.lineTo(cx, cy + 26); g.stroke();
      feather(g, S);
    } else if (el === 'bird') {
      g.strokeStyle = 'rgba(28,26,24,0.92)';
      g.lineWidth = 3.2;
      g.lineCap = 'round';
      g.beginPath();
      g.moveTo(cx - 26, cy + 6);
      g.quadraticCurveTo(cx - 10, cy - 12, cx, cy + 2);
      g.quadraticCurveTo(cx + 10, cy - 12, cx + 26, cy + 6);
      g.stroke();
      feather(g, S);
    } else {
      // filament：一条正弦细丝
      g.strokeStyle = 'rgba(150,205,255,0.65)';
      g.lineWidth = 1.6;
      g.beginPath();
      for (var x = 0; x <= S; x += 3) {
        var y = cy + Math.sin(x / S * Math.PI * 3) * 8;
        if (x === 0) g.moveTo(x, y); else g.lineTo(x, y);
      }
      g.stroke();
      feather(g, S);
    }
    spriteCache[el] = c;
    return c;
  }

  /* 把 sprite 的边缘做一层柔化：用自身 alpha 做一次轻微模糊 */
  function feather(g, S) {
    try {
      var tmp = makeCanvas(S, S), tg = tmp.getContext('2d');
      tg.drawImage(g.canvas, 0, 0);
      g.clearRect(0, 0, S, S);
      g.filter = 'blur(1.2px)';
      g.drawImage(tmp, 0, 0);
      g.filter = 'none';
    } catch (e) { /* 老 WebView 不支持 filter，忽略 */ }
  }

  var BOXSCALE = {leaf: 2.5, bird: 2.0, snow: 1.5, rain: 2.6, mote: 2.1,
                  spark: 2.3, firefly: 2.8, filament: 3.2};

  function Scene2D(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.ok = !!this.ctx;
    this.scene = null;
    this.layers = [];
    this.img = null;
    this.t = 0;
    this.seed = 0;
    this.audio = {bass: 0, mid: 0, high: 0, onset: 0, level: 0};
    this.raf = 0;
    this.running = false;
    this.paused = false;
    this._last = 0;
  }

  Scene2D.prototype.load = function (scene, imageUrl, opts) {
    var self = this;
    opts = opts || {};
    if (!this.ok || !scene) return Promise.reject(new Error('no 2d ctx or scene'));
    this.scene = scene;
    this.seed = (opts.seed === undefined) ? 0 : (opts.seed >>> 0);
    var build = (root.SceneRenderer && root.SceneRenderer.buildLayers) || null;
    var layers = build ? build(scene, this.seed) : (scene.layers || []);
    this.layers = layers.filter(function (l) { return l.type === 'particle'; });
    var w = (scene.canvas && scene.canvas[0]) || 720;
    this.canvas.width = w; this.canvas.height = w;
    // 预生成用到的 sprite
    this.layers.forEach(function (l) { sprite(l.element); });
    return new Promise(function (res, rej) {
      var im = new Image();
      im.crossOrigin = 'anonymous';
      im.onload = function () { self.img = im; res(self); };
      im.onerror = function () { rej(new Error('cover load failed')); };
      im.src = imageUrl;
    });
  };

  Scene2D.prototype.setAudio = function (a) {
    if (!a) return;
    this.audio.bass = a.bass || 0;
    this.audio.mid = a.mid || 0;
    this.audio.high = a.high || 0;
    this.audio.onset = a.onset || 0;
    this.audio.level = Math.max(this.audio.bass, this.audio.mid * 0.85, this.audio.onset * 0.6);
  };

  Scene2D.prototype._base = function (g, W, H) {
    var A = this.audio, L0 = (this.scene.layers && this.scene.layers[0]) || {}, P = L0.params || {};
    g.globalCompositeOperation = 'source-over';
    g.globalAlpha = 1;
    g.drawImage(this.img, 0, 0, W, H);

    // 光斑：低频亮度加权，缓慢游走（与 WebGL 版同一套公式）
    var lx = 0.30 * Math.sin(this.t * 0.13) + 0.48;
    var ly = 0.22 * Math.sin(this.t * 0.09 + 1.2) + 0.46;
    var relight = 0.16 + 0.30 * A.mid + 0.16 * A.bass;
    var rad = (P.spot_k ? 0.62 / Math.sqrt(P.spot_k / 3) : 0.62) * W;
    var rg = g.createRadialGradient(lx * W, ly * H, 0, lx * W, ly * H, rad);
    var top = Math.min(0.62, relight);
    rg.addColorStop(0, 'rgba(255,246,222,' + top.toFixed(3) + ')');
    rg.addColorStop(0.45, 'rgba(255,238,205,' + (top * 0.42).toFixed(3) + ')');
    rg.addColorStop(1, 'rgba(255,235,200,0)');
    g.globalCompositeOperation = 'screen';
    g.fillStyle = rg;
    g.fillRect(0, 0, W, H);

    // 低频压暗：让"呼吸"能被看出来（bass 越强边缘越沉）
    var vig = 0.10 + 0.42 * A.bass;
    var vg = g.createRadialGradient(W * 0.5, H * 0.52, W * 0.28, W * 0.5, H * 0.52, W * 0.78);
    vg.addColorStop(0, 'rgba(0,0,0,0)');
    vg.addColorStop(1, 'rgba(0,0,0,' + Math.min(0.55, vig).toFixed(3) + ')');
    g.globalCompositeOperation = 'multiply';
    g.fillStyle = vg;
    g.fillRect(0, 0, W, H);
    g.globalCompositeOperation = 'source-over';
  };

  Scene2D.prototype._particles = function (g, W, H) {
    var A = this.audio, t = this.t;
    var boxes = ((this.scene.layers[0] && this.scene.layers[0].text_boxes) || []);
    var base = Math.min(W, H);
    for (var li = 0; li < this.layers.length; li++) {
      var L = this.layers[li], P = L.params || {};
      var n = Math.min(48, L.count || 20);
      var life = P.life === undefined ? 10 : P.life;
      var size = P.size === undefined ? 0.04 : P.size;
      var sizeD = P.size_depth === undefined ? 0.028 : P.size_depth;
      var sway = P.sway === undefined ? 0.06 : P.sway;
      var spin = P.spin || 0;
      var asp = L.aspect === undefined ? 0.62 : L.aspect;
      var aBase = P.alpha === undefined ? 0.85 : P.alpha;
      var aFar = P.alpha_far === undefined ? 0.25 : P.alpha_far;
      var band = A[L.audio || 'mid'] || 0;
      var mo = MOTION[L.motion]; if (mo === undefined) mo = 0;
      var r = L.region || [0, 0, 1, 1];
      var ls = ((li + 1) * 0.6180339 + (this.seed % 997) * 0.001) % 1;
      var spr = sprite(L.element);
      var tint = L.color || [1, 1, 1];
      var lat = (0.025 + 0.045 * ls) * Math.sin(t * (0.035 + 0.02 * ls) + ls * 3);

      for (var i = 0; i < n; i++) {
        var fi = i + 0.5;
        var off = hash2(fi, 7.31) * life;
        var gait = (t + off) / life;
        var gen = Math.floor(gait), age = gait - gen;
        if (age < 0.02 || age > 0.985) continue;
        var seed = fi + gen * 97 + ls * 137;
        var hx = hash2(seed, 1), hy = hash2(seed, 4.3);
        var hd = hash2(seed, 9.1), hs = hash2(seed, 6.2);
        var dep = 0.30 + 0.70 * hd;
        var sx = r[0] + (r[2] - r[0]) * hx, sy = r[1] + (r[3] - r[1]) * hy;
        var px, py;
        if (mo === 0) { px = sx + sway * Math.sin(age * life * 0.9 + fi * 1.7 + ls * 6.283) * (0.4 + 0.6 * dep); py = sy + age * (r[3] - sy) + age * age * 0.18; }
        else if (mo === 1) { px = sx + sway * 0.6 * Math.sin(age * life * 1.1 + fi * 1.7) * dep; py = sy - age * (sy - (r[1] - 0.18)); }
        else if (mo === 2) { px = sx + age * ((r[2] + 0.2) - sx); py = sy + sway * 0.35 * Math.sin(age * life * 0.7 + fi); }
        else if (mo === 3) { px = sx + sway * Math.sin(age * life * 0.37 + fi * 1.3) * 0.6; py = sy + sway * Math.cos(age * life * 0.29 + fi * 2.1) * 0.6; }
        else { px = r[0] - (r[2] - r[0]) * 0.3 + age * (r[2] - r[0]) * 1.6; py = sy + sway * 0.2 * Math.sin(age * life * 1.4 + fi * 2.1); }
        px += lat; py += lat * 0.35;
        if (py < r[1] - 0.35 || py > r[3] + 0.35 || px < r[0] - 0.4 || px > r[2] + 0.4) continue;

        var mood = 0.5 + 0.5 * Math.sin(t * (0.045 + 0.03 * ls) + ls * 6.283);
        var eve = 0.5 + 0.5 * Math.sin(t * (0.10 + 0.09 * h11(seed)) + h11(seed * 2.3) * 6.283);
        var gateRaw = (mood * 0.62 + eve * 0.58 - 0.14) / 0.48;
        var gate = gateRaw < 0 ? 0 : (gateRaw > 1 ? 1 : gateRaw);
        var sz = (size + sizeD * dep) * (0.82 + 0.36 * eve);
        var alpha = ((aFar + (aBase - aFar) * dep) *
                     Math.min(1, age / 0.16) * Math.min(1, (1 - age) / 0.22) *
                     (0.12 + 1.05 * gate) * (0.62 + 0.72 * band));
        if (alpha <= 0.004) continue;

        // 文字区不落元素
        var inText = false;
        for (var b = 0; b < boxes.length; b++) {
          var bx = boxes[b];
          if (px > bx[0] - 0.02 && px < bx[2] + 0.02 && py > bx[1] - 0.02 && py < bx[3] + 0.02) { inText = true; break; }
        }
        if (inText) continue;

        var flipv = Math.cos(age * (2.2 + 1.6 * h11(seed * 1.7)) + seed);
        var rot = age * life * spin * (0.5 + hs) + fi * 1.7 + ls * 6.283;
        var box = BOXSCALE[L.element] || 2.2;
        var hpx = sz * base * box;
        var wpx = hpx;
        if (L.element === 'leaf') wpx = hpx * 0.70 * (0.45 + 0.55 * Math.abs(flipv));
        else if (L.element === 'bird') wpx = hpx * 1.15;
        else if (L.element === 'rain') wpx = hpx * 0.35;
        g.save();
        g.globalAlpha = Math.min(1, alpha);
        g.globalCompositeOperation = 'source-over';
        g.translate(px * W, py * H);
        if (rot) g.rotate(rot);
        g.transform(1, 0, 0, 1, 0, 0);
        g.drawImage(spr, -wpx / 2, -hpx / 2, wpx, hpx);
        g.restore();
      }
    }
  };

  Scene2D.prototype._draw = function () {
    var g = this.ctx, W = this.canvas.width, H = this.canvas.height;
    this._base(g, W, H);
    this._particles(g, W, H);
  };

  Scene2D.prototype.drawAt = function (t) { this.t = t; this._draw(); };

  Scene2D.prototype._loop = function (now) {
    if (!this.running) return;
    var dt = this._last ? Math.min((now - this._last) / 1000, 0.1) : 0;
    this._last = now;
    if (!this.paused) { this.t += dt; this._draw(); }
    this.raf = requestAnimationFrame(this._loop.bind(this));
  };

  Scene2D.prototype.start = function () {
    if (!this.ok || this.running) return;
    this.running = true; this._last = 0;
    this.raf = requestAnimationFrame(this._loop.bind(this));
  };
  Scene2D.prototype.stop = function () {
    this.running = false;
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
  };
  Scene2D.prototype.pause = function (p) { this.paused = !!p; };
  Scene2D.prototype.destroy = function () { this.stop(); this.img = null; };
  Scene2D.supports = function () {
    try { return !!document.createElement('canvas').getContext('2d'); } catch (e) { return false; }
  };

  root.Scene2D = Scene2D;
})(typeof window !== 'undefined' ? window : globalThis);
