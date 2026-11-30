# C 核心功能复验与 M4 冒烟证据审计

日期：2026-11-30

本次完成训练集全量任务解析核验，以及当前 M5 的专家、随机策略各20局实机复验。2557步反馈全部被识别，旧事实指标无错误；JSON/NL在受检预算内均未超限。M4现有默认的历史真实轨迹可供回归，但不能拼成当前main正式配置的5局冒烟。拟用配置与后续调用仍待确认。按v7，5局训练冒烟在正式冻结前完成；闸门后修改的配置冻结前补跑。本轮没有新付费授权。

## 范围与版本

工作区基于main 73de3cdb5728de1d8e5e8dc512818178e15c0c53，保留此前本地修复；不是该提交的干净检出。数据合同仍为memory-v1，M4默认memory-p3 / memory-render-v1。本次没有修改生产代码或测试代码，没有新增模型请求、提交或推送。

验证期间的10个直接相关源码/任务文件SHA256在core-validation-source-before.json与core-validation-source-after.json中完全一致。M5规则文件SHA256为6a0c0ba8cf98a8c4aa1c21185e93604a54bef62983875e5376f58f9422666317。后续若修改渲染或更新逻辑，应按影响范围补验，不能将本次数据当作任意后续版本的证明。

所有命令在WSL Ubuntu-24.04的项目venv中执行，移除环境中的API Key，设置PYTHON_DOTENV_DISABLED=1、HF_HUB_OFFLINE=1、TRANSFORMERS_OFFLINE=1和ALFWORLD_DATA=/home/char/alfworld_data。运行路径只创建规则更新器，未实例化模型客户端；报告记录真实API请求为0。

## 任务解析与初始子目标

既有validate_plan_types.py对团队合格train清单全量核验，3553个游戏、3553条可见任务句全部与路径任务类型一致，准确率100%，无解析错误。

另以本地只读核对脚本对同3553条任务句逐一检查：

| 检查项 | 匹配 / 核验 |
|---|---:|
| task_type | 3553 / 3553 |
| object_type | 3553 / 3553 |
| receptacle_type（灯任务为null） | 3553 / 3553 |
| lamp_type（非灯任务为null） | 3553 / 3553 |
| 初始子目标kind顺序及todo/null/null | 3553 / 3553 |

解析器始终只接收公开任务句。路径中的对象、目的地或灯类型只作为离线标签，没有进入build_plan输入。初始具体对象与工具/容器实例保持未知；不能把类型识别通过解释成已经发现某个具体实例。

| 任务类型 | 全train游戏 | 本次每种策略使用游戏 |
|---|---:|---:|
| look_at_obj_in_light | 308 | 4 |
| pick_and_place_simple | 790 | 4 |
| pick_clean_then_place_in_recep | 650 | 3 |
| pick_cool_then_place_in_recep | 533 | 3 |
| pick_heat_then_place_in_recep | 459 | 3 |
| pick_two_obj_and_place | 813 | 3 |

## M5 轨迹复验

固定已有tuning20_train.txt，专家handcoded与random各运行相同20个训练任务。每局上限100个动作，随机种子42。输出40份原始JSONL及40份带记忆的JSONL，每局均先精确重放，再按公开命令与反馈重建M5记忆；真值只在更新后用于离线评价。

| 项目 | 结果 |
|---|---:|
| 专家局数 / 动作数 | 20 / 557 |
| 随机局数 / 动作数 | 20 / 2000 |
| 合计局数 / 动作数 | 40 / 2557 |
| 捕获异常或跳过 | 0 |
| 未识别反馈 / 全部执行反馈 | 0 / 2557 |
| 逐片段coverage=full | 2557 / 2557 |
| 未覆盖率 | 0%，低于2% |
| 原始与带记忆日志核心字段逐行一致 | 40局全部一致 |

一次反馈可以包含多个事件，因此事件计数不能相加当作反馈分母。本次事件包括arrive 1888、contents 1449、closed_receptacle 617、look 188、open 74、close 51、take 54、move 35、toggle 8、clean/heat/cool各3，以及examine、inventory、help等。未覆盖率的分母是2557条实际反馈，不是全部语法模板数量或代码覆盖率；未在轨迹中出现的失败模板仍需独立边界测试，不能凭0%推断所有句式已经实测。

专家18/20局获胜，两个双物体任务达到100步上限而未完成，均保留在验收数据中：RemoteControl→ArmChair、Pencil→Desk。random 20局均到100步。这里验证规则更新与回放，不以策略完成数替代记忆正确性，也不把手写专家成绩当作M5模型决策成功率。

### 已有评分口径下的结果

| 声明类别 | 正确 / 已评分 |
|---|---:|
| 对象位置 | 41936 / 41936 |
| 正向状态 | 81 / 81 |
| holding | 2557 / 2557 |
| Agent位置 | 2536 / 2536 |
| opened | 13788 / 13788 |
| 旧关键召回 | 5743 / 5743 |
| found | 40596 / 40596 |
| 已声明done的子目标绑定 | 2959 / 2959 |
| 完成证据 | 2068 / 2068，另891项未评估 |

旧关键错误步骤与局数均为0。上述计数包含跨步重复声明，不是独立实验样本。

这些指标沿用memory-accuracy-v1 / memory-semantics-v1，范围有限：旧关键召回只覆盖手持、已观察目标位置与所需正加工状态；旧绑定只评分done；验证脚本没有给完成证据评分传入完整历史前缀，因此891项未评估不能算对，也不能算错。本次不据此宣称新增主线评测中的全部语义、历史保持或召回要求已经验收；新版指标由独立版本报告补充。

## JSON/NL与预算

对全部2557个动作后记忆分别渲染JSON/NL，各验证100、300、600 token及不限预算四档，共20456次渲染检查，无预算异常。完整视图的NL/JSON token比最小1.1008403361、最大1.1968503937，2557个样例均在0.8–1.25范围内。

比值使用B锁定的Qwen分词器，比较同一份未裁剪记忆；不通过增删内容凑比值。有限预算下两种格式可能保留不同记录，不能用未裁剪比值证明裁剪后完全等信息。100/300/600是工程验证档位，正式档位仍由团队闸门决定。本次尚未运行新增的子目标消融。

## M4 真实冒烟证据与限制

只读审计两轮已有真实日志中的默认memory-p3 / memory-render-v1，均为公共p3、快照模型、M4-V、K=3、开发预算300 token、100步：

| 历史批次 | 默认版本真实局数 | 步数 | 说明 |
|---|---:|---:|---|
| c_memory_pilot_20261127 | 3 | 112 | 普通放置、清洗、Cup加热 |
| c_memory_p6_pilot_20261129 | 3 | 132 | Cup加热、Tomato加热、Lettuce清洗 |

合计6局、5个不同任务。受检核心日志字段齐全，动作格式错误步数0、记忆整次失败0、思考调用0、输出截断调用0；共2条非法补丁仍应保留记录。成功或失败本身不是冒烟通过的唯一标准。

不能把这6局拼接为当前main的5局正式冒烟：它们来自不同批次和源码状态，使用M4-V而非任意其他M4配置；当前memory_loop.py、runner和统一入口已变化。原始三局批次不各自满足每配置5局要求，工程离线假模型也不替代真实调用。当前状态为“已有历史真实开发证据；待团队确认拟用配置后按授权执行5局真实冒烟；闸门后改过的配置冻结前补跑”。本次未为补证据调用API。

## 复现命令

在项目根目录，并先设置前述离线环境变量：

    .venv/bin/python scripts/validate_plan_types.py --data-dir /home/char/alfworld_data --output /home/char/.cache/alfworld-c-mainline-20261130/plan-training-check.json

    .venv/bin/python scripts/validate_c_memory.py --data-dir /home/char/alfworld_data --tasks configs/tasks/tuning20_train.txt --max-steps 100 --output-dir /home/char/.cache/alfworld-c-mainline-20261130/validation40

第二条会创建新的带时间戳输出目录；已有本次结果可直接复核，无需重复运行。

## 证据索引与交接状态

本地证据根：/home/char/.cache/alfworld-c-mainline-20261130。

- plan-training-check.json：原脚本全训练类型核验。
- check_plan_fields.py、plan-fields-check.json：独立字段与初始子目标核对。
- validation40/run_20261130T004232Z/summary.json及同目录80份JSONL：本次40局轨迹与原验收汇总。
- audit_core_validation.py、core-validation-audit.json：逐局原始/记忆日志对齐、分母重算、40局文件SHA与渲染计数。
- core-validation-source-before.json、core-validation-source-after.json：运行期间源码冻结核对。
- core-validation-commands.json、plan-training.log、m5-validation40.log：命令和实际输出，实机验证耗时510.82秒。
- m4-smoke-evidence-audit.json：历史默认M4逐局来源、SHA、版本与错误统计。

本地轨迹可供D/E复核，尚未发送给组员；原始日志不加入团队仓库。后续交接应提供路径或团队约定的私有归档位置。本次完成工程复验，不宣称正式实验冻结、真实5局冒烟或研究结果已完成。
