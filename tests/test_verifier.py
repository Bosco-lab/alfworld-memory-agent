"""Tests of D's initial executable filter, including A's recorded trajectories."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from agent.env import normalize_command
from agent.verifier import filter_candidates, select_first_admissible


class TestExecutableFilter(unittest.TestCase):
    def test_normalization_and_stable_deduplication(self):
        result = select_first_admissible(
            [' "Open   Drawer 3." ', "open drawer 3", "go to desk 1"],
            ["open drawer 3", "go to desk 1"],
        )
        self.assertEqual(result["command"], "open drawer 3")
        self.assertEqual([r["status"] for r in result["audit"]], ["kept", "duplicate", "kept"])
        self.assertEqual(result["audit"][1]["duplicate_of"], 0)
        self.assertFalse(result["changed_from_first"])

    def test_drawer_is_already_accessible(self):
        result = select_first_admissible(
            ["go to drawer 3", "open drawer 3", "go to desk 1"],
            ["examine drawer 3", "open drawer 3", "go to desk 1", "look"],
        )
        self.assertEqual(result["command"], "open drawer 3")
        self.assertEqual(result["selected_index"], 1)
        self.assertFalse(result["first_candidate_admissible"])
        self.assertTrue(result["changed_from_first"])

    def test_complete_command_match_not_substring(self):
        result = select_first_admissible(
            ["take pen 1 from desk 1", "take pencil 1 from desk 1"],
            ["take pencil 1 from desk 1"],
        )
        self.assertEqual(result["command"], "take pencil 1 from desk 1")
        self.assertEqual(result["counts"]["not_admissible"], 1)

    def test_keeps_feasible_but_possibly_irrelevant_action(self):
        result = select_first_admissible(["take knife 1 from countertop 1"],
                                         ["take knife 1 from countertop 1"])
        self.assertEqual(result["status"], "selected")
        # Only memory scoring can evaluate task relevance; this layer must
        # not invent a precondition or relevance constraint.
        self.assertEqual(result["counts"]["not_admissible"], 0)

    def test_dictionary_candidates_preserve_original_indices(self):
        candidates = [{"reason": "missing command"},
                      {"command": "look", "reason": "inspect", "subgoal": "search"}]
        snapshot = deepcopy(candidates)
        result = select_first_admissible(candidates, ["look"])
        self.assertEqual(result["selected_index"], 1)
        self.assertEqual(result["counts"]["invalid_format"], 1)
        self.assertIsNone(result["first_candidate_admissible"])
        self.assertIsNone(result["changed_from_first"])
        self.assertEqual(candidates, snapshot)

    def test_all_infeasible_returns_no_action(self):
        result = select_first_admissible(["go to drawer 3", "GO TO DRAWER 3."], ["look"])
        self.assertEqual(result["status"], "no_admissible_candidate")
        self.assertIsNone(result["command"])
        self.assertIsNone(result["changed_from_first"])
        self.assertEqual(result["counts"]["duplicate"], 1)

    def test_empty_or_malformed_candidates_request_format_handling(self):
        for candidates in ([], [None, 5, {}, {"command": []}, "  ", '"."']):
            with self.subTest(candidates=candidates):
                result = select_first_admissible(candidates, ["look"])
                self.assertEqual(result["status"], "format_error")
                self.assertIsNone(result["command"])

    def test_help_is_never_selected(self):
        result = select_first_admissible(["help", "look"], ["HELP", "look"])
        self.assertEqual(result["command"], "look")
        self.assertEqual(result["audit"][0]["status"], "not_admissible")

    def test_empty_environment_list_does_not_invent_look(self):
        for allowed in ([], ["help"]):
            result = select_first_admissible(["look"], allowed)
            self.assertEqual(result["status"], "no_admissible_commands")
            self.assertIsNone(result["command"])

    def test_wrong_api_container_types_fail_loudly(self):
        with self.assertRaises(TypeError):
            filter_candidates("look", ["look"])
        with self.assertRaises(TypeError):
            filter_candidates({"candidates": ["look"]}, ["look"])
        with self.assertRaises(TypeError):
            filter_candidates(["look"], "look")
        with self.assertRaises(TypeError):
            filter_candidates(["look"], [None])

    def test_result_is_json_serializable(self):
        result = select_first_admissible([{"command": "look"}, {}], ["look"])
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_A_recorded_expert_and_random_actions_are_retained(self):
        root = Path(__file__).resolve().parent.parent / "logs" / "samples"
        checked = 0
        for name in ("handcoded_sample.jsonl", "random_sample.jsonl"):
            for line in (root / name).read_text().splitlines():
                row = json.loads(line)
                if "command" not in row:
                    continue
                with self.subTest(file=name, step=row["step"]):
                    result = select_first_admissible(
                        ["not an environment command", row["command"]],
                        row["admissible_commands_before"],
                    )
                    self.assertEqual(result["command"], normalize_command(row["command"]))
                    self.assertEqual(result["selected_index"], 1)
                    checked += 1
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
