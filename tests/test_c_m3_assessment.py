"""检验既有 M3 标签汇总的来源约束、分母和本地材料隔离。"""
from copy import deepcopy
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path

import pytest


def module():
    assert importlib.util.find_spec("scripts.summarize_c_m3_assessment") is not None, "缺少 M3 既有标签汇总工具"
    return importlib.import_module("scripts.summarize_c_m3_assessment")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def packet(split="valid_seen", labels=("correct", "incorrect", "not_stated"), initial=False):
    sample = {"sample_id": split + "-sample", "step": 1 if initial else 7,
              "summary": "(none)" if initial else "Held: cup 1. State unknown.",
              "source_log": "/private/SECRET.jsonl", "task_id": "PRIVATE-TASK",
              "reviewer": None, "answers": {}}
    manifest = {"split": split, "requested_count": 1, "source_logs": [{"path": "/private/SECRET.jsonl"}]}
    review = {"manifest": manifest, "samples": [sample], "manifest_sha256": digest(manifest),
              "materials_sha256": digest({"manifest": manifest, "samples": [
                  {k: v for k, v in sample.items() if k not in {"answers", "reviewer"}}]})}
    answers = {}
    for key, label in zip(("holding", "target_location", "target_state"), labels):
        answers[key] = {"answer": "unknown", "judgment": label, "reason": "保留已有内容判断。",
                        "summary_evidence": sample["summary"] if key == "holding" else [sample["summary"]]}
    assessment = {"manifest_sha256": review["manifest_sha256"], "materials_sha256": review["materials_sha256"],
                  "samples": [{"sample_id": sample["sample_id"], "answers": answers}]}
    return review, assessment


def test_counts_denominators_initial_sensitivity_and_privacy():
    pairs = [packet(initial=True, labels=("not_stated",) * 3), packet("valid_unseen")]
    before = deepcopy(pairs)
    result = module().summarize_assessments(pairs)
    assert pairs == before
    assert result["sample_count"] == 2 and result["total_questions"] == 6
    assert result["counts"] == {"correct": 1, "incorrect": 1, "not_stated": 4, "unevaluable": 0}
    assert result["accuracy_denominator"] == 2 and result["accuracy"] == .5
    assert result["answered_fraction_denominator"] == 6 and result["answered_fraction"] == 2 / 6
    assert result["initial_placeholders"]["sample_count"] == 1
    sensitivity = result["sensitivity_without_initial_placeholders"]
    assert sensitivity["sample_count"] == 1 and sensitivity["total_questions"] == 3
    assert sensitivity["counts"]["not_stated"] == 1
    assert sensitivity["answered_fraction"] == 2 / 3
    assert result["by_split"]["valid_seen"]["accuracy"] is None
    assert result["by_question"]["holding"]["counts"]["correct"] == 1
    public = json.dumps(result)
    assert not any(value in public for value in ["PRIVATE-TASK", "SECRET", "source_log", "task_id", "reviewer"])


@pytest.mark.parametrize("change", ["material", "manifest", "assessment_hash"])
def test_rejects_changed_material_or_source_hash(change):
    p, a = packet()
    if change == "material": p["samples"][0]["summary"] += " changed"
    elif change == "manifest": p["manifest"]["split"] = "valid_unseen"
    else: a["materials_sha256"] = "bad"
    with pytest.raises(ValueError): module().summarize_assessments([(p, a)])


@pytest.mark.parametrize("change", ["missing_sample", "duplicate_sample", "question", "answer", "reason", "label", "quote"])
def test_rejects_incomplete_or_unverifiable_labels(change):
    p, a = packet()
    if change == "missing_sample": a["samples"] = []
    elif change == "duplicate_sample": a["samples"].append(deepcopy(a["samples"][0]))
    elif change == "question": del a["samples"][0]["answers"]["target_state"]
    else:
        entry = a["samples"][0]["answers"]["holding"]
        entry[{"answer": "answer", "reason": "reason", "label": "judgment", "quote": "summary_evidence"}[change]] = {"answer": " ", "reason": "", "label": "maybe", "quote": "not in source"}[change]
    with pytest.raises(ValueError): module().summarize_assessments([(p, a)])


def test_preserves_existing_labels_without_semantic_regrading():
    p, a = packet(labels=("incorrect", "unevaluable", "not_stated"))
    result = module().summarize_assessments([(p, a)])
    assert result["counts"]["incorrect"] == 1
    assert result["counts"]["unevaluable"] == 1
    assert result["accuracy"] == 0
    assert result["by_question"]["target_location"]["accuracy"] is None


def test_empty_evaluated_and_empty_sensitivity_have_null_ratios():
    p, a = packet(initial=True, labels=("not_stated",) * 3)
    result = module().summarize_assessments([(p, a)])
    assert result["accuracy_denominator"] == 0 and result["accuracy"] is None
    empty = result["sensitivity_without_initial_placeholders"]
    assert empty["sample_count"] == 0 and empty["accuracy"] is None
    assert empty["answered_fraction"] is None


def test_cli_writes_new_directory_and_refuses_reuse_or_unpaired_inputs(tmp_path):
    p, a = packet()
    pp, aa = tmp_path / "packet.json", tmp_path / "labels.json"
    pp.write_text(json.dumps(p)); aa.write_text(json.dumps(a))
    out = tmp_path / "out"
    args = ["--packet", str(pp), "--assessment", str(aa), "--output-dir", str(out)]
    assert module().main(args) == 0
    assert json.loads((out / "summary.json").read_text())["sample_count"] == 1
    with pytest.raises(FileExistsError): module().main(args)
    with pytest.raises(SystemExit): module().main(args + ["--packet", str(pp)])
