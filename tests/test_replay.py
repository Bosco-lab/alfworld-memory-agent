from copy import deepcopy
from contextlib import nullcontext, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.env import AlfworldSlotEnv, parse_game_metadata
from agent.replay import (ReplaySlotEnv, export_facts, load_trajectory, replay_trajectory,
                          resolve_gamefile, sha256_file, summarize_facts, validate_trajectory, write_replay)


def fact(name, *arguments):
    return SimpleNamespace(name=name, arguments=[SimpleNamespace(name=value, type=kind)
                                                 for value, kind in arguments])


class TestFactExport(unittest.TestCase):
    def test_exact_positive_predicates_and_stable_order(self):
        hot = fact("ishot", ("mug 1", "object"))
        facts = [fact("not_ishot", ("mug 2", "object")),
                 fact("new-axiom@ishot", ("mug 3", "object")), hot, hot,
                 fact("ishot_extra", ("mug 4", "object"))]
        exported = export_facts(facts)
        self.assertEqual(exported, export_facts(reversed(facts)))
        self.assertEqual(exported, [{"predicate": "ishot", "arguments": [{"name": "mug 1", "type": "object"}]}])

    def test_unexpected_selected_arity_fails(self):
        with self.assertRaises(ValueError):
            export_facts([fact("ishot", ("mug 1", "object"), ("mug 2", "object"))])

    def test_colocated_receptacles_are_preserved(self):
        facts = export_facts([
            fact("atlocation", ("agent1 ", "agent"), ("loc 1", "location")),
            fact("receptacleatlocation", ("drawer 2", "receptacle"), ("loc 1", "location")),
            fact("receptacleatlocation", ("drawer 3", "receptacle"), ("loc 1", "location")),
            fact("holds", ("agent1 ", "agent"), ("mug 1", "object")),
            fact("inreceptacle", ("lamp 1", "object"), ("desk 1", "receptacle")),
            fact("iscool", ("mug 1", "object")),
        ])
        truth = summarize_facts(facts)
        self.assertEqual(truth["at_receptacles"], ["drawer 2", "drawer 3"])
        self.assertEqual(truth["held_objects"], ["mug 1"])
        self.assertEqual(truth["object_locations"]["mug 1"], ["hand"])
        self.assertEqual(truth["cool_objects"], ["mug 1"])
        self.assertEqual(truth["hot_objects"], [])


class FakeReplayEnv:
    def __init__(self, initial, states):
        self.initial, self.states = initial, states
        self.commands = []
        self.resets = 0
        self.closed = False

    def reset_task(self, gamefile):
        self.resets += 1
        return deepcopy(self.initial)

    def step(self, command):
        self.commands.append(command)
        return deepcopy(self.states[len(self.commands) - 1])

    def close(self):
        self.closed = True


class TestReplayValidation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.game = self.root / "json_2.1.1/train/pick_and_place_simple-Mug-None-Desk-1/trial_123/game.tw-pddl"
        self.game.parent.mkdir(parents=True)
        self.game.write_text('{"solvable": true}')
        meta = parse_game_metadata(self.game, self.root)
        self.rows = []
        self.initial = {"feedback": "initial", "admissible_commands": ["look"],
                        "facts": [], "truth": {}, "won": False, "done": False}
        self.states = []
        for step, command, before, after, invalid in (
            (1, "look", "initial", "room", False),
            (2, "fly to moon", "room", "Nothing happens.", True),
        ):
            self.rows.append({**meta, "run_key": "test", "step": step,
                "command": command, "raw_command": command, "observation": before, "feedback": after,
                "admissible_commands_before": ["look"], "admissible_commands": ["look"],
                "won": False, "done": False, "is_invalid_action": invalid})
            self.states.append({"command": command, "feedback": after, "admissible_commands": ["look"],
                "won": False, "done": False, "is_invalid_action": invalid, "facts": [], "truth": {}})
        self.path = self.root / "trace.jsonl"
        self.save()

    def save(self):
        self.path.write_text("".join(json.dumps(r) + "\n" for r in self.rows))

    def test_invalid_action_is_replayed_and_trace_end_is_not_win(self):
        env = FakeReplayEnv(self.initial, self.states)
        records, report = replay_trajectory(self.path, self.root, env=env, expected_game_sha256=sha256_file(self.game))
        self.assertTrue(report["replay_matched"])
        self.assertTrue(report["gamefile_checksum_verified"])
        self.assertEqual(report["matched_steps"], 2)
        self.assertFalse(report["replayed_final_won"])
        self.assertFalse(report["replayed_final_done"])
        self.assertEqual(env.commands, ["look", "fly to moon"])
        self.assertFalse(env.closed)
        output = self.root / "output/facts.jsonl"
        write_replay(records, output)
        self.assertEqual(len(output.read_text().splitlines()), 4)
        self.assertFalse(output.with_suffix(".jsonl.tmp").exists())

    def test_feedback_divergence_stops_before_later_commands(self):
        self.states[0]["feedback"] = "different feedback"
        env = FakeReplayEnv(self.initial, self.states)
        records, report = replay_trajectory(self.path, self.root, env=env)
        self.assertFalse(report["replay_matched"])
        self.assertEqual((report["executed_steps"], report["matched_steps"]), (1, 0))
        self.assertEqual(report["first_mismatch"]["field"], "feedback")
        self.assertEqual(env.commands, ["look"])
        self.assertFalse(records[1]["matches_log"])

    def test_before_observation_mismatch_executes_nothing(self):
        self.initial["feedback"] += " "
        env = FakeReplayEnv(self.initial, self.states)
        _, report = replay_trajectory(self.path, self.root, env=env)
        self.assertEqual(report["executed_steps"], 0)
        self.assertEqual(report["first_mismatch"]["phase"], "before")
        self.assertEqual(env.commands, [])

    def test_command_order_and_flags_are_compared(self):
        self.rows[0]["admissible_commands"] = ["look", "inventory"]
        self.rows[1]["admissible_commands_before"] = ["look", "inventory"]
        self.save()
        self.states[0]["admissible_commands"] = ["inventory", "look"]
        self.states[0]["done"] = True
        _, report = replay_trajectory(self.path, self.root, env=FakeReplayEnv(self.initial, self.states))
        self.assertEqual({m["field"] for m in report["mismatches"]}, {"admissible_commands", "done"})

    def test_checksum_fails_before_reset(self):
        env = FakeReplayEnv(self.initial, self.states)
        with self.assertRaisesRegex(ValueError, "SHA256"):
            replay_trajectory(self.path, self.root, env=env, expected_game_sha256="0" * 64)
        self.assertEqual(env.resets, 0)

    def test_log_structure_cannot_be_silently_skipped(self):
        mutations = [
            lambda r: r[0].update(step=2),
            lambda r: r[1].update(run_key="other"),
            lambda r: r[1].update(observation="broken chain"),
            lambda r: r[0].update(done=True),
            lambda r: r[0].update(raw_command="other command"),
            lambda r: r[0].pop("feedback"),
        ]
        for mutate in mutations:
            rows = deepcopy(self.rows)
            mutate(rows)
            with self.assertRaises(ValueError):
                validate_trajectory(rows)
        with self.assertRaises(ValueError):
            validate_trajectory([])
        self.path.write_text('{bad json}\n')
        with self.assertRaisesRegex(ValueError, "line 1"):
            load_trajectory(self.path)

    def test_path_and_task_id_are_validated(self):
        for value in ("../game.tw-pddl", "/tmp/game.tw-pddl", "json_2.1.1\\train\\game.tw-pddl"):
            row = {**self.rows[0], "gamefile": value}
            with self.assertRaises(ValueError):
                resolve_gamefile(self.root, row)
        with self.assertRaisesRegex(ValueError, "task_id"):
            resolve_gamefile(self.root, {**self.rows[0], "task_id": "wrong"})

    def test_cli_report_paths_work_outside_invocation_directory(self):
        from scripts import replay_logs
        checksums = self.root / "checksums.txt"
        checksums.write_text(f"{sha256_file(self.game)}  {self.rows[0]['gamefile']}\n")
        env = FakeReplayEnv(self.initial, self.states)
        argv = ["replay_logs.py", str(self.path), "--data-dir", str(self.root),
                "--checksums", str(checksums), "--output-dir", "relative_output"]
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with patch.object(sys, "argv", argv), patch.object(replay_logs, "ReplaySlotEnv", return_value=nullcontext(env)), redirect_stdout(io.StringIO()):
                self.assertEqual(replay_logs.main(), 0)
        finally:
            os.chdir(previous)
        summary_path = next((self.root / "relative_output").glob("run_*/summary.json"))
        summary = json.loads(summary_path.read_text())
        path = Path(summary["reports"][0]["replay_file"])
        self.assertTrue(path.is_absolute())
        self.assertTrue(path.is_file())


class TestReplayLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.environ.get("ALFWORLD_DATA"):
            raise unittest.SkipTest("ALFWORLD_DATA is not set")
        cls.root = Path(os.environ["ALFWORLD_DATA"]).expanduser().resolve()
        cls.repo = Path(__file__).resolve().parent.parent

    def test_A_two_logs_match_and_slot_is_reused(self):
        with ReplaySlotEnv() as env:
            underlying = None
            for name, count, won in (("handcoded_sample.jsonl", 11, True), ("random_sample.jsonl", 50, False)):
                records, report = replay_trajectory(self.repo / "logs/samples" / name, self.root, env=env)
                self.assertTrue(report["replay_matched"], report["first_mismatch"])
                self.assertEqual(report["matched_steps"], count)
                self.assertEqual(report["replayed_final_won"], won)
                self.assertTrue(records[0]["facts"])
                self.assertEqual(records[0]["event"], "initial")
                if underlying is not None:
                    self.assertEqual(id(env._env), underlying)
                underlying = id(env._env)

    def test_online_environment_stays_without_exported_facts(self):
        row = load_trajectory(self.repo / "logs/samples/handcoded_sample.jsonl")[0]
        with AlfworldSlotEnv() as env:
            state = env.reset_task(self.root / row["gamefile"])
            self.assertNotIn("facts", state)
            self.assertNotIn("truth", state)

    def test_cooling_after_heating_removes_positive_ishot(self):
        games = sorted((self.root / "json_2.1.1/train").glob("pick_heat_then_place_in_recep*/*/game.tw-pddl"))
        self.assertTrue(games)
        # The expert is enabled ONLY for this environment regression fixture.
        # Replay of users' logs never uses an expert to alter their commands.
        with ReplaySlotEnv(include_expert=True) as env:
            state = env.reset_task(games[0])
            heated = None
            for _ in range(80):
                self.assertFalse(state["done"])
                self.assertTrue(state["expert_plan"])
                command = state["expert_plan"][0]
                state = env.step(command)
                if command.startswith("heat "):
                    heated = command.removeprefix("heat ").split(" with ")[0]
                    break
            self.assertIsNotNone(heated, "Expert did not reach a heating action")
            self.assertIn(heated, state["truth"]["hot_objects"])
            cool = [c for c in state["admissible_commands"] if c.startswith(f"cool {heated} with ")]
            if not cool:
                destinations = [c for c in state["admissible_commands"] if c.startswith("go to fridge ")]
                self.assertTrue(destinations)
                state = env.step(destinations[0])
                cool = [c for c in state["admissible_commands"] if c.startswith(f"cool {heated} with ")]
            self.assertTrue(cool)
            state = env.step(cool[0])
            self.assertIn(heated, state["truth"]["cool_objects"])
            self.assertNotIn(heated, state["truth"]["hot_objects"])


if __name__ == "__main__":
    unittest.main()
