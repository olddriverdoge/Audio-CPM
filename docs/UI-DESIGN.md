# Audio-CPM 前端交互与视觉设计规范

> 本文是 Audio-CPM 前端（`frontend/`）的**唯一权威设计基准**。任何界面/交互改动都必须先对照本文；改动完成后若改变了本文描述的信息架构、状态模型、组件或文案口径，必须同步回写本文并随代码一起提交。
>
> 目的：避免历史迭代中「同一信息多处重复、口径漂移、入口反复叠加、视觉各写各的」这类问题再次出现。

---

## 1. 设计原则

1. **单一职责**：一个模块只负责一件事；同类能力只保留一个入口。
2. **唯一入口**：每个能力有且只有一个主入口，其他位置用「跳转到该入口」，不复制逻辑。
3. **状态统一**：同一种业务状态（尤其是分析任务）只有一个数据源，多个视图读同一份状态，不各自维护副本。
4. **信息不重复**：同一个数字/状态在同一个页面里只出现一次，出现在它所属的上下文里。
5. **先内容后装饰**：默认暗色、低饱和、克制动效；装饰不得干扰信息可读性与可操作性。
6. **渐进增强**：小步替换，每个模块先统一 token/组件，再调交互，不做无谓的全量重写。

---

## 2. 信息架构

### 2.1 顶层壳（app shell）

| 区域 | 职责 | 说明 |
| --- | --- | --- |
| `header` | 数据源切换、缩放、全屏、设置入口 | 全局常驻，不承载业务状态 |
| `scene-bar` / `scene-home` | 场景工作台：模块布局的保存/恢复 | 布局管理，不是业务入口 |
| `player-bar` | 底部播放条（`bar-wave` 含真实波形 `#pb-wave`/`#pb-wave-base` 与进度条 `#pb-seek`，`bar-title` 仅歌名） | **唯一**底部播放条，只由播放管理左上角「模式」控制；严禁任何模块再自造迷你播放条 |
| `module-fab` / `module-menu`（底坞内由 `#wt-add` 打开同一菜单） | 模块入口聚合（全平台保留） | 展开显示四档布局胶囊（`.wt-mode-pill[data-wt-mode]`）与全部 11 个功能模块（`.wt-menu-item[data-mod]`，带专属色圆点） |
| `phone-module-dock`（`#phone-module-dock`） | `wt-dock-on`（宽 ≤820px 或高 ≤520 且宽 ≤1100，非浮窗）底部窗口管理坞 | 仅 3 段：`#wt-add`（＋ 打开模块菜单）、`#pd-chips .wt-chip[data-phone-mod]`（当前已打开窗口芯片：点主体临时铺满该窗/回多窗总览，点 `×` 真关窗）、`#wt-mode`（自适应/分层/宫格/自由循环与恢复总览）。芯片与打开窗口严格一一对应，每模块独立 `--mc` 专属色。**无 `#pd-mini`、无 `#pd-all`、无任何自造播放条**。 |

### 2.2 模块清单、职责与唯一入口

| 模块 | 窗口/入口 | 唯一职责 | 禁止承担 |
| --- | --- | --- | --- |
| 文件浏览 | `fw-browse`（模块菜单 `browse`） | 浏览/选择/播放本地与 WebDAV 文件；查看当前文件夹的喜好分析结果 | 不承载全局任务管理 |
| 任务面板 | `fw-task` | 转码/重命名/元数据/封面批处理与进度 | 不做文件浏览 |
| 目录树 | `fw-tree` | 目录导航 + 移动/复制/撤销 | 不做播放 |
| 曲库 | `fw-library` | 曲库索引、搜索、聚合浏览、发起扫描 | 不直接做文件夹喜好分析（跳到文件浏览内嵌视图） |
| 音频输出 | `audio-float` | 增益、输出设备、音频焦点、外部播放器 | 不做封面动效参数 |
| 播放管理 | `play-float` | 播放控制、队列、声谱/频谱、封面动效 VFX 的全部开关与调参 | 不含缓存清理（在空间管理） |
| 空间管理 | `fw-space` | 缓存/数据库/模型占用统计、缓存策略（TTL/上限）、封面动效维护（计算/跳过专辑/清缓存）、数据库压缩 | 不承载训练 |
| 个人喜好模型 | `fw-pref` | 训练、AI 理解报告、语义诊断 | 不承载文件夹任务列表 |
| 元数据 | `meta-float`（模块菜单 `meta`） | 单曲元数据查看/编辑 | 不做批处理（在任务面板） |
| 日志 | `log-float`（模块菜单 `log`） | 运行日志查看与排查 | 不承载业务配置 |
| 喜好分析任务中心 | `pref-analysis`（模块菜单 `analysis`） | 全局分析任务视图：离线队列 + 立即分析 + 已分析文件夹 + 调度状态；停止/继续/查看/移除 | 不直接展示曲目结果（跳文件浏览内嵌视图） |
| 依赖中心（0.10.0 新增第 12 模块） | `fw-deps`（模块菜单 `deps`，专属色 `#4ade80`） | 管理外置音乐语义引擎（MusicNN 双词表 + TFLite C 运行时）与 FFmpeg 解码包的下载/进度/校验/修复/卸载/深度巡检；ExoPlayer 以「内置核心」说明卡展示 | 不承载模型训练与音频特征计算本体 |

**WinTiles 多窗口工作台（0.9.1 起，取代已删除的 0.9.0 `PhoneWork` / `phone-single`）**：
- 保留原全部 **11 个功能模块**，0.10.0 新增第 12 个「依赖中心」（`deps`），与「场景配置」（`scene-bar` 场景标签、`scene-add` / `scene-save-overlay` 场景保存）共同构成完整工作台。`scene_store.js` 切场景时关闭旧场景窗口并打开**该场景的全部有效模块**（不再只开第一个模块）。
- 启用条件 `WinTiles.dockOn()`：宽 `<= 820` 或（高 `<= 520` 且宽 `<= 1100`），且非 `?float=1` / `float-mode` / `float-handoff` / `__AC2_FLOAT_MODE`；命中时 `body` 带 `wt-dock-on` 且**不带 `phone-single`**。
- 四档布局（`localStorage ac2_win_tile_mode`）：`auto`（默认自适应：竖屏 1 窗满铺[play 方形]、2 窗上下两行、3 窗三行、4 窗 2×2 四宫格、>=5 窗两列网格；横屏最多 `min(4,n)` 列并排）、`rows`（竖屏 N 行全宽/横屏 N 列）、`grid`（0.10.1 起：竖屏优先上下分屏——2 窗上下两栏全宽、3 窗三层全宽、4 窗 2×2 四宫格、>=5 窗两列；横屏 `min(4,n)` 列并排）、`free`（自由浮窗叠放，底坞仍可用）。
- 所有平铺窗口位于 `WinTiles.safeArea()`（顶：场景栏底；底：`#player-bar` 可见顶边与底坞顶边中的更高者，并纳入 `--sab`；左右含 `--sal`/`--sar`）内且互不重叠；`WinMgr.viewportBounds()` 在 `wt-dock-on` 下委托给 `WinTiles.safeArea()`；平铺分支覆盖窗口 inline `minWidth/minHeight='0'`、`maxWidth/maxHeight='none'` 防 220px 最小宽度撑破四宫格。
- **布局权责唯一归属（0.9.2）**：`WinTiles.tiledActive()` 为真时，窗口几何只能由 `WinTiles.layoutAll()` 写入；`WinMgr` 的 `persist/apply/fit/place/raise/zoomAt/reclampAll`、单指拖标题栏、双指 pinch、右下角 `.fw-resize` 手柄缩放、`onRotate` 以及 `app.js` 全局画布 pinch/pan 在平铺下全部禁用或委托给 `WinTiles.layoutAll()`，禁止把平铺格位写进 `ac3_geo_*`；`--ui-scale` 在平铺下临时归零（退出恢复），`--sat/--sab/--sal/--sar` 变化经根节点 `style` MutationObserver 与原生显式回调双通道触发重排。
- 底坞交互：点芯片 `.wt-chip-focus` 在非 `free` 模式临时铺满该模块（0.9.2 起真铺满整个 `safeArea()`，不再对 `play` 套方形；其余已开窗口用 `opacity:0; pointer-events:none` 视觉收起但保持打开状态、芯片全部保留，右侧按钮变为「多窗总览」，再点该芯片或 `#wt-mode` 恢复全部平铺总览）；`free` 模式点芯片置顶唤醒；任何方式关窗（芯片 `×` 调 `App.closeModule`、标题栏 `—`、场景切换）经 `MutationObserver` 同步移除芯片。芯片横向溢出 `.wt-chips` 可视区时，芯片集合或激活芯片变化后自动调 `revealActiveChip()` 仅改 `chipsEl.scrollLeft` 露出当前 `.wt-chip.on`，不调用 `scrollIntoView` 避免带动纵向滚动。
- 播放形态契约：底部条只有原 `#player-bar`，由 `#pf-view` → `.pf-view-item[data-playview]` 切换 `bar-wave`（底部波形 + `#pb-seek` 进度条）/`bar-title`/`window`/`float`。底坞在 `#player-bar` 可见时通过 `--wt-pb-h` 贴在它正上方；`#player-bar` `z-index:2147483100 !important` 高于底坞（`2147482900`）；`wintiles.js` 通过 `MutationObserver(class)` + `ResizeObserver` 双监听 `#player-bar`，高度变化时刷新 `--wt-pb-h` 使底坞精确贴合播放条顶边；用户显式打开播放管理窗口且处于 `bar-*` 模式时自动切回 `window`，永不双播放条并存。
- 封面完整：播放窗口在非 VFx 展开且格尺寸 `>=240px` 时居中 `side x side` 方形；`.pf-bg` 与 `#pf-bg .pfx-sub` 一律 `background-size:contain`（保留 `api/cover` 背景图层不删），`pfx-drift`/`pfx-breath` 关键帧缩放永不超过 `scale(1)` 保证封面不裁切。
- 安全区硬约束：`.hdr` 高度由最后加载的 `workbench.css` 末尾 `body .hdr`（`min-height:calc(37px + var(--sat,0px))`）保证，不能被 `37px` 固定高度吃掉状态栏；全屏选曲页 `.ppk-screen`（`#pref-pick-screen`）与弹层、右键菜单、`#pref-vote-pop` 均避开 `--sat`/`--sal`/`--sar`。

### 2.3 「喜好分析」三入口职责（重点，不再反复改）

1. **文件浏览 → 「喜好分析」页签**：针对**当前文件夹**的「查看结果 + 触发分析」。结果视图只显示当前目录自己的文件（不含子目录）；「立即分析/继续/加入离线队列」默认覆盖子文件夹。
   - **滚动契约（0.9.2）**：内嵌结果视图 `#browse-pref-view` 是**唯一纵向滚动容器**（`overflow-y:auto; overscroll-behavior:contain`）；内部三个分组列表 `.pref-result-list` 一律 `max-height:none; overflow:visible`（禁止 350px 内嵌独立滚动 + `contain` 吞掉触屏手势导致回不到顶）；风格标签栏 `.bpv-tags` 横向单行 `nowrap` 横滑；行内 `[data-row-tag]` 标签可点击筛选；列表重绘保持 `scrollTop`、滚动即收起投票浮窗、触屏滑动后 450ms 内抑制行点击防误播（鼠标点行播放/seek 契约不变）。
2. **任务中心「喜好分析」**：**全局任务视图**。能看到并操作所有任务（含正在运行的立即分析任务），点击「查看」跳到对应文件夹的内嵌视图。
3. **个人喜好模型**：只管**训练与理解报告**，不掺和文件夹任务。

**跳转规则**：
- 曲库「喜好分析」按钮 → 跳到文件浏览内嵌视图（目标 = 当前曲库浏览文件夹）。
- 任务中心「查看」→ 跳到文件浏览内嵌视图（目标 = 任务所在文件夹）。
- 目录徽标「已分析」→ 跳到文件浏览内嵌视图（目标 = 该目录）。
- 任何位置都不再复制「分析结果曲目列表」渲染逻辑。

---

## 3. 分析任务统一状态模型

### 3.1 现状问题

历史实现把分析任务拆成三套互不相通的数据：
- 立即分析 → 内存 `_jobs`（running/stopped）
- 离线队列 → `offline_tasks` 表
- 结果 → `analysis_cache` 表

导致任务中心（读后两者）看不到「立即分析」的运行中任务。

### 3.2 目标

**单一任务列表**：后端 `analysis_tasks()` 合并上述三源，每个任务统一字段：

```
{
  key, dir, name, includeSubdirs,
  status,            // pending | queued | running | stopping | stopped | done | failed
  jobId,             // 立即分析任务用 _jobs 的 job id；离线任务用 taskId
  taskId,            // 离线任务 id（无则 0）
  source,            // job | task | cache
  done, total, current, error,
  modelVersion, stale, updatedAt
}
```

### 3.3 状态机与操作

| status | 可操作 |
| --- | --- |
| `queued` | 移除 |
| `running` / `stopping` | 停止（保留已分析进度） |
| `stopped` / `failed` | 继续、移除、查看（stopped 且有进度） |
| `done` | 查看、重新分析 |
| `pending` | 无（仅占位） |

- 停止：处理完当前曲目后停下，保留进度；继续从剩余曲目续跑，不重复计算。
- 离线任务「继续」须遵守「充电且 SOC>80%」门槛。
- 视图显示范围与任务分析范围**解耦**：结果视图永远只显示当前目录直接文件；`includeSubdirs` 只描述任务真实覆盖范围。

---

## 4. 组件规范

统一组件（样式集中到 `frontend/css/controls.css`，命名前缀 `ac-`，逐步替换散落手写样式）：

- **进度条 `ac-progress`**：确定性进度（`done/total`）+ 可选文字标注；不确定进度（indeterminate）用于无法得知总量时。**同一进度只出现一处**，不得同时在 meta 行与状态行重复。任务面板（转码/重命名/元数据批处理）与任务中心、内嵌分析视图共用本组件。
- **状态徽标 `ac-chip`**：统一的状态色（queued=灰、running=蓝、stopped=橙、done=绿、failed=红、pending=灰）。任务中心与各状态徽标一律使用本组件，不再维护 `.pref-tc-chip` 等重复实现。
- **空态 `ac-empty`**：统一「未开始 / 进行中 / 无结果」三种空态文案与图标；列表/面板内的行内空文案统一走 `.detail-empty`（controls.css 单一来源，与 ac-empty 同族）。
- **按钮分级**：`primary`（主操作，每屏至多 1 个）/ 默认 / `danger`（破坏性）/ 文本按钮。danger 操作必须二次确认。
- **标签筛选 `ac-tag`**：带统计值的可点 chip，选中态高亮，`全部 N` 始终在首位。
- **列表行**：行高、列宽、徽标位、行内波形与 seek 交互统一；目录徽标在第一列，未分析默认隐藏标签。

---

## 5. 视觉 token（`frontend/css/base.css` 的 `:root`）

现有 token 保留并补齐缺失项，**各模块禁止再硬编码颜色/字号**：

```css
:root{
  /* 颜色（暗色主题，低饱和） */
  --bg:#0f1419; --panel:#1a2028; --panel2:#222a34; --border:#2d3748;
  --text:#e2e8f0; --muted:#94a3b8; --accent:#38bdf8;
  --ok:#22c55e; --err:#ef4444; --warn:#f59e0b; --hl:#1e3a52;
  /* 语义扩展 */
  --accent-weak:rgba(56,189,248,.12); --ok-weak:rgba(34,197,94,.12);
  --err-weak:rgba(239,68,68,.12); --warn-weak:rgba(245,158,11,.12);
  /* 圆角 / 阴影 */
  --radius-sm:6px; --radius-md:8px; --radius-lg:12px;
  --ring:rgba(56,189,248,.32);
  --shadow-sm:0 1px 2px rgba(0,0,0,.35); --shadow-md:0 6px 20px rgba(0,0,0,.38);
  /* 间距（新增） */
  --space-1:4px; --space-2:8px; --space-3:12px; --space-4:16px; --space-5:20px;
  /* 动效时长（新增） */
  --t-fast:.12s; --t-mid:.2s; --t-slow:.28s;
  /* 层级（新增） */
  --z-base:1; --z-float:100; --z-overlay:200; --z-toast:300;
}
```

2026-12-27 起全模块已 token 化，`base.css` 的 `:root` 还扩展了以下语义组（详见 `frontend/css/base.css`，其余样式表/JS 内联样式禁止再写颜色与字号字面量）：

- 文字阶：`--text-strong / --text-bright / --text-soft / --text-faint`；`--on-accent`（强调底上的深字）、`--accent-text`（浅蓝高亮字）、`--accent-hover`、`--accent-2`、`--indigo`。
- 面板阶：`--bg-0 / --bg-2 / --panel3 / --panel4 / --border-strong`。
- 状态扩展：`--ok-text / --ok-bg / --err-bg / --warn-bg / --orange*`。
- 透明度阶梯（玻璃白 `--glass-*`、黑遮罩 `--scrim-*`、背景遮罩 `--scrim-bg-*`、面板遮罩 `--scrim-panel-*`、语义色 `--accent-* / --run-* / --warn-* / --queued-* / --err-* / --ok-glow-* / --muted-*`）。
- 字号阶梯：`--fs-badge(9px) / --fs-caption(9.5) / --fs-small(10) / --fs-tiny(10.5) / --fs-compact(11) / --fs-detail(11.5) / --fs-btn(12) / --fs-ui(12.5) / --fs-base(13) / --fs-sub(14) / --fs-h3(15) / --fs-h1(16) / --fs-h0(17) / --fs-hero(18) / --fs-big(22) / --fs-huge(26) / --fs-giant(31)`。

行高/字号/列宽沿用现有 `--row-h`、`--fs-*`、`--w-*` 变量；后续新增尺寸一律走变量。

---

## 6. 文案与进度规范

- **进度**：`已分析 N/M` 只出现一次；含子目录任务在任务中心显示整任务进度条，在内嵌视图显示「本目录 N/M + 整任务进度条」两行合一，不再用两段文字重复同一对数字。
- **状态**：统一动词与名词（「分析中 / 已停止 / 已完成 / 失败 / 队列中」），前后端、各入口一致。
- **空态**：区分「还没有结果（引导操作）」「正在分析中…」「没有符合条件的结果」。
- 面向普通用户：用「动态元素」不用「程序化元素」；分析结果不展示 BPM 等无情感意义的数值，用自然语言风格标签。

---

## 7. 交互规范

- **返回三档**：组件内返回 → 退出组件 → 退出 App；手势跨档震动，松手执行所在档；系统返回键每次消费一档。所有新增手势/入口必须接入记忆（滚动/层级）。
- **长按多选**：文件列表长按进入多选态，点击只切换选中，不再进入文件；全选/清除/删除/移动/复制/撤销按钮间距一致。
- **浮窗 vs 内嵌**：结果浏览类（喜好分析结果）内嵌到文件浏览；管理类（任务、空间、训练）用独立浮窗。
- **确认门**：删除/清空/清缓存/删除模型等破坏性操作统一二次确认，文案说明影响与可恢复性。

---

## 8. 变更回写规则

1. 改动信息架构/入口/状态模型 → 更新本文第 2、3 节。
2. 新增/修改组件或 token → 更新第 4、5 节。
3. 文案口径变化 → 更新第 6 节并同步 CHANGELOG。
4. 每次发版，CHANGELOG 的「交互变更」必须能回溯到本文对应小节。

---

## 9. 已知待统一清单（落地顺序）

- [x] 任务中心可见「立即分析」运行中任务（第 3 节）
- [x] 内嵌分析视图进度条化，消除进度重复（第 4/6 节）
- [x] 三入口职责与跳转规则落实（第 2.3 节）
- [x] 全模块 token 替换硬编码颜色/字号（第 5 节，2026-12-27 完成，颜色/字号字面量清零）
- [x] 统一按钮分级 / chip / 空态 / 标签筛选（第 4 节，任务面板进度条接入 ac-progress、任务中心徽标接入 ac-chip、空态单一来源）

---

## 10. 个人喜好多模型（2026-12-28 0.9.0 产品与职责统一口径）

支持按不同喜好训练多个可命名模型，但**主模型与子模型是不同职责**，不是“多个同类打分器一起投喜欢/不喜欢”。

- **主模型全局唯一（只管整体 👍 / 👎）**：
  - 全局恰好 1 个 `kind='main'` 模型，固定排在模型列表第 1 位，徽标 `主模型 · 唯一`，不显示「删除」按钮（API `DELETE` 主模型只重置权重为初始主模型、保留唯一主模型槽位；`POST /models kind='main'` 幂等返回该唯一主模型 `alreadyExists=true`）。
  - 训练集只能来自**全部打星曲目**（一键自动全选，用户不可只挑部分喜欢曲目），训练时自动带上共享差评作负样本；主模型卡操作：`重新训练`、`暂停打分/恢复打分`（如权重在训）、`查看曲目`、`改名`（可按自定义名搜索找回并重复训练）。
- **子模型 = 某个文件夹歌单 / 风格的偏好推荐器**：
  - 数据源是用户选定的文件夹歌单（`sourceFolders` 绑定 + 可选 `includeSubdirs`）加上少量手动补充曲目（`manual`），并持久记录单首排除清单（`excludedPaths` / 模型 `excludedPaths`）。
  - 训练时同样导入共享差评作负样本帮助模型学会边界；**打分时子模型只输出两类票：正向风格推荐 `liked`（👍）或弃权 `abstain`（`—`），绝不输出 `disliked`**（`_model_vote` 后端强制约束，与子模型是否喜欢其他风格无关）。
  - 整体分组 `bucket` 规则：`dislikedVotes > 0`（即主模型投 👎）→ `disliked`；否则 `likedVotes > 0` → `liked`；两者都为 0 → `uncertain`。多个子模型都投 👍 也不能推翻主模型的 👎。
- **子模型全屏歌单选曲页（`#pref-pick-screen` `.ppk-screen`）**：
  - 从新建/编辑弹窗 `#pref-model-browse-pick` 打开，`z-index`（2147483400）高于模型编辑弹窗（2147483300）与训练面板；全屏铺满且不超出视口（`position: fixed; inset: 0`），顶部固定「✕ 取消」（`#ppk-cancel`）与「完成选曲 (N)」（`#ppk-done`），不叠浮窗、不锁死训练模块、不靠返回系统手势。
  - 支持页签 `文件夹 / 曲目浏览`（`data-ppk-tab="folders"`）与 `✓ 已选曲目`（`data-ppk-tab="selected"`）；面包屑 `[data-ppk-crumb]`、上一级 `#ppk-up`、根目录芯片 `[data-ppk-root]`、子目录勾选框 `.ppk-dir-check[data-ppk-bind-dir]`、进入目录 `.ppk-dir-main[data-ppk-enter]`；`✓ 全选并绑定本文件夹歌单`（`#ppk-bind-cur`）、`全选本页歌曲`（`#ppk-all-page`）、`取消本页勾选`（`#ppk-none-page`）、单首 `.ppk-file-check[data-ppk-file]`。
  - **排除记忆**：在已绑定文件夹里手动取消勾选某一首 → 加入 `excluded`，之后文件夹新增曲目通过「同步新曲」（`[data-model-act="sync"]`）或「重新训练」（`[data-model-act="train"]`）自动合并进来时，已排除的曲目仍然被排除（`bindFolderInto` 只有用户主动重新「全选并绑定」整个文件夹时才清空该文件夹内的排除）。再次打开选曲页时，被排除曲目复选框保持未勾选。
  - 关闭选曲页「完成」回填 `modelEdit.folders / manual / excluded` 并刷新 `#pref-model-merge-sum`（「合并后共 X 首曲目（文件夹歌曲 F + 手动补充 M，已排除 E 首）…」）与 `#pref-model-folder-count`（`N 个`）；若名称输入框为空，自动填入文件夹建议名。点「取消」不改 `modelEdit`。
- **训完自动参与打分，提供「暂停打分 / 恢复打分」**：
  - 新建或重训子模型结束后直接置 `status='published'` 且有 `hasWeights=true` → 状态徽标 `参与打分`，立即加入投票与顶部 `#pref-voters`（提示文案明确「子模型只投👍，👎由主模型决定」）。去掉「训完还要手动点发布才参与」的门槛。
  - 卡片按钮 `[data-model-act="publish"]` 在参与时显示「暂停打分」，点后变 `status='draft'` 但保留权重，徽标显示「已暂停打分」、按钮变「恢复打分」；暂停态改选曲保持暂停，参与态改选曲保持参与；API 对未训练模型直接 `publish(true)` 仍返回 400 保护。
- **模型评分展示规范（纯图标 + 数字 + 高对比色，禁止中文“喜欢/不喜欢/票”标签）**：
  - 适用位置：分析结果行投票芯片 `.pref-vote-chip`、文件列表第一列分析徽标 `.pref-row-badge[data-vote-badge="1"]`、投票明细小浮窗 `#pref-vote-pop`、分析分组标题图标。
  - 结果行投票芯片按票数展示 `👍 L`（`.pv-liked` / `.pv-l`）与 `👎 D`（`.pv-d`，有票时展示）或弃权 `—`，高对比绿 `#4ade80`（`--acp-like-fg`）与珊瑚红 `#f87171`（`--acp-dislike-fg`）；窄屏同样显示。
  - 文件列表徽标宽度固定在第一列槽位内（避免 `👍 L 👎 D` 双组撑爆 46px 槽位）：`bucket='disliked'` 显示 `👎 D`，`bucket='liked'` 显示 `👍 L`，弃权显示 `—`；未分析但有手动差评显示 `👎`、手动打星显示 `★N`；分析过的徽标一律带 `voteable` 与 `data-vote-badge="1"`，手动评价在 `title`（含「我的差评」「我的打星 N★」）备注，不覆盖模型票显示。点击徽标弹投票浮窗、不触发播放。
  - 小浮窗 `#pref-vote-pop` 固定在视口内（宽 `min(348px, calc(100vw - 16px))`、自适应贴边、避开状态栏与底坞/播放条/手势区，`max-height` 同步夹紧 + 内部滚动），分 `.pref-vote-pop-sec` 三组：`👍`、`👎`、`—`（弃权），每个投票模型在可见 `.pref-vote-model` 中**恰好出现一次**（`<b>` 内纯模型名 + `i.k-main`/`i.k-sub` 徽标 + `em` 真实分数）：主模型显示 `👍 X% · 👎 Y%`（同时给出推荐与排斥两个真实概率），子模型显示 `👍 契合 X%` 或 `— 契合 X%（未投）`；**全窗绝不出现中文「喜欢 / 不喜欢 / 未达阈值」，子模型行也不得含「排斥」字样**，最接近参考曲与相似度只放在行 `title` 属性中。已暂停打分模型的票在浮窗与缓存中立即消失（`_reconcile_votes_payload`）。
  - 手动评价入口（用户给歌打标）保留：分析行右侧 `★`（打星浮窗）与 `×`（一键差评）按钮、播放管理内 `#pf-pref-dislike` 等属于**输入侧**按钮，与模型输出的评分标签严格区分。

## 11. 播放暂停可靠性、通知栏控制与播放管理 VFx 面板（0.9.0 加固）

- **暂停 = 最高优先级的明确意图**：
  - 前端 `Player.pause()` 无条件执行 `openSeq++`（作废所有在途 `open()` / 队列切换请求的迟到回调）、设 `userPaused = true` 与 1.5s `pauseHoldUntil` 保护窗，并**双路齐停**（同时发网页 `<audio>` pause 与原生 `playbackPause`，不依赖前端缓存的 `hifi` / `hifiPlaying` 标志）；保护窗内轮询发现原生未停会立即补发暂停。
  - HiFi 起播在途时用户点了暂停，迟到的 `playbackQueue`/`playbackOpen` 响应会立刻发 `playbackPause` 撤销起播并直接返回；HiFi 模式下网页 `<audio>` 若触发 `play` 事件立即压停（单一输出通道保险丝）。
  - 拖动进度条（`seekRatio` / 播放管理进度条）只做定位，**暂停状态绝不自动起播**；切后台再回前台的自动续播仅在 `wasPlaying && !userPaused` 时生效（后台通过通知栏/媒体键暂停过就不会自动复活）。
  - 暂停恢复频谱不做定时盲恢复：`scheduleResume` 超时、`armWaitResume`、`onVisible`、`resumeStream` 在未播放时统一进入 `enterIdle()` 停算（每秒检查一次，重新播放 1 秒内自动恢复）。
- **原生 ExoPlayer 状态与通知栏幂等控制**：
  - 桥接状态同时返回 `playing`（物理出声 `isPlaying`）与 `playWhenReady`（播放意图），前端按钮图标与 `toggle()` 判定用 `playWhenReady`（**缓冲中 `isPlaying=false` 但 `playWhenReady=true`，此时点暂停必须发 `pause` 而不是误发 `play`/`resume`**）。
  - 通知栏自定义动作拆成幂等 `AUDIO_CPM_PAUSE` / `AUDIO_CPM_PLAY`（按钮按 `playWhenReady` 显示），`onStartCommand` 统一返回 `START_NOT_STICKY`（服务被回收重启后绝不重投 toggle 或自动起播）。
  - CPU `PARTIAL_WAKE_LOCK` 改由 `onPlayWhenReadyChanged` 持有：缓冲期继续持有 CPU 锁避免 Doze 限频导致断流「一卡一卡」，真正暂停（`playWhenReady=false`）才释放。
  - `hydrateNative()` 只在原生确有播放意图（`playWhenReady`/`playing`）时接管，原生暂停残留的旧曲目不会劫持当前网页播放。
- **播放管理 VFx 选项面板**：
  - 「频谱 / 声谱 / VFx」为**三选一互斥标签**：当前展示谁，谁才有 `.active` 高亮；`VFx` 按钮高亮只表示面板展开，不再与总开关混淆（总开关状态用 `vfx-off` 半透明与 `title` 表达）。
  - 点 `VFx` 展开面板时：收起播放列表与声谱画布、窗口自动撑高（并上移 `top` 保证完整落在视口内），VFx 面板标题栏之下整块主体区域都用于展示选项；点「频谱/声谱」立即收起 VFx 面板并展示对应谱面；进目录/专辑视图也自动收起 VFx。
  - `#pf-vfx-sec` 位于 `.pf-body` 内，`#pf-vfx-body` **只挂 `.vfx-body` 类**（不挂 `.pf-sf-body`，避开 `.pf-sf-sec .pf-sf-body{display:none}` 规则导致列表不显示），可纵向滚动（`padding-bottom` 避开右下缩放手柄）。
  - 效果分组默认全部折叠成紧凑单行（说明单行省略，完整说明在 `title`），点 `▸` 展开参数组后重绘保持展开状态与滚动位置，正在拖动滑块时不销毁重建 DOM；切换「效果 / 元素 / 调参」内部 tab 时滚动归零；调参页读数条在窄面板内为单列自适应布局不重叠。

### 11.1 0.9.0 原生与通知栏补强（不回归暂停后自启 / 一卡一卡 / 通知栏失灵）

- **通知栏按钮严格对齐 Media3 1.5.1 协议**：自定义通知按钮的 `PendingIntent` 必须是 `Intent(MediaSessionService.SERVICE_INTERFACE / ACTION_MEDIA_BUTTON)` 且 `setComponent(PlaybackService)`、`putExtra(EXTRA_KEY_EVENT, KeyEvent(ACTION_DOWN, keyCode))`，带 `FLAG_IMMUTABLE`；仅 `KEYCODE_MEDIA_PLAY` 在 API≥26 用 `getForegroundService`，其余（`KEYCODE_MEDIA_PAUSE`、`KEYCODE_MEDIA_PREVIOUS`、`KEYCODE_MEDIA_NEXT`）用 `getService`，避免 Media3 对 `PLAY_PAUSE` 的双击延迟分发。`PlaybackService.onStartCommand` 对媒体键事件先交 `super.onStartCommand`（由 `MediaSessionService` 解析会话并分发），返回 `START_NOT_STICKY`；拉起前台服务兜底 `pendingFgsStart` 时立即 `ensureForegroundNow()`，防止前台服务启动超时 ANR。
- **跨通道用户意图单调时钟与代际锁**：`PlaybackService` 记录单调递增 `userIntentAtMs` 与 `userPauseSeq`/`userPlaySeq`（`onPlayWhenReadyChanged` 中 USER_REQUEST/REMOTE 等用户原因更新）；网页 `Player.syncExternalIntent` 只在外部意图更新时同步 UI 与暂停态，慢轮询旧快照不回写覆盖用户刚点的暂停。`AudioCpmBridge` 维护 `intentEpoch` 与 `userPausedNative`，`open/play` 入队前和 `prepare()` 后双重校验 epoch（不匹配立即 `p.pause()`），主线程回调超时后的迟到任务用 `AtomicBoolean cancelled` 拦截执行。后端 `native_bridge.py` 用 `_ctrl_lock`（`RLock`）串行化 open/queue/control/queue_play，状态查询非阻塞单飞（忙时返回 `ok:false, error:'state_busy'`，前端直接忽略本次快照）。浮窗服务返回 `START_NOT_STICKY`。
- **AAudio 原生层（HiFi 模式）防自启与防一卡一卡铁律**：
  1. `playing/paused/closed/baseFrames` 全部 `std::atomic`；`nativePause` 先置 `paused=true, playing=false` 再 `requestPause`（仅 STARTED/STARTING/PAUSING 合法状态）。
  2. `nativeWrite` 入口检查 `closed` 与 `paused`（暂停直接返回 0）；**绝不从写数据或 flush 里调用 `requestStart`**（消除「缓冲/flush 完自动又播起来」）；单次调用最多写 20ms 帧量、超时 10ms，遇到部分写/超时立即返回已写字节数让出解码线程锁，由 `AaudioAudioSink.drainPipeline()` 保留剩余字节并在硬件满时跳出本轮循环，杜绝底层阻塞造成的断续卡顿。
  3. `nativeFlush` 先 `playing=false, paused=true`，确认落到 `PAUSED/STOPPED` 后才在 `OPEN/PAUSED/STOPPED` 调 `requestFlush`，等待 `FLUSHING` 状态结束（最长 30ms）后再锚定 `baseFrames = getFramesRead()`；`positionAdvancingSent` 每个播放周期只回调一次 `onPositionAdvancing`，`handleDiscontinuity` 同步重锚 `startMediaTimeUs`。
  4. 标签提取 `MediaMetadataRetriever` 只允许在专用后台单线程 `acpm-meta` 执行（主线程未命中缓存直接用文件名，绝不同步读大文件）；通知刷新 60ms 防抖合并。

### 11.2 VFx 面板真实控件与可视布局补充（0.9.0）

- **禁止假开关**：`row(opt)` 只有当 `typeof opt.change === 'function'` 时才渲染 `.vfx-switch`；「高级」分组（`data-grp="adv"`）内含计算上限与节奏下拉框，**分组头不显示开关**，只有 `.vfx-caret` 负责展开/折叠 `.vfx-group-body`。所有下拉框统一类名 `.vfx-select`。元素卡 `CoverFx.OVER_KEYS[k]` 为空直接跳过、标签信息缺失时用「全部场景」兜底，任何一张卡异常都不能阻断后续元素卡渲染。
- **开关原地同步与 DOM 存活**：普通参数开关（`data-fx="light"`、`master`、`shim` 等）变化走 `syncAll() -> syncFxControls()` 原地同步 `checked` 与调参组件，不整表 `paintFx()` 销毁正在交互的节点；只有改变子项结构的开关（如 `shimAuto` 跟随节奏 ↔ 手动滑杆组切换）才重绘对应分组内容。
- **VFx 与频谱/声谱互斥**：`vfxOpen()` 为真时所有 `#pf-sf-sec .pf-sf-mode` 去掉 `.active`、`#pf-vfx-btn` 保持 `.active`；点击任一频谱模式按钮或再次点击 `#pf-vfx-btn` 收起 VFx 后恢复当前谱面模式唯一高亮。VFx 打开期间暂停 10 秒闲置降暗（不隐藏 `.pf-sf-head`，不盖 `.pf-idle-guard` 拦截层）；VFx 参数区 `.pf-vfx-sec` 允许纵向滚动且最小可视高度充足，`.vfx-row` 允许换行、说明文字不截断成单行省略、参数滑杆占满整行宽度（实测轨道宽度 >140px）。

## 12. 喜好分析封面回退与 AIFF 波形（0.9.1）

- **喜好分析缩略图**：`preference.js` `resultRowHtml` 对所有行输出 `<img class="lib-thumb" data-thumb=".../api/thumb..." data-fbcover=".../api/folder_cover..." onerror="ThumbMgr.onCoverError(this)">` 叠在 `.lib-ico-fb` 占位符号上；`ThumbMgr.onCoverError` 先试目录封面（回退一次），再失败才隐藏 `<img>` 露出占位图标。内嵌封面曲目走 `/api/thumb`，无内嵌封面曲目走 `/api/folder_cover?path=<目录>`。
- **AIFF / AIFC 波形与播放**：`/api/waveform` 对 `.aif/.aiff/.aifc` 优先用 `waveform.py` `_peaks_aiff`（mmap 纯 Python 直读 `sowt` 小端及 `NONE`/`twos`/`in24`/`in32` 大端 16/24/32bit PCM，抽 160~512 峰值，约 20ms，缓存戳 `v4|`），失败再走 ffmpeg 兜底；`aiff.py` `parse_header` 支持 `NONE/sowt/twos/in24/in32/fl32/FL32` 使后端 WAV 流式重封装正常供 Chromium 播放。播放后窗口 `#pf-wave-base`、正在播放行 `.row-wave`、底部条 `#pb-wave-base` 三处均渲染真实波形。

## 13. 触屏滚动、底部安全区与多窗层级契约（0.9.2–0.9.3）

- **触屏纵向滚动单容器（0.9.2）**：文件浏览「喜好分析」`#browse-pref-view` 是唯一纵向滚动容器（`overflow-y:auto; overscroll-behavior:contain; touch-action:pan-y`）；内层 `.pref-result-list` 与任务中心 `.pref-tc-list` 必须 `overflow:visible; max-height:none`，禁止恢复 `350px` 内嵌滚动 + `overscroll-behavior:contain`（Chromium 触摸锁存会导致滑到底回不来顶）。`.bpv-tags` 横向单行横滑；重绘保持 `scrollTop`、滚动时收起投票浮窗、触屏位移 >10px 后 450ms 内抑制行点击防误播（桌面鼠标点行播放/seek 不变）。
- **底部手势导航安全区 `--sab` 链（0.9.3）**：Android WebView 中 `env(safe-area-inset-*)` 被原生清零，底部避让必须用 `var(--sab, 0px)`：
  - 底部播放条 `#player-bar` 的 `bottom` 固定为 `var(--sab, 0px)`，整条播放条（含 `#pb-seek` 进度条与底部时间行）位于手势热区上方。
  - `--wt-pb-h` 由 `WinTiles.applyLayout` 统一计算并写入根节点，语义是**底坞底边距屏幕物理底边的距离**：播放条可见时 = `vh - pb.getBoundingClientRect().top`（含 `--sab` 与播放条实际高度），播放条隐藏时 = `cssVarPx('--sab')`。
  - 由此自下而上形成零重叠、零缝隙层级链：`[系统手势区 --sab] → [#player-bar] → [底坞 #phone-module-dock] → [Toast #toast-wrap / 模块抽屉 #module-menu]`。
  - 设置弹层 `body .sheet-overlay` 上下左右 padding 分别加 `var(--sat)/var(--sab)/var(--sal)/var(--sar)`，`body .sheet` 的 `max-height` 扣除 `--sat` 与 `--sab`。
- **Toast 与浮层层级（0.9.3）**：`body.wt-dock-on` 下 `#toast-wrap` 的 `bottom` 为 `calc(var(--wt-pb-h, 0px) + 58px)`，`z-index: 2147483550`，不被底坞或窗口遮挡。投票明细小浮窗 `.pref-vote-pop` 的 `z-index` 为 `2147483200`（高于工作台窗口 `40+idx`，低于模型编辑弹窗 `.pref-overlay` 的 `2147483300`），定位时底部上限 `botLim` 取 `vh - --sab` 与可见底坞、可见 `#player-bar` 顶边减间距的最小值；下方放不下时放到投票芯片上方，再不足夹在 `[padTop, botLim - h]`。右滑返回提示胶囊 `.ac2-swipe-hint` 的 `top: calc(var(--sat, 0px) + 48px)`、`z-index: 2147483500`，不落在状态栏里。
- **多窗可见性与自动切歌不抢焦点（0.9.3）**：芯片临时铺满（`focusMod`）时其余已开窗口以 `opacity:0; pointer-events:none` 收起（不改 `hidden`）。
  - `WinTiles.noteModuleActivated(mod)` 只做 `activeMod` 同步与重排，**不清 `focusMod`**（它会被程序化 `App.openModule` 调用，不能劫持用户当前铺满窗）。
  - 用户显式从「模块菜单」点选模块（`[data-mod]`）或点菜单「喜好分析」快捷跳转（`data-jump="prefview"`）、在曲库选曲页点「完成回模型训练面板」（`lib-pick-done`）时，先 `App.openModule(mod)` 再调 **`WinTiles.revealFromUserAction(mod)`**：清空 `focusMod` 回到多窗总览（保持「菜单开窗回总览、窗口按数量增多同屏」的 0.9.1 契约），让目标窗即便已在后台 `opacity:0` 也立即可见可点。
  - **自动切歌永不抢 UI 焦点**：自然播完自动切歌入口 `App.autoplayNext()`（`playNext`/`playRandom` 传 `{quiet: true}`）与原生队列切歌同步 `player.js` `adoptNative`（`App.onPlayed(p, {quiet: true})`）一律走 quiet，绝不调用 `openModule('play')` 弹出播放管理窗口或改变 `focusMod`；只有用户显式点歌（非 quiet）且当前处于窗口播放模式时才按原契约自动拉起播放管理。

## 14. 模型度量与风格挑歌、依赖中心、连播与键分离契约（0.10.0）

- **音色特征与模型结构（v5-neural，后端 `backend/pref_models.py`）**：
  - 统一特征向量 `cv`（851 维）= MusicNN 753 维音色表征 + 32 维乐器/人声/风格/情绪概念 + 66 维 16kHz 声学特征；语义主导权重（乐器/人声/风格/情绪 75%、音色嵌入 15%、声学 10%）。所有推理使用外置 MusicNN 双词表模型（MTT+MSD）与 TFLite C 运行时（`tflite_capi.py` ctypes C API），16kHz 波形解码与纯 Python log-mel 预处理由 `backend/audiodecode.py`、`backend/musicnn_mel.py` 提供。
  - 主模型（`main_mlp_v5`）使用用户**真实打星星级**训练（1–5 星映射连续喜欢/排斥目标）并融合共享差评做整体听感把控，96 维输入（32 维声学 + 64 维语义概念）；全局唯一且唯一投 👎。
  - 子模型（`sub_style_metric_v1`）以参考集相似度衡量「像不像这个风格」：多簇球面 K-means 子风格原型 + top-k 加权 kNN 相似度 + 留一/背景联合校准阈值（`threshold`）与温度（`temp`）缩放成 `styleMatch`（0–100%）与推荐概率 `p_match`；`p_match >= 0.5` 投 👍，否则弃权 `—`，永不投 👎。
  - 权重对象只保存参考曲元数据与原型/校准参数（不内嵌全部原始大向量副本）；推理参考向量从 `cv_by_fp` 特征库映射恢复。修复过多簇分支 `_spherical_kmeans` 返回值二元组误按三元组解包导致的训练报错。
  - 历史缓存一致性：重训模型或发布模型后**不后台改写** `analysis_cache` 的 `votingSignature`，旧分析缓存因签名不同自然显示「历史缓存/可重算」（`stale=True`）；手动调整严格度时才同步重算签名匹配的未过期缓存。

- **模型卡严格度与「风格挑歌」视图**：
  - 已训练且为 `v5-neural` 的子模型卡片在投票说明下显示一行 `.pref-strict-row`：「风格松紧」+ 三个按钮 `data-strict-act="loose|standard|strict"`（当前档 `.on` 高亮绿，训练中禁用）+ 右侧参考数/子风格数/滤冲突数小字。切换调 `POST /api/preference/models/{id}/strictness` 后即时更新本地 `modelsData` 并重绘卡片，模型 `version` 不变。
  - 子模型卡动作行新增「风格挑歌」按钮（`data-model-act="stylepick"`，训练中或未就绪禁用），打开独立全屏弹层 `#pref-style-overlay`（`z-index` 与其它 `.pref-overlay` 同层）：
    - 顶部输入框 `#pref-style-dir`（可手填路径或点「用当前浏览目录」）+ 「开始挑歌」；松紧快捷三档 `[data-style-strict]`（与模型卡同源联动刷新）；筛选行 `只看风格推荐`、`包含子文件夹`（默认勾选）、上限 100/200/500 首（默认 200）。
    - 列表 `#pref-style-list`（`max-height:min(56vh,540px)` 内部滚动，保留头部输入工具可见）按 `styleMatch` 降序渲染，每行包含懒加载封面缩略图（`ThumbMgr.attach` + 目录封面回退）、序号与标题、「风格推荐」绿标（仅当该曲 `bucket==='liked'`）、`styleMatch%`、最接近的**非自身**参考曲（优先从 `refTop` 挑非同名项，自身则在参考集中时标注「参考曲：」）与相似百分比（后端 `refTop[].sim` 本身已是 0–100 数值，前端**严禁再乘 100**）。右侧 ★/× 打标按钮走全局打标处理器且不触发播放。
    - 点列表任意行（`[data-style-idx]`）把当前结果全部路径 `ctxPaths` 传入 `App.setSessionQueue` 并以 `{quiet:true, contextPaths:ctxPaths}` 调 `PlayMgr.play` 从点中曲开始顺序连播；关闭支持 ✕、点背景遮罩与 Esc。

- **依赖中心（第 12 模块 `deps`）与依赖缺失引导**：
  - 入口：场景栏 `+` 模块菜单「依赖」、底部快捷坞 `依赖` 芯片（色 `#4ade80`）、训练面板顶部 `#pref-deps-bar` 的「依赖中心 / 去下载音色引擎」按钮、任何训练/续跑入口遇到 `DEPENDENCY_MISSING` 时的自动跳转。
  - 卡片 DOM 契约：`#deps-card-<id>` / `[data-deps-card]`，按钮 `data-deps-act="install|uninstall|verify"`。头部 `.deps-card-title` `flex:1 1 100%` **独占整行**，状态徽章与版本号放在第二行，保证四宫格窄窗（~185px 宽）也不会把标题挤成竖排单字。
  - ExoPlayer 卡片带 `builtin` 徽章「内置核心」与文案「随 APK 内置提供 · 无需下载」，不提供下载/卸载；MusicNN / FFmpeg 支持下载安装（轮询进度条 800ms）、修复重装、卸载（二次确认）、深度校验。顶部工具栏有「一键补齐缺失（N）」「刷新远端清单」「重新巡检」，存在缺失时以高亮描边按钮突出。
  - `DepsCenter.openHighlight(ids)` 调 `App.openModule('deps')` + `WinTiles.revealFromUserAction('deps')` 回到多窗总览确保目标窗可见，再给对应卡片加 `.hl`（18 秒青蓝发光边框）并 `scrollIntoView` 到第一张高亮卡。
  - 后端依赖包约束：包 zip 大小与 SHA-256 必须与远端 `manifest.json` 完全一致才允许安装；解压防路径穿越与符号链接，所有 `.so` 强制 `chmod 0o755`；卸载只删依赖安装目录并调 `ffbin.refresh()` / `semantic` 缓存清理，不动用户音频与训练数据库。

- **列表自动播放下一首与播放上下文契约（0.10.0）**：
  - `<audio>` 的 `pause` 事件在**自然播完**时会先于 `ended` 触发且此刻 `audio.ended === true`：监听器必须先更新暂停图标/媒体会话，然后 `if (audio.ended) return;`，绝不能把它当成用户或蓝牙/系统的主动暂停去置 `userPaused=true`。`ended` 监听器开头 `if (hifi) return;`，随后仅在 `!userPaused` 时调 `App.autoplayNext()`。
  - 播放模式 `App.playMode()` 四态：`order`（顺序，播完当前列表末尾后若当前曲属于文件浏览目录则跨兄弟目录 `playNextFolder` 继续，否则自然停止）、`all`（列表循环，到末尾回到第 1 首）、`one`（单曲循环 `Player.replay()`）、`shuffle`（随机 `playRandom`，不连续重复同一首）。自然切歌一律 `{quiet:true}` 不弹播放窗、不抢 `focusMod`。
  - 上下文队列来源：凡从列表起播（文件浏览、曲库、喜好分析结果行、播放管理队列、风格挑歌、搜索列表）均把当前可见/排序后的路径数组传给 `contextPaths`；`App.setSessionQueue` 经 `cleanQueuePaths` 去重、去 `dav:`、仅保留音频扩展名并支持元素为路径字符串或 `{path}` 对象；原生起播经 `App.hifiQueue` 过滤掉 ExoPlayer 不支持的 AIFF 格式并计算当前曲下标，通过 `Api.playbackQueue(paths, index, startMs)` 下发给原生 ExoPlayer 多首队列。

