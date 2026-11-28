# alfworld-memory-agent

### E 更新（2026-11-28）

新增 `eval/run_audit.py`、`eval/memory_audit.py` 与 `tests/test_e_handoff_audit.py`（17 项离线用例）：
运行版本/元数据一致性预检，以及 `loop-memory-v1` 的更新、非法操作、终步跳过、调用和费用审计。
只统计可见记录，不修改 C/D 合同或在线逻辑，不推断记忆语义正确率和验证器误罚率。
用法见 `docs/E06_版本与记忆日志审计.md`；希望队友方便时提供的材料与用途见
`docs/E07_给大家的评测对接说明.md`。旧 E01–E05 的测试数量和交付状态保留为历史记录。
正式汇总前先运行严格版本预检；此预检不自动改变原汇总器的分组逻辑。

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
├── .gitignore                                 # Git 忽略规则（屏蔽 .env、.venv、logs/、cache/、alfworld_data/ 等）
├── .env.example                               # [B] 环境变量模板（DASHSCOPE_API_KEY、LLM_KEY_ALIAS 等，不含真实密钥；复制为 .env 后填写）
├── requirements.lock                          # 全组统一的 Python 3.11 + ALFWorld 0.4.2 依赖锁文件
├── agent/                                     # Agent 核心模块
│   ├── __init__.py                            # 导出环境接口公共符号
│   ├── env.py                                 # [A] 单槽位复用环境接口（textworld.start + load/reset、命令规范化、屏蔽 help）
│   ├── loop.py                                # [A] 单局 Agent 运行循环与 M1/M2/M3 批量试跑 CLI（接入 ContextBuilder 与摘要循环、格式修复兜底、原子 JSONL 落盘与费用/token 汇总）
│   ├── llm_client.py                          # [B] 百炼 API 客户端（快照锁定、关闭思考、确定性 seed、磁盘缓存、令牌桶限速、错误分类）
│   ├── prompts.py                             # [B] 系统提示文本（版本 p1）与 M1/M2 提示词拼接；assemble_user_message 供 context.py 复用
│   ├── context.py                             # [B] 上下文构造器：各组第③部分、锁定版本的 Qwen3.5 本地分词器计数、按 token 预算截断、闸门档位计算
│   └── generator.py                           # [B] 候选生成、格式修复重试、重新生成、M4-SC 采样、M3 摘要器
├── configs/                                   # 实验配置与任务校验清单
│   ├── runner_smoke_m1m2.yaml                 # [A] runner/run.py 冒烟配置（M1、M2 各跑 trial5_train 5 局，2 并发、batch_size=2）
│   └── tasks/
│       ├── README.md                          # [B] 本目录各局列表的来源、用途、复现方法与闸门子集排除说明
│       ├── data_sha256.txt                    # [A] ALFWorld json_2.1.1 逐文件 sha256 校验清单（确保全组数据一致）
│       ├── trial5_train.txt                   # [B] B07 端到端试跑用过的 5 局（训练集）
│       └── tuning20_train.txt                 # [B] B09 验收用过的 20 局（训练集），建议作调参固定评估集；闸门子集须排除
├── docs/                                      # 使用说明
│   ├── API_Key测试说明.md                     # [B] 组员测试个人 API Key 是否可用的步骤
│   ├── B04_提示词使用说明.md                  # [B] prompts.py 用法与单局循环示例
│   ├── B05_上下文构造器使用说明.md            # [B] context.py 用法、分词器下载与校验、给 C 的 render_memory 接口约定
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
│   └── run.py                                 # [A] 多槽位并发运行器（must/should 每批 20 局交错调度、summary.jsonl 断点续跑、四类 API 错误与请求前后四条熔断规则）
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
    └── test_generator.py                      # [B] generator 离线测试（29 项，pytest，假 API 不联网）
```

### 2.2 规划中模块（待各负责人提交后移入 2.1 节）

| 路径                          | 负责人    | 说明                                                               | 状态   |
|:----------------------------- |:--------- |:------------------------------------------------------------------ |:------ |
| `CHANGELOG.md`                | A         | 实验冻结后变更记录                                                 | 待提交 |
| `agent/plan.py`               | C         | 六类任务识别与 Plan 模板生成                                       | 待提交 |
| `agent/memory.py`             | C         | 结构化记忆维护（规则更新 M5 / LLM 更新 M4 / NL 渲染）              | 待提交 |
| `agent/verifier.py`           | D         | 可执行过滤、R1–R5 软约束打分、兜底规则、M4-SC 与 SC+V              | 待提交 |
| `agent/replay.py`             | D         | 基于日志命令序列离线重放并提取 TextWorld `facts`                   | 待提交 |
| `configs/`（YAML 与任务清单） | D / B / E | 实验组配置、预算档位、3,553 / 140 / 134 局任务清单与 60 局闸门子集 | 待提交（`configs/` 已有冒烟 YAML，`tasks/` 下已有校验清单和 B 的局列表，见 2.1） |
| `report/`                     | E         | 课程论文源文件与 `figs/`                                           | 待提交 |

---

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

# 3b. 运行 pytest 测试（A 的 test_env / test_loop / test_runner 36 项 + B 的 llm_client / prompts / context / generator 199 项，共 235 项；不联网不花钱）
#     context 的 4 项真实分词器测试及 test_loop 的分词器默认加载测试需先运行一次 python -m agent.context 下载分词器，否则显示 skipped
#     这些测试用 pytest 写成，上面的 unittest 命令不会运行它们；pytest、python-dotenv、pyyaml、psutil 暂未写进 requirements.lock，需另装
uv pip install pytest python-dotenv pyyaml psutil
python -m pytest tests -q

# 3c. API 配置：复制模板后填写自己的 Key（.env 已被 .gitignore 屏蔽），步骤见 docs/API_Key测试说明.md
cp .env.example .env

# 4. 导出专家与随机策略轨迹（示例：各 20 局，供记忆更新器与评测脚本测试）
python scripts/smoke_env.py --policy handcoded --episodes 20 --output-dir logs/export
python scripts/smoke_env.py --policy random --episodes 20 --seed 42 --output-dir logs/export

# 5. 使用 agent/loop.py 运行 M1/M2/M3 端到端试跑（可选 --budget-tokens 指定第③部分 token 预算；真实调用 API，输出到 logs/loop_m1m2）
python -m agent.loop --groups M1 M2 --tasks configs/tasks/trial5_train.txt --output-dir logs/loop_m1m2

# 6. 使用 runner/run.py 跑 M1/M2 冒烟与断点续跑验证（真实调用 API，输出到 logs/runner_smoke_m1m2）
#    中途按 Ctrl+C 终止后重跑同一命令，可验证自动清理 .tmp 与未确认日志并从断点续跑
python -m runner.run --config configs/runner_smoke_m1m2.yaml

# 7. 单进程 300 局内存泄漏测试（随机策略，0 API 费用，验证 RSS 增长 ≤ 200 MB）
python scripts/mem_test_300.py
```

---

## 四、提交检查清单（每次 `git push` 前自查）

- [ ] 本次新增/修改/删除的文件与文件夹是否已同步更新到本 `README.md`？
- [ ] 是否已运行全部单元测试与集成测试（`python -m pytest tests -q` 覆盖 `test_env.py`、`test_loop.py`、`test_runner.py` 及 B 的模块；也可另跑 `python -m unittest discover -s tests -v`）并通过？
- [ ] `git status` 中是否确认不含 `.env`、真实 API Key、`.venv/` 或批量实验日志？
