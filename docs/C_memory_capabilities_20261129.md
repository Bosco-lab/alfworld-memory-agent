# M5零API回归与M4分项能力集交付说明

日期：2026-11-29

> 本文记录修复前检查点。随后已完成M5异类型目标绑定恢复，同一40例现为40/40、恢复6/6；原历史结果保留。最新行为、隔离验证和复现见[C_m5_recovery_20261129.md](C_m5_recovery_20261129.md)。

本轮完成现有M5检查与M4测试材料准备，没有调用付费API，也没有修改在线记忆逻辑。40个分项用例中，M5通过34个正常更新用例，6个已有错误绑定的恢复用例全部未通过。M4只准备了输入，未获得新模型回复，不能报告M4通过率或宣称加热任务已改善。

## 范围与版本

基于本地cd-handoff-20261124、main基线db5300bb6c9bef7faeafe757c01c98c89b953a87及此前未提交的C交付继续工作。memory-v1、M4/M5在线更新器、operations逐条处理、默认memory-p3 / memory-render-v1、锁定模型及依赖均保持原样。本轮不提交、不推送；个人学习指南仍待用户验收后单独生成。

新增文件：
- analysis/memory_capabilities.py：独立用例校验和评分。
- scripts/check_memory_capabilities.py：validate、m5、prepare-m4三个纯离线入口。
- tests/test_memory_capabilities.py：评分、防泄漏与现有M5回归。
- examples/memory_capabilities/下三份JSON：人工合同、历史失败、新训练公开反馈。
- configs/tasks/c_memory_capability4_train_20261129.txt：四个新增开发任务。
- docs/C_memory_capabilities_plan_20261129.md及本说明；README和任务README同步登记。

## 检查一：现有M5

### 既有公开动作链重建

读取上一轮p3/p6对照的6条轨迹（3个不同任务），从M5初始化开始按原公开动作及反馈重建264次更新。为与M4记录口径对齐，另排除6个未执行M4记忆更新的终步，得到258次可比更新。

| 已检查项目 | 正确 / 可评估 |
|---|---:|
| opened | 498 / 498 |
| searched.found | 1215 / 1215 |
| 对象位置 | 1245 / 1245 |
| 对象状态 | 166 / 166 |
| holding | 258 / 258 |
| at | 258 / 258 |
| 子目标绑定 | 48 / 48 |
| 子目标完成证据 | 48 / 48 |

关闭后历史保持11/11，成功拿取后移除found中的旧条目8/8。264次规则反馈覆盖均为full；调用者输入未被修改。

这些数字是该批轨迹中可判定条目的检查结果。旧Cup加热的两条动作链没有拿到Cup，M5保持目标todo且不绑定Mug，目标绑定可评估分母为0，不能称该任务绑定100%正确。轨迹也未覆盖冷却、灯下查看和双物体完整处理链。没有让M5自己选择动作，不能由本检查推导M5任务成功率。

### 40例独立能力检查

| 用例主要能力 | M5通过 / 总数 |
|---|---:|
| 反馈覆盖 | 5 / 5 |
| 搜索历史保持 | 11 / 11 |
| 动作后的多字段联动 | 7 / 7 |
| 正常目标绑定 | 5 / 5 |
| 进度保持与切换 | 6 / 6 |
| 已有错误记忆恢复 | 0 / 6 |
| 合计 | 34 / 40 |

按来源分开：人工合同20/22，新训练公开反馈14/14，历史错绑恢复0/4。6个失败全部进入分母，没有跳过。全40例均无执行异常、非法操作或未允许字段变动；失败来自目标语义断言。

两个有代表性的恢复缺口：
1. 原记忆误将Mug的所有目标标为完成，随后真正拿起Cup。M5能更新手持和Cup事实并重置加工进度，但place目标仍保留done及Mug绑定。
2. 原记忆已错绑Mug，随后成功放下Mug。M5正确更新Mug位置、holding、found及放置时间，却保留Cup目标上的Mug完成状态和绑定。

四个历史关闭/再观察样例中，M5均正确处理柜门状态并保留搜索历史，但不撤销find/take的错误Mug完成状态。结论是“现有M5正常更新通过本批检查，但没有通用污染恢复能力”。本轮只记录问题，未修改规则，更未把M5纠错接入M4。

## 准备二：M4分项能力测试集

固定40例、515条独立人工断言：

| 来源标识 | 数量 | 用途 |
|---|---:|---|
| synthetic_contract | 22 | 合同诊断，包含正常行为与2个污染恢复边界 |
| historical_regression | 4 | 已参与分析的旧Cup/Mug失败回归 |
| new_train_probe | 14 | 来自4个新训练任务的公开反馈片段 |

新任务包含Cup加热→Shelf、Spatula清洗→Drawer、Egg冷却→Microwave、双AlarmClock→Dresser。采集共20个公开环境动作，用于开关、观察、非目标拿取与放置；使用任务类型并不意味着该类型的加工或完整任务已经通过。每例动作前记忆是根据公开短链手工构造的相关记忆，未将M5输出当作答案。历史和人工用例不是独立测试集，新训练例也是开发探针。

样例含公开task、step、command、feedback和memory_before；source只供离线溯源。断言使用JSON Pointer，支持：
- equals：严格JSON等值，区分布尔值、数字、缺失和null。
- set_equals：忽略列表顺序，但不忽略丢失或重复元素。
- unchanged、absent、length_equals：保留字段、字段不存在和精确长度。
- one_of：合同允许的有限备选值，例如未完成目标可暂未绑定或绑定正确Cup；不允许任意Mug。
- contains：失败condition须保留真实反馈，允许附带上下文。

allowed_change_paths只限定哪些位置允许变化；变化值仍须符合断言，其他改动按副作用记失败。完整通过还要求memory-v1合法、更新未失败、无非法operations。评分器不改写记忆。逐例结果和按来源、主要能力、断言维度的分项统计同时保留；各维度断言数不是独立样本量。

默认memory-p3的40例各准备3次，共120条材料，model_execution_status=not_run、api_requests=0。每例三个重复的公开消息一致，仅离线repeat_id不同。模型消息仅由原build_memory_messages接收task、Plan、memory、step、command、feedback组装；来源、断言、允许变更路径、评分、隐藏事实和专家动作均不注入。

prepare-m4没有请求发送或响应导入执行功能。日后授权真实运行时，需要另行落实重复实验的缓存隔离、逐次费用登记和回复经原补丁处理器还原后的评分；缓存命中不能视为三个独立真实采样。本轮不增加付费执行器或更改预算登记。

### 样例审阅修正

初版人工反馈误将说明性in/on写成字面环境输出。现已按本机ALFWorld的实际模板改为You move ... to ...，预期状态转移未降低。失败condition原先限定裸文本，合同实际上只要求字符串，现允许带上下文但必须保留明确失败反馈。另补全允许变化字段的值约束，防止Cup目标被任意Mug污染后仍评分通过。旧稿和首次结果留在本地证据目录；最终结论只使用修正版。

## 复现与输出

在WSL项目根目录执行，每次使用新的空输出目录：

~~~bash
PYTHON_DOTENV_DISABLED=1 .venv/bin/python scripts/check_memory_capabilities.py validate --output-dir /tmp/c-memory-check-validate
PYTHON_DOTENV_DISABLED=1 .venv/bin/python scripts/check_memory_capabilities.py m5 --output-dir /tmp/c-memory-check-m5
PYTHON_DOTENV_DISABLED=1 .venv/bin/python scripts/check_memory_capabilities.py prepare-m4 --prompt-version memory-p3 --repeats 3 --output-dir /tmp/c-memory-check-m4
~~~

可用--cases提供一份或多份JSON。输出目录非空时拒绝覆盖。validate/prepare成功返回0；m5全部通过返回0，存在能力失败返回1，配置错误返回2。本报告所对应修复前源码的全40例m5返回1，并在results.json记录6例恢复失败；这是保留的历史结论。后续恢复修复已让当前源码返回0，详见最新修复说明。

所有模式写manifest.json，包含用例与源码SHA256；m5另写results.json；prepare-m4另写requests.jsonl及其SHA256。本机本轮交付证据：
- ~/.cache/alfworld-c-memory-capabilities-20261129/delivery-m5/
- 同级delivery-validate/与delivery-prepare-m4/
- m5-existing-audit.json：既有6条动作链检查。
- fresh_sources/：任务选择、20个公开动作、作者说明与独立来源核验。
- contract-case-authorship.md、contract-failure-audit.md：人工预期与修正依据。
- delivery-offline-execution.json：网络/模型构造拦截器记录；实际拦截尝试0。

这些机器结果和原始轨迹仅在本地，不加入团队仓库。正式仓库只包含最小公开用例、工具、测试与中文说明。

## 给D/E的对接说明

本轮memory-v1、日志顶层及memory_update接口不变。新增memory-capabilities-v1是离线测试文件格式，memory-capability-run-v1是本工具报告格式，不能当作在线记忆版本。评分严格区分“正常避免错绑”和“恢复既有错绑”，不将子目标完成证据正确率代替目标绑定正确率。

新4任务已登记，开发任务排除并集由28增至32。E抽后续闸门时需加入c_memory_capability4_train_20261129.txt；本轮未修改已有正式任务清单，已有冻结闸门需由E核对交集并按冻结流程处理。

## 验证与交付状态

完整离线测试914项及84个子测试通过，零跳过，耗时68.46秒；本轮新增67项测试（其中34个正常M5用例）。新增检查覆盖空补丁、历史误清除、过期found、错误绑定、数组路径边界、重复元素、非法JSON、输入别名、金标准泄漏、模型/网络构造禁止和非空输出保护；独立审阅发现的问题均有修正及回归证据。

零新增付费请求，历史累计仍为0.8260738元；剩余额度不是本轮调用授权。在线代码与旧费用登记共29个受保护文件散列不变；交付运行的用例和源码散列与当前文件一致，git diff --check通过。证据见本地bookend-check.json及各delivery目录manifest。本轮没有宣称修复Cup/Mug错绑、恢复所有污染记忆或提高加热任务成功率。
