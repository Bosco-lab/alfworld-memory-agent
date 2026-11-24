"""Offline-only deterministic replay and positive TextWorld fact export.

Do not import ReplaySlotEnv into the online Agent loop. Its states include
unobserved ground truth for evaluation; A's online environment is unchanged.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import hashlib
from importlib.metadata import version
import json
from pathlib import Path, PurePosixPath
from typing import Any

from agent.env import AlfworldSlotEnv, normalize_command, parse_game_metadata

REPLAY_SCHEMA = "offline-replay-v1"
PREDICATES = {
    "holds": 2, "inreceptacle": 2, "opened": 1, "isclean": 1,
    "ishot": 1, "iscool": 1, "istoggled": 1, "atlocation": 2,
    "receptacleatlocation": 2,
}
REQUIRED_FIELDS = {
    "step", "command", "gamefile", "task_id", "task_type", "split", "run_key",
    "observation", "feedback", "admissible_commands_before", "admissible_commands",
    "won", "done", "is_invalid_action",
}


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def export_facts(facts) -> list[dict[str, Any]]:
    """Exact positive predicate matching; never match ishot inside not_ishot.

    PDDL EnvInfos(facts=True) returns human-readable entities AFTER A's
    AlfredDemangler(shuffle=False). No private entity map or game.info is used.
    """
    exported = {}
    for fact in facts:
        if fact.name not in PREDICATES:
            continue
        if len(fact.arguments) != PREDICATES[fact.name]:
            raise ValueError(f"Unexpected arity for {fact.name}: {len(fact.arguments)}")
        row = {"predicate": fact.name, "arguments": [
            {"name": arg.name.strip(), "type": arg.type} for arg in fact.arguments]}
        key = json.dumps(row, sort_keys=True)
        exported[key] = row
    return [exported[key] for key in sorted(exported)]


def summarize_facts(facts: list[dict[str, Any]]) -> dict[str, Any]:
    """Convenient projections; full exported facts remain the source of truth.

    Locations are lists: multiple co-located receptacles must not be collapsed
    into a single guessed agent.at value. No observation visibility is inferred.
    """
    object_locations = defaultdict(set)
    receptacle_locations = defaultdict(set)
    agent_locations = defaultdict(set)
    unary = {name: set() for name in ("opened", "isclean", "ishot", "iscool", "istoggled")}
    held = set()
    for fact in facts:
        name = fact["predicate"]
        args = [arg["name"] for arg in fact["arguments"]]
        if name == "holds":
            held.add(args[1])
            object_locations[args[1]].add("hand")
        elif name == "inreceptacle":
            object_locations[args[0]].add(args[1])
        elif name == "receptacleatlocation":
            receptacle_locations[args[0]].add(args[1])
        elif name == "atlocation":
            agent_locations[args[0]].add(args[1])
        elif name in unary:
            unary[name].add(args[0])
    physical_locations = set().union(*agent_locations.values()) if agent_locations else set()
    return {
        "held_objects": sorted(held),
        "object_locations": {k: sorted(v) for k, v in sorted(object_locations.items())},
        "agent_locations": {k: sorted(v) for k, v in sorted(agent_locations.items())},
        "receptacle_locations": {k: sorted(v) for k, v in sorted(receptacle_locations.items())},
        "at_receptacles": sorted(k for k, v in receptacle_locations.items() if v & physical_locations),
        "opened_receptacles": sorted(unary["opened"]),
        "clean_objects": sorted(unary["isclean"]),
        "hot_objects": sorted(unary["ishot"]),
        "cool_objects": sorted(unary["iscool"]),
        "toggled_objects": sorted(unary["istoggled"]),
    }


class ReplaySlotEnv(AlfworldSlotEnv):
    """A's reusable slot with facts enabled only in this offline subclass."""

    def __init__(self, first_gamefile=None, *, include_expert=False):
        super().__init__(include_expert=include_expert)
        self.request_infos.facts = True
        if first_gamefile is not None:
            self._start(first_gamefile)

    def _pack_state(self, state, *, done):
        packed = super()._pack_state(state, done=done)
        if "facts" not in state:
            raise RuntimeError("Replay requires EnvInfos(facts=True); backend returned no facts")
        packed["facts"] = export_facts(state["facts"])
        packed["truth"] = summarize_facts(packed["facts"])
        return packed


def load_trajectory(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON at line {line_no}: {exc}") from exc
        rows.append(row)
    validate_trajectory(rows)
    return rows


def validate_trajectory(rows):
    """Strict A-format step logs; do not silently skip rows from other schemas."""
    if not rows:
        raise ValueError("Empty trajectory")
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not REQUIRED_FIELDS <= row.keys():
            raise ValueError(f"Step row {index} must contain all A-format replay fields")
        if type(row["step"]) is not int or row["step"] != index:
            raise ValueError(f"Expected consecutive step {index}, got {row['step']!r}")
        for field in ("command", "gamefile", "task_id", "task_type", "split", "run_key"):
            if not isinstance(row[field], str) or not row[field]:
                raise ValueError(f"Step {index}: {field} must be nonempty text")
        if normalize_command(row["command"]) != row["command"]:
            raise ValueError(f"Step {index}: command must use A's normalized form")
        if "raw_command" in row and (not isinstance(row["raw_command"], str)
                or normalize_command(row["raw_command"]) != row["command"]):
            raise ValueError(f"Step {index}: raw_command disagrees with command")
        for field in ("observation", "feedback"):
            if not isinstance(row[field], str):
                raise ValueError(f"Step {index}: {field} must be text")
        for field in ("won", "done", "is_invalid_action"):
            if type(row[field]) is not bool:
                raise ValueError(f"Step {index}: {field} must be boolean")
        for field in ("admissible_commands_before", "admissible_commands"):
            commands = row[field]
            if not isinstance(commands, list) or not all(isinstance(c, str) for c in commands):
                raise ValueError(f"Step {index}: {field} must be a list of strings")
        for field in ("gamefile", "task_id", "task_type", "split", "run_key"):
            if row[field] != rows[0][field]:
                raise ValueError(f"Step {index}: mixed episodes ({field} changed)")
        if row["won"] and not row["done"]:
            raise ValueError(f"Step {index}: won=True but done=False")
        if index > 1:
            previous = rows[index - 2]
            if previous["done"]:
                raise ValueError(f"Step {index}: action after recorded terminal state")
            if row["observation"] != previous["feedback"]:
                raise ValueError(f"Step {index}: observation/previous feedback chain is broken")
            if row["admissible_commands_before"] != previous["admissible_commands"]:
                raise ValueError(f"Step {index}: admissible-command chain is broken")


def resolve_gamefile(data_dir: Path, row: dict) -> Path:
    data_dir = data_dir.expanduser().resolve()
    relative = PurePosixPath(row["gamefile"])
    if relative.is_absolute() or ".." in relative.parts or "\\" in str(relative):
        raise ValueError("gamefile must be a relative POSIX path inside the data directory")
    gamefile = (data_dir / str(relative)).resolve()
    if not gamefile.is_relative_to(data_dir) or gamefile.name != "game.tw-pddl":
        raise ValueError("gamefile is outside the dataset or has an unexpected filename")
    if not gamefile.is_file():
        raise FileNotFoundError(gamefile)
    meta = parse_game_metadata(gamefile, data_dir=data_dir)
    for field in ("gamefile", "task_id", "task_type", "split"):
        if meta[field] != row[field]:
            raise ValueError(f"Log {field} disagrees with A's game metadata")
    return gamefile


def _difference(step, phase, field, expected, actual):
    return {"step": step, "phase": phase, "field": field,
            "expected": deepcopy(expected), "actual": deepcopy(actual)}


def replay_trajectory(log_path: Path, data_dir: Path, *, env=None, expected_game_sha256=None):
    """Return (JSONL records, report); stop at the first divergent step.

    Optional env is a reusable ReplaySlotEnv (or a test double). The caller
    owns that slot; a slot created here is always closed. Invalid actions are
    replayed exactly; no filtering, fallback, re-planning or API calls occur.
    """
    log_path = Path(log_path)
    rows = load_trajectory(log_path)
    gamefile = resolve_gamefile(Path(data_dir), rows[0])
    game_hash = sha256_file(gamefile)
    if expected_game_sha256 is not None and game_hash != expected_game_sha256:
        raise ValueError("Game SHA256 does not match the supplied dataset baseline")
    own_env = env is None
    if own_env:
        env = ReplaySlotEnv()
    records, mismatches = [], []
    executed = matched = 0
    try:
        state = env.reset_task(gamefile)
        records.append({"event": "initial", "step": 0, "schema_version": REPLAY_SCHEMA,
                        "offline_ground_truth": True, "task_id": rows[0]["task_id"],
                        "gamefile": rows[0]["gamefile"], "feedback": state["feedback"],
                        "admissible_commands": state["admissible_commands"],
                        "facts": state["facts"], "truth": state["truth"]})
        for row in rows:
            step = row["step"]
            before = deepcopy(state)
            for field, actual in (("observation", before["feedback"]),
                                  ("admissible_commands_before", before["admissible_commands"])):
                if row[field] != actual:
                    mismatches.append(_difference(step, "before", field, row[field], actual))
            if before["done"]:
                mismatches.append(_difference(step, "before", "environment_done", False, True))
            if mismatches:
                records.append({"event": "divergence", "step": step, "mismatches": deepcopy(mismatches)})
                break
            state = env.step(row["command"])
            executed += 1
            for field in ("feedback", "admissible_commands", "won", "done", "is_invalid_action", "command"):
                if row[field] != state[field]:
                    mismatches.append(_difference(step, "after", field, row[field], state[field]))
            matches = not mismatches
            records.append({
                "event": "step", "step": step, "offline_ground_truth": True,
                "command": state["command"], "matches_log": matches,
                "observation_before": before["feedback"],
                "admissible_commands_before": before["admissible_commands"],
                "feedback": state["feedback"], "admissible_commands_after": state["admissible_commands"],
                "won": state["won"], "done": state["done"], "is_invalid_action": state["is_invalid_action"],
                "facts_before": before["facts"], "facts_after": state["facts"],
                "truth_before": before["truth"], "truth_after": state["truth"],
                "mismatches": deepcopy(mismatches),
            })
            if not matches:
                break
            matched += 1
        report = {
            "schema_version": REPLAY_SCHEMA, "status": "matched" if matched == len(rows) else "diverged",
            "replay_matched": matched == len(rows), "expected_steps": len(rows),
            "executed_steps": executed, "matched_steps": matched,
            "source_log": str(log_path.resolve()), "source_log_sha256": sha256_file(log_path),
            "run_key": rows[0]["run_key"], "task_id": rows[0]["task_id"],
            "split": rows[0]["split"], "task_type": rows[0]["task_type"],
            "gamefile": rows[0]["gamefile"], "gamefile_sha256": game_hash,
            "gamefile_checksum_verified": expected_game_sha256 is not None,
            "recorded_final_won": rows[-1]["won"], "recorded_final_done": rows[-1]["done"],
            "replayed_final_won": state["won"], "replayed_final_done": state["done"],
            "first_mismatch": mismatches[0] if mismatches else None, "mismatches": mismatches,
            "package_versions": {name: version(name) for name in ("alfworld", "textworld")},
            "A_env_source_sha256": sha256_file(Path(__file__).with_name("env.py")),
            "replay_source_sha256": sha256_file(Path(__file__)),
            "facts_scope": "full environment state; offline evaluation only",
            "api_calls": 0,
        }
        records.append({"event": "summary", **report})
        return records, report
    finally:
        if own_env:
            env.close()


def write_replay(records, path: Path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    temporary.replace(path)
