# M4 记忆操作说明：memory-p2

历史版本说明：下文记录 p2 修改时的状态。其后真实复测已完成：M4-V 49 步成功，M4-SC 75 步失败。
原日志在 logs/cd_spoon_m4_p2_s75；当前版本见 [memory_operations_p3.md](memory_operations_p3.md)。

2026-11-24：参考个人项目 `household-agent/agent/structured_memory.py` 的
`build_memory_messages`、`apply_ops` 和状态证据约定，针对小组 p1 联调发现的问题完善说明。
接口仍为 `memory-v1`，补丁执行器和 M5 更新规则没有改变。p2 尚未经过真实模型复测。

## 与个人版本的对应关系

| 项目 | 个人实验 | 当前小组版本 |
|---|---|---|
| 外层字段 | `ops` | `operations` |
| 路径 | `searched.0.opened` | `/searched/0/opened`，JSON Pointer |
| 值 | `value_json` 字符串，需再次解析 | `value` 原生 JSON 值 |
| 删除列表值 | 按指定 value 删除 | 按路径中的列表索引删除，省略 value |
| 整个 searched 替换 | 通过整体校验时可接受 | 禁止；新增 append，已有记录原位更新 |
| 冷却状态 | `cold` | `cool` |
| 子目标 | name/status/instance | id/kind/name/status/object/instance |
| 清洗任务子目标 | find / clean / place | find / take / clean / place |
| 搜索记录 | 无 last_placed_step | 必须保留 last_placed_step |

因此复用的是说明方式和证据原则，不能把旧操作格式、字段或目标索引直接复制过来。
个人版的 `update_progress` 属于 M5 规则更新器；没有把它接入小组 M4 作自动纠错。

## p2 的改动

1. 明确零基索引与 Plan 编号、实例编号是不同概念。
2. 每次调用附加由完整旧记忆直接枚举的地址表，例如
   `"cabinet 12": "/searched/0"`、`"clean1": {"path": "/subgoals/2", "kind": "clean"}`。
   地址表只提供位置，不引入事实、不修改记忆，也不重定位模型返回的错误路径。
3. 明确禁止整表 set/remove；已有地点只原位更新，不重复 append。
4. 明确 remove 按现存列表索引删除；连续删除要考虑索引移动。
5. 将动作成功、物体状态、子目标完成分开说明。拿起/放下/查看背包不能证明清洗成功。
6. 表面或未知开关状态记为 null；空容器不意味着手中为空或物体不存在。
7. 搜索成功但没找到目标不写入 failures；失败记录使用当前实际命令。
8. 成功、截断、格式错误或暂时调用失败的更新结果都记录 prompt_version。

## 合法操作示例

假设当前记忆中 cabinet 7 位于 searched 的第 0 项，第 4 步打开后看到空内容：

```json
{"operations":[
  {"op":"set","path":"/searched/0/opened","value":true},
  {"op":"set","path":"/searched/0/observed_inside","value":true},
  {"op":"set","path":"/searched/0/found","value":[]},
  {"op":"set","path":"/searched/0/step","value":4}
]}
```

保留此前的 last_placed_step。不能由 `cabinet 7` 推导 `/searched/7`。
如果 cabinet 7 从未出现，则 append 一条完整搜索记录，不能对不存在的索引 set。

如果 `/searched/0/found` 当前为 `["plate 2", "mug 7"]`，移除 mug 7 可以写：

```json
{"operations":[{"op":"remove","path":"/searched/0/found/1"}]}
```

也可以将这个 found 字段 set 为 `["plate 2"]`。这属于局部字段更新，不是整表替换。
新物体必须先用 `/objects/mug 7` 创建完整记录，才可编辑其子字段。

## 清洗的证据边界

可见反馈 `You pick up the mug 7 from the countertop 4.` 只支持拿取及其相关位置变化：
holding=mug 7，location=hand，从 found 移除，更新 find/take。
如果此前 states=[]、clean1=todo，就继续保留；不能从任务中“clean mug”的措辞推断已经清洗。

只有反馈确认目标处理成功，才更新对应状态和处理子目标。例如反馈
`You clean the mug 7 using the sinkbasin 2.` 支持 states 含 clean、clean1=done、object=mug 7、instance=sinkbasin 2。
放置子目标要同时满足正确目标、目的地和所需处理状态；取回已放物体时恢复其 place 为 todo。

以上由模型根据提示词生成操作。Python 仍只做结构校验，格式正确但记错的内容不会被 M5 或离线 facts 改正。
这些错误应在评估中记录。p1 中 SC 的 clean 子目标错误已由独立离线子目标核查发现；原 memory_accuracy 未覆盖它。

## 测试、成本与复测

新增测试验证地址映射、提示词 JSON 示例可执行、个人/小组 remove 差别、take/clean 操作序列、
单次调用和错误保留边界。测试使用指定响应，不证明真实模型已经学会遵守说明。

p2 说明和地址表增加输入 token。每个非终步仍只有一次 memory_update 调用，
输出上限保持 B 的 1024 tokens，SC 仍只在三次动作采样之后更新一次记忆。
M3 摘要、M5 规则、V、SC、环境以及历史日志均保持原版本行为。

真实复测用准备好的 `configs/cd_spoon_m4_p2_s75.yaml`，只跑受影响的 M4-V、M4-SC，
每局最多 75 步、原 1 元预算暂停阈值。它使用新 config_id 和日志目录，避免复用 p1 完成记录。
本次修改没有运行该付费复测。之后若继续改提示词，也要新建版本与运行目录。

所有例子都是说明用实例，不含勺子场景的隐藏位置、答案或专家轨迹。
