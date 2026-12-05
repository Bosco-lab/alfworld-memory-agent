# Structured Memory and Verifier-Guided Planning in ALFWorld

Implementation, frozen configurations, and reproducible analysis for the HKU DASE7506 Final Research Project studying structured state memory (`M1`–`M5`) and verifier-guided action selection (`M4-V`, `M5-V`, `M4-SC`) in text-only ALFWorld.

- **Frozen formal release tag:** [`formal-freeze-v3-r2-20261203`](https://github.com/Bosco-lab/alfworld-memory-agent/releases/tag/formal-freeze-v3-r2-20261203) (commit `9302dd0`)
- **Formal matrix:** 4,360 episodes (132,344 steps) across `valid_seen` (140 tasks) and `valid_unseen` (134 tasks), `T_max = 100`
- **Model snapshot:** `qwen3.5-flash-2026-02-23` via OpenAI-compatible Alibaba Cloud Bailian API (`enable_thinking=False`)
- **Model checkpoints:** None. This project performs no weight fine-tuning; all runnable artifacts are source code, pinned configs, task manifests, frozen verifier profiles (`configs/verifier_final_v3_r2.json`), and archived trajectories in GitHub Releases.

---

## Main Results to Verify

Primary endpoint: `SR@30` (win within 30 steps) on `repeat_id = 0` across all 274 paired tasks (`valid_seen` + `valid_unseen`), with two-sided exact paired tests and Holm-Bonferroni correction ($\alpha = 0.05$):

| ID    | Comparison (budget)      | Baseline `SR@30` | Treatment `SR@30` | Diff (pp) | Holm $p$ | Significant |
|:----- |:------------------------ | --------------:| ---------------:| ---------:| --------:|:-----------:|
| `P1a` | `M4 - M2` (wide)         | 74.45%         | 63.50%          | -10.95    | 0.00113  | Yes         |
| `P1b` | `(M4 - M2) tight - wide` | --             | --              | +0.36     | 1.00000  | No          |
| `P2`  | `M5 - M4` (mid)          | 63.50%         | 66.06%          | +2.55     | 0.49558  | No          |
| `P3`  | `M4 - M3` (mid)          | 72.26%         | 63.50%          | -8.76     | 0.01675  | Yes         |
| `P4`  | `M4-V - M4` (mid)        | 63.50%         | 74.45%          | +10.95    | 8.30e-6  | Yes         |
| `P5`  | `M4-V - M4-SC` (mid)     | 66.79%         | 74.45%          | +7.66     | 0.00301  | Yes         |

Pre-computed reference outputs are committed under `reports/e_formal_20261205/`, `reports/a_counterfactual_v3_r2_20261205/`, `reports/a_report_and_figures_20261205/`, and `reports/d_formal_audit_20261205/`.

---

## Repository Layout

- `agent/`: ALFWorld wrapper (`env.py`), episode loop (`loop.py`), context builder & tokenizer (`context.py`), prompts (`prompts.py`), memory modules (`memory*.py`), generator (`generator.py`), and `verifier-v3` (`verifier.py`, `verifier_profile.py`).
- `runner/`: Multi-worker resumable batch runner (`runner/run.py`).
- `scripts/`: Unified experiment entrypoint (`run_cd_experiment.py`), task manifest check (`build_task_manifests.py`), and offline verifier/SC audit suite (`scripts/formal_audit_20261205/`).
- `eval/`: Formal paired statistics, tables, figures, and run audit (`eval/formal_tables.py`, `eval/formal_statistics.py`, `eval/formal_run_audit.py`).
- `analysis/`: Offline counterfactual verifier analysis (`analysis/counterfactual.py`) and diagnostics.
- `configs/`: Formal matrix YAML (`formal_4360_s100_20261202.yaml`), frozen verifier profile with 51 file SHA-256 hashes (`verifier_final_v3_r2.json`), smoke/pilot configs, and `configs/tasks/` manifests.
- `tests/`: Automated unit and integration tests (offline, zero API calls).

---

## 1. Environment Setup

Tested on **Ubuntu 22.04 / 24.04 (or WSL2)** on a local Linux filesystem (not `/mnt/c`) with **Python 3.11** (verified on `3.11.18`).

Key pinned dependencies (full lockfile in `requirements.lock`):

- `alfworld==0.4.2`
- `textworld==1.7.0`
- `fast-downward-textworld==20.6.4`
- `openai==3.55.1`
- `transformers==5.23.0`
- `scipy==1.17.1`, `pandas==3.1.1`, `numpy==2.4.6`, `matplotlib==3.11.2`, `pytest==9.2.0`

Install system build tools, `uv`, and the locked Python 3.11 environment:

```bash
sudo apt update && sudo apt install -y \
  build-essential python3-dev libffi-dev libssl-dev cmake git curl unzip

curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

git clone https://github.com/Bosco-lab/alfworld-memory-agent.git
cd alfworld-memory-agent

uv venv .venv --python 3.11
source .venv/bin/activate

# GCC 13 compatibility flags for textworld/fast-downward C extensions on Ubuntu 24.04
CFLAGS="-Wno-error=incompatible-pointer-types -Wno-error=implicit-function-declaration" \
  uv pip install -r requirements.lock
```

---

## 2. Data and Tokenizer Setup

Download ALFWorld `json_2.1.1` (~5 GB free space recommended), verify dataset hashes and task manifests, and cache the pinned tokenizer (`Qwen/Qwen3.5-9B`, revision `c2022362`):

```bash
mkdir -p "$HOME/alfworld_data"
export ALFWORLD_DATA="$HOME/alfworld_data"
alfworld-download

# Verify ALFWorld dataset files (3,553 train / 140 valid_seen / 134 valid_unseen)
(cd "$ALFWORLD_DATA" && sha256sum -c "$OLDPWD/configs/tasks/data_sha256.txt" --quiet) && echo "DATA SHA256 OK"
python scripts/build_task_manifests.py --check

# Cache and verify the pinned Qwen3.5-9B tokenizer for offline context accounting
python -m agent.context
```

---

## 3. Reproducing Main Results (Offline, Zero API Cost)

All main tables, figures, counterfactual verifier results, and verifier/SC audits reported in the paper can be reproduced offline with **no API key** using the archived formal trajectories from Release `formal-freeze-v3-r2-20261203`.

### Step 3.1: Run offline test suites

```bash
export ALFWORLD_DATA="$HOME/alfworld_data"
HF_HUB_OFFLINE=1 python -m pytest tests -q
python -m unittest discover -s scripts/formal_audit_20261205 -p 'test_*.py' -v
```

### Step 3.2: Download and verify archived formal trajectories

```bash
mkdir -p work/formal_data
curl -L -o work/formal_data/formal_4360_v3_r2_logs_and_audit_20261205.tar.gz \
  https://github.com/Bosco-lab/alfworld-memory-agent/releases/download/formal-freeze-v3-r2-20261203/formal_4360_v3_r2_logs_and_audit_20261205.tar.gz
curl -L -o work/formal_data/SHA256SUMS.txt \
  https://github.com/Bosco-lab/alfworld-memory-agent/releases/download/formal-freeze-v3-r2-20261203/SHA256SUMS.txt

(cd work/formal_data && grep formal_4360_v3_r2_logs_and_audit_20261205.tar.gz SHA256SUMS.txt | sha256sum -c -)
tar -xzf work/formal_data/formal_4360_v3_r2_logs_and_audit_20261205.tar.gz -C work/formal_data

RUN_DIR="work/formal_data/formal_4360_s100_20261202-p3-memory-p3-memory-render-v1-verifier-v3-freeze-r2"
```

### Step 3.3: Reproduce paired statistical tables and plots (Tables 1, 2, 6; primary/budget/cost figures)

```bash
# Output directory must not already exist
python -m eval.formal_tables "$RUN_DIR/summary.jsonl" \
  --metadata "$RUN_DIR/run_meta.json" \
  --out work/repro_formal_stats
```

Verify outputs in `work/repro_formal_stats/` (`table1_main_mid_r0.csv`, `table2_primary_SR30.csv`, `table6_stability_SR100.csv`, `budget_effects.csv`, `primary_SR30.png`, `cost_success.png`, `budget_effects.png`) against `reports/e_formal_20261205/`.

### E behavior metrics and common figure style (2026-12-06)

E completed exact offline replay evidence for all 4,360 episodes / 132,344 steps, including repeated-search and loop metrics. The eight mid-budget r0 groups each contain 274 tasks; 32 condition/repeat cells stay separate. All 565 final failures have nonexclusive symptom labels, consistent with the existing triage queue. D progress and C formal memory-error scores remain pending (null). See [behavior aggregates](reports/e_behavior_20261205/README.md) and [E14 methods](docs/E14_行为指标与绘图规范.md).

To reproduce the behavioral columns, run this before Step 3.3 and add `--behavior work/repro_e_behavior/aggregate.json` to its `eval.formal_tables` command. Without this argument the semantic columns remain explicitly pending.

```bash
PYTHON_DOTENV_DISABLED=1 HF_HUB_OFFLINE=1 python -m eval.behavior_runner \
  --run-dir "$RUN_DIR" --data-dir "$ALFWORLD_DATA" \
  --out work/repro_e_behavior --workers 4
```

The three E supplement figures (`primary_SR30`, `cost_success`, `budget_effects`) now follow A's common visual specification: DejaVu Sans, the exact eight-group palette, 300 DPI PNG + editable SVG + PDF. Statistical values are unchanged; future E figures use `eval.paper_style`. Other members' Figure 1-6 files are untouched. See [style checks](reports/e_formal_20261205/figure_style_receipt.json).

E's [manuscript content draft](reports/e_paper_20261206/E_sections_draft.md) and [verified bibliography](reports/e_paper_20261206/references.bib) cover the E-owned abstract, introduction, related work and overall results/discussion, with E-side AI-use/contribution wording. The draft does not replace other contributors' sections or infer the missing C/D scores.

Worker-local pure parse-tree caching (`eval/replay_parse_cache.py`, tested in `tests/test_replay_parse_cache.py`) accelerates offline replays; every caller receives a deep copy. Environment states, facts, feedback and transitions are never cached. Original replay-producer hashes remain explicit when verified results are resumed.

Final offline regression: 1394 passed, 84 subtests passed. The 51 frozen source hashes, YAML/profile/tag remain unchanged; additional model requests: 0.

### Step 3.4: Reproduce offline counterfactual verifier analysis (`M4-V` and `M5-V`)

```bash
HF_HUB_OFFLINE=1 python analysis/counterfactual.py \
  --log-dir "$RUN_DIR" \
  --verifier-profile configs/verifier_final_v3_r2.json \
  --data-dir "$ALFWORLD_DATA" \
  --output-json work/repro_counterfactual.json \
  --output-md work/repro_counterfactual.md \
  --workers 4
```

Expected key figures (matching `reports/a_counterfactual_v3_r2_20261205/counterfactual_v3_r2_20261205.json`):

- `M4-V` (542 episodes, 14,169 scored rounds): selection flip rate `1.40%` (`199/14,169`), false penalties `40/11,905` (`0.34%`), missed penalties `463/12,328` (`3.76%`).
- `M5-V` (274 episodes, 7,187 scored rounds): `100%` PDDL replay match (`274/274`), `0.00%` flip rate, `0.00%` false/missed penalties.

### Step 3.5: Reproduce formal verifier premise and self-consistency audits

Full step-by-step replay commands (using a separate frozen checkout at tag `formal-freeze-v3-r2-20261203`) are documented in `docs/D_formal_audit_20261205.md`; reference outputs are in `reports/d_formal_audit_20261205/`.

---

## 4. Running Online Experiments from Scratch (Requires API Key)

Full re-execution of the 4,360-episode matrix requires an Alibaba Cloud Bailian (DashScope) API key (recorded total API spend: 157.85 CNY actual / 186.51 CNY nominal).

### Configure credentials

```bash
cp .env.example .env
# Edit .env and set:
#   DASHSCOPE_API_KEY=<your-api-key>
#   LLM_KEY_ALIAS=<your-alias>
#   LLM_MODEL=qwen3.5-flash-2026-02-23
```

### Zero-API preflight check (verifies frozen profile and all 51 source SHA-256 hashes)

```bash
HF_HUB_OFFLINE=1 python scripts/run_cd_experiment.py \
  --config configs/formal_4360_s100_20261202.yaml \
  --verifier-profile configs/verifier_final_v3_r2.json \
  --check
```

### Small online smoke run (pilot subset)

```bash
HF_HUB_OFFLINE=1 python scripts/run_cd_experiment.py \
  --config configs/cd_main8_pilot_s100.yaml \
  --verifier-version verifier-v3 \
  --workers 4
```

### Full 4,360-episode formal matrix

```bash
HF_HUB_OFFLINE=1 python scripts/run_cd_experiment.py \
  --config configs/formal_4360_s100_20261202.yaml \
  --verifier-profile configs/verifier_final_v3_r2.json
```

---

## Team Contributions

- **Member A (Jingchun Zhao):** ALFWorld slot environment (`agent/env.py`), episode loop (`agent/loop.py`), batch runner (`runner/run.py`), formal 4,360-episode execution, offline counterfactual analysis (`analysis/counterfactual.py`), and report figures/sections.
- **Member B (Weitao Meng):** LLM API client, prompt engineering (`p3`), context budget calibration, candidate generator, and billing reconciliation.
- **Member C (Jiashao He):** Structured memory schema (`memory-v1`), LLM/rule memory modules (`M4`/`M5`), and memory accuracy evaluation.
- **Member D (Haonan Wu):** Verifier rules (`verifier-v3` `R1`–`R5`), trajectory replay, `in_view` visibility audit, and formal verifier/SC audits.
- **Member E (Zhongtian Zhang):** Pre-registered statistical evaluation (`P1a`–`P5`, Holm correction, `pass^3`), run audit tooling, and formal tables/figures.
