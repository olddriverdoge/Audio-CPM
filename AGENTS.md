# Audio-CPM 项目约定（本项目级）

> 产品已经历 0.8.x 多轮快速堆叠并做过整体架构与体验治理。**不再适用**旧的「单文件都 <500 行」「任何需求只做局部最小补丁」约定——恰恰相反，遇到局部矛盾或两套并行逻辑时，要回到整体数据流与模块职责设计解决根因，禁止继续叠补丁。

## 1. 架构与目录现状

- `ac_web.py`：启动入口，只 `from backend.cli import main`。
- `backend/`：Starlette 框架（不是 FastAPI）。
  - `backend/routers/`：HTTP 路由层（`Route` + `request.json()`）。**同步 IO（httpx / subprocess / 大文件 / 重计算）必须 `run_in_threadpool` 或放后台线程**，严禁阻塞事件循环卡死整个服务。
  - `backend/preference.py`：个人喜好模型、池、投票与选曲来源（`model_sources`）的核心状态机；`backend/routers/preference_api.py` 是薄 HTTP 映射层。特征与打分算法在 `backend/pref_models.py`（`cv` 851 维 = MusicNN 753 音色表征 + 32 乐器/人声/风格/情绪概念 + 66 声学，语义主导 75%，风格模型 `sub_style_metric_v3`）；品味模型（v10 MusicNN 原生高维风格图鉴）在 `backend/taste_model.py`（`taste_map_v5`：个体锚点 + 按同类相似度分布自适应阈值保守多风格簇 + 对称绝对相似度边界与显式待定 + 意境化簇名解释 + 2D 听感星图；主模型输入 919 维原生 MusicNN 向量，不再读取旧 `mx` 96 维压扁管道；`cv` 仍供风格子模型使用）；MusicNN 双词表（MTT+MSD）推理走 `backend/semantic.py` + `backend/musicnn_mel.py`（纯 Python 512 点 FFT + 稀疏 mel，APK 不装 numpy）+ `backend/tflite_capi.py`（纯 ctypes 调外置 `libtflite.so` C API，16kHz 解码 `backend/audiodecode.py`）；语义画像紧凑存储在 `semantic_profiles`（float32 + zlib）；曲库元数据编辑只写本机 `track_overrides` 覆盖层，不写回音频文件。
  - 外置依赖中心：`backend/deps.py`（下载/SHA-256 校验/原子安装/自检/manifest 合并）+ `backend/routers/deps_api.py`（`/api/deps/*`），线上依赖桶为 GitHub Release 固定 tag `deps-latest`（`make_latest=false`）；打包工具 `packaging/deps/build_deps.py`，前端在 `frontend/js/deps.js`（`DepsCenter`）。
  - `backend/jobs_core.py` / `jobs`：转码、重命名、元数据、封面批处理任务；`backend/storage/`：本地 + WebDAV 存储源；`backend/meta.py`：mutagen 标签读写（AIFF 走纯 Python）；`backend/ffmpeg.py` / `ffbin.py`：ffmpeg 封装与定位；`backend/native_bridge.py`：网页 ↔ 安卓原生桥接（含控制串行锁与状态单飞）。
- `frontend/`：`index.html` + `css/`（11 个样式表）+ `js/`（46 个经典脚本），按序加载、IIFE 命名空间、无前端构建步骤。
  - 模块注册与总入口在 `app.js`（`MODULE_REGISTRY` + `App.openModule` / `openModules`）；窗口布局与尺寸约束在 `winmgr.js`（`WinMgr.viewportBounds` 安全视口，在非浮窗窄屏委托 `WinTiles.safeArea()`）；手机/横屏自适应多窗与底部窗口坞在 `wintiles.js`（`WinTiles`；`phonework.js` 与 `phone-single` 已于 0.9.1 删除，严禁复活）；场景配置在 `scene_store.js` / `defaults.js`（场景恢复打开全部有效模块）。
  - 个人喜好 UI 在 `preference.js` / `preference.css`；播放条与原生桥在 `player.js`；播放管理面板与 VFx 切换在 `playpanel.js`；VFx 控件面板在 `vfxpanel.js`；动效参数状态在 `coverfx.js`。
- 安卓原生层：`packaging/android/app/src/main/java/com/github/olddriverdoge/audiocpm/`（`PlaybackService.java`、`AudioCpmBridge.java`、`AaudioAudioSink.java`、`FloatingPlayService.java`）与 C++ `packaging/android/app/src/main/cpp/aaudio_sink.cpp`（AAudio 输出）。

## 2. 产品与架构红线（违反视为返工）

1. **单一数据源与唯一渲染器**：同一份业务数据只能有一个权威来源；同一类 UI（如投票芯片、文件行徽标、模型卡）只允许一套渲染逻辑，禁止在多个模块复制后各自改文案/配色导致界面之间口径打架。修改前必须 `grep` 全前端找齐同一概念的所有展示点一起对齐。
2. **品味模型 / 风格模型职责铁律（v8 MusicNN，用户可见文案统一叫「品味模型」「风格模型」，详见 `docs/UI-DESIGN.md` 第 10、14 节）**：
   - 品味模型全局唯一（第 1 位、「品味模型 · 唯一」、不可删除、训练集固定全选打星曲目 + 共享差评），只有它有权投 👎。算法是 `taste_map_v5`（`backend/taste_model.py`，架构 `v10-musicnn-native-atlas`）「919 维原生 MusicNN 表征 + 个体锚点 + 多风格簇」：每首歌先独立记住，再从共同点提炼风格簇——新歌归入已有簇需 ≥ 自适应 `JOIN_T` 且与簇内成员有局部支持；零散池至少 **4 首** 彼此贴近（连接/内聚门槛按同类锚点两两相似度 q75 自适应，限幅 0.62–0.82 / 0.58–0.78）且与已有簇分得开（≤0.78）才保守成新簇；近重复（≥0.90）才合；大簇（≥8）自然裂成两拨（各≥4、内聚提升≥0.045）才自动拆；<4 首的簇解散回个体池。打分取「最相像的成熟风格簇」与「最像的个体喜欢锚点」的较大值作为喜欢证据（差评同理），留一校准 `tLike/tDislike/margin` 对称边界（`ds≥tDislike 且 ds-ls≥margin` 才 👎；`ls≥tLike 且 ls-ds≥margin` 才 👍；中间带待定，`ds>ls` 绝不投 👍），彻底废弃全局平均 MLP 主模型（旧 `main_mlp_v5` / `taste_map_v1` / `taste_map_v2` / `taste_map_v3` 由 `is_v5_model` 判旧并在后台无损重训升级，旧人工改名按成员重合度迁移；子模型算法为 `sub_style_metric_v3`）。**聚类完全由模型自决**：`weights.overrides` 只保留 `names`（人工改名/恢复自动名），不再支持合并/拆分/停用/移出/手动锁定；改名后重校准并同步 `_rescore_cached_rows_fast()` 刷新全部缓存。
   - 解释只展示主观意境的自然语言簇名与一句人话原因（`voteDetail[].explain/clusterName` → 行级 `explain/clusterName`），**严禁**在解释/簇名/浮窗里出现 BPM、百分比、阈值、维度等技术词；重训/改簇名后历史缓存解释同步刷新。
   - 「待训练 N 首」只是提醒，不设自动训练门槛；手动训练随时可用。自动更新只在低频轮询 + 充电且 SOC 达标 + **系统 CPU 负载空闲**（`/proc/loadavg` 每核负载，不看 app 内是否播放）+ 有待训练变化时触发；系统忙时不得让离线分析队列抢跑（先等空闲更新模型）。
   - 风格模型是风格参考集度量模型（`sub_style_metric_v1`：多簇原型 + top-k kNN + 留一/背景校准）：打分只投 👍 或弃权 `—`、**绝不投 👎**；训练完自动参与打分，界面提供「暂停打分 / 恢复打分」（不留强制「手动发布」门槛）。支持「宽松/标准/严格」三档免重训切换（模型 `version` 不变、只调阈值偏移 `±0.03`）；风格模型卡的「风格挑歌」打开 `#pref-style-overlay` 按 `styleMatch` 降序挑歌并带 `ctxPaths` 顺序连播。
   - 风格模型选曲走全屏选曲页（文件夹绑定全选 + 单首排除记忆 + 下次加曲自动同步追加），严禁小浮窗置顶盖住曲库、严禁把训练模块顶死或无法操作。
3. **UI 真控件原则**：没有真实回调/真实后端语义的控件绝不渲染成开关（如「高级」分组只有下拉参数，头行只给折叠箭头）；按钮文案必须与点击后的真实行为一致，改完必须用真实点击验证后端状态确实改变。
4. **播放可靠性铁律（详见 `docs/UI-DESIGN.md` 第 11 节）**：
   - 用户「暂停」是最高优先级意图：任何慢回调、迟到网络响应、状态轮询快照、flush/写缓冲都不得撤销用户暂停或让原生播放器自行 `requestStart`。
   - 通知栏按钮 PendingIntent 遵循 Media3 `ACTION_MEDIA_BUTTON` + `ACTION_DOWN` `KeyEvent` 协议；服务不被 `START_STICKY` 重投播放；`MediaMetadataRetriever` 不在主线程同步读文件；AAudio 写缓冲限时限量让出锁。
5. **保留原全部 11 个功能模块 + 第 12 个「依赖中心」（`deps`）与「场景配置」，窄屏默认多窗同屏而非单主窗（0.9.1 契约，0.10.0 扩展）**：`deps` 已同步加入 `wintiles.js`（`WIN_ID/LABELS/SHORT/COLOR`）、`scene_store.js`（`LABEL/VALID_MODS/WIN`）、`adaptive.js`（`WIN`）与 `app.js` `MODULE_REGISTRY`；窄屏（宽 ≤820px 或高 ≤520 且宽 ≤1100，非 `?float=1`）由 `WinTiles`（`body.wt-dock-on`）把全部已打开窗口自动平铺为分层/宫格（默认 `auto`：2 窗两行、4 窗四宫格，可切 `rows/grid/free`）。禁止再写 `phone-single` 强制只开一个窗、禁止删掉用户模块或场景能力；底部窗口坞芯片与当前真实打开的窗口严格一一对应（关窗即删芯片、带 `×` 关闭），每模块专属 `--mc` 颜色；**严禁自造第三块播放条**——底部播放条只有 `#player-bar`，由播放管理左上角「模式」（`#pf-view` → `bar-wave`/`bar-title`/`window`）控制，底坞在底条可见时自动贴到其上方（`--wt-pb-h`）；播放窗口方形与 `.pf-bg`/`contain` 封面完整不可破坏。
6. **原生安全区首帧生效与底部 `--sab` 链（0.9.3 红线）**：`MainActivity` 清零 WebView `env(safe-area-inset-*)` 并下发 `--sat`/`--sab`/`--sal`/`--sar`（下发后显式调 `WinTiles.scheduleLayout(0)`，`WinTiles` 另有根节点 `style` MutationObserver 兜底）；`.hdr` 必须在最后加载的 `workbench.css` 末尾以 `body .hdr` 保持 `height:auto; min-height:calc(37px + var(--sat,0px))`，严禁固定 `height:37px`；全屏页（如 `.ppk-screen`）、弹层（`.pref-overlay` / `.pref-model-sheet`）、右键菜单、投票浮窗一律避开 `--sat`/`--sab`/`--sal`/`--sar`。**底部严禁用 `env()` 代替 `var(--sab)`**：`#player-bar` `bottom:var(--sab,0px)`；`--wt-pb-h` 语义统一为「底坞底边距屏幕物理底边的距离」（播放条可见时 `vh - pb.top` 含 `--sab`，隐藏时为 `cssVarPx('--sab')`）；底坞坐在 `#player-bar` 上方（无播放条时坐在 `--sab` 上方），Toast（`body.wt-dock-on #toast-wrap` `bottom:calc(var(--wt-pb-h)+58px)`，`z-index:2147483550`）与模块抽屉依次在其上；`body .sheet-overlay` / `body .sheet` 同步避让 `--sab`。
7. **触屏单一纵向滚动与平铺几何唯一归属（0.9.2–0.9.3 红线）**：
   - 文件浏览「喜好分析」`#browse-pref-view` 是**唯一纵向滚动容器**（`overflow-y:auto; overscroll-behavior:contain`），内部 `.pref-result-list`、任务中心 `.pref-tc-list` 一律 `overflow:visible; max-height:none`（禁止恢复 `350px` 内嵌滚动 + `overscroll-behavior:contain`——Chromium 触摸锁存会锁死在不可滚内层导致滑到底回不来顶）；`.bpv-tags` 横向单行横滑；重绘保持 `scrollTop`、滚动收起投票浮窗、触屏滑动 >10px 后 450ms 内抑制行点击防误播（鼠标点行播放/seek 不变）。
   - `WinTiles.tiledActive()` 为真时，窗口几何与层级**只能由 `WinTiles.layoutAll()` 写入**：`WinMgr` 的 `persist`/`apply`/`fit`/`place`/`raise`/`zoomAt`/`reclampAll`/拖窗/pinch/手柄缩放全部让位，`onRotate` 走 `WinTiles.layoutAll()`，`app.js` 全局画布 pinch/pan 让位；芯片临时铺满（`focusMod`）真铺满整个 `safeArea()`（含 `--sab` 避让），非排布窗口用 `opacity:0; pointer-events:none` 视觉收起而不改 `hidden`（保持芯片 1:1）。`WinTiles.noteModuleActivated` 只做 `activeMod` 同步不清 `focusMod`；用户显式菜单开窗 / `data-jump="prefview"` / 曲库「完成回模型面板」（`lib-pick-done`）在 `openModule` 后调 `WinTiles.revealFromUserAction` 回多窗总览使目标窗立即可见；横向溢出芯片条只改 `chipsEl.scrollLeft` 露出激活芯片。
   - **自动切歌永不抢焦点**：`App.autoplayNext()`（自然播完）与 `player.js` `adoptNative`（原生队列切歌同步）必须以 `{quiet: true}` 调 `PlayMgr.play` / `App.onPlayed`，严禁弹出 `openModule('play')` 覆盖或抢占用户正在专注的 `focusMod` 窗口。
   - 投票小浮窗 `.pref-vote-pop` `z-index:2147483200`（高于工作台窗口、低于 `.pref-overlay`），底部 clamp 到 `min(vh - --sab, 可见底坞顶, 可见播放条顶) - pad` 且 `max-height` 同步夹紧内部滚动，下方放不下放芯片上方；保持**恰 3 个** `.pref-vote-pop-sec`、每个模型恰好 1 个 `.pref-vote-model` 且 `<b>` 内纯模型名，`textContent` 严禁出现「喜欢」「不喜欢」「未达阈值」，子模型行不得含「排斥」；品味模型（v6）行只显示 👍/👎/— + 意境化风格簇的一句解释（`.pref-vote-model em.em-explain`，不出现百分比/阈值/维度），风格模型显示 `契合 X%`；旧缓存无解释字段时才退化为 thumbs；`.ac2-swipe-hint` `top:calc(var(--sat,0px) + 48px)`、`z-index:2147483500`（详见 `docs/UI-DESIGN.md` 第 13、14 节）。
8. **外置依赖轻量化与连播/键值分离铁律（0.10.0 新增）**：
   - APK 严禁内置 `musicnn_*.tflite`、`libtflite.so`/`libtensorflowlite_jni.so`、`libffmpegbin.so`（CI 强断言且体积 `<24MB`）；也严禁给 Chaquopy 增加 `numpy` 等大轮子（MusicNN mel 用纯 Python 标准库实现）；ExoPlayer 静态内置并在依赖中心显示为「内置核心」卡。遇 `DEPENDENCY_MISSING` 必须跳转 `deps` 模块并高亮缺失包，不能只弹报错。依赖包 zip 旧版本永不删，只原子更新 `manifest.json`。
   - APK Chaquopy Python 3.14 只装 `starlette/uvicorn/httpx/mutagen`：`backend/` 产品代码严禁顶层 import `numpy/torch/pydantic/PIL` 等未打包三方库（开发期 ai_edge_litert 路径才惰性 import numpy；Android 推理走 `tflite_capi.py` ctypes C API，mel 用 `musicnn_mel.py` 纯 Python）。
   - `<audio>` 自然播完时浏览器先派 `pause`（此时 `audio.ended===true`）再派 `ended`：`pause` 监听在 `audio.ended` 时**必须直接 return**，绝不可置 `userPaused=true`，否则 `ended` 连播被永久拦截；`ended` 监听与回前台续播兜底都须防 `hifi`/已结束重入。
   - 播放顺序模式（`ac2_play_mode`：`order/all/one/shuffle`，出厂默认 `order`）与音频输出通道（`ac3_audio_out_mode`：`web/system`）**严格分键**，严禁共用同一 localStorage 键互相覆盖；`contextPaths` 传入 `contextPaths` 一律为路径字符串数组（文件对象先 `.map(f => f.path)`）。
   - 传给原生 Java `play`/`setQueue` 的路径必须是真实文件系统路径而非 `local:` 存储 URI：`native_bridge.py` 与 `AudioCpmBridge.localFsPath` 双层剥除 `local:` 前缀，任何新增原生播放桥调用都必须复用 `_local_fs_path`。
   - 测试短音频（fixture `Track One.flac` 2s）会自然播完并触发真实连播：凡是断言「手动评价固定曲目」的用例，必须先 `Player.pause()` 固定 `Player.current`，严禁假设 `Player.current` 停留在前一个测试的曲目。
   - **依赖安装并发与中转铁律（0.10.1）**：`_INFLIGHT` 集合是下载安装并发互斥的唯一真源，`_STATE[pid]['running']` 仅作 UI 展示，**严禁**再在 `install_sync` 开头用 `_STATE['running']` 做互斥判断（0.10.0 曾因此把后台线程自己刚写的 `queued/running=True` 当成已有任务直接 return，永久卡「排队准备下载…」）。后台入口必须 `start_install` 先 `_claim_install(pid)` 再 `install_sync(pid, _claimed=True)`，释放必须放在 `try/finally` 的 **`finally` 块内部**（不能放在 `finally` 块外面，否则 `try` 内的 `return` 会让它永远执行不到）。下载默认 GitHub 直连优先、失败/超时/低速/SHA 不符自动切中转（`_DEFAULT_RELAY_PREFIXES`，`AC2_DEPS_RELAYS` 可覆盖），SHA-256 与大小强校验不可绕过；修改依赖下载后必须跑真实 HTTP `/api/deps/install` 与 `/api/deps/install_missing` 回归（`api_regression.py` 已内置本地依赖源，严禁只直调 `install_sync` 充数）。
   - **原生 AAudio Sink 连播契约（0.10.1）**：歌单相邻曲目无缝起播时 ExoPlayer 调 `handleDiscontinuity()` 而非 `flush()`，其中必须重置 `eosQueued/ended/lastReturnedPositionUs`、按需 flush Java pipeline 并在下一首个 buffer 时 `nativeReanchor` 对齐硬件写帧基准，否则第 2 首开场即 `isEnded=true` 位置串上一首；`isEnded()` 必须同时满足 Java pipeline 排干与 `nativePendingFrames==0`；C++ `nativeWrite` 在暂停态不得丢弃字节。宫格 `grid` 在竖屏必须 2–3 个优先上下分层、4 个 2×2（`docs/UI-DESIGN.md` 第 2 节）。
   - **TFLite C-API 动态输出铁律（0.10.2，0.13.0 MusicNN 多维输入）**：`backend/tflite_capi.py` 绝不能在 `AllocateTensors` 后缓存输出张量的指针/字节数——动态形状输出必须每次 Invoke 后重新 `GetOutputTensor`/`TfLiteTensorByteSize` 再复制（0.10.1 真机 `TfLiteTensorCopyToBuffer 失败：1` 的历史根因）。MusicNN 走多维输入 `[1,96,187]`（`input_shape` + `ResizeInputTensor` reshape）与单输出 `[1,1556]`（50 logits + 753 mean + 753 max）；改 ctypes 封装必须跑 `packaging/tests/cloud/runtime_capi_regression.py`（动态输出假库 + MusicNN 多维输入假库 + 真实双模型契约）；云端 Python 引擎（ai_edge_litert）路径通过不代表真机 ctypes 路径通过。
   - **原生 AAudio Sink 播放意图铁律（0.10.3）**：`AaudioAudioSink` 必须维护 Media3 契约的 `playing` 意图（play→true，pause/reset/release→false，flush/configure 不改，同 `DefaultAudioSink`）。歌单自动下一首时 ExoPlayer 不会再调 `play()`，而新曲目格式变化/解码器重建会调 `configure()` 重开 AAudio 流（`setPreferredDevice` 同理），因此 configure 成功后、handleBuffer 首帧锚定处、handleDiscontinuity 处、切设备后都要在 `playing==true` 时立刻 `nativeStart` 新流；暂停态 configure 绝不能自启。C++ `nativeStart` 必须幂等，`nativeWrite` 对非 STARTED/STARTING/PAUSED/PAUSING 状态返回 0 背压。改 sink 必须跑 `.verify091/audiotest` 的 `PlaylistTransitionSimTest`（红绿仿真，链接真实 java+cpp）。
   - **品味模型风格图鉴与解释铁律（0.12.0，0.13.0 升级 MusicNN）**：`backend/taste_model.py` 的 `train_taste_map` / `score_taste` / `build_style_map` / `_calibrate` 是主模型唯一算法路径，禁止回退全局 MLP 或「手动标签覆盖模型票」。每首打星/差评曲目必须保留为个体锚点参与打分；不得为了凑多风格强行把歌塞进不贴近的簇，新风格至少 4 首彼此贴近且与已有风格分开才转正。`overrides` 仅保留 `names`（改名/恢复自动名），**禁止恢复合并/拆分/停用/移出等人工聚类操作**；重训按簇 id 保留人工改名，旧 v6 改名按成员重合度迁移。风格命名与解释必须是自然语言意境词，不出现 BPM/百分比/阈值/维度/数字后缀「其二」；命中成熟风格时解释引用意境名，仅个体锚点时如实说「还没形成固定风格」。新打星重训后喜欢曲目必须能被自己所属簇或个体锚点判为 👍（相对差评边界不能因平均模板把它拖去 👎）。改动后跑 `api_regression.py` 的 `taste style atlas: explanation, rename/reset, map coords, model-owned clustering`、`taste model v7 conservative clustering + individual anchors + style map` 与 `auto training follows the same charging/SOC + system-CPU-idle gate`；UI 回归覆盖待训练提醒条、「我的风格」统一列表/倾向筛选/星图节点点击/改名与恢复自动名、解释浮窗。
   - **重训后历史分析必须自动重评铁律（0.10.4）**：模型权重变化（训练完成、切严格度）后，必须用 SQLite 缓存特征（embeddings/semantic）重评 `analysis_cache` 全部行并在训练态置 `done` 之前完成（`_rescore_cached_rows_fast` 同步调用），否则用户「打星→重训」后仍看到旧「不喜欢」标签。重评必须逐条降级：单行缺特征只保留该行并标 `voteNeedsRefresh`，严禁因一行缺特征跳过整份目录缓存。`_rescore_cached_rows_async` 必须排队重跑（`_rescore_pending`），不得静默丢弃触发。回归：`api_regression.py` 的 `training re-scores cached analysis history…` 与 `re-starring a disliked track refreshes cached analysis after retrain`。

   - **品味模型原生高维与显式待定铁律（0.14.0）**：`pref_models.FEATURE_VERSION='musicnn-native-v3'`，主模型输入 `NATIVE_DIM=919` = 100 维 MusicNN 原始标签概率（权重 0.65，**直接单位化，禁止按曲库做逐标签 z 分数/减曲库均值**，否则同风格曲库会把共同风格方向抹成噪声）+ 753 维逐曲去均值音色嵌入（0.25）+ 66 维声学块（0.10）；`native_stats` 的 `tagMean/tagStd` 只用于簇命名与解释，不参与向量相似度。`is_v5_model` 只接受 `taste_map_v5` / `sub_style_metric_v3`，旧 v4/v3/v2/v1 品味模型在后台升级完成前统一按 `pending_upgrade` 投待定（不得新旧向量错位硬算），升级完成后同步重评全部缓存。喜欢/避雷簇都生成概念画像与不撞名的意境名。阈值必须用原生绝对余弦尺度校准 `tLike/tDislike` 与对称 `margin`（证据弱或两边证据接近一律「待定」；禁止按背景普通歌曲做 z 归一化，否则曲库里有同风格普通歌会把真正喜欢的歌压成待定），展示概率必须与最终投票一致（两类证据均存在时用互补概率，待定显示 50/50）。回归：`api_regression.py` 的 `taste model v10 native MusicNN feature space and explicit uncertainty`、`taste_v9_centered_rep_and_vote` 与 `re-starring a disliked track refreshes cached analysis after retrain`。
   - **MusicNN 语义识别与本地元数据铁律（0.13.1）**：丢弃 YAMNet；外置依赖固定 `musicnn` 包（`musicnn_mtt.tflite` + `musicnn_msd.tflite` + `libtflite.so`），`SEMANTIC_VERSION='musicnn-dual-tflite-1'`，100 个音乐标签 + 32 个四组概念（乐器/人声/风格/情绪）+ 753 维音色表征；MusicNN 识别层定义不变；品味模型消费方式已由 0.14.0 原生高维铁律接管（不再读取 32 概念/旧 96 维 `mx` 压扁管道）；`cv` 851 维继续供风格子模型使用，`rep_feature_version` 为 `musicnn-native-v3`。`preference._init_db` 在 `semantic_pipeline_version` 变化时清空旧模型/分析缓存/离线队列/语义缓存并写 `upgrade_retrain_pending`、清空 `last_train_event_id` 等游标，但保留 `feedback_events`、`dislike_archive`、`embeddings`。元数据编辑（单曲 `/api/edit_tags`、批量 metadata 任务、重命名整理）只写 `track_overrides`（含任意字段 `extra`、显式清空墓碑），**绝不改写音频文件**；无内嵌标签的曲目按文件名/目录保守识别并标 `meta_pending`，通过 `/api/library/metadata/pending` 与 `/api/library/metadata/confirm` 确认；写回音频文件只能作为后续显式独立入口，不得混入编辑路径。

## 3. 改动定位与编辑纪律

- 改接口 → 先看 `backend/routers/*` 再进对应领域模块（如 `backend/preference.py`）；改存储 → `backend/storage/*`；改元数据 → `backend/meta.py`；改 ffmpeg → `backend/ffmpeg.py`；改原生播放 → 同时核对 `PlaybackService.java` / `AudioCpmBridge.java` / `player.js` 的 `openSeq` / `resumeSeq` / `userIntentAtMs` 意图链。
- 改界面 → 先查对应 `frontend/js/<module>.js` 与同概念其他渲染处（`grep -n` 找全），样式放对应 `frontend/css/*.css`，视觉变量与色板以 `docs/UI-DESIGN.md` 为准。
- 先 `grep -n` 锚点再按行窗口 `Read`；文件较大时按函数/区间读取，避免无意义整文件重读。已验证无误的逻辑不要顺手推倒重写。

## 4. 交付前强制验证（不点完不交付）

1. **静态检查全过**：
   - `python3 -m py_compile ac_web.py backend/*.py backend/routers/*.py packaging/tests/cloud/*.py`
   - `node --check frontend/js/<改过的每个 js>`
   - 改了 Java：用 `javalang` 或 Gradle 编译检查 + 跨类方法签名/资源核对；改了 C++：用 NDK `AAudio.h` 做 `g++ -std=c++17 -fsyntax-only -Wall -Wextra` 语法与类型检查（最终以 CI 真 NDK 编译为准）。
2. **官方云端全量回归全绿**（不能只做 curl 冒烟）：
   - `python3 packaging/tests/cloud/run_cloud_suite.py --report /tmp/suite_report.json`
   - 要求 `API` 与 `UI` 全 PASS、`page_errors == 0`、`console_errors` 无新增异常。新增/修改功能必须同步新增或更新官方断言（主不变量写进 `api_regression.py`，用户可见交互写进 `ui_regression.py`）。
3. **亲手真点全功能巡检（禁止冒充点击）**：
   - 用 Playwright `page.locator(...).click()` / `fill` / 键盘真实操作，**禁止 `force=True`、禁止在 `page.evaluate` 里直接 `.click()` 或调用内部业务函数冒充用户点击**。
   - 至少在 `390×844`（手机竖屏，验证 WinTiles 多窗平铺与底坞联动）、`1280×900`（桌面自由多窗）、`844×390`（横屏多窗）三视口逐个点开**全部 12 个模块（含依赖中心） + 场景配置**，执行核心交互；并在注入顶部 32px 带 `pointer-events:auto` 的真实状态栏遮罩下真点验证顶部按钮、设置弹窗、全屏选曲按钮不被挡住。
   - 每一步断言：工作窗/弹窗矩形在视口安全边界内、`document.elementFromPoint` 命中目标本身（不被浮层/置顶模块挡住）、操作后状态与数据真实改变、全程零 `pageerror`。
   - **截图后用看图工具亲自查看**文字是否挤压/截断、徽标颜色区分度、按钮是否重叠、用户是否能一眼看懂当前哪个是主模型、当前播放状态是什么。
4. **诚实标注验证层级**：云端 Linux VM 无 Android 模拟器/真机时，通知栏实体按键、AAudio 实机出声与功耗只能做到源码/协议/编译层验证 + Web 端桥接与状态逻辑验证，交付说明里必须明确列出「需用户在 Android 真机复核的项」，绝不声称已在 Android 真机点过。

## 5. 安全与提交边界

- 服务默认无鉴权：不要随手 `--host 0.0.0.0`；新增接口继续做路径/包名校验与存储白名单校验。
- 所有代码与文档在仓库内修改并随版本 commit；发版 tag `v*` 会触发 `.github/workflows/build-gradle.yml` 正式版签名构建。GitHub token 只从本机凭据读取使用，绝不回显、写进文件或提交到仓库。
