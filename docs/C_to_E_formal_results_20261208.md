# 给 E：C 正式记忆结果与表 3 对接（2026-12-08）

本次交付针对同一正式Release的结构化2454局，并提供M3固定30样本的逐项评阅统计。没有重新运行策略、改变主要终点、修改冻结版本或新增API费用。E先前已接收的D进度率及E行为指标不重算、不覆盖。

## 可直接接入的文件

公开结果位于 reports/c_formal_20261208/。aggregate.json保留18个原始条件，pooled_groups仅包含7个同条件seen+unseen合计项。两类是不同视角，不能叠加；中档主表只取group、budget_tokens=1700、repeat_id=0、split=all_available，各组274局。M4宽/紧档与r1/r2单列。

| 文件/路径 | 用途 |
|---|---|
| aggregate.json：groups / pooled_groups | conditions登记实际模型、提示、预算、K、thought、重复、划分、验证器和已核验温度；原始evaluation_role缺失保持null/not_recorded |
| metrics.<kind>.correct/evaluated/unevaluated | numerator/denominator/未评估；8类指标保持原v2名称，不用0替代null |
| updates.failed/expected | 整次失败率；failure_reasons保留原因 |
| updates.updates_with_illegal/model_updates | 含非法条目的模型更新比例 |
| updates.illegal_operations/operations_proposed/operation_rate_status | 非法条目数、已知提出数及分母状态；unknown_denominator不得用已知部分算总体条目率；M5为not_applicable |
| first_error_step_counts / critical_error_steps | 首次关键错误步直方图及错误所在步；不是因果失败标签 |
| metrics_by_condition.csv | 200行指标数据，含18原条件+7派生条件各8类 |
| updates_by_condition.csv | 25行更新统计 |
| fact_precision_by_category.csv | 150行，按手持、当前位置、物体位置、状态、开关、内容六类分解 |
| m3_assessment_summary.json | 30样本/90问题计数、分母和初始化敏感性统计，不能合入结构化指标 |
| delivery_checks.json / export_receipt.json | Release来源、覆盖与校验信息 |

评分器仍为c-memory-metrics-v2；批量入口为c-formal-memory-v1，公开导出为c-formal-report-v1。版本标签与实际源码hash并列，不能只报“最新版本”。正式结构化回放2454/2454局、77617/77617动作匹配；75711步评分，1906末步跳过。原始整批范围4360局不是C结构化评分分母。

## 接表资料与可选复核材料

E接表和统稿先使用本次仓库中的公开汇总、方法、RQ2及本文字段说明。当前剩余事项要求C交正式评分、范围、分子分母、版本、局限及M3抽查汇总，没有要求E把全部评分重新计算一遍；来源关联、条件核对与去重口径仍按E10/E11执行。下述完整材料供需要逐局追溯或独立复算时使用，不把E完成全量复算设为本次接表前提。

可选复核包为 `C_逐局评分与样本材料_20261208_v2.zip`，由C保存在Linux本地并按需另行提供；它不随本次Git提交上传，不能将C本机路径视为E已可访问的共享地址。包内含原始 `scored/aggregate.json`、inputs、逐局索引、2454份逐步评分分片、两份原M3材料及评阅内容。v2补齐旧包遗漏的原始评分aggregate；仓库公开aggregate含派生分层，不能替代该文件。

- 包的SHA256：`277ae70434c1175b26d2c8816067184e0b1b67ab4560794446e7480a7dd11209`。
- 包大小：86,769,946字节；2475个文件项，已通过ZIP完整性检查。
- 原始策略日志沿用已验收的官方Release，不另造日志。逐局索引含run_key、来源SHA、conditions.repeat_id和关键错误首次/持续步。
- 独立导出时应使用本次交付代码和匹配的仓库源码；导出器会核对input_receipt中的源码散列。将解压后的scored目录传给 `--scored-dir`。仅重导汇总无需重新执行模型或环境策略。
- 隐藏facts与轨迹身份只用于离线评测，不进入公开Git结果目录或模型提示。

M3的30个局步由seen/unseen各15组成，snapshot=prompt。逐题内容与结果口径见RQ2；原先具名填写用的review文件保持原样，不由本次汇总工具补写署名或更改其填写状态。接表请使用本次单独的内容评阅汇总；不要把它重命名为具名填写回执。

## 复现

运行环境与数据沿用仓库README。以下均为离线命令，输出目录不得与原日志/数据目录重叠。

~~~bash
export ALFWORLD_DATA="$HOME/alfworld_data"
PYTHON_DOTENV_DISABLED=1 HF_HUB_OFFLINE=1 \
  .venv/bin/python scripts/score_c_formal.py \
  --run-dir "$RUN_DIR" --data-dir "$ALFWORLD_DATA" \
  --out "$HOME/.cache/c_formal_scored" --workers 6

.venv/bin/python scripts/report_c_formal.py \
  --scored-dir "$HOME/.cache/c_formal_scored" --out /new/c_formal_public

.venv/bin/python scripts/summarize_c_m3_assessment.py \
  --packet /private/m3_review/valid_seen/review.json \
  --assessment /private/m3_assessment/valid_seen.json \
  --packet /private/m3_review/valid_unseen/review.json \
  --assessment /private/m3_assessment/valid_unseen.json \
  --output-dir /new/c_m3_summary
~~~

若已完成同一评分目录，批量入口只在源数据、环境和评分源码fingerprint一致时接续；不一致即拒绝，不覆盖旧结果。公开导出和M3汇总使用新目录。建议先核对命令 --help 与包内版本。

## 写作与接表边界

- 各组完整轨迹上的动作后存储评分并非SR@30窗口，也不是裁剪后提示视图准确率；M4跳过末步而M5保留有效末步。
- 高事实精确率不能代替目标绑定；完成证据正确与类型正确独立，缺失绑定还需看完整性与未评估数。
- M3的问题级小样本不能与M4/M5的字段微平均直接做同分母比较；未写明包含目标未发现，不叫漏记率。
- E的P2/P3显著性沿用成功率主终点，不套到C新记忆分项。未对记忆分项追加显著性检验。
- NL与两项原记忆消融未纳入正式矩阵，不恢复新实验，不填造表5结果；去subgoals尚未实现。
- 中文方法、结果与附录分别见C_formal_methods_appendix_20261208.md、C_formal_RQ2_20261208.md。本文件提供可验收交付，不代表E已实际接收或完成接表。
