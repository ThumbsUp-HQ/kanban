# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Release tag planning, deterministic artifact bundling, and GitHub Release publishing."""

from __future__ import annotations

import importlib

_TAG_EXPORTS: frozenset[str] = frozenset(
    {
        "DEFAULT_DOCKERHUB_NAMESPACE",
        "DEFAULT_REPOSITORY_NAME",
        "DOCKERFILE_STAGES",
        "SEMVER_TAG_RE",
        "ReleaseTagError",
        "ReleaseTagPlan",
        "SemVerTag",
        "list_existing_semver_tags",
        "parse_semver_tag",
        "strip_tag_ref_prefix",
    }
)
_PUBLISH_EXPORTS: frozenset[str] = frozenset(
    {
        "ALLOWED_GITHUB_API_HOSTS",
        "DEFAULT_GITHUB_OWNER",
        "DEFAULT_GITHUB_REPO",
        "ReleaseArtifacts",
        "ReleaseBundleError",
        "ReleasePublishError",
        "build_release_artifacts",
        "publish_release",
        "scrub_secrets",
        "validate_github_api_url",
    }
)

__all__ = [
    "ALLOWED_GITHUB_API_HOSTS",
    "DEFAULT_DOCKERHUB_NAMESPACE",
    "DEFAULT_GITHUB_OWNER",
    "DEFAULT_GITHUB_REPO",
    "DEFAULT_REPOSITORY_NAME",
    "DOCKERFILE_STAGES",
    "SEMVER_TAG_RE",
    "ReleaseArtifacts",
    "ReleaseBundleError",
    "ReleasePublishError",
    "ReleaseTagError",
    "ReleaseTagPlan",
    "SemVerTag",
    "build_release_artifacts",
    "list_existing_semver_tags",
    "parse_semver_tag",
    "publish_release",
    "scrub_secrets",
    "strip_tag_ref_prefix",
    "validate_github_api_url",
]


def __getattr__(name: str) -> object:
    """Lazily resolve package exports without eagerly loading CLI submodules for runpy."""
    if name in _TAG_EXPORTS:
        mod = importlib.import_module("scripts.release.compute_release_tags")
        return getattr(mod, name)
    if name in _PUBLISH_EXPORTS:
        mod = importlib.import_module("scripts.release.publish_github_release")
        return getattr(mod, name)
    msg = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(msg)
