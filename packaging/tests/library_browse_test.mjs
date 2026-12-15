/* 曲库聚合浏览 UI 验收（jsdom，无截图）
 *   node library_browse_test.mjs
 * 前置：服务在 127.0.0.1:8000，且曲库里有测试数据（library_groups_test.py 的同一批假数据）。
 *
 * 覆盖：
 *  1) 浏览维度 chips 存在且不含"标题"
 *  2) 点维度 → 出现分组行，分组行带封面位（data-thumb → /api/thumb）
 *  3) 分组行显示组内曲目数与总时长
 *  4) 下钻 → 面包屑出现、曲目行取代分组行
 *  5) 单曲行：有封面的曲目出 <img>，无封面的退回图标
 *  6) 面包屑返回 → 回到分组层
 *  7) 搜索词覆盖聚合层，清空后回到聚合层
 *  8) 再点同一个维度 → 退出聚合，回到搜索结果
 */
import { JSDOM } from 'jsdom';

const BASE = process.env.AC2_BASE || 'http://127.0.0.1:8000';
const results = [];
const check = (name, ok, extra = '') => results.push([ok ? 'OK  ' : 'FAIL', name, extra]);

const dom = await JSDOM.fromURL(BASE + '/', {
  resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true,
  beforeParse(window) {
    window.matchMedia = window.matchMedia || (q => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
    window.IntersectionObserver = class {
      constructor(cb) { this.cb = cb; }
      observe(el) { this.cb([{ isIntersecting: true, target: el }], this); }
      unobserve() {} disconnect() {}
    };
    window.EventSource = class { constructor() { this.readyState = 0; } close() {} addEventListener() {} };
    window.fetch = async (u, o) => fetch(String(u).startsWith('http') ? String(u) : BASE + String(u), o);
    window.HTMLCanvasElement.prototype.getContext = function () {
      return { createLinearGradient: () => ({ addColorStop() {} }), beginPath() {}, moveTo() {},
        lineTo() {}, closePath() {}, fill() {}, stroke() {}, fillStyle: '', strokeStyle: '',
        clearRect() {}, fillRect() {}, measureText: () => ({ width: 10 }), fillText() {} };
    };
    window.HTMLCanvasElement.prototype.toDataURL = () => 'data:image/png;base64,AAAA';
    window.alert = () => {}; window.confirm = () => true; window.prompt = () => '';
    window.URL.createObjectURL = () => 'blob:fake';
    window.HTMLMediaElement.prototype.play = () => Promise.resolve();
    window.HTMLMediaElement.prototype.pause = () => {};
    window.HTMLMediaElement.prototype.load = () => {};
  },
});
await new Promise(r => dom.window.document.readyState === 'complete' ? r() : dom.window.addEventListener('load', r));
const w = dom.window, d = w.document;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const click = el => el.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
await sleep(1000);

// 打开曲库浮窗
const fab = d.getElementById('module-fab');
if (fab) click(fab);
await sleep(120);
const libBtn = d.querySelector('#module-menu [data-mod="library"]');
if (libBtn) click(libBtn);
await sleep(1400);

const win = d.getElementById('fw-library');
check('曲库浮窗已打开', !!win && !win.classList.contains('hidden'));

// 1) 浏览维度 chips
const browseEl = d.getElementById('lib-browse');
// renderBrowse() 会重绘 innerHTML，所有 chip 引用都要现查，不能用缓存节点。
const chip = f => browseEl && browseEl.querySelector('[data-group="' + f + '"]');
const chips = () => browseEl ? [...browseEl.querySelectorAll('[data-group]')] : [];
const dims = chips().map(c => c.dataset.group);
check('维度 chips 渲染', chips().length === 6, dims.join(','));
check('维度不含 title', dims.indexOf('title') < 0, dims.join(','));
check('维度含 folder/artist/album', ['folder', 'artist', 'album'].every(f => dims.indexOf(f) >= 0));
check('默认无选中维度', !chips().some(c => c.classList.contains('on')));

// 2) 点 folder → 分组层
const listEl = d.getElementById('lib-list');
click(chip('folder'));
await sleep(900);
let rows = [...listEl.querySelectorAll('.lib-group-row')];
check('folder 聚合出行', rows.length === 3, String(rows.length));
const labels = rows.map(r => r.dataset.groupLabel);
check('分组标签正确', labels.join(',') === 'Jazz,Rock,Sub', labels.join(','));
check('分组行选中态', chip('folder').classList.contains('on'));

// 3) 分组封面位 + 计数
const rockRow = rows.find(r => r.dataset.groupKey === 'Rock');
const thumb = rockRow && rockRow.querySelector('img.lib-thumb');
check('分组行有封面 img', !!thumb);
check('封面走 /api/thumb', !!thumb && thumb.dataset.thumb.indexOf('/api/thumb') === 0, thumb && thumb.dataset.thumb);
check('封面尺寸 48', !!thumb && /size=48/.test(thumb.dataset.thumb), thumb && thumb.dataset.thumb);
check('封面覆盖数=组内首曲', !!thumb && /02%20b\.flac/.test(thumb.dataset.thumb), thumb && thumb.dataset.thumb);
check('分组行显示 3 首', rockRow.textContent.indexOf('3 首') >= 0, rockRow.textContent);
check('分组行显示总时长', rockRow.textContent.indexOf('6 分') >= 0, rockRow.textContent);

// 4) 下钻
click(rockRow);
await sleep(900);
rows = [...listEl.querySelectorAll('.lib-row')];
const tracks = rows.filter(r => r.dataset.path);
check('下钻到 3 首曲目', tracks.length === 3, String(tracks.length));
check('曲目顺序 A,B,C', tracks.map(t => t.querySelector('.lib-row-title').textContent).join(',') === 'A,B,C',
  tracks.map(t => t.querySelector('.lib-row-title').textContent).join(','));
const crumb = d.getElementById('lib-crumb');
check('面包屑出现', !!crumb && !crumb.classList.contains('hidden'));
check('面包屑显示分组名', crumb.textContent.indexOf('Rock') >= 0, crumb.textContent);

// 5) 单曲封面
const bRow = tracks.find(t => t.dataset.path.indexOf('02 b.flac') >= 0);
const aRow = tracks.find(t => t.dataset.path.indexOf('01 a.flac') >= 0);
check('有封面单曲出 img', !!bRow.querySelector('img.lib-thumb'));
check('无封面单曲退回图标', !aRow.querySelector('img.lib-thumb') && !!aRow.querySelector('.lib-row-ico'));
check('封面 img 尺寸 48', /size=48/.test(bRow.querySelector('img').dataset.thumb));

// 6) 面包屑返回
click(crumb.querySelector('[data-crumb="back"]'));
await sleep(900);
rows = [...listEl.querySelectorAll('.lib-group-row')];
check('返回分组层', rows.length === 3, String(rows.length));
check('返回后无面包屑', d.getElementById('lib-crumb').classList.contains('hidden'));

// 7) 搜索覆盖 + 清空回落
const searchEl = d.getElementById('lib-search');
searchEl.value = 'banda';
searchEl.dispatchEvent(new w.Event('input', { bubbles: true }));
await sleep(1000);
rows = [...listEl.querySelectorAll('.lib-row')];
check('搜索覆盖聚合层', rows.filter(r => r.dataset.path).length === 2,
  String(rows.filter(r => r.dataset.path).length));
click(d.getElementById('lib-search-clear'));
await sleep(1000);
check('清空后回到分组层', listEl.querySelectorAll('.lib-group-row').length === 3);

// 8) 再点同维度退出聚合
click(chip('folder'));
await sleep(1000);
check('再点维度退出聚合', listEl.querySelectorAll('.lib-group-row').length === 0);
check('退出后维度无选中', !chips().some(c => c.classList.contains('on')));

// 9) 重开浮窗：直接回到上次的维度，且不闪"正在整理…"
click(chip('album'));
await sleep(900);
const albumRows = listEl.querySelectorAll('.lib-group-row').length;
check('album 维度出行', albumRows === 3, String(albumRows));
click(d.getElementById('fw-library-min'));       // 收起
await sleep(200);
click(fab); await sleep(120); click(libBtn);       // 重新打开
const immediate = listEl.innerHTML;
check('重开立刻有内容（无 loading 空档）', listEl.querySelectorAll('.lib-row').length > 0,
  immediate.slice(0, 60));
check('重开不再显示"正在整理"', immediate.indexOf('正在整理') < 0);
check('重开保留维度选中', !!(chip('album') && chip('album').classList.contains('on')));
await sleep(900);
check('静默刷新后内容仍在', listEl.querySelectorAll('.lib-group-row').length === 3,
  String(listEl.querySelectorAll('.lib-group-row').length));

const ok = results.filter(r => r[0] === 'OK  ').length;
for (const [st, name, extra] of results) console.log(st + name + (st === 'FAIL' && extra ? '  → ' + extra : ''));
console.log('-----------------------------------------');
console.log('RESULT: ' + (ok === results.length ? 'PASS' : 'FAIL') +
  ' (pass=' + ok + ' fail=' + (results.length - ok) + ')');
process.exit(ok === results.length ? 0 : 1);
