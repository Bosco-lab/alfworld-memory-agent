### 3.1 Environment and agent loop

We run all experiments in the text-only ALFWorld environment (`alfworld==0.4.2`) built on `textworld==1.7.0` and `fast-downward-textworld==20.6.4`. We implement the environment wrapper, agent loop, and batch runner in plain Python without external agent frameworks such as LangChain or AutoGen.

#### Persistent environment slots

Creating a new TextWorld engine for every episode leaks native Fast Downward memory over long runs. To prevent memory growth across hundreds of episodes, `agent/env.py` implements `AlfworldSlotEnv`, which opens one `textworld.start()` instance per worker process and reuses it by calling `env.load(gamefile)` followed by `env.reset()`. In a 300-episode single-process stress test under random actions, resident memory (RSS) grew by at most 200 MB.

Every slot pins the wrapper stack to `[AlfredDemangler(shuffle=False), AlfredInfos]` so that two machines produce identical initial room descriptions for any `gamefile`. We omit `AlfredExpert` during agent runs and load it only when exporting offline `handcoded` reference trajectories.

#### Observation and command interface

At each step, `AlfworldSlotEnv` strips `"help"` from `admissible_commands` and tracks both `won` and `done`. Before passing a model action to TextWorld, `normalize_command` collapses repeated whitespace, strips surrounding spaces, quotes (`"`, `'`), and trailing periods, and converts the string to lowercase. Empty strings and `"help"` are rejected.

ALFWorld `0.4.2` uses `move X to Y` for object placement inside `admissible_commands`, whereas older releases used `put X in/on Y`. Our prompts, rule-based memory updater, and verifier rules all match the `move X to Y` syntax. When the environment returns `"Nothing happens."`, the wrapper sets `is_invalid_action=True` and continues the episode up to the 100-step horizon unless `done` becomes true.

#### Single-episode execution loop

Figure 1 shows the execution loop in `agent/loop.py`. At `t = 0`, `reset_task(gamefile)` returns the initial room text, which the loop splits into the list of room receptacles and the task goal. The task classifier in `plan.py` assigns the episode to one of the six ALFWorld task types and generates a numbered subgoal plan template used by all groups.

![Figure 1: Single-episode agent execution loop across state representations and action-selection modes.](./fig1_agent_loop.png)

At each step `t` from 1 to 100, the loop runs five stages until `won` or `done` is true:

1. **Context assembly (`context.py`).** The prompt builder concatenates five ordered blocks: (1) system instructions and the JSON output schema (`p3`), (2) the task goal and static subgoal plan, (3) a group-specific state slot (`part3_tokens`), (4) the current observation and immediately preceding transition, and (5) the filtered `admissible_commands` list. Block 3 is measured with the `Qwen/Qwen3.5-9B` tokenizer (revision `c2022362`) and truncated when it exceeds `budget_tokens`.
2. **Candidate generation (`generator.py`).** The model is called in JSON mode with `thought=True` and outputs a reasoning string plus `K` candidate objects, each containing `subgoal`, `command`, and `reason`. Standard groups generate `K = 1` candidate, verifier groups generate `K = 3` candidates, and `M4-SC` draws three independent `K = 1` samples. If parsing fails or output hits the completion limit, the generator issues one JSON repair call; if that also fails, the step falls back to `"look"` and sets `is_format_error=True`.
3. **Action selection (`verifier.py`).** Groups `M1` through `M5` execute the first normalized candidate. `M4-SC` takes a majority vote over normalized commands across sample 0 (`T = 0.0`) and samples 1 and 2 (`T = 0.7`), breaking ties in favor of the earliest valid sample (`sample_idx = 0`). Groups `M4-V` and `M5-V` drop non-admissible and duplicate candidates, score remaining candidates against the current `memory-v1` state using soft penalty rules `R1` to `R5`, and pick the minimum-penalty command (breaking ties by original candidate order). When every candidate triggers a penalty or gets filtered out, the verifier allows at most one regeneration call or falls back deterministically.
4. **Environment step and state update (`env.py`, `memory.py`).** After `slot.step(command)` returns `feedback`, the state module updates Block 3 according to the group: `M1` keeps a sliding window of the last 4 transitions, `M2` appends all raw transitions, `M3` asks the LLM for a rolling natural-language summary, `M4` asks the LLM for JSON patch operations validated against the `memory-v1` schema, and `M5` updates `memory-v1` with deterministic Python rules and zero LLM calls.
5. **Atomic trajectory logging (`runner/run.py`).** Each step appends one JSON object to `*.jsonl.tmp` containing observations, candidates, verifier selection rounds, pre- and post-step memory snapshots, inconsistency flags (`holding`, `location`, `open`), token counts, cache hit flags, and nominal and actual RMB costs. Once an episode finishes, the runner renames the temporary file to `.jsonl` and appends its `run_key` (`{config_id}:{task_id}:r{repeat_id}`) to `summary.jsonl`.

## 4 Experimental setup

### 4.1 Benchmark, task splits, and environment pinning

All runs execute under Ubuntu 24.04 with `uv` and Python `3.11.18` using locked dependencies (`alfworld==0.4.2`, `textworld==1.7.0`, `fast-downward-textworld==20.6.4`). Before any run, each machine verifies the `json_2.1.1` dataset against a shared SHA-256 manifest (`configs/tasks/data_sha256.txt`).

ALFWorld spans six household task types: `pick_and_place_simple`, `look_at_obj_in_light`, `pick_clean_then_place_in_recep`, `pick_heat_then_place_in_recep`, `pick_cool_then_place_in_recep`, and `pick_two_obj_and_place`. From the 3,553 games in `train`, we exclude the 32 registered training games already used during development, prompt tuning, and pilot runs (`exclude32`) and draw a stratified 60-game gate pool (`gate60_train.jsonl`, containing a 20-game core subset and a 30-game repeat subset) used only for pre-freeze calibration and gate checks.

Formal evaluation runs on the two held-out validation splits without modification: `valid_seen` (140 episodes) and `valid_unseen` (134 episodes), giving 274 episodes per configuration. Every episode runs with a maximum horizon of `T_max = 100` steps, increased from an early 50-step draft prior to the training gate so that budget and memory effects can separate before early timeouts dominate.

### 4.2 Model, decoding parameters, and context budgets

All reported experiments query the dated snapshot `qwen3.5-flash-2026-02-23` through the Alibaba Cloud Bailian API. Pre-freeze code debugging used separate developer API keys on the rolling `qwen3.5-flash` endpoint; formal evaluation uses an isolated API key pinned to the dated snapshot.

Decoding parameters are fixed across all configurations: `enable_thinking=False`, `presence_penalty=0.0`, `top_p=0.8`, and `temperature=0.0`. Calls for `generate`, `regenerate`, `repair`, and `memory_update` run in JSON mode with `max_completion_tokens=1024`. For `M4-SC`, sample 0 runs at `temperature=0.0` while samples 1 and 2 run at `temperature=0.7`. Every request receives a deterministic `seed` derived from `(task_id, repeat_id, step, purpose, sample_idx, retry_idx)`.

To test memory under tightening context limits, we define three budgets on `part3_tokens` (counted with the `Qwen/Qwen3.5-9B` tokenizer, revision `c2022362`) and calibrate their numeric thresholds on Phase 1 of the training gate:

- **Wide (`budget_tokens = null`).** No truncation is applied to Block 3. The `M3` summary completion cap is 2,304 tokens.
- **Mid (`budget_tokens = 1,700`).** Calibrated from the per-step `part3_tokens` distribution of `M2` under `wide` in Phase 1. The `M3` summary completion cap is 1,956 tokens.
- **Tight (`budget_tokens = 376`).** Set to `round(753 / 2)` from `M5` `wide` steps with `step >= 10` (14 episodes, 372 steps). The `M3` summary completion cap is 632 tokens; when an `M3` summary call hits `finish_reason=length`, the runner preserves the prior summary and logs the event separately from action format errors.

### 4.3 Evaluated configurations

Table 1 summarizes the configurations across our main comparison matrix, budget curves, and stability repeats. Each `M4` and `M5` variant uses `memory-render-v1`, with `M4` updating state via `memory-p3` and `M5` updating state via deterministic Python rules.

| Group | State representation | Selection and `K` | LLM calls / step | Budget tiers and splits | Episodes |
| :--- | :--- | :--- | :--- | :--- | ---: |
| `M1` | Last 4 transitions | Top candidate (`K=1`) | 1 | `mid` on `valid_seen` + `valid_unseen` | 274 |
| `M2` | Append-only raw history | Top candidate (`K=1`) | 1 | `wide`, `mid`, `tight` on `seen` + `unseen` (plus 2 repeats on `unseen`) | 1,090 |
| `M3` | LLM rolling NL summary | Top candidate (`K=1`) | 2 (action + summary) | `mid` on `seen` + `unseen`; `wide`, `tight` on `unseen` | 542 |
| `M4` | LLM JSON memory (`memory-v1`) | Top candidate (`K=1`) | 2 (action + memory) | `wide`, `mid`, `tight` on `seen` + `unseen` (plus 2 repeats on `unseen`) | 1,090 |
| `M5` | Rule JSON memory (`memory-v1`) | Top candidate (`K=1`) | 1 | `mid` on `seen` + `unseen` | 274 |
| `M4-V` | LLM JSON memory (`memory-v1`) | `verifier-v3` `R1` to `R5` (`K=3`) | 2 (+ optional regen) | `mid` on `seen` + `unseen` (plus 2 repeats on `unseen`) | 542 |
| `M5-V` | Rule JSON memory (`memory-v1`) | `verifier-v3` `R1` to `R5` (`K=3`) | 1 (+ optional regen) | `mid` on `seen` + `unseen` | 274 |
| `M4-SC` | LLM JSON memory (`memory-v1`) | 3-sample majority vote (`3x1`) | 4 (3 actions + memory) | `mid` on `seen` + `unseen` | 274 |

The core matrix (`8 x 274 = 2,192`), budget curves (`1,096` for `M2`/`M4` and `268` for `M3`), and `valid_unseen` stability repeats (`3 x 2 x 134 = 804`) total **4,360 episodes**. Secondary natural-language rendering ablations (`M4-NL`, `M5-NL`) and additional truncated-view or role conditions are excluded from this formal batch.

### 4.4 Two-stage training gate and pre-registered endpoints

Before freezing the formal evaluation suite, we ran a 380-episode training gate (`B13`, commit `a3c7f6f`) on `train` subsets: 40 episodes in Phase 1 (`M2` and `M5` at `wide` for budget calibration), 260 episodes in Phase 2 across 13 configurations (`20` tasks each), and 80 episodes for fixed-mid stability pairing (`30` paired episodes at `repeat_id=0` and `repeat_id=1` for both `M2` and `M4`). Four pre-registered protocol decisions follow from this gate:

1. **Primary endpoint (`SR@30`).** `M2` won `17/20` under `wide` and `17/20` under `mid`, totaling `34/40` and reaching the pre-registered ceiling rule (`>= 34/40`, with `M4` and `M5` at `>= 18/20` and well above the `<= 12/40` floor). Following our pre-registered plan, all six primary comparisons (`P1a`: wide `M4 - M2`; `P1b`: tight-minus-wide difference-in-differences of `M4 - M2`; `P2`: mid `M5 - M4`; `P3`: mid `M4 - M3`; `P4`: mid `M4-V - M4`; `P5`: mid `M4-V - M4-SC`) take `SR@30` as the primary endpoint, defined as winning the episode in at most 30 steps. Episodes still run to the full 100-step limit so that overall `SR@100` and `SR@20` remain available as secondary metrics. Multiple testing across the six comparisons uses Holm step-down correction on paired tests.
2. **Retention of `P5`.** Across 576 `M4-SC` decision steps on the gate, majority voting changed the greedy `sample_idx = 0` action on 66 steps (`11.46%`), above the `3%` retention threshold. `P5` therefore remains in the six-comparison primary family.
3. **Retention of `M2` formal repeats.** On the 30-pair fixed-mid gate, `M2` flipped win/loss outcome on `3/30` pairs (`10.0%`) and `M4` flipped on `4/30` pairs (`13.33%`, two wins to losses and two losses to wins). Because `M2` did not achieve `0/30` flips, formal repeats on `valid_unseen` are retained for `M2`, `M4`, and `M4-V` to measure `pass^3` and per-task flip rates.
4. **Verifier soft-rule gating and `v3-r2` refinement.** Under the freeze protocol, any rule in `R1` to `R5` whose false-penalty rate on necessary actions exceeds `10%` on the gate must be refined or disabled before formal runs start. On the initial `verifier-v1` gate logs (35 episodes, 551 candidate penalty events; `necessity-v2-20261203`), Member D's audit found `7` true necessary-action penalties, `475` non-necessary actions, and `69` unknown cases (`0` unlabeled). Member D therefore tightened `R2`, `R4`, and `R5` into `verifier-v3` (`release_id=v3-r2`), removing `223` of the `551` fixed-pool penalties (including all `7` true cases and all `69` unknown cases) while retaining `328` non-necessary action penalties, introducing `0` new penalties (`M4-V`: `19/80/0/22/1`; `M5-V`: `96/104/0/5/1` for `R1` to `R5`), and changing top-choice selection on `30` (`M4-V`) and `15` (`M5-V`) steps (all counts independently verified during freeze audit). In parallel, an `in_view` visibility replay across all `40` `M4-V` and `M5-V` gate episodes (`885` steps, `0` unknown) found `0/385` (`M4-V`) and `0/500` (`M5-V`) decision changes from budget-truncated memory evidence, and `3/385` (`0.78%`) and `1/500` (`0.20%`) under `verifier-v3` when removing all declared out-of-view evidence (including the five-transition `/history` window). The formal suite therefore retains all five rules `R1` to `R5` at unit weight under `verifier-v3` (`configs/verifier_final_v3_r2.json`, freeze tag `formal-freeze-v3-r2-20261203`), alongside executable-command hard filtering and bounded fallback; `R3` had zero gate candidate exposure and is retained by engineering semantics and regression tests without claiming a statistical zero-error rate.

### 4.5 Concurrent execution, caching, and runtime guardrails

`runner/run.py` runs a pool of slot-isolated workers (`workers=8` across both the Phase 2 gate and the formal run) behind a shared token-bucket rate limiter capped at `8.0` requests per second and `14,000` tokens per second. To prevent budget exhaustion from starving any group, mandatory configurations run first in interleaved 20-episode batches before any secondary ablations start.

Every LLM request carries a SHA-256 `cache_key` computed from the pinned model name, prompt, parameters, and deterministic `seed`. If a run stops mid-episode, the launcher deletes orphaned `.jsonl.tmp` files and incomplete logs, replays completed steps from the local response cache without billing extra API calls, and skips every `run_key` already recorded in `summary.jsonl`.

The runner enforces four error-handling rules and four automated pause guardrails:

- **Error handling.** Account errors and HTTP 400 responses halt the runner immediately. Transient HTTP 429, 5xx, and timeout errors trigger exponential backoff that does not increment step counts; five consecutive failures on one episode mark it `infra_failure` for later replay with the same `seed`. Content-filter blocks retry once and, if still blocked, exclude that task across all groups.
- **Automated pause guardrails.** The runner halts globally if any non-thinking response returns `reasoning_tokens > 0`, and pauses an individual configuration if its trailing 200-call format or length-error rate exceeds `2%`, its HTTP 429 rate reaches `1%` after at least 50 attempts, or an input prompt exceeds `1.5x` the gate `p99.9` token length. Any paused configuration requires manual review before resuming. Phase-level stop-dispatch caps in RMB halt new episode dispatches once reached while letting in-flight episodes finish (set to `220` RMB for the mandatory phase, `40` RMB for the stability-repeat phase, and `260` RMB overall, within the `350` RMB project limit).

During multi-day runs, we run a 10-prompt uncached consistency check at temperature `0.0` twice daily to verify that the pinned snapshot model ID is preserved and at least `9/10` outputs match the freeze-time baseline.
