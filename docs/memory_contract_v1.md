# C/D 记忆接口 memory-v1

这是 C/D 已实现并完成本机联调的接口版本。2026-11-24 已完成 p1 四组联调及 p2 两组复测；当前使用 [memory-p3 搜索反馈说明](memory_operations_p3.md)。A 的 env.py、task_id、gamefile 和原日志字段保持原样。v7 用作设计参考，本文件明确实际代码采用的字段。

## 给 C 的对接说明

请让规则更新器 M5 和 LLM 更新器 M4 产出同一种 `memory-v1` 字典。D 只读取它，不修改它。先使用 `agent.memory_contract.validate_memory(memory)` 检查格式，再把反馈更新后的记忆交给下一步决策。

可直接查看三个完整样例：

- `examples/memory/clean_before_processing.json`：手持杯子，清洗未完成。
- `examples/memory/two_objects_after_first_place.json`：第一个厕纸已放入 cabinet 1，第二个也必须放那里。
- `examples/memory/search_after_new_placement.json`：看过柜子后又有放入行为，不能直接当成重复搜索。

样例外层是 `{source, task, memory}`，更新器只维护 `memory`。它们是手工构造的接口样例，不是模型运行结果。旧的无版本 first_placement 草稿不能直接传给新接口。

## 1. 顶层字段

| 字段 | 类型 | 语义 |
|---|---|---|
| schema_version | string | 固定为 `memory-v1` |
| at | string / null | 最后确认的位置，例如 `cabinet 1`；初始为 `middle of room`，未知可为 null |
| holding | string / null | 手持物体的完整实例名；null 表示记忆认为当前空手 |
| objects | object | 键为物体实例名，值为位置、状态和来源记录 |
| searched | array | 每个容器至多一条记录；首次加入后保持顺序、原位更新 |
| subgoals | array | 有顺序的子目标，含机器可读 kind 和已绑定实例 |
| failures | array | 条件性失败记录；验证器不会把它作为永久禁用动作列表 |

所有实例名使用环境给出的英文小写名称加编号，例如 `mug 1`。类型是去掉末尾编号后的完整词：`pen` 与 `pencil` 不相同。对象位置为 `hand` 表示在手中，null 表示未知；不要再使用 inventory/in_hand 等其他拼写。

## 2. objects 的值

```json
{
  "location": "hand",
  "states": ["clean"],
  "last_seen": 8,
  "source": "feedback"
}
```

- `location`：容器实例、`hand` 或 null。
- `states`：当前确认的正向状态列表，允许 `clean`、`hot`、`cool`、`on`；空数组表示未写明状态，不能解释为已证实脏/常温/关闭。
- `hot` 与 `cool` 不能同时存在。成功冷却后删除 hot、加入 cool；成功加热反之。
- `last_seen`：最后一次从可见反馈确认该条信息的环境步数，初始观测为 0。
- `source`：`initial_observation` 或 `feedback`。不得从游戏文件或 facts 提取记忆内容。

## 3. searched 条目

```json
{
  "location": "cabinet 1",
  "step": 7,
  "observed_inside": true,
  "opened": true,
  "found": ["toiletpaper 1"],
  "last_placed_step": 8
}
```

- `step`：最近一次完整看到内容的步号；从未看过内部时可记录最近一次到达/外部观察的步号。
- `observed_inside`：是否曾看见内容。到达一个关着的柜子仍为 false；桌面等不需要开门，看到物品列表即可为 true。
- `opened`：已知开为 true、关为 false；不可开关或开关状态未知为 null。关闭不会把 observed_inside 清回 false。
- `found`：最近看到的内容，并应用之后已确认的拿取/放置变化。不能把未观察到的潜在内容补进去。
- **`last_placed_step`**：最近一次成功向该容器放入物体的步号，任何物体都算；从本局开始尚未发生已知放入时为 null。不能每次 go to 都重置为 null。

例子：第 7 步柜子空，第 8 步放入厕纸。保留 step=7，把厕纸加入 found，设置 last_placed_step=8。只有后来再次看到完整内容才刷新 step。即使后来又把该物体取走，last_placed_step 仍保留，R2 会保守地允许再次搜索。

R2 只有在 observed_inside=true、found 没有目标、之后没有放入、objects 也没有目标位于该处时才扣分。旧记录缺少 last_placed_step 时应从此前反馈重建，不能为了通过校验随意填 null。

## 4. subgoals 条目

```json
{
  "id": "place1",
  "kind": "place",
  "name": "put the first toiletpaper in a cabinet",
  "status": "done",
  "object": "toiletpaper 1",
  "instance": "cabinet 1"
}
```

- `id`：稳定且唯一的标识。更新时不重排、不改名。
- **`kind`**：`find`、`take`、`clean`、`heat`、`cool`、`place`、`inspect_light` 之一。D 不通过英文 name 猜子目标类型。
- `name`：给模型看的英文说明。
- `status`：`todo` 或 `done`，按实际成功反馈更新。
- **`object`**：这个子目标绑定的具体物体，尚未知为 null。
- **`instance`**：绑定的容器或工具实例，尚未知为 null。放置子目标中必须是目的容器，不能写成物体名。

两物体任务的关键约定：第一次成功 move 后，第一条 place 的 status=done、object=已放物体、instance=实际容器；第二条 place 的 instance 同步为同一容器。第二个 object 确认前保持 null。D 只用已完成的第一条 place 建立绑定，并只保护确实绑定为已放好的物体，不会保护该容器内所有同类型物体。

处理任务要从初始 Plan 就创建对应的 clean/heat/cool 子目标，初始 todo。成功处理后记录 done 和 object。任务要求的温度被后续相反处理破坏时，应将相应子目标恢复为 todo；D 也会优先识别明确记录的相反温度。

## 5. failures 与格式校验

失败条目为 `{command: string, step: int, condition: string}`。发出命令不代表成功；失败时不能更新物体位置/加工状态或将子目标标记 done。

`validate_memory` 检查必需字段、类型、枚举、重复记录、时间戳及 hot/cool 互斥。允许额外字段。它不检查真实世界状态，也不偷偷纠正“格式正确但记错了”的内容。M4 的候选更新应先作用在副本，校验失败时丢弃更新并计数，不能把不合格式的 memory 交给验证器。

## 6. task 和 history 不属于 C 的可变记忆

`TaskSpec` 是 C 从任务指令解析出的结构，A/B/D 共用：

```python
TaskSpec("pick_clean_then_place_in_recep", "mug", "diningtable")
TaskSpec("look_at_obj_in_light", "vase", lamp_type="desklamp")
```

包含 `task_type`、`object_type`、`receptacle_type`、`lamp_type`；类型字符串没有编号。放置任务的 lamp_type=null；灯任务的 receptacle_type=null。task_type 使用 A 的六类名称，但解析时不能读取任务文件路径。

R4 的最近五步 history 由 A 的循环维护，不要求 C 把完整历史塞进模型记忆。A 在动作前 deepcopy(memory)，执行环境动作并调用 C 更新，然后：

```python
history.append(record_transition(command, before, memory, step))
history = history[-5:]
```

只有实际 env.step 才增加 step；API 格式修复、重生成不增加步数。`record_transition` 返回独立的前后进度快照，不保留易被后续修改的引用。

## 7. 对接时 C 最少需要做什么

1. 导入 TaskSpec/validate_memory，按三个样例产出初始和更新后的记忆。
2. 实现成功 take/move/process 的字段联动，尤其 last_placed_step 与两物体绑定。
3. 用同样的 schema 支持 M4、M5；保留未知、不读取 facts。
4. 给 D 一份真实的“动作前记忆—命令—反馈—动作后记忆”样例，随后做真实更新器联调。

复现接口测试：`python -m unittest discover -s tests -p 'test_memory_rules.py' -v`。
