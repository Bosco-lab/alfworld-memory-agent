# fact_delta/goal_delta响应合同草案 v2

日期：2026-11-29。仅用于用户授权的独立开发对照，不表示B/D正式批准；原memory-v1、draft-v1与在线M4入口保持。

## 可检验假设
上一轮13条裸类型名拒绝、2条remove/value歧义，以及目标只改object而遗留status/instance，说明输出表示值得调整。v2把目标实例字段明示，目标变更完整表达三字段，并让事实列表由模型给出最终值。结构合法的Mug错绑仍必须被接受，真正改善须来自模型判断。TaskSpec在p5已有，本次附加视图不是新的语义纠错方法。

## 响应
根键严格为schema_version、fact_delta、goal_delta，schema_version为memory-delta-draft-v2。先fact后goal，段内保持顺序。空数组表示未提出编辑。

### fact_delta
沿用v1的record/path及对应key或index，但删除op键，value必需且不默认填充。
- root、object、searched、failure：机械翻译为旧set。
- searched_list、failures_list：path必须为空，机械翻译为旧append完整记录。
- root仅/at或/holding；object以key定位；searched按当前已接受前缀的location定位；failure显式当前index；其余原合法路径与值交旧patch。
- 模型必须自行给出found/states的最终列表，不使用remove语义；程序不删成员、不补物体、不去重、不把append自动改upsert。
- 不接受额外op键；不存在隐式remove、补编号、类型名到实例名映射。该版本不提供显式remove指令，能力范围比v1窄；若模型整体set一个记录，旧替换语义仍可能丢失未写入的扩展，这由副作用检查揭示，程序不会替模型补回。
- 新对象仍通过object/key/path=""的完整值set表示。合法扩展由原patch处理，程序不自动删改扩展。

### goal_delta
每个条目必需goal_id、target_instance、tool_or_destination_instance、status，可带evidence，不允许其他键。
- goal_id精确定位既有subgoals.id。
- 一条模型编辑明确包含完整三字段，缺字段则整条形状拒绝，不从旧记忆补值。
- 形状可转换后按target_instance→object、tool_or_destination_instance→instance、status→status固定顺序展开三条旧set。不是事务：例如target_instance="cup"被旧patch拒绝，合法instance/status仍执行；错误但合法的"mug 1"照常保留。
- 不用TaskSpec、命令或反馈对任何值做程序纠正或过滤。不给语义错误伪装成格式错误，不强制“done必须绑正确目标”。
- 目标身份、kind/name/order不可变，不能新增/删除目标。

### evidence与来源映射
沿用v1的可选证据形状与原输入快照检查。缺失/错误引用不阻断合法编辑。每个模型goal条目只记录一份证据诊断，不把机械展开的三条操作当三次独立证据。
operations保留全部已映射原操作（包括patch拒绝）；operation_sources每条记录原section/index，goal另记录source_field及operation_index。conversion_rejections与patch_rejections分开，后者追溯到原模型字段。中间expanded_delta_v1可留诊断；一次对原记忆apply_operations必须与返回memory和拒绝相符。
原生JSON、错误封套保留原记忆、非法输入memory/step抛ValueError等边界沿用v1。不修改原转换器。

## 模型输入与隔离
v2在原公开内容之外显式附加plan.task_spec.to_dict()与从原记忆字段摘出的实体目录。实体目录只做字面名称/类型展示，保留所有类型，不按目标筛选，不标注可作为目标；不是允许值列表。反馈中新出现而目录没有的实例仍可由模型提出。
不解析反馈事件构造事实、不导入M5；gold、来源描述、assertions及allowed_change_paths留在评分侧。一次模型更新一次调用，原客户端1024输出上限，不做内容修复重试。

## 本次实测状态

纯结构与隔离验证通过不代表模型语义验收。真实第二版15/40，低于同轮第一版20/40，非法操作13→4但新Cup/Mug错绑仍在；不采用为整体升级。详细分项见[C_delta_v2_validation_20261129.md](C_delta_v2_validation_20261129.md)。原memory-v1、正式M4与M5保持。
