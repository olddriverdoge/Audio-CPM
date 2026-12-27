# Audio-CPM 工作交接文档（2026-12-27）

> **交接目的**：让下一位接手 Audio-CPM 的 Agent / 开发者在不依赖聊天记录的情况下，准确知道：
> 1. 项目当前处于什么状态、代码在哪、怎么跑起来和验证；
> 2. 当前正在进行的主线任务是什么、哪些已完成、哪些待做、哪些是已知问题；
> 3. 必须遵守的项目约定、用户偏好、设计约束和发布流程；
> 4. 跨 Agent 需要的工作环境依赖与凭据边界（**GitHub Token 等凭据只属于原会话，不在仓库、不在本压缩包**）。

---

## 0. 快速开始（TL;DR）

- **仓库**：`/home/user/Doubao/chats/38454051142355970/audiocpm-repo`（branch `main`，远端 `https://github.com/olddriverdoge/Audio-CPM.git`）
- **当前发布版本**：`0.8.32` / `versionCode 203`（tag `v0.8.32`，commit `7a74e46`）
- **权威设计文档（新增）**：`docs/UI-DESIGN.md`（前端信息架构 / 交互 / 视觉规范，**改界面前必读，改完同步回写**）
- **当前主线**：用户要求对**全部模块**做交互 + 前端 + 美术统一优化（「全部模块优化完交互和前端设计以及美术设计再通知我」），目前进行到中段，**不要现在就通知用户全部完成**。
- **测试入口**：`packaging/tests/cloud/run_cloud_suite.py`
- **发版流程**：改版本号 → 更新 CHANGELOG/README → 提交 → push main + tag → GitHub Actions `build-audio-cpm` 构建 → 下载 artifact APK → 创建 GitHub Release 上传 → 交付 APK。

---

## 1. 本地 / 跨 Agent 工作环境

### 1.1 环境快照（2026-12-27，环境 `vm`）

| 项 | 值 |
| --- | --- |
| 执行环境 | Linux x86_64（云主机 sandbox，env_id `vm`） |
| 工作目录（默认） | `/home/user/Doubao/chats/38454051142355970` |
| 仓库目录 | `/home/user/Doubao/chats/38454051142355970/audiocpm-repo` |
| Python | `Python 3.12.11`（`/opt/python3.12/bin/python3`） |
| Node | `v22.24.0` |
| Chromium（Playwright UI 回归） | `/usr/local/bin/chromium`（symlink → `/usr/local/bin/browser`） |
| 交付目录 | `/home/user/Doubao/chats/38454051142355970/dist/`（APK 放这里） |
| Agent 会话工作区 | `/home/user/.doubao/agent_mode/workspace/.sessions/38454051142355970/agents/m_0cwemG9W1g3` |
| 设计经验目录 | `/home/user/.doubao/agent_mode/workspace/experience/` |
| 磁盘 | 约 9.7GB 可用（`df -h /tmp`） |

### 1.2 凭据与敏感信息（重要）

- 本会话的 GitHub 凭据**只在本会话环境内**：
  - `$W/.ac2gh`：包含 `GITHUB_TOKEN_OVERRIDE=...`（**禁止打印、禁止提交、禁止打包进 zip**）
  - `$W/.ac2_git_cred.sh`：git credential helper 脚本（依赖上面的 token 文件）
  - `W=/home/user/.doubao/agent_mode/workspace/.sessions/38454051142355970/agents/m_0cwemG9W1g3`
- **跨 Agent 规则**：不要把任何 token/密码写进仓库、交接文档或 zip；如果新会话没有可用凭据，向用户申请，或确认原会话的 credential helper 仍可用后再操作。
- 远端 `git remote -v` 里显示的 `x-access-token@github.com` 不是有效 token 本身，push 时需要附加 `-c credential.helper="$W/.ac2_git_cred.sh"`。
- 读取 token 的常见方式（仅本会话命令内使用，不输出）：
  `export TOKEN=$(sed -n 's/^GITHUB_TOKEN_OVERRIDE=//p' "$W/.ac2gh")`

### 1.3 交接压缩包（跨 Agent 环境依赖）

- 仓库路径：`docs/handoff/Audio-CPM-HANDOFF-2026-12-27.zip`
- 内容：本交接文档副本、`env-snapshot.txt`（工具版本/路径）、`run-tests.sh`（语法检查 + API/UI 回归命令模板）、`env-check.sh`（环境自检模板）。
- **不包含**：GitHub token、`.ac2gh`、任何凭据或私有缓存。

---

## 2. 当前主线任务（用户最新要求）

> 原话：「全部做并且不能局限这几个小模块，其他模块交互设计也要，全部模块优化完交互和前端设计以及美术设计再通知我」
>
> 目标：以 `docs/UI-DESIGN.md` 为唯一基准，完成 **全 App 所有模块** 的交互逻辑、前端信息架构、视觉美术统一；全部完成并验证后才能通知用户。

### 2.1 用户已确认的背景问题（不能回退）

1. **进度自相矛盾/重复**：内嵌「喜好分析」视图同时出现 `1/1 首` 和 `1341/3000 首`，且 meta 行与状态行各重复一次。→ 已改：整任务进度条 + `N/M 首` 只出现一次，状态行显示「本目录 x/y 首」。
2. **任务中心看不到正在跑的「立即分析」**：`analysis_tasks()` 只合并 `offline_tasks` + `analysis_cache`，不读内存 `_jobs`。→ 已改：合并 `source=job` 的运行中/已停止立即分析任务，支持任务中心按 `jobId` 停止/继续。
3. **三个入口职责混乱**：文件管理内嵌页签 / 任务中心 / 个人喜好模型。→ 已在 `docs/UI-DESIGN.md` 第 2.3 节固定职责与跳转规则。
4. **历史遗留 5 项 UI 频谱测试失败**：当前正在修（见第 4 节）。

### 2.2 设计原则（来自 `docs/UI-DESIGN.md`）

- 单一职责、唯一入口、状态统一、信息不重复、先内容后装饰、渐进增强。
- 状态统一：任务状态单一数据源 `analysis_tasks()`，状态集合 `pending | queued | running | stopping | stopped | done | failed`。
- 组件统一（`frontend/css/controls.css`）：`ac-progress`（确定性/不确定）、`ac-chip`、`ac-empty`、按钮分级（primary/default/danger）、标签筛选 chip、列表行。
- Token 统一（`frontend/css/base.css`）：已有语义色、状态色、间距 `--sp-*`、动效 `--t-*`、层级 `--z-*`；**禁止新硬编码颜色/字号**。
- 文案：普通用户能懂，用「动态元素」不用「程序化元素」；分析结果不显示 BPM 等数字，用自然语言风格标签；进度同一数字只出现一次。

---

## 3. 已完成进度（截至 2026-12-27）

### 3.1 已提交到 main（本地已提交，**尚未 push 的见下方第 4 节注意事项**）

| 提交 | 内容 | 说明 |
| --- | --- | --- |
| `7a74e46` | 0.8.32 发布 | 空间管理 TTL/上限配置、封面动效维护迁入空间管理、修复数据库表占用 0 B（无 dbstat 时按字段估算并标「约」） |
| `51593c6` | `docs/UI-DESIGN.md` | 全局前端设计规范，已推送 GitHub |
| `ad453a2` | 喜好分析线统一 | 后端 `analysis_tasks()` 合并 `_jobs`；任务中心运行中任务进度条/停止/继续；内嵌视图进度条 + 去除重复数字；新增 API/UI 断言 |
| `728a2cc` | 设计系统 | 补全 token；新增 `ac-progress`、`ac-chip`、`ac-empty`、按钮 hover 统一 |
| `17b2410` | 视觉 token 化 | 偏好模块任务/离线/目录状态徽标改引用统一状态色 token |

### 3.2 已验证结果（基准）

- **API 回归**：`81 / 81` 通过（在 `ad453a2` 内容基础上实测；命令见第 5 节）。
- **UI 回归**：基线在 `ad453a2` 为 `67 / 72`（5 项历史失败）；纳入下列播放管理 WIP 修复后最新为 **`69 / 72`**（2 项修复：`play manager album entry opens current track album`、`float page runs play manager only`；剩余 3 项见第 6 节）。
- 全量语法检查通过：`py_compile` + `node --check`。

### 3.3 进行中（WIP，工作区有未提交改动，见 git diff）

当前改动文件：
- `frontend/js/playpanel.js`
- `frontend/css/workbench.css`

目的（针对 5 项历史失败）：
1. 点「声谱/频谱」展开时走完整动作：`showSpectrum()`（自动收起播放列表 + 展开声谱区），而不是只切 `sfCollapsed` 导致声谱被列表挤没。
2. 浮窗模式 `showFloatLayout()` 默认 `sfCollapsed = false`（播放列表 + 内嵌声谱同时可见）。
3. CSS：`.pf-sf-sec` 常驻显式 head（不再 `display:none`），body 由 `.play-float.pf-sf-live` 控制显示，确保浮窗模式下声谱 head/body 可见且不破坏普通模式。

**验证结果（已实测）**：UI 回归由 `67/72` 提升为 **`69/72`**，修复了 `play manager album entry opens current track album` 与 `float page runs play manager only`。剩余 3 项失败原因见第 6.1 节：看起来是旧用例仍假设「起播自动展开声谱 / 点列表展开声谱」，而现行产品约定是「声谱默认收起，只有用户主动点『声谱/频谱』才展开」——需要与用户确认/按现行设计更新用例，**不要为了迎合旧断言把默认展开改回去**。

---

## 4. 待完成（全部模块统一）

按 `docs/UI-DESIGN.md` 第 2.2 模块清单，逐模块对照统一（不要只改三个模块）：

1. **文件浏览 / 曲库 / 目录树**：
   - 统一样式 token（硬编码颜色/字号清理）；列表/网格徽标位、空态、多选工具栏、标签筛选与按钮分级。
   - 复查入口跳转：曲库「喜好分析」→ 文件浏览内嵌视图；目录徽标 → 内嵌视图；目录树移动/复制/撤销按钮间距与选中态。
2. **播放管理 / 音频输出 / 底部播放条 / VFX**：
   - 统一按钮/标题/面板 token；修复并验证内嵌频谱 5 项历史 UI 失败；VFX 面板（效果/元素/调参）与空间管理封面动效维护职责边界（文档已定：参数在 VFX，清理在空间管理）。
   - 底部播放条与播放管理、音频输出视觉一致性（颜色、圆角、字号、层级）。
3. **空间管理 / 个人喜好模型 / 元数据 / 任务面板**：
   - 空间管理：策略区输入框/卡片/空态统一 token；`约` 估算与零字节提示保留。
   - 个人喜好模型：卡片标题/按钮/报告空态统一；不掺文件夹任务。
   - 元数据浮窗与任务面板（转码/重命名/元数据批处理）：按钮分级、进度条（复用 `ac-progress`）、空态/校验文案统一。
4. **全局**：
   - 检查返回三档手势/系统返回一致性（`nav.js` / `swipeback.js` / 各模块 `NavHub.register`）。
   - 检查所有破坏性操作都有二次确认、文案说明可恢复性（清缓存/删除/清空索引/删除模型）。
   - 更新 `docs/UI-DESIGN.md` 第 9 节清单勾选状态，保持文档与实现一致。
5. **验证与发版**：
   - 全量 API + UI 回归，确认 5 项历史失败是否已修（目标全过，若环境原因保留需记录）。
   - 版本号规则：每次代码更新必须递增，常规末位 +0.0.1；下个版本应为 **0.8.33 / versionCode 204**（不得跳级 / 复用旧号）。
   - 更新 CHANGELOG/README；提交/push/tag；CI 构建；下载 APK 放 `dist/Audio-CPM-0.8.33-204.apk`；创建 GitHub Release 上传；`present_files` 交付；**全部模块完成后**再通知用户。

---

## 5. 测试与环境验证命令

### 5.1 语法检查

```bash
cd /home/user/Doubao/chats/38454051142355970/audiocpm-repo
python3 -m py_compile ac_web.py backend/*.py backend/routers/*.py packaging/tests/cloud/*.py
for f in frontend/js/*.js; do node --check "$f" || exit 1; done
```

### 5.2 云端回归（API / UI 分开跑，长任务用后台 + 短超时轮询，命令别用 `| tail` 包裹）

```bash
# API
timeout 260 python3 packaging/tests/cloud/run_cloud_suite.py --no-ui --port 0 --timeout 210 \
  --report /tmp/ac2-api.json > /tmp/ac2-api.log 2>&1

# UI
timeout 600 python3 packaging/tests/cloud/run_cloud_suite.py --no-api --port 0 --timeout 540 \
  --report /tmp/ac2-ui.json > /tmp/ac2-ui.log 2>&1
```

读取报告：`python3 -c "import json;d=json.load(open('/tmp/ac2-api.json'));..."`（`d['api']['results']` / `d['ui']['results']`，每项 `{name, ok, detail}`）。

### 5.3 前端 / 浏览器

- 回归由 `run_cloud_suite.py` 自动起临时 server（随机端口）与 Playwright（`/usr/local/bin/chromium`）。
- 用户偏好：**验收优先 API/UI 自动化测试，不需要截图，不依赖识图**；如需临时预览可用本地静态/服务 + 已安装 Chromium（截图只用于开发视觉自查，不作为验收依据）。

### 5.4 发版流程（v0.8.33 起）

1. 改 `packaging/android/app/build.gradle.kts` 的 `versionCode` / `versionName`；更新 `README.md` 当前版本与 `CHANGELOG.md` 顶部条目。
2. 提交并 tag：`git -c user.name="olddriverdoge" -c user.email="olddriverdoge@users.noreply.github.com" commit -am "..."`；`git tag v0.8.33`。
3. push：
   ```bash
   W=/home/user/.doubao/agent_mode/workspace/.sessions/38454051142355970/agents/m_0cwemG9W1g3
   git -c credential.helper="$W/.ac2_git_cred.sh" push https://github.com/olddriverdoge/Audio-CPM.git HEAD:main refs/tags/v0.8.33
   ```
4. 用 GitHub API 查 workflow `build-audio-cpm`（`build-gradle.yml`，push tag 触发），轮询 `actions/runs/<run_id>` 至 `completed success`。
5. `actions/runs/<run_id>/artifacts` 取 `audio-cpm-release` artifact id → 下载 zip（网络慢，用 `curl -C -` 断点续传循环，**输出放项目内目录**，`/tmp` 可能被清理）→ 解压 `apk/release/Audio-CPM-release.apk` → 复制到 `dist/Audio-CPM-<ver>-<code>.apk` → `sha256sum`。
6. GitHub Release：`POST /repos/olddriverdoge/Audio-CPM/releases`，再 `POST https://uploads.github.com/.../releases/<rid>/assets?name=Audio-CPM-<ver>-<code>.apk` 上传。
7. `present_files` 交付 APK（不要在文本里粘贴文件路径/长链接替代交付），告知版本、关键变化、回归结果、SHA-256。
8. 凭据只在命令内读取 `export TOKEN=$(sed -n 's/^GITHUB_TOKEN_OVERRIDE=//p' "$W/.ac2gh")`，不得输出或写入任何文件。

---

## 6. 已知问题 / 风险 / 未决点

### 6.1 UI 剩余 3 项历史失败（最新 69/72）

> 说明：原先 5 项中的 `play manager album entry opens current track album` 与 `float page runs play manager only` 已经被 3.3 的 WIP 修复；当前仅剩以下 3 项。

1. `playing opens embedded spectrum, standalone module removed` — 起播后等 `#pf-sf-host #spectrum-float` 可见超时。
   - 现状：`playpanel.js` 中 `sfCollapsed` 默认 `true`（注释：声谱/频谱每次打开从收起开始，只有用户主动点才展开），起播不会自动展开；旧用例假设点歌自动展开。
2. `spectrum embedded, swipe mode, 50% visuals and config` — `spectrum not embedded in play manager`。
   - 用例在未点 `#pf-sf-toggle` 的情况下期待已嵌入（同样基于旧自动展开假设）。
3. `play manager 10s idle dim and lock` — `idle spectrum data should sit at 50% opacity`。
   - 用例通过点 `#pf-q-toggle` 期待展开声谱，但现行逻辑下收起态 `sfCollapsed=true` 不会嵌入，故 canvas 非预期状态。

**建议处理（接手时确认）**：
- 产品约定「声谱默认收起，用户点 `#pf-sf-toggle` 才展开」与用户此前偏好（「拼铺声谱默认关闭、仅选中时自动展开」）一致，**不要改回默认自动展开**；
- 若确认如此，将这 3 条 UI 用例改为先点 `#pf-sf-toggle`（或显式 `showSpectrum()`）再断言嵌入/50% 透明度/idle dim；若用户其实希望起播自动展开，再改 `player.js` / `playpanel.js` 起播链路并同步 `docs/UI-DESIGN.md`。
- 相关位置：`frontend/js/playpanel.js`（`sfCollapsed` / `paintSfState` / `showSpectrum` / `showFloatLayout`）、`frontend/js/spectrum.js`（`setEmbedded`）、`frontend/css/workbench.css`（`.pf-sf-sec` / `.pf-sf-live`）、`packaging/tests/cloud/ui_regression.py`（上述 3 个用例）。

### 6.2 WIP 验证结果（已实测，2026-12-27）

- 命令：`timeout 600 python3 packaging/tests/cloud/run_cloud_suite.py --no-api --port 0 --timeout 540 --report /tmp/ac2-handoff-ui.json`
- 结果：**UI 69 / 72**；原先 5 项历史失败已修复 2 项（`play manager album entry opens current track album`、`float page runs play manager only`），剩余 3 项见 6.1。
- 本次 WIP 改动可随交接一起提交；后续统一其他模块时保持 `sfCollapsed` 默认收起策略，先与用户确认用例预期。

### 6.3 其他注意

- **不要回退 0.8.30 的语义报告口径**（`SUMMARY_REPORT_VERSION=2`、概念构成占比、`composition` 字段与测试断言）。
- **不要回退 0.8.31 的范围解耦**：内嵌视图只显示当前目录直接文件，分析范围默认 `includeSubdirs=true`；`analysis_state` 的 `viewScoped/jobDone/jobTotal` 与任务中心 `_jobs` 合并要保留。
- **不要回退 0.8.32 的空间统计**：无 `dbstat` 回退估算 + 界面「约」+ `zeroHint`；空间管理缓存策略持久化 `ac2_cache_policy.json`。
- 用户偏好：代码更新必须递增版本号；每次测试通过后 push Git 并构建 APK；node 调试脚本结尾 `process.exit` + 外层 `timeout`；全量回归分批跑、长任务短超时轮询、命令不要 `| tail` 包裹；UI 文案用「动态元素」不用「程序化元素」；常规版本末位 +0.0.1，升 0.1 级需用户明确指示。
- 任务工具里的旧任务列表为历史清理遗留；对接手无影响，可按需读 `docs/UI-DESIGN.md` 第 9 节与 git log。

---

## 7. 关键文件地图

| 路径 | 用途 |
| --- | --- |
| `docs/UI-DESIGN.md` | **前端设计唯一权威**（改 UI 前读、改完回写） |
| `frontend/index.html` | 全部窗口/面板 HTML（`fw-browse`、`fw-task`、`fw-tree`、`fw-library`、`audio-float`、`play-float`、`fw-space`、`fw-pref`、`meta-float`、`pref-analysis`） |
| `frontend/css/base.css` | 全局 token（`:root`） |
| `frontend/css/controls.css` | 统一基础组件（ac-progress / ac-chip / ac-empty 等） |
| `frontend/css/preference.css` | 喜好分析样式 |
| `frontend/css/workbench.css` | 播放管理 / 内嵌声谱样式 |
| `frontend/js/preference.js` | 喜好分析（内嵌视图、任务中心、训练、报告） |
| `frontend/js/playpanel.js` | 播放管理窗口（队列、声谱、VFX 入口） |
| `frontend/js/spectrum.js` | 频谱/声谱核心与 `setEmbedded` |
| `frontend/js/storage.js` | 空间管理与封面动效维护 |
| `backend/preference.py` | 偏好模型、分析任务、`analysis_tasks()`、`_jobs` |
| `backend/space.py` / `backend/cache_policy.py` | 空间统计（dbstat 回退）与缓存 TTL/上限配置 |
| `packaging/tests/cloud/api_regression.py` | API 回归用例 |
| `packaging/tests/cloud/ui_regression.py` | UI 回归用例（Playwright） |
| `packaging/tests/cloud/run_cloud_suite.py` | 回归入口 |

---

## 8. 接手检查清单（按顺序）

- [ ] `git status` / `git log --oneline -6`，确认 3.3 的 WIP 是否已提交、UI 回归结果（6.2）。
- [ ] `git pull` 或确认最新 `main` 与 `docs/UI-DESIGN.md` 一致。
- [ ] 读 `docs/UI-DESIGN.md` 全文 + `CHANGELOG.md` 顶部 3 个版本。
- [ ] 复跑语法检查；按需重跑 API / UI 回归确认基线。
- [ ] 完成第 4 节剩余模块统一；每改完一块更新 `docs/UI-DESIGN.md` 与 `CHANGELOG.md`。
- [ ] 全量回归 → 升版本 `0.8.33/204` → 提交 push tag → CI 下载 APK → Release → `present_files` → 最后再通知用户全部完成。

---

*本交接文档由 2026-12-27 会话生成；如后续事实变化，请直接更新本文件并提交。*