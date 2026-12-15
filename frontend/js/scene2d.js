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
  function gul(v) { return v > 0.06 ? v : 0; }

  function smooth(a, b, x) {
    // a≈b 时（整张封面几乎没有清晰度差异，比如纯渐变底）不能除出 NaN，退化成硬阶跃
    if (!(b - a > 1e-4)) return x > a ? 1 : 0;
    var t = clamp((x - a) / (b - a), 0, 1);
    return t * t * (3 - 2 * t);
  }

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
    },
    ash: function (g) {
      // 灰烬：不规则小片 + 一点暗边，像烧过的纸屑
      g.fillStyle = 'rgba(196,190,182,0.85)';
      g.beginPath();
      g.moveTo(CX - 7, CY - 4); g.lineTo(CX + 2, CY - 9); g.lineTo(CX + 8, CY + 2);
      g.lineTo(CX + 1, CY + 8); g.lineTo(CX - 6, CY + 4); g.closePath(); g.fill();
      g.strokeStyle = 'rgba(70,66,62,0.55)'; g.lineWidth = 0.8; g.stroke();
      blur(g, 1.3);
    },
    seed: function (g) {
      // 带绒毛的种子（柳絮/蒲公英籽）
      g.strokeStyle = 'rgba(244,242,232,0.7)'; g.lineWidth = 0.8;
      for (var k = 0; k < 9; k++) {
        var a = -Math.PI / 2 + (k - 4) * 0.16;
        g.beginPath(); g.moveTo(CX, CY + 6);
        g.lineTo(CX + Math.cos(a) * 20, CY + 6 + Math.sin(a) * 20); g.stroke();
      }
      g.fillStyle = 'rgba(238,226,204,0.92)';
      g.beginPath(); g.ellipse(CX, CY + 8, 3, 5, 0, 0, 6.284); g.fill();
      blur(g, 1.0);
    },
    sakura: function (g) {
      // 五瓣樱花瓣，比 petal 更小更碎
      g.fillStyle = 'rgba(255,226,236,0.92)';
      for (var i = 0; i < 5; i++) {
        var ang = i / 5 * Math.PI * 2 - Math.PI / 2;
        g.beginPath();
        g.ellipse(CX + Math.cos(ang) * 7, CY + Math.sin(ang) * 7, 6.5, 4.2, ang, 0, 6.284);
        g.fill();
      }
      g.fillStyle = 'rgba(255,248,240,0.9)';
      g.beginPath(); g.arc(CX, CY, 2.2, 0, 6.284); g.fill();
      blur(g, 1.0);
    },
    spore: function (g) {
      // 孢子：亮核 + 一圈很淡的光晕 + 短尾
      var r = g.createRadialGradient(CX, CY, 0, CX, CY, 13);
      r.addColorStop(0, 'rgba(226,255,236,0.95)');
      r.addColorStop(0.35, 'rgba(168,236,196,0.40)');
      r.addColorStop(1, 'rgba(140,220,180,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
      g.strokeStyle = 'rgba(200,244,216,0.35)'; g.lineWidth = 1;
      g.beginPath(); g.moveTo(CX, CY + 3); g.lineTo(CX + 3, CY + 15); g.stroke();
    },
    plankton: function (g) {
      // 浮游微光：更小更冷，成对出现
      var r = g.createRadialGradient(CX - 4, CY, 0, CX - 4, CY, 9);
      r.addColorStop(0, 'rgba(198,246,255,0.85)');
      r.addColorStop(1, 'rgba(150,220,255,0)');
      g.fillStyle = r; g.fillRect(0, 0, S, S);
      g.fillStyle = 'rgba(210,250,255,0.55)';
      g.beginPath(); g.arc(CX + 7, CY + 5, 1.8, 0, 6.284); g.fill();
    },
    streak: function (g) {
      // 光条：横向拉长的柔光，用来做"扫过"的感觉
      var lg = g.createLinearGradient(CX - 34, CY, CX + 34, CY);
      lg.addColorStop(0, 'rgba(255,255,255,0)');
      lg.addColorStop(0.5, 'rgba(255,252,240,0.62)');
      lg.addColorStop(1, 'rgba(255,255,255,0)');
      g.fillStyle = lg;
      g.beginPath(); g.ellipse(CX, CY, 34, 1.8, 0, 0, 6.284); g.fill();
      blur(g, 1.4);
    },
    bead: function (g) {
      // 露珠：透明球 + 一点高光
      var r = g.createRadialGradient(CX - 3, CY - 4, 0, CX, CY, 11);
      r.addColorStop(0, 'rgba(255,255,255,0.9)');
      r.addColorStop(0.45, 'rgba(226,242,250,0.42)');
      r.addColorStop(1, 'rgba(200,226,240,0.05)');
      g.fillStyle = r;
      g.beginPath(); g.arc(CX, CY, 10, 0, 6.284); g.fill();
      g.strokeStyle = 'rgba(255,255,255,0.5)'; g.lineWidth = 0.9;
      g.beginPath(); g.arc(CX, CY, 9.5, 0, 6.284); g.stroke();
    },
    wisp: function (g) {
      // 烟丝：一条细长 S 曲线，比 smoke 更"丝"
      g.strokeStyle = 'rgba(232,230,226,0.42)'; g.lineWidth = 1.6; g.lineCap = 'round';
      g.beginPath();
      g.moveTo(CX, CY + 26);
      g.bezierCurveTo(CX + 16, CY + 10, CX - 16, CY - 6, CX + 4, CY - 26);
      g.stroke();
      blur(g, 1.6);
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
    },
    // 新元素各自的物理：灰烬被上升气流托着又往下掉，种子螺旋，光条横穿，露珠几乎不动
    ash: function (a, ph, dep, r, sw) {
      var heat = 0.55 + 0.45 * Math.sin(a * 3.1 + ph);
      return {x: 0.05 * Math.sin(a * 2.6 + ph) + 0.02 * Math.sin(a * 7.3),
              y: -0.10 * a + 0.05 * a * a - 0.02 * heat * a,
              rot: 1.1 * a + ph, flip: heat};
    },
    seed: function (a, ph, dep, r, sw) {
      var spin = a * 4.2 + ph;
      return {x: 0.10 * a * Math.cos(spin), y: 0.20 * a + 0.03 * Math.sin(spin * 0.7),
              rot: spin * 0.6, flip: 0.5 + 0.5 * Math.cos(spin)};
    },
    sakura: function (a, ph, dep, r, sw) {
      return {x: 0.16 * a + 0.05 * Math.sin(a * 5.1 + ph),
              y: 0.30 * a + 0.02 * Math.cos(a * 4.3 + ph),
              rot: (a * 3.4 + ph) * (1 + 0.4 * Math.sin(a * 2.0)), flip: 0.55 + 0.45 * Math.sin(a * 6.2 + ph)};
    },
    spore: function (a, ph, dep, r, sw) {
      return {x: 0.04 * Math.sin(a * 1.7 + ph) + 0.01 * Math.sin(a * 6.0),
              y: -0.18 * a + 0.01 * Math.cos(a * 3.3 + ph),
              rot: 0.4 * Math.sin(a * 2.0), flip: 1};
    },
    plankton: function (a, ph, dep, r, sw) {
      return {x: 0.03 * Math.sin(a * 1.3 + ph) + 0.015 * Math.sin(a * 4.1 + ph * 2),
              y: 0.012 * a + 0.02 * Math.sin(a * 1.9 + ph),
              rot: 0, flip: 1};
    },
    streak: function (a, ph, dep, r, sw) {
      return {x: (a - 0.5) * 1.1, y: 0.03 * Math.sin(a * 2.4 + ph), rot: 0.05 * Math.sin(a * 3), flip: 1};
    },
    bead: function (a, ph, dep, r, sw) {
      return {x: 0.006 * Math.sin(a * 1.1 + ph), y: 0.05 * a, rot: 0, flip: 1};
    },
    wisp: function (a, ph, dep, r, sw) {
      return {x: 0.07 * a + 0.04 * Math.sin(a * 1.6 + ph), y: -0.16 * a,
              rot: 0.25 * Math.sin(a * 1.2 + ph), flip: 1};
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

  // 微光遮罩按封面 URL 复用：同专辑切曲共用同一张封面，不必每次重烘（约 0.3~0.6s）
  var shimCache = {}, shimOrder = [], bandCache = {}, bandOrder = [];
  function shimGet(url) { return url ? shimCache[url] : null; }
  function shimPut(url, v) {
    if (!url) return;
    shimCache[url] = v;
    shimOrder.push(url);
    while (shimOrder.length > 3) { delete shimCache[shimOrder.shift()]; }
  }

  function bandGet(url) { return url ? bandCache[url] : null; }
  function bandPut(url, v) {
    if (!url) return;
    bandCache[url] = v;
    bandOrder.push(url);
    while (bandOrder.length > 3) { delete bandCache[bandOrder.shift()]; }
  }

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
    this.shim = null;      // 封面自高光的三层羽化微光（点/线）
    this.bands = null;     // 近/中/远三层权重（清晰度=对焦，锐=近）
    this.blurImg = null;    // 预烘的失焦副本来做"阵风"虚化
    this.light = {x: 0.5, y: 0.45};
  }

  Scene2D.prototype.load = function (scene, imageUrl, opts) {
    var self = this;
    opts = opts || {};
    if (!this.ok || !scene) return Promise.reject(new Error('no 2d ctx or scene'));
    this.scene = scene;
    this.seed = (opts.seed === undefined) ? 0 : (opts.seed >>> 0);
    this.shimOn = opts.shimmer !== false;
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
        // 缓存键必须带上 scene 版本与文字框：同一张封面升级后重新算出 text_boxes 时，
        // 旧的无保护烘焙不能再命中，否则文字保护在本次会话里静默失效。
        var ck = imageUrl;
        try {
          var L0c = (scene.layers && scene.layers[0]) || {};
          ck = imageUrl + '|' + (scene.v || '') + '|' + JSON.stringify(L0c.text_boxes || []);
        } catch (e) { ck = imageUrl; }
        try {
          self.shim = shimGet(ck) || self._bakeShimmer(im);
          if (self.shim) shimPut(ck, self.shim);
        } catch (e) { self.shim = null; }
        try { self._textMask = self._makeTextMask(); } catch (e) { self._textMask = null; }
        // 文字层必须在所有图层（底图 + 分层 + 文字框）都识别完之后再建；
        // 元素跨层的深度计划也用同一份已完成的图层信息算。
        try {
          self.textLayer = self._bakeTextLayer(im, self.canvas.width,
            (self.scene.layers[0] && self.scene.layers[0].text_boxes) || []);
        } catch (e) { self.textLayer = null; }
        try { self._depthPlan = self._assignDepthPlan(40); } catch (e) { self._depthPlan = null; }
        try {
          var pk = bandGet(ck);
          if (!pk) {
            pk = {bands: self._bakeBands(im, 256), blur: self._bakeBlur(im, self.canvas.width)};
            bandPut(ck, pk);
          }
          self.bands = pk.bands;
          self.blurImg = pk.blur;
        } catch (e) { self.bands = null; self.blurImg = null; }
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

  /* 微光层（shimmer）：从封面自身的高对比度像素里"长"出可运动的点状/线状高光。
     做法：亮度做高通 → 点状（散景光斑，高亮 + 局部高对比 + 有彩度）
           与线状（叶片边缘、金属环、逆光轮廓，梯度大且偏亮）两张权重图，
     再叠成远/中/近三层羽化图层。每层独立漂移、独立呼吸，叠加（lighter）回画面。
     这样即使把光场和元素全关掉，封面本身也会自己闪、自己流动。 */
  Scene2D.prototype._bakeShimmer = function (im, padMul) {
    var RW = 320;
    var c = document.createElement('canvas');
    c.width = RW; c.height = RW;
    var g = c.getContext('2d');
    g.drawImage(im, 0, 0, RW, RW);
    var d = g.getImageData(0, 0, RW, RW).data;
    var N = RW * RW;
    var lum = new Float32Array(N), r0 = new Float32Array(N),
        g0 = new Float32Array(N), b0 = new Float32Array(N);
    for (var i = 0, p = 0; i < d.length; i += 4, p++) {
      r0[p] = d[i] / 255; g0[p] = d[i + 1] / 255; b0[p] = d[i + 2] / 255;
      lum[p] = r0[p] * 0.299 + g0[p] * 0.587 + b0[p] * 0.114;
    }
    /* ---- 文字保护区（OCR 框）----
     * 标题/水印那一片不能有任何闪烁：那里本来对比度最高，掩膜一抓就是文字笔画，
     * 光点在字上跳会把封面直接毁掉。做法是给每个 OCR 框加一圈羽化保护带，
     * 框内权重 0，框外 pad 距离内平滑升到 1，把它乘进点状/线状/层权重里。
     * 字多的封面（框面积大）自动收窄保护带，否则整张图会被保护到没有效果。 */
    var boxes = ((this.scene && this.scene.layers && this.scene.layers[0]
                  && this.scene.layers[0].text_boxes) || []);
    var cov = 0;
    for (var bi0 = 0; bi0 < boxes.length; bi0++) {
      var bb0 = boxes[bi0];
      cov += Math.max(0, bb0[2] - bb0[0]) * Math.max(0, bb0[3] - bb0[1]);
    }
    cov = Math.min(0.92, cov);
    var pm = (padMul === undefined ? 1 : padMul);
    var pad = 0.042 * pm * Math.max(0.32, Math.min(1, 1 - cov / 0.55));
    var tx = new Float32Array(N);
    for (var q0 = 0; q0 < N; q0++) tx[q0] = 1;
    if (boxes.length) {
      for (var y0 = 0; y0 < RW; y0++) {
        var ny0 = (y0 + 0.5) / RW;
        for (var x0 = 0; x0 < RW; x0++) {
          var nx0 = (x0 + 0.5) / RW, ww = 1;
          for (var bi1 = 0; bi1 < boxes.length; bi1++) {
            var bx1 = boxes[bi1];
            // 切比雪夫距离：框内为负，框外为正（归一化单位）
            var dd = Math.max(bx1[0] - nx0, nx0 - bx1[2], bx1[1] - ny0, ny0 - bx1[3]);
            var kk = (dd + 0.22 * pad) / Math.max(1e-4, 0.95 * pad);
            if (kk < 1) {
              if (kk < 0) kk = 0;
              var sm = kk * kk * (3 - 2 * kk);            // smoothstep 羽化边
              if (sm < ww) ww = sm;
            }
          }
          tx[y0 * RW + x0] = ww;
        }
      }
    }

    // 两遍 3x3 均值 → 低频底（用于算局部对比与梯度）。
    // 注意别让 low 和 lum 指向同一个数组，否则 lc 恒为 0，点状权重会整片失效。
    var low = new Float32Array(N), tmpB = new Float32Array(N), src = lum;
    for (var pass = 0; pass < 2; pass++) {
      for (var y = 0; y < RW; y++) {
        for (var x = 0; x < RW; x++) {
          var s = 0, n = 0;
          for (var dy = -1; dy <= 1; dy++) {
            var yy = y + dy; if (yy < 0 || yy >= RW) continue;
            for (var dx = -1; dx <= 1; dx++) {
              var xx = x + dx; if (xx < 0 || xx >= RW) continue;
              s += src[yy * RW + xx]; n++;
            }
          }
          tmpB[y * RW + x] = s / n;
        }
      }
      low.set(tmpB);
      src = low;
      tmpB = new Float32Array(N);
    }
    var mag = new Float32Array(N);
    for (var y2 = 0; y2 < RW; y2++) {
      for (var x2 = 0; x2 < RW; x2++) {
        var xl = low[y2 * RW + Math.max(0, x2 - 1)], xr = low[y2 * RW + Math.min(RW - 1, x2 + 1)];
        var yu = low[Math.max(0, y2 - 1) * RW + x2], yd = low[Math.min(RW - 1, y2 + 1) * RW + x2];
        mag[y2 * RW + x2] = Math.sqrt((xr - xl) * (xr - xl) + (yd - yu) * (yd - yu)) * 0.5;
      }
    }
    // 点状 / 线状权重
    var dot = new Float32Array(N), line = new Float32Array(N);
    var sumR = 0, sumG = 0, sumB = 0, wsum = 0;
    for (var q = 0; q < N; q++) {
      var L = lum[q], lc = Math.abs(lum[q] - low[q]);
      var mx = Math.max(r0[q], g0[q], b0[q]), mn = Math.min(r0[q], g0[q], b0[q]);
      var sat = mx > 0.001 ? (mx - mn) / mx : 0;
      var wd = smooth(0.30, 0.66, L) * smooth(0.010, 0.060, lc) * (0.55 + 0.45 * smooth(0.10, 0.45, sat));
      var wl = smooth(0.040, 0.135, mag[q]) * (0.30 + 0.70 * smooth(0.12, 0.52, L));
      var tw0 = tx[q];
      dot[q] = wd * tw0; line[q] = wl * tw0;
      var w = Math.max(wd, wl);
      if (w > 0.35) { sumR += r0[q] * w; sumG += g0[q] * w; sumB += b0[q] * w; wsum += w; }
    }
    var palette = wsum > 0.5
      ? [(sumR / wsum), (sumG / wsum), (sumB / wsum)] : [1, 1, 1];

    // 远/中/近三层：权重配比与羽化半径不同 → 叠在一起有视差，不像一张贴图在平移
    var plans = [
      {wd: 0.62, wl: 0.20, blurPx: 1.1, gain: 0.51, amp: 0.0110, sp: 0.055, phase: 0.0},
      {wd: 0.82, wl: 0.52, blurPx: 2.5, gain: 0.46, amp: 0.0200, sp: 0.083, phase: 2.1},
      {wd: 0.38, wl: 0.86, blurPx: 4.6, gain: 0.39, amp: 0.0300, sp: 0.115, phase: 4.4}
    ];
    var out = [];
    for (var k = 0; k < plans.length; k++) {
      var pl = plans[k];
      var cv = document.createElement('canvas');
      cv.width = RW; cv.height = RW;
      var cg = cv.getContext('2d');
      var img = cg.createImageData(RW, RW);
      var o = img.data;
      var any = 0;
      for (var q2 = 0, j = 0; q2 < N; q2++, j += 4) {
        var w0 = dot[q2] * pl.wd + line[q2] * pl.wl;
        if (w0 <= 0.004) { o[j + 3] = 0; continue; }
        // 抬高对比：高光要"亮得起来"，否则整层叠上去只有一两个灰阶的变化
        var a = Math.min(1, Math.pow(Math.min(1, w0), 0.68) * 1.85) * pl.gain;
        // 颜色跟随封面本身：拉一点饱和度并抬亮度，才能在 lighter 下亮起来
        var rr = r0[q2], gg = g0[q2], bb = b0[q2];
        var lu = rr * 0.299 + gg * 0.587 + bb * 0.114;
        rr = Math.min(1, 0.5 * lu + 1.15 * (rr - lu) + 0.14);
        gg = Math.min(1, 0.5 * lu + 1.15 * (gg - lu) + 0.14);
        bb = Math.min(1, 0.5 * lu + 1.15 * (bb - lu) + 0.14);
        var sc2 = 1 / Math.max(rr, gg, bb, 0.18);
        if (sc2 < 1) { rr *= sc2; gg *= sc2; bb *= sc2; }
        o[j] = rr * 255; o[j + 1] = gg * 255; o[j + 2] = bb * 255; o[j + 3] = a * 255;
        any += a;
      }
      cg.putImageData(img, 0, 0);
      // 羽化：整层再模糊一次，边缘不会有硬块
      try {
        var tmpc = document.createElement('canvas');
        tmpc.width = RW; tmpc.height = RW;
        tmpc.getContext('2d').drawImage(cv, 0, 0);
        cg.clearRect(0, 0, RW, RW);
        cg.filter = 'blur(' + pl.blurPx + 'px)';
        cg.drawImage(tmpc, 0, 0);
        cg.filter = 'none';
        // 模糊会摊薄峰值，补一次自叠加把亮度找回来（仍是同一条羽化边缘）
        cg.globalCompositeOperation = 'lighter';
        cg.globalAlpha = 0.85;
        cg.drawImage(cv, 0, 0);
        cg.globalAlpha = 1;
        cg.globalCompositeOperation = 'source-over';
      } catch (e) { /* 无 filter 时保留原样 */ }
      out.push({c: cv, base: pl.gain, amp: pl.amp, sp: pl.sp, phase: pl.phase,
                rot: 0.012 + 0.008 * k, pulse: 0.014 + 0.010 * k,
                brSp: 0.19 + 0.11 * k, tw: 2.1 + 0.6 * k, density: any / N});
    }

    // 点状高光：把散景/灯点抽成一个个独立光点，各自漂移、各自闪——
    // 只有这样"点"才看得出来在动；整层平移只会整体变亮，看不出闪。
    var cand = [];
    for (var y3 = 1; y3 < RW - 1; y3++) {
      for (var x3 = 1; x3 < RW - 1; x3++) {
        var q3 = y3 * RW + x3;
        // 光点候选：散景本身就是"亮而平滑"的一块，所以亮度峰值也算，不能只看局部对比
        var mxs = Math.max(r0[q3], g0[q3], b0[q3]), mns = Math.min(r0[q3], g0[q3], b0[q3]);
        var sats = mxs > 0.001 ? (mxs - mns) / mxs : 0;
        var w3 = Math.max(dot[q3] * 1.25, smooth(0.30, 0.68, lum[q3]) * (0.62 + 0.38 * sats)) * tx[q3];
        if (w3 < 0.30) continue;
        // 3x3 局部极大：只看亮度平台（散景中心），dot 只当加权
        var lq = lum[q3];
        if (lq < lum[q3 - 1] || lq < lum[q3 + 1] ||
            lq < lum[q3 - RW] || lq < lum[q3 + RW]) continue;
        cand.push([w3, x3, y3]);
      }
    }
    cand.sort(function (a, b) { return b[0] - a[0]; });
    var glints = [], taken = [];
    for (var ci = 0; ci < cand.length && glints.length < 90; ci++) {
      var cw = cand[ci], cx2 = cw[1], cy2 = cw[2], okc = true;
      for (var gi = 0; gi < taken.length; gi++) {
        var tdx = taken[gi][0] - cx2, tdy = taken[gi][1] - cy2;
        if (tdx * tdx + tdy * tdy < 36) { okc = false; break; }   // 6px 内只留最亮的一个
      }
      if (!okc) continue;
      taken.push([cx2, cy2]);
      var gq = cy2 * RW + cx2;
      var gr = r0[gq], gg2 = g0[gq], gb = b0[gq];
      var glu = gr * 0.299 + gg2 * 0.587 + gb * 0.114;
      gr = Math.min(1, 0.40 * glu + 1.30 * (gr - glu) + 0.22);
      gg2 = Math.min(1, 0.40 * glu + 1.30 * (gg2 - glu) + 0.20);
      gb = Math.min(1, 0.40 * glu + 1.30 * (gb - glu) + 0.16);
      var hs = h11(cx2 * 0.37 + cy2 * 1.13);
      glints.push({
        x: cx2 / RW, y: cy2 / RW,
        r: 0.0045 + 0.0130 * cw[0] * (0.7 + 0.6 * hs),
        col: [gr, gg2, gb],
        w: cw[0],
        ph: hs * 6.283,
        tw: 0.55 + 1.55 * h11(cx2 * 1.7 + cy2 * 0.61),   // 有的慢闪、有的快闪
        dr: 0.004 + 0.016 * h11(cx2 * 2.3 + cy2 * 0.9),  // 各自漂移半径
        sp: 0.040 + 0.075 * h11(cx2 * 0.7 + cy2 * 2.1)
      });
    }

    // 字特别多/字特别大的封面：保护带把光点快吃光了，就收窄保护带重烤一次。
    // 宁可文字边上留一点点微光，也不能整张封面一个光点都没有。
    if (boxes.length && glints.length < 10 && pm > 0.4) {
      return this._bakeShimmer(im, 0.35);
    }
    var info = {layers: out.length, glints: glints.length, cand: cand.length,
                palette: palette, textBoxes: boxes.length, textCover: +cov.toFixed(2),
                textPad: +pad.toFixed(3), version: 'shimmer-4'};
    return {layers: out, glints: glints, palette: palette, info: info};
  };

  /* 文字区的屏幕空间掩膜：烘焙时已经让字上权重归零，但微光层会整体缩放 1.04、
     光点还会自己漂移，邻近的高光仍会被"带"进字上（"字上还在跳"就是这个）。
     这里再补一道屏幕空间裁剪：微光+光点先画到离屏，用带软边的掩膜挖掉文字区，
     再叠加回主画布。掩膜只在有 OCR 框时生成，没文字框的封面不付这个代价。 */
  Scene2D.prototype._makeTextMask = function () {
    var SH = this.shim, W = this.canvas.width, H = this.canvas.height;
    var inf = SH && SH.info;
    var L0 = (this.scene && this.scene.layers && this.scene.layers[0]) || {};
    var boxes = L0.text_boxes || [];
    if (!inf || !inf.textBoxes || !boxes.length) return null;
    var pad = Math.max(0.028, (inf.textPad || 0.03) * 1.15);
    var c = document.createElement('canvas');
    c.width = W; c.height = H;
    var m = c.getContext('2d');
    m.fillStyle = '#fff'; m.fillRect(0, 0, W, H);
    m.globalCompositeOperation = 'destination-out';
    var blur = Math.max(2, pad * W * 0.85);
    for (var i = 0; i < boxes.length; i++) {
      var b = boxes[i];
      var x0 = (b[0] - pad * 0.35) * W, y0 = (b[1] - pad * 0.35) * H;
      var w0 = (b[2] - b[0] + pad * 0.7) * W, h0 = (b[3] - b[1] + pad * 0.7) * H;
      m.save();
      try { m.filter = 'blur(' + blur.toFixed(1) + 'px)'; } catch (e) {}
      m.fillStyle = '#000';
      m.fillRect(x0, y0, w0, h0);
      m.restore();
    }
    m.globalCompositeOperation = 'source-over';
    return c;
  };

  /* ---------------- 调参表 v2：四个旋钮，其余全部内置 ----------------
   * v1 把 18 个分析系数和 5×6 权重全摆在外面，结果是"调了看不懂、看不懂就调不动"。
   * v2 只留人耳能判断的量：
   *   amt     强度（整体亮多少）
   *   speed   速度（漂移快慢）
   *   sparkle 闪烁（细闪/高光抖动的幅度）
   *   depth   起伏（跟随音乐的深浅，0 = 恒定，1 = 全幅）
   *   smooth  平滑（越小越跟手，越大越稳）
   * 分析侧全部改成自适应：AGC 归一 + 相对上升量触发拍点，
   * 压缩得很狠的流行乐也能跑满量程（这是"没变化"的根因）。 */
  /* v3：强度不再跟拍点走，改由"段落能量"驱动；thr 的语义变成「高潮触发阈值」。
   *   amt/speed/sparkle/depth/smooth 是呈现系数（1.0 = 标定值，不要靠调它们找效果）；
   *   sens 只放大"被音频驱动的那一部分"，thr 决定段落抬升多少才算一次高潮触发。 */
  var TUNE = {v: 4, amt: 1.00, speed: 1.00, sparkle: 1.00, depth: 1.00, smooth: 0.50,
              sens: 1.00, thr: 20.0};
  function cloneTune(t) {
    var o = {v: 4};
    var src = t || TUNE;
    var RANGE = {sens: [0.2, 3], thr: [12, 28]};
    Object.keys(TUNE).forEach(function (k) {
      if (k === 'v') return;
      var val = Number(src[k]);
      var rg = RANGE[k] || [0, 3];
      o[k] = isFinite(val) ? Math.max(rg[0], Math.min(rg[1], val)) : TUNE[k];
    });
    return o;
  }
  /* 分析步进用的时钟。默认墙钟；测试里可注入，便于"同一段音乐、不同轮询频率"
   * 跑出可比较的曲线（声谱展开 = 60Hz + 48ms 两套节拍同时问）。 */
  var _nowMs = function () {
    return (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
  };
  Scene2D.setClock = function (fn) {
    _nowMs = (typeof fn === 'function') ? fn : function () {
      return (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
    };
  };
  Scene2D.nowMs = function () { return _nowMs(); };

  Scene2D.tuneDefaults = cloneTune(TUNE);

  Scene2D.prototype.setAudio = function (a) {
    if (!a) return;
    this.audio.bass = a.bass || 0;
    this.audio.mid = a.mid || 0;
    this.audio.high = a.high || 0;
    // onset 做"峰保持 + 慢衰减"：音频 tap 只有 15~20Hz，拍点有时只有一两帧，
    // 直接赋值会被下一帧的 0 冲掉，节奏分析就永远看不到拍。
    var on = Math.max(0, Math.min(1, a.onset || 0));
    // 峰保持的衰减也按秒：否则声谱展开（高频轮询）时"保持"会被迅速抽干，
    // 拍点的痕迹反而变短——同一首歌的观感取决于哪个面板开着。
    var nowS = _nowMs();
    var dS = this._sWallMs ? (nowS - this._sWallMs) / 1000 : 0.048;
    this._sWallMs = nowS;
    if (!(dS > 0)) dS = 0.048;
    var kept = (this.audio.onset || 0) * Math.pow(0.5, Math.min(0.3, dS) / 0.149);
    this.audio.onset = Math.max(on, kept < 0.04 ? 0 : kept);
    this.audio.level = Math.max(this.audio.bass * 0.95, this.audio.mid, this.audio.high * 0.8, on * 0.55);
    // 峰值保持到下一次分析步进为止：分析按 33Hz 步进，音频可能以 200Hz 送来，
    // 不保持就会"谁采到算谁"，同一首歌的幅度随轮询频率上下飘 20%+。
    var H = this._held || (this._held = {bass: 0, mid: 0, high: 0, onset: 0});
    H.bass = Math.max(H.bass, this.audio.bass);
    H.mid = Math.max(H.mid, this.audio.mid);
    H.high = Math.max(H.high, this.audio.high);
    H.onset = Math.max(H.onset, on);
    this._analyze();
  };

  /* 音频 → 一个归一化的"能量"E（0~1）+ 拍点脉冲。
   *
   * 为什么不再用绝对值：
   *   现代流行乐的电平几乎被压平（副歌和主歌都是 -8 LUFS），
   *   绝对值驱动会让 amt 长期贴着上限 → 看上去"一动不动"。
   *   这里用 3 秒滑窗的 p15/p85 做 AGC 归一：安静段自动映射到 0，副歌映射到 1，
   *   于是同一首歌内部就有了看得见的起伏，跨歌曲也不用重新标定。
   *
   * 拍点用"E 相对慢包络的上升量"，阈值按近期最大上升量自适应，
   * 并带 140ms 不应期 —— 稳定音量不会持续触发（v1 的 bug：onset 恒定 → ratio 恒 > 阈值
   * → 每帧都重置拍点 → beat 钉在 1，整幅画面死平）。
   */
  /* 音频 → 归一化能量 E + 拍点脉冲。
   *
   * 参考 MilkDrop/Butterchurn 的做法（它们能"一看就在跟音乐"，靠的不是平滑，而是三件事）：
   *   1) 用**即时**的频段能量，不做长平滑；
   *   2) 每个频段各自按"近期最大"归一（AGC），所以不同音量/不同歌曲都在 0~1 里跑满；
   *   3) 拍点 = 即时能量高于"慢平均 + 动态余量"，并带不应期，而不是"比值 > 常数"。
   *
   * 之前的实现用 3s 分位数归一：音乐被压平时 p15≈p85，E 会一直贴着 0，
   * 于是"滑块有用、音乐没用"。这里换成相对平均值的抬升量，天然有起伏。
   */
  /* 定步长积分：分析永远按 1/30 秒一步推进，跟"每秒被问几次"无关。
   * 声谱面板展开时它以 60Hz 调桥，主循环 48ms 定时器还会被 CPU 挤得抖，
   * 旧实现"来一次算一次"（每帧 64 帧窗口 + 每帧固定平滑系数）导致
   * 展开声谱 → 窗口缩水、E 被铺满 → 疯狂闪；收起 → 回到慢节奏。
   * 现在多问几次只是把时间攒起来，1Hz 和 120Hz 问出来的曲线是同一条。 */
  Scene2D.prototype._analyze = function () {
    var nowMs0 = _nowMs();
    var dtRaw = this._aWallMs ? (nowMs0 - this._aWallMs) / 1000 : 0.048;
    this._aWallMs = nowMs0;
    if (!(isFinite(dtRaw) && dtRaw > 0)) dtRaw = 0.048;
    var acc = (this._aAcc || 0) + Math.min(0.5, dtRaw);
    if (acc < 0.025) { this._aAcc = acc; return; }      // 最快 40Hz，再密就攒着
    var dt = Math.min(0.15, acc);                        // 步长取"真实经过时间"
    this._aAcc = 0;
    this._analyzeStep(dt);
  };

  Scene2D.prototype._analyzeStep = function (dt) {
    var A = this.audio, T = this.tune || TUNE;
    var nowMs = _nowMs();
    var now = this.t || 0;

    /* ---- 步进时钟：只认墙钟的真实经过时间，与"被谁、多久问一次"彻底解耦 ----
     * 声谱面板展开时它以 60Hz 直接调 Java 桥，主循环的 48ms 定时器在 CPU 挤占下还会抖。
     * 旧实现"来一次算一次"（每帧 64 帧窗口 + 每帧固定平滑系数），于是谁问得勤谁决定节奏：
     * 展开声谱 → 窗口缩水到 0.7s、E 被铺满 → 疯狂闪；收起 → 回到慢节奏。
     * 现在按累计时间步进，多出来的调用先攒着，1Hz 和 120Hz 问出来的结果完全一致。 */
    /* ---- 每频段归一：除以 2.6 秒（真实时间）中位数 ----
     * 用中位数而不是最大值：底噪≈1.0、鼓点≈1.1~1.3，才有"抬起来"的余量；
     * 用"近期最大"的话鼓点自己成了参照，之后每个鼓点都正好 1.0，永远不触发。 */
    var WIN = 2.6;
    var HB = this._bh || (this._bh = {bass: [], mid: [], high: []});
    var HT = this._bhT || (this._bhT = []);
    var BE = this._rbE || (this._rbE = []);
    var H = this._held || (this._held = {bass: 0, mid: 0, high: 0, onset: 0});
    var raw = {bass: Math.max(H.bass, A.bass || 0), mid: Math.max(H.mid, A.mid || 0),
               high: Math.max(H.high, A.high || 0)};
    H.bass = A.bass || 0; H.mid = A.mid || 0; H.high = A.high || 0; H.onset = 0;
    var med = function (arr, fb) {
      if (arr.length < 6) return fb;
      var c = arr.slice().sort(function (x, y) { return x - y; });
      return c[Math.floor(c.length * 0.5)];
    };
    var mb = {bass: med(HB.bass, Math.max(0.05, raw.bass)),
              mid: med(HB.mid, Math.max(0.05, raw.mid)),
              high: med(HB.high, Math.max(0.05, raw.high))};
    var bn = {
      bass: raw.bass / Math.max(0.04, mb.bass),
      mid: raw.mid / Math.max(0.04, mb.mid),
      high: raw.high / Math.max(0.04, mb.high)
    };
    this._bn = bn;

    // ---- 即时能量（MilkDrop: beat = max(bass, mid, treb)）----
    var beatE = Math.max(bn.bass, bn.mid, bn.high);
    var kAvg = 1 - Math.pow(0.5, dt / 3.3);
    var avg = this._avgE = (this._avgE === undefined) ? beatE : this._avgE + (beatE - this._avgE) * kAvg;

    // 窗内中位数（拍点基准 + E 的标定基准），同一份时间戳
    var srt = BE.slice().sort(function (x, y) { return x - y; });
    var medBE = srt.length ? srt[Math.floor(srt.length * 0.5)] : beatE;

    /* ---- 整体能量 E：相对底噪抬升了多少 ----
     * 噪声（±3%）只给 0.1 左右，真实鼓点（≥15%）才接近 1。
     * 之前用百分位（秩）会把 3% 的噪声也铺满 0~1 —— 声谱一展开就"疯狂闪"正是这么来的。 */
    var rel = beatE / Math.max(0.08, medBE || 1);
    var warm = HT.length >= 8;                       // 窗口没攒够不做归一，否则启动噪声=满幅
    var Eraw = warm ? Math.max(0, Math.min(1, (rel - 1) / 0.14)) : 0;
    var kE = 1 - Math.pow(0.5, dt / 0.080);          // 平滑系数按秒，不按帧
    var E = this._E === undefined ? Eraw : this._E + (Eraw - this._E) * kE;
    this._E = E;
    // 段落切换时那一下爆点（镲/鼓）比 4s 段落包络早到，触发要能看到它：
    // 留一个 ~3s 的"近期最响"包络，避免"dB 差够了但瞬态已经过去"而漏触发。
    this._Ehi = Math.max(E, (this._Ehi || 0) - dt * 0.35);

    /* ---- 段落响度 & 「平缓 → 高潮」触发 ----
     * 注意：E 是"瞬态抬升"（相对底噪），稳态响亮的副歌反而接近 0，不能拿它当段落音量。
     * 段落音量要的是"这首歌现在到底有多响"，所以单独用 A.level 配一对慢速上下水位做 AGC：
     *   lvMin 慢慢抬高（最低水位）、lvMax 慢慢回落（最高水位），
     *   于是安静段≈0、副歌≈1，换歌换母带都不用重新标定。 */
    var lvl = Math.max(0, Math.min(1.5, A.level || 0));
    this._lvMin = (this._lvMin === undefined) ? Math.min(lvl, 0.25)
                : Math.min(lvl, this._lvMin + dt * 0.010);
    this._lvMax = (this._lvMax === undefined) ? Math.max(lvl, 0.55)
                : Math.max(lvl, this._lvMax - dt * 0.015);
    var loud = Math.max(0, Math.min(1, (lvl - this._lvMin) / Math.max(0.08, this._lvMax - this._lvMin)));
    var kSlow = 1 - Math.pow(0.5, dt / 4.0);          // 段落包络 ~4s，跟着乐句走
    this._Eslow = (this._Eslow === undefined) ? loud : this._Eslow + (loud - this._Eslow) * kSlow;
    var TR = this._eTr || (this._eTr = []);
    TR.push([nowMs, this._Eslow]);
    while (TR.length && (nowMs - TR[0][0]) > 20000) TR.shift();
    var minRecent = 9;
    for (var ti = 0; ti < TR.length; ti++) if (TR[ti][1] < minRecent) minRecent = TR[ti][1];
    var aged = TR.length ? TR[0][1] : this._Eslow;
    var rise = this._Eslow - aged;
    /* 触发口径改用 dB：归一化后的 E/loud 在不同母带之间没法通用，
     * 而"前后差 10dB"是听感上"从平缓跨到高潮"的硬指标（功率差 10 倍）。
     * 20s 滑窗里取最安静的那一刻当基准，当前段落比它响多少 dB 就是 dbSpan。 */
    var lvlDb = 20 * Math.log(Math.max(1e-3, lvl)) / Math.LN10;
    var DB = this._dbTr || (this._dbTr = []);
    DB.push([nowMs, lvlDb]);
    while (DB.length && (nowMs - DB[0][0]) > 20000) DB.shift();
    var dbMin = 999;
    for (var di = 0; di < DB.length; di++) if (DB[di][1] < dbMin) dbMin = DB[di][1];
    this._dbMin = dbMin;
    this._dbSpan = lvlDb - dbMin;
    // 全曲最安静点（只降不升）：安全阀用它，避免"安静段早过去了、20s 窗里没有基准"
    this._dbMinSong = (this._dbMinSong === undefined) ? lvlDb : Math.min(this._dbMinSong, lvlDb);
    // 整首歌的"最高水位"：只慢落不陡降，避免副歌之间来回跳档（频率才是主线）
    this._eSong = Math.max(this._Eslow, (this._eSong || 0) - dt * 0.02);
    var surgeDb = (T.thr === undefined ? 20 : T.thr);
    var prevT = (this._surgeT === undefined) ? -99 : this._surgeT;
    // 主规则：前后差 ≥20dB（可调 12~28dB）、段落确认、且真的安静过，整曲最多 2 次、间隔 40s
    // 段落包络（4s EMA）在台阶式切换时会晚 3~5s 才到 0.55，那一下爆点早就过去了。
    // 所以再给一条"立刻确认"的通道：dB 差已经够 + 当前段落已经确认很响 + 近期有瞬态。
    var readyNow = (loud > 0.85 && this._Ehi > 0.5);
    var main = (this._surgeN || 0) < 2 && this._dbSpan >= surgeDb &&
               (this._Eslow > 0.55 || readyNow) && this._Ehi > 0.28 && (now - prevT) > 40;
    // 安全阀：整曲一次都没触发过、且已经放过 150s、这时确有 11dB 的抬升 → 给一次"弱脉冲"，
    // 保证"整首歌不会一次都不亮"，但强度只有 0.45，绝不冒充高潮。
    var relax = !main && (this._surgeN || 0) === 0 && now > 150 &&
                (lvlDb - (this._dbMinSong === undefined ? lvlDb : this._dbMinSong)) >= 11.0 &&
                lvl > 0.5 && (now - prevT) > 40;
    if (main || relax) {
      this._surgeT = now;
      this._surgeN = (this._surgeN || 0) + 1;
      this._surgeAmp = relax ? 0.45 : 1;
    }
    var sinceS = this._surgeT ? (now - this._surgeT) : 99;
    this._surgeP = Math.max(0, Math.exp(-sinceS * 1.5)) * (this._surgeAmp || 1);   // 1.6s 平滑收尾

    /* ---- 高潮 → 低谷："剧场落幕" ----
     * surge 管"平缓→高潮"（把主体点亮），这一条管反面：刚才是响段（近 90s 的缓降峰值够高），
     * 现在掉下来 ≥8dB，说明段落收尾。此时给 5s：近景提亮、背景压暗，像聚光灯收束、大幕落下。
     * 峰值用 0.4dB/s 缓降，避免"很早以前的爆点"一直把基准顶高。 */
    this._dpk = (this._dpk === undefined) ? lvlDb : Math.max(lvlDb, this._dpk - dt * 0.4);
    var dpk = this._dpk;
    var wasLoud = dpk >= ((this._dbMinSong === undefined ? lvlDb : this._dbMinSong) + 10);
    var falling = (dpk - lvlDb) >= 8.0;
    var duskCool = (this._duskT === undefined) || ((now - this._duskT) > 12);
    if (falling && wasLoud && duskCool) { this._duskT = now; this._duskN = (this._duskN || 0) + 1; }
    var dsince = (this._duskT === undefined) ? 99 : (now - this._duskT);
    var dp = 0;
    if (dsince < 5) {                                  // 5s：0.8s 起幕 → 保持 → 最后 2s 收幕
      var atk = Math.min(1, dsince / 0.8);
      var rel = dsince > 3 ? Math.max(0, 1 - (dsince - 3) / 2) : 1;
      dp = atk * rel;
    }
    this._duskP = dp;

    // 窗口推进 + 按时间淘汰（不是按条数）
    HB.bass.push(raw.bass); HB.mid.push(raw.mid); HB.high.push(raw.high);
    BE.push(beatE); HT.push(nowMs);
    while (HT.length && (nowMs - HT[0]) > WIN * 1000) {
      HT.shift(); BE.shift(); HB.bass.shift(); HB.mid.shift(); HB.high.shift();
    }

    // ---- 拍点：高出"中位数 + 动态余量"，带 120ms 不应期 ----
    var over = beatE - medBE;
    this._peak = Math.max(over, (this._peak === undefined ? 0.05 : this._peak) * Math.pow(0.72, dt * 20));
    var margin = Math.max(0.012, this._peak * 0.35, over * 0.05);
    var isBeat = (over > margin) && (beatE > 1.02) && (!this._lastOn || now - this._lastOn > 0.12);
    if (isBeat && (!this._lastOnW || (nowMs - this._lastOnW) > 180)) {
      this._lastOnW = nowMs;
      this._lastOn = now;
      this._beatT = now;
      this._beatV = Math.min(1, 0.55 + 2.2 * over);   // 越重的拍点弹得越高
    }

    // 手动试打一拍（调参台"试打一拍"按钮）：0.45s 内强制满拍点，
    // 用来判断"是音频没进来"还是"画不出来"，不用靠听歌猜。
    if (this._pulseUntil && now < this._pulseUntil) {
      this._beatT = now; this._beatV = 1;
      if (!this._lastOn) this._lastOn = now;
      this._E = Math.max(this._E || 0, 0.85);
    }

    var since = this._beatT ? (now - this._beatT) : 9;
    var decay = 3.2 - 1.4 * T.smooth;             // 平滑旋钮只影响拍点尾巴长度
    var pulse = (this._beatV || 0.6) * Math.exp(-since * Math.max(1.0, decay));
    this._beat = Math.max(0, Math.min(1.2, pulse));

    var fluxT = Math.min(1, Math.abs(E - (this._Eprev === undefined ? E : this._Eprev)) / Math.max(0.01, dt) * 0.25);
    this._Eprev = E;
    var kF = 1 - Math.pow(0.5, dt / 0.11);
    this._flux = (this._flux === undefined) ? fluxT : this._flux + (fluxT - this._flux) * kF;

    this._dyn = E;
    this._auto = {flux: this._flux || 0, beat: this._beat || 0, dyn: E,
                  E: E, loud: loud, slow: this._Eslow, song: this._eSong, rise: rise, minRecent: minRecent,
                  db: Math.round((this._dbSpan || 0) * 10) / 10, dbMin: Math.round((this._dbMin || 0) * 10) / 10,
                  surge: this._surgeP, surgeN: (this._surgeN || 0),
                  dusk: this._duskP || 0, duskN: this._duskN || 0,
                  lo: avg, hi: this._peak, bn: bn, dt: dt,
                  raw: {bass: raw.bass, mid: raw.mid, high: raw.high,
                        onset: A.onset || 0, level: A.level || 0}};
    this._auto.drive = this._autoDrive();
  };

  /* 拖动进度/切歌时清掉 AGC 与拍点状态，并把当前幅度作为过渡起点，避免"闪一下" */
  Scene2D.prototype.resetEnv = function () {
    this._rbuf = []; this._ri = 0;
    this._bh = {bass: [], mid: [], high: []};
    this._avgE = undefined; this._peak = undefined; this._beatV = 0.6;
    this._E = undefined; this._Eprev = undefined; this._bn = undefined;
    this._lastOn = 0; this._beatT = 0;
    this._aAcc = 0; this._aWallMs = 0; this._sWallMs = 0;
    this._bhT = []; this._rbE = []; this._lastOnW = 0;
    this._held = {bass: 0, mid: 0, high: 0, onset: 0};
    this._Eslow = undefined; this._eSong = undefined; this._eTr = [];
    this._surgeT = undefined; this._surgeP = 0; this._surgeN = 0; this._surgeAmp = 1;
    this._dbTr = []; this._dbSpan = 0; this._dbMin = 0; this._dbMinSong = undefined; this._Ehi = 0;
    this._dpk = undefined; this._duskT = undefined; this._duskP = 0; this._duskN = 0;
    this._fade = {from: (this._lastAmt === undefined ? 0 : this._lastAmt),
                  fromGlow: (this._lastGlow === undefined ? 0 : this._lastGlow), t0: this.t || 0};
  };

  /* 手动注入一拍（不改音频输入，只走绘制侧），用于链路自检 */
  Scene2D.prototype.injectBeat = function (hold) {
    this._pulseUntil = (this.t || 0) + (hold || 0.45);
    this._beatT = this.t || 0;
    this._beatV = 1;
    // 试打一拍 = 手动放一次"高潮"，冲击走的是真正的高潮通道
    this._surgeT = this.t || 0;
    this._surgeP = 1;
    return this._pulseUntil;
  };

  Scene2D.prototype.autoOf = function () { return this._auto || {flux: 0, beat: 0, E: 0, slow: 0, surge: 0}; };

  var glintCache = {};
  function glintSprite(col) {
    var key = ((col[0] * 7 | 0)) + '-' + ((col[1] * 7 | 0)) + '-' + ((col[2] * 7 | 0));
    if (glintCache[key]) return glintCache[key];
    var S2 = 64, c = document.createElement('canvas');
    c.width = S2; c.height = S2;
    var g = c.getContext('2d');
    var rg = g.createRadialGradient(S2 / 2, S2 / 2, 0, S2 / 2, S2 / 2, S2 / 2);
    var cr = Math.round(col[0] * 255), cg = Math.round(col[1] * 255), cb = Math.round(col[2] * 255);
    rg.addColorStop(0, 'rgba(255,255,255,1)');
    rg.addColorStop(0.18, 'rgba(' + cr + ',' + cg + ',' + cb + ',0.92)');
    rg.addColorStop(0.55, 'rgba(' + cr + ',' + cg + ',' + cb + ',0.26)');
    rg.addColorStop(1, 'rgba(' + cr + ',' + cg + ',' + cb + ',0)');
    g.fillStyle = rg;
    g.fillRect(0, 0, S2, S2);
    try { g.filter = 'blur(1.2px)'; g.drawImage(c, 0, 0); g.filter = 'none'; } catch (e) {}
    glintCache[key] = c;
    return c;
  }

  Scene2D.prototype._glintsDraw = function (g, W, H) {
    var SH = this.shim, A = this.audio, t = this.t;
    if (!SH || this.shimOn === false || !SH.glints || !SH.glints.length) return 0;
    var P = this.shimP || {};
    var gate = this._bind('shimmer', t, A, 0.50);
    var autoOn = !(this.fx && this.fx.shimAuto === false);
    var D = this._autoDrive();
    var amt = autoOn ? D.amt : gate * (P.amt === undefined ? 1 : P.amt);
    if (!(amt > 0.02) || (autoOn && !(gate > 0.02))) return 0;
    var G = SH.glints, base = Math.min(W, H), drawn = 0;
    var BN = this._bn || {high: 0.5};
    var beat = Math.max(0, Math.min(1.2, (this._auto && this._auto.beat) || 0));
    var hiMod = 0.60 + 0.60 * BN.high;
    // 拍点冲击：从画面中心向外扩散的一次性推力（0.35s 衰减）。
    // 这是"一眼看得出在跟音乐"的关键——纯缩放/透明度变化在大面积柔光上几乎不可辨。
    var shock = Math.max(0, Math.min(1, this._surgeP || 0));
    if (shock > 0.05) {
      var bx = 0, by = 0, bw = 0;
      for (var bi = 0; bi < G.length; bi++) { var gw = G[bi].w || 0.5; bx += G[bi].x * gw; by += G[bi].y * gw; bw += gw; }
      if (bw > 0.001) {
        var pcx = (bx / bw) * W, pcy = (by / bw) * H, pr = base * (0.30 + 0.40 * shock);
        var pg = g.createRadialGradient(pcx, pcy, 0, pcx, pcy, pr);
        var pc = SH.palette || [1, 0.9, 0.75];
        var pcol = Math.round(pc[0] * 255) + ',' + Math.round(pc[1] * 255) + ',' + Math.round(pc[2] * 255);
        pg.addColorStop(0, 'rgba(' + pcol + ',' + (0.30 * shock).toFixed(3) + ')');
        pg.addColorStop(0.45, 'rgba(' + pcol + ',' + (0.13 * shock).toFixed(3) + ')');
        pg.addColorStop(1, 'rgba(' + pcol + ',0)');
        g.globalCompositeOperation = 'lighter';
        g.fillStyle = pg;
        g.fillRect(pcx - pr, pcy - pr, pr * 2, pr * 2);
      }
    }
    var dens = Math.max(0.1, autoOn ? D.density : (P.density === undefined ? 1 : P.density));
    var keep = Math.max(1, Math.min(G.length, Math.round(G.length * Math.min(1, dens))));
    var stride = Math.max(1, Math.floor(G.length / keep));
    var sMul = autoOn ? D.size : (P.size === undefined ? 1 : P.size);
    var spMul = autoOn ? D.speed : (P.speed === undefined ? 1 : P.speed);
    var twMul = autoOn ? D.twinkle : (P.twinkle === undefined ? 1 : P.twinkle);
    g.globalCompositeOperation = 'lighter';
    for (var i = 0; i < G.length; i += stride) {
      var D = G[i];
      // 每个光点自己的闪烁节奏：收得下去（接近熄灭）也炸得开，才看得出"在闪"。
      // 这是"灵动"的来源——单点亮度对比度大，但总面积小，不会把整幅封面抬亮。
      var tw = Math.max(0, Math.sin(t * D.tw * twMul + D.ph));
      var tw2 = tw * tw * Math.sqrt(tw);            // ≈ tw^2.5，峰窄谷宽 → 一闪而收
      var a = amt * (0.06 + 0.94 * tw2) * (0.55 + 0.50 * D.w) * hiMod * (1 + 0.30 * beat) * (1 + 0.30 * shock);
      if (a < 0.02) continue;
      // 漂移半径放大到画面的 2~7%：小位移在散景上是看不出来的
      var drW = (D.dr || 0.01) * 1.9, drH = (D.dr || 0.01) * 1.9;
      var px = D.x * W + drW * W * (0.65 * Math.sin(t * D.sp * spMul + D.ph) + 0.35 * Math.sin(t * D.sp * 2.1 * spMul + D.ph * 1.7));
      var py = D.y * H + drH * H * (0.60 * Math.cos(t * D.sp * 0.87 * spMul + D.ph * 1.3) + 0.40 * Math.sin(t * D.sp * 1.6 * spMul + D.ph * 0.6));
      // 冲击：沿"画面中心 → 光点"方向外扩，形成呼吸式的爆散
      if (shock > 0.02) {
        var rx = D.x - 0.5, ry = D.y - 0.5, rl = Math.sqrt(rx * rx + ry * ry) || 0.001;
        px += (rx / rl) * 0.050 * base * shock;
        py += (ry / rl) * 0.050 * base * shock;
      }
      var size = D.r * base * 0.8 * sMul * (0.62 + 0.62 * tw2) *
                 (1.06 + 0.22 * BN.high + 0.10 * (A.onset || 0) + 0.06 * beat) *
                 (1 + 0.25 * shock);
      g.globalAlpha = Math.min(0.92, a);
      g.drawImage(glintSprite(D.col), px - size, py - size, size * 2, size * 2);
      drawn++;
    }
    g.globalAlpha = 1;
    g.globalCompositeOperation = 'source-over';
    return drawn;
  };

  /* 元素跨层的深度计划：等所有图层识别完之后一次性算好。
   * 旧做法 dep = 0.30 + 0.55·rand + 0.32·sin(...)，均值 0.575 正好压在前景分界线上，
   * 一多半粒子被算成前景，于是看起来全都浮在画面上、层与层没区别。
   * 现在按槽位均分（远/中/近各 1/3），层内再小幅穿行，比例是均匀的。 */
  Scene2D.prototype._assignDepthPlan = function (n) {
    var out = [];
    for (var i = 0; i < n; i++) out.push(0.06 + 0.84 * ((i + 0.5) / n));
    return out;
  };

  /* 自动调参：**绝对值**，手调滑杆不再参与（"跟随节奏"打开时它就是唯一来源）。
   *   amt     响度 + 拍点       0.34 ~ 1.46
   *   speed   BPM + 拍点        0.84 ~ 2.00
   *   size    拍点 + 响度       0.88 ~ 1.26
   *   density 变化率 + 响度 + 拍点 0.48 ~ 1.82
   *   twinkle 拍点 + 变化率     0.75 ~ 2.70
   * 静音时落在下限附近（不归零），所以暂停/直出无频谱时仍有慢呼吸，不会死板。 */
  Scene2D.prototype._autoDrive = function () {
    var T = this.tune || TUNE;
    var AU = this._auto || {};
    var cl = function (v, a, b) { v = Number(v); if (!isFinite(v)) v = 0; return v < a ? a : (v > b ? b : v); };
    var E = cl(AU.E !== undefined ? AU.E : this._E, 0, 1);          // 即时能量
    var beat = cl(AU.beat !== undefined ? AU.beat : this._beat, 0, 1.2);
    var Es = cl(AU.slow !== undefined ? AU.slow : E, 0, 1);          // 段落能量（~6s）
    var song = cl(AU.song !== undefined ? AU.song : Es, 0, 1);       // 全曲水位（只慢落）
    var sg = cl(AU.surge || 0, 0, 1);                               // 高潮触发脉冲
    var dep = cl(T.depth, 0, 2);
    var sn = cl(T.sens, 0.2, 3);

    /* 两条通道分开，因为它们的"闪"含义完全不同：
     *
     *  glow —— 整体光晕（三层微光）。大面积的柔光只要亮度一抖，整张封面就"发白在闪"，
     *          所以它几乎不吃拍点，只有段落抬升和一次性高潮，平时是慢而稳的底。
     *  amt  —— 光点强度（离散的高对比度亮点）。这才是该跟着节拍蹦的东西：
     *          它占的面积小，抖起来是"碎光在跳"，不是"整幅在闪"。
     */
    var flick = 0.50 + 0.62 * Es * sn + 0.14 * song + 0.10 * beat + 0.18 * sg;
    var glow = 0.30 + 0.16 * Es * dep * sn + 0.04 * E + 0.58 * sg;
    glow = Math.min(1.00, glow) * T.amt;
    var amt = 0.40 + 0.16 * Es * dep * sn + 0.06 * E * sn + 0.06 * beat + 0.40 * sg;
    amt = Math.min(1.02, amt) * T.amt;

    var out = {
      amt: amt,
      glow: glow,
      density: Math.min(1, 0.72 + 0.22 * Es * sn + 0.06 * beat + 0.10 * sg),
      speed: flick * T.speed,
      size: 0.92 + (0.07 * Es + 0.05 * beat + 0.12 * sg) * sn,
      twinkle: (0.62 + 0.46 * Es * sn + 0.08 * song + 0.14 * beat + 0.10 * sg) * T.sparkle
    };
    // 过渡：seek/切歌后 350ms 内从旧幅度线性插到新幅度
    if (this._fade) {
      var age = (this.t || 0) - this._fade.t0;
      var k = Math.max(0, Math.min(1, age / 0.35));
      if (k >= 1) this._fade = null;
      else {
        var from = this._fade.from, fromG = this._fade.fromGlow;
        out.amt = from + (out.amt - from) * k;
        out.glow = fromG + (out.glow - fromG) * k;
      }
    }
    this._lastAmt = out.amt;
    this._lastGlow = out.glow;
    return out;
  };
  /* 兼容旧调用：v2 不再有"乘子"，恒 1 */
  Scene2D.prototype.setTune = function (t) {
    if (!t) return this.tune || TUNE;
    this.tune = cloneTune(t);
    return this.tune;
  };

  Scene2D.prototype.tuneOf = function () { return cloneTune(this.tune || TUNE); };

  // 呈现常量（不再暴露成参数：调它们只会得到"更糊"或"更脏"，不是用户能判断的量）
  var VFIX = {gain: 1.00, base: 0.72, high: 0.34, onset: 0.30, zoom: 1.04};
  // 元素跨层的分界线：>= 0.62 才算前景，会盖在主体前面
  var DEP_SPLIT = 0.62;

  Scene2D.prototype._shimmerDraw = function (g, W, H) {
    var SH = this.shim, A = this.audio, t0 = this.t;
    if (!SH || this.shimOn === false || !SH.layers || !SH.layers.length) return 0;
    var P = this.shimP || {};
    var V = VFIX;
    var BN = this._bn || {bass: 0.5, mid: 0.5, high: 0.5};
    var beat = Math.max(0, Math.min(1.2, (this._auto && this._auto.beat) || 0));
    // 高频越亮，细闪越锐；拍点把整层"推"出去（位移也是可感知量，单纯改 alpha 看不出来）
    var bandMod = 0.55 + 0.55 * BN.high;
    // 冲击只由「高潮」给，拍点不再参与：否则每个鼓点都推一次，变成廉价乱闪
    var shock = Math.max(0, Math.min(1, this._surgeP || 0));
    var surge = 1 + 0.10 * beat + 0.06 * shock;
    var autoOn = !(this.fx && this.fx.shimAuto === false);
    var D = this._autoDrive();
    // 跟随节奏：参数完全由音频决定；关掉才用场景 binding × 手调滑杆
    // 场景级"这张封面该不该有微光"仍然生效（bindings.shimmer<=0 就是没有），
    // 但幅度/速度这些完全交给音频，不再被手调值稀释。
    var gate = this._bind('shimmer', t0, A, 0.50);
    if (autoOn && !(gate > 0.02)) return 0;
    var amt = autoOn ? (D.glow === undefined ? D.amt : D.glow) : gate * (P.amt === undefined ? 1 : P.amt);
    if (!(amt > 0.02)) return 0;
    // 层速度单独压慢：微光是大面积柔光，跑快了就成"整幅在抖"
    var t = t0 * (autoOn ? D.speed * 0.62 : (P.speed === undefined ? 1 : P.speed));
    var sMul = autoOn ? D.size : (P.size === undefined ? 1 : P.size);
    var Ls = SH.layers;
    g.globalCompositeOperation = 'lighter';
    for (var k = 0; k < Ls.length; k++) {
      var L = Ls[k], ph = L.phase;
      // 每层自己的漂移：两组不同周期的正弦合成，看起来是随机游走而不是整齐平移
      var dx = L.amp * W * surge * 0.75 * (0.62 * Math.sin(t * L.sp + ph) + 0.38 * Math.sin(t * L.sp * 1.73 + ph * 2.1));
      var dy = L.amp * H * surge * 0.75 * (0.58 * Math.cos(t * L.sp * 0.83 + ph * 1.4) + 0.42 * Math.sin(t * L.sp * 1.31 + ph * 0.7));
      var rot = L.rot * Math.sin(t * L.sp * 0.41 + ph * 1.9);
      var sc = (1 + L.pulse * Math.sin(t * L.sp * 0.63 + ph * 2.7)) * sMul;
      // 明暗呼吸：三层周期不同 → "此起彼伏"，不会整画面一起闪成一个节奏。
      // 振幅压到 0.07：大面积柔光只要抖 ±10% 就已经是"发白在闪"了。
      var br = 0.86 + 0.14 * Math.sin(t * L.brSp + ph * 3.1);
      // 细闪几乎取消，只留一点让高光不死板
      var tw = 0.96 + 0.04 * Math.sin(t * L.tw + ph * 1.7);
      var a = amt * L.base * 0.55 * (0.30 + 0.70 * br) * tw * V.gain * bandMod *
              (1 + 0.02 * beat) * (1 + 0.22 * shock) *
              (V.base + V.high * BN.high + V.onset * (A.onset || 0));
      if (a <= 0.004) continue;
      g.save();
      g.globalAlpha = Math.min(1, a);
      g.translate(W * 0.5 + dx, H * 0.5 + dy);
      if (rot) g.rotate(rot);
      if (sc !== 1) g.scale(sc, sc);
      // 只留一点平移余量：放大越多、柔光越糊（"画面发糊"的隐性来源之一）
      var dw = W * V.zoom, dh = H * V.zoom;
      g.drawImage(L.c, -dw / 2, -dh / 2, dw, dh);
      g.restore();
    }
    this._vis = {glow: +amt.toFixed(3), amt: +(D.amt || 0).toFixed(3), speed: +t.toFixed(2), size: +sMul.toFixed(3),
                 beat: +beat.toFixed(3), shock: +shock.toFixed(3),
                 bnHigh: +BN.high.toFixed(3), gate: +gate.toFixed(3)};
    g.globalAlpha = 1;
    g.globalCompositeOperation = 'source-over';
    return amt;
  };

  /* 远近分层的"伪深度"：清晰度（高频能量）就是最好的单帧对焦线索——
     锐的地方是主体/近景，糊的地方是背景/远景。得到三层柔和权重图，
     每层单独打光（近景紧、暖、对比强；远景宽、冷、扩散），层次就出来了，
     也不需要再加一张全屏泛光去"糊"整幅图。 */
  /* 文字层：把识别到的文字区域单独切出来的一个图层。
   * 所有特效（打光、微光、光点、元素、落幕）都发生在它下面，最后一帧才把它盖上去，
   * 于是标题永远是原样、最清晰的那一版——比绕开闪烁更彻底，
   * 也不用把元素硬钉在字外面（元素可以从字后面飘过去）。 */
  Scene2D.prototype._bakeTextLayer = function (im, W, boxes) {
    if (!boxes || !boxes.length) return null;
    var c = document.createElement('canvas');
    c.width = W; c.height = W;
    var g = c.getContext('2d');
    var m = document.createElement('canvas');
    m.width = W; m.height = W;
    var mg = m.getContext('2d');
    var blur = Math.max(1, W * 0.0035);
    for (var i = 0; i < boxes.length; i++) {
      var b = boxes[i];
      var x = b[0] * W, y = b[1] * W, w = (b[2] - b[0]) * W, h = (b[3] - b[1]) * W;
      mg.save();
      try { mg.filter = 'blur(' + blur.toFixed(2) + 'px)'; } catch (e) {}
      mg.fillStyle = '#fff';
      mg.fillRect(x, y, w, h);
      mg.restore();
    }
    g.drawImage(im, 0, 0, W, W);
    g.globalCompositeOperation = 'destination-in';
    g.drawImage(m, 0, 0);
    g.globalCompositeOperation = 'source-over';
    return c;
  };

  Scene2D.prototype._bakeBlur = function (im, W) {
    var c = document.createElement('canvas');
    c.width = W; c.height = W;
    var g = c.getContext('2d');
    try {
      g.filter = 'blur(6px)';
      g.drawImage(im, 0, 0, W, W);
      g.filter = 'none';
    } catch (e) { g.drawImage(im, 0, 0, W, W); }
    return c;
  };

  Scene2D.prototype._bakeBands = function (im, RW) {
    RW = RW || 256;
    var c = document.createElement('canvas');
    c.width = RW; c.height = RW;
    var g = c.getContext('2d');
    g.drawImage(im, 0, 0, RW, RW);
    var d = g.getImageData(0, 0, RW, RW).data;
    var N = RW * RW;
    var lum = new Float32Array(N), rr = new Float32Array(N),
        gg = new Float32Array(N), bb = new Float32Array(N);
    for (var i = 0, p = 0; i < d.length; i += 4, p++) {
      rr[p] = d[i] / 255; gg[p] = d[i + 1] / 255; bb[p] = d[i + 2] / 255;
      lum[p] = rr[p] * 0.299 + gg[p] * 0.587 + bb[p] * 0.114;
    }
    // 高频能量（Sobel 幅度）→ 清晰度
    var sharp = new Float32Array(N);
    for (var y = 1; y < RW - 1; y++) {
      for (var x = 1; x < RW - 1; x++) {
        var q = y * RW + x;
        var gx = (lum[q - RW + 1] + 2 * lum[q + 1] + lum[q + RW + 1]) -
                 (lum[q - RW - 1] + 2 * lum[q - 1] + lum[q + RW - 1]);
        var gy = (lum[q + RW - 1] + 2 * lum[q + RW] + lum[q + RW + 1]) -
                 (lum[q - RW - 1] + 2 * lum[q - RW] + lum[q - RW + 1]);
        sharp[q] = Math.min(1, Math.sqrt(gx * gx + gy * gy) * 0.42);
      }
    }
    // 多次 3x3 均值 ≈ 大半径模糊，得到连片的"清晰/模糊区"
    var sm = sharp, tmp = new Float32Array(N);
    for (var pass = 0; pass < 7; pass++) {
      for (var y2 = 1; y2 < RW - 1; y2++) {
        for (var x2 = 1; x2 < RW - 1; x2++) {
          var q2 = y2 * RW + x2;
          tmp[q2] = (sm[q2] + sm[q2 - 1] + sm[q2 + 1] + sm[q2 - RW] + sm[q2 + RW] +
                     sm[q2 - RW - 1] + sm[q2 - RW + 1] + sm[q2 + RW - 1] + sm[q2 + RW + 1]) / 9;
        }
      }
      sm = tmp; tmp = new Float32Array(N);
    }
    // 分位阈值（采样即可）
    var samp = [];
    for (var k = 0; k < N; k += 7) samp.push(sm[k]);
    samp.sort(function (a, b) { return a - b; });
    var qAt = function (f) { return samp[Math.min(samp.length - 1, Math.max(0, Math.round(f * (samp.length - 1))))]; };
    var t0 = qAt(0.20), t1 = qAt(0.55), t2 = qAt(0.62), t3 = qAt(0.92);

    var mk = function (wfn) {
      var cv = document.createElement('canvas');
      cv.width = RW; cv.height = RW;
      var cg = cv.getContext('2d');
      var img = cg.createImageData(RW, RW), o = img.data, cov = 0;
      for (var q3 = 0, j = 0; q3 < N; q3++, j += 4) {
        var a = wfn(sm[q3], q3);
        o[j] = o[j + 1] = o[j + 2] = 255;
        o[j + 3] = Math.max(0, Math.min(1, a)) * 255;
        cov += a;
      }
      cg.putImageData(img, 0, 0);
      return {c: cv, cov: cov / N};
    };
    var flat = !(t3 - t0 > 2e-3);   // 整幅清晰度几乎一致：改用"离画面中心越远越虚"的兜底分层
    var radial = function (q) {
      var x = (q % RW) / RW - 0.5, y = Math.floor(q / RW) / RW - 0.5;
      return 1 - Math.min(1, Math.sqrt(x * x + y * y) * 1.9);   // 中心 1 → 边缘 0
    };
    var near = mk(function (v, q) { return flat ? smooth(0.62, 0.92, radial(q)) : smooth(t2, t3, v); });
    var far = mk(function (v, q) { return flat ? 1 - smooth(0.10, 0.42, radial(q)) : 1 - smooth(t0, t1, v); });
    var mid = mk(function (v, q) {
      var wn = flat ? smooth(0.62, 0.92, radial(q)) : smooth(t2, t3, v);
      var wf = flat ? 1 - smooth(0.10, 0.42, radial(q)) : 1 - smooth(t0, t1, v);
      return Math.max(0, 1 - wn - wf);
    });

    // 每层的平均色 → 各自的打光色调（近暖远冷，但取自封面本身）
    var acc = [[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]];
    var nwx = 0, nwy = 0, nww = 0;                 // 近景层质心 → 落幕聚光灯的中心
    for (var q4 = 0; q4 < N; q4++) {
      var v4 = sm[q4], rad = radial(q4);
      var wn = flat ? smooth(0.62, 0.92, rad) : smooth(t2, t3, v4);
      var wf = flat ? 1 - smooth(0.10, 0.42, rad) : 1 - smooth(t0, t1, v4);
      var wm = Math.max(0, 1 - wn - wf);
      var ws = [wn, wm, wf];
      if (wn > 0.02) {
        nwx += (q4 % RW) / RW * wn; nwy += Math.floor(q4 / RW) / RW * wn; nww += wn;
      }
      for (var bi = 0; bi < 3; bi++) {
        var wv = ws[bi];
        if (wv <= 0.001) continue;
        acc[bi][0] += rr[q4] * wv; acc[bi][1] += gg[q4] * wv;
        acc[bi][2] += bb[q4] * wv; acc[bi][3] += wv;
      }
    }
    var cols = acc.map(function (a) {
      if (a[3] < 0.5) return [1, 1, 1];
      var m = [a[0] / a[3], a[1] / a[3], a[2] / a[3]];
      var mx = Math.max(m[0], m[1], m[2], 0.001);
      return [m[0] / mx, m[1] / mx, m[2] / mx];        // 归一化，亮度交给 gain
    });
    /* 主体掩膜 = 近景 + 0.5×中景。只按"近景"（轮廓线）做遮挡是不够的：
     * 花瓣/脸颊这类平滑表面在清晰度分层里落的是中景，元素会从主体身上"穿过去"。 */
    var sub = document.createElement('canvas');
    sub.width = RW; sub.height = RW;
    var sg = sub.getContext('2d');
    sg.drawImage(near.c, 0, 0);
    sg.globalCompositeOperation = 'lighter';
    sg.globalAlpha = 0.5;
    sg.drawImage(mid.c, 0, 0);
    sg.globalAlpha = 1;
    sg.globalCompositeOperation = 'source-over';

    // 聚光灯：中心 = 近景层质心（主体通常就是最清晰的那一簇），半径随近景占比放大
    var scx = nww > 0.5 ? nwx / nww : 0.5, scy = nww > 0.5 ? nwy / nww : 0.5;
    var spotR = Math.max(0.30, Math.min(0.62, 0.34 + 0.95 * near.cov));
    return {near: near.c, mid: mid.c, far: far.c, subject: sub, colors: cols,
            cov: [near.cov, mid.cov, far.cov], spot: [scx, scy, spotR]};
  };

  /* 分层打光：不是往上叠白光，而是按层做"亮度/对比度"的局部变化
   *   ① 亮面：overlay + 该层自己的色系（提亮受光侧，色彩跟着画面走）
   *   ② 暗面：同一掩膜里按相反方向 multiply 一层压暗（对侧出阴影）
   * 这样只改明暗关系，不给整幅加白雾；且完全受"动态打光"总开关控制。 */
  Scene2D.prototype._bandLight = function (g, W, H, lx, ly, gains, gust) {
    var B = this.bands;
    if (!B) return 0;
    var lg = this._lcv;
    if (!lg || lg.width !== 256) {
      lg = this._lcv = document.createElement('canvas');
      lg.width = 256; lg.height = 256;
    }
    var lx2 = lg.getContext('2d');
    var defs = [
      {m: B.near, ox: 0.00, oy: 0.00, r: 0.26, col: B.colors[0], a: gains[0]},
      {m: B.mid, ox: 0.09, oy: -0.05, r: 0.42, col: B.colors[1], a: gains[1]},
      {m: B.far, ox: -0.12, oy: 0.09, r: 0.64, col: B.colors[2], a: gains[2]}
    ];
    var drew = 0;
    for (var i = 0; i < defs.length; i++) {
      var D = defs[i];
      if (!(D.a > 0.01)) continue;
      var px = Math.max(0, Math.min(1, lx + D.ox)), py = Math.max(0, Math.min(1, ly + D.oy));

      /* —— 亮面：色系 overlay —— */
      lx2.globalCompositeOperation = 'source-over';
      lx2.clearRect(0, 0, 256, 256);
      var rg = lx2.createRadialGradient(px * 256, py * 256, 0, px * 256, py * 256, D.r * 256);
      // 层色抬到 0.55~1 的亮度再 overlay：保留色相，避免纯白洗白
      var cm = Math.max(0.18, Math.min(1, 0.30 + 0.70 * D.a));
      var cl = 'rgba(' + Math.round(Math.min(1, D.col[0] * cm + 0.10) * 255) + ',' +
               Math.round(Math.min(1, D.col[1] * cm + 0.10) * 255) + ',' +
               Math.round(Math.min(1, D.col[2] * cm + 0.10) * 255) + ',';
      rg.addColorStop(0, cl + '0.95)');
      rg.addColorStop(0.42, cl + '0.50)');
      rg.addColorStop(1, cl + '0)');
      lx2.fillStyle = rg;
      lx2.fillRect(0, 0, 256, 256);
      lx2.globalCompositeOperation = 'destination-in';
      lx2.drawImage(D.m, 0, 0, 256, 256);
      lx2.globalCompositeOperation = 'source-over';

      g.globalCompositeOperation = 'overlay';
      g.globalAlpha = Math.min(0.80, D.a * (1 - 0.30 * gust));
      g.drawImage(lg, 0, 0, W, H);

      /* —— 暗面：同一掩膜、反方向压暗（对侧阴影） —— */
      lx2.clearRect(0, 0, 256, 256);
      var sx = Math.max(0, Math.min(1, 1 - px)), sy = Math.max(0, Math.min(1, 1 - py));
      var rg2 = lx2.createRadialGradient(sx * 256, sy * 256, 0, sx * 256, sy * 256, D.r * 1.15 * 256);
      rg2.addColorStop(0, 'rgba(0,0,0,0.85)');
      rg2.addColorStop(0.5, 'rgba(0,0,0,0.40)');
      rg2.addColorStop(1, 'rgba(0,0,0,0)');
      lx2.fillStyle = rg2;
      lx2.fillRect(0, 0, 256, 256);
      lx2.globalCompositeOperation = 'destination-in';
      lx2.drawImage(D.m, 0, 0, 256, 256);
      lx2.globalCompositeOperation = 'source-over';

      g.globalCompositeOperation = 'multiply';
      g.globalAlpha = Math.min(0.55, D.a * 0.55 * (1 - 0.5 * gust));
      g.drawImage(lg, 0, 0, W, H);
      drew++;
    }
    g.globalAlpha = 1;
    g.globalCompositeOperation = 'source-over';
    return drew;
  };

  /* 明暗/虚化交替：慢速阵风事件 —— 一层雾影扫过 + 整幅轻微失焦 */
  Scene2D.prototype._gust = function (g, W, H, gust, lx, ly) {
    if (!(gust > 0.14)) return;   // 只在风真的起来时糊一下，平时保持全清晰
    var t = this.t;
    if (this.blurImg) {
      g.globalCompositeOperation = 'source-over';
      g.globalAlpha = Math.min(0.22, gust * 0.26);
      g.drawImage(this.blurImg, 0, 0, W, H);
      g.globalAlpha = 1;
    }
    // 云影：一团很宽的暗区横着扫过
    var cx = ((0.5 - lx) * 0.6 + 0.2 + 0.12 * Math.sin(t * 0.13)) * W;
    var cy = (0.35 + 0.18 * Math.sin(t * 0.09 + 1.7)) * H;
    var rr2 = (0.75 + 0.20 * Math.sin(t * 0.07)) * W;
    var dg = g.createRadialGradient(cx, cy, 0, cx, cy, rr2);
    dg.addColorStop(0, 'rgba(0,0,0,' + (gust * 0.34).toFixed(3) + ')');
    dg.addColorStop(0.55, 'rgba(0,0,0,' + (gust * 0.16).toFixed(3) + ')');
    dg.addColorStop(1, 'rgba(0,0,0,0)');
    g.globalCompositeOperation = 'multiply';
    g.fillStyle = dg;
    g.fillRect(0, 0, W, H);
    g.globalCompositeOperation = 'source-over';
  };

  Scene2D.prototype._base = function (g, W, H) {
    var A = this.audio, t = this.t;
    g.globalCompositeOperation = 'source-over';
    g.globalAlpha = 1;
    g.drawImage(this.img, 0, 0, W, H);

    /* —— 效果总闸：关掉"动态打光"就是原封不动的封面 ——
       以前即便把光场/元素全关，伪法线 + 分层打光 + 白泵浦 + 对焦虚化仍在跑，
       看起来就是"一层白雾去不掉、画面还发糊"。现在全部归这一处。 */
    var FX = this.fx || {};
    var lightOn = FX.light !== false;

    // 微光层（封面自身高光）：独立开关，不受打光闸控制
    if (FX.shimmer !== false) {
      try {
        if (this._textMask) {
          var fc = this._fxCv;
          if (!fc) { fc = this._fxCv = document.createElement('canvas'); }
          if (fc.width !== W || fc.height !== H) { fc.width = W; fc.height = H; }
          var fg = fc.getContext('2d');
          fg.setTransform(1, 0, 0, 1, 0, 0);
          fg.clearRect(0, 0, W, H);
          this._shimmerDraw(fg, W, H);
          this._glintsDraw(fg, W, H);
          fg.globalCompositeOperation = 'destination-in';
          fg.globalAlpha = 1;
          fg.drawImage(this._textMask, 0, 0, W, H);
          fg.globalCompositeOperation = 'source-over';
          g.globalCompositeOperation = 'lighter';
          g.globalAlpha = 1;
          g.drawImage(fc, 0, 0);
          g.globalCompositeOperation = 'source-over';
        } else {
          this._shimmerDraw(g, W, H); this._glintsDraw(g, W, H);
        }
      } catch (e) {}
    }
    if (!lightOn) { g.globalAlpha = 1; g.globalCompositeOperation = 'source-over'; return; }

    // 光源位置：三谐波叠加（不是机械单频扫动）
    var lx = this._bind('light_x', t, A,
      0.5 + 0.26 * Math.sin(t * 0.21) + 0.12 * Math.sin(t * 0.53 + 1.1) + 0.07 * Math.sin(t * 1.31 + 2.3));
    var ly = this._bind('light_y', t, A,
      0.46 + 0.20 * Math.sin(t * 0.17 + 0.7) + 0.10 * Math.sin(t * 0.47 + 2.0) + 0.05 * Math.sin(t * 1.07));
    this.light.x = lx; this.light.y = ly;
    var relight = this._bind('relight', t, A, 0.30 + 0.22 * A.mid);
    var gust = this._bind('gust', t, A,
      Math.max(0, Math.pow(0.5 + 0.5 * Math.sin(t * 0.19 + 0.6), 3) * (0.55 + 0.45 * A.high) - 0.30) * 1.7);
    gust = (FX.gust === false) ? 0 : Math.max(0, Math.min(1, gust));
    var nearG = this._bind('near_gain', t, A, 0.40 + 0.18 * A.onset + 0.08 * A.high);
    var farG = this._bind('far_gain', t, A, 0.26 + 0.14 * A.bass + 0.08 * A.mid);
    // 剧场落幕：近景那盏提亮、远景那盏压暗，配合下面的整幅压暗 → 聚光灯收束
    var dusk = Math.max(0, Math.min(1, this._duskP || 0));
    if (dusk > 0.01) { nearG *= (1 + 0.70 * dusk); farG *= (1 - 0.60 * dusk); }
    // 响度只改"灯多亮"，不再往画面上糊白：亮/暗都发生在掩膜内部
    var pump = 0.80 + 0.30 * A.bass + 0.16 * A.onset;
    nearG *= pump; farG *= pump;
    var midG = (nearG + farG) * 0.42;
    var contrast = this._bind('contrast', t, A, 0.16 + 0.14 * A.bass);

    // 阵风：失焦副本 + 云影（只在"动态打光"开着时才有）
    try { this._gust(g, W, H, gul(gust), lx, ly); } catch (e) {}

    // ① 伪法线立体：软光只压表面明暗
    if (FX.relight !== false && this.shades && this.shades.length) {
      var dirs = this.shades.length;
      var ang = Math.atan2(ly - 0.5, lx - 0.5);
      var f = (ang / (Math.PI * 2)) * dirs;
      var i0 = ((Math.floor(f) % dirs) + dirs) % dirs;
      var i1 = (i0 + 1) % dirs;
      var wgt = f - Math.floor(f);
      var amt = Math.max(0.05, Math.min(0.50, 0.14 + 0.45 * relight));
      g.globalCompositeOperation = 'soft-light';
      g.globalAlpha = amt * (1 - wgt);
      g.drawImage(this.shades[i0], 0, 0, W, H);
      g.globalAlpha = amt * wgt;
      g.drawImage(this.shades[i1], 0, 0, W, H);
      g.globalAlpha = 1;
      g.globalCompositeOperation = 'source-over';
    }

    // ② 分层独立打光：近/中/远各自一盏，色系取该层自己的均色
    if (FX.bands !== false) {
      try { this._bandLight(g, W, H, lx, ly, [nearG, midG, farG], gust); } catch (e) {}
    }

    // ③ 对侧暗面：只压远景层，前后分离
    if (FX.contrast !== false && contrast > 0.01) {
      var ox = (1 - lx) * W, oy = (1 - ly) * H;
      var dg2 = g.createRadialGradient(ox, oy, 0, ox, oy, W * 0.72);
      dg2.addColorStop(0, 'rgba(0,0,0,' + Math.min(0.50, contrast).toFixed(3) + ')');
      dg2.addColorStop(1, 'rgba(0,0,0,0)');
      g.globalCompositeOperation = 'multiply';
      g.globalAlpha = 0.80;
      g.fillStyle = dg2;
      g.fillRect(0, 0, W, H);
      g.globalAlpha = 1;
      g.globalCompositeOperation = 'source-over';
    }

    // ④ 很轻的暗角（不压暗整幅）
    var vig = 0.04 + 0.07 * A.bass;
    var vg = g.createRadialGradient(W * 0.5, H * 0.5, W * 0.42, W * 0.5, H * 0.5, W * 0.88);
    vg.addColorStop(0, 'rgba(0,0,0,0)');
    vg.addColorStop(1, 'rgba(0,0,0,' + Math.min(0.16, vig).toFixed(3) + ')');
    g.fillStyle = vg;
    g.fillRect(0, 0, W, H);
    g.globalCompositeOperation = 'source-over';
    g.globalAlpha = 1;
  };

  /* 剧场落幕：只压"近景主体以外"的像素，近景不动 → 视觉上是聚光灯收束，
   * 而不是整幅变暗（整幅变暗只会显得脏）。掩膜就用景深分层时烘出来的 near 层。 */
  Scene2D.prototype._duskPass = function (g, W, H, p) {
    var B = this.bands;
    if (B && B.spot) {
      var sx = B.spot[0], sy = B.spot[1], sr = B.spot[2];
      /* ① 聚光灯：以近景质心为圆心的椭圆，中心不动、外圈按距离渐黑。
       *    这是"剧场落幕"最可靠的一种——不依赖像素级分层是否准，
       *    也不会像整幅压暗那样把主体一起抹掉。 */
      var rg = g.createRadialGradient(sx * W, sy * H, sr * 0.55 * Math.min(W, H),
                                      sx * W, sy * H, sr * 1.70 * Math.min(W, H));
      rg.addColorStop(0, 'rgba(0,0,0,0)');
      rg.addColorStop(0.55, 'rgba(0,0,0,' + (0.16 * p).toFixed(3) + ')');
      rg.addColorStop(1, 'rgba(0,0,0,' + (0.58 * p).toFixed(3) + ')');
      g.globalCompositeOperation = 'source-over';
      g.globalAlpha = 1;
      g.fillStyle = rg;
      g.fillRect(0, 0, W, H);

      /* ② 主体补光：安静段各层的灯本身就弱（gain 跟响度），不补的话主体会跟着暗。
       *    颜色取该层自己的平均色 → 是"打在主体上的光"，不是加白雾。 */
      var col = (B.colors && B.colors[0]) ? B.colors[0] : [1, 0.92, 0.80];
      var lv = this._dcv2;
      if (!lv) { lv = this._dcv2 = document.createElement('canvas'); lv.width = 256; lv.height = 256; }
      var lc = lv.getContext('2d');
      lc.globalCompositeOperation = 'source-over';
      lc.clearRect(0, 0, 256, 256);
      lc.fillStyle = 'rgb(' + Math.round(Math.min(1, col[0] * 0.40 + 0.60) * 255) + ',' +
                     Math.round(Math.min(1, col[1] * 0.40 + 0.60) * 255) + ',' +
                     Math.round(Math.min(1, col[2] * 0.40 + 0.60) * 255) + ')';
      lc.fillRect(0, 0, 256, 256);
      lc.globalCompositeOperation = 'destination-in';
      var lgr = lc.createRadialGradient(sx * 256, sy * 256, 0, sx * 256, sy * 256, sr * 1.05 * 256);
      lgr.addColorStop(0, 'rgba(0,0,0,1)');
      lgr.addColorStop(0.6, 'rgba(0,0,0,0.55)');
      lgr.addColorStop(1, 'rgba(0,0,0,0)');
      lc.fillStyle = lgr;
      lc.fillRect(0, 0, 256, 256);
      lc.globalCompositeOperation = 'source-over';
      g.globalCompositeOperation = 'overlay';
      g.globalAlpha = Math.min(0.40, 0.26 * p);
      g.drawImage(lv, 0, 0, W, H);
      g.globalCompositeOperation = 'lighter';
      g.globalAlpha = Math.min(0.12, 0.09 * p);
      g.drawImage(lv, 0, 0, W, H);
    }

    /* ③ 像素级补刀：远景满量压暗、中景半量、近景不动——只暗"背景那种糊的东西" */
    var cv = this._dcv;
    if (!cv) { cv = this._dcv = document.createElement('canvas'); cv.width = 256; cv.height = 256; }
    var c = cv.getContext('2d');
    c.globalCompositeOperation = 'source-over';
    c.clearRect(0, 0, 256, 256);
    if (B && B.far) {
      c.globalAlpha = 1; c.drawImage(B.far, 0, 0, 256, 256);
      if (B.mid) { c.globalCompositeOperation = 'lighter'; c.globalAlpha = 0.45; c.drawImage(B.mid, 0, 0, 256, 256); }
      if (B.near) {
        c.globalCompositeOperation = 'destination-out';
        c.globalAlpha = 0.95; c.drawImage(B.near, 0, 0, 256, 256);
      }
      c.globalCompositeOperation = 'source-in';
      c.globalAlpha = 1;
      c.fillStyle = 'rgba(0,0,0,1)';
      c.fillRect(0, 0, 256, 256);
      c.globalCompositeOperation = 'source-over';
      g.globalCompositeOperation = 'source-over';
      g.globalAlpha = Math.min(0.45, 0.34 * p);
      g.drawImage(cv, 0, 0, W, H);
    }

    /* ④ 上下大幕：顶部/底部再压一道竖向渐变，模拟幕布合拢 */
    g.globalCompositeOperation = 'source-over';
    var cg = g.createLinearGradient(0, 0, 0, H);
    cg.addColorStop(0, 'rgba(0,0,0,' + (0.30 * p).toFixed(3) + ')');
    cg.addColorStop(0.30, 'rgba(0,0,0,0)');
    cg.addColorStop(0.76, 'rgba(0,0,0,0)');
    cg.addColorStop(1, 'rgba(0,0,0,' + (0.38 * p).toFixed(3) + ')');
    g.globalAlpha = 1;
    g.fillStyle = cg;
    g.fillRect(0, 0, W, H);
    g.globalCompositeOperation = 'source-over';
  };

  Scene2D.prototype._particles = function (g, W, H, pass) {
    var A = this.audio, t = this.t;
    /* 元素的活跃度只吃一个「慢包络」，绝不直接吃拍点/频段。
     * 0.7.26 之前这里用的是 L.audio 对应的频段（比如 onset），那是 15~20Hz 的瞬时量：
     * 每拍把 alpha 从 0.72 推到 1.22、又把粒子数从 n0·0.55 拉到 n0·1.4，
     * 于是元素跟着鼓点一明一灭、多一个少一个——观感就是"元素在闪、时隐时现"。
     * 现在：数量写死（生命周期的淡入淡出负责出现/消失），亮度只跟 τ≈1.2s 的慢包络走。 */
    var env = (this._elemEnv === undefined) ? 0 : Math.max(0, Math.min(1, this._elemEnv));
    var boxes = ((this.scene.layers[0] && this.scene.layers[0].text_boxes) || []);
    var base = Math.min(W, H);
    if (!this._elemN) this._elemN = {far: 0, near: 0};

    for (var li = 0; li < this.layers.length; li++) {
      var L = this.layers[li], P = L.params || {};
      var el = L.element;
      var move = MOVE[el] || MOVE.dust;
      // 数量固定（生命周期的淡入淡出负责出现/消失）；密集感交给慢包络调亮度。
      var n = Math.max(4, Math.min(40, L.count || 18));
      var life = P.life === undefined ? 10 : P.life;
      var size = P.size === undefined ? 0.03 : P.size;
      var sizeD = P.size_depth === undefined ? 0.02 : P.size_depth;
      var sway = P.sway === undefined ? 0.06 : P.sway;
      var spin = P.spin || 0;
      var aBase = P.alpha === undefined ? 0.85 : P.alpha;
      // 远景的"远"主要靠尺寸更小 + 半分辨率柔化 + 被主体遮挡来表现；
      // 早先 alpha_far=0.25、再乘 (0.62+0.38·dep)，远景实际只有近景 1/5 亮度，
      // 结果远景几乎看不见，观感就是"元素全浮在最上层"。
      var aFar = P.alpha_far === undefined ? 0.42 : P.alpha_far;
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
        // 深度来自加载时算好的计划（远/中/近各 1/3），层内再按寿命小幅穿行。
        var dph = hash2(seed, 12.7) * 6.2832;
        var plan = this._depthPlan || null;
        var dep0 = plan ? plan[(i * 7 + li * 13) % plan.length]
                        : (0.06 + 0.84 * ((i + 0.5) / Math.max(1, n)));
        var dep = dep0 + 0.09 * Math.sin(age * 6.2832 + dph);
        dep = Math.max(0.03, Math.min(1, dep));
        // 分两趟画：远景趟（会被主体遮住）和近景趟（盖在主体前面）
        if (pass === 'far' && dep >= DEP_SPLIT) continue;
        if (pass === 'near' && dep < DEP_SPLIT) continue;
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
        var spd = 0.86 + 0.20 * env;
        var envIn = smooth(0, fade[0], age), envOut = 1 - smooth(1 - fade[1], 1, age);
        var alpha = (aFar + (aBase - aFar) * dep) * envIn * envOut *
                    (0.45 + 0.75 * gate) * (0.74 + 0.26 * env) * (0.80 + 0.20 * dep);
        if (alpha <= 0.005) continue;

        // 气泡/烟/雾随年龄长大
        var grow = 1;
        if (el === 'bubble') grow = 0.8 + 0.5 * age;
        else if (el === 'smoke' || el === 'mist') grow = 0.7 + 1.3 * age;
        else if (el === 'ember' || el === 'spark') grow = 1.15 - 0.45 * age;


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
        if (pass) this._elemN[pass]++;
      }
    }
  };

  Scene2D.prototype._draw = function () {
    var g = this.ctx, W = this.canvas.width, H = this.canvas.height;
    this._base(g, W, H);
    var FX = this.fx || {};
    if (!this._elemN) this._elemN = {far: 0, near: 0};
    this._elemN.far = 0; this._elemN.near = 0;
    // 剧场落幕：独立于"动态打光"开关——它压的是"近景以外"的像素，属于演出节奏，不是灯。
    if (FX.dusk !== false && (this._duskP || 0) > 0.01) {
      try { this._duskPass(g, W, H, this._duskP); } catch (e) {}
    }
    if (FX.elements === false) return;
    // 元素慢包络：τ≈1.2s。两趟（远/近）共用同一个值，避免互相打架。
    var dtE = this._elemT === undefined ? 0.016 : Math.max(0, Math.min(0.10, this.t - this._elemT));
    this._elemT = this.t;
    var dynT = (this._dyn === undefined) ? 0 : Math.max(0, Math.min(1, this._dyn));
    this._elemEnv = (this._elemEnv === undefined) ? dynT
      : this._elemEnv + (dynT - this._elemEnv) * Math.min(1, dtE / 1.2);
    /* 元素分两趟：远景趟先画到离屏，用景深 near 掩膜挖掉"被近景主体挡住"的部分，
     * 再叠回主画布；近景趟直接画在最上面。这样程序化元素不再只贴在表面，
     * 而是能在层与层之间穿行、被主体遮挡，"立体感"才成立。 */
    // 远景趟画在半分辨率上再放大：既省一半像素，又天然带一点柔化——
    // 远景元素要"虚"，靠模糊比靠降透明更像景深。
    var HW = Math.max(64, Math.round(W / 2)), HH = Math.max(64, Math.round(H / 2));
    var pcv = this._pcv;
    if (!pcv) { pcv = this._pcv = document.createElement('canvas'); }
    if (pcv.width !== HW || pcv.height !== HH) { pcv.width = HW; pcv.height = HH; }
    var pc = pcv.getContext('2d');
    pc.clearRect(0, 0, HW, HH);
    this._particles(pc, HW, HH, 'far');
    if (this.bands && (this.bands.subject || this.bands.near)) {
      pc.globalCompositeOperation = 'destination-out';
      pc.globalAlpha = 0.90;
      pc.drawImage(this.bands.subject || this.bands.near, 0, 0, HW, HH);
      pc.globalAlpha = 1;
      pc.globalCompositeOperation = 'source-over';
    }
    g.drawImage(pcv, 0, 0, W, H);
    this._particles(g, W, H, 'near');
    // 文字层压在最上面：元素可以从字后面飘过去，字本身一点都不会被扰动。
    if (this.textLayer) { g.globalAlpha = 1; g.drawImage(this.textLayer, 0, 0, W, H); }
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
  Scene2D.prototype.setShimmer = function (on) { this.shimOn = on !== false; };
  /* 自发光参数：强度 / 速度 / 尺寸 / 密度 / 闪烁节奏 */
  Scene2D.prototype.setShimmerParams = function (p) {
    this.shimP = this.shimP || {};
    p = p || {};
    Object.keys(p).forEach(function (k) {
      var v = Number(p[k]);
      if (isFinite(v)) this.shimP[k] = v;
    }, this);
    return this.shimP;
  };
  Scene2D.shimmerDefaults = {amt: 1, speed: 1, size: 1, density: 1, twinkle: 1};
  /* 效果开关：总闸 + 单项。关掉 light 就是"原封不动的封面" */
  Scene2D.prototype.setFx = function (m) {
    this.fx = this.fx || {};
    m = m || {};
    // 默认只留"主体自发光"：打光/分层/阵风/元素都关，等后续单独优化后再开
    var DEF = {light: false, relight: false, bands: false, gust: false, contrast: false,
               shimmer: true, elements: false, shimAuto: true};
    Object.keys(DEF).forEach(function (k) {
      this.fx[k] = (m[k] === undefined) ? (this.fx[k] === undefined ? DEF[k] : this.fx[k]) : (m[k] !== false);
    }, this);
    return this.fx;
  };
  Scene2D.prototype.fxOf = function () {
    if (!this.fx) this.setFx({});
    return Object.assign({}, this.fx);
  };
  Scene2D.prototype.destroy = function () {
    this.stop(); this.img = null; this.shades = null; this.shim = null;
    this.bands = null; this.blurImg = null;
  };
  Scene2D.bandsOf = function (inst) {
    if (!inst || !inst.bands) return null;
    return {cov: inst.bands.cov, colors: inst.bands.colors};
  };
  Scene2D.shimmerOf = function (inst) {
    return (inst && inst.shim && inst.shim.info) ? inst.shim.info : null;
  };
  Scene2D.spriteOf = function (el, tint) { return sprite(el, tint || null); };
  Scene2D.thumbOf = function (el, px, bg) {
    var src = sprite(el, null);
    var n = px || 40;
    var c = document.createElement('canvas');
    c.width = n; c.height = n;
    var g = c.getContext('2d');
    if (bg) { g.fillStyle = bg; g.fillRect(0, 0, n, n); }
    g.drawImage(src, 0, 0, n, n);
    return c;
  };
  Scene2D.elements = Object.keys(SHAPE);
  Scene2D.motionTable = MOVE;   // 供自动化测试校验每个元素的物理轨迹
  Scene2D.shapeTable = SHAPE;
  Scene2D.supports = function () {
    try { return !!document.createElement('canvas').getContext('2d'); } catch (e) { return false; }
  };

  root.Scene2D = Scene2D;
})(typeof window !== 'undefined' ? window : globalThis);
