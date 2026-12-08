# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Startup and runtime ephemeral-mount detector for cascading storage contracts.

Audits resolved stateful storage paths (STOR-01..STOR-08) against /tmp prefixes,
/proc/mounts filesystem types (tmpfs, ramfs, overlay), and anonymous Docker volumes.
Logs EPHEMERAL_STORAGE_WARNING [<CONTRACT_ID>] on startup outside test runs and exposes
warnings exclusively to SERVER_ADMIN principals on GET /api/v1/system/status.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from deploy.standalone.storage_probe import (
    ANON_DOCKER_VOLUME_REGEX,
    decode_octal_escapes,
)
from kanban.storage_contracts import (
    KEYRING_FILE_ENV_VARS,
    RUNNER_STATE_DIR_ENV_VARS,
    STORAGE_CONTRACTS,
    resolve_attachments_dir,
    resolve_backups_dir,
    resolve_data_dir,
    resolve_git_mirrors_dir,
    resolve_imports_dir,
    resolve_keyring_path,
    resolve_runner_state_dir,
)

if TYPE_CHECKING:
    from fastapi import FastAPI

    from kanban.settings import Settings

__all__ = [
    "EPHEMERAL_FSTYPES",
    "EphemeralStorageFinding",
    "audit_storage_persistence",
    "run_startup_storage_audit",
]

logger = logging.getLogger(__name__)

EPHEMERAL_FSTYPES: Final[frozenset[str]] = frozenset({"tmpfs", "ramfs", "overlay", "overlayfs"})
_MIN_MOUNT_COLS: Final[int] = 3
_MIN_MOUNTINFO_COLS: Final[int] = 5


@dataclass(frozen=True, slots=True)
class EphemeralStorageFinding:
    """Structured diagnostic describing a stateful contract backed by ephemeral storage."""

    contract_id: str
    name: str
    resolved_path: str
    mount_point: str
    fstype: str
    reason: str

    def format_warning(self) -> str:
        """Render standardized operator warning string prefixed with contract ID."""
        impact = STORAGE_CONTRACTS[self.contract_id].cascade_impact
        mount_desc = (
            f"mount='{self.mount_point}', fstype='{self.fstype}'"
            if self.mount_point
            else f"fstype='{self.fstype or 'unknown'}'"
        )
        return (
            f"EPHEMERAL_STORAGE_WARNING [{self.contract_id}] {self.name}: "
            f"path '{self.resolved_path}' resolves to {self.reason} ({mount_desc}). {impact}"
        )


def _is_tmp_path(path_str: str) -> bool:
    norm = path_str.rstrip("/")
    return norm in ("/tmp", "/var/tmp") or norm.startswith(("/tmp/", "/var/tmp/"))  # noqa: S108


def _is_mount_prefix(mount_point: str, target_path: str) -> bool:
    mp = mount_point.rstrip("/")
    tp = target_path.rstrip("/")
    if not mp:
        return True
    return tp == mp or tp.startswith(f"{mp}/")


def _find_best_mount(mounts_text: str, target_path: str) -> tuple[str, str] | None:
    best: tuple[str, str] | None = None
    for raw_line in mounts_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < _MIN_MOUNT_COLS:
            continue
        mp = decode_octal_escapes(parts[1])
        fstype = parts[2]
        if _is_mount_prefix(mp, target_path) and (best is None or len(mp) > len(best[0])):
            best = (mp, fstype)
    return best


def _is_anonymous_docker_mount(mountinfo_text: str, mount_point: str) -> bool:
    for raw_line in mountinfo_text.splitlines():
        parts = raw_line.strip().split()
        if len(parts) >= _MIN_MOUNTINFO_COLS:
            root_path = parts[3]
            mp = decode_octal_escapes(parts[4])
            if mp == mount_point and ANON_DOCKER_VOLUME_REGEX.search(root_path):
                return True
    return False


def _read_proc_file(path: Path) -> str:
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    except OSError:
        return ""
    return ""


def _safe_path_exists(path: Path) -> bool:
    """Return True if path exists and is stat-accessible; return False on EACCES/OSError."""
    try:
        return path.exists()
    except OSError:
        return False


def _collect_targets_to_audit(
    settings: Settings | None,
    *,
    include_runner: bool,
    check_host_fs: bool = True,
) -> list[tuple[str, Path]]:
    deployment_mode = getattr(settings, "deployment_mode", None) or os.environ.get(
        "KB_DEPLOYMENT_MODE",
        os.environ.get("KANBAN_DEPLOYMENT_MODE", "production"),
    )
    is_standalone = deployment_mode in ("standalone", "standalone_embedded_pg")

    data_dir = resolve_data_dir(settings=settings)
    attachments_dir = resolve_attachments_dir(settings=settings)
    git_mirrors_dir = resolve_git_mirrors_dir(settings=settings)
    backups_dir = resolve_backups_dir(settings=settings)
    imports_dir = resolve_imports_dir(settings=settings)
    keyring_path = resolve_keyring_path(settings=settings)
    runner_dir = resolve_runner_state_dir(settings=settings)

    targets: list[tuple[str, Path]] = []
    if is_standalone or _is_tmp_path(str(data_dir)):
        targets.append(("STOR-01", data_dir))

    targets.extend(
        [
            ("STOR-02", attachments_dir),
            ("STOR-03", git_mirrors_dir),
            ("STOR-04", backups_dir),
            ("STOR-05", imports_dir),
        ]
    )

    keyring_explicit = any(os.environ.get(k) for k in KEYRING_FILE_ENV_VARS)
    if (
        is_standalone
        or keyring_explicit
        or (check_host_fs and _safe_path_exists(keyring_path))
        or _is_tmp_path(str(keyring_path))
    ):
        targets.append(("STOR-06", keyring_path))

    runner_explicit = any(os.environ.get(k) for k in RUNNER_STATE_DIR_ENV_VARS)
    if include_runner or runner_explicit or _is_tmp_path(str(runner_dir)):
        targets.append(("STOR-08", runner_dir))

    return targets


def _normalize_target_path(target: Path) -> str:
    if _safe_path_exists(target):
        try:
            return str(target.resolve())
        except OSError:
            pass
    if _safe_path_exists(target.parent):
        try:
            return str(target.parent.resolve() / target.name)
        except OSError:
            pass
    return str(target)


def audit_storage_persistence(
    settings: Settings | None = None,
    *,
    mounts_text: str | None = None,
    mountinfo_text: str | None = None,
    include_runner: bool = False,
    force: bool = False,
) -> list[EphemeralStorageFinding]:
    """Inspect stateful storage contracts and return findings for /tmp, tmpfs, or overlay mounts.

    Outside force=True or explicit mounts_text injection, skips automatic host checks when
    PYTEST_CURRENT_TEST is active (unless KB_ENABLE_STORAGE_AUDIT_IN_TESTS=1 is set).
    """
    in_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST"))
    enabled_in_tests = os.environ.get("KB_ENABLE_STORAGE_AUDIT_IN_TESTS", "").lower() in (
        "1",
        "true",
        "yes",
    )
    if in_pytest and not force and mounts_text is None and not enabled_in_tests:
        return []

    effective_mounts = (
        mounts_text if mounts_text is not None else _read_proc_file(Path("/proc/mounts"))
    )
    effective_mountinfo = (
        mountinfo_text
        if mountinfo_text is not None
        else (_read_proc_file(Path("/proc/self/mountinfo")) if mounts_text is None else "")
    )

    findings: list[EphemeralStorageFinding] = []
    for contract_id, raw_path in _collect_targets_to_audit(
        settings,
        include_runner=include_runner,
        check_host_fs=(mounts_text is None),
    ):
        contract = STORAGE_CONTRACTS[contract_id]
        raw_str = str(raw_path)
        norm_str = _normalize_target_path(raw_path)
        best_mount = _find_best_mount(effective_mounts, norm_str) if effective_mounts else None
        mp = best_mount[0] if best_mount else ""
        fstype = best_mount[1] if best_mount else ""

        if _is_tmp_path(raw_str) or _is_tmp_path(norm_str):
            findings.append(
                EphemeralStorageFinding(
                    contract_id=contract_id,
                    name=contract.name,
                    resolved_path=norm_str,
                    mount_point=mp or "/tmp",  # noqa: S108
                    fstype=fstype or "tmpfs",
                    reason="ephemeral /tmp path",
                )
            )
            continue

        if fstype.lower() in EPHEMERAL_FSTYPES:
            findings.append(
                EphemeralStorageFinding(
                    contract_id=contract_id,
                    name=contract.name,
                    resolved_path=norm_str,
                    mount_point=mp,
                    fstype=fstype,
                    reason=f"ephemeral {fstype} filesystem",
                )
            )
            continue

        if (
            mp
            and effective_mountinfo
            and _is_anonymous_docker_mount(
                effective_mountinfo,
                mp,
            )
        ):
            findings.append(
                EphemeralStorageFinding(
                    contract_id=contract_id,
                    name=contract.name,
                    resolved_path=norm_str,
                    mount_point=mp,
                    fstype=fstype,
                    reason="anonymous Docker volume",
                )
            )

    return findings


def run_startup_storage_audit(
    app: FastAPI,
    *,
    mounts_text: str | None = None,
    mountinfo_text: str | None = None,
    force: bool = False,
) -> list[str]:
    """Execute startup storage persistence audit, log warnings, and store on app.state."""
    app_settings: Settings | None = getattr(app.state, "settings", None)
    findings = audit_storage_persistence(
        settings=app_settings,
        mounts_text=mounts_text,
        mountinfo_text=mountinfo_text,
        force=force,
    )
    warnings = [finding.format_warning() for finding in findings]
    app.state.ephemeral_storage_warnings = warnings
    for warning in warnings:
        logger.warning("%s", warning)
    return warnings
