# 记忆输入结构与反馈诊断优化

日期：2026-11-29

本轮在main db5300b及B/D确认的合同边界内，新增可选memory-p6无损路径记录输入和memory-feedback-v1只读诊断。memory-v1存储结构与operations接收规则保持不变。已验证输入更紧凑、旧版兼容和遗漏可检测；没有新模型实测，不能宣称空补丁或加热任务已经解决。

## 为什么选择这两项改进

B已核实锁定服务不能提供可依赖的严格Schema约束；D同意逐条操作校验，同时禁止用M5或隐藏事实修正M4。此前p5三个提示候选未通过语义验收，所以本轮不继续添加任务语义提示、不切换模型、不增加调用，而是试验更新输入的呈现结构，并把反馈遗漏从现有跨字段一致性问题中独立识别。

默认仍为memory-p3 / memory-render-v1。p3/p4/p5完整消息保持字节兼容，p6系统消息与p3逐字相同。p6是实验版本标识，其变化仅在用户消息的格式及对应路径说明。

## 无损路径记录输入

原p3把完整memory和位置→路径索引分开序列化。p6改为紧凑JSON，其中memory_by_path的键直接指向原memory记录：

~~~json
{
  "input_format": "memory-path-records-v1",
  "task": "公开任务原文",
  "plan": "原Plan文本",
  "memory_by_path": {
    "/schema_version": "memory-v1",
    "/at": "cabinet 1",
    "/holding": null,
    "/objects": {},
    "/searched/0": {
      "location": "cabinet 1",
      "step": 6,
      "observed_inside": true,
      "opened": true,
      "found": [],
      "last_placed_step": null
    },
    "/subgoals": [],
    "/failures": []
  },
  "step": 7,
  "command": "close cabinet 1",
  "feedback": "You close the cabinet 1."
}
~~~

上例仅展示输入编码，不是模型正确更新的证据。原存储对象没有改成此结构，也没有移除事实或猜测新事实。objects按实例映射，searched/subgoals/failures保留原数组索引与顺序；空集合、null、根扩展和记录扩展完整保留。键使用JSON Pointer转义，记录值复制，调用者输入不被修改。

输出仍使用原memory路径，例如实际补丁路径为/searched/0/opened，不加/memory_by_path前缀。数组地址对应更新前快照，remove仍会改变后续索引；原补丁处理器继续按顺序处理，不引入稳定ID或自动路径纠正。new对象、新searched记录和先创建后编辑语义不变。

公开task、Plan、step、command和feedback原样保留；不引入TaskSpec之外的新推断，不读admissible、facts、专家动作或诊断结果。p6不额外加入TaskSpec，沿用p3的原任务与Plan输入。

## 分词器成本对照

使用团队锁定Qwen分词器，在9局历史轨迹的327次实际记忆更新输入上，固定相同task、Plan、完整原记忆、命令及反馈，仅替换输入表示。9个未执行记忆更新的终步排除；不是新增任务或模型调用。

| 条件 | 总估算输入token | 相对原p3减少 |
|---|---:|---:|
| 原p3 | 838369 | — |
| 仅将原布局JSON紧凑化的控制 | 802809 | 4.24% |
| p6路径记录输入 | 797995 | 4.82% |

327个输入全部比原p3少44至133 token。p6相对紧凑控制仅再减少约0.60%，因此大部分token收益来自序列化紧凑化，不能全部归因于路径布局。路径呈现能否减少模型重复append或地址错误仍待真实模型对照。以上是静态输入估算，不是实付费用、时延或成功率改善。

## 只读开关反馈诊断

checked_update在完成原更新与合同校验后，在已有diagnostics内新增feedback_consistency。它只比较明确公开反馈与更新后的searched.opened，不返回给模型，也不改变记忆、operations、calls、failed/reason或验证器选择。

支持整段规范ALFWorld成功open/close、明确open/closed观察、同一实体arrival后状态，以及规范In it内容列表。不根据command推断动作成功。引用、条件、否定、任意额外句子、相互冲突的状态或无法识别的内容均不猜测；失败的记忆更新单独标为未评估。M4终步跳过记忆更新，没有checked_update，因此不补写伪造诊断。M5保持原有终步规则更新流程，可正常产生诊断，但不调用模型。

新增日志字段位于memory_update.diagnostics.feedback_consistency：

| 字段 | 含义 |
|---|---|
| version | memory-feedback-v1 |
| status | consistent、issues或not_assessed |
| reason | 未评估原因，例如update_failed、missing_command、unsupported_feedback、conflicting_feedback |
| evidence_count / evaluated_count | 本次明确且可评估的实体开关证据数 |
| evidence | 每项实体、反馈期望值、前/后opened、路径及matched/conflict/missing_or_unknown状态 |
| issues / issue_count | 缺失、未知或与明确反馈冲突的记录；不作自动修复 |

旧日志没有此字段表示未运行该诊断，不等于零错误。not_assessed表示不在识别范围，不能算“状态正确”。子目标绑定与完成证据仍由原指标分别评估；本诊断不能替代全量记忆语义评分或必要动作误罚率。D/E可按此扩展字段读取，不需要改现有memory-v1或顶层JSONL字段。

对既有日志的离线复算如下：

| 原记忆版本 | 实际更新 | 明确可评估反馈 | 未评估反馈 | 检出问题 |
|---|---:|---:|---:|---:|
| p3/v1 | 109 | 26 | 83 | 7 |
| p4/v1 | 109 | 13 | 96 | 1 |
| p4/v2 | 109 | 13 | 96 | 1 |

此前发现的9处柜门矛盾全部检出，原记忆和日志未改写。p4/v2对应缓存，不能算独立模型样本；没有复现新的微波炉关闭轨迹。表中不包含本轮p6模型成绩，因为尚未调用真实模型。

## 版本、缓存和使用方式

p6复用现有memory_prompt_version维度。C入口的config_id及同级output_dir包含版本，B缓存键包含完整messages，E版本审计可读取现有diagnostics.prompt_version。M5仍记录显式null；没有全局强行填入p6。输入表示改变时只选择p6，不覆盖旧输出目录或缓存。

零API就绪检查：

~~~bash
PYTHON_DOTENV_DISABLED=1 HF_HUB_OFFLINE=1 \
  python scripts/run_cd_experiment.py \
  --config configs/cd_memory_dev3_s100.yaml \
  --memory-prompt-version memory-p6 --check
~~~

不加--check会进入真实模型调用流程；本轮只执行上面的检查和脚本响应测试。当前锁定模型、每局100步和一次逻辑memory_update不变，B客户端传输重试规则不变。B08草稿PR #12尚未合入本地；它的验收和合并状态继续按独立报告处理。

## 文件与验收

- agent/memory_input.py：无损地址记录和紧凑用户消息。
- agent/memory.py：可选p6接线；旧版本系统和用户消息不变。
- agent/memory_feedback_diagnostics.py：严格公开反馈只读诊断。
- agent/memory_ports.py：把诊断加入已有diagnostics扩展。
- tests/test_memory_input.py、test_memory_feedback_diagnostics.py：输入、边界和无修改保证。
- tests/test_memory_structure_integration.py：p6零API路由、输出隔离、终步与E版本识别。
- docs/C_memory_structure_plan_20261129.md：本轮范围与实施记录。

已执行完整离线测试：826项及84个子测试通过，零跳过，86.90秒；包含p6真实环境脚本响应、终步跳过及E版本审计。p6开发配置零API就绪检查通过。独立审阅通过，未发现阻塞问题；测试前后代码与测试文件散列一致。本机详细证据位于~/.cache/alfworld-c-memory-structure-20261129，包括上轮文件备份、token对照、反馈复算和测试日志。原始轨迹及离线真值不入库。上轮六例和Schema草案继续保留，个人学习指南仍待用户验收。

本轮无新增模型API请求，无新训练任务；原26局排除集合不变。未来真实效果验收应先固定新的公开训练检验例并登记，再区分旧失败例回归与新样本验证；当前不能把本轮工程通过写成真实模型语义通过。
