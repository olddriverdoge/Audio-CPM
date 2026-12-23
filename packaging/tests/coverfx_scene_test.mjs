/* 场景渲染器验收（puppeteer + swiftshader，不靠肉眼）
 *   node coverfx_scene_test.mjs
 *
 * 覆盖：
 *  1) WebGL2 可用，着色器编译通过
 *  2) 元素真的画出来了（平底图上非零覆盖像素）
 *  3) 落叶方向向下（质心随 t 递增）
 *  4) 不同曲目 seed → 元素组合不同
 *  5) 元素丰度随时间变化（同层覆盖率非常数）
 */
import puppeteer from './node_modules/puppeteer-core/lib/puppeteer/puppeteer-core.js';
import http from 'http';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '../..');
const results = [];
const check = (n, ok, extra = '') => results.push([!!ok, n, extra]);

// 静态服务：repo 根
const srv = http.createServer((req, res) => {
  const p = path.join(ROOT, decodeURIComponent(req.url.split('?')[0]));
  fs.readFile(p, (e, buf) => {
    if (e) { res.writeHead(404); res.end('nf'); return; }
    const ext = path.extname(p);
    const mime = {'.js': 'text/javascript', '.html': 'text/html', '.json': 'application/json',
                  '.jpg': 'image/jpeg', '.png': 'image/png'}[ext] || 'application/octet-stream';
    res.writeHead(200, {'Content-Type': mime});
    res.end(buf);
  });
});
await new Promise(r => srv.listen(8907, r));

const gray = path.join(HERE, '.gray.jpg');
if (!fs.existsSync(gray)) {
  const {execSync} = await import('child_process');
  execSync(`ffmpeg -y -v error -f lavfi -i color=c=0x202a33:s=720x720 -frames:v 1 ${gray}`);
}

const page_html = `<!doctype html><meta charset="utf-8"><body style="margin:0;background:#000">
<canvas id="c"></canvas>
<script src="/frontend/js/coverfx.min.js"></script><script>
window.__scene = (els) => ({v:"1.1",canvas:[720,720],tag:"forest",layers:[
 {id:"ground",type:"base",src:"/packaging/tests/.gray.jpg",text_boxes:[],params:{},bindings:{}}].concat(els),pool:[]});
window.__boot = async (seed, els) => {
  document.getElementById('c').remove();
  const cv = document.createElement('canvas'); cv.id='c'; document.body.appendChild(cv);
  const r = new SceneRenderer(cv);
  await r.load(window.__scene(els), '/packaging/tests/.gray.jpg', {seed});
  window.__r = r; return r.layers.map(l => l.element + ':' + l.count);
};
window.__cent = (t) => {
  const r = window.__r; r.setAudio({bass:0.5,mid:0.55,high:0.5,onset:0.3}); r.drawAt(t);
  const gl = r.gl, w = r.canvas.width, h = r.canvas.height;
  const b = new Uint8Array(w*h*4); gl.readPixels(0,0,w,h,gl.RGBA,gl.UNSIGNED_BYTE,b);
  let s=0, sy=0, n=0;
  for (let y=0;y<h;y+=2) for (let x=0;x<w;x+=2) {
    const i=((h-1-y)*w+x)*4; const l=b[i]*0.3+b[i+1]*0.6+b[i+2]*0.1;
    if (l>70 && b[i]>b[i+2]*1.2) { s+=l; sy+=y; n++; }
  }
  return {n, cy: n ? sy/n : 0};
};
</script>`;

const b = await puppeteer.launch({executablePath: '/usr/local/bin/chromium', headless: true,
  args: ['--no-sandbox', '--use-gl=angle', '--use-angle=swiftshader',
         '--enable-unsafe-swiftshader', '--force-color-profile=srgb']});
const p = await b.newPage();
await p.setViewport({width: 720, height: 720});
const errs = [];
p.on('pageerror', e => errs.push(String(e).slice(0, 200)));
const pageFile = path.join(HERE, '.scene_page.html');
fs.writeFileSync(pageFile, page_html);
await p.goto('http://127.0.0.1:8907/packaging/tests/.scene_page.html', {waitUntil: 'load'});

const caps = await p.evaluate(() => window.SceneRenderer.probe());
check('WebGL2 可用', caps.webgl2);
check('实例化绘制可用', !!caps.instanced);

const LEAF = [{id: 'leaf1', type: 'particle', element: 'leaf', count: 26, motion: 'fall',
  region: [0.0, 0.02, 0.62, 1.04], color: [0.9, 0.82, 0.32], aspect: 0.6, audio: 'mid',
  params: {size: 0.04, size_depth: 0.028, sway: 0.06, spin: 1.4, alpha: 0.82, alpha_far: 0.22, life: 12.0}}];

let el = await p.evaluate((l) => window.__boot(424242, l), LEAF).catch(e => String(e));
check('着色器编译 / 场景装载', typeof el !== 'string', el);

const one = LEAF.map(o => Object.assign({}, o, {count: 1}));
await p.evaluate((l) => window.__boot(424242, l), one);
// 单颗粒子：同一世代内推两个时刻，验证位移方向（避免多粒子质心受生死分布干扰）
const dir = await p.evaluate(() => {
  const fract = v => v - Math.floor(v);
  const h = (a, b) => fract(Math.sin(a * 127.1 + b * 311.7) * 43758.5453);
  const life = window.__r.layers[0].params.life, off = h(0.5, 7.31) * life;
  const k = Math.floor((3 + off) / life) + 1;
  const t1 = life * (k + 0.30) - off, t2 = t1 + 0.22 * life;
  const a = window.__cent(t1), b = window.__cent(t2);
  return {t1, t2, y1: a.cy, y2: b.cy, n1: a.n, n2: b.n};
});
check('落叶向下（同颗粒子 y 递增）', dir.n1 > 30 && dir.n2 > 30 && dir.y2 - dir.y1 > 6,
  `cy ${dir.y1.toFixed(1)}→${dir.y2.toFixed(1)} n=${dir.n1}/${dir.n2}`);
await p.evaluate((l) => window.__boot(424242, l), LEAF);
const c1 = await p.evaluate(() => window.__cent(2));
check('元素有实际覆盖像素', c1.n > 400, 'px=' + c1.n);

// 丰度随时间变化：固定 t 差下的覆盖率不应恒定
const cov = [];
for (const t of [1, 5, 9, 13, 17]) cov.push((await p.evaluate((tt) => window.__cent(tt), t)).n);
const uniq = new Set(cov.map(v => Math.round(v / 40)));
check('元素丰度随时间变化', uniq.size >= 2, 'n=' + cov.join(','));

// 同场景不同 seed → 不同组合
const scene = {v: '1.1', canvas: [720, 720], tag: 'forest',
  layers: [{id: 'ground', type: 'base', src: '/packaging/tests/.gray.jpg', text_boxes: [], params: {}, bindings: {}},
           {id: 'leaf1', type: 'particle', element: 'leaf', count: 26, motion: 'fall', region: [0, 0.02, 0.62, 1.04], color: [0.9, 0.82, 0.32], aspect: 0.6, audio: 'mid', params: {size: 0.04, size_depth: 0.028, sway: 0.06, spin: 1.4, alpha: 0.82, alpha_far: 0.22, life: 12}},
           {id: 'firefly2', type: 'particle', element: 'firefly', count: 12, motion: 'wander', region: [0.02, 0.22, 0.72, 0.86], color: [1, 0.86, 0.45], aspect: 1, audio: 'high', params: {size: 0.028, size_depth: 0.02, sway: 0.06, spin: 0, alpha: 0.82, alpha_far: 0.22, life: 10}}],
  pool: [{id: 'snow', type: 'particle', element: 'snow', count: 14, motion: 'fall', region: [0, -0.1, 1, 0.95], color: [0.95, 0.97, 1], aspect: 1, audio: 'high', params: {size: 0.03, size_depth: 0.02, sway: 0.06, spin: 0, alpha: 0.8, alpha_far: 0.2, life: 10}},
         {id: 'spark', type: 'particle', element: 'spark', count: 12, motion: 'wander', region: [0.1, 0.3, 0.9, 0.9], color: [1, 0.8, 0.5], aspect: 1, audio: 'onset', params: {size: 0.03, size_depth: 0.02, sway: 0.06, spin: 0, alpha: 0.8, alpha_far: 0.2, life: 10}},
         {id: 'rain', type: 'particle', element: 'rain', count: 12, motion: 'fall', region: [0, -0.1, 1, 0.85], color: [0.8, 0.85, 0.95], aspect: 1, audio: 'high', params: {size: 0.03, size_depth: 0.02, sway: 0.06, spin: 0, alpha: 0.7, alpha_far: 0.2, life: 9}}]};

const sets = new Set();
for (const sd of [11, 22, 33, 44, 55]) {
  const out = await p.evaluate((s, sc) => {
    document.getElementById('c').remove();
    const cv = document.createElement('canvas'); cv.id = 'c'; document.body.appendChild(cv);
    const r = new SceneRenderer(cv);
    return r.load(sc, sc.layers[0].src, {seed: s}).then(() => r.layers.map(l => l.element).join('+'));
  }, sd, scene);
  sets.add(out);
}
check('不同曲目 seed 组合不同', sets.size >= 3, [...sets].join(' | '));
/* ---------- Canvas2D 兜底（无 WebGL2 的设备走这条） ---------- */
// 统一用「与无粒子基准帧做差」来测元素，避免底图亮度淹没粒子
const d2 = await p.evaluate(async (l) => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  const sc = {v: '1.1', canvas: [720, 720], tag: 'forest',
    layers: [{id: 'ground', type: 'base', src: '/packaging/tests/.gray.jpg', text_boxes: [], params: {}, bindings: {}}]
      .concat(l), pool: []};
  await r.load(sc, '/packaging/tests/.gray.jpg', {seed: 424242});
  r.setAudio({bass: 0.5, mid: 0.55, high: 0.5, onset: 0.3});
  const parts = r.layers.slice();
  const diff = (t) => {
    r.layers = []; r.drawAt(t);
    const base = r.ctx.getImageData(0, 0, cv.width, cv.height).data;
    r.layers = parts;
    r.drawAt(t);
    const d = r.ctx.getImageData(0, 0, cv.width, cv.height).data;
    let n = 0, sx = 0, sy = 0;
    for (let i = 0; i < d.length; i += 4) {
      const dv = Math.abs(d[i] - base[i]) + Math.abs(d[i+1] - base[i+1]) + Math.abs(d[i+2] - base[i+2]);
      if (dv > 26) { const q = i / 4; sx += q % cv.width; sy += (q / cv.width) | 0; n++; }
    }
    return {n, cx: n ? sx / n : 0, cy: n ? sy / n : 0};
  };
  const fract = v => v - Math.floor(v);
  const h = (a, b) => fract(Math.sin(a * 127.1 + b * 311.7) * 43758.5453);
  const life = r.layers[0].params.life, off = h(0.5, 7.31) * life;
  const k = Math.floor((3 + off) / life) + 1;
  const t1 = life * (k + 0.10) - off, t2 = life * (k + 0.42) - off;
  const a1 = diff(t1), a2 = diff(t2);
  return {n: a1.n, y1: a1.cy, y2: a2.cy, n1: a1.n, n2: a2.n};
}, LEAF.map(o => Object.assign({}, o, {count: 1})));
check('Canvas2D 有元素覆盖', d2.n > 150, 'px=' + d2.n);
check('Canvas2D 落叶向下', d2.n1 > 20 && d2.n2 > 20 && d2.y2 - d2.y1 > 6,
  `cy ${d2.y1.toFixed(1)}→${d2.y2.toFixed(1)}`);

const d2multi = await p.evaluate(async (l) => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); cv.id = 'c3'; document.body.appendChild(cv);
  const r = new Scene2D(cv);
  const sc = {v: '1.1', canvas: [720, 720], tag: 'forest',
    layers: [{id: 'ground', type: 'base', src: '/packaging/tests/.gray.jpg', text_boxes: [], params: {}, bindings: {}}]
      .concat(l), pool: []};
  await r.load(sc, '/packaging/tests/.gray.jpg', {seed: 7});
  const px = (audio) => {
    r.setAudio(audio); r.drawAt(6);
    const d = r.ctx.getImageData(0, 0, cv.width, cv.height).data;
    let sum = 0;
    for (let i = 0; i < d.length; i += 16) sum += d[i] * 0.3 + d[i + 1] * 0.6 + d[i + 2] * 0.1;
    return sum;
  };
  return {quiet: px({bass: 0.05, mid: 0.05, high: 0.05, onset: 0}),
          loud: px({bass: 0.9, mid: 0.9, high: 0.9, onset: 0.9})};
}, LEAF);
check('Canvas2D 随音频变化（打光+丰度）',
  Math.abs(d2multi.loud - d2multi.quiet) / Math.max(1, d2multi.quiet) > 0.02,
  `q=${Math.round(d2multi.quiet)} l=${Math.round(d2multi.loud)}`);

// ---- 元素库：规模 / 独立物理轨迹 / 场景多元选型 ----
const libN = await p.evaluate(() => (window.Scene2D.elements || []).length);
check('程序化元素库规模 >= 18', libN >= 18, 'n=' + libN);

const traj = await p.evaluate(() => {
  const M = window.Scene2D.motionTable, out = {};
  const region = [0.0, 0.0, 1.0, 1.0];
  for (const el of Object.keys(M)) {
    const f = M[el];
    let best = {dy: 0, dx: 0};
    for (const ph of [0.7, 1.7, 2.9, 4.3]) {
      const p1 = f(0.15, ph, 0.7, region, 0.06);
      const p2 = f(0.85, ph, 0.7, region, 0.06);
      const c = {dy: p2.y - p1.y, dx: p2.x - p1.x};
      if (Math.abs(c.dx) > Math.abs(best.dx)) best = c;
      if (Math.abs(c.dy) > Math.abs(best.dy)) best = {dy: c.dy, dx: best.dx};
    }
    const p1 = f(0.15, 1.7, 0.7, region, 0.06);
    const p2 = f(0.85, 1.7, 0.7, region, 0.06);
    out[el] = {dy: p2.y - p1.y, dx: best.dx};
  }
  return out;
});
const sigs = new Set(Object.values(traj).map(v =>
  Math.round(v.dx * 1000) + ':' + Math.round(v.dy * 1000)));
check('每个元素的轨迹参数互不相同（独立物理）', sigs.size === Object.keys(traj).length,
  `${sigs.size}/${Object.keys(traj).length}`);
check('下落类元素向下（leaf/petal/feather/snow/rain）',
  ['leaf', 'petal', 'feather', 'snow', 'rain'].every(e => traj[e].dy > 0.2),
  ['leaf', 'petal', 'feather', 'snow', 'rain'].map(e => e + ':' + traj[e].dy.toFixed(2)).join(' '));
check('上升类元素向上（ember/spark/bubble/dandelion/smoke）',
  ['ember', 'spark', 'bubble', 'dandelion', 'smoke'].every(e => traj[e].dy < -0.05),
  ['ember', 'spark', 'bubble', 'dandelion', 'smoke'].map(e => e + ':' + traj[e].dy.toFixed(2)).join(' '));
check('横向类元素以横移为主（bird/butterfly/mist/filament/foam）',
  ['bird', 'butterfly', 'mist', 'filament', 'foam'].every(e => Math.abs(traj[e].dx) >= Math.abs(traj[e].dy)),
  ['bird', 'butterfly', 'mist', 'filament', 'foam'].map(e => e + ':' + traj[e].dx.toFixed(2)).join(' '));
check('星点几乎静止（star 位移 < 尘埃）',
  Math.hypot(traj.star.dx, traj.star.dy) < Math.hypot(traj.dust.dx, traj.dust.dy),
  `star=${Math.hypot(traj.star.dx, traj.star.dy).toFixed(3)} dust=${Math.hypot(traj.dust.dx, traj.dust.dy).toFixed(3)}`);

const renderTrack = await p.evaluate(async () => {
  const mkScene = (el) => ({v: '1.1', canvas: [720, 720], tag: 'x',
    layers: [{id: 'ground', type: 'base', src: '/packaging/tests/.gray.jpg',
              text_boxes: [], params: {}, bindings: {}},
             {id: 'p', type: 'particle', element: el, count: 1, motion: 'fall',
              region: [0.30, 0.15, 0.70, 0.85], params: {life: 9, size: 0.05,
              size_depth: 0.0, sway: 0.05, alpha: 0.9, alpha_far: 0.9}, bindings: {}}],
    pool: []});
  const out = {};
  for (const el of ['leaf', 'ember']) {
    document.querySelectorAll('canvas').forEach(c => c.remove());
    const cv = document.createElement('canvas'); document.body.appendChild(cv);
    const r = new Scene2D(cv);
    await r.load(mkScene(el), '/packaging/tests/.gray.jpg', {seed: 11});
    r.setAudio({bass: 0.5, mid: 0.5, high: 0.5, onset: 0.3});
    const parts = r.layers.slice();
    const at = (t) => {
      r.layers = []; r.drawAt(t);
      const base = r.ctx.getImageData(0, 0, 720, 720).data;
      r.layers = parts; r.drawAt(t);
      const d = r.ctx.getImageData(0, 0, 720, 720).data;
      let n = 0, sy = 0;
      for (let i = 0; i < d.length; i += 4) {
        const dv = Math.abs(d[i] - base[i]) + Math.abs(d[i+1] - base[i+1]) + Math.abs(d[i+2] - base[i+2]);
        if (dv > 20) { const q = i / 4; sy += (q / 720) | 0; n++; }
      }
      return {n, cy: n ? sy / n : 0};
    };
    const life = r.layers[0].params.life;
    const off = Math.sin(0.5 * 127.1 + 7.31 * 311.7) * 43758.5453;
    const o = (off - Math.floor(off)) * life;
    const a = at(life * 0.15 - o + life), b = at(life * 0.40 - o + life);
    out[el] = {dy: b.cy - a.cy, n: Math.max(a.n, b.n)};
  }
  return out;
});
check('Canvas2D 落叶实际向下渲染', renderTrack.leaf.n > 100 && renderTrack.leaf.dy > 20,
  `dy=${renderTrack.leaf.dy.toFixed(1)} n=${renderTrack.leaf.n}`);
check('Canvas2D 余烬实际向上渲染', renderTrack.ember.n > 60 && renderTrack.ember.dy < -20,
  `dy=${renderTrack.ember.dy.toFixed(1)} n=${renderTrack.ember.n}`);

// 0.7.26：元素不能跟着拍点闪。做法是把"活跃度"从瞬时频段换成 τ≈1.2s 的慢包络、
// 数量写死。这里直接量：同一时刻把 onset 从 0.95 砸到 0.02，元素层像素不该变。
const beatProof = await p.evaluate(async () => {
  const sc = {v: '1.1', canvas: [720, 720], tag: 'x',
    layers: [{id: 'ground', type: 'base', src: '/packaging/tests/.gray.jpg',
              text_boxes: [], params: {}, bindings: {}},
             {id: 'p', type: 'particle', element: 'leaf', count: 10, motion: 'fall',
              region: [0.15, 0.10, 0.85, 0.90], params: {life: 9, size: 0.045,
              size_depth: 0.02, sway: 0.05, alpha: 0.9, alpha_far: 0.6}, bindings: {}}],
    pool: []};
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  await r.load(sc, '/packaging/tests/.gray.jpg', {seed: 3});
  const parts = r.layers.slice();
  // 只取"元素这一层的贡献"：整帧 − 去掉元素层的整帧。底层微光/打光随 onset 变化的部分被抵消。
  const elemOnly = (onset, t) => {
    r.setAudio({bass: 0.5, mid: 0.5, high: 0.5, onset: onset});
    r.drawAt(t);
    const full = r.ctx.getImageData(0, 0, 720, 720).data;
    r.layers = []; r.drawAt(t);
    const base = r.ctx.getImageData(0, 0, 720, 720).data;
    r.layers = parts;
    const out = new Float32Array(720 * 720 * 3);
    for (let i = 0, j = 0; i < full.length; i += 4, j += 3) {
      out[j] = full[i] - base[i];
      out[j+1] = full[i+1] - base[i+1];
      out[j+2] = full[i+2] - base[i+2];
    }
    return out;
  };
  const a = elemOnly(0.95, 4.0);
  const b = elemOnly(0.02, 4.0);
  let sd = 0, n = 0;
  for (let i = 0; i < a.length; i++) {
    const dv = Math.abs(a[i] - b[i]);
    if (dv > 4) { sd += dv; n++; }
  }
  return {changedPx: n, mean: sd / a.length};
});
check('元素亮度不吃拍点（onset 0.95→0.02 元素层几乎不变）',
  beatProof.changedPx < 200, 'changed=' + beatProof.changedPx + ' 通道');

const tagsets = await p.evaluate(() => {
  const R = window.SceneRenderer, fnv = R.fnv;
  const mk = (tag, names, pool) => ({tag, layers: [{id: 'ground', type: 'base', element: 'x',
     params: {}, bindings: {}}].concat(names.map((e, i) => ({id: 'l' + i, type: 'particle',
     element: e, count: 10, motion: 'fall', region: [0,0,1,1], params: {}, bindings: {}}))), pool});
  const out = {};
  for (const [tag, core, pool] of [
      ['forest', ['leaf', 'firefly', 'pollen'], ['petal', 'feather', 'dandelion', 'butterfly']],
      ['water', ['bubble', 'foam', 'mist'], ['ripple', 'spark', 'moth', 'bird']],
      ['night', ['star', 'moth', 'mist'], ['firefly', 'dust', 'ember', 'snow']]]) {
    const s = new Set();
    for (let k = 1; k <= 3; k++) {
      R.buildLayers(mk(tag, core, pool.map(e => ({element: e}))), fnv(tag + k))
        .forEach(l => l.element && s.add(l.element));
    }
    out[tag] = [...s].sort().join(',');
  }
  return out;
});
check('不同场景 tag 选出的元素集合互不相同',
  new Set([tagsets.forest, tagsets.water, tagsets.night]).size === 3,
  JSON.stringify(tagsets));

/* ---------- 光场：绑定接通 + 立体感 + 静音也在动 ---------- */
const light = await p.evaluate(async () => {
  // 造一张有明暗结构的图（平底图无法检验立体光照）
  const src = document.createElement('canvas');
  src.width = src.height = 480;
  const sg = src.getContext('2d');
  const lg = sg.createLinearGradient(0, 0, 480, 480);
  lg.addColorStop(0, '#2b3a2a'); lg.addColorStop(1, '#a89a6a');
  sg.fillStyle = lg; sg.fillRect(0, 0, 480, 480);
  for (let i = 0; i < 26; i++) {
    const x = (i * 97) % 480, y = (i * 181) % 480, r = 18 + (i % 5) * 16;
    const rg = sg.createRadialGradient(x, y, 0, x, y, r);
    rg.addColorStop(0, i % 2 ? 'rgba(255,246,214,0.85)' : 'rgba(24,30,22,0.8)');
    rg.addColorStop(1, 'rgba(128,128,128,0)');
    sg.fillStyle = rg; sg.fillRect(0, 0, 480, 480);
  }
  const url = src.toDataURL('image/jpeg', 0.9);

  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  const sc = {v: '1.2', canvas: [480, 480], tag: 'x',
    layers: [{id: 'ground', type: 'base', src: url, text_boxes: [],
      params: {spot_k: 3.0, relight: 0.34, spec_amt: 0.07, shadow_bass: 0.16,
               glint_high: 0.05, glint_onset: 0.08, subject_breath: 0.14},
      bindings: {
        light_x: '0.5+0.31*sin(t*0.35)+0.05*sin(t*1.9)',
        light_y: '0.46+0.22*sin(t*0.27+1.2)+0.04*sin(t*1.4+0.7)',
        relight: '0.30+0.26*a.mid+0.10*a.bass',
        spec_amt: '0.05+0.10*a.onset+0.04*a.high',
        shadow_bass: '0.12+0.26*a.bass',
        glint_onset: '0.04+0.14*a.onset',
        glint_high: '0.03+0.06*a.high',
        subject_breath: '0.12+0.16*a.mid+0.06*a.bass'
      }, bindings_ok: true}], pool: []};
  await r.load(sc, url, {seed: 1});
  r.setAudio({bass: 0, mid: 0, high: 0, onset: 0});   // 静音：只靠绑定里的 t 也要动
  const shot = (t) => {
    r.drawAt(t);
    const d = r.ctx.getImageData(0, 0, 480, 480).data;
    let sx = 0, sy = 0, sw2 = 0, sum = 0;
    for (let i = 0; i < d.length; i += 4) {
      const v = d[i] * 0.3 + d[i + 1] * 0.6 + d[i + 2] * 0.1;
      sum += v;
      sx += (i / 4) % 480; sy += ((i / 4) / 480) | 0; sw2++;
    }
    return {mean: sum / sw2, cx: sx / sw2, cy: sy / sw2, data: new Uint8ClampedArray(d)};
  };
  const a = shot(0.6), b = shot(9.0), c = shot(17.5);
  const diff = (x, y) => {
    let n = 0, sx = 0, sy = 0;
    for (let i = 0; i < x.data.length; i += 4) {
      const d2 = Math.abs(x.data[i] - y.data[i]) + Math.abs(x.data[i+1] - y.data[i+1]) + Math.abs(x.data[i+2] - y.data[i+2]);
      if (d2 > 24) { const q = i / 4; sx += q % 480; sy += (q / 480) | 0; n++; }
    }
    return {n, cx: n ? sx / n : 0, cy: n ? sy / n : 0};
  };
  return {shades: (r.shades || []).length, meanA: a.mean, meanB: b.mean,
          d1: diff(a, b), d2: diff(b, c),
          lx: r.light.x, ly: r.light.y,
          bindCompiled: !!(r.bind && r.bind.light_x)};
});
check('光照绑定表达式已编译接通', light.bindCompiled);
check('伪法线光照烘焙生成 8 个方向', light.shades === 8, 'n=' + light.shades);
check('光源位置由绑定驱动（非固定值）',
  Math.abs(light.lx - 0.5) > 0.02 || Math.abs(light.ly - 0.46) > 0.02,
  `lx=${light.lx.toFixed(3)} ly=${light.ly.toFixed(3)}`);
check('静音下画面仍随光位变化', light.d1.n > 3000, 'px=' + light.d1.n);
check('光扫过的区域在移动（亮区质心位移 > 12px）',
  Math.hypot(light.d2.cx - light.d1.cx, light.d2.cy - light.d1.cy) > 12,
  `c1=(${light.d1.cx.toFixed(0)},${light.d1.cy.toFixed(0)}) c2=(${light.d2.cx.toFixed(0)},${light.d2.cy.toFixed(0)})`);
check('整体亮度随光位起伏（不是静止图层）',
  Math.abs(light.meanA - light.meanB) / Math.max(1, light.meanA) > 0.004,
  `a=${light.meanA.toFixed(2)} b=${light.meanB.toFixed(2)}`);


/* ---------- 元素库管理：关闭 / 自定义元素立即参与选型 ---------- */
const libMgmt = await p.evaluate(() => {
  const R = window.SceneRenderer, FX = window.FxLib;
  const mk = (tag) => ({v: '1.2', canvas: [720, 720], tag,
    layers: [{id: 'g', type: 'base', element: 'x', params: {}, bindings: {}},
      {id: 'a', type: 'particle', element: 'leaf', count: 10, motion: 'fall',
       region: [0, 0, 1, 1], params: {}, bindings: {}},
      {id: 'b', type: 'particle', element: 'firefly', count: 10, motion: 'wander',
       region: [0, 0, 1, 1], params: {}, bindings: {}}],
    pool: [{element: 'petal'}]});
  const before = R.buildLayers(mk('forest'), 12345).map(l => l.element);
  FX.setOn('leaf', false);
  const afterDisable = R.buildLayers(mk('forest'), 12345).map(l => l.element);
  FX.setOn('leaf', true);
  const restored = R.buildLayers(mk('forest'), 12345).map(l => l.element);

  const c = FX.addCustom({name: '金色花粉', shape: 'pollen', motion: 'rise',
    color: '#ffcc33', scenes: ['forest'], size: 0.03, count: 14});
  let hit = 0, sample = null, tinted = null;
  for (let k = 1; k <= 12; k++) {
    const ls = R.buildLayers(mk('forest'), k * 7919).filter(l => l.type === 'particle');
    const mine = ls.filter(l => l.custom === '金色花粉');
    if (mine.length) { hit++; if (!sample) sample = mine[0]; }
  }
  const otherScene = R.buildLayers(mk('water'), 12345).filter(l => l.custom === '金色花粉').length;
  const removed = (FX.removeCustom(c.id), R.buildLayers(mk('forest'), 12345).filter(l => l.custom).length);
  FX.addCustom({name: '临时', shape: 'star', scenes: ['any']});
  FX.custom.forEach(x => FX.removeCustom(x.id));
  FX.disabled.slice().forEach(id => FX.setOn(id, true));
  return {before, afterDisable, restored, hit, sample: sample ? {element: sample.element, tint: sample.tint} : null,
          otherScene, removed, on: FX.isOn('leaf')};
});
check('可关闭不喜欢的元素', !libMgmt.afterDisable.includes('leaf') && libMgmt.afterDisable.includes('firefly'),
  libMgmt.afterDisable.join(','));
check('重新开启后元素回到场景', libMgmt.restored.includes('leaf'), libMgmt.restored.join(','));
check('自定义元素进入候选池并被抽中', libMgmt.hit > 0, 'hits=' + libMgmt.hit);
check('自定义元素带颜色（tint）', !!libMgmt.sample && libMgmt.sample.tint === '#ffcc33',
  JSON.stringify(libMgmt.sample));
check('自定义元素遵循场景限制', libMgmt.otherScene === 0, 'water=' + libMgmt.otherScene);
check('删除自定义元素后不再注入', libMgmt.removed === 0, String(libMgmt.removed));

/* 自定义元素实际渲染出画面 */
const customRender = await p.evaluate(async () => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  const sc = {v: '1.2', canvas: [720, 720], tag: 'forest',
    layers: [{id: 'ground', type: 'base', src: '/packaging/tests/.gray.jpg',
              text_boxes: [], params: {}, bindings: {relight: '0', spec_amt: '0', shadow_bass: '0',
                glint_high: '0', glint_onset: '0', subject_breath: '0', shimmer: '0',
                near_gain: '0', far_gain: '0', gust: '0', contrast: '0'}}],
    pool: []};
  await r.load(sc, '/packaging/tests/.gray.jpg', {seed: 3});
  const mk = (tint) => ({id: 'cu', type: 'particle', element: 'pollen', custom: '金色花粉', tint,
    motion: 'rise', count: 1, region: [0.3, 0.3, 0.7, 0.8],
    params: {size: 0.075, size_depth: 0, life: 9, sway: 0.04, alpha: 1, alpha_far: 1}, bindings: {}});
  r.setAudio({bass: 0.6, mid: 0.6, high: 0.6, onset: 0.4});
  const score = (tint) => {
    r.layers = [mk(tint)];
    let best = {n: 0, peak: 0};
    for (const t of [1, 2, 3, 4, 5, 6, 7, 8]) {
      r.drawAt(t);
      const d = r.ctx.getImageData(0, 0, 720, 720).data;
      let n = 0, peak = 0;
      for (let i = 0; i < d.length; i += 4) {
        const rb = d[i] - d[i + 2];
        if (rb > 30 && d[i] > 60) n++;
        if (rb > peak) peak = rb;
      }
      if (n > best.n) best = {n, peak};
    }
    return best;
  };
  return {warm: score('#ffcc33'), plain: score(null)};
});
check('自定义元素按 tint 渲染出暖色（明显多于未染色）',
  customRender.warm.n > 25 && customRender.warm.peak > 40 && customRender.warm.n > customRender.plain.n * 2.5 + 5,
  `tint=${customRender.warm.n}/peak${customRender.warm.peak} plain=${customRender.plain.n}/peak${customRender.plain.peak}`);


/* 微光层（shimmer）：从封面自身高光长出点/线羽化层，不依赖光场与元素也能自己动 */
const shim = await p.evaluate(async () => {
  // 合成一张"深底 + 若干亮散景点 + 一条亮边"的封面，避免依赖外部图片
  const make = () => {
    const c = document.createElement('canvas'); c.width = c.height = 512;
    const g = c.getContext('2d');
    g.fillStyle = '#0b1018'; g.fillRect(0, 0, 512, 512);
    const cols = ['#ffcf6a', '#ff8fb0', '#6fe3ff', '#fff2c8'];
    for (let i = 0; i < 26; i++) {
      const x = 30 + (i * 97) % 452, y = 40 + (i * 143) % 432, r = 10 + (i % 5) * 6;
      const rg = g.createRadialGradient(x, y, 0, x, y, r);
      rg.addColorStop(0, cols[i % 4]); rg.addColorStop(1, 'rgba(0,0,0,0)');
      g.fillStyle = rg; g.beginPath(); g.arc(x, y, r, 0, 6.284); g.fill();
    }
    // 真正的孤立微小星点：供 shimmer-6 点状分类回归，不把大散景当闪烁星点。
    g.fillStyle = '#fff8e8';
    for (let i = 0; i < 28; i++) {
      const x = 22 + (i % 7) * 75, y = 18 + Math.floor(i / 7) * 110;
      g.beginPath(); g.arc(x, y, 2.8, 0, 6.284); g.fill();
    }
    g.strokeStyle = '#ffd9a0'; g.lineWidth = 3;
    g.beginPath(); g.arc(256, 256, 150, 0.4, 3.6); g.stroke();
    return c.toDataURL('image/jpeg', 0.92);
  };
  const url = make();
  const sc = {v: '1.3', canvas: [720, 720], tag: 'bloom',
    layers: [{id: 'ground', type: 'base', src: url, text_boxes: [],
              params: {shimmer: 0.62},
              bindings: {light_x: '0.5', light_y: '0.5', relight: '0', spec_amt: '0',
                         shadow_bass: '0', glint_high: '0', glint_onset: '0',
                         subject_breath: '0', shimmer: '0.62',
                         near_gain: '0', far_gain: '0', gust: '0', contrast: '0'}}],
    pool: []};
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  await r.load(sc, url, {seed: 5, shimmer: true});
  const info = Scene2D.shimmerOf(r);
  r.setAudio({bass: 0.3, mid: 0.3, high: 0.3, onset: 0.1});
  const grab = (t) => { r.drawAt(t); return r.ctx.getImageData(0, 0, 720, 720).data; };
  const diff = (a, b) => {
    let s = 0, n = 0;
    for (let i = 0; i < a.length; i += 4) { s += Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2]); n += 3; }
    return s / n;
  };
  // 0.8.1 起自发光闪烁频率降到 1/4（周期 ×4），同样 5.5s 窗口内的画面差变小，
  // 这里把观察窗拉到 11s（等于旧口径下的 ~2.7s），守的仍是"还在动、且够明显"。
  const SPAN = 11.0;
  const d0 = grab(0);
  const d1 = grab(SPAN);
  const moving = diff(d0, d1);
  // 把节奏分析结果抬满（等价于一段有鼓点的响段）：同一套渲染，动静应该更大
  r._dyn = 0.85;
  r._auto = {flux: 0.95, beat: 0.95, E: 0.8, slow: 0.9, loud: 0.95, song: 0.82,
             rise: 0.5, minRecent: 0.2, surge: 1, surgeN: 1};
  r._auto.drive = r._autoDrive();
  const l0 = grab(0);
  const l1 = grab(SPAN);
  const loud = diff(l0, l1);
  r.setShimmer(false);
  const s0 = grab(0), s1 = grab(SPAN);
  const frozen = diff(s0, s1);
  r.setShimmer(true);
  const back = diff(grab(0), grab(SPAN));
  return {info, moving, loud, frozen, back};
});
check('微光层：三层羽化 + 抽出点状高光', shim.info && shim.info.layers === 3 && shim.info.glints >= 8,
  JSON.stringify(shim.info));
// 0.7.23 起光晕的明暗呼吸压到 ±7%（大面积柔光一抖就"发白在闪"），
// 整帧差值必然比 0.7.22 低——这里守的是"还在动"，不是"动得猛"。
// 0.8.1 又把闪烁频率降到 1/4（周期 ×4），11s 观察窗内的差值约 0.38，阈值同比例收到 0.25。
// shimmer-14 光点固定在原图光源像素上（去掉 dr 漂移 / shock 外推），帧差只剩脉冲明灭，
// 11s 窗口的差值约 0.23，阈值同步收到 0.15（守"还在动"，不再靠漂移撑帧差）。
check('微光层：只有光场关掉、没有元素时画面自己也在变', shim.moving > 0.15, 'diff=' + shim.moving.toFixed(2));
check('微光层：响段比安静段更动（光点随拍点跳）', shim.loud > shim.moving * 1.25,
  'loud=' + shim.loud.toFixed(2) + ' moving=' + shim.moving.toFixed(2));
check('微光层：节奏被抬起时动静明显更大（由音频支配，不由滑杆）',
  shim.loud > shim.moving * 1.25, `quiet=${shim.moving.toFixed(2)} loud=${shim.loud.toFixed(2)}`);
check('微光层：关掉后两帧完全一致（光场为 0 时确实静止）', shim.frozen < 0.05,
  `off=${shim.frozen.toFixed(3)} on=${shim.moving.toFixed(2)}`);
check('微光层：再打开能恢复运动', shim.back > 0.30, 'diff=' + shim.back.toFixed(2));

/* 自发光跟随节奏（0.7.10）：拍点/变化率抬亮度与闪烁；关掉 shimAuto 回到手调值 */
const auto = await p.evaluate(async () => {
  const make = () => {
    const c = document.createElement('canvas'); c.width = c.height = 512;
    const g = c.getContext('2d');
    g.fillStyle = '#0b1018'; g.fillRect(0, 0, 512, 512);
    for (let i = 0; i < 24; i++) {
      const x = 30 + (i * 97) % 452, y = 40 + (i * 143) % 432, r = 10 + (i % 5) * 6;
      const rg = g.createRadialGradient(x, y, 0, x, y, r);
      rg.addColorStop(0, ['#ffcf6a', '#ff8fb0', '#6fe3ff'][i % 3]);
      rg.addColorStop(1, 'rgba(0,0,0,0)');
      g.fillStyle = rg; g.beginPath(); g.arc(x, y, r, 0, 6.284); g.fill();
    }
    // shimmer-14 点光源成色闸门只认真孤立亮点：纯柔焦散景的边缘碎点会被淘汰，
    // 这里补一组真星点（和上面微光用例同一张底），保证"响段更亮"检验的是光点通道。
    g.fillStyle = '#fff8e8';
    for (let i = 0; i < 28; i++) {
      const x = 22 + (i % 7) * 75, y = 18 + Math.floor(i / 7) * 110;
      g.beginPath(); g.arc(x, y, 2.8, 0, 6.284); g.fill();
    }
    return c.toDataURL('image/jpeg', 0.92);
  };
  const url = make();
  const sc = {v: '1.3', canvas: [720, 720], tag: 'bloom',
    layers: [{id: 'g', type: 'base', src: url, text_boxes: [], params: {shimmer: 0.62},
      bindings: {shimmer: '0.62', relight: '0', near_gain: '0', far_gain: '0', gust: '0', contrast: '0'}}],
    pool: []};
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  await r.load(sc, url, {seed: 5, shimmer: true});
  const mean = () => { const d = r.ctx.getImageData(0, 0, 720, 720).data; let s = 0; for (let i = 0; i < d.length; i += 4) s += d[i]; return s / (d.length / 4); };
  r.setAudio({bass: 0.2, mid: 0.2, high: 0.2, onset: 0.05});
  r.drawAt(4.0);
  const quiet = mean();
  // 直接给定节奏分析结果（等价于 128BPM、有明显起伏、刚踩到拍点），避免测试依赖真实时钟
  // v2 的驱动量是归一化能量 E + 拍点；这里直接注入，等价于 128BPM、副歌段、刚踩到拍点
  r._auto = {flux: 0.9, beat: 1, E: 0.85, slow: 0.92, loud: 0.96, song: 0.85,
             rise: 0.55, minRecent: 0.15, surge: 1, surgeN: 1};
  r.drawAt(4.0);
  const loud = mean();
  r.setFx({shimAuto: false});
  r.drawAt(4.0);
  const manual = mean();
  r.setFx({shimAuto: true});
  const AU = r.autoOf();
  const drive = r._autoDrive();
  r.setFx({shimAuto: false});
  const driveOff = r._autoDrive();
  return {quiet, loud, manual, auto: AU, drive, driveOff};
});
check('节奏分析可用：autoOf 返回段落/拍点/高潮（bpm 等死字段已剔除）',
  !!auto.auto && typeof auto.auto.flux === 'number' && typeof auto.auto.loud === 'number' &&
  typeof auto.auto.surge === 'number' && auto.auto.bpm === undefined, JSON.stringify(auto.auto));
check('自发光完全由音频驱动：响段抬起强度与闪烁，但强度硬顶在 1.02 内（不刺眼）',
  auto.drive.amt > 0.66 && auto.drive.amt <= 1.02 && auto.drive.twinkle > 0.80 &&
  auto.drive.speed >= 1.0, JSON.stringify(auto.drive));
check('自发光跟随节奏：响的时候整体更亮（微光层通透度上升）',
  auto.loud / auto.quiet > 1.005, `quiet=${auto.quiet.toFixed(2)} loud=${auto.loud.toFixed(2)}`);
check('关掉"跟随节奏"：回到手调值（画面比音频驱动时暗）',
  auto.driveOff.amt > 0.2 && auto.manual < auto.loud,
  `manual=${auto.manual.toFixed(2)} loud=${auto.loud.toFixed(2)}`);

/* 分层打光（0.7.7）：清晰度=对焦切近/中/远，各自一盏灯；阵风只虚化背景 */
const bands = await p.evaluate(async () => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  const TEX = '/packaging/tests/.tex.jpg';
  const mkScene = (bind) => ({v: '1.4', canvas: [720, 720], tag: 'forest',
    layers: [{id: 'g', type: 'base', src: TEX, text_boxes: [],
              params: {}, bindings: Object.assign({shimmer: '0', relight: '0', spec_amt: '0',
                shadow_bass: '0', glint_high: '0', glint_onset: '0', subject_breath: '0',
                contrast: '0', near_gain: '0', far_gain: '0', gust: '0'}, bind)}], pool: []});
  await r.load(mkScene({}), TEX, {seed: 9});
  r.setAudio({bass: 0.5, mid: 0.5, high: 0.5, onset: 0.2});
  const grab = async (bind, t) => {
    await r.load(mkScene(bind), TEX, {seed: 9});
    r.setAudio({bass: 0.5, mid: 0.5, high: 0.5, onset: 0.2});
    r.drawAt(t);
    return r.ctx.getImageData(0, 0, 720, 720).data;
  };
  const info = Scene2D.bandsOf(r);
  const diff = (a, b) => { let s = 0, n = 0; for (let i = 0; i < a.length; i += 4) { s += Math.abs(a[i] - b[i]); n++; } return s / n; };
  const hf = (d) => { // 简单高频能量：相邻像素差
    let s = 0, n = 0, W = 720;
    for (let y = 1; y < 719; y += 2) for (let x = 1; x < 719; x += 2) {
      const i = (y * W + x) * 4;
      s += Math.abs(d[i] - d[i + 4]) + Math.abs(d[i] - d[i + W * 4]); n++;
    }
    return s / n;
  };
  const off = await grab({}, 3);
  const near = await grab({near_gain: '0.62'}, 3);
  const far = await grab({far_gain: '0.62'}, 3);
  const gusty = await grab({gust: '1'}, 3);
  return {cov: info ? info.cov : null, colors: info ? info.colors : null,
          nearVsOff: diff(near, off), farVsOff: diff(far, off), nearVsFar: diff(near, far),
          hfOff: hf(off), hfNear: hf(near), hfGust: hf(gusty)};
});
check('分层掩膜：近/中/远三层都有面积', !!bands.cov && bands.cov.length === 3 &&
  bands.cov.every(v => v > 0.01 && v < 0.95), JSON.stringify(bands.cov));
check('分层掩膜：三层各带自己的平均色', !!bands.colors && bands.colors.length === 3 &&
  bands.colors.some((c, i) => i > 0 && c.join(',') !== bands.colors[0].join(',')),
  JSON.stringify(bands.colors));
check('分层打光：近景灯与远景灯效果不同（不是同一盏全屏泛光）',
  bands.nearVsOff > 0.5 && bands.farVsOff > 0.5 && bands.nearVsFar > 0.8,
  `near=${bands.nearVsOff.toFixed(2)} far=${bands.farVsOff.toFixed(2)} gap=${bands.nearVsFar.toFixed(2)}`);
check('阵风事件：gust 拉满时画面变虚（高频能量下降）',
  bands.hfGust < bands.hfOff * 0.97, `hf off=${bands.hfOff.toFixed(2)} gust=${bands.hfGust.toFixed(2)}`);

/* 元素不被打光糊掉：光全开时元素边缘仍清晰 */
const crisp = await p.evaluate(async () => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  const mk = (bind) => ({v: '1.4', canvas: [720, 720], tag: 'forest',
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.gray.jpg', text_boxes: [], params: {},
              bindings: Object.assign({shimmer: '0'}, bind)}].concat([
      {id: 'p1', type: 'particle', element: 'leaf', count: 14, motion: 'fall',
       region: [0, 0, 1, 1], params: {size: 0.032, size_depth: 0.02, life: 9, sway: 0.05, alpha: 0.9, alpha_far: 0.3},
       bindings: {}}]), pool: []});
  const edge = async (bind) => {
    await r.load(mk(bind), '/packaging/tests/.gray.jpg', {seed: 21});
    r.setAudio({bass: 0.5, mid: 0.5, high: 0.5, onset: 0.2});
    let best = 0;
    for (const t of [2, 3, 4, 5]) {
      r.drawAt(t);
      const d = r.ctx.getImageData(0, 0, 720, 720).data;
      let s = 0, n = 0;
      for (let y = 1; y < 719; y += 2) for (let x = 1; x < 719; x += 2) {
        const i = (y * 720 + x) * 4;
        s += Math.abs(d[i] - d[i + 4]); n++;
      }
      best = Math.max(best, s / n);
    }
    return best;
  };
  const dark = await edge({relight: '0', near_gain: '0', far_gain: '0', gust: '0', contrast: '0'});
  const lit = await edge({relight: '0.9', near_gain: '0.6', far_gain: '0.45', gust: '0.2', contrast: '0.3'});
  return {dark, lit};
});
check('打光不会把元素糊掉（开启后边缘锐度基本不降）',
  crisp.lit > crisp.dark * 0.85, `dark=${crisp.dark.toFixed(2)} lit=${crisp.lit.toFixed(2)}`);

/* 只留落叶也要出现（小集合兜底） */
const leafOnly = await p.evaluate(() => {
  FxLib.builtinIds().forEach(id => FxLib.setOn(id, id === 'leaf'));
  const sc = {v: '1.4', canvas: [720, 720], tag: 'bloom',
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.gray.jpg', text_boxes: [], params: {}, bindings: {}}],
    pool: [{type: 'particle', element: 'petal', count: 14, motion: 'fall'},
           {type: 'particle', element: 'spark', count: 12, motion: 'rise'},
           {type: 'particle', element: 'pollen', count: 14, motion: 'rise'}]};
  const seen = [];
  for (let k = 1; k <= 6; k++) {
    const ls = SceneRenderer.buildLayers(sc, k * 31).filter(l => l.type === 'particle');
    seen.push(ls.map(l => l.element).join(','));
  }
  FxLib.builtinIds().forEach(id => FxLib.setOn(id, true));
  return seen;
});
check('只启用落叶时，落叶在 bloom 场景也会被补进来',
  leafOnly.every(s => s.split(',').includes('leaf')), leafOnly.join(' | '));

/* 参数覆盖：VFX 管理里改的数值要真的落到层上 */
const over = await p.evaluate(() => {
  FxLib.setParam('leaf', 'size', 0.05);
  FxLib.setParam('leaf', 'count', 9);
  const sc = {v: '1.4', canvas: [720, 720], tag: 'forest',
    layers: [{id: 'g', type: 'base', src: '/x.jpg', text_boxes: [], params: {}, bindings: {}}],
    pool: [{type: 'particle', element: 'leaf', count: 16, motion: 'fall', params: {size: 0.03}},
           {type: 'particle', element: 'leaf', count: 12, motion: 'fall', params: {size: 0.03}}]};
  const ls = SceneRenderer.buildLayers(sc, 5).filter(l => l.element === 'leaf');
  const got = {size: ls[0] && ls[0].params.size, count: ls[0] && ls[0].count};
  FxLib.resetParam('leaf');
  const after = SceneRenderer.buildLayers(sc, 5).filter(l => l.element === 'leaf')[0];
  return {got, restored: after && after.params.size, clamp: FxLib.setParam('leaf', 'size', 99)};
});
check('VFX 参数覆盖生效（尺寸/数量写进层）',
  over.got.size === 0.05 && over.got.count === 9, JSON.stringify(over.got));
check('VFX 参数复位回到默认', over.restored !== 0.05, String(over.restored));
check('VFX 参数有范围钳制', over.clamp && over.clamp.size === 0.075, JSON.stringify(over.clamp));


/* 新增元素（0.7.7）：每个都要真的画出东西，且轨迹各不相同 */
const newEls = await p.evaluate(async () => {
  const ids = ['ash', 'seed', 'sakura', 'spore', 'plankton', 'streak', 'bead', 'wisp'];
  const out = {};
  const sc = (el, motion) => ({v: '1.4', canvas: [720, 720], tag: 'bloom',
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [], params: {},
              bindings: {shimmer: '0', relight: '0', near_gain: '0', far_gain: '0', gust: '0', contrast: '0'}},
             {id: 'p', type: 'particle', element: el, count: 8, motion,
              region: [0.1, 0.1, 0.9, 0.9],
              params: {size: 0.05, size_depth: 0.02, life: 9, sway: 0.06, alpha: 1, alpha_far: 1},
              bindings: {}}], pool: []});
  for (const el of ids) {
    document.querySelectorAll('canvas').forEach(c => c.remove());
    const cv = document.createElement('canvas'); document.body.appendChild(cv);
    const r = new Scene2D(cv);
    await r.load(sc(el, (Scene2D.motionTable && Scene2D.motionTable[el]) ? (el === 'streak' ? 'fly' :
      (el === 'spore' || el === 'wisp' ? 'rise' : (el === 'plankton' ? 'drift' : 'fall'))) : 'fall'),
      '/packaging/tests/.tex.jpg', {seed: 11});
    r.setAudio({bass: 0.5, mid: 0.5, high: 0.5, onset: 0.2});
    r.drawAt(4);
    const d = r.ctx.getImageData(0, 0, 720, 720).data;
    let n = 0;
    for (let i = 0; i < d.length; i += 4) if (d[i] + d[i + 1] + d[i + 2] > 300) n++;
    out[el] = n;
  }
  return out;
});
check('新增 8 种元素都能画出来（不是只有名字）',
  Object.values(newEls).every(v => v > 200), JSON.stringify(newEls));
const lib29 = await p.evaluate(() => ({fx: Object.keys(FxLib.BUILTIN).length,
  s2d: (Scene2D.elements || []).length}));
check('元素库扩到 29 种（fxlib 与渲染器一致）',
  lib29.fx === 29 && lib29.s2d === 29, JSON.stringify(lib29));

/* 不同封面 → 元素组合不同（同一场景池里按 seed 抽，不是永远那两三个） */
const variety = await p.evaluate(() => {
  const sc = {v: '1.4', canvas: [720, 720], tag: 'bloom',
    layers: [{id: 'g', type: 'base'}],
    pool: [{type: 'particle', element: 'seed', count: 14, motion: 'fall'},
           {type: 'particle', element: 'sakura', count: 12, motion: 'fall'},
           {type: 'particle', element: 'spore', count: 18, motion: 'rise'},
           {type: 'particle', element: 'bead', count: 10, motion: 'fall'},
           {type: 'particle', element: 'plankton', count: 16, motion: 'drift'},
           {type: 'particle', element: 'streak', count: 8, motion: 'fly'},
           {type: 'particle', element: 'wisp', count: 10, motion: 'rise'},
           {type: 'particle', element: 'ash', count: 14, motion: 'fall'}]};
  const sets = [];
  for (let k = 1; k <= 40; k++) {
    sets.push(SceneRenderer.buildLayers(sc, k * 131 + 7).filter(l => l.type === 'particle')
      .map(l => l.element).sort().join(','));
  }
  return {uniq: new Set(sets).size, sample: sets.slice(0, 3)};
});
check('同一场景不同 seed 抽到不同元素组合（换封面会变）',
  variety.uniq >= 8, 'uniq=' + variety.uniq + ' ' + JSON.stringify(variety.sample));


/* 动态打光总闸：关掉必须回到"原封不动的封面"（这一段专门防白雾回归） */
const offSwitch = await p.evaluate(async () => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  const sc = {v: '1.4', canvas: [720, 720], tag: 'bloom',
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [], params: {},
              bindings: {shimmer: '0', relight: '0.6', near_gain: '0.7', far_gain: '0.5',
                         gust: '0.9', contrast: '0.4'}}], pool: []};
  await r.load(sc, '/packaging/tests/.tex.jpg', {seed: 3});
  r.setFx({light: true, relight: true, bands: true, gust: true, contrast: true});  // 0.7.10 默认只开自发光，这里显式开
  r.setAudio({bass: 0.9, mid: 0.9, high: 0.9, onset: 0.9});
  r.drawAt(5);
  const lit = r.ctx.getImageData(0, 0, 720, 720).data;
  r.setFx({light: false});
  r.drawAt(5);
  const off = r.ctx.getImageData(0, 0, 720, 720).data;
  // 参考：直接把封面画上去
  const ref = document.createElement('canvas'); ref.width = 720; ref.height = 720;
  const rg = ref.getContext('2d'); rg.drawImage(r.img, 0, 0, 720, 720);
  const base = rg.getImageData(0, 0, 720, 720).data;
  const mad = (a, b) => { let s = 0, n = 0; for (let i = 0; i < a.length; i += 4) { s += Math.abs(a[i] - b[i]); n++; } return s / n; };
  const mean = (a) => { let s = 0, n = 0; for (let i = 0; i < a.length; i += 4) { s += a[i]; n++; } return s / n; };
  return {offVsRef: mad(off, base), litVsRef: mad(lit, base),
          meanOff: mean(off), meanRef: mean(base)};
});
check('关掉动态打光后画面就是原图（没有残留白雾）',
  offSwitch.offVsRef < 1.2 && Math.abs(offSwitch.meanOff - offSwitch.meanRef) < 1.0,
  `off-vs-ref=${offSwitch.offVsRef.toFixed(2)} mean ${offSwitch.meanOff.toFixed(1)}/${offSwitch.meanRef.toFixed(1)}`);
check('打光开着时确实改变了画面（不是没接通）',
  offSwitch.litVsRef > 2.0, 'lit-vs-ref=' + offSwitch.litVsRef.toFixed(2));

/* 打光是"色系 overlay"，不是白光：暖色封面的受光区不应该被拉成灰白 */
const tintCheck = await p.evaluate(async () => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const r = new Scene2D(cv);
  const sc = {v: '1.4', canvas: [720, 720], tag: 'bloom',
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [], params: {},
              bindings: {shimmer: '0', relight: '0', near_gain: '1.2', far_gain: '0', gust: '0', contrast: '0'}}], pool: []};
  await r.load(sc, '/packaging/tests/.tex.jpg', {seed: 3});
  r.setFx({light: true, relight: true, bands: true, gust: false, contrast: true});
  r.setAudio({bass: 0, mid: 0, high: 0, onset: 0});
  r.drawAt(5);
  const lit = r.ctx.getImageData(0, 0, 720, 720).data;
  r.setFx({light: false});
  r.drawAt(5);
  const off = r.ctx.getImageData(0, 0, 720, 720).data;
  // 统计"变亮了多少"与"饱和度掉了多少"
  let dL = 0, dSat = 0, n = 0;
  for (let i = 0; i < lit.length; i += 4) {
    const l1 = (off[i] + off[i + 1] + off[i + 2]) / 3, l2 = (lit[i] + lit[i + 1] + lit[i + 2]) / 3;
    if (l2 - l1 < 3) continue;                 // 只看明显被点亮的像素
    const s1 = Math.max(off[i], off[i + 1], off[i + 2]) - Math.min(off[i], off[i + 1], off[i + 2]);
    const s2 = Math.max(lit[i], lit[i + 1], lit[i + 2]) - Math.min(lit[i], lit[i + 1], lit[i + 2]);
    dL += l2 - l1; dSat += (s2 - s1); n++;
  }
  return {n, dL: n ? dL / n : 0, dSat: n ? dSat / n : 0};
});
check('打光保留色系（点亮的同时不把画面洗成灰白）',
  tintCheck.n > 500 && tintCheck.dSat > -2, JSON.stringify(tintCheck));

/* OCR 文字保护（0.7.20）：标题/水印框内不许有任何闪烁。
 * 做法是给 OCR 框加一圈羽化保护带并乘进微光权重；这里量"开/关微光"在同一框内的帧差，
 * 有框必须显著低于无框（框外对照带不受影响）。
 * 0.7.28（shimmer-6）起用合成亮点的封面来测：.tex.jpg 在新闸门下几乎不出光点，
 * 框带/对照带里本来就没有闪烁，测不出保护带是否生效；合成图的亮点铺在两条带里，
 * 并取多个时刻的平均帧差，避免单个时刻恰好全落在闪烁低谷。 */
const textProt = await p.evaluate(async () => {
  const make = () => {
    const c = document.createElement('canvas'); c.width = c.height = 512;
    const g = c.getContext('2d');
    g.fillStyle = '#0b1018'; g.fillRect(0, 0, 512, 512);
    g.fillStyle = '#fff8e8';
    for (let i = 0; i < 56; i++) {
      const x = 22 + (i % 8) * 62 + (i % 3) * 7, y = 22 + Math.floor(i / 8) * 70 + (i % 2) * 5;
      g.beginPath(); g.arc(x, y, 3.0, 0, 6.284); g.fill();
    }
    return c.toDataURL('image/jpeg', 0.95);
  };
  const P = make();
  const boxes = [[0.20, 0.30, 0.80, 0.40]];
  function sc(bx, v) {
    return {v: v, canvas: [720, 720], tag: 'test', pool: [],
      layers: [{id: 'g', type: 'base', src: P, text_boxes: bx, params: {shimmer: 0.62},
        bindings: {light_x: '0', light_y: '0', relight: '0', spec_amt: '0', shadow_bass: '0',
                   glint_high: '0', glint_onset: '0', subject_breath: '0', shimmer: '0.62',
                   near_gain: '0', far_gain: '0', gust: '0', contrast: '0'}}]};
  }
  const cnt = (a, c, box) => {
    let s = 0, n = 0;
    for (let y = Math.round(box[1] * 720); y < Math.round(box[3] * 720); y++)
      for (let x = Math.round(box[0] * 720); x < Math.round(box[2] * 720); x++) {
        const i = (y * 720 + x) * 4;
        s += Math.abs(a[i] - c[i]) + Math.abs(a[i + 1] - c[i + 1]) + Math.abs(a[i + 2] - c[i + 2]); n += 3;
      }
    return s / Math.max(1, n);
  };
  const boxB = [0.21, 0.31, 0.79, 0.39], ctrl = [0.21, 0.55, 0.79, 0.63];
  const TIMES = [0.5, 1.2, 2.1, 3.0, 4.3, 5.6, 7.0, 8.8, 10.5, 12.7, 15.0, 18.4, 22.0, 26.0];
  async function run(bx, v) {
    document.querySelectorAll('canvas').forEach(c => c.remove());
    const cv = document.createElement('canvas'); document.body.appendChild(cv);
    const R = new Scene2D(cv);
    await R.load(sc(bx, v), P, {seed: 3});
    const g = cv.getContext('2d');
    R.setAudio({bass: 0.4, mid: 0.45, high: 0.5, onset: 0.2});
    let sb = 0, sc2 = 0;
    for (const t of TIMES) {
      R.setShimmer(true); R.drawAt(t);
      const a = g.getImageData(0, 0, 720, 720).data;
      R.setShimmer(false); R.drawAt(t);
      const c = g.getImageData(0, 0, 720, 720).data;
      sb += cnt(a, c, boxB); sc2 += cnt(a, c, ctrl);
    }
    R.setShimmer(true);
    const inf = Scene2D.shimmerOf(R);
    return {box: sb / TIMES.length, ctrl: sc2 / TIMES.length,
            pad: (inf && inf.textPad !== undefined) ? inf.textPad : undefined};
  }
  return {none: await run([], 'v1'), prot: await run(boxes, 'v2')};
});
check('OCR 文字框内不做闪烁（保护带生效）',
  textProt.prot.box < textProt.none.box * 0.35,
  `无框=${textProt.none.box.toFixed(2)} 有框=${textProt.prot.box.toFixed(2)}`);
check('文字保护区足够宽（保护带 pad ≥ 0.03）',
  textProt.prot.pad === undefined || textProt.prot.pad >= 0.03,
  'pad=' + String(textProt.prot.pad));
check('文字保护不误伤框外（对照带几乎不变）',
  textProt.prot.ctrl > textProt.none.ctrl * 0.6,
  `无框=${textProt.none.ctrl.toFixed(2)} 有框=${textProt.prot.ctrl.toFixed(2)}`);

/* shimmer-12：点状掩膜取反 + 长条/片状整片脉冲 + 片状整片填充/跟随主体高亮 + 中性灰闸门
 *             + 主体掩膜平坦度门（中性灰背板/天空/剪影不进 near/mid）。
 * 合成封面：一条横向霓虹长条 + 一条斜向细亮线 + 一块方形亮片 + 一块中性灰背板 + 7 颗孤立星点。
 * 断言：① 长条/斜线/亮片各自成区域（regions ≥ 3），星点才是光点；
 *       ② 长条/亮片 bbox 内没有任何 glint（不再沿线撒星点）；
 *       ③ 长条脉冲是整块同步的：沿长条 4 段亮相曲线高度相关（一片一起闪），且确实有起落；
 *       ④ 方形亮片 sprite 整块填充（内部不再只有一圈描边）。 */
const stripPulse = await p.evaluate(async () => {
  const make = () => {
    const c = document.createElement('canvas'); c.width = c.height = 512;
    const g = c.getContext('2d');
    g.fillStyle = '#0b1018'; g.fillRect(0, 0, 512, 512);
    g.fillStyle = '#ff6a4a'; g.fillRect(40, 120, 430, 8);          // 横向长条
    g.strokeStyle = '#6fe3ff'; g.lineWidth = 4;
    g.beginPath(); g.moveTo(318, 206); g.lineTo(414, 342); g.stroke();   // 斜向细亮线
    g.fillStyle = '#ffd9a0'; g.fillRect(386, 396, 46, 36);         // 方形亮片
    g.fillStyle = '#bdbdbd'; g.fillRect(300, 430, 70, 44);        // 中性灰背板（应被中性灰闸门丢弃）
    g.fillStyle = '#fff8e8';
    const dots = [[50, 54], [170, 46], [296, 62], [466, 50], [60, 452], [232, 470], [120, 300]];
    for (const [x, y] of dots) { g.beginPath(); g.arc(x, y, 3.2, 0, 6.284); g.fill(); }
    return c.toDataURL('image/png');
  };
  const P = make();
  const sc = {v: '1.3', canvas: [720, 720], tag: 'test', pool: [],
    layers: [{id: 'g', type: 'base', src: P, text_boxes: [], params: {shimmer: 0.62},
      bindings: {light_x: '0', light_y: '0', relight: '0', spec_amt: '0', shadow_bass: '0',
                 glint_high: '0', glint_onset: '0', subject_breath: '0', shimmer: '0.62',
                 near_gain: '0', far_gain: '0', gust: '0', contrast: '0'}}]};
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); document.body.appendChild(cv);
  const R = new Scene2D(cv);
  await R.load(sc, P, {seed: 5, shimmer: true});
  const info = Scene2D.shimmerOf(R);
  const glints = (R.shim && R.shim.glints) || [];
  const regions = (R.shim && R.shim.regions) || [];
  // 归一化 bbox（512 画布）：长条 / 斜线 / 亮片
  const bar = [40 / 512, 120 / 512, 470 / 512, 128 / 512];
  const diag = [312 / 512, 200 / 512, 420 / 512, 348 / 512];
  const patch = [380 / 512, 390 / 512, 438 / 512, 438 / 512];
  const gray = [300 / 512, 430 / 512, 370 / 512, 474 / 512];
  const inBox = (g, b) => g.x >= b[0] && g.x <= b[2] && g.y >= b[1] && g.y <= b[3];
  const regionOnGray = regions.filter(Rg => {
    return !(Rg.x + Rg.w < gray[0] || Rg.x > gray[2] || Rg.y + Rg.h < gray[1] || Rg.y > gray[3]);
  }).length;
  // 主体掩膜（subject）在中性灰背板框内的覆盖率：平坦背板不应进近/中景（shimmer-12）
  let subjectOnGray = -1;
  if (R.bands && R.bands.subject) {
    const sg = R.bands.subject.getContext('2d');
    const sd = sg.getImageData(0, 0, 256, 256).data;
    const gx0 = Math.round(gray[0] * 256), gx1 = Math.round(gray[2] * 256);
    const gy0 = Math.round(gray[1] * 256), gy1 = Math.round(gray[3] * 256);
    let nA = 0, n = 0;
    for (let y = gy0; y <= gy1; y++) for (let x = gx0; x <= gx1; x++) {
      n++; if (sd[(y * 256 + x) * 4 + 3] > 64) nA++;
    }
    subjectOnGray = nA / Math.max(1, n);
  }
  const glintOnBar = glints.filter(g => inBox(g, bar)).length;
  const glintOnDiag = glints.filter(g => inBox(g, diag)).length;
  const glintOnPatch = glints.filter(g => inBox(g, patch)).length;
  // 方形亮片整片填充：找覆盖 patch bbox 的 patch 区域，统计 sprite 内部不透明占比
  let patchFill = 0;
  for (const Rg of regions) {
    const rx0 = Rg.x, ry0 = Rg.y, rx1 = Rg.x + Rg.w, ry1 = Rg.y + Rg.h;
    if (Rg.kind !== 'patch') continue;
    if (rx1 < patch[0] || rx0 > patch[2] || ry1 < patch[1] || ry0 > patch[3]) continue;
    const g = Rg.c.getContext('2d');
    const d = g.getImageData(0, 0, Rg.c.width, Rg.c.height).data;
    let nA = 0, n = 0;
    for (let i = 3; i < d.length; i += 4) { n++; if (d[i] > 26) nA++; }
    patchFill = Math.max(patchFill, nA / n);
  }
  // 长条整片脉冲：按时间扫一遍，取长条 4 等分的"开-关"帧差曲线
  R.setAudio({bass: 0.3, mid: 0.3, high: 0.3, onset: 0.1});
  R.setShimmer(true);
  const g2 = cv.getContext('2d');
  const W = 720, blocks = [[], [], [], []], series = [];
  for (let t = 0; t <= 46; t += 0.5) {
    R.setShimmer(true); R.drawAt(t);
    const on = g2.getImageData(0, 0, W, W).data;
    R.setShimmer(false); R.drawAt(t);
    const off = g2.getImageData(0, 0, W, W).data;
    let tot = 0;
    for (let b = 0; b < 4; b++) {
      const x0 = Math.round((bar[0] + (bar[2] - bar[0]) * b / 4) * W), x1 = Math.round((bar[0] + (bar[2] - bar[0]) * (b + 1) / 4) * W);
      const y0 = Math.round((bar[1] - 0.012) * W), y1 = Math.round((bar[3] + 0.012) * W);
      let s = 0, n = 0;
      for (let y = y0; y <= y1; y++) for (let x = x0; x < x1; x++) {
        const i = (y * W + x) * 4;
        s += Math.abs(on[i] - off[i]) + Math.abs(on[i + 1] - off[i + 1]) + Math.abs(on[i + 2] - off[i + 2]); n += 3;
      }
      const v = s / Math.max(1, n);
      blocks[b].push(v); tot += v;
    }
    series.push(tot / 4);
  }
  R.setShimmer(true);
  const corr = (a, b) => {
    const n = a.length, ma = a.reduce((s, v) => s + v, 0) / n, mb = b.reduce((s, v) => s + v, 0) / n;
    let sa = 0, sb = 0, sab = 0;
    for (let i = 0; i < n; i++) { sa += (a[i] - ma) ** 2; sb += (b[i] - mb) ** 2; sab += (a[i] - ma) * (b[i] - mb); }
    return (sa > 1e-9 && sb > 1e-9) ? sab / Math.sqrt(sa * sb) : 0;
  };
  let minCorr = 1;
  for (let i = 0; i < 4; i++) for (let j = i + 1; j < 4; j++) minCorr = Math.min(minCorr, corr(blocks[i], blocks[j]));
  const peak = Math.max(...series), trough = Math.min(...series);
  return {info, glintN: glints.length, regionN: regions.length,
          regionKinds: regions.map(r => r.kind),
          glintOnBar, glintOnDiag, glintOnPatch, patchFill, regionOnGray, subjectOnGray, minCorr, peak, trough};
});
check('shimmer-12：长条 / 斜线 / 亮片各自成为区域（不再只认轴对齐）',
  stripPulse.info && stripPulse.info.version === 'shimmer-14' && stripPulse.regionN >= 3 &&
  stripPulse.regionKinds.indexOf('strip') >= 0 && stripPulse.regionKinds.indexOf('patch') >= 0,
  JSON.stringify({regions: stripPulse.regionN, kinds: stripPulse.regionKinds,
                  strips: stripPulse.info && stripPulse.info.lines, patches: stripPulse.info && stripPulse.info.patches}));
check('shimmer-12：长条 / 斜线 / 亮片上不再冒星点（点状掩膜取反）',
  stripPulse.glintN >= 5 && stripPulse.glintOnBar === 0 && stripPulse.glintOnDiag === 0 && stripPulse.glintOnPatch === 0,
  JSON.stringify({glints: stripPulse.glintN, onBar: stripPulse.glintOnBar, onDiag: stripPulse.glintOnDiag, onPatch: stripPulse.glintOnPatch}));
check('shimmer-12：长条整块同步明灭（一片一起闪）',
  stripPulse.minCorr > 0.85 && stripPulse.peak > stripPulse.trough * 2 && stripPulse.peak > 1.0,
  `minCorr=${stripPulse.minCorr.toFixed(3)} peak=${stripPulse.peak.toFixed(2)} trough=${stripPulse.trough.toFixed(2)}`);
check('shimmer-12：片状色块整块填充（内部不再只有一圈描边）',
  stripPulse.patchFill > 0.55, `patchFill=${stripPulse.patchFill.toFixed(3)}`);
check('shimmer-12：中性灰背板不形成区域（不出矩形白框）',
  stripPulse.regionOnGray === 0, `regionsOnGray=${stripPulse.regionOnGray}`);
check('shimmer-12：主体掩膜不覆盖中性灰背板（退潮补光不落背板）',
  stripPulse.subjectOnGray >= 0 && stripPulse.subjectOnGray < 0.30,
  `subjectOnGray=${stripPulse.subjectOnGray === -1 ? 'n/a' : stripPulse.subjectOnGray.toFixed(3)}`);


/* shimmer-14：无点光源封面不出光点 / 文字碎片区；闪烁全员参与、只限同时亮起数量
 *  ① 青绿云雾纹理底 + 密集碎亮点 + 橙红渐变银边字块（模拟 STRATUS 封面）：没有任何真灯光，
 *    旧口径（PROM≥0.18）会抽出上百个碎点，现在点光源成色闸门应全部淘汰（glints=0, regions=0）。
 *  ② 40 颗孤立星点 + 手调密度 0.25：每帧最多画 keep=10 个，但跑 120s 后 40 个点全部亮过
 *    （谁在亮按瞬时脉冲轮换，不是固定 stride 子集）。 */
const shim14 = await p.evaluate(async () => {
  let seed = 12345;
  const rnd = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; };
  const mkSc = (src) => ({v: '1.3', canvas: [720, 720], tag: 'test', pool: [],
    layers: [{id: 'g', type: 'base', src, text_boxes: [], params: {shimmer: 0.62},
      bindings: {light_x: '0', light_y: '0', relight: '0', spec_amt: '0', shadow_bass: '0',
                 glint_high: '0', glint_onset: '0', subject_breath: '0', shimmer: '0.62',
                 near_gain: '0', far_gain: '0', gust: '0', contrast: '0'}}]});
  // ① 无点光源的纹理封面
  const c = document.createElement('canvas'); c.width = c.height = 512;
  const g = c.getContext('2d');
  const bg = g.createLinearGradient(0, 0, 512, 512);
  bg.addColorStop(0, '#0b2e30'); bg.addColorStop(0.5, '#1a6f70'); bg.addColorStop(1, '#0d3f42');
  g.fillStyle = bg; g.fillRect(0, 0, 512, 512);
  for (let i = 0; i < 18; i++) {
    const x = rnd() * 512, y = rnd() * 512, r = 40 + rnd() * 70;
    const rg = g.createRadialGradient(x, y, 0, x, y, r);
    rg.addColorStop(0, 'rgba(150,230,225,' + (0.25 + rnd() * 0.3).toFixed(2) + ')');
    rg.addColorStop(1, 'rgba(150,230,225,0)');
    g.fillStyle = rg; g.beginPath(); g.arc(x, y, r, 0, 6.284); g.fill();
  }
  for (let i = 0; i < 2600; i++) {
    const x = rnd() * 512, y = rnd() * 512, r = 0.8 + rnd() * 1.4;
    g.fillStyle = 'rgba(235,250,245,' + (0.12 + rnd() * 0.26).toFixed(2) + ')';
    g.beginPath(); g.arc(x, y, r, 0, 6.284); g.fill();
  }
  for (const [x, y, w, h] of [[36, 150, 130, 110], [160, 148, 100, 112], [276, 152, 110, 110], [402, 150, 96, 112]]) {
    const lg = g.createLinearGradient(x, y, x, y + h);
    lg.addColorStop(0, '#ff5a20'); lg.addColorStop(0.55, '#d63a10'); lg.addColorStop(1, '#5a1608');
    g.fillStyle = lg; g.fillRect(x, y, w, h);
    g.strokeStyle = '#d9d9d9'; g.lineWidth = 7; g.strokeRect(x, y, w, h);
  }
  const P = c.toDataURL('image/png');
  document.querySelectorAll('canvas').forEach(cv => cv.remove());
  let cv = document.createElement('canvas'); document.body.appendChild(cv);
  let R = new Scene2D(cv);
  await R.load(mkSc(P), P, {seed: 5, shimmer: true});
  const inf = Scene2D.shimmerOf(R);
  const noLight = inf ? {glints: inf.glints, regions: inf.regions, dots: inf.dots, dropped: inf.dropped} : null;

  // ② 40 颗孤立星点：全员可闪，同时亮起数量受限
  const c2 = document.createElement('canvas'); c2.width = c2.height = 512;
  const g2 = c2.getContext('2d');
  g2.fillStyle = '#0b1018'; g2.fillRect(0, 0, 512, 512);
  g2.fillStyle = '#fff8e8';
  for (let i = 0; i < 40; i++) {
    const x = 30 + (i % 8) * 60, y = 30 + Math.floor(i / 8) * 90;
    g2.beginPath(); g2.arc(x, y, 3.2, 0, 6.284); g2.fill();
  }
  const P2 = c2.toDataURL('image/png');
  document.querySelectorAll('canvas').forEach(cv2 => cv2.remove());
  cv = document.createElement('canvas'); document.body.appendChild(cv);
  R = new Scene2D(cv);
  await R.load(mkSc(P2), P2, {seed: 5, shimmer: true});
  R.setFx({shimAuto: false});
  R.shimP = {amt: 1, speed: 1, size: 1, density: 0.25, twinkle: 1};
  R.setAudio({bass: 0.2, mid: 0.2, high: 0.2, onset: 0});
  const G = (R.shim && R.shim.glints) || [];
  const keep = Math.max(1, Math.min(G.length, Math.round(G.length * 0.25)));
  const uni = new Set();
  let maxDrawn = 0;
  for (let t = 0; t <= 120; t += 2) {
    R.drawAt(t);
    const sel = R._glSel || [];
    const nd = Math.min(keep, sel.length);
    maxDrawn = Math.max(maxDrawn, nd);
    for (let k = 0; k < nd; k++) uni.add(sel[k]);
  }
  return {noLight, rot: {G: G.length, keep, union: uni.size, maxDrawn}};
});
check('shimmer-14：无点光源的纹理封面不出光点、不出文字碎片区',
  !!shim14.noLight && shim14.noLight.glints === 0 && shim14.noLight.regions === 0 && shim14.noLight.dots === 0,
  JSON.stringify(shim14.noLight));
check('shimmer-14：40 个光点全员都有机会闪，同时亮起数量不超过上限',
  shim14.rot.G >= 30 && shim14.rot.maxDrawn <= shim14.rot.keep &&
  shim14.rot.union === shim14.rot.G,
  JSON.stringify(shim14.rot));

check('无页面异常', errs.length === 0, errs.join(';'));


/* 调参表 v2：五个旋钮 */
const tuneChk = await p.evaluate(() => {
  const T = window.Scene2D && Scene2D.tuneDefaults;
  if (!T) return {has: false};
  return {has: true, keys: Object.keys(T).sort(), amt: T.amt};
});
check('调参表 v3 含 sens/thr（呈现型参数保留）', tuneChk.has &&
  tuneChk.keys.indexOf('sens') >= 0 && tuneChk.keys.indexOf('thr') >= 0 &&
  tuneChk.keys.indexOf('amt') >= 0, JSON.stringify(tuneChk));

/* 关键回归：电平被压平的音乐也要跑满量程（这是"正常播放没变化"的根因） */
const dyn = await p.evaluate(async () => {
  const cv = document.createElement('canvas');
  cv.width = cv.height = 720;
  const sc = {v: '1.5', canvas: [720, 720], tag: 'test', pool: [],
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [],
              params: {shimmer: 0.5}, bindings: {shimmer: '0.5'}}]};
  const R = new Scene2D(cv);
  await R.load(sc, '/packaging/tests/.tex.jpg', {seed: 7});
  // 0.7.19 起分析按"真实经过时间"步进，测试里要注入模拟时钟，
  // 否则 200 帧在几毫秒内跑完，一步都不会推进。
  window.__st = 0;
  Scene2D.setClock(() => window.__st * 1000);
  let t = 0; const amts = [], beats = [];
  for (let i = 0; i < 200; i++) {
    t += 0.048; window.__st = t;
    const wob = 0.80 + 0.03 * Math.sin(t * 0.7);        // 压平：只在 0.77~0.83 抖
    const on = Math.pow(Math.max(0, Math.sin(t * Math.PI * 2 * 2.0)), 6);
    R.setAudio({bass: wob, mid: wob * 0.95, high: wob * 0.9, onset: on * 0.6});
    R.drawAt(t);
    amts.push(R._auto.drive.amt); beats.push(R._auto.beat);
  }
  const before = R._auto.drive.amt;
  R.resetEnv();
  window.__st = t + 0.2;
  R.setAudio({bass: 0.8, mid: 0.75, high: 0.7, onset: 0.2});
  R.drawAt(t + 0.016);
  Scene2D.setClock(null);
  return {range: Math.max(...amts) - Math.min(...amts), beatRange: Math.max(...beats) - Math.min(...beats),
          jump: Math.abs(R._auto.drive.amt - before)};
});
check('压平的音乐上强度保持平稳（不再靠强度撑变化，只抬闪烁频率）',
  dyn.range < 0.45, JSON.stringify(dyn));
check('拍点有起伏而不是钉死在 1', dyn.beatRange > 0.3, JSON.stringify(dyn));
check('拖进度/resetEnv 后幅度不跳变', dyn.jump < 0.06, JSON.stringify(dyn));

/* ---------- 0.7.16 逐频段中位数归一 + 拍点带动几何 ----------
 * 真机反馈"滑块有用、音乐没用"的两个成因：
 *  ① 用近期最大值归一 → 鼓点自己成为参照，之后每个鼓点都等于 1.0，永远不触发；
 *  ② 只改全局 alpha 在模糊光晕上几乎看不见，需要几何位移/缩放才能真正"动"。
 * 这里用"幅度只有 ±1.6% 的重复鼓点"来守：中位数归一后仍必须能把拍点顶起来；
 * 同时画面帧差要明显高于静帧。 */
const beatMed = await p.evaluate(async () => {
  const cv = document.createElement('canvas');
  cv.width = cv.height = 720;
  const sc = {v: '1.5', canvas: [720, 720], tag: 'test', pool: [],
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [],
              params: {shimmer: 0.6}, bindings: {shimmer: '0.6'}}]};
  const R = new Scene2D(cv);
  await R.load(sc, '/packaging/tests/.tex.jpg', {seed: 11});
  const g = cv.getContext('2d');
  let t = 0, prev = null, diff = 0, n = 0;
  const beats = [];
  for (let i = 0; i < 120; i++) {
    t += 0.048;
    const on = Math.pow(Math.max(0, Math.sin(t * Math.PI * 2 * 1.6)), 10);
    const lvl = 0.62 + 0.04 * on;                       // 只有 6% 的鼓点起伏
    R.setAudio({bass: lvl, mid: lvl, high: lvl, onset: on * 0.4});
    R.drawAt(t);
    beats.push(R._auto.beat);
    if (i > 20) {
      const d = g.getImageData(0, 0, 720, 720).data;
      if (prev) { let sm = 0; for (let k = 0; k < d.length; k += 4) sm += Math.abs(d[k] - prev[k]); diff += sm / (d.length / 4); n++; }
      prev = d;
    }
  }
  return {beatMax: Math.max(...beats), frameDiff: diff / Math.max(1, n)};
});
check('微小起伏的重复鼓点也能顶起拍点（中位数归一）', beatMed.beatMax > 0.3, JSON.stringify(beatMed));
check('拍点只做轻微呼吸、不逐拍闪烁（画面帧差被压住）',
  beatMed.frameDiff < 2.5, JSON.stringify(beatMed));

/* 0.7.17：绘制侧必须能"脱离音频"被试打一拍验证（injectBeat），并且实际绘制值要对外可见，
 * 用来区分"音频没进来"和"画不出来"。 */
const pulseOK = await p.evaluate(async () => {
  const cv = document.createElement('canvas');
  cv.width = cv.height = 720;
  const sc = {v: '1.5', canvas: [720, 720], tag: 'test', pool: [],
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [],
              params: {shimmer: 0.6}, bindings: {shimmer: '0.6'}}]};
  const R = new Scene2D(cv);
  R.shimP = {amt: 1, speed: 1, size: 1, density: 1, twinkle: 1};
  await R.load(sc, '/packaging/tests/.tex.jpg', {seed: 3});
  R.t = 2.0; R.setAudio({bass: 0.6, mid: 0.6, high: 0.6, onset: 0.1});
  R.drawAt(2.0);
  const before = R._vis ? R._vis.shock : -1;
  R.injectBeat(0.45);
  R.drawAt(2.05);
  const out = {hasVis: !!R._vis, before, after: R._vis && R._vis.shock, amt: R._vis && R._vis.amt};
  return out;
});
check('实际绘制值对外可见（_vis）', pulseOK.hasVis === true, JSON.stringify(pulseOK));
check('试打一拍能顶起冲击（不依赖音频通道）', pulseOK.after > 0.3, JSON.stringify(pulseOK));

/* 0.7.18：声谱一展开就"疯狂闪"——高频轮询把噪声当鼓点。
 * 分析侧必须按音频帧时间（A.dt）算，且带最小间隔保护；60Hz 轮询 + 3% 抖动不能连击。 */
const pollUI = await p.evaluate(async () => {
  const cv = document.createElement('canvas');
  cv.width = cv.height = 720;
  const sc = {v: '1.5', canvas: [720, 720], tag: 'test', pool: [],
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [],
              params: {shimmer: 0.6}, bindings: {shimmer: '0.6'}}]};
  const R = new Scene2D(cv);
  await R.load(sc, '/packaging/tests/.tex.jpg', {seed: 5});
  let t = 0, beats = 0, prev = 0, amts = [];
  // 60Hz 轮询、只给 3% 噪声、无真实鼓点
  for (let i = 0; i < 120; i++) {
    t += 1 / 60;
    const j = 0.60 * (1 + 0.03 * Math.sin(i * 2.7));
    R.setAudio({bass: j, mid: j, high: j, onset: 0, dt: 1 / 60});
    R.drawAt(t);
    if (R._auto.beat > 0.5 && prev <= 0.5) beats++;
    prev = R._auto.beat;
    if (i > 30) amts.push(R._auto.drive.amt);   // 跳过启动窗口
  }
  return {beats, amtRange: Math.max(...amts) - Math.min(...amts)};
});
check('60Hz 高频轮询下不会连击（声谱展开不再乱闪）', pollUI.beats <= 3, JSON.stringify(pollUI));
check('无真实鼓点时幅度不起伏（噪声不被放大）', pollUI.amtRange < 0.25, JSON.stringify(pollUI));

/* 0.7.19：根因是"封面电平寄生在声谱缓存上"。
 * spectrum() 的 JSON 按 SpectrumProcessor 的 seq 缓存，而声谱没展开时 setEnabled(false)
 * → 分析不跑 → seq 不涨 → 缓存永不失效 → 封面拿到的 meter/meterFrames 是冻结值。
 * 结果：没展开声谱=迟钝，一展开=突然活过来（甚至过冲）。
 * 这里用同一段音乐分别喂"冻结电平"和"实时电平"，验证冻结必须是死的、实时必须会起伏。 */
const frozenVsLive = await p.evaluate(async () => {
  const sc = {v: '1.5', canvas: [360, 360], tag: 'test', pool: [],
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [],
              params: {shimmer: 0.6}, bindings: {shimmer: '0.6'}}]};
  async function run(frozen) {
    const cv = document.createElement('canvas');
    cv.width = cv.height = 360;
    window.__st = 0;
    Scene2D.setClock(() => window.__st * 1000);
    const R = new Scene2D(cv);
    await R.load(sc, '/packaging/tests/.tex.jpg', {seed: 5});
    const amts = [], tws = [];
    for (let i = 0; i < 160; i++) {
      window.__st += 0.048;
      const t = window.__st;
      const beat = Math.pow(Math.max(0, Math.sin(t * Math.PI * 2 * 2)), 8);
      const a = frozen
        ? {bass: 0.55, mid: 0.57, high: 0.54, onset: 0, dt: 0.048}
        : {bass: 0.55 * (1 + 0.35 * beat), mid: 0.55 * (1 + 0.12 * beat),
           high: 0.55 * (1 + 0.06 * beat), onset: beat * 0.8, dt: 0.048};
      R.setAudio(a); R.drawAt(t);
      if (i > 40) { amts.push(R._auto.drive.amt); tws.push(R._auto.drive.twinkle); }
    }
    Scene2D.setClock(null);
    const rng = (a) => Math.max(...a) - Math.min(...a);
    return {amt: rng(amts), tw: rng(tws)};
  }
  return {frozen: await run(true), live: await run(false)};
});
check('电平被冻结时通道是死的（修复前的声谱缓存行为）',
  frozenVsLive.frozen.amt < 0.06 && frozenVsLive.frozen.tw < 0.06, JSON.stringify(frozenVsLive));
check('电平实时时闪烁通道跟着音乐起伏', frozenVsLive.live.tw > 0.05, JSON.stringify(frozenVsLive));

/* 0.7.19：声谱展开会让 bridge 以 60Hz 额外被问一次。
 * 分析按"真实经过时间"步进，多问几次不许改变观感（差 >25% 就算没解耦）。 */
const panelDrift = await p.evaluate(async () => {
  const sc = {v: '1.5', canvas: [360, 360], tag: 'test', pool: [],
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [],
              params: {shimmer: 0.6}, bindings: {shimmer: '0.6'}}]};
  async function run(withSpec) {
    const cv = document.createElement('canvas');
    cv.width = cv.height = 360;
    window.__st = 0;
    Scene2D.setClock(() => window.__st * 1000);
    const R = new Scene2D(cv);
    await R.load(sc, '/packaging/tests/.tex.jpg', {seed: 5});
    let next48 = 0.048, next60 = 1 / 60, amts = [];
    const DUR = 6, TICK = 1 / 480;
    while (window.__st < DUR) {
      window.__st += TICK;
      const t = window.__st;
      const due48 = t + 1e-9 >= next48, due60 = withSpec && t + 1e-9 >= next60;
      if (!due48 && !due60) continue;
      const beat = Math.pow(Math.max(0, Math.sin(t * Math.PI * 2 * 2)), 8);
      R.setAudio({bass: 0.55 * (1 + 0.35 * beat), mid: 0.55 * (1 + 0.12 * beat),
                  high: 0.55 * (1 + 0.06 * beat), onset: beat * 0.8, dt: 0.048});
      if (due48) next48 += 0.048;
      if (due60) next60 += 1 / 60;
      R.drawAt(t);
      amts.push(R._auto.drive.amt);
    }
    Scene2D.setClock(null);
    return Math.max(...amts) - Math.min(...amts);
  }
  return {closed: await run(false), open: await run(true)};
});
const drift = Math.abs(panelDrift.open - panelDrift.closed) / Math.max(1e-6, panelDrift.closed);
check('展开声谱（60Hz 额外轮询）不应改变幅度（差 <25%）', drift < 0.25,
      JSON.stringify(panelDrift) + ' drift=' + (drift * 100).toFixed(1) + '%');


/* ---- 0.7.24：高潮→低谷的"剧场落幕" + 元素跨层遮挡 ---- */
const dusk = await p.evaluate(async () => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas');
  cv.width = cv.height = 360;
  window.__st = 0;
  Scene2D.setClock(() => window.__st * 1000);
  const R = new Scene2D(cv);
  const sc = {v: '1.7', canvas: [360, 360], tag: 'bloom', pool: [],
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [],
      params: {}, bindings: {shimmer: '0', relight: '0', near_gain: '0.3', far_gain: '0.3', gust: '0', contrast: '0'}}]};
  await R.load(sc, '/packaging/tests/.tex.jpg', {seed: 7});
  const tick = 0.048;
  // 1) 响段 20s（0.55 → 抬到 0.92），2) 突然掉到 0.16（约 -15dB），3) 平放 8s
  const legs = [];
  let duskMax = 0, duskCount = 0, prevDusk = 0, dN = 0;
  const run = (lv, dur) => {
    const n = Math.round(dur / tick);
    for (let i = 0; i < n; i++) {
      window.__st += tick;
      const t = window.__st;
      R.setAudio({bass: lv, mid: lv * 0.95, high: lv * 0.9, onset: 0.1, dt: tick});
      R.drawAt(t);
      const d = R._duskP || 0;
      if (d > duskMax) duskMax = d;
      if (prevDusk <= 0.001 && d > 0.5) { dN++; duskCount = dN; }
      prevDusk = d;
      legs.push(+d.toFixed(3));
    }
  };
  run(0.55, 4);        // 安静起头
  run(0.92, 16);       // 高潮
  run(0.16, 10);       // 掉下去 → 应触发
  const atDrop = legs[Math.floor((4 + 16) / tick) + 40];   // 掉下去后约 2s
  const after6 = legs[legs.length - 1];
  const frameDark = (() => {
    const d = R.ctx.getImageData(0, 0, 360, 360).data;
    let s = 0; for (let i = 0; i < d.length; i += 40) s += d[i];
    return s / (d.length / 40);
  })();
  Scene2D.setClock(null);
  return {duskMax, duskCount, atDrop, after6, peak: Math.max(...legs), frameDark,
          visits: legs.filter(v => v > 0.6).length};
});
check('高潮→低谷会触发落幕（峰值 > 0.8）', dusk.duskMax > 0.8, 'max=' + dusk.duskMax);
check('落幕持续约 5s 后自行收干净', dusk.after6 < 0.02 && dusk.atDrop > 0.4,
  `drop=${dusk.atDrop} end=${dusk.after6}`);
check('落幕过程是"起—保持—收"，不是一次性跳变', dusk.visits >= 60, 'frames=' + dusk.visits);
check('一小时内不会因反复小起伏反复落幕（25s 冷却 + 整曲最多 2 次）', dusk.duskCount <= 2, 'n=' + dusk.duskCount);

/* ---- 0.7.35：离线波形 plan 落幕——按歌曲进度查表，seek 回退不跳变 ---- */
const plan = await p.evaluate(async () => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas');
  cv.width = cv.height = 360;
  window.__st = 0;
  Scene2D.setClock(() => window.__st * 1000);
  const R = new Scene2D(cv);
  const sc = {v: '1.7', canvas: [360, 360], tag: 'plan', pool: [],
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.gray.jpg', text_boxes: [],
      params: {}, bindings: {shimmer: '0', relight: '0', near_gain: '0.3', far_gain: '0.3', gust: '0', contrast: '0'}}]};
  await R.load(sc, '/packaging/tests/.gray.jpg', {seed: 7});
  const step = (sec) => {
    window.__st = sec;
    R.setTime(sec);
    R.setAudio({bass: 0.5, mid: 0.5, high: 0.45, onset: 0.1, dt: 0.048});
    R.drawAt(sec);
    return +(R._duskP || 0).toFixed(3);
  };
  R.setPlan({duskAt: [30, 90]});
  const before = step(29.0), at = step(30.0), peak = step(30.8), end = step(35.2);
  const back = step(10), mid = step(60);   // seek 回退/跳到两点之外
  R.setPlan(null); R.setTime(null);
  const fallback = R._plan === null && R._songT === null;
  Scene2D.setClock(null);
  return {before, at, peak, end, back, mid, fallback};
});
check('离线 plan 到点提前 0.5s 起幕、峰值满幅（未到点不暗）',
  plan.before < 0.02 && plan.at > 0.5 && plan.peak > 0.9, JSON.stringify(plan));
check('plan 落幕 5s 包络收干净', plan.end < 0.02, 'end=' + plan.end);
check('seek 回退/跳到两点之外不落旧幕（不跳变）', plan.back < 0.02 && plan.mid < 0.02, JSON.stringify(plan));
check('清空 plan 后回退流式条件成立', plan.fallback === true, 'fallback=' + plan.fallback);

const cross = await p.evaluate(async () => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas');
  cv.width = cv.height = 360;
  window.__st = 0;
  Scene2D.setClock(() => window.__st * 1000);
  const R = new Scene2D(cv);
  const sc = {v: '1.7', canvas: [360, 360], tag: 'forest', pool: [],
    layers: [{id: 'g', type: 'base', src: '/packaging/tests/.tex.jpg', text_boxes: [], params: {},
              bindings: {shimmer: '0', relight: '0', near_gain: '0', far_gain: '0', gust: '0', contrast: '0'}},
             {id: 'p1', type: 'particle', element: 'leaf', count: 24, motion: 'fall',
              region: [0, 0, 1, 1],
              params: {size: 0.04, size_depth: 0.03, sway: 0.06, spin: 1.2, alpha: 0.9, alpha_far: 0.25, life: 10},
              bindings: {}}]};
  await R.load(sc, '/packaging/tests/.tex.jpg', {seed: 11});
  R.setAudio({bass: 0.6, mid: 0.6, high: 0.5, onset: 0.2});
  let farMax = 0, nearMax = 0;
  const depths = [];
  for (let i = 0; i < 60; i++) {
    window.__st += 0.05;
    R.drawAt(window.__st);
    farMax = Math.max(farMax, R._elemN.far);
    nearMax = Math.max(nearMax, R._elemN.near);
  }
  // 深度确实在穿行：同一粒子不同时刻 dep 不同（用 alpha/尺寸间接验证成本高，直接读轨迹函数）
  Scene2D.setClock(null);
  return {farMax, nearMax, hasMask: !!(R.bands && R.bands.near)};
});
check('元素分远景/近景两趟绘制（都有内容）', cross.farMax > 0 && cross.nearMax > 0,
  `far=${cross.farMax} near=${cross.nearMax}`);
check('远景元素用近景掩膜做遮挡（掩膜存在）', cross.hasMask);

await b.close();
srv.close();
const okN = results.filter(r => r[0]).length;
for (const [ok2, name, extra] of results) {
  console.log((ok2 ? 'OK   ' : 'FAIL ') + name + ((!ok2 && extra) ? '  → ' + extra : ''));
}
console.log('-----------------------------------------');
console.log('RESULT: ' + (okN === results.length ? 'PASS' : 'FAIL') +
  ` (pass=${okN} fail=${results.length - okN})`);
process.exit(okN === results.length ? 0 : 1);
