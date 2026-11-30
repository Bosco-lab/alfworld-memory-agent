# fact_delta/goal_delta合同草案与离线转换实施计划

日期：2026-11-29

目标：准备独立的新响应合同草案、纯结构离线转换及测试，并将B/D确认项拆为两份中文文档。用户已授权实施本轮离线工作，不重复请求执行批准；不接入在线M4、不调用付费API、不引入M5纠错。

架构：analysis/memory_delta_draft.py仅依赖memory_contract和memory_patch，把有序fact_delta再goal_delta翻译成原operations，使用原逐条结构校验的已接受前缀寻址；返回中间操作、来源索引、两层拒绝、独立证据记录和本地结果。它不是模型后端，不修改memory-v1或现有ModelMemory。

技术：项目Python3.11、标准库、原apply_operations与pytest；不增加依赖。

规范：docs/C_memory_delta_contract_draft_v1.md。本计划与原型所有建议均为待B/D确认的draft；原在线接口不变。

## 全局约束
- 仅改analysis离线模块、新测试、草案/样例/中文说明和README；所有agent/、锁文件、模型配置及现40例515断言保持不变。
- 精确结构定位，不识别反馈动作、不接收TaskSpec、不自动创建未知容器、不补写found、不按目标类型拒绝Mug信念。
- 固定事实→目标的新顺序只保证其展平后的batch结果一致，不宣称无损重排任意旧交错operations。
- 新searched追加、删除、改location后的寻址以已经通过原校验的当前副本为准。无效条目不改变寻址状态，合法同伴保留。
- evidence只是独立审计：memory路径看原输入，task/feedback引用只检查形状，不能证明事实或目标正确。
- 草案和新测试随仓库保留，原始机器结果在本地cache；不提交推送，不生成个人学习指南。

## 任务
- [x] 新增规范docs/C_memory_delta_contract_draft_v1.md；定义封套、条目、顺序、错误和证据语义。
- [x] tests/test_memory_delta_draft.py先覆盖定位/顺序/拒绝/扩展/假信念/M4隔离，观察旧缺失功能的失败。
- [x] analysis/memory_delta_draft.py实现convert_delta(memory,payload,*,step)->dict。输入memory或step非法抛ValueError；模型封套错误返回failed和原记忆；条目错误分别记录且继续。
- [x] 新增examples/memory_delta_draft/examples_v1.json人工样例，以字面原operations作为独立期望，验证完整展开及batch重放一致，不调用M5生成gold。
- [x] docs/C_to_B_delta_contract_20261129.md与docs/C_to_D_delta_contract_20261129.md分别记录已实现的离线事实、待确认的建议和回退边界。
- [x] 独立审阅、完整离线测试、online/费用/原能力集散列核对；同步README与中文验收说明，复制本地阅读副本。

## 重点验收
1. 数组下标变化、重复append或未来时间戳拒绝不导致后续定位错记录。
2. 非法operation与证据问题不触发整批回滚，转换拒绝与旧patch拒绝有可追溯源索引。
3. 合法扩展字段/空字符串键/JSON Pointer转义及新建后编辑不被误禁。
4. 合法但错误的Mug目标和不完整事实更新必须原样可测，不能被程序修好。
5. 在线M4仍拒绝新封套、原操作照常，M5不参与；来源证据不进入memory。


## 完成记录

60项新增专项全部通过，完整998项测试及84子测试通过，零跳过，102.31秒；六个人工示例和原patch重放一致。独立审阅无阻塞，在线M4仍拒绝新封套，合法错误Mug绑定保留，原能力集及费用文件散列不变。B/D确认单分别完成且未发送，零API，无提交推送。
