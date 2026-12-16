"""Traceability check (NFR-010): requirement IDs in specs/traceability.yaml against the tests.

Fails when:
- a test names a requirement ID that is not in traceability.yaml;
- traceability.yaml lists a test that does not exist, or misses one that names the ID;
- a requirement marked `status: done` has no test;
- with --strict (the Phase 1 gate), any must-have (M) requirement has no test.

Without --strict it also prints the must-have requirements that still have no test.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def discover(tests_dir: Path) -> dict[str, set[str]]:
    """Map requirement ID -> {"path::test_name"} from @pytest.mark.fr("ID") decorators."""
    found: dict[str, set[str]] = defaultdict(set)
    for path in sorted(tests_dir.rglob("test_*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for dec in node.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "fr"
                    and dec.args
                    and isinstance(dec.args[0], ast.Constant)
                ):
                    found[str(dec.args[0].value)].add(f"{rel}::{node.name}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="every must-have needs a test")
    args = parser.parse_args()

    data = yaml.safe_load((ROOT / "specs" / "traceability.yaml").read_text())
    reqs: dict[str, dict[str, object]] = data["requirements"]
    found = discover(ROOT / "tests")
    errors: list[str] = []

    for rid in sorted(set(found) - set(reqs)):
        errors.append(f"{rid}: named by tests but missing from traceability.yaml")

    missing_must: list[str] = []
    for rid, req in reqs.items():
        listed = set(req.get("tests") or [])  # type: ignore[call-overload]
        actual = found.get(rid, set())
        for t in sorted(listed - actual):
            errors.append(f"{rid}: lists {t}, which does not exist or does not name {rid}")
        for t in sorted(actual - listed):
            errors.append(f"{rid}: {t} names it but traceability.yaml does not list it")
        if not actual and req.get("status") == "done":
            errors.append(f"{rid}: marked done but has no test")
        if not actual and req.get("priority") == "M":
            missing_must.append(rid)

    if args.strict:
        errors += [f"{rid}: must-have with no test" for rid in missing_must]
    elif missing_must:
        print("Must-have requirements with no test yet (required at the Phase 1 gate):")
        for rid in missing_must:
            print(f"  - {rid}")

    if errors:
        print("Traceability check failed:")
        for e in errors:
            print(f"  - {e}")
        return 1
    covered = sum(1 for rid in reqs if found.get(rid))
    print(f"Traceability OK: {covered} of {len(reqs)} requirements have tests.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
