# Audio-CPM：豆包个人账号 → 豆包工作账号 无损迁移指南

> 适用场景：当前 Audio-CPM 项目仍在**豆包个人账号工作会话**里推进，希望不丢上下文、不中断开发地切换到**豆包工作账号**继续。
>
> 核心思路：**聊天记录和会话内本地工作区跨账号不能直接搬运**；把真正有价值的资产全部固化到 GitHub（仓库 + 设计文档 + 交接文档 + Release），工作账号通过「克隆仓库 + 读交接文档 + 重新授权 GitHub + 重跑基线」恢复，即可做到事实上的无损迁移。

- 快照日期：2026-12-27
- 仓库：`https://github.com/olddriverdoge/Audio-CPM.git`（`main`）
- 当前最新提交：`d47fe7c`
- 当前发布版本：`0.8.32` / `versionCode 203`；下一版应为 `0.8.33` / `versionCode 204`
- 权威前端设计文档：`docs/UI-DESIGN.md`
- 工作交接文档：`docs/handoff/Audio-CPM-WORK-HANDOFF-2026-12-27.md`
- 无凭据环境包：`docs/handoff/Audio-CPM-HANDOFF-2026-12-27.zip`
- 基线：API `81/81`，UI `69/72`（剩余 3 项说明见交接文档 6.1）

---

## 1. 先明确：什么能迁、什么不能迁

| 内容 | 是否随账号自动迁移 | 无损恢复方式 |
| --- | --- | --- |
| 聊天会话、会话历史、附件 | 不能依赖自动迁移（账号/会话隔离） | 关键结论已写入仓库文档；附件如仍需可先在个人账号手动下载保存 |
| 个人账号的 Agent 本地工作区（`.sessions/...`） | 不能 | 不要把工作区文件当唯一依赖；所需内容放仓库/GitHub |
| GitHub Token / `.ac2gh` / credential helper | **不能，也不应该复制** | 工作账号内重新授权 GitHub，生成/绑定新的凭据 |
| 仓库源码、提交历史、分支、tag、Release | 在 GitHub 上，与豆包账号无关 | 工作账号直接克隆或通过 GitHub 集成访问 |
| 设计规范、交接文档、环境依赖 zip | 已提交 GitHub | 在工作账号读 `docs/UI-DESIGN.md` 与 `docs/handoff/` |
| APK 交付物 | 0.8.31 / 0.8.32 已在 GitHub Releases | 工作账号从 Releases 下载；本地 `dist/` 旧 APK 如需要可另存网盘 |
| 本地测试报告（`/tmp/ac2-*.json` 等） | 不需要迁移 | 工作账号重跑回归即可重新生成 |

> 补充：如果新版豆包客户端提供官方「账号切换 / 迁移 / 导入」入口，以客户端实际提示为准；本指南保证即使没有自动迁移，也能靠 GitHub 资产完整恢复。

---

## 2. 迁移前检查（在个人账号当前会话执行）

### 2.1 确认代码与文档已全部推送

```bash
cd /home/user/Doubao/chats/38454051142355970/audiocpm-repo
git status --short          # 应为空（无未提交改动）
git log --oneline -5
git push  # 如还有本地提交，记得推到 main
```

检查以下文件在 GitHub 上可访问：

- `docs/UI-DESIGN.md`
- `docs/handoff/Audio-CPM-WORK-HANDOFF-2026-12-27.md`
- `docs/handoff/Audio-CPM-HANDOFF-2026-12-27.zip`
- `CHANGELOG.md` 顶部为 `0.8.32`，`packaging/android/app/build.gradle.kts` 为 `203 / 0.8.32`

### 2.2 个人账号里需要手动保存的内容（如有）

1. 聊天中提到的个人偏好/临时要求：建议补充进交接文档或让当前会话提交；目前主要约束已写入交接文档与 `docs/UI-DESIGN.md`。
2. 需要保留的附件/截图：在个人账号里长按/下载另存到自己的网盘或本地；项目关键 UI 证据已转化为测试断言与设计文档，不依赖单张截图。
3. 自用 APK 安装包：可从 GitHub Releases 重新下载，无需搬运本地同款文件。
4. 待办/草稿：本仓库当前 `git status` 干净，无未提交草稿需要另存。

### 2.3 凭据清理与安全

- **不要**把 `.ac2gh`、GitHub Token、密码写进任何文档、聊天、仓库或 zip。
- 原会话的 `.ac2gh` / `.ac2_git_cred.sh` 只存在于个人账号的会话工作区，工作账号不应也无法复用。
- 建议等工作账号验证通过后，吊销个人账号会话用过的旧 GitHub Token，在工作账号重新生成一个只授权 `olddriverdoge/Audio-CPM` 仓库的细粒度 PAT（Contents: Read and Write，按需 Actions 权限）。
- 不在公共聊天、提交记录、代码注释里出现 token。

---

## 3. 在工作账号恢复工作环境

### 3.1 账号与工作区准备

1. 登录**豆包工作账号**，进入办公/工作模式。
2. 新建工作会话，选择一个可用的云端/本地执行环境（原环境是 Linux 云主机 `vm`；如果工作账号提供的是新环境，属正常，环境 ID/路径可能不同）。
3. 将本仓库加入工作账号的可用项目：
   - 方式 A：直接让 Agent 克隆 `https://github.com/olddriverdoge/Audio-CPM.git` 到工作区；
   - 方式 B：通过工作账号支持的 GitHub 集成/项目绑定导入该仓库。
4. 在工作账号会话内完成 GitHub 授权（优先用工作账号自己的 GitHub 授权或新 PAT）。**授权凭据只交给会话工具使用，不要发到聊天文本里。**

### 3.2 确认代码基线

在工作账号的新会话里让 Agent 执行：

```bash
git clone https://github.com/olddriverdoge/Audio-CPM.git
cd Audio-CPM
git log --oneline -1          # 应能看到 d47fe7c 或更新的提交
git status --short            # 应为空
```

如果工作账号环境不能直连 GitHub，可通过导入 zip 源码包或先下载仓库压缩包上传，但**后续仍建议打通 GitHub 推送**，否则无法发版。

### 3.3 环境自检

从仓库的 `docs/handoff/Audio-CPM-HANDOFF-2026-12-27.zip` 解压 `env-check.sh` / `run-tests.sh`（或直接查看仓库内交接文档），在新环境执行：

```bash
bash env-check.sh
# 预期：Python 3.x、Node 18+、Chromium 可用、仓库在 main 且 git status 干净
```

原会话工具版本参考：Python `3.12.11`、Node `v22.24.0`、Chromium `/usr/local/bin/chromium`。如果新环境缺 Chromium 或依赖，先让 Agent 安装 Playwright 依赖/Chromium（UI 回归依赖它）。路径不同只改环境变量，不要依赖原绝对路径。

### 3.4 在新账号会话里发第一条「接续指令」

可直接复制给工作账号的 Agent：

```text
请接手 Audio-CPM 项目（仓库：https://github.com/olddriverdoge/Audio-CPM.git，main 分支）。
先按顺序完整阅读：
1) docs/UI-DESIGN.md
2) docs/handoff/Audio-CPM-WORK-HANDOFF-2026-12-27.md
3) CHANGELOG.md 顶部 3 个版本与此前提交历史（git log）
然后：
- 确认当前基线：语法检查、API 回归、UI 回归（用打包的 run-tests.sh 或交接文档第 5 节命令）；
- 认可交接文档中的既有约定与设计不变量，不重复已做的改动；
- 继续完成第 4 节「待完成（全部模块统一）」剩余模块，每完成一块同步更新 docs/UI-DESIGN.md 与 CHANGELOG.md；
- 全部模块完成后按 0.8.33 / versionCode 204 发版，推送 GitHub tag，CI 构建 APK、创建 Release、交付给我。
- 所有 GitHub 凭据只通过会话授权使用，不要写入仓库或聊天。
如遇到 UI 回归剩余 3 项（交接文档 6.1），先确认「声谱默认收起、用户点开才展开」的产品约定，再更新旧用例预期，不要为了旧断言把自动展开改回去。
```

---

## 4. 交接验证清单（工作账号完成这些才算迁移成功）

- [ ] `git log -1` 是 `d47fe7c` 或包含该提交的更新版本，`git status` 干净。
- [ ] `docs/UI-DESIGN.md`、`docs/handoff/`、`CHANGELOG.md` 均可读。
- [ ] 语法检查通过：
  `python3 -m py_compile ac_web.py backend/*.py backend/routers/*.py packaging/tests/cloud/*.py` + `node --check` 所有 `frontend/js/*.js`。
- [ ] API 回归：`81/81` 通过；UI 回归：预期 `69/72`（3 项已知旧预期；修复/更新用例后应提升）。
- [ ] 新账号能够推送一个新提交到 `main`（验证 GitHub 授权；可用一个空 docs 改动测试或真正开发时验证）。
- [ ] GitHub Releases 能看到 `v0.8.32` 及 APK（`Audio-CPM-0.8.32-203.apk`）。
- [ ] 确认后，个人账号旧会话停止写入仓库（避免两处同时改 `main` 产生分叉/覆盖）；旧会话可保留只读备查一个阶段。

---

## 5. 常见问题

**Q：个人账号的聊天记录能一起看吗？**
A：不要假设能自动迁移。本项目关键信息已经沉淀进仓库的 3 个文档（设计规范、交接文档、CHANGELOG），工作账号按文档即可接管；私聊/临时沟通内容不属于项目资产。

**Q：工作账号需要原环境的 `.ac2gh` / credential helper 吗？**
A：不需要，也不应该复制。工作账号单独完成 GitHub 授权即可；原 `.ac2gh` 只属于原会话环境。

**Q：新环境路径不是 `/home/user/Doubao/chats/38454051142355970/...` 怎么办？**
A：`run-tests.sh` 支持 `AUDIOCPM_REPO=新仓库路径`，`env-check.sh` 支持 `AC2_AGENT_WORKSPACE=新工作区`；交接文档里的路径只是原环境参考。

**Q：迁移期间还能两边同时改代码吗？**
A：不要。先在个人账号结束/停止写操作，工作账号验证基线后再继续开发；若误产生双写，先 `git fetch` 后 rebase/合并，禁止强推覆盖。

**Q：旧 token 要保留吗？**
A：工作账号验证通过后，建议在 GitHub 设置中吊销个人会话生成的旧 token，减少泄露面；新 token 只放工作账号受控凭据位置。

---

*与交接文档配合使用：* [`Audio-CPM-WORK-HANDOFF-2026-12-27.md`](Audio-CPM-WORK-HANDOFF-2026-12-27.md) · [`Audio-CPM-HANDOFF-2026-12-27.zip`](Audio-CPM-HANDOFF-2026-12-27.zip)