"""Outcome-independent gate selection and scoped runtime metadata regressions."""
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from eval.gate_handoff import build, select_phase1, canonical_sha256, REGISTERED, CROSSCHECK
from eval.gate_subset import TASK_TYPES, task_type
from eval.run_audit import audit
from tests.test_e_handoff_audit import config_row

ROOT = Path(__file__).resolve().parents[1]
PREVIOUS = ROOT / "configs/tasks/e_gate_candidates_20261130"
PREVIOUS_COMMIT = "eabfab0ed6cda1b77e5e9adeae981245863eee01"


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
    result = build(ROOT / "configs/tasks/train.jsonl", ROOT / "configs/tasks", out,
                   previous_dir=PREVIOUS, previous_commit=PREVIOUS_COMMIT)
    committed = ROOT / "configs/tasks/e_gate_candidates_20261130_exclude32"
    assert result["gate_count"] == 60 and result["phase1_is_gate_subset"]
    assert result["excluded_count"] == 32 and result["expected_episode_count"] == 40
    prior = result["previous_candidate"]
    assert prior["previous_excluded_count"] == 26
    assert len(prior["added_excluded_task_ids"]) == 6 and not prior["removed_excluded_task_ids"]
    assert all(prior["data_files_unchanged"].values())
    assert sha256_bytes(PREVIOUS / "manifest.json") != sha256_bytes(out / "manifest.json")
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
    for name in REGISTERED + CROSSCHECK:
        (tmp_path / name).write_bytes((source / name).read_bytes())
    inventory = [json.loads(s) for s in (source / "train.jsonl").read_text().splitlines()]
    known = set().union(*((tmp_path / n).read_text().split() for n in REGISTERED))
    new = next(r["task_id"] for r in inventory if r["task_id"] not in known)
    (tmp_path / "cd_memory_p3_dev3_train.txt").write_text(new + "\n")
    with pytest.raises(ValueError, match="additional exclusions"):
        build(source / "train.jsonl", tmp_path, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def sha256_bytes(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_c_registration_counts_unique_tasks_and_preserves_exact_source_hashes():
    folder = ROOT / "configs/tasks"
    old = set().union(*((folder / n).read_text().split() for n in REGISTERED[:3]))
    p6 = set((folder / REGISTERED[3]).read_text().split())
    capability = set((folder / REGISTERED[4]).read_text().split())
    assert len(old) == 26 and len(p6) == 3 and len(capability) == 4
    assert len(p6 & old) == 1 and len(p6 - old) == 2
    assert not capability & (old | p6)
    assert len(old | p6 | capability) == 32
    assert sha256_bytes(folder / REGISTERED[3]) == "554e298a19d9b27e2d971bb92fdf9dfe696db9cda8ae651ab8289fedfc28effa"
    assert sha256_bytes(folder / REGISTERED[4]) == "7a7ae8d39fe5219de7f5a3c164229e8b78840a8498cfed37cb24b5de8386dd89"


def test_added_registered_development_task_is_excluded_not_silently_selected(tmp_path):
    source = ROOT / "configs/tasks"
    for name in REGISTERED + CROSSCHECK:
        (tmp_path / name).write_bytes((source / name).read_bytes())
    selected = (PREVIOUS / "gate60_train.txt").read_text().splitlines()[0]
    p = tmp_path / REGISTERED[4]
    p.write_text(p.read_text() + selected + "\n", encoding="utf-8")
    result = build(source / "train.jsonl", tmp_path, tmp_path / "out",
                   previous_dir=PREVIOUS, previous_commit=PREVIOUS_COMMIT)
    assert result["excluded_count"] == 33
    assert selected not in {t["task_id"] for t in result["tasks"]}
    assert not result["previous_candidate"]["gate_ids_and_order_unchanged"]
    assert result["previous_candidate"]["previous_gate_overlap"] == [selected]


def test_previous_archive_tampering_stops_generation(tmp_path):
    prior = tmp_path / "prior"
    prior.mkdir()
    for path in PREVIOUS.iterdir():
        if path.is_file():
            (prior / path.name).write_bytes(path.read_bytes())
    (prior / "gate60_train.txt").write_text("tampered\n")
    with pytest.raises(ValueError, match="previous candidate checksum mismatch"):
        build(ROOT / "configs/tasks/train.jsonl", ROOT / "configs/tasks", tmp_path / "out",
              previous_dir=prior, previous_commit=PREVIOUS_COMMIT)
    assert not (tmp_path / "out").exists()


def test_canonical_source_hash_matches_c_defined_bom_and_line_endings(tmp_path):
    path = tmp_path / "source.txt"
    path.write_bytes(b"\xef\xbb\xbfalpha\r\nbeta\rgamma\n")
    assert canonical_sha256(path) == hashlib.sha256(b"alpha\nbeta\ngamma\n").hexdigest()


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
