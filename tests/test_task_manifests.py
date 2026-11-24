"""Dataset-integrity tests; no API calls or environment episodes."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from scripts.build_task_manifests import (
    collect_split, encode_jsonl, read_checksums, sha256_file,
    validate_manifests, write_outputs,
)


class TestTaskManifests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.checksums = {}

    def add_task(self, trial, *, split="train", task_type="pick_and_place_simple",
                 folder_type=None, game=None, include_game=True, include_traj=True):
        folder = folder_type or task_type
        directory = self.root / "json_2.1.1" / split / f"{folder}-Mug-None-Desk-1" / trial
        directory.mkdir(parents=True)
        payloads = {}
        if include_traj:
            payloads["traj_data.json"] = {"task_type": task_type}
        if include_game:
            payloads["game.tw-pddl"] = {"solvable": True} if game is None else game
        for name, payload in payloads.items():
            path = directory / name
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.checksums[path.relative_to(self.root).as_posix()] = sha256_file(path)
        return directory

    def test_filters_and_A_identifier(self):
        self.add_task("trial_z")
        self.add_task("trial_a")
        self.add_task("trial_missing_traj", include_traj=False)
        self.add_task("trial_missing_game", include_game=False)
        self.add_task("trial_unsolvable", game={"solvable": False})
        self.add_task("trial_missing_solvable", game={})
        self.add_task("trial_movable")
        self.add_task("trial_Sliced")
        self.add_task("trial_other", task_type="unsupported")
        rows, excluded = collect_split(self.root, "train", self.checksums)
        self.assertEqual([r["task_id"] for r in rows], [
            "pick_and_place_simple-Mug-None-Desk-1/trial_a",
            "pick_and_place_simple-Mug-None-Desk-1/trial_z",
        ])
        self.assertEqual(rows[0]["gamefile"],
            "json_2.1.1/train/pick_and_place_simple-Mug-None-Desk-1/trial_a/game.tw-pddl")
        self.assertEqual(excluded, {"missing_gamefile": 1, "missing_solvable": 1,
            "movable_or_sliced": 2, "unsolvable": 1, "unsupported_task_type": 1})

    def test_modified_files_fail_checksum_validation(self):
        directory = self.add_task("trial_1")
        for name in ("game.tw-pddl", "traj_data.json"):
            with self.subTest(name=name):
                path = directory / name
                original = path.read_bytes()
                path.write_bytes(original + b"\n")
                with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                    collect_split(self.root, "train", self.checksums)
                path.write_bytes(original)

    def test_missing_checksum_fails(self):
        self.add_task("trial_1")
        with self.assertRaisesRegex(ValueError, "absent from A's checksum"):
            collect_split(self.root, "train", {})

    def test_directory_and_trajectory_disagreement_fails(self):
        self.add_task("trial_1", task_type="look_at_obj_in_light",
                      folder_type="pick_and_place_simple")
        with self.assertRaisesRegex(ValueError, "metadata disagrees"):
            collect_split(self.root, "train", self.checksums)

    def test_counts_and_cross_split_collisions(self):
        self.add_task("trial_1")
        rows, _ = collect_split(self.root, "train", self.checksums)
        with self.assertRaisesRegex(ValueError, "Unexpected task count"):
            validate_manifests({"train": rows}, {"train": 2})
        other = deepcopy(rows)
        other[0]["split"] = "valid_seen"
        other[0]["gamefile"] = other[0]["gamefile"].replace("/train/", "/valid_seen/")
        with self.assertRaisesRegex(ValueError, "Duplicate task_id"):
            validate_manifests({"train": rows, "valid_seen": other},
                               {"train": 1, "valid_seen": 1})

    def test_checksum_parser_rejects_conflicts_and_bad_format(self):
        path = self.root / "checksums.txt"
        digest = "a" * 64
        path.write_text(f"{digest}  some/file\n{digest} *binary/file\n")
        self.assertEqual(read_checksums(path), {"some/file": digest, "binary/file": digest})
        path.write_text(f"{digest}  some/file\n{'b' * 64}  some/file\n")
        with self.assertRaisesRegex(ValueError, "Conflicting checksums"):
            read_checksums(path)
        path.write_text("not a checksum\n")
        with self.assertRaisesRegex(ValueError, "Invalid checksum line"):
            read_checksums(path)

    def test_rebuild_is_byte_identical_and_preserves_A_baseline(self):
        self.add_task("trial_z")
        self.add_task("trial_a")
        rows, _ = collect_split(self.root, "train", self.checksums)
        output = self.root / "out"
        output.mkdir()
        baseline = output / "data_sha256.txt"
        baseline.write_bytes(b"A's existing checksum list")
        payload = {"train.jsonl": encode_jsonl(rows)}
        write_outputs(output, payload)
        first = (output / "train.jsonl").read_bytes()
        again, _ = collect_split(self.root, "train", self.checksums)
        write_outputs(output, {"train.jsonl": encode_jsonl(again)})
        self.assertEqual((output / "train.jsonl").read_bytes(), first)
        self.assertEqual(baseline.read_bytes(), b"A's existing checksum list")
        self.assertEqual(len(first.splitlines()), 2)
        self.assertFalse(list(output.glob("*.tmp")))


if __name__ == "__main__":
    unittest.main()
