# D 正式集离线复核与 A/E 交接（2026-12-05）

本次提交补充正式实验结束后的离线复核代码、21 项测试、紧凑结果和交接材料。它不修改在线 `verifier-v3`、正式 YAML、冻结 profile、原始日志、成功率或原正式 tag。分析输入仍是 A 发布的 4,360 局正式材料；D 覆盖其中所有 M4-V、M5-V 和 M4-SC。

## 入口与交付

- [给 A 的 PDF](d_formal_audit_20261205/给A_正式集验证器与SC审计交接_D_20261205.pdf)：报告数字、案例定位及解释边界；同目录提供 TXT。
- [给 E 的 PDF](d_formal_audit_20261205/给E_正式集D独立审计与复算交接_20261205.pdf)：分母、未知项、上下界、投票与配对结果；同目录提供 TXT。
- [复算代码与测试](../scripts/formal_audit_20261205/)；[紧凑结果与回执](../reports/d_formal_audit_20261205/)。
- [完整审计交接 Release](https://github.com/Bosco-lab/alfworld-memory-agent/releases/tag/d-formal-audit-20261205)：ZIP 含逐步/逐候选压缩数据、完整索引、代码、文档及 36 项文件哈希。
- [A 的原始正式 Release](https://github.com/Bosco-lab/alfworld-memory-agent/releases/tag/formal-freeze-v3-r2-20261203)：完整原始轨迹和核心 ZIP，不在本次提交中重复存放。

完整交接包：`D_正式集验证器与SC审计_AE交接包_20261205.zip`，4,523,674 bytes。

```text
SHA256 157e53b424a60f4bcf061d96e69409f6115003b7f85f4268adf8d50fd6e4f765
```

## 主要结果及口径

| 组别 | 局数 | 步数 | 环境、渲染、选择复现 |
|---|---:|---:|---|
| M4-V | 542 | 14,167 | 全部一致 |
| M5-V | 274 | 7,181 | 全部一致 |
| M4-SC | 274 | 8,968 | 全部一致 |

M4-V 含 must/r0 274 局和 should/r1-r2 268 局；主效应比较仅使用相同 mid/must/r0 的 274 个任务，重复局单列。

- V 相对初始首候选共改选 5,241 步；软评分相对末轮第一个合法候选改选 4,580 步（含重生成后评分）。两组最终非法动作均为 0。
- 实际扣分事件 17,238 条。完整动作前证据校正了旧离线审计器的 117 条 R2 误报：原观察中有目标，但后来已经成功取走且未放回。原判定、复核判定和证据同时保留；冻结审计器及在线规则不改。
- 校正后 2 条 R4 事实前提被反证；53 条 R2 严格未定项保留在主表，更早前缀补核均找到支持证据。上述数字不是必要动作误罚率，也不是人工标注准确率。R3 无实际扣分样本；R5 仅 17 条。
- SC 共 8,968 次投票、916 次相对 sample0 改选（10.21%）。改选中 62 次非法变合法、41 次合法变非法；最终仍有 389 步非法动作。冻结 SC 本身不做合法性过滤。
- 同一批 274 个任务的 SR@30：M4→M4-V +10.95 个百分点，M5→M5-V +8.76，M4→M4-SC +3.28；SR@100 分别 +4.74、+0.36、+0.36。结果只作描述，正式统计检验及 Holm 校正由 E 完成。多候选生成与选择同时变化，不能归因于单条规则。
- `in_view`：仅移除预算不可见记忆扣分，M4-V 为 83/14,165，M5-V 为 106/7,180。M5-V seen/r0 在软评分改选步中，移除全部不可见证据改判 154/566=27.21%，仅预算不可见为 85/566=15.02%。明确区分证据范围与条件分母。

## 与 A 当前反事实报告的关系

当前 main 的 [A 反事实报告](../reports/a_counterfactual_v3_r2_20261205/counterfactual_v3_r2_20261205.md) 将 M4 记忆替换为 M5 规则记忆重评分，M5-V 则对照截至该步的已观测真值记忆。它的同罚/误罚/漏罚是相对于这些替代记忆的比较。

D 在本提交中复现原动作，再核验原实际扣分的事实前提。因此，A 的 M4-V 40 条替代记忆差异与 D 的 2 条事实前提反证不是同一个指标，不能相加、覆盖或合并为一个误罚率。两份报告也不是两次独立的新在线实验。必要动作误罚率需要独立标注，本包保持该指标为空。

另外，旧 `run_audit` 会因少数 config_id 在 must/should 重用而报告歧义；D 通过 run_key、repeat_id 和文件哈希定位，不将其误写成缺轨迹。截断数从逐步 `context_truncated` 计算，不把缺失 summary 字段当作 0。

## 复算方法

使用 Ubuntu、Python 3.11 和冻结项目依赖；原复核环境为 Python 3.11.18。先按小组安装说明准备 ALFWorld 数据和已缓存的固定 tokenizer。不要配置 API Key；审计进程会拒绝 IP 连接，不创建模型客户端。

从仓库根目录运行 21 项纯离线测试：

```bash
python -m unittest discover -s scripts/formal_audit_20261205 -p 'test_*.py' -v
```

完整复算需另有冻结代码 checkout：tag `formal-freeze-v3-r2-20261203`，commit `9302dd0f68dab08bc76e93aadd6e5fac6303f0c6`。不要在当前工作副本直接回退分支。原 profile SHA256 为 `59c0ef6cd9f447517fdc49356367b8711eeb321d5bf60eaa4970f5a2dd223ab8`，审计器会检查其 51 个源文件和任务清单哈希。

```bash
AUDIT="$PWD/scripts/formal_audit_20261205"
WORK="$PWD/work/d_formal_audit_20261205"
mkdir -p "$WORK/raw"
gh release download formal-freeze-v3-r2-20261203 --repo Bosco-lab/alfworld-memory-agent --pattern 'formal_4360_v3_r2_logs_and_audit_20261205.tar.gz' --pattern 'BCDE_.4360._20261205.zip' --dir "$WORK/raw"

# 按本机情况填写两个已有路径：冻结代码和数据根目录。
REPO=/path/to/frozen-checkout
DATA=/path/to/alfworld-data
FULL="$WORK/raw/formal_4360_v3_r2_logs_and_audit_20261205.tar.gz"
CORE="$WORK/raw/BCDE_.4360._20261205.zip"

python "$AUDIT/prepare_input.py" --archive "$FULL" --core "$CORE" --output "$WORK/input"
python "$AUDIT/audit_formal.py" --repo "$REPO" --data-dir "$DATA" --input-dir "$WORK/input" --output-dir "$WORK/full" --workers 4
python "$AUDIT/review_R2_removals.py" --repo "$REPO" --input-dir "$WORK/input" --audit-dir "$WORK/full" --output "$WORK/analysis/R2_removed_target_review.json"
python "$AUDIT/aggregate_formal.py" --repo "$REPO" --audit-dir "$WORK/full" --input-dir "$WORK/input" --core "$CORE" --R2-review "$WORK/analysis/R2_removed_target_review.json" --output-dir "$WORK/analysis"
python "$AUDIT/review_unknown_prefixes.py" --repo "$REPO" --input-dir "$WORK/input" --analysis-dir "$WORK/analysis"
python "$AUDIT/select_cases.py" --input-dir "$WORK/input" --analysis-dir "$WORK/analysis"
python "$AUDIT/independent_counts.py" --repo "$REPO" --input-dir "$WORK/input" --output "$WORK/independent_counts.json" --compare "$WORK/analysis/summary.json"
```

每局独立落盘，同一脚本哈希可以续算。复算比较 JSON 语义与关键计数；时间字段、耗时和 gzip 元数据可能不同，不要求整个压缩文件字节相同。完整包 README 也提供独立目录下的命令。

## 校验与隐私

本提交仅新增目录与交接入口；在线入口和冻结源码未变。上传材料不含密钥、接口端点、账号别名、请求 ID、原始模型回复或响应缓存。包内提供源成员名/哈希，方便有仓库权限的成员下载 A 的原材料精确定位。

报告目录中的 `SHA256SUMS.json` 校验本次提交的新增文件；完整 ZIP 内另有 `SHA256SUMS.json` 校验 36 个 payload。原 PDF 共 5 页，均已渲染检查，交接文档和数据按原字节保存。
