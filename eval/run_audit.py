"""Read-only configuration audit. Missing values never establish comparability."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from eval.cli import dump, identity, read_jsonl

FIELDS = ("prompt_version", "model", "thought", "k", "max_steps", "budget_tokens",
          "temperature", "memory_prompt_version", "memory_render_version")
ALIASES = {"model": ("model", "model_requested"),
           "memory_prompt_version": ("memory_prompt_version", "memory_version"),
           "memory_render_version": ("memory_render_version", "memory_renderer_version", "render_version")}


def metadata_defaults(meta, config_id):
    """Read A's run_meta structure; return only a public configuration allowlist."""
    out = {}
    for field in FIELDS:
        found = [meta[a] for a in ALIASES.get(field, (field,)) if a in meta]
        if found:
            if any(v != found[0] for v in found):
                raise ValueError(f"conflicting metadata aliases for {field}")
            out[field] = found[0]
    llm = meta.get("llm_metadata", {})
    if isinstance(llm, dict) and "model" in llm:
        out["model"] = llm["model"]
    jobs = meta.get("config", {}).get("jobs", [])
    matches = [j for j in jobs if j.get("config_id") == config_id]
    if len(matches) > 1:
        raise ValueError(f"ambiguous metadata jobs for {config_id}")
    if matches:
        out.update(metadata_defaults(matches[0], config_id))
    grouped = meta.get("group_memory_versions", {})
    if not isinstance(grouped, dict):
        raise ValueError("group_memory_versions must be an object keyed by config_id")
    if config_id in grouped:
        if not isinstance(grouped[config_id], dict):
            raise ValueError(f"invalid memory-version entry for {config_id}")
        versions = metadata_defaults(grouped[config_id], config_id)
        for field in ("memory_prompt_version", "memory_render_version"):
            if field in versions:
                if field in out and out[field] != versions[field]:
                    raise ValueError(f"conflicting metadata sources for {config_id}: {field}")
                out[field] = versions[field]
    return out


def audit(rows, metadata=None, required_prompt=None):
    metadata = metadata or {}
    issues, missing = [], []
    groups = defaultdict(list)
    for index, row in enumerate(rows, 1):
        config_id = row.get("config_id")
        if not isinstance(config_id, str) or not isinstance(row.get("split"), str):
            issues.append({"record": index, "error": "split/config_id must be strings"})
            continue
        try:
            values = metadata_defaults(metadata, config_id)
        except ValueError as exc:
            issues.append({"record": index, "error": str(exc)})
            values = {}
        observed = defaultdict(list)
        sources = [row]
        update = row.get("memory_update", {})
        diagnostic = update.get("diagnostics", {}) if isinstance(update, dict) else {}
        if isinstance(diagnostic, dict) and str(row.get("group", "")).startswith(("M4", "M5")):
            # These are recorded memory versions, never the public action prompt.
            sources.append({target: diagnostic[source] for source, target in (
                ("prompt_version", "memory_prompt_version"), ("renderer_version", "memory_render_version"))
                if source in diagnostic})
        # Top-level calls are authoritative; nested audit copies are not needed.
        calls = row.get("llm_calls", [])
        if not isinstance(calls, list) or not all(isinstance(c, dict) for c in calls):
            issues.append({"record": index, "error": "llm_calls must be a list of objects"})
            calls = []
        for call in calls:
            sources.append({k: call[k] for k in ("model_requested",) if k in call})
            # SC's additional samples can intentionally use temperature .7.
            if call.get("purpose") == "generate" and call.get("sample_idx", 0) == 0:
                params = call.get("params", {})
                if isinstance(params, dict) and "temperature" in params:
                    sources.append({"temperature": params["temperature"]})
        for source in sources:
            for field in FIELDS:
                for alias in ALIASES.get(field, (field,)):
                    if alias in source:
                        observed[field].append(source[alias])
        for field, found in observed.items():
            unique = {json.dumps(v, sort_keys=True) for v in found}
            if len(unique) != 1:
                issues.append({"record": index, "field": field, "error": "conflicting recorded values"})
            elif field in values and values[field] != found[0]:
                issues.append({"record": index, "field": field, "error": "log disagrees with run metadata"})
            values[field] = found[0]
        group = row.get("group", "unknown")
        required = list(FIELDS[:7])
        if isinstance(group, str) and group.startswith(("M4", "M5")):
            required.extend(FIELDS[7:])
        for field in required:
            # An explicit null budget is the documented wide condition.
            nullable = field == "budget_tokens" or (field == "memory_prompt_version" and str(group).startswith("M5"))
            if field not in values or (values[field] is None and not nullable):
                missing.append({"record": index, "config_id": config_id, "field": field})
        for field in ("thought",):
            if field in values and type(values[field]) is not bool:
                issues.append({"record": index, "field": field, "error": "expected boolean"})
        for field in ("k", "max_steps"):
            if field in values and (type(values[field]) is not int or values[field] < 1):
                issues.append({"record": index, "field": field, "error": "expected positive integer"})
        if "budget_tokens" in values and values["budget_tokens"] is not None and (type(values["budget_tokens"]) is not int or values["budget_tokens"] < 1):
            issues.append({"record": index, "field": "budget_tokens", "error": "expected positive integer or explicit null"})
        if required_prompt and values.get("prompt_version") not in (None, required_prompt):
            issues.append({"record": index, "field": "prompt_version", "error": "unexpected public prompt version"})
        groups[(row["split"], config_id)].append(values)
    summaries = []
    for (split, config_id), batch in sorted(groups.items()):
        versions = {}
        for field in FIELDS:
            found = {json.dumps(v[field], sort_keys=True) for v in batch if field in v}
            versions[field] = [json.loads(v) for v in sorted(found)]
            if len(found) > 1:
                issues.append({"split": split, "config_id": config_id, "field": field,
                               "error": "mixed configuration: keep these records in separate experimental runs"})
        summaries.append({"split": split, "config_id": config_id, "records": len(batch), "observed": versions})
    return {"groups": summaries, "issues": issues, "missing_fields": missing,
            "provenance": {f: metadata[f] for f in ("metadata_kind", "original_run_meta_available", "git_commit", "evaluation_role") if f in metadata},
            "configuration_complete": bool(rows) and not issues and not missing,
            "note": "Audit only: does not certify matched tasks, intended ablations, or final team freeze. No inferred defaults."}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--metadata", type=Path, help="A's matching run_meta.json; do not combine separate runs")
    parser.add_argument("--require-prompt", help="For example p3; historical runs can be audited without this option")
    parser.add_argument("--strict", action="store_true", help="Missing provenance also returns exit code 2")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("output already exists")
    rows, provenance = [], []
    for path in args.files:
        loaded, errors = read_jsonl(path)
        if errors:
            parser.error(str(errors))
        rows.extend(loaded)
        provenance.append({"file": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    meta = json.loads(args.metadata.read_text(encoding="utf-8-sig")) if args.metadata else None
    result = audit(rows, meta, args.require_prompt)
    result["sources"] = provenance
    if args.metadata:
        result["metadata_sha256"] = hashlib.sha256(args.metadata.read_bytes()).hexdigest()
    dump(args.out, result)
    print(f"Configuration audit: {len(result['issues'])} issues, {len(result['missing_fields'])} missing fields")
    return 2 if result["issues"] or args.strict and not result["configuration_complete"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
