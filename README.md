# alfworld-memory-agent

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
| **A** | 赵景春 | 环境与实验运行   | `agent/env.py`、`agent/loop.py`、`runner/run.py`、`scripts/smoke_env.py`、`CHANGELOG.md` |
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
├── requirements.lock                          # 全组统一的 Python 3.11 + ALFWorld 0.4.2 依赖锁文件
├── agent/                                     # Agent 核心模块
│   ├── __init__.py                            # 导出环境接口公共符号
│   └── env.py                                 # [A] 单槽位复用环境接口（textworld.start + load/reset、命令规范化、屏蔽 help）
├── configs/                                   # 实验配置与任务校验清单
│   └── tasks/
│       └── data_sha256.txt                    # [A] ALFWorld json_2.1.1 逐文件 sha256 校验清单（确保全组数据一致）
├── logs/                                      # 实验日志目录（默认被 .gitignore 忽略，仅以下少量接口样例强制入库）
│   └── samples/
│       ├── real_obs_sample.json               # [A] 真实环境初始观测与前几步交互样例（供接口对齐）
│       ├── sample_trajectory.jsonl            # [A/E] 接口对齐用 JSONL 日志样例（schema: ae-sample-v2-draft）
│       ├── handcoded_sample.jsonl             # [A] 手写专家策略跑通 1 局的完整 JSONL 样例（11 步通关）
│       └── random_sample.jsonl                # [A] 随机策略（seed=42）跑通 1 局的完整 JSONL 样例（50 步）
├── scripts/                                   # 工具与冒烟测试脚本
│   └── smoke_env.py                           # [A] 单槽位运行 handcoded / random 策略并原子写出 JSONL 的脚本（可供 C 批量导出 20 局轨迹）
└── tests/                                     # 单元测试与集成测试
    └── test_env.py                            # [A] agent/env.py 单元测试与 ALFWorld 实机集成测试（7 项）
```

### 2.2 规划中模块（待各负责人提交后移入 2.1 节）

| 路径                          | 负责人    | 说明                                                               | 状态   |
|:----------------------------- |:--------- |:------------------------------------------------------------------ |:------ |
| `.env.example`                | B         | API Key 与运行环境变量模板（不含真实密钥）                         | 待提交 |
| `CHANGELOG.md`                | A         | 实验冻结后变更记录                                                 | 待提交 |
| `agent/loop.py`               | A         | 单局 Agent 运行循环                                                | 待提交 |
| `agent/llm_client.py`         | B         | 百炼 API 客户端（确定性 seed、缓存、限速、错误分类）               | 待提交 |
| `agent/context.py`            | B         | 上下文①–⑤拼接与 token 预算截断                                     | 待提交 |
| `agent/generator.py`          | B         | 候选生成、格式修复重试、M3 自然语言摘要                            | 待提交 |
| `agent/plan.py`               | C         | 六类任务识别与 Plan 模板生成                                       | 待提交 |
| `agent/memory.py`             | C         | 结构化记忆维护（规则更新 M5 / LLM 更新 M4 / NL 渲染）              | 待提交 |
| `agent/verifier.py`           | D         | 可执行过滤、R1–R5 软约束打分、兜底规则、M4-SC 与 SC+V              | 待提交 |
| `agent/replay.py`             | D         | 基于日志命令序列离线重放并提取 TextWorld `facts`                   | 待提交 |
| `configs/`（YAML 与任务清单） | D / B / E | 实验组配置、预算档位、3,553 / 140 / 134 局任务清单与 60 局闸门子集 | 待提交 |
| `runner/run.py`               | A         | 多槽位并发、交错调度、断点续跑、熔断与费用上限控制                 | 待提交 |
| `eval/`                       | E         | 指标计算、统计检验、作图与 `make_tables`                           | 待提交 |
| `analysis/`                   | C / D / E | 记忆准确率、验证器指标、反事实分析、失败自动标注                   | 待提交 |
| `report/`                     | E         | 课程论文源文件与 `figs/`                                           | 待提交 |

---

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

# 4. 导出专家与随机策略轨迹（示例：各 20 局，供记忆更新器与评测脚本测试）
python scripts/smoke_env.py --policy handcoded --episodes 20 --output-dir logs/export
python scripts/smoke_env.py --policy random --episodes 20 --seed 42 --output-dir logs/export
```

---

## 四、提交检查清单（每次 `git push` 前自查）

- [ ] 本次新增/修改/删除的文件与文件夹是否已同步更新到本 `README.md`？
- [ ] 是否已运行对应模块的单元测试（`python -m unittest discover -s tests -v`）并通过？
- [ ] `git status` 中是否确认不含 `.env`、真实 API Key、`.venv/` 或批量实验日志？
