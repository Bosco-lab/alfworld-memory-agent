# C＋D 实现与验收（2026-11-24）

> 2026-11-27 更新：公共提示已同步为 B 的 p3；C 默认可复现 memory-p3/v1，并新增显式选择的 memory-p4/v2、只读诊断和离线语义评分。最新范围与D/E对接见 [第二轮优化说明](C_memory_optimization_20261127.md)。下文保留11/24历史口径。

基于 `alfworld-memory-agent-main (2).zip`。A 最新的 M1/M2/M3、token 预算、runner 保持其源码；通过 `agent.experiment` 统一分发到 A 的原循环或 C/D 记忆循环。记忆字段继续为 memory-v1。

## 已实现

| 文件 | 内容 |
|---|---|
| `agent/plan.py` | 复用 B 的六类任务句式及 Plan 文本；创建稳定子目标 ID，仅从任务指令解析 |
| `agent/memory_rules.py` | M5：按 alfred.twl2 正则解析到达、开关、内容列表、拿取、放置、加工、灯、检查、背包、同位置容器、失败、help |
| `agent/memory_patch.py` | M4：JSON Pointer 增量 set/append/remove；逐条类型/路径校验、非法操作丢弃；禁止改 schema 和子目标身份 |
| `agent/memory.py` | M4/M5 工厂；共享初始记忆；M4 一次模型更新，失败沿用旧记忆，严重客户端异常上抛 |
| `agent/memory_render.py` | 同一记忆的 JSON / 英文模板；真实 token 预算；原始索引可见路径；searched / failures 视图消融 |
| `agent/experiment.py` | 八组主实验与 NL/K3/SC+V 分发；请求前 token 检查；补记 M3 摘要文本供人工抽查 |
| `analysis/memory_accuracy.py` | 离线精确率、已观察关键信息召回、关键错误；不把未知算错 |
| `scripts/score_memory_logs.py` | 先重放核对每个动作，再评分实际记忆日志 |
| `scripts/validate_plan_types.py` | 离线读取训练游戏中编译好的可见任务句，传给 Plan 解析器，与任务类型标签比对 |
| `scripts/validate_c_memory.py` | 固定 tuning20_train：专家和随机各 20 局，规则记忆对照 replay 真值 |
| `scripts/recheck_c_validation.py` | 重算记忆必须逐步等于已核验快照，才允许复用真值评分；复核覆盖和渲染 |
| `scripts/run_cd_experiment.py` | 统一执行入口；支持 --check、--filter-only、--omit-memory |
| `configs/cd_main8_pilot.yaml` | 单个既有训练任务×8组，每局最多75步联调；不是正式实验配置 |
| `scripts/smoke_group_api_once.py` | 使用 B 客户端进行一次逻辑请求；B 的传输重试仍适用 |

## 关键语义

M5 的动作是否成功只从反馈确认；发出 clean 不代表已洗净。看到关闭的柜子不算看过内容，look 同时看到多个抽屉不算搜索完这些抽屉。take 从 found 删除物体；move 清空 holding、修改位置并保留最后放入步号。冷热状态互斥，反向处理将原加工子目标重置为 todo。两物体任务不把同一个物体重复放置算作第二个，第二件必须用第一件的容器。

M4 每次收到任务、同样的 Plan 行、完整旧记忆、步号、动作和反馈。任务 ID 只传给 B 用于 seed/cache，不出现在更新提示。程序不使用规则答案修正格式正确的错误记忆。非法操作按条丢弃，其他合法操作保留；输出截断、无 operations 列表、暂时调用失败时整份记忆保持不变。当前提示词版本为 memory-p3，沿用 p2 的旧记忆路径索引，并增加首次看到台面、水槽和闭合容器的可执行示例，强调记录与目标无关的搜索经历。p1、p2 真实 API 日志保持原样；p2 的 M4-V 49 步成功、M4-SC 75 步失败。细节见 [memory_operations_p3.md](memory_operations_p3.md)。

**与 A 最新 M3 保持一致**：M4 在成功、终止或步数上限的最后一步之后不再付费更新。日志显式记录 `memory_update.diagnostics.skipped="episode_over"`；此时 memory_after 为旧快照，准确率脚本跳过该“动作后”样本。M5 规则更新不收费，仍保留终步结果。先前 D 的测试调用数因此不再适用。

M3 新增 summary_before/summary_after/summary_updated 字段，由外层分发器记录，不改变 A 的提示或动作；未执行/失败的摘要更新沿用上一份。这些字段供后续人工抽查 30 个样本，自动脚本不替代人工判断。

## 渲染与消融

完整存储不截断；只裁剪第③部分提示视图。按手持信息、子目标与相关物体、失败、最近搜索、其余物体选取能装下的完整记录。保留记录不切断 JSON 字段或英文句子。`visible_paths` 指向原始 memory 的索引；部分对象列表不会被标记成完整可见。

JSON/NL 都使用同一个 Qwen 分词器与相同字段语义。报告全视图 NL/JSON token 比，要求在本轮验证集落入 0.8–1.25。独立预算裁剪后的两种格式可能保留不同数量记录，应同时报告截断率。searched/failures 开关目前是**提示视图消融**：存储和更新继续维护这些字段；验证器仍读完整记忆。不能将其结果表述为“整个 Agent 删除该记忆组件”。

## 指标口径

- 位置精确率：已写明的对象 location 与 replay 的 inreceptacle/holds 一致比例，null 不计。
- 状态精确率：记忆写出的 clean/hot/cool/on 正断言与正谓词一致比例；未写状态不作负断言。
- 手持与位置诊断：null holding 表示明确空手；at 用所有共位置容器的集合判断，避免 drawer 2/3 误判。
- 已观察关键信息召回：手持状态，以及截至本步已在可见反馈出现的目标实例的位置、已为真的任务要求加工状态；不把未见过的目标加入分母。
- 关键错误：错误的手持信息或目标物体位置/状态。每步列明差异，每局聚合是否出现错误。
- 状态真值只在离线脚本中读取，不送入任何在线上下文或记忆更新。

这是透明、可复现的当前口径；不代表已评估所有未观察状态、子目标语义或人工必要动作。D 的误扣分率还需在正式日志上定义并核验必要动作，不能从扣分次数直接计算。

## 运行顺序

```bash
cd ~/projects/alfworld-memory-agent-main
source .venv/bin/activate
export ALFWORLD_DATA="$HOME/projects/household-agent/data/alfworld"
python -m pytest tests -q
python scripts/run_cd_experiment.py --config configs/cd_main8_pilot.yaml --check
python scripts/configure_group_api.py
python scripts/smoke_group_api_once.py
# 上面的一次请求成功后，才进行模型联调：
python scripts/run_cd_experiment.py --config configs/cd_main8_pilot.yaml
```

不在聊天中粘贴 Key。1 元是 A 在局间检查的暂停阈值，可能被一局超出，不是服务商硬限额。这里只跑小规模联调；正式任务、预算和模型由组里统一冻结。

## 尚需真实数据的工作

真实百炼 Key 冒烟、M4 更新器训练集验收和最多约定轮次的调参、正式对照结果、误扣分/反事实报告、M3 的 30 处人工抽查与论文结果段仍需后续运行。当前代码测试或专家/随机轨迹的高准确率不能替代真实 M4 模型结果。
