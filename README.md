# alfworld-memory-agent

### E 更新（2026-12-05，正式4,360局独立验收与统计）

- Release 两个数据包及核心文件指纹一致；按冻结 `9302dd0` 的完整清单核验4,360局/132,344步，无缺失、重复或排除；274个游戏哈希匹配。逐步账本与摘要一致，256步精确token抽核、15局/269步独立环境回放通过。本轮0模型请求。
- SR@30主终点、r0、274对、六项Holm：M4-V−M4 **+10.95pp**（p=8.30e-6），M4-V−M4-SC **+7.66pp**（p=.00301）；宽档M4−M2 **−10.95pp**（p=.00113），中档M4−M3 **−8.76pp**（p=.01675）。P1b/P2未支持优势，不宣称等效或非劣效。SR@100/SR@20另列次要分析。
- 实付157.8496112元（must127.2007426、should30.6488686），名义usage费用186.5131518元；67条暂停历史保留。28,651步上下文截断由原始轨迹复算，与73步最终格式错误、1,424步摘要失败分开统计。
- 三次unseen复跑完整：M2/M4/M4-V的pass^3分别112/134、107/134、118/134；三对平均翻转率7.96%/5.97%/3.48%，描述性报告，不混入r0主检验。
- 新增独立分阶段复跑审计适配及正式统计/制表模块，冻结的51个既有源码、YAML、profile和tag未改；3个重复config_id仅在其余条件完全相同且repeat不重叠时兼容。相关回归94 passed。
- B随后确认百炼正式账单与日志一致：总157.85元、must127.20元、should30.65元，按分与E原始金额一致，低于对应阈值；账单对接关闭。该账单核对由B完成，E记录其组内确认；方法间名义usage成本与原统计保持不变，见[账单闭环回执](reports/e_formal_20261205/B_billing_closure.json)。
- 合并期间收到D的PR#23正式审计：E另核对1090份源哈希、30316步计数、9份三终点配对表、117条R2修正和53条前缀；两条R4反证独立回放。8968次SC投票及21345个评分步可见性投影一致，D的21项测试通过。该批已接收；必要动作误罚率仍null、R3无暴露等限制保留，不要求补跑。见[接收回执](reports/e_formal_20261205/D_acceptance_receipt.json)。
- [正式聚合表与图](reports/e_formal_20261205/README.md)；[离线复现方法](docs/E13_正式统计复现.md)。A在`c8a0ff4`新增的反事实结果保留；后续接入C正式语义评分、A图文及B/D的RQ文字；B账单和D正式审计接收均已关闭。原始日志和私下协调说明单独归档。

### E 更新（2026-12-03，verifier v3-r2 正式矩阵签核）

- E 已在 Ubuntu 用 main `caadf26` 的精确快照完成零模型请求预检：正式矩阵 4,360 个唯一单元（must 3,556、should 804），8 workers、阈值 220/40/260 元、无 NL 两组；中档 1700、紧档 376、100 步、thought=true，与已确认范围一致。
- 正式使用 `configs/formal_4360_s100_20261202.yaml`，必须显式加 `--verifier-profile configs/verifier_final_v3_r2.json`。YAML SHA256 为 `70019037eb2683c0544e9213afe6fb0ab5fabcb116e11e27c48ec4661b717ffa`；profile SHA256 为 `59c0ef6cd9f447517fdc49356367b8711eeb321d5bf60eaa4970f5a2dd223ab8`，51 个冻结源码散列匹配。M4-V/M5-V 使用 verifier-v3 的 R1–R5；旧 necessity-v2 标注对 verifier-v1 的仅 R1/R2 建议不作为这次新版本配置。
- 相关回归 139 passed、63 subtests passed。D 的四份 in_view JSON 独立复算后逐字节一致；40 局旧候选池上的 v3 对照复现 551 条中保留 328、移除 223，保留事件中原辅助 true/unknown 均为 0。它们是开发集诊断，不是新 v3 实跑成功率或泛化保证；R3 无实际暴露的限制仍保留。
- E 对上述确切范围和版本无异议，口径、标注交付、规则清单及 E 预检待办关闭；不再要求重复确认。A 按既定流程记录冻结版本/tag并执行，保留护栏，暂停后人工确认再续跑。E 未启动付费实验；详细回执与原始数据单独归档。若执行文件发生实质变化，应按新文件重新核对。

### E 更新（2026-12-02，B13 日志与固定中档复跑核验）

- 主矩阵 260 局及固定中档新增 80 局的配对、原生版本、逐步账本、费用及上下文 token 核对通过；结合此前已验收首轮 40 局，两段闸门共 380 局。主矩阵费用 9.4087822 元，新增 80 局费用 3.0811586 元；没有将交付包重复附带的主矩阵记录再次计费。
- 固定中档 M2、M4 均齐 30 对：M2 翻转 3/30（败→胜 2、胜→败 1）；M4 翻转 4/30（各 2）。M2 不满足“30 对零翻转”的正式重复运行省略条件。
- 按同一步三个规范化采样重建 M4-SC 投票，相对第 1 个样本改判 66/576（11.46%，覆盖完整），未触发低于 3% 时的 P5 降级。按现有日志，P5 仍为主要比较候选；最终实验范围和主要终点由全组冻结。
- M2 宽档＋中档 34/40 已触发天花板预案。M3 紧档摘要失败 146/653；中档 61/629；宽档 3/559，与最终动作格式错误分开报告。调用级暂停事件保留，不改写历史。
- 本轮为离线核验，真实模型请求 0。原始运行包、逐局结果、私下协调说明均单独归档；日志核对不替代 C 的语义评分、D 的必要动作误罚审计或正式运行授权。

### B13 第二阶段配置归档（2026-12-02）

- `configs/gate_phase2_core_review.yaml`：B 交付的 13 配置、260 局主矩阵。中档 1700 token、紧档 376 token，总费用及 must 阶段停发阈值均为 20 元。
- `configs/gate_flip_mid_30pairs_s100.yaml`：B 交付的 M2/M4 固定中档配置。两组各补 10 局初跑，再各复跑 30 局，共新增 80 局，停发阈值 7 元。
- `configs/tasks/gate_flip_mid_extra10_20261201.jsonl` 和 `configs/tasks/gate_flip_mid_pairs30_20261201.jsonl` 分别用于新增初跑和配对复跑。补选仅使用 32 局排除版候选清单原顺序，把首轮 20 局补至六类各 5 局。
- 归档保存 B 的交付配置。实跑含后续续跑，以原始 `run_meta.json`、实际启动命令和日志追溯。可通过统一入口的 `--check` 离线预检。以上均为训练集闸门配置。

### E 更新（2026-11-30，HTTP 429 对接）

- 离线评测、记忆审计接入 HTTP 429 次数、传输尝试分母和未知覆盖标记；摘要按所有已落盘尝试累计，失败后补跑不丢计数，历史缺字段和零分母不填零比例。
- 使用与字段口径见 [E12_HTTP429统计与续跑口径](docs/E12_HTTP429统计与续跑口径.md)。

### A 更新（2026-11-30）

- 基于 `main @ 5ffdcab`（PR #17 `http_429_count`）接入压测 429 汇总、续跑累加与全局停止规则：
  - `agent/loop.py`（`summarize_call_logs()` 与 `run_episode()`）：M1–M5 统一按顶层调用统计 `http_429_count`、`http_429_unknown`、`http_429_unknown_calls`、`http_429_rate`；缓存命中贡献 `0`，非缓存调用缺 `http_429_count` 或 `attempts` 时判未知、不补零，分母为 `0` 或存在未知时 `http_429_rate` 记 `None`。
  - `runner/run.py`：成功与失败记录均写 `http_429_*` 到 `summary.jsonl`；`prepare_resume_state()` 续跑时累计各次实际尝试的 `request_attempts`、`http_429_count` 与未知标记；`GuardrailsConfig` / `GuardrailMonitor` 新增 `http_429_rate_limit` 与 `http_429_min_attempts`（默认 `50`），在单档累计窗口内于每局落盘后检查，达到阈值即触发全局停止派发新局、等待在途收尾并在 `pause_events.jsonl` 与 `RunnerReport` 记录原因及已落盘实际费用。
- `tests/test_loop.py` 与 `tests/test_runner.py` 新增 5 项离线模拟用例（覆盖 429 后成功、429 后失败、缓存命中、缺字段未知、续跑累计及触发停发+落盘），同步更新 [`RUNBOOK.md`](RUNBOOK.md)（429 停止规则及 B 实查 `60 次 / 6 秒`、`1,000,000 TPM` 对照客户端 `8 RPS / 14,000 TPS` 限速说明）。
- Ubuntu / Python 3.11.18 离线全仓库回归：**1256 passed, 84 subtests passed**（零跳过，耗时 90.05 秒，0 次真实 API 请求）。
- 新增正式实验配置：`configs/loadtest_m2_tuning20_s100.yaml`（三档并发压测）与 `configs/gate_phase1_20pairs_s100.yaml`（闸门首轮 M2/M5 20 对宽档）。

### E 与 C 主线集成更新（2026-11-30）

- 已同步 C 的 `cf3a138`，保留 C 的记忆修复、评分工具和登记说明；PR #16 的任务目录 README 重叠已解决，E 的 32 局生成器与新版审计保留。
- 新增 `configs/gate_phase1_registration_candidate_20261130.json`，登记首轮任务/总候选/排除审计及其哈希、来源提交和拟用条件；预算、真实权限、并发与实际 YAML 均未批准，不可作为运行配置或开跑授权。
- C 的规则、渲染和两份 v2 评分源码均与其发布散列匹配。具体接入及首轮登记见 [E11](docs/E11_首轮登记与C主线接入.md)。协调回复与模拟样例仍单独交付。
- E 独立集成验收：Ubuntu / Python 3.11.18，1248 passed、84 subtests passed、零跳过，254.57 秒；已登记任务上的 M2/M4/M5 脚本响应接口样例通过，C v2 回放评分两份记忆轨迹、E 版本/调用审计一致，模型请求为 0。该样例不计入真实模型冒烟或闸门成绩。

### E 补充更新（2026-11-30，32 局排除）

- 根据 C 新交接原文添加两份开发清单并核对来源 SHA256；`eval/gate_handoff.py` 以五份正式来源登记 32 个唯一开发任务，补回归并保留旧 26 局版本。
- 新产物位于 `configs/tasks/e_gate_candidates_20261130_exclude32/`；60／20 候选及配对数据文件保持不变，排除审计、manifest 和校验清单重新生成，记录原提交／散列和六局新增来源。两份清单放入目录本身不会自动登记，现已加入生成器。
- `.gitattributes` 增加新产物目录和两份源清单的 LF 约束。复现和 C 新指标建议接入口径见 [E10](docs/E10_32局排除与C指标接入口径.md)。
- 上一轮以 `eabfab0` 为基点时 C 源码未提交；后续 `cf3a138` 已交付，当前状态见上方集成记录。本次排除登记与 C 语义评分的证据分别保留。
- E 独立验收：Ubuntu / Python 3.11.18，778 passed、84 subtests passed、零跳过，254.97 秒（本轮新增 4 项）；60 个候选＋32 个排除游戏共 92 份实际文件哈希全部匹配，新首轮路径离线预检 ready、API 请求为 0。

### E 更新（2026-11-30，26 局版本历史记录）

- 新增 `eval/gate_handoff.py`、`tests/test_e_gate_handoff.py` 和 `configs/tasks/e_gate_candidates_20261130/`：共享六十局候选、首轮二十局 M2/M5 配对子集、任务类型/游戏哈希/种子/排除复核与文件 SHA256。
- 六十局保持此前候选不变；二十局从中按固定种子分层选取。这里的额外两份清单指`cd_memory_p3_dev3_train.txt`与`d_pilot1_train.txt`，均包含在原二十六局中；C后来补充的p6／能力集清单使当前开发登记增至32局，当前生成器与审计以新32局目录为准。状态仍为待团队确认，不代表正式开跑条件已冻结。
- `eval/run_audit.py` 补读 A 的 `group_memory_versions[config_id]` 并核对逐步版本冲突。`.gitattributes` 仅固定本批候选目录的 LF 换行，稳定交付文件字节哈希。
- 复现方式与范围见 [E09](docs/E09_闸门候选与首轮20局.md)。微信群协调说明与给 B/D 的回复单独交付，不放入仓库。
- 本轮 E 实测：Ubuntu / Python 3.11.18，全仓库 774 passed、84 subtests passed、零跳过，225.96 秒（新增 6 项）；B08/统一入口针对性 6 passed。真实数据集 60 个游戏哈希全部匹配，首轮 TXT/JSONL 运行器读取一致，实际首轮路径离线预检 ready、API 请求为 0。此前 Windows 的 E 回归 72 passed 保留为辅助记录；正式任务/费用/配置仍待确认。

### A 更新（2026-11-29）

- 正式实验与闸门统一入口收口至 `scripts/run_cd_experiment.py`（`runner/run.py` 保留作底层调度引擎与 M1–M3 轻量调试入口）。
- `scripts/run_cd_experiment.py` 新增 `--output-dir`、`--workers`、`--batch-size`、`--no-retry-infra` 透传覆盖参数，并将 `entrypoint`、`prompt_version`、`variant`、`cli_options` 与按 `config_id` 分组的 `group_memory_versions` 通过 `extra_metadata` 写入 `run_meta.json`（兼容 `eval/run_audit.py --strict` 对 M2/M4/M5 混合运行的安全审计）。
- `runner/run.py` CLI 补写 `extra_metadata`（`entrypoint="runner.run"`、`prompt_version`）并更新帮助说明；同步更新 [`RUNBOOK.md`](RUNBOOK.md)。
- `tests/test_cd_integration.py` 新增 2 项离线测试（CLI 覆盖透传 `--check` 校验、M2/M4/M5 混合跑写入 `run_meta.json` 并通过 `eval.run_audit.audit`）。
- Ubuntu / Python 3.11.18 离线全仓库回归：**768 passed, 84 subtests passed**（零跳过，耗时 127.09 秒，0 次真实 API 请求）。

### E 更新（2026-11-29）

- 新增 `eval/accounting.py`，并更新 `eval/cli.py`、`eval/memory_audit.py`：读取 B08 的未知费用和失败调用标记，区分完整费用与已知下界、完成调用与失败记录、逻辑调用与请求尝试。
- `eval/run_audit.py` 支持 C/D 已记录的渲染版本别名和嵌套记忆版本，保留事后重建元数据的来源提示；M5 显式不适用与字段缺失继续分开。
- 新增 `tests/test_e_accounting.py`，同步 `tests/test_loop.py` 的完成调用计数断言和 `tests/test_runner.py` 的费用下界断言。技术用法见 [E08](docs/E08_异常费用与版本兼容.md)。
- B 的 40 局历史 p3 / 50 步训练日志已在本地复核，批量轨迹及协调说明不入库；闸门候选仍待全组确认，正式必要动作误罚率仍未评估。
- Ubuntu / Python 3.11.18 离线全仓库回归：765 passed、84 subtests passed、零跳过，耗时 164.63 秒；本轮新增 16 项用例，无真实模型请求。

### A 更新（2026-11-28）

- `agent/loop.py`：`load_task_list()` 新增支持 `.jsonl` 官方任务清单（含 `split` 与 `task_id` 校验）；新增 `summarize_call_logs()` 修复 B08 异常调用计数与 `cost_unknown` / `unknown_cost_calls` 下界标记。
- `runner/run.py`：`write_run_metadata()` 与 `run_experiment()` 新增可选 `extra_metadata` 参数（不覆盖核心溯源字段）；新增每局独立调用账本 `_EpisodeCallLedgerClient`，保留单局中途失败/暂停前已发生的费用并计入预算与断点续跑。
- 新增 [`RUNBOOK.md`](RUNBOOK.md)（防休眠、离线预检、`tmux` 启停、断点续跑、熔断恢复、每小时 `rsync` 备份与 B 替班演练）与 [`CHANGELOG.md`](CHANGELOG.md)。

### E 更新（2026-11-28）

新增 `eval/run_audit.py`、`eval/memory_audit.py` 与 `tests/test_e_handoff_audit.py`（17 项离线用例）：
运行版本/元数据一致性预检，以及 `loop-memory-v1` 的更新、非法操作、终步跳过、调用和费用审计。
只统计可见记录，不修改 C/D 合同或在线逻辑，不推断记忆语义正确率和验证器误罚率。
用法见 `docs/E06_版本与记忆日志审计.md`。旧 E01–E05 的测试数量和交付状态保留为历史记录。
正式汇总前先运行严格版本预检；此预检不自动改变原汇总器的分组逻辑。

### B08 异常调用对账

M1–M5 共用运行侧的调用计数和费用口径。正常逻辑调用分为非缓存 API 与缓存命中，失败调用及底层请求尝试另计。数值费用保留已知下界，`cost_unknown` 和 `unknown_cost_calls` 标记缺失费用，续跑继承已记录的未知调用数。E 的记忆审计同时保留已知下界和可能为未知的总额。

DASE7506 Advanced Machine Learning Methods 期末项目代码仓库：**结构化记忆何时有用？家庭任务 Agent 的记忆与验证器引导规划**。

> [!IMPORTANT]
> **全组协作硬性规定：每次提交必须同步更新本 `README.md`！**
>
> 1. 任何成员向仓库**新增、删除、重命名或调整**文件/文件夹时，必须在**同一次 commit** 中更新下方对应的目录结构、文件说明和模块状态。
> 2. 严禁将真实 API Key、`.env`、大体积实验日志（`logs/` 除少量接口样例外）、`cache/`、`.venv/` 或 `alfworld_data/` 数据集提交到仓库。
> 3. 涉及修改现有公共接口（如 `agent/env.py`、记忆 Schema、JSONL 日志字段）时，请在 commit message 中注明并务必在组群同步。

---

## 一、团队分工

| 编号  | 成员   | 负责方向         | 核心目录 / 文件                                                                          |
|:----- |:------ |:---------------- |:---------------------------------------------------------------------------------------- |
| **A** | 赵景春 | 环境与实验运行   | `agent/env.py`、`agent/loop.py`、`runner/run.py`、`scripts/smoke_env.py`、`scripts/mem_test_300.py`、`CHANGELOG.md` |
| **B** | 孟伟韬 | API 接口与提示词 | `agent/llm_client.py`、`agent/context.py`、`agent/generator.py`、`.env.example`          |
| **C** | 何家绍 | 记忆管理         | `agent/plan.py`、`agent/memory.py`、记忆准确率分析脚本                                   |
| **D** | 吴浩楠 | 验证器与推理扩展 | `agent/verifier.py`、`agent/replay.py`、`configs/tasks/` 任务清单                        |
| **E** | 张中天 | 评测、统计与统稿 | `eval/`、`analysis/`、`report/`                                                          |

---

## 二、仓库目录与文件说明

### 2.1 当前已入库文件与文件夹

```text
alfworld-memory-agent/
├── README.md                                  # 项目说明、目录索引与组员提交规范（每次变更须同步更新）
├── RUNBOOK.md                                 # [A] 实验运维与应急手册（防休眠、离线预检、tmux、续跑、熔断恢复、备份与 B 替班演练）
├── CHANGELOG.md                               # [A] 冻结前关键演进与实验冻结后 5.7(a)/(b) 变更记录
├── .gitignore                                 # Git 忽略规则（屏蔽 .env、.venv、logs/、cache/、alfworld_data/ 等）
├── .env.example                               # [B] 环境变量模板（DASHSCOPE_API_KEY、LLM_KEY_ALIAS 等，不含真实密钥；复制为 .env 后填写）
├── requirements.lock                          # 全组统一的 Python 3.11 + ALFWorld 0.4.2 依赖锁文件
├── agent/                                     # Agent 核心模块
│   ├── __init__.py                            # 导出环境接口公共符号
│   ├── env.py                                 # [A] 单槽位复用环境接口（textworld.start + load/reset、命令规范化、屏蔽 help）
│   ├── loop.py                                # [A] 单局 Agent 运行循环与 M1/M2/M3 批量试跑 CLI（接入 ContextBuilder 与摘要循环、.txt/.jsonl 清单加载、格式修复兜底、原子 JSONL 落盘与费用/token 汇总）
│   ├── llm_client.py                          # [B] 百炼 API 客户端（快照锁定、关闭思考、确定性 seed、磁盘缓存、令牌桶限速、错误分类、显式失败日志和 HTTP 429 尝试计数）
│   ├── prompts.py                             # [B] 系统提示文本（版本 p3）与 M1/M2 提示词拼接；assemble_user_message 供 context.py 复用
│   ├── context.py                             # [B] 上下文构造器：各组第③部分、锁定的 Qwen3.5 分词器、预算截断及闸门档位计算；记忆组接入 C 的 JSON/NL 渲染器
│   └── generator.py                           # [B] 候选生成、格式修复重试、重新生成、M4-SC 采样、M3 摘要器
├── configs/                                   # 实验配置与任务校验清单
│   ├── runner_smoke_m1m2.yaml                 # [A] runner/run.py 冒烟配置（M1、M2 统一 thought=true，各跑 trial5_train 5 局，每局最多 100 步，2 并发、batch_size=2）
│   ├── loadtest_m2_tuning20_s100.yaml         # [A] 三档并发压测正式配置（M2 宽档 tuning20_train，100 步，单档硬上限 2.5 元，含 429 >= 1% 停发）
│   ├── gate_phase1_20pairs_s100.yaml          # [A] 闸门第一阶段正式配置（M2 + M5 宽档各 20 局，32 局排除版清单，100 步，硬上限 5.0 元）
│   └── tasks/
│       ├── README.md                          # [B] 本目录各局列表的来源、用途、复现方法与闸门子集排除说明
│       ├── data_sha256.txt                    # [A] ALFWorld json_2.1.1 逐文件 sha256 校验清单（确保全组数据一致）
│       ├── trial5_train.txt                   # [B] B07 端到端试跑用过的 5 局（训练集）
│       └── tuning20_train.txt                 # [B] B09 验收用过的 20 局（训练集），建议作调参固定评估集；闸门子集须排除
├── docs/                                      # 使用说明
│   ├── API_Key测试说明.md                     # [B] 组员测试个人 API Key 是否可用的步骤
│   ├── B04_提示词使用说明.md                  # [B] prompts.py 用法与单局循环示例
│   ├── B05_上下文构造器使用说明.md            # [B] context.py 用法、分词器下载与校验、C 的 render_memory 接入和验收
│   ├── B09_生成器使用说明.md                  # [B] generator.py 用法，以及 A/C/D/E 各自需要做的事
│   └── B11_调参记录.md                        # [B] 共用提示 p1→p3 的改动原文、20 局调参集结果与失败分析（附录 D 草稿）
├── logs/                                      # 实验日志目录（默认被 .gitignore 忽略，仅以下少量接口样例强制入库）
│   └── samples/
│       ├── real_obs_sample.json               # [A] 真实环境初始观测与前几步交互样例（供接口对齐）
│       ├── sample_trajectory.jsonl            # [A/E] 接口对齐用 JSONL 日志样例（schema: ae-sample-v2-draft）
│       ├── handcoded_sample.jsonl             # [A] 手写专家策略跑通 1 局的完整 JSONL 样例（11 步通关）
│       └── random_sample.jsonl                # [A] 随机策略（seed=42）跑通 1 局的完整 JSONL 样例（50 步）
├── runner/                                    # [A] 实验批调度与运行器
│   ├── __init__.py                            # 延迟导出 runner 公共接口（避免 python -m runner.run 触发模块预加载警告）
│   └── run.py                                 # [A] 多槽位并发运行器（must/should 每批 20 局交错调度、summary.jsonl 断点续跑、run_meta extra_metadata、四类 API 错误与请求前后四条熔断规则）
├── scripts/                                   # 工具与冒烟测试脚本
│   ├── mem_test_300.py                        # [A] 单进程复用 1 个 AlfworldSlotEnv 连续跑 300 局随机策略，验证 RSS 增长 ≤ 200 MB（0 API 费用）
│   ├── smoke_env.py                           # [A] 单槽位运行 handcoded / random 策略并原子写出 JSONL 的脚本（可供 C 批量导出 20 局轨迹）
│   └── trial_m1m2.py                          # [B] M1/M2 端到端试跑脚本（B07、B09 用；真实调用 API，不进入实验结果）
└── tests/                                     # 单元测试与集成测试
    ├── test_env.py                            # [A] agent/env.py 单元测试与 ALFWorld 实机集成测试（7 项，unittest）
    ├── test_loop.py                           # [A] agent/loop.py 离线单测（含 M3 摘要、预算截断）与 ALFWorld 假 LLM 集成测试（12 项，pytest，不联网不花钱）
    ├── test_runner.py                         # [A] runner/run.py 并发、断点续跑、四类错误/前后端熔断、YAML 预算透传与双槽实机测试（17 项，pytest，不联网不花钱）
    ├── test_llm_client.py                     # [B] llm_client 离线测试（37 项，pytest，假 API 不联网）
    ├── test_prompts.py                        # [B] prompts 离线测试（35 项，pytest）
    ├── test_context.py                        # [B] context 离线测试（98 项，pytest；其中 4 项用真实分词器，本机未缓存时跳过）
    ├── test_context_memory_integration.py      # [B] 真实 JSON/NL 渲染器、预算、版本及可见路径接入验收
    └── test_generator.py                      # [B] generator 离线测试（29 项，pytest，假 API 不联网）
```

### 2.2 其他模块与实验冻结状态

| 路径                          | 负责人    | 说明                                                               | 状态   |
|:----------------------------- |:--------- |:------------------------------------------------------------------ |:------ |
| `RUNBOOK.md`                  | A         | 实验运维、断点续跑、熔断恢复、备份与 B 替班演练手册                | 已提交 |
| `CHANGELOG.md`                | A         | 冻结前关键演进与实验冻结后变更记录                                 | 已提交 |
| `agent/plan.py`               | C         | 六类任务识别与 Plan 模板生成                                       | 已入库，当前工程发布见 2.22 |
| `agent/memory.py`             | C         | 结构化记忆维护（规则更新 M5 / LLM 更新 M4 / NL 渲染）              | 已入库，当前工程发布见 2.22 |
| `agent/verifier.py`           | D         | 可执行过滤、R1–R5 软约束打分、兜底规则、M4-SC 与 SC+V              | 已实现，见2.3 |
| `agent/replay.py`             | D         | 基于日志命令序列离线重放并提取 TextWorld `facts`                   | 已实现，见2.3 |
| `configs/`（YAML 与任务清单） | D / B / E | 实验组配置、预算档位、3,553 / 140 / 134 局任务清单与 60 局闸门子集 | 待提交（`configs/` 已有冒烟 YAML，`tasks/` 下已有校验清单和 B 的局列表，见 2.1） |
| `report/`                     | E         | 课程论文源文件与 `figs/`                                           | 待提交 |

---

### 2.3 D 模块交付（2026-11-24实现记录）

在 A/B 最新代码上增加下列文件；目前已合并 `(2).zip`，A/B 的 agent 和 runner 源码保持其最新版。C 模块的后续实现见 2.4，接口测试不能当成正式实验。

| 文件 / 目录 | 作用与状态 |
|---|---|
| `agent/memory_contract.py` | memory-v1 字段校验、TaskSpec、空记忆工厂 |
| `agent/verifier.py` | 可执行过滤、R1–R5、F0–F5、证据可见性与不一致诊断 |
| `agent/decision.py` | 对接 B Generator，SC / SC+V、修复与重生成互斥、调用审计 |
| `agent/memory_ports.py` | C/D 的 PlanResult、MemoryUpdate、MemoryBackend 协议与边界检查 |
| `agent/memory_loop.py` | 接入 A runner 的记忆组循环，C 每个环境动作后更新一次 |
| `agent/replay.py` | A 轨迹离线重放、逐步精确比对、正事实导出；不在在线 agent 中读取真值 |
| `analysis/decision_metrics.py` | D 决策指标汇总，明确分母与调用去重；误扣分率需另行标注 |
| `scripts/build_task_manifests.py` | 生成并校验 train / valid_seen / valid_unseen JSONL 清单 |
| `configs/tasks/{train,valid_seen,valid_unseen}.jsonl`、`manifest_summary.json` | 3553 / 140 / 134 局及校验汇总 |
| `scripts/demo_verifier_filter.py`、`scripts/demo_memory_rules.py` | 无 API 的过滤和规则演示 |
| `scripts/replay_logs.py` | 离线重放 CLI |
| `scripts/run_d_memory.py`、`configs/d_memory_pilot.yaml` | C 实现到位后接入真实 API 的小规模联调入口；--check 不调用 API |
| `configs/tasks/d_pilot1_train.txt` | B trial5 第一局的子集，联调用，不增加闸门排除集合 |
| `scripts/configure_group_api.py` | 本机隐藏输入组 Key，不调用 API、不覆盖既有 .env |
| `scripts/summarize_d_decisions.py` | 从明确指定的记忆组局日志生成 JSON 汇总 |
| `docs/memory_contract_v1.md`、`verifier_rules_v1.md`、`replay_v1.md` | 字段、规则、重放说明 |
| `docs/CD_integration_v1.md` | 给 C / A / B / E 的函数、日志、可见性及验收约定 |
| `examples/memory/*.json` | 三个合成记忆样例，用于字段和规则测试 |
| `tests/test_task_manifests.py`、`test_verifier.py`、`test_memory_rules.py`、`test_public_rule_regressions.py`、`test_replay.py` | 任务、规则、公开轨迹回归、真实环境重放测试 |
| `tests/test_decision.py`、`test_memory_loop.py`、`test_decision_metrics.py` | B 生成器对接、六种组循环、A runner 接入、汇总去重测试 |

运行 `ALFWORLD_DATA=/path/to/alfworld python -m pytest tests -q` 检查全部测试。未缓存 B 指定的 Qwen 分词器时，真实分词器测试跳过。ALFWorld 接入测试使用预设模型回复与测试记忆，网络 API 调用为零，不能作为 M4/M5 的效果结果。

后续状态见 2.4；正式任务/预算由组内统一冻结，误扣分率与反事实分析需真实记忆日志及离线标注。

### 2.4 C＋D 本地交付（基于最新版 `(2).zip`，2026-11-24）

用户接手 C 后已补齐以下实现。详细语义、指标分母、运行方式和剩余工作见 `docs/C_memory_implementation_v1.md`。

历史复现（2026-11-24）：本节两份配置保留每局75步及独立的-s75输出目录。当前开发联调按用户决定使用100步，入口为 `configs/cd_memory_dev3_s100.yaml` 或 `configs/cd_main8_pilot_s100.yaml`，详见2.5；正式实验矩阵尚待全组冻结。旧配置和历史结果保持原样。

| 新增 / 更新文件 | 内容 |
|---|---|
| `agent/plan.py` | 六类 Plan + 稳定子目标，全训练集任务句识别校验 |
| `agent/memory.py`、`memory_rules.py`、`memory_patch.py` | M5 可见反馈规则、M4 增量操作及错误处理 |
| `agent/memory_render.py` | JSON / NL、预算截断、可见性、搜索与失败视图消融 |
| `agent/memory_ports.py`、`memory_loop.py` | 更新诊断字段，适配 A 新 budget_tokens；M4 终步跳过付费更新 |
| `agent/decision.py` | 补充 M4-NL / M5-NL / M4-K3 选择入口 |
| `agent/experiment.py` | A 原 M1–M3 与 C/D 记忆组统一分发；M3 摘要日志供人工抽查 |
| `analysis/memory_accuracy.py`、`scripts/score_memory_logs.py` | 离线记忆准确率、已观察关键召回、关键错误与逐步差异 |
| `scripts/validate_plan_types.py`、`validate_c_memory.py`、`recheck_c_validation.py` | 训练集识别、20+20局真实环境轨迹验证、覆盖率和渲染复核 |
| `scripts/run_cd_experiment.py`、`configs/cd_main8_pilot.yaml` | 八组主实验统一入口及小规模训练联调配置 |
| `scripts/smoke_group_api_once.py` | 一次逻辑模型调用的 Key/模型冒烟，沿用 B 传输重试 |
| `tests/test_memory_impl.py`、`test_memory_accuracy.py`、`test_cd_integration.py` | 记忆行为、指标和全部组循环的离线测试 |
| `docs/C_memory_implementation_v1.md` | C＋D 实现说明与验收界限 |
| `configs/cd_integration4_s75.yaml`、`configs/cd_spoon4_s75.yaml`、`configs/cd_spoon_m4_p2_s75.yaml` | 历史75步联调/复现配置；当前开发使用2.5的100步入口 |
| `configs/tasks/cd_memory_p3_dev3_train.txt`、`configs/tasks/cd_spoon1_train.txt` | 原trial5子集与额外勺子开发局；训练闸门排除范围见任务目录README |

已验证：3,553 个训练任务句类型识别全部匹配；20 局专家＋20 局随机共 1,397 步，已写明对象位置/状态及手持信息与离线真值一致；帮助文本处理复核后未覆盖反馈为 0。JSON/NL 渲染使用 B 锁定分词器。详细计数和 token 比见导出的 verification 与 validation 报告。

上述专家/随机开发验证不调用网络模型 API，其结果不代表 M4/M5 模型表现。2026-11-24 又完成了真实百炼开发联调，最新三类型训练任务 × M4-V/M4-SC 共六局：放置与清洗均成功，加热均在 75 步失败；174 步通过离线重放，费用估算 0.3087482 元。详见 [C/D 交接](docs/HANDOFF_CD_20261124.md) 与 [开发报告](reports/development/20261124/REPORT.txt)。这些少量训练局不是正式评测成功率。

当前接口为 `memory-v1`，模型记忆提示为 `memory-p3`。公共动作提示现已同步 B 的 PR #5，使用 `p3`；C/D 早先的 `p1-limit` 已被取代。这六局的公共提示实际仍是 `p1`，不能混写版本。新增 `tests/test_memory_prompt.py` 验证提示示例与边界；`docs/memory_operations_p2.md` / `memory_operations_p3.md` 记录演进；`configs/cd_memory_p3_dev3_s75.yaml` 固定三类型训练验收；`reports/development/20261124/` 保存精简报告和动作记录。原始调用日志、缓存和密钥不提交。

C 后续优先检查 cup/mug 子目标绑定、拿取后的 found 残留及加工元数据；D 的 R1–R5 仍为软打分。正式矩阵、剩余类型验收和误扣分分析尚待完成。
### 2.5 C 后续优化（2026-11-27，cd-handoff-20261124）

初次优化沿用 memory-v1 / memory-p3；公共动作提示现已通过上游同步统一为 p3。修复 M5 在观察其他同类型物体时重绑已拿取目标，以及换拿目标后沿用旧物体加工完成状态的问题；修正裁剪后的完整集合与 NL 扩展字段的可见路径记录。未用规则替 M4 补写事实，也未改变模型提示文本。

| 新增 / 更新文件 | 内容 |
|---|---|
| `agent/memory_rules.py` | 当前阶段目标绑定稳定；换目标时重置其加工子目标，保留物体真实已知状态 |
| `agent/memory_render.py` | 按实际呈现内容登记完整集合及字段可见性，保留原始索引 |
| `tests/test_memory_target_binding.py`、`tests/test_memory_visibility.py` | 目标切换、加工进度、双物体阶段与 R2 可见性的回归测试 |
| `configs/cd_memory_dev3_s100.yaml` | 同三类训练任务 × M4-V/M5-V/M4-SC，每局最多 100 步，workers=3、batch_size=3 |
| `configs/cd_main8_pilot_s100.yaml` | 八组单任务集成检查，每局最多 100 步；不作并发吞吐基准 |
| `docs/CD_followup_20261127.md` | 变更、无付费验证、并发调度限制及 2,192 局工期估算口径 |

原 75 步配置与结果保留，新配置使用独立 config_id 和输出目录。大任务集提速须同时提高 workers 与 batch_size；每组单任务不能通过增加 workers 提速。真实 API 吞吐及模型成功率仍需单独实测。

### 2.6 C 第二轮结构化记忆优化（2026-11-27）

公共动作提示沿用 B 的 p3；memory-v1 核心字段不变。默认保留 memory-p3/memory-render-v1，显式选择 memory-p4/memory-render-v2 做开发对照。诊断不注入模型、不改变候选评分；新语义指标独立统计。

| 新增 / 更新文件 | 内容 |
|---|---|
| agent/memory_diagnostics.py、agent/memory_ports.py | 只读跨字段诊断，写入已有 diagnostics 元数据 |
| agent/memory.py | 可选 memory-p4、旧提示保留、公开任务信息传给渲染器 |
| agent/memory_render.py | v2相关记录优先、双物体阶段、条件性失败去重及可见路径 |
| agent/memory_rules.py | 保持原记忆语义的复合反馈覆盖诊断 |
| analysis/memory_accuracy.py、scripts/score_memory_logs.py | found及子目标语义评分，证据不足时未评估 |
| agent/experiment.py、scripts/run_cd_experiment.py | 版本选择、终步追踪和同级输出目录隔离 |
| configs/c_memory_tuning20_s100.yaml | 六类20训练任务×M4-V/M5-V；100步、开发预算300token、4/20并发参数 |
| tests/test_memory_diagnostics.py、test_memory_accuracy_semantics.py、test_score_memory_logs_semantics.py | 非干预诊断、历史证据、评分入口回归 |
| tests/test_memory_render_priority.py、test_memory_feedback_coverage.py、test_memory_versions.py | 新旧视图、解析兼容、版本与恢复隔离回归 |
| docs/C_memory_optimization_plan_20261127.md、docs/C_memory_optimization_20261127.md | 中文计划、验收、指标口径与D/E元数据对接 |

详见 [第二轮优化说明](docs/C_memory_optimization_20261127.md)。 完整离线测试622项及84个子测试通过、零跳过；五组配置检查零API请求，独立审查已通过。第二轮实现阶段仅做离线验证，后续真实模型对照见 2.7。memory-p4 系统提示增加800输入token，后续需同时评估效果和费用。旧报告及正式预算档位不在本轮改写。

### 2.7 C 小规模真实模型对照（2026-11-27，已完成）

用户授权本轮所有版本合计 1 元阈值。固定公共 p3、M4-V、100 步和开发预算 300 token；三项既有训练任务按 memory-p3/v1 → memory-p4/v1 → memory-p4/v2 配对串行运行，至多九局，不代表正式评测。

| 新增文件 | 内容 |
|---|---|
| scripts/run_c_memory_pilot.py | 跨版本统一费用账本、每请求与局间阈值检查、独立输出目录和零 API 就绪检查 |
| tests/test_c_memory_pilot.py | 全轮预算、异常记账、版本顺序与禁止重复运行的离线检查 |
| docs/C_memory_pilot_20261127.md | 固定方案、计费口径与本轮实际结果记录 |

九局全部完成，实付估算 0.3988436 元，未触及全轮 1 元阈值；553 次 API 请求、110 次缓存命中，无重试或未知费用。三个版本结果均为放置 4 步、清洗 8 步成功，加热 100 步未完成。p4 改善部分工具绑定与拿取完成时点，但 cup/mug 错绑仍存在；v2 尚未显示任务收益，其较低实付主要来自缓存。

九局 336 步精确回放通过，E 结构检查零问题；新子目标语义指标暴露了旧关键错误计数未覆盖的任务错绑。新增入口 14 项测试通过，当前全套 636 项及 84 个子测试通过，零跳过。默认仍为 p3/v1，不将训练开发结果当作正式成绩。

原始日志与缓存仅留在已忽略的本机目录，密钥不入库。详细结果、费用和后续优先级见 [本轮真实对照记录](docs/C_memory_pilot_20261127.md)。

### 2.8 C 目标绑定优化 memory-p5（2026-11-27，未通过模型验收）

新增可选 memory-p5：显式提供公开 TaskSpec，优先区分目标类型与观察事实，由模型修正错误目标绑定；保留默认 p3、旧 p3/p4、memory-v1 和单次更新调用。不得把离线真值或 M5 规则纠正注入 M4。

| 新增/更新文件 | 作用 |
|---|---|
| agent/memory_prompt_p5.py、agent/memory.py | 独立 p5 提示、结构化公开任务输入与版本选择 |
| tests/test_memory_grounding.py | 新提示输入、目标绑定、历史保留及旧版本兼容的回归验证 |
| scripts/run_c_memory_p5_validation.py、tests/test_c_memory_p5_validation.py | 六个局部探针和三项整局复验、跨清单核账、同轮互斥登记及零 API 检查 |
| scripts/run_c_memory_pilot.py | LedgerClient 支持指定剩余阈值，旧默认及固定九局顺序不变 |
| docs/C_memory_p5_20261127.md | 根因、资料来源、设计边界与验证结果 |
| [main推送前冲突与范围确认_20261128.md](docs/main推送前冲突与范围确认_20261128.md) | main发布预审：Git冲突、已确认的文档与训练排除口径、发布范围和验证证据 |
| [给B的说明_结构化记忆与模型接口协作_20261127.md](docs/给B的说明_结构化记忆与模型接口协作_20261127.md) | 给 B 的独立说明：模型结构输出能力、客户端接口、缓存日志计费、B-1 至 B-3 确认项 |
| [给D的说明_结构化记忆合同与评测协作_20261127.md](docs/给D的说明_结构化记忆合同与评测协作_20261127.md) | 给 D 的独立说明：memory-v1 合同、逐条补丁处理、语义评分与回归、D-1 至 D-3 确认项 |
| [给BD的说明_结构化记忆问题与协作清单_20261127.md](docs/给BD的说明_结构化记忆问题与协作清单_20261127.md) | 原合并稿留档；当前转发使用上面 B、D 两份独立说明 |

三个 p5 候选固定单步检查分别通过 3/6、2/6、3/6，均未通过门槛，因此没有新增整局，也未推广为默认版本。当前 p5 对应第三候选，仅供复现；默认 p3/v1 保持不变。完整离线测试 682 项及 84 个子测试通过，零跳过；36 次新 API 请求合计 0.0371502 元，含此前九局累计 0.4359938 元。不能据此宣称已解决加热任务或提高成功率。失败证据、费用与待 B/D 协调的结构输出方案见 [p5 目标绑定优化记录](docs/C_memory_p5_20261127.md)。

### 2.9 D：R1–R5 离线事实前提审计（2026-11-28）

基于最新 `main` 的 `11aa668` 提交交接，保留 E06 的版本与记忆日志审计。新增内容独立运行，不改在线验证器、记忆更新、模型提示或 runner，也不调用模型 API。

推送前在 Ubuntu / Python 3.11.18 执行完整离线回归：**720 项测试和 84 个子测试全部通过，零跳过，耗时 121.23 秒**。其中包含本次新增 21 项与 E06 新增 17 项；旧基线上的 703 项结果保留在报告中作历史记录。

| 新增文件 | 内容与状态 |
|---|---|
| `analysis/verifier_audit.py` | R1–R5 事实前提判定、明确分母与覆盖率、同候选池移除规则的选择敏感性 |
| `scripts/audit_verifier_logs.py` | 真实记忆轨迹 CLI：数据哈希校验、逐步精确重放、复核原扣分及选择、导出逐条证据 |
| `tests/test_verifier_audit.py` | 21 项离线回归，覆盖无暴露、记忆遗漏、证据完整性、同分选择与输入隔离 |
| [审计使用说明](docs/verifier_audit_v1.txt) | 输入、输出、规则判定、统计口径与适用边界 |
| [历史开发审计报告](reports/development/20261128/D_verifier_audit.txt) | 6 局旧版 p1 真实轨迹、273 步、252 次候选规则扣分及 R4 个案 |

```bash
python scripts/audit_verifier_logs.py /path/to/episode1.jsonl /path/to/episode2.jsonl \
  --data-dir "$ALFWORLD_DATA" --output-dir logs/d_audit/new_audit
```

输出目录须新建或为空；输入是完整 `loop-memory-v1` 模型轨迹，不能用 summary 或脚本接口样例替代。原始日志与离线真值保留本地，仓库只提交代码、测试和精简报告。

本次 R4 事实前提错误为 **9/130（6.92%）**，来自同一加热任务的 7 步；这不等于必要动作误扣分率，也不能据此推断关闭 R4 会提高成功率。实际候选中的 R3/R5 无暴露，比例为 `null`；补充可执行命令探测单列。正式 `formal_action_necessity_false_penalty_rate` 保留 `null`，待与 E 确认独立的必要动作标注及分母。

给 A：审阅离线入口与重放完整性，合并后保留在线规则和实验配置；后续轨迹记录完整版本信息。给 E：先按 E06 检查版本及日志，再将本工具的事实前提审计单独汇总；不要把历史 p1 开发结果混入当前 p3 正式成绩。

### 2.10 C：B/D回复后的开关状态回归与B08核查（2026-11-29）

本地快进同步main的db5300b后，归档6个最小公开记忆失败样例，新增8项离线回归，并整理操作封套Schema草案。在线更新器、提示、memory-v1、R1–R5和默认p3/v1均保持原样。回归通过证明合同和记录可复现，不代表模型遗漏已修复。

| 新增文件 | 内容与状态 |
|---|---|
| [核查与交接](docs/C_BD_followup_20261129.md) | B能力结论、D合同确认、新版开关遗漏及逐版本R4前提审计 |
| [实施计划](docs/C_BD_followup_plan_20261129.md) | 本轮范围、验收步骤与用户追加B08任务 |
| [操作封套Schema草案](docs/memory_operations_schema_draft_v1.md) | 仅供B/D评审；未接入服务，保留动态记录、扩展字段及逐条拒绝 |
| examples/memory_feedback/open_state_cases_v1.json | 6个真实公开样例与来源散列；p4/v2缓存单列，无隐藏事实或凭据 |
| tests/test_memory_open_state_regression.py | 6例真实回复精确复现及2个明确标注的人工正例 |
| [C侧B08联合验收](docs/C_B08_joint_review_20261129.md) | 隔离核验PR #12的177e8ed；离线通过，尚未合入本地工作区 |

C当前交付完整离线测试773项、84个子测试通过，零跳过（65.27秒）。D工具对9局336步全部精确重放；R4前提错误分别10/200、3/258、3/257，不能替代必要动作误罚率或模型成功率。PR #12独立快照为766项、84个子测试通过，零跳过（71.25秒），与C新增8项测试的计数范围不同。本轮真实模型请求为0。

### 2.11 C：可选无损路径输入与只读开关反馈诊断（2026-11-29）

基于main db5300b及B/D已确认的memory-v1边界，新增可选memory-p6。它复用原p3系统提示，仅将完整更新输入改为紧凑路径记录，保留原字段、数组索引和扩展；默认仍p3/v1，旧p3/p4/p5消息字节兼容。新增只读feedback_consistency日志扩展，可识别明确开关反馈遗漏，不改记忆、补丁语义或验证器选择。

| 新增/更新文件 | 作用 |
|---|---|
| agent/memory_input.py、agent/memory.py | 无损JSON Pointer记录和p6选择；沿用现有版本/缓存隔离 |
| agent/memory_feedback_diagnostics.py、agent/memory_ports.py | memory-feedback-v1明确反馈诊断；未覆盖与正确分开 |
| tests/test_memory_input.py、tests/test_memory_feedback_diagnostics.py | 字段还原、旧版兼容、单次调用、逐条拒绝及诊断边界 |
| tests/test_memory_structure_integration.py | CLI零API预检、同级目录隔离、终步版本与E审计 |
| [优化交付说明](docs/C_memory_structure_20261129.md) | 设计、token控制对照、诊断日志接口、验证证据与限制 |
| [实施计划](docs/C_memory_structure_plan_20261129.md) | 本轮范围及验收步骤 |

327份既有输入的锁定分词器估算：p3为838369 token，仅紧凑化控制802809，p6为797995（相对p3减少4.82%，相对紧凑控制仅再减少0.60%）。新诊断检出已有9处柜门矛盾，未改变原记录。826项测试及84个子测试通过，零跳过，86.90秒。独立审阅通过，未发现阻塞问题。没有新模型API请求，尚无真实p6语义或成功率收益结论；本轮不启用Schema、模型替换或额外调用。

### 2.12 C：p6与p3真实模型对照（2026-11-29）

本轮已获用户授权，继续沿用原累计1元停止阈值，历史四份账本合计0.4359938元。固定4个历史漏记输入各比较两版本，以及旧加热回归、新加热与新清洗各两版本，至多8次探针和6局；公共p3、M4-V、100步、300token、memory-render-v1不变。两版本与两个阶段分别使用新缓存，同轮统一账本和预算锁。实际运行已完成，未触发预算停止，运行期间没有修改候选。

| 新增/更新文件 | 作用 |
|---|---|
| scripts/run_c_memory_p6_pilot.py | p3/p6固定对照、历史费用续接、零API预检、逐次账本与版本缓存隔离 |
| tests/test_c_memory_p6_pilot.py | 预算/来源/并发/停止、探针独立与整局边界验证 |
| configs/tasks/c_memory_p6_pilot3_train_20261129.txt | 固定3个开发任务，其中2个新增 |
| configs/tasks/README.md | 登记新增任务，正式闸门抽样排除并集增至28局 |
| [真实对照报告](docs/C_memory_p6_pilot_20261129.md) | 六局结果、漏记与搜索历史副作用、C/D/E审计、逐次费用及限制 |
| [真实对照计划](docs/C_memory_p6_pilot_plan_20261129.md) | 调用前冻结的任务选择、条件、预算与验收口径 |

新任务按公开task_id散列排序事先选择，未按结果筛选，不属于独立测试集。原始轨迹、费用账本、缓存与离线真值保留本地，不加入团队仓库。默认仍p3/v1；本轮结果不会自动升级默认版本。

实际结果：旧Cup加热两版均100步失败；新Tomato加热p3/p6为15/20步成功；新Lettuce清洗为17/12步成功，两版均完成2/3且各132动作。固定漏记输入opened均2/4，p6还覆盖搜索历史，暂不升级默认。全套847项及84子测试通过，零跳过；264步精确回放、C语义评分、E版本/费用与D前提审计完成。新增费用0.3900800元，历史累计0.8260738元，530次API，无缓存/重试/未知。完整证据与边界见真实对照报告。

### 2.13 C：M5零API回归与M4分项能力集（2026-11-29）

以下为修复前检查点；已有错绑恢复的后续修复见2.14及[本轮说明](docs/C_m5_recovery_20261129.md)。

现有M5在40例中通过34个正常更新用例，6个已有Cup/Mug错绑的恢复用例全部未通过；未改在线规则。另按旧6条公开动作轨迹重建264次更新，排除终步后258次可比更新的已检查事实未发现错误；该检查没有让M5自主选择动作，不能换算任务成功率。

新增40例、515条断言的独立能力集，分人工合同22例、历史失败4例、新train公开反馈14例。M4默认p3已准备每例3次共120条输入，未执行模型、未产生费用。污染恢复失败如实保留，不向M4加入规则纠错。新增4个开发任务后，E闸门排除并集为32局；旧正式清单未自动修改。

| 文件 | 内容 |
|---|---|
| analysis/memory_capabilities.py | 独立人工断言评分、字段副作用及严格JSON检查 |
| scripts/check_memory_capabilities.py | validate/m5/prepare-m4纯离线入口，拒绝非空输出目录 |
| examples/memory_capabilities/ | contract_cases_v1.json、historical_cases_v1.json、new_train_cases_v1.json |
| tests/test_memory_capabilities.py | 零API回归、评分误判与消息隔离检查 |
| configs/tasks/c_memory_capability4_train_20261129.txt | 四个新增训练开发任务，已登记排除 |
| docs/C_memory_capabilities_plan_20261129.md | 已授权实施计划与审阅修正依据 |
| docs/C_memory_capabilities_20261129.md | 结果、边界、复现及D/E对接说明 |

完整验证状态见[本轮交付说明](docs/C_memory_capabilities_20261129.md)。默认p3/v1、memory-v1、原补丁接收语义及累计0.8260738元费用均保持。

### 2.14 C：M5异类型目标绑定恢复（2026-11-29）

只在M5非初始化更新开始撤销与公开TaskSpec类型冲突的目标绑定，再依据成功反馈恢复正确进度。保留物体事实、搜索历史和正确目标，不把Mug状态迁移给Cup；M4更新和共享初始化都不进入新增恢复。唯一生产代码变更为agent/memory_rules.py，memory-v1、补丁语义及默认p3/v1不变。

相同40例、515条断言由34/40变为40/40，六个恢复例0/6→6/6，其余34例完整记忆不变。旧6条固定动作链的264次更新也完全保持；M4原120条准备消息逐字一致，未执行真实模型。此结果不代表M5自主策略成功率或任意记忆污染均已解决。

| 文件 | 本轮用途 |
|---|---|
| agent/memory_rules.py | M5异类型目标恢复，先于反馈分支和阶段判断 |
| tests/test_memory_capabilities.py | 原六个恢复例纳入必须通过，保留失败报告验证 |
| tests/test_memory_m5_recovery.py | 18例恢复边界、正确进度保持及M4隔离测试 |
| docs/C_m5_recovery_plan_20261129.md | 根因、最小修复范围与验收计划 |
| docs/C_m5_recovery_20261129.md | 结果、限制、版本隔离和复现说明 |

中文[修复说明](docs/C_m5_recovery_20261129.md)记录完整测试结果。没有新任务或付费请求，排除并集仍32，历史累计0.8260738元；未提交推送。

### 2.15 C：M4漏记与错绑的离线分析（2026-11-29）

仅分析历史回复，未改代码、提示、能力集或M4合同，零API。扫描629条保存逻辑回复后，40例中只有4个历史恢复用例有精确同输入真实回复，其他36例为not_run。8个既有配对探针的完整恢复均0/4；opened均2/4，但p6两例破坏搜索历史，事实子集p3为2/4、p6为0/4。这不是40例的新模型运行成绩。

离线重建全部258次既有补丁结果一致。Cup/Mug起点是模型主动生成的合法错误绑定；漏记另分未生成、地址错误被拒及字段历史含义混淆。建议研究一次调用显式事实/目标增量与证据引用，稳定标识另作结构对照；这是待B/D确认、待实测的候选，不能由程序自动修复M4语义。

新增[docs/C_m4_analysis_20261129.md](docs/C_m4_analysis_20261129.md)记录数据、能力集缺口、三路线取舍和后续验收。默认p3/v1、32局排除及累计0.8260738元保持；没有付费请求或新增模型成绩。

### 2.16 C：fact_delta/goal_delta合同草案与离线转换（2026-11-29）

本轮仅准备memory-delta-draft-v1提案、纯结构原型及给B/D分开的确认单，没有接入在线M4或调用模型。固定先fact再goal，按已接受操作前缀精确寻址，原patch继续逐条结构校验。证据只诊断，不纠正Mug信念、不补遗漏事实；现有M4仍拒绝新封套。

| 文件 | 内容 |
|---|---|
| analysis/memory_delta_draft.py | 独立离线结构转换与源索引、拒绝和证据记录 |
| tests/test_memory_delta_draft.py | 54项边界及M4隔离测试 |
| examples/memory_delta_draft/examples_v1.json | 6个人工示例与独立期望原操作/记忆 |
| tests/test_memory_delta_examples.py | 人工示例精确检查 |
| docs/C_memory_delta_contract_draft_v1.md | 待B/D确认的规范草案，非在线合同变更 |
| docs/C_to_B_delta_contract_20261129.md | B的响应、长度、调用/费用、版本缓存和日志确认项 |
| docs/C_to_D_delta_contract_20261129.md | D的顺序、寻址、拒绝、证据、扩展及回放确认项 |
| docs/C_delta_contract_plan_20261129.md | 实施计划 |
| docs/C_delta_contract_delivery_20261129.md | 实际验证、隔离及本地证据 |

专项60项通过、手写示例6/6，完整验证见[交付说明](docs/C_delta_contract_delivery_20261129.md)。草案未获得B/D批准，文档尚未发送。agent/、旧40例能力集、32局排除及累计0.8260738元保持，零API；结构测试通过不代表模型语义改善。

### 2.17 C：fact_delta/goal_delta独立模型验证（2026-11-29）

用户允许按B/D同意的假设做一次验证，并将历史累计上限提高至2元；不代表已获团队正式批准。固定40例×现有memory-p6/独立候选各一次，沿用原515断言和锁定客户端条件，不修改在线M4或加入M5纠错。原始响应、缓存及费用证据只存本地。

| 文件 | 内容 |
|---|---|
| scripts/c_memory_delta_candidate.py | 独立候选提示与草案转换适配，不注册正式后端 |
| scripts/run_c_memory_delta_validation.py | 固定配对、每请求费用预留、共享预算审计与只读--check |
| tests/test_c_memory_delta_candidate.py | 候选一次调用、失败保持、语义不干预和输入隔离 |
| tests/test_c_memory_delta_validation.py | 配对/评分、预算与运行隔离 |
| docs/C_delta_validation_plan_20261129.md | 真实调用前计划与通过门槛 |
| docs/C_delta_validation_20261129.md | 真实验证结果、费用与限制 |

真实80次配对已完成：p6整例9/40，候选20/40；部分漏记与历史保持改善，但Cup/Mug错绑和复杂污染仍在，未通过40/40门槛，未继续短链或整局。新增0.0662292元，累计0.8923030元；零重试、缓存及未知费用。新增42项测试通过，全套1040项及84子测试通过，零跳过。详见[本轮报告](docs/C_delta_validation_20261129.md)，单步开发能力不等于整局成功率。

### 2.18 C：fact_delta/goal_delta第二候选与旧默认对照（2026-11-29）

用户授权继续优化Cup/Mug错绑和非法操作，先离线后真实验证，累计2元。独立v2采用无op事实字段和完整目标三字段，额外展示公开TaskSpec及未按目标筛选的记忆实体目录。纯结构转换不纠正模型事实，正式M4和M5均不改。40例×原p3/v1/v2各一次，完整结果与限制见[中文报告](docs/C_delta_v2_validation_20261129.md)。

| 文件 | 内容 |
|---|---|
| analysis/memory_delta_draft_v2.py | v2机械展开与原patch拒绝/来源映射 |
| scripts/c_memory_delta_candidate_v2.py | 独立提示、公开输入视图及一次调用适配 |
| scripts/run_c_memory_delta_v2_validation.py | 三版固定120次、六份历史累计预算与输出隔离 |
| tests/test_memory_delta_draft_v2.py | 转换、逐原子拒绝、语义不干预和重放回归 |
| tests/test_c_memory_delta_candidate_v2.py | 输入来源、一次调用与旧入口隔离 |
| tests/test_c_memory_delta_v2_validation.py | 配对安排、预算/缓存与失败评分 |
| docs/C_memory_delta_contract_draft_v2.md | 第二版实验响应规范，不是团队正式批准 |
| docs/C_delta_v2_plan_20261129.md | 调用前设计与验收门槛 |
| docs/C_delta_v2_validation_20261129.md | 旧方案口径、真实结果、费用及限制 |

本轮120次已完成：p3/v1/v2为13/40、20/40、15/40，非法条目0/13/4。第二版目标字段部分改善但事实与副作用退步，不采用为整体升级；未进入短链或整局。新增0.1011934元，累计0.9934964元，0重试/缓存/未知费用。完整1157项测试及84子测试通过、零跳过；详见上述报告。

2026-11-30：用户要求停止继续优化M4，重心回到C主线集成与验收。保留本次实验记录，正式默认仍为memory-p3 / memory-render-v1；不追加付费调参。

### 2.19 C：主线工程交付与验收准备（2026-11-30）

用户确认团队尚未冻结，本轮完成工程交付和验收准备；停止M4进一步优化及付费调用。保留memory-v1数据合同、现有M4默认memory-p3 / memory-render-v1和已完成M5修复。memory-v1不表示实现未更新；合同、提示、渲染、评分及代码提交号分别记录。

本地已备份旧修改并快进到main 73de3cd，包含B08与A统一入口修订，保留先前C未提交工作。同步基线1160项测试及84子测试通过、零跳过。正式/闸门统一入口为scripts/run_cd_experiment.py；开发配置的100步和300token不代表团队正式冻结参数。

| 文件 | 用途与状态 |
|---|---|
| docs/C_mainline_plan_20261130.md | 七项职责实施与验收范围；正式数据与人工判断独立登记 |
| docs/C_mainline_acceptance_20261130.md | 七项职责验收矩阵、工程证据与正式阶段待办 |
| docs/C_mainline_methods_20261130.md | C结构化记忆方法、memory-v1格式附录及RQ2比较口径中文稿 |
| docs/C_prompt_development_record_20261130.md | 交B的历史开发记录、负结果、费用范围与调参协议偏离 |
| docs/C_core_validation_20261130.md | 训练集Plan与专家/随机轨迹验收，正式M4冒烟证据边界 |
| analysis/memory_mainline_metrics.py、scripts/score_c_mainline.py | 独立主线评测版本，保留旧评分并明确可评估范围 |
| tests/test_memory_mainline_metrics.py、docs/C_mainline_metrics_20261130.md | 新评测回归与指标定义 |
| scripts/prepare_c_m3_review.py、tests/test_c_m3_review.py、docs/C_M3_review_20261130.md | M3确定性抽样、时点对齐和人工填写材料；工具不代替人工判定 |

本轮工程验证：Plan全训练3553/3553；M5专家/随机各20局共2557步，未覆盖反馈0/2557；20456次JSON/NL渲染通过。新增评分45项和M3人工材料33项测试，最终全套1238项及84子测试通过，零跳过。六局历史日志精确重放，旧评分逐值保持；新评分可识别第2步todo错绑，不能据此推导任务成功率改善。子目标消融作用范围仍待选择，各配置5局真实M4冒烟在正式冻结前按授权执行，闸门后改过的配置须补跑；正式配置/tag、RQ2及30样本人工结果仍待后续。详见最终验收说明。原始轨迹、参考真值与人工表保存在本地，不提交批量日志。个人学习指南仍待用户验收后另行本地生成。

## 2.20 C：闸门交接、main冲突预检与职责复核（2026-11-30）

本轮按用户要求生成给E的交接材料，获取远程main后先检查冲突，并重新核对C主线职责。当时已fetch到eabfab0（PR15），工作区HEAD仍为73de3cd、尚未合并；现已按用户确认完成同步，最新结果见2.21。没有上游生产代码与C本地生产代码的同文件重叠；README可自动三方合并，configs/tasks/README.md有一处26/32局排除登记及E候选说明的文字冲突，当时的解决方案见下表报告。

| 文件 | 用途与状态 |
|---|---|
| docs/C_to_E_gate_handoff_20261130.md | 给E的中文交接：两份新增开发清单与SHA、32局排除、M5版本和证据范围、生成器登记及审计更新请求；未对外发送 |
| docs/C_main_conflict_review_20261130.md | 同步前真实远端版本、三方预演和解决方案记录；已加后续完成状态 |
| docs/C_mainline_status_20261130.md | 对照v7/个人任务重新核对七项职责，区分本地验收、入库、正式数据、人工判断和研究定稿待办；附100步真实结果边界 |
| docs/C_mainline_acceptance_20261130.md、C_mainline_plan_20261130.md、C_core_validation_20261130.md | 同步更正冒烟在正式冻结前执行的流程表述；保留原验收数据与来源，不表示新增运行 |

本次直接读取远端60/20局候选TXT，与C已登记32局均无交集。但E生成器目前只读取原三份排除清单，两份新增C列表不会自动参与；需要E同步登记、回归及排除审计，不只改README。C后续M5修复和新评测仍未提交，不能默认A已使用。

本节预检时的1238项测试及84子测试属于73de3cd加C本地实现；后续同步后的1244项记录见2.21。本节对应文档与只读预检阶段，没有新API、提交、推送或学习指南。子目标消融是后续实验定义待办，不是当前M2/M5宽档首轮前置条件。

## 2.21 C：保留本地修改同步main与离线回归（2026-11-30）

已按用户批准的解决稿快进至eabfab0（E PR15），分支仍为cd-handoff-20261124，保留全部C既有修改。README合并保留双方说明，任务README同时保留E候选介绍与C32局登记；没有新建提交或推送。

本轮全仓1244项测试、84个子测试通过，零跳过，85.47秒；三份配置--check均ready/API0。7份E候选产物SHA与60个实际游戏SHA全部通过；32局与60/20候选无交集。E生成器/排除审计仍为原26局范围，接续请求已给出，不能宣称32局已自动生效。

| 文件 | 更新内容 |
|---|---|
| docs/C_main_sync_20261130.md | 同步执行、完整性证据、实际回归、排除交接边界及既有Cup失败的结构/模型结论 |
| docs/C_to_E_gate_handoff_20261130.md、docs/C_mainline_status_20261130.md | 更新本地已同步及1244项回归状态，保留尚未提交/正式数据待办 |
| docs/C_mainline_acceptance_20261130.md、docs/C_mainline_plan_20261130.md、docs/C_mainline_methods_20261130.md | 记录最新基线与验证，原40局/六局实测继续保留原来源 |
| docs/C_main_conflict_review_20261130.md | 保留预检历史，并注明批准方案已执行 |
| configs/tasks/README.md | 应用用户确认的E候选说明与C32局合并稿 |

M4/M5实现、默认提示与渲染、memory-v1不因本轮同步改变。零付费API；原Cup失败只作为已知局限，未重启M4优化。正式冻结、修复入库、E排除登记、后续冒烟及研究/人工材料仍按职责接续。

## 2.22 C：已验收工程发布、v2评分与32局登记（2026-11-30）

本发布提交基于eabfab0，纳入已验收的M5异类型错绑恢复、独立c-memory-metrics-v2评分实现与CLI、对应回归、32局开发排除登记和中文交接材料。`agent/memory_rules.py`、`analysis/memory_mainline_metrics.py`、`scripts/score_c_mainline.py`均在本次交付范围；版本和源码SHA见[发布说明](docs/C_main_release_20261130.md)。前面2.19—2.21的“未提交/未推送”描述对应各自历史阶段，当前交付以本节为准。

| 文件 | 用途与状态 |
|---|---|
| docs/C_main_release_20261130.md | 本次发布范围、身份与提交核对、源码散列、离线验收、接口扩展和正式待办 |
| docs/C_to_E_gate_handoff_20261130.md、docs/C_mainline_status_20261130.md、docs/C_mainline_acceptance_20261130.md | 当前状态改为随本次C发布交付，保留轨迹共享、正式冒烟/冻结/研究待办 |
| docs/C_main_sync_20261130.md | 明确先前同步阶段的“未推送”为历史记录，链接当前发布说明 |
| CHANGELOG.md | 冻结前C工程交付记录，注明诊断字段扩展及32局生成器接续边界 |

保持memory-v1、默认memory-p3 / memory-render-v1及M4/M5隔离。诊断新增可选`memory_update.diagnostics.feedback_consistency`；候选p6、delta草案和失败记录只用于隔离复现，不升级正式默认或代替B/D批准。两份新增C列表随提交交付，但E生成器和历史排除审计仍为26局，需E接续；现有60/20局与C32局均无交集。

发布前再次完整离线回归：1244项测试及84个子测试通过，零跳过，85.47秒。没有新付费API调用，未提交密钥、批量日志、缓存或学习指南；当前工程发布不等于正式实验冻结。

## E：评测与统计（2026-11-25，本地待审阅）

- `eval/__init__.py`、`eval/cli.py`：日志校验、逐步查看、基础成绩/token/费用汇总。
- `eval/gate_subset.py`：分层候选名单抽样；正式任务选择待全组确认。
- `eval/statistics.py`：成对 bootstrap、精确 McNemar、Holm、pass@k/pass^k。
- `eval/make_tables.py`：总体/分任务类型 CSV、LaTeX 表与图。
- `eval/context_audit.py`：对接 B05 与 f7881d4 的摘要原文、token 预算、截断和档位审计。
- `analysis/__init__.py`、`analysis/triage.py`：依据已记录证据生成失败排查队列。
- `tests/test_eval.py`、`test_e02.py`、`test_e_context.py`、`test_e_context_loop.py`：基础统计和新日志对接测试。
- `docs/E01_评测工具使用说明.md`、`E02_统计与闸门使用说明.md`、`E03_提交与对接清单.md`、`E04_上下文与摘要审计.md`、`E05_已完成与待对接.md`：用法和交付状态；E03 是历史检查清单，当前验收见 E04 交付说明。

这些是 E 新增模块，本分支供全组审阅，合并状态以 GitHub 为准。正式结果、M5 档位和语义指标等待完整日志、C/D 接口、正式任务清单和 v7 方案；离线假 API 冒烟不作为成绩。

### E 新增目录与验收

```text
eval/
  __init__.py
  cli.py
  gate_subset.py
  statistics.py
  make_tables.py
  context_audit.py
analysis/
  __init__.py
  triage.py
tests/
  test_eval.py
  test_e02.py
  test_e_context.py
  test_e_context_loop.py
docs/
  E01_评测工具使用说明.md
  E02_统计与闸门使用说明.md
  E03_提交与对接清单.md
  E04_上下文与摘要审计.md
  E05_已完成与待对接.md
```

2026-11-25 Ubuntu 本地全仓库测试 **295 passed in 37.34s**（上游 235 项、E 累计 60 项；其中 E04 新增 27 项）。所有真实分词器测试均执行，无 skipped。M1/M2/M3 的真实环境与分词器、假 API 离线冒烟均通过；这不是正式模型成功率，未产生真实 API 调用费用。

### 上游同步（2026-11-27）

已将 `main` 的 `ce535ad`（PR #5）合入本地 C/D 分支，保留 C/D 与 E 两部分说明。`agent/prompts.py`、`tests/test_prompts.py`、`tests/test_context.py` 与该上游提交完全一致；公共提示为 `p3`，模型记忆提示仍为独立的 `memory-p3`。同步说明见 [C/D 上游同步记录](docs/CD_upstream_sync_20261127.md)。

## 三、统一运行环境与常用命令

- **系统与版本要求**：Ubuntu 22.04 / 24.04（虚拟机或 WSL2 Linux 本地文件系统 `~/` 下）+ `uv` + **Python 3.11** + `alfworld==0.4.2`、`textworld==1.7.0`、`fast-downward-textworld==20.6.4`（详见 `requirements.lock`）。

```bash
# 1. 激活虚拟环境并确认数据目录环境变量
source .venv/bin/activate
echo "$ALFWORLD_DATA"

# 2. 校验 ALFWorld 数据集与全组一致（无报错即逐文件匹配）
(cd "$ALFWORLD_DATA" && sha256sum -c ~/alfworld-memory-agent/configs/tasks/data_sha256.txt --quiet) && echo "ALL MATCH!"

# 3. 运行 agent/env.py 单元测试与实机集成测试
python -m unittest discover -s tests -v

# 3b. 运行全组 pytest 测试（最新主线工程验收数量与范围见2.22；不调用付费 API）
#     先运行一次 python -m agent.context 下载并校验固定版本分词器；C/D 集成与渲染测试也需要此资源
#     这些测试用 pytest 写成，上面的 unittest 命令不会运行它们；依赖已固定在 requirements.lock
uv pip install -r requirements.lock
python -m pytest tests -q

# 3c. API 配置：复制模板后填写自己的 Key（.env 已被 .gitignore 屏蔽），步骤见 docs/API_Key测试说明.md
cp .env.example .env

# 4. 导出专家与随机策略轨迹（示例：各 20 局，供记忆更新器与评测脚本测试）
python scripts/smoke_env.py --policy handcoded --episodes 20 --output-dir logs/export
python scripts/smoke_env.py --policy random --episodes 20 --seed 42 --output-dir logs/export

# 默认每局最多 100 步。复现 B11 的 50 步运行时显式传 --max-steps 50，并使用独立输出目录。
# 5. 使用 agent/loop.py 运行 M1/M2/M3 端到端试跑（可选 --budget-tokens 指定第③部分 token 预算；真实调用 API，输出到 logs/loop_m1m2_s100）
python -m agent.loop --groups M1 M2 --tasks configs/tasks/trial5_train.txt --output-dir logs/loop_m1m2_s100

# 6a. 全组正式实验 / 闸门 / 并发压测唯一正式入口（M1-M5, M4-V, M5-V, M4-SC 及消融；先用 --check 零费用预检）
python scripts/run_cd_experiment.py --config configs/cd_main8_pilot_s100.yaml --check
python scripts/run_cd_experiment.py --config <FROZEN_YAML> --workers 8 --batch-size 20

# 6b. 仅 M1/M2/M3 底层轻量调试或替班单跑冒烟（非全组正式入口）
#     中途按 Ctrl+C 终止后重跑同一命令，可验证自动清理 .tmp 与未确认日志并从断点续跑
python -m runner.run --config configs/runner_smoke_m1m2.yaml

# 7. 单进程 300 局内存泄漏测试（随机策略，0 API 费用，验证 RSS 增长 ≤ 200 MB）
python scripts/mem_test_300.py
```

---

## 四、提交检查清单（每次 `git push` 前自查）

- [ ] 本次新增/修改/删除的文件与文件夹是否已同步更新到本 `README.md`？
- [ ] 是否已运行全部单元测试与集成测试（`python -m pytest tests -q` 覆盖 `test_env.py`、`test_loop.py`、`test_runner.py` 及 B 的模块；也可另跑 `python -m unittest discover -s tests -v`）并通过？
- [ ] `git status` 中是否确认不含 `.env`、真实 API Key、`.venv/` 或批量实验日志？
