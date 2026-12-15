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
    'vec4 eBubble(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float d=length(q);',
    '  float ring=1.0-smoothstep(0.008,0.030,abs(d-0.82));',
    '  float glow=exp(-d*d*3.2)*0.22;',
    '  float hl=1.0-smoothstep(0.010,0.040,abs(d-0.55))*smoothstep(-0.2,0.4,-q.x+q.y);',
    '  return vec4(vec3(0.86,0.94,1.0),(ring*0.85+glow+hl*0.35)*(1.0-smoothstep(0.9,1.0,d)));',
    '}',
    'vec4 eSmoke(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float d=length(q*vec2(1.0,0.85));',
    '  float a=(1.0-smoothstep(0.15,0.95,d))*0.30;',
    '  a*=smoothstep(0.0,0.25,age)*(1.0-smoothstep(0.55,1.0,age));',
    '  return vec4(mix(vec3(0.82,0.84,0.88),vec3(0.95,0.96,0.98),h11(seed*3.1)),a);',
    '}',
    'vec4 eStar(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float d=length(q);',
    '  float cross=exp(-abs(q.y)*38.0)*exp(-abs(q.x)*3.2);',
    '  cross=max(cross,exp(-abs(q.x)*38.0)*exp(-abs(q.y)*3.2));',
    '  float core=exp(-d*d*26.0);',
    '  float tw=0.55+0.45*sin(t*(1.4+h11(seed)*1.6)+h11(seed*5.7)*6.283);',
    '  return vec4(vec3(0.94,0.97,1.0),(cross*0.55+core*0.75)*tw);',
    '}',
    'vec4 eFilament(vec2 q,float seed,float age,float t,float flip,float soft){',
    '  float ph=seed*6.283;',
    '  float y=0.20*sin(q.x*6.0+t*0.7+ph);',
    '  float a=(1.0-smoothstep(0.010,0.030,abs(q.y-y)))*(1.0-smoothstep(0.34,0.50,abs(q.x)));',
    '  return vec4(vec3(0.62,0.82,1.0),a*0.7);',
    '}'
  ].join('\n');

  var VS = '#version 300 es\nin vec2 p;out vec2 vUv;void main(){vUv=p*0.5+0.5;gl_Position=vec4(p,0.,1.);}';

  // ---- 粒子：实例化四边形（每颗粒子只画自己的小方块，不再全屏逐像素循环）
  var PVS = [
    '#version 300 es',
    'in vec2 aCorner;',
    'uniform float uT,uLife,uSize,uSizeDepth,uSway,uSpin,uAspect,uAlpha,uAlphaFar,uAudio,uLayerSeed;',
    'uniform vec4 uRegion;uniform int uMotion;uniform vec2 uOff;',
    'out vec2 vQ;out vec2 vUvS;flat out float vSeed;flat out float vDep;flat out float vRot;',
    'flat out float vFlip;flat out float vAlpha;flat out float vAge;',
    'float hash(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453123);}',
    'float h11(float x){return fract(sin(x*127.1+7.0)*43758.5453);}',
    'void main(){',
    '  float ls=uLayerSeed;',
    '  float fi=float(gl_InstanceID)+0.5;',
    '  float off=hash(vec2(fi,7.31))*uLife;',
    '  float gait=(uT+off)/uLife;',
    '  float gen=floor(gait), age=fract(gait);',
    '  float seed=fi+gen*97.0+ls*137.0;',
    '  float hx=hash(vec2(seed,1.0)), hy=hash(vec2(seed,4.3));',
    '  float hd=hash(vec2(seed,9.1)), hs=hash(vec2(seed,6.2));',
    '  float dep=0.30+0.70*hd;',
    '  float sx=uRegion.x+(uRegion.z-uRegion.x)*hx;',
    '  float sy=uRegion.y+(uRegion.w-uRegion.y)*hy;',
    '  float ph=fi*1.7+ls*6.283;',
    '  vec2 pos;',
    '  if(uMotion==0)      pos=vec2(sx+uSway*sin(age*uLife*0.9+ph)*(0.4+0.6*dep), sy+age*(uRegion.w-sy)+age*age*0.18);',
    '  else if(uMotion==1) pos=vec2(sx+uSway*0.6*sin(age*uLife*1.1+ph)*dep, sy-age*(sy-(uRegion.y-0.18)));',
    '  else if(uMotion==2) pos=vec2(sx+age*((uRegion.z+0.2)-sx), sy+uSway*0.35*sin(age*uLife*0.7+fi));',
    '  else if(uMotion==3) pos=vec2(sx+uSway*sin(age*uLife*0.37+fi*1.3)*0.6, sy+uSway*cos(age*uLife*0.29+fi*2.1)*0.6);',
    '  else                pos=vec2(uRegion.x-(uRegion.z-uRegion.x)*0.3+age*(uRegion.z-uRegion.x)*1.6, sy+uSway*0.2*sin(age*uLife*1.4+fi*2.1));',
    '  float lat=(0.025+0.045*ls)*sin(uT*(0.035+0.02*ls)+ls*3.0);',
    '  pos.x+=lat; pos.y+=lat*0.35;',
    '  float mood=0.5+0.5*sin(uT*(0.045+0.030*ls)+ls*6.283);',
    '  float eve=0.5+0.5*sin(uT*(0.100+0.090*h11(seed))+h11(seed*2.3)*6.283);',
    '  float gate=smoothstep(0.14,0.62,mood*0.62+eve*0.58);',
    '  float sz=(uSize+uSizeDepth*dep)*(0.82+0.36*eve);',
    '  float rot=age*uLife*uSpin*(0.5+hs)+ph;',
    '  float env=min(1.0,age/0.16)*min(1.0,(1.0-age)/0.22);',
    '  float al=(uAlphaFar+(uAlpha-uAlphaFar)*dep)*env;',
    // uAudio 这里是「慢包络」不是拍点：拍点直接乘 alpha 会让元素跟着鼓点一明一灭
    '  al*=(0.12+1.05*gate)*(0.74+0.26*uAudio);',
    '  float flipv=cos(age*(2.2+1.6*h11(seed*1.7))+seed);',
    '  vec2 vv=vec2(sz*uAspect,sz);',
    '  vv.x*=0.42+0.58*abs(flipv);',
    '  vec2 wp=pos+aCorner*vv+uOff;',
    '  vQ=aCorner;vUvS=wp;vSeed=seed;vDep=dep;vRot=rot;vFlip=flipv;vAlpha=al;vAge=age;',
    '  if(age<0.02||age>0.985||pos.y<uRegion.y-0.35||pos.y>uRegion.w+0.35||pos.x<uRegion.x-0.40||pos.x>uRegion.z+0.40){',
    '    gl_Position=vec4(3.0,3.0,0.0,1.0);return;',
    '  }',
    '  gl_Position=vec4(wp.x*2.0-1.0,1.0-wp.y*2.0,0.0,1.0);',
    '}'
  ].join('\n');

  var PFS_HEAD = [
    '#version 300 es',
    'precision highp float;',
    'in vec2 vQ;in vec2 vUvS;flat in float vSeed;flat in float vDep;flat in float vRot;',
    'flat in float vFlip;flat in float vAlpha;flat in float vAge;',
    'uniform int uElem;uniform vec3 uColor;uniform sampler2D uImg;uniform float uShade;',
    'uniform vec4 uBoxA[4];uniform int uBoxN;',
    'float tmask(vec2 uv){float m=0.0;float f=0.022;',
    '  for(int i=0;i<4;i++){if(i>=uBoxN)break;vec4 r=uBoxA[i];',
    '    vec2 a=smoothstep(r.xy-vec2(f),r.xy+vec2(f),uv);',
    '    vec2 b=1.0-smoothstep(r.zw-vec2(f),r.zw+vec2(f),uv);',
    '    m=max(m,a.x*a.y*b.x*b.y);}',
    '  return m;}',
    'out vec4 o;'
  ].join('\n');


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

  // 形态近似：新元素按"形状族"落到已实现的 GLSL 函数（细节以 Canvas2D 为准）
  var ELEM_ID = {
    leaf: 0, petal: 0, feather: 0,
    firefly: 1, moth: 1,
    mote: 2, dandelion: 2, pollen: 2, dust: 2,
    spark: 3, ember: 3,
    rain: 4,
    snow: 5, foam: 5,
    bird: 6, butterfly: 6,
    filament: 7, ripple: 7,
    bubble: 8, smoke: 9, mist: 9, star: 10
  };

  function particleFS() {
    var disp = [
      '  vec4 EL=vec4(0.0);',
      '  if(uElem==0) EL=eLeaf(q,vSeed,vAge,uT,vFlip,soft);',
      '  else if(uElem==1) EL=eFirefly(q,vSeed,vAge,uT,vFlip,soft);',
      '  else if(uElem==2) EL=eMote(q,vSeed,vAge,uT,vFlip,soft);',
      '  else if(uElem==3) EL=eSpark(q,vSeed,vAge,uT,vFlip,soft);',
      '  else if(uElem==4) EL=eRain(q,vSeed,vAge,uT,vFlip,soft);',
      '  else if(uElem==5) EL=eSnow(q,vSeed,vAge,uT,vFlip,soft);',
      '  else if(uElem==6) EL=eBird(q,vSeed,vAge,uT,vFlip,soft);',
      '  else if(uElem==7) EL=eFilament(q,vSeed,vAge,uT,vFlip,soft);',
      '  else if(uElem==8) EL=eBubble(q,vSeed,vAge,uT,vFlip,soft);',
      '  else if(uElem==9) EL=eSmoke(q,vSeed,vAge,uT,vFlip,soft);',
      '  else EL=eStar(q,vSeed,vAge,uT,vFlip,soft);'
    ].join('\n');
    return [
      PFS_HEAD,
      'uniform float uT;',
      LIB,
      'void main(){',
      '  vec2 q=vQ;',
      '  float c=cos(-vRot),s=sin(-vRot);',
      '  q=mat2(c,s,-s,c)*q;',
      '  float soft=0.05+0.07*(1.0-vDep);',
      '  float wnd=1.0-smoothstep(0.66,1.00,length(q));',
      disp,
      '  float a=EL.a*wnd*vAlpha*(1.0-tmask(vUvS));',
      '  if(a<=0.002) discard;',
      '  vec3 rgb=EL.rgb*(0.55+0.95*uColor);',
      '  rgb*=uShade;',
      '  o=vec4(rgb*a,a);',
      '}'
    ].join('\n');
  }

  /* ---------- 版本变体：同专辑不同曲目按 seed 抽不同元素组合 ---------- */
  function fnv(str) {
    var h = 2166136261 >>> 0;
    for (var i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }
    return h >>> 0;
  }
  function mulberry(a) {
    return function () {
      a |= 0; a = a + 0x6D2B79F5 | 0;
      var t = Math.imul(a ^ a >>> 15, 1 | a);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
  }
  function buildLayers(scene, seed) {
    var FX = root.FxLib;
    if (!seed) {
      var raw = (scene.layers || []).slice();
      return FX ? FX.apply(raw, scene.tag, 1) : raw;
    }
    var rng = mulberry(seed);
    var out = [], used = {};
    var parts = (scene.layers || []).filter(function (l) { return l.type === 'particle'; });
    (scene.layers || []).forEach(function (L) {
      if (L.type !== 'particle') { out.push(JSON.parse(JSON.stringify(L))); return; }
    });
    // 前景（第一层粒子）视为专辑基调，必留；其余核心环境层按 seed 概率保留
    var idx = 0;
    parts.forEach(function (L) {
      var keep = (idx === 0) ? true : (rng() < 0.78);
      idx++;
      if (!keep) return;
      var c = JSON.parse(JSON.stringify(L));
      used[c.element] = 1;
      jitter(c, rng);
      out.push(c);
    });
    var pool = (scene.pool || []).filter(function (p) { return !used[p.element]; });
    for (var i = pool.length - 1; i > 0; i--) {
      var j = Math.floor(rng() * (i + 1)), tmp = pool[i]; pool[i] = pool[j]; pool[j] = tmp;
    }
    // 候选越多、越"满"的场景给越多元素（2~4），避免大场景里只飘一种东西
    var k = 2 + (rng() < 0.55 ? 1 : 0) + ((pool.length >= 8 && rng() < 0.5) ? 1 : 0);
    // 选型交给语义排序（场景 label / 色温 / 能量 + seed 抖动），不再纯 hash 抽
    var pick = (FX && FX.pickPool)
      ? FX.pickPool(pool, scene.tag, seed, Math.min(k, pool.length))
      : pool.slice(0, Math.min(k, pool.length));
    for (var n = 0; n < pick.length; n++) {
      var L2 = JSON.parse(JSON.stringify(pick[n]));
      L2.count = Math.max(6, Math.min(44, Math.round(L2.count * (0.5 + 0.9 * rng()))));
      jitter(L2, rng);
      L2.id = L2.id + 'v' + n;
      out.push(L2);
    }
    return FX ? FX.apply(out, scene.tag, seed) : out;
  }

  function jitter(L, rng) {
    var p = L.params = L.params || {};
    var st = (p.size === undefined) ? 0.04 : p.size;
    p.size = Math.max(0.009, Math.min(0.052, st * (0.80 + 0.40 * rng())));
    // 与 Canvas2D 侧同一口径：远近只差约 1.6 倍面积（0.55+0.35 会小近一半，远景等于看不见）
    p.size_depth = Math.max(0.006, p.size * 0.45);
    p.life = (p.life === undefined ? 10 : p.life) * (0.80 + 0.45 * rng());
    p.sway = (p.sway === undefined ? 0.06 : p.sway) * (0.55 + 1.15 * rng());
    p.alpha = (p.alpha === undefined ? 0.85 : p.alpha) * (0.82 + 0.30 * rng());
    if (L.count) L.count = Math.max(6, Math.min(44, Math.round(L.count * (0.70 + 0.65 * rng()))));
    // 随机左右镜像，同一元素在不同曲目里走向不同
    if (rng() < 0.45 && L.region) {
      L.region = [1 - L.region[2], L.region[1], 1 - L.region[0], L.region[3]];
    }
    // 色相轻微偏移
    if (L.color) {
      var w = rng() * 0.22 - 0.11;
      L.color = [clamp01(L.color[0] + w), clamp01(L.color[1] + w * 0.8), clamp01(L.color[2] - w * 0.6)];
    }
  }
  function clamp01(v) { return v < 0 ? 0 : (v > 1 ? 1 : v); }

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

  var MOTION = {fall: 0, rise: 1, drift: 2, wander: 3, fly: 4};

  function SceneRenderer(canvas) {
    this.canvas = canvas;
    this.gl = canvas.getContext('webgl2', {alpha: false, antialias: false, premultipliedAlpha: false});
    this.ok = !!this.gl;
    this.scene = null;
    this.layers = [];
    this.tex = null;
    this.progBase = null;
    this.progPart = null;
    this.t = 0;
    this.seed = 0;
    this.audio = {bass: 0, mid: 0, high: 0, onset: 0, level: 0};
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
    var q = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, q);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    this.corner = q;
  };

  SceneRenderer.prototype.load = function (scene, imageUrl, opts) {
    var self = this;
    opts = opts || {};
    if (!this.ok || !scene) return Promise.reject(new Error('no gl or scene'));
    this.scene = scene;
    this.seed = (opts.seed === undefined) ? 0 : (opts.seed >>> 0);
    this.layers = buildLayers(scene, this.seed).filter(function (l) { return l.type === 'particle'; });
    var w = (scene.canvas && scene.canvas[0]) || 720;
    var h = (scene.canvas && scene.canvas[1]) || 720;
    this.canvas.width = w; this.canvas.height = h;
    var gl = this.gl;
    if (this.progBase) { gl.deleteProgram(this.progBase); this.progBase = null; }
    if (this.progPart) { gl.deleteProgram(this.progPart); this.progPart = null; }
    this.progBase = program(gl, VS, baseFS(scene));
    if (this.layers.length) this.progPart = program(gl, PVS, particleFS());
    return new Promise(function (res, rej) {
      var im = new Image();
      im.crossOrigin = 'anonymous';
      im.onload = function () {
        if (self.tex) gl.deleteTexture(self.tex);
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
    if (!a) return;
    this.audio.bass = a.bass || 0;
    this.audio.mid = a.mid || 0;
    this.audio.high = a.high || 0;
    this.audio.onset = a.onset || 0;
    this.audio.level = Math.max(this.audio.bass, this.audio.mid * 0.85, this.audio.high * 0.7, this.audio.onset * 0.6);
  };

  SceneRenderer.prototype._drawBase = function () {
    var gl = this.gl, S = this.scene, L0 = (S.layers && S.layers[0]) || {}, P0 = L0.params || {};
    var A = this.audio, t = this.t;
    var env = {t: t, bass: A.bass, mid: A.mid, high: A.high, onset: A.onset};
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
  };

  SceneRenderer.prototype._drawParticles = function () {
    var gl = this.gl, P = this.progPart, A = this.audio, t = this.t;
    if (!P) return;
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.useProgram(P);
    var loc = gl.getAttribLocation(P, 'aCorner');
    gl.enableVertexAttribArray(loc);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.corner);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    gl.uniform1f(gl.getUniformLocation(P, 'uT'), t);
    // 元素的活跃度只吃 τ≈1.2s 的慢包络（与 Canvas2D 同口径），不吃瞬时频段/拍点。
    var dtE = this._elemT === undefined ? 0.016 : Math.max(0, Math.min(0.10, t - this._elemT));
    this._elemT = t;
    // WebGL 这条路径没有 _analyze，就用总电平当作活动度（同样是慢量，不是拍点）。
    var dynRaw = (this._dyn === undefined) ? (A.level || 0) : this._dyn;
    var dynT = Math.max(0, Math.min(1, dynRaw));
    this._elemEnv = (this._elemEnv === undefined) ? dynT
      : this._elemEnv + (dynT - this._elemEnv) * Math.min(1, dtE / 1.2);
    var band = {bass: this._elemEnv, mid: this._elemEnv, high: this._elemEnv, onset: this._elemEnv};
    var boxes = ((this.scene.layers && this.scene.layers[0] && this.scene.layers[0].text_boxes) || []).slice(0, 4);
    var arr = new Float32Array(16);
    for (var bi = 0; bi < boxes.length; bi++) {
      arr[bi * 4] = boxes[bi][0]; arr[bi * 4 + 1] = boxes[bi][1];
      arr[bi * 4 + 2] = boxes[bi][2]; arr[bi * 4 + 3] = boxes[bi][3];
    }
    var locBoxN = gl.getUniformLocation(P, 'uBoxN');
    gl.uniform1i(locBoxN, boxes.length);
    var locBox = gl.getUniformLocation(P, 'uBoxA');
    if (locBox) gl.uniform4fv(locBox, arr);
    for (var i = 0; i < this.layers.length; i++) {
      var L = this.layers[i], pp = L.params || {};
      var n = Math.max(1, Math.min(48, pp.count === undefined ? L.count : L.count));
      gl.uniform1f(gl.getUniformLocation(P, 'uLife'), pp.life === undefined ? 10 : pp.life);
      gl.uniform1f(gl.getUniformLocation(P, 'uSize'), pp.size === undefined ? 0.04 : pp.size);
      gl.uniform1f(gl.getUniformLocation(P, 'uSizeDepth'), pp.size_depth === undefined ? 0.028 : pp.size_depth);
      gl.uniform1f(gl.getUniformLocation(P, 'uSway'), pp.sway === undefined ? 0.06 : pp.sway);
      gl.uniform1f(gl.getUniformLocation(P, 'uSpin'), pp.spin === undefined ? 0 : pp.spin);
      gl.uniform1f(gl.getUniformLocation(P, 'uAspect'), L.aspect === undefined ? 0.62 : L.aspect);
      gl.uniform1f(gl.getUniformLocation(P, 'uAlpha'), pp.alpha === undefined ? 0.85 : pp.alpha);
      gl.uniform1f(gl.getUniformLocation(P, 'uAlphaFar'), pp.alpha_far === undefined ? 0.42 : pp.alpha_far);
      gl.uniform1f(gl.getUniformLocation(P, 'uAudio'), band[L.audio || 'mid'] || 0);
      gl.uniform1f(gl.getUniformLocation(P, 'uLayerSeed'), ((i + 1) * 0.6180339 + (this.seed % 997) * 0.001) % 1);
      var r = L.region || [0, 0, 1, 1];
      gl.uniform4f(gl.getUniformLocation(P, 'uRegion'), r[0], r[1], r[2], r[3]);
      gl.uniform1i(gl.getUniformLocation(P, 'uMotion'), MOTION[L.motion] === undefined ? 0 : MOTION[L.motion]);
      gl.uniform1i(gl.getUniformLocation(P, 'uElem'), ELEM_ID[L.element] === undefined ? 2 : ELEM_ID[L.element]);
      var c = L.color || [1, 1, 1];
      gl.uniform3f(gl.getUniformLocation(P, 'uColor'), c[0], c[1], c[2]);
      var uShadow = gl.getUniformLocation(P, 'uShade');
      var uOff = gl.getUniformLocation(P, 'uOff');
      if (L.element === 'leaf' || L.element === 'bird' || L.element === 'snow') {
        gl.uniform1f(uShadow, 0.30);
        gl.uniform2f(uOff, 0.0045, 0.0055);
        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, n);
      }
      gl.uniform1f(uShadow, 1.0);
      gl.uniform2f(uOff, 0.0, 0.0);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, n);
    }
    gl.disable(gl.BLEND);
  };

  SceneRenderer.prototype._draw = function () {
    var gl = this.gl;
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.disable(gl.BLEND);
    this._drawBase();
    this._drawParticles();
  };

  SceneRenderer.prototype.drawAt = function (t) { this.t = t; this._draw(); };

  SceneRenderer.prototype._loop = function (now) {
    if (!this.running) return;
    var dt = this._last ? Math.min((now - this._last) / 1000, 0.1) : 0;
    this._last = now;
    if (!this.paused) { this.t += dt; this._draw(); }
    this.raf = requestAnimationFrame(this._loop.bind(this));
  };

  SceneRenderer.prototype.start = function () {
    if (!this.ok || this.running) return;
    this.running = true; this._last = 0;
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
      var g = c.getContext('webgl2');
      if (!g) return false;
      return !!g.drawArraysInstanced;
    } catch (e) { return false; }
  };
  SceneRenderer.probe = function () {
    try {
      var c = document.createElement('canvas');
      var g = c.getContext('webgl2');
      if (!g) return {webgl2: false};
      var d = g.getExtension('WEBGL_debug_renderer_info');
      return {webgl2: true, instanced: !!g.drawArraysInstanced,
              gpu: d ? String(g.getParameter(d.UNMASKED_RENDERER_WEBGL)) : '',
              maxTex: g.getParameter(g.MAX_TEXTURE_SIZE)};
    } catch (e) { return {webgl2: false, err: String(e)}; }
  };
  SceneRenderer.fnv = fnv;
  SceneRenderer.buildLayers = buildLayers;

  root.SceneRenderer = SceneRenderer;
})(typeof window !== 'undefined' ? window : globalThis);
