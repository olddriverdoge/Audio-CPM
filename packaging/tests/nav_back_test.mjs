/* 导航返回契约验收（jsdom，不做截图）
 *   node nav_back_test.mjs
 * 需要服务在 127.0.0.1:8000，且曲库里有 0.5.51 的测试数据（5 首）。
 *
 * 覆盖：
 *  1) 曲库面包屑：箭头和右侧组名区域都能返回（修掉"点组名没反应"）
 *  2) 曲库层级：组内 → 分组层 → 搜索层，逐级 back
 *  3) NavHub：曲库打开时 back() 命中曲库，不是文件浏览
 *  4) 文件浏览：App.canBack()/back() 回上级目录
 *  5) 每个模块都注册了 canBack/back（契约完整，手势接进来就能用）
 */
import { JSDOM } from 'jsdom';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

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

const ev = s => w.eval(s);
const NavHub = ev('NavHub');
check('NavHub 已挂载', !!NavHub && typeof NavHub.back === 'function');

// 打开曲库
const fab = d.getElementById('module-fab');
click(fab); await sleep(150);
click(d.querySelector('#module-menu [data-mod="library"]'));
await sleep(1400);

const browseEl = d.getElementById('lib-browse');
const chip = f => browseEl && browseEl.querySelector('[data-group="' + f + '"]');
const listEl = d.getElementById('lib-list');
const crumbEl = d.getElementById('lib-crumb');

// 进入 folder → Rock 组内
click(chip('folder'));
await sleep(800);
const rockRow = () => [...listEl.querySelectorAll('.lib-group-row')].find(r => r.dataset.groupKey === 'Rock');
check('到达分组层', !!rockRow());
click(rockRow());
await sleep(800);
check('进入组内', listEl.querySelectorAll('.lib-row[data-path]').length === 3,
  String(listEl.querySelectorAll('.lib-row[data-path]').length));
check('面包屑可见', !!crumbEl && !crumbEl.classList.contains('hidden'));

// 1) 点面包屑右侧组名区域返回（本次修的坑）
const crumbLabel = crumbEl.querySelector('.lib-crumb-path');
check('面包屑组名是按钮', !!crumbLabel && crumbLabel.tagName === 'BUTTON', crumbLabel && crumbLabel.tagName);
click(crumbLabel);
await sleep(700);
check('点组名能返回分组层', listEl.querySelectorAll('.lib-group-row').length === 3,
  String(listEl.querySelectorAll('.lib-group-row').length));

// 2) 层级逐级 back
click(rockRow());
await sleep(800);
check('再次进入组内', listEl.querySelectorAll('.lib-row[data-path]').length === 3);
check('曲库 canBack=true', ev('NavHub.top() && NavHub.top().name') === 'library', ev('NavHub.top() && NavHub.top().name'));
NavHub.back();
await sleep(700);
check('NavHub.back 回分组层', listEl.querySelectorAll('.lib-group-row').length === 3,
  String(listEl.querySelectorAll('.lib-group-row').length));
check('分组层仍可返回', NavHub.canBack() === true);
NavHub.back();
await sleep(700);
check('再 back 退出聚合', listEl.querySelectorAll('.lib-group-row').length === 0);
check('退出聚合后维度 chip 无选中', !chip('folder').classList.contains('on'));

// 3) 文件浏览 back
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'ac2nav-'));
fs.mkdirSync(path.join(TMP, 'sub'));
fs.writeFileSync(path.join(TMP, 'sub', 'a.flac'), 'x');
fs.writeFileSync(path.join(TMP, 'b.flac'), 'x');
const App = ev('App');
const strip = p => String(p || '').replace(/^local:/, '');
await App.browse(path.join(TMP, 'sub'));
check('进入子目录', strip(App.path) === path.join(TMP, 'sub'), App.path);
check('canBack=true', App.canBack() === true);
const backOk = await App.back();
await sleep(300);
check('App.back 回到上级', backOk === true && strip(App.path) === TMP, App.path);
check('回到上级后仍可继续返回', App.canBack() === true);

// 4) 注册表完整
const names = NavHub.list().map(m => m.name);
check('已注册 browse/library/play', ['browse', 'library', 'play'].every(n => names.indexOf(n) >= 0), names.join(','));
check('每个模块都有 back', NavHub.list().every(m => typeof m.back === 'function'));
check('每个模块都有 canBack', NavHub.list().every(m => typeof m.canBack === 'function'));

const ok = results.filter(r => r[0] === 'OK  ').length;
for (const [st, name, extra] of results) console.log(st + name + (st === 'FAIL' && extra ? '  → ' + extra : ''));
console.log('-----------------------------------------');
console.log('RESULT: ' + (ok === results.length ? 'PASS' : 'FAIL') + ' (pass=' + ok + ' fail=' + (results.length - ok) + ')');
process.exit(ok === results.length ? 0 : 1);
