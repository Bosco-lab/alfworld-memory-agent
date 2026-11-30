# fact_delta/goal_delta离线草案交付说明

日期：2026-11-29

已准备新响应合同草案、独立结构转换原型、60项专项测试和6个手写示例。只验证转换与隔离，不是M4模型验收。在线M4仍只接受operations，新格式没有接入；没有付费API、没有M5纠错。

## 本轮交付

| 文件 | 用途 |
|---|---|
| docs/C_memory_delta_contract_draft_v1.md | 根封套、条目、顺序、结构拒绝与证据规则 |
| docs/C_to_B_delta_contract_20261129.md | B-1至B-6：响应可行性、长度、调用/费用、版本缓存、日志和未来对照 |
| docs/C_to_D_delta_contract_20261129.md | D-1至D-6：段间顺序、成功前缀寻址、拒绝、证据、扩展兼容和审计 |
| analysis/memory_delta_draft.py | 只依赖原contract/patch的离线转换器 |
| tests/test_memory_delta_draft.py | 54项结构、语义不干预和M4隔离测试 |
| examples/memory_delta_draft/examples_v1.json | 六份人工前态、delta、期望原operations及结果 |
| tests/test_memory_delta_examples.py | 六个手写gold的精确转换与重放测试 |
| docs/C_delta_contract_plan_20261129.md | 本轮实施与验收计划 |

两个确认单尚未发送，也未获得B/D确认。用户可按编号让对应组员回复，收到回复后才讨论未来可选在线版本；本轮不改变原接口或默认p3/v1。

## 已验证的关键边界

- 固定fact→goal顺序，段内不排序/合并/去重；不承诺保持任意旧operations交错顺序。
- searched按当前已接受操作前缀精确寻址，新建后可编辑，删除或合法改location后使用新位置；拒绝创建不影响后续定位。
- 转换拒绝保留原section/index，旧patch拒绝另有展平operation_index；合法同伴继续，不整批回滚。
- 合法扩展与JSON Pointer转义保留，空相对路径与空字符串字段分开，输入和返回值无可变别名。
- 模型的合法错误Mug绑定、错误done和缺失found仍原样可测；不传入TaskSpec、不解析反馈事件、不补事实。
- evidence仅诊断，memory引用只核对原输入路径存在；同次新写记录不能自证，null存在与缺失分开，文本引用仅检查形状。
- 四个M4提示版本都拒绝新封套；原operations空补丁仍保留错误信念，不进入新转换器。

先以占位实现跑出49个预期失败、5个通过，再实现得到54/54；补充6个手写示例后专项60/60通过。独立代码审阅未发现本轮范围内阻塞或重要问题。

## 本机离线示例

在阻断socket和dotenv读取的独立进程里执行六例，全部结果与手写gold和原patch批量重放一致；实际socket尝试0、dotenv读取0、API请求0，未导入agent.memory、memory_rules或llm_client。

本机证据根：~/.cache/alfworld-c-delta-contract-20261129/。其中converter-independent-red.log、converter-green.log、all-delta-tests.log保存红绿测试；offline-examples-results.json保存六例完整转换与来源散列；run_offline_examples.py可复核。原始机器结果仅在本地，不加入仓库。

复现专项检查：

~~~bash
PYTHON_DOTENV_DISABLED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python -m pytest tests/test_memory_delta_draft.py tests/test_memory_delta_examples.py -q
~~~

全仓库998项测试及84个子测试通过，零跳过，102.31秒；相较上一轮新增60项。最终bookend确认177个既有其他仓库文件散列不变；其中70个agent/scripts/configs/旧能力集文件保持，6个历史费用及运行登记文件不变，示例运行的源码/输入散列一致，git diff --check通过。在线代码、旧能力集40例515断言及32局排除任务清单没有变化。累计仍0.8260738元，本轮没有付费或新增模型成绩。

个人学习指南未生成；未提交、推送或向B/D发送文档。
