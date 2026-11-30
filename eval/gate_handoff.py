"""Build reproducible gate candidates and a nested phase-one subset; no API calls."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from eval.gate_subset import TASK_TYPES, select_tasks, sha256, task_type

REGISTERED = ("trial5_train.txt", "tuning20_train.txt", "cd_spoon1_train.txt",
              "c_memory_p6_pilot3_train_20261129.txt", "c_memory_capability4_train_20261129.txt")
CROSSCHECK = ("cd_memory_p3_dev3_train.txt", "d_pilot1_train.txt")


def canonical_sha256(path):
    """Source text hash independent of checkout line endings and UTF-8 BOM."""
    return hashlib.sha256(Path(path).read_text(encoding="utf-8-sig").encode("utf-8")).hexdigest()


def select_phase1(gate, size=20, seed=20261124):
    if type(size) is not int or not len(TASK_TYPES) <= size <= len(gate):
        raise ValueError("phase-one size must cover all types and fit inside the gate")
    if len(gate) != len(set(gate)):
        raise ValueError("duplicate gate task IDs")
    base, extra = divmod(size, len(TASK_TYPES))
    extra_types = set(sorted(TASK_TYPES, key=lambda t: (
        hashlib.sha256(f"phase1-extra|{seed}|{t}".encode()).hexdigest(), t))[:extra])
    selected = []
    for kind in TASK_TYPES:
        pool = [t for t in gate if task_type(t) == kind]
        count = base + (kind in extra_types)
        if len(pool) < count:
            raise ValueError(f"insufficient gate tasks for {kind}")
        pool.sort(key=lambda t: (hashlib.sha256(f"phase1|{seed}|{kind}|{t}".encode()).hexdigest(), t))
        selected.extend(pool[:count])
    return selected


def build(inventory, task_dir, out, seed=20261124, previous_dir=None, previous_commit=None):
    inventory, task_dir, out = Path(inventory), Path(task_dir), Path(out)
    if out.exists():
        raise ValueError("output already exists; preserve the previous handoff")
    rows = [json.loads(line) for line in inventory.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    tasks = {}
    for row in rows:
        tid = row["task_id"]
        if tid in tasks or row["split"] != "train" or row["task_type"] != task_type(tid):
            raise ValueError("duplicate, non-train or misclassified inventory row")
        if not isinstance(row.get("sha256"), str) or len(row["sha256"]) != 64:
            raise ValueError("inventory must record each game SHA256")
        tasks[tid] = row
    lists = {}
    for name in REGISTERED + CROSSCHECK:
        ids = (task_dir / name).read_text(encoding="utf-8-sig").split()
        if not ids or len(ids) != len(set(ids)) or set(ids) - tasks.keys():
            raise ValueError(f"invalid development list: {name}")
        lists[name] = set(ids)
    excluded = set().union(*(lists[n] for n in REGISTERED))
    # Unregistered development tasks must block generation, never silently leak.
    for name in CROSSCHECK:
        if lists[name] - excluded:
            raise ValueError(f"additional exclusions require review: {name}")
    gate = select_tasks(list(tasks), excluded, per_type=10, seed=seed)
    phase1 = select_phase1(gate, seed=seed)
    prior = None
    if previous_dir is not None:
        previous_dir = Path(previous_dir)
        if not isinstance(previous_commit, str) or not re.fullmatch(r"[0-9a-f]{40}", previous_commit):
            raise ValueError("previous candidate provenance requires a full source commit")
        prior_sums = json.loads((previous_dir / "SHA256SUMS.json").read_text(encoding="utf-8-sig"))
        for name, digest in prior_sums.items():
            if Path(name).name != name or sha256(previous_dir / name) != digest:
                raise ValueError(f"previous candidate checksum mismatch: {name}")
        old_gate = (previous_dir / "gate60_train.txt").read_text(encoding="utf-8-sig").splitlines()
        old_phase = (previous_dir / "gate_phase1_20_train.txt").read_text(encoding="utf-8-sig").splitlines()
        old_excluded = set(json.loads((previous_dir / "exclusion_audit.json").read_text())["excluded_task_ids"])
        prior = dict(source_directory=previous_dir.name, source_commit=previous_commit,
            source_files_sha256={**prior_sums, "SHA256SUMS.json": sha256(previous_dir / "SHA256SUMS.json")},
            previous_excluded_count=len(old_excluded), added_excluded_task_ids=sorted(excluded - old_excluded),
            removed_excluded_task_ids=sorted(old_excluded - excluded),
            gate_ids_and_order_unchanged=gate == old_gate, phase1_ids_and_order_unchanged=phase1 == old_phase,
            previous_gate_overlap=sorted(set(old_gate) & excluded), previous_phase1_overlap=sorted(set(old_phase) & excluded))
    out.mkdir(parents=True)
    write_json = lambda name, obj: (out / name).write_text(
        json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    for stem, ids in (("gate60_train", gate), ("gate_phase1_20_train", phase1)):
        (out / (stem + ".txt")).write_text("\n".join(ids) + "\n", encoding="utf-8", newline="\n")
        (out / (stem + ".jsonl")).write_text("".join(
            json.dumps(tasks[t], ensure_ascii=False) + "\n" for t in ids), encoding="utf-8", newline="\n")
    (out / "gate_phase1_expected_pairs.jsonl").write_text("".join(
        json.dumps(dict(split="train", task_id=t, repeat_id=0, groups=["M2", "M5"]), ensure_ascii=False) + "\n"
        for t in phase1), encoding="utf-8", newline="\n")
    exclusion = dict(excluded_count=len(excluded), excluded_task_ids=sorted(excluded),
        source_hash_format="UTF-8 without BOM; universal line endings normalized to LF",
        lists={n: dict(count=len(ids), canonical_sha256=canonical_sha256(task_dir / n),
                       outside_registered_exclusions=sorted(ids - excluded)) for n, ids in lists.items()},
        gate_overlap=sorted(set(gate) & excluded), phase1_overlap=sorted(set(phase1) & excluded),
        scope="Only registered lists in this repository; undisclosed development runs remain unknown.")
    write_json("exclusion_audit.json", exclusion)
    manifest = dict(schema_version="e-gate-handoff-v2", status="candidate_pending_team_confirmation",
        seed=seed, inventory_count=len(tasks), inventory_canonical_sha256=canonical_sha256(inventory),
        source_hash_format="UTF-8 without BOM; universal line endings normalized to LF",
        inventory_ids_sha256=hashlib.sha256(("\n".join(sorted(tasks)) + "\n").encode()).hexdigest(),
        excluded_count=len(excluded), gate_count=len(gate), phase1_count=len(phase1),
        gate_counts_by_type=dict(Counter(map(task_type, gate))),
        phase1_counts_by_type=dict(Counter(map(task_type, phase1))),
        gate_selection="sha256(seed|task_type|task_id) rank within type; ten per type",
        phase1_selection="three per type; two extra types ranked by sha256(phase1-extra|seed|type); tasks ranked by sha256(phase1|seed|type|task_id)",
        phase1_is_gate_subset=set(phase1) <= set(gate), remaining_gate_count=len(set(gate) - set(phase1)),
        phase1_repeat_id=0, phase1_groups=["M2", "M5"], expected_episode_count=40,
        runtime_conditions="Not frozen: max_steps, budgets and runtime YAML require team confirmation.",
        game_hash_verification="Copied from official inventory; live dataset verification reported separately.",
        tasks=[dict(task_id=t, task_type=task_type(t), gamefile=tasks[t]["gamefile"],
                    game_sha256=tasks[t]["sha256"], phase1=t in set(phase1)) for t in gate])
    if prior is not None:
        prior["data_files_unchanged"] = {name: sha256(out / name) == sha256(previous_dir / name)
            for name in ("gate60_train.txt", "gate60_train.jsonl", "gate_phase1_20_train.txt",
                         "gate_phase1_20_train.jsonl", "gate_phase1_expected_pairs.jsonl")}
        manifest["previous_candidate"] = prior
    write_json("manifest.json", manifest)
    write_json("SHA256SUMS.json", {p.name: sha256(p) for p in sorted(out.iterdir()) if p.is_file()})
    return manifest


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inventory", type=Path, default=Path("configs/tasks/train.jsonl"))
    p.add_argument("--task-dir", type=Path, default=Path("configs/tasks"))
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--seed", type=int, default=20261124)
    p.add_argument("--previous-dir", type=Path, help="Preserved prior candidate directory")
    p.add_argument("--previous-commit", help="Full commit that supplied the prior candidate")
    args = p.parse_args(argv)
    try:
        result = build(args.inventory, args.task_dir, args.out, args.seed, args.previous_dir, args.previous_commit)
    except (OSError, ValueError, KeyError) as exc:
        p.error(str(exc))
    print(json.dumps({k: result[k] for k in ("status", "gate_count", "phase1_count", "phase1_counts_by_type", "expected_episode_count")}, indent=2))


if __name__ == "__main__":
    main()
