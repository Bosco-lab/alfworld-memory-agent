# configs/tasks：任务清单

这里放实验用到的局列表。每个文件每行一个 `task_id`，格式与 `agent/env.py` 的 `parse_game_metadata` 一致（`任务文件夹/trial文件夹`，相对于 `$ALFWORLD_DATA/json_2.1.1/<split>/`）。

> D 的三份正式任务清单（train 3553、valid_seen 140、valid_unseen 134，附任务类型和 sha256）、A 的数据包校验清单 `data_sha256.txt`、E 的闸门 60 局子集，之后也放在这里。

## 已有文件

E 2026-11-30 补充：**当前开发排除并集为 32 局**，新增 C 的 `c_memory_p6_pilot3_train_20261129.txt`（3 局，其中新增 2）和 `c_memory_capability4_train_20261129.txt`（4 局，均新增）。生成器已登记两份新来源；更新元数据位于 `e_gate_candidates_20261130_exclude32/`，60／20 任务与配对数据不变。旧目录为 26 局历史快照。详见 [E10](../../docs/E10_32局排除与C指标接入口径.md)。

E 2026-11-30：`e_gate_candidates_20261130/` 提供六十局候选及首轮二十局建议子集（TXT / JSONL）、配对约定、游戏哈希、排除复核和文件校验。两者均待团队确认，不替代正式冻结。详见 [E09](../../docs/E09_闸门候选与首轮20局.md)。

D本地补充（2026-11-24）：train.jsonl / valid_seen.jsonl / valid_unseen.jsonl已包含3553 / 140 / 134个可用任务；用scripts/build_task_manifests.py --check校验，详情manifest_summary.json。d_pilot1_train.txt复用trial5_train.txt首局，不增加开发任务。当前C登记的开发任务并集为32局，见下方五份排除清单。

| 文件 | 局数 | 数据集 | 用途 | 负责人 |
|---|---|---|---|---|
| `trial5_train.txt` | 5 | train | B07 端到端试跑（M1、M2）用过的局 | B |
| `tuning20_train.txt` | 20 | train | B09 验收用过的局；**建议作为 B11 调参的固定 20 局** | B |
| `cd_spoon1_train.txt` | 1 | train | C/D历史勺子任务及memory-p2/p3提示开发，额外排除 | C / D |
| `cd_memory_p3_dev3_train.txt` | 3 | train | 原trial5子集，用于C/D三类型开发，不增加排除数量 | C / D |
| `c_memory_p6_pilot3_train_20261129.txt` | 3 | train | 2026-11-29 p3/p6固定开发检验：1个旧加热回归和2个新任务；新增2个排除项 | C |
| `c_memory_capability4_train_20261129.txt` | 4 | train | C零API能力集公开反馈采集：加热、清洗、冷却、双物体各1个新任务；新增4个排除项 | C |

### `trial5_train.txt`

- 生成方式：`scripts/trial_m1m2.py` 的 `pick_games(n=5, seed=0)`，按任务类型轮流各抽 1 局。
- 覆盖 5 种类型：放置、灯下查看、清洗、加热、冷却（没有"拿两个"）。
- B 曾经根据这 5 局的失败试改过提示词（已撤回），所以**这 5 局不适合再用来评估提示词**。

### `tuning20_train.txt`

- 生成方式：`pick_games(n=20, seed=1)`，按任务类型轮流抽取，排除 `trial5_train.txt` 里的 5 局。
- 覆盖 6 种类型：放置 4、灯下查看 4、清洗 3、加热 3、冷却 3、拿两个 3。
- 已在上面跑过 M2（提示词 p1）：成功 15/20，JSON 解析 488/488。
- 方案 5.7 节要求调参用"训练集中不在闸门子集里的同一组 20 局"，这 20 局可以直接当作这组局。

复现：

```bash
python -c "
import os
from scripts.trial_m1m2 import pick_games
from agent.env import parse_game_metadata
d = os.environ['ALFWORLD_DATA']
t5 = [parse_game_metadata(g, d)['task_id'] for g in pick_games(d, 5, 0)]
t20 = [parse_game_metadata(g, d)['task_id'] for g in pick_games(d, 20, 1, frozenset(t5))]
print(t5 == open('configs/tasks/trial5_train.txt').read().split(), t20 == open('configs/tasks/tuning20_train.txt').read().split())
"
```

## 历史 26 局登记参考

以下三份来源及示例用于复核旧版。当前生成器还必须加入上方两份 C 新来源，取唯一任务并集 32 局；不要只用此历史示例生成当前排除元数据。

方案要求调参局和闸门局分开（5.7 节）。E 从训练集抽闸门的 60 局分层子集时，请排除下面五个文件并集中的全部32局：

- `trial5_train.txt`（5 局）
- `tuning20_train.txt`（20 局）
- `cd_spoon1_train.txt`（1 局；不属于前25局）
- `c_memory_p6_pilot3_train_20261129.txt`（3局，其中1个旧回归与trial5重叠，2个新训练检验任务）
- `c_memory_capability4_train_20261129.txt`（4局，与前28局不重叠；只采集公开动作反馈，未调用模型）

```python
exclude = set()
for name in ("trial5_train.txt", "tuning20_train.txt", "cd_spoon1_train.txt", "c_memory_p6_pilot3_train_20261129.txt", "c_memory_capability4_train_20261129.txt"):
    exclude.update(open("configs/tasks/" + name).read().split())
assert len(exclude) == 32
```

原三个文件之间没有重叠；新增p6清单与trial5重叠1局。历史使用依据见 `docs/memory_operations_p2.md`、`docs/memory_operations_p3.md`；原train/valid_seen/valid_unseen任务清单不变。以后如果再有人在训练集上用局调过东西，请把局列表也放到这里，并在上表登记。

## 2026-11-29 p6对照登记

新加热和清洗任务从train.jsonl的相应类型中排除原26局后，按sha256('c-p6-pilot-20261129:'+task_id)排序取第一项；选择时未读取专家轨迹或隐藏事实。任务在模型调用前固定，仅作开发检验，不是独立测试集。E后续抽闸门须在现有--exclude参数中加入新文件。全部3局各比较p3/p6，预算触发可提前停止；不因此替换任务或自动重跑。详见docs/C_memory_p6_pilot_plan_20261129.md。


## 2026-11-29分项能力集登记

新4任务从train.jsonl按加热、清洗、冷却、双物体类型分别选取：先排除既有28任务，再按sha256('c-memory-capabilities-20261129:'+task_id)排序取首项。仅使用公开可执行动作采集20个动作反馈，整理成14个单步输入；未读取专家策略或隐藏事实，未调用模型。该14例是开发能力探针，不是正式独立测试集；任务类型不等于相应加工能力已被测试。

后续E抽闸门时须将本清单加入已有--exclude参数。已生成的正式清单本轮未修改，不能假定旧闸门已经自动排除这些任务；若E已有冻结清单，需核对交集并按团队冻结流程处理。详见docs/C_memory_capabilities_20261129.md。
