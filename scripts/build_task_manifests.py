"""Build reproducible task manifests using A's metadata interface.

Run from the repository root with Python 3.11:
    python scripts/build_task_manifests.py --data-dir "$ALFWORLD_DATA"

No API calls or environment episodes are run. Only dataset files are read.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent.env import TASK_TYPES, parse_game_metadata

EXPECTED_COUNTS = {"train": 3553, "valid_seen": 140, "valid_unseen": 134}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_checksums(path: Path) -> dict[str, str]:
    """Read A's sha256sum file; reject conflicting entries or malformed lines."""
    result: dict[str, str] = {}
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        if len(line) < 67 or line[64] != " " or line[65] not in " *":
            raise ValueError(f"Invalid checksum line {line_no}: {path}")
        digest, name = line[:64].lower(), line[66:]
        if any(c not in "0123456789abcdef" for c in digest) or not name:
            raise ValueError(f"Invalid checksum line {line_no}: {path}")
        if name in result and result[name] != digest:
            raise ValueError(f"Conflicting checksums for {name}")
        result[name] = digest
    if not result:
        raise ValueError(f"Empty checksum file: {path}")
    return result


def verified_hash(path: Path, data_dir: Path, checksums: dict[str, str]) -> str:
    relative = path.relative_to(data_dir).as_posix()
    expected = checksums.get(relative)
    if expected is None:
        raise ValueError(f"File absent from A's checksum list: {relative}")
    actual = sha256_file(path)
    if actual != expected:
        raise ValueError(f"SHA256 mismatch against A's dataset: {relative}")
    return actual


def collect_split(
    data_dir: Path, split: str, checksums: dict[str, str]
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """Mirror ALFWorld 0.4.2 collect_game_files filters, then sort by A's ID.

    Like ALFWorld, eligibility is decided by traj_data.json, not by assuming
    every game.tw-pddl is an eligible task. Metadata consistency and hashes
    are additional validation checks; a mismatch stops the build.
    """
    split_dir = data_dir / "json_2.1.1" / split
    if not split_dir.is_dir():
        raise FileNotFoundError(f"Split directory not found: {split_dir}")
    rows: list[dict[str, str]] = []
    excluded: Counter[str] = Counter()
    for trajectory in sorted(split_dir.rglob("traj_data.json")):
        if "movable" in str(trajectory.parent) or "Sliced" in str(trajectory.parent):
            excluded["movable_or_sliced"] += 1
            continue
        traj = json.loads(trajectory.read_text(encoding="utf-8"))
        task_type = traj["task_type"]
        if task_type not in TASK_TYPES:
            excluded["unsupported_task_type"] += 1
            continue
        gamefile = trajectory.parent / "game.tw-pddl"
        if not gamefile.is_file():
            excluded["missing_gamefile"] += 1
            continue
        game = json.loads(gamefile.read_text(encoding="utf-8"))
        if "solvable" not in game:
            excluded["missing_solvable"] += 1
            continue
        if not game["solvable"]:
            excluded["unsolvable"] += 1
            continue
        meta = parse_game_metadata(gamefile, data_dir=data_dir)
        if meta["split"] != split or meta["task_type"] != task_type:
            raise ValueError(f"A's path metadata disagrees with trajectory: {gamefile}")
        verified_hash(trajectory, data_dir, checksums)
        game_hash = verified_hash(gamefile, data_dir, checksums)
        rows.append({
            "task_id": meta["task_id"],
            "split": meta["split"],
            "task_type": meta["task_type"],
            "gamefile": meta["gamefile"],
            "sha256": game_hash,
        })
    rows.sort(key=lambda row: row["task_id"])
    return rows, dict(sorted(excluded.items()))


def validate_manifests(
    manifests: dict[str, list[dict[str, str]]],
    expected_counts: dict[str, int],
) -> None:
    if set(manifests) != set(expected_counts):
        raise ValueError("Manifest splits do not match the required splits")
    seen_ids: set[str] = set()
    seen_paths: set[str] = set()
    for split, rows in manifests.items():
        if len(rows) != expected_counts[split]:
            raise ValueError(
                f"Unexpected task count for {split}: {len(rows)}; "
                f"expected {expected_counts[split]}. No manifests written."
            )
        for row in rows:
            # A's run_key does not include split: silently reusing an ID
            # across splits could incorrectly mark an episode as completed.
            if row["task_id"] in seen_ids:
                raise ValueError(f"Duplicate task_id across manifests: {row['task_id']}")
            if row["gamefile"] in seen_paths:
                raise ValueError(f"Duplicate gamefile: {row['gamefile']}")
            seen_ids.add(row["task_id"])
            seen_paths.add(row["gamefile"])


def encode_jsonl(rows: list[dict[str, str]]) -> bytes:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")


def prepare_outputs(data_dir: Path, checksum_file: Path) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Validate all three splits before any output file is touched."""
    data_dir = data_dir.expanduser().resolve()
    checksums = read_checksums(checksum_file)
    manifests = {}
    exclusions = {}
    for split in EXPECTED_COUNTS:
        manifests[split], exclusions[split] = collect_split(data_dir, split, checksums)
    validate_manifests(manifests, EXPECTED_COUNTS)
    outputs = {f"{split}.jsonl": encode_jsonl(rows) for split, rows in manifests.items()}
    summary: dict[str, Any] = {
        "schema_version": "task-manifests-v1",
        "task_id_format": "task_folder/trial_folder (agent.env.parse_game_metadata)",
        "gamefile_format": "path relative to ALFWORLD_DATA, including game.tw-pddl",
        "sha256_target": "game.tw-pddl raw bytes",
        "checksum_scope": "game.tw-pddl and traj_data.json for every selected task",
        "baseline_checksums_sha256": sha256_file(checksum_file),
        "metadata_parser_source_sha256": sha256_file(REPO_ROOT / "agent" / "env.py"),
        "package_versions": {name: version(name) for name in ("alfworld", "textworld")},
        "total_tasks": sum(map(len, manifests.values())),
        "verified_files": 2 * sum(map(len, manifests.values())),
        "splits": {},
    }
    for split, rows in manifests.items():
        summary["splits"][split] = {
            "count": len(rows),
            "task_types": dict(sorted(Counter(row["task_type"] for row in rows).items())),
            "excluded_trajectory_directories": exclusions[split],
            "manifest_sha256": hashlib.sha256(outputs[f"{split}.jsonl"]).hexdigest(),
        }
    outputs["manifest_summary.json"] = (json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return outputs, summary


def write_outputs(output_dir: Path, outputs: dict[str, bytes]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        dest = output_dir / name
        if dest.is_file() and dest.read_bytes() == content:
            continue
        temporary = dest.with_suffix(dest.suffix + ".tmp")
        temporary.write_bytes(content)
        temporary.replace(dest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("ALFWORLD_DATA"))
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "configs" / "tasks")
    parser.add_argument("--checksum-file", type=Path, default=REPO_ROOT / "configs" / "tasks" / "data_sha256.txt")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Validate without writing manifests")
    mode.add_argument("--check", action="store_true", help="Verify saved manifests match a fresh build")
    args = parser.parse_args()
    if args.data_dir is None:
        parser.error("Pass --data-dir or set ALFWORLD_DATA")
    try:
        outputs, summary = prepare_outputs(args.data_dir, args.checksum_file)
        if args.check:
            for name, content in outputs.items():
                path = args.output_dir / name
                if not path.is_file() or path.read_bytes() != content:
                    raise ValueError(f"Saved manifest missing or out of date: {path}")
        elif not args.dry_run:
            write_outputs(args.output_dir, outputs)
    except (OSError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for split, details in summary["splits"].items():
        print(f"{split}: {details['count']} tasks")
    print(f"Task IDs: {summary['total_tasks']} unique across all three splits")
    print(f"A's checksums: {summary['verified_files']} selected-task files verified")
    if args.dry_run:
        print("DRY RUN PASSED. No manifests written.")
    elif args.check:
        print("MANIFEST CHECK PASSED. Saved files match a fresh build.")
    else:
        print(f"MANIFEST BUILD PASSED. Output: {args.output_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
