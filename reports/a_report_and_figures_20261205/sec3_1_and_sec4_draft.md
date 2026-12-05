### 3.1 Environment and agent loop

All experiments run in text-only ALFWorld (`alfworld==0.4.2`, `textworld==1.7.0`, `fast-downward-textworld==20.6.4`) using plain Python without external agent frameworks (such as LangChain or AutoGen).

To avoid Fast Downward native memory leaks across hundreds of episodes, `agent/env.py` implements `AlfworldSlotEnv`, which opens one `textworld.start()` instance per worker and reuses it via `env.load(gamefile)` and `env.reset()` (a 300-episode single-process random stress test kept RSS growth within 200 MB). Every slot pins `wrappers=[AlfredDemangler(shuffle=False), AlfredInfos]` so initial observations match across machines (`AlfredExpert` is loaded only for offline reference exports). At each step, `AlfworldSlotEnv` strips `"help"` from `admissible_commands` and normalizes model commands (`normalize_command`: trim spaces, quotes, and trailing periods; collapse whitespace; lowercase; reject empty strings or `"help"`). All prompts, rule updates, and verifier rules use ALFWorld `0.4.2` placement syntax (`move X to Y`). Environment rejections (`"Nothing happens."`) set `is_invalid_action=True` without terminating the episode.

![Figure 1: Single-episode agent execution loop across state representations and action-selection modes.](./fig1_agent_loop.png)

Figure 1 shows the execution loop in `agent/loop.py`. At `t = 0`, `reset_task(gamefile)` splits the initial room text into receptacles and the task goal, and `plan.py` assigns one of six ALFWorld task types with a shared numbered subgoal plan. For each step `t = 1..100` until `won` or `done`:

1. **Context assembly (`context.py`).** Concatenates five ordered blocks: system instructions and JSON schema (`p3`), task goal and static plan, group-specific state slot (`part3_tokens`), current observation with the prior transition, and filtered `admissible_commands`. Block 3 is measured with `Qwen/Qwen3.5-9B` tokenizer (revision `c2022362`) and truncated above `budget_tokens`.
2. **Candidate generation (`generator.py`).** Queries the model in JSON mode (`thought=True`) for `K` candidate objects (`subgoal`, `command`, `reason`): `K = 1` for `M1` to `M5`, `K = 3` for `M4-V` and `M5-V`, and three independent `K = 1` samples for `M4-SC`. Parse or length failures trigger one JSON repair call; if repair fails, the step falls back to `"look"` with `is_format_error=True`.
3. **Action selection (`verifier.py`).** `M1` to `M5` execute candidate 0. `M4-SC` takes a majority vote over normalized commands across sample 0 (`T = 0.0`) and samples 1 to 2 (`T = 0.7`), breaking ties toward `sample_idx = 0`. `M4-V` and `M5-V` filter non-admissible and duplicate candidates, score remaining candidates against `memory-v1` using soft rules `R1` to `R5`, and pick the lowest-penalty command (at most one regeneration or deterministic fallback when no clean candidate remains).
4. **Environment step and state update (`env.py`, `memory.py`).** After `slot.step(command)`, Block 3 updates per group: last 4 transitions (`M1`), append-only raw history (`M2`), rolling LLM natural-language summary (`M3`), schema-validated LLM JSON patch (`M4`), or zero-LLM Python rules (`M5`).
5. **Atomic logging (`runner/run.py`).** Appends full step records (observations, candidates, selection rounds, memory snapshots, inconsistency flags, tokens, cache flags, nominal and actual RMB costs) to `*.jsonl.tmp`, renaming to `.jsonl` and appending `run_key` to `summary.jsonl` upon completion.

## 4 Experimental setup

### 4.1 Benchmark, task splits, and environment pinning

Runs execute under Ubuntu 24.04 (`uv`, Python `3.11.18`) with `json_2.1.1` verified against a shared SHA-256 manifest (`configs/tasks/data_sha256.txt`). ALFWorld covers six household task types (`pick_and_place_simple`, `look_at_obj_in_light`, `pick_clean_then_place_in_recep`, `pick_heat_then_place_in_recep`, `pick_cool_then_place_in_recep`, `pick_two_obj_and_place`). From 3,553 `train` games, we exclude the 32 registered training games already used during development, prompt tuning, and pilot runs (`exclude32`) and draw a stratified 60-game gate pool (`gate60_train.jsonl`) solely for pre-freeze calibration. Formal evaluation runs unmodified on `valid_seen` (140 episodes) and `valid_unseen` (134 episodes), totaling 274 episodes per configuration, with `T_max = 100` steps.

### 4.2 Model, decoding parameters, and context budgets

All formal runs query the dated snapshot `qwen3.5-flash-2026-02-23` via the Alibaba Cloud Bailian API using an isolated API key (pre-freeze debugging used separate developer API keys on rolling `qwen3.5-flash`). Decoding is fixed at `enable_thinking=False`, `presence_penalty=0.0`, `top_p=0.8`, `temperature=0.0` (`0.7` for `M4-SC` samples 1 to 2), and JSON-mode `max_completion_tokens=1024`, with deterministic `seed` derived from `(task_id, repeat_id, step, purpose, sample_idx, retry_idx)`.

Three `part3_tokens` budgets (`Qwen/Qwen3.5-9B` tokenizer) are calibrated on Phase 1 of the training gate: **wide** (`budget_tokens = null`, no truncation; `M3` summary cap `2,304` tokens), **mid** (`1,700` tokens from `M2 wide` distribution; `M3` cap `1,956`), and **tight** (`376` tokens, set to `round(753 / 2)` from `M5 wide` steps with `step >= 10`; `M3` cap `632`, keeping the prior summary unchanged on `finish_reason=length`).

### 4.3 Evaluated configurations

Table 1 summarizes all evaluated configurations. `M4` and `M5` variants share `memory-render-v1`, differing in LLM (`memory-p3`) versus deterministic Python rule updates.

| Group | State representation | Selection (`K`) | Calls / step | Budgets and splits | Episodes |
| :--- | :--- | :--- | :--- | :--- | ---: |
| `M1` | Last 4 transitions | Top (`K=1`) | 1 | `mid` (`seen` + `unseen`) | 274 |
| `M2` | Append-only raw history | Top (`K=1`) | 1 | `wide/mid/tight` (`seen` + `unseen`) + 2 `unseen` repeats | 1,090 |
| `M3` | Rolling LLM NL summary | Top (`K=1`) | 2 | `mid` (`seen` + `unseen`); `wide/tight` (`unseen`) | 542 |
| `M4` | LLM JSON (`memory-v1`) | Top (`K=1`) | 2 | `wide/mid/tight` (`seen` + `unseen`) + 2 `unseen` repeats | 1,090 |
| `M5` | Rule JSON (`memory-v1`) | Top (`K=1`) | 1 | `mid` (`seen` + `unseen`) | 274 |
| `M4-V` | LLM JSON (`memory-v1`) | `verifier-v3` (`K=3`) | 2 (+ regen) | `mid` (`seen` + `unseen`) + 2 `unseen` repeats | 542 |
| `M5-V` | Rule JSON (`memory-v1`) | `verifier-v3` (`K=3`) | 1 (+ regen) | `mid` (`seen` + `unseen`) | 274 |
| `M4-SC` | LLM JSON (`memory-v1`) | 3-sample vote (`3x1`) | 4 | `mid` (`seen` + `unseen`) | 274 |

The core `mid` matrix (`2,192`), budget curves (`1,096` for `M2`/`M4`, `268` for `M3`), and `valid_unseen` stability repeats (`804`) total **4,360 episodes**. Secondary natural-language rendering ablations (`M4-NL`, `M5-NL`) are excluded from this batch.

### 4.4 Two-stage training gate and pre-registered endpoints

Before freezing, we ran a 380-episode training gate (`B13`, commit `a3c7f6f`: 40 Phase 1 calibration, 260 Phase 2 across 13 configurations, and 80 fixed-mid repeat-pairing episodes), establishing four pre-registered decisions:

1. **Primary endpoint (`SR@30`).** `M2` reached `34/40` across `wide` and `mid`, triggering the pre-registered ceiling rule (`>= 34/40`). All six primary comparisons (`P1a`: wide `M4 - M2`; `P1b`: tight-minus-wide difference-in-differences of `M4 - M2`; `P2`: mid `M5 - M4`; `P3`: mid `M4 - M3`; `P4`: mid `M4-V - M4`; `P5`: mid `M4-V - M4-SC`) therefore evaluate `SR@30` (win within 30 steps) with paired tests and Holm step-down correction; `SR@100` and `SR@20` remain secondary.
2. **Retention of `P5` and `M2` repeats.** `M4-SC` voting changed greedy `sample_idx = 0` on `66/576` gate steps (`11.46% > 3%`), retaining `P5`. On the 30-pair fixed-mid gate, `M2` flipped on `3/30` (`10.0%`) and `M4` on `4/30` (`13.33%`), retaining formal `valid_unseen` repeats for `M2`, `M4`, and `M4-V`.
3. **Verifier gating (`v3-r2`).** On the initial `verifier-v1` gate logs (35 episodes, 551 candidate penalties), Member D identified `7` necessary-action penalties, `475` non-necessary actions, and `69` unknown cases. Tightening `R2`, `R4`, and `R5` into `verifier-v3` (`configs/verifier_final_v3_r2.json`, tag `formal-freeze-v3-r2-20261203`) removed 223 penalties (including all `7` true and `69` unknown cases) while retaining 328 non-necessary penalties with `0` new penalties. Gate `in_view` replay (40 episodes, 885 steps) showed `0` budget-truncation flips and at most `0.78%` broad out-of-view flips. All five rules `R1` to `R5` are retained at unit weight; `R3` had zero gate exposure and is retained by engineering semantics without claiming a statistical zero-error rate.

### 4.5 Concurrent execution, caching, and runtime guardrails

`runner/run.py` runs 8 slot-isolated workers behind a shared token-bucket limiter (`8.0` req/s, `14,000` tok/s), dispatching mandatory configurations first in interleaved 20-episode batches. Every request uses a SHA-256 `cache_key` over model, prompt, parameters, and deterministic `seed`; restarts clean orphaned `.jsonl.tmp` files, reuse cached steps without re-billing, and skip completed `run_key` entries.

Account errors and HTTP 400 halt execution immediately; transient HTTP 429, 5xx, and timeouts use exponential backoff (5 consecutive failures mark `infra_failure` for same-seed replay); content-filter blocks retry once before cross-group exclusion. Automated guardrails halt globally if `reasoning_tokens > 0`, pause a configuration if its trailing 200-call format/length error exceeds `2%`, HTTP 429 reaches `1%` (after 50 attempts), or prompt length exceeds `1.5x` gate `p99.9`, and enforce phase stop-dispatch ceilings (`220` RMB mandatory, `40` RMB repeats, `260` RMB total). Twice-daily 10-prompt uncached checks (`temperature=0.0`) verify pinned model consistency (`>= 9/10` match).
