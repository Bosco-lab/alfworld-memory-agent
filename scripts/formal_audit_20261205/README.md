# Formal D offline audit tools (2026-12-05)

These scripts reproduce the completed D audit against the frozen formal code and original recorded inputs. They are separate from the online selector and the frozen legacy audit implementation.

See [the D handoff](../../docs/D_formal_audit_20261205.md) for evidence definitions, commands, release assets, and the distinction from A's memory-replacement counterfactual report.

Run all 21 unit tests from the repository root with Python 3.11:

```bash
python -m unittest discover -s scripts/formal_audit_20261205 -p 'test_*.py' -v
```

The full replay requires the frozen project dependencies, the pinned tokenizer and ALFWorld data. Tests use only the Python standard library. No model credentials are required.
