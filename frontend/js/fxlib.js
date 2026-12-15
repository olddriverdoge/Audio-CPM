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
    ripple: {label: '涟漪', motion: 'drift'},
    ash: {label: '灰烬', motion: 'fall'},
    seed: {label: '种子', motion: 'fall'},
    sakura: {label: '樱花', motion: 'fall'},
    spore: {label: '孢子', motion: 'rise'},
    plankton: {label: '浮游', motion: 'drift'},
    streak: {label: '光条', motion: 'fly'},
    bead: {label: '露珠', motion: 'fall'},
    wisp: {label: '烟丝', motion: 'rise'}
  };

  var SCENES = ['forest', 'water', 'sky', 'night', 'fire', 'character', 'minimal'];

  /* 元素语义关系表：不再"只属于某一个场景"，而是一组偏好标签 + 色温 + 动态能量。
     排序时按 场景命中 / 色温接近 / 能量接近 / 标题避让 四项打分，
     外部还可以用 FxLib.setRanker(fn) 换成小模型的打分（覆盖这套启发式）。 */
  var REL = {
    leaf: {tags: ['forest', 'bloom'], tone: 'warm', energy: 0.35},
    petal: {tags: ['bloom', 'forest'], tone: 'warm', energy: 0.40},
    feather: {tags: ['sky', 'bloom'], tone: 'neutral', energy: 0.25},
    dandelion: {tags: ['sky', 'forest'], tone: 'neutral', energy: 0.30},
    pollen: {tags: ['bloom', 'forest'], tone: 'warm', energy: 0.55},
    dust: {tags: ['night', 'minimal'], tone: 'neutral', energy: 0.15},
    ember: {tags: ['fire', 'night'], tone: 'warm', energy: 0.70},
    spark: {tags: ['fire', 'night'], tone: 'warm', energy: 0.85},
    bubble: {tags: ['water'], tone: 'cool', energy: 0.45},
    smoke: {tags: ['fire', 'night'], tone: 'neutral', energy: 0.25},
    mist: {tags: ['water', 'forest', 'sky'], tone: 'cool', energy: 0.10},
    snow: {tags: ['sky', 'night'], tone: 'cool', energy: 0.30},
    rain: {tags: ['water', 'night'], tone: 'cool', energy: 0.80},
    bird: {tags: ['sky', 'character'], tone: 'neutral', energy: 0.60},
    butterfly: {tags: ['forest', 'bloom'], tone: 'warm', energy: 0.50},
    moth: {tags: ['night', 'water'], tone: 'warm', energy: 0.45},
    star: {tags: ['night', 'sky'], tone: 'cool', energy: 0.10},
    firefly: {tags: ['forest', 'night'], tone: 'warm', energy: 0.40},
    filament: {tags: ['character', 'night'], tone: 'cool', energy: 0.20},
    foam: {tags: ['water'], tone: 'cool', energy: 0.35},
    ripple: {tags: ['water'], tone: 'cool', energy: 0.15},
    ash: {tags: ['fire', 'character', 'bloom'], tone: 'neutral', energy: 0.45},
    seed: {tags: ['sky', 'bloom', 'forest'], tone: 'neutral', energy: 0.35},
    sakura: {tags: ['bloom', 'forest'], tone: 'warm', energy: 0.50},
    spore: {tags: ['night', 'bloom', 'water'], tone: 'cool', energy: 0.35},
    plankton: {tags: ['water', 'night', 'minimal'], tone: 'cool', energy: 0.20},
    streak: {tags: ['sky', 'minimal', 'character'], tone: 'neutral', energy: 0.65},
    bead: {tags: ['water', 'bloom'], tone: 'cool', energy: 0.25},
    wisp: {tags: ['fire', 'sky', 'night'], tone: 'neutral', energy: 0.20}
  };
  var TONE_OF = {forest: 'warm', bloom: 'warm', fire: 'warm', water: 'cool', night: 'cool', sky: 'neutral', character: 'neutral', minimal: 'neutral'};
  var ENERGY_OF = {forest: 0.35, bloom: 0.45, fire: 0.80, water: 0.40, night: 0.25, sky: 0.50, character: 0.45, minimal: 0.30};
  var ranker = null;

  var state = load();

  function load() {
    var o = {disabled: [], custom: [], over: {}};
    try {
      var raw = JSON.parse(localStorage.getItem(KEY) || '{}');
      if (raw && typeof raw === 'object') {
        if (Array.isArray(raw.disabled)) o.disabled = raw.disabled.filter(function (x) { return typeof x === 'string'; });
        if (Array.isArray(raw.custom)) o.custom = raw.custom.filter(function (x) { return x && x.id && x.shape; });
        if (raw.over && typeof raw.over === 'object') o.over = raw.over;
      }
    } catch (_) {}
    return o;
  }
  function save() {
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (_) {}
    try { document.dispatchEvent(new CustomEvent('ac2:fxlib', {detail: snapshot()})); } catch (_) {}
  }
  function snapshot() {
    return {disabled: state.disabled.slice(), custom: JSON.parse(JSON.stringify(state.custom)),
            over: JSON.parse(JSON.stringify(state.over))};
  }

  /* 参数覆盖：VFX 管理里改的尺寸/数量/透明度/寿命，落到实际层上 */
  var OVER_KEYS = {size: [0.008, 0.075], count: [4, 48], alpha: [0.15, 1], life: [4, 30]};
  function overrideOf(id) { return state.over[id] || null; }
  function setParam(id, key, val) {
    if (!OVER_KEYS[key]) return null;
    var r = OVER_KEYS[key], v = Number(val);
    if (!isFinite(v)) return null;
    v = Math.max(r[0], Math.min(r[1], v));
    state.over[id] = Object.assign({}, state.over[id] || {});
    state.over[id][key] = (key === 'count') ? Math.round(v) : Math.round(v * 1000) / 1000;
    save();
    return state.over[id];
  }
  function resetParam(id) {
    delete state.over[id];
    save();
  }
  function relOf(id) { return REL[id] || {tags: [], tone: 'neutral', energy: 0.4}; }
  /* 语义排序：返回 [{id, score, why}]，分数越高越该出现在这个场景 */
  function rankFor(tag, ctx) {
    ctx = ctx || {};
    var tone = ctx.tone || TONE_OF[tag] || 'neutral';
    var energy = (ctx.energy === undefined) ? (ENERGY_OF[tag] === undefined ? 0.4 : ENERGY_OF[tag]) : ctx.energy;
    var hasText = !!ctx.textBoxes;
    var out = Object.keys(BUILTIN).map(function (id) {
      var R = relOf(id), why = [], sc = 0;
      if (R.tags.indexOf(tag) >= 0) { sc += 0.50; why.push('场景匹配 ' + tag); }
      if (R.tone === tone) { sc += 0.18; why.push('色温一致'); }
      else if (R.tone !== 'neutral' && tone !== 'neutral') { sc -= 0.08; }
      var de = Math.abs(R.energy - energy);
      sc += 0.22 * (1 - Math.min(1, de));
      why.push('能量' + R.energy.toFixed(2) + '/场景' + energy.toFixed(2));
      if (hasText && (id === 'streak' || id === 'seed' || id === 'bird')) { sc += 0.06; why.push('避开标题区'); }
      if (!isOn(id)) sc = -1;
      return {id: id, score: Math.round(sc * 1000) / 1000, why: why.join('、')};
    });
    if (typeof ranker === 'function') {
      try {
        var ext = ranker(tag, out.map(function (o) { return o.id; }), ctx) || [];
        var map = {};
        ext.forEach(function (e) { if (e && e.id) map[e.id] = e; });
        out = out.map(function (o) {
          var e = map[o.id];
          if (!e) return o;
          var sc2 = (e.score === undefined) ? o.score : Number(e.score);
          return {id: o.id, score: Math.round(sc2 * 1000) / 1000,
                  why: (e.why || o.why) + '（模型）'};
        });
      } catch (_) {}
    }
    out.sort(function (a, b) { return b.score - a.score; });
    return out;
  }

  /* 给 buildLayers 用：按语义分从池里"加权随机"挑 k 个。
   * 为什么不直接取 top-k：top-k 是确定的，同一场景的每张封面都会抽到同一批元素，
   * 于是"换了封面还是那几种东西在飘"。这里保留语义分做主权重，再叠 seed 随机，
   * 并对运动方式去重（避免一次全是下落），既相关又有变化。 */
  function pickPool(pool, tag, seed, k) {
    if (!pool || !pool.length) return [];
    var ranked = rankFor(tag, {});
    var rank = {};
    ranked.forEach(function (r, i) { rank[r.id] = 1 - i / Math.max(1, ranked.length); });
    var rnd = mulberry((seed || 1) >>> 0);
    var cand = pool.filter(function (p) { return p && p.element && isOn(p.element); })
      .map(function (p) {
        var base = rank[p.element] === undefined ? 0.12 : rank[p.element];
        var w = Math.pow(Math.max(0.05, base), 1.5) * (0.35 + 1.9 * rnd());
        return {p: p, w: w};
      });
    var out = [];
    var want = Math.max(0, k);
    // 运动方式去重：同一种轨迹最多占一半名额（至少留一个空位给别的轨迹）
    var motionCap = Math.max(1, Math.ceil(want / 2));
    while (out.length < want && cand.length) {
      var tot = 0, i;
      for (i = 0; i < cand.length; i++) tot += cand[i].w;
      var t = rnd() * tot, acc = 0, chosen = cand.length - 1;
      for (i = 0; i < cand.length; i++) { acc += cand[i].w; if (acc >= t) { chosen = i; break; } }
      var pick = cand.splice(chosen, 1)[0];
      var mv = (BUILTIN[pick.p.element] || {}).motion || '';
      var same = out.filter(function (o) {
        return ((BUILTIN[o.element] || {}).motion || '') === mv;
      }).length;
      if (same >= motionCap && cand.length) { cand.push(pick); pick.w *= 0.25; continue; }
      out.push(pick.p);
    }
    return out;
  }

  function mulberry(a) {
    return function () {
      a |= 0; a = a + 0x6D2B79F5 | 0;
      var t = Math.imul(a ^ a >>> 15, 1 | a);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
  }

  function bindingInfo(id, tag) {
    var R = relOf(id);
    var ranked = rankFor(tag || 'minimal', {});
    var pos = -1;
    ranked.forEach(function (r, i) { if (r.id === id) pos = i + 1; });
    return {id: id, tags: R.tags, tone: R.tone, energy: R.energy,
            rank: pos, of: ranked.length, enabled: isOn(id),
            inScene: R.tags.indexOf(tag) >= 0};
  }

  function setRanker(fn) { ranker = (typeof fn === 'function') ? fn : null; }

  function enabledIds() {
    return Object.keys(BUILTIN).filter(function (id) { return isOn(id); });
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
        size_depth: Math.max(0.006, c.size * 0.45),
        life: 8 + 5 * h,
        sway: 0.05 + 0.04 * h,
        alpha: 0.80 + 0.15 * h,
        alpha_far: 0.46,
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
      // 池里抽出来的候选有时没带 type，只带 element/motion；按元素层处理，别跳过覆盖与启停
      if (!L || (L.type && L.type !== 'particle')) { out.push(L); return; }
      if (!L.element) { out.push(L); return; }
      if (!isOn(L.element)) return;
      // 用户在本模块里调过的参数，按元素 id 覆盖到层上（自定义元素按自己的 id）
      var key = L.custom ? ('c:' + (L.cid || '')) : L.element;
      var ov = L.custom ? null : state.over[L.element];
      if (ov) {
        L.params = L.params || {};
        if (ov.size !== undefined) L.params.size = ov.size;
        if (ov.count !== undefined) L.count = ov.count;
        if (ov.alpha !== undefined) { L.params.alpha = ov.alpha; L.params.alpha_far = Math.min(ov.alpha, 0.46); }
        if (ov.life !== undefined) L.params.life = ov.life;
      }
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
      if (k > 0 && hash((seed || 0) + i * 977) > 0.72) continue;
      var cl = toLayer(c, seed || 0, i);
      cl.cid = c.id;
      var co = state.over['c:' + c.id];
      if (co) {
        if (co.size !== undefined) cl.params.size = co.size;
        if (co.count !== undefined) cl.count = co.count;
        if (co.alpha !== undefined) cl.params.alpha = co.alpha;
        if (co.life !== undefined) cl.params.life = co.life;
      }
      out.push(cl);
      k++;
    }

    /* 小集合兜底：用户把元素库精简到 5 个以内时，认为这是"我就要这几个"。
       此时把还没出现的启用元素补进来（最多 2 条），否则会出现
       "只留了落叶，但这个场景的池里本来就没有落叶 → 永远看不到"的情况。 */
    var on = enabledIds();
    if (on.length > 0 && on.length <= 5) {
      var present = {};
      out.forEach(function (L) { if (L && L.type === 'particle' && !L.custom) present[L.element] = 1; });
      var add = 0;
      for (var j = 0; j < on.length && add < 2; j++) {
        var id = on[j];
        if (present[id]) continue;
        if (add > 0 && hash((seed || 0) + j * 613) > 0.55) continue;
        var b = BUILTIN[id];
        var h = hash((seed || 0) + id.length * 71 + j * 13);
        var ov2 = state.over[id] || {};
        out.push({
          id: 'fb_' + id + '_' + j, type: 'particle', element: id,
          motion: b.motion, region: [0.02, 0.02, 0.98, 0.98], audio: 'mid',
          color: [1, 1, 1], params: {
            size: ov2.size !== undefined ? ov2.size : 0.030 + 0.006 * h,
            size_depth: Math.max(0.006, (ov2.size !== undefined ? ov2.size : 0.030) * 0.45),
            life: ov2.life !== undefined ? ov2.life : 9 + 4 * h,
            sway: 0.06, spin: b.motion === 'fall' ? 1.2 : 0, alpha: ov2.alpha !== undefined ? ov2.alpha : 0.86,
            alpha_far: 0.46
          },
          count: ov2.count !== undefined ? ov2.count : 16 + Math.round(6 * h),
          bindings: {}
        });
        add++;
      }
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
    enabledIds: enabledIds, overrideOf: overrideOf, setParam: setParam, resetParam: resetParam,
    rankFor: rankFor, pickPool: pickPool, bindingInfo: bindingInfo, setRanker: setRanker, REL: REL,
    OVER_KEYS: OVER_KEYS,
    get custom() { return JSON.parse(JSON.stringify(state.custom)); },
    get disabled() { return state.disabled.slice(); },
    get overrides() { return JSON.parse(JSON.stringify(state.over)); },
    snapshot: snapshot
  };
})(typeof window !== 'undefined' ? window : globalThis);
