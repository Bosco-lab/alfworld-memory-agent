# D：任务进度率的定义与离线复算

版本：`task-progress-facts-v1`。这是正式运行结束后补齐的辅助指标，不是预注册主终点，也不是 ALFRED 原生 Goal-Condition Success Rate。原正式动作、成功率、冻结源码和配置保持不变。

## 原要求与已有实现核对

《个人任务》给 D 的 11/25 工作包含任务进度率；v3 第 5.5 节称其为“子目标完成率”，用于描述任务失败时完成了多少必要步骤。原文件未给出逐任务公式或统计窗口。

已有 `agent/replay.py` 能导出环境 facts；`agent/plan.py` 定义六类任务的固定子目标；C 的 memory scoring 检查记忆中完成声明是否正确。这三者都不是统一的任务进度评分。E 的 `eval/formal_tables.py` 中 `progress_rate` 仍为占位。

新模块只在离线回放结果上评分，不读模型记忆的 `subgoals.status`、thought、候选或验证器扣分。分母沿用冻结 `agent/plan.py` 的固定拆分，六类任务统一如下。

| 任务类型 | 子目标 | 每局分母 |
|---|---|---:|
| 简单放置 | 找到、拿取、放置 | 3 |
| 灯下查看 | 找到、拿取、灯下查看 | 3 |
| 清洗后放置 | 找到、拿取、清洗、放置 | 4 |
| 加热后放置 | 找到、拿取、加热、放置 | 4 |
| 冷却后放置 | 找到、拿取、冷却、放置 | 4 |
| 放置两个物体 | 两个不同实例各自找到、拿取、放置 | 6 |

这里的“必要步骤”是项目固定 Plan 的辅助操作拆分，不代表必要动作的人工真值标签。不能用本指标填补验证器必要动作误罚率的空缺。

## 每一步如何判定

每局进度为已完成子目标数除以该任务的固定分母。所有子目标等权，不按本次实验结果调权。

- **找到**：该目标实例曾在公开环境反馈中被正向列出，或出现在公开可执行 `take` 命令中；经事实验证的成功拿取也证明已经找到。隐藏环境位置、任务文字、模型提议不能单独给找到加分。
- **拿取**：完整已执行前缀中，存在该实例成功从非手持变为手持的事实变化。拿取完成可以在放下后保留；非法拿取、仅文字声称拿取不能加分。
- **清洗／加热／冷却**：同一曾拿取的实例在当前 facts 中具有所需状态。热物后来被冷却时，撤销加热分；不能将杯子1的拿取与杯子2的清洗拼在一起。
- **放置**：同一曾拿取实例当前确实位于目标类型容器中。取回后撤销放置分。对加工任务，放置和加工是两个条件，因此脏物放到目标位置可得部分进度，但不能成为100%。
- **灯下查看**：当前持有目标实例，所需类型灯满足 `isToggled`，且其所在容器与 Agent 当前位置一致。这遵循安装版 TextWorld 的实际 PDDL 目标，不另造“开灯”语义。

单物体任务在一个一致实例上求完成数最大值。双物体任务在两个不同实例、同一个具体目标容器上求最大值；分别放进 cabinet 1 和 cabinet 2 不能算全部完成。找到和历史拿取可保留，加工状态和当前位置必须随当前事实变化。因此进度允许下降。

评分前逐一匹配274个游戏的原始 PDDL 目标模板、游戏哈希、公开任务指令和固定 Plan。每个已执行步骤独立检查目标 facts 与环境 `won` 一致，并检查进度100%与 `won` 一致。未支持目标、缺事实或回放分歧必须报错／未覆盖，不填0。

## 窗口、范围与分母

主字段 `progress_rate` 使用**该局实际结束时的状态，最多100个环境步骤**。补充字段 `progress_rate_at30` 使用第30步后的状态；提前成功的终态延续到该窗口，不生成新动作。原正式数据中失败局均有100步，不需要推测提前中断失败局。

分别报告：

- 表1主矩阵：`main_mid_r0`，中档1700 tokens、8组、每组274任务，共2192局。
- 全部必做：`must_r0_all_budgets`，3556局，预算档位分层。
- 复跑：`repeat_should`，804局，按组、split和repeat分层。
- 全覆盖核对：`all_formal`，4360局。不能把混合预算/重复局的均值当作主比较。

组平均采用每局比例的算术平均：`mean(n_i / d_i)`。另外保留 `sum(n_i) / sum(d_i)` 作为带明确标签的微平均，不能替换主字段。完整输出保留已完成子目标数、总子目标数、局数及准确分数求和，便于复算。

失败局单独报告均值和局数，空失败子集记 `null`。不同组的失败任务集合不同，失败局条件均值用于描述，不作同一总体的配对因果比较。SR@30是主成功终点，不自动把所有辅助指标改为前30步。

## 给 E 的接表方式

优先读取 `table1_progress_mid_r0.json`，用 `group`、`budget_tokens=1700`、`repeat_id=0`、`split=all_available` 对齐表1。先核验每组 `n_scored=274`、`coverage=1`，再将 `progress_rate` 接入当前占位列；数值单位为0到1，需要百分数时乘100。

`progress_rate_failed` 和 `progress_rate_failed_denominator` 一同引用；第30步字段需单独标注，不覆盖主字段。`summary.json` 含所有范围和分层，`episode_progress.jsonl.gz` 与 `step_progress.jsonl.gz` 支持逐局及逐步追溯。

本交付没有计算重复搜索、兜圈子、失败症状标签或 C 的记忆准确率，也没有新增显著性检验。E 负责其原有指标和最终制表；本结果只补齐 D 的任务进度率。

## 复算命令

使用Ubuntu和Python 3.11，以及小组已安装的冻结 ALFWorld/TextWorld 依赖。原始包来自 `formal-freeze-v3-r2-20261203` Release。不要设置模型API Key。

本次实际使用的基础仓库提交为 `1e6fef58c14205e1a35f1a66977696f12375596b`。将本次新增代码叠加到该提交的独立副本中；冻结 profile 及其51个源文件必须保持原样。Windows 文件传输需保留 LF，两个任务清单必须使用 Git 原始字节，不能重新生成哈希来绕过检查。

```bash
python -m unittest discover -s tests -p '*progress*.py' -v
python scripts/prepare_formal_progress.py --archive /path/to/formal_4360_v3_r2_logs_and_audit_20261205.tar.gz --core /path/to/BCDE_.4360._20261205.zip --output work/progress_input
python scripts/score_formal_progress.py --data-dir /path/to/alfworld --input-dir work/progress_input --output-dir reports/progress_run --preflight-only
python scripts/score_formal_progress.py --data-dir /path/to/alfworld --input-dir work/progress_input --output-dir reports/progress_run --workers 8
python scripts/summarize_formal_progress.py --input-dir work/progress_input --scored-dir reports/progress_run --output-dir reports/progress_results
python scripts/verify_progress_exports.py --data-dir reports/progress_results --receipt reports/progress_validation.json --core /path/to/BCDE_.4360._20261205.zip
```

只核验交付包时，无需 ALFWorld 和 API：使用 Python 3.11 直接运行包内的 `source_overlay/scripts/verify_progress_exports.py`，将 `--data-dir` 指向包内 `data/`。不提供 `--core` 时只复核全部导出步骤与汇总；提供 A 的原始核心包可再对账任务身份、步数、成功标志、预算和来源路径。这是独立算术核验，不替代环境回放。

评分逐局落盘，输入哈希和评分器指纹相同才可续算。环境复用A的slot，不做重规划、过滤或补动作。每步无效动作照原日志执行并占用原步数。评分进程屏蔽IP连接，不创建模型客户端。

正式配对实验已经结束，本辅助进度定义是后补的分析口径。建议论文写明分母、窗口、版本及这一事实；不要把它称为预注册结果或环境官方自带指标。
