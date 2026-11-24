"""Explain D's executable filter using a synthetic drawer example; no API."""

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from agent.verifier import select_first_admissible


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cases = [
        ("drawer_already_accessible", [
            {"command": "go to drawer 3"},
            {"command": ' "Open   Drawer 3." '},
            {"command": "open drawer 3"},
            {"command": "go to desk 1"},
        ]),
        ("all_candidates_infeasible", [{"command": "go to drawer 3"}]),
    ]
    admissible = ["examine drawer 3", "open drawer 3", "go to desk 1", "look"]
    records = []
    for name, candidates in cases:
        decision = select_first_admissible(candidates, admissible)
        records.append({"source": "synthetic_fixture", "case": name,
                        "candidates": candidates, "decision": decision})
        print(f"CASE: {name} (synthetic fixture)")
        for row in decision["audit"]:
            print(f"  candidate {row['candidate_index']}: {row['command']} -> {row['status']}")
        print(f"  status: {decision['status']}; selected: {decision['command']}")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
        print(f"Demo record: {args.output.resolve()}")


if __name__ == "__main__":
    main()
