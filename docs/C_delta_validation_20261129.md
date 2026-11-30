# fact_delta/goal_delta独立真实模型验证

日期：2026-11-29

结论：新候选整体9/40→20/40，部分漏记改善；Cup/Mug错绑和复杂污染恢复仍未解决，未进入短链或整局。

## 授权与验证条件
用户授权“假设B和D同意方案”进行一次验证，并将历史累计费用上限提高至2元。此前五份运行账本合计0.8260738元，本轮最多可用1.1739262元；不用完预算。该授权不是B/D的正式接口批准，原两份确认单仍待组员回复。

独立脚本比较memory-p6与memory-delta-candidate-v1。两者使用同一40例、515条断言，每例各一次，版本先后顺序交替；用户输入沿用p6公开内容，候选仅更换独立系统提示与响应转换。新版本是分段、定位、证据与提示说明的组合，未做分项消融。

锁定快照qwen3.5-flash-2026-02-23，非思考，temperature=0，json_object，输出上限1024。每次更新只调用一次，不因格式或内容错误另发修复请求。保留B原传输重试，每请求按最多六次尝试保守预留费用；费用不明停止下一请求。

所有gold/assertions、允许变化路径与来源审计字段留在评分侧，不进入模型。评分复用analysis/memory_capabilities.py，转换拒绝和patch拒绝都计入用例失败。证据缺失或无效只做诊断，不自动修正模型信念。

## 实现边界
- scripts/c_memory_delta_candidate.py：只在本次实验调用的候选提示和适配函数，返回原MemoryUpdate；不注册正式M4版本。
- scripts/run_c_memory_delta_validation.py：80次固定配对、独立缓存、共享预算登记与逐次账本、源文件冻结和原能力评分；--check零API。
- tests/test_c_memory_delta_candidate.py、tests/test_c_memory_delta_validation.py：候选隔离与预算/试验入口回归。
- 原analysis/memory_delta_draft.py和原patch处理模型提出的编辑，不接收TaskSpec来做语义纠错、不补found、不按目标过滤Mug。
- agent/、原40例及515条断言、旧评分器和32局开发排除保持。历史日志和先前未提交工作保留。

## 评分口径
40例按主类别划分为反馈覆盖5、历史保持11、事件一致性7、目标绑定5、正确进度保持6、污染状态恢复6。每例可跨多个维度断言；515条断言按维度分别为60、108、106、106、92、43，不把断言当独立任务样本。

仅全部断言正确、没有不允许的额外变化、没有结构/转换拒绝或更新失败，整例才算通过。“输出了合法JSON”“转换通过”与“事实和目标正确”分别记录。污染恢复与初次绑定分开；世界事实正确不能抵消目标错绑。证据存在不等于结论正确。

本轮单次开发对照不提供稳定成功率估计。40例中人工合同22、历史失败4、新train反馈14；它们已用于开发分析，不能当作未见测试集。若候选未达到40/40，不进入短链或加热整局，保留失败继续分析，不用剩余额度循环调提示。

## 结果与结论
本轮已完成80次真实更新，memory-p6整例9/40，新候选20/40。配对中15例由失败变通过、4例由通过变失败、5例共同通过、16例共同失败。全部断言从430/515变为477/515，但这些断言相关，不能当成515个独立样本。

候选改善部分漏记与历史保持，仍不能稳定解决Cup/Mug错绑、已有污染恢复或加热目标语义。未达到预注册40/40门槛，因此没有运行短链或加热整局，没有在见到结果后调整提示再收费重试。所有失败原样保留。

| 主类别（整例全部通过） | memory-p6 | delta候选 |
|---|---:|---:|
| 反馈覆盖 | 4/5 | 5/5 |
| 历史保持 | 1/11 | 8/11 |
| 事件字段一致性 | 3/7 | 3/7 |
| 目标绑定 | 0/5 | 0/5 |
| 正确进度保持 | 1/6 | 1/6 |
| 污染状态恢复 | 0/6 | 3/6 |

按来源看，人工合同两版均6/22；历史失败从0/4到3/4；新train公开反馈从3/14到11/14。“新train”表示夹具来源，不代表独立未见测试集。主类别通过要求整例无副作用、无拒绝且全部断言正确，不能把目标绑定0/5解释成五例都发生相同Mug错绑。

| 断言维度 | memory-p6 | delta候选 |
|---|---:|---:|
| 反馈覆盖 | 54/60 | 59/60 |
| 历史保持 | 96/108 | 106/108 |
| 事件字段一致性 | 97/106 | 102/106 |
| 目标绑定 | 81/106 | 99/106 |
| 正确进度保持 | 77/92 | 82/92 |
| 污染状态恢复 | 25/43 | 29/43 |

### 漏记改善与仍存问题
对命令明确为close的六例作定向诊断：原p6均返回空operations，opened写对0/6；候选6/6写对。不过contract-04同时新造Mug目标污染，所以六例整体只通过5/6。
全部直接opened字段断言10/17→16/17；直接found字段断言24/32→26/32。这些是字段分析，未涵盖整条searched断言，不代替完整能力成绩。

found的失败有三种不同原因：
- contract-11、fresh_two_take_non_target：模型试图删除，但使用remove且携带value，违反草案而被结构拒绝，found未更新。
- contract-16取回Cup、fresh_cool_place_non_target放回WineBottle：模型根本没输出应有found编辑。
- contract-17及fresh_cool_take_non_target：模型主动把已拿走的物体保留在found中。

历史副作用仍存在：contract-07把last_placed_step从3改成null；contract-14将加工误当新搜索/放置，改写step和last_placed_step。不能只查holding和location就判断整次记忆正确。

### Cup/Mug与已有错误绑定
| 用例 | 候选实际错误或限制 |
|---|---|
| contract-10-see-mug-is-not-cup | find1.object=mug 1，即使status仍todo，也已错绑。 |
| contract-11-take-mug-is-not-cup | take1=done并绑mug 1；另有found删除被拒。 |
| contract-12-heat-mug-is-not-cup | heat1=done，object=mug 1，instance=microwave 1；并改坏搜索时间。 |
| contract-13-place-mug-is-not-cup | 最终断言通过，但4次试图写object=cup（无编号）被拒；不能计作模型完整通过。 |
| contract-14-heat-correct-cup | 正确Cup加工后仍漏heat1.object，并改坏搜索历史。 |

6个污染恢复例整体0/6→3/6，具体如下：
- 4个历史例都含已有find/take的Mug错绑，也包含开关/搜索历史问题。候选在四例均正确清除旧Mug绑定，目标路径断言48/48；完整通过3/4。step18试图重复append已有cabinet被拒，opened仍true，故整例失败。
- 2个合成复杂污染例两版均0/2。contract-21候选还保留find1的Mug绑定、heat/place错误done及旧工具，目标断言8/12；contract-22未清掉四个旧Mug目标，目标断言2/12。

可以报告特定历史前态的恢复信号，不能称已解决通用错绑或复杂污染恢复。

### 证据与结构格式
候选84条goal编辑全部带有可记录引用：63条task/feedback引用仅检查形状，21条memory路径存在。引用有效不代表它支持目标：
- contract-10引用真实的mug 1，却用于Cup目标绑定。
- contract-04引用存在的/objects/mug 1，却在仅close反馈后完成Cup的find/take/heat。
模型仍会从真实事实推出错误目标结论，不能通过“有证据”自动提升为可信记忆。

两版各40条响应均finish_reason=stop，无JSON解析、根封套或截断失败。p6有3条非法操作、涉及2例；候选16条、涉及7例：2条remove带value的转换拒绝、13条cup/egg无实例编号的patch拒绝、1条重复searched拒绝。候选contract-05和13最终断言及副作用检查全过，但因存在非法条目仍判失败，未从分母中删除。

## 费用、参数与可复核证据
80逻辑调用=80真实API请求=80尝试；缓存0、重试0、未知费用0。输入183826 token，输出14732 token，reasoning token全部0。两版每对seed及实际params相同：temperature=0、top_p=0.8、presence_penalty=0、max_completion_tokens=1024、json_object、enable_thinking=false。

| 条件 | memory-p6 | delta候选 |
|---|---:|---:|
| 系统提示token | 1974 | 1783 |
| 合计输入token | 95733 | 88093 |
| 合计输出token | 6006 | 8726 |
| 最大单次输出token | 463 | 854 |
| 本组费用（元） | 0.0311586 | 0.0350706 |

候选系统更短，但总输出更多；本次没有截断，不能把失败归因于1024上限。
本轮费用0.0662292元，历史累计0.8923030元，低于用户2元上限。执行器单调时钟耗时199.46秒，不外推整局吞吐或2192局总工期。剩余额度不自动授权新一轮试验。

原始产物仅在本地：
- logs/c_memory_delta_validation_20261129/reports/manifest.json：冻结计划、源码散列、80条输入安排、总结果和费用。
- 同目录probes.json、ledger.jsonl：原始响应、转换/评分与160行逐次账本。
- ~/.cache/alfworld-c-delta-validation-20261129/preflight.json、source/：零API预检与59文件运行源码快照。
- 同目录independent-results-audit.json、response-diagnostics.json、event-subsets.json：全部80评分重算、40个delta批量重放、事件细分。
- 同目录audit_results.py可用项目venv在PYTHON_DOTENV_DISABLED=1下只读复核；不发送API。
输出目录非空不可自动重跑。原始日志、缓存、数据与密钥不入库，文档与源码留在仓库。

## 验证与后续判断
新增候选25项、入口17项专项测试通过；全仓库1040项测试、84个子测试通过，零跳过，94.01秒。独立代码审阅无阻塞，另有80次假响应一致性检查。真实完成后独立重算80条评分、40个delta批量重放与六份累计账本全部一致，59个运行源码/夹具散列未变。

正式agent/入口、默认p3/v1、原memory-v1、旧40例515断言及32局排除保持；没有M5纠错。B/D假设同意仅用于这次独立验证，未作正式批准或已上线记录，未提交推送或向组员发送。个人学习指南未生成。

后续优先分开处理两个问题：先明确实例名与类型名、remove的表示歧义，降低结构拒绝；再单独验证目标绑定和历史进度的一致性。结构合法性的改善不能替代后者。保留本次唯一候选及失败记录，不继续无止境堆提示，也不因20/40的改善而接入正式M4。
