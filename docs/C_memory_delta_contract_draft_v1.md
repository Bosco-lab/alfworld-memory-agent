# fact_delta/goal_delta响应合同草案 v1

日期：2026-11-29
状态：C侧离线提案，未获B/D确认，未接入在线M4。标识memory-delta-draft-v1仅标记本草案，不是memory-v1的新版本，也不是新的memory-p提示版本。

## 用途与边界

目标是把模型提出的事实编辑与目标编辑分开记录，减少部分寻址负担，并保留可追溯的证据描述。本原型只验证结构转换，不证明模型少漏记或少错绑。模型仍决定全部字段值；程序不读取TaskSpec、命令、环境反馈、可执行动作、专家轨迹或隐藏事实来生成、过滤、补全或纠正记忆。

现有ModelMemory只接受根键恰为operations。本草案不会被在线入口接受；agent/、客户端、提示、预算和日志接口均未修改。是否将来接入，需B/D确认并另设实验版本。当前服务严格Schema不可依赖，下面的语法不是服务端能力承诺。

## 响应封套

根对象必须恰好有三个键，顺序无关；两个数组内部顺序有意义：

~~~json
{
  "schema_version": "memory-delta-draft-v1",
  "fact_delta": [
    {"record": "searched", "key": "cabinet 1", "path": "/opened", "op": "set", "value": false}
  ],
  "goal_delta": [
    {
      "id": "find1",
      "field": "object",
      "value": "mug 1",
      "evidence": [{"source": "feedback", "quote": "you see a mug 1"}]
    }
  ]
}
~~~

上例故意允许Cup任务里模型仍写入Mug绑定，用于验证没有语义纠错；不把这份输出当正确答案。所有输入必须为原生JSON类型，拒绝NaN/Infinity、元组和非字符串对象键，禁止隐式类型转换。此处不设新token限额或自动重试。

执行顺序固定为fact_delta从前到后，然后goal_delta从前到后。这是新封套的明确语义，不能声称保持任意旧operations的交错顺序。只保证按此顺序转换得到的operations，交给现有apply_operations批量重放时得到同一记忆和补丁拒绝结果。

## fact_delta条目

必要公共键为record、path、op；set/append必须有value，remove不得有value。只允许下表对应的定位键，其他顶层键拒绝。value原样复制，不转换编码字符串，也不自动补默认字段。

path为记录内的JSON Pointer，空字符串表示整个记录，斜线/表示记录内名为空字符串的扩展键；二者不能混淆。保留标准~0/~1转义，其他转义拒绝。内部数组下标仍遵守原补丁规则，例如/00不是合法数组下标。

| record | 额外定位键 | 转换基础路径及限制 |
|---|---|---|
| root | 无 | path只允许/at或/holding，原patch判断操作是否合法 |
| object | key：精确实例文本 | /objects/转义后的key，再拼相对path；path空的set可创建完整对象 |
| searched | key：精确location文本 | 在当前已接受操作形成的searched中精确定位，再拼相对path |
| searched_list | 无 | path必须为空，基础路径/searched；仅append能通过原patch |
| failure | index：非负整数，不接受bool | /failures/index，再拼相对path；越界由原patch拒绝 |
| failures_list | 无 | path必须为空，基础路径/failures；仅append能通过原patch |

“稳定标识”仅指按已知记录内容精确定位，并不是新增不可变主键。原patch允许的searched.location修改、整条searched记录替换和删除仍由原patch裁定。删除后后续定位使用新下标，合法改location后旧key不再命中；不排序、模糊匹配或按实体编号猜数组下标。

新增searched必须显式append完整记录；同名重复append不得自动改成更新。新对象可先set完整record，再编辑子字段。创建失败时，后续条目不能把失败的记录视为已经存在。未知searched/goal定位单列转换拒绝；未知object子路径或failure下标仍形成原路径，交原patch拒绝。缺失值与显式null分开。

新纪录的必需字段、状态类型、重复location、冷热互斥、未来时间戳、现有扩展字段可写范围均继续由memory-v1和原apply_operations判定。本转换器不增添事实或目标类型约束。

## goal_delta条目

必要键恰为id、field、value；允许额外的evidence键。id是当前subgoals中精确匹配的已有ID；field只允许status、object、instance。每条只修改一个字段，转换为原set操作。不可替换整个目标，不新增/删除目标，也不改id/kind/name/order。

状态枚举、对象/工具实例语法继续交原patch校验。即使值为结构合法的错误Mug或错误done，也不根据任务类型拒绝。未给出的字段保持原样；模型没生成found变化就仍然遗漏，不能因holding改变而由程序补写。

## evidence：独立诊断，不是修复授权

evidence可缺失或为空，不阻断本来结构合法的目标修改。该选择是C的草案建议，须由D确认，不能误认为已被团队批准。

| 引用 | 允许的精确键 | 本原型检查 |
|---|---|---|
| task | source、quote | quote为非空文本，仅标well_formed_not_verified |
| feedback | source、quote | 同上，不核实是否真的出现在原文 |
| memory | source、path | 标准JSON Pointer，只核对原输入memory中路径存在；已有null仍为存在 |

引用的对象可能错误，quote也可能虚构。路径存在只表示可定位，不表示事实为真或支持目标。memory引用始终看更新前原始输入，不能用同次新写入的记录作为自证。证据不进入memory，不变为operations，不由M5、TaskSpec或语义判定器处理。

离线输出evidence每个goal条目一项，含goal_index、status、references：
- 缺失或空数组：status=missing。
- 不是数组：status=invalid。
- 非空数组：status=recorded，仅表示已记录，逐引用另有状态。
- 每条引用记录index、source、reference及status；状态为memory_path_present、memory_path_missing、well_formed_not_verified或invalid，可附reason。
- goal条目结构非法时仍可记录证据状况，但不因此“挽救”非法编辑。

## 两层拒绝与顺序工作副本

convert_delta(memory, payload, *, step)只在analysis离线模块中使用，接收已解析的JSON值，不接收模型客户端。网络、文本解析、截断和传输重试均不由本原型处理；未来若接入仍须保留原入口对解析/截断失败的处置。

1. 输入memory必须满足memory-v1及严格JSON；step必须为非负整数且不是bool。调用者参数不合法时抛ValueError。
2. 模型payload非JSON、根键/版本/数组形状错误：返回failed=true、reason=invalid_envelope，原记忆完整保留，不生成operations。
3. 每条定位或条目形状错误：记录conversion_rejections并继续；无法定位时不伪造路径。
4. 每条成功翻译的操作追加到operations和operation_sources，立即交原apply_operations单条结构校验。被拒时仍保留该操作和原拒绝原因，但工作副本不改变；后续寻址只看已接受前缀。
5. 合法条目继续执行，不因为同伴无效或证据错误而整批回滚。模型封套失败与条目拒绝分开。
6. 返回深拷贝，调用者输入和输出不共享可变对象。

输出包含：
- draft_version、failed、reason、memory。
- operations：全部成功定位翻译的原操作，包含随后被原patch拒绝的条目。
- operation_sources：与operations一一对应的section和原数组index。
- conversion_rejections：section、index、reason。
- patch_rejections：section、原index、展平operation_index、operation和原reason。
- evidence：独立引用诊断，不参与操作结果。

这一套报告是本地离线原型格式，不修改在线JSONL字段。未来是否放入memory_update.diagnostics、保留原响应与转换后的操作、怎样避免E重复计算模型调用，需B/D确认。

## 手工样例、验证与未确认项

examples/memory_delta_draft/examples_v1.json提供独立手写的前态、响应及期望原operations，涵盖关闭、创建后编辑、合法错误目标、重复追加、拒绝后定位、删除下标变化等。它们不是模型回复，也不并入现40例515断言的真实模型成绩。

tests/test_memory_delta_draft.py与tests/test_memory_delta_examples.py使用真实补丁处理器，验证结构及隔离。测试拒绝真实网络和付费客户端；M4用脚本响应验证新封套仍被原入口拒绝，不调用模型。

给B的请求单见[C_to_B_delta_contract_20261129.md](C_to_B_delta_contract_20261129.md)，给D的请求单见[C_to_D_delta_contract_20261129.md](C_to_D_delta_contract_20261129.md)。两份均为待确认文件，未向组员发送。

需共同冻结：是否接受两段顺序；响应与输入模板是否分开版本；引用是否强制及其错误处理；转换拒绝/补丁拒绝的日志字段；新格式的token和调用成本；是否进行稳定标识单独消融。B/D未确认前保持在线M4原封套、默认p3/v1和memory-v1。

## 本轮验证状态

本轮专项60/60通过；全仓库998项测试及84个子测试通过，零跳过，102.31秒。六个手写示例独立执行6/6通过，socket尝试和dotenv读取均0，未导入M4/M5/LLM客户端。独立代码审阅无阻塞或重要问题。没有付费调用、没有M4效果成绩、没有接入M5纠错。代码级个人学习指南仍待用户验收。


详细交付与复现见[C_delta_contract_delivery_20261129.md](C_delta_contract_delivery_20261129.md)。两份确认单仍为待B/D回复的提案，测试通过不代表接口已经获批。
