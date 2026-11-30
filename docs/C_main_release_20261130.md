# C 工程发布：M5修复、v2评分与32局排除登记

日期：2026-11-30。按用户授权，将本地已验收的C修改提交至GitHub main，使用CharAznableKKK账号；本次不继续优化M4，不调用付费API。本文描述本发布提交包含的内容，不是团队正式冻结声明。

## 基线、身份与取用

发布基于 `eabfab0ed6cda1b77e5e9adeae981245863eee01`（含E的PR15），此前README冲突已按保留E候选说明和C32局登记解决。发布准备时再次获取远程main，未发现新增提交。推送前再次核对远端；只允许正常快进推送，不强推。

Git提交身份为 `CharAznableKKK <1559916612@qq.com>`；使用本机Git凭据核对GitHub实际认证账号为 `CharAznableKKK`（ID 98135242），仓库push权限为true。未通过旧krabs-H连接写入，凭据内容不进入仓库或证据文件。

团队拉取后记录实际代码版本，并核对本报告所列源码散列：

~~~bash
git fetch origin main
git log -1 --format='%H %an <%ae> %s' origin/main
git log -1 --format='%H %s' origin/main -- docs/C_main_release_20261130.md
git status --short
sha256sum agent/memory_rules.py analysis/memory_mainline_metrics.py scripts/score_c_mainline.py
~~~

第二条显示远端当前最新提交，第三条定位本报告最新变更，两者可能因后续提交而不同。需在实际运行的检出中验证源码；fetch本身不会更新工作区。有本地修改的成员应先保存修改，避免覆盖。

## 本提交交付范围

| 内容 | 文件／状态 |
|---|---|
| 已验收M5异类型错绑恢复 | `agent/memory_rules.py`、`tests/test_memory_m5_recovery.py`及中文修复报告；40能力例全部通过，恢复范围和局限保留 |
| 独立v2评分工具 | `analysis/memory_mainline_metrics.py`、`scripts/score_c_mainline.py`、对应45项回归与`C_mainline_metrics_20261130.md`；版本`c-memory-metrics-v2`，保留旧评分结果 |
| 反馈诊断及可选p6输入 | `agent/memory_feedback_diagnostics.py`、`agent/memory_input.py`、`agent/memory.py`、`agent/memory_ports.py`及测试；p6不是默认版本 |
| 开发排除登记 | 两份C新增任务清单、`configs/tasks/README.md`与给E交接，五份清单去重并集32局 |
| 分项能力与历史实验复现 | 冻结能力样例、delta草案转换器、隔离候选与测试、历史实验脚本及中文负结果；不注册正式M4，不表示B/D已正式批准草案 |
| 主线验收与M3人工材料准备 | 验收/方法/状态/历史调参说明、`scripts/prepare_c_m3_review.py`及测试；工具不代替人工标签和正式结果 |
| 仓库索引与发布记录 | README保留逐文件或专属目录说明；本报告、README 2.22及CHANGELOG记录本次工程发布 |

未纳入：真实密钥、.env、批量轨迹、隐藏facts、费用原账本、缓存、虚拟环境、数据集及个人学习指南。原始40局规则轨迹与正式数据的实际共享仍需另行对接，不把工具入库当成日志已交付。

## 版本与接口边界

继续采用 `memory-v1` 数据合同、默认 `memory-p3` 和 `memory-render-v1`；M5规则不接入M4。合法但事实错误的M4补丁仍按原合同处理，不能用M5成绩声称M4效果改善。

日志有一项加性扩展：`memory_update.diagnostics.feedback_consistency`，记录只读公开反馈一致性诊断，不修改记忆、不注入决策提示。提交信息注明该字段，A/D/E读取日志时按可选诊断处理；历史缺失不能补造为当场结果。技术来源见 `C_BD_followup_20261129.md`、`C_memory_structure_20261129.md`及回归测试。按README公共接口协作要求，合入信息与字段说明仍需由C在组群同步；本次未自动向组员发送消息。

| 可复核文件 | SHA256 |
|---|---|
| agent/memory_rules.py | 6a0c0ba8cf98a8c4aa1c21185e93604a54bef62983875e5376f58f9422666317 |
| analysis/memory_mainline_metrics.py | c27f8a24029a403ae1095776598ee6f88d6e92b5d564fe38f94d9a938fec49b9 |
| scripts/score_c_mainline.py | c543b1905e0cdaf509226c20a51b9d676394ad23ef8242f48cbb02ca5b472ffd |

## 32局包含什么、E还需做什么

本提交包含：

- `configs/tasks/c_memory_p6_pilot3_train_20261129.txt`：3局，其中2局相对原26局新增。
- `configs/tasks/c_memory_capability4_train_20261129.txt`：另增4局。
- 与原3份清单去重并集32局，具体路径、原文和散列见 [给E的交接](C_to_E_gate_handoff_20261130.md)。

已核对现有60局候选和首轮20局均与32局无交集；7份候选产物SHA及60个实际游戏SHA在同步验收中全部匹配。但 `eval/gate_handoff.py` 和原 `exclusion_audit.json` 仍按26局登记，本次没有代替E改写历史审计或生成器。E需纳入两份C清单、补回归、更新审计与相关SHA，再重新复核。文件入库不表示生成器已自动采用32局。

## 发布前验证

在本次待发布源码上再次运行 `.venv/bin/python -m pytest -q`：**1244项测试及84个子测试通过，零跳过，85.47秒**。禁用dotenv、移除测试子进程中的真实Key环境项，分词资源使用离线缓存。发布范围独立审查通过，未发现需要阻止提交的问题。

本次只更新发布状态文档，运行代码保持此前已验收版本。代码、测试及样例的发布前后散列保留在本地 `/home/char/.cache/alfworld-c-main-publish-20261130`；该目录还保留脱敏账号核对、远端检查、完整回归输出及发布回执。没有因发布重复调用真实模型或重跑历史付费目录；历史累计费用仍为0.9934964元。

## 未完成的正式阶段任务

工程入库不等于全项目验收完成。仍需E接续32局生成器登记，D/E对齐扩展指标与原轨迹访问方式，A/B/E确认拟用配置并完成相应冒烟及闸门，再按v7流程冻结。当前配置每配置5局真实M4冒烟、子目标消融定义与实现、正式RQ2/表3/表5、附录B定稿及M3人工30个局步仍有待办。

已有Cup加热100步失败与delta候选负结果按原来源保留；不推导所有M4/M5都失败，也不因本次工程发布宣称模型效果改善。后续清单见 [C主线状态](C_mainline_status_20261130.md)。
