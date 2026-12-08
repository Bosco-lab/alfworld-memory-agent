# C 正式记忆结果

范围：2454局结构化日志 / 77617动作；75711次有效评分，1906次明确末步跳过。18个原条件与7个同条件seen+unseen聚合不可重复相加。来源与检查见delivery_checks.json。

- aggregate.json：完整条件、8类指标的分子分母、未评估、失败/非法操作及关键错误统计。
- metrics_by_condition.csv：8类指标的长表。
- updates_by_condition.csv：更新失败、含非法条目的更新、操作数与分母状态。
- fact_precision_by_category.csv：六类事实的独立计数。
- export_receipt.json：导出输入散列、完整复算和分片校验结果。
- m3_assessment_summary.json：30个固定样本/90题的评阅统计，含初始化占位的敏感性结果。
- delivery_checks.json：正式来源、范围和回归检查。

说明：null不等于0；M5非法操作率不适用。M4存在未知操作分母时不以已知部分替代整体比例。各事实指标受冻结评分器的字段和公开句式覆盖限制。原始日志、完整回放facts、逐局任务身份和样本内容不在本目录；单独材料包可对照官方Release重算。

正文见../../docs/C_formal_RQ2_20261208.md，方法见../../docs/C_formal_methods_appendix_20261208.md。本轮不改变冻结策略或追加模型请求。
