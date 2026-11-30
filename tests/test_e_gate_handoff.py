"""Outcome-independent gate selection and scoped runtime metadata regressions."""
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from eval.gate_handoff import build, select_phase1
from eval.gate_subset import TASK_TYPES, task_type
from eval.run_audit import audit
from tests.test_e_handoff_audit import config_row

ROOT = Path(__file__).resolve().parents[1]


def test_phase1_is_balanced_subset_independent_of_input_order():
    gate = [f"{kind}-Mug-None-Desk-1/trial_{i}" for kind in TASK_TYPES for i in range(10)]
    selected = select_phase1(gate)
    assert len(selected) == len(set(selected)) == 20
    assert set(selected) <= set(gate)
    assert selected == select_phase1(list(reversed(gate)))
    assert sorted(Counter(map(task_type, selected)).values()) == [3, 3, 3, 3, 4, 4]
    with pytest.raises(ValueError, match="duplicate"):
        select_phase1(gate + [gate[0]])


def test_handoff_reproduces_committed_candidates_and_hashes(tmp_path):
    out = tmp_path / "handoff"
    result = build(ROOT / "configs/tasks/train.jsonl", ROOT / "configs/tasks", out)
    committed = ROOT / "configs/tasks/e_gate_candidates_20261130"
    assert result["gate_count"] == 60 and result["phase1_is_gate_subset"]
    assert result["excluded_count"] == 26 and result["expected_episode_count"] == 40
    assert result["status"] == "candidate_pending_team_confirmation"
    for path in out.iterdir():
        assert path.read_bytes() == (committed / path.name).read_bytes()
    sums = json.loads((out / "SHA256SUMS.json").read_text())
    for name, digest in sums.items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    pairs = [json.loads(s) for s in (out / "gate_phase1_expected_pairs.jsonl").read_text().splitlines()]
    assert len(pairs) == 20 and all(p["groups"] == ["M2", "M5"] and p["repeat_id"] == 0 for p in pairs)
    with pytest.raises(ValueError, match="already exists"):
        build(ROOT / "configs/tasks/train.jsonl", ROOT / "configs/tasks", out)


def test_new_development_tasks_cannot_leak_into_gate(tmp_path):
    source = ROOT / "configs/tasks"
    for name in ("trial5_train.txt", "tuning20_train.txt", "cd_spoon1_train.txt", "cd_memory_p3_dev3_train.txt", "d_pilot1_train.txt"):
        (tmp_path / name).write_bytes((source / name).read_bytes())
    inventory = [json.loads(s) for s in (source / "train.jsonl").read_text().splitlines()]
    known = set().union(*((tmp_path / n).read_text().split() for n in ("trial5_train.txt", "tuning20_train.txt", "cd_spoon1_train.txt")))
    new = next(r["task_id"] for r in inventory if r["task_id"] not in known)
    (tmp_path / "cd_memory_p3_dev3_train.txt").write_text(new + "\n")
    with pytest.raises(ValueError, match="additional exclusions"):
        build(source / "train.jsonl", tmp_path, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("group,prompt", [("M4", "memory-p3"), ("M5", None)])
def test_a_group_memory_versions_are_read_without_log_diagnostics(group, prompt):
    row = config_row(group=group)
    meta = dict(group_memory_versions={row["config_id"]: dict(
        group=group, memory_prompt_version=prompt, memory_render_version="memory-render-v1")})
    result = audit([row], meta)
    assert result["configuration_complete"] and not result["issues"]
    assert result["groups"][0]["observed"]["memory_prompt_version"] == [prompt]
    # Metadata must also constrain logged diagnostics, not just fill missing data.
    row["memory_update"] = dict(diagnostics=dict(prompt_version=prompt, renderer_version="WRONG"))
    assert any(i.get("field") == "memory_render_version" for i in audit([row], meta)["issues"])


def test_group_metadata_conflicts_and_wrong_config_are_not_silently_accepted():
    row = config_row(group="M4")
    meta = dict(memory_render_version="v1", group_memory_versions={row["config_id"]: dict(
        memory_prompt_version="memory-p3", memory_render_version="v2")})
    assert audit([row], meta)["issues"]
    meta = dict(group_memory_versions={"OTHER": dict(memory_prompt_version="memory-p3", memory_render_version="v1")})
    assert not audit([row], meta)["configuration_complete"]
