# M5异类型目标绑定恢复修复说明

日期：2026-11-29

本轮修复已有6个Cup/Mug错绑恢复用例。沿用同一40例、515条断言，结果由34/40提升为40/40，恢复能力由0/6变为6/6；原34个正常用例的新旧完整记忆逐例相同。没有调用付费API，没有修改M4，也没有改变测试金标准。

## 根因与修复行为

旧M5只在当前反馈涉及目标类型时更新目标。Cup任务拿取、加工或放置Mug时，规则正确记录Mug事实，但不会撤销前态中已经存在的Cup→Mug错误目标。成功拿到正确Cup后，原代码能改绑find/take并重置加工目标，却可能留下旧place的done/Mug记录。双物体任务还会在处理新事件前读取错误place完成状态，选错阶段。

本轮唯一生产代码改动位于agent/memory_rules.py：
1. 新增_clear_wrong_type_bindings，只判断非空subgoals.object的精确类型是否与公开TaskSpec.object_type一致。明确不一致时，将该目标的status/object/instance改为todo/null/null。
2. 在非初始化的apply_feedback入口执行，早于_phase、_seen_target及failure/help提前返回，避免污染状态阻断新证据。
3. 记录本次清理的目标ID。当前反馈明确成功take正确目标时，仅将本次被清理的加工目标重新绑定该对象，状态仍为todo、工具instance未知。正常首次take原有语义保持。
4. 保留goal的id/kind/name及扩展字段，保留正确类型目标，以及Mug的实际位置、状态、搜索历史和失败记录。没有依据任务目标生成Cup事实，没有将Mug的hot状态迁移给Cup。

例：任务为把加热的Cup放到SideTable，原目标全部误记为done/Mug。成功拿起cup 1后：
- holding=cup 1，cup 1.location=hand；从来源容器found移除cup 1。
- find/take完成并绑定cup 1。
- heat为todo，绑定cup 1，instance=null，仍需真实加热反馈。
- 错误place完成被撤销为todo/null/null。
- mug 1原有hot和实际位置保留。

若反馈只是关闭柜门、未知文本、失败或help，规则仍可根据公开任务撤销明确异类型绑定，但不会因此捏造动作成功或新的加工/放置事实。原diagnostics.events和coverage仍仅描述反馈解析；本轮没有增加在线日志字段。

## M4隔离与版本约束

ModelMemory.update不调用apply_feedback或新增恢复函数；合法但错误的模型记忆仍按既有M4合同保留。p3/p4/p5/p6各有脚本空补丁隔离测试：相同污染前态逐字保持，真实ModelMemory、补丁处理和诊断路径照常执行，M5入口被测试拦截。

ModelMemory继承的初始化会调用apply_feedback(initial=True)，因此新增恢复明确跳过initial=True；另有初始化隔离测试。agent/memory.py、memory_ports.py、memory_patch.py、memory_contract.py、提示与输入模块均未修改。memory-v1、逐条操作处理、模型及默认p3/v1保持原样。

M5没有另造模型提示版本。本轮行为变化以代码散列和c-m5-recovery-20261129交付记录区分；修复前后M5结果不能标成同一源码版本混用。旧40例检查报告与旧运行目录保留，新的输出使用独立目录。README已登记本次更新。

## 回归结果

| 检查 | 修复前 | 修复后 |
|---|---:|---:|
| 正常能力用例 | 34/34 | 34/34 |
| 已有错误绑定恢复 | 0/6 | 6/6 |
| 全部能力用例 | 34/40 | 40/40 |
| 全部人工断言 | 487/515 | 515/515 |

恢复6例包含2个合成边界和4个历史失败。原样例、断言和允许变化范围的SHA256均未变化，评分器未修改。没有跳过失败或降低预期。全40例没有执行异常、非法操作或不允许的字段变化。

tests/test_memory_capabilities.py将六例纳入必须通过的回归集合。其“失败必须报告”测试改用明确与close反馈矛盾的期望，继续验证退出码1与失败计数，不再依赖已被修复的M5缺陷。

新增tests/test_memory_m5_recovery.py共18例，覆盖：
- todo/done异类型绑定在未知、失败、help反馈中的清理及幂等。
- 正确Cup实例与加工完成状态保持，null不凭空补值。
- 被动看到Cup2不抢占已拿取Cup1的正确绑定。
- 成功take正确对象后，不迁移Mug的状态或放置完成。
- 双物体第一阶段污染时正确重选阶段；第二阶段恢复时保留第一阶段完成事实。
- 输入对象、搜索历史、合法扩展保留。
- M4四个提示版本及共享初始化的恢复隔离。

先验证原代码的六个能力用例失败，以及独立边界测试中的七个预期失败，再修改实现。独立审阅未发现本轮范围内的阻塞问题；审阅者另在内存中加载旧版规则，与当前版对照同一40例，确认6例改善、其余34例完整结果相同。

## 既有动作链与消息兼容性

重用原p3/p6的6条公开动作链（3个任务）及已核验的离线回放，只将公开初始观察、命令和反馈送入M5。264次更新、258次可比更新的逐步记忆、诊断、评分及两种汇总与修复前完全一致；13个输入文件散列一致，268次调用者输入不变检查通过。四个污染历史单步样例恢复由0/4变为4/4，柜门状态与历史保持仍4/4。

重新准备默认p3的40×3条M4输入，仅用于字节对照，120条requests.jsonl与上一轮完全一致，SHA256为1eee199cfb2e5f750e284cf49b86d00a84a3d8a585e43725b866c8483d60fa8c。未发送这些材料，model_execution_status仍为not_run。

固定动作链不代表M5自主策略成功率，合成/历史例通过不代表真实模型已解决漏记或加热失败。本轮恢复范围是公开任务能够直接否定的异类型目标绑定；同类型实例串绑、错误工具/目的地和任意逆序双阶段污染尚未作通用修复。

## 复现与证据

~~~bash
PYTHON_DOTENV_DISABLED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python -m pytest tests/test_memory_capabilities.py tests/test_memory_m5_recovery.py -q
PYTHON_DOTENV_DISABLED=1 .venv/bin/python scripts/check_memory_capabilities.py m5 --output-dir /tmp/c-m5-recovery-check
~~~

输出目录必须是新的空目录。修复后全40例m5命令应返回0。旧修复前报告中返回1和六例失败是历史检查点，不能套用于当前代码。

本机证据目录：~/.cache/alfworld-c-m5-recovery-20261129/：
- six-recovery-red.log、boundary-red.log：修改前失败证据。
- delivery-m5/results.json与manifest.json：40例结果、输入和源码散列。
- delivery-validate/、delivery-prepare-m4/：格式检查及未执行的消息材料。
- offline-execution.json：网络/模型构造阻断记录，尝试数0，M4消息字节一致。
- m5-existing-audit.json、m5-trajectory-comparison.json：固定轨迹新旧逐项对照。
- full-pytest.log：完整测试结果。
- delivery-manifest.json：最终文件及保护项核对。

原始轨迹、批量机器结果与本地备份不加入团队仓库。没有新增任务，开发排除并集仍32；正式任务、步数、预算配置和依赖保持。

## 验证与费用状态

完整离线测试938项及84个子测试通过，零跳过，67.64秒；比上一轮新增24项（6个原恢复用例正式纳入回归，加18个独立边界测试）。新增生产改动限于M5规则；配套测试、README、计划及本中文说明同步更新，旧能力报告加后续修复链接。

本轮零付费API，历史累计仍0.8260738元，费用登记未改变。没有提交或推送，个人学习指南仍待用户验收后另行本地生成。

最终核对：3份能力样例、22个其他agent模块及6个旧费用/运行登记文件散列均不变，交付运行源码散列与当前文件一致，git diff --check通过。证据见本地bookend-check.json。独立审阅未发现本轮范围内的阻塞或重要问题。
