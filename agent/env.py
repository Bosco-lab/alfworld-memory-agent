"""Single-slot reusable ALFWorld text environment interface (M0).

Key invariants from the project specification (v7.0, Sections 3.2, 3.4, 4.2):
1. Call ``textworld.start`` once per worker slot, then reuse the same object across
   episodes via ``env.load(gamefile)`` + ``env.reset()`` to avoid Fast Downward
   library reload leaks.
2. Always attach ``wrappers=[AlfredDemangler(shuffle=False), AlfredInfos]`` so
   initial observations and entity names are deterministic across machines.
   (``AlfredExpert`` is attached only when ``include_expert=True``.)
3. Normalize every command sent to ``step`` (strip outer quotes/period, collapse
   whitespace, lowercase) and strip ``"help"`` from ``admissible_commands``.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import textworld
from alfworld.agents.environment.alfred_tw_env import (
    AlfredDemangler,
    AlfredExpert,
    AlfredExpertType,
    AlfredInfos,
)

TASK_TYPES = (
    "pick_and_place_simple",
    "look_at_obj_in_light",
    "pick_clean_then_place_in_recep",
    "pick_heat_then_place_in_recep",
    "pick_cool_then_place_in_recep",
    "pick_two_obj_and_place",
)


def normalize_command(command: str) -> str:
    """Normalize a command uniformly before sending it to ALFWorld.

    Rules: strip outer whitespace/quotes and trailing periods, collapse internal
    whitespace to single spaces, and convert to lowercase.
    """
    if not isinstance(command, str):
        return ""
    s = command.strip()
    while s:
        prev = s
        s = s.strip().strip("\"'").strip()
        if s.endswith("."):
            s = s[:-1].strip()
        if s == prev:
            break
    return " ".join(s.lower().split())


def filter_admissible_commands(commands: Sequence[str]) -> list[str]:
    """Return engine admissible commands with ``help`` removed, preserving order."""
    return [c for c in commands if normalize_command(c) != "help"]


def parse_game_metadata(
    gamefile: str | Path,
    data_dir: str | Path | None = None,
) -> dict[str, str]:
    """Extract ``gamefile`` (relative if possible), ``split``, ``task_id``, ``task_type``."""
    path = Path(gamefile)
    rel = path
    if data_dir is not None:
        root = Path(data_dir).expanduser().resolve()
        try:
            rel = path.expanduser().resolve().relative_to(root)
        except ValueError:
            rel = path

    parts = rel.parts
    split = "unknown"
    task_id = rel.parent.as_posix()
    task_type = "unknown"

    if "json_2.1.1" in parts:
        idx = parts.index("json_2.1.1")
        if idx + 1 < len(parts):
            split = parts[idx + 1]
        if idx + 4 <= len(parts):
            task_folder = parts[idx + 2]
            trial_folder = parts[idx + 3]
            task_id = f"{task_folder}/{trial_folder}"
            for prefix in TASK_TYPES:
                if task_folder.startswith(prefix):
                    task_type = prefix
                    break

    return {
        "gamefile": rel.as_posix(),
        "split": split,
        "task_id": task_id,
        "task_type": task_type,
    }


class AlfworldSlotEnv:
    """Reusable single-slot wrapper around TextWorld/ALFWorld."""

    def __init__(
        self,
        first_gamefile: str | Path | None = None,
        *,
        include_expert: bool = False,
    ) -> None:
        self.include_expert = include_expert
        extras = ["gamefile"]
        if include_expert:
            extras.append("expert_plan")
        self.request_infos = textworld.EnvInfos(
            won=True,
            admissible_commands=True,
            extras=extras,
        )
        self._env: Any = None
        self._loaded_gamefile: str | None = None
        self._fresh_start: bool = False

        if first_gamefile is not None:
            self._start(first_gamefile)

    def _start(self, gamefile: str | Path) -> None:
        path_str = str(Path(gamefile).expanduser().resolve())
        wrappers: list[Any] = [AlfredDemangler(shuffle=False), AlfredInfos]
        if self.include_expert:
            wrappers.append(AlfredExpert(expert_type=AlfredExpertType.HANDCODED))
        self._env = textworld.start(path_str, self.request_infos, wrappers=wrappers)
        self._loaded_gamefile = path_str
        self._fresh_start = True

    def reset_task(self, gamefile: str | Path) -> dict[str, Any]:
        """Load ``gamefile`` into the reused slot and reset the episode."""
        path_str = str(Path(gamefile).expanduser().resolve())
        if self._env is None:
            self._start(path_str)
        elif not (self._fresh_start and path_str == self._loaded_gamefile):
            self._env.load(path_str)
            self._loaded_gamefile = path_str
        self._fresh_start = False
        state = self._env.reset()
        return self._pack_state(state, done=False)

    def step(self, raw_command: str) -> dict[str, Any]:
        """Normalize ``raw_command``, execute one step, and return parsed state."""
        if self._env is None:
            raise RuntimeError("Call reset_task(gamefile) before step().")
        norm_cmd = normalize_command(raw_command)
        state, score, done = self._env.step(norm_cmd)
        out = self._pack_state(state, done=bool(done))
        out["raw_command"] = raw_command
        out["command"] = norm_cmd
        out["score"] = float(score)
        out["is_invalid_action"] = out["feedback"].strip() == "Nothing happens."
        return out

    def _pack_state(self, state: Any, *, done: bool) -> dict[str, Any]:
        adm = filter_admissible_commands(state["admissible_commands"])
        won = bool(state["won"])
        expert_plan = state.get("extra.expert_plan") if self.include_expert else None
        return {
            "gamefile": state.get("extra.gamefile") or self._loaded_gamefile,
            "feedback": str(state["feedback"]),
            "admissible_commands": adm,
            "won": won,
            "done": bool(done or won),
            "expert_plan": list(expert_plan) if expert_plan is not None else None,
        }

    def close(self) -> None:
        if self._env is not None:
            self._env.close()
            self._env = None
            self._loaded_gamefile = None
            self._fresh_start = False

    def __enter__(self) -> AlfworldSlotEnv:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
