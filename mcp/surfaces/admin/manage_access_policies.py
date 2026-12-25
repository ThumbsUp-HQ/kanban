# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""MCP Tool: manage_access_policies (KB-P4-09b / KB-LEMMA-SEC-05, S11.4, S3.4)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Final

from mcp.context import McpRequestContext, get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import encode_hierarchical_path, encode_path_segment
from mcp.registry import Surface, ToolSpec

if TYPE_CHECKING:
    from mcp.internal_client import KanbanApiClient

logger = logging.getLogger(__name__)

VALID_LODS: Final[tuple[str, ...]] = ("summary", "standard", "full")
MIN_DRT_SAMPLES: Final[int] = 16
MAX_DRT_SAMPLES: Final[int] = 2000
MIN_PERMUTATIONS: Final[int] = 1
MAX_PERMUTATIONS: Final[int] = 16
MAX_LEMMA_IDS: Final[int] = 64
MIN_RECEIPT_LIMIT: Final[int] = 1
MAX_RECEIPT_LIMIT: Final[int] = 50
DEFAULT_RECEIPT_LIMIT: Final[int] = 20
MIN_AAL2_LEVEL: Final[int] = 2
_ADMIN_API_KEY_KIND: Final[str] = "api_key"

MANAGE_ACCESS_POLICIES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "inspect",
                "grant",
                "revoke",
                "lemma_status",
                "verify_lemmas",
                "inspect_proof_receipts",
                "help",
            ],
            "description": (
                "Action to perform on object access policies or security lemma posture"
            ),
        },
        "object": {
            "type": "string",
            "description": "Target object reference (issue key, doc path, project key, or UUID)",
        },
        "principal": {
            "type": "string",
            "description": "Target principal (@handle, group name, agent slug, or UUID)",
        },
        "effect": {
            "type": "string",
            "enum": ["ALLOW", "DENY"],
            "description": "Policy grant or restriction effect",
        },
        "capabilities": {
            "type": "array",
            "items": {
                "type": "string",
                "enum": [
                    "VIEW",
                    "COMMENT",
                    "EDIT",
                    "TRANSITION",
                    "LINK",
                    "SHARE",
                    "ADMIN",
                    "DELETE",
                ],
            },
            "minItems": 1,
            "maxItems": 8,
            "description": "Capability permissions to grant",
        },
        "lod": {
            "type": "string",
            "enum": list(VALID_LODS),
            "default": "summary",
            "description": "Level of detail for YAML output (summary, standard, or full)",
        },
        "lemma_ids": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
            "maxItems": MAX_LEMMA_IDS,
            "description": "Optional subset of security lemma IDs for action='verify_lemmas'",
        },
        "drt_samples": {
            "type": "integer",
            "minimum": MIN_DRT_SAMPLES,
            "maximum": MAX_DRT_SAMPLES,
            "description": "Differential random testing samples per lemma (16..2000)",
        },
        "complexity_permutations": {
            "type": "integer",
            "minimum": MIN_PERMUTATIONS,
            "maximum": MAX_PERMUTATIONS,
            "description": "ROBDD variable ordering permutations per lemma (1..16)",
        },
        "include_rls": {
            "type": "boolean",
            "default": True,
            "description": "Include PostgreSQL pg_catalog RLS equivalence verification",
        },
        "include_smt2": {
            "type": "boolean",
            "default": False,
            "description": "Include SMT-LIB2 QF_BV bundle in full verification output",
        },
        "limit": {
            "type": "integer",
            "minimum": MIN_RECEIPT_LIMIT,
            "maximum": MAX_RECEIPT_LIMIT,
            "default": DEFAULT_RECEIPT_LIMIT,
            "description": "Maximum proof receipts to return for action='inspect_proof_receipts'",
        },
    },
    "required": ["action"],
}


def create_manage_access_policies_tool() -> ToolSpec:
    """Construct ToolSpec for manage_access_policies."""
    return ToolSpec(
        name="manage_access_policies",
        description=(
            "Inspect an object's access_manifest, grant or revoke ALLOW/DENY capability entries, "
            "and inspect or verify formal security lemmas and proof receipts."
        ),
        input_schema=MANAGE_ACCESS_POLICIES_SCHEMA,
        surface=Surface.ADMIN,
        handler=manage_access_policies_tool,
    )


READ_ACTIONS: Final[frozenset[str]] = frozenset(
    {"inspect", "lemma_status", "inspect_proof_receipts", "help"}
)
WRITE_ACTIONS: Final[frozenset[str]] = frozenset({"grant", "revoke", "verify_lemmas"})
OBJECT_REQUIRED_ACTIONS: Final[frozenset[str]] = frozenset({"inspect", "grant", "revoke"})


def _assert_scope(required_scope: str) -> None:
    """Verify caller holds required admin scope."""
    ctx = get_current_mcp_context()
    if ctx is None or ctx.caller_scopes is None:
        return
    satisfiers = (
        {"admin:read", "admin:write", "admin:destructive"}
        if required_scope == "admin:read"
        else {"admin:write", "admin:destructive"}
    )
    if not satisfiers.intersection(ctx.caller_scopes):
        raise KbMcpError(
            code=McpErrorCode.INSUFFICIENT_SCOPE,
            message=f"Caller lacks required scope '{required_scope}'",
        )


def _validate_lod(raw_lod: object) -> str:
    """Validate and normalize level-of-detail parameter."""
    if raw_lod is None:
        return "summary"
    if not isinstance(raw_lod, str) or raw_lod.strip() not in VALID_LODS:
        raise KbMcpError(
            code=McpErrorCode.VALIDATION_FAILED,
            message=f"Invalid lod: '{raw_lod}'",
            field="lod",
            valid_options=list(VALID_LODS),
        )
    return raw_lod.strip()


def _validate_bounded_int(
    raw_val: object,
    *,
    field: str,
    minimum: int,
    maximum: int,
) -> int:
    """Validate integer argument strictly within [minimum, maximum] rejecting booleans."""
    if isinstance(raw_val, bool) or not isinstance(raw_val, int):
        raise KbMcpError(
            code=McpErrorCode.VALIDATION_FAILED,
            message=f"{field} must be an integer between {minimum} and {maximum}",
            field=field,
        )
    if not (minimum <= raw_val <= maximum):
        raise KbMcpError(
            code=McpErrorCode.VALIDATION_FAILED,
            message=f"{field} must be between {minimum} and {maximum} (got {raw_val})",
            field=field,
        )
    return raw_val


def _format_caps_summary(caps: list[str]) -> str:
    """Format list of capability names into compact summary."""
    if "ADMIN" in caps:
        return "ADMIN"
    if "EDIT" in caps:
        return "EDIT"
    if "COMMENT" in caps:
        return "COMMENT"
    if "VIEW" in caps:
        return "VIEW"
    return ", ".join(caps) if caps else "NONE"


def _project_manifest_proof_receipt(
    proof_receipt: object,
    *,
    lod: str,
) -> dict[str, Any] | None:
    """Project AccessManifest.proof_receipt into a compact LOD-appropriate mapping."""
    if not isinstance(proof_receipt, dict):
        return None
    spec_sha = str(proof_receipt.get("spec_tree_sha256") or "")
    if lod == "summary":
        # 4 scalar keys render on 1 inline flow line in InlineSafeDumper.
        return {
            "theorem_id": proof_receipt.get("theorem_id"),
            "verdict": proof_receipt.get("verdict"),
            "delegation_depth": proof_receipt.get("delegation_depth", 0),
            "spec_tree_sha256": spec_sha[:12],
        }
    if lod == "standard":
        out: dict[str, Any] = {
            "receipt_id": proof_receipt.get("receipt_id"),
            "receipt_sha256": proof_receipt.get("receipt_sha256"),
            "theorem_id": proof_receipt.get("theorem_id"),
            "verdict": proof_receipt.get("verdict"),
            "delegation_depth": proof_receipt.get("delegation_depth", 0),
            "spec_tree_sha256": spec_sha,
            "discharged_lemmas": list(proof_receipt.get("discharged_lemmas") or []),
        }
        if proof_receipt.get("complete_sharing_verified") is not None:
            out["complete_sharing_verified"] = bool(proof_receipt["complete_sharing_verified"])
        if proof_receipt.get("public_share_active") is not None:
            out["public_share_active"] = bool(proof_receipt["public_share_active"])
        return out
    return dict(proof_receipt)


def _project_user_entries(users_raw: object, *, lod: str) -> list[dict[str, Any]]:
    """Project manifest user entries according to summary or standard LOD."""
    if not isinstance(users_raw, list):
        return []
    entries: list[dict[str, Any]] = []
    for u in users_raw:
        if not isinstance(u, dict):
            continue
        who = u.get("handle") or u.get("display_name")
        caps = list(u.get("capabilities", []))
        if lod == "summary":
            entries.append({"who": who, "caps": _format_caps_summary(caps)})
        else:
            entries.append(
                {"who": who, "grant_source": u.get("grant_source"), "capabilities": caps}
            )
    return entries


def _project_group_and_agent_entries(
    manifest: dict[str, Any],
    *,
    lod: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Project manifest group and agent arrays according to summary or standard LOD."""
    groups_list = [
        (
            {
                "who": g.get("name"),
                "members": g.get("member_count", 0),
                "caps": _format_caps_summary(g.get("capabilities", [])),
            }
            if lod == "summary"
            else {
                "who": g.get("name"),
                "members": g.get("member_count", 0),
                "capabilities": list(g.get("capabilities", [])),
            }
        )
        for g in manifest.get("groups", [])
        if isinstance(g, dict)
    ]
    agents_list = [
        (
            {
                "who": a.get("display_name"),
                "caps": _format_caps_summary(a.get("capabilities", [])),
            }
            if lod == "summary"
            else {
                "who": a.get("display_name"),
                "capabilities": list(a.get("capabilities", [])),
            }
        )
        for a in manifest.get("agents", [])
        if isinstance(a, dict)
    ]
    return groups_list, agents_list


def _format_inspect_summary(
    object_ref: str,
    manifest: dict[str, Any],
    *,
    lod: str = "summary",
) -> dict[str, Any]:
    """Format AccessManifest dictionary into Spec S11.4 summary/standard/full YAML."""
    if lod == "full":
        return {"object": object_ref, **manifest}

    inherited = manifest.get("inherited_scope") or {}
    inherited_proj = inherited.get("project_key")
    inherited_label = inherited.get("scope_label") or (
        f"Project: {inherited_proj}" if inherited_proj else "Workspace"
    )
    users_list = _project_user_entries(manifest.get("users"), lod=lod)
    groups_list, agents_list = _project_group_and_agent_entries(manifest, lod=lod)
    restricted_list = [
        {"who": d.get("display_name"), "effect": "DENY"}
        for d in manifest.get("deny_overrides", [])
        if isinstance(d, dict)
    ]

    out: dict[str, Any] = {"object": object_ref, "inherited_scope": inherited_label}
    if lod == "standard":
        if manifest.get("pill_label"):
            out["pill_label"] = manifest["pill_label"]
        if manifest.get("caller_capabilities"):
            out["caller_capabilities"] = list(manifest["caller_capabilities"])
    out.update(
        {
            section_key: items
            for section_key, items in (
                ("users", users_list),
                ("groups", groups_list),
                ("agents", agents_list),
                ("restricted", restricted_list),
            )
            if items
        }
    )

    redacted = manifest.get("redacted_entries") or []
    if isinstance(redacted, list) and redacted:
        first_r = redacted[0]
        out["external"] = (
            first_r.get("label") if isinstance(first_r, dict) else "1 External Collaborator"
        )

    projected_receipt = _project_manifest_proof_receipt(manifest.get("proof_receipt"), lod=lod)
    if projected_receipt is not None:
        out["proof_receipt"] = projected_receipt
    return out


def _project_rls_summary(rls_raw: object, *, lod: str) -> dict[str, Any]:
    """Project rls_equivalence_summary across summary, standard, and full LODs."""
    if not isinstance(rls_raw, dict):
        return {"executed": False}
    if lod == "full":
        return dict(rls_raw)
    executed = bool(rls_raw.get("executed", False))
    if not executed:
        return {"executed": False}
    compact: dict[str, Any] = {
        "executed": True,
        "overall_verdict": rls_raw.get("overall_verdict"),
        "all_proven": bool(rls_raw.get("all_proven", False)),
        "violation_count": int(rls_raw.get("violation_count", 0)),
    }
    if lod == "standard":
        if rls_raw.get("redacted"):
            compact["redacted"] = True
        if isinstance(rls_raw.get("counts"), dict):
            compact["counts"] = dict(rls_raw["counts"])
        if rls_raw.get("violations"):
            compact["violations"] = list(rls_raw["violations"])
    return compact


def _project_standard_lemma_node(node: dict[str, Any]) -> dict[str, Any]:
    """Project a single LemmaNodeOut into compact standard LOD."""
    verdict = str(node.get("verdict") or "")
    entry: dict[str, Any] = {
        "lemma_id": node.get("lemma_id"),
        "tier": node.get("tier"),
        "domain": node.get("domain"),
        "verdict": verdict,
    }
    if verdict != "PROVEN":
        if node.get("stale_reasons"):
            entry["stale_reasons"] = list(node["stale_reasons"])
        if node.get("counterexample") is not None:
            entry["counterexample"] = node["counterexample"]
        if node.get("counterexample_redacted"):
            entry["counterexample_redacted"] = True
    return entry


def _project_lemma_nodes(
    raw_lemmas: object,
    *,
    lod: str,
    requested_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Filter and project LemmaNodeOut entries according to LOD."""
    if not isinstance(raw_lemmas, list):
        return []
    nodes = [n for n in raw_lemmas if isinstance(n, dict)]
    if lod == "full":
        return [dict(n) for n in nodes]
    if lod == "standard":
        return [_project_standard_lemma_node(n) for n in nodes]

    projected_summary: list[dict[str, Any]] = []
    for n in nodes:
        lid = str(n.get("lemma_id") or "")
        verdict = str(n.get("verdict") or "")
        tier = str(n.get("tier") or "")
        if (
            tier == "theorem"
            or verdict != "PROVEN"
            or (requested_ids is not None and lid in requested_ids)
        ):
            projected_summary.append({"lemma_id": lid, "tier": tier, "verdict": verdict})
    return projected_summary


def _format_lemma_report(
    report: dict[str, Any],
    *,
    lod: str,
    requested_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Project kb-lemma-report/v1 response into token-lean InlineSafeDumper YAML."""
    raw_receipt = report.get("receipt")
    receipt_sha256 = (
        raw_receipt.get("receipt_sha256") if isinstance(raw_receipt, dict) else None
    ) or report.get("receipt_sha256")

    if lod == "full":
        full_out = dict(report)
        if receipt_sha256:
            full_out["receipt_sha256"] = receipt_sha256
        return full_out

    summary_raw = report.get("summary")
    summary_dict = summary_raw if isinstance(summary_raw, dict) else {}
    total = int(summary_dict.get("total_lemmas", 0))
    proven = int(summary_dict.get("proven_count", 0))
    counts = {
        "total": total,
        "proven": proven,
        "failed": max(0, total - proven),
        "canaries_killed": int(summary_dict.get("canaries_killed", 0)),
    }
    raw_by_tier = summary_dict.get("by_tier")
    by_tier = dict(raw_by_tier) if isinstance(raw_by_tier, dict) else {}
    drt_block = {
        "executed": bool(summary_dict.get("drt_executed", False)),
        "oracles": int(summary_dict.get("drt_oracles_checked", 0)),
        "samples": int(summary_dict.get("drt_samples_total", 0)),
        "mismatches": int(summary_dict.get("drt_mismatches_count", 0)),
    }

    out: dict[str, Any] = {
        "all_proven": bool(report.get("all_proven", False)),
        "verification_mode": report.get("verification_mode", "cached"),
        "spec_tree_sha256": report.get("spec_tree_sha256"),
    }
    if receipt_sha256:
        out["receipt_sha256"] = receipt_sha256
    if isinstance(raw_receipt, dict):
        if lod == "summary":
            out["receipt"] = {
                "receipt_id": raw_receipt.get("receipt_id"),
                "theorem_id": raw_receipt.get("theorem_id"),
                "verdict": raw_receipt.get("verdict"),
                "duration_us": raw_receipt.get("duration_us", 0),
            }
        else:
            out["receipt"] = {
                "receipt_id": raw_receipt.get("receipt_id"),
                "theorem_id": raw_receipt.get("theorem_id"),
                "verdict": raw_receipt.get("verdict"),
                "delegation_depth": raw_receipt.get("delegation_depth", 0),
                "duration_us": raw_receipt.get("duration_us", 0),
                "failed_lemma": raw_receipt.get("failed_lemma"),
                "discharged_lemmas": list(raw_receipt.get("discharged_lemmas") or []),
            }

    if lod == "standard":
        out["reflected_constants_sha256"] = report.get("reflected_constants_sha256")
        out["verified_at"] = report.get("verified_at")
        out["total_duration_ms"] = report.get("total_duration_ms")
        out["caller_can_reverify"] = bool(report.get("caller_can_reverify", False))
        if isinstance(summary_dict.get("by_domain"), dict):
            out["by_domain"] = dict(summary_dict["by_domain"])

    out["counts"] = counts
    if by_tier:
        out["by_tier"] = by_tier
    out["drt"] = drt_block
    out["rls_equivalence_summary"] = _project_rls_summary(
        report.get("rls_equivalence_summary"),
        lod=lod,
    )
    out["lemmas"] = _project_lemma_nodes(
        report.get("lemmas"),
        lod=lod,
        requested_ids=requested_ids,
    )
    return out


def _format_proof_receipts(payload: dict[str, Any], *, lod: str) -> dict[str, Any]:
    """Project kb-lemma-receipts/v1 ledger payload across summary, standard, and full LODs."""
    if lod == "full":
        return dict(payload)

    raw_items = payload.get("items")
    items = [it for it in raw_items if isinstance(it, dict)] if isinstance(raw_items, list) else []
    projected: list[dict[str, Any]] = []
    for item in items:
        rec_raw = item.get("receipt")
        rec = rec_raw if isinstance(rec_raw, dict) else {}
        target = (
            item.get("canonical_key")
            or item.get("object_type")
            or (str(rec.get("object_id")) if rec.get("object_id") else "workspace")
        )
        integrity_ok = bool(item.get("integrity_verified", False))
        sha_full = str(rec.get("receipt_sha256") or "")
        if lod == "summary":
            if integrity_ok:
                projected.append(
                    {
                        "event_type": item.get("event_type"),
                        "verdict": rec.get("verdict"),
                        "target": target,
                        "receipt_sha12": sha_full[:12],
                    }
                )
            else:
                projected.append(
                    {
                        "event_type": item.get("event_type"),
                        "verdict": rec.get("verdict") or "UNVERIFIED",
                        "integrity_verified": False,
                        "receipt_sha12": sha_full[:12],
                    }
                )
        else:
            projected.append(
                {
                    "activity_id": item.get("activity_id"),
                    "created_at": item.get("created_at"),
                    "event_type": item.get("event_type"),
                    "actor": item.get("actor_display_name"),
                    "target": target,
                    "integrity_verified": integrity_ok,
                    "theorem_id": rec.get("theorem_id"),
                    "verdict": rec.get("verdict"),
                    "failed_lemma": rec.get("failed_lemma"),
                    "delegation_depth": rec.get("delegation_depth", 0),
                    "spec_tree_sha256": str(rec.get("spec_tree_sha256") or "")[:12],
                    "receipt_sha256": sha_full,
                }
            )
    return {
        "count": int(payload.get("count", len(projected))),
        "receipts": projected,
    }


def _build_verify_lemmas_payload(
    arguments: dict[str, Any],
) -> tuple[dict[str, Any], set[str] | None]:
    """Validate and construct POST /api/v1/admin/security/lemmas/verify body."""
    body: dict[str, Any] = {}
    requested_ids: set[str] | None = None

    raw_ids = arguments.get("lemma_ids")
    if raw_ids is not None:
        if (
            not isinstance(raw_ids, list)
            or not (1 <= len(raw_ids) <= MAX_LEMMA_IDS)
            or any(not isinstance(item, str) or not item.strip() for item in raw_ids)
        ):
            raise KbMcpError(
                code=McpErrorCode.VALIDATION_FAILED,
                message=(
                    f"lemma_ids must be a list of 1..{MAX_LEMMA_IDS} non-empty lemma ID strings"
                ),
                field="lemma_ids",
            )
        cleaned_ids = [item.strip() for item in raw_ids]
        body["lemma_ids"] = cleaned_ids
        requested_ids = set(cleaned_ids)

    raw_drt = arguments.get("drt_samples")
    if raw_drt is not None:
        body["drt_samples_per_lemma"] = _validate_bounded_int(
            raw_drt,
            field="drt_samples",
            minimum=MIN_DRT_SAMPLES,
            maximum=MAX_DRT_SAMPLES,
        )

    raw_perms = arguments.get("complexity_permutations")
    if raw_perms is not None:
        body["complexity_permutations"] = _validate_bounded_int(
            raw_perms,
            field="complexity_permutations",
            minimum=MIN_PERMUTATIONS,
            maximum=MAX_PERMUTATIONS,
        )

    for bool_key in ("include_rls", "include_smt2"):
        raw_bool = arguments.get(bool_key)
        if raw_bool is not None:
            if not isinstance(raw_bool, bool):
                raise KbMcpError(
                    code=McpErrorCode.VALIDATION_FAILED,
                    message=f"{bool_key} must be a boolean",
                    field=bool_key,
                )
            body[bool_key] = raw_bool

    return body, requested_ids


def _encode_inspect_object_ref(object_ref: object) -> str:
    """Encode an ACL inspect target as either hierarchical path or single segment."""
    obj_str = str(object_ref).strip()
    if "/" in obj_str:
        if obj_str.startswith("//"):
            raise KbMcpError(
                code=McpErrorCode.VALIDATION_FAILED,
                message="Invalid object: empty or traversal path segment is forbidden",
                field="object",
            )
        return encode_hierarchical_path(obj_str.removeprefix("/"), field_name="object")
    return encode_path_segment(obj_str, field_name="object", allow_slash=False)


async def _handle_lemma_actions(
    action: str,
    arguments: dict[str, Any],
    client: KanbanApiClient,
    ctx: McpRequestContext,
    lod: str,
) -> dict[str, Any]:
    """Dispatch lemma_status, verify_lemmas, and inspect_proof_receipts via KanbanApiClient."""
    if action == "lemma_status":
        report = await client.request(
            "GET",
            "/api/v1/admin/security/lemmas",
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
        if not isinstance(report, dict):
            return {"all_proven": False}
        return _format_lemma_report(report, lod=lod)

    if action == "verify_lemmas":
        raw_subject_token = (ctx.subject_token or "").strip()
        if (
            ctx.surface != Surface.ADMIN
            or ctx.aal_level < MIN_AAL2_LEVEL
            or (ctx.token_kind is not None and ctx.token_kind != _ADMIN_API_KEY_KIND)
            or not raw_subject_token.startswith("kb_adm_")
        ):
            raise KbMcpError(
                code=McpErrorCode.AAL2_REQUIRED,
                message=(
                    "Action 'verify_lemmas' requires fresh AAL2 authentication and a verified "
                    "admin-surface kb_adm_* credential."
                ),
                fix_hint=(
                    "Re-authenticate with AAL2 (Passkey or TOTP) or use action='lemma_status' "
                    "to read the cached proof report."
                ),
                cli_example=(
                    "kanban-cli-admin manage_access_policies --action=lemma_status --lod=summary"
                ),
                valid_options=["lemma_status", "inspect_proof_receipts", "inspect"],
            )
        verify_body, requested_ids = _build_verify_lemmas_payload(arguments)
        report = await client.request(
            "POST",
            "/api/v1/admin/security/lemmas/verify",
            json_data=verify_body,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
        if not isinstance(report, dict):
            return {"all_proven": False}
        return _format_lemma_report(report, lod=lod, requested_ids=requested_ids)

    raw_limit = arguments.get("limit")
    limit = (
        DEFAULT_RECEIPT_LIMIT
        if raw_limit is None
        else _validate_bounded_int(
            raw_limit,
            field="limit",
            minimum=MIN_RECEIPT_LIMIT,
            maximum=MAX_RECEIPT_LIMIT,
        )
    )
    receipts_data = await client.request(
        "GET",
        "/api/v1/admin/security/lemmas/receipts",
        params={"limit": limit},
        subject_token=ctx.subject_token,
        mcp_session_id=ctx.session_id,
    )
    if not isinstance(receipts_data, dict):
        return {"count": 0, "receipts": []}
    return _format_proof_receipts(receipts_data, lod=lod)


async def _handle_object_acl_actions(
    action: str,
    arguments: dict[str, Any],
    client: KanbanApiClient,
    ctx: McpRequestContext,
    lod: str,
) -> dict[str, Any]:
    """Dispatch object-targeted inspect, grant, and revoke actions."""
    object_ref = arguments.get("object")
    if not object_ref or not isinstance(object_ref, str) or not object_ref.strip():
        raise KbMcpError(
            code=McpErrorCode.VALIDATION_FAILED,
            message="object is required",
            field="object",
            hint="Provide object identifier, issue key, or UUID",
        )

    if action == "inspect":
        encoded_object_ref = _encode_inspect_object_ref(object_ref)
        manifest_data = await client.request(
            "GET",
            f"/api/v1/admin/acl-entries/{encoded_object_ref}/manifest",
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
        if not isinstance(manifest_data, dict):
            return {"object": object_ref}
        return _format_inspect_summary(object_ref, manifest_data, lod=lod)

    principal_ref = arguments.get("principal")
    if not principal_ref or not isinstance(principal_ref, str) or not principal_ref.strip():
        raise KbMcpError(
            code=McpErrorCode.VALIDATION_FAILED,
            message=f"principal is required for action='{action}'",
            field="principal",
        )
    effect = arguments.get("effect", "ALLOW")

    if action == "grant":
        capabilities = arguments.get("capabilities")
        if not capabilities or not isinstance(capabilities, list):
            raise KbMcpError(
                code=McpErrorCode.VALIDATION_FAILED,
                message="capabilities array is required for grant (min 1, max 8 items)",
                field="capabilities",
            )
        res = await client.request(
            "POST",
            "/api/v1/admin/acl-entries",
            json_data={
                "object_id": object_ref.strip(),
                "principal_id": principal_ref.strip(),
                "effect": effect,
                "capabilities": capabilities,
            },
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
        res_dict = res if isinstance(res, dict) else {}
        return {
            "status": "granted",
            "object": object_ref,
            "principal": principal_ref,
            "effect": effect,
            "capabilities": res_dict.get("capabilities", capabilities),
            "effective_capabilities": res_dict.get("effective_capabilities", []),
        }

    res = await client.request(
        "DELETE",
        "/api/v1/admin/acl-entries",
        json_data={
            "object_id": object_ref.strip(),
            "principal_id": principal_ref.strip(),
            "effect": effect,
        },
        subject_token=ctx.subject_token,
        mcp_session_id=ctx.session_id,
    )
    res_dict = res if isinstance(res, dict) else {}
    return {
        "status": "revoked",
        "object": object_ref,
        "principal": principal_ref,
        "effect": effect,
        "effective_capabilities": res_dict.get("effective_capabilities", []),
    }


async def manage_access_policies_tool(
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Inspect access manifest, manage ALLOW/DENY ACLs, and audit formal security lemmas."""
    raw_action = arguments.get("action")
    if not raw_action or not isinstance(raw_action, str) or not raw_action.strip():
        raise KbMcpError(
            code=McpErrorCode.VALIDATION_FAILED,
            message="action is required",
            field="action",
            hint=(
                "Specify action='inspect', 'grant', 'revoke', 'lemma_status', "
                "'verify_lemmas', 'inspect_proof_receipts', or 'help'"
            ),
        )

    action = raw_action.strip()

    if action in READ_ACTIONS:
        _assert_scope("admin:read")
    elif action in WRITE_ACTIONS:
        _assert_scope("admin:write")
    else:
        supported = sorted(READ_ACTIONS | WRITE_ACTIONS)
        raise KbMcpError(
            code=McpErrorCode.VALIDATION_FAILED,
            message=f"Unknown action: '{action}'",
            field="action",
            valid_options=supported,
            hint=f"Supported actions: {supported}",
        )

    ctx = get_current_mcp_context()
    if ctx is None or ctx.client is None:
        raise KbMcpError(
            code=McpErrorCode.INTERNAL,
            message="MCP internal client context is unavailable",
        )

    if action == "help":
        return await build_help(
            "manage_access_policies",
            client=ctx.client,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )

    lod = _validate_lod(arguments.get("lod"))
    if action in OBJECT_REQUIRED_ACTIONS:
        return await _handle_object_acl_actions(action, arguments, ctx.client, ctx, lod)
    return await _handle_lemma_actions(action, arguments, ctx.client, ctx, lod)
