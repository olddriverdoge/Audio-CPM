/* Scene2D — 场景渲染器的 Canvas2D 实现（WebGL2 不可用时的主路径）
 *
 * 与 SceneRenderer 同契约：load(scene, url, {seed}) / start / stop / pause /
 * setAudio / drawAt / destroy，数据来自同一份 scene.json。
 *
 * 与 WebGL 版的区别：每个元素有自己的「形状 + 物理轨迹」，不再共用 5 种通用 motion。
 * sprite 一次成型（缓存在离屏 canvas），逐帧只做 drawImage + 变换。
 */
(function (root) {
  'use strict';

  var S = 96, CX = S / 2, CY = S / 2;

  function h11(x) {
    var v = Math.sin(x * 127.1 + 7.0) * 43758.5453;
    return v - Math.floor(v);
  }
  function hash2(x, y) {
    var v = Math.sin(x * 127.1 + y * 311.7) * 43758.5453123;
    return v - Math.floor(v);
  }
  function clamp(v, a, b) { return v < a ? a : (v > b ? b : v); }
  function smooth(a, b, x) { var t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); }

  function mk() {
    var c = document.createElement('canvas');
    c.width = S; c.height = S;
    return c;
  }
  function blur(g, px) {
    try {
      var tmp = mk(), tg = tmp.getContext('2d');
      tg.drawImage(g.canvas, 0, 0);
      g.clearRect(0, 0, S, S);
      g.filter = 'blur(' + px + 'px)';
      g.drawImage(tmp, 0, 0);
      g.filter = 'none';
    } catch (e) { /* 老内核没有 filter */ }
  }

  /* ---------------- 形状：每个元素一张 sprite ---------------- */
  var SHAPE = {
    leaf: function (g) {
      var grad = g.createLinearGradient(CX - 18, CY - 40, CX + 18, CY + 40);
      grad.addColorStop(0, 'rgba(232,220,128,0.96)');
      grad.addColorStop(0.55, 'rgba(180,172,76,0.94)');
      grad.addColorStop(1, 'rgba(118,110,42,0.92)');
      g.fillStyle = grad;
      g.beginPath();
      g.moveTo(CX, CY - 40);
      g.quadraticCurveTo(CX + 26, CY - 6, CX, CY + 38);
      g.quadraticCurveTo(CX - 26, CY - 6, CX, CY - 40);
      g.closePath(); g.fill();
      g.strokeStyle = 'rgba(96,88,34,0.5)'; g.lineWidth = 1.5;
      g.beginPath(); g.moveTo(CX, CY - 37); g.lineTo(CX, CY + 33); g.stroke();
      blur(g, 1.1);
    },
    petal: function (g) {
      var grad = g.createLinearGradient(CX, CY - 26, CX, CY + 26);
      grad.addColorStop(0, 'rgba(255,246,250,0.95)');
      grad.addColorStop(0.6, 'rgba(248,206,222,0.92)');
      grad.addColorStop(1, 'rgba(226,160,190,0.86)');
      g.fillStyle = grad;
      g.beginPath();
      g.moveTo(CX, CY - 26);
      g.bezierCurveTo(CX + 22, CY - 14, CX + 18, CY + 16, CX, CY + 24);
      g.bezierCurveTo(CX - 18, CY + 16, CX - 22, CY - 14, CX, CY - 26);
      g.closePath(); g.fill();
      blur(g, 1.0);
    },
    feather: function (g) {
      g.strokeStyle = 'rgba(238,236,232,0.92)';
      g.lineWidth = 2.4; g.lineCap = 'round';
      g.beginPath(); g.moveTo(CX, CY - 34); g.quadraticCurveTo(CX + 6, CY, CX, CY + 30); g.stroke();
      g.lineWidth = 1.1; g.strokeStyle = 'rgba(230,228,224,0.6)';
      for (var i = -26; i <= 22; i += 6) {
        var w = 15 * (1 - Math.abs(i + 4) / 34);
        g.beginPath(); g.moveTo(CX, CY + i); g.lineTo(CX + w, CY + i + 7); g.stroke();
        g.beginPath(); g.moveTo(CX, CY + i); g.lineTo(CX - w, CY + i + 7); g.stroke();
      }
      blur(g, 1.0);
    },
    dandelion: function (g) {
      g.strokeStyle = 'rgba(246,246,240,0.75)'; g.lineWidth = 0.9;
      for (var k = 0; k < 14; k++) {
        var a = k / 14 * Math.PI * 2;
        g.beginPath(); g.moveTo(CX, CY + 10);
        g.lineTo(CX + Math.cos(a) * 22, CY + 10 - Math.abs(Math.sin(a)) * 22 - 4); g.stroke();
      }
      g.fillStyle = 'rgba(250,250,244,0.85)';
      g.beginPath(); g.arc(CX, CY + 10, 2.6, 0, 6.284); g.fill();
      g.strokeStyle = 'rgba(210,204,180,0.7)'; g.lineWidth = 1.2;
      g.beginPath(); g.moveTo(CX, CY + 12); g.lineTo(CX, CY + 34); g.stroke();
      blur(g, 1.1);
    },
    pollen: function (g) {
      var r = g.createRadialGradient(CX, CY, 0, CX, CY, 12);
      r.addColorStop(0, 'rgba(255,250,214,0.95)');
      r.addColorStop(0.5, 'rgba(246,232,160,0.45)');
      r.addColorStop(1, 'rgba(240,224,150,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
    },
    dust: function (g) {
      var r = g.createRadialGradient(CX, CY, 0, CX, CY, 10);
      r.addColorStop(0, 'rgba(255,255,250,0.55)');
      r.addColorStop(1, 'rgba(255,255,250,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
    },
    ember: function (g) {
      var r = g.createRadialGradient(CX, CY, 0, CX, CY, 20);
      r.addColorStop(0, 'rgba(255,246,206,1)');
      r.addColorStop(0.22, 'rgba(255,170,72,0.9)');
      r.addColorStop(0.55, 'rgba(226,96,28,0.42)');
      r.addColorStop(1, 'rgba(180,60,10,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
    },
    spark: function (g) {
      var r = g.createRadialGradient(CX, CY, 0, CX, CY, 16);
      r.addColorStop(0, 'rgba(255,255,244,1)');
      r.addColorStop(0.3, 'rgba(255,238,180,0.8)');
      r.addColorStop(1, 'rgba(255,200,90,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
    },
    bubble: function (g) {
      g.strokeStyle = 'rgba(226,244,255,0.85)'; g.lineWidth = 1.8;
      g.beginPath(); g.arc(CX, CY, 17, 0, 6.284); g.stroke();
      g.strokeStyle = 'rgba(255,255,255,0.95)'; g.lineWidth = 1.2;
      g.beginPath(); g.arc(CX, CY, 17, -1.95, -1.15); g.stroke();
      g.fillStyle = 'rgba(210,236,255,0.10)';
      g.beginPath(); g.arc(CX, CY, 16, 0, 6.284); g.fill();
      blur(g, 0.8);
    },
    smoke: function (g) {
      var r = g.createRadialGradient(CX, CY, 0, CX, CY, 34);
      r.addColorStop(0, 'rgba(226,226,232,0.30)');
      r.addColorStop(0.55, 'rgba(212,214,222,0.16)');
      r.addColorStop(1, 'rgba(205,208,216,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
    },
    mist: function (g) {
      var r = g.createRadialGradient(CX, CY, 0, CX, CY, 42);
      r.addColorStop(0, 'rgba(240,244,250,0.20)');
      r.addColorStop(1, 'rgba(235,240,248,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
    },
    snow: function (g) {
      g.strokeStyle = 'rgba(246,250,255,0.92)'; g.lineWidth = 2.0; g.lineCap = 'round';
      for (var k = 0; k < 3; k++) {
        var a = k * Math.PI / 3;
        g.beginPath();
        g.moveTo(CX - Math.cos(a) * 12, CY - Math.sin(a) * 12);
        g.lineTo(CX + Math.cos(a) * 12, CY + Math.sin(a) * 12);
        g.stroke();
      }
      blur(g, 0.8);
    },
    rain: function (g) {
      var grad = g.createLinearGradient(CX, CY - 30, CX, CY + 30);
      grad.addColorStop(0, 'rgba(210,228,246,0)');
      grad.addColorStop(0.5, 'rgba(214,232,250,0.8)');
      grad.addColorStop(1, 'rgba(214,232,250,0)');
      g.strokeStyle = grad; g.lineWidth = 1.8; g.lineCap = 'round';
      g.beginPath(); g.moveTo(CX, CY - 30); g.lineTo(CX, CY + 30); g.stroke();
    },
    bird: function (g) {
      g.strokeStyle = 'rgba(26,24,22,0.9)'; g.lineWidth = 3.0; g.lineCap = 'round';
      g.beginPath();
      g.moveTo(CX - 24, CY + 6);
      g.quadraticCurveTo(CX - 9, CY - 11, CX, CY + 2);
      g.quadraticCurveTo(CX + 9, CY - 11, CX + 24, CY + 6);
      g.stroke();
      blur(g, 0.9);
    },
    butterfly: function (g) {
      g.fillStyle = 'rgba(252,226,172,0.88)';
      g.beginPath(); g.ellipse(CX - 9, CY - 6, 12, 15, -0.4, 0, 6.284); g.fill();
      g.beginPath(); g.ellipse(CX + 9, CY - 6, 12, 15, 0.4, 0, 6.284); g.fill();
      g.fillStyle = 'rgba(196,148,84,0.85)';
      g.beginPath(); g.ellipse(CX - 8, CY + 8, 8, 10, -0.3, 0, 6.284); g.fill();
      g.beginPath(); g.ellipse(CX + 8, CY + 8, 8, 10, 0.3, 0, 6.284); g.fill();
      g.strokeStyle = 'rgba(64,50,34,0.85)'; g.lineWidth = 2;
      g.beginPath(); g.moveTo(CX, CY - 18); g.lineTo(CX, CY + 16); g.stroke();
      blur(g, 1.0);
    },
    moth: function (g) {
      g.fillStyle = 'rgba(226,214,190,0.7)';
      g.beginPath(); g.ellipse(CX - 10, CY - 2, 13, 11, -0.5, 0, 6.284); g.fill();
      g.beginPath(); g.ellipse(CX + 10, CY - 2, 13, 11, 0.5, 0, 6.284); g.fill();
      g.fillStyle = 'rgba(150,138,120,0.8)';
      g.beginPath(); g.ellipse(CX, CY + 2, 4, 10, 0, 0, 6.284); g.fill();
      blur(g, 1.2);
    },
    star: function (g) {
      g.strokeStyle = 'rgba(250,252,255,0.9)'; g.lineWidth = 1.3;
      g.beginPath(); g.moveTo(CX - 16, CY); g.lineTo(CX + 16, CY); g.stroke();
      g.beginPath(); g.moveTo(CX, CY - 16); g.lineTo(CX, CY + 16); g.stroke();
      var r = g.createRadialGradient(CX, CY, 0, CX, CY, 12);
      r.addColorStop(0, 'rgba(255,255,255,0.95)');
      r.addColorStop(1, 'rgba(210,226,255,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
      blur(g, 0.9);
    },
    firefly: function (g) {
      var r = g.createRadialGradient(CX, CY, 0, CX, CY, 22);
      r.addColorStop(0, 'rgba(255,250,206,1)');
      r.addColorStop(0.24, 'rgba(255,214,110,0.72)');
      r.addColorStop(1, 'rgba(255,186,60,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
    },
    filament: function (g) {
      g.strokeStyle = 'rgba(156,208,255,0.62)'; g.lineWidth = 1.5;
      g.beginPath();
      for (var x = 0; x <= S; x += 3) {
        var y = CY + Math.sin(x / S * Math.PI * 3) * 7;
        if (x === 0) g.moveTo(x, y); else g.lineTo(x, y);
      }
      g.stroke();
      blur(g, 1.1);
    },
    foam: function (g) {
      g.fillStyle = 'rgba(236,246,255,0.55)';
      for (var i = 0; i < 5; i++) {
        var a = h11(i + 3) * 6.283, d = 4 + h11(i + 9) * 12;
        g.beginPath(); g.arc(CX + Math.cos(a) * d, CY + Math.sin(a) * d, 2 + h11(i) * 3, 0, 6.284); g.fill();
      }
      blur(g, 1.3);
    },
    ripple: function (g) {
      g.strokeStyle = 'rgba(212,238,255,0.55)'; g.lineWidth = 1.2;
      g.beginPath(); g.ellipse(CX, CY, 24, 7, 0, 0, 6.284); g.stroke();
      g.beginPath(); g.ellipse(CX, CY, 14, 4, 0, 0, 6.284); g.stroke();
      blur(g, 1.0);
    }
  };

  /* ---------------- 物理轨迹：每个元素一套 ----------------
   * 入参：a=年龄 0..1，L=寿命内参数，dep=深度 0.3..1，r=region
   * 出参：{x,y,s(缩放系数),rot(额外旋转),flip(翻面 0..1)}
   */
  var MOVE = {
    // 叶片：斜向下 + 摆振 + 翻滚（真实落叶是螺旋下坠）
    leaf: function (a, ph, dep, r, sw, ls) {
      var fall = a * (r[3] - r[1]) * 1.05;
      return {
        x: 0.055 * sw * Math.sin(a * 5.6 + ph) * (0.5 + dep) + 0.03 * sw * Math.sin(a * 11.3 + ph * 1.7),
        y: fall * (0.75 + 0.5 * a),
        rot: a * 7.5 + ph,
        flip: Math.cos(a * 9.0 + ph * 2.0)
      };
    },
    // 花瓣：螺旋下坠，横向摆幅更大、旋转更慢
    petal: function (a, ph, dep, r, sw) {
      var rad = 0.07 * sw * (0.6 + 0.5 * dep);
      return {
        x: rad * Math.sin(a * 8.4 + ph) * (1 - a * 0.45),
        y: a * (r[3] - r[1]) * 0.95,
        rot: a * 4.2 + ph,
        flip: Math.cos(a * 5.1 + ph)
      };
    },
    // 羽毛：钟摆式横摆，几乎匀速下落
    feather: function (a, ph, dep, r, sw) {
      return {
        x: 0.10 * sw * Math.sin(a * 3.1 + ph) * Math.pow(1 - a * 0.7, 0.6),
        y: a * (r[3] - r[1]) * 0.75,
        rot: 0.45 * Math.sin(a * 3.1 + ph),
        flip: Math.cos(a * 4.0 + ph)
      };
    },
    // 蒲公英种子：上升 + 之字，旋转缓慢
    dandelion: function (a, ph, dep, r, sw) {
      return {
        x: 0.07 * sw * Math.sin(a * 6.8 + ph) + 0.02 * sw * Math.sin(a * 15 + ph),
        y: -a * (r[3] - r[1]) * 0.9,
        rot: a * 2.4 + ph,
        flip: 1
      };
    },
    // 花粉：慢速湍流漂浮
    pollen: function (a, ph, dep, r, sw) {
      return {
        x: 0.06 * sw * Math.sin(a * 2.3 + ph) + 0.025 * sw * Math.sin(a * 6.1 + ph * 2.3),
        y: -a * 0.35 * sw + 0.02 * Math.sin(a * 4.7 + ph),
        rot: 0, flip: 1
      };
    },
    // 尘埃：几乎悬停，只做极慢漂移
    dust: function (a, ph, dep, r, sw) {
      return {
        x: 0.035 * sw * Math.sin(a * 1.7 + ph),
        y: -a * 0.18 * sw + 0.012 * Math.cos(a * 2.9 + ph),
        rot: 0, flip: 1
      };
    },
    // 余烬：向上窜，带卷曲，越升越淡越小
    ember: function (a, ph, dep, r, sw) {
      return {
        x: 0.05 * sw * Math.sin(a * 4.4 + ph) * (0.4 + dep * 0.8),
        y: -a * (r[3] - r[1]) * 1.15 * (0.8 + 0.5 * dep),
        rot: 0,
        flip: 1
      };
    },
    // 火星：快速斜向上直冲
    spark: function (a, ph, dep, r, sw) {
      return {
        x: 0.10 * sw * a * Math.sin(ph * 6.0),
        y: -a * (r[3] - r[1]) * 1.5,
        rot: 0, flip: 1
      };
    },
    // 气泡：上升 + 左右摇摆 + 末端上浮加速（并轻微膨胀）
    bubble: function (a, ph, dep, r, sw) {
      return {
        x: 0.045 * sw * Math.sin(a * 7.2 + ph),
        y: -a * (r[3] - r[1]) * 0.95 - a * a * 0.04,
        rot: 0, flip: 1
      };
    },
    // 烟：上升途中横向扩散
    smoke: function (a, ph, dep, r, sw) {
      return {
        x: 0.07 * sw * (a * a) * Math.sin(ph * 6.283) + 0.03 * sw * Math.sin(a * 2.2 + ph),
        y: -a * (r[3] - r[1]) * 0.85,
        rot: 0, flip: 1
      };
    },
    // 雾：几乎不动的横向缓移
    mist: function (a, ph, dep, r, sw) {
      return {x: a * 0.22 * sw, y: 0.012 * Math.sin(a * 1.3 + ph), rot: 0, flip: 1};
    },
    snow: function (a, ph, dep, r, sw) {
      return {
        x: 0.045 * sw * Math.sin(a * 3.3 + ph) + 0.02 * sw * Math.sin(a * 7.7 + ph * 2),
        y: a * (r[3] - r[1]) * 0.68,
        rot: a * 1.6 + ph, flip: 1
      };
    },
    rain: function (a, ph, dep, r) {
      return {x: 0.012 * (a - 0.5), y: a * (r[3] - r[1]) * 1.4, rot: 0, flip: 1};
    },
    // 鸟：横向掠过 + 轻微起伏
    bird: function (a, ph, dep, r, sw) {
      var dir = Math.sin(ph * 3.1) >= 0 ? 1 : -1;
      return {
        x: dir * (a - 0.5) * (r[2] - r[0]) * 1.3,
        y: 0.045 * Math.sin(a * 4.4 + ph),
        rot: 0, flip: Math.sin(a * 22 + ph)
      };
    },
    // 蝴蝶：横向之字飞行（方向由相位决定），同时缓慢爬升
    butterfly: function (a, ph, dep, r, sw) {
      var dir = Math.sin(ph * 2.7) >= 0 ? 1 : -1;
      return {
        x: dir * (a - 0.5) * (r[2] - r[0]) * 0.65
           + 0.03 * sw * Math.sin(a * 17.3 + ph) + 0.015 * sw * Math.sin(a * 29.1 + ph),
        y: -a * (r[3] - r[1]) * 0.35 + 0.035 * Math.sin(a * 12.7 + ph),
        rot: 0.3 * Math.sin(a * 9 + ph),
        flip: Math.sin(a * 26 + ph)
      };
    },
    moth: function (a, ph, dep, r, sw) {
      return {
        x: 0.055 * sw * Math.sin(a * 5.2 + ph),
        y: 0.055 * sw * Math.cos(a * 4.1 + ph) - a * 0.06,
        rot: 0.2 * Math.sin(a * 6 + ph),
        flip: Math.sin(a * 18 + ph)
      };
    },
    // 星：几乎静止，只做微小上浮
    star: function (a, ph, dep, r, sw) {
      return {x: 0.008 * Math.sin(a * 1.1 + ph), y: -a * 0.02 * sw, rot: 0, flip: 1};
    },
    firefly: function (a, ph, dep, r, sw) {
      return {
        x: 0.065 * sw * Math.sin(a * 4.6 + ph),
        y: 0.05 * sw * Math.cos(a * 3.7 + ph * 1.4),
        rot: 0, flip: 1
      };
    },
    filament: function (a, ph, dep, r, sw) {
      return {
        x: a * (r[2] - r[0]) * 0.55,
        y: 0.03 * sw * Math.sin(a * 9 + ph),
        rot: 0, flip: 1
      };
    },
    foam: function (a, ph, dep, r, sw) {
      return {
        x: a * (r[2] - r[0]) * 0.5,
        y: -a * 0.10 * sw + 0.01 * Math.sin(a * 6 + ph),
        rot: 0, flip: 1
      };
    },
    ripple: function (a, ph, dep, r, sw) {
      return {x: 0.02 * Math.sin(a * 2.2 + ph), y: 0.006 * Math.cos(a * 1.9 + ph), rot: 0, flip: 1};
    }
  };

  var BOX = {
    leaf: 2.5, petal: 2.2, feather: 2.4, dandelion: 2.4, pollen: 1.6, dust: 1.3,
    ember: 2.0, spark: 2.2, bubble: 2.2, smoke: 3.6, mist: 5.0, snow: 1.5,
    rain: 2.6, bird: 2.0, butterfly: 2.4, moth: 1.9, star: 1.7, firefly: 2.6,
    filament: 3.0, foam: 2.0, ripple: 3.0
  };
  // 透明度包络：不同类型有自己的淡入淡出节奏
  var FADE = {
    ember: [0.10, 0.55], spark: [0.05, 0.35], smoke: [0.22, 0.70], mist: [0.30, 0.75],
    star: [0.20, 0.30], bubble: [0.08, 0.18], butterfly: [0.16, 0.30], bird: [0.12, 0.25]
  };

  var spriteCache = {};
  function sprite(el, tint) {
    var key = el + (tint ? '|' + tint : '');
    if (spriteCache[key]) return spriteCache[key];
    var c = mk(), g = c.getContext('2d');
    (SHAPE[el] || SHAPE.dust)(g);
    if (tint) {
      // 保形染色：只改色相，保留原 sprite 的 alpha 边缘
      g.globalCompositeOperation = 'source-atop';
      g.fillStyle = tint;
      g.globalAlpha = 1.0;
      g.fillRect(0, 0, S, S);
      g.globalAlpha = 1;
      g.globalCompositeOperation = 'source-over';
    }
    spriteCache[key] = c;
    return c;
  }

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
    this.bind = null;      // base.params.bindings 编译后的光照绑定
    this.shades = null;    // 8 个方向的光照烘焙（软光叠加）
    this.light = {x: 0.5, y: 0.45};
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
    this.layers.forEach(function (l) { sprite(l.element, l.tint); });
    return new Promise(function (res, rej) {
      var im = new Image();
      im.crossOrigin = 'anonymous';
      im.onload = function () {
        self.img = im;
        try {
          var b0 = (scene.layers && scene.layers[0] && scene.layers[0].bindings) || {};
          self.bind = {};
          Object.keys(b0).forEach(function (k) {
            try { self.bind[k] = new Function('t', 'a', 'with(Math){return (' + b0[k] + ')}'); }
            catch (e) { self.bind[k] = null; }
          });
          self.shades = self._bakeShades(im, 256);
        } catch (e) { self.shades = null; }
        res(self);
      };
      im.onerror = function () { rej(new Error('cover load failed')); };
      im.src = imageUrl;
    });
  };

  /* 绑定表达式求值：与 WebGL 路径共用同一份 scene.json 语义 */
  Scene2D.prototype._bind = function (key, t, a, dflt) {
    var f = this.bind && this.bind[key];
    if (!f) return dflt;
    try {
      var v = f(t, a);
      return isFinite(v) ? v : dflt;
    } catch (e) { return dflt; }
  };

  /* 用亮度梯度估一张"伪法线"，再把 8 个方向的光照各烘一张软光图。
     每帧按光源方位混合两张 → 光扫过封面时高光/暗面跟着表面走势变化，才有立体感。 */
  Scene2D.prototype._bakeShades = function (im, RW) {
    var c = document.createElement('canvas');
    c.width = RW; c.height = RW;
    var g = c.getContext('2d');
    g.drawImage(im, 0, 0, RW, RW);
    var d = g.getImageData(0, 0, RW, RW).data;
    var lum = new Float32Array(RW * RW);
    for (var i = 0, p = 0; i < d.length; i += 4, p++) {
      lum[p] = (d[i] * 0.299 + d[i + 1] * 0.587 + d[i + 2] * 0.114) / 255;
    }
    // 轻度模糊，压掉纹理噪点（3x3 均值两遍）
    var blur = new Float32Array(RW * RW);
    for (var pass = 0; pass < 2; pass++) {
      for (var y = 0; y < RW; y++) {
        for (var x = 0; x < RW; x++) {
          var s = 0, n = 0;
          for (var dy = -1; dy <= 1; dy++) {
            var yy = y + dy; if (yy < 0 || yy >= RW) continue;
            for (var dx = -1; dx <= 1; dx++) {
              var xx = x + dx; if (xx < 0 || xx >= RW) continue;
              s += lum[yy * RW + xx]; n++;
            }
          }
          blur[y * RW + x] = s / n;
        }
      }
      lum = blur; blur = new Float32Array(RW * RW);
    }
    var nxs = new Float32Array(RW * RW), nys = new Float32Array(RW * RW);
    var k = 3.2;
    for (var y2 = 0; y2 < RW; y2++) {
      for (var x2 = 0; x2 < RW; x2++) {
        var xl = lum[y2 * RW + Math.max(0, x2 - 1)], xr = lum[y2 * RW + Math.min(RW - 1, x2 + 1)];
        var yu = lum[Math.max(0, y2 - 1) * RW + x2], yd = lum[Math.min(RW - 1, y2 + 1) * RW + x2];
        nxs[y2 * RW + x2] = -(xr - xl) * 0.5 * k;
        nys[y2 * RW + x2] = -(yd - yu) * 0.5 * k;
      }
    }
    var out = [];
    var dirs = 8;
    for (var s2 = 0; s2 < dirs; s2++) {
      var ang = s2 / dirs * Math.PI * 2;
      var lx = Math.cos(ang), ly = Math.sin(ang);
      var cv2 = document.createElement('canvas');
      cv2.width = RW; cv2.height = RW;
      var g2 = cv2.getContext('2d');
      var img2 = g2.createImageData(RW, RW);
      var o = img2.data;
      for (var q = 0, j = 0; q < RW * RW; q++, j += 4) {
        var nx = nxs[q], ny = nys[q];
        var nz = 1 / Math.sqrt(nx * nx + ny * ny + 1);
        var dot = (nx * lx + ny * ly) * nz + nz * 0.55;   // 斜上方来光
        var v = 128 + 118 * Math.max(-1, Math.min(1, dot));
        o[j] = o[j + 1] = o[j + 2] = v; o[j + 3] = 255;
      }
      g2.putImageData(img2, 0, 0);
      out.push(cv2);
    }
    return out;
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
    var A = this.audio, t = this.t;
    g.globalCompositeOperation = 'source-over';
    g.globalAlpha = 1;
    g.drawImage(this.img, 0, 0, W, H);

    // 光源位置与各项强度：优先走 scene.json 的 bindings（和 WebGL 同一套表达式）
    var lx = this._bind('light_x', t, A, 0.5 + 0.30 * Math.sin(t * 0.35));
    var ly = this._bind('light_y', t, A, 0.47 + 0.20 * Math.sin(t * 0.27 + 1.2));
    this.light.x = lx; this.light.y = ly;
    var relight = this._bind('relight', t, A, 0.26 + 0.26 * A.mid);
    var spec = this._bind('spec_amt', t, A, 0.04 + 0.10 * A.onset);
    var shadow = this._bind('shadow_bass', t, A, 0.10 + 0.26 * A.bass);
    var glintH = this._bind('glint_high', t, A, 0.03 + 0.06 * A.high);
    var glintO = this._bind('glint_onset', t, A, 0.04 + 0.12 * A.onset);
    var breath = this._bind('subject_breath', t, A, 0.10 + 0.14 * A.mid);

    // ① 表面光照：按光源方位混合两张烘焙软光图（这张是"立体感"的来源）
    if (this.shades && this.shades.length) {
      var dirs = this.shades.length;
      var ang = Math.atan2(ly - 0.5, lx - 0.5);
      var f = (ang / (Math.PI * 2)) * dirs;
      var i0 = ((Math.floor(f) % dirs) + dirs) % dirs;
      var i1 = (i0 + 1) % dirs;
      var wgt = f - Math.floor(f);
      var amt = Math.max(0.12, Math.min(0.95, 0.24 + 0.85 * relight));
      g.globalCompositeOperation = 'soft-light';
      g.globalAlpha = amt * (1 - wgt) * 1.25;
      g.drawImage(this.shades[i0], 0, 0, W, H);
      g.globalAlpha = amt * wgt * 1.25;
      g.drawImage(this.shades[i1], 0, 0, W, H);
      g.globalAlpha = 1;
      g.globalCompositeOperation = 'source-over';
    }

    // ② 主体呼吸光：光源中心的暖色泛光（随中频/起音呼吸）
    var rad = (0.56 + 0.10 * Math.sin(t * 0.9)) * W;
    var rg = g.createRadialGradient(lx * W, ly * H, 0, lx * W, ly * H, Math.max(W * 0.30, rad));
    var top = Math.min(0.66, 0.12 + relight * 0.72 + breath * 0.34);
    rg.addColorStop(0, 'rgba(255,247,226,' + top.toFixed(3) + ')');
    rg.addColorStop(0.38, 'rgba(255,238,206,' + (top * 0.40).toFixed(3) + ')');
    rg.addColorStop(1, 'rgba(255,236,204,0)');
    g.globalCompositeOperation = 'screen';
    g.fillStyle = rg;
    g.fillRect(0, 0, W, H);

    // ③ 镜面高光：小半径、跟着光源走，起音时闪一下
    var sr = (0.16 + 0.05 * A.high + 0.05 * glintO) * W;
    var sg = g.createRadialGradient(lx * W, ly * H, 0, lx * W, ly * H, sr);
    sg.addColorStop(0, 'rgba(255,255,248,' + Math.min(0.50, spec + glintH + glintO * 0.6).toFixed(3) + ')');
    sg.addColorStop(0.45, 'rgba(255,250,232,' + Math.min(0.16, spec * 0.5).toFixed(3) + ')');
    sg.addColorStop(1, 'rgba(255,250,235,0)');
    g.fillStyle = sg;
    g.fillRect(0, 0, W, H);

    // ④ 对侧暗面：把"受光/背光"拉出来，比全屏压暗更有体积感
    var ox = (1 - lx) * W, oy = (1 - ly) * H;
    var dr = (0.55 + 0.15 * A.bass) * W;
    var dg = g.createRadialGradient(ox, oy, 0, ox, oy, dr);
    dg.addColorStop(0, 'rgba(0,0,0,' + Math.min(0.62, shadow * 1.15).toFixed(3) + ')');
    dg.addColorStop(1, 'rgba(0,0,0,0)');
    g.globalCompositeOperation = 'multiply';
    g.fillStyle = dg;
    g.fillRect(0, 0, W, H);

    // ⑤ 边缘压暗（保留一点，别盖掉④）
    var vig = 0.08 + 0.22 * A.bass;
    var vg = g.createRadialGradient(W * 0.5, H * 0.52, W * 0.34, W * 0.5, H * 0.52, W * 0.80);
    vg.addColorStop(0, 'rgba(0,0,0,0)');
    vg.addColorStop(1, 'rgba(0,0,0,' + Math.min(0.36, vig).toFixed(3) + ')');
    g.fillStyle = vg;
    g.fillRect(0, 0, W, H);
    g.globalCompositeOperation = 'source-over';
    g.globalAlpha = 1;
  };

  Scene2D.prototype._particles = function (g, W, H) {
    var A = this.audio, t = this.t;
    var boxes = ((this.scene.layers[0] && this.scene.layers[0].text_boxes) || []);
    var base = Math.min(W, H);

    for (var li = 0; li < this.layers.length; li++) {
      var L = this.layers[li], P = L.params || {};
      var el = L.element;
      var move = MOVE[el] || MOVE.dust;
      var n = Math.min(40, L.count || 18);
      var life = P.life === undefined ? 10 : P.life;
      var size = P.size === undefined ? 0.03 : P.size;
      var sizeD = P.size_depth === undefined ? 0.02 : P.size_depth;
      var sway = P.sway === undefined ? 0.06 : P.sway;
      var spin = P.spin || 0;
      var aBase = P.alpha === undefined ? 0.85 : P.alpha;
      var aFar = P.alpha_far === undefined ? 0.25 : P.alpha_far;
      var band = A[L.audio || 'mid'] || 0;
      var r = L.region || [0, 0, 1, 1];
      var ls = ((li + 1) * 0.6180339 + (this.seed % 997) * 0.001) % 1;
      var spr = sprite(el, L.tint);
      var box = BOX[el] || 2.0;
      var fade = FADE[el] || [0.16, 0.22];
      var lat = (0.02 + 0.03 * ls) * Math.sin(t * (0.03 + 0.02 * ls) + ls * 3.0);

      for (var i = 0; i < n; i++) {
        var fi = i + 0.5;
        var off = hash2(fi, 7.31) * life;
        var gait = (t + off) / life;
        var gen = Math.floor(gait), age = gait - gen;
        if (age < 0.015 || age > 0.99) continue;
        var seed = fi + gen * 97 + ls * 137;
        var hx = hash2(seed, 1), hy = hash2(seed, 4.3);
        var hd = hash2(seed, 9.1), hs = hash2(seed, 6.2);
        var dep = 0.30 + 0.70 * hd;
        var sx = r[0] + (r[2] - r[0]) * hx, sy = r[1] + (r[3] - r[1]) * hy;
        var m = move(age, fi * 1.7 + ls * 6.283, dep, r, sway);
        var px = sx + m.x + lat;
        var py = sy + m.y + lat * 0.35;
        if (py < r[1] - 0.4 || py > r[3] + 0.4 || px < r[0] - 0.45 || px > r[2] + 0.45) continue;

        // 丰度：慢周期 + 每个粒子自己的相位 → 元素会"分批出现/消退"
        var mood = 0.5 + 0.5 * Math.sin(t * (0.045 + 0.03 * ls) + ls * 6.283);
        var eve = 0.5 + 0.5 * Math.sin(t * (0.10 + 0.09 * h11(seed)) + h11(seed * 2.3) * 6.283);
        var gate = smooth(0.14, 0.62, mood * 0.62 + eve * 0.58);

        // 速度：随音频能量轻微加速（不是位移跳变，是轨迹参数缩放）
        var spd = 0.85 + 0.30 * band;
        var envIn = smooth(0, fade[0], age), envOut = 1 - smooth(1 - fade[1], 1, age);
        var alpha = (aFar + (aBase - aFar) * dep) * envIn * envOut *
                    (0.45 + 0.75 * gate) * (0.72 + 0.50 * band) * (0.62 + 0.38 * dep);
        if (alpha <= 0.005) continue;

        // 气泡/烟/雾随年龄长大
        var grow = 1;
        if (el === 'bubble') grow = 0.8 + 0.5 * age;
        else if (el === 'smoke' || el === 'mist') grow = 0.7 + 1.3 * age;
        else if (el === 'ember' || el === 'spark') grow = 1.15 - 0.45 * age;

        var inText = false;
        for (var b = 0; b < boxes.length; b++) {
          var bx = boxes[b];
          if (px > bx[0] - 0.02 && px < bx[2] + 0.02 && py > bx[1] - 0.02 && py < bx[3] + 0.02) { inText = true; break; }
        }
        if (inText) continue;

        var sz = (size + sizeD * dep) * (0.85 + 0.30 * eve) * spd;
        var hpx = sz * base * box * grow;
        var wpx = hpx;
        if (el === 'leaf' || el === 'petal') wpx = hpx * 0.72 * (0.45 + 0.55 * Math.abs(m.flip || 1));
        else if (el === 'feather') wpx = hpx * 0.55;
        else if (el === 'dandelion') wpx = hpx * 0.80;
        else if (el === 'bird') wpx = hpx * 1.20;
        else if (el === 'rain') wpx = hpx * 0.30;
        else if (el === 'butterfly' || el === 'moth') wpx = hpx * (0.55 + 0.65 * Math.abs(m.flip || 1));
        else if (el === 'ripple' || el === 'foam') wpx = hpx * 1.15;

        var rot = (m.rot || 0) + (spin ? age * life * spin * (0.5 + hs) : 0);

        g.save();
        g.globalAlpha = Math.min(1, alpha);
        g.translate(px * W, py * H);
        if (rot) g.rotate(rot);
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
  Scene2D.elements = Object.keys(SHAPE);
  Scene2D.motionTable = MOVE;   // 供自动化测试校验每个元素的物理轨迹
  Scene2D.shapeTable = SHAPE;
  Scene2D.supports = function () {
    try { return !!document.createElement('canvas').getContext('2d'); } catch (e) { return false; }
  };

  root.Scene2D = Scene2D;
})(typeof window !== 'undefined' ? window : globalThis);
