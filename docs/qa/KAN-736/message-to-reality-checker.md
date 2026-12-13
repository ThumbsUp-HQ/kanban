## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `scripts/license_gate.py` | `L84-L671` | Primary Source |
| `scripts/tests/test_license_gate.py` | `L710-L716` | Test |
| `tests/deploy/test_sec_infra_012.py` | `L1-L234` | Test |

---

# Forensic Verification Proof Packet: KAN-736 (SEC-INFRA-012)

## Summary of Remediation
Hardened `scripts/license_gate.py` (and aligned `scripts/tests/test_license_gate.py` line 711) to close all 7 copyleft enforcement bypasses in `SEC-INFRA-012` (`CWE-697`):

1. **Full Expression Consumption & Balanced Parentheses (`_Parser.parse`, `parse_primary`):**
   - Updated `_Parser.parse()` to return `Verdict.UNKNOWN` whenever `self.pos != len(self.tokens)` (blocking trailing token smuggles like `'MIT ) GPL-3.0'`) and updated `parse_primary()` to return `Verdict.UNKNOWN` on unclosed `'('`.
2. **Atom-Level Compound `is_non_waivable` Evaluation:**
   - Added `_extract_atoms()`, `_atom_is_non_waivable()`, and `_atom_is_lgpl()` so `is_non_waivable()` evaluates every atom in compound `AND`/`OR` expressions (rejecting `'MIT AND GPL-3.0'` and `'GPL-3.0 OR LGPL-3.0'` waivers) and `validate_allowlist_entry()` requires `linkage = "dynamic"` for compound LGPL entries.
3. **Allowlisted SPDX `WITH` Exceptions (`ALLOWED_WITH_EXCEPTIONS`, `_evaluate_with_clause`):**
   - Replaced blind `ALLOW` for `'... WITH ...'` with strict `ALLOWED_WITH_EXCEPTIONS` (`llvm-exception`, `u-boot-exception-2.0`, `bison-exception-2.2`, `mif-exception`), returning `Verdict.DENY` on `Commons-Clause` or copyleft base licenses and `Verdict.UNKNOWN` on unapproved exceptions.
4. **`AND`-Joined Semicolons and Node License Arrays:**
   - Updated `tokenize_expression()` to convert `';'` to `' AND '` (instead of `' OR '`) and `evaluate_node_dependencies()` to join `list` licenses with `' AND '` (blocking `'MIT; GPL-3.0'` and `['MIT', 'GPL-3.0']`).
5. **Allowlist Observed-License Verification (`find_matching_entry`, `_normalize_license_for_match`):**
   - Added `observed_license` verification to `find_matching_entry()` comparing normalized canonical expressions so allowlisted packages cannot silently swap to an unapproved license under the same version.
6. **Exact Workspace Package Allowlist (`WORKSPACE_PACKAGES`, `is_workspace_package`):**
   - Replaced wildcard `startswith(("kanban-", "@kanban/"))` prefixes with the exact 8-package repository allowlist (`kanban`, `kanban-platform`, `kanban-monorepo`, `kanban-database`, `kanban-core`, `kanban-mcp`, `kanban-agent`, `@kanban/web`), and aligned `scripts/tests/test_license_gate.py` line 711 from `kanban-test` to `kanban-core`.
7. **Fail-Closed `CollectorError` When `pnpm` Is Absent (`collect_node_packages`):**
   - Raised `CollectorError("pnpm not found in PATH; cannot verify Node dependency licenses")` instead of logging a warning and returning `{}` (`exit 3`).

## Mapping of Ticket Requirements & Test Proof

| Requirement | Implementation Reference | Automated Proof |
| :--- | :--- | :--- |
| 1. Reject trailing tokens & unbalanced parens (`parse`, `parse_primary`) | `scripts/license_gate.py` `_Parser.parse`, `parse_primary` | `tests/deploy/test_sec_infra_012.py::test_sec_infra_012_closes_all_seven_copyleft_bypasses` |
| 2. Evaluate `is_non_waivable` across all compound atoms | `scripts/license_gate.py` `_extract_atoms`, `_atom_is_non_waivable`, `is_non_waivable` | `tests/deploy/test_sec_infra_012.py::test_sec_infra_012_closes_all_seven_copyleft_bypasses`, `test_sec_infra_012_live_python_venv_dependencies_and_compound_lgpl` |
| 3. Allowlist approved SPDX `WITH` exceptions (`_evaluate_with_clause`) | `scripts/license_gate.py` `ALLOWED_WITH_EXCEPTIONS`, `_evaluate_with_clause` | `tests/deploy/test_sec_infra_012.py::test_sec_infra_012_permissive_expressions_and_workspace_allowlist_pass`, `test_sec_infra_012_closes_all_seven_copyleft_bypasses` |
| 4. Join `;` and Node arrays with `AND` | `scripts/license_gate.py` `tokenize_expression`, `evaluate_node_dependencies` | `tests/deploy/test_sec_infra_012.py::test_sec_infra_012_closes_all_seven_copyleft_bypasses` |
| 5. Require `entry.license` parity in `find_matching_entry` | `scripts/license_gate.py` `_normalize_license_for_match`, `find_matching_entry` | `tests/deploy/test_sec_infra_012.py::test_sec_infra_012_closes_all_seven_copyleft_bypasses`, `test_sec_infra_012_boundary_normalization_and_atom_extraction` |
| 6. Exact `WORKSPACE_PACKAGES` allowlist | `scripts/license_gate.py` `WORKSPACE_PACKAGES`, `is_workspace_package` | `tests/deploy/test_sec_infra_012.py::test_sec_infra_012_closes_all_seven_copyleft_bypasses`, `scripts/tests/test_license_gate.py` |
| 7. Raise `CollectorError` when `pnpm` missing | `scripts/license_gate.py` `collect_node_packages` | `tests/deploy/test_sec_infra_012.py::test_sec_infra_012_closes_all_seven_copyleft_bypasses` |

## Verification Metrics (`docs/qa/KAN-736/unit-test-results.txt` & `docs/qa/KAN-736/build-check.txt`)
- Required KAN-736 + Storage Contract Suite (`-W error`): **15 passed** (`tests/deploy/test_sec_infra_012.py` + `kanban/tests/contracts/test_storage_and_url_contracts.py`, 0 warnings).
- License Gate Full Regression + Coverage Suite (`-W error`): **40 passed** (`test_sec_infra_012.py` + `scripts/tests/test_license_gate.py`, `scripts/license_gate.py` **97%**, `tests/deploy/test_sec_infra_012.py` **100%**, combined **98%** statement+branch coverage, 0 warnings).
- Static Gates (`docs/qa/KAN-736/build-check.txt` / `docs/qa/KAN-736/build-or-typecheck.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_compose_networks`, and `python -m scripts.license_gate --node-json scripts/tests/fixtures/licenses/node_clean.json` all exited 0 (live `.venv` Python deps + clean Node fixture, since `node_modules` is absent in this isolated git worktree).
- `docs/qa/KAN-736/changed-files-manifest.txt`: verified via `sha256sum -c` (0 mismatches).
