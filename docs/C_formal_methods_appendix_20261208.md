# C 正式结构化记忆方法与附录 B

日期：2026-12-08。本文根据当前主线和冻结源码编写，供 E 整理论文方法节与附录 B。正式分项结果与固定样本评阅见对应结果报告；本文件集中说明方法和字段。

## 1. 来源、版本及适用范围

| 项目 | 正式采用值或来源 |
|---|---|
| 正式发布 | `formal-freeze-v3-r2-20261203`，标签提交 `9302dd0` |
| 本次源码核对基点 | `6895003d4c678258d5f9dd6d56ae4fcb1d8c95c7` |
| 冻结清单 | [configs/verifier_final_v3_r2.json](../configs/verifier_final_v3_r2.json)，本次 51 个受保护文件 SHA256 均匹配 |
| 冻结清单自身 SHA256 | `59c0ef6cd9f447517fdc49356367b8711eeb321d5bf60eaa4970f5a2dd223ab8` |
| 数据合同 | `memory-v1` |
| 公共提示 / M4 更新提示 | `p3` / `memory-p3`，两者独立编号 |
| 决策记忆渲染 | `memory-render-v1`，正式结构化组使用 JSON |
| 模型 | `qwen3.5-flash-2026-02-23`，`enable_thinking=False` |
| 环境动作上限 | 每局 100 步；环境成功仍以 ALFWorld 返回值为准 |
| 正式决策记忆预算 | 中档 1700、紧档 376 token；宽档 `null`，不施加本部分预算上限 |
| C 主线离线评分 | `c-memory-metrics-v2`；与记忆字段、更新提示、渲染版本分别登记 |

正式矩阵见 [configs/formal_4360_s100_20261202.yaml](../configs/formal_4360_s100_20261202.yaml)。全矩阵为 4360 局，不等于 C 结构化评分的分母。按配置范围，M4、M5、M4-V、M5-V、M4-SC 及其中预算、重复条件共包含 2454 局结构化日志；实际纳入数量必须在读取原始日志、核对元数据与精确回放后报告。M1/M2/M3 不直接送入结构化评分器。

`memory-p4/p5/p6`、`memory-render-v2` 与 `fact_delta/goal_delta` 属于开发探索，不是正式运行的更新合同。保留它们的代码和负结果有助于复现，但不能称为正式版本替换。历史开发用 300 token 和单步探针不进入正式表格分母。

## 2. 可直接用于论文的方法说明

### 2.1 任务解析与共享初始化

C 从公开任务指令构造只读 `TaskSpec`，字段为 `task_type`、`object_type`、`receptacle_type` 和 `lamp_type`；不通过游戏路径或隐藏事实推断在线任务。类型采用精确小写名，具体实例采用环境给出的名称加编号，例如 `cup 1`；`cup` 与 `mug` 是不同类型。游戏路径只用于离线核验任务类型及绑定来源。

六类任务分别为普通放置、灯下观察、清洗后放置、加热后放置、冷却后放置、双物体放置。`build_plan` 初始化的子目标顺序如下，所有初始状态均为 `todo`，尚未知的对象、工具和容器实例均为 `null`。

| 任务类型 | 每个物体的子目标序列 |
|---|---|
| `pick_and_place_simple` | `find → take → place` |
| `look_at_obj_in_light` | `find → take → inspect_light` |
| `pick_clean_then_place_in_recep` | `find → take → clean → place` |
| `pick_heat_then_place_in_recep` | `find → take → heat → place` |
| `pick_cool_then_place_in_recep` | `find → take → cool → place` |
| `pick_two_obj_and_place` | 依次初始化 `find1/take1/place1` 与 `find2/take2/place2` |

灯类型从任务指令提取；灯任务的 `receptacle_type=null`，其他任务的 `lamp_type=null`。Plan 行是各组共享输入，位于被裁剪的记忆部分之外。M4/M5 使用相同的初始结构及公开初始观察解析，初始化不调用模型。M4 共享初始化不进入 M5 的已有异类型污染恢复分支。

### 2.2 完整记忆与更新方式

记忆将当前位置、手持物、物体事实、搜索历史、子目标和条件性失败记录分开存储。事实内容与目标进度也分开：看到或拿到某个物体，不能单凭格式约束证明它满足任务目标；标记某次加工为完成，也不保证目标类型和具体实例绑定正确。

M5 使用规则解析公开反馈，以确认的成功事件联动物体位置、持有状态、加工状态、搜索内容和子目标。发送命令本身不视为动作成功。关闭容器不会撤销过去看过内部的事实；拿走物体后仍保留该容器最近一次放入时间。成功拿取的实例绑定不会被后续被动观察覆盖；明确换拿另一实例时，相关加工进度根据事件更新。双物体任务要求两个不同实例最终进入同一目的地实例。M5 还会清除与公开任务类型不符的已有子目标绑定；这只是一类污染恢复能力，不代表任意同类型串绑或工具错误均能自动恢复。

M4 在每个应更新的动作后，通过一次逻辑记忆更新调用读取任务、Plan、完整旧记忆、由旧记忆派生的路径索引、步号、实际命令和公开反馈，输出 `operations`。完整旧记忆不受决策视图预算裁剪影响。一次逻辑调用不等于一次传输尝试，客户端重试及计费应从调用日志单独核对。M4 不接收游戏事实、专家轨迹或环境可行动作列表作为记忆更新输入，也不使用 M5 规则纠正其语义判断。

M4 补丁按顺序逐条作用于副本。每条操作检查路径、类型、合同、时间戳，合法者保留；非法者独立拒绝，记录操作索引与原因，不连带撤销其他合法条目。解析失败、封套错误、输出截断以及已分类的调用失败均保留原记忆。结构合法但事实错误的内容不由校验器修正，供后续离线评测。接口错误按接口边界报错，不能假装得到有效更新。

### 2.3 预算裁剪与可见性

裁剪只影响决策提示中的记忆文本，不删除持久存储，也不改变下次更新器读取的完整记忆。`memory-render-v1` 首先尝试完整 JSON；超预算时依次考虑手持物与当前位置、手持物记录、首个 `todo` 子目标及其他子目标、目标相关物体、逆序失败记录、按观察步倒序的搜索记录、其余近期物体。各候选以完整字段或完整记录为单位加入，加入后仍不超预算才保留；无法容纳一个记录时仍继续尝试后续候选。

裁剪后的 JSON 是提示视图，不要求继续满足完整 `memory-v1` 的必需字段合同。`visible_paths` 记录相对于完整记忆的原始路径；数组在视图中压缩后仍使用原索引作来源定位。记录可见性不能通过“集合字段存在”直接推断为整个集合全部可见。日志同时保留实际 token 数、是否裁剪、格式、渲染版本及可见路径。

分词使用 `Qwen/Qwen3.5-9B`，提交 `c202236235762e1c871ad0ccb60c8ee5ba337b9a`，`tokenizer.json` SHA256 为 `5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42`。预算针对决策提示第③部分，不是整个请求总 token 上限，也不是 API 账单口径。费用以客户端真实 usage 与既定计价规则为准。

### 2.4 终步与离线评测边界

M4 在环境已终止、获胜或达到 100 步且没有下一次决策时跳过记忆更新，日志显式记录 `diagnostics.skipped=episode_over`。该旧快照不能用该动作后的事实评分；评分器只排除明确登记且符合末步条件的跳过项。M5 在末步仍执行规则更新，所以其有效末步应正常评分。跳过记忆更新不影响环境的成功判定。

离线回放使用原游戏文件和实际动作，核对来源散列及逐步反馈后才提供隐藏事实用于评价。C 的评分结果、诊断和隐藏事实不反馈给在线 Agent。受检内容是各组自身轨迹上的记忆；不能把另一组的记忆质量分数复用给动作已经不同的组。

## 3. RQ2 指标、汇总与结论范围

正式记忆结果应按 `group`、预算、`split`、`repeat_id`、配置与版本区分。跨局汇总采用相同指标原始分子/分母相加后求比值，同时保留受影响局数；不能对每局百分比简单平均，也不能将所有预算和重复混成一个总“记忆准确率”。零分母为 `null`，并报告未评估数和原因。这里评价全轨迹动作后的完整 `memory_after`，不是决策可见视图；字段/步微平均会赋予长局、长期保存事实及持续错误更大权重。正式主终点 `SR@30` 是每任务成功率，窗口和统计单位均不同；E 的成功率显著性不能套用于记忆指标。

| 指标 | 当前评分器的实际含义与限制 |
|---|---|
| 事实精确率 | 对已写入且可由回放投影判断的手持、位置、正状态、开关、已知内容逐项判断；`holding=null` 作为空手声明评分。未知位置及未写出的状态不冒充正确事实 |
| 关键事实召回率 | 限已公开获得、当前仍有效且有可靠投影的目标位置/正状态、手持、位置和明确搜索记录；公开句式解析范围有限，未覆盖片段另列，不能宣称全语义召回 |
| 目标绑定 | 分开报告类型、实例证据、阶段/双物体约束、完成绑定完整性；包含 `todo` 的已声明绑定。`todo` 实例有公开依据，不代表已完成、唯一正确选择或最优选择；`done` 非 `find` 的实例证据还检查历史成功事件。绑定完整性仅评价 `done`，空绑定的 `todo` 不进入该分母 |
| 完成证据正确率 | 单独检查 `done` 所绑定实例的事件证据和历史；找到 Mug 的证据可以成立，但该 Mug 仍可能不符合 Cup 目标。类型正确性与完成证据不能相互抵消。重新拿取撤销放置完成，相反温度加工撤销对应温度完成；`done` 缺必要绑定时完成证据未评估，同时绑定完整性记错 |
| 历史保持错误率 | 在前态正确、公开参照未改变且仍可核验时，检查正状态与搜索记录的 `step/observed_inside/last_placed_step/found` 是否误丢失；不等于任意字段的完整历史保持能力 |
| 更新失败率 | 已登记失败次数 / 应更新次数；按解析、结构封套、截断或调用等原因保留分类。合法空补丁不自动计作整次失败 |
| 非法操作率 | 非法条目数 / 提出操作数；另报含非法条目的更新次数 / 模型更新次数。分母未知时不计算条目率；M5 没有模型补丁，该指标为不适用 |
| 每局关键错误 | 记录预定义事实、召回、绑定或保持检查中的关键错误首次步、出现步数、最长连续步数；检查范围包括部分搜索时间戳、漏记、目标及完成证据问题；结果是出错步并集，不是独立错误事件数，也不包含全部解析失败。这些记录不证明导致后续失败的因果效应 |

权威实现为 [analysis/memory_mainline_metrics.py](../analysis/memory_mainline_metrics.py)，版本 `c-memory-metrics-v2`；旧 `legacy_v1` 结果仅保留历史对照，不与 v2 分母混算。评分实现中保留的未评估状态不能自动改成错误，也不能默认为正确。

RQ2/Table 3 可将同条件任务表现、成本和以上记忆分项指标并列。M4 对 M5 比较模型与规则维护方式下的系统差异；即使两者记忆质量与成功率同时变化，也不能只凭组间差异证明全部成功变化由准确率造成。M4 对 M3 比较结构化表示与维护方式的组合，不能缩写为纯粹的“JSON 对自然语言”实验。显著性、置信区间及多重比较使用 E 已冻结的统计口径，不根据 C 新看到的分项结果临时改变主要终点。

M3 固定抽取 30 个“局、步”样本，分别回答手持物、目标位置、目标状态三个问题。材料按决策前摘要与动作前参考对齐；逐题答案、判断和依据另表保存。小样本问题级计数与全量结构化字段级分母不同，应并列解释而非合并为同一个分数。原工具和协议见 [C_M3_review_20261130.md](C_M3_review_20261130.md)，本次评阅结果、初始化占位和敏感性统计见 [RQ2 报告](C_formal_RQ2_20261208.md)。

## 附录 B.1 完整存储格式

`validate_memory` 校验结构和枚举，允许扩展字段，不验证真实事实。顶层和记录必需字段如下。

| 路径 | 类型、取值及含义 |
|---|---|
| `schema_version` | 固定字符串 `memory-v1` |
| `at` | 位置实例、初始 `middle of room` 或未知 `null` |
| `holding` | 手持物实例；`null` 明确表示记忆认为空手 |
| `objects` | 以完整物体实例名为键的对象映射 |
| `objects.<实例>.location` | 容器实例、`hand` 或未知 `null` |
| `objects.<实例>.states` | 无重复的 `clean/hot/cool/on` 正状态列表；`hot` 与 `cool` 互斥；空列表不是已知脏、常温或关闭 |
| `objects.<实例>.last_seen` | 最近确认该条信息的非负整数步号，初始观察为 0 |
| `objects.<实例>.source` | `initial_observation` 或 `feedback` |
| `searched` | 每个容器至多一条记录，原位更新而非反复追加 |
| `searched[].location` | 容器实例 |
| `searched[].step` | 最近完整看到内容的步；从未看过内部时可记到达或外部观察步 |
| `searched[].observed_inside` | 是否曾看到内部/表面完整内容；关闭后不清零 |
| `searched[].opened` | `true/false/null`；`null` 兼容不可开关或未知 |
| `searched[].found` | 最近观察的内容，加上后来已确认拿取/放置的变化，不补未见物体 |
| `searched[].last_placed_step` | 最近成功放入任意物体的步；无已知放入为 `null`，后来拿走也保留 |
| `subgoals` | 顺序固定、`id` 唯一的子目标列表 |
| `subgoals[].id/kind/name` | 稳定标识、机器类型、模型可读描述；类型为 `find/take/clean/heat/cool/place/inspect_light` |
| `subgoals[].status` | `todo/done`，不能根据发出命令直接判 `done` |
| `subgoals[].object` | 已绑定物体实例或未知 `null`；类型名 `cup` 不能代替 `cup 1` |
| `subgoals[].instance` | 工具/目的地实例或未知 `null`；放置目标必须绑定目的容器 |
| `failures[]` | `{command, step, condition}`，条件性失败记录，不是永久禁用动作列表 |

双物体首次成功放置后，第一条 `place` 记录已放物体和目的地，第二条 `place.instance` 同步绑定相同目的地；第二个物体未确认前不猜填。加工目标的完成应对应绑定实例；相反温度加工会使原温度目标不再完成。

以下 JSON 直接取自仓库 [clean_before_processing.json](../examples/memory/clean_before_processing.json) 的 `memory` 字段。它是人工构造并通过合同校验的接口例子，表达“已拿到 Mug，清洗尚未完成”，不是正式实验的成功轨迹。外层 `source/task/memory` 测试封套不属于可变记忆。

```json
{
  "schema_version": "memory-v1",
  "at": "countertop 1",
  "holding": "mug 1",
  "objects": {
    "mug 1": {
      "location": "hand",
      "states": [],
      "last_seen": 4,
      "source": "feedback"
    }
  },
  "searched": [
    {
      "location": "countertop 1",
      "step": 3,
      "observed_inside": true,
      "opened": null,
      "found": [],
      "last_placed_step": null
    }
  ],
  "subgoals": [
    {
      "id": "find1",
      "kind": "find",
      "name": "find a mug",
      "status": "done",
      "object": "mug 1",
      "instance": null
    },
    {
      "id": "take1",
      "kind": "take",
      "name": "take the mug",
      "status": "done",
      "object": "mug 1",
      "instance": null
    },
    {
      "id": "clean1",
      "kind": "clean",
      "name": "clean the mug",
      "status": "todo",
      "object": "mug 1",
      "instance": null
    },
    {
      "id": "place1",
      "kind": "place",
      "name": "put it on a diningtable",
      "status": "todo",
      "object": "mug 1",
      "instance": null
    }
  ],
  "failures": []
}
```

## 附录 B.2 M4 操作封套

正式响应根对象只含 `operations` 列表。示例仅演示字段操作，不表示获得了任何真实环境证据：

```json
{"operations":[{"op":"set","path":"/holding","value":null}]}
```

- `set` 需要 `value`；写入已有字段，或以完整记录建立 `/objects/<实例>`。
- `append` 需要 `value`；只追加到列表，例如完整搜索/失败记录或状态列表条目，结果仍须满足合同。
- `remove` 不允许 `value`；通过已存在的路径删除可删除条目。不能删除合同必需字段。
- 路径为非根 JSON Pointer，数组位置必须当前存在；转义遵循 `~0/~1`。前一条成功操作会改变后一条看到的列表位置。
- `schema_version` 不可写；`at/holding` 只能整体 `set`；完整 `objects/searched/failures` 集合不能替换或删除。
- 子目标只能逐字段 `set status/object/instance`，不得新增、重排、删除或重写 `id/kind/name`。
- 每个候选操作后验证完整结构；时间戳不得晚于当前环境步。拒绝列表保留原序号、原操作与原因。

实现见 [agent/memory_patch.py](../agent/memory_patch.py)。结构校验不以 Cup/Mug 等任务语义自动过滤 M4 的合法错误信念。开发的 `fact_delta/goal_delta` 封套没有取代这里的正式 `operations`。

## 附录 B.3 JSON 与自然语言模板

JSON 使用紧凑序列化，字段语义以 B.1 为准。下方英文是仓库 `_nl` 对上述同一未裁剪记忆生成的实际模板文本；说明文字统一中文，运行模板保持源码原文以便复现。

```text
Memory schema version is memory-v1.
Held object is "mug 1" (null means empty hands).
Agent location is "countertop 1".
Object mug 1: location is "hand"; states are []; last observed at step 4; source is feedback.
Receptacle countertop 1: content observation step is 3; interior observed is true; opened is null; known contents are []; last placement step is null.
Subgoal find1: kind is find; description is "find a mug"; status is done; object is "mug 1"; destination/tool is null.
Subgoal take1: kind is take; description is "take the mug"; status is done; object is "mug 1"; destination/tool is null.
Subgoal clean1: kind is clean; description is "clean the mug"; status is todo; object is "mug 1"; destination/tool is null.
Subgoal place1: kind is place; description is "put it on a diningtable"; status is todo; object is "mug 1"; destination/tool is null.
No failures records are stored.
```

模板逐条表达 `holding/at/objects/searched/subgoals/failures`，并保留核心字段中的 `null` 与空列表。NL 模板只表达约定核心字段；不能声称自动表达任意扩展字段，`visible_paths` 需据实际文本记录。NL 与 JSON 独立按同一 token 预算选取记录，可能保留不同内容。

原方案提出的同一未裁剪样例 NL/JSON token 比值 0.8–1.25 是呈现验收要求，不是正式任务效果。本附录样例在上述锁定分词器下，实际紧凑 JSON 为 214 token、NL 为 242 token，比值约 1.131；这是一个固定接口样例的实测，不能代表全部正式轨迹。当前正式矩阵未运行 M4-NL/M5-NL，因此本文不报告纯呈现格式的成功率结论。完整模板实现见 [agent/memory_render.py](../agent/memory_render.py)。

## 附录 B.4 未运行条件与披露

本次正式矩阵没有 NL 对照、去搜索记录或去子目标跟踪两项记忆消融，因此不能将这些条件写成已完成的正式实验，也不能填造表 5 的记忆消融结果。原方案共有 Plan 行不受这些拟议消融影响。

当前渲染器只支持 `searched` 与 `failures` 两种提示视图省略；它们不删除内部存储、不停止更新。`subgoals` 省略尚未作为此冻结版本接口实现，去 `failures` 也不能替代原定的去子目标跟踪。后续若恢复这些研究条件，应由团队独立约定范围与实验版本；本交付不更改冻结代码或启动新付费实验。

工程回归、开发能力集、专家/随机反馈覆盖与正式任务表现属于不同证据。开发记录可用于解释 Cup/Mug 语义错绑、漏记、非法补丁等失败机制，但不能拿旧探针通过率代替正式 RQ2 分项结果。本交付提供冻结日志离线复算、固定样本逐项评阅与论文材料，不继续调优 M4。

## 复核入口

- [任务解析](../agent/plan.py)、[完整字段合同](../agent/memory_contract.py)、[原 C/D 合同说明](memory_contract_v1.md)。
- [更新器](../agent/memory.py)、[M5 规则](../agent/memory_rules.py)、[接口与诊断边界](../agent/memory_ports.py)、[动作与末步链路](../agent/memory_loop.py)。
- [预算与分词](../agent/context.py)、[视图与模板](../agent/memory_render.py)、[主线指标](../analysis/memory_mainline_metrics.py)、[评分入口](../scripts/score_c_mainline.py)。

本文件只新增中文说明，未修改冻结代码、正式日志或既有文档；正式数值与样本评阅结果见对应结果报告。
