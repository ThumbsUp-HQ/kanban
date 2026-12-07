# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-736 (SEC-INFRA-012).

Covers CWE-697 closure for all 7 license gate copyleft enforcement bypasses:
1. Trailing unconsumed tokens / unbalanced parentheses in _Parser.parse() -> UNKNOWN.
2. Compound non-waivable copyleft expressions in is_non_waivable() (MIT AND GPL-3.0).
3. Strict allowlist of SPDX WITH exceptions (blocks Commons-Clause / unknown).
4. Semicolon lists and Node license arrays joined with AND (never OR).
5. find_matching_entry() requires normalized license parity with observed license.
6. Exact workspace package set (blocks kanban-* and @kanban/* third-party bypass).
7. Missing pnpm in PATH raises CollectorError (fail-closed exit 3).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

import pytest

from scripts.license_gate import (
    AllowlistError,
    CollectorError,
    Verdict,
    _extract_atoms,
    classify,
    collect_node_packages,
    evaluate_atom,
    find_matching_entry,
    is_non_waivable,
    is_workspace_package,
    load_allowlist,
    main,
    run_license_gate,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "scripts" / "tests" / "fixtures" / "licenses"


def _write_json(path: Path, obj: object) -> Path:
    path.write_text(json.dumps(obj), encoding="utf-8")
    return path


def _write_allowlist(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_012_permissive_expressions_and_workspace_allowlist_pass(tmp_path: Path) -> None:
    """Approved SPDX WITH, ANDed semicolons/arrays, exact workspace names, and allowlists pass."""
    assert classify("Apache-2.0 WITH LLVM-exception") == Verdict.ALLOW
    assert classify("Apache Software License; MIT License") == Verdict.ALLOW
    assert is_workspace_package("kanban-core")
    assert is_workspace_package("@kanban/web")

    py_json = _write_json(
        tmp_path / "py.json",
        [
            {"Name": "kanban-core", "Version": "0.1.0", "License": "Apache-2.0"},
            {"Name": "wasmtime", "Version": "50.0.1", "License": "Apache-2.0 WITH LLVM-exception"},
            {"Name": "pillow", "Version": "13.0.0", "License": "MIT-CMU"},
        ],
    )
    node_json = _write_json(
        tmp_path / "node.json",
        {
            "@kanban/web@0.1.0": {"licenses": "Apache-2.0"},
            "permissive-multi@1.0.0": {"licenses": ["MIT", "Apache-2.0"]},
            "elkjs@0.11.1": {"licenses": "EPL-2.0"},
        },
    )
    assert (
        run_license_gate(
            python_json=py_json,
            node_json=node_json,
            allowlist_path=REPO_ROOT / "license-allowlist.toml",
            repo_root=REPO_ROOT,
        )
        == 0
    )


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-012 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_012_closes_all_seven_copyleft_bypasses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All 7 parser, compound waiver, WITH, array, allowlist, prefix, and pnpm bypasses fail."""
    # 1. Trailing unconsumed tokens / unbalanced parentheses
    for malformed in ("MIT ) GPL-3.0", "(MIT", "MIT (", "MIT GPL-3.0", "(MIT AND Apache-2.0"):
        assert classify(malformed) == Verdict.UNKNOWN, malformed

    # 2. Compound non-waivable copyleft expressions
    assert is_non_waivable("MIT AND GPL-3.0")
    assert is_non_waivable("(Apache-2.0 AND AGPL-3.0)")
    assert is_non_waivable("GPL-3.0 OR LGPL-3.0")

    # 3. Disallowed SPDX WITH exceptions
    assert evaluate_atom("Apache-2.0 WITH Commons-Clause") == Verdict.DENY
    assert evaluate_atom("MIT WITH Proprietary-Restriction") == Verdict.UNKNOWN
    assert classify("Apache-2.0 WITH Commons-Clause") == Verdict.DENY

    # 4. ';' lists and Node arrays joined with AND (never OR)
    assert classify("MIT; GPL-3.0") == Verdict.DENY
    node_array_fail = _write_json(
        tmp_path / "node_arr.json",
        {"dual-bad@1.0.0": {"licenses": ["MIT", "GPL-3.0"]}},
    )
    py_empty = _write_json(tmp_path / "py_empty.json", [])
    assert main(["--python-json", str(py_empty), "--node-json", str(node_array_fail)]) == 1

    # 5. Allowlist license mismatch cannot waive unapproved GPL/Proprietary license
    allow_mismatch = _write_allowlist(
        tmp_path / "allow_mismatch.toml",
        """
[[exception]]
ecosystem = "python"
package = "sneaky-pkg"
version = "1.0.0"
license = "LGPL-3.0"
linkage = "dynamic"
justification = "Dynamic LGPL waiver that must not authorize silent license swap."
""",
    )
    py_swap = _write_json(
        tmp_path / "py_swap.json",
        [{"Name": "sneaky-pkg", "Version": "1.0.0", "License": "Proprietary-EULA"}],
    )
    node_empty = _write_json(tmp_path / "node_empty.json", {})
    assert (
        main(
            [
                "--python-json",
                str(py_swap),
                "--node-json",
                str(node_empty),
                "--allowlist",
                str(allow_mismatch),
            ]
        )
        == 1
    )

    # 6. Prefix-based fake workspace names are rejected
    assert not is_workspace_package("kanban-evil-gpl")
    assert not is_workspace_package("@kanban/evil-agpl")
    py_prefix = _write_json(
        tmp_path / "py_prefix.json",
        [{"Name": "kanban-evil-gpl", "Version": "1.0.0", "License": "GPL-3.0"}],
    )
    node_prefix = _write_json(
        tmp_path / "node_prefix.json",
        {"@kanban/evil-agpl@1.0.0": {"licenses": "AGPL-3.0"}},
    )
    assert main(["--python-json", str(py_prefix), "--node-json", str(node_prefix)]) == 1

    # 7. Missing pnpm fails closed (CollectorError -> exit 3)
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    with pytest.raises(CollectorError, match="pnpm not found in PATH"):
        collect_node_packages(None)
    assert main(["--python-json", str(py_empty)]) == 3


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_012_live_python_venv_dependencies_and_compound_lgpl(tmp_path: Path) -> None:
    """Live .venv Python packages pass against repo allowlist; compound LGPL requires linkage."""
    node_clean = FIXTURES_DIR / "node_clean.json"
    assert (
        run_license_gate(
            python_json=None,
            node_json=node_clean,
            allowlist_path=REPO_ROOT / "license-allowlist.toml",
            repo_root=REPO_ROOT,
        )
        == 0
    )

    compound_lgpl_bad = _write_allowlist(
        tmp_path / "compound_lgpl.toml",
        """
[[exception]]
ecosystem = "python"
package = "combo-lgpl"
version = "1.0.0"
license = "MIT AND LGPL-3.0"
justification = "Attempting compound LGPL waiver without specifying linkage."
""",
    )
    with pytest.raises(AllowlistError, match="linkage"):
        load_allowlist(compound_lgpl_bad)


# -----------------------------------------------------------------------------
# Case 4: Boundary Thresholds & Helper Edge Cases
# -----------------------------------------------------------------------------
def test_sec_infra_012_boundary_normalization_and_atom_extraction(tmp_path: Path) -> None:
    """Normalized allowlist matching and empty expression extraction enforce exact boundaries."""
    assert _extract_atoms("") == []
    assert _extract_atoms("  ") == []

    allow_ok = _write_allowlist(
        tmp_path / "allow_norm.toml",
        """
[[exception]]
ecosystem = "python"
package = "helper-lib"
version = "2.1.0"
license = "Apache Software License; MIT License"
justification = "Permissive multi-license library verified for normalization parity."
""",
    )
    entries, _ = load_allowlist(allow_ok)
    matched: Sequence[object] = [
        e
        for obs in ("Apache-2.0 AND MIT",)
        if (e := find_matching_entry(entries, "python", "helper-lib", "2.1.0", obs)) is not None
    ]
    assert len(matched) == 1
    assert find_matching_entry(entries, "python", "helper-lib", "2.1.0", "GPL-3.0") is None
