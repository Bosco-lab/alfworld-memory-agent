# C 主线记忆评分 v2 口径与复算说明

日期：2026-11-30

本工具补充原记忆评分未覆盖的todo绑定、公开信息召回、搜索历史保持和更新分母。版本为`c-memory-metrics-v2`，仅读取已有日志和离线回放，不调用模型，不改变memory-v1、M4、M5或旧评分器。输出是离线诊断材料，不自动认证正式实验，也不能用单步指标推导整局成功率。

## 文件和入口

- `analysis/memory_mainline_metrics.py`：公开证据账本、分项评分及按原始计数汇总。
- `scripts/score_c_mainline.py`：先精确重放，再调用评分，保存输入/代码/游戏文件SHA256及回放报告。
- `tests/test_memory_mainline_metrics.py`：人工独立前态与回放前缀测试，不用M5生成预期答案。
- 原`analysis/memory_accuracy.py`及`scripts/score_memory_logs.py`保持原样。

```bash
PYTHON_DOTENV_DISABLED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
.venv/bin/python scripts/score_c_mainline.py \
  日志1.jsonl 日志2.jsonl \
  --data-dir /home/char/alfworld_data \
  --output /home/char/.cache/新的评分报告.json
```

入口只接受`loop-memory-v1`。旧`validate_c_memory.py`导出的`.memory.jsonl`没有显式`memory_update`失败字段，不能猜测为成功后混入更新失败率；那类轨迹仍按原验证报告独立交付。输出必须是新路径，不能覆盖日志或旧报告；重复输入路径或run_key会拒绝。解析拒绝JSON重复键及NaN等非JSON值。每局核对回放状态、命令、反馈、初始观察、连续真值与记忆链；不匹配时不产出成绩。

报告包含逐局结果、按`config_id`分组的微平均及全输入审计汇总。全输入汇总可能含多个实验组，只用于数据盘点，不能代替配对比较。模型与渲染版本取自日志诊断，缺失会保留为缺失，不猜测版本。

## 公开证据和真值的边界

新召回分母来自独立的有限公开句式证据账本，不从待评分memory或M5输出反推答案。支持初始环视、到达、开关、完整物品列表、成功拿取/放置、明确清洗加热冷却和灯开关/单一状态句。初始标准房间描述按ALFWorld重置协议记录空手。失败命令回显或任意含实例名的未知句子不算已观察证据。

公开完整列表记作一个集合字段，成功拿取/放置修订已知集合；新放置到没有完整列表的容器只产生单个正向成员证据，不猜剩余内容。已有完整列表时不另计成员证据；后续公开完整列表会替换该容器全部旧的部分成员证据，避免重复扩大分母。物体名字已出现不代表加工状态已公开：隐藏facts中的hot不会自动加入召回分母。

每条证据保留种类、实例、字段、预期值、来源步和原句。尚不支持的句子列于`public_evidence_coverage.unsupported_fragments`，所以这不是“所有ALFWorld反馈都已覆盖”的通用召回。旧证据与当前回放投影不一致，或者投影缺失时，本条召回记未评估；不能悄悄认定模型错误。

离线facts仅核对物理位置、手持、开关和状态，不进入在线提示。当前D的投影不包含可移动容器内部的全部关系，因此`bowl/box/cup/mug/plate/pan/pot`内部位置不作为负面证据；缺少对象位置映射也不判错。这个限制应与未评估比例一起报告。新版放置完成证据同样保守：匹配的放置动作确实使对象离手，但缺少可靠位置投影时，实例绑定和完成证据均记未评估，不能仅因投影键存在就判失败。之后重新拿取会撤销放置；若任务要求的加工状态明确未成立，仍按错误计分。这一局部边界只作用于新版指标，不改旧版结果。

## 指标及分母

所有指标都输出`claims/evaluated/correct/incorrect/unevaluated`。`rate=correct/evaluated`；分母为零时是null。分组汇总先相加原始计数再除，不平均各局百分比。

| 字段 | 口径 |
|---|---|
| `fact_precision` | 已声明的位置、正状态、holding、当前位置、opened及found成员与可靠回放投影比较。holding=null明确断言空手；未知对象位置和未声明状态不当作错误。逐项路径保留在checks供进一步分类。 |
| `binding_type` | 所有todo/done中的非空绑定与公开TaskSpec核对类型；find/take未规定工具角色时，不猜instance含义。 |
| `binding_instance` | 已声明绑定的公开实例依据。todo允许未来目标的部分绑定，但已填实例须有公开依据；done还须核对相应历史事件。类型正确却没有实例证据为未评估，不能仅凭同类型得分。 |
| `binding_constraints` | 具有明确阶段id时检查同阶段对象一致；双物体跨阶段不能复用同一实例，两个已声明目的地必须相同。此项与逐绑定类型/实例分开。 |
| `binding_completeness` | done子目标应有的object，以及加工/放置/灯任务所需instance是否非空。todo未填未来字段不强制扣分。 |
| `completion_evidence` | 绑定实例的相关事件是否有证据。与绑定正确性独立：Cup任务错误绑定Mug，但Mug确实被成功拿取，可以出现绑定错误、拿取证据正确；这不表示Cup目标完成。历史take不因后来放下而失效。缺少必要绑定或完整历史时记未评估。 |
| `key_recall` | 已公开且当前仍有可靠参照的目标对象位置/正状态、手持/位置，以及明确搜索字段/成员。初始观察参与；未观察目标不参与。集合字段按一项计数，不能把此分母称为所有原子事实全集。 |
| `history_preservation` | 前态已经正确、公开参照本步未变化且仍有效的正状态，以及搜索step、observed_inside、last_placed_step、found的保留机会。错误数/evaluated另记`error_rate`。前态本来错误后的修正不受罚；未覆盖任意子目标进度保持、扩展字段或未知反馈。 |

`critical_errors`输出首次出错步、受影响步列表、总步数及最长连续出错步数。关键范围包括已确认的目标事实/手持/开关、目标绑定/缺失、召回和所支持的历史保持错误。连续步指连续环境步上存在至少一种关键错误，不表示同一错误实例持续，更不能证明它导致后续动作或整局失败。

## 更新与非法操作

`updates.expected`是实际应执行更新的日志步，失败更新仍计入；失败原因保留原日志字符串供按原因审计。合法空operations不是失败。

- `failure_rate = failed / expected`。
- `updates_with_illegal_rate = 含非法条目的M4更新数 / M4更新数`。
- `illegal_operation_rate = 非法条目数 / 日志明确记录的提出操作数`。只要有M4更新缺少操作分母，整个率为null并报告`unknown_denominator`，不拿部分分母伪造完整率。
- M5不提出模型补丁，操作率为`not_applicable`，不是0%。
- 汇总另列出现失败更新、非法操作及关键错误的局数。结构拒绝和合法但错误的事实分别统计，不混成一个成功率。

只接受最后一条日志的`diagnostics.skipped="episode_over"`，且failed必须为false、非法条目为空、memory_after与memory_before一致。任意其他skip理由、非末步skip或用skip藏失败都会拒绝评分。该旧快照不作动作后评分；实际更新的M5末步正常评分。若原日志没有max_steps字段，工具不能独立证明终步上限数值，只能确认最后记录的显式episode_over和保持合同；上限还须由运行元数据审计确认。

## 旧结果与本次验证

`legacy_v1`分支显式复用原名称抽取和原观察集合：旧召回只累计feedback，旧语义集合另含初始观察；不会把新有限证据账本回写为旧版分母。旧完整truth投影缺失时不计算该分支，报告实际评估步数。正式历史复现仍可直接运行原`scripts/score_memory_logs.py`。

本次45项专项测试全部通过，含先红后绿的todo错绑、投影缺失、Mug动作证据与Cup绑定分离、终步隐藏失败拒绝、历史take、双物体、合法修正、原始计数汇总及CLI禁止覆盖。独立审阅后的新增回归先复现4项失败，再修复完整found重复计数和放置位置投影不足的问题；另验证部分列表正常计数、重新拿取撤销及缺失加工状态不能被投影缺口掩盖。具体日志保存在`~/.cache/alfworld-c-mainline-20261130/metrics-*.log`。全仓库验证与历史真实日志对照由主线验收统一记录，本说明不把专项通过写成模型或正式实验成绩。
