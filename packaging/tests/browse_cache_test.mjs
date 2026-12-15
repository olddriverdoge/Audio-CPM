/* 文件浏览「快照直出」验收（jsdom，不做截图）
 *   node browse_cache_test.mjs
 * 需要服务在 127.0.0.1:8000。
 *
 * jsdom 不实现真实滚动，所以这里验证的是"位置记忆"的另一半：
 *  1) 首次进目录：没有快照，必须等网络（App.path 不会同步变化）
 *  2) 再次进同一目录：请求还没发完就已经落到该目录（快照直出，无空白期）
 *  3) 快照内容与接口一致（文件名/大小）
 *  4) 换目录：快照各自独立，不会串
 *  5) 目录快照进了 Memo，且不落 localStorage（避免写放大）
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
const w = dom.window;
const sleep = ms => new Promise(r => setTimeout(r, ms));
await sleep(900);

const App = w.eval('App');
const Memo = w.eval('Memo');
check('App/Memo 可用', !!App && !!Memo);

/* 浏览接口只列媒体文件与子目录，所以临时造一个带音频后缀的目录。 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'ac2browse-'));
fs.mkdirSync(path.join(TMP, 'sub'));
for (const n of ['a.flac', 'b.mp3', 'c.wav']) fs.writeFileSync(path.join(TMP, n), 'x');
fs.writeFileSync(path.join(TMP, 'note.txt'), 'x');

const DIR = TMP;
const real = await (await fetch(BASE + '/api/browse?path=' + encodeURIComponent(DIR))).json();
check('接口可读测试目录', !!real && Array.isArray(real.files), JSON.stringify(real).slice(0, 80));
const realPath = real.path;

// 1) 首次：无快照
Memo.drop('dir:' + realPath);
const first = App.browse(DIR);
const syncAfterCold = App.path;
await first;
check('冷进目录没有同步命中', syncAfterCold !== realPath, String(syncAfterCold));
check('冷进后落到目标目录', App.path === realPath, App.path);

// 2) 再次：快照直出（调用后、await 前就已经在该目录）
Memo.saveScroll('browse:' + realPath, 240);   // 模拟上次停在第 240px
await App.browse(path.join(TMP, 'sub'));      // 先离开，才能证明下面不是"原地没动"
const second = App.browse(DIR);
const syncAfterWarm = App.path;
await second;
check('热进目录同步命中（无空白期）', syncAfterWarm === realPath, syncAfterWarm);
check('确实是从别处回来的', syncAfterWarm !== path.join(TMP, 'sub'));
check('滚动记忆仍在', Memo.scrollTop('browse:' + realPath) === 240,
  String(Memo.scrollTop('browse:' + realPath)));

// 3) 快照内容一致
const snap = Memo.get('dir:' + realPath);
check('快照已写入 Memo', !!snap);
check('快照文件数一致', !!snap && (snap.files || []).length === real.files.length,
  snap ? String((snap.files || []).length) + ' vs ' + String(real.files.length) : 'no snap');
check('快照只含媒体文件（3 个）', !!snap && (snap.files || []).length === 3,
  snap ? String(snap.files.length) : 'no snap');
check('快照文件名一致', !!snap && snap.files[0] && snap.files[0].name === real.files[0].name,
  (snap && snap.files[0] && snap.files[0].name) + ' vs ' + (real.files[0] && real.files[0].name));

// 4) 换目录不串
await App.browse(TMP + '/sub');
const subSnap = Memo.get('dir:' + App.path);
check('另一个目录独立快照', !!subSnap && subSnap.path === App.path, subSnap && subSnap.path);
check('旧快照仍在', !!Memo.get('dir:' + realPath));

// 5) 快照不落盘（大对象只在内存）
const stored = w.eval('Store').get('ac3_memo_v1', {});
const leaked = JSON.stringify(stored).indexOf('"files"') >= 0;
check('目录快照不写 localStorage', !leaked, String(JSON.stringify(stored).length) + ' bytes');

const ok = results.filter(r => r[0] === 'OK  ').length;
for (const [st, name, extra] of results) console.log(st + name + (st === 'FAIL' && extra ? '  → ' + extra : ''));
console.log('-----------------------------------------');
console.log('RESULT: ' + (ok === results.length ? 'PASS' : 'FAIL') + ' (pass=' + ok + ' fail=' + (results.length - ok) + ')');
process.exit(ok === results.length ? 0 : 1);
