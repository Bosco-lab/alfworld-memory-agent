# 给 A、E：B 的正式论文材料交付

2026-12-08｜孟伟韬（成员 B）

**E 统稿请从 [B 的英文正文和图注](B_sections.md) 开始。** 方法段介绍上下文构造与提示词；RQ1 段报告预定的宽档比较和宽至紧的配对交互；末段可用于局限性、安全与结论。宽档 SR@30：M4 比 M2 低 10.95 个百分点；预算收紧后，两组差距变化 +0.36 个百分点（95% 未校正区间 −6.20 至 +6.57，Holm p=1.00）。这不足以证明二者对压缩同样敏感。

| 收件人和用途 | 交付文件 | 使用口径 |
|---|---|---|
| E · RQ1 与图 2 | [PNG](Figure_2.png)、[SVG](Figure_2.svg)、[PDF](Figure_2.pdf)、[配对预算效应](budget_effects.csv)、[上下文统计](context_by_condition_repeat.csv)、[主检验](table2_primary_SR30.csv) | M4−M2 比较 274 个 seen+unseen 配对任务；跨档 M4−M3 曲线仅用 134 个 unseen 任务。SR@30 为主终点。 |
| A、E · 图 4 与成本分析 | [PNG](Figure_4.png)、[SVG](Figure_4.svg)、[PDF](Figure_4.pdf)、[中档数据](table1_main_mid_r0.csv)、[英文图注](B_sections.md) | 每组 274 个 repeat-0 任务；横轴为每局名义费用。全批 4,360 局平台实付 157.85 元（必做 127.20 元、复跑 30.65 元），已完成对账。 |
| E · 附录与相关工作 | [附录 A：冻结提示词](Appendix_A_prompts.md)、[附录 D：调参](Appendix_D_tuning.md)、[三篇记忆文献要点](Memory_literature.md) | 开发集提示选择与正式比较分开；公共 p3 与记忆更新器 memory-p3 分别登记。 |
| A、E · 来源与复现 | [材料索引](交付索引.md) | 图稿复用 E 的正式统计产物；索引链接到绘图实现、统计目录和正式运行 Release。 |

E 可直接将正文、图注和附录并入主稿，按全篇统一编号与引用；A 可直接采用图 4 及其费用口径。
