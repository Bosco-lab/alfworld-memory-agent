# C 给 E：闸门排除登记、记忆版本与评测交接

收件人：E（供 A、B、D 同步核对）
日期：2026-11-30
状态：本说明、C修复、v2评分工具及32局排除登记纳入本次C工程发布；未另行私信发送。团队尚未正式冻结。发布范围与核对方式见[本次C工程发布](C_main_release_20261130.md)。

本说明回复 E《闸门准备与评测对接回复》、B《B12/B13 闸门准备与材料需求》及 A《B12/B13 闸门准备与统一入口回复》中涉及 C 的事项。当前最需要补齐的是：开发任务排除集从26局登记为32局，并让首轮实际运行版本包含已经通过本地验收的 C 修复。已有资料优先复用，本轮没有新模型请求。

## 一、请 E 接续的事项

| 事项 | C 已完成／可交付 | 请 E 接续 |
|---|---|---|
| 开发任务排除 | 两份新增清单、原文及 SHA256 见下文；五份清单并集32局 | 将两份清单纳入生成器登记，补回归，更新排除审计与相关清单元数据，保留26局旧版来源 |
| 60／20局候选交集 | 已对实际远端固定提交的 TXT 核对；与32局均无交集 | 使用同一提交、文件和32局完整排除集复核并留档；不把本次无交集等同正式名单已批准 |
| M5版本 | 数据合同、渲染、记忆提示、公共提示与实现散列分别列明 | 按每个 config_id 的实际运行元数据读取；开跑前与 A 核对修复是否入库 |
| 已有轨迹 | 可提供真实 M4-V 两批、M5规则40局及来源资料；按性质分开 | 与 D 协调复用同一批资料，保留 run_key／源哈希，避免重复打包或重复计分 |
| 新记忆指标 | 独立 c-memory-metrics-v2、本地回归和六局复算已准备 | 确认指标名称、分母和未评估字段与 E 报表的对接；先保留独立报告，不覆盖历史 v1 |
| 缺少的运行与人工材料 | 当前没有首轮 M2/M5 同条件20对结果、当前拟用M4配置五局真实冒烟或M3人工成绩 | 各配置冒烟及首轮闸门按获准条件在正式冻结前执行；闸门后改过的配置冻结前补跑冒烟；正式研究与人工成绩待正式日志，不能用模拟记录代填 |

## 二、代码与版本状态

用户确认后，C工作区已保留本地修改快进到 `eabfab0ed6cda1b77e5e9adeae981245863eee01`，含E的PR15，分支仍为 `cd-handoff-20261124`。任务README冲突已按保留E候选介绍及C32局登记解决，执行结果见[C同步回归](C_main_sync_20261130.md)。上述是同步阶段基线；本次发布将C修复、评测及文档另行纳入提交，目标为远端main。A/E运行前应拉取并核对实际提交与下列源码散列，不能仅依据旧基点或memory-v1判断修复已进入环境。

| 版本层 | 首轮 M5 当前核对值 | 含义 |
|---|---|---|
| 数据合同 | `memory-v1` | 字段与语义合同；不表示实现从未更新 |
| 公共动作提示 | `p3` | 决策模型所用公共提示，与记忆更新提示分开 |
| M5记忆更新提示 | `null`／不适用 | M5由规则更新记忆 |
| M5记忆渲染 | `memory-render-v1` | 按 A 当前拟用方案核对，不在本轮切换 v2 |
| M4默认记忆提示 | `memory-p3` | 仅在对应 M4 组记录；不套到 M5 |
| 新独立评分 | `c-memory-metrics-v2` | 只用于离线诊断，旧评分器保持 |

本地已验收的 `agent/memory_rules.py` SHA256：

~~~text
6a0c0ba8cf98a8c4aa1c21185e93604a54bef62983875e5376f58f9422666317
~~~

对应 `agent/memory_render.py` SHA256：

~~~text
54443f81efd1dae5e586af335da8436f6bb04c50af6597d0c07975aefa04fa8f
~~~

原验收源码来源见C本地 `/home/char/.cache/alfworld-c-mainline-20261130/delivery-source-hashes.json` 及 `delivery-source/`；本次发布保留相同M5修复和评分实现。入库后应登记实际拉取的提交号并核对散列，方法见[本次C工程发布](C_main_release_20261130.md)。只写 `memory-v1` 或渲染版本不足以证明A使用了修复后的M5。

正式入口按 `scripts/run_cd_experiment.py`；A 已按 `group_memory_versions[config_id]` 保存分组记忆版本。全局 `--check` 输出及目录后缀中的 `memory-p3` 不能代替 M5 的实际分组提示值。E 已说明会按精确配置匹配并核对逐步 `memory_update.diagnostics`；历史缺失字段须保留缺失或注明事后重建，不能按当前默认值补造当场元数据。

## 三、开发任务排除应从26局补至32局

原三份清单并集26局保持：

| 仓库路径 | 清单局数 | 相对已登记并集的新增 |
|---|---:|---:|
| `configs/tasks/trial5_train.txt` | 5 | 5 |
| `configs/tasks/tuning20_train.txt` | 20 | 20 |
| `configs/tasks/cd_spoon1_train.txt` | 1 | 1 |
| `configs/tasks/c_memory_p6_pilot3_train_20261129.txt` | 3 | 2 |
| `configs/tasks/c_memory_capability4_train_20261129.txt` | 4 | 4 |
| 五份并集 | — | **32** |

`cd_memory_p3_dev3_train.txt` 和 `d_pilot1_train.txt` 仍已包含在原26局中，不额外计数。新增能力集虽然最初只用公开动作反馈、没有模型调用，已经参与开发检查，因此也按开发暴露任务登记排除。

### 1. p6开发清单原文

路径：[c_memory_p6_pilot3_train_20261129.txt](../configs/tasks/c_memory_p6_pilot3_train_20261129.txt)。

以下三行是文件原文，顺序及末尾换行均保留；第一行 Cup→SideTable 是旧回归，已包含于原26局。后两行 Tomato 加热、Lettuce 清洗是新增2局。

~~~text
pick_heat_then_place_in_recep-Cup-None-SideTable-28/trial_T20190907_165415_245751
pick_heat_then_place_in_recep-Tomato-None-DiningTable-24/trial_T20190907_073329_394002
pick_clean_then_place_in_recep-Lettuce-None-GarbageCan-17/trial_T20190907_163810_199572
~~~

### 2. 分项能力集清单原文

路径：[c_memory_capability4_train_20261129.txt](../configs/tasks/c_memory_capability4_train_20261129.txt)。

以下4局均在原28局之外，全部需要新增排除：

~~~text
pick_heat_then_place_in_recep-Cup-None-Shelf-1/trial_T20190906_230209_175441
pick_clean_then_place_in_recep-Spatula-None-Drawer-22/trial_T20190907_145107_155555
pick_cool_then_place_in_recep-Egg-None-Microwave-20/trial_T20190908_052011_844993
pick_two_obj_and_place-AlarmClock-None-Dresser-305/trial_T20190907_165731_066415
~~~

因此新增6局为上面第一份清单的第2、3行，以及第二份清单的全部4行；不能把两份文件的3+4直接加到26上算作33局。

### 3. 两份新增文件的哈希

| 文件 | 原始文件字节 SHA256 | 规范化文本 SHA256 |
|---|---|---|
| `c_memory_p6_pilot3_train_20261129.txt` | `554e298a19d9b27e2d971bb92fdf9dfe696db9cda8ae651ab8289fedfc28effa` | `554e298a19d9b27e2d971bb92fdf9dfe696db9cda8ae651ab8289fedfc28effa` |
| `c_memory_capability4_train_20261129.txt` | `7a7ae8d39fe5219de7f5a3c164229e8b78840a8498cfed37cb24b5de8386dd89` | `7a7ae8d39fe5219de7f5a3c164229e8b78840a8498cfed37cb24b5de8386dd89` |

本次两个文件均为 UTF-8、无 BOM、LF，含末尾 LF，所以两种哈希相同。本表规范化的精确定义为：以 UTF-8-sig 解码去除可选 BOM，把 CRLF 和单独 CR 转为 LF，再以 UTF-8 编码；不删除末尾换行或其他空白。任务集合计算另外忽略空行并取唯一 task_id，不能把集合去重或重排序后的哈希称作原文件哈希。

### 4. 实际远端候选交集复核

核对版本：`eabfab0ed6cda1b77e5e9adeae981245863eee01`。以下两文件均来自该提交的 `configs/tasks/e_gate_candidates_20261130/`，不是只根据说明中的摘要猜测：

| 文件 | 局数 | 原始字节 SHA256 | 与32局排除集的交集 |
|---|---:|---|---:|
| `gate60_train.txt` | 60 | `d438b4bd93776320f9f54e7c75abfd6796ef0b1da806c644521a02754539114f` | 0 |
| `gate_phase1_20_train.txt` | 20 | `ea9c552042fb079ba5bc59f3abcf5cae7a97a12c4c0485a5bf08f191c7a969b3` | 0 |

这与 E 说明附录的集合核对一致。当前没有发现任务重叠，不需要仅为这项遗漏直接重挑候选；仍需按更新后的完整排除来源重算留档，并核对列表与顺序是否保持。候选和首轮子集仍待共同确认，不因交集为0自动成为正式冻结名单。

**仅把文件放进目录或修改README不会让生成器自动排除。** 该远端版本的 `eval/gate_handoff.py` 中，`REGISTERED` 只含原三份清单，`CROSSCHECK` 只含 `cd_memory_p3_dev3_train.txt` 和 `d_pilot1_train.txt`。两份新增 C 清单均不在这两个集合中。

请 E：

1. 将两份新增清单纳入正式排除来源，并补充相应回归，验证并集32局、重复旧回归不多计、新增开发任务不会静默进入候选。
2. 复核60／20名单及预期配对单元，更新 `exclusion_audit.json`、`manifest.json` 和受影响的 SHA256 清单，明确新的源文件散列与排除数量。
3. 保存26局旧版的来源提交／归档；新的排除元数据即使未改变任务列表，也不能继续冒用旧元数据哈希。
4. 按仓库规范同步任务目录说明、E交付说明及根README，并把最终提交及哈希发给 A/C/D/B 核对。

C 本次提供登记资料与复核证据，没有代替 E 修改上述生成器或远端候选产物。

## 四、已有材料按来源性质交付

以下均为 C 本机 WSL 源路径，E 在自己的电脑上不能直接访问。可据此确定需要共享的文件后，通过团队约定的私有位置交付；目前没有发送或上传。批量轨迹、参考 facts、调用账本和缓存不加入团队仓库，README只登记工具、清单和必要说明。

| 材料 | 实际性质与覆盖 | 本机来源 |
|---|---|---|
| 2026-11-30 M5核心验收 | 手写专家20局＋随机20局，同一六类任务集，共2557步；真实环境、公开反馈规则重建、离线回放，无模型决策 | `/home/char/.cache/alfworld-c-mainline-20261130/validation40/run_20261130T004232Z/` |
| 2026-11-27 M4-V开发对照 | 3任务×3版本共9局；放置、清洗、加热；memory-p3/v1、memory-p4/v1、memory-p4/v2，公共p3、k=3、300token、100步；含实际调用与已登记缓存 | `/home/char/alfworld-memory-agent/logs/c_memory_pilot_20261127/` |
| 2026-11-29 M4-V开发对照 | 3任务×p3/p6共6局；两项加热、一项清洗，render-v1、公共p3、k=3、300token、100步；真实模型记录 | `/home/char/alfworld-memory-agent/logs/c_memory_p6_pilot_20261129/` |
| 六局新版评分复算 | 使用上一行已有264动作，排除6个未更新终步后评分258步；0个新模型请求，旧指标六局逐值一致 | `/home/char/.cache/alfworld-c-mainline-20261130/delivery-historical-scores.json`、`delivery-historical-audit.json` |
| 离线接口模拟 | 单元／集成测试中的脚本响应或测试替身，用于异常、缓存、终步、预算和日志衔接 | 参见已有测试、[主线验收](C_mainline_acceptance_20261130.md)；不能当真实模型成绩 |
| 单步记忆探针 | p5/p6/delta开发的固定输入响应，不是完整环境决策局 | 各历史开发报告独立记录，不并入整局任务成功率 |

两个真实 M4-V 批次都有各配置自己的 `run_meta.json`、逐步轨迹及 `reports/manifest.json`、`reports/ledger.jsonl`；源码与配置快照另见各批报告。本说明已确认文件存在；生成时点及是否事后重建仍按文件标记与原批次来源核对，缺证据时保留未知。M4-V包含验证器，但不能代表 M4、M5、M5-V、M4-SC 或 NL 组已经全部实测。上述真实整局覆盖合计只有放置、清洗、加热；照明、冷却、双物体在本次列出的真实模型整局中缺覆盖。M5规则40局虽覆盖六类，也不能补成真实模型M5的覆盖或成功率。

M5规则验收：未识别反馈0/2557；专家18/20获胜，两局双物体到100步仍未完成；随机20局均到上限。旧事实评分无错，完成证据仅2068/2068个可评估项正确，另891项未评估。详细口径见[核心验收](C_core_validation_20261130.md)。这些结果不能替代首轮 M2/M5 宽档各20局的同条件模型数据，尤其不能据此计算 B12 的正式紧档。

### 共享时保留的来源信息

- 每份轨迹保留 `run_key`、`config_id`、`group`、`split`、`task_id`、`repeat_id`、步号、源日志 SHA256、游戏 SHA256；不要只按 task_id 去重。
- 按原批次保留实际配置／启动命令、当场 `run_meta.json`、逐步 `memory_update` 与调用记录、summary及费用未知标记。历史缺失项单列“缺失”；可以另附注明“事后核对”的索引，不能伪装成当场文件。
- 若 C/D已有同批资料，优先共享一个完整版本和来源哈希，不重复打包或再次计分；单步探针与整局轨迹分开。
- 规则验收目录中的 `.memory.jsonl` 是旧验证格式，不具备新运行日志完整的 `memory_update` 失败分母，继续独立使用原验收报告；不要靠补造字段送入新版CLI。
- 原始隐藏 facts／回放结果只用于离线评测，不进入在线Agent、记忆更新器或提示。

本地来源检查点：

| 文件 | SHA256 |
|---|---|
| `logs/c_memory_pilot_20261127/reports/manifest.json` | `a3bc6626a4462ba113adf5bb0b1ca9d6100ad6b929cf2a36ca2944ba98ea247f` |
| `logs/c_memory_p6_pilot_20261129/reports/manifest.json` | `84b017e1e45d600be0c3c1c75fcfd9e1808cc499e6efb411454bdf0c4691cc83` |
| `validation40/run_20261130T004232Z/summary.json`（相对本轮cache根） | `89cf37999319c6ae7ffaf257027114ebadba5672dc2231c26dbb644c2362d9a5` |
| `delivery-historical-scores.json`（相对本轮cache根） | `19f6825da678676813e768a7fde754ff749a267d5e096c1e121d834d13eed0bc` |

本轮cache根为 `/home/char/.cache/alfworld-c-mainline-20261130`；完整工程交付索引为该目录 `delivery-manifest.json`。本次远端候选与32局排除交集复核另见 `/home/char/.cache/alfworld-c-gate-handoff-20261130/remote-candidate-exclusion-check.json`。

## 五、新评分与 E 的对接口径

新增 `analysis/memory_mainline_metrics.py`、`scripts/score_c_mainline.py`；版本 `c-memory-metrics-v2`。说明和具体字段见[C主线评分v2](C_mainline_metrics_20261130.md)。它保留旧 `memory-accuracy-v1`／`memory-semantics-v1` 结果，扩展内容包括：

- 事实精确率，目标类型／实例／约束／必要绑定完整度，含 todo 中已声明的绑定。
- 完成证据与目标绑定独立；错误Mug确实被拿起，不等于Cup目标完成。
- 有限公开句式证据支持的关键召回，及搜索字段／正状态的保持错误；不声称覆盖所有语法、任意子目标进度或扩展字段。
- 更新失败数／应更新次数、非法条目／提出操作数、含非法条目的更新比例，以及每局首次关键错误与受影响步。
- 每项保留分子、可评估分母、未评估数量；零分母或缺操作分母为 null，不记作0%。
- 显式未更新终步排除动作后评分；确实更新的末步保留。位置投影不足、可移动容器关系缺失按限定规则记未评估。
- 汇总按原始计数相加；全输入汇总只作审计盘点，正式比较按配置、版本、任务／重复编号配对。

M5没有模型补丁，非法操作率记不适用，不能与M4的0%混同。E的工程调用／费用审计与C的事实语义评分继续分开；D的必要动作误罚率也不能由C指标代替。希望E确认：报告列名、未评估显示、分母相加方式、跨配置配对键，以及将本工具输出接入正式报表的方式。当前未修改E统计流程或认证任何正式结果。

本地45项评分专项、33项M3人工材料工具测试保持。此前 `73de3cd` 加C实现完整回归1238项及84子测试通过；本次同步 `eabfab0` 后完整回归1244项及84子测试通过，零跳过、85.47秒。增量为上游E的6项测试；这是同步阶段包含C改动的验收记录。C源码纳入本次发布，发布前再次回归结果见[本次C工程发布](C_main_release_20261130.md)；不能将旧运行事后改写为新提交当场运行。评分源码 SHA256 为：

~~~text
c27f8a24029a403ae1095776598ee6f88d6e92b5d564fe38f94d9a938fec49b9
~~~

M3工具 `scripts/prepare_c_m3_review.py` 已能固定抽取30个“局、步”、分离人工表与参考、对齐评分时点并汇总人工标签；目前没有正式M3日志或C本人填写结果，准确率不可代填。方法／格式稿、给B的历史调参及负结果记录已分别见[方法稿](C_mainline_methods_20261130.md)与[开发记录](C_prompt_development_record_20261130.md)。

## 六、首轮边界与后续顺序

1. C按当前方案确认 M5使用 `memory-render-v1`，提示不适用。A/C/D需以最终提交与源码核对已验收修复是否真正进入运行环境，再记录元数据。
2. M2/M5首轮同20任务、宽档 `budget_tokens: null`；100步、thought口径、最终配置、预算硬上限和并发档位仍由全组／A/B按职责确认。C个人开发选用100步不自动形成全组冻结；A草案30元不由C批准。
3. B12需要首轮真实日志的 `part3_tokens`、`context_truncated`，尤其M5第10步及以后宽档数据；由A运行和统一留档，B计算档位，E交叉核对配对与覆盖。历史300token开发轨迹或M5规则轨迹不能冒充宽档闸门数据。
4. 本轮停止继续优化M4，不启动付费补跑。原方案子目标消融仍待定义作用范围及后续实现；当前首轮M2/M5宽档不包含该消融，不以此阻塞首轮准备。
5. 当前没有同条件的Cup加热任务真实模型M5对照，不能把M4的100步失败推广为“M4/M5都失败”。不同任务和策略的结果按各自来源报告。
6. 冒烟与正式冻结的顺序依v7第5.7节：各配置先跑5局训练冒烟；闸门后改过的配置在打tag前各补跑5局。正式冻结后的数据用于正式评分和研究，不把“尚未打tag”误作不能准备闸门的前提。本说明不授权任何新调用。
7. 本文与相关清单／代码纳入本次发布，并在同次提交同步README。原始大批日志、密钥、缓存和本地个人学习指南均不入库；本轮没有生成学习指南。

请E优先反馈排除登记与生成器变更的接续方式、实际私有资料共享位置，以及新版记忆指标的接入口径；正式名单与运行条件仍按全组冻结流程确认。
