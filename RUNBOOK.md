# 实验运行与运维手册（RUNBOOK）

> 维护人：成员 A（赵景春）｜替班员：成员 B（孟伟韬）
> 适用范围：Ubuntu 24.04（VMware / WSL2）+ `uv` + Python 3.11 + `alfworld==0.4.2`

---

## 1. 主机与虚拟机防中断检查（启动前必做）

1. **Windows 11 宿主机**（正式长跑前）：
   - 电源计划设为从不睡眠/休眠（插电状态关闭屏幕与主机睡眠）。
   - 系统设置 → Windows 更新 → 暂停更新至少 1 周，防止夜间自动重启。
   - VMware 虚拟机设置中关闭自动挂起。
2. **Ubuntu 24.04 虚拟机**：
   ```bash
   gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing' || true
   gsettings set org.gnome.desktop.session idle-delay 0 || true
   ```
3. **环境变量与双 Key 隔离（`.env` 严禁入库）**：
   - 开发调试使用个人开发 Key；闸门与正式实验必须使用绑定冻结快照 `qwen3.5-flash-2026-02-23` 的主 Key。
   - 确认 `~/.bashrc` 或当前会话已设置 `ALFWORLD_DATA="$HOME/alfworld_data"`。

---

## 2. 离线就绪预检（0 API 费用）

每次同步 `main` 或更换主机后执行：

```bash
cd ~/alfworld-memory-agent
source .venv/bin/activate
export ALFWORLD_DATA="$HOME/alfworld_data"

# 1) 数据集逐文件 SHA-256 校验（无报错即一致）
(cd "$ALFWORLD_DATA" && sha256sum -c ~/alfworld-memory-agent/configs/tasks/data_sha256.txt --quiet) && echo "ALL MATCH!"

# 2) 下载/校验锁定版 Qwen3.5-9B 本地分词器，并确认离线可加载
python -m agent.context

# 3) 校验官方任务清单（3553 / 140 / 134）
python scripts/build_task_manifests.py --check

# 4) 全量离线单元测试与集成测试
HF_HUB_OFFLINE=1 python -m pytest tests -q

# 5) 记忆实验统一入口零 API 就绪检查
HF_HUB_OFFLINE=1 python scripts/run_cd_experiment.py --config configs/cd_main8_pilot_s100.yaml --check
```

---

## 3. 正式运行与断点续跑（必须在 `tmux` 中启动）

### 3.1 入口选择（方案一已收口）
- **唯一正式入口（闸门、并发压测、全组 M1–M5 / M4-V / M5-V / M4-SC 及消融）**：统一使用 `python scripts/run_cd_experiment.py --config <YAML>`。
  - 支持参数：`--check`、`--workers`、`--batch-size`、`--output-dir`、`--no-retry-infra`、`--memory-prompt-version`、`--memory-renderer-version`、`--filter-only`、`--omit-memory`。
  - 默认按公共/记忆版本后缀（`-{variant}`）自动隔离 `output_dir` 与 `config_id`，并在 `run_meta.json` 自动记录 `entrypoint`、`prompt_version`、`variant`、`cli_options` 与按 `config_id` 分组的 `group_memory_versions`（兼容 `eval/run_audit.py --strict`）。
- **底层引擎与轻量调试入口**：`python -m runner.run --config <YAML>` 仅作为底层调度库及 M1–M3 轻量冒烟调试入口，**不得用于正式实验或全组 8 配置调度**。

### 3.2 `tmux` 启动模板与交付留档清单

```bash
tmux new -s alfworld_run
cd ~/alfworld-memory-agent
source .venv/bin/activate
export ALFWORLD_DATA="$HOME/alfworld_data"
export HF_HUB_OFFLINE=1

# 示例：先跑 --check 确认配置，再正式启动（替换为冻结后的 YAML）
python scripts/run_cd_experiment.py --config <FROZEN_YAML> --check
python scripts/run_cd_experiment.py --config <FROZEN_YAML> 2>&1 | tee -a logs/runner_console.log
```

断开终端不影响运行（`Ctrl+B` 后按 `D`），重连查看：`tmux attach -t alfworld_run`。

**交付留档与离线审计清单**（每次联调/闸门/正式运行同步保留）：
- 保留当场 `run_meta.json`、实际 YAML、完整 CLI 启动命令、逐步轨迹 `.jsonl`、`summary.jsonl` 以及 `pause_events.jsonl`/`excluded_tasks.jsonl`/控制台续跑记录。
- 跑完后执行离线严格版本审计与验证器前提审计：
  ```bash
  python -m eval.run_audit <OUT_DIR>/*/*.jsonl --metadata <OUT_DIR>/run_meta.json --require-prompt p3 --strict --out <OUT_DIR>/run_audit.json
  python scripts/audit_verifier_logs.py <OUT_DIR>
  ```

### 3.3 断点续跑与目录隔离铁律
- **严禁混用输出目录**：不同 `prompt_version`（如 `p1` 与 `p3`）、不同 `max_steps`、不同 `budget_tokens` 或不同记忆版本的实验，**必须使用不同的 `output_dir`**。`runner/run.py` 断点续跑按 `summary.jsonl` 中的 `run_key`（`config_id:task_id:repeat_id`）判断是否跳过，不跨版本自动作废旧结果。
- **严禁多进程同时写同一个 `output_dir`**：并发必须通过单进程的 `workers` 和 `batch_size` 控制。
- **续跑行为**：重启同一命令时，`runner/run.py` 自动扫描 `summary.jsonl`：
  - `status=completed` 或 `content_filter`：直接跳过，并累加上次已发生的 `cost_yuan_actual` 和各阶段已用费用。
  - `status=infra_failure`：默认自动重跑（可用 `--no-retry-infra` 跳过）；已发生的同输入请求命中磁盘 `cache/` 不重复扣费。
  - 磁盘残留的 `.tmp` 文件或未写入 `summary.jsonl` 的残缺 `.jsonl`：自动清理并从第 0 步重跑。

---

## 4. 长时运行内存管理

- 单进程复用 `AlfworldSlotEnv` 300 局实测结果：RSS 从 `87.9 MB` 增至 `217.6 MB`（`+129.7 MB <= 200 MB` 限额，耗时 `453.3s`），存在约 `+0.43 MB/局` 的线性平缓增长。
- 大规模正式实验（单轮 > 1,000 局）建议每完成约 1,000 局或在批次间隙按一次 `Ctrl+C`（安全等待当前在途局落盘后退出），再原命令重启续跑，即可将 RSS 重置回初始水平。

---

## 5. 四类 API 错误与四条熔断规则处置

所有暂停事件记录在 `<output_dir>/pause_events.jsonl`，跨组剔除记录在 `<output_dir>/excluded_tasks.jsonl`，总表在 `<output_dir>/summary.jsonl`，环境与配置快照在 `<output_dir>/run_meta.json`。

| 现象 / 触发原因 | 触发级别 | 运行器行为 | 人工恢复步骤 |
|---|---|---|---|
| `account_error`（401/403/欠费/模型不可用） | 全局暂停 | 立即停止派发新局，等在途局收尾后退出（退出码 2） | 与 B 核对百炼余额、Key 状态或模型服务恢复后，原命令续跑 |
| `request_error`（400 参数非法） | 全局暂停 | 同上 | 检查改动与请求参数，修好代码并核对测试后再续跑 |
| `thinking_detected` / `model_mismatch` | 全局暂停 | 发现 `reasoning_content`/`reasoning_tokens>0` 或返回模型与锁定快照不符 | 立刻停跑并排查代码/服务端变更，未确认前禁止继续 |
| `content_filter`（内容审核拦截） | 单局剔除 | 重试 1 次仍拦截则写入 `excluded_tasks.jsonl`，跨组跳过该 `task_id` | 保留记录并在统计时整组剔除，同时告知 E |
| `infra_failure`（429/5xx/超时重试耗尽） | 单局失败 | 记录 `summary.jsonl`，不阻断批次 | 默认重启同一命令即自动用原 `seed` 补跑；若频繁 429 需调低 `workers` |
| 规则 ② 格式/截断滑窗 > 2% | 单配置暂停 | 仅暂停该 `config_id`，其余配置继续 | 查该配置对应日志与提示/解析错误，定位后重跑 |
| 规则 ③ 输入 token 超 `p99.9 * 1.5` | 单配置暂停 | 请求前/后拦截并仅暂停该 `config_id` | 检查该配置历史截断或上下文拼接是否异常 |
| 规则 ④ 阶段/总预算达上限（硬上限 350 元） | 阶段/全局暂停 | 到达阈值即停止派发，重跑时读取历史累计费用并维持拦截 | 与 B 核账后确认是否允许调整 YAML 预算上限 |
| 压测 HTTP 429 比例停止规则（`http_429_rate_limit`） | 全局暂停 | 单档累计窗口、每局落盘后检查；当 `request_attempts >= http_429_min_attempts`（默认 50）、覆盖完整且 `http_429_count / request_attempts >= limit` 时，停发新局、等待在途收尾并写 `pause_events.jsonl` 与已落盘费用（缺字段或分母为 0 记未知 `null`，不误停） | 不再升档测更高 `workers`，与 B 核对 429 比例、6 秒窗口吞吐及客户端限速（默认 `8 RPS / 14,000 TPS`，对照账号实查 `60 次 / 6 秒` 与 `1,000,000 TPM`）后定档 |

> **压测限额与客户端限速对照（2026-11-30 B 实查）**：北京业务空间 `qwen3.5-flash-2026-02-23` 账号限额为 **60 次 / 6 秒**（折合 10 QPS / 600 RPM）与 **1,000,000 TPM**（同账号各 Key 共用）；客户端默认单进程限速为 **8 RPS / 14,000 TPS**（自动记录于 `run_meta.json["llm_metadata"]["rate_limit"]`）。三档压测需隔离 `LLM_CACHE_DIR` 与 `output_dir`，并在压测报告中保留 6 秒窗口吞吐与客户端限速说明。

---

## 6. 每小时单向增量备份（另开 `tmux` 会话）

```bash
tmux new -s alfworld_backup
mkdir -p ~/backup_alfworld
while true; do
    rsync -a --delete-after ~/alfworld-memory-agent/logs/ ~/alfworld-memory-agent/cache/ ~/backup_alfworld/
    echo "[$(date '+%F %T')] Backup synced."
    sleep 3600
done
```

如需同时备份到宿主机或移动硬盘，将 `~/backup_alfworld/` 替换为对应挂载路径。

---

## 7. 成员 B（替班员）接管与演练清单

B 按以下步骤可在自己的机器上独立完成演练和紧急接替：
1. 同步代码：`git pull --ff-only origin main`
2. 完成第 2 节全部 5 项离线预检（含 `data_sha256.txt`、分词器缓存、`pytest`）。
3. 配置本地 `.env`（演练用个人开发 Key）。
4. 试跑冒烟并在中途按 `Ctrl+C` 中断：
   ```bash
   ALFWORLD_DATA="$HOME/alfworld_data" python -m runner.run \
     --config configs/runner_smoke_m1m2.yaml \
     --output-dir logs/rehearsal_b_$(date +%Y%m%d)
   ```
5. 立即重跑完全相同的命令，核对输出中 `skipped_completed > 0`、`actual_cost` 继承上次金额且缓存命中不重复扣费。
6. 运行 E 的严格版本预检并确认退出码为 0：
   ```bash
   python -m eval.run_audit \
     logs/rehearsal_b_*/M1/*.jsonl logs/rehearsal_b_*/M2/*.jsonl \
     --metadata logs/rehearsal_b_*/run_meta.json \
     --require-prompt p3 --strict \
     --out logs/rehearsal_b_audit.json
   ```
7. 提示：若 B 需要正式接管闸门或全组 8 配置实验，请改用第 3.2 节的唯一正式入口 `python scripts/run_cd_experiment.py --config <FROZEN_YAML>`。

---

## 8. 配置冻结与每日一致性核对（冻结后执行）

1. 冻结会确认所有最终 YAML（`max_steps`、预算档位 `wide/mid/tight`、`input_token_p999`、`thought`、`k` 与 60 局闸门名单）后打标签并推送：
   ```bash
   git status
   git tag -a v1.0-freeze-mandatory -m "Freeze mandatory configs and prompts"
   git push origin main --tags
   ```
2. 正式运行期间，每天早晚各执行一次冻结时约定的 10 条提示词一致性检查脚本（`temperature=0`、绕过缓存），确认返回模型快照名与命令和冻结存档一致，若出现波动立刻暂停并联系 B/D/E 排查。
