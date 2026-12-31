# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-695 (SEC-INFRA-006).

Covers CWE-312 closure preventing Dockerfile image builds from copying
deploy/secrets/*.txt into runtime-slim, agent-runner, sandbox, or standalone
container image layers:
1. .dockerignore excludes deploy/secrets, deploy/secrets/**, and nested variants.
2. Dockerfile uses explicit allowlisted COPY paths under deploy/ (never deploy/).
3. Makefile image-check-no-secrets, safe compose-check cleanup, and Forgejo CI
   verify built images never contain /opt/kanban/deploy/secrets.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import yaml

from tests.deploy.test_dockerfile import parse_dockerfile_stages

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE_PATH = REPO_ROOT / "Dockerfile"
DOCKERIGNORE_PATH = REPO_ROOT / ".dockerignore"
MAKEFILE_PATH = REPO_ROOT / "Makefile"
CI_WORKFLOW_PATH = REPO_ROOT / ".forgejo" / "workflows" / "ci.yml"

REQUIRED_DOCKERIGNORE_SECRET_RULES = (
    ".env*",
    "*.pem",
    "*.key",
    "keyring.json",
    "deploy/secrets",
    "deploy/secrets/**",
    "**/deploy/secrets",
    "**/deploy/secrets/**",
)

ALLOWED_DEPLOY_COPY_TARGETS = frozenset(
    {
        "/opt/kanban/deploy/__init__.py",
        "/opt/kanban/deploy/standalone/",
        "/opt/kanban/deploy/seccomp/",
    }
)


def _load_dockerignore_patterns(path: Path = DOCKERIGNORE_PATH) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def _is_dockerignored(rel_path: str, patterns: list[str]) -> bool:
    """Match a POSIX relative path against .dockerignore glob rules."""
    normalized = rel_path.removeprefix("./").rstrip("/")
    parts = normalized.split("/")
    for pat in patterns:
        if pat.endswith("/**"):
            prefix = pat[:-3].removeprefix("**/")
            if pat.startswith("**/"):
                if any("/".join(parts[i:]).startswith(prefix + "/") for i in range(len(parts))):
                    return True
            elif normalized.startswith(prefix + "/"):
                return True
        elif (
            (
                pat.startswith("**/")
                and any(
                    fnmatch.fnmatch("/".join(parts[i:]), pat.removeprefix("**/"))
                    for i in range(len(parts))
                )
            )
            or fnmatch.fnmatch(normalized, pat)
            or ("/" not in pat and any(fnmatch.fnmatch(part, pat) for part in parts))
        ):
            return True
    return False


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_006_allowlisted_deploy_copies_and_runtime_artifacts() -> None:
    """Dockerfile copies required deploy subpaths with --chown=0:0 while preserving runtime."""
    df_text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    stages = {str(s["name"]): s for s in parse_dockerfile_stages(df_text)}
    slim = stages["runtime-slim"]

    deploy_copies = [
        body
        for inst, body in slim["instructions"]
        if inst == "COPY" and "/opt/kanban/deploy" in body
    ]
    assert len(deploy_copies) == len(ALLOWED_DEPLOY_COPY_TARGETS)

    seen_targets: set[str] = set()
    for body in deploy_copies:
        assert "--chown=0:0" in body, f"Missing --chown=0:0 on deploy COPY: {body}"
        target = body.split()[-1]
        seen_targets.add(target)
    assert seen_targets == ALLOWED_DEPLOY_COPY_TARGETS

    # Verify build context retains legitimate runtime files via .dockerignore matching
    patterns = _load_dockerignore_patterns()
    for needed_rel in (
        "deploy/__init__.py",
        "deploy/standalone/entrypoint.py",
        "deploy/standalone/keyring.py",
        "deploy/standalone/pg_config.py",
        "deploy/standalone/storage_probe.py",
        "deploy/seccomp/sandbox-profile.json",
    ):
        assert (REPO_ROOT / needed_rel).is_file(), f"Required deploy asset missing: {needed_rel}"
        assert not _is_dockerignored(needed_rel, patterns), (
            f"Legitimate runtime file erroneously excluded by .dockerignore: {needed_rel}"
        )

    # Verify Makefile & CI workflow retain image checks + non-secrets enforcement
    mk_text = MAKEFILE_PATH.read_text(encoding="utf-8")
    assert "image-check-no-secrets:" in mk_text
    assert "test ! -e /opt/kanban/deploy/secrets" in mk_text
    assert "image-slim:" in mk_text
    assert "image-standalone:" in mk_text

    ci_data = yaml.safe_load(CI_WORKFLOW_PATH.read_text(encoding="utf-8"))
    docker_build_steps = ci_data["jobs"]["docker-build"]["steps"]
    verify_cmds = " ".join(str(step.get("run", "")) for step in docker_build_steps)
    assert "test ! -e /opt/kanban/deploy/secrets" in verify_cmds


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-006 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_006_blocks_deploy_secrets_in_dockerignore_and_all_stages() -> None:
    """Block deploy/secrets/*.txt from Docker build context and all COPY/ADD layers."""
    patterns = _load_dockerignore_patterns()
    for rule in REQUIRED_DOCKERIGNORE_SECRET_RULES:
        assert rule in patterns or f"**/{rule}" in patterns, (
            f"Missing required .dockerignore rule: {rule}"
        )

    for secret_rel in (
        "deploy/secrets",
        "deploy/secrets/postgres_password.txt",
        "deploy/secrets/master_kek.txt",
        "deploy/secrets/nested/extra_secret.txt",
        "sub/deploy/secrets/postgres_password.txt",
        ".env.production",
        "keyring.json",
        "tls.key",
        "ca.pem",
    ):
        assert _is_dockerignored(secret_rel, patterns), (
            f"Secret path not excluded by .dockerignore: {secret_rel}"
        )

    stages = parse_dockerfile_stages(DOCKERFILE_PATH.read_text(encoding="utf-8"))
    broad_deploy_re = re.compile(r"(?:^|\s)\.?/?deploy/?\s+/opt/kanban/deploy/?(?:\s|$)")
    for stage in stages:
        for inst, body in stage["instructions"]:
            if inst in ("COPY", "ADD"):
                assert "deploy/secrets" not in body, (
                    f"Dockerfile stage {stage['name']} references deploy/secrets: {body}"
                )
                assert not broad_deploy_re.search(body), (
                    f"Dockerfile stage {stage['name']} performs broad COPY deploy/: {body}"
                )


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_006_downstream_stage_isolation_and_compose_check_parity() -> None:
    """Downstream stages inherit safe deploy layout and Makefile compose-check cleans temp files."""
    stages = parse_dockerfile_stages(DOCKERFILE_PATH.read_text(encoding="utf-8"))
    stage_map = {str(s["name"]): s for s in stages}

    for downstream in ("agent-runner", "sandbox", "standalone"):
        assert stage_map[downstream]["image"] == "runtime-slim"
        extra_copies = [
            body for inst, body in stage_map[downstream]["instructions"] if inst in ("COPY", "ADD")
        ]
        assert extra_copies == [], (
            f"Downstream stage {downstream} must not copy extra host paths: {extra_copies}"
        )

    mk_text = MAKEFILE_PATH.read_text(encoding="utf-8")
    assert "trap 'rm -rf \"$$staging\"' EXIT" in mk_text or "trap cleanup EXIT" in mk_text
    assert (
        'docker compose -f "$$staging/docker-compose.yml" --profile sandbox config --quiet'
        in mk_text
        or "docker compose -f docker-compose.yml --profile sandbox config --quiet" in mk_text
    )
    assert "uv run python -m scripts.check_compose_networks" in mk_text


# -----------------------------------------------------------------------------
# Case 4: Boundary Thresholds & Helper Coverage
# -----------------------------------------------------------------------------
def test_sec_infra_006_boundary_paths_and_dockerignore_edge_cases() -> None:
    """Verify exact path boundaries and prevent partial prefix false positives."""
    patterns = _load_dockerignore_patterns()
    assert _is_dockerignored("deploy/secrets_unrelated.txt", patterns) is False
    assert _is_dockerignored("deploy/seccomp/sandbox-profile.json", patterns) is False
    assert _is_dockerignored("deploy/README.md", patterns) is False
    assert _is_dockerignored("sub/deploy/secrets", patterns) is True
    assert _is_dockerignored("deploy/secrets/", patterns) is True
