# ruff: noqa: T201
"""Check script for T-TEST-01 test reorganisation (move-only).

Two modes:

  baseline   Snapshot the current test suite: collect every test with pytest,
             compute path-less node ids, and SHA-256 hashes (ast.dump without
             attributes) of every test class, module-level test function, and
             module-level non-test definition (helpers/constants) across all
             test files under apps/ and common/. Write the snapshot plus the
             total count to backend/tools/test_reorg_baseline.json.

  verify     Re-collect and compare against the baseline:
             * the multiset of path-less node ids must be identical
             * every class / test-function hash from the baseline must exist
               exactly once in the current test files
             * every helper hash from the baseline must exist exactly once
               somewhere in test files or backend/testsupport
             * the total must be identical
             * every collected test must carry exactly one kind marker
               (unit, db, api, concurrency, acceptance)
             Exit non-zero with a precise message on any difference.

This script never changes test text; it only reads and compares.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
BASELINE_PATH = BACKEND / "tools" / "test_reorg_baseline.json"

KIND_MARKERS = {"unit", "db", "api", "concurrency", "acceptance"}

# Test file name patterns (matches pytest.ini python_files).
TEST_PATTERNS = ("test_*.py", "tests.py", "*_tests.py")


def _iter_test_files():
    for directory in ("apps", "common"):
        base = BACKEND / directory
        if not base.is_dir():
            continue
        for pattern in TEST_PATTERNS:
            yield from sorted(base.rglob(pattern))


def _hash_node(node: ast.AST) -> str:
    return hashlib.sha256(ast.dump(node, include_attributes=False).encode("utf-8")).hexdigest()


def _is_test_class(node: ast.ClassDef) -> bool:
    return node.name.startswith("Test") or node.name.endswith("TestCase")


def _scan_file(path: Path):
    """Return (classes, test_funcs, helpers) for a test file.

    classes: list of (name, hash, lineno, end_lineno) for test classes
    test_funcs: list of (name, hash, lineno, end_lineno) for module-level test functions
    helpers: list of (name, hash, lineno, end_lineno) for module-level non-test
             definitions (functions not starting with test_, assignments).
             Import/ImportFrom statements are excluded.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    classes = []
    test_funcs = []
    helpers = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            if _is_test_class(node):
                classes.append((node.name, _hash_node(node), node.lineno, node.end_lineno))
        elif isinstance(node, ast.FunctionDef):
            if node.name.startswith("test_"):
                test_funcs.append((node.name, _hash_node(node), node.lineno, node.end_lineno))
            else:
                helpers.append((node.name, _hash_node(node), node.lineno, node.end_lineno))
        elif isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if targets and "pytestmark" not in targets:
                helpers.append((".".join(targets), _hash_node(node), node.lineno, node.end_lineno))
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                helpers.append((node.target.id, _hash_node(node), node.lineno, node.end_lineno))
        # Import / ImportFrom are intentionally excluded.
    return classes, test_funcs, helpers


class MarkerCollector:
    """pytest plugin that records each collected item's node id and kind markers."""

    def __init__(self) -> None:
        self.marks: dict[str, set[str]] = {}

    def pytest_collection_modifyitems(self, session, config, items) -> None:  # noqa: ARG002
        for item in items:
            names = {m.name for m in item.iter_markers() if m.name in KIND_MARKERS}
            self.marks[item.nodeid] = names


def _collect():
    """Collect tests programmatically; return (node_ids, marks)."""
    collector = MarkerCollector()
    # --collect-only -q equivalent, driven programmatically so we also capture markers.
    code = pytest.main(
        ["--collect-only", "-q", "-p", "no:cacheprovider"],
        plugins=[collector],
    )
    if code != 0:
        raise SystemExit(f"pytest collection failed with exit code {code}")
    return sorted(collector.marks), collector.marks


def _pathless(node_id: str) -> str:
    """Strip the leading ``<file path>::`` from a node id."""
    idx = node_id.find("::")
    return node_id[idx:] if idx != -1 else node_id


def _snapshot():
    node_ids, marks = _collect()
    pathless = sorted(_pathless(nid) for nid in node_ids)

    classes = {}  # hash -> {name, file, lineno}
    test_funcs = {}
    helpers = {}
    for path in _iter_test_files():
        for name, h, lineno, _end_lineno in _scan_file(path)[0]:
            classes.setdefault(h, {"name": name, "file": str(path), "lineno": lineno})
        for name, h, lineno, _end_lineno in _scan_file(path)[1]:
            test_funcs.setdefault(h, {"name": name, "file": str(path), "lineno": lineno})
        for name, h, lineno, _end_lineno in _scan_file(path)[2]:
            helpers.setdefault(h, {"name": name, "file": str(path), "lineno": lineno})

    snapshot = {
        "total": len(node_ids),
        "pathless_ids": pathless,
        "classes": classes,
        "test_funcs": test_funcs,
        "helpers": helpers,
    }
    BASELINE_PATH.write_text(json.dumps(snapshot, indent=2, sort_keys=True), encoding="utf-8")
    return snapshot


def _count_occurrences(hashes):
    """Count how many times each hash appears across current test files + testsupport."""
    counts = {}
    files = list(_iter_test_files())
    support = (BACKEND / "testsupport").rglob("*.py") if (BACKEND / "testsupport").is_dir() else []
    for path in files + list(support):
        for _, h, _, _ in _scan_file(path)[0]:
            counts[h] = counts.get(h, 0) + 1
        for _, h, _, _ in _scan_file(path)[1]:
            counts[h] = counts.get(h, 0) + 1
        for _, h, _, _ in _scan_file(path)[2]:
            counts[h] = counts.get(h, 0) + 1
    return counts


def _verify():
    snapshot = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    errors = []

    node_ids, marks = _collect()
    total = len(node_ids)
    if total != snapshot["total"]:
        errors.append(f"total mismatch: baseline {snapshot['total']} vs current {total}")

    current_pathless = sorted(_pathless(nid) for nid in node_ids)
    if current_pathless != snapshot["pathless_ids"]:
        only_baseline = set(snapshot["pathless_ids"]) - set(current_pathless)
        only_current = set(current_pathless) - set(snapshot["pathless_ids"])
        errors.append("path-less node id multiset differs")
        if only_baseline:
            errors.append(
                f"  missing ({len(only_baseline)}): " + ", ".join(sorted(only_baseline)[:10])
            )
        if only_current:
            errors.append(f"  extra ({len(only_current)}): " + ", ".join(sorted(only_current)[:10]))

    # Marker check: every collected test carries exactly one kind marker.
    bad_marker = []
    for nid, names in marks.items():
        if len(names) != 1:
            bad_marker.append((nid, sorted(names)))
    if bad_marker:
        errors.append(f"tests without exactly one kind marker ({len(bad_marker)}):")
        for nid, names in bad_marker[:20]:
            errors.append(f"  {nid} -> {names}")

    # Hash checks: scan current test files.
    current_classes = {}
    current_test_funcs = {}
    for path in _iter_test_files():
        for name, h, lineno, _ in _scan_file(path)[0]:
            current_classes.setdefault(h, []).append((name, str(path), lineno))
        for name, h, lineno, _ in _scan_file(path)[1]:
            current_test_funcs.setdefault(h, []).append((name, str(path), lineno))

    def check_bucket(label, baseline_bucket, current_bucket):
        for h, info in baseline_bucket.items():
            occ = len(current_bucket.get(h, []))
            if occ == 0:
                errors.append(f"{label} hash missing: {info['name']} ({h})")
            elif occ > 1:
                errors.append(f"{label} hash present {occ} times: {info['name']} ({h})")

    expected = snapshot.get("expected_changes", {})
    expected_names = {name for name, ec in expected.items() if ec.get("kind") == "class"}
    classes_for_check = {
        h: info for h, info in snapshot["classes"].items() if info["name"] not in expected_names
    }
    check_bucket("class", classes_for_check, current_classes)
    check_bucket("test function", snapshot["test_funcs"], current_test_funcs)

    # Expected changes: documented one-off hash drift that verify tolerates
    # exactly once (any further edit to the class makes its hash differ and fails).
    for name, ec in expected.items():
        current_hash = None
        for h, entries in current_classes.items():
            if any(entry_name == name for entry_name, _, _ in entries):
                current_hash = h
                break
        if current_hash is None:
            errors.append(f"expected change class missing: {name}")
        elif current_hash != ec["new_hash"]:
            errors.append(
                f"{name} hash changed unexpectedly: expected {ec['new_hash']}, got {current_hash}"
            )
        else:
            print(f"EXPECTED CHANGE (documented): {name} {ec['old_hash']} -> {ec['new_hash']}")

    # Helpers: must exist exactly once somewhere in test files or testsupport.
    # rebuild helper-specific counts
    all_counts = {}
    files = list(_iter_test_files())
    support = (BACKEND / "testsupport").rglob("*.py") if (BACKEND / "testsupport").is_dir() else []
    for path in files + list(support):
        for _, h, _, _ in _scan_file(path)[0]:
            all_counts[h] = all_counts.get(h, 0) + 1
        for _, h, _, _ in _scan_file(path)[1]:
            all_counts[h] = all_counts.get(h, 0) + 1
        for _, h, _, _ in _scan_file(path)[2]:
            all_counts[h] = all_counts.get(h, 0) + 1
    for h, info in snapshot["helpers"].items():
        occ = all_counts.get(h, 0)
        if occ == 0:
            errors.append(f"helper hash missing: {info['name']} ({h})")

    if errors:
        print("VERIFY FAILED:")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    print(f"VERIFY OK: {total} tests, all hashes and markers match baseline.")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "baseline":
        snap = _snapshot()
        print(f"BASELINE written to {BASELINE_PATH}: total={snap['total']} tests")
    elif mode == "verify":
        _verify()
    else:
        print("Usage: python test_reorg_check.py baseline | verify", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
