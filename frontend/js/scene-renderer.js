/* SceneRenderer — 数据驱动的封面动态场景（WebGL2）
 *
 * 输入：scene.json（layers: base / particle）、封面图 URL、每帧音频特征
 * 输出：canvas 上的最终画面
 *
 * 设计约束（与 docs/coverfx-architecture.md 一致）：
 *   1. 主体层零位移：uv 不动，只有光斑与亮度调制 → 不会有鬼影和畸变
 *   2. 文字区硬锁原图像素 → 不撕裂、不闪
 *   3. 元素走程序化形态，不加载贴图；边缘按像素宽柔化
 *   4. 粒子一生只走一次（age 驱动），不循环
 *   5. bindings 表达式只允许 t / a.bass / a.mid / a.high / a.onset
 */
(function (root) {
  'use strict';

  var ELEM_FN = {
    leaf: 'eLeaf', firefly: 'eFirefly', mote: 'eMote', spark: 'eSpark',
    rain: 'eRain', snow: 'eSnow', bird: 'eBird', filament: 'eFilament'
  };

  var LIB = [
    'float h11(float x){return fract(sin(x*127.1+7.0)*43758.5453);}',
    'vec4 eLeaf(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float curl=mix(-0.50,0.50,h11(seed*3.1));',
    '  q.x+=curl*(q.y*q.y-0.04);',
    '  float t2=clamp(abs(q.y*2.0),0.0,1.0);',
    '  float w=0.40*pow(max(1.0-t2,0.0),0.60)*pow(max(1.0+t2,0.0),0.22);',
    '  float d=abs(q.x)-w;',
    '  float a=1.0-smoothstep(-soft*0.6,soft*1.5,d);',
    '  float vein=exp(-abs(q.x)*30.0);',
    '  vec3 c=mix(vec3(0.30,0.34,0.12),vec3(0.68,0.62,0.26),h11(seed*11.3));',
    '  c*=1.0-vein*0.35;',
    '  return vec4(c,a);',
    '}',
    'vec4 eFirefly(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float d=length(q);',
    '  float ph=h11(seed*4.7)*6.283;',
    '  float pulse=0.55+0.45*sin(t*(1.6+h11(seed)*2.2)+ph);',
    '  float core=exp(-d*d*140.0);',
    '  float halo=exp(-d*d*52.0)*0.42;',
    '  float a=(core+halo)*pulse;',
    '  a*=1.0-smoothstep(0.34,0.50,d);',
    '  return vec4(vec3(1.0,0.86,0.42)+core*0.6,a);',
    '}',
    'vec4 eMote(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float d=length(q*vec2(1.0,1.25));',
    '  float a=(1.0-smoothstep(0.10,0.42,d))*0.55;',
    '  return vec4(mix(vec3(0.88,0.90,1.0),vec3(1.0,0.94,0.80),h11(seed*5.1)),a);',
    '}',
    'vec4 eSpark(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float d=length(q*vec2(2.2,1.0));',
    '  float core=exp(-d*d*200.0);',
    '  float halo=exp(-d*d*40.0);',
    '  float tail=1.0-smoothstep(0.012,0.075,length(q*vec2(7.0,1.0)+vec2(0.0,0.16)));',
    '  vec3 c=mix(vec3(1.0,0.38,0.08),vec3(1.0,0.92,0.60),core);',
    '  return vec4(c,core+halo*0.50+tail*0.45);',
    '}',
    'vec4 eRain(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float a=(1.0-smoothstep(0.008,0.026,abs(q.x)))*(1.0-smoothstep(0.28,0.60,abs(q.y)));',
    '  return vec4(vec3(0.72,0.80,0.92),a*0.55);',
    '}',
    'vec4 eSnow(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float d=length(q);',
    '  float ang=atan(q.y,q.x)+age*2.0+seed;',
    '  float k=abs(cos(ang*3.0));',
    '  float a=(1.0-smoothstep(0.24,0.50,d))*mix(0.62,1.0,k*h11(seed*2.3));',
    '  return vec4(vec3(0.94,0.96,1.0),a*0.85);',
    '}',
    'vec4 eBird(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float flap=sin(age*14.0+seed*6.283);',
    '  q.y+=abs(q.x)*flap*0.55;',
    '  float d=length(q*vec2(1.0,2.6));',
    '  float wing=1.0-smoothstep(0.10,0.30,d);',
    '  float body=1.0-smoothstep(0.05,0.13,length(q*vec2(3.2,1.0)));',
    '  return vec4(vec3(0.14,0.13,0.12),max(wing*0.95,body)*0.92);',
    '}',
    'vec4 eFilament(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float ph=seed*6.283;',
    '  float y=0.20*sin(q.x*6.0+t*0.7+ph);',
    '  float a=(1.0-smoothstep(0.010,0.030,abs(q.y-y)))*(1.0-smoothstep(0.34,0.50,abs(q.x)));',
    '  return vec4(vec3(0.62,0.82,1.0),a*0.7);',
    '}'
  ].join('\n');

  var VS = '#version 300 es\nin vec2 p;out vec2 vUv;void main(){vUv=p*0.5+0.5;gl_Position=vec4(p,0.,1.);}';

  function fx(v) { return Number(v).toFixed(4); }

  function baseFS(scene) {
    var boxes = (scene.layers[0] && scene.layers[0].text_boxes) || [];
    var boxCode = boxes.map(function (b) {
      return 'tb=max(tb,box(vUv,vec4(' + fx(b[0]) + ',' + fx(1 - b[3]) + ',' + fx(b[2]) + ',' + fx(1 - b[1]) + '),0.028));';
    }).join('\n  ');
    return [
      '#version 300 es',
      'precision highp float;in vec2 vUv;out vec4 o;',
      'uniform sampler2D uImg;',
      'uniform vec2 uRes,uLpos;',
      'uniform float uBass,uMid,uHigh,uOnset,uRelight,uSpotK,uShadow,uSpec,uGlintH,uGlintO,uBreath;',
      'float box(vec2 uv,vec4 r,float f){vec2 a=smoothstep(r.xy-vec2(f),r.xy+vec2(f),uv);',
      '  vec2 b=1.0-smoothstep(r.zw-vec2(f),r.zw+vec2(f),uv);return a.x*a.y*b.x*b.y;}',
      'void main(){',
      '  vec3 orig=texture(uImg,vUv).rgb;',
      '  float tx=0.0;float tb=0.0;',
      '  ' + boxCode,
      '  tx=max(tx,tb);float txm=1.0-tx;',
      '  vec3 c=orig;',
      '  float lowLum=dot(textureLod(uImg,vUv,2.6).rgb,vec3(.3333));',
      '  vec2 dv=(vUv-uLpos)*vec2(uRes.x/uRes.y,1.0);',
      '  float spot=exp(-dot(dv,dv)*uSpotK);',
      '  float mask=(0.22+0.78*smoothstep(0.02,0.78,lowLum))*txm;',
      '  c*=1.0+uRelight*spot*mask;',
      '  c*=1.0-uShadow*uBass*(1.0-mask)*(1.0-tx);',
      '  c+=vec3(1.0,0.95,0.88)*uSpec*spot*smoothstep(0.48,0.95,lowLum)*txm;',
      '  c*=1.0+(uGlintH*uHigh+uGlintO*uOnset)*smoothstep(0.50,0.92,lowLum)*txm;',
      '  c*=1.0+uBreath*uMid*0.18*txm;',
      '  c=mix(c,orig,tx);',
      '  o=vec4(c,1.0);',
      '}'
    ].join('\n');
  }

  function particleBody(parts) {
    return parts.map(function (L, idx) {
      var P = Object.assign({
        count: 20, size: 0.04, size_depth: 0.03, speed: 0.04, sway: 0.06,
        spin: 0.9, alpha: 0.85, alpha_far: 0.30, breathe: 0, life: 7
      }, L.params || {});
      var n = Math.min(P.count, 48);
      var mo = ['fall', 'rise', 'drift', 'wander', 'fly'].indexOf(L.motion || 'fall');
      if (mo < 0) mo = 0;
      var r = L.region || [0, 0, 1, 1];
      var col = L.color || [1, 1, 1];
      var asp = (L.aspect === undefined) ? 0.62 : L.aspect;
      var fn = ELEM_FN[L.element] || 'eMote';
      var pos;
      if (mo === 0) pos = 'vec2(sx+' + fx(P.sway) + '*sin(age*' + fx(P.life) + '*0.9+ph)*(0.4+0.6*dep), sy+age*(' + fx(r[3]) + '-sy)+age*age*0.18)';
      else if (mo === 1) pos = 'vec2(sx+' + fx(P.sway) + '*0.6*sin(age*' + fx(P.life) + '*1.1+ph)*dep, sy-age*(sy-(' + fx(r[1]) + '-0.18)))';
      else if (mo === 2) pos = 'vec2(sx+age*((' + fx(r[2]) + '+0.2)-sx), sy+' + fx(P.sway) + '*0.35*sin(age*' + fx(P.life) + '*0.7+fi))';
      else if (mo === 3) pos = 'vec2(sx+' + fx(P.sway) + '*sin(age*' + fx(P.life) + '*0.37+fi*1.3)*0.6, sy+' + fx(P.sway) + '*cos(age*' + fx(P.life) + '*0.29+fi*2.1)*0.6)';
      else pos = 'vec2(' + fx(r[0]) + '-' + fx((r[2] - r[0]) * 0.3) + '+age*' + fx((r[2] - r[0]) * 1.6) + ', sy+' + fx(P.sway) + '*0.2*sin(age*' + fx(P.life) + '*1.4+fi*2.1))';

      return [
        'for(int i=0;i<' + n + ';i++){',
        '  float fi=float(i)+0.5;',
        '  float off=hash(vec2(fi,7.31))*' + fx(P.life) + ';',
        '  float gait=(uT+off)/' + fx(P.life) + ';',
        '  float gen=floor(gait), age=fract(gait);',
        '  if(age<0.02||age>0.985) continue;',
        '  float seed=fi+gen*97.0;',
        '  float hx=hash(vec2(seed,1.0)), hy=hash(vec2(seed,4.3));',
        '  float hd=hash(vec2(seed,9.1)), hs=hash(vec2(seed,6.2));',
        '  float dep=0.30+0.70*hd;',
        '  float sx=' + fx(r[0]) + '+' + fx(r[2] - r[0]) + '*hx, sy=' + fx(r[1]) + '+' + fx(r[3] - r[1]) + '*hy;',
        '  float ph=fi*1.7;',
        '  vec2 pos=' + pos + ';',
        '  if(pos.y<' + fx(r[1] - 0.3) + '||pos.y>' + fx(r[3] + 0.3) + '||pos.x<' + fx(r[0] - 0.35) + '||pos.x>' + fx(r[2] + 0.35) + ') continue;',
        '  float sz=' + fx(P.size) + '+' + fx(P.size_depth) + '*dep;',
        '  float rot=age*' + fx(P.life) + '*' + fx(P.spin) + '*(0.5+hs)+ph;',
        '  float env=min(1.0,age/0.16)*min(1.0,(1.0-age)/0.22);',
        '  float al=(' + fx(P.alpha_far) + '+(' + fx(P.alpha) + '-' + fx(P.alpha_far) + ')*dep)*env;',
        (P.breathe > 0 ? '  al*=(1.0-' + fx(P.breathe) + '*0.5)+' + fx(P.breathe) + '*0.5*sin(uT*2.0+fi*3.1);' : ''),
        '  vec2 vv=vec2(sz*' + fx(asp) + ',sz);',
        '  float flipv=cos(age*(2.2+1.6*h11(seed*1.7))+seed);',
        '  vv.x*=0.42+0.58*abs(flipv);',
        '  vec2 q=(vUv-pos)/vv;',
        '  float cs=cos(rot),sn=sin(rot);q=mat2(cs,sn,-sn,cs)*q;',
        '  float pxq=1.35/(uRes.y*sz);',
        '  float soft=max(pxq*(1.0+2.4*(1.0-dep)),0.012);',
        '  vec4 EL=' + fn + '(q,seed,age,uT,flipv,soft);',
        '  float wnd=1.0-smoothstep(0.44,0.54,length(q));',
        '  float a=EL.a*wnd;',
        '  float cov=a*al*(1.0-tx);',
        '  acc+=EL.rgb*vec3(' + fx(col[0]) + ',' + fx(col[1]) + ',' + fx(col[2]) + ')*cov;',
        '  accA=max(accA,cov);',
        '}'
      ].join('\n');
    }).join('\n');
  }

  function particleFS(scene) {
    var parts = scene.layers.filter(function (l) { return l.type === 'particle'; });
    var boxes = (scene.layers[0] && scene.layers[0].text_boxes) || [];
    var boxCode = boxes.map(function (b) {
      return 'tb=max(tb,box(vUv,vec4(' + fx(b[0]) + ',' + fx(1 - b[3]) + ',' + fx(b[2]) + ',' + fx(1 - b[1]) + '),0.028));';
    }).join('\n  ');
    return [
      '#version 300 es',
      'precision highp float;in vec2 vUv;out vec4 o;',
      'uniform sampler2D uImg;uniform vec2 uRes;uniform float uT;',
      'float hash(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453123);}',
      'float box(vec2 uv,vec4 r,float f){vec2 a=smoothstep(r.xy-vec2(f),r.xy+vec2(f),uv);',
      '  vec2 b=1.0-smoothstep(r.zw-vec2(f),r.zw+vec2(f),uv);return a.x*a.y*b.x*b.y;}',
      LIB,
      'void main(){',
      '  float tx=0.0;float tb=0.0;',
      '  ' + boxCode,
      '  tx=max(tx,tb);',
      '  vec3 acc=vec3(0.0);float accA=0.0;',
      particleBody(parts),
      '  o=vec4(acc,accA);',
      '}'
    ].join('\n');
  }

  function compile(gl, type, src) {
    var s = gl.createShader(type);
    gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      var log = gl.getShaderInfoLog(s);
      gl.deleteShader(s);
      throw new Error('shader: ' + log);
    }
    return s;
  }

  function program(gl, vsSrc, fsSrc) {
    var p = gl.createProgram();
    gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, vsSrc));
    gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, fsSrc));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error('link: ' + gl.getProgramInfoLog(p));
    return p;
  }

  // ---- bindings 求值（缓存编译后的函数）
  var exprCache = {};
  function evalBindings(bindings, a, t, out) {
    if (!bindings) return out;
    for (var k in bindings) {
      if (!Object.prototype.hasOwnProperty.call(bindings, k)) continue;
      var key = k + '=' + bindings[k];
      var f = exprCache[key];
      if (!f) {
        try { f = new Function('a', 't', 'return (' + bindings[k] + ');'); }
        catch (e) { f = null; }
        exprCache[key] = f;
      }
      if (f) {
        try { var v = f(a, t); if (typeof v === 'number' && isFinite(v)) out[k] = v; }
        catch (e) { /* 保持默认 */ }
      }
    }
    return out;
  }

  function SceneRenderer(canvas) {
    this.canvas = canvas;
    this.gl = canvas.getContext('webgl2', { alpha: false, antialias: false, premultipliedAlpha: false });
    this.ok = !!this.gl;
    this.scene = null;
    this.tex = null;
    this.progBase = null;
    this.progPart = null;
    this.nParts = 0;
    this.t = 0;
    this.audio = { bass: 0, mid: 0, high: 0, onset: 0 };
    this.raf = 0;
    this.running = false;
    this.paused = false;
    this._last = 0;
    if (this.ok) this._initQuad();
  }

  SceneRenderer.prototype._initQuad = function () {
    var gl = this.gl;
    var b = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, b);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    this.quad = b;
  };

  SceneRenderer.prototype.load = function (scene, imageUrl) {
    var self = this;
    if (!this.ok || !scene) return Promise.reject(new Error('no gl or scene'));
    this.scene = scene;
    var w = (scene.canvas && scene.canvas[0]) || 720;
    var h = (scene.canvas && scene.canvas[1]) || 720;
    this.canvas.width = w; this.canvas.height = h;
    var gl = this.gl;
    this.progBase = program(gl, VS, baseFS(scene));
    this.progPart = program(gl, VS, particleFS(scene));
    this.nParts = scene.layers.filter(function (l) { return l.type === 'particle'; }).length;
    return new Promise(function (res, rej) {
      var im = new Image();
      im.crossOrigin = 'anonymous';
      im.onload = function () {
        var t = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, t);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, im);
        self.tex = t;
        res(self);
      };
      im.onerror = function () { rej(new Error('cover load failed')); };
      im.src = imageUrl;
    });
  };

  SceneRenderer.prototype.setAudio = function (a) {
    if (a) {
      this.audio.bass = a.bass || 0;
      this.audio.mid = a.mid || 0;
      this.audio.high = a.high || 0;
      this.audio.onset = a.onset || 0;
    }
  };

  SceneRenderer.prototype._draw = function () {
    var gl = this.gl, S = this.scene, L0 = S.layers[0] || {}, P0 = L0.params || {};
    var A = this.audio, t = this.t;
    var env = { t: t, bass: A.bass, mid: A.mid, high: A.high, onset: A.onset };

    // base
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.disable(gl.BLEND);
    gl.useProgram(this.progBase);
    var loc = gl.getAttribLocation(this.progBase, 'p');
    gl.enableVertexAttribArray(loc);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.tex);
    gl.uniform1i(gl.getUniformLocation(this.progBase, 'uImg'), 0);
    gl.uniform2f(gl.getUniformLocation(this.progBase, 'uRes'), this.canvas.width, this.canvas.height);
    var b = evalBindings(L0.bindings, env, t, {
      light_x: (P0.light_x === undefined) ? 0.48 : P0.light_x,
      light_y: (P0.light_y === undefined) ? 0.46 : P0.light_y,
      relight: (P0.relight === undefined) ? 0.35 : P0.relight,
      spec_amt: (P0.spec_amt === undefined) ? 0.06 : P0.spec_amt,
      shadow_bass: (P0.shadow_bass === undefined) ? 0.03 : P0.shadow_bass,
      glint_high: (P0.glint_high === undefined) ? 0.03 : P0.glint_high,
      glint_onset: (P0.glint_onset === undefined) ? 0.05 : P0.glint_onset,
      subject_breath: (P0.subject_breath === undefined) ? 0.10 : P0.subject_breath,
      spot_k: (P0.spot_k === undefined) ? 3.0 : P0.spot_k
    });
    gl.uniform2f(gl.getUniformLocation(this.progBase, 'uLpos'), b.light_x, b.light_y);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uSpotK'), b.spot_k);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uRelight'), b.relight);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uSpec'), b.spec_amt);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uShadow'), b.shadow_bass);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uGlintH'), b.glint_high);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uGlintO'), b.glint_onset);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uBreath'), b.subject_breath);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uBass'), A.bass);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uMid'), A.mid);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uHigh'), A.high);
    gl.uniform1f(gl.getUniformLocation(this.progBase, 'uOnset'), A.onset);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    // particles
    if (this.nParts > 0) {
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.useProgram(this.progPart);
      var l2 = gl.getAttribLocation(this.progPart, 'p');
      gl.enableVertexAttribArray(l2);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
      gl.vertexAttribPointer(l2, 2, gl.FLOAT, false, 0, 0);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      gl.uniform1i(gl.getUniformLocation(this.progPart, 'uImg'), 0);
      gl.uniform2f(gl.getUniformLocation(this.progPart, 'uRes'), this.canvas.width, this.canvas.height);
      gl.uniform1f(gl.getUniformLocation(this.progPart, 'uT'), t);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.disable(gl.BLEND);
    }
  };

  SceneRenderer.prototype._loop = function (now) {
    if (!this.running) return;
    var dt = this._last ? Math.min((now - this._last) / 1000, 0.1) : 0;
    this._last = now;
    if (!this.paused) {
      this.t += dt;
      this._draw();
    }
    this.raf = requestAnimationFrame(this._loop.bind(this));
  };

  SceneRenderer.prototype.start = function () {
    if (!this.ok || this.running) return;
    this.running = true;
    this._last = 0;
    this.raf = requestAnimationFrame(this._loop.bind(this));
  };

  SceneRenderer.prototype.stop = function () {
    this.running = false;
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
  };

  SceneRenderer.prototype.pause = function (p) { this.paused = !!p; };

  SceneRenderer.prototype.destroy = function () {
    this.stop();
    if (!this.ok) return;
    var gl = this.gl;
    if (this.tex) gl.deleteTexture(this.tex);
    if (this.progBase) gl.deleteProgram(this.progBase);
    if (this.progPart) gl.deleteProgram(this.progPart);
    this.tex = null; this.progBase = null; this.progPart = null;
  };

  SceneRenderer.supports = function () {
    try {
      var c = document.createElement('canvas');
      return !!c.getContext('webgl2');
    } catch (e) { return false; }
  };

  root.SceneRenderer = SceneRenderer;
})(typeof window !== 'undefined' ? window : globalThis);
