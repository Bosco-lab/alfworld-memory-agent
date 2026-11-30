# M4 记忆操作封套 JSON Schema 草案

状态 `draft-review-only`。本草案供 B/D 离线评审，以 `db5300b` 为基线。它描述模型返回的补丁封套，记忆合同仍为 `memory-v1`。本文不接入生产，不声明服务端支持严格约束。

B 已核实锁定部署 `qwen3.5-flash-2026-02-23` 在非思考模式下接受严格 Schema 请求并返回 HTTP 200，但返回内容违反所提交的 Schema。生产继续使用 `json_object`。每个需要更新记忆的非终步仍只有一次逻辑 `memory_update` 调用，不增加模型修复或第二轮记忆调用。B客户端已有的底层HTTP传输重试按原规则保留；一次逻辑调用可能包含多个请求尝试，须分别记账。

## 生成侧约束

以下离线草案使用 JSON Schema Draft 2020-12。完整 Schema 描述期望模型生成的有效操作数组。路径接受 RFC 6901 分隔符和转义语法，另按现有 `_parts` 拒绝空指针和单独的 `/`。RFC 6901 中后者可表示空键，本项目当前拒绝它。其余合法空段以及 `~0`、`~1` 均保留。路径不枚举对象名或可写范围，正则末尾要求实际到达字符串末尾。

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "M4 memory operations envelope draft-review-only",
  "type": "object",
  "required": ["operations"],
  "additionalProperties": false,
  "properties": {
    "operations": {
      "type": "array",
      "items": { "$ref": "#/$defs/operation" }
    }
  },
  "$defs": {
    "path": {
      "type": "string",
      "minLength": 2,
      "pattern": "^(?:/(?:[^~/]|~[01])*)+(?![\\s\\S])"
    },
    "operation": {
      "oneOf": [
        {
          "type": "object",
          "required": ["op", "path", "value"],
          "additionalProperties": false,
          "properties": {
            "op": { "enum": ["set", "append"] },
            "path": { "$ref": "#/$defs/path" },
            "value": true
          }
        },
        {
          "type": "object",
          "required": ["op", "path"],
          "additionalProperties": false,
          "properties": {
            "op": { "const": "remove" },
            "path": { "$ref": "#/$defs/path" }
          }
        }
      ]
    }
  }
}
```

`set` 和 `append` 要求显式 `value`，允许任意 JSON 值，包括 `null`。`remove` 禁止携带 `value`。封套和操作的 `additionalProperties: false` 仅限制各自的键，`value` 内的记忆记录仍可带扩展字段，核心字段继续由 `validate_memory` 检查。新增对象仍可通过 `set /objects/<实例>` 写入完整记录。扩展字段是否可单独写入由现有补丁逻辑决定。

## 接收侧语义

D 确认按原顺序执行、逐条拒绝非法操作并保留合法操作。接收处理有两层。

1. `ModelMemory.update` 先检查截断、解析和外层封套。封套必须是仅含 `operations` 键的字典，且值为数组。检查失败保留原记忆。截断报 `length`，解析或封套失败报 `invalid_operations_envelope`。空数组合法。
2. 封套通过后，`apply_operations` 在已接受的累计结果上按原索引尝试每条操作，依次检查操作形状、指针、可写范围、容器与索引、动态创建规则、候选记忆合同和时间戳。失败只拒绝当前操作，记录原索引与原因。后续条目可引用此前成功创建的记录。

完整生成 Schema 的整包校验只要遇到一条非法操作就会失败。接收端必须独立验收封套和各个操作，以便保留同一数组中的合法条目。

此草案的静态约束无法判定当前步时间戳、重复 `searched.location`、目标路径是否存在、创建后再编辑能否成功、补丁合成后的字段类型及状态组合是否合法。例如 `hot` 与 `cool` 互斥仍由合同根据候选记录检查。空补丁或漏记事实均可满足结构约束。格式合法的 `cup`／`mug` 错绑保留为 M4 信念，交由离线评估。在线接收不使用 M5、隐藏事实、专家轨迹或任务目标类型进行纠正。

## 兼容用例矩阵

操作示例默认包在 `{"operations":[...]}` 中。每行未说明的原记忆字段均假定符合 `memory-v1`。

| 场景 | 示例或前置条件 | 完整 Schema | 接收预期 |
| --- | --- | --- | --- |
| 空补丁 | `{"operations":[]}` | 通过 | 原记忆保留，零操作 |
| 空手 | `{"op":"set","path":"/holding","value":null}` | 通过 | 设置为空手 |
| 无值或多值 | `set /holding` 缺 `value`，或 `remove /objects/cup 1` 带 `value:null` | 失败 | 各自拒绝 |
| 合法移除 | `{"op":"remove","path":"/objects/cup 1"}`，对象记录已存在 | 通过 | 移除该记录 |
| 未知键或动词 | 操作含 `reason` 或动词为 `replace` | 失败 | 各自拒绝 |
| 无效指针 | `""`、`"/"`、`"holding"` 或含 `~2` | 失败 | 各自拒绝 |
| 合法转义 | `/objects/cup 1/a~1b~0c` 对应扩展字段 `a/b~c` | 通过 | 字段已存在时，可按现有规则更新 |
| 封套失败 | 顶层多 `note`、缺 `operations` 或 `operations` 为对象 | 失败 | 保留原记忆，封套无效 |
| 解析失败或截断 | 无法解析，或截断标记为真 | 不进入验证 | 保留原记忆，报告对应失败原因 |
| 合法夹杂非法 | 先设 `holding` 为 `cup 1`，再提交缺值的 `set /at`，最后设 `at` 为 `table 1` | 失败 | 保留首尾两条，拒绝索引 1 |
| 动态创建和扩展 | 对象起初不存在，先 `set /objects/cup 1` 为带扩展字段的完整记录，再更新 `/objects/cup 1/location` | 通过 | 正序可都成功，逆序第一条被拒绝 |
| 可写范围或索引错误 | `set /schema_version` 或更新不存在的 `/subgoals/9/status` | 通过 | 各自拒绝 |
| 未来步或重复位置 | 更新 `last_seen` 为未来步，或向 `/searched` 追加同位置记录 | 通过 | 各自拒绝 |
| 非法状态组合 | 同一对象的 `states` 设置为 `["hot","cool"]` | 通过 | 拒绝当前操作 |
| 格式合法的错误信念 | Cup 任务中将现有 `/subgoals/0/object` 设为 `mug 1` | 通过 | 保留错误信念，交离线评分 |
| 漏记开关 | 已有开容器反馈，返回空数组或只写入可见物品 | 通过 | 按实际操作更新，事实缺失留待离线识别 |

现有相关回归位于 `tests/test_memory_grounding.py`，包括 `test_p5_keeps_legal_but_false_model_beliefs_without_rule_or_diagnostic_injection` 和 `test_p5_malformed_or_truncated_reply_retains_memory_in_one_call`。矩阵记录评审预期，现有测试结果以实际离线运行记录为准。

## B/D 待确认

- B 确认后续是否有经过返回内容验证的约束能力，以及支持的方言、关键字和配置。若服务只支持方言子集，需分别确认兼容性与实际约束效果。
- D 复核封套失败与逐条拒绝的边界、拒绝索引、逐条执行顺序，以及动态创建、扩展字段和合法错误信念的回放行为。
- B/D 联合确认后续若获准试验生成约束，仍维持逐条接收和一次记忆调用，并作版本隔离。事实正确性与覆盖率继续离线评估。
