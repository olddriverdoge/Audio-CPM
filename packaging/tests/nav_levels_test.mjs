/* 三档返回契约验收（jsdom，不依赖后端服务）
 *   node nav_levels_test.mjs
 *
 * 覆盖：
 *  1) 档位按"当前还能退多少"动态生成（组件内 / 退出组件 / 退出 App）
 *  2) 栈顶组件优先：曲库开着时按返回不会去退底层文件浏览的目录
 *  3) 系统返回键逐档消费：back → exit → 0（该退出了）
 *  4) 手势按位移进档，跨档震动，回滑降档再震，松手执行所在档
 *  5) 手势未过档位阈值时松手只取消，不执行任何动作
 *  6) 退出组件档的门槛高于返回档（轻滑不会误关浮窗）
 */
import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';

const results = [];
const check = (name, ok, extra = '') => results.push([ok ? 'OK  ' : 'FAIL', name, extra]);

const ROOT = new URL('../../frontend/js/', import.meta.url);
const navSrc = readFileSync(new URL('nav.js', ROOT), 'utf8');
const swipeSrc = readFileSync(new URL('swipeback.js', ROOT), 'utf8');

const dom = new JSDOM(`<!doctype html><html><body>
  <div id="lib" style="z-index:30"></div>
  <div id="play" style="z-index:40"></div>
  <div id="list" style="width:600px"></div>
</body></html>`, {runScripts: 'dangerously', pretendToBeVisual: true});
const w = dom.window, d = w.document;

const vib = [];
w.AudioCpmHost = {haptic: ms => vib.push(ms), finishApp: () => { w.__finished = (w.__finished || 0) + 1; }};
w.eval(navSrc + '\nwindow.NavHub = NavHub;');
w.eval(swipeSrc + '\nwindow.SwipeBack = SwipeBack;');
const NavHub = w.NavHub;
const SwipeBack = w.SwipeBack;

const bd = {back: 0, can: true, label: '返回上级'};
const lib = {back: 0, exit: 0, can: true, label: '返回分组'};
const play = {back: 0, exit: 0, can: false};

NavHub.register({name: 'browse', el: d.body, priority: 0, label: () => bd.label,
  canBack: () => bd.can, back: () => { bd.back++; }});
NavHub.register({name: 'library', el: d.getElementById('lib'), priority: 30, title: '曲库', exitLabel: '关闭曲库',
  label: () => lib.label,
  canBack: () => lib.can, back: () => { lib.back++; lib.can = false; },
  exit: () => { lib.exit++; hide(d.getElementById('lib')); }});
NavHub.register({name: 'play', el: d.getElementById('play'), priority: 40, title: '播放管理', exitLabel: '关闭播放管理',
  label: '返回上级',
  canBack: () => play.can, back: () => { play.back++; play.can = false; },
  exit: () => { play.exit++; }});

const hide = el => el.classList.add('hidden');
hide(d.getElementById('lib'));
hide(d.getElementById('play'));

/* 1) 没有浮窗，文件浏览在子目录 */
let lv = NavHub.levels();
check('无浮窗 → 两档', lv.length === 2, lv.map(x => x.label).join('/'));
check('档1=返回上级', lv[0].key === 'back' && lv[0].label === '返回上级', lv[0] && lv[0].label);
check('档2=退出', lv[1].key === 'app' && lv[1].label === '退出');

/* 2) 曲库组内：三档 */
d.getElementById('lib').classList.remove('hidden');
lib.can = true;
lv = NavHub.levels();
check('曲库组内 → 三档', lv.length === 3, lv.map(x => x.label).join('/'));
check('档位文案正确', lv[0].label === '返回分组' && lv[1].label === '关闭曲库' && lv[2].label === '退出',
  lv.map(x => x.label).join('/'));

/* 3) 栈顶优先：曲库搜索层不可退时，不应该去退底层的文件浏览目录 */
lib.can = false;
lv = NavHub.levels();
check('曲库搜索层 → 两档（关闭/退出）', lv.length === 2 && lv[0].key === 'exit', lv.map(x => x.key).join(','));
check('栈顶不可退时不越级返回', lv[0].label === '关闭曲库');

/* 4) 系统返回键逐档消费 */
d.getElementById('lib').classList.remove('hidden');
lib.can = true; lib.back = 0; lib.exit = 0; bd.back = 0; bd.can = false;
check('step 第一次 = 1（组件内返回）', String(NavHub.step()) === '1' && lib.back === 1, String(lib.back));
check('step 第二次 = 1（关闭组件）', String(NavHub.step()) === '1' && lib.exit === 1, String(lib.exit));
check('step 第三次 = 0（该退出了）', String(NavHub.step()) === '0');
bd.can = true;

/* 5) 手势：三档阈值 / 跨档震动 / 松手执行所在档 */
const listEl = d.getElementById('list');
SwipeBack.bind(listEl, {levels: () => NavHub.levels()});
let pid = 1;
function pev(type, x, y) {
  const e = new w.MouseEvent(type, {bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0});
  Object.defineProperty(e, 'pointerId', {value: pid});
  Object.defineProperty(e, 'pointerType', {value: 'touch'});
  return e;
}
function moveTo(x, y = 300) { listEl.dispatchEvent(pev('pointermove', x, y)); }

/* 此时曲库已隐藏 → 档位只有 [返回上级, 退出]：返回档 108px、退出档 384px */
vib.length = 0;
pid++; listEl.dispatchEvent(pev('pointerdown', 50, 300));
moveTo(170);                                  // dx=120 > 108 → 档1
check('进档1震动一次', vib.length === 1, vib.join(','));
moveTo(210);                                  // dx=160 < 216 → 仍档1
check('同档不重复震动', vib.length === 1, vib.join(','));
moveTo(110);                                  // 回滑到 dx=60 → 档0，降档震动
check('回滑降档再震', vib.length === 2 && vib[vib.length - 1] === 8, vib.join(','));
listEl.dispatchEvent(pev('pointerup', 120, 300));
check('回到档0松手不执行', bd.back === 0, String(bd.back));

/* 松手在档1 → 执行返回（两档时 app 门槛 216，dx=150 仍属档1） */
bd.back = 0;
pid++; listEl.dispatchEvent(pev('pointerdown', 50, 300));
moveTo(200);
listEl.dispatchEvent(pev('pointerup', 200, 300));
check('松手在档1执行返回', bd.back === 1, String(bd.back));

/* 曲库打开且在组内：三档，滑到档2 松手 → 关闭曲库 */
d.getElementById('lib').classList.remove('hidden');
lib.can = true; lib.back = 0; lib.exit = 0;
/* 600px 宽：back 108 / exit +168=276 / app +108=384 */
pid++; listEl.dispatchEvent(pev('pointerdown', 50, 300));
moveTo(380);                                  // dx=330 → 档2
listEl.dispatchEvent(pev('pointerup', 380, 300));
check('档2 松手关闭曲库', lib.exit === 1 && lib.back === 0, 'back=' + lib.back + ' exit=' + lib.exit);

/* 6) 轻滑（不到 exit 档）不会关掉浮窗 */
lib.can = false; lib.exit = 0;
pid++; listEl.dispatchEvent(pev('pointerdown', 50, 300));
moveTo(190);                                  // dx=140 < exit 门槛 168
listEl.dispatchEvent(pev('pointerup', 190, 300));
check('搜索层轻滑不误关浮窗', lib.exit === 0, 'exit=' + lib.exit);

const ok = results.filter(r => r[0] === 'OK  ').length;
for (const [st, name, extra] of results) console.log(st + name + (st === 'FAIL' && extra ? '  → ' + extra : ''));
console.log('-----------------------------------------');
console.log('RESULT: ' + (ok === results.length ? 'PASS' : 'FAIL') + ' (pass=' + ok + ' fail=' + (results.length - ok) + ')');
process.exit(ok === results.length ? 0 : 1);
