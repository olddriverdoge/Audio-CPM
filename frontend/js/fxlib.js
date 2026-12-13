/* FxLib — 封面动效的元素库管理（启用/停用 + 自定义元素）
 *
 * 设计要点：
 *   1) 内置元素来自渲染器的形状表（21 种），用户可逐项关闭；
 *   2) 自定义元素不是"上传图片"，而是从已有形状 + 轨迹 + 颜色 + 适用场景组合出一条规则，
 *      这样它和内置元素走同一条链路（scene.json → buildLayers → 渲染器），不需要额外引擎；
 *   3) 选型对模型/规则引擎都可见：buildLayers 会把自定义元素并入候选池，
 *      按 seed 与场景 tag 参与抽取，用户点"立刻试一下"即可看到是否被选中。
 */
(function (root) {
  'use strict';

  var KEY = 'ac3_fxlib';

  var BUILTIN = {
    leaf: {label: '落叶', motion: 'fall'},
    petal: {label: '花瓣', motion: 'fall'},
    feather: {label: '羽毛', motion: 'fall'},
    dandelion: {label: '蒲公英', motion: 'rise'},
    pollen: {label: '花粉', motion: 'rise'},
    dust: {label: '尘埃', motion: 'drift'},
    ember: {label: '余烬', motion: 'rise'},
    spark: {label: '火星', motion: 'rise'},
    bubble: {label: '气泡', motion: 'rise'},
    smoke: {label: '烟', motion: 'rise'},
    mist: {label: '雾', motion: 'drift'},
    snow: {label: '雪', motion: 'fall'},
    rain: {label: '雨', motion: 'fall'},
    bird: {label: '飞鸟', motion: 'fly'},
    butterfly: {label: '蝴蝶', motion: 'fly'},
    moth: {label: '飞蛾', motion: 'wander'},
    star: {label: '星点', motion: 'wander'},
    firefly: {label: '萤火', motion: 'wander'},
    filament: {label: '电丝', motion: 'drift'},
    foam: {label: '水沫', motion: 'drift'},
    ripple: {label: '涟漪', motion: 'drift'}
  };

  var SCENES = ['forest', 'water', 'sky', 'night', 'fire', 'character', 'minimal'];

  var state = load();

  function load() {
    var o = {disabled: [], custom: []};
    try {
      var raw = JSON.parse(localStorage.getItem(KEY) || '{}');
      if (raw && typeof raw === 'object') {
        if (Array.isArray(raw.disabled)) o.disabled = raw.disabled.filter(function (x) { return typeof x === 'string'; });
        if (Array.isArray(raw.custom)) o.custom = raw.custom.filter(function (x) { return x && x.id && x.shape; });
      }
    } catch (_) {}
    return o;
  }
  function save() {
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (_) {}
    try { document.dispatchEvent(new CustomEvent('ac2:fxlib', {detail: snapshot()})); } catch (_) {}
  }
  function snapshot() {
    return {disabled: state.disabled.slice(), custom: JSON.parse(JSON.stringify(state.custom))};
  }

  function builtinIds() { return Object.keys(BUILTIN); }
  function labelOf(id) { return (BUILTIN[id] && BUILTIN[id].label) || id; }
  function isOn(id) { return state.disabled.indexOf(id) < 0; }
  function setOn(id, on) {
    var i = state.disabled.indexOf(id);
    if (on && i >= 0) state.disabled.splice(i, 1);
    if (!on && i < 0) state.disabled.push(id);
    save();
  }
  function customOn(c) { return state.disabled.indexOf('c:' + c.id) < 0; }

  function addCustom(def) {
    def = def || {};
    var shape = BUILTIN[def.shape] ? def.shape : 'petal';
    var motion = def.motion || BUILTIN[shape].motion;
    var c = {
      id: 'c' + Date.now().toString(36),
      name: String(def.name || labelOf(shape)).slice(0, 12),
      shape: shape,
      motion: motion,
      color: /^#[0-9a-fA-F]{6}$/.test(def.color || '') ? def.color : '#ffd9a0',
      scenes: (Array.isArray(def.scenes) && def.scenes.length) ? def.scenes.filter(function (t) { return SCENES.indexOf(t) >= 0; }) : ['any'],
      size: Math.max(0.012, Math.min(0.052, Number(def.size) || 0.032)),
      count: Math.max(6, Math.min(40, Number(def.count) || 16))
    };
    if (!c.scenes.length) c.scenes = ['any'];
    state.custom.push(c);
    save();
    return c;
  }
  function removeCustom(id) {
    state.custom = state.custom.filter(function (c) { return c.id !== id; });
    var i = state.disabled.indexOf('c:' + id);
    if (i >= 0) state.disabled.splice(i, 1);
    save();
  }
  function updateCustom(id, patch) {
    for (var i = 0; i < state.custom.length; i++) {
      if (state.custom[i].id === id) {
        state.custom[i] = Object.assign({}, state.custom[i], patch || {});
        save();
        return state.custom[i];
      }
    }
    return null;
  }

  function hexToRgb(h) {
    var m = /^#?([0-9a-f]{6})$/i.exec(String(h || ''));
    if (!m) return [1, 0.85, 0.6];
    var n = parseInt(m[1], 16);
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
  }

  /* 把一个元素定义变成 scene.json 的粒子层 */
  function toLayer(c, seed, idx) {
    var h = hash(seed + c.id.length * 131 + c.id.charCodeAt(2) * 7 + idx);
    return {
      id: 'cu_' + c.id + '_' + idx,
      type: 'particle',
      element: c.shape,
      custom: c.name,
      motion: c.motion,
      tint: c.color,
      color: hexToRgb(c.color),
      count: Math.round(c.count * (0.7 + 0.6 * h)),
      region: [0.02, 0.02, 0.98, 0.98],
      audio: 'mid',
      params: {
        size: Math.max(0.012, Math.min(0.052, c.size * (0.85 + 0.3 * h))),
        size_depth: Math.max(0.006, c.size * 0.5),
        life: 8 + 5 * h,
        sway: 0.05 + 0.04 * h,
        alpha: 0.80 + 0.15 * h,
        alpha_far: 0.30,
        spin: c.motion === 'fall' ? (h > 0.5 ? 1.2 : -1.2) : 0
      },
      bindings: {}
    };
  }

  function hash(x) {
    var v = Math.sin((Number(x) || 0) * 12.9898) * 43758.5453;
    return v - Math.floor(v);
  }

  /* 在 buildLayers 之后调用：剔除被关闭的元素，把自定义元素并入候选 */
  function apply(layers, tag, seed) {
    var out = [];
    (layers || []).forEach(function (L) {
      if (!L || L.type !== 'particle') { out.push(L); return; }
      if (!isOn(L.element)) return;
      out.push(L);
    });
    var t = tag || 'minimal';
    var used = {};
    out.forEach(function (L) { if (L && L.element) used[L.element + '|' + (L.custom || '')] = 1; });
    var mine = state.custom.filter(function (c) {
      return customOn(c) && (c.scenes.indexOf('any') >= 0 || c.scenes.indexOf(t) >= 0);
    });
    // 自定义元素本身也进候选：最多注入 2 条，且按 seed 有一定概率（保留"有时出现"的生命感）
    var k = 0;
    for (var i = 0; i < mine.length && k < 2; i++) {
      var c = mine[i];
      if (used[c.shape + '|' + c.name]) continue;
      if (hash((seed || 0) + i * 977) > 0.72) continue;
      out.push(toLayer(c, seed || 0, i));
      k++;
    }
    return out;
  }

  /* 给设置页：当前曲目/场景下会被选中的自定义元素（用于"立刻试一下"提示） */
  function candidatesFor(tag) {
    return state.custom.filter(function (c) {
      return customOn(c) && (c.scenes.indexOf('any') >= 0 || c.scenes.indexOf(tag || 'minimal') >= 0);
    }).map(function (c) { return {id: c.id, name: c.name, shape: c.shape, motion: c.motion}; });
  }

  root.FxLib = {
    BUILTIN: BUILTIN, SCENES: SCENES,
    builtinIds: builtinIds, labelOf: labelOf,
    isOn: isOn, setOn: setOn, customOn: customOn,
    addCustom: addCustom, removeCustom: removeCustom, updateCustom: updateCustom,
    apply: apply, candidatesFor: candidatesFor,
    get custom() { return JSON.parse(JSON.stringify(state.custom)); },
    get disabled() { return state.disabled.slice(); },
    snapshot: snapshot
  };
})(typeof window !== 'undefined' ? window : globalThis);
