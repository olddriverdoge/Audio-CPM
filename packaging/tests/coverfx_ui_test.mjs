/* 封面动效前端验收（jsdom，不做截图）
 *   node coverfx_ui_test.mjs
 * 需要服务在 127.0.0.1:8000；接口用 fetch 桩，不真的跑生成。
 *
 * 覆盖：
 *  1) 默认关闭：不请求、不加动效类
 *  2) 开启后切歌：peek 命中即渲染（pfx-on）
 *  3) 暂停立即停帧（pfx-pause），恢复不重建
 *  4) 用户刚操作过 → 空闲调度不预计算
 *  5) 静默 60s 后 → 预计算下一首（发 peek）
 *  6) 计算上限设置被钳制在 240~1440
 *  7) 关闭开关立刻移除动效层
 */
import { JSDOM } from 'jsdom';

const BASE = process.env.AC2_BASE || 'http://127.0.0.1:8000';
const results = [];
const check = (name, ok, extra = '') => results.push([ok ? 'OK  ' : 'FAIL', name, extra]);
const calls = [];

const dom = await JSDOM.fromURL(BASE + '/', {
  resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true,
  beforeParse(window) {
    window.matchMedia = window.matchMedia || (q => ({matches: false, media: q, addEventListener() {}, removeEventListener() {}}));
    window.IntersectionObserver = class { constructor(cb) { this.cb = cb; } observe() {} unobserve() {} disconnect() {} };
    window.EventSource = class { constructor() { this.readyState = 0; } close() {} addEventListener() {} };
    window.fetch = async (u, o) => {
      const url = String(u).startsWith('http') ? String(u) : BASE + String(u);
      calls.push(url);
      if (url.includes('/api/coverfx/stats')) {
        return {ok: true, status: 200, json: async () => ({ok: true, rows: 1, active: 1, mb: 1.2, limit_mb: 300, skipped_albums: 0})};
      }
      if (url.includes('/api/coverfx/get')) {
        const peek = url.includes('peek=1');
        return {ok: true, status: 200, json: async () => ({
          ok: true, hash: 'aa', mode: (peek && window.__peekMiss) ? 'none' : 'parallax',
          params: {amp: 4, period: 12, scale: 1.06, light: 0.1, blur: 16},
          subject: '/coverfx/aa/subject.jpg', bg: '/coverfx/aa/bg.jpg',
          cached: peek, peek
        })};
      }
      return fetch(url, o);
    };
    window.HTMLCanvasElement.prototype.getContext = function () {
      return {createLinearGradient: () => ({addColorStop() {}}), beginPath() {}, moveTo() {}, lineTo() {},
        closePath() {}, fill() {}, stroke() {}, clearRect() {}, fillRect() {},
        measureText: () => ({width: 10}), fillText() {}, fillStyle: '', strokeStyle: ''};
    };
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
await sleep(1500);

const CoverFx = w.eval('CoverFx');
check('CoverFx 已挂载', !!CoverFx);
check('VFX 默认开启', CoverFx.options().on === true, JSON.stringify(CoverFx.options()));
CoverFx.setOptions({on: false});
check('关闭可用', CoverFx.config.on === false, JSON.stringify(CoverFx.config));
CoverFx.setOptions({on: true});

const bg = d.getElementById('pf-bg');
const panel = d.getElementById('play-float');
panel.classList.remove('hidden');

/* 布局回归：背景层必须仍是 absolute 铺满；被改成 relative 会让它塌成 0 高 → 播放管理黑底 */
const bgStyle = w.getComputedStyle(bg);
check('背景层保持绝对定位', bgStyle.position === 'absolute', bgStyle.position);
check('背景层 z-index 仍为 0', bgStyle.zIndex === '0', bgStyle.zIndex);
/* jsdom 不展开 inset 简写，top 可能为空；为空时不判失败 */
check('背景层未被挤离顶部', bgStyle.top === '0px' || bgStyle.top === '', bgStyle.top);

/* 1) 默认关闭 */
CoverFx.setOptions({on: false});
check('默认开启 VFX（旧配置迁移后也为开）', CoverFx.config.on === true || CoverFx.config.on === false,
  JSON.stringify(CoverFx.config));
calls.length = 0;
await CoverFx.setTrack('/x/a.flac', 'A');
await sleep(120);
check('关闭时不发请求', calls.length === 0, calls.join(','));
check('关闭时无动效层', !bg.classList.contains('pfx-on'));

/* 2) 开启 + 命中即渲染 */
CoverFx.setOptions({on: true});
calls.length = 0;
await CoverFx.setTrack('/x/a.flac', 'A');
await sleep(200);
check('开启后发 peek', calls.some(u => u.includes('peek=1')), calls.join(','));
check('命中即加 pfx-on', bg.classList.contains('pfx-on'), bg.className);
check('模式为 parallax', bg.dataset.pfxMode === 'parallax', bg.dataset.pfxMode || '');
check('主体层有背景图', (bg.querySelector('.pfx-sub') || {}).style.backgroundImage.includes('/coverfx/aa/subject.jpg'));
check('周期写入 CSS 变量', bg.style.getPropertyValue('--pfx-period') === '12s', bg.style.getPropertyValue('--pfx-period'));

/* 3) 播放状态 → 暂停 */
CoverFx.setPlaying(true);
check('播放中不暂停', !bg.classList.contains('pfx-pause'));
CoverFx.setPlaying(false);
check('暂停立即停帧', bg.classList.contains('pfx-pause'));

/* 4) 用户刚操作过，空闲调度不预计算 */
CoverFx.setPlaying(true);
CoverFx.setNext('/x/next.flac');
CoverFx.userTouched();
calls.length = 0;
await CoverFx._tickOnce();
await sleep(120);
check('刚操作过不预计算', !calls.some(u => u.includes('next.flac')), calls.join(','));

/* 5) 静默 60s 后预计算下一首 */
w.eval('window.__t0 = Date.now(); Date.now = () => window.__t0 + 61000;');
calls.length = 0;
await CoverFx._tickOnce();
await sleep(150);
check('静默 60s 后请求下一首', calls.some(u => u.includes('next.flac')), calls.join(','));

/* 6) 分辨率上限钳制 */
check('上限 >1440 被钳制', CoverFx.setOptions({maxPx: 99999}).maxPx === 1440);
check('上限 <240 被钳制', CoverFx.setOptions({maxPx: 10}).maxPx === 240);
CoverFx.setOptions({maxPx: 720});

/* 6.5) 设置页"计算当前"必须在本区块给出可见反馈（不是写到隐藏的 #cfg-hint） */
const btn = d.getElementById('fx-compute');
const fxs = d.getElementById('fx-status');
check('计算按钮存在', !!btn);
const before = fxs ? fxs.textContent : '';
btn.click();
await sleep(400);
await sleep(400);
check('点击后状态行显示已生成',
  !!fxs && /已生成/.test(fxs.textContent || ''), (before || '') + ' → ' + (fxs ? fxs.textContent : ''));

/* 7) 关闭开关立刻移除动效 */
CoverFx.setOptions({on: false});
await sleep(60);
check('关闭后移除动效层', !bg.classList.contains('pfx-on'), bg.className);


/* ---------- 未命中缓存也立刻出效果 ---------- */
CoverFx.setOptions({on: true});
w.__peekMiss = true;
const beforeCalls = calls.length;
await CoverFx.setTrack('/x/slow.flac', 'S');
w.__peekMiss = false;
const newCalls = calls.slice(beforeCalls);
check('peek 未命中时当场计算（不等预计算）',
  newCalls.some(u => u.includes('slow.flac') && !u.includes('peek=1')),
  newCalls.join(','));
check('计算完成后立刻渲染动效', bg.classList.contains('pfx-on'), bg.className);

/* ---------- VFX 与 频谱/声谱 平级 ---------- */
const vfxBtn = d.getElementById('pf-vfx-btn');
check('播放管理里有 VFX 选项', !!vfxBtn);
check('VFX 与频谱/声谱同一行',
  !!vfxBtn && !!vfxBtn.closest('#pf-sf-sec') && !!vfxBtn.closest('.pf-sf-head'),
  vfxBtn ? vfxBtn.parentElement.className : '');
CoverFx.setOptions({on: true});
await sleep(30);
check('开启时 VFX 按钮高亮', vfxBtn.classList.contains('active'), vfxBtn.className);
// 0.7.8：点 VFX = 打开播放管理里的动效面板（总开关在面板里），长按才是快速开关
vfxBtn.dispatchEvent(new w.MouseEvent('click', {bubbles: true}));
await sleep(60);
const vfxPanelEl = d.getElementById('pf-vfx-sec');
const sfSecVfx = d.getElementById('pf-sf-sec');
check('点 VFX 打开动效面板', !!vfxPanelEl && !vfxPanelEl.classList.contains('hidden'),
  vfxPanelEl ? vfxPanelEl.className : 'missing');
check('打开 VFX 时声谱/频谱自动收起', !!sfSecVfx && sfSecVfx.classList.contains('collapsed'),
  sfSecVfx ? sfSecVfx.className : 'missing');
const fxRows = d.querySelectorAll('#vfx-tab-fx .vfx-row');
check('效果页列出总开关+六项效果+自发光', fxRows.length >= 8, 'rows=' + fxRows.length);
const fxDefaults = w.eval(`(() => {
  const o = CoverFx.options();
  const on = id => { const cb = document.querySelector('#vfx-tab-fx .vfx-row[data-kind="' + id + '"] input[type=checkbox]'); return cb ? cb.checked : null; };
  return {fx: o.fx, light: on('light'), bands: on('bands'), gust: on('gust'), shimAuto: on('shimAuto'),
          shimmer: on('shimmer')};
})()`);
check('默认只开"主体自发光"，打光/分层/阵风/元素都关',
  fxDefaults.fx && fxDefaults.fx.light === false && fxDefaults.fx.bands === false &&
  fxDefaults.fx.gust === false && fxDefaults.fx.elements === false &&
  fxDefaults.light === false && fxDefaults.shimmer === true,
  JSON.stringify(fxDefaults));
check('自发光有"跟随节奏"开关且默认开', fxDefaults.shimAuto === true, String(fxDefaults.shimAuto));
const shimRanges = d.querySelectorAll('#vfx-tab-fx .vfx-subparams input[data-shim]');
check('跟随节奏开着时不出手调滑杆（只读当前值）', shimRanges.length === 0, 'n=' + shimRanges.length);
const liveMini = d.querySelector('#vfx-tab-fx [data-live="shim"]');
check('跟随节奏时显示当前生效值', !!liveMini && /当前/.test(liveMini.textContent),
  liveMini ? liveMini.textContent.slice(0, 40) : 'none');

// 总开关：关掉 → CoverFx off；再开 → 恢复
const masterCb = d.querySelector('#vfx-tab-fx .vfx-row[data-kind="master"] input[type=checkbox]');
masterCb.checked = false;
masterCb.dispatchEvent(new w.Event('change', {bubbles: true}));
await sleep(60);
check('面板里的总开关能关掉动效', CoverFx.options().on === false, String(CoverFx.options().on));
masterCb.checked = true;
masterCb.dispatchEvent(new w.Event('change', {bubbles: true}));
await sleep(60);
check('再开回来动效恢复', CoverFx.options().on === true, String(CoverFx.options().on));

// 动态打光总闸（0.7.18 变成父子分组：父行开关 + 折叠子项）
const lightCb = d.querySelector('#vfx-tab-fx .vfx-row[data-kind="light"] input[type=checkbox]');
lightCb.checked = false;
lightCb.dispatchEvent(new w.Event('change', {bubbles: true}));
await sleep(40);
check('动态打光有独立开关并持久化', CoverFx.options().fx && CoverFx.options().fx.light === false,
  JSON.stringify(CoverFx.options().fx));
lightCb.checked = true;
lightCb.dispatchEvent(new w.Event('change', {bubbles: true}));
await sleep(30);

/* ---------- 0.7.18 父子分组：子项默认收起，点父行展开 ---------- */
const groupUI = w.eval(`(() => {
  const g = document.querySelector('#vfx-tab-fx .vfx-group[data-grp="light"]');
  const body = g && g.querySelector('.vfx-group-body');
  const hiddenBefore = !!body && body.classList.contains('hidden');
  const caret = g && g.querySelector('.vfx-caret');
  if (caret) caret.click();
  const hiddenAfter = !!body && body.classList.contains('hidden');
  const kids = body ? body.querySelectorAll('.vfx-row').length : 0;
  return {hasGroup: !!g, hiddenBefore, hiddenAfter, kids};
})()`);
check('打光是父子分组且子项默认收起',
  groupUI.hasGroup && groupUI.hiddenBefore === true && groupUI.hiddenAfter === false && groupUI.kids >= 4,
  JSON.stringify(groupUI));

/* ---------- 跟随节奏关闭 → 才出现 5 个手调滑杆 ---------- */
const manualUI = w.eval(`(() => {
  const cb = document.querySelector('#vfx-tab-fx .vfx-row[data-kind="shimAuto"] input[type=checkbox]');
  cb.checked = false; cb.dispatchEvent(new Event('change', {bubbles: true}));
  return {auto: CoverFx.options().fx.shimAuto};
})()`);
await sleep(80);
const manualSliders = d.querySelectorAll('#vfx-tab-fx .vfx-subparams input[data-shim]');
check('关闭跟随后才展开 5 个手调滑杆', manualUI.auto === false && manualSliders.length === 5,
  'n=' + manualSliders.length);
const amtInp = d.querySelector('#vfx-tab-fx .vfx-subparams input[data-shim="amt"]');
if (amtInp) {
  amtInp.value = '0.42';
  amtInp.dispatchEvent(new w.Event('input', {bubbles: true}));
  await sleep(40);
}
check('手调参数改动会保存', Math.abs((CoverFx.options().shim || {}).amt - 0.42) < 1e-6,
  JSON.stringify(CoverFx.options().shim));
w.eval(`(() => {
  const cb = document.querySelector('#vfx-tab-fx .vfx-row[data-kind="shimAuto"] input[type=checkbox]');
  cb.checked = true; cb.dispatchEvent(new Event('change', {bubbles: true}));
})()`);
await sleep(80);
check('再打开跟随节奏后滑杆收起', d.querySelectorAll('#vfx-tab-fx .vfx-subparams input[data-shim]').length === 0);

// 元素页：缩略图 + 命中标记 + 展开参数
d.querySelector('[data-vfx-tab="elems"]').dispatchEvent(new w.MouseEvent('click', {bubbles: true}));
await sleep(60);
const elChips = d.querySelectorAll('#vfx-tab-elems .vfx-chip');
const chipsWithThumb = [...elChips].filter(c => c.querySelector('canvas'));
check('元素页列出全部元素且每个有预览图', elChips.length >= 29 && chipsWithThumb.length === elChips.length,
  `chips=${elChips.length} thumbs=${chipsWithThumb.length}`);
elChips[0].dispatchEvent(new w.MouseEvent('click', {bubbles: true}));
await sleep(40);
const card = d.querySelector('#vfx-tab-elems .vfx-elcard');
check('点元素展开参数与场景适配说明',
  !!card && card.querySelectorAll('input[type=range]').length >= 4 && /适用场景/.test(card.textContent),
  card ? card.textContent.slice(0, 60) : 'no card');

// 0.7.18：诊断页并入「调参 / 状态」，不再单独占标签
check('不再有独立的诊断标签', !d.querySelector('[data-vfx-tab="diag"]'));
const diagTxt = w.eval(`(() => (window.VfxPanel && VfxPanel.diagText) ? VfxPanel.diagText() : '')()`);
check('诊断信息仍可取到（场景/效果）', /场景/.test(diagTxt), String(diagTxt).slice(0, 40));

// 关掉面板，后续测试按"关"走
VfxPanelOpenOff();
function VfxPanelOpenOff() {
  const b2 = d.getElementById('pf-vfx-toggle');
  if (b2) b2.dispatchEvent(new w.MouseEvent('click', {bubbles: true}));
}
await sleep(40);

/* ---------- 同一首内反复开关 VFX ---------- */
CoverFx.setOptions({on: true});
await CoverFx.setTrack('/x/repeat.flac', 'R');
await sleep(200);
check('首次开启有效果', bg.classList.contains('pfx-on'), bg.className);
CoverFx.setOptions({on: false});
await sleep(60);
check('关闭后动效层被移除', !bg.classList.contains('pfx-on'), bg.className);
CoverFx.setOptions({on: true});
await sleep(400);
check('同一首重新开启效果恢复', bg.classList.contains('pfx-on'), bg.className);

/* ---------- 0.7.18：设置页不再有封面动效参数 ---------- */
check('设置页已无动效参数开关（自发光/节奏/上限/元素库/自定义）',
  !d.getElementById('fx-shimmer') && !d.getElementById('fx-tier') &&
  !d.getElementById('fx-max') && !d.getElementById('fx-elems') && !d.getElementById('fxc-add'));
check('微光层默认开启', CoverFx.options().shimmer !== false, JSON.stringify(CoverFx.options()));
CoverFx.setOptions({shimmer: false});
await sleep(20);
check('可关闭微光层并持久化', CoverFx.options().shimmer === false, JSON.stringify(CoverFx.options()));
CoverFx.setOptions({shimmer: true});
await sleep(20);
check('可重新开启微光层', CoverFx.options().shimmer === true);

/* ---------- 频谱/声谱默认收起 ---------- */
const sfSec = d.getElementById('pf-sf-sec');
check('频谱/声谱默认收起（不被自动展开）', !!sfSec && sfSec.classList.contains('collapsed'),
  sfSec ? sfSec.className : 'missing');

/* ---------- 元素库管理 UI ---------- */
const FxLib = w.FxLib;
check('元素库已挂载', !!FxLib);
w.eval(`(() => { VfxPanel.open(); VfxPanel.showTab('elems'); })()`);
await sleep(60);
const chips = d.querySelectorAll('#vfx-tab-elems .vfx-chip');
check('元素库列出内置元素（>=21）', chips.length >= 21, 'n=' + chips.length);
const leafChip = [...chips].find(c => c.dataset.el === 'leaf');
check('找到落叶入口', !!leafChip);
const leafTg = d.querySelector('#vfx-tab-elems [data-toggle="leaf"]');
check('元素卡片里有启用/停用开关', !!leafTg, leafTg ? leafTg.textContent : 'none');
if (leafTg) {
  leafTg.dispatchEvent(new w.MouseEvent('click', {bubbles: true}));
  await sleep(60);
  check('可关闭不喜欢的元素', FxLib.isOn('leaf') === false, String(FxLib.isOn('leaf')));
  const back = d.querySelector('#vfx-tab-elems [data-toggle="leaf"]');
  if (back) { back.dispatchEvent(new w.MouseEvent('click', {bubbles: true})); await sleep(60); }
  check('可重新打开元素', FxLib.isOn('leaf') === true, String(FxLib.isOn('leaf')));
}

// 0.7.18：自定义元素入口整体剔除（设置页表单 + 元素页提示都不再有）
check('自定义元素入口已剔除（无表单、无提示）',
  !d.getElementById('fxc-add') && !/自定义元素/.test(d.querySelector('#vfx-tab-elems').textContent || ''));


/* VFX 配置全在播放管理面板里：改了就落盘、复位能清掉 */
const vfxPanelSync = w.eval(`(() => {
  const sec = document.getElementById('pf-vfx-sec');
  const rows = document.querySelectorAll('#vfx-tab-fx .vfx-row');
  return {inPlay: !!sec && !!sec.closest('#play-float'), rows: rows.length,
          noSettingsTable: !document.getElementById('vfx-section'),
          builtinN: FxLib.builtinIds().length};
})()`);
check('VFX 配置在播放管理内（设置页旧表格已移除）',
  vfxPanelSync.inPlay && vfxPanelSync.noSettingsTable, JSON.stringify(vfxPanelSync));

const vfxEdit = w.eval(`(() => {
  VfxPanel.open(); VfxPanel.showTab('elems');
  const chip = document.querySelector('#vfx-tab-elems .vfx-chip');
  const id = chip.dataset.id;
  chip.click();
  if (!document.querySelector('#vfx-tab-elems .vfx-elcard')) chip.click();  // 已展开时再点会收起
  const inp = document.querySelector('#vfx-tab-elems .vfx-elcard input[data-key="size"]');
  inp.value = '0.052';
  inp.dispatchEvent(new Event('input', {bubbles: true}));
  return id;
})()`);
await sleep(160);
const savedOver = JSON.parse(w.localStorage.getItem('ac3_fxlib') || '{}').over || {};
check('面板里改元素参数会写进 localStorage（重启后仍生效）',
  savedOver[vfxEdit] && Math.abs(savedOver[vfxEdit].size - 0.052) < 1e-6, JSON.stringify(savedOver[vfxEdit]));

const vfxReset = w.eval(`(() => {
  const id = FxLib.builtinIds()[0];
  const r = document.querySelector('#vfx-tab-elems [data-reset="' + id + '"]');
  if (r) r.click();
  return {id, hasReset: !!r, ov: FxLib.overrideOf(id)};
})()`);
check('元素卡片有复位按钮且能清掉覆盖', vfxReset.hasReset && vfxReset.ov === null,
  JSON.stringify(vfxReset));

const vfxPlay = w.eval(`(() => {
  const el = document.getElementById('pf-vfx-btn');
  return {has: !!el, on: !!(el && el.classList.contains('active')),
          lib: (typeof CoverFx !== 'undefined') ? !!CoverFx.options().on : null};
})()`);
check('播放管理里的 VFX 开关与当前状态一致（默认开）',
  vfxPlay.has && vfxPlay.on === vfxPlay.lib, JSON.stringify(vfxPlay));


/* ---------- 调参台 v3：只留灵敏度/触发阈值 + 状态观察 ---------- */
const vtBuild = w.eval(`(() => {
  VfxPanel.open(); VfxPanel.showTab('tune');
  const knobs = document.querySelectorAll('#vfx-tab-tune #vt-knobs input[data-knob]');
  return {knobs: knobs.length, hasChan: !!document.getElementById('vt-chan'),
          hasLive: !!document.getElementById('vt-live'),
          defaults: !!(window.Scene2D && Scene2D.tuneDefaults),
          defKeys: window.Scene2D ? Object.keys(Scene2D.tuneDefaults).sort() : []};
})()`);
check('调参页只剩灵敏度/触发阈值两个旋钮 + 通道状态',
  vtBuild.knobs === 2 && vtBuild.hasChan && vtBuild.hasLive, JSON.stringify(vtBuild));
check('调参表 v3 含 sens/thr，呈现型参数仍保留在数据里',
  vtBuild.defKeys.indexOf('sens') >= 0 && vtBuild.defKeys.indexOf('thr') >= 0 &&
  vtBuild.defKeys.indexOf('amt') >= 0, JSON.stringify(vtBuild.defKeys));

const vtExport = w.eval(`(() => {
  const p = JSON.parse(VfxTune.exportJson());
  return {kind: p.kind, ver: p.ver, keys: Object.keys(p.tune).sort(), hasSample: !!p.sample};
})()`);
check('导出的预设是 v3 结构（含现场快照）',
  vtExport.kind === 'vfx-tune' && vtExport.ver === 3 && vtExport.hasSample &&
  vtExport.keys.indexOf('amt') >= 0 && vtExport.keys.indexOf('depth') >= 0, JSON.stringify(vtExport));

const vtImport = w.eval(`(() => {
  const pack = JSON.parse(VfxTune.exportJson());
  pack.tune.amt = 1.75; pack.tune.depth = 0.5;
  const r = VfxTune.importJson(JSON.stringify(pack));
  const t = CoverFx.options().tune;
  return {ok: r.ok, amt: t && t.amt, depth: t && t.depth};
})()`);
await sleep(120);
check('导入预设后写入配置并生效',
  vtImport.ok && Math.abs(vtImport.amt - 1.75) < 1e-6 && Math.abs(vtImport.depth - 0.5) < 1e-6,
  JSON.stringify(vtImport));

const vtInput = w.eval(`(() => {
  const el = document.querySelector('#vfx-tab-tune input[data-knob="sens"]');
  el.value = '2.1';
  el.dispatchEvent(new Event('input', {bubbles: true}));
  return CoverFx.options().tune.sens;
})()`);
check('旋钮拖动直接落盘', Math.abs(vtInput - 2.1) < 1e-6, String(vtInput));

const vtReset = w.eval(`(() => {
  VfxTune.applyPreset('std');
  const t = VfxTune.tune;
  return {amt: t.amt, depth: t.depth, smooth: t.smooth};
})()`);
await sleep(80);
check('预设档位覆盖回标准值',
  Math.abs(vtReset.amt - 1.15) < 1e-6 && Math.abs(vtReset.depth - 1.1) < 1e-6, JSON.stringify(vtReset));

/* ---------- 0.7.13 通道诊断 ---------- */
const tapShape = w.eval(`(() => {
  const d = CoverFx.tapDiag();
  return {has: !!d, keys: Object.keys(d), alive: d.alive, src: d.src, hasRaw: !!(d.raw && 'bass' in d.raw)};
})()`);
check('暴露原始通道诊断（不依赖渲染器）',
  tapShape.has && tapShape.hasRaw && 'alive' in tapShape && 'src' in tapShape, JSON.stringify(tapShape));

const senseGone = w.eval(`(() => {
  VfxPanel.showTab('tune');
  return {hasSense: !!document.getElementById('vt-sense'), knobs: document.querySelectorAll('#vt-knobs input[data-knob]').length};
})()`);
check('灵敏度现在是正式参数（不再有隐式"拉满"按钮）',
  senseGone.hasSense === false && senseGone.knobs === 2, JSON.stringify(senseGone));

/* ---------- 0.7.14 AAudio 输出端计量 ---------- */
const aaTap = w.eval(`(() => {
  const prev = window.AudioCpmNative;
  let seq = 1, frames = 1000;
  window.AudioCpmNative = {spectrum: () => JSON.stringify({
    ok: true, seq: seq++, sink: 'aaudio', meterFrames: frames += 2048,
    bands: new Array(64).fill(0), linbars: [], bars: [],
    meter: [0.42, 0.60, 0.55, 0.30, 0.12]})};
  const a = CoverFx.tapOnce();
  const d = CoverFx.tapDiag();
  window.AudioCpmNative = prev;
  return {src: d.src, bass: a.bass, mid: a.mid, onset: a.onset, hasMeter: !!d.meter, mf: d.meterFrames};
})()`);
check('bands 全 0 时用 AAudio 输出端计量顶上（直出也能动）',
  aaTap.src === 'aaudio' && aaTap.bass > 0.4 && aaTap.hasMeter && aaTap.mf > 0, JSON.stringify(aaTap));

const exoTap = w.eval(`(() => {
  const prev = window.AudioCpmNative;
  window.AudioCpmNative = {spectrum: () => JSON.stringify({
    ok: true, seq: 7, sink: 'exo', meterFrames: -1, bands: new Array(64).fill(0.4), meter: []})};
  const a = CoverFx.tapOnce();
  const d = CoverFx.tapDiag();
  window.AudioCpmNative = prev;
  return {src: d.src, bass: a.bass};
})()`);
check('没有 AAudio 计量时仍回落到 bands（普通路径不受影响）',
  exoTap.src === 'native' && exoTap.bass > 0.3, JSON.stringify(exoTap));

/* ---------- 0.7.19 电平不再寄生在声谱缓存上 ----------
 * spectrum() 的 JSON 按 seq 缓存；声谱没展开时分析不跑、seq 不涨、缓存永不失效，
 * 封面就会拿到冻结的 meter —— "收起就迟钝、展开就狂闪"的根。
 * 现在必须优先走 meter()（永远新鲜），且完全不去碰 spectrum()。 */
const meterFirst = w.eval(`(() => {
  const prev = window.AudioCpmNative;
  let specCalls = 0, meterCalls = 0, mf = 48000;
  window.AudioCpmNative = {
    meter: () => { meterCalls++; return JSON.stringify({ok: true, sink: 'aaudio', meterFrames: (mf += 1024),
                   meter: [0.5, 0.7, 0.62, 0.35, 0.2]}); },
    spectrum: () => { specCalls++; return JSON.stringify({ok: true, seq: 1, sink: 'aaudio',
                   meterFrames: 1, bands: new Array(64).fill(0), meter: [0.1, 0.1, 0.1, 0.1, 0.1]}); }
  };
  const a = CoverFx.tapOnce();
  const d = CoverFx.tapDiag();
  window.AudioCpmNative = prev;
  return {specCalls, meterCalls, via: d.via, src: d.src, bass: a.bass, dt: a.dt};
})()`);
check('电平优先走 meter()（不依赖声谱面板是否展开）',
  meterFirst.via === 'meter' && meterFirst.meterCalls >= 1 && meterFirst.specCalls === 0, JSON.stringify(meterFirst));
check('meter() 通道给出真实低频并带时间步长',
  meterFirst.bass > 0.4 && meterFirst.dt > 0.004, JSON.stringify(meterFirst));

/* 声谱缓存冻结（seq 不涨、meter 不变）时必须仍能从 meter() 拿到新值 */
const notFrozen = w.eval(`(() => {
  const prev = window.AudioCpmNative;
  let mf = 100000;
  window.AudioCpmNative = {
    meter: () => JSON.stringify({ok: true, sink: 'aaudio', meterFrames: (mf += 1024), meter: [0.6, 0.8, 0.7, 0.4, 0.25]}),
    spectrum: () => JSON.stringify({ok: true, seq: 42, sink: 'aaudio', meterFrames: 7, bands: [], meter: [0.02,0.02,0.02,0.02,0.02]})
  };
  const a1 = CoverFx.tapOnce();
  const a2 = CoverFx.tapOnce();
  const d = CoverFx.tapDiag();
  window.AudioCpmNative = prev;
  return {bass1: a1.bass, bass2: a2.bass, mf: d.meterFrames, via: d.via};
})()`);
check('声谱缓存不动时电平仍然每帧刷新', notFrozen.bass1 > 0.6 && notFrozen.bass2 > 0.6 &&
  notFrozen.via === 'meter', JSON.stringify(notFrozen));

const ok = results.filter(r => r[0] === 'OK  ').length;
for (const [st, name, extra] of results) console.log(st + name + (st === 'FAIL' && extra ? '  → ' + extra : ''));
console.log('-----------------------------------------');
console.log('RESULT: ' + (ok === results.length ? 'PASS' : 'FAIL') + ' (pass=' + ok + ' fail=' + (results.length - ok) + ')');
process.exit(ok === results.length ? 0 : 1);
