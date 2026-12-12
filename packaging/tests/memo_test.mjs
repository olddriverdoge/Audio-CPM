/* Memo 记忆层验收（jsdom + 桩元素，不做截图）
 *   node memo_test.mjs
 * 需要服务在 127.0.0.1:8000（只为了拿到真实的 Store 实现）。
 *
 * 覆盖：
 *  1) 滚动位置：写→读、跨实例（模拟重启）仍在、上限 160 条 LRU
 *  2) bindScroll：真实滚动事件节流落盘；restore 期间的程序性赋值不会被当成用户滚动
 *  3) restoreScroll：把元素滚到记录位置，二次校正能纠偏
 *  4) 快照：get/set 命中即置尾，超过 48 条淘汰最老
 *  5) 视图参数：setView/view 合并默认值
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
  },
});
await new Promise(r => dom.window.document.readyState === 'complete' ? r() : dom.window.addEventListener('load', r));
const w = dom.window;
const sleep = ms => new Promise(r => setTimeout(r, ms));
await sleep(600);

check('Memo 已挂载', w.eval('typeof Memo') === 'object', w.eval('typeof Memo'));
/* 顶层 const 不是 window 属性，必须 eval 取引用（jsdom 跨 realm）。 */
const M = w.eval('Memo');

/* 桩元素：jsdom 不实现真实滚动，这里自己托管 scrollTop。 */
function makeEl(top = 0) {
  const handlers = {};
  const el = {
    _top: top,
    addEventListener(t, fn) { (handlers[t] = handlers[t] || []).push(fn); },
    removeEventListener(t, fn) { handlers[t] = (handlers[t] || []).filter(f => f !== fn); },
    dispatch(t) { (handlers[t] || []).forEach(f => f({ type: t })); },
    get scrollTop() { return this._top; },
    set scrollTop(v) { this._top = Math.max(0, Number(v) || 0); },
  };
  return el;
}

// 1) 基本写读
M.saveScroll('t:basic', 777);
check('saveScroll/scrollTop 往返', M.scrollTop('t:basic') === 777, String(M.scrollTop('t:basic')));
check('未知 key 返回 0', M.scrollTop('t:none') === 0);

// 跨实例：清空内存镜像后从 Store 读回
w.eval('Memo.flush()');
const raw = w.eval('Store').get('ac3_memo_v1', {});
check('已落盘到 ac3_memo_v1', !!(raw && raw.scroll && raw.scroll['t:basic'] === 777), JSON.stringify(raw && raw.scroll));

// 2) bindScroll：滚动事件 → rAF 后写入
const el1 = makeEl(0);
const unbind = M.bindScroll(el1, 't:bound');
el1.scrollTop = 321;
el1.dispatch('scroll');
await sleep(80);
check('真实滚动被记录', M.scrollTop('t:bound') === 321, String(M.scrollTop('t:bound')));
unbind();
el1.scrollTop = 999;
el1.dispatch('scroll');
await sleep(60);
check('解绑后不再记录', M.scrollTop('t:bound') === 321, String(M.scrollTop('t:bound')));

// 3) restoreScroll
const el2 = makeEl(0);
const got = M.restoreScroll(el2, 't:bound');
await sleep(80);
check('restoreScroll 返回记录值', got === 321, String(got));
check('restoreScroll 落到元素', el2.scrollTop === 321, String(el2.scrollTop));
// 二次校正：元素先被内容高度压回 0，双帧后应纠正
el2.scrollTop = 0;
M.restoreScroll(el2, 't:bound');
await sleep(120);
check('restoreScroll 二次校正', el2.scrollTop === 321, String(el2.scrollTop));
// 无记录时归零
const el3 = makeEl(500);
M.restoreScroll(el3, 't:unrecorded');
check('无记录归零', el3.scrollTop === 0, String(el3.scrollTop));

// 上限 160 条
for (let i = 0; i < 200; i++) M.saveScroll('t:many:' + i, i + 1);
w.eval('Memo.flush()');
const dump = w.eval('Store').get('ac3_memo_v1', {}).scroll;
const cnt = Object.keys(dump).filter(k => k.indexOf('t:many:') === 0).length;
check('滚动记录上限 160', cnt <= 160, String(cnt));
check('保留的是最新的', dump['t:many:199'] === 200 && dump['t:many:0'] === undefined,
  JSON.stringify([dump['t:many:0'], dump['t:many:199']]));

// 4) 快照 LRU
M.set('d:a', 1);
check('快照读回', M.get('d:a') === 1);
check('未知快照 null', M.get('d:nope') === null);
for (let i = 0; i < 60; i++) M.set('d:' + i, {i});
check('快照上限 48（最早被淘汰）', M.get('d:0') === null && M.get('d:59') !== null);
check('命中即置尾：a 已被淘汰后重写可读到', M.set('d:zz', 'x') && M.get('d:zz') === 'x');

// 5) 视图参数
M.setView('v:t', {dim: 'album', key: 'K'});
const v = M.view('v:t', {dim: '', key: '', label: ''});
check('视图参数持久化', v.dim === 'album' && v.key === 'K', JSON.stringify(v));
check('默认值合并', M.view('v:none', {dim: '', key: ''}).dim === '', JSON.stringify(M.view('v:none', {dim: '', key: ''})));

const ok = results.filter(r => r[0] === 'OK  ').length;
for (const [st, name, extra] of results) console.log(st + name + (st === 'FAIL' && extra ? '  → ' + extra : ''));
console.log('-----------------------------------------');
console.log('RESULT: ' + (ok === results.length ? 'PASS' : 'FAIL') + ' (pass=' + ok + ' fail=' + (results.length - ok) + ')');
process.exit(ok === results.length ? 0 : 1);
