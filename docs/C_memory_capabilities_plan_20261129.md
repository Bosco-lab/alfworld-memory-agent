# M5零API回归与M4分项能力集实施计划

日期：2026-11-29

用户已批准先检查现有M5、准备M4分项能力测试集，全程禁止付费API。沿用先实现和验证、用户验收后才生成个人学习指南的工作方式。本计划直接执行，不另设重复确认。

## 目标与结构

现有memory-v1、M4/M5更新器、补丁处理器和默认p3/v1均不改。新增独立离线能力集、评分器及纯准备入口，检查反馈覆盖、搜索历史保持、取放多字段联动、目标绑定、进度保持和受污染记忆恢复。M5按当前实现评估，未覆盖项如实报告，不为了分数修正规则或改低预期。

用例由手工依据公开合同和反馈编写断言，不能通过运行M5生成标准答案。历史失败单列回归，人工构造单列诊断，新的train公开反馈样例单列预留开发检验；没有M4真实回复，不能宣称模型通过或称正式独立测试集。新训练任务必须在调用前登记排除。

## 公共用例格式

examples/memory_capabilities/目录下JSON，schema_version=memory-capabilities-v1，description为中文，cases为列表。每例固定id、family、role、source、task、step、command、feedback、memory_before、assertions、allowed_change_paths。

family取feedback_coverage、history_preservation、event_consistency、target_binding、progress_retention、corrupted_state_recovery。role取synthetic_contract、historical_regression、new_train_probe。source只供离线溯源，不能进入模型消息。

assertions每项有id、dimension（同family枚举）、path（标准JSON Pointer）、op，op为equals/value、set_equals/value、unchanged、absent、length_equals/value、one_of/value或contains/value。expected由合同独立推导；unchanged与原输入同路径比较。allowed_change_paths明确允许变化的具体字段或记录前缀，其他变化算副作用。评分同时检查memory-v1和调用失败，不用单个opened正确率代替整例。

M4消息只接受公开task、Plan、原memory、step、command、feedback，经原build_memory_messages组装；case id、来源、断言、允许变化范围和评测结果不注入。准备输出记录版本、用例散列及重复编号，没有请求执行代码或LLMClient构造。

## 实施任务

- [x] 编写examples/memory_capabilities/contract_cases_v1.json，覆盖关闭与再观察、非目标取放/加工、正确目标和既有错绑、再拿起/换拿/双物体、保留扩展字段。人工手写期望，不调用M5生成答案。
- [x] 基于新的固定train场景，仅执行公开可执行命令采集反馈，形成new_train_cases_v1.json及来源证据。脚本动作不是模型表现，不读取专家策略或隐藏facts来生成模型输入；任务清单与排除登记同步。
- [x] 新增analysis/memory_capabilities.py：load_cases/validate_case/evaluate_case。严格校验固定字段、JSON Pointer、断言和来源分类；逐断言评分与非允许变化检测，输入不可被改写。不存在路径不能让unchanged静默通过。
- [x] 新增scripts/check_memory_capabilities.py：validate、m5、prepare-m4三种离线模式；输出根非空拒绝。m5使用checked_update(RuleMemory)，报告每例和分项；prepare-m4只生成请求材料并标记not_run，不执行请求。验证全部用例被计入，失败不隐去。
- [x] tests/test_memory_capabilities.py先测评分器能识别空补丁、错误绑定、历史清除、found过期及其他副作用，再实现；测试准备消息无答案/隐藏状态，网络构造被禁止且预算账本未变。
- [x] 使用最近6局相同公开动作链从M5空记忆顺序重建，另对损坏M4快照做单步M5检查，区分正常运行与污染恢复。不能把固定动作回放当成M5策略成功率。
- [x] 完整离线测试、独立验收复核、README与中文报告；原始轨迹/离线真值/本地结果不入库，不提交推送，不生成学习指南。

## 范围与验收

本轮不接入新模型、不改提示、不增加M4在线语义纠正、不合并远端新分支。累计费用停留0.8260738元，余量不是本轮调用授权。代码测试通过证明工具正确，M5能力结果可以包含明确失败；失败例不得被标为跳过或从分母移除。重复准备只生成独立副本与重复编号，不代表模型重复成功。

关键审阅点：手工期望独立于M5；断言缺失与未知不误判为通过；记录身份/数组索引不混淆；不相关字段副作用可见；准备消息无标准答案；历史回归不冒充新样本；新任务正确登记排除；已有未提交交付不被覆盖。


## 独立审阅后的测试集修正

初版人工用例误将说明中的in/on写成环境反馈字面文本，现按本机ALFWorld正式模板改为You move ... to ...；状态转移预期不变。failures.condition合同只限定字符串，断言改为验证原失败反馈被保留，允许附带位置/手持上下文。新one_of只表示合同允许的有限取值，不允许任意错绑；contains只接受非空文本证据。对允许变化但未明确限定的字段补全断言，避免目标错绑后评分仍通过。原稿与首轮结果保留在本地证据目录，不作为最终能力结论。


## 最终验收记录

40例、515条人工断言已冻结；M5正常更新34/34，污染恢复0/6。M4准备120条p3输入，未执行模型。完整离线914项测试及84子测试通过，零跳过，68.46秒。受保护代码及历史费用文件散列不变，任务排除并集32，git diff --check通过。结果与边界见同目录C_memory_capabilities_20261129.md。
