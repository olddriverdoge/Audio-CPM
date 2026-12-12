/* 列表字号自适应验收（纯断言，不截图）
 *   node typography_test.mjs
 * 需要服务在 127.0.0.1:8000（或 AC2_BASE 指定）。
 *
 * 覆盖：
 *  1) compute() 数学：字号阶梯单调、比例合理、夹逼边界生效
 *  2) 列宽足够容纳实际文本（16 字符时间 / 9 字符大小），不会截断成省略号
 *  3) 视口收缩系数：窄屏/横屏只缩行高，字号与列宽同步跟随
 *  4) 运行时：apply() 把令牌写到 :root，setDensity() 落盘并能被重新读回
 *  5) CSS 契约：目标规则都必须消费变量，不能再出现写死的 11px
 */
import { JSDOM } from 'jsdom';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE = process.env.AC2_BASE || 'http://127.0.0.1:8000';
const HERE = path.dirname(fileURLToPath(import.meta.url));
const CSS_DIR = path.resolve(HERE, '../../frontend/css');

const results = [];
const check = (name, ok, extra = '') => results.push([ok ? 'OK  ' : 'FAIL', name, extra]);

const dom = await JSDOM.fromURL(BASE + '/', {
  resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true,
  beforeParse(window) {
    window.matchMedia = window.matchMedia || (q => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
    window.IntersectionObserver = class { constructor(cb) { this.cb = cb; } observe(el) { this.cb([{ isIntersecting: true, target: el }], this); } unobserve() {} disconnect() {} };
    window.EventSource = class { constructor() { this.readyState = 0; } close() {} addEventListener() {} };
    window.fetch = async (u, o) => fetch(String(u).startsWith('http') ? String(u) : BASE + String(u), o);
    window.HTMLCanvasElement.prototype.getContext = function () { return { createLinearGradient: () => ({ addColorStop() {} }), beginPath() {}, moveTo() {}, lineTo() {}, closePath() {}, fill() {}, fillStyle: '' }; };
    window.HTMLCanvasElement.prototype.toDataURL = () => 'data:image/png;base64,AAAA';
    window.alert = () => {}; window.confirm = () => true; window.prompt = () => '';
    window.URL.createObjectURL = () => 'blob:fake';
  },
});
await new Promise(r => dom.window.document.readyState === 'complete' ? r() : dom.window.addEventListener('load', r));
const w = dom.window, d = w.document;
const sleep = ms => new Promise(r => setTimeout(r, ms));
await sleep(1200);

/* 顶层 const 模块在全局词法作用域里，不是 window 的属性，必须用 realm 内 eval 取 */
const T = w.eval('typeof Typography === "undefined" ? null : Typography');
check('Typography 已加载', !!T, T ? Object.keys(T).join(',') : 'undefined');

/* ---------------- 1) 纯数学 ---------------- */
if (T) {
  const std = T.compute(52);
  check('标准档：名字 > 元数据 > 表头',
    std.name > std.meta && std.meta >= std.head && std.head > 0,
    `name=${std.name} meta=${std.meta} head=${std.head}`);
  check('标准档：名字 14~15px（原来 14px，略有提升但不突兀）',
    std.name >= 14.2 && std.name <= 15.0, String(std.name));
  check('标准档：元数据 12~13px（原 11px，缩小与名字的断层）',
    std.meta >= 12.0 && std.meta <= 13.0, String(std.meta));
  check('标准档：名字/元数据比例落在 1.10~1.25',
    std.name / std.meta >= 1.10 && std.name / std.meta <= 1.25,
    (std.name / std.meta).toFixed(3));

  /* 四个档位单调递增 */
  const seq = ['compact', 'standard', 'large', 'xlarge'].map(k => T.compute(T.DENSITIES[k]));
  const mono = seq.every((v, i) => i === 0 || (v.row > seq[i - 1].row && v.name >= seq[i - 1].name && v.meta >= seq[i - 1].meta));
  check('四档行高/字号单调不减', mono, seq.map(v => `${v.row}/${v.name}/${v.meta}`).join(' | '));

  /* 夹逼边界 */
  const tiny = T.compute(10), huge = T.compute(200);
  check('行高下限夹到 34 且字号不塌陷', tiny.row === 34 && tiny.name >= 13 && tiny.meta >= 11,
    `row=${tiny.row} name=${tiny.name} meta=${tiny.meta}`);
  check('行高上限夹到 96 且字号有封顶', huge.row === 96 && huge.name <= 18 && huge.meta <= 15,
    `row=${huge.row} name=${huge.name} meta=${huge.meta}`);
}

/* ---------------- 2) 列宽容得下文本（等宽 0.6em 估算） ---------------- */
if (T) {
  for (const [label, rowH] of Object.entries(T.DENSITIES)) {
    const t = T.compute(rowH);
    const needMtime = 16 * 0.6 * t.meta;   // YYYY-MM-DD HH:MM
    const needSize = 9 * 0.6 * t.meta;     // 1023.9 MB
    check(`${label} 档：修改时间列宽足够（不省略）`, t.wMtime >= needMtime,
      `w=${t.wMtime} need=${needMtime.toFixed(1)}`);
    check(`${label} 档：大小列宽足够（不省略）`, t.wSize >= needSize,
      `w=${t.wSize} need=${needSize.toFixed(1)}`);
  }
}

/* ---------------- 3) 视口收缩 ---------------- */
if (T) {
  check('360px 窄屏收缩更狠（0.85）', Math.abs(T.viewportFactor(360, 800) - 0.85) < 1e-9, String(T.viewportFactor(360, 800)));
  check('400px 窄屏收缩 0.93', Math.abs(T.viewportFactor(400, 800) - 0.93) < 1e-9, String(T.viewportFactor(400, 800)));
  check('桌面宽度不收缩', T.viewportFactor(1024, 800) === 1, String(T.viewportFactor(1024, 800)));
  check('横屏矮视口额外收缩 0.82', Math.abs(T.viewportFactor(800, 400) - 0.82) < 1e-9, String(T.viewportFactor(800, 400)));
  const small = T.compute(52 * T.viewportFactor(360, 800));
  check('窄屏下行高与字号同步变小（不是只缩行高）',
    small.row < 52 && small.name < T.compute(52).name && small.meta < T.compute(52).meta,
    `row=${small.row} name=${small.name} meta=${small.meta}`);
}

/* ---------------- 4) 运行时下发 + 持久化 ---------------- */
if (T) {
  T.setDensity('large');
  const root = d.documentElement;
  const vs = k => root.style.getPropertyValue(k).trim();
  check('setDensity(large) 写入 --row-h=60px', vs('--row-h') === '60px', vs('--row-h'));
  check('同时写入名字字号', parseFloat(vs('--fs-list-name')) > 15, vs('--fs-list-name'));
  check('同时写入等宽列宽', parseFloat(vs('--w-mtime')) > 130, vs('--w-mtime'));
  check('body 标记当前档位', d.body.dataset.rowDensity === 'large', d.body.dataset.rowDensity);
  const raw = w.localStorage.getItem('ac2_row_density');
  let persisted = raw;
  try { persisted = JSON.parse(raw); } catch (_) {}
  check('档位已落盘', persisted === 'large', raw);
  check('densityName() 读回一致', T.densityName() === 'large', T.densityName());

  T.setDensity('standard');
  const effRow = w.eval('Typography.compute(Typography.effectiveRow()).row');
  check('切回 standard 后有效行高回到 52px（桌面视口不收缩）', Math.abs(effRow - 52) < 0.01, String(effRow));

  /* 非法档位回落 */
  T.setDensity('nonsense');
  check('非法档位回落 standard', T.densityName() === 'standard', T.densityName());
}

/* ---------------- 5) CSS 契约 ---------------- */
const processCss = fs.readFileSync(path.join(CSS_DIR, 'process.css'), 'utf8');
const baseCss = fs.readFileSync(path.join(CSS_DIR, 'base.css'), 'utf8');

const ruleOf = (sel) => {
  const i = processCss.indexOf(sel);
  if (i < 0) return '';
  const open = processCss.indexOf('{', i);
  const close = processCss.indexOf('}', open);
  return processCss.slice(open, close + 1);
};

check('文件名规则消费 --fs-list-name', ruleOf('.item .name{') && ruleOf('.item .name{').includes('var(--fs-list-name'));
check('大小列消费 --fs-list-meta 与 --font-mono',
  ruleOf('.item .size{').includes('var(--fs-list-meta') && ruleOf('.item .size{').includes('var(--font-mono'));
check('时间列消费 --fs-list-meta 与 --font-mono',
  ruleOf('.item .mtime{').includes('var(--fs-list-meta') && ruleOf('.item .mtime{').includes('var(--font-mono'));
check('自定义列字号与元数据同档', ruleOf('.item .col{').includes('var(--fs-list-meta'));
check('表头字号使用 --fs-list-head', ruleOf('.item.head{').includes('var(--fs-list-head'));
check('时间列宽与大小列宽都走变量（表头/行体不会错位）',
  processCss.includes('width:var(--w-mtime') && processCss.includes('width:var(--w-size'));
check('行高由 --row-h 驱动（base.css）', baseCss.includes('min-height: var(--row-h'));
check('媒体查询里不再写死列表行高',
  !/\.item\.file,\.item\.dir\{min-height:\d+px\}/.test(fs.readFileSync(path.join(CSS_DIR, 'workbench.css'), 'utf8')));

/* 旧的三套字号不该再出现在列表核心规则里 */
check('核心规则不再残留 font-size:11px',
  !/\.item \.(size|mtime|col)\{[^}]*font-size:11px/.test(processCss));
check('核心规则不再内联 ui-monospace 硬编码',
  !/\.item \.(size|mtime)\{[^}]*font-family:ui-monospace/.test(processCss));

/* ---------------- 数值总览（人工核对用） ---------------- */
if (T) {
  console.log('档位      行高  文件名   元数据   表头   缩略图  大小列  时间列');
  for (const k of T.ORDER) {
    const t = T.compute(T.DENSITIES[k]);
    console.log(
      k.padEnd(9) + String(t.row).padStart(5) + String(t.name).padStart(8) +
      String(t.meta).padStart(9) + String(t.head).padStart(7) + String(t.thumb).padStart(8) +
      String(t.wSize).padStart(8) + String(t.wMtime).padStart(8));
  }
  console.log('（旧版：文件名 14 / 大小·时间 11 / 自定义列 11 / 表头 12，大小列 66 / 时间列 104）');
  console.log('');
}

/* ---------------- 输出 ---------------- */
let pass = 0, fail = 0;
for (const [st, name, extra] of results) {
  if (st === 'OK  ') pass++; else fail++;
  console.log(`${st} ${name}${extra ? '  [' + extra + ']' : ''}`);
}
console.log('-----------------------------------------');
console.log(`RESULT: ${fail === 0 ? 'PASS' : 'FAIL'} (pass=${pass} fail=${fail})`);
process.exit(fail === 0 ? 0 : 1);
