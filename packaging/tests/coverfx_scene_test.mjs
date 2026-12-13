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
<script src="/frontend/js/scene-renderer.js"></script>
<script src="/frontend/js/scene2d.js"></script><script>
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

check('无页面异常', errs.length === 0, errs.join(';'));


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
