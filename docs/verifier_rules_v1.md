# D 的记忆规则、兜底与集成说明

## 选择流程

候选命令 → A 的规范化 → 去重 → 当前可执行列表过滤 → R1–R5 等权扣分 → 扣分最少者。每条规则每个候选最多扣 1 分，同分按原候选顺序。规则是软评分，扣分不会把命令直接禁用；即使唯一可执行候选被扣分，也仍选择它。

`select_action` 接收 C/D `memory-v1` 与 `TaskSpec`。A 的 env.py、命令语法、任务 ID、步数统计均未修改。

## R1–R5

| 规则 | 扣分条件 | 应当放行的情况 |
|---|---|---|
| R1 目标相关 | 拿非目标类型；把目标放到错误容器类型；两物体放入不同实例或取回已放好的第一个 | pen/pencil 用完整类型比较；第二个放到第一容器正确；同柜内尚未放置完成的第二个仍可拿 |
| R2 冗余搜索 | 寻找阶段 go to 一个看过内部、内容中无目标、之后未放入物体、当前记忆也没有目标的容器 | 只到达但未打开；后来发生过放入；有目标的已知位置；手持目标去交付/处理 |
| R3 冗余处理 | 对已知 clean/hot/cool 的目标重复相同加工 | states 未写明不是已完成；相反温度不是同一状态 |
| R4 循环 | 重复上一动作；连续 look/inventory/examine；五步内同一命令且整个间隔无记忆进展 | 中间实际改变过持物/物体位置与状态/搜索内容；只刷新时间戳不算进展 |
| R5 步骤顺序 | 拿着目标且加工尚待完成，却去最终容器或提前放置 | 空手寻找阶段；最终容器恰好就是必需加工设备时可以先前往；已确认加工完成 |

R4 的进度快照比草案更保守：包含物体位置、已知内容和开关状态，防止真实放置/开柜进展被误当成循环；不包含 at 和时间戳。五步回访分支检查整个间隔，不仅比较首尾（中间进展后又回到原样时也不因此扣分）。“紧接着重复上一命令”和“连续纯观察”是另外两个独立触发条件，不使用这一进度豁免。

R5 中有明确相反温度时，会覆盖过时的加工 done 标记。未知状态与缺少对应子目标时不凭空断言加工未完成，因此 C 应提供完整的初始子目标。

每次扣分输出 rule、reason、evidence（路径/值）和 in_view。路径使用 JSON Pointer 风格，例如 `/memory/objects/mug 1/states`。B 可传 visible_paths，表示提示中完整包含的字段路径；只有全部对象都可见时才能传 `/memory/objects`，不能把截断后的部分当成全量。未提供可见范围时 in_view=null，不假设可见或不可见。task 是共同任务/Plan 区，视为可见。

## 兜底 F0–F5

候选全部不可执行时，第一次返回 `needs_regeneration` 和 command=null。调用方只重生成一次，用 regeneration_attempt=1 传回；仍无可执行候选才进入下列兜底。格式错误走 B 的格式修复流程，不与重生成混为一类。

| 顺序 | 动作选择 |
|---|---|
| F0 | 直接推进：拿目标（排除已放好的第一个）、做需要的加工、完成正确放置、持目标使用指定类型灯 |
| F1 | 手持目标，去下一步需要的设备/目的容器；灯任务使用记忆里的灯位置 |
| F2 | 未持目标，去已知的尚未完成目标物体位置 |
| F3 | 打开当前可执行列表里尚未看过内部的容器；允许同一处多个抽屉 |
| F4 | 按初始观测顺序探索尚未搜索的容器 |
| F5 | 选最近五步没出现的 go to；没有合适导航则 look |

F1/F2 对已经可达、但关着的必要容器也允许 open。这是对草案的明确补全，例如杯子已知在重新关上的 cabinet 1 中，直接打开比忽略它继续探索合理。F5 当所有可执行导航都刚走过时也选择 look。若 look 本身也不可执行，返回 command=null，不捏造命令。F0 同层按环境列表顺序；F1–F5 尽量按 initial_receptacles 顺序，列表中新出现的位置再按环境顺序追加。

所有兜底选择最后都必须来自当步可执行列表。first_candidate_admissible 与 changed_from_first 相对本次输入候选池的第一个；重生成前后两个池应由 runner 分别记录。

## 不一致指标与异常绑定

每步输出 holding/location/open 三项不一致指标，最多各计一次。它们只反映“记忆与当步列表是否冲突”，不是 facts 真值，也不会额外否决动作。初始 middle of room 或未知位置不检查 examine。

memory_warnings 会标记错误类型的放置 instance、缺失的完成绑定和互相矛盾的完成位置。错误实体类型（如把 toiletpaper 1 当目的容器）不用于绑定，以避免错罚；格式正确但实际记错的 cabinet 2 仍可能导致错误评分，需要后续离线评估，不能宣称规则天然无误罚。

## A/B 调用示例

```python
decision = select_action(
    candidates, state["admissible_commands"], task_spec, memory,
    history=history,
    initial_receptacles=initial_receptacles,  # 由可见初始观测提取，保持顺序
    regeneration_attempt=0,
)
if decision["regeneration_requested"]:
    # B 调用一次生成器，保留这次 API 的用途、费用及原始回复。
    candidates2 = regenerate_with_filter_reasons(decision["audit"])
    decision = select_action(
        candidates2, state["admissible_commands"], task_spec, memory,
        history=history, initial_receptacles=initial_receptacles,
        regeneration_attempt=1,
    )
# selected/fallback 且 command 非空才交给 env.step。
# format_error 交给 B；no_admissible_commands 检查是否结束。
# no_safe_fallback 作为明确运行异常处理，不把 None 发给环境。
```

以上 regenerate_with_filter_reasons 是 B 待接入的调用点，不是本包提供的函数。D 不主动调用 API。`enabled_rules=()` 关闭五条软评分，保留相同过滤、重生成请求和兜底，供只过滤的消融；按编号启停规则用于后续闸门，不改变权重。

## 验证与边界

```bash
python -m unittest discover -s tests -v
python scripts/demo_memory_rules.py
```

覆盖各规则正例、免罚例、两物体绑定、温度变化、六级兜底、重生成边界、字段类型、可见性及原有 A 接口。另有两条观察标注回归，参考 ReAct 的 `react_clean_0` 和 `react_cool_0`，共 16 个动作，检查每一步无软罚。旧 put 命令改成当前 move；记忆由测试人工标注，不是 C 更新器，不是 TextWorld 实机重放，不据此声称游戏成功。

来源：[ReAct 官方示例](https://github.com/ysymyth/ReAct/blob/master/prompts/alfworld_3prompts.json)。测试仅保留动作和必要观察事实，没有复制模型 thought。

当前实现不包含 C 的记忆更新器、A/B 的实际 API 循环、离线 facts 重放或误罚率统计。后续联调需要 C 的真实更新样例；规则是否正式启用仍需训练任务上的误罚评估。
