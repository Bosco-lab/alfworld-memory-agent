"""M3 人工抽查材料的时点、抽样、回放与未填写标签回归。"""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts.prepare_c_m3_review import (
    select_candidates, prepare_packet, write_packet, summarize_reviews, main,
)


def episode(task="a", run=None, n=4, split="train", group="M3", config="m3-mid"):
    run = run or task + "-r0"
    rows = []
    for step in range(1, n + 1):
        rows.append({
            "group": group, "split": split, "config_id": config,
            "run_key": run, "task_id": task, "repeat_id": 0,
            "task_type": "pick_and_place_simple",
            "gamefile": f"json_2.1.1/{split}/pick_and_place_simple-Cup-None-Desk-1/{task}/game.tw-pddl",
            "step": step, "command": "look", "raw_command": "look",
            "observation": "room\nYour task is to: put a cup in desk." if step == 1 else f"feedback{step-1}",
            "feedback": f"feedback{step}", "admissible_commands_before": ["look"],
            "admissible_commands": ["look"], "won": False, "done": step == n,
            "is_invalid_action": False, "summary_in_prompt": "" if step == 1 else f"summary{step-1}",
            "summary_before": "" if step == 1 else f"summary{step-1}",
            "summary_after": f"summary{step}" if step < n else f"summary{step-1}",
            "summary_text": f"summary{step}" if step < n else f"summary{step-1}",
            "summary_updated": step < n, "summary_failed": False,
            "context_truncated": False,
        })
    return rows


def source(rows, path="one.jsonl"):
    return {"path": Path(path), "rows": rows}


def replay_ok(path, data_dir):
    rows = [json.loads(s) for s in Path(path).read_text().splitlines()]
    records = [{
        "event": "step", "step": r["step"], "offline_ground_truth": True,
        "matches_log": True, "truth_before": {"held_objects": ["cup 1"], "marker": "before"},
        "truth_after": {"held_objects": [], "marker": "after"},
        "facts_before": [], "facts_after": [],
    } for r in rows]
    from agent.replay import sha256_file
    return records, {"status": "matched", "replay_matched": True,
                     "matched_steps": len(rows), "expected_steps": len(rows),
                     "source_log_sha256": sha256_file(path), "gamefile_sha256": "0" * 64}


def save(tmp_path, rows, name="one.jsonl"):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


def test_sampling_deterministic_order_independent_and_task_balanced():
    sources = [source(episode(t, n=6), t + ".jsonl") for t in "abcd"]
    a, meta = select_candidates(sources, count=6, seed=42, split="train")
    b, _ = select_candidates(list(reversed(sources)), count=6, seed=42, split="train")
    assert a == b
    counts = {t: sum(x["task_id"] == t for x in a) for t in "abcd"}
    assert sorted(counts.values()) == [1, 1, 2, 2]
    assert len({x["sample_id"] for x in a}) == 6
    assert meta["eligible_samples"] == 20


def test_prompt_uses_before_truth_even_on_terminal_and_carried_summary():
    rows = episode()
    rows[1]["summary_failed"] = True
    rows[1]["summary_updated"] = False
    rows[1]["summary_text"] = rows[1]["summary_after"] = "summary1"
    rows[2]["summary_in_prompt"] = rows[2]["summary_before"] = "summary1"
    chosen, _ = select_candidates([source(rows)], count=3, seed=2, split="train")
    terminal = next(x for x in chosen if x["step"] == 4)
    carried = next(x for x in chosen if x["step"] == 3)
    assert terminal["truth_phase"] == "before"
    assert terminal["terminal_action"] is True
    assert carried["summary_origin"] == "carried_after_failed_update"
    assert carried["summary"] == "summary1"


def test_after_excludes_terminal_and_failure_not_relabels_old_snapshot():
    rows = episode()
    rows[1].update(summary_failed=True, summary_updated=False)
    rows[1]["summary_text"] = rows[1]["summary_after"] = "summary1"
    chosen, meta = select_candidates([source(rows)], count=2, seed=1, split="train", snapshot="after")
    assert {x["step"] for x in chosen} == {1, 3}
    assert all(x["truth_phase"] == "after" for x in chosen)
    assert meta["excluded"]["not_updated"] == 2


@pytest.mark.parametrize("field,value", [("group", "M4"), ("split", "valid_seen"),
                                         ("config_id", "other"), ("task_id", "other")])
def test_mixed_rows_rejected(field, value):
    rows = episode()
    rows[1][field] = value
    with pytest.raises(ValueError):
        select_candidates([source(rows)], count=1, seed=0, split="train")


@pytest.mark.parametrize("other", [
    source(episode("b", split="valid_unseen"), "b.jsonl"),
    source(episode("b", group="M4"), "b.jsonl"),
    source(episode("b", config="other"), "b.jsonl"),
    source(episode("b", run="a-r0"), "b.jsonl"),
])
def test_mixed_packet_and_duplicate_run_rejected(other):
    with pytest.raises(ValueError):
        select_candidates([source(episode()), other], count=1, seed=0, split="train")


def test_short_corpus_never_silently_reduces_count():
    with pytest.raises(ValueError, match="不足"):
        select_candidates([source(episode())], count=30, seed=0, split="train")


@pytest.mark.parametrize("count,seed", [(0, 0), (True, 0), (1, True), (1, "42")])
def test_invalid_count_seed_rejected(count, seed):
    with pytest.raises(ValueError):
        select_candidates([source(episode())], count=count, seed=seed, split="train")


def test_missing_prompt_field_not_inferred_from_after_text():
    rows = episode()
    del rows[1]["summary_in_prompt"]
    with pytest.raises(ValueError):
        select_candidates([source(rows)], count=1, seed=0, split="train")


def test_after_without_explicit_update_flag_rejected():
    rows = episode()
    del rows[0]["summary_updated"]
    with pytest.raises(ValueError):
        select_candidates([source(rows)], count=1, seed=0, split="train", snapshot="after")


def test_input_objects_unmodified():
    rows = episode()
    old = deepcopy(rows)
    select_candidates([source(rows)], count=2, seed=0, split="train")
    assert old == rows


def test_packet_truth_separate_and_labels_blank(tmp_path, monkeypatch):
    p = save(tmp_path, episode())
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay_ok)
    review, reference = prepare_packet([p], tmp_path, count=3, seed=42, split="train", scope="development")
    assert review["status"] == "pending_human_review"
    assert all(s["reviewer"] is None for s in review["samples"])
    assert all(a["judgment"] is None for s in review["samples"] for a in s["answers"].values())
    assert "held_objects" not in json.dumps(review)
    assert all(s["truth"]["marker"] == "before" for s in reference["samples"])
    assert review["manifest"]["api_requests"] == 0
    assert review["manifest"]["source_logs"][0]["sha256"] == reference["manifest"]["source_logs"][0]["sha256"]


def test_all_sources_replayed_before_delivery(tmp_path, monkeypatch):
    paths = [save(tmp_path, episode(t), t + ".jsonl") for t in "ab"]
    calls = []
    def replay(path, data):
        calls.append(path)
        result = replay_ok(path, data)
        if Path(path).name == "b.jsonl":
            result[1]["status"] = "diverged"
        return result
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay)
    with pytest.raises(ValueError, match="回放"):
        prepare_packet(paths, tmp_path, count=1, seed=0, split="train", scope="development")
    assert len(calls) == 2


@pytest.mark.parametrize("field,value", [("matches_log", False), ("offline_ground_truth", False)])
def test_bad_selected_replay_row_rejected(tmp_path, monkeypatch, field, value):
    p = save(tmp_path, episode())
    def replay(path, data):
        facts, report = replay_ok(path, data)
        for row in facts:row[field] = value
        return facts, report
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay)
    with pytest.raises(ValueError):
        prepare_packet([p], tmp_path, count=3, seed=0, split="train", scope="development")


def test_training_cannot_be_labeled_formal(tmp_path):
    p = save(tmp_path, episode())
    with pytest.raises(ValueError, match="正式"):
        prepare_packet([p], tmp_path, count=1, seed=0, split="train", scope="formal")


def test_blank_or_partial_reviews_do_not_produce_final_accuracy(tmp_path, monkeypatch):
    p = save(tmp_path, episode())
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay_ok)
    review, _ = prepare_packet([p], tmp_path, count=1, seed=0, split="train", scope="development")
    summary = summarize_reviews(review)
    assert summary["status"] == "pending_human_review"
    assert summary["accuracy"] is None
    review["samples"][0]["reviewer"] = "C"
    review["samples"][0]["answers"]["holding"].update(judgment="correct", answer="cup 1")
    assert summarize_reviews(review)["accuracy"] is None


def test_completed_labels_keep_omissions_separate(tmp_path, monkeypatch):
    p = save(tmp_path, episode())
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay_ok)
    review, _ = prepare_packet([p], tmp_path, count=1, seed=0, split="train", scope="development")
    row = review["samples"][0]
    row["reviewer"] = "C"
    row["answers"]["holding"].update(judgment="correct", answer="cup 1")
    row["answers"]["target_location"].update(judgment="incorrect", answer="desk 1")
    row["answers"]["target_state"].update(judgment="not_stated", answer="unknown")
    summary = summarize_reviews(review)
    assert summary["status"] == "completed_human_review"
    assert summary["accuracy"] == .5
    assert summary["not_stated"] == 1
    assert summary["total_questions"] == 3


def test_judgment_without_reviewer_rejected(tmp_path, monkeypatch):
    p = save(tmp_path, episode())
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay_ok)
    review, _ = prepare_packet([p], tmp_path, count=1, seed=0, split="train", scope="development")
    review["samples"][0]["answers"]["holding"]["judgment"] = "correct"
    with pytest.raises(ValueError):
        summarize_reviews(review)


def test_write_never_overwrites_existing_output(tmp_path, monkeypatch):
    p = save(tmp_path, episode())
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay_ok)
    review, refs = prepare_packet([p], tmp_path, count=1, seed=0, split="train", scope="development")
    dest = tmp_path / "packet"
    write_packet(dest, review, refs)
    assert (dest / "人工抽查说明.md").exists()
    assert (dest / "review.json").exists()
    assert (dest / "references.json").exists()
    with pytest.raises(FileExistsError):
        write_packet(dest, review, refs)


def test_cli_help_does_not_run_replay(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    assert "人工" in capsys.readouterr().out


def test_immutable_sample_or_manifest_edit_rejected(tmp_path, monkeypatch):
    p = save(tmp_path, episode())
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay_ok)
    review, _ = prepare_packet([p], tmp_path, count=1, seed=0, split="train", scope="development")
    review["samples"][0]["summary"] = "altered"
    with pytest.raises(ValueError, match="材料"):
        summarize_reviews(review)


def test_changed_source_during_replay_is_rejected(tmp_path, monkeypatch):
    p = save(tmp_path, episode())
    def replay(path, data):
        result = replay_ok(path, data)
        path.write_text(path.read_text() + "\n")
        return result
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay)
    with pytest.raises(ValueError, match="SHA"):
        prepare_packet([p], tmp_path, count=1, seed=0, split="train", scope="development")


def test_all_unevaluable_never_means_perfect_accuracy(tmp_path, monkeypatch):
    p = save(tmp_path, episode())
    monkeypatch.setattr("scripts.prepare_c_m3_review.replay_trajectory", replay_ok)
    review, _ = prepare_packet([p], tmp_path, count=1, seed=0, split="train", scope="development")
    sample = review["samples"][0]
    sample["reviewer"] = "C"
    for a in sample["answers"].values():
        a.update(answer="unknown", judgment="unevaluable")
    result = summarize_reviews(review)
    assert result["status"] == "completed_human_review"
    assert result["accuracy"] is None
    assert result["accuracy_denominator"] == 0
    assert result["unevaluable"] == 3


def test_empty_later_summary_is_retained_as_omission_opportunity():
    rows = episode()
    for row in rows:
        row["summary_in_prompt"] = ""
    chosen, meta = select_candidates([source(rows)], count=3, seed=0, split="train")
    assert {x["step"] for x in chosen} == {2, 3, 4}
    assert all(x["summary"] == "" for x in chosen)
    assert meta["excluded"]["initial_empty_summary"] == 1
