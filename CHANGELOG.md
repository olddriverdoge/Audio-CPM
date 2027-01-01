## 0.16.3（versionCode 226）

- **修复裁剪版 Android FFmpeg 缺少 raw PCM muxer 导致双引擎画像全部为空**：
  - 真机探针返回 `Requested output format 's16le' is not known`，定位到共用解码路径使用了旧裁剪包未编入的 `s16le` 原始 PCM muxer；WAV muxer 在播放/波形链路保留可用。
  - 后端 MusicNN / YAMNet 共用解码与只读探针改为输出 WAV 管道，Python 侧定位并剥离 RIFF `data` 块，不再依赖 `s16le` muxer。
  - Android 原生波形 FFmpeg 路径同步改为 WAV 管道并剥离 `data` 块，避免波形峰值在同一裁剪包上回退慢路径。
- **回归与测试**：云端回归 **API 99/99、RUNTIME-CAPI 7/7、UI 98/98**；解码命令断言必须使用 WAV 管道且不出现 `s16le`；继续保留双引擎强制门禁与 decode/inference/engine 分阶段诊断。

## 0.16.2（versionCode 225）

- **双引擎画像失败的解码环境与阶段诊断修复**：
  - 共用 16kHz 单声道解码路径补齐 FFmpeg 运行环境变量透传，避免 Android 私有目录/linker64 模式下 `-version` 自检通过、真实解码子进程却丢失 `LD_LIBRARY_PATH` 而无法加载依赖库。
  - MusicNN / YAMNet 将失败拆分为 `decode`（音频解码）、`inference`（Mel/PCM 或 TFLite 推理）、`engine`（引擎初始化）阶段；诊断面板逐首展示阶段与截断后的真实错误，不再把异常吞成“未返回有效画像”。
  - 训练诊断新增单轨只读探针：先解码前 1 秒确认 FFmpeg 能否起流，再在解码成功时分别试跑两个引擎；主模型样本不足时也返回结构化 `TRAIN_INPUT_INCOMPLETE`，保留分桶、样例与错误线索。
  - 保留强制双引擎门禁：缺 MusicNN 或 YAMNet 任一画像仍不进入训练，不静默降级单引擎。
- **回归与测试**：云端回归 **API 99/99、RUNTIME-CAPI 7/7、UI 98/98**；新增解码子进程环境变量透传断言与诊断探针契约校验。
- **验证边界**：云端 Linux 无 Android 真机；装修复包后需先用诊断面板查看探针是解码失败还是推理失败，若仍失败请把面板中的阶段与错误文本回传。

## 0.16.1（versionCode 224）

- **训练输入诊断与双引擎运行时门禁修复**：
  - 新增只读训练输入诊断接口 `/api/preference/training_diagnostic`，在不触发重训/不清缓存的前提下分别展示 MusicNN / YAMNet 的依赖包安装状态、运行时 `available()`、引擎 `self_test()` 结果与错误信息；同时统计声学、MusicNN、YAMNet 三类画像缓存数量。
  - 训练门禁不再只看依赖包清单：已安装但引擎运行时自检未通过时，返回结构化 `ENGINE_RUNTIME_UNAVAILABLE` 并高亮对应引擎，避免“依赖中心显示已安装、实际推理不可用”被误判为就绪。
  - 训练前逐首分桶：文件缺失/已移动、缺声学缓存、缺 MusicNN 画像、缺 YAMNet 画像、引擎不可用、解码或引擎分析失败分别计数；报错列出阻塞训练的样例曲目与原因，不再把所有问题合并成“缺 117 首双引擎分析”。
  - 无可用缓存或文件已不可解码的封存/历史标签只从本轮训练样本中剔除，打星与不喜欢记录继续保留；有缓存画像的曲目即使原文件已删除，仍可复用本机缓存参与训练。
  - 主模型与风格子模型只把双引擎画像齐备的样本送入聚类/参考集校验；保留双引擎强制要求，缺任一侧画像不静默降级单引擎。
- **回归与测试**：云端回归 **API 98/98、RUNTIME-CAPI 7/7、UI 98/98**；新增训练诊断用例，覆盖引擎状态、缓存计数、就绪/缺失分桶与封存曲目剔除路径。
- **验证边界**：云端 Linux 无 Android 真机；真机升级后请在依赖中心确认 MusicNN + YAMNet 自检通过，再从「个人喜好」触发训练，并打开语义诊断面板核对未就绪样例。

## 0.16.0（versionCode 223）

- **主品味模型真正接入 MusicNN + YAMNet 多模态融合（`taste_map_v6` / `v11-musicnn-yamnet-native-atlas`）**：
  - 新增 1966 维融合特征：MusicNN 100 个音乐标签突出度 35%（单曲内减均值去基线）+ YAMNet 23 个音乐概念突出度 30% + MusicNN 753 维逐曲去均值音色嵌入 15% + YAMNet 1024 维逐曲去均值音色嵌入 10% + 66 维声学辅助 10%；语义主导，嵌入与声学只补足细节。
  - 训练、打分、缓存重评统一走双引擎融合；主品味模型训练/更新/删除并重训**强制要求 MusicNN + YAMNet 都已安装**，缺 YAMNet 时返回明确的缺失依赖引导，不再静默退化单引擎；分析缓存按指纹按需补算 `yamnet_profiles`。
  - 真实 GTZAN 100 首特征验证：10 个流派被重聚为 11 个有效风格簇（含 5 首摇滚小簇），融合特征跨流派中心余弦显著低于旧 919 维单引擎；合成不均衡「20 首管弦 + 5 首摇滚」能稳定拆出少数派摇滚簇。
- **重训从零重聚（不再沿用旧簇骨架）**：
  - 每一次品味模型训练都从当前全部喜欢/不喜欢锚点做确定性平均层次聚类（平均相似度 ≥0.70 才合并），彻底移除旧簇 carry/join/auto_split；旧单一大簇重训会被重新拆分，<4 首的零散收藏回个体池仍参与打分。
  - 人工改名按新旧簇成员最大重合度迁移到新簇，沿用旧簇 ID 与自动名；旧簇成员只用于迁移与流转审计（new/kept/joined/split/merged/retired），不再决定新簇成员。
- **主模型「删除并重新训练」取代暂停打分**：
  - 主品味模型卡移除「暂停打分」，改为「删除并重新训练」二次确认（`DELETE /api/preference/models/{id}?retrain=1`）：清空旧权重、旧簇骨架、旧改名、旧评分摘要并恢复模型名为「品味模型」，保留全部打星、不喜欢、封存记录、曲库文件与风格子模型，随后从全部打星记录从零重训并刷新全部历史分析缓存。
  - 后端拒绝主模型取消发布（返回引导使用删除并重训），风格子模型继续保留「暂停打分/恢复打分」开关。
  - 修复主模型投票明细与模型卡文案：融合生效时展示「两种听感引擎融合判断整体 👍 / 👎」。
- **依赖门禁**：主品味模型与风格子模型训练/更新/删除重训均要求 `musicnn` + `yamnet` 双引擎就绪；云端无 Android 真机，真机升级后请先在依赖中心确认「精细听感引擎（YAMNet）」已安装并留足首次双引擎重训/补算 YAMNet 画像的时间。
- **回归与评估**：云端回归 **API 97/97、RUNTIME-CAPI 7/7、UI 98/98**；离线 GTZAN 100 首真实双引擎画像评估见 `eval/0.16-closed-loop.md`（多风格留出 10/10 判喜欢、不均衡双喜欢风格拆出少数派摇滚簇、旧大簇重训完全拆分且改名迁移、跨流派中心余弦均值 0.6071 → 0.4795）。

## 0.15.0（versionCode 222）

- **风格模型训练前强制「参考集输入一致性校验」**：参考集听感明显混杂或混入离群曲目时，拒绝形成/更新模型（保留原有权重与版本不变），只把校验报告写回模型并展示原因：
  - 双引擎内聚低于门槛（MusicNN < 0.60 或 YAMNet < 0.62）或离群曲目占比过高 → 判为 `mixed`，提示参考集像混了好几种风格，列出最弱的几首作调整线索但不提供「一键剔除」（避免误删多数派），引导回选曲页只保留风格相近曲目。
  - 单首与最近 3 首同伴平均相似度低于底线（MusicNN < 0.58 或 YAMNet < 0.55）且未整体混杂 → 判为 `outliers`，列出离群曲目清单，前端提供「一键剔除并重训」（`POST /api/preference/models/{id}/exclude-outliers`），剔除后自动重训。
  - 模型卡片新增一致性警告面板；GTZAN 100 首验证：10 个纯流派参考集 0 误报全通过；`8rock+2classical`、`8classical+2pop` 判 outliers，`8jazz+2metal`、`5jazz+5rock` 判 mixed 被拦截；已知局限是听感本就相邻的流派混搭（如 jazz/classical、rock/pop 4:6）仍会放行，强行提高门槛会误伤纯流派内部正常多样性。
- **风格模型升级为 MusicNN + YAMNet 双引擎交叉校验（`sub_style_metric_v4`，兼容旧 `v3`）**：
  - 新增 `backend/semantic_yamnet.py` 与 `backend/yamnet_meta.py`，从 0.12 迁移回 YAMNet 精细听感引擎（521 类标签 + 1024 维嵌入 + 66 维声学 → 1611 维单位向量，泛标签降权），保留 Android TFLite C-API 链路；依赖中心新增可选包「精细听感引擎」（`deps-yamnet-2.0.0-72b98783ba.zip`，约 15.6MB，APK 仍不内置模型/TFLite，保持约 20MB 轻量）。
  - 参考集按指纹缓存到新表 `yamnet_profiles`（单曲压缩后约 3KB）；训练时两个引擎各自完成参考集度量训练与阈值校准，打分时 **两边都投 👍 才推荐，任一边没把握即弃权**；缺少 YAMNet 画像返回 `uncertain + engineMissing=yamnet`；未安装依赖时训练/更新风格模型返回结构化 `DEPENDENCY_MISSING` 并引导安装，主品味模型不受影响。
  - 投票明细展示双引擎交叉核对结果（主听感/细节听感各自结论）；重训/打分时按需补算 YAMNet 画像并缓存，重训完成后仍同步刷新全部历史分析缓存。
  - 本地 GTZAN 100 首 5 折评估（classical/rock/jazz，每折 8 首参考 + 2 首留出 + 450 首跨流派干扰）：双引擎 AND 留出命中 19/30、跨流派误推 16/1350；对比 MusicNN 单引擎 23/30、56/1350 与 YAMNet 单引擎 22/30、43/1350，误推减少 71%，更符合「宁少推不乱推」；评估报告见 `eval/0.15-closed-loop.md`。
- **依赖与打包**：内置依赖清单、仓库清单副本、`packaging/deps/build_deps.py` 全量构建均纳入 yamnet 包；测试环境云端回归预装 yamnet，并新增 Android YAMNet C-API 三输出自检与缺 yamnet 依赖门禁用例。
- **回归与测试**：云端 **API 95/95、RUNTIME-CAPI 7/7、UI 97/97** 通过（官方 UI 回归为适配一致性门禁与 YAMNet 分析耗时更新了夹具排除曲目与分析完成等待条件）；新增 API 用例覆盖「6 首同风格 + 1 首噪声 → 拦截并列出离群 → 一键剔除 → 重训成功生成 v4 双引擎权重（refs=6）」与「3+3 混杂 → mixed 仅给最弱线索、不生成权重」。
- **验证边界**：云端 Linux 无 Android 真机；真机升级后需重点复核依赖中心下载「精细听感引擎」、风格模型离群/混杂警告与一键剔除重训交互、以及大曲库首次补算 YAMNet 画像并刷新全部分析缓存的耗时。

## 0.14.0（versionCode 221）

- **品味模型按 MusicNN 原生高维重构（`taste_map_v5` / `v10-musicnn-native-atlas`）**：
  - 彻底移除「把 MusicNN 压回旧 96 维 `mx`」的生搬硬套链路（旧版 32 概念 max 归并 + 随机稀疏投影会抹掉乐器/风格细节，且旧 `taste_map_v3/v4` 权重配新特征时语义错位）；新主模型输入 **919 维原生向量**：100 个 MusicNN 原始标签概率（65%，单位化）、753 维逐曲去均值音色嵌入（25%，保留同风格共同方向，不做曲库去均值）、66 维声学块（10%）；`FEATURE_VERSION='musicnn-native-v3'`。
  - **真实样本聚簇修复**：保留个体锚点 + 自适应 q75 阈值保守多风格簇；避雷簇成员补齐概念画像（此前缺失导致名字固定退化成「琴声」），喜欢/避雷名均从突出概念生成并全局去重；实测 8 首真实同风格电子乐可长出 1 簇、混合风格能拆出多簇且跨风格不误并。
  - **显式待定带与分数一致**：`_calibrate` 改为在原生绝对余弦尺度分别校准 `tLike/tDislike` 与对称 `margin`（证据不足或两边证据接近一律「待定」），不再用曲库普通歌做 z 归一化（否则曲库里有同风格未标注歌时会把真正喜欢的歌压成待定）；展示的喜欢/不喜欢百分比改为与投票一致的互补概率，不再出现「不喜欢分更高却投喜欢」的矛盾。
  - **旧模型平滑升级**：`taste_map_v4/v3/v2/v1` 一律不参与新打分；升级完成前该模型对所有曲目投「待定」并说明正在按新声音理解方式升级，后台复用已缓存语义/声学特征自动重训，保留模型 id/名称/发布状态，完成后同步重评全部历史分析缓存。
- **回归与测试**：API 回归更新为 919 维新架构/原生多风格拆分/待定带/展示概率一致断言（`taste_v10_native_feature_space_and_uncertainty`、`taste_v9_centered_rep_and_vote`），**API 94/94、RUNTIME-CAPI 5/5、UI 97/97**，`page_errors` 与 `console_errors` 均为 0。
- **验证边界**：云端 Linux 无 Android 真机；真机升级后请重点复核旧模型自动重训是否完成、「我的风格」是否不再只剩喜欢/不喜欢两簇且评分出现合理待定、曾被模型投不喜欢的曲目补打星重训后是否翻转为喜欢、以及重训完成后全部历史分析缓存是否刷新。

## 0.13.1（versionCode 220）

- **修复 0.13.0 切换 MusicNN 后「品味模型只剩喜欢 1 簇 + 不喜欢 1 簇」「打了不喜欢的曲目分析却显示 👍」**：
  - **根因一：特征空间带共同正分基线，聚簇被压成两类**。MusicNN 的 100 个标签是独立概率，不同歌曲都共享一层“流行/人声/吉他/舒缓”等正分基线；旧 `build_rep` 只做 L2 归一不除基线，导致任意两首歌余弦相似度偏高，沿用 YAMNet 时代的 0.72/0.68/0.78 阈值时所有喜欢并成一大簇、所有不喜欢并成另一大簇；同时 `mx` 对概念做稀疏随机投影，进一步抹平细节。
  - **修复（`backend/pref_models.py`）**：新增 `musicnn-centered-v2` 表征——四组概念分别减去组内均值去基线（组内几乎全平则视为无有效信息返回零向量，不放大舍入噪声），再按原权重乐器 25% + 人声 10% + 风格 25% + 情绪 15% = **语义 75%** 融合；音色嵌入同样去逐曲平均激活基线（15%），声学 10% 不变；`mx` 96 维改为「32 声学投影 + 32 去基线语义概念 + 32 去基线音色投影」，不再对语义概念做随机稀疏投影。`cv` 维持 851 维契约。
  - **修复（`backend/taste_model.py`）**：成簇连接/内聚门槛改为按当前用户同类曲目两两相似度分布的 q75 自适应（限幅保守区间 0.62–0.82 / 0.58–0.78），写入 `weights.clusterThresholds` 便于诊断；新算法 `taste_map_v4` / 架构 `v9-musicnn-centered-atlas`，旧 `taste_map_v3` 的人工改名按成员重合度迁移，风格子模型升级 `sub_style_metric_v3`。
  - **根因二：投票边界非对称死区**。旧规则判 👎 需 `ds-ls ≥ max(0.02,margin)`，判 👍 却允许 `ls-ds ≥ -0.02`——当差评相似度只高 0~2% 时反而判 👍，在两簇相似度接近时大量差评曲目落入此区间显示成 👍。
  - **修复（`backend/taste_model.py`）**：改为对称边界——👎 需 `ds ≥ tDislike 且 ds-ls ≥ margin`，👍 需 `ls ≥ tLike 且 ls-ds ≥ margin`，中间带一律「待定」；只要 `ds > ls` 绝不再投 👍；移除写死的 0.02 下限，`margin` 由留一法在 `0 / 0.015 / 0.02 / 0.03 / 0.05 / 0.08 / 0.12 / 0.16` 网格校准。
  - **自动迁移**：不再清空打星/不喜欢/封存/语义画像与分析缓存；应用检测到旧模型后后台按新表征重训并重评全部历史分析缓存，复用已缓存 `semantic_profiles` 与声学嵌入，无需重新解码整库音频；过渡期间旧品味模型仍按旧结构临时打分。
- **回归与测试**：API 回归更新品味模型架构断言并新增「带共同概率基线的三风格合成画像能拆出 2 喜欢簇 + 1 不喜欢簇」「旧 v3 人工改名迁移」「`ds > ls` 任意小差距及平票绝不投 👍、明确喜欢/不喜欢边界仍正确」用例；云端全量回归 **API 93/93、RUNTIME-CAPI 5/5、UI 97/97**。
- **验证边界**：云端 Linux 无 Android 真机；真机升级后请重点复核旧品味模型是否自动完成重训、我的风格是否从原来的两簇拆出多个风格、此前打不喜欢的曲目重评后是否不再显示 👍。

# 更新日志

## 0.13.0（versionCode 219）

- **歌曲识别层重构：丢弃 YAMNet，全面切换 MusicNN 双词表音乐专用模型**：
  - **模型与依赖插件**：外置依赖中心改为单一 `musicnn` 包（`deps-musicnn-1.0.0-8b8190f89c.zip`，7.3MB，含 `musicnn_mtt.tflite` / `musicnn_msd.tflite` 与 `libtflite.so`），由 `oriyonay/musicnn-pytorch`（Apache-2.0）导出；MTT（乐器/人声/节奏偏重）与 MSD（流派/情绪/年代偏重）各 50 标签，合计 100 个可读音乐标签；不再下载/识别 YAMNet，APK 仍保持不内置模型与 TFLite 的轻量约束。
  - **语义主导的可读表征**：MusicNN 输出 100 标签概率、32 个四组主观语义概念（乐器 10 / 人声 4 / 风格 10 / 情绪 8）与 753 维音色表征；统一表征 `cv` 851 维，权重为乐器 25% + 人声 10% + 风格 25% + 情绪 15% + 音色嵌入 15% + 声学 10%——语义 75% 主导，黑盒嵌入与 BPM/MFCC 类声学特征只作辅助；主模型输入 `mx` 96 维（32 声学投影 + 64 乐器/人声/风格/情绪/音色语义投影），风格模型升级 `sub_style_metric_v2`。
  - **Android 预处理零新增体积**：`backend/musicnn_mel.py` 用纯 Python 512 点 FFT + 公式生成的 Slaney mel 稀疏滤波矩阵实现 16kHz→96 维 log-mel（与 librosa/旧 numpy 实现逐点误差 <5e-7），不引入 numpy 轮子，APK 保持约 20MB 轻量；Android 仍通过 `tflite_capi.py` 的 ctypes C API 调外置 `libtflite.so`，支持 `[1,96,187]` 多维输入 reshape 与 `[1,1556]` 单输出。
  - **紧凑存储与升级迁移**：语义画像改存 `semantic_profiles`（float32 数组 + JSON 元信息 + zlib 压缩，单曲约 3KB 级）；`preference._init_db` 在 `semantic_pipeline_version` 变化时自动清空旧模型、分析缓存、离线任务与旧语义缓存，连同旧训练游标一并清空并写 `upgrade_retrain_pending`，保留全部打星/不喜欢/封存反馈与声学 embedding——升级后待训练数量会重新统计全部历史反馈，下一个满足充电+电量+系统空闲条件的自动训练 tick 或手动点击「立即训练」会完整重训；训练完成同步重评全部历史分析缓存，保证「全部缓存评分都刷新」。
  - **修复「先被模型投 👎、补打星重训后仍维持不喜欢」**：品味模型相对差评边界要求硬性 👎 至少拉开 `max(0.02, margin)` 的显著差距（旧版允许 0 边界，1% 上下的噪声即可把已补星的喜欢曲目压回不喜欢）；补齐补星样本落回喜欢簇/个体锚点时平票优先判喜欢；回归夹具改为 MusicNN 语义空间可区分的高低两类听感样本，覆盖该复现路径。
- **本地元数据覆盖层（只存本机，暂不写回音频文件）**：
  - 曲库新增 `track_overrides` 覆盖层（支持标题/歌手/专辑/年份/流派/作曲家/序号/碟号及任意扩展标签，支持显式清空内置字段的墓碑值）；单曲编辑 `/api/edit_tags`、批量 metadata 任务与重命名整理全部改为写本机覆盖层，**绝不改写音频文件**；`/api/probe_file`、曲库搜索/聚合与再扫描都自动合并覆盖层。
  - 无内嵌标签音频按「序号 + 歌手 - 标题 + 父目录专辑」保守识别文件名元数据并标待确认；新增 `GET /api/library/metadata/pending`、`POST /api/library/metadata/confirm`，曲库界面新增待确认横幅与行徽标「待确认 · 来自文件名」，点「全部确认」后仅清除待确认标记并保留识别结果。
- **风格图鉴升级 v8 / `taste_map_v3`**：保留 v7 个体锚点 + 保守多风格簇 + 统一列表/听感星图 + 只改名/恢复自动名管理；兼容迁移旧 `taste_map_v1/v2` 簇与人工改名；空间管理改为统计/清理真正的 `semantic_profiles` 表。
- **回归与测试**：更新 `runtime_capi_regression.py` 为 MusicNN 双模型契约（多维输入假库 + Android `_CAPIEngine` 自检 + 真实模型 `[1,96,187]→[1,1556]` 校验 + 依赖标记自愈）；API 回归新增本地元数据待确认/确认、编辑墓碑、文件字节 SHA-256 不变与曲库搜索同步用例，以及模拟 0.12.x YAMNet 旧库离线升级的迁移用例（验证清旧模型/缓存、保留打星与声学特征、清训练游标并置全量重训待办）；UI 回归新增待确认横幅真实点击确认用例；云端全量回归 **API 92/92、RUNTIME-CAPI 5/5、UI 97/97**。
- **验证边界**：云端为 Linux 无 Android 真机；真机请重点复核依赖中心下载 MusicNN 包后自检是否就绪、纯 Python mel 预处理在真实曲库上的单曲分析耗时与发热、升级后全量重训/重评流程、曲库待确认横幅触控与本地覆盖层搜索结果。

## 0.12.0（versionCode 218）

- **品味模型升级 v7「风格图鉴」（`taste_map_v2` / `v7-style-atlas`）——把「喜欢/不喜欢两大栏 + 手动聚类管理」改成真正保守、多风格、可解释的个体记忆体系**：
  - **每首歌都是个体锚点**：打星喜欢与差评曲目先逐首独立记住并参与打分；成熟风格簇只是从共同点里提炼出来的「同类听感」，不再把每首歌强行揉进某一簇，也不再只分「喜欢簇 / 不喜欢簇」两栏。
  - **保守长出新风格**：零散池里至少 4 首彼此贴近（连通 ≥0.72、内聚 ≥0.68）且与已有风格分得开（质心相似 ≤0.78）才转正成正式簇；新歌归入已有簇要同时满足「像簇的整体主题」和「像簇里某些具体歌」，避免擦边硬塞。近重复（≥0.90）才合并；大簇内部自然裂成两拨（各 ≥4 首、内聚提升 ≥0.045）才自动拆分；不足 4 首的簇解散回个体池；风格命名按喜欢/避雷两套意境词库去重，不再出现「（其二）」。
  - **打分与解释**：喜欢证据取「最像的成熟风格簇（簇内 kNN + 质心）」与「最像的个体喜欢锚点」的较大值，差评证据同理；仍用留一校准的相对差评边界决定 👍/👎/弃权。命中成熟风格时解释会说「像你偏爱的『某风格名』这类感觉」，只是个体匹配时如实说「像你之前很喜欢的几首歌那种感觉，还没形成固定风格」；不出现 BPM、百分比、阈值、维度、数字等技术词。
  - **「我的风格」图鉴取代「风格簇管理」**：模型卡按钮改为「我的风格」；统一列表按倾向打「偏爱 / 避雷」小标签（不再分成两个分区），可筛选全部/偏爱/避雷；新增**星图**视图，用经典 MDS 把各风格质心投到平面，节点越近听感越像、越大记住的歌越多，未成风格的零散收藏默认收起可勾选显示，点节点看详情。
  - **管理只保留轻量信息维护**：聚类完全由模型自己决定——移除手动合并、拆分、停用、移出、永久锁定等操作，只支持「改名」与「恢复自动名」（接口也不再接受旧的手动聚类动作，返回明确错误）；改名立即重评全部历史缓存并刷新解释，重训按簇 id 保留改名；旧 v6 模型后台自动升级为 v7，旧人工改名按成员重合度迁移到新簇，旧缓存重评前保留展示。
- **文案/说明同步**：首页模型说明、「我的风格」面板说明与模型理解报告更新为「个体记忆 + 保守成簇 + 列表/星图 + 只改名」；理解报告继续使用音色、节奏、氛围等音乐语言，不列曲名与技术指标。
- **回归与测试**：`pref/like`、`pref/dislike` 夹具扩为各 4 首同听感样本；API 回归更新模型架构/摘要断言，新增「统一列表 + 星图坐标 + 改名/恢复自动名 + 旧手动操作被拒 + 重训保留改名」端到端用例与「保守 ≥4 成簇 / 零散个体锚点打分 / 旧 v6 改名迁移 / 星图距离合理」纯算法用例；UI 回归改用真实点击覆盖「我的风格」列表、倾向筛选、星图画布与节点点击详情、改名与恢复自动名，并断言旧合并/停用/移出控件不存在。
- **验证**：云端全量回归 **API 90/90、RUNTIME-CAPI 5/5、UI 97/97**。**验证边界**：云端为 Linux 无 Android 真机，真机请重点复核风格图鉴的滑动/触控、星图节点点击与真实曲库下新风格成簇节奏。

## 0.11.0（versionCode 217）

- **品味模型 v6 架构重构（彻底替换 v5 全局平均 MLP 主模型）**：
  - 新模块 `backend/taste_model.py`（`taste_map_v1`）：把打星喜欢的曲目按 96 维多模态听感向量组织成**多风格簇原型记忆**（自动聚簇：沿用旧簇 → 新歌归位 → 萌芽池长新簇（≥3 首转正）→ 合并相近簇 → 拆分散乱大簇（≥8 首）→ 降级/淘汰留档），差评曲目同样聚成「避雷风格簇」；样本越多能记住的风格越细，不再把所有口味揉成一个平均模板——这正是「被打星补回的歌重训后仍被判不喜欢」的根因解法。
  - **相对差评边界**：打分时找最相近的喜欢簇 `ls` 与最相近的差评簇 `ds`，仅当 `ds` 达到差评阈值且明显比 `ls` 更近（差值 ≥ margin）才投 👎；`ls` 达到喜欢阈值且不被差评反超才投 👍；其余弃权。`tLike / tDislike / margin` 由训练期留一法（排除自身，不拿自己对自己刷分）网格校准，单样本簇/小样本都有兜底，阈值上限保守裁剪避免过严。
  - **自然语言意境化解释**：每个簇用语义概念 + 声学气质生成偏主观的名字（如「宽银幕交响 · 深夜微醺」「木吉他暖风 · 午后窗边」），重名自动区分；投票行与浮窗新增 `explain / clusterName / explainKind`，用一句人话说清「更像你偏爱的哪类风格」或「更接近你不太来电的哪类风格」，**不展示 BPM、百分比、阈值、维度等技术词**；重训/改名后历史分析缓存同步重评并刷新解释。
  - **风格簇管理**：模型卡新增「风格簇管理」面板（`GET /api/preference/taste/clusters` + `POST /api/preference/taste/clusters/op`）：改名（立即生效并写入模型报告与解释）、合并（默认永久 `locked`，后续训练不再拆开）、停用/启用（不参与打分但保留）、移出误入曲目（不改用户打星，下次训练重新归位）；重训保留全部人工管理结果；淘汰簇只留档不展示。操作后自动重校准阈值并同步 `_rescore_cached_rows_fast()` 重评所有缓存。
  - **待训练提醒 + 系统负载自动更新**：`state/list_models` 返回 `pendingTrain`（自上次训练后有变化的曲目数，仅作提醒，不设门槛）与明细；模型面板顶部展示「待训练 N 首 + 立即训练」。自动更新条件改为「低频轮询（沿用 5 分钟）+ 充电且 SOC 达标 + **系统 CPU 每核负载空闲**（读 `/proc/loadavg`，不看 app 内是否在播放）+ 有新变化」，系统忙时不启动训练也**不让离线分析队列抢跑**（先等空闲更新模型）。
  - **迁移与兼容**：`is_v5_model` 只认 `taste_map_v1` / `sub_style_metric_v1`，旧 `main_mlp_v5` 主模型由现有后台无损升级线程自动重训为 v6（保留 id/名称/发布状态/选曲）；旧缓存行在重评前仍可展示，`_reconcile_votes_payload` 与 `aggregate_votes` 透传解释字段；风格模型算法、严格度三档、风格挑歌不变。
  - **文案统一**：用户可见的「主模型 / 子模型 / 口味模型」统一改为更自然的「品味模型 / 风格模型」，首页说明与浮窗同步更新；新增风格簇管理面板样式（移动端底部 sheet、适配安全区）。
- **验证**：云端全量回归 **API 89/89、RUNTIME-CAPI 5/5、UI 97/97**（新增用例：品味模型摘要与簇字段；风格簇自然命名/解释字段无技术词；改名后缓存解释立即刷新；合并锁定/停用启用/移出曲目并在重训后保持；待训练提醒；离线检查高 CPU 负载阻止自动训练且不抢跑离线队列，空闲后先训练再分析）。**验证边界**：云端为 Linux 无 Android 真机；真机请重点复核多风格样本增多后的簇合并/拆分体验、风格簇管理面板触控与真实手机负载下的自动更新时机。

## 0.10.4（versionCode 216）

- 本版修复「**主模型训练完成后，把某首被打成不喜欢的曲目补上打星、重新训练，分析结果还是原来的不喜欢**」：根因是重训只更新模型权重，历史分析缓存仍保留旧模型的投票与分桶标签，必须用户手动再点一次「重新分析」才会变。
- **修复（`backend/preference.py`）**：
  - 训练完成写库后、在把训练状态置为 `done` **之前**，用 SQLite 里按指纹缓存的声学+YAMNet 特征同步重评全部历史分析缓存（不重解码音频）：重新计算每个模型投票、票数、分桶与分数并写回 `analysis_cache`，同步刷新内存中正在展示的分析任务行。前端看到「训练完成」后刷新拿到的就是新权重下的结果，不再残留旧「不喜欢」。
  - 重评改为**逐条降级**：旧实现只要某份目录缓存里有一行缺缓存特征（已删除/解码失败文件）就整份目录跳过不刷新，这正是真机曲库上「重训后和原来一模一样」的常见触发点；现在只保留缺特征的那一行旧值并标 `voteNeedsRefresh`（界面显示「模型有更新，重新分析后刷新」），其余行照常刷新；目录级 `voteRefreshNeeded/stale` 不再把整个目录标成旧模型，缺特征行通过行内 `voteNeedsRefresh` 在文件徽标上单独提示「模型有更新，重新分析后刷新」。
  - `_rescore_cached_rows_async` 增加排队重跑标志（`_rescore_pending`）：连续重训/切换严格度时不再因「上一轮重评还在跑」而静默丢弃本次重评。
  - 修复修复分支上遗留的 `SyntaxError: name 'incomplete' is assigned to before nonlocal declaration`（`rescore_item` 内 `nonlocal` 位置错误，导致后端无法导入）。
  - 同时纳入修复分支上既有的三项修复：网页音频在前后台切换时不再隐式自动重启播放（`frontend/js/player.js`）、播放上下文为空时自动播放下一首的兜底（`frontend/js/app.js`）、任务历史持久化串行化避免并发临时文件竞争（`backend/jobs.py`）。
- **回归**：`packaging/tests/cloud/api_regression.py` 更新两条旧契约并新增 1 条端到端回归——① 重训后历史分析缓存自动带新权重版本、不再标 stale；② 「Dislike High 被模型判不喜欢 → 补打 5 星 → 重训 → 不手动重新分析，缓存中该曲直接翻为 👍（实测 likeScore 95.1）」；③ 自动训练门禁测试改用未分析目录副本（已分析目录不再重复入队）。云端 API 88/88、RUNTIME-CAPI 5/5、UI 全量通过。

## 0.10.3（versionCode 215）

- 本版修复真机反馈「**歌单自动下一首后，状态栏位置反复停在 0–2s、像在重试播放**」的原生播放缺陷（0.9.0 去掉 nativeWrite 自动启动后潜伏、0.10.1 连播重构后暴露）。
- **根因（`AaudioAudioSink.java` / `aaudio_sink.cpp`，与 ExoPlayer 播放核心 Media3 1.5.1 源码逐行核对 + 仿真复现）**：
  - 歌单相邻曲目自动切换时渲染器保持 `STATE_STARTED`，`ExoPlayerImplInternal.maybeUpdatePlayingPeriod` 只在渲染器处于 `STATE_ENABLED` 时才调 `AudioSink.play()`——**切歌本身不会再调一次 `play()`**。
  - 但新曲目 FLAC 流信息（采样率/声道/编码）与上一首不同，或解码器重建触发 `onOutputFormatChanged` → `MediaCodecAudioRenderer` 调 `audioSink.configure()`；另有合法时序是 `play()` 先于 `configure()` 到达（渲染器先 READY → `onStarted` → `play()`，随后才 `onOutputFormatChanged`）。
  - 本仓库 `AaudioAudioSink` 旧实现没有保存 Media3 契约要求的「播放意图」（对应 `DefaultAudioSink.playing`）：`configure()` 直接 `nativeClose` 旧流 + `nativeOpen` 新流，新 AAudio 流停在 **OPEN** 未 `requestStart`；`setPreferredDevice()` 换输出设备重开新流同样不启动；`play()` 在 `nativeActive=false`/先于 configure 到达时意图直接丢失。硬件流不推进 → 表现就是 `playing=true / READY / positionMs=0 / meter 全 0`，`nativeWrite` 反复重试同一块导致 `meterFrames` 暴涨——与真机诊断快照完全吻合。
  - 附带缺陷：C++ `nativeStart` 不幂等（对已 STARTED 的流再 `requestStart` 返回非 OK，会把 `playing` 误置 false 并写 error）；`nativeWrite` 未拦截 OPEN 等不可写状态。
- **修复**：
  - `AaudioAudioSink.java`：新增 `playing` 播放意图字段（`play()`→true，`pause()/reset()/release()`→false，`flush()/configure()` 不改，与 `DefaultAudioSink` 语义一致）；`play()` 走统一的 `startHardwareLocked()`（幂等启动 + `onPositionAdvancing` 仅发一次）；`configure()` 成功 `nativeOpen` 后若 `playing` 立即启动新流并重置 `positionAdvancingSent`；`configureFallback()` 把播放意图同步给回退 sink；`setPreferredDevice()` 切设备后若 `playing` 立即启动；`handleBuffer()` 在新段锚定首帧处按 `if (playing)` 兜底启动（等价 `DefaultAudioSink.handleBuffer` 的 `if (playing) play()`）；`handleDiscontinuity()` 按意图兜底启动；`pause()` 绝不自启（暂停态 `configure()` 保持安静）。
  - `aaudio_sink.cpp`：`nativeStart` 幂等（STARTED/STARTING 直接返回并保持 `playing=true`）；`nativeWrite` 在流非 STARTED/STARTING/PAUSED/PAUSING（OPEN/STOPPED/FLUSHED 等）时返回 0 背压，不丢帧、不误报写失败。
- **验证（红绿仿真对照）**：新建 `PlaylistTransitionSimTest`（4 用例：gapless+configure 无 play、play 先于 configure、暂停后 configure 不得自启且 play 后可续播、播放中切输出设备），用仓库真实 `AaudioAudioSink.java` + `aaudio_sink.cpp` 链接模拟 AAudio 运行。修复前用例 1 稳定复现 `FAIL: B1-body 起播后位置不前进 posUs=1000001000000 ptsStartUs=1000001000000 meterFrames=315883155`；修复后 4/4 通过（B1/B2 位置随 PTS 正常推进到曲末、C 暂停期间位置冻结且恢复后续播、D 切设备后继续推进），0.10.1 的 `AudioSinkSimTest` 6/6 回归通过。**验证边界**：云端 Linux 无 Android 真机，AAudio 为桩模拟；真机请升级后在歌单里让两首不同采样率/码率的 FLAC 自动连播复核。

## 0.10.2（versionCode 214）

- 本版修复 0.10.1 真机依赖中心反馈：**YAMNet「音乐语义与音色引擎」已安装（18.6MB）却显示「运行异常 · 可修复」，运行自检报 `TfLiteTensorCopyToBuffer 失败：1`**，导致模型训练 / 喜好分析 / 子模型风格挑歌全部不可用。FFmpeg 与依赖下载/中转路径正常。
- **根因（Android 专属 ctypes C-API 路径，云端 Python 引擎路径看不见）**：
  - 真机走 `backend/tflite_capi.py` 的 ctypes 直调 `libtflite.so`（TFLite 2.16.1 C API）。YAMNet 模型输入是变长波形 `[-1]`，**频谱输出 `[T,64]` 是动态形状张量**：`TfLiteInterpreterAllocateTensors` 后 dim0 只是占位下限 1 帧（256 字节），真正 `Invoke` 时由频谱算子按 15600 采样重算为 96 帧（24576 字节）。
  - 旧封装在 Allocate 后把三个输出的 `TfLiteTensorByteSize` 缓存死，Invoke 后仍拿旧字节数（256）调 `TfLiteTensorCopyToBuffer`，而 TFLite `c_api.cc` 对该调用做 `tensor->bytes != output_data_size → kTfLiteError(1)` 校验，于是稳定失败（前两个 521/1024 静态输出正常，第 3 个动态频谱输出必错）。云端回归用的是 `ai_edge_litert` Python 引擎（每次 invoke 后动态查 shape），所以完全没暴露。
- **修复**：
  - `backend/tflite_capi.py`：去掉输出字节数缓存。每次 `Invoke` 后重新 `TfLiteInterpreterGetOutputTensor` 取指针、`TfLiteTensorByteSize` 取当前实际字节数（缓存字段只作最近一次观测值供展示），按实际字节数分配 `c_char` 缓冲复制再转 float 列表；错误信息补充输出序号与字节数。新增可选绑定的 `TfLiteTensorNumDims` / `TfLiteTensorDim` 与 `output_last_dims()`（按静态最后一维定位输出，不再依赖会随动态帧数变化的总元素个数）。
  - `backend/semantic.py` `_CApiEngine`：优先按 `output_last_dims()` 的最后一维（521 / 1024）定位分数与嵌入输出，取不到时再退回总元素数匹配；失败报错带 `dims/floats` 现场。
  - `backend/deps.py`：`verify_package()` 对「文件完整但 installed.json 残留 `runtimeReady=False`」的已安装包（旧版缺陷留下的异常标记）现场重探一次并写回自愈（带 20s 冷却，失败不反复加载引擎；`require_or_error` 复用同一 `_mark_runtime_ready`）。**升级 0.10.2 后无需重新下载 15MB YAMNet 包**，打开依赖中心即自动恢复「已安装 · 就绪」。
- **回归补盲（这类「云端路径≠真机路径」缺口不能再漏）**：
  - 新增 `packaging/tests/cloud/runtime_capi_regression.py` 并接入 `run_cloud_suite.py`（共 5 项）：用契约级假 C 库复刻「Allocate 后输出字节数小、Invoke 后变大、`CopyToBuffer` 字节数不符返回 1」的 TFLite 语义，跑真实 `TFLiteCInterpreter` 与 Android `_CApiEngine` + `semantic.self_test()` 整链（旧代码在此必挂）；校验真实 YAMNet 模型的动态频谱契约（allocate `[1,64]` → invoke `[96,64]`）；校验 `deps.verify_package` 残留异常标记自愈与失败分支冷却；若提供宿主可用的同版 TFLite 2.16.1 C 库（`AC2_TEST_TFLITE_C_SO`）还会拿真实 `.so` 跑 ctypes 封装并与 `ai_edge_litert` 输出逐元素比对。
- **验证**：从 TensorFlow v2.16.1 源码构建的官方 TFLite C 库（x86_64，与设备端 arm64 `libtflite.so` 同版本同源）实跑红绿对照——**旧 `tflite_capi.py` 稳定复现 `TfLiteTensorCopyToBuffer 失败：1`**，修复版通过且与 `ai_edge_litert` 输出逐元素比对 `max|Δscore|=5.1e-05`、`max|Δemb|=9.6e-05`；Android 分支 `_CApiEngine` 与 `semantic.self_test()` 返回「模型与推理运行时自检通过」，与云端 Python 引擎同一输入对比 `max|Δscore|=1.4e-09`、`max|Δemb|=8.9e-05`；用「旧包残留 `runtimeReady=False`」的已安装目录跑 `deps.verify_package('yamnet')`，现场重探后自动写回 `runtimeReady=True`（无需重下 15MB 包）。官方云端全量回归 **API 87/87、RUNTIME-CAPI 5/5、UI 96/96** 全部通过（`page_errors=0`、`console_errors=0`）。云端无 Android 真机，升级安装后请在手机上打开依赖中心确认 YAMNet 卡片已自动变为「已安装 · 就绪」，再试一次模型训练或喜好分析。

## 0.10.1（versionCode 213）

- 本版针对 0.10.0 真机实测反馈的三个核心体验问题做根因级修复：**宫格布局优先上下分屏、依赖中心下载卡排队与 GitHub 直连失败自动切中转、真机原生播放播到结尾不自动连播下一首**。

- **1. 宫格（`grid`）竖屏优先上下分屏，不再把 2 个窗口挤成左右两窄列（`frontend/js/wintiles.js`）**：
  - 原 `computeLayout` 的 `grid` 分支在 `n>=2` 时硬编码 `cols=2`，导致竖屏开 2 个窗口排成左右各半宽的一条窄列。
  - 改为：竖屏 `1` 个满铺（播放管理取方形）、`2` 个上下两栏全宽（优先上下分屏，与自适应一致）、`3` 个上中下三层全宽、`4` 个经典 `2×2` 四宫格、`5` 个及以上 `2` 列多行宫格；横屏 `2–4` 个左右并排、更多 `4` 列多行。
  - 布局说明文案与 toast 同步改为「宫格（竖屏 2–3 个优先上下分屏，4 个起方格；横屏并排）」，不再写名不副实的「两列四宫格网格」。

- **2. 依赖中心下载卡在「排队准备下载…」自杀式根因拔除 + GitHub 直连失败自动中转（`backend/deps.py`、`deps_api.py`、`frontend/js/deps.js`）**：
  - **卡排队真凶（与下载地址无关）**：原 `start_install(pid)` 先把 `_STATE[pid]['running']=True, phase='queued'` 再启动后台线程调 `install_sync(pid)`，而 `install_sync` 第一行判断 `if cur.get('running'): return {'ok': True, 'alreadyRunning': True, ...}`——后台线程一进来就撞见自己刚写的 `running=True`，把自己误判成「别的任务正在下载」直接返回！从不发任何 HTTP 请求，也永不复位 `running=False`；`start_install_missing()` 同理整队自杀。API 返回 `ok:True` 弹出「开始下载」toast，前端按钮全部 `disabled`，只能杀进程重启后端才能清掉。
  - **修复架构**：引入 `_INFLIGHT` 集合作为「正在执行安装」的唯一并发互斥真源，`_STATE['running']` 仅作 UI 进度展示，绝不当互斥锁。`start_install`/`start_install_missing` 先原子认领 `_INFLIGHT` 再调 `install_sync(pid, _claimed=True)`；外部同步直调 `install_sync(pid)`（含 `/api/deps/install_sync`）自行认领 `_INFLIGHT`。所有正常/异常/早退路径在 `finally` 块**内部**第一行调 `_finish_inflight(pid)` 释放认领并强制复位 `running=False`；`status()` 对 `running=True` 但不在 `_INFLIGHT` 的残留状态自动标记中断可重试（自愈旧状态）。下载中禁止误点卸载。「一键补齐」的缺失判定与前端卡片完全对齐（含运行自检未就绪/完整性异常包）。
  - **GitHub 直连优先 + 自动中转**：`manifest.json` 拉取与依赖 zip 下载都先生成有序候选线路——默认第 1 条 `GitHub 直连`，第 2/3 条自动追加实测可用的公共中转前缀 `https://gh-proxy.com/`、`https://ghproxy.net/`（可用环境变量 `AC2_DEPS_RELAYS` 自定义或设 `off` 关闭；非 `github.com` 的自定义地址只走原地址；包内可选 `mirrors` 列表亦支持）。
  - **换线触发条件与防低速滴漏**：连接超时收紧至 7s、读空闲超时 18s，并内置 20 秒窗口最低 80KB 的低速看门狗；遇到连接失败、HTTP 错误（如 502/403）、返回大小与官方不符、SHA-256 校验不符或低速超时，自动删除 `.part` 残片并切换下一条线路重试（中转返回 HTML 假包或篡改字节会被 SHA-256 严格拦截并换下一线路，绝不安装）。
  - **用户可见的线路与进度**：卡片徽章区分「排队准备中…」「下载中 N%」「校验安装中…」，进度条文字实时显示当前线路（如 `GitHub 直连：4.2 / 14.9 MB（3.1 MB/s）` 或 `直连不通，已切换中转 gh-proxy.com…`）和下载速度；全部线路失败才给出按线路列明的汇总失败原因并恢复按钮可点。「刷新远端清单」toast 和顶部说明同步显示清单来源（GitHub 直连或具体中转域名）。

- **3. 真机播放到结尾不自动下一首：打通原生 ExoPlayer + 自研 AAudio Sink 真实通道（`AaudioAudioSink.java`、`aaudio_sink.cpp`）+ 前端队列/状态机加固**：
  - 说明：0.10.0 的连播验证主要跑在 Linux 网页 `<audio>` 通道，而真机默认走原生 ExoPlayer + 自研 `AaudioAudioSink`（AAudio C++ 直通）通道，审计 Media3 1.5.1 官方源码后确认自研 Sink 违反了 3 个关键契约：
    1. **`handleDiscontinuity()`（歌单相邻曲目无缝起播时 ExoPlayer 调它而非 `flush()`）状态不重置**：上一首 `playToEndOfStream()` 置了 `ended=true` 且位置锚点没重置，第 2 首一开播 `isEnded()` 就是 `true`、`positionUs` 带着第 1 首播放帧数直接越过第 2 首自身 `durationUs`，ExoPlayer 直接跳过或状态机卡死。现 `handleDiscontinuity` 在需要时安全 `pipeline.flush()`（清 pipeline `inputEnded` 防后续 PCM 被静默吞掉）、重置 `eosQueued/ended/lastReturnedPositionUs`、把位置锚点推迟到新段首个 buffer 的 `presentationTimeUs` 并调 `nativeReanchor` 对齐硬件已写帧基准（保留硬件流以支持 gapless）。
    2. **曲末假排空**：原 `playToEndOfStream()` 排不干净就把 `ended` 置 true，`isEnded()` 只看 Java 缓冲不看 AAudio 硬件未播帧，导致尾音截断/提前误报结束。现 `isEnded()` 必须 `eosQueued && pipeline.isEnded() && nativePendingFrames(handle) <= 0` 才为 true；`getCurrentPositionUs` 按 `writtenSinceAnchor` 上限钳制并单调递增，sourceEnded 时才对齐段末位置。
    3. **C++ 暂停态丢数据与误报空缓冲**：`nativeWrite` 原在 `paused` 时 `return bytes` 丢弃预缓冲 PCM 却谎报已消费；`nativePendingFrames` 在暂停时直接返回 0。现暂停态写入 AAudio 缓冲但不 `requestStart`（保留预缓冲不吞音），`nativePendingFrames` 如实返回硬件缓冲余量（修复暂停恢复卡顿与位置漂移）。
  - **前端连播断链次级根因同步拔除**：
    - `rememberSessionQueue` 在 `contextPaths` 缺失/不含当前曲时原会保留**不含当前曲**的旧会话队列导致 `hifiQueue` 找不到当前曲下标退回单曲播放；现只接受包含当前曲的队列或当前浏览列表，绝不保留与当前曲无关的旧队列。文件行点击、浏览列表播放按钮/磁贴/模态、播放面板起播全部显式传 `contextPaths`。
    - `player.js` 原生 `STATE_ENDED`（`playbackState===4`）兜底统一交给 `App.autoplayNext()`（内部按 `order/all/one/shuffle` 语义推进，不再硬限定 `order`），按曲目去重并在确认未播放/未手动暂停后触发；`autoplayNext` 增加 `Player.queueList()` 原生队列步进兜底（应对 WebView 后台重建 `sessionQueuePaths` 丢失场景）；`adoptNative` 补 `refreshRemoteQueue()`；`pauseWebSilently` 保护窗由 450ms 放宽到 1500ms 防慢机误标用户暂停。

- **回归用例补盲（防止此类问题再次漏网）**：
  - `packaging/tests/cloud/run_cloud_suite.py` + `api_regression.py`：原测试只查 `/api/deps/status`、脚本只直调 `install_sync`，从没测过 UI 真正调用的 `/api/deps/install` 与 `/api/deps/install_missing`——这正是 0.10.0 自锁能全绿发布的漏洞。现新增本地测试依赖源与 **3 个真实 HTTP 级回归**（异步 `/api/deps/install` 不卡队列直至 `done` 且内置包拒绝下载、SHA-256 损坏自动换备用线路安装成功、`/api/deps/install_missing` 入队后真实下载完成）。
  - `ui_regression.py` 新增 `grid` 宫格竖屏排布断言（2/3 窗全宽纵向分层、4 窗 2×2 且不压安全区）。
  - 原生 `AaudioAudioSink` 通过「真实未改动的 Java 源码 + 真实 C++ `aaudio_sink.cpp` 编译成 JVM 类与 `.so` + 模拟 AAudio 硬件 DAC 时钟」做红绿对照仿真：0.10.0 原版复现尾音截断与第 2 首开场即结束且位置串上一首，修复版 6 种场景（首发、`handleDiscontinuity` 无缝连切、`flush` 切歌、暂停恢复、非零起始 PTS 偏移）曲末位置误差 **0 微秒**且硬件无残留未播帧。
  - 云端官方全量回归 API **87/87**、UI **96/96** 全部 PASS（另含真手指触屏宫格多窗/依赖按钮点击截图目检与网页 `<audio>` 顺序连播 4 首及列表循环回绕发声走表验证）。真机喇叭听感、独占 USB DAC 与通知栏连播建议用户在真机上做最终复核。

## 0.10.0（versionCode 212）

- 回归：官方全量回归 API **84/84**、UI **95/95** 全部 PASS（`console_errors=0`、`page_errors=0`，耗时 509.9s），另附 9/9 真实触屏 + 真实 WAV 音频自然连播端到端冒烟通过。
- 本版围绕「模型真正听懂音色风格」「APK 极致轻量化与依赖可控」「列表自动连播下一首彻底修复」三大主线做整体架构升级，保留原全部 11 个功能模块与场景配置，并新增第 12 个模块「依赖中心」。

- **外置依赖与「依赖中心」（APK 由 25.7MB 降至 24MB 以下）**：
  - APK 不再内置 `yamnet.tflite`、`libtflite.so`/`libtensorflowlite_jni.so` 与 `libffmpegbin.so`（删除了旧的 Java TFLite 桥 `AudioCpmSemantic.java`），CI 构建时强断言三项文件零打包且 APK `<24MB`。
  - GitHub Release 固定 tag `deps-latest`（`make_latest=false`，不抢占正式版 `releases/latest`）作为官方依赖存储桶，托管 `manifest.json` 与按 SHA-256/字节大小锁定的不可变依赖 zip；`--only-ffmpeg` 在 CI 发版时增量合并远端 manifest，保留已有 YAMNet 包条目。
  - 音色引擎包（`yamnet`）：YAMNet 1024 维神经嵌入 + 521 类标签模型 `yamnet.tflite` + Android TFLite C 运行时 `libtflite.so`（取自官方 `tensorflow-lite:2.16.1` AAR，STL 静态链接仅依赖系统库，导出全部 `TfLite*` C API），Python 端通过 `backend/tflite_capi.py` 纯 `ctypes` C API 推理，APK Chaquopy 环境（仅 `starlette/uvicorn/httpx/mutagen`）无需 `numpy/torch`。
  - FFmpeg 包（`ffmpeg`）：CI NDK 交叉编译的 arm64 音频专用 `libffmpegbin.so`，外置存放并由 `ffbin.py` 优先从依赖目录执行（直接 exec 失败自动退化 `/system/bin/linker64` 调用）。
  - 第 12 个模块「依赖中心」（`deps` / `#fw-deps` / `frontend/js/deps.js` / `backend/deps.py`）：展示各包安装状态、版本、运行自检、SHA-256、下载进度与卸载/修复/深度校验；ExoPlayer（Media3）因静态被原生 MediaSession 引用保留内置，以「内置核心」说明卡展示。支持「一键补齐缺失」「刷新远端清单」「重新巡检」；窄屏平铺格位下卡片标题独占一行不被徽章挤成竖排。
  - 训练/分析联动：训练面板内嵌 `#pref-deps-bar` 状态条；模型训练、目录续跑、任务中心续跑等遇到 `DEPENDENCY_MISSING`（HTTP 200 业务体或 HTTP 400 错误 JSON）不再只弹错误 toast，而是自动跳转依赖中心并高亮缺失包卡片（18 秒青蓝发光边框并滚动至可见），手动卸载正在使用的包也会弹确认提示。

- **特征与主/子模型算法架构（`backend/pref_models.py` v5-neural）**：
  - 统一音色特征向量 `cv`（1611 维）= YAMNet 1024 维神经音色嵌入 + YAMNet 521 维音色标签分布 + 66 维 16kHz 声学特征（无随机伪投影）；16kHz 重采样解码统一走 `backend/audiodecode.py`。
  - 唯一主模型（`main_mlp_v5`，96 维输入 = 32 维声学投影 + 64 维语义概念投影）：使用用户**真实打星星级**回归 + 共享差评作为整体听感把控，全局**唯一投 👎** 的模型；目录「历史缓存保留但标 stale」语义完整保留（重训/发布不再后台洗掉全部历史缓存签名）。
  - 子模型为**风格参考集度量模型**（`sub_style_metric_v1`）：多簇球面 K-means 子风格原型（自动拆簇上限保护、权重合并）+ top-k 加权 kNN 最近参考相似度 + 留一（LoO）与背景分布联合校准阈值，给出「契合度」而非二元武断判别。打分**只投 👍 或弃权（`—`），绝不投 👎**。
  - **三档松紧免重训即时切换**：每张已训子模型卡内置「宽松 / 标准 / 严格」（`loose/standard/strict`，阈值偏移 `-0.03 / 0 / +0.03`）与参考曲数/子风格数展示；切换调用 `POST /api/preference/models/{id}/strictness`，模型 `version` 不变、无需重训，立即清投票上下文缓存并同步重算未过期缓存（历史已过期缓存原样保留 stale 状态）。
  - 风格偏好展示态 `styleOnly`（标签「风格推荐」）：当主模型未投 👍 而子模型推荐该曲时，归入整体 `bucket` 规则不变的前提下额外显示绿色「风格推荐」标签并标注来源子模型（title），不新增第 4 种 `bucket` 值。
  - **「风格挑歌」歌单排序视图（`#pref-style-overlay`）**：从子模型卡「风格挑歌」按钮打开，可填目录或用当前浏览目录，按该子模型 `styleMatch` 对目录全部曲目降序排列（支持「只看风格推荐」「包含子文件夹」「100/200/500 首上限」与松紧三档联动），每行展示封面缩略图、`styleMatch%`、最接近的其它参考曲与真实相似百分比，点任意一行把全部排序结果作为上下文队列顺序连播（行内 ★/× 打标不冒泡误播）。
  - **投票小浮窗真实百分比**：`#pref-vote-pop` 仍保持 3 个分区（👍 / 👎 / —），每个模型一项 `.pref-vote-model` 显示名称与真实概率——主模型 `👍 X% · 👎 Y%`、子模型 `契合 X%`（弃权附「未投」及真实契合百分比），全窗不再出现「未达阈值」「喜欢」「不喜欢」字样；窗口 `max-height` 按底坞/手势安全区顶边动态夹紧并内部滚动，模型多也不越界。

- **致命 bug「列表不会自动播放下一首」连根修复（三处独立根因全部拔除）**：
  1. **网页 `<audio>` 自然播完先派 `pause` 再派 `ended` 的事件顺序陷阱**：`player.js` 原 `pause` 监听不区分 `audio.ended`，在自然结束瞬间把 `userPaused=true` 写入，紧接着 `ended` 的 `if (!userPaused)` 守卫直接把 `App.autoplayNext()` 拦截——真实 WAV 实测播完第 2 首永久停在原地。修复：`pause` 监听在更新完 UI 后先 `if (audio.ended) return;`（自然结束绝不视为用户暂停），`ended` 监听增加 `if (hifi) return;` 防 HiFi 模式下网页残留事件重复跳曲，回前台续播兜底同步加 `!audio.ended`。
  2. **出厂默认配置把播放顺序预置成了随机播放**：打包的 `frontend/defaults.json` 中 `"ac2_play_mode": "shuffle"` 会在首次启动注入 `localStorage`，用户打开歌单顺序听变成随机乱跳。改为出厂 `"order"`；并加一次性升级迁移（标记 `ac3_order_default_migrated_v1`）：仅对从未手动切换过播放顺序模式（`ac3_play_mode_user_set` 为空）且当前为 `shuffle` 的用户归位为 `order`，用户手动选过的模式绝不强改。
  3. **播放顺序模式与播放通道共用同一 localStorage 键 `ac2_play_mode` 互相覆盖**：`app.js` 用它存 `order/all/one/shuffle`，而「音频输出」`audiopanel.js` 与 `settings.js` 却用同一个键存 `web/system`（内置/系统播放器），任何一边修改都会污染另一边。现拆分为独立键 `K.audioOutMode`（`ac3_audio_out_mode`）存储 `web/system`（带旧值兼容读取与清理迁移），`ac2_play_mode` 专管顺序/循环/单曲/随机。
  - **上下文队列从真实来源贯通传递**：文件浏览、曲库、喜好分析结果行（`resultRowHtml` 点击传入当前可见分组 `ctxPaths`）、播放管理队列 `.pf-q` 点击、「风格挑歌」点行均把完整列表交给 `App.setSessionQueue` / `PlayMgr.play(..., {contextPaths})`，`Player.open` 原生分支走 `App.hifiQueue`（纯字符串路径、剔除 AIFF/WebDAV 不支持项并换算下标）把多首队列一次性下发给 ExoPlayer `setMediaItems`，不再退化成单曲 `playbackOpen`。
  - **原生 `setQueue` 路径清洗、`local:` URI 剥前缀与通知栏下一首/上一首修正**：原代码把 `contextPaths`（形如 `'local:/storage/...'` 的存储层 URI）原样传给 Java `setQueue`/`play`，Java 直接 `new File("local:/...").isFile()` 恒为 false，原生多首队列在真机必返回 `queue empty` 退回网页音频。现 `native_bridge.py`（`playback_open`/`playback_queue`/`_playback` 桥 lambda）与 `AudioCpmBridge.java`（`localFsPath`，用于 `play` 与 `setQueue`）双层剥除 `local:` 前缀（与 `storage/ref.py` `parse_ref` 同口径），保证真实文件路径直达 `Uri.fromFile`；`setQueue` 过滤不存在文件时累计原下标之前的有效文件数 `validBefore` 计算真实起始位置 `idx`（不再因前段坏链把起播下标错位）；`PlaybackService` 在 `MediaSession.Callback.onMediaButtonEvent` 直接处理 `KEYCODE_MEDIA_NEXT/PREVIOUS`（含末尾回卷与 `AUDIO_CPM_NEXT` 一致行为，匿名接口实现类内 `return false` 兼容 Media3 1.5.1 默认行为），通知 `playing` 图标在 `STATE_ENDED` 时正确复位为播放态。
  - **测试同步加固**：`ui_regression.py` 的播放管理/底栏打星用例原先隐式依赖「播完不自动下一首」的旧 bug——fixture `Track One.flac` 仅 2 秒，连播修复后在后续点击中途自然切到下一曲，导致星级打到了切走的新歌上。现两处用例显式 `PlayMgr.play(ui_track1)` 后调用 `Player.pause()` 固定目标曲目再验证评价与行徽标同步（产品自动连播行为保持不变）。

## 0.9.3（versionCode 211）

- 回归：官方全量回归 API **84/84**、UI **95/95** 全部 PASS（`console_errors=0`、`page_errors=0`，耗时 514.0s；较 0.9.2 新增 7 组 CDP 真实触屏回归 `test_touch_093_regressions`，与 0.9.1 的 8 组、0.9.2 的 4 组触屏回归共同在模拟 32px 顶部状态栏 + 20px 底部手势导航热区下运行）

本版在 0.9.2「喜好分析滑到底可回顶」基础上做独立全功能真触屏复核（模拟底部手势导航小横条 `--sab` 生效、`env(safe-area-inset-*)` 为 0 的真机环境），继续揪出并根修以下隐藏 bug；完整保留 0.9.2 单容器滚动与全部既有功能契约。

- **底部手势导航安全区 `--sab` 断链（底坞/播放条/进度条伸进手势热区）**：
  - 根因：`MainActivity` 把 WebView `env(safe-area-inset-*)` 清零并以 `--sab` 下发真实底部手势区高度，但 `#player-bar` 仍是 `bottom:0`（`--wt-pb-h` 只取播放条自身 `height` 未含 `--sab`），导致播放条及进度条伸进底部 20px 手势热区、底坞压在播放条底边上。
  - 修复：`#player-bar` 改为 `bottom:var(--sab,0px)`；`--wt-pb-h` 语义统一为「底坞底边距屏幕物理底边的距离」（播放条可见时 `vh - pb.top` 含 `--sab`，隐藏时 `cssVarPx('--sab')`），由 `WinTiles.applyLayout()` 单点计算写入。自下而上形成零缝链：`[--sab 手势区] → [#player-bar] → [#phone-module-dock 底坞] → [Toast / 模块抽屉]`。
  - 设置弹层 `body .sheet-overlay` 增加 `--sab` 下 padding、`body .sheet` `max-height` 同时扣除 `--sat` 与 `--sab`；修复底部按钮贴手势条被挡、弹窗内容滚动后点不到的问题。
- **Toast 被底坞完全盖住看不见**：`body.wt-dock-on #toast-wrap` 原先 `bottom:18px; z-index:300`（既低于窗口层级又落在底坞矩形内）。改为 `bottom:calc(var(--wt-pb-h,0px) + 58px) !important; z-index:2147483550 !important`，永远在底坞上方且不被平铺窗口遮挡。
- **投票明细小浮窗贴底被遮 / 被窗口盖住**：
  - `.pref-vote-pop` `z-index` 从 `1300`（低于窗口动态层级与底坞）提至 `2147483200`（高于平铺窗口、低于模型编辑弹窗 `.pref-overlay`）。
  - 定位底部上限 `botLim` 取 `vh - --sab`、可见底坞顶、可见 `#player-bar` 顶的最小值减间距；下方放不下自动翻到所点芯片上方，仍不足夹在 `[padTop, botLim - h]` 内。贴底坞行的投票芯片点开完整可见、可滑、`×` 真点可关。
- **横滑右滑返回提示胶囊落在状态栏下**：`.ac2-swipe-hint` 原先 `top:calc(10px + env(safe-area-inset-top))`（env 恒 0 → 落在 32px 状态栏内）且 `z-index:9999` 低于全屏选曲页/弹窗。改为 `top:calc(var(--sat,0px) + 48px)`、`z-index:2147483500`，横滑途中清晰可见，小滑松手不误退页面。
- **单窗铺满态下打开「已开但在后台透明收起」的窗口像没反应**：
  - 根因：芯片临时铺满 A 窗（`focusMod` 非空）时，其余已开窗口保留原内联宽高只设 `opacity:0; pointer-events:none`（无 `hidden`）。此时用户从模块菜单点另一个**已开**的 B 窗，`App.openModule` 检测到 `wasHidden=false` 只调 `noteModuleActivated` 改 `activeMod`，不清 `focusMod`、窗口也不 unhide，屏幕仍只显示 A 窗。曲库选曲页「完成回模型训练面板」（`#lib-pick-done`）在 `pref` 已开于后台时同样中招。
  - 修复（权责分离，防后台事件劫持焦点）：`noteModuleActivated` 保持纯同步（只更新 `activeMod` 并重排，供 `App.openModule` 程序化路径安全调用）；新增导出 `WinTiles.revealFromUserAction(mod)`（清 `focusMod` 回多窗总览、设 `activeMod` 并 `applyLayout`），只在用户显式导航入口调用：① 模块菜单 `[data-mod]` 点击；② 模块菜单 `data-jump="prefview"` 快捷跳转；③ `library.js` `#lib-pick-done` 点击。保持「菜单打开回多窗总览、窗口按数量增多同屏」与「点底坞芯片铺满/回总览」两套契约互不干扰。
- **听歌自动切下一首自动弹出「播放管理」窗口并抢走当前专注窗口**：
  - 根因：自然播完 `App.autoplayNext()` 调 `playNext`/`playRandom` 未传 `opts` → `PlayMgr.play` 回调 `App.onPlayed(path, undefined)`（`quiet` 为 falsy）→ 触发 `openModule('play')` 把播放窗弹出前台并触发 `focusMod` 清空；同时原生队列切歌同步 `player.js` `adoptNative` 在主页面（非 `__AC2_FLOAT_MODE`）也以 `quiet:false` 调 `App.onPlayed`，原生队列每自动切一首歌都会抢一次屏。
  - 修复：`autoplayNext()` 中 `playRandom({quiet:true})`、`playNext(m==='all', {quiet:true})`（单曲循环 `Player.replay()` 不变）；`adoptNative` 改为 `App.onPlayed(p, {quiet:true})`（只同步曲目信息/波形/行高亮，不拉起窗口）。用户手动点歌与手动切上/下一首行为完全不变。
- **触屏回归测试新增与加固**：
  - 新增 `test_touch_093_regressions` 7 组真实 CDP 触屏（`Input.dispatchTouchEvent` 多步带触点 id 滑动 + `touchscreen.tap`）用例：① `--sab` 安全链/底坞芯片/抽屉/Toast/设置弹窗避让与点遮罩关闭；② `bar-wave`/`bar-title` 播放条与进度条避开 `--sab`、底坞零缝贴合、`#pb-expand` 切回窗口后回落；③ 贴底坞投票小浮窗可点可关 + 64 首喜好分析滑到底回顶；④ 曲库 64 首滑到底回顶 + 横滑提示落状态栏下方且小滑不误退；⑤ 任务中心长列表滑到底部操作条、回顶刷新可点 + 底坞 `×` 真点关窗删芯片；⑥ 单窗铺满态从菜单打开已开后台窗口立即可见且后台 `App.openModule` 不抢 `focusMod`；⑦ 自动切下一首只换歌、不弹播放管理窗、不抢当前铺满窗口。
  - 测试辅助遵循产品自身几何与 DOM 契约：铺满判定以 `WinTiles.safeArea()` 与可见 `opacity` 双重比对；底部播放条模式下通过 `#pb-expand`（而非窗口内 `#pf-view`）切回窗口形态；自动切歌检测直接读取顶层词法全局 `Player.current`（`const Player` 不挂在 `window` 属性上）。

## 0.9.2（versionCode 210）

- 回归：官方全量回归 API **84/84**、UI **88/88** 全部 PASS（`console_errors=0`、`page_errors=0`，耗时 430.5s；较 0.9.1 新增 4 组 CDP 真实触屏回归 `test_touch_092_regressions`）

本版针对真机试用暴露的「喜好分析滑到底部无法回到顶部」及深层隐藏交互 bug 做根因级彻查与重构，全部用 **CDP 真实触屏手势（`Input.dispatchTouchEvent` 带触点 id 的多步滑动与惯性停稳）** 复现、验收并写入官方回归（不再仅用鼠标滚轮代替手指）。

- **喜好分析触屏滑到底回不来顶部（根因修复：消除嵌套纵向滚动）**：
  - 根因：内嵌结果列表 `.pref-result-list`（`max-height:350px; overflow-y:auto; overscroll-behavior:contain`）在 Chromium 合成器中把触摸手势锁存到最近的滚动节点（即便它内容很少根本滚不动），同时 `overscroll-behavior:contain` 阻断滚动余量向外冒泡，导致手指落在列表区域时外层 `#browse-pref-view` 完全不动（最小对照实验与基线触屏实测卡死在 `scrollTop=256`）。而顶部 20 个风格标签 chip 折行成 4~5 行、窗口内可视高度只剩约 200px，「返回文件」按钮被顶出屏幕无法点击。
  - 修复：内层 `.pref-result-list` 统一改为 `max-height:none; overflow:visible; overscroll-behavior:auto`，**只保留外层 `#browse-pref-view` 单一纵向滚动容器**（`overscroll-behavior:contain` 防把滚动带出工作台）；`.bpv-tags` 改为横向单行 `nowrap` 横滑（不占多行纵向高度）；`.bpv-meta` 收紧为 12px/1.38。
  - 任务中心 `.pref-tc-list` 同步取消独立纵向 `overflow:auto` 改为随外层 `.pref-analysis-body` 一起滚动，消除同类嵌套吞手势隐患。
  - 列表重绘/轮询保持用户当前 `scrollTop`；投票小浮窗在列表滚动时自动收起不再悬空指错歌；触屏位移 >10px 后 450ms 内抑制行点击，彻底杜绝滑列表误切歌（**桌面鼠标点行播放/按比例 seek 的既有契约保持不变**）。
  - 修复行内风格标签 `[data-row-tag]` 筛选死代码：原先 click 监听首行守卫含 `closest('[data-row-tag]')` 提前 `return`，导致紧随其后的标签筛选分支永远执行不到；现在先处理标签筛选、滑动后抑制点击也生效。
- **模型弹窗顶穿状态栏 / 底部被手势条压住**：
  - `.pref-model-sheet` 取消手机端 `width:100vw; height:100dvh; border-radius:0` 直角硬铺全屏，改为 `width:calc(100vw - 14px); height:auto; max-height:calc(100dvh - var(--sat) - var(--sab) - 18px); border-radius:14px`，外层 `.pref-overlay` 按 `--sat/--sab` 留安全区 padding；全屏选曲页 `.ppk-screen` 底部同样纳入 `--sab` 避让。
- **多窗布局引擎权责归一（WinTiles 与 WinMgr 不再争抢几何）**：
  - 根因：平铺（`tiledActive()`）下 `WinMgr` 仍在转屏 `reclampAll`、`place` 后 `persist`、窗口按下/拖动/pinch/resize、`app.js` 全局画布 pinch/pan 中生效，把窗口撑回 `minW/minH` 堆在 `y=112` 互相重叠、把窗口拖离格位，并把临时平铺格位写进 `ac3_geo_*` 污染自由模式几何存档。
  - 修复：平铺模式下 `WinMgr` 的 `persist`/`apply`/`fit`/`place`/`raise`/`zoomAt`/`reclampAll`/单指拖窗/双指缩放/右下角手柄全部让位，`onRotate` 直接走 `WinTiles.layoutAll()`；`raise` 不再把格位 `zIndex` 改回 `400+`、切场景 `place` 不再撑破格子；CSS 隐藏 `.fw-resize` 手柄；`app.js` 全局画布手势在平铺下不响应；`WinTiles` 直接按格位写内联 `left/top/width/height` 并 `sync()` 同步内部状态、不触发 `persist`。
  - 点芯片临时铺满（`focusMod`）改为**真铺满安全区**（不再对 `play` 套 `fitPlaySquare` 缩成居中方块留下半截其它窗口碎片）；未参与排布的已开窗口用 `opacity:0; pointer-events:none; z-index:20` 视觉收起（不改 `hidden` class，芯片与窗口依然严格一一对应），排布窗口 `zIndex` 规范在 `40+idx`（远低于底部播放条 `2147483100`）。`play` 在非聚焦的单窗 `auto` 布局中仍保持正方形封面窗。
  - 安全区联动：平铺下 `body.wt-tiled-active` 临时将 `--ui-scale` 预览归零（退出平铺恢复原值，桌面导出的画布缩放不再撑破格子）；`safeArea().bottom` 纳入 `--sab`；原生 `MainActivity.pushInsetsToWeb` 下发 `--sat/--sab/--sal/--sar` 后显式调 `WinTiles.scheduleLayout(0)`，同时 `WinTiles` 自身通过 `MutationObserver` 监听根节点 `style` 中四个安全区变量变化自动重排（即便测试/外部脚本只改 CSS 变量也能立即避让场景栏，`#scene-add` 恢复可点）。
  - 底坞芯片横向露出：芯片较多溢出横向滚动区时，开/关窗或激活模块变化后自动把当前高亮芯片滚入 `.wt-chips` 可视区（只改 `scrollLeft`、不带动纵向滚动），避免新开模块的芯片藏在右侧「多窗总览」按钮下方看不到；`App.openModule`（含菜单重选已开模块）经 `WinTiles.noteModuleActivated` 同步激活态并露出芯片，点窗口本身也会露出其芯片。
- **底部播放形态衔接细节**：`#player-bar` 增加 `ResizeObserver`，元数据换行或波形异步加载导致播放条高度变化（即便 `class` 不变）时自动刷新 `--wt-pb-h` 并重排，底坞始终严丝合缝贴在播放条正上方不留缝、不重叠。
- **日志与默认配置导入隐藏问题**：
  - `logs.js` 追加日志只在原本位于底部（距底 <48px）时自动吸底；用户上翻阅读历史时新日志不再把视口拽回底部，裁剪顶部超量节点时补偿 `scrollTop`。
  - `defaults.js` `apply()` 跳过 `ac3_ui_scale` 与 `ac3_canvas_pan`，桌面导出的画布缩放/平移不再注入手机端。
- **测试契约更新与新增触屏回归**：
  - `ui_regression.py` 原「内层列表固定 350px 高」旧断言更新为 0.9.2 单滚契约（内层 `maxHeight === 'none'`、`overflowY === 'visible'`，外层 `#browse-pref-view` 滚动，行高仍 65~74px）。
  - 新增 `test_touch_092_regressions` 4 组真实 CDP 触屏回归：①原生异步改 `--sat` 自动重排不压场景栏与保存场景按钮；②36 首真实合成音频完成喜好分析后，半高双窗与单窗铺满两种形态真实手指滑到底再回顶到 `scrollTop≈0`、`#browse-pref-back` 真点可达、全程零误播放、行内标签筛选生效；③平铺拖标题栏不动、芯片铺满 `play` 真全屏无碎片、回总览无重叠且芯片一一对应；④横竖转屏往返不重叠、模型弹窗关闭键避开 32px 状态栏可点、日志上翻后新日志不抢滚动。

## 0.9.1（versionCode 209）

- 回归：官方全量回归 API **84/84**、UI **84/84** 全部 PASS（`console_errors=0`、`page_errors=0`，耗时 386.4s）；新增 7 组 0.9.1 真点回归（含注入 32px `pointer-events:auto` 模拟安卓状态栏下的顶栏/设置弹窗/全屏选曲真点、1→2→3→4 多窗自适应与四档布局、芯片与窗口开关联动、播放封面方形与底部波形条不冲突、喜好分析内嵌/目录封面回退、AIFF 四种编码 API 与窗口/行/底条三处波形、横屏挖孔 `--sal` 与桌面多窗）及 2 组 API 回归（AIFF 四编码 160 峰值波形、无内嵌封面目录封面回退），并逐张人工复核截图。

回归目标：撤销 0.9.0 手机「单主窗 + 自造迷你播放条」错误方向，回到并强化原有多窗口工作台、原「模式」底部波形条与封面体系；修复状态栏遮挡、喜好分析封面与 AIFF 波形。全部 11 个功能模块与「场景配置」原样保留。

- **状态栏安全区首帧生效、弹层/全屏页不再被状态栏挡住**：
  - 原生 `MainActivity` 清零 WebView `env(safe-area-inset-*)`，真实状态栏高度通过 `--sat`（含 `--sal`/`--sar` 横向挖孔）下发；在**最后加载的 `workbench.css` 末尾**以 `body .hdr` 权威规则取消固定 `height:37px`（改为 `height:auto; min-height:calc(37px + var(--sat,0px))`），避免 `overlays.css` 后加载或固定 `37px` 把状态栏高度吃掉。
  - 场景栏、`.sheet-overlay`/`.sheet`（设置等弹层）、`#menu-overlay`、`#batch-confirm`、模块菜单、`treeview` 右键菜单、模型投票小浮窗 `#pref-vote-pop` 全部纳入 `--sat` 纵向边界；全屏选曲页 `.ppk-screen`（`#pref-pick-screen`）显式 `padding-top:var(--sat,0px); padding-left/right:var(--sal/--sar); height:100dvh`，顶部「取消 / 完成」按钮在真机状态栏下方直接可点。
  - 有任一模块窗口打开时加 `body.wt-has-wins` 隐藏底层 `#scene-home` 首页卡片，不再透过半透明浮窗叠出文字残影；全部窗口关闭后自动恢复首页卡片。
- **多窗口同屏回归（新模块 `wintiles.js` / `WinTiles`，彻底删除 `phonework.js` 与 `phone-single`）**：
  - 手机竖屏与横屏（宽 ≤820px 或高度 ≤520 且宽 ≤1100，非 `?float=1`）进入 `body.wt-dock-on`：所有打开窗口统一由 `WinTiles` 自动排布，窗口之间互不重叠，且全部落在场景栏底与底坞（或底部播放条，取更高者）之间、并避开 `--sal`/`--sar` 横屏挖孔的安全区内；桌面宽屏保持 `WinMgr` 自由多窗不变。
  - 四档布局记忆在 `ac2_win_tile_mode`：**自适应 `auto`（默认）**（竖屏 1 窗满铺[播放窗按封面方形居中]、2 窗上下两行、3 窗三行、4 窗 2×2 四宫格、≥5 窗两列网格；横屏并排分列）、**分层 `rows`**、**宫格 `grid`**、**自由 `free`**（自由叠放）。点击底坞右侧模式键循环切换，或在底坞 `＋` 菜单顶部四枚胶囊按钮直选。
  - 场景切换（`scene_store.js`）恢复场景内**全部有效模块**同屏打开（不再只开场景第一个模块），并清掉上一场景遗留窗口；新从外面打开模块时自动回到「多窗总览」，点底坞芯片临时铺满当前模块（按钮变「多窗总览」再点即恢复全部同屏）。
- **底部窗口坞与窗口严格联动、专属配色、可删除**：
  - `#phone-module-dock` 底坞只由三段组成：左侧 `＋`（`#wt-add` 模块菜单，含四档布局胶囊 + 11 个彩色圆点模块项）、中间 `#pd-chips`（当前已打开窗口芯片 `.wt-chip[data-phone-mod]`，每个模块固定专属主题色 `--mc` 圆点/边框/底色）、右侧布局模式键（`#wt-mode`）。**没有第三块、没有 `#pd-mini` 迷你播放条、没有 `#pd-all` 旧抽屉**。
  - 芯片与真实打开的窗口严格一一对应：无论从芯片 `×`（调 `App.closeModule`）、窗口右上角 `—`、场景切换、返回手势关闭窗口，对应芯片立即消失；再打开立即出现。同一时刻按钮数量不随历史打开次数无限增长。
- **播放管理封面方形完整 + 底部波形条唯一原入口（不冲突）**：
  - 撤销自造底部迷你条；底部播放条只认原「播放管理 → 左上角 模式（`#pf-view`）→ 底部 · 波形图（`.pf-view-item[data-playview="bar-wave"]`）/ 底部 · 仅歌名（`bar-title`）/ 窗口 / 悬浮」。底部波形模式沿用原生 `#player-bar`（含 `<img id="pb-wave-base">` 真实波形与 `<input type="range" id="pb-seek">` 进度调节），底坞自动抬到 `#player-bar` 正上方（`--wt-pb-h`），绝不遮挡底部 20px 热区。
  - 用户显式打开「播放管理窗口」且当前处于底部条模式时自动切回 `window` 模式，**绝不同时出现底部条和窗口两个播放条**。
  - `auto/rows` 模式下 `play` 窗口可用空间 ≥240px 时居中排成 `min(格宽,格高)` 正方形；`.pf-bg`（背景封面）与 `.pfx-sub`（VFX 封面层）统一 `background-size:contain; background-repeat:no-repeat; background-position:center`，漂移动画缩放上限 `scale(1)`，封面完整不裁切。
- **喜好分析封面与 AIFF 波形补齐**：
  - 喜好分析曲目行（`preference.js` `resultRowHtml`）统一挂载 `lib-thumb`：优先内嵌封面 `/api/thumb`，失败或无内嵌封面自动回退所在文件夹封面 `/api/folder_cover`（`ThumbMgr.onCoverError`），底层保留占位图标；缩略图正常显示，`?thumb`/`folder_cover` 接口 404 兜底走图标（不新增 console 500）。
  - `backend/waveform.py` 新增 `_peaks_aiff` 纯 Python 直读 AIFF/AIFC（mmap 大端/小端 `sowt` 16/24/32bit PCM 逐帧抽峰，单文件约 20ms，不依赖 ffmpeg 启动开销）；`backend/aiff.py` `parse_header` 白名单补齐 `twos`/`in24`/`in32`/`fl32`/`FL32`/`fl64` 以便后端流式 WAV 重封装兼容大端整数编码；AIFF 波形缓存版本升级 `v4|`。
  - 安卓内置 ffmpeg 构建脚本（`packaging/android/ffmpeg/build_ffmpeg_android.sh`）解码器白名单补齐 `pcm_s32be`/`pcm_f32be`（AIFF 32bit/浮点），编码器补 `pcm_s24be`；CI `.github/workflows/build-gradle.yml` 加入 AIFF/PCM 组件存在性校验。

## 0.9.0（versionCode 208）

- 回归：官方全量回归 API 82/82、UI 77/77 全部 PASS（page_errors=0、console_errors=0）；另在 390×844、1280×900、844×390 三视口真实鼠标点击点遍全部 11 个功能模块与场景配置，校验手机单主窗/底部模块坞不遮挡与弹层安全视口，并人工复核模型卡、全屏选曲、投票浮窗、VFx 截图。

产品级整体重构收口：明确主/子模型职责、文件夹歌单全屏选曲与增量训练、全模块手机单主窗+场景坞，系统排查修复通知栏播放异常、暂停后自动复播/卡顿、VFX 展示与假开关：

- **主模型全局唯一、职责彻底分清**：
  - 全局只存在一个主模型（列表永远第 1 位、徽标「主模型 · 唯一」，不可删除，删除请求只重置权重而不产生第二个主模型；再发「新建主模型」只返回既有唯一主模型并提示已存在）。
  - 主模型只从「全部打星曲目 + 共享差评负样本」训练，训练集自动同步打星池（不能手动挑主模型曲目，卡片按钮改为「查看曲目」）；按命名筛选/搜索随时找回主模型重训。
  - **子模型是某个文件夹歌单/风格的偏好推荐器**：训练时可导入共享差评作负样本，但打分时**只投正向风格推荐 👍 或弃权（—），绝不投 👎**；分析结果是否「不喜欢」**只由主模型决定**，即使多个子模型同时投 👍 也不会把主模型判 👎 的曲目推翻或混算。
- **子模型选曲去繁琐、全屏选曲页**：
  - 废弃「弹窗置顶盖住曲库 / 拉起曲库待勾选再回训练面板点导入」的繁琐流程，改为在模型编辑里点「浏览文件夹歌单选曲」进入**独立全屏选曲页**（置于所有弹窗之上、严格限制在视口内，底部「完成 / 取消」明确退出，取消零副作用，训练模块不被顶死）。
  - 支持**勾选/绑定整个文件夹歌单**（自动全选，「含子文件夹」可选）、**全选本页 / 取消本页**、**单首勾选或排除**（`excludedPaths` 持久记忆，下次同步/重训绝不把被排除曲目加回）、「已选曲目」页签实时查看合并结果；自动用文件夹名生成不重复的建议模型名。
  - 后端 `_sync_submodel_sources` 每次训练/重训/点「同步新曲」前自动合并绑定文件夹里的新增歌曲；支持重复重训追加新歌，同时保留单首排除记忆。同时修复裸指纹字符串被 `abspath` 拼成工作目录假路径导致提交报「合并后为空」的后端缺陷。
- **训完自动参与打分，去掉「手动发布」门槛**：
  - 子模型训练完成后直接进入「参与打分」状态（`status='published'` 且保留权重），卡片动作改为「暂停打分 / 恢复打分」（暂停后从投票明细和分析缓存立即剔除该模型的票，无需重跑分析；恢复后立即回到参与名单与顶部 `#pref-voters`）。
  - 兼容旧习惯：后端 `publish(false)` 置为暂停、`publish(true)` 恢复打分。
- **模型评分结果统一纯图标 + 高对比配色**：
  - 分析结果投票芯片（`.pref-vote-chip`）、文件列表第一列徽标（`.pref-row-badge`）、投票明细浮窗（`#pref-vote-pop`）与分组标题全部只用 `👍 N` / `👎 N` / `—`（弃权），去掉中文「喜欢 / 不喜欢 / 待定 / 票」字样；文件列表徽标方向与整体 `bucket` 严格一致（主模型判 👎 显示珊瑚红 `👎 N`，不会被某个子模型的 👍 顶成绿色）。
  - 深色背景高对比色：👍 绿 `#4ade80`、👎 珊瑚红 `#f87171`（已分析文件徽标与芯片统一变量），点击芯片或文件徽标弹出小浮窗按 `👍` / `👎` / `—` 三组列出具体哪个模型（主/子徽标区分）投了什么与匹配度，且不触发歌曲播放；手动打星/差评保留在卡片星级按钮与徽标 tooltip 备注里。
- **手机单主窗 + 底部场景模块坞（保留全部 11 个功能模块与「场景配置」）**：
  - 保留全部 11 个模块（文件浏览、批处理、目标目录、曲库、个人喜好模型、分析任务、播放管理、音频输出、空间管理、元数据、日志）以及用户赖以组织工作流的「场景配置」（场景标签栏、保存/新建场景）。
  - 窄屏（≤820px）进入 `body.phone-single` 单主窗工作台：同屏只显示 **1 个主工作窗**，始终限制在场景栏与底部坞之间的安全视口内，不再多窗互相压盖；底部新增 `#phone-module-dock` 场景模块坞（常用模块芯片一键切换 + `☰` 全模块抽屉 + 正在播放时的迷你播放条）；桌面与横屏多窗画布保持多窗口模式，`WinMgr` 统一约束窗口安全视口。
- **修复通知栏播放操作异常、暂停后自启 / 一卡一卡**：
  - 通知栏按钮 PendingIntent 严格对齐 Media3 1.5.1 `DefaultActionFactory` 协议（显式 `ACTION_MEDIA_BUTTON` + component + `EXTRA_KEY_EVENT` 的 `ACTION_DOWN` `KeyEvent`，显式使用 `KEYCODE_MEDIA_PAUSE` / `KEYCODE_MEDIA_PLAY` / `PREVIOUS` / `NEXT` 避免双击延迟，API≥26 仅 `PLAY` 用 `getForegroundService`），服务侧经 `super.onStartCommand` 路由给 MediaSession 并返回 `START_NOT_STICKY`。
  - 用户播放/暂停意图时钟 `userIntentAtMs` 与 `userPauseSeq`/`userPlaySeq` 单调序号：通知栏、蓝牙、浮窗、网页任意一路发起的意图变化统一被前端 `syncExternalIntent` 吸收，旧状态轮询不会把外部暂停覆盖成继续播放；原生桥接加 `intentEpoch` 在入队前与 `prepare()` 后双重校验，迟到起播一律 `pause()` 撤销。
  - AAudio 原生输出层根因修复：`nativeWrite` 删除「未播放自动 `requestStart`」与「flush 后自动拉起」逻辑，暂停中写入直接返回 0；单次写入限制帧量与非阻塞超时（最多 20ms 帧量、10ms 超时）及时让出锁与解码线程，消除缓冲写满后卡在 nativeWrite 导致的「一卡一卡 / 暂停不灵」；`nativeFlush` 严格按 AAudio 官方合法状态（`OPEN/PAUSED/STOPPED` 等）先暂停落定再 flush、等 `FLUSHING` 结束再重锚 `baseFrames`，状态字段全部原子化；`AaudioAudioSink` 部分写保留未写完余量，位置推进回调每周期只发一次。
  - 主线程零标签 IO（`MediaMetadataRetriever` 移入专用后台单线程，未命中缓存立即用文件名展示）、通知刷新 60ms 防抖合并、桥接回调超时后取消迟到执行、悬浮窗服务改 `START_NOT_STICKY` 防凭空复活、后端 `native_bridge` 控制指令串行锁 + 状态查询非阻塞单飞。
- **修复播放管理 VFx 展示**：
  - 只有真正绑定 `change` 回调的项才渲染开关（「高级」分组去掉点了没用的假开关），下拉框统一 `.vfx-select`；元素卡缺失标签信息时用兜底文案，不再抛错中断后续卡片渲染。
  - 普通开关切换走原地 `syncFxControls()` 同步（保留滑杆/复选框 DOM 节点不被整表重建销毁）；播放器 10 秒闲置降暗在 VFx 展开期间不再隐藏 VFx 标题栏或盖全屏拦截层；桌面展开 VFx 自动给到舒适窗口高度；修正 `.pf-vfx-sec .vfx-row` 被高特异性 `nowrap` 旧规则覆盖导致说明文字与滑杆挤成一行的问题，手调滑杆轨道实测宽度充足（>150px）。
- **工程与测试约定治理**：清理过时的「单文件 <500 行 / 只做最小补丁」规则，更新 `AGENTS.md`、`docs/UI-DESIGN.md`；官方回归新增主模型唯一收敛、子模型不投 👎 的投票不变量、文件夹增量同步与排除记忆、全屏选曲真点与排除回显、暂停/恢复打分、手机单主窗+坞切换、VFx 无假开关与滑杆可用性断言。

## 0.8.36（versionCode 207）

统一模型与投票口径、大拇指投票结果，修复「暂停后仍自动播放 / 后台一卡一卡」与播放管理「VFx 选项展示」问题：

- **拆掉双轨主模型矛盾**：喜好面板顶部移除旧的「当前模型 `pref-…` / 开始训练 / 回滚」入口，改为只显示「喜好数据池」计数与「参与打分」名单；所有训练、重训、选曲、改名、发布、删除统一在「我的模型」完成。模型卡片以用户起的模型名为标题（不再显示内部 ID），模型名唯一（重名创建/改名拒绝）。
- **旧无名模型一次性收编**：历史 `name=''` 无名模型迁移进「我的模型」统一管理（命名为「原模型」，保留原权重并继续已发布投票），其余无名空壳清除；旧的「开始训练 / 自动训练」原地更新默认命名主模型，不再反复产生无名行。
- **只有「已发布」模型参与投票**：主/子只区分训练曲目来源（主模型用全部打星曲目、子模型用曲库手选并记忆已同步曲目），草稿一律不投票；已发布模型重训或改选曲目后保持「已发布」。新建未训练模型点「发布」会自动先训练、训完自动发布。
- **投票标签只用大拇指 + 数字**：分析结果行与文件列表模型徽标去掉「喜欢/不喜欢/票」中文文字，改为 `👍 N` 与 `👎 N`（窄屏也不隐藏；手动标记过的行 ★/× 按钮有持久高亮态）。点击芯片弹出紧贴芯片的小浮窗，按 `👍` / `👎`（以及有票时的「弃权」）分区列出具体哪个模型投了哪边；已取消发布的模型不再出现在浮窗与票数里（缓存自动调和，无需重跑分析）。点击芯片或 ★/× 按钮不会再误触播放歌曲。
- **修复「暂停后自动还在播放 / 后台一卡一卡」**：
  - 起播请求序号与暂停意图锁：慢响应的起播回调在用户点暂停后到达时不会把歌重新放出来；暂停无条件双路齐停（网页 `<audio>` 与原生 ExoPlayer 都停），并在暂停后保护窗内持续压停未停稳的原生播放。
  - 原生桥接新增 `playWhenReady`（播放意图），修复缓冲期 `isPlaying=false` 导致点「暂停」误执行成 `play`/`resume` 的问题；进度条拖动定位与切后台再回前台不再擅自解除暂停。
  - 通知栏改为幂等的暂停/播放动作（`AUDIO_CPM_PAUSE`/`AUDIO_CPM_PLAY`），服务改为 `START_NOT_STICKY`（系统回收重启后不重投播放指令）；CPU 唤醒锁按 `playWhenReady` 持有，缓冲期不释放锁避免 Doze 限频断流造成断续卡顿；暂停后频谱不再盲恢复空跑取数。
- **修复播放管理「VFx 选项展示」**：
  - 修复点击 `VFx` 触发 `wake is not defined` 报错中断的问题；
  - 修复 `#pf-vfx-body` 误带 `pf-sf-body` 类导致桌面端被 CSS 规则设成 `display:none`、面板只剩 30px 空标题栏看不到任何选项的问题；
  - 「频谱 / 声谱 / VFx」改为三选一互斥标签（不再出现频谱与 VFx 同时高亮），展开 VFx 时自动收起列表与谱面、撑高窗口并完整落在视口内，一屏展示多行干净的效果开关；分组默认折叠、展开状态记忆，切换内部 tab 滚动归零，滑块拖动不中断，调参页读数不再重叠。

- 回归：云端全量回归 **RESULT: PASS**，API **82/82**、UI **74/74**（新增「播放暂停意图与 VFx 面板展示」回归用例），`page_errors=0`、`console_errors=0`；另完成多模型用户视角独立体验脚本 29/29 项与播放暂停/VFx 独立场景 19/19 项实测验收。

## 0.8.35（versionCode 206）

多模型训练的曲目来源与重复训练体验升级：

- **主模型只能通过打星曲目训练**：主模型训练时一键全选全部喜欢（打星）曲目，不可单独取消。
- **子模型只能通过曲库已有歌曲训练**：选中子模型训练（新建/选曲）时**自动拉起曲库并进入待勾选状态**，勾选跨视图/文件夹累计（多选态允许进入文件夹，选择不丢）；回训练面板点「**一键导入曲库已选择歌曲**」把勾选同步进该模型。
- **记住已同步曲目**：每个模型持久化训练曲目条目（`{path, fingerprint, title, artist, album}`），重新打开编辑器自动回显（可单条移除），方便对主模型和子模型重复训练；旧库字符串指纹自动兼容为打星池条目。
- **主/子筛选与重复训练**：模型卡带「主模型/子模型」「已发布/草稿」徽标按命名区分；「我的模型」列表新增按主/子筛选 + 按命名搜索，快速定位要重复训练的模型。
- **发布按钮**：每个命名模型卡上都有「发布/取消发布」，发布后参与打分投票（未训练禁止发布）。
- **分析行快捷评价**：喜好分析结果行新增「★ 喜欢（打星浮窗）/ × 不喜欢（一键）」，可直接给已分析曲目评喜欢/不喜欢，反馈进入打星池/共享不喜欢供下次训练。
- 回归：API 82/82；UI 73/73（多模型用例改为曲库勾选流，并覆盖筛选与结果行评价）。

## 0.8.34（versionCode 205）

个人喜好从单模型升级为**多模型管理与多模型投票打分**：

- **模型体系**：`models` 表新增命名（name）、类别（主模型 main / 子模型 sub）、状态（草稿 draft / 已发布 published）、训练曲目（train_tracks）与更新时间；旧库的单模型自动映射为「已发布主模型」，无需迁移操作。
- **模型管理**：「模型状态」卡下新增「我的模型」卡与模型编辑浮窗：新建、改名、改选训练曲目、训练、发布、删除；子模型改选曲目后回到草稿，未训练的模型禁止发布。
- **训练曲目记录**：每个模型记录自己训练用的喜欢曲目指纹，方便下次追加更多曲目继续训练；喜欢曲目池来自打星曲目，**不喜欢曲目所有模型共享**。
- **主模型一键全选**：主模型训练时自动全选全部喜欢曲目（不可单独取消）；子模型手动勾选部分喜欢曲目。
- **多模型投票打分**：分析时当前主模型与全部已发布命名模型同时投票（按 id 去重），行内标签带票数（如「喜欢 2」「不喜欢 1」），平票（含 0:0）归入「不确定」。
- **投票明细浮窗**：点结果行的票数芯片弹出小浮窗，列出每个模型的喜欢/不喜欢/弃权与匹配/排斥分，ESC 关闭。
- **接口**：`GET/POST /api/preference/models`、`POST /api/preference/models/{id}/rename|tracks|train|publish`、`DELETE /api/preference/models/{id}`；分析任务与结果行透传 `modelCount`/`likedVotes`/`dislikedVotes`/`voteDetail`。
- **离线分析**：暂停/恢复的竞态修复（任务先在内存注册再标 DB running；停止优先命中内存任务；暂停时保证进度 > 0），恢复继续分析不再出现 0/24 空转。
- 回归：API **82/82**；UI **73/73**（含新增「多模型管理 + 投票浮窗」用例）。

## 0.8.33（versionCode 204）

全模块视觉/交互统一收口与声谱用例修正：

- **全模块颜色/字号 token 化**：`base.css` 新增语义扩展 token 阶梯（文字阶、面板阶、状态扩展、玻璃/遮罩透明度阶梯、语义色透明度阶梯、字号阶梯 `--fs-*`），全部 11 个样式表与 JS 内联样式中的 560+ 处硬编码颜色和全部硬编码字号清零；画布绘制色（波形/声谱/VFX 艺术色）属程序化美术色，不在模块 UI token 范围。
- **任务面板进度条接入 `ac-progress`**：转码/重命名/元数据批处理的进度条复用统一组件（确定性进度 + indeterminate），删除 `process.css` 中重复的进度条实现。
- **任务中心状态徽标统一 `ac-chip`**：删除重复的 `.pref-tc-chip` 样式与状态色定义，`error` 状态类统一为 `failed`。
- **空态单一来源**：`.detail-empty` 行内空态样式收敛到 `controls.css`，与 `ac-empty` 同族，删除 `process.css` 重复定义。
- **修复 10 秒淡出铺满**：无操作淡出时「喜好」条（`.pf-pref`）此前只降透明度、仍占据 33px 空间，导致谱面不能铺满窗口；现在与其余控件一样退出布局，谱面数据顶到窗口四边。
- **UI 用例按现行产品约定修正**：声谱/频谱默认收起、只有用户点「声谱/频谱」才展开（与「拼铺声谱默认关闭、仅选中时自动展开」的用户偏好一致）。3 条历史失败用例改为先点 `#pf-sf-toggle` 再断言内嵌展示/50% 透明度/idle dim；声谱模式页签断言只统计两个 `data-sf-mode` 页签，VFX 按钮不再计入。
- 回归：API `81/81`；UI `69/72` → **`72/72`**（历史 5 项频谱失败全部修复）。

## 0.8.32（versionCode 203）

空间管理开放缓存 TTL / 上限配置，并接收「封面动效」维护区块：

- **缓存自动清理策略可在空间管理里配置**：封面缓存、AIF 中间格式缓存、波形缓存、封面动效缓存分别可设置「TTL（未使用清理天数，1–365 天）」和「上限（MB，1–8192 MB）」，默认值保持不变（封面/AIF 3 天 / 150 MB、波形 14 天 / 30 MB、封面动效 14 天 / 150 MB）。支持保存与恢复默认，前后端都会校验范围，非法值不会写入。
- **持久化与即时生效**：配置保存到数据目录的 `ac2_cache_policy.json`，重启后继续生效（优先于环境变量默认值）；保存后立即用于启动整理、缓存访问触发整理和「按策略立即整理缓存」，确认弹窗会按当前配置列出各类策略，封面动效的运行时清理也改为读取这一份配置。手动保存不会自动删文件，需点「按策略立即整理缓存」立即清理。
- **封面动效维护移入空间管理**：设置页的「封面动效」区块整体迁移到空间管理（状态徽标、已缓存张数/占用/上限/已跳过专辑提示，以及「计算当前」「此专辑不动效」「清除缓存」三个维护动作），设置页不再保留重复入口；开关与全部参数仍在「播放管理 → VFX」。清除缓存或计算当前后会同步刷新空间占用与封面动效统计。
- **修复数据库表占用全部显示 0 B**：部分安卓环境的 SQLite 未编译 `dbstat` 虚拟表，按页统计抛错后每个表都落成 0 B（行数正确但大小全错）。现在拿不到页统计时回退为按字段实际存储字节 + 行头开销估算，界面标「约 X MB/B」并说明口径；数据库总大小仍按文件精确统计，空表仍显示 0 行 · 0 B。对「0 B 但有文件」的缓存目录（如 WebDAV 下载中断留下的空 `.part`）会直接说明是 0 字节临时残留，清理即可移除。
- 回归：API 用例新增策略默认值/非法值拒绝/保存持久化/按自定义 TTL 与上限实际清理/恢复默认；UI 用例新增策略输入框校验、保存生效、恢复默认，以及封面动效维护只存在于空间管理且保留三个动作的断言。

## 0.8.31（versionCode 202）

文件夹发起分析默认带上子文件夹（视图显示范围与分析范围解耦）：

- **修复「立即分析 / 加入离线队列」只分析当前目录**：文件管理内嵌的「喜好分析」视图之前把分析请求的 `includeSubdirs` 强制成 `false`，导致从父文件夹发起分析后子文件夹既没有结果也继承不到状态。现在从文件夹发起分析（立即分析、继续、加入离线队列）默认 `includeSubdirs=true`，覆盖当前文件夹及全部子文件夹；曲目结果仍按各文件夹保存。
- **视图显示范围不变**：分析结果视图依然只展示当前目录自己的曲目，不混入任何子目录文件；`analysis_cache` 读取固定只取当前目录直接文件。含子目录任务在轮询（`analysis_state`，包括查看任务所在目录本身）时也按当前目录直接文件裁剪曲目与计数，同时保留任务真实范围 `includeSubdirs=true`、返回 `viewScoped/jobDone/jobTotal`，避免运行中视图短暂出现子目录曲目。
- **界面文案与进度更清楚**：顶部信息明确区分「视图：仅当前目录（不含子目录）」与「分析范围：含子目录」（按钮提示同步更新）；运行中状态注明任务同时覆盖子文件夹，若整个含子目录任务曲目更多则额外显示整任务进度（如 `含子目录任务 4/5 首`）。
- **任务发现与停止/继续**：`_folder_job_info` 查找本目录任务不再要求 `includeSubdirs` 完全一致（同范围优先、其次最新），`_job_meta` 带出任务真实 `includeSubdirs`，前端据此停止/继续已有任务，不因视图固定读直接文件而看不到含子目录的自身任务；启动/继续/停止后不再直接渲染未裁剪的返回状态，统一通过按当前目录裁剪的轮询更新。
- 入口行为：目录徽标点击改为进入默认范围（后续点立即分析会包含子目录）；任务中心「查看」保留该任务自身的分析范围。
- 回归：云端 API 用例更新 `analysis_state` 子目录裁剪断言（`includeSubdirs` 保持任务真实范围、新增 `viewScoped`），并新增同一含子目录任务查看父目录自身视图只显示直接文件且带整任务进度的断言；UI 用例断言点击立即分析请求体 `includeSubdirs=true`、视图信息区分显示/分析范围、结果仍只有当前目录 3 首，且子文件夹读取缓存直接继承父级结果（1/1 已分析）。

## 0.8.30（versionCode 201）

理解报告语义口径重做：概念构成占比合计 100%，文案不再误导：

- **理解报告里的音乐元素百分比改为「概念构成占比」**：先把标签高度重叠的概念合并成展示分组（`强节奏打击感` 并入 `鼓组/打击乐`、`古典` 并入 `管弦/古典配乐`、`合成器/电子音色`+`管风琴/风琴` 合并为 `合成器/键盘音色`，其余各自成组，共 20 组）；每首曲先除以该曲 Music 主类概率还原被父级泛标签吸收的概率质量，组内合并取最大后对曲目求平均，再除以 20 组总强度归一——全部概念合计 100%，可直接比较谁占得多。报告只列相对更突出的前几项，并明确写出「同一首曲可同时命中多个元素，不代表曲目比例」。
- **修正误导文案**：删除「Music、Silence 等通用标签已剔除并重新分配权重」——实际代码只是不把通用标签计入概念、并用 Music 主类概率做归一，并没有把它们的概率质量摊给其它标签；「较常见」改为「相对更突出」；「模型学到的正向/负向概念」按同一展示分组合并（组内权重相加），不再同时列出「鼓组/打击乐」和「强节奏打击感」这类重复项。
- **模型输入不变**：送进个性化网络的仍是原始 23 维概念特征（相对 Music 主类概率 ×4），本次只改报告展示口径与诊断文字，不需要重训，也不影响已有分类结果。
- **旧模型摘要自动重算**：模型 meta 增加 `summaryVersion=2`；升级后首次读取旧模型时，用已缓存的声学 embedding + 语义画像按新口径重新生成理解文本并写回 `models.summary_text`（不解码音频、不改权重），无需手动重新训练即可看到新文案。
- **语义诊断同步更新**：概念表头注明「占 Music 主类比例均值 = 原始概念概率 ÷ 该曲 Music 主类概率；AudioSet 多标签、概念不互斥，各概念数值不相加为 100%」；新增「理解报告的概念构成占比」完整列表（20 个展示分组，每组合计 100%）及 JSON `composition` 字段，方便核对。
- 回归：云端 API **79 项通过**（新增：报告与诊断不再出现「重新分配权重」/「较常见」、概念构成占比合计 100%、重叠概念已在占比中合并、旧模型摘要读取时自动按新口径重算并写回断言）；UI **66 项通过 / 5 项历史既有失败（共 71 项，与前版一致）**，5 项仍为内嵌频谱/声谱历史失败，与本次改动无关。

## 0.8.29（versionCode 200）

文件行第一列显示曲目自身的喜好分析标签 + 子文件夹继承结果自动补齐标签与分类：

- **文件行第一列显示喜好分析标签**：新增 `POST /api/preference/file_badges`（批量查询路径，只读不计算），列表/网格中每个音频文件在复选框后的第一列显示其分析分类徽标——`喜欢`（绿）/ `不喜欢`（红）/ `待定`（灰蓝）；标签取文件所在目录自己的分析缓存，或祖先目录「含子目录」分析的缓存（当前模型优先、目录最近优先、较新优先），悬浮提示显示匹配/排斥分数、是否来自上层目录的含子目录分析以及是否为旧模型结果；未分析过的文件不显示。前端沿用已有徽标占位与绘制逻辑（`preference.js` 新增文件分类缓存、`refreshFileBadges` / `scheduleFileBadges`，退出分析视图、轮询完成后强制刷新），不再需要在分析视图里逐个核对。
- **标签优先级**：同一文件已有手动评价时仍优先显示手动标签（`★N` / `不喜欢`，提示「手动评价」），手动评价清除后回退显示分析分类，两者不互相覆盖。
- **子文件夹继承父级结果时自动补齐标签与分类**：`cached_analysis` 候选排序改为「当前模型优先 → 自己的缓存优先 → 范围匹配 / 层级最近 → 更新时间新」，子目录旧的过期缓存不再挡住父目录当前模型的新结果；旧版缓存（0.8.25 之前没有 `styleTags` / `topConcepts` 或缺少分类分数）在读取时用曲目指纹对应的已保存 embedding 画像 + YAMNet 语义缓存在线补齐风格标签、概念与匹配/排斥/待定分类（不重新解码音频），并重算顶部风格标签统计；`analysis_state` 两处返回也做同样补齐（仅存在缺字段行时才读取当前模型权重，正常轮询无额外开销）。
- 回归：云端 API **78 项通过**（新增文件徽标接口分类/分数/继承来源/未分析不返回断言、旧缓存去掉标签与分数后子目录继承视图自动补齐并重建 `tagCounts`、子目录旧模型缓存不遮挡父目录当前模型结果断言）；UI **66 项通过 / 5 项历史既有失败（共 71 项）**（在文件夹分析用例中新增分析完成后回到文件列表第一列显示曲目分析标签且手动评价优先的断言），5 项失败仍为内嵌频谱/声谱历史失败，与本次改动无关。

## 0.8.28（versionCode 199）

父级分析状态继承到子文件夹 + 目录徽标第一列 + 分析视图波形与进度调整：

- **父级目录的分析状态与结果同步到每个子文件夹**：`folders_status` 统一状态机新增父级继承——父目录以「含子目录」范围发起的即时分析、离线队列任务或分析缓存，都会同步到其下每个子文件夹的徽标（队列中 / 分析中 / 已停止 / 已分析 / 旧模型 / 失败），进度按落在该子文件夹内的曲目统计，并带 `inherited / sourceDir / sourceName` 标明来源。任务中心与文件管理看到的是同一份状态，不再出现“父目录分析完了，子文件夹还显示未分析”。
- **子文件夹的分析视图继承父级结果**：`cached_analysis` 在自己没有缓存时，回退到最近一次父级「含子目录」缓存（当前模型优先），只保留落在当前子文件夹内的曲目并把缺失项归入「不确定（待分析）」；父级任务正在分析时，子文件夹视图直接展示该任务落在本目录内的实时进度（状态文案标注「继承自上层目录」）。`analysis_state` 新增可选 `dir` 参数按子目录范围过滤，前端轮询带上当前目录。
- **目录徽标移到第一列，未分析默认隐藏**：列表在复选框之后新增固定占位状态列（表头、文件夹行、文件行共用，图标与文件名保持对齐），文件夹的分析状态徽标 / 曲目评价徽标统一放在第一列；未分析时徽标为空并隐藏，不再出现“未分析”标签，也不再有点未分析徽标直接入队的隐式行为（入队仍走「喜好分析」页签内的显式按钮）。网格视图徽标移到封面左上，进入多选态时让位给复选框。
- **删除分段页签旧提示文案**：移除「在目录行可直接看到分析状态」及其样式。
- **喜好分析视图曲目行支持行内波形与进度调整**：结果行补上 `data-path`，正在播放的曲目在分析视图里与文件管理/曲库一致铺虚化波形并高亮已播放段；点击行内任意横向位置按比例调整进度（正在播放直接 seek，其它曲目从点击比例起播），点击封面图标正在播放则从头重播。重绘结果列表后自动补铺波形。
- 回归：云端 API **77 项通过**（新增父级入队→子目录继承「队列中」、父级含子目录分析完成→子目录继承「已分析」1/1、子目录视图继承父级结果只含本目录曲目、`analysis_state` 带 `dir` 范围过滤断言）；UI **66 项通过 / 5 项历史既有失败**（更新为第一列徽标位置、未分析隐藏、提示文案删除断言，新增分析视图行内波形与点击 seek / 按比例起播断言），5 项失败仍为内嵌频谱/声谱历史失败，与本次改动无关。

## 0.8.27（versionCode 198）

两模块交互重新整理（文件管理 · 喜好分析 · 个人喜好模型）+ 视觉统一：

- **文件管理改为「文件 | 喜好分析」分段页签**：删除标题栏/工具栏里重复的三个入口按钮（标题栏「喜好分析」、工具栏「喜好分析」「加入离线队列」），路径栏下方固定两段页签，当前目录是文件视图还是分析视图一目了然、不再误触。
- **文件夹行直接显示分析状态**：新增 `/api/preference/folders_status`（批量查询目录），文件浏览列表的每个文件夹右侧显示状态徽标——未分析 / 队列中 / 分析中 / 已停止 / 已分析 / 旧模型 / 失败。已分析（最新模型）点徽标或行内按钮直接进入该文件夹的分析结果视图；未分析的点它进不去，只把它加入离线队列并提示（不立即计算）。
- **离线队列自动去重与覆盖判定**：`/api/preference/offline/add` 增强 —— 结果已是最新模型时返回 `redundant` 不再入队（需要时可带 `force:true` 强制重排）；已在上层「含子目录」任务覆盖范围内的子目录返回 `covered` 指向父任务；同目录的 `paused/error/done(过期)` 旧任务复用原记录重新排队，不产生重复行；数据库层 `UNIQUE(dir, include_subdirs)` 兜底。
- **喜好分析模块收拢为任务中心**：新增 `/api/preference/analysis_tasks` 把离线队列、运行中/已停止的即时任务、已分析文件夹合并为一份带状态的统一列表；浮窗改为「调度门槛提示 + 状态筛选 chips（全部/队列中/分析中/已停止/已完成/失败，带计数）+ 任务行（进度/原因 + 停止/继续/移除/查看/重新分析）」，不再有分散的“历史目录树/离线任务”双面板。
- **「个人喜好」更名「个人喜好模型」**：模块坞标签、浮窗标题、说明文案统一改名；内容重排为「模型状态（样本数/训练状态/操作）→ AI 对我的理解 → 语义诊断与高级（折叠）」，使用引导首次可见、点「知道了」后收起，语义诊断默认折叠不再占首屏。
- **前端视觉收敛（三模块试点）**：`base.css` 增加圆角/描边/投影 token，状态徽标与任务状态 chip 统一为语义色描边样式，分段页签/筛选 chip/任务行/按钮层级统一，减少纯色大块与生硬边线。
- 回归：云端 API **77 项通过**（新增文件夹状态、`redundant`/`covered`/`force` 去重、`analysis_tasks` 合并断言）；UI **66 项通过 / 5 项历史既有失败**（新增分段页签、目录徽标、任务中心筛选/移除用例），5 项失败仍为内嵌频谱/声谱历史失败，与本次改动无关。

## 0.8.26（versionCode 197）

喜好分析停止/继续 + 管理浮窗收拢 + 文件管理入口强化：

- **正在运行的分析任务可停止/继续**：直接分析任务与离线队列任务都支持中途停止；停止会在当前曲目处理完后生效，已分析进度保存为部分结果（`partial`），重新继续时跳过已处理曲目只算剩余部分，不重复计算；应用重启后仍可基于部分缓存续跑。新增接口 `/api/preference/analysis_stop`、`/api/preference/analysis_resume`、`/api/preference/offline/stop`、`/api/preference/offline/resume`；内存任务列表中同一文件夹的旧中断任务会被新任务替换，避免“已完成但还显示可继续”。
- **离线任务新增“已停止”状态**：离线任务运行中可点「停止」，任务转为 `paused` 并保留进度，可点「继续」回到等待队列；满足“正在充电且电量 > 80%”时立即启动，否则等下一次调度。离线任务状态统计新增 `paused` 计数，已暂停任务也可点「查看」进入分析视图浏览已完成部分。
- **喜好分析浮窗只负责管理**：浮窗移除「加入离线队列」按钮和曲目结果列表，只保留进度/状态、已分析文件夹树、离线任务队列和停止/继续控制；顶部新增「查看」按钮，点击后跳到文件管理并进入当前文件夹的「喜好分析」视图（不自动开始计算）。历史目录树节点、离线任务「查看」和曲库「喜好分析」入口也统一跳到文件管理的分析视图，不再在浮窗里展示曲目结果。
- **文件管理内嵌分析视图支持停止/继续**：视图操作区新增「停止」「继续」按钮，运行中显示停止进度；停止后保留已分析结果并把未处理曲目继续放在「不确定（待分析）」，点「继续」从断点接续直至完成并覆盖为完整缓存。
- **入口更显眼**：文件管理标题栏左侧新增「喜好分析」按钮（进入视图后变为「返回浏览」），工具栏原有「喜好分析」按钮保持强调样式；曲库/历史/离线所有「查看」都直达同一内嵌视图，未分析文件夹在视图中显示待分析数量并可点「立即分析」。
- 回归：云端 API **76 项通过**（新增直接分析与离线任务停止/继续、部分缓存、断点续跑无重复、离线 paused 计数与恢复断言）；UI **66 项通过**（更新文件管理入口、浮窗仅管理、历史树跳转断言，并新增内嵌视图停止/继续流程用例），仍余 5 项历史内嵌频谱/声谱失败。

## 0.8.25（versionCode 196）

离线喜好分析与文件管理联动 + 分析结果自然语言风格标签：

- **文件管理内「喜好分析」改为视图切换**：点击工具栏「喜好分析」不再弹出独立浮窗、也不自动开始计算，而是把当前文件夹在「正常文件浏览」和「喜好分析视图」之间切换（再点或点「返回浏览」回到正常浏览）；当前路径、正常文件列表和底部播放条都不受影响。分析视图始终跟随当前文件夹，切换目录时自动刷新。
- **只分析/展示当前目录的文件**：分析视图与文件管理页「加入离线队列」都按“仅当前目录、不含子目录”处理，不把任何子目录里的音频混入当前文件夹的视图和待分析列表，与曲库的文件夹视图一致。
- **文件管理页可直接「加入离线队列」**：工具栏新增「加入离线队列」按钮，偏好视图内也有同样按钮；只把当前目录加入离线队列，不立即分析、不弹窗；统一由后台每 5 分钟检查“充电且电量 > 80%”后调度。只有显式点「立即分析」才立刻计算。
- **未分析/新增曲目统一进「不确定（待分析）」**：后端 `cached_analysis` 始终按当前目录实际文件对齐分析结果：已删除/移走的曲目从视图剔除，未分析或新加入的文件生成待分析占位行并追加到「不确定」，同时返回 `pending` 待分析数量；运行中的任务也会把尚未处理的文件放进「不确定」。
- **分析结果行更丰富**：每首已分析曲目新增自然语言风格标签（`styleTags`，如「氛围/环境」「弦乐群/弓弦」「低频轻盈」「质感平滑」「动态平缓」「器乐/纯音乐倾向」等），来自预训练 YAMNet 音乐概念 + 声学质感/动态/节奏疏密/调性色彩；不展示 BPM 等无情感意义的数字。保留匹配/排斥评分作为主要排序依据。
- **顶部风格标签筛选**：分析视图顶部显示带统计数量的标签按钮（「全部 N」+ 各标签数量），点击标签只显示带该标签的曲目，点击「全部」取消筛选；行内标签也可点选筛选。列表仍固定展示 5 行并可在内部上下滑动浏览全部；旧缓存结果自动用原有概念标签兜底。
- 旧分析浮窗（曲库入口/历史目录树/离线任务查看）保留，并同步提示待分析数量。
- 回归：云端 API **74 项通过**（新增待分析合并、当前目录不递归子目录、风格标签/标签计数断言）；UI 通过（新增文件管理内联视图、直接入队、待分析计数、标签筛选与返回浏览用例），仍余 5 项历史内嵌频谱/声谱失败。

## 0.8.24（versionCode 195）

喜好分析历史目录树 + 离线队列（充电且电量>80% 才运行）+ 高频探测收敛：

- **已分析文件夹按目录结构浏览**：喜好分析浮窗新增「已分析文件夹」面板，按本机目录层级展示所有分析过的文件夹（单链路径自动折叠为一行），显示每组“可能喜欢/可能不喜欢”数量；点击直接恢复该文件夹历史结果，不重新计算；旧模型生成的结果标注“旧模型”，有当前模型结果时优先恢复当前模型，否则回退到最近历史并提示可点「刷新」重算。
- **训练不再清空分析历史**：模型训练/回滚只切换当前模型，不删除已有文件夹分析缓存；旧结果保留供浏览并标记为旧模型，重新分析时再覆盖。
- **离线分析队列**：在某个文件夹的喜好分析浮窗点「加入离线队列」即可排队（同一目录+范围自动去重，最多 200 项）；「离线任务」面板展示调度规则、下次/上次检查、电量与队列状态、进度和失败原因，支持移除等待/完成项、清除已完成/失败记录、查看已完成结果（仅读缓存）。
- **统一 5 分钟调度门槛**：后端只运行一个常驻低频调度线程，每 5 分钟（`AC2_OFFLINE_INTERVAL_SEC`，默认 300 秒）读取一次电池，只有“正在充电且电量 > 80%”（`AC2_OFFLINE_SOC_MIN`，默认 80）才触发任务；不满足时不做任何计算。Android 端通过系统 sticky broadcast（`BatteryManager`）读取，零常驻广播/定时器；无电池环境按接通电源 100% 处理。
- **自动训练遵循同一门槛**：自动训练改为由该调度线程判断（自动训练开启、有足够新样本、上次相同样本失败不盲试）；满足条件时自动训练优先于离线分析，训练完成后下一轮（或下次满足条件）再处理队列；手动「开始训练」仍立即执行。
- **高频探测收敛**：移除偏好页面每 900ms 的播放控件定时刷新（改用切歌/评价变化事件驱动）；偏好状态与评价接口不再每次请求探测电池/触发自动训练；任务运行中的轮询间隔适当放宽（训练 1.2s、分析 1s），离线面板仅在任务真正运行中 5s 刷新、仅等待时 30s 刷新，关闭面板/窗口立即停止；历史目录树、离线状态只读本地数据库，不探测电池。
- 回归：云端 API **73 项通过**（新增目录树、离线 5 分钟/80% 门槛、去重/移除/清空、训练保留历史与旧模型回退、自动训练同一门槛与优先级断言）；UI **65 项通过**（新增历史树点击恢复与离线队列加入/移除用例），仍余 5 项历史内嵌频谱/声谱失败。

## 0.8.23（versionCode 194）

偏好语义理解校正 + 声学方向归纳去重：

- **剔除 AudioSet 通用泛标签**：YAMNet 的 `Music / Musical instrument / Silence / Sound effect / Background music / Theme music` 归为通用背景标签，不再出现在“高分标签”里，也不再参与置信度展示；诊断中单独列出其原始均值。这些标签本来就不在 23 个音乐概念里，模型并没有直接给它们权重；真正的瓶颈是 `Music` 父级标签吸收了 60%~90% 原始概率，把具体乐器/曲风挤到 1%~3%。
- **概念权重重新归一化（v4.2）**：23 维音乐概念改为按 `Music` 主类概率归一化（`概念占比 = 原始概念均值 ÷ max(0.15, Music 概率)`），再乘 4 作为模型输入；模型版本升为 `local-music-v4.2-yamnet`，升级后需重新训练一次让新权重生效，原始 YAMNet 语义缓存无需重算。
- **语义报告改为相对占比**：不再因原始概率低于 6% 就报“语义置信度偏低”，改为展示占 `Music` 主类的相对比例与组间差异；语义诊断同步显示相对占比、原始概念均值和通用标签均值。
- **声学方向归纳去重**：喜欢/不喜欢两段只写两组确有差异的特征；大调色彩、节拍脉冲、调性清晰度等两组共有的特性单列为“两组的共同点”，不再在两段里重复造成“方向重叠”的错觉。
- **重叠程度评估改进**：由“前五维均值差之和”改为标准化差异（均值差 ÷ 合并标准差）分级，避免把微小均值差说成“分类稳定”，更准确提示中等差异/边界不确定区。
- 回归：云端 API 通过（新增泛标签过滤、通用标签分组、相对占比诊断断言）；UI 沿用既有结果。


## 0.8.22（versionCode 193）

本地缓存自动清理策略（TTL + 容量上限）+ 空间管理联动：

- **封面缓存（cache/covers）**：默认 **3 天未使用自动清理**，总量上限 **150 MB**；命中缓存时刷新访问时间，超限按最久未使用优先淘汰。生成/读取封面与缩略图时自动触发（节流），启动时也会统一整理。
- **AIF 中间格式缓存（cache/aiff）**：默认 **3 天未使用自动清理**，上限 **150 MB**；命中缓存刷新访问时间，新建缓存文件后按策略整理并保护正在播放的当前文件。
- **波形缓存（cache/wave）**：默认 14 天未使用清理、上限 30 MB；封面动效缓存（cache/coverfx）默认 14 天未使用清理、上限由 300 MB 收紧为 150 MB，并自动按 `last_used` 淘汰。
- **新增 `POST /api/space/prune`**：立即执行全部缓存策略；空间管理浮窗新增“按策略立即整理缓存”按钮，每个缓存分类显示自动策略文案；启动时后台线程自动执行一次，不阻塞首屏。
- 所有阈值支持环境变量覆盖（`AC2_COVER_TTL_DAYS/AC2_COVER_LIMIT_MB`、`AC2_AIF_TTL_DAYS/AC2_AIF_LIMIT_MB`、`AC2_WAVE_TTL_DAYS/AC2_WAVE_LIMIT_MB`、`AC2_COVERFX_TTL_DAYS/AC2_COVERFX_LIMIT_MB`）。
- 回归：云端 API **69 项通过**（新增缓存策略文案、封面/TTL/150MB LRU 淘汰、AIF TTL、prune 接口断言）；UI **64 项通过**（空间管理策略展示、立即整理按钮与确认流程通过），仍余 5 项历史内嵌频谱/声谱失败。


## 0.8.21（versionCode 192）

空间管理界面 + 落幕变暗平滑 + 偏好分析折叠与排斥训练增强：

- **新增“空间管理”独立模块（菜单：空间管理）**：可视化应用缓存、曲库数据库、个人喜好数据库与模型
  占用，顶部显示总占用、文件数、磁盘余量与分类堆叠占比；按缓存目录/数据库表/模型版本精细清理，
  支持清空曲库索引（保留目录配置）、清理封面/波形/AIFF/封面动效/WebDAV/DSD 缓存、清空日志与
  更新缓存、清理声学 embedding/YAMNet 语义画像/文件夹分析缓存、删除旧模型/指定模型/全部模型，
  并对两个数据库提供 SQLite 压缩回收磁盘。**星级评价记录与不喜欢永久封存记录受保护，不提供删除。**
- **新增空间管理接口**：`GET /api/space/overview`、`POST /api/space/clean`、`POST /api/space/vacuum`；
  训练中禁止清理偏好数据、曲库扫描中禁止清空曲库索引，清理前前端弹确认框。
- **个人喜好分析结果两栏可折叠**：可能喜欢/可能不喜欢改为可展开收起，列表固定最多显示 5 行，
  内部上下滚动查看全部；不改变原文件夹列表排序与滚动位置。
- **CoverFX 落幕变暗平滑（0.7.37）**：起幕/收幕改为 5 秒缓动包络，播放进度 250ms 更新间隙按墙钟
  外推，并对落幕强度做时间域低通；seek 不再硬切清零，改为平滑过渡；缓存主体补光与远景掩膜层降低
  每帧重绘开销。
- **排斥评分区分度训练增强**：除原有的喜欢头成对排序 margin 外，给排斥头也加入成对排序 margin
  （不喜欢样本的排斥分应高于喜欢样本），让明确“不喜欢”的排斥评分拉开差距；1 星/2 星评分分别
  加入 0.25/0.10 的弱排斥目标，明确“不喜欢”仍是强标签。旧模型需重新训练一次生效。
- 回归：云端 API 68 项全部通过（新增空间统计/保护表/精细清理/压缩断言）；UI 64 项通过，
  偏好折叠与 5 行滚动、空间管理卡片/受保护行/确认后清理均通过，仍余 5 项历史内嵌频谱/声谱失败。

## 0.8.20（versionCode 191）

语义诊断输出 + 低置信度语义透明度：

- **个人喜好模块新增“语义诊断”卡片**：自动与手动“刷新诊断”显示 YAMNet 语义模型版本/可用性、
  已标注曲目语义缓存数量与缺失列表、推理模式与模式计数、平均推理帧数、全零曲目数、平均非零
  类别数、单曲最高标签均值；并分别列出喜欢组/不喜欢组 YAMNet 原始高分标签 Top10、23 个
  音乐概念原始均值与概念瓶颈偏好/排斥权重、最近相关日志。可整段复制用于排查语义是否生效。
- **新增 `/api/preference/semantic_debug` 只读接口**：不触发任何重算，不影响评价/训练状态。
- **语义概念模型缩放（模型版本升为 `local-music-v4.1-yamnet`）**：YAMNet 具体乐器/人声/曲风
  概率通常偏低，送进个性化网络时统一放大 4 倍（上限 1）以增强概念瓶颈贡献；报告与诊断仍展示
  原始概率，模型 meta 记录 `concept_scale`。旧 v4 模型自动失效需重新训练一次；声学 v3 与语义
  YAMNet 缓存继续复用，不会重新分析音频。
- **报告低置信度可见**：若没有概念达到高置信度阈值，会列出两组相对最高的概念并明确标注低置信度，
  提示查看“语义诊断”，不再只显示“信号较弱”。
- 回归：云端 API 66 项通过（新增语义诊断接口断言，含缓存计数、Top 标签、概念表与全零检测）；
  UI 偏好流程含诊断卡片断言通过；既有内嵌频谱/声谱 5 项失败仍为历史问题。

## 0.8.19（versionCode 190）

预训练 YAMNet 音乐语义 + 概念瓶颈融合：

- **本地预训练音乐语义模型 YAMNet（离线 TFLite）**：随 APK 打包约 4MB 的 AudioSet 521 类
  YAMNet 模型与类别表，Android 原生 Java TFLite 推理（不联网、不上传音频）；对全曲高密度抽样
  窗口 16kHz 分析后汇总 521 类概率，并映射为 23 个乐器/人声/曲风概念（弦乐群、钢琴、吉他、
  铜管、木管、管弦/古典配乐、鼓组/打击乐、合成器、管风琴、人声演唱、合唱、说唱/嘻哈人声、
  口语念白、古典、爵士/蓝调、摇滚/金属、流行、电子/舞曲、氛围、民谣/乡村、拉丁/雷鬼、强节奏打击感）。
- **声学 + 语义融合的 v4 偏好网络**：保留 v3 的 128 维声学 embedding（不强制重算声学缓存），
  新增按 fingerprint 缓存的 `semantic_embeddings` 表和 `semantic_models` 登记表；模型输入自适应为
  “64/96/128 维声学 + 23 维语义概念”，隐藏层仍按样本量自适应 16–64。
- **概念瓶颈可解释报告**：网络对每个音乐概念增加可学习的偏好/排斥 skip 权重；训练完成后
  “AI 对我的理解”直接读取这些概念权重与两组 YAMNet 概念均值，输出乐器/人声/曲风/风格倾向
  （如“正向偏好弦乐群/管弦，负向排斥说唱/鼓组”），再补充音色、节奏、调性等声学描述。
- **兼容性**：不删除旧 v3 声学 embedding、评价历史和“不喜欢”封存。v4 模型与旧模型不兼容，
  升级后重新训练一次；已有声学 embedding 直接复用，只为已标注/指定分析曲目补算一次 YAMNet
  语义画像并缓存（每首仅一次，重复训练不再重算）。
- 回归：云端 API 65 项通过（含 YAMNet 语义缓存、v4 概念瓶颈维度断言）；UI 63 项通过、
  5 项既有内嵌频谱/声谱失败；另本地验证短曲与 170 秒曲目语义推理、v4 训练与报告输出。

## 0.8.18（versionCode 189）

全曲高密度间隔抽样 + 更大自适应 embedding/模型：

- **全曲高密度间隔抽样**：不再只取开头/中间/结尾 3 段。3 分钟内的曲目按 5 秒窗口、
  约 8 秒一步均匀铺满整首（32 秒以内直接分析全曲），3 分钟以上按最多 24 段 × 4 秒
  等间距覆盖全曲；纯 Python 分析的音频预算上限约 96 秒，避免暴力全帧计算。
  长曲只启动一次 ffmpeg 完整解码，在内存中仅抽取目标窗口，减少进程启动与常驻内存。
- **embedding 升级到 `local-music-v3`（128 维）**：在 v2 的 MFCC/梅尔/chroma/调性/
  节奏/动态基础上，新增全曲时间变化特征：响度波动、音色明暗波动、频谱通量波动、
  粗粝度波动、过零率波动、chroma 熵与主音集中度、onset 起伏；输入特征 75 维固定投影到
  128 维向量。
- **模型容量按样本量自适应**：存储向量上限 128 维；训练时 <24 个标注启用 64 维输入 +
  16 隐藏，24–63 启用 96 维 + 24 隐藏，64–159 启用 128 维 + 32 隐藏，160–399 启用
  128 维 + 48 隐藏，400+ 启用 128 维 + 64 隐藏，在少量样本时控制过拟合、样本增多后自动扩容。
- **兼容性**：`local-music-v3` 与 v2 模型/embedding 不兼容；升级后需重新训练一次，
  原有星级、不喜欢封存记录和评价历史全部保留，已有文件重新训练/分析时会自动按 v3 计算。
- 回归：云端 API 65 项通过（含 v3 128 维与自适应维度断言）；UI 63 项通过、5 项既有
  内嵌频谱/声谱失败；另本地验证 170 秒曲目生成 19 个全曲窗口（95 秒有效音频）、
  40 秒曲目 6 个窗口（30 秒有效音频），自适应 30 样本路径为 96 维输入 + 24 隐藏。

## 0.8.17（versionCode 188）

音乐语言分析升级 + 喜好分析浮窗 + 按文件夹保存恢复：

- **embedding 升级到 `local-music-v2`（64 维）**：解码开头/中间/结尾三段最多 24 秒，新增
  24 维梅尔频谱、13 维 MFCC 音色系数、12 维 chroma 音级/大小调估计、谱平坦度与和声/打击乐比例、
  拍速与节拍强度、动态、调性清晰度以及 2–8Hz 口语化包络调制等特征，再经固定投影编码；
  个性化网络同步扩到 64 → 16 隐藏单元 → 双输出，旧版编码器模型自动失效并提示重新训练。
- **“AI 对我的理解”改为音乐语言报告**：不再列具体曲名/代表曲目，按“配器与织体（管弦/原声器乐
  或说唱/人声律动倾向）、音色明暗/低频/粗粝度、拍速与节奏密度/打击乐、调性与大小调/和声、
  动态对比”归纳喜欢与不喜欢的方向，并指出两组最明显的区分维度；仅有充分声学证据时才使用
  “管弦”“说唱”等风格表述，证据不足时使用可验证的音色/节奏/调性描述，不展示技术指标。
- **分析视图改为标准浮窗**：`个人喜好分析`改为与曲库/播放管理一致的 `.fw-win` 浮窗，支持拖动、
  缩放、收起、置顶和几何位置记忆；打开分析窗口时仍可操作底部播放条、播放管理进度条及其他模块。
  模块坞新增「喜好分析」入口，可直接重新打开最近一次分析。
- **按文件夹保存分析结果**：后端 `analysis_cache` 按“目录 + 是否含子目录 + 模型版本”持久化结果，
  新增 `/api/preference/analysis_cache` 读取接口；再次对同一文件夹点“喜好分析”直接恢复上次保存的
  两组结果，不重新计算；模型更新或回滚会清空缓存并重新分析。
- **记住上次分析目录**：前端持久化最近分析的文件夹；关闭浮窗、切换页面或重启 App 后，从模块坞
  打开「喜好分析」会直接恢复到该文件夹上次的结果；浮窗右上角「刷新」可强制重新分析并更新缓存。
- **不打断后台分析**：收起浮窗只停止前端轮询，后台分析任务继续；再次打开同一文件夹会接续轮询或
  读取已完成缓存，避免重复计算。
- 兼容性说明：升级后需要重新训练一次模型；原有星级、“不喜欢”封存记录和评价历史全部保留。
  已有文件会在重新训练/分析时自动按 v2 重新计算 embedding；升级前已删除且只保存过 v1 embedding 的
  不喜欢记录仍永久封存，但需等文件重新出现（同指纹）后才能参与 v2 音频训练，报告会明确提示。
- 回归：云端 API 65 项全部通过；云端 UI 63 项通过、5 项既有内嵌频谱/声谱类失败（本轮未涉及该类代码）；
  新增断言覆盖音乐语言报告不列曲名、v2 embedding 训练与分析、浮窗非全屏/可缩放、分析时底部播放条可命中、
  从模块坞恢复缓存、曲库入口跨刷新恢复缓存。

## 0.8.15（versionCode 186）

本地个人喜好：显式评分 / 永久封存不喜欢 / 独立本地训练 / 文件夹一键分析：

- **显式双通道评价**：播放管理提供 5 星与“不喜欢”一键按钮；底部纯标题/波形播放条新增评价按钮，
  点开半屏面板选择星级或不喜欢；曲库与文件管理单曲行展示已有评价，长按多选后工具栏可批量评价。
  单次操作立即保存并支持撤销，批量评价必须先确认；星级与不喜欢互斥，不使用完播率、重复播放、
  跳过等隐式行为，未标注曲目保持未知。
- **“不喜欢”永久封存**：新的 `ac2_preference.db` 独立于曲库 `tracks` 生命周期；
  点过不喜欢的记录写入只增不删的 `dislike_archive` 表，删除文件、移动文件或重新扫描曲库都不会清除。
  评价事件按稳定曲目指纹（大小 + 头/中/尾内容）关联；已有 embedding 一并归档，训练不再依赖文件仍存在。
- **独立本地训练模块**：与元数据批处理同级的新“个人喜好”模块，展示喜欢/不喜欢/待分析/封存数量，
  支持手动开始训练、充电时自动训练（新增样本阈值）和回滚上一版模型。训练进度独立轮询，不阻塞评价保存。
- **纯 Python 轻量神经网络**：固定声学编码器（解码音频 → 声学特征 → 固定投影 embedding）+
  双头小 MLP（喜好有序评分 + 不喜欢概率 + 成对排序），无 numpy / 在线服务依赖；
  embedding 按指纹与编码器版本缓存，默认只计算已评价曲目或用户手动分析的目录，不预扫全曲库。
- **AI 对我的理解（纯文本）**：训练完成后只展示自然语言反馈：当前对喜好方向的归纳、代表曲目、
  不确定之处和样本不足提示；不显示准确率/损失/模型对比等技术指标，不修改或降维已训练网络头。
- **文件夹一键喜好分析**：曲库与文件管理进入本地文件夹后均可点“喜好分析”（曲库单根目录直接展示曲目时
  也支持该入口）。独立只读结果页分“可能喜欢（按匹配度排序）/ 可能不喜欢（按排斥度排序）/
  不确定或尚未分析（折叠）”，复用现有曲目行样式；分析后台渐进返回，不修改原目录排序、筛选、
  滚动位置和选择状态。
- **数据隔离**：评价、封存不喜欢、embedding、模型、文本报告、目录分析缓存全部在独立 SQLite 表；
  曲库索引重建/移动文件/删除文件不会删除封存记录。元数据不参与训练，码率与格式仍只用于展示。
- 回归：云端 API 65 项全部通过；云端 UI 63 项通过、5 项既有内嵌频谱/声谱类失败（本轮未涉及该类代码）；
  新增偏好 API（反馈/封存/训练/文本/目录分析/设置校验）与 UI（底部面板/播放管理评价/行徽标/
  批量确认/独立训练模块/两入口目录分析不改原列表）用例全部通过。

## 0.8.14（versionCode 185）

批处理确认弹窗 + 底部播放条交互与视觉 + 曲库目录层级/波形/多选移动：

- **批处理执行前全局置顶确认**：每次点击「开始执行」都会先弹出最上层自定义确认弹窗，
  汇总任务类型、处理范围/目录、目标格式、输出目录、删源提示、重命名/标签/封面参数；
  取消、点遮罩或按 Esc 均不执行，只有点「确认执行」才真正启动任务。
- **底部播放条滑动切歌跟手过渡**：横向手势锁定后立即预计算左右两个切歌目标（随机模式
  也在拖动时固定目标），当前内容随手势左右位移并渐隐，目标曲名从反方向滑入预览；
  松手过阈值后按预计算结果切歌，未过阈值或到边界回弹/提示；拖动期间仍排除波形与滑块区。
- **底部播放条视觉调整**：简约纯标题与波形图两种底部模式都保留封面缩略图；
  播放/暂停键改为半透明毛玻璃样式；移除「纯标题/波形」文字切换按钮（改由播放管理显示模式菜单切换）；
  展开按钮改为居中、更大的线性四角图标。
- **曲库按文件夹浏览目录层级**：`文件夹` 维度接入曲库目录接口，支持根目录 → 多级子目录逐级进入、
  可点击的多级面包屑、`.. 上级目录` 行、底部返回逐级回退；仅有一个曲库根时自动进入根目录。
- **曲库波形与一键 seek**：正在播放的曲目行显示与文件管理一致的已播放段波形背景，并随进度更新；
  点击行非封面区域按横向比例一键 seek（当前曲同理），点击封面例外——当前曲从头重播，其它曲从头起播。
- **曲库多选并接入目标目录移动/复制**：长按 500ms 进入多选，选择态内点击行只切换选中；
  取消到 0 首自动退出多选并隐藏工具栏；提供已选数量/全选/清空条；曲库选中项与文件管理选择合并去重后
  共用 MoveMgr，目标目录的移动/复制/撤销生效，移动后清空选择、等待增量扫描完成并刷新曲库列表。
- **曲库切歌只高亮当前曲目**：播放/曲库/文件管理统一规范化 `local:` 路径后再比较；点击新曲目时
  先立即清掉上一首的 `.on/.playing` 与波形，不等原生 open 返回；悬停底色与“正在播放”底色分开，
  修复点击切歌瞬间或异步返回后两首同时高亮。
- **曲库元数据改为码率 + 格式**：曲目行侧栏去掉年份，改为展示 `kbps` 码率与格式（FLAC/WAV 等），
  并在长元数据用例中断言年份不再出现。
- **曲库超长元数据低频走马灯**：曲名超过两行截断、或艺术家/专辑/目录单行溢出时，才挂走马灯；
  动画周期至少 14 秒、首尾各停顿 16% 且有 1.5 秒延迟，悬停暂停；短文本不包裹、不滚动。
- **整个曲库模块记住入口滚动位置**：按视图 key（目录层级/搜索词/分组/组内曲目）分别保存滚动位置；
  修复加载占位或重绘归零时 scroll 事件把已保存位置覆盖成 0 的问题，进入子目录播放后返回上级目录
  会回到进入前的位置，重开曲库也沿用各层记忆。
- 回归：云端 API 61 项全部通过；云端 UI 57 项通过、5 项既有失败（内嵌频谱/声谱类，本轮未涉及）；
  本轮新增/改造用例全部通过。

## 0.8.13（versionCode 184）

底部播放条模式修复 + 手势切歌：

- **底部模式点歌不再自动展开窗口**：选择「底部 · 简约纯标题」或「底部 · 波形图」后，
  从文件浏览点击歌曲起播只更新底部播放条，不再自动弹出工作台内的播放管理窗口；
  只有「展开窗口组件」模式才会自动拉起。
- **底部播放条全局置顶**：底部标题条/波形条的层叠优先级提到所有工作台浮窗（播放管理、
  文件浏览、任务、元数据、频谱等）与右下角模块坞之上，仍低于设置页/全屏图片预览等
  模态层；浮窗拖到屏幕底部时不会再把底部波形盖住。
- **底部播放条左右滑动切歌**：在非波形区域（标题、时间、空白/按钮处）横向拖动，
  左滑切下一首、右滑切上一首；48px 触发阈值并优先判定横向，不影响波形/进度条拖动
  和按钮点击；切歌后保持当前底部显示模式，不弹出窗口。
- 回归：云端 API 61 项全部通过；云端 UI 51 项通过，新增的底部波形模式置顶/点歌不弹窗/
  滑动切歌 3 项用例全部通过；其余 5 项失败为既有内嵌频谱/声谱用例，本轮未触及该类代码。

## 0.8.12（versionCode 183）

文件管理交互补齐 + 播放管理显示模式 / 沉浸态：

- **移动/复制「目标目录不存在」修复**：`/api/move`、`/api/copy` 的目标目录与源文件改走
  本地路径统一解析：`/sdcard` ↔ `/storage/emulated/0` ↔ `/storage/self/primary` 别名互试、
  NFC/NFD 规范化、首尾空白与前导点剥离、父目录内忽略大小写/归一化的同名条目匹配；
  仍然失败时 400 错误带 `stat` errno、父目录是否可读、相近名称等排查信息，不再只有
  一句「目标目录不存在」。移动/复制的返回 `src` 仍保留原路径，撤销继续可用。
- **选择态点击只切换选中**：文件管理长按进入多选后，点文件/文件夹只切换勾选，不再打开
  目录、播放或弹预览；点空白区域退出选择态；取消到 0 项自动收起复选框；「.. 上级目录」
  不可被长按/选中（点击仍可导航）；表头排序/列宽/全选保持原行为。
- **工具栏间距**：文件管理「全选 / 清空 / 删除」与目标目录「移动 / 复制 / 撤销」按钮
  间距由 6px 提到 10px，并给按钮补最小宽度；目标目录工具条窄宽度下允许换行不挤在一起。
- **全封面沉浸态不被切歌打断**：播放管理 10 秒无操作进入的全封面隐藏态，切歌、暂停、
  续播都不再自动退出；只有用户在播放管理页内点击/滑动（护栏上的 pointerdown 唤醒）才退出。
- **播放管理新增显示模式按钮（▤ 模式）**：可选「底部 · 简约纯标题」（只保留播放键+标题+切换/展开）、
  「底部 · 波形图」（带可拖进度波形）、「展开窗口组件」（工作台内播放管理浮窗）、
  「全局浮窗」（Android 系统级悬浮窗，沿用原能力）；底部条上另有「波形/纯标题」快速互切
  与「⤢ 展开」按钮，模式持久化到 `ac3_play_view_mode`（全局浮窗为临时态不落盘）。
- 回归：CoverFX python 72 / UI 78 / scene 93 通过；云端 API 回归 61 项通过；
  新增选择态切换/间距、四种显示模式、沉浸态抗切歌的 UI 自动化用例通过。

## 0.8.11（versionCode 182）

封面微光按「真点光源」重新取证（CoverFX 0.7.36 / shimmer-14 / fx12）：

- **无点光源封面不再误识别**：旧口径只要求 `lum − 9×9 均值 ≥ 0.18`，云雾/纹理/橙银字边上的
  1~5px 碎亮点全被当成星点（STRATUS 封面实测抽出 72 个光点 + 17 个文字碎片区）。新增点光源
  成色闸门：连通块峰值突出度 `pMax ≥ 0.40`、外圈环带（bbox 外 2~9px）反差
  `lMax − ringMean ≥ 0.45`、点状面积 `≥ 3px`；长条/片状区域要求环带反差 `≥ 0.46`。
  STRATUS 实测 0 光点 / 0 区域（只剩主体识别与分层），真散景封面仍保留 90 光点 / 6 区域，
  合成星空 33 光点 / 合成条 7 光点 + 3 区域全部保留；白底黑字（2WEI ECHOES）也回到 0。
  保护带重烤兜底增加前置条件：只有确实存在通过闸门的候选才会收窄保护带重烤，无灯光封面不再
  被硬凑动态元素。
- **光点不再错位**：`_glintsDraw` 去掉每点的 `dr` 漂移与拍点冲击径向位移，坐标改为
  `(px + 0.5) / 320` 像素中心，光点固定在原图光源像素上，只做明灭与缩放。
- **全员可闪、只限同时亮起数量**：去掉按固定 stride 抽子集，所有光点每帧都按各自相位算脉冲
  亮度，按瞬时亮度排序只画前 `keep = round(N × density)` 个——同一时刻亮起数量有上限，
  谁在亮持续轮换（40 点、密度 0.25：每帧 ≤10 个，120s 内 40 个点全部亮过）。
- 落幕离线波形采样率 160 → 320 桶（桶宽 1.5s → 0.75s），平滑窗口随桶数自适应，保持等时长平滑。
- 回归：python 72 / UI 78 / scene 93 全部通过。

## 0.8.10（versionCode 181）

落幕变暗（剧场退潮）改为**离线波形预计算**：切歌时基于后端已算好的整曲峰值包络
（`/api/waveform`，160 桶、带内存/磁盘缓存），一次性离线分段找出"高潮高簇 → 簇后下台阶"
的收尾位置，记成落幕时刻；播放时按歌曲进度查表触发，提前 0.5s 起幕，沿用原有 0.8s 起幕 /
保持 / 收幕包络。不再靠纯流式 dB 阈值判定，时机全局兼顾、不偏晚；seek 拖进度按新进度直接
查表，不沿用旧落幕状态、画面不跳变。波形解码失败或进度取不到时，自动回退现有流式判定保底；
拍点、呼吸、闪光仍吃实时电平（CoverFX 0.7.35 / shimmer-13 / fx11）。

### 离线分段口径

- **平滑**：3 桶移动平均，抹平瞬态毛刺。
- **高簇阈值**：取 p70 与中位数 ×1.35 的较大值；跌破高阈值即断簇，副歌之间的安静段不再被
  并进高潮簇。
- **回落点**：簇内峰值之后、簇尾再放宽 2 桶内，包络下台阶到 ≤ 峰值 62% 的位置。
- **过滤**：开头 6s、结尾 8s 内的点剔除；按显著度取前 2 个，相邻间距 <8s 合并。

### 链路与开销

- 切歌拉取 waveform → `analyzeDuskPlan` 得 `duskAt`；渲染器 `setPlan` 注入落幕点；音频帧
  循环把 `Player.position()` 经 `setTime` 注入歌曲进度。
- plan 缺失 / 进度为空时回退流式：保留 14dB 骤降门槛、响过确认、25s 冷却、整曲最多 2 次。
- 离线分析 O(n)、切歌一次性完成；播放期只做一次线性扫描查表，无未来音频缓冲、无暴力预读。

### 回归测试

- 探针：plan 到点提前 0.5s 起幕、峰值满幅、5s 收净；seek 回退 / 跳到两点之外不落旧幕；
  清空 plan 后回退流式条件成立。算法合成形态：全平 → null、单峰 → 1 点、双峰 → 2 点、
  头尾簇剔除 → null。三套回归 python 71 / UI 78 / scene 91 全部通过。

## 0.8.9（versionCode 180）

落幕变暗（剧场退潮）触发口径收紧：只在"先真正进过高潮段、随后当前电平相对近期峰值
骤降 ≥14dB"时才落一次幕；窄动态起伏、比底噪高几 dB 的段落不再误触变暗。纯流式计算，
不预读未来音频；seek / 切歌后 2.5s 暖机窗内不触发任何段落脉冲，画面不跳变
（CoverFX 0.7.34 / shimmer-12 / fx10）。

### 问题根因

- 旧口径落差门槛仅 8dB，且"响过"基准用全曲最安静点（dbMinSong）+10dB：只要比底噪高
  几 dB 就算响过；近期峰值 0.4dB/s 缓降（25s 才忘 10dB），远古爆点一直顶着基准；冷却
  仅 12s、无整曲次数上限。中等回落就被当成"段落收尾"，整首歌莫名反复变暗。

### 修复口径

- **骤降门槛**：近期峰值 − 当前电平 ≥14dB（归一化电平下约 5× 功率）才判为段落收尾。
- **响过确认**：改用近期段落响度高水位（_dpkLoud，慢遗忘），必须确有高潮段，不再拿底噪
  当参照。
- **高水位快遗忘**：峰值衰减 0.4 → 1.2dB/s，约 8s 内忘干净，不再被旧爆点顶高基准。
- **冷却与次数**：冷却 12s → 25s，整曲最多 2 次落幕。
- **seek / 切歌防抖**：resetEnv 记暖机时间戳，前 2.5s 只攒 AGC 包络、不触发 surge/dusk；
  既有 _fade 以当前幅度为过渡起点，避免硬跳。
- **计算方式**：维持纯流式（每帧 EMA / 滑窗，O(窗口)），不缓冲、不预读未来音频；落幕
  带 0.8s 起幕包络，毫秒级滞后在可接受范围。

### 回归测试

- 探针三场景：宽动态骤降（0.15→1.30→0.15）在骤降帧触发 1 次；窄动态起伏（落差 9dB）
  不触发；seek 暖机窗内不跳变。三套回归 python 69 / UI 78 / scene 87 全部通过。

## 0.8.8（versionCode 179）

封面自发光 shimmer-11：远景掩膜平坦门——低饱和平坦背板/天空/剪影整片进远景被压暗，
不再落在聚光灯中心与外圈背景反差出大矩形亮块；主体轮廓外只留 1~3px 羽化白边
（CoverFX 0.7.33 / shimmer-11）。

### 问题根因

- 承接 0.8.7 shimmer-10：near/mid 已把平坦背板压出主体掩膜，但远景层（far）仍按 Sobel
  清晰度判层——背板边界梯度被 7 次均值扩散进整片背板，背板 sm 值偏高，被排除在 far 之外。
  退潮③远景压暗只压 far，背板整片落在聚光灯中心没被压暗，四周白底被重压暗，
  反差出一圈大白矩形亮块（探针实测：背板留白 Δlum -2.7、外背景 -28）。

### 修复口径

- **far 平坦门**：平坦核心（bland）强制 far=1，进远景压暗层并参与远景配色；膨胀带 0.30
  保底软边；其余像素沿用清晰度分层。均色累加段平坦核心同样进 far。
- 探针实测（三张封面）：
  - ECHOES 白底大字：far cov 0.568→0.902，大矩形亮块消失，背板与外背景均匀压暗；
    字轮廓残留正向 Δ 仅 1~3px 细碎羽化（max +7），无连片宽晕；
  - SUPER X 4：near 0.173→0.171、mid 0.425→0.426，披风/黄月/折角/品牌标轮廓保留；
  - AVALON ZERO：near 0.137→0.134、mid 0.438→0.431，红色霓虹三角保留、城市暗下。
- 后端 `EFFECT_VER` `fx8` → `fx9`；info `version: 'shimmer-11'`。
- 回归：三套回归 python 69 / UI 78 / scene 87 全绿。

## 0.8.7（versionCode 178）

封面自发光 shimmer-10：主体掩膜平坦度门——低饱和、局部几乎无明暗变化的大片平坦区
（文字浅色背板、灰色天空、剪影）不进近/中景，退潮补光不再沿背板外沿描矩形大框
（CoverFX 0.7.32 / shimmer-10）。

### 问题根因

- 承接 0.8.6 shimmer-9：区域脉冲层已不再把背板烘成 sprite，但退潮（dusk）主体补光走的是
  `_bakeBands` 的 Sobel 景深掩膜。背板大矩形边界梯度被 7 次 3×3 均值扩散进整片背板，
  near/mid 阈值把扩散后的背板整片划入近/中景，`subject = near + 0.5×mid`，
  退潮补光沿这片背板轮廓描出一圈大矩形白框。
- 探针分离渲染（dusk / both 帧）：旧掩膜 echoes subject 覆盖率 0.738，背板内部 α 0.704；
  三封面饱和度分布：echoes 低饱和平坦区 ≈51%，superx 1.9%，avalon 0.2%，彩色主体与
  纯灰平坦区之间有明显空档。

### 修复口径

- **平坦度门**：原始图（不经过 sm 模糊）上计算饱和度 `sat` 与局部亮度差 `lc`；
  `sat<0.08 && lc<0.030` 判为平坦（bland），两遍 3×3 膨胀 2px 作软边带；
  near / mid 权重与均色累加段统一乘平坦度权重（平坦核心 → 0，膨胀带 → 0.35，其他 → 1），
  平坦区自然落远景。
- 探针实测（三张封面）：
  - ECHOES：near 0.159→0.047、mid 0.090→0.018、subject 0.249→0.177，背板大片白消失，
    只留字轮廓 + 底部 ECHOES 灰条轮廓；字区 Δlum +0.36（主体保留），背板内/外背景压暗；
  - SUPER X 4：near 0.179→0.173、mid 0.431→0.425，披风/黄月/折角/品牌标发光轮廓保留；
  - AVALON ZERO：near 0.147→0.137、mid 0.449→0.438，红色霓虹三角保留、城市暗下。
- 后端 `EFFECT_VER` `fx7` → `fx8`；info `version: 'shimmer-10'`。
- 回归：`coverfx_scene_test.mjs` 新增「主体掩膜不覆盖中性灰背板」断言；三套回归全绿 69 / 78 / 87。

## 0.8.6（versionCode 177）

封面自发光 shimmer-9：中性灰闸门——低饱和灰片/灰条（文字浅色背板、天空、楼房剪影）不形成
区域，避免整片泛光与背板外沿的矩形白框（CoverFX 0.7.31 / shimmer-9）。

### 问题根因

- 2WEI/ECHOES 类封面：文字背后的浅色背板是低饱和大片区域，被当 patch/strip 烘成整片 sprite，
  叠加后背板外沿糊出一圈大矩形白框；灰色天空、楼房剪影同理。
- 探针分离渲染（无 OCR 框）：shim 帧亮像素 54979，矩形背板轮廓是主要贡献；该类区域平均饱和度
  ≈ 0、平均亮度 0.55~1.0。

### 修复口径

- **中性灰闸门**：区域（strip/patch）平均饱和度 < 0.18 且平均亮度 > 0.50 时直接丢弃，不进区域
  脉冲层；点状亮点（dot）不受此闸门影响。自发光亮点应当带色彩，中性灰块只做底图、不发光。
- 探针实测（三张封面）：
  - ECHOES 文字背板：regions 40 → 0，shim 帧亮像素 54979 → 11679（约 -79%），矩形框消失，
    只保留字内裂纹星点；
  - SUPER X 4：35 个彩色区域（披风/月亮/折角/品牌标）全部保留；
  - AVALON ZERO：26 → 6 个区域，只留红色霓虹长条/三角，灰色城市与天空不再成区域。
- 后端 `EFFECT_VER` `fx6` → `fx7`；info `version: 'shimmer-9'`。
- 回归：`coverfx_scene_test.mjs` 新增「中性灰背板不形成区域」断言；三套回归全绿 69 / 78 / 86。

## 0.8.5（versionCode 176）

封面自发光 shimmer-8：大片平色块整片填充并跟随主体高亮，退潮主体补光不再溢出背景
（CoverFX 0.7.30 / shimmer-8）。

### 片状色块：整片填充，不再只描一圈边

- **根因修复**：hot 掩膜只收「局部对比突出」的像素，平色块内部局部对比≈0，进不了 hot 掩膜，
  连通块只剩轮廓一圈，区域 sprite 只烘焙边缘 → 大片色块（披风、月亮、云层、折角）在画面上
  只看到边缘一条亮线。现在 patch 在 bbox 内把与连通块均色接近（max-channel 距离 ≤ 0.17）、
  亮度 ≥ 0.28、不在文字保护带的像素补进 sprite；内部权重按平坦亮度底给（不看局部突出度），
  别的连通块不吞并。
- **片状不再独立快闪**：平色块自己没有突出点，快闪只会变成一片在抖。patch 改走 glow 通道：
  亮度跟随整体光晕（慢而稳），退潮（落幕）段再随主体补光补一档；strip（长条）保留原 `sin²·⁵`
  尖峰脉冲公式。
- **长条判定阈值放宽**：平均厚度 ≤ 5.2、轴向比 ≥ 3.0、面积 ≤ 1500，细长横条不再被误归成
  patch；方形亮片（轴向比 ≈ 1.4）仍判 patch。

### 退潮主体补光：溢出收窄到主体轮廓内

- **根因修复**：落幕补光原来只按径向渐变（近景质心 + 半径）裁剪，没有主体掩膜，整团光斑
  溢到背景云团上。现在径向渐变之后追加 `destination-in` 用 subject / near 掩膜裁剪，
  外部只留掩膜自身 7 轮 3×3 均值羽化的软边；headless Chromium 上 canvas `filter=blur` 会清空
  画布，故不再叠加滤镜模糊。

### 实测（SUPER X 4 漫画封面，探针分离渲染）

- 分类：dots 188 / lines 19 / patches 23；regions 40、regionPixels 2663、hotPixels 3400、
  glints 118（cand 235）；patch sprite 内部填充率较上一版普遍上升（0.27→0.56、0.42→0.50、
  0.60→0.71）。
- 落幕帧（duskOnly）：亮像素 82955 → 41988；轮廓 ±2px 内占比 53% → 71%；轮廓外溢出
  38682 → 12177（约 -69%）；主体内部提亮幅度不变（max Δlum 37.4）。
- 后端 `EFFECT_VER` `fx5` → `fx6`：旧封面动效缓存自动失效重算；info `version: 'shimmer-8'`。
- 回归：`coverfx_scene_test.mjs` shimmer-7 用例升级为 shimmer-8，新增「片状 sprite 整片填充
  （内部不透明占比 > 0.55）」断言；三套回归 python 69 / UI 78 / scene 85 全部通过。

## 0.8.4（versionCode 175）

合并 `release/0.0.1`（已快进到 0.8.3）：封面自发光掩膜「点状取反」+ 长条 / 片状区域整片脉冲
（CoverFX 0.7.29 / shimmer-7）。

### 点状掩膜取反：长条 / 片状区域不再冒星点

- **根因修复**：shimmer-6 的连通块闸门只把「成片大块」清零，细长亮线虽然归了 line，
  线内像素的 `dot` 权重却没有清零 → 光点候选仍沿长条撒出一串星点（霓虹线、反光条上
  像撒了闪粉）。现在只有紧凑孤立点（dot）连通块保留 `dot` 权重；
  strip（长条）/ patch（片状）一律 `dot = 0`，不再从这些区域里抽任何光点。
- **形状判定改用二阶矩（协方差）**：主轴等效长度 / 轴向比 / 平均厚度，与朝向无关，
  斜向霓虹边不再因为轴对齐 bbox 接近正方形被误判成「成片」清零。
  - dot：面积 ≤ 48、长边 ≤ 11、轴向比 ≤ 2.8、填充率 ≥ 0.28
  - strip：等效长度 ≥ 12、平均厚度 ≤ 4.5、轴向比 ≥ 2.4、面积 ≤ 700
  - patch：其余面积 10 ~ 2200 的成片亮区；太小 / 太大丢弃（`dropped`）

### 一片一起闪：区域脉冲层（`_regionsDraw`）

- 每个 strip / patch 连通块单独烘一张羽化 sprite（形状即该区域，外扩 1px + blur 2px），
  整块共用一个相位、同步明灭：`sin(t·sp·twMul + ph)` 的 `tw^2.5` 尖峰包络，
  同一时刻一起亮、一起落 —— 不再出现沿长条一颗颗跳的星点。
- 节拍仍乘 `TW_K`（1/4 频率，周期约 11~31s）；幅度走 `amt` 通道，吃拍点 / 高潮冲击 /
  高频亮度（安静段峰值约 +15~20 灰阶，响段封顶 0.95）；不漂移、不旋转，几何位置不变。
- 文字框保护带 `tx` 对区域 sprite 同样生效；平均 `tx < 0.45` 的区域（多半落在字上）
  直接跳过，避免「字的上半截在闪、下半截被护住」的半截脉冲。
- 文字重烤条件由 `glints < 10` 改为 `glints + regions < 8`：区域脉冲也算动态元素，
  不再因为长条不出光点就把保护带收窄。

### 实测（`Scene2D.shimmerOf`，真实 OCR 框）

| 封面 | 版本 | glints | cand | regions | dot / strip / patch 连通块 |
|---|---|---|---|---|---|
| AVALON ZERO（霓虹三角） | 0.7.28 shimmer-6 | 37 | 61 | 0 | 92 / 12 / — |
| AVALON ZERO（霓虹三角） | 0.7.29 shimmer-7 | **14** | 21 | **6**（4 条 + 2 片） | 83 / 15 / 11（丢弃 5） |
| LOTUS AWAKENINGS（散景莲花） | 0.7.28 | 180 | 718 | 0 | 660 / 4 / — |
| LOTUS AWAKENINGS（散景莲花） | 0.7.29 | 180 | 613 | 19 | 641 / 7 / 25（丢弃 8） |
| ELEMENTAL（云海栈桥） | 0.7.28 / 0.7.29 | 2 / 2 | 2 / 2 | 0 / 0 | 零星点 + 字形全部被文字框护住，仍基本不闪 |

- AVALON 上原先排在水平霓虹线上的 23 个星点全部消失，那条红线改为整条一起亮落；
  上方三角两条斜边（斜向长条）也各自成为区域。
- 后端 `EFFECT_VER` `fx4` → `fx5`：旧的封面动效缓存自动失效重算。
- `Scene2D.shimmerOf` 的 info：`version: 'shimmer-7'`，新增 `regions / patches / dropped /
  regionPixels`，`blobs` 字段移除（成片的 patch 不再被清零，改走区域脉冲）。
- 回归：`coverfx_scene_test.mjs` 新增 3 条 shimmer-7 用例（合成封面：横向长条 + 斜向细亮线 +
  方形亮片 + 7 颗孤立星点）：长条 / 斜线 / 亮片各自成区域；长条 / 斜线 / 亮片 bbox 内
  glint 数为 0 且孤立星点照常出光点；长条 4 等分亮相曲线相关系数 > 0.85 且峰值 > 2× 谷值
  （整块同步明灭）。

## 0.8.3（versionCode 174）

### 播放管理

- **“目录”按钮跳转到当前播放曲目所在目录**：正在播放时点顶部的「目录」，不再停留在之前
  浏览过的目录，而是直接进入当前播放曲目所在的曲库目录并展开播放列表，列出该目录的全部
  歌曲（当前曲目高亮为 ▶）。从专辑详情点「返回目录 ‹」、右滑或系统返回同样回到当前曲目目录。
- 当前曲目不在曲库（WebDAV 曲目 / 未播放任何歌曲）时，按曲库根目录处理。
- 「目录」标签补上悬停提示（跳到当前播放曲目所在目录）。
- **修复播放列表被周期性整块重建**：500ms 的状态轮询用的列表签名和目录页/专辑页写入的
  签名格式不一致，导致内容没变也每 500ms 重建一次列表（打断点击与滚动）。现在两处共用
  `queueSig()`，内容不变不再重绘。
- 回归：`packaging/tests/cloud/ui_regression.py` 新增 `playlist directory button jumps to
  current track directory` 用例，覆盖从专辑页/别的目录点「目录」和点「返回目录 ‹」两条路径。

## 0.8.2（versionCode 173）

合并 `release/0.0.1`：封面自发光「星点层」收敛（CoverFX 0.7.28 / shimmer-6）。

### 光点（星点）

- **放宽孤立点认定**：面积 ≤ 36 且长边 ≤ 9 → 面积 ≤ 48 且长边 ≤ 11，
  抗锯齿后的星点核心也能算作孤立亮点；突出度门槛 `PROM_MIN` 0.20 → 0.18，
  绝对亮度 `LUM_MIN` 0.26 → 0.28（更看重「比周围亮」，同时挡掉暗纹理）。
- **光点上限随密度扩容**：原先固定 90 个；候选稀疏时保底 90，
  候选多时按候选数的 50% 扩容、最高 180 个（`glintCap`），高密度星空不再被 90 个截断。
- **相邻去重收紧**：6px → 4px，不再把紧挨着的一对星点吞掉一个。
- **只有紧凑点状区域能成为光点**：线状高光不再抽成闪点，只留在低幅度亮度层。
- **光点漂移收敛**：漂移半径 ×1.9 → ×0.65；高潮冲击的径向位移 0.050 → 0.012，
  星星各闪各的，但不再大幅位移。

### 柔光层（线状高光）

- 三层柔光改为 `kind: 'line'`：不再漂移、旋转、缩放脉冲，也不做细闪；
  只留极弱的亮度呼吸（亮度 0.97±0.03、细闪 0.99±0.01），整层亮度同步压低
  （点/线权重 0.20/0.52/0.86 → 0.28/0.52/0.72，增益 0.51/0.46/0.39 → 0.18/0.16/0.14）。

### 其他

- 后端 `EFFECT_VER` `fx3` → `fx4`：旧的封面动效缓存自动失效重算。
- `Scene2D.shimmerOf` 的 info 增加 `glintCap / glintDedupDropped / glintCapDropped /
  hotPixels / components / dotPixels / linePixels`，version 记为 `shimmer-6`。
- 渲染核心仍以 terser 压缩产物分发（`frontend/js/coverfx.min.js`，CoverFX 0.7.28，80.5KB）；
  `release/0.0.1` 上的验收用未压缩拼接稿（"0.0.1 test bundle"，160KB）与 dev 版本号
  `0.7.30/172`、分支专用 CI 触发未带入主干。
- 回归测试：`coverfx_scene_test.mjs` 的文字保护用例改用合成亮点封面并取多时刻平均帧差
  （`.tex.jpg` 在新闸门下几乎不出光点，测不出保护带）；`coverfx_test.py` 的光点漂移断言
  同步为 0.65 倍。

## 0.8.1（versionCode 169）

封面自发光（主体自发光）两项调整。

### 闪烁频率降到 1/4

光点的闪烁正弦频率与柔光层的细闪频率统一乘 `TW_K = 0.25`（周期 ×4）：
- 单个光点闪烁周期从约 3.4~12.2s 变成 13.6~48.6s；
- 三层柔光的细闪周期从 1.9~3.0s 变成 7.6~12s；
- 峰值亮度、包络形状（tw^2.5 尖峰）、音频驱动的强弱变化都不变，只降频率。

按 90 个光点估算，全画面"闪一下"的事件率从约 17 次/秒降到约 4 次/秒。

### 只让「零星亮点 / 细长亮线」发光，成片亮区一律不闪

烘焙自发光权重（320×320 分析网格）前新增「零星」闸门：
1. 突出度 `prom = lum − 半径 4px 的局部平均`，`prom ≥ 0.20` 且 `lum ≥ 0.26` 才进候选；
   大块亮区内部亮度≈周围均值，突出度≈0，直接被挡掉。
2. 候选做 8 邻域连通块分类：
   - 小块（面积 ≤ 36 且长边 ≤ 9）→ 孤立亮点，保留；
   - 细长（长边 ≥ 12、≥ 2.2×短边、平均厚度 ≤ 4）→ 细长亮线，保留；
   - 其余（大块亮面、字形笔画团、云海纹理）→ 整块清零。

实测（720×720 输入）：散景莲花封面保留 454 个亮点 / 4 条亮线（90 个光点照常选中）；
云海栈桥封面 0 个光点、3 个小块（全部低于出光阈值）→ 完全不闪；
星空封面保留 14 个光点（最亮的孤立星点）。
文字是一大片笔画而非零星点，这一道顺带把 OCR 漏掉的镂空字/小字也压住。

## 0.8.0（versionCode 168）

第一次把「封面动效」作为完整功能发布的一版。从 0.5.49 到 0.8.0 共 42 个提交。

### 封面动效（CoverFX）

- **场景生成**：封面算一次（约 650ms，含双分辨率 OCR 与清晰度分层），结果进 SQLite 缓存，
  之后每帧只做像素合成（720px 下约 2ms）。零素材、零模型、零运行时依赖。
- **分层**：按清晰度分近/中/远三层 + 主体掩膜。分层驱动三件事：分层打光、元素跨层遮挡、
  高潮落幕时背景压暗。
- **文字安全**：OCR 找出标题区域（192+384 双分辨率、支持方块镂空字与小字号），
  文字单独成层压在特效之上——标题永远是原样，闪烁与元素都发生在它下面。
- **主体自发光**：只在「比本段最安静的时刻响够 20dB」时亮一次，整曲上限 2 次、冷却 40s；
  平缓段几乎不动，突然跨到高潮才亮一下。电平来自原生 AAudio 的独立 `meter()`，
  不再寄生频谱缓存（这是之前"展开声谱就狂闪"的真根因）。
- **动态元素**：21 种程序化形态、各自物理轨迹，按远/中/近均分跨层漂移并可被主体遮挡；
  活跃度只吃 τ≈1.2s 的慢包络，数量写死——不再跟着鼓点一明一灭。
- **剧场落幕**：峰值掉 8dB 触发，5 秒：以近景质心为圆心的聚光灯、主体补光、远景压暗、上下大幕渐合。
- **分发方式**：渲染核心以压缩产物 `frontend/js/coverfx.min.js` 分发（78.7KB / gzip 26KB），
  源码在私有仓库维护。

### 其他

- 返回三档（组件内 / 退出组件 / 退出 App）与统一返回契约、跨档震动。
- 沉浸式入口记忆：滚动位置、视图层级、快照直出。
- 曲库聚合浏览与封面预览。
- 列表字号自适应：字号与列宽统一由行高推导。

## 0.5.49

- 单输出通道约束：禁止网页与原生 HiFi 同时出声。