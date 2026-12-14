# CoverFx 动态封面架构（0.7 设计稿）

> 状态：原型验证完成，待合并。撰写于 2026-12-13。
> 分支：`feat/0.6.0-coverfx` → 目标 `feat/0.7.0-scene`

---

## 0. 结论先行

1. **主体不做几何形变，只做纯光场**：不位移、不求法线、不做网格变形。光斑按低频亮度选择性提亮，边缘零鬼影。这条是硬约束，因为几何类方案连续三轮被判"不如不做"。
2. **元素走程序化库，不走贴图**：8 个原子（目标 20）× 行为算子，零资产体积，seed 派生变体天然不重复。
3. **合并几乎零成本**：去掉光流和深度依赖后，端内增量 < 60KB，无新增原生库、无模型、无网络。这是能进 APP 的前提。

---

## 1. 现状盘点

### 1.1 原型侧（`coverfx-preview/work`）

| 资产 | 体量 | 合并时 |
|---|---|---|
| `scene/render2.mjs`（渲染器） | 317 行 | 拆分，GLSL 与解算逻辑进前端 |
| `scene/schema.json`（场景契约） | 118 行 | 保留，升 v1.1 |
| `scene/elements.json`（元素库描述） | 87 行 | 保留，补 `anti` 字段 |
| `scene/scenes/*.json` | 4 份 | 作为 recipe 模板 |
| `flow/` + `flow2/`（DIS 光流） | 111 MB | **待定**，观感实验未收敛，暂不端内 |
| `img/`（封面 + mask） | 7.1 MB | 只留压缩 mask，约 120 KB |
| `sprites/` | 224 KB | **废弃**（已被程序化元素替代） |

### 1.2 APP 侧（现有 0.6.5）

| 模块 | 职责 | 合并后 |
|---|---|---|
| `backend/coverfx.py`（485 行） | 封面缓存、分类、参数下发、跳名单 | **保留骨架**，`mode/params` 升级为 `scene` |
| `backend/routers/coverfx_api.py`（63 行） | `/fx` `/stats` `/clear` `/skip` `/prune` | 保留，新增 `/fx/scene` |
| `frontend/js/coverfx.js`（276 行） | 应用 CSS 动效（`breath`/`drift`） | **替换**为 WebGL2 渲染 |
| `frontend/css/coverfx.css`（86 行） | CSS keyframes | 降级路径保留 |

**关键判断**：`coverfx.py` 的缓存与分类逻辑是资产，不能推倒；被否的是 `params → CSS` 这一段。

> 修正记录（2026-12-13）：深度图 + 法线重光照**不是被否决的方案**，只是当前版本因边缘鬼影暂时下线，尚未得出"不如不用"的结论，后续继续实验。DIS 光流、I2V 同样列为待定，不写死为废弃。唯一确定废弃的是 sprite 贴图。

---

## 2. 目标架构

```
┌─────────────────────────────────────────────────────────┐
│ L4 调度   playback_api / 切歌事件 / 空闲预生成 / 缓存     │
├─────────────────────────────────────────────────────────┤
│ L3 渲染   WebGL2: base pass + particle pass (前端)       │
│           ↑ 每帧消费 { t, bass, mid, high, onset }        │
├─────────────────────────────────────────────────────────┤
│ L2 场景   scene.json  (层 / 区域 / 绑定 / 参数)           │
│           ↑ 由 recipe 或模型生成                          │
├─────────────────────────────────────────────────────────┤
│ L1 分析   封面指纹 → 场景标签 → 文字框 → 亮度统计         │
│           (Python, 可缓存；不需要神经网络)                │
├─────────────────────────────────────────────────────────┤
│ L0 资产   elements.json (原子卡片) + 封面原图 + 文字框     │
└─────────────────────────────────────────────────────────┘
```

**分层原则**：L3 只认 `scene.json`，不认识"森林"或"海洋"。语义全部在 L1/L2 解决，渲染器保持纯数据驱动。

---

## 3. 数据契约

### 3.1 `scene.json` v1.1

```jsonc
{
  "v": "1.1",
  "canvas": [720, 720],
  "layers": [
    {
      "type": "base",
      "src": "cover.jpg",
      "text_boxes": [[0.48, 0.75, 0.94, 0.83]],   // 归一化，y 向下
      "params": { "spot_k": 3.0, "relight": 0.35 },
      "bindings": {                                 // 字符串表达式，编译期求值
        "light_x": "0.30*sin(t*0.13)+0.48",
        "relight": "0.30+0.26*a.mid",
        "spec_amt": "0.03+0.10*a.onset"
      }
    },
    {
      "type": "particle",
      "element": "leaf",                            // 引用元素库，不用 sprite
      "count": 42,
      "motion": "fall",
      "region": [0.0, 0.02, 0.62, 1.04],
      "color": [0.90, 0.82, 0.32],
      "params": { "size": 0.05, "life": 12, "spin": 1.5, "alpha": 0.88 },
      "bindings": { "alpha": "0.55 + 0.40*a.mid" }
    }
  ]
}
```

**契约约束**：
- `bindings` 只允许出现 `t`、`a.bass`、`a.mid`、`a.high`、`a.onset` 五个标识符，求值失败回落默认值。
- `region` 为出生区域；`fall` 的终点固定为画面下沿，避免"飘到一半消失"。
- `text_boxes` 内像素**硬锁原图**，不位移不调亮度。这是文字不撕裂的唯一正确解。

### 3.2 `elements.json` v1.1（新增字段标 ★）

```jsonc
{
  "leaf": {
    "tags": ["organic", "forest", "autumn"],
    "phys": "gravity+air-drag+tumble",
    "motions": ["fall", "drift"],
    "fits": ["forest", "garden"],
    "anti": ["space", "water"],          // ★ 负面约束，先过滤再排序
    "cost": "low",
    "params": { "size": [0.02, 0.08], "life": [8, 16], "count": [20, 60] },
    "defaults": { "size": 0.05, "aspect": 0.55, "alpha": 0.88 }
  }
}
```

### 3.3 `recipe.json`（新增，规则决策层）

```jsonc
{
  "forest": {
    "match": ["tree", "foliage", "green", "backlit"],
    "slots": [
      { "role": "foreground", "element": "leaf",     "count": "mid", "motion": "fall",   "audio": "mid" },
      { "role": "ambient",    "element": "firefly",  "count": "low", "motion": "wander", "audio": "high" },
      { "role": "atmosphere", "element": "mote",     "count": "mid", "motion": "rise",   "audio": "high" }
    ]
  }
}
```

`count` / `scale` 为离散档位（`low`/`mid`/`high`），映射到元素库的 `params` 区间中值。

---

## 4. 渲染管线

### 4.1 两个 pass

**base pass**（每帧 1 次全屏 quad）
```
c = texture(cover, vUv)                       // 不动 uv，零畸变
lowLum = textureLod(cover, vUv, 2.6).luma      // 低频亮度，非逐像素梯度
spot = exp(-dist(vUv, Lpos)² · k)              // 高斯光斑，Lpos 由 t 驱动
mask = (0.22 + 0.78·smoothstep(0.02, 0.78, lowLum)) · (1 - textMask)
c *= 1 + relight·spot·mask                     // 受光面提亮
c *= 1 - shadow·bass·(1-mask)                  // 暗部压缩
c += white·spec·spot·smoothstep(0.48, 0.95, lowLum)
c *= 1 + (glintH·high + glintO·onset)·smoothstep(0.50, 0.92, lowLum)
c = mix(c, cover, textMask)                    // 文字硬锁
```

**particle pass**（每层 1 次 draw call）
```
for i in 0..count:                             // GLSL 循环，参数编译期烘焙
  gait = (t + hash(i)·life) / life
  gen  = floor(gait);  age = fract(gait)       // 一生只走一次，不循环
  if age ∉ [0.02, 0.985]: continue
  seed = i + gen·97                            // 每代换种子，位置不重复
  pos  = motion(age, seed, region)
  q    = rot(vUv - pos) / size
  soft = 1.35/(H·size) · (1 + 2.4(1-dep))      // 像素感知柔边，远处更虚
  el   = eLeaf(q, seed, age, t, flip, soft)    // 程序化形态
  a    = el.a · window(length(q)) · lifeEnvelope(age) · (1 - textMask)
  cc   = el.rgb · ambientLight(te)             // 按落点亮度融合，不做暗块
  accum += cc · a
```

### 4.2 生命周期（用户硬性要求）

```
offset = hash(i·7.31) · life
generation = floor((t + offset) / life)
age = ((t + offset) % life) / life      // 0→1 单向
fadeIn  = min(1, age/0.16)
fadeOut = min(1, (1-age)/0.22)
env = fadeIn · fadeOut
```

每代种子不同，所以**同一个槽位不会出现同一片叶子**，视觉上不循环。

### 4.3 音频绑定

| 频段 | 驱动 | 依据 |
|---|---|---|
| bass 20–150Hz | 暗部压缩、光斑收缩 | 低频=质量/压迫 |
| mid 150–2k | 光斑强度、主体呼吸、元素密度 | 中频=主体 |
| high 2k–16k | 光斑边缘锐度、萤火亮度 | 高频=细节 |
| onset | 高光爆闪、元素瞬时增亮 | 打击点 |

---

## 5. 与现有模块的映射

| 现在 | 合并后 |
|---|---|
| `coverfx.ensure()` → `{mode, params}` | → `{mode, scene}`（`mode` 保留做 A/B 标记） |
| `coverfx.js` `applyCss(params)` | → `SceneRenderer.load(scene).start()` |
| `fx_get` 返回 `params` | 返回 `scene`（含 `text_boxes`） |
| `_classify()` 输出 `breath/drift/none` | 输出 `scene_tags` → 查 `recipe.json` |
| 缓存表 `cover_fx(hash, mode, params)` | 加列 `scene_json`，`effect_ver` 递增失效 |

**降级路径**：WebGL2 不可用 / `scene` 为空 → 回落现有 CSS 动效，行为不变。

---

## 6. 合并路线

### P0 契约固化（0.5 天）

- `scene/schema.json` 升 v1.1，`elements.json` 补 `anti`
- Python 侧加 `scene_schema.py`（校验 + 默认值填充）
- 交付：契约 + 校验器 + 单测

**验收**：4 份现有场景全部通过校验；非法 `bindings` 被拒绝并回落。

### P1 前端渲染器（2 天）

- 把 `render2.mjs` 的 GLSL 与粒子解算抽成 `frontend/js/scene-renderer.js`（ES module，约 600 行）
- 只保留 base/particle 两个 pass，去掉 puppeteer、光流、sprite 分支
- 接入 `coverfx.js`，feature flag `coverfx.scene = on/off`
- 音频直接读现有 `AnalyserNode`，不新增管线

**验收**：
- 现有 23 项 `coverfx_test.py` 零回归
- 新增 headless 单测：scene 解析、bindings 求值、生命周期边界（age=0/1）
- 真机：60fps，单帧 < 8ms，切歌 20 次无纹理泄漏

**回滚**：flag 关掉即回 CSS，缓存表不动。

### P2 recipe 决策层（1.5 天）

- `_classify()` 输出 `scene_tags`（复用现有 32×32 特征 + 亮度分布）
- `recipe.json` 覆盖 8 类场景
- 命中规则则直接出 scene；miss 出 `scene: null` → 走现有 `none`

**验收**：4 张样图 + 20 张真实封面，规则命中率 ≥ 80%，未命中不崩。

### P3 缓存与预生成（1 天）

- `cover_fx` 增 `scene_json` 列，`effect_ver` 2
- 切歌前预生成（复用现有后台线程模型）
- 场景 JSON 平均 3KB，1000 张封面 ≈ 3MB

**验收**：二次播放零计算；冷启动 < 60ms。

### 不做的部分（明确排除）

- 深度图 / 分割 / 光流 / I2V：**本期不端内**，但方案保留，后续单独实验；Chaquopy 装不了 onnxruntime 是当前的工程约束，不是方案结论
- 网格变形、视差位移：观感否决，且制造鬼影
- 大模型决策：先用规则 recipe，模型只留接口位

---

## 7. 预算

| 项 | 数值 |
|---|---|
| 端内代码增量 | ~700 行 JS + 20KB GLSL |
| 资产增量 | 0（元素库全程序化） |
| 内存（720p） | 纹理 ~4MB + 帧缓冲 ~2MB |
| 单帧耗时（真机 WebGL2） | 3–5ms |
| 场景 JSON | 2–4KB / 封面 |
| APK 体积变化 | +< 60KB |

对比：光流素材 111MB、MobileI2V int8 270MB —— 本期都不进端内，但保留为后续实验选项。

---

## 8. 风险

| 风险 | 概率 | 对策 |
|---|---|---|
| WebView WebGL2 不可用 | 低（Android 7+） | `getContext('webgl2')` 失败即回落 CSS |
| 首帧黑屏 | 中 | 纹理加载完成前显示原封面，加载完再切 |
| 高 DPI 下粒子过小 | 中 | `size` 以画布短边为基准，不写死像素 |
| 文字框误判 | 中 | 允许用户手动框选，回写缓存 |
| 长时间播放内存增长 | 低 | 无逐帧分配；切歌销毁纹理 |

---

## 9. 待决策

1. **P1 是否先只做 base pass（纯光场），粒子延后？** 这样风险最小，但观感"只有光在动"。
2. **文字框用启发式还是 OCR？** 启发式（高亮 + 高梯度 + 下三分之一）够用，OCR 更准但要带模型。
3. **是否保留 `breath/drift` 两套 CSS 作为永久降级**，还是彻底删掉。

## 程序化元素库（0.7.3）

21 种元素，每个元素有一套独立的物理轨迹（不再共用 fall/rise/drift 五档通用运动），
Canvas2D 与 WebGL2 两条渲染路径共用同一份 scene.json 契约。

| 类别 | 元素 | 物理轨迹 |
| --- | --- | --- |
| 下落 | leaf / petal / feather / snow / rain | 螺旋下坠 + 翻滚 / 慢旋 + 摆振 / 钟摆横摆 / 缓降漂移 / 直落 |
| 上升 | ember / spark / bubble / dandelion / smoke | 卷曲上窜并衰减 / 斜向冲刺 / 摇摆上浮并膨胀 / 之字上升 / 上升扩散 |
| 横向 | bird / butterfly / mist / filament / foam | 掠飞起伏 / 之字横飞爬升 / 极慢横移 / 电丝游走 / 水面漂移 |
| 悬浮 | dust / pollen / star / moth / firefly / ripple | 几乎悬停 / 慢速湍流 / 原地闪烁 / 无序盘旋 / 萤火游走 / 原位微漾 |

场景选型：`scene_gen.RECIPES[tag]` 给每类场景固定 3 层基调（必留），`POOL[tag]` 给 4~8 个候选，
前端 `SceneRenderer.buildLayers(scene, fnv(曲目路径|tag))` 保留基调 + 按 seed 抽 2~3 个池元素，
并对 size/life/sway/alpha/count 做 0.8~1.2 抖动、45% 概率水平镜像。

## 光场与触发（0.7.4）

- **触发**：`CoverFx.setTrack` 先 peek 缓存，未命中当场计算（不再等 60s 空闲预计算）；
  预计算只用于"下一首"。另一个计算在跑时 `compute()` 会等它结束再算，不再静默返回 null
  （这是"同专辑有些曲目没效果"的成因之一）。
- **光场**：`scene_gen` 的 `bindings` 统一由前端求值（`new Function` + `with(Math)`），
  WebGL 与 Canvas2D 走同一套表达式。光源 18~24s 扫过封面，静音也有明显位移；
  `relight / spec_amt / shadow_bass / glint_* / subject_breath` 全部叠音频。
- **立体感**：Canvas2D 用亮度梯度烘 8 个方向的伪法线光照（256×256，软光叠加，
  每帧混合相邻两个方向），再加镜面高光 + 对侧暗面，替代原来的全屏压暗。
- **开关**：VFX 进入播放管理，与 频谱 / 声谱 同一行，默认开启（老配置迁移一次）。

## 元素库管理与本地观感（0.7.5）

- **渲染路径统一**：默认走 Canvas2D（与预览同一套 sprite/轨迹），WebGL 只在 2D 不可用时顶替；
  之前手机端落在 WebGL 形状族近似上，造成"预览漂亮、本地变差"。
- **元素可见度**：粒子的丰度门限从 `0.15+1.0*gate` 提到 `0.45+0.75*gate`，
  深度/能量因子同步上调，解决元素"看得见但很淡"。
- **元素库**（`frontend/js/fxlib.js`）：21 种内置可逐项关闭；自定义元素 = 形状 + 轨迹 + 颜色 +
  适用场景 + 尺寸/数量，走同一条 buildLayers 选型链路（按场景 tag + 曲目 seed 抽）。
  `FxLib.apply()` 在 `SceneRenderer.buildLayers` 末尾统一执行，两条渲染路径都生效。
- **VFX 开关**：同一首内反复关闭/开启会重新 `setTrack` 装载（原来 clear 后无法恢复）。
- **频谱/声谱**：默认收起，起播不再自动展开；只有用户点 频谱/声谱 才展开，VFX 仍然自动生效。

## 封面自发光微光层（0.7.6）

目的：让封面**不依赖光场和元素**也自己流动闪烁。输入是封面本身，不引入任何外部贴图。

- **滤波取高光**（`Scene2D._bakeShimmer`，320×320 一次成型）：
  亮度做两遍 3×3 均值当低频底，`lc = |L - low|` 与低频梯度 `|∇low|` 作为两张权重图。
  - **点状**：`smooth(0.30,0.66,L) · smooth(0.010,0.060,lc) · (0.55+0.45·sat)`
    → 散景光斑、金属反光点。
  - **线状**：`smooth(0.040,0.135,|∇low|) · (0.30+0.70·smooth(0.12,0.52,L))`
    → 花瓣边缘、环状金属边、逆光轮廓。
  两个坑记一下：`low` 与 `lum` 不能是同一个 Float32Array（否则 `lc≡0`，点状权重整片失效）；
  光点候选不能拿"加权后的值"和"未加权的邻域值"比大小（量纲不同，会把候选筛到只剩个位数）。
- **三层羽化图层**：远/中/近分别用 `(0.60dot,0.22line)/(0.80,0.55)/(0.40,0.90)`，
  模糊 1.4/3.4/6.5px；模糊会摊薄峰值，再用一次 `lighter` 自叠加把亮度找回来。
  每层独立漂移（两组不同周期正弦）、独立旋转/缩放脉动、独立呼吸与细闪 → 视差 + 此起彼伏。
- **点状高光独立成"光点"**：在点状权重图上取 3×3 亮度局部极大，6px 内只留最亮，最多 90 颗。
  每颗带自己的 `r/col/ph/tw/dr/sp`，逐帧按 `tw2`（快闪）与 `dr`（游走）驱动，
  收得下去（0.06）也炸得开（0.94）——整层平移只会整体变亮，看不出"在闪"。
- **颜色跟随封面**：颜色取自原像素，饱和度 ×1.15~1.30、亮度抬 0.14~0.22，
  `lighter` 叠回画面，所以暖封面是暖金、冷封面是冷蓝，不需要额外调色板。
- **数据驱动**：`scene_gen` base 层新增 `params.shimmer` 与 `bindings.shimmer =
  0.34+0.18·a.high+0.14·a.mid+0.10·a.onset`；`SCENE_VER` 升到 1.3 让设备旧缓存失效。
- **开关**：设置页「封面动效 → 自发光」`#fx-shimmer`，默认开，`CoverFx` 选项 `shimmer`
  （配置版本 v4），运行中改开关直接 `Scene2D.setShimmer()`，不重载场景。
- **光场全关时跳过泛光**：`relight/spec/shadow/breath/glint` 全为 0 时 `_base` 直接返回，
  这样"只看微光层"的画面是干净的（也让自动化测试能做严格断言）。

## 场景分类：bloom（0.7.6）

深底花朵特写（粉/品红主体 + 金色散景）原会被 `warm>0.18 && dark>0.42` 判成逆光森林。
`colour_ratios` 增加 `rose`（粉/品红占比）与 `gold`（金调占比），`classify` 前置两条规则：
`rose>0.02 && dark>0.40 && green<0.20` 或 `gold>0.06 && dark>0.55 && green<0.10 && blue<0.20`
→ `bloom`。recipe 用花瓣下落 + 金火星上升 + 浮尘，池里再加羽毛/余烬/气泡/飞蛾/星点/花瓣/烟。

文字框识别同时改成 192×192 + 同基线合并，并要求合并后是"宽而扁、≥3 个笔画块"的行，
避免把散景团当文字行挡住半个封面。

## 分层打光、阵风与 VFX 管理（0.7.7）

**问题**：早前的打光是一层全屏暖色径向泛光 + 暗角，等于给整幅画铺了层雾——亮部被抬、暗部被压平，元素边缘也跟着糊，看起来"很模糊"。而且光位只按单一正弦扫，机械感重。

**做法（`scene2d.js`）**
- `_bakeBands`：把封面缩到 256，Sobel 幅度当"清晰度"，再 7 遍 3×3 均值把清晰度糊成连片区，取分位阈值切出 near/mid/far 三张 alpha 掩膜，并各自算平均色（归一化后当灯色）。清晰度 = 对焦，所以"清楚的当近景、模糊的当远景"，不需要外部深度模型。
- `_bandLight`：三层各画一盏径向渐变，光位分别偏移 0 / ±0.09~0.12，半径 0.22/0.40/0.62，色调取该层均色，`destination-in` 套掩膜后 `screen` 回主画布。近/远灯的增益 `near_gain`/`far_gain` 各自接音频（onset/high、bass/mid），所以"谁亮"会随旋律换。
- `_gust`：阵风事件。`gust` 是三阶正弦乘高频，风起时叠一层预烘的失焦副本（`_bakeBlur`）+ 一团移动云影（multiply），模拟雨雾/风过；因为发生在光之前、元素之后，元素不会被一起糊。
- `_base` 重写：删掉全屏泛光与重暗角，改成 ① 伪法线 soft-light（减量）② 分层打光 ③ 对侧暗面（只压远景）④ 曝光泵浦（bass/onset 最多 8%，不是闪烁）⑤ 轻暗角。整幅不再发灰。
- 光位 `light_x/light_y` 改成三个谐波叠加（0.21/0.53/1.31 与 0.17/0.47/1.07），去掉机械扫动感。
- 平坦封面兜底：整幅几乎没有清晰度差异时（纯渐变底），`smooth()` 的 `a≈b` 不再除出 NaN，改为按"离中心越远越虚"的三层兜底，保证灯仍然有结构。

**元素库扩充**：新增 8 种形状 + 各自独立轨迹——`ash`（被上升气流托着又下坠，边翻面）、`seed`（螺旋下飘）、`sakura`（五瓣碎花，翻滚）、`spore`（亮核+短尾上浮）、`plankton`（几乎不动的成对微光）、`streak`（横向拉长光条，横穿画面）、`bead`（露珠，缓慢下滑）、`wisp`（细长 S 形烟丝）。库从 21 → 29，前端 `SHAPE`/`MOVE` 与后端 `POOL` 同步登记，八个场景池都补了新元素，`bloom` 池 16 项。

**VFX 管理模块**：设置页新增独立 `#vfx-section`，用表格逐行列出每个元素——轨迹、尺寸、数量、透明度、寿命、**本场景是否真的在画**（✓n）、启用开关、复位。改任一数值 → `FxLib.setParam` 带范围钳制写 localStorage 并立刻重载当前封面。参数覆盖按元素 id 存（自定义元素存 `c:<id>`），`apply` 时套到实际层上。

**小集合兜底**：用户把元素库精简到 ≤5 个时，视为"我就要这几个"。`apply` 会把还没出现的启用元素补进 1~2 条（第一条必加）。这修掉了"只留落叶但 bloom 场景池里本来没有 leaf → 永远看不到"。

**诊断**：`CoverFx.composition()` 返回当前 tag/seed/生效层/bands，VFX 管理顶部直接显示。

## VFX 面板搬进播放管理 + 打光总闸 + 语义选型（0.7.8）

**为什么搬**：VFX 是"播放时看的东西"，配置躲在设置页要来回跳，而且看不到"这一首现在到底在画什么"。现在入口就是播放管理里与频谱/声谱同一行的 VFX 按钮：点一下展开面板（声谱/频谱自动收起），长按 550ms 仍是快速总开关。

**面板三页**
- `fx`：封面动效总开关、**动态打光总闸**、立体明暗（伪法线）、分层打光、阵风、对侧暗面、程序化元素、主体自发光，外加自发光 5 个参数（强度/速度/尺寸/密度/闪烁）。每行左侧是一张本地画出来的缩略图（34px），不额外发请求。
- `elems`：29 个内置元素 + 自定义元素，每个 chip 带缩略图、✓命中、当前场景排名；点开是 4 个参数滑杆（尺寸/数量/透明度/寿命）、适用场景/色温/能量说明、复位。
- `diag`：当前场景、seed、各项开关、三层掩膜覆盖率、生效层、语义排序前 8 名，一键复制。

**白雾根治**：过去"哪怕全关也发灰"是因为打光路径没有总闸，且用的是白色 `screen` 叠亮——`screen` 只抬亮不压暗，叠几层就是一层白纱。现在：
- `this.fx.light` 是唯一总闸，关掉后只画封面（可选微光）就 `return`，画面逐像素等于原图（测试断言 `offVsRef<1.2`、亮度差 <1）。
- `_bandLight` 改成**取该层平均色**做 `overlay` 亮面 + 同一张掩膜反方向 `multiply` 暗面：改的是明暗对比，不是叠白光。
- 删掉原来的"曝光泵浦"白色叠层，把 `pump` 乘进 `near_gain/far_gain`，亮度变化只发生在掩膜内部。

**元素选型：从"强绑定场景"改成"语义打分 + 加权随机"**：`REL` 给每个元素标 `tags/tone/energy`，`rankFor` 按 场景命中 0.50 / 色温 0.18 / 能量 0.22 / 标题避让 0.06 打分；`pickPool` 用分数做**加权随机抽样**（不是取 top-k），并对运动方式去重。取 top-k 是确定的，同场景每张封面都会抽到同一批元素——这就是"换了封面还是那几种在飘"的原因。`setRanker(fn)` 可以把这套启发式整体换成本地小模型的打分。

**丰度与速度跟旋律**：`_particles` 把 `level/bass/onset` 做一阶平滑得到 `dyn`，每帧的粒子数按 `0.55+0.85*dyn` 缩放（上限仍 40，防糊屏），轨迹速度 `0.82+0.34*band+0.22*dyn`。安静段稀疏、副歌变密，元素不再是匀速背景板。

**阵风收敛**：`_gust` 触发阈值 0.06 → 0.14、失焦叠加上限 0.34 → 0.22，只在风真的起来时糊一下；Lotus 实测清晰度下限从 0.61 提到 0.69（原图=1.0），平均亮度 60.9~66.8（原图 60.2），没有整幅发灰。

**声谱默认收起**：播放管理每次打开都从收起开始，浮窗布局也不再自动展开；只有用户点开、或打开 VFX 面板时才出现。

**顺带修的坑**：`coverfx.js` 顶层是 `const CoverFx`，只产生词法绑定、不会挂到 `window` 上，面板里 `root.CoverFx` 判断全是 undefined，导致开关点了没反应——已显式 `window.CoverFx = CoverFx`。jsdom 里 `getContext('2d')` 返回桩对象但没有 `createRadialGradient`，缩略图改为能力检测后再画。

## 只留主体自发光 + 跟随节奏自动调参（0.7.10）

**默认值重排**：实测下来"主体自发光"是最稳的一层，其余（动态打光/伪法线/分层/阵风/暗面/程序化元素）默认关，等后续单独打磨。配置版本 `v` 升到 6，老配置迁移一次（`v<6` 时把 fx 重置成"只开自发光"），之后用户改了就按 v6 保存、不再覆盖。

**节奏分析（`Scene2D._analyze`，每帧 O(1)，不需要 FFT）**
- `bpm`：onset 峰间隔的中位数，归一化到 70~180 区间，慢速平滑；
- `flux`：电平一阶差分 / dt，平滑后 0~1，就是"声音变化率"；
- `beat`：每个 onset 拉一个 `exp(-Δt*5.2)` 脉冲，再一阶平滑。

**调制方式**（`_autoMul`）：一律是"围绕 1 的乘子"，所以手调滑杆仍然有效，实际值 = 手调 × 自动：
- 强度 `1 + 0.52*beat + 0.22*flux`
- 速度 `1 + 0.50*bpm/140 + 0.28*beat`
- 闪烁 `1 + 0.75*beat`
- 密度 `1 + 0.45*flux`
- 尺寸 `1 + 0.16*beat`

微光层三层羽化与光点（glints）都吃同一套乘子，所以鼓点一来是三件事同时发生：整体通透度抬、细闪加快、光点变密，而不是单纯"闪一下"。

**面板**：fx 页新增"自发光跟随节奏"开关（默认开），诊断页输出实时 BPM / 变化率 / 拍点，方便判断是不是真的在跟。

## 自发光改为"纯音频驱动"（0.7.11）

**问题**：0.7.10 的自动调参是"围绕 1 的乘子"，实际值 = 手调 × 系数，所以观感仍是参数在主导；再加上音频 tap 只有 15Hz、onset 用逐帧差分，拍点常常被下一帧的 0 冲掉。

**改成绝对值**：`_autoDrive()` 直接给出 5 个参数的绝对值，`shimAuto` 打开时它就是唯一来源，滑杆完全不参与（面板置灰只显示当前值）。

| 参数 | 驱动项 | 范围 |
| --- | --- | --- |
| amt（强度） | 响度 dyn + 拍点 beat | 0.34 ~ 1.46 |
| speed（速度） | BPM + 拍点 | 0.84 ~ 2.00 |
| size（尺寸） | 拍点 + 响度 | 0.88 ~ 1.26 |
| density（密度） | 变化率 + 响度 + 拍点 | 0.48 ~ 1.82 |
| twinkle（闪烁） | 拍点 + 变化率 | 0.75 ~ 2.70 |

场景级 `bindings.shimmer <= 0` 仍然有效（表达"这张封面不该有微光"），但它只是 0/1 的闸门，不再稀释幅度。

**音频侧加固**
- 采样 66ms → 48ms。
- onset 从"逐帧差分"改成"相对慢包络（0.16 跟随）的上升量 × 8"：稳定音量给 0、鼓点给正值。
- `setAudio` 里做峰保持（0.72 衰减），避免 48ms 间隔把拍点冲掉。
- 节奏分析改用渲染时间轴 `t` 而非墙钟，暂停不乱跳、离线可复现；拍点阈值用 `onset / 近期峰值` 自适应，弱信号也能触发。

**实测**（Lotus，合成包络 12fps/96 帧）：BPM 120，amt 0.59~1.18、speed 0.84~1.80、twinkle 0.83~2.13；帧均亮度 52.8~63.8（spread 11.0，原图 60.2），清晰度 0.63~0.83。同一条渲染在 `_auto` 抬满时帧差是安静时的 1.4 倍以上，说明确实由音频而非滑杆决定。

**面板**：跟随节奏时 5 个滑杆置灰、提示改为"全部由 BPM/拍点/变化率决定"；诊断页输出实时 BPM/变化率/拍点/响度 以及这 5 个生效值。

## 0.7.12 调参台：整条链路的系数全部可调

问题：0.7.11 已经改成"音频绝对值驱动"，但驱动公式里的常数仍写在代码里（onset 阈值、包络跟随、
BPM 归一区间、各参数的权重与上下界、微光总增益……）。用户只能看结果猜参数，无法在真机上把
"淡/糊/不明显"这类主观问题一次调到位，也没法把调好的手感带回来做预设。

做法：把常数集中成一张 `TUNE` 表，分三组，UI 全量暴露，且**导出的 JSON 就是这个表的完整快照**。

```js
TUNE = {
  in:  { peakDecay, peakFloor, trigRatio, minGap, ioiMin, ioiMax, bpmLo, bpmHi,
         bpmRef, bpmSmooth, fluxGain, fluxSmooth, dynLevel, dynBass, dynOnset,
         dynSmooth, beatDecay, beatSmooth },            // 18 项：怎么读音频
  vis: { gain, base, high, onset, zoom },                //  5 项：微光怎么呈现
  out: { amt|speed|size|density|twinkle: {min,max,dyn,beat,flux,bpm} }  // 5×6：参数怎么给
}
```

### 输出公式

```
value = min + (max - min) * Σ(w_i · feat_i) / Σw_i
feat = { dyn: 响度, beat: 拍点脉冲, flux: 变化率, bpm: BPM/bpmRef }
```

默认让 `max - min == Σw`，于是它和 0.7.11 的加法式逐项等价——改参数不会突然跑飞，
"加一个大权重"就等于"多给这个特征 0.02 的可见幅度"。

### 现场读数 / 一键标定 / 预设

- 现场读数：响度、拍点、变化率、BPM 四个条 + 五个参数的当前生效值（160ms 刷新）。
- 一键标定：在正在播放的 8s 上采 dyn/beat/flux，按 p5~p95 重排各参数 min/max，
  解决"永远只用到半程"（音乐动态范围小于公式假设时，效果看起来就恒定、不跟歌）。
- 预设三档：克制/标准/强烈，同时缩放 out 的范围与 vis.gain（只放大范围会被总增益压住，
  观感还是"不明显"）。
- 导出/导入：`{kind:'vfx-tune', tune, shim}` 整包 JSON，可直接复制回传做正式预设。

### 关键实现点

- `Scene2D.setTune(patch)` 做深合并 + 数值兜底；`Scene2D.tuneDefaults` 是出厂值，
  `tuneOf()` 返回当前表（诊断页/导出都读它）。
- `CoverFx` 增加 `cfg.tune`（`DEFAULTS.v = 7`），`applyFx` 时下发 `setTune`，
  跟着 localStorage 走，重启仍在；`composition().tune` 供面板与导出读取。
- `vis.gain` 是"再明显一点"最直接的旋钮：0.20~3.00，实测 1.45 时帧差 +22%、清晰度不变。

## 0.7.13 通道诊断：先证明"音频进得来"，再谈调参

反馈：调参台四根条一动不动。这既可能是系数不灵敏，也可能是音频根本没进来——两者在 UI 上
看起来一样，所以必须把"原始读数"和"派生特征"分开显示。

- `audioTap()` 每帧把原始结果记进 `st.tap`（帧数、距今毫秒、数据源、原始 bass/mid/high/onset、
  bands 求和、全零比例、异常信息），由 `CoverFx.tapDiag()` 暴露，**不依赖渲染器是否存在**。
- 调参台顶部新增「通道状态」：一帧都没采到 / 采样已停 / 原生桥无数据 / bands 全 0 / 正常在采，
  五种结论各自给出接下来该查什么；下面四根条是**未换算的原始值**。
- `meters()` 在渲染器未建时用原始信号折算一个粗略响度，避免"四条全 0"被误读成参数不灵。
- 「灵敏度拉满（测通道）」一键把输入侧推到最灵敏（peakFloor 0.04 / trigRatio 0.10 /
  minGap 0.08 / peakDecay 0.95 / fluxGain 2.0 / dynSmooth 0.5 / beatSmooth 0.9）+ vis.gain 2.0；
  若此时原始四条仍然不动，问题在通道而不在任何系数。
- `Scene2D._auto.raw` 同步带上原始四路，诊断页与外部脚本可直接读。

## 0.7.14 输出端计量：AAudio 到底有没有被监控

结论：之前**没有**。频谱数据全部来自 `SpectrumProcessor`（Media3 的 AudioProcessor）。它在
ExoPlayer 的 AudioProcessingPipeline 里跑，但 HiFi/AAudio 直出、offload、以及部分 24bit 输入下
这条处理器链可能整段不执行——于是 `seq` 不推进、`bands/bars/linbars` 全 0，
表现就是"参数调到最大最小，四根条一动不动"。

修复：在 `aaudio_sink.cpp` 的 `nativeWrite()` 里对**真正要写进 DAC 的 PCM**做计量：

- mono 混音后统计 RMS、峰值；
- 两级一极点分频（180Hz / 2kHz）得到 bass / mid / high 的平均幅度；
- 每次写入都做 0.80 衰减 + 取大，保证暂停后缓慢回落而不是瞬间归零；
- 标量存在 `std::atomic` 里，`nativeMeter(handle, float[5])` 与 `nativeMeterFrames(handle)` 读取。

`AaudioAudioSink` 记住当前活动 sink（`sCurrent`），`meter()` / `meterFrames()` 静态度量；
`AudioCpmBridge.spectrum()` 的 JSON 增加 `sink`、`meter`、`meterFrames` 三个字段。

前端 `audioTap()` 优先级改为：**AAudio 计量（有帧推进或有电平）> 原生 bands > bars/linbars > WebAudio**，
`tapDiag().src` 会直接显示 `aaudio`，通道状态行会同时报"已写 N 帧 PCM"。
`CoverFx.tapOnce()` 可手动采一帧（不依赖渲染器/定时器），便于排查。

## 0.7.16 真正跟音乐动：逐频段中位数归一 + MilkDrop 式拍点 + 拍点带动几何

0.7.15 给了五个旋钮，但真机反馈仍是"滑块有用、音乐没用，只有拖进度条那一下明显"。定位到两个感知级缺陷：

**缺陷一：归一化用错了基准。** 0.7.15 用 3s 分位数 p15/p85 归一，现代音乐被压平后 p15≈p85，`E` 长期贴 0；换成"近期最大值"归一同样不行——鼓点自己会变成参照，之后每个鼓点都正好等于 1.0，`over=0`，永远不触发。现在改成：

- 每个频段维护 64 帧（≈3s）原始能量环形缓冲，除以**中位数**归一 → 底噪≈1.0，鼓点≈1.1~1.3，抬升量真实存在；
- `beatE = max(bn.bass, bn.mid, bn.high)`（MilkDrop 的 `beat=max(bass,mid,treb)`）；
- `E` = `beatE` 在同一窗口内的百分位（秩），把任何微小相对起伏均匀铺满 0~1；
- 拍点 = `beatE - median(beatE) > max(0.012, 0.35·peak)` 且 `beatE > 1.02`，配 120ms 不应期，`peak` 按 `0.72^(dt·20)` 快衰减。

**缺陷二：只改全局 alpha 在模糊光晕上等于看不见。** 现在拍点与高频接到几何与光点上：

- `_shimmerDraw`：每层位移幅度 `× (1+0.85·beat)`、缩放 `× (1+0.14·beat)`、alpha `× (0.55+0.55·bn.high) × (1+0.45·beat)`；
- `_glintsDraw`：光点尺寸 `+0.18·bn.high + 0.20·beat`、亮度 `× (0.60+0.60·bn.high) × (1+0.55·beat)`；
- `_autoDrive`：`speed` 吃 `0.30·beat`、`size` 吃 `0.18·beat`、`twinkle` 吃 `1.30·beat + 0.35·bn.high`。

**可观测性（不靠肉眼）**：`CoverFx.motion()` 每 500ms 把渲染器画布缩到 48×48 与上一帧比，返回 0~255 的平均像素差；调参台新增三条"相对底噪"频段条与一条"画面变化（应 >3）"条。压缩测试素材（只有 9% 起伏）实测帧差 4.90 → 9.30、变化像素 14.7% → 25.9%。

**测试**：后端 42 / jsdom 73 / 场景 63 全绿；场景测试新增两条守则——"6% 起伏的重复鼓点必须顶起拍点"、"拍点必须带来帧差 >2"。

## 0.7.15 自发光改版：AGC 归一 + 四个旋钮 + seek 过渡

两个反馈同时成立，且互为因果：

1. 正常播放看不出变化，只有拖进度条时"闪一下"明显。
2. 参数体系太复杂（18 个分析系数 + 5×6 权重），调了也不知道在调什么。

### 为什么"只看得到 seek 的变化"

v1 用绝对值驱动：`amt = min + Σ(w·feat)/Σw·span`。现代流行乐电平被压得很平（整首几乎同响度），
于是 `dyn` 长期贴在上限、`onset` 恒定。更糟的是拍点判定用"`onset` 相对近期峰值 > 0.34"：
当 `onset` 恒定时这个比值恒为 1，**每帧都满足**，`_lastOn` 每帧刷新 → `beat` 被钉在 1 → 画面死平。
拖进度条时音频瞬断，`onset` 掉到 0 再弹起，`beat` 才出现一次真实脉冲，所以只有那一下"有变化"。

### 现在的做法

```
lvl = 0.55·bass + 0.30·mid + 0.15·high           // 听感响度
AGC: 3s 滑窗（64 帧）取 p15/p85 →  E = (lvl-p15)/(p85-p15)
拍点: rise = max(0, E - env)，env 跟随 0.15；
      阈值 = 0.45 × 近期最大 rise（自适应），不应期 140ms；脉冲 exp(-4.6·Δt)
```

- 电平被压平也能跑满量程：安静段映射到 0，副歌映射到 1，跨歌曲不用重新标定。
- 拍点不再"钉住"：稳定音量给 0 上升量，只有真正的重音才触发脉冲。
- 拖动/切歌时音频瞬断 1~3 帧：`_lvlHold` 做 300ms 保持 + 慢衰减，不会抽一下。

### 参数：18+30 → 5

| 旋钮 | 作用 | 驱动公式（内置） |
| --- | --- | --- |
| 强度 amt | 整体亮度 | `core = 0.55 + 0.85·E·depth + 0.55·beat` |
| 速度 speed | 漂移快慢 | `0.60 + 0.80·E` |
| 闪烁 sparkle | 高光抖动 | `0.55 + 0.75·E + 1.10·beat` |
| 起伏 depth | 跟随深浅（0=恒定） | 只进 `core` |
| 平滑 smooth | 跟手/绵长 | 只作用于 beat/flux 的平滑系数 |

呈现常量（层次增益、绘制放大、基色占比）收回成内部 `VFIX`：它们只能让画面"更糊/更脏"，不是
用户能凭观感判断的量。调参台从 3 页 23 行输入框缩成 5 个滑杆 + 通道状态 + 现场读数。

### 过渡

`Scene2D.resetEnv()` 清掉 AGC/拍点状态并记下当前幅度；`_autoDrive()` 在之后 350ms 内
从旧幅度线性插到新幅度。`CoverFx.setTrack()` 与 `CoverFx.onSeek()`（播放面板提交 seek 时调用）
都会触发它，所以切歌、拖进度不再"跳一下"。

### 实测

压平素材（电平长期 0.77~0.83、2Hz 轻起音）：强度 0.55~1.87（量程 1.32）、拍点 0~0.89，
帧均亮度 48.8~70.0（0.7.11 用强节奏素材只有 52.8~63.8）。`resetEnv()` 后首帧幅度跳变 0.00。
