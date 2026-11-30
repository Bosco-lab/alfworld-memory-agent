# alfworld-memory-agent

### E 补充更新（2026-11-30，32 局排除）

- 根据 C 新交接原文添加两份开发清单并核对来源 SHA256；`eval/gate_handoff.py` 以五份正式来源登记 32 个唯一开发任务，补回归并保留旧 26 局版本。
- 新产物位于 `configs/tasks/e_gate_candidates_20261130_exclude32/`；60／20 候选及配对数据文件保持不变，排除审计、manifest 和校验清单重新生成，记录原提交／散列和六局新增来源。两份清单放入目录本身不会自动登记，现已加入生成器。
- `.gitattributes` 增加新产物目录和两份源清单的 LF 约束。复现和 C 新指标建议接入口径见 [E10](docs/E10_32局排除与C指标接入口径.md)。
- C 报告的 memory_rules 修复与 v2 评分源码尚未进入本次 main；不能将本次排除更新称为 C 修复或语义验收通过。协调回复单独交付。
- E 独立验收：Ubuntu / Python 3.11.18，778 passed、84 subtests passed、零跳过，254.97 秒（本轮新增 4 项）；60 个候选＋32 个排除游戏共 92 份实际文件哈希全部匹配，新首轮路径离线预检 ready、API 请求为 0。

### E 更新（2026-11-30，26 局版本历史记录）

- 新增 `eval/gate_handoff.py`、`tests/test_e_gate_handoff.py` 和 `configs/tasks/e_gate_candidates_20261130/`：共享六十局候选、首轮二十局 M2/M5 配对子集、任务类型/游戏哈希/种子/排除复核与文件 SHA256。
- 六十局保持此前候选不变；二十局从中按固定种子分层选取。两份额外开发清单均包含在原二十六局排除集中。状态仍为待团队确认，不代表正式开跑条件已冻结。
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
│   ├── llm_client.py                          # [B] 百炼 API 客户端（快照锁定、关闭思考、确定性 seed、磁盘缓存、令牌桶限速、错误分类和显式失败日志）
│   ├── prompts.py                             # [B] 系统提示文本（版本 p3）与 M1/M2 提示词拼接；assemble_user_message 供 context.py 复用
│   ├── context.py                             # [B] 上下文构造器：各组第③部分、锁定的 Qwen3.5 分词器、预算截断及闸门档位计算；记忆组接入 C 的 JSON/NL 渲染器
│   └── generator.py                           # [B] 候选生成、格式修复重试、重新生成、M4-SC 采样、M3 摘要器
├── configs/                                   # 实验配置与任务校验清单
│   ├── runner_smoke_m1m2.yaml                 # [A] runner/run.py 冒烟配置（M1、M2 各跑 trial5_train 5 局，每局最多 100 步，2 并发、batch_size=2）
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
| `agent/plan.py`               | C         | 六类任务识别与 Plan 模板生成                                       | 已本地实现，见 2.4 |
| `agent/memory.py`             | C         | 结构化记忆维护（规则更新 M5 / LLM 更新 M4 / NL 渲染）              | 已本地实现，见 2.4 |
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

# 3b. 运行全组 pytest 测试（当前交接分支：392 项测试、84 个子测试全部通过；不调用付费 API）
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
