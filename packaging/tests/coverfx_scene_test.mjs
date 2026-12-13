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
const d2 = await p.evaluate(async (l) => {
  document.querySelectorAll('canvas').forEach(c => c.remove());
  const cv = document.createElement('canvas'); cv.id = 'c2'; document.body.appendChild(cv);
  const r = new Scene2D(cv);
  const sc = {v: '1.1', canvas: [720, 720], tag: 'forest',
    layers: [{id: 'ground', type: 'base', src: '/packaging/tests/.gray.jpg', text_boxes: [], params: {}, bindings: {}}]
      .concat(l), pool: []};
  await r.load(sc, '/packaging/tests/.gray.jpg', {seed: 424242});
  window.__r2 = r;
  const count = (t) => {
    r.setAudio({bass: 0.5, mid: 0.55, high: 0.5, onset: 0.3}); r.drawAt(t);
    const g = r.ctx, W = cv.width, H = cv.height;
    const d = g.getImageData(0, 0, W, H).data;
    let n = 0, sy = 0;
    for (let y = 0; y < H; y += 2) for (let x = 0; x < W; x += 2) {
      const i = (y * W + x) * 4;
      const l2 = d[i] * 0.3 + d[i + 1] * 0.6 + d[i + 2] * 0.1;
      if (l2 > 70 && d[i] > d[i + 2] * 1.15) { n++; sy += y; }
    }
    return {n, cy: n ? sy / n : 0};
  };
  const fract = v => v - Math.floor(v);
  const h = (a, b) => fract(Math.sin(a * 127.1 + b * 311.7) * 43758.5453);
  const life = window.__r.layers[0].params.life, off = h(0.5, 7.31) * life;
  const k = Math.floor((3 + off) / life) + 1;
  const t1 = life * (k + 0.30) - off, t2 = t1 + 0.22 * life;
  const a = count(t1), b = count(t2), c = count(6);
  return {n: c.n, y1: a.cy, y2: b.cy, n1: a.n, n2: b.n,
          layers: r.layers.map(x => x.element)};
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
