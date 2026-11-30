# C 与远程 main 的冲突预检

日期：2026-11-30。以下保留同步前冲突预检记录。

后续结果：用户已确认本报告方案，工作区现已快进至eabfab0，保留E候选说明与C32局登记，全部本地修改保留；1244项及84子测试通过。详见C_main_sync_20261130.md。尚未新建提交或推送。下文“未合并／等待确认”均描述预检时状态，不再是当前待办。

## 实际获取的版本

- 当前分支：cd-handoff-20261124。
- 当前HEAD：73de3cdb5728de1d8e5e8dc512818178e15c0c53，保留此前C未提交修改。
- 本次实际获取origin/main：eabfab0ed6cda1b77e5e9adeae981245863eee01，包含E的PR15。
- 获取命令为git fetch --no-tags origin main，仅更新远程引用。已提交历史可以快进，但这不代表未提交文件可以直接覆盖。

上游相对当前HEAD新增或修改15个文件，主要为E候选清单、排除审计、生成器、run_audit、测试及文档。没有上游生产代码与本地已修改生产代码的同文件重叠。C本地memory.py、memory_ports.py和memory_rules.py的既有修改仍未提交，不能据此说团队main已经使用C修复。

## 冲突检查结果

| 路径 | 本地和上游关系 | 临时三方合并结果 |
|---|---|---|
| README.md | 双方都有修改 | 可自动合并；须同时保留C交付说明与E新增登记 |
| configs/tasks/README.md | 本地将排除范围扩为32局；上游新增E候选说明并保留26局 | 1处文本冲突，待按下述方案确认 |
| 其他上游文件 | 不与本地已修改文件重叠 | 无同文件文本冲突 |
| 本地未跟踪文件 | 与上游新增路径比较 | 未发现覆盖碰撞 |

检查在本地临时目录使用base/current/remote副本执行git merge-file，不在实际工作区启动merge。没有冲突标记写入团队文件，HEAD仍未改变。

## 建议的具体解决方式

保留E新增的候选目录说明，同时保留C的32局排除登记和两份新增清单。冲突段建议合并为：

~~~markdown
E 2026-11-30：e_gate_candidates_20261130/提供六十局候选及首轮二十局建议子集（TXT/JSONL）、配对约定、游戏哈希、排除复核和文件校验。两者均待团队确认，不替代正式冻结。E本次已入库的排除审计覆盖原26局；C补充后的32局已核对与这60/20局无交集，生成器登记与审计文件仍待E更新。

D本地补充（2026-11-24）：train.jsonl / valid_seen.jsonl / valid_unseen.jsonl已包含3553 / 140 / 134个可用任务；用scripts/build_task_manifests.py --check校验，详情manifest_summary.json。d_pilot1_train.txt复用trial5_train.txt首局，不增加开发任务。当前C登记的开发任务并集为32局，见下方五份排除清单。
~~~

这份文本是待采用方案；当前configs/tasks/README.md尚未替换为合并结果。同步main时应保留全部C修改，不重置分支、不重复应用旧stash、不改写已有提交。

## 除文字冲突外，还存在排除登记差异

远端eval/gate_handoff.py的REGISTERED目前只有trial5_train.txt、tuning20_train.txt、cd_spoon1_train.txt；CROSSCHECK只有cd_memory_p3_dev3_train.txt、d_pilot1_train.txt。两份新增C清单既不在REGISTERED，也不在CROSSCHECK。

因此仅把两份TXT放进仓库或将README改成32，并不会使生成器自动排除它们。给E的说明已请求：扩充生成器登记及回归、按32局重新核对exclusion_audit.json和manifest.json及其SHA256，保留旧26局版本的来源记录。该事项由E维护模块衔接，不在本轮擅自修改E代码或既有候选产物。

本次直接读取远端eabfab0的真实TXT文件，验证60局、20局与C的32局排除集合均无交集；因此没有发现由这6个新增任务造成的当前名单污染。名单是否正式冻结仍须团队确认。

## 验证与证据

本轮修改范围为交接与审计说明及README索引，没有修改运行代码。未合并PR15，因此此前1238项测试、84子测试只证明73de3cd加当时C本地实现，不能写成已通过最新main验收。合并完成后应按影响范围验证E生成器/版本审计，并按仓库推送检查清单执行全套。

本地证据根：/home/char/.cache/alfworld-c-gate-handoff-20261130。

- fetch-main.log：实际获取结果。
- conflict-preflight.json：同文件重叠、文本冲突及路径碰撞检查。
- merge-preview/：临时三方合并预览，未应用；configs__tasks__README.md/resolved-proposal.md是已备好的具体解决稿。
- remote-candidate-exclusion-check.json：读取真实远端文件的32局交集核验。
- source-before.json、tracked-before.patch：本轮工作前源码登记及已有修改。
- delivery-manifest.json：最终文档、来源和未改动核验。

本次不批准正式实验参数或费用，不发起API请求，不向组员发送消息。实际合并等待用户对本报告解决方式的确认。
