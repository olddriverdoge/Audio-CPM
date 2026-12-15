/* 右滑返回手势验收（jsdom，不做截图）
 *   node swipe_test.mjs
 * 需要服务在 127.0.0.1:8000，曲库有 5 首测试数据。
 *
 * 覆盖：
 *  1) 组内右滑 → 回分组层（走 back()，与面包屑同一条路径）
 *  2) 纵向滑动不触发（滚动优先）
 *  3) 位移不足阈值不触发
 *  4) 已无可返回层级时右滑无副作用
 *  5) 手势结束后紧跟的点击被吞掉（不会顺手打开一行）
 */
import { JSDOM } from 'jsdom';

const BASE = process.env.AC2_BASE || 'http://127.0.0.1:8000';
const results = [];
const check = (name, ok, extra = '') => results.push([ok ? 'OK  ' : 'FAIL', name, extra]);

const dom = await JSDOM.fromURL(BASE + '/', {
  resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true,
  beforeParse(window) {
    window.matchMedia = window.matchMedia || (q => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
    window.IntersectionObserver = class { constructor(cb) { this.cb = cb; } observe() {} unobserve() {} disconnect() {} };
    window.EventSource = class { constructor() { this.readyState = 0; } close() {} addEventListener() {} };
    window.fetch = async (u, o) => fetch(String(u).startsWith('http') ? String(u) : BASE + String(u), o);
    window.HTMLCanvasElement.prototype.getContext = function () { return { createLinearGradient: () => ({ addColorStop() {} }), beginPath() {}, moveTo() {}, lineTo() {}, closePath() {}, fill() {}, stroke() {}, clearRect() {}, fillRect() {}, measureText: () => ({ width: 10 }), fillText() {}, fillStyle: '', strokeStyle: '' }; };
    window.HTMLCanvasElement.prototype.toDataURL = () => 'data:image/png;base64,AAAA';
    window.alert = () => {}; window.confirm = () => true;
    window.HTMLMediaElement.prototype.play = () => Promise.resolve();
    window.HTMLMediaElement.prototype.pause = () => {};
    window.HTMLMediaElement.prototype.load = () => {};
  },
});
await new Promise(r => dom.window.document.readyState === 'complete' ? r() : dom.window.addEventListener('load', r));
const w = dom.window, d = w.document;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const click = el => el && el.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
await sleep(1200);

/* jsdom 没有 PointerEvent：用 MouseEvent 补 pointerId，够走我们的识别逻辑 */
let pid = 1;
function pev(type, x, y) {
  const e = new w.MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0 });
  Object.defineProperty(e, 'pointerId', { value: pid });
  Object.defineProperty(e, 'pointerType', { value: 'touch' });
  return e;
}
function swipe(el, fromX, fromY, toX, toY) {
  pid++;
  el.dispatchEvent(pev('pointerdown', fromX, fromY));
  el.dispatchEvent(pev('pointermove', (fromX + toX) / 2, (fromY + toY) / 2));
  el.dispatchEvent(pev('pointermove', toX, toY));
  el.dispatchEvent(pev('pointerup', toX, toY));
}

const fab = d.getElementById('module-fab');
click(fab); await sleep(150);
click(d.querySelector('#module-menu [data-mod="library"]'));
await sleep(1400);

const browseEl = d.getElementById('lib-browse');
const chip = f => browseEl && browseEl.querySelector('[data-group="' + f + '"]');
const listEl = d.getElementById('lib-list');
const groupRows = () => listEl.querySelectorAll('.lib-group-row').length;
const trackRows = () => listEl.querySelectorAll('.lib-row[data-path]').length;

check('SwipeBack 已挂载', w.eval('typeof SwipeBack') === 'object');

click(chip('folder'));
await sleep(800);
const rockRow = () => [...listEl.querySelectorAll('.lib-group-row')].find(r => r.dataset.groupKey === 'Rock');
click(rockRow());
await sleep(800);
check('已进入组内', trackRows() === 3, String(trackRows()));

// 3) 短滑不触发
swipe(listEl, 100, 300, 130, 302);
await sleep(500);
check('短滑不返回', trackRows() === 3, String(trackRows()));

// 2) 纵向滑动不触发
swipe(listEl, 200, 300, 215, 180);
await sleep(500);
check('纵向滑动不返回', trackRows() === 3, String(trackRows()));

// 1) 右滑返回
swipe(listEl, 120, 300, 260, 305);
await sleep(800);
check('右滑回到分组层', groupRows() === 3, String(groupRows()));

// 5) 横滑后的 click 被吞：重新进组 → 右滑回分组层 → 立刻点分组行，不应再钻进去
click(rockRow());
await sleep(800);
check('再次进入组内', trackRows() === 3, String(trackRows()));
swipe(listEl, 120, 300, 260, 305);
await sleep(150);                       // 等分组层渲染完，但要赶在 450ms 吞点击窗口内
check('右滑后位于分组层', groupRows() === 3, String(groupRows()));
click(rockRow());
await sleep(500);
check('横滑后的点击被吞（未钻进组内）', groupRows() === 3 && trackRows() === 0,
  'groups=' + groupRows() + ' tracks=' + trackRows());

// 4) 顶层（无层级）右滑不报错、不改变结果
click(chip('folder'));            // 退出聚合，回搜索层
for (let i = 0; i < 30 && groupRows() > 0; i++) await sleep(100);   // 等搜索层稳定
await sleep(200);
const beforeRows = listEl.querySelectorAll('.lib-row').length;
check('已回到搜索层', groupRows() === 0 && beforeRows > 0, 'groups=' + groupRows() + ' rows=' + beforeRows);
swipe(listEl, 120, 300, 260, 305);
await sleep(500);
check('顶层右滑不炸且不改变列表',
  listEl.querySelectorAll('.lib-row').length === beforeRows,
  beforeRows + ' vs ' + listEl.querySelectorAll('.lib-row').length);

const ok = results.filter(r => r[0] === 'OK  ').length;
for (const [st, name, extra] of results) console.log(st + name + (st === 'FAIL' && extra ? '  → ' + extra : ''));
console.log('-----------------------------------------');
console.log('RESULT: ' + (ok === results.length ? 'PASS' : 'FAIL') + ' (pass=' + ok + ' fail=' + (results.length - ok) + ')');
process.exit(ok === results.length ? 0 : 1);
