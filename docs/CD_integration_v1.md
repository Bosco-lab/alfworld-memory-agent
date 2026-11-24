# C / D 对接约定 v1（2026-11-24）

本版由 D 先固定，原 `memory-v1` 字段不变。2026-11-24 用户接手 C 后，已实现真实 Plan、M5 规则记忆、M4 模型更新及渲染，适配最新 `(2).zip`；实现和验收见 `C_memory_implementation_v1.md`。以下保留接口约定；测试用空记忆仅出现在 D 的旧接口测试中。

## 1. C 需要实现的两个文件

### `agent/plan.py`

```python
from agent.memory_ports import PlanResult

def build_plan(task: str) -> PlanResult:
    # 返回 task_spec: TaskSpec、plan_line: str、subgoals: list[dict]
    ...
```

只从环境给的任务英文提取目标，不从 task_id、gamefile 或 traj_data 提取目标。可复用 B 的 `agent.prompts.classify_task` 与 `make_plan_line`；六类映射为 place→pick_and_place_simple、look→look_at_obj_in_light、clean→pick_clean_then_place_in_recep、heat→pick_heat_then_place_in_recep、cool→pick_cool_then_place_in_recep、two→pick_two_obj_and_place。测试覆盖六类。Plan 行复用 B 的原文本，避免组间提示词变化。

### `agent/memory.py`

```python
def create_memory_backend(mode: str, llm):
    # mode 仅 M4 / M5；每局返回一个独立实例，不跨局共享记忆
    ...

class Backend:
    mode: str

    def initialize(self, *, task, plan, initial_observation) -> dict:
        ...  # memory-v1；不调用模型

    def update(self, memory, *, task, plan, command, feedback,
               step, task_id, repeat_id):
        ...  # 返回 agent.memory_ports.MemoryUpdate

    def render_memory(self, memory, budget_tokens, fmt, count):
        ...  # 返回 agent.context.RenderedMemory
```

`plan` 是 `PlanResult`，模型提示中用 `plan.plan_line`。`update` 的 memory 是动作前记忆的深拷贝；command/feedback 为动作执行后的真实命令和反馈。`task_id/repeat_id/step` 仅供 B 的 seed/cache 标识使用，不得根据 ID 中的类型或目标字符串补记忆。初始化时将 plan.subgoals 深拷贝到记忆。

## 2. 更新结果

`MemoryUpdate(memory, calls=[], failed=False, reason=None, illegal_operations=[])`：

- M4：非终步动作后一次逻辑记忆更新，使用传入的 `llm.chat(..., purpose="memory_update")`；calls 保存 B 返回的调用日志。SC 三次采样后仍只更新一次记忆。按照 A 最新 M3 的约定，成功/终止/达到步数上限后跳过更新，记录 diagnostics.skipped=episode_over；该步旧快照不评为动作后记忆。
- M5：按初始观测和反馈进行规则更新，calls 必须为空。
- 单条非法写入：丢弃该操作，在 illegal_operations 中记录操作、原因；允许其他合法操作生效。
- 整次更新失败：failed=True，reason 说明类型，memory 必须与上一份完全相同；已发生的调用仍应记入 calls。暂时错误可按 B 的异常类别沿用记忆，账号/请求参数/模型快照/思考内容异常须抛给 A 的 runner，不能吞掉。
- 返回前用 `validate_memory` 检查字段；这是结构检查，不能借机纠正模型的事实错误。
- 保留 `searched.last_placed_step`、双物体已放置绑定、hot/cool 互斥的已有语义；`Nothing happens.` 不能标成子目标完成。

更新器不接收 admissible_commands、facts、专家动作、轨迹答案。D 只把当前可执行命令交给选择器；离线 replay 的真值不进入在线提示或记忆。

## 3. 渲染与可见性（新增约定）

复用 B 的 `RenderedMemory(text, truncated, info)`，使用传入的 count 计算 token；有预算时必须 `count(text) <= budget_tokens`。fmt 支持 json / nl，当前 D 接入循环使用 json。

`info["visible_paths"]` 是**原始完整记忆上的路径**，不是删减后数组的新下标：

```python
# 完整 JSON 全部可见
info = {"visible_paths": ["/memory"]}
# 只显示部分信息的例子
info = {"visible_paths": ["/memory/holding", "/memory/subgoals/2",
                          "/memory/objects/apple 1/states"]}
```

父路径只有在整个值完整呈现时才能填入；截掉部分 objects 后不能声称 `/memory/objects` 完整可见。键含 `/`、`~` 时按 JSON Pointer 转义。缺该字段时 D 将可见性记为 unknown，不猜测。C 渲染器不能声明 `/history` 可见；完整五步验证器历史没有全部出现在记忆组提示中。

## 4. D 已固定的选择规则

| 情况 | 行为 |
|---|---|
| 普通 M4/M5 | 执行首候选；非法命令交环境计步 |
| M4-V/M5-V | K=3，同一回复候选过滤后按 R1–R5 总扣分，平分取原顺序 |
| M4-SC | K=1，温度 0/0.7/0.7 三次采样；两票相同即胜，无多数取第一个有效样本；不做可执行过滤 |
| 样本0格式修复仍失败 | 排除该样本，无多数时取后面最早有效样本；全部格式失败执行 look，记格式错误步 |
| M4-SC+V | 过滤去重 → 扣分少优先 → 票数多优先 → 原样本顺序 |
| 有格式修复 | 任一样本用过修复，本步就不再重新生成；仍全不可执行直接 F0–F5 |
| 无格式修复且全不可执行 | 用 B.regenerate 一次；SC+V 的 previous 为样本0，K仍为1 |
| 重新生成仍全不可执行 | F0–F5；无指定可执行兜底返回 None，不把 None 交环境 |
| 重新生成格式错误 | 遵循 B 的 look 格式错误步，不再修复或重生成 |

`decision.generations`、`decision.selection_rounds` 保留审计副本；费用和调用次数只从步级 `llm_calls` 汇总一次。`uncached_logical_calls` 是未命中缓存的逻辑调用数，HTTP 重试次数不是这个指标。

SC+V 是附加对照，不把它偷偷算进原来的八组主实验。按用户 2026-11-24 决定，两份 C/D 联调配置均为每局最多 75 步；config_id 加 -s75、输出目录加 _s75，避免与早期 15 步运行混合。配置仍用于固定训练任务联调。

## 5. A / B / E 怎么接

- A：原 M1/M2 loop 和 runner 未修改。`run_memory_episode` 返回同一个 `EpisodeResult`，通过 `run_experiment(..., episode_runner=partial(...))` 注入；`scripts/run_d_memory.py` 已封装。
- B：Generator 和客户端源码不修改；使用现有 sample/regenerate/seed/cache/error 逻辑。
- E：记忆组日志 schema 为 `loop-memory-v1`，保留 A 必需字段，增加 memory_before/after、decision、memory_update、context 字段；`scripts/summarize_d_decisions.py` 汇总 D 指标。误扣分率不能直接从扣分次数推出来，还需要 replay 真值及必要动作标注。

## 6. 验收顺序

1. C 先提供上述函数和三个真实转移样例：清洗成功、Nothing happens.、双物体第一件已放置。
2. `python scripts/run_d_memory.py --config configs/d_memory_pilot.yaml --check` 检查导入和配置，不调用 API。
3. 跑 C 的单测及 `python -m pytest tests -q`；D 用样例验证字段和语义，不以测试空记忆代替 C。
4. 用户在终端用 `python scripts/configure_group_api.py` 隐藏输入 Key；先用 B 客户端进行一次调用核验，再运行单局联调。
5. C 实现和分词器到位后：`python scripts/run_d_memory.py --config configs/d_memory_pilot.yaml`。沿用 A 的预算熔断；它在局后计费检查，1 元是暂停阈值，不是供应商端硬限额。不要据此启动大批量正式实验。

测试脚本中的预设命令、空记忆和简易计数器仅验证接口，绝不计入组间效果比较。
