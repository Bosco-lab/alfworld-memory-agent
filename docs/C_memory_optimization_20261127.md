# C 结构化记忆第二轮优化与验收（2026-11-27）

> 后续真实模型对照已完成：见 [C 小规模真实对照记录](C_memory_pilot_20261127.md)。本文件保留实现阶段的离线验收记录；新版部分字段改善尚未转化为本轮成功任务数或步数改善。

## 版本与协作范围

本轮基于本地同步提交 914679d，上游 main 的 ce535ad 已包含 B 的 PR #5。公共动作提示统一为 p3。来源与冲突处理见 [上游同步记录](CD_upstream_sync_20261127.md)，执行步骤见 [实施计划](C_memory_optimization_plan_20261127.md)。

| 部分 | 版本 | 范围 |
|---|---|---|
| 公共动作提示 | p3 | 完整采用 B 上游，所有组共同使用 |
| C 记忆结构 | memory-v1 | 七个核心字段及含义不变 |
| C 记忆提示 | 默认 memory-p3，可选 memory-p4 | p3 原文保留，p4 为本轮实验候选 |
| C 预算视图 | 默认 memory-render-v1，可选 memory-render-v2 | v2 只改变超预算时的记录选择 |
| 一致性诊断 | memory-consistency-v1 | 只记录问题，不修复记忆、不影响动作选择 |
| M5 解析覆盖 | feedback-coverage-v1 | 报告未理解或未处理的反馈片段 |
| 离线语义指标 | memory-semantics-v1 | 与旧准确率及关键错误定义分开统计 |

没有自行修改 B 的 prompts/context/generator/llm_client 或其测试，没有改变 D 的 R1–R5、逐条补丁语义和回放真值接口，也未改写 E 的正式统计。新增元数据在下文列明，提交时需在提交说明中列出并供 D/E 对接。本轮未向组员发送消息、未推送，也未生成个人学习指南。

## 实现行为

### 一致性诊断

checked_update 完成原合法性检查后，对返回值副本增加 diagnostics.consistency。检查手持对象缺记录或位置冲突、found 与对象位置冲突、已完成子目标的对象/工具类型、同阶段绑定和双物体约束。

诊断仅读取公开记忆和可见任务解析结果，不读取环境 facts、不进入提示、不改变更新成败或候选排序。未知位置、空绑定和历史拿取保守处理；缺少记录与内容矛盾使用不同问题码。M4 合法但错误的信念仍可保留，非法补丁仍逐条拒绝。终步跳过记忆更新的规则保持不变。

### memory-p4 候选提示

保留 memory-p3 原文，补充精确类型匹配、拿取后目标稳定、换拿新物体与重拿原物体的差别，以及拿取/加工/放置关联字段更新。附带一个可执行的换目标补丁示例。

例如：已加热 cup 1 后明确换拿 cup 2，find/take 绑定新对象，原先绑定 cup 1 的加工目标恢复 todo 并清除工具；cup 1 的 hot 事实继续保留。仅看到 cup 2 时不重绑。尝试或失败不能写成成功。

M4 仍只调用一次记忆模型，不增加自我纠错请求，也不调用 M5 补写事实。锁定 Qwen 分词器测得系统提示 p3 为 1,974 token、p4 为 2,774 token，即每次更新额外约800输入token，未计旧记忆和反馈。是否减少总步数或费用需真实模型对照；本轮没有此类结论，也未新增真实 API 调参轮次。

### memory-render-v2

宽档或足够预算时完整展示，原 JSON/NL 模板不变。超预算时优先手持、当前位置、当前待办及对象、相关工具/目的地搜索。第二阶段优先未被已完成第一阶段使用的实例；已持有或绑定目标时，旁观的同类型对象不会挤掉当前工具信息。只是调整优先级，不删原始事实。

只有完整可解释且所有已记录条件相同的失败才在裁剪视图中去重，保留最新原条目。自然语言条件、歧义 JSON 和不同位置/手持/扩展状态不合并。完整存储与宽档不去重。

JSON/NL 共用优先级，分别按实际 token 计费，保留的记录数量可以不同。消融字段在排序前移除，不能借用被省略字段的信息。visible_paths 保留原始索引；部分集合不得标为完整可见。

### M5 复合反馈覆盖

保留 recognized/events/unrecognized_feedback 的原行为，增加 coverage。通过实际匹配的文本区间报告残文，不从未知文本推导事实，不改变原记忆副作用。

full 仅表示没有未处理语法，不代表动作成功或记忆正确。失败/help 快捷返回后未处理的世界反馈也报告为残文。初始任务指令、已知横幅和终止标记单独处理。

## D/E 对接与指标口径

| 位置 | 新增内容 |
|---|---|
| memory_update.diagnostics.consistency | version、issue_count、issues；每项含 code、原始 /memory 路径 paths、中文 message |
| M5 的 memory_update.diagnostics.coverage | version、status、unrecognized_fragments；status 为 full/partial/unrecognized |
| memory_update.diagnostics.prompt_version | M4 为 memory-p3/p4，M5 为 null；终步跳过也登记版本 |
| memory_update.diagnostics.renderer_version | memory-render-v1/v2 |
| 原渲染元数据中的 renderer | 对应实际渲染策略 |
| C/D 局汇总 | memory_prompt_version、memory_renderer_version |
| 离线评分外层 | 保留 schema_version=memory-accuracy-v1，增加 semantic_version=memory-semantics-v1 |
| 离线逐步与汇总 | 新增 semantic，不混入旧 critical_error |

memory 字典不新增字段，继续遵循 [memory_contract_v1.md](memory_contract_v1.md)。

新语义维度为 found、subgoal_binding、subgoal_completion，各报告 claims/evaluated/correct/unevaluated；精确率分母仅为 evaluated，零分母为 null。空 found 没有正断言，不据此计算空容器正确率。

历史 take 需要已验证成功事件，不能因当前空手判错；加工与放置完成要考虑反向温度加工、重新拿取的失效事件。find 只使用公开观察，缺少完整观察链时不能由“未出现”判假。证据不足时标为未评估，旧指标口径不变。

D 的旧位置投影未涵盖 inreceptacleobject。对 Bowl/Box/Cup/Mug/Plate/Pan/Pot 可移动容器，新 found 维度保守标为未评估，避免将外层位置误当完整包含关系；不改变 D 的旧真值或原位置指标。

## 开发配置与版本对照

新增 configs/c_memory_tuning20_s100.yaml，复用团队固定20训练任务：普通放置4、灯光4，清洗/加热/冷却/双物体各3。M4-V/M5-V 各20局，共40局；每局100步，开发裁剪预算300token，workers=4、batch_size=20。300仅为开发预算，不替代正式闸门档位；100步不代表全组正式上限已冻结。

原三任务/八组单任务100步配置继续可用，历史75步配置及报告不改写。以下命令只检查就绪，不调用 API：

~~~bash
source .venv/bin/activate
export ALFWORLD_DATA="$HOME/alfworld_data"

# 同一公共p3下的旧C基线
python scripts/run_cd_experiment.py --config configs/c_memory_tuning20_s100.yaml --memory-prompt-version memory-p3 --memory-renderer-version memory-render-v1 --check

# 仅改变C记忆提示
python scripts/run_cd_experiment.py --config configs/c_memory_tuning20_s100.yaml --memory-prompt-version memory-p4 --memory-renderer-version memory-render-v1 --check

# 再单独改变预算视图
python scripts/run_cd_experiment.py --config configs/c_memory_tuning20_s100.yaml --memory-prompt-version memory-p4 --memory-renderer-version memory-render-v2 --check
~~~

M5 不调用记忆模型，改变 memory-p3/p4 不改变其更新。同一渲染策略下的 M5 对照可复用，不能把重复运行当作独立改进证据。

入口在 config_id 中附加公共提示、C提示、渲染策略、预算和消融条件；输出用同级版本目录，例如 logs/c_memory_tuning20_s100-p3-memory-p4-memory-render-v2，不放在旧目录内部，防止旧运行器递归清理新版日志。原配置名称中的历史字样不能替代明确的版本字段。

去掉 --check 才会调用真实 API，本轮未执行。1元阈值是局间检查，并非服务商硬上限，已开始的并发局可能超出。完整日志、缓存、环境和凭据不得提交。

## 验证与限制

最终完整离线测试：622 项测试、84 个子测试通过，零跳过，耗时62.46秒。命令如下：

~~~bash
ALFWORLD_DATA="$HOME/alfworld_data" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -m pytest tests -q --tb=short
~~~

三份100步配置共五组版本组合的就绪检查全部为 ready、api_requests=0，公共提示均为 p3，输出目录互相隔离。新增20任务配置经核对覆盖全部六类训练任务。

真实 ALFWorld 配合仓库既有专家动作序列、脚本模型和 v2/300token 视图，11步完成任务；随后用新的评分脚本精确回放通过。该单局逐步累计 found 正断言36次、完成子目标绑定6次、完成证据6次均与可用证据一致，原关键错误步数和一致性问题数均为0。这些是同一条脚本轨迹的重复逐步断言，不是独立样本量，也不代表真实模型成功率。

独立审查的修复已复核通过：第二阶段目标优先级、已持有目标时工具信息保留、旧目录恢复不能删除新版日志、find 缺少观察链时不判假、可移动容器投影不足时不误判、第二件重复绑定第一件可诊断。真实分词器下，双物体90token以及加工/放置180token的 JSON/NL 回归均通过。

M5 解析覆盖另做744个新旧行为对照，memory 内容和旧诊断键完全一致。诊断测试证明不改变 M4 的合法错误记忆、更新成败或调用数。旧 memory-p3 提示正文逐字节保留。

全过程未调用付费模型 API。提示示例可执行和离线测试通过不代表真实模型一定遵从，也不构成成功率或工期改善结论。实际日志及检查原始输出保存在仓库外的本地缓存中，未加入版本控制；上述可重复命令和统计保存在本说明中。
