# C侧B08联合验收结论

日期：2026-11-29

**结论：PR #12 的 B08 离线联合验收合格。** 已从 GitHub 读取 refs/pull/12/head，核实为 `177e8ed9b6cc7709a413388e6be8d6078712031d`。main 基点为 `db5300bb6c9bef7faeafe757c01c98c89b953a87`，包含 E 的评测代码，尚缺此次运行侧修订。差异共五个文件，新增89行、删除15行。未合并或推送。

## C/D 记忆循环与 E 评测

真实 ALFWorld 文本环境执行两步，模型调用均为模拟。第一步动作生成重试后成功（2次尝试），记忆更新超时（5次尝试）。agent/memory.py 保留先前记忆及异常调用记录；第二步动作生成命中缓存（0次尝试），到达步数上限后记忆更新记录 episode_over，未发出新调用。agent/memory_loop.py 按步合并动作及记忆调用，保留原调用列表，逐步与整局均复用 M1–M3 的 summarize_call_logs。M5 规则更新保持原流程。

runner 实际输出：2次完成调用，其中1次非缓存、1次缓存；另有1次失败调用；合计7次请求尝试，1次调用费用未知。runner 保留 cost_unknown=true 和数值下界0.00014元。E 从轨迹重建、从摘要聚合以及记忆审计均给出完整费用 JSON null，另列已知下界0.00014元；记忆审计 issues 为空。以上金额来自模拟记录。

## A 续跑

prepare_resume_state 按摘要行累计各次尝试的已知下界及明确记录的非负整数 unknown_cost_calls，再传入 GuardrailMonitor。按同一 run_key 的最新状态识别已完成任务。针对性测试覆盖先失败后成功、缓存复用、累计未知数仍为1、累计实际费用等于两次新增已知费用之和，以及成功任务跳过。旧摘要缺少未知调用数字段时无法回推数量。

## 验证与范围

在 /home/char/.cache/alfworld-b08-review-20261129 独立解包 PR 提交，设置 PYTHON_DOTENV_DISABLED=1、HF_HUB_OFFLINE=1、TRANSFORMERS_OFFLINE=1、ALFWORLD_DATA=/home/char/alfworld_data，使用团队虚拟环境。

- `python -m pytest tests/test_cd_integration.py tests/test_runner.py -k 'b08 or resume' -q -rs`：6项通过，29项未选择，3.15秒。两步轨迹及摘要位于缓存中 target-tmp/test_b08_m4_failure_is_counted0/run/。
- `python -m pytest tests -q -rs`：766项测试及84个子测试通过，零跳过，71.25秒。缓存中的 target.log、full.log、diff.txt 和 source-path 可供复核。

本次验收没有阻塞项，真实模型请求为0。B11历史40局沿用B/E已核验记录，此次未独立重新审计。正式费用、吞吐与逐次429指标仍待授权实测。

## 与本轮C交付的关系

本检查响应B的给AECD_B08联合验收.md。结论仅覆盖177e8ed的离线工程行为，不等于正式压测或模型效果通过，也不代替A/E各自的合并决定。C当前工作区仍基于db5300b，没有套用PR #12补丁；因此main现状不能直接标为上述运行侧修复已生效。对应真实模型实验需等团队合入后按确定配置开展。
