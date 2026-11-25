"""Deterministic, outcome-independent training gate selection (no environment/API)."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

TASK_TYPES = (
    "pick_and_place_simple", "look_at_obj_in_light", "pick_clean_then_place_in_recep",
    "pick_heat_then_place_in_recep", "pick_cool_then_place_in_recep", "pick_two_obj_and_place",
)


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def task_type(task_id):
    matches = [kind for kind in TASK_TYPES if task_id.split("/")[0].startswith(kind + "-")]
    if len(matches) != 1:
        raise ValueError(f"Cannot classify task: {task_id}")
    return matches[0]


def select_tasks(task_ids, excluded, per_type=10, seed=20261124):
    if per_type < 1:
        raise ValueError("per_type must be positive")
    if len(task_ids) != len(set(task_ids)):
        raise ValueError("duplicate task IDs in inventory")
    missing = set(excluded) - set(task_ids)
    if missing:
        raise ValueError(f"Exclusion IDs absent from inventory: {sorted(missing)}")
    buckets = {kind: [] for kind in TASK_TYPES}
    for task_id in task_ids:
        if task_id not in excluded:
            buckets[task_type(task_id)].append(task_id)
    selected = []
    for kind in TASK_TYPES:
        eligible = buckets[kind]
        if len(eligible) < per_type:
            raise ValueError(f"Insufficient tasks for {kind}: {len(eligible)}")
        # Hash ranking is independent of filesystem order and Python RNG versions.
        rank = lambda task_id: (hashlib.sha256(f"{seed}|{kind}|{task_id}".encode()).hexdigest(), task_id)
        selected.extend(sorted(eligible, key=rank)[:per_type])
    return selected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--exclude", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--per-type", type=int, default=10)
    parser.add_argument("--seed", type=int, default=20261124)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("--out already exists; use a new directory")
    root = args.data_dir / "json_2.1.1" / "train"
    games = {path.parent.relative_to(root).as_posix(): path for path in sorted(root.glob("*/*/game.tw-pddl"))}
    if not games:
        parser.error("no training game files found")
    excluded, sources = set(), []
    for path in args.exclude:
        ids = path.read_text(encoding="utf-8-sig").split()
        if len(ids) != len(set(ids)):
            parser.error(f"duplicate exclusion IDs in {path}")
        excluded.update(ids)
        sources.append({"file": path.name, "sha256": sha256(path), "count": len(ids)})
    selected = select_tasks(list(games), excluded, args.per_type, args.seed)
    inventory = "\n".join(sorted(games)) + "\n"
    manifest = {
        "schema_version": "e-gate-v1", "status": "candidate_pending_team_confirmation",
        "split": "train", "selection": "sha256(seed|task_type|task_id) ranking within each task type",
        "allocation": "balanced", "seed": args.seed, "per_type": args.per_type,
        "inventory_count": len(games), "inventory_ids_sha256": hashlib.sha256(inventory.encode()).hexdigest(),
        "exclusion_sources": sources, "excluded_count": len(excluded), "excluded_task_ids": sorted(excluded),
        "selected_count": len(selected), "counts_by_type": dict(Counter(map(task_type, selected))),
        "tasks": [{"task_id": task_id, "task_type": task_type(task_id),
                   "gamefile": games[task_id].relative_to(args.data_dir).as_posix(),
                   "game_sha256": sha256(games[task_id])} for task_id in selected],
    }
    args.out.mkdir(parents=True)
    (args.out / "gate60_train.txt").write_text("\n".join(selected) + "\n", encoding="utf-8")
    (args.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("selected_count", "excluded_count", "counts_by_type", "status")}, indent=2))


if __name__ == "__main__":
    main()
