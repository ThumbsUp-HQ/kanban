# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Repository mirror management and URL policy subsystem (KB-P5-19b, S14.2, S14.3)."""

from kanban.repos.mirror import (
    ExecGitCommandRunner,
    FakeGitCommandRunner,
    GitCommandRunner,
    GitResult,
    MirrorManager,
    MirrorPolicy,
    MirrorSizeLimitError,
    MirrorTimeoutError,
)
from kanban.repos.signature_verifier import (
    CommitSignatureVerifier,
    SignatureVerificationResult,
    verify_commit_signature,
    verify_tag_signature,
)
from kanban.repos.url_policy import (
    DNS_RESOLVE_TIMEOUT_SECONDS,
    RepoUrlRejectedError,
    ValidatedRemoteUrl,
    async_resolve_host_ips,
    async_validate_remote_url,
    classify_ip_address,
    is_ssh_remote_url,
    resolve_host_ips,
    validate_remote_url,
    validate_repo_credential,
)

__all__ = [
    "DNS_RESOLVE_TIMEOUT_SECONDS",
    "CommitSignatureVerifier",
    "ExecGitCommandRunner",
    "FakeGitCommandRunner",
    "GitCommandRunner",
    "GitResult",
    "MirrorManager",
    "MirrorPolicy",
    "MirrorSizeLimitError",
    "MirrorTimeoutError",
    "RepoUrlRejectedError",
    "SignatureVerificationResult",
    "ValidatedRemoteUrl",
    "async_resolve_host_ips",
    "async_validate_remote_url",
    "classify_ip_address",
    "is_ssh_remote_url",
    "resolve_host_ips",
    "validate_remote_url",
    "validate_repo_credential",
    "verify_commit_signature",
    "verify_tag_signature",
]
