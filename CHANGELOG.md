# 变更记录（CHANGELOG）

记录关键里程碑演进，以及实验配置冻结（`v1.0-freeze-mandatory`）后的全部变更（按方案 5.7 节区分 a/b 两类）。

---

## 冻结后变更登记模板（供正式冻结后追加）

- **日期 / 提交号**：`YYYY-MM-DD / <commit>`
- **变更类别**：
  - `5.7(a)` 不影响模型决策与缓存键的工程修复（须经 **A + D 共同认定**，记录影响范围）
  - `5.7(b)` 影响模型输入/输出/决策逻辑或提示版本的改动（须使受影响旧日志作废并在新 `output_dir` 重跑）
- **改动文件与原因**：...
- **受影响实验组与处置结论**：...
- **复测证据**：离线测试命令与通过结果。

---

## 冻结前关键演进记录

### 2026-11-30（C：已验收工程发布）

- 基于eabfab0保留E候选说明及C修改；交付M5异类型绑定恢复、c-memory-metrics-v2评分与CLI、分项回归、M3人工材料工具和中文验收说明。范围见[本次发布](docs/C_main_release_20261130.md)。
- 日志加性扩展：memory_update.diagnostics.feedback_consistency，只读反馈诊断，不修改记忆或模型输入；提交信息注明，A/D/E按可选诊断对接。memory-v1、默认memory-p3 / memory-render-v1保持，M5纠错不接入M4。
- C两份新增开发清单及32局排除登记入库；E生成器和历史审计仍为26局，需E接续；当前60/20候选与32局无交集。
- 历史p6/delta实验与负结果保留为隔离复现，不升级默认；本次零付费API。正式冻结、闸门及研究结果仍待团队推进。

### 2026-11-28（A：`11aa668` 之上待推送修订）
- `agent/loop.py`：`load_task_list()` 新增 `.jsonl` 任务清单解析与 `split` 一致性校验，支持直接读取 `configs/tasks/{train,valid_seen,valid_unseen}.jsonl`；新增 `summarize_call_logs()` 修复 B08 M3 摘要失败/异常调用口径（区分 `api_calls`、`cache_hits`、`failed_calls`、`request_attempts`，并记录 `cost_unknown` 与 `unknown_cost_calls` 下界）。
- `runner/run.py`：`write_run_metadata()` 与 `run_experiment()` 新增可选 `extra_metadata` 参数（不覆盖核心溯源字段），便于记忆组入口将 `memory_prompt_version` / `memory_render_version` 写入 `run_meta.json` 供 `eval.run_audit` 读取；新增每局独立 `_EpisodeCallLedgerClient` 账本，修复 B08 中途异常/暂停丢费并支持跨并发隔离与断点续跑累计核算。
- `tests/test_loop.py`、`tests/test_runner.py`：补充 `.jsonl` 任务清单、B08 重试/缓存/摘要失败/中途失败续跑/并发隔离/思考与模型不符暂停计费及 `run_meta.json` 扩展字段测试。
- 新增 `RUNBOOK.md` 与 `CHANGELOG.md`，并同步更新 `README.md`。

### 2026-11-28（`11aa668` / `5870cf0`）
- **E**（PR #6，`11aa668`）：合入 `eval/run_audit.py`（严格版本与元数据预检）与 `eval/memory_audit.py`（`loop-memory-v1` 离线审计）。
- **C/D**（`5870cf0`）：合入 M4/M5 记忆管理、`agent/verifier.py`、`agent/replay.py`、`agent/experiment.py`、`scripts/run_cd_experiment.py`、官方三份任务清单（3,553 / 140 / 134 局，排除集更新为 26 局）及记忆优化文档。

### 2026-11-26（PR #5 / `ce535ad`）
- **B**：共用动作提示由 `p1` 升级为 `p3`（补充清洗/加热/冷却持有前提及对象类型严格匹配规则，去掉硬编码 `50 steps`）；在 `tuning20_train.txt`（50 步）上 M2 `15/20 → 17/20`、M3 `18/20 → 19/20`。

### 2026-11-25（PR #4 / `b26d188`）
- **E**：合入 `eval/cli.py`、`eval/gate_subset.py`、`eval/statistics.py`、`eval/make_tables.py`、`eval/context_audit.py` 与 `analysis/triage.py`。

### 2026-11-24（`c921a93`、`f7881d4`）
- **B**（PR #3 / `2ed85ba`）：合入 `agent/context.py` 与 `agent/generator.py`。
- **A**（`c921a93`、`f7881d4`）：`agent/loop.py` 与 `runner/run.py` 接入 `ContextBuilder`、`Summarizer`、token 预算截断、`budget_tokens` 配置与前置输入 token 熔断；M3 步日志新增 `summary_in_prompt` 与 `summary_text`。

### 2026-11-21 – 2026-11-23（`e393456`、`c9aec2d`）
- **A**：交付 `agent/env.py`（单槽位复用与 `_LockedEnvProxy` 并发串口方案）、`scripts/smoke_env.py`、`runner/run.py`（每批 20 局交错调度、原子日志与断点续跑、四类 API 错误与四条熔断规则）、`configs/runner_smoke_m1m2.yaml` 及 `scripts/mem_test_300.py`（300 局 RSS `+129.7 MB <= 200 MB` 验收通过）。
