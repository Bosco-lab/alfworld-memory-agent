"""Unit and live ALFWorld integration tests for agent/env.py (M0)."""

from __future__ import annotations

import json
import os
import random
import tempfile
import unittest
from pathlib import Path

from agent.env import (
    AlfworldSlotEnv,
    filter_admissible_commands,
    normalize_command,
    parse_game_metadata,
)
from scripts.smoke_env import list_train_games, run_episode, write_jsonl_atomic


class TestCommandHelpers(unittest.TestCase):
    def test_normalize_command(self) -> None:
        self.assertEqual(normalize_command("  Go   to   Desk  1.  "), "go to desk 1")
        self.assertEqual(normalize_command('"Move Mug 1 to DiningTable 1."'), "move mug 1 to diningtable 1")
        self.assertEqual(normalize_command("'take   apple 1 from fridge 1'."), "take apple 1 from fridge 1")
        self.assertEqual(normalize_command("  LOOK\t\n "), "look")
        self.assertEqual(normalize_command("   "), "")

    def test_filter_admissible_commands(self) -> None:
        cmds = ["go to bed 1", "help", "inventory", "HELP.", "look"]
        self.assertEqual(filter_admissible_commands(cmds), ["go to bed 1", "inventory", "look"])

    def test_parse_game_metadata(self) -> None:
        rel = "json_2.1.1/train/pick_and_place_simple-Mug-None-Desk-1/trial_123/game.tw-pddl"
        meta = parse_game_metadata(rel)
        self.assertEqual(meta["split"], "train")
        self.assertEqual(meta["task_type"], "pick_and_place_simple")
        self.assertEqual(meta["task_id"], "pick_and_place_simple-Mug-None-Desk-1/trial_123")


class TestAlfworldSlotEnvIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        data_env = os.environ.get("ALFWORLD_DATA")
        if not data_env:
            raise unittest.SkipTest("ALFWORLD_DATA is not set")
        cls.data_dir = Path(data_env).expanduser().resolve()
        cls.games = list_train_games(cls.data_dir)

    def test_slot_reuse_determinism_and_help_filtered(self) -> None:
        g0, g1 = self.games[0], self.games[1]
        with AlfworldSlotEnv(g0) as env:
            underlying_id = id(env._env)
            s0_a = env.reset_task(g0)
            self.assertEqual(id(env._env), underlying_id)
            self.assertNotIn("help", s0_a["admissible_commands"])
            self.assertIsNone(s0_a["expert_plan"])

            # Switch to another task on the same slot, then switch back.
            s1 = env.reset_task(g1)
            self.assertEqual(id(env._env), underlying_id)
            self.assertNotIn("help", s1["admissible_commands"])

            s0_b = env.reset_task(g0)
            self.assertEqual(id(env._env), underlying_id)
            self.assertEqual(s0_a["feedback"], s0_b["feedback"])
            self.assertEqual(s0_a["admissible_commands"], s0_b["admissible_commands"])

        # Fresh slot instance must match byte-for-byte on initial observation.
        with AlfworldSlotEnv(g0) as fresh_env:
            s0_fresh = fresh_env.reset_task(g0)
            self.assertEqual(s0_a["feedback"], s0_fresh["feedback"])
            self.assertEqual(s0_a["admissible_commands"], s0_fresh["admissible_commands"])

    def test_normalization_and_invalid_action(self) -> None:
        g0 = self.games[0]
        with AlfworldSlotEnv(g0) as env:
            env.reset_task(g0)
            out_valid = env.step('  "Look."  ')
            self.assertEqual(out_valid["command"], "look")
            self.assertFalse(out_valid["is_invalid_action"])
            self.assertNotIn("help", out_valid["admissible_commands"])

            out_invalid = env.step("fly to moon")
            self.assertEqual(out_invalid["command"], "fly to moon")
            self.assertTrue(out_invalid["is_invalid_action"])
            self.assertEqual(out_invalid["feedback"].strip(), "Nothing happens.")

    def test_move_command_syntax_and_handcoded_win(self) -> None:
        # Verify ALFWorld 0.4.2 uses `move X to Y` (not legacy `put X in/on Y`).
        place_games = [
            g for g in self.games if g.parent.parent.name.startswith("pick_and_place_simple")
        ]
        self.assertTrue(place_games)

        saw_move_cmd = False
        won_any = False
        with AlfworldSlotEnv(include_expert=True) as env:
            for game in place_games[:10]:
                try:
                    rows, summary = run_episode(
                        env,
                        game,
                        "handcoded",
                        data_dir=self.data_dir,
                        max_steps=50,
                    )
                except Exception:
                    continue
                for row in rows:
                    self.assertNotIn("help", row["admissible_commands"])
                    self.assertNotIn("help", row["admissible_commands_before"])
                    if any(
                        c.startswith("move ") and " to " in c
                        for c in row["admissible_commands"]
                    ):
                        saw_move_cmd = True
                if summary["won"]:
                    won_any = True
                    break

        self.assertTrue(won_any, "Expected handcoded expert to solve at least one pick_and_place_simple game")
        self.assertTrue(saw_move_cmd, "Expected ALFWorld 0.4.2 placement syntax `move X to Y`")

    def test_random_policy_writes_valid_jsonl(self) -> None:
        g0 = self.games[0]
        with AlfworldSlotEnv() as env:
            rows, summary = run_episode(
                env,
                g0,
                "random",
                data_dir=self.data_dir,
                max_steps=10,
                rng=random.Random(42),
            )
        self.assertGreater(len(rows), 0)
        self.assertEqual(summary["steps"], len(rows))

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "random_test.jsonl"
            write_jsonl_atomic(rows, dest)
            loaded = [json.loads(line) for line in dest.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(loaded), len(rows))
            for idx, row in enumerate(loaded, start=1):
                self.assertEqual(row["step"], idx)
                self.assertNotIn("help", row["admissible_commands"])
                self.assertNotIn("help", row["admissible_commands_before"])
                self.assertIn("run_key", row)
                self.assertIn("task_type", row)


if __name__ == "__main__":
    unittest.main()
