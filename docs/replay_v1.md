# D：离线重放 offline-replay-v1

## 这一步做什么

`agent/replay.py` 按 A 的已有 JSONL 轨迹重新载入同一个游戏，逐条执行原命令，核对结果，并导出每一步环境真实事实。它不调用模型、不重做决策、不改写无效命令，也不把真实状态交给在线 Agent。

“重放一致”与“任务成功”是两个独立结果：专家轨迹可以一致且成功；随机轨迹也可以一致但未成功。日志在第 50 步结束不意味着环境 done=true，不能把外部步数上限误当成环境成功或终止。

## 运行命令

在小组项目根目录激活 Python 3.11 环境后：

```bash
python scripts/replay_logs.py \
  logs/samples/handcoded_sample.jsonl \
  logs/samples/random_sample.jsonl \
  --data-dir "$ALFWORLD_DATA" \
  --output-dir logs/d_replay
```

每次创建一个新时间戳目录，包含每份轨迹的 `.facts.jsonl` 和整体 `summary.json`。输入路径请只传原始轨迹，不要把导出的 facts 日志再当作输入。

CLI 默认使用 A 的 `configs/tasks/data_sha256.txt` 校验游戏文件。退出码为 0 表示所有输入都重放一致，1 表示至少一个输入不一致或报错。错误会写入 batch summary，不能把它当作一次 Agent 任务失败。

## 输入和检查范围

当前支持 A 的逐步日志格式（样例 schema 为 ae-sample-v2-draft）：每行包含 step、command、gamefile、task_id、task_type、split、run_key、observation、feedback、动作前后可执行命令列表、won、done、is_invalid_action。

- 步号必须从 1 连续递增，各行属于同一局。
- gamefile 必须位于指定数据目录内；路径与 A 的 task_id/type/split 解析结果一致。
- command 保持 A 的规范化格式；若提供 raw_command，其规范化结果必须与 command 相同。
- 相邻行的 observation/feedback、可执行列表必须衔接，已结束的局不能再有动作。
- 重放前比较 observation 和动作前可执行列表；重放后比较 feedback、动作后列表、won、done、is_invalid_action、command。
- **反馈逐字比较，包含空白；可执行列表也比较顺序。** 不通过删空格、排序或改写日志来掩盖差异。

第一次出现差异就停止，记录 step/phase/field/expected/actual。动作前差异不会再执行该步；动作后差异会记录该步实际已执行，但它不计入 matched_steps。

不支持的日志格式、缺字段、校验码不一致会明确报错，不静默丢掉行。新 runner 如果采用不同的起止事件格式，应先写显式适配器，再使用这里的核验逻辑。

## facts 与在线环境的隔离

`ReplaySlotEnv` 继承 A 的 `AlfworldSlotEnv`，仅在离线子类中启用 `EnvInfos(facts=True)`。A 的 env.py 和返回字段未修改，在线状态不增加 facts/truth。两个类继续使用相同的 AlfredDemangler(shuffle=False)、AlfredInfos 和槽位复用方式。

当前 TextWorld PDDL 后端返回的 facts 已经使用可读实体名称，例如 alarmclock 2。它不提供普通 TextWorld 的 game 字段，因此代码不依赖 game.infos，也不从 private _facts 猜映射。

只按谓词名**精确匹配**导出：

```text
holds, inreceptacle, opened, isclean, ishot, iscool,
istoggled, atlocation, receptacleatlocation
```

因此 not_ishot、new-axiom@... 和其他谓词不会误算为正向状态。每个事实保存 predicate 和 arguments（name/type），去重并稳定排序。谓词参数个数异常时停止，不猜测新版本含义。

## 输出结构

每份 facts JSONL 有以下记录：

1. `initial`：第 0 步的反馈、可执行列表、facts 和 truth。
2. `step`：实际执行命令、反馈、前后 facts/truth、是否与原日志一致。
3. 必要时的 `divergence`：动作执行前发现的差异。
4. `summary`：总体结果、计数、首次差异、来源与版本。

step 的关键字段是 `facts_before` / `facts_after`、`truth_before` / `truth_after`，便于分别核对更新前、更新后的记忆。不要把 facts_after 当成决策前已知信息。

truth 是 facts 的便捷投影：

| 字段 | 解释 |
|---|---|
| held_objects | 当前手持物体列表 |
| object_locations | 物体到位置列表的映射；手持位置为 hand |
| agent_locations | Agent 到物理 loc 编号的映射 |
| receptacle_locations | 容器到物理 loc 编号的映射 |
| at_receptacles | 与 Agent 同处一个物理位置的全部容器 |
| opened_receptacles | opened 为真的容器 |
| clean_objects / hot_objects / cool_objects | 对应正向加工状态为真的物体 |
| toggled_objects | istoggled 为真的物体 |

同一物理位置可能对应多个抽屉，因此不把 at_receptacles 强行压成一个柜子名。opened 列表缺少某个容器也不能单独证明它是“可开关且关闭”的容器；评估时需要注意谓词适用范围。

facts 包含尚未观察到的物体位置，这些数据只给离线指标和误罚分析使用。后续若构造“已观测真值记忆”，还必须根据历史可见反馈另做可见性筛选。

## 汇总报告的使用

- `replay_matched`：完整原命令序列是否通过比较。
- `expected_steps / executed_steps / matched_steps`：原日志长度、实际执行数、完整比较通过数。
- `recorded_final_won / replayed_final_won`：原轨迹与重放各自的任务成功状态。
- `gamefile_checksum_verified`：本次是否与指定基线核对游戏哈希。
- 来源日志 SHA256、游戏 SHA256、ALFWorld/TextWorld 版本、A 环境模块哈希和 replay 模块哈希用于复现定位。

评测输入应先要求整份报告 replay_matched=true，不能把中途发生差异后的结果混入统计。Python 函数 `replay_trajectory` 可供批处理复用；若直接调用而未传 expected_game_sha256，报告会明确记录未校验基线。正式分析优先使用默认会校验基线的 CLI。

## 测试

```bash
python -m unittest discover -s tests -p 'test_replay.py' -v
python -m unittest discover -s tests -v
```

测试包括 A 的 11 步专家与 50 步随机轨迹、复用同一环境对象、正负谓词区分、同位置多个容器、无效动作原样重放、差异停止、日志断链、文件路径和校验码错误。

另有真实训练环境中的温度回归：用专家策略到达加热动作，再前往冰箱冷却同一物体，确认 iscool 为真且正向 ishot 已消失。专家只用于这个独立测试；日志重放不会调用专家来修改原命令。

这一步不计算 C 的记忆准确率、D 的规则误罚率或任务进度率；它提供这些指标需要的已核验状态。SC 投票与 API 联调仍是后续工作。
