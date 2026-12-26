"""Canonical API v1 router mounting all modular sub-routers."""

from __future__ import annotations

from fastapi import APIRouter

from kanban.achievements.evaluator import register_achievement_listener
from kanban.api.internal.gate_worker import router as internal_gate_worker_router
from kanban.api.internal.mcp_introspect import mcp_introspect_router
from kanban.api.v1.achievements import router as achievements_router
from kanban.api.v1.activity import router as activity_router
from kanban.api.v1.admin.acl import router as admin_acl_router
from kanban.api.v1.admin.ai_providers import (
    router as admin_ai_router,
)
from kanban.api.v1.admin.ai_providers import (
    workspace_router as workspace_ai_router,
)
from kanban.api.v1.admin.audit_shred import router as admin_audit_shred_router
from kanban.api.v1.admin.auth_cards import router as admin_auth_cards_router
from kanban.api.v1.admin.default_workflow_hooks import (
    router as admin_default_workflow_hooks_router,
)
from kanban.api.v1.admin.default_workflow_hooks import (
    workspace_router as workspace_default_workflow_hooks_router,
)
from kanban.api.v1.admin.destructive import router as admin_destructive_router
from kanban.api.v1.admin.diagnostics import router as admin_diagnostics_router
from kanban.api.v1.admin.exports import router as admin_exports_router
from kanban.api.v1.admin.imports import router as admin_imports_router
from kanban.api.v1.admin.lemmas import router as admin_lemmas_router
from kanban.api.v1.admin.link_auditor import router as admin_link_auditor_router
from kanban.api.v1.admin.mcp_keys import router as admin_mcp_keys_router
from kanban.api.v1.admin.principals import router as admin_principals_router
from kanban.api.v1.admin.project_blueprint import (
    router as admin_project_blueprint_router,
)
from kanban.api.v1.admin.rbac import router as admin_rbac_router
from kanban.api.v1.admin.system_settings import (
    router as admin_system_settings_router,
)
from kanban.api.v1.admin.webhooks import router as admin_webhooks_router
from kanban.api.v1.admin.workspace_settings import (
    router as admin_workspace_settings_router,
)
from kanban.api.v1.agent_definitions import router as agent_definitions_router
from kanban.api.v1.assignees import router as assignees_router
from kanban.api.v1.attachments import router as attachments_router
from kanban.api.v1.auth_cards_public import router as auth_cards_public_router
from kanban.api.v1.auth_identities import router as auth_identities_router
from kanban.api.v1.auth_ldap import auth_ldap_router
from kanban.api.v1.auth_local import router as auth_local_router
from kanban.api.v1.auth_mcp_keys import router as auth_mcp_keys_router
from kanban.api.v1.auth_mfa import router as auth_mfa_router
from kanban.api.v1.auth_oidc import router as auth_oidc_router
from kanban.api.v1.auth_session import router as auth_session_router
from kanban.api.v1.auth_setup import router as auth_setup_router
from kanban.api.v1.auth_webauthn import router as auth_webauthn_router
from kanban.api.v1.comments import router as comments_router
from kanban.api.v1.custom_field_approvals import (
    router as custom_field_approvals_router,
)
from kanban.api.v1.custom_field_execution import (
    router as custom_field_execution_router,
)
from kanban.api.v1.custom_fields import router as custom_fields_router
from kanban.api.v1.cycles import router as cycles_router
from kanban.api.v1.docs import router as docs_router
from kanban.api.v1.flow_metrics import router as flow_metrics_router
from kanban.api.v1.health import router as health_router
from kanban.api.v1.issue_archive import router as archive_router
from kanban.api.v1.issue_copy import router as issue_copy_router
from kanban.api.v1.issue_csv import router as issue_csv_router
from kanban.api.v1.issue_delete import router as issue_delete_router
from kanban.api.v1.issue_move import router as issue_move_router
from kanban.api.v1.issue_provenance import router as issue_provenance_router
from kanban.api.v1.issue_trees import router as issue_trees_router
from kanban.api.v1.issue_workflow import router as issue_workflow_router
from kanban.api.v1.issue_workpad import router as issue_workpad_router
from kanban.api.v1.issues import router as issues_router
from kanban.api.v1.links import router as links_router
from kanban.api.v1.mcp_keys import router as mcp_keys_router
from kanban.api.v1.media_proxy import router as media_proxy_router
from kanban.api.v1.modules import router as modules_router
from kanban.api.v1.notifications import router as notifications_router
from kanban.api.v1.oauth import oauth_v1_router
from kanban.api.v1.objects_access import router as objects_access_router
from kanban.api.v1.project_config import router as project_config_router
from kanban.api.v1.projects import router as projects_router
from kanban.api.v1.public_shares import router as public_shares_router
from kanban.api.v1.remote_runners import (
    router as remote_runners_router,
)
from kanban.api.v1.repo_bindings import router as repo_bindings_router
from kanban.api.v1.reports import router as reports_router
from kanban.api.v1.resolve import router as resolve_router
from kanban.api.v1.search import router as search_router
from kanban.api.v1.stickies import router as stickies_router
from kanban.api.v1.sticky_promo_ai import router as sticky_promo_ai_router
from kanban.api.v1.subscriptions import router as subscriptions_router
from kanban.api.v1.system import router as system_router
from kanban.api.v1.system_status import (
    admin_standalone_router,
)
from kanban.api.v1.system_status import (
    system_router as system_status_router,
)
from kanban.api.v1.telemetry_metrics import router as telemetry_metrics_router
from kanban.api.v1.transitions import router as transitions_router
from kanban.api.v1.user_settings import router as user_settings_router
from kanban.api.v1.views import router as views_router
from kanban.api.v1.webhooks_scm import router as webhooks_scm_router
from kanban.api.v1.workflow_hooks import router as workflow_hooks_router
from kanban.api.v1.workspaces import router as workspaces_router


def build_v1_router() -> APIRouter:  # noqa: PLR0915
    """Build and compose the canonical v1 API router tree."""
    v1 = APIRouter()
    v1.include_router(health_router)
    v1.include_router(media_proxy_router)
    v1.include_router(objects_access_router)
    v1.include_router(projects_router)
    v1.include_router(public_shares_router)
    v1.include_router(project_config_router)
    v1.include_router(modules_router)
    v1.include_router(issues_router)
    v1.include_router(issue_trees_router)
    v1.include_router(issue_workflow_router)
    v1.include_router(issue_csv_router)
    v1.include_router(issue_workpad_router)
    v1.include_router(transitions_router)
    v1.include_router(workflow_hooks_router)
    v1.include_router(issue_copy_router)
    v1.include_router(assignees_router)
    v1.include_router(links_router)
    v1.include_router(issue_move_router)
    v1.include_router(issue_provenance_router)
    v1.include_router(resolve_router)
    v1.include_router(comments_router)
    v1.include_router(activity_router)
    v1.include_router(auth_session_router)
    v1.include_router(auth_identities_router)
    v1.include_router(auth_local_router)
    v1.include_router(auth_mcp_keys_router)
    v1.include_router(mcp_keys_router)
    v1.include_router(auth_oidc_router)
    v1.include_router(auth_mfa_router)
    v1.include_router(auth_ldap_router)
    v1.include_router(auth_setup_router)
    v1.include_router(auth_webauthn_router)
    v1.include_router(cycles_router)
    v1.include_router(flow_metrics_router)
    v1.include_router(docs_router)
    v1.include_router(stickies_router)
    v1.include_router(sticky_promo_ai_router)
    v1.include_router(agent_definitions_router)
    v1.include_router(attachments_router)
    v1.include_router(views_router)
    v1.include_router(archive_router)
    v1.include_router(issue_delete_router)
    v1.include_router(custom_fields_router)
    v1.include_router(custom_field_execution_router)
    v1.include_router(auth_cards_public_router)
    v1.include_router(admin_auth_cards_router)
    v1.include_router(admin_default_workflow_hooks_router)
    v1.include_router(workspace_default_workflow_hooks_router)
    v1.include_router(admin_audit_shred_router)
    v1.include_router(admin_ai_router)
    v1.include_router(workspace_ai_router)
    v1.include_router(admin_destructive_router)
    v1.include_router(admin_exports_router)
    v1.include_router(admin_imports_router)
    v1.include_router(admin_diagnostics_router)
    v1.include_router(admin_lemmas_router)
    v1.include_router(admin_link_auditor_router)
    v1.include_router(admin_mcp_keys_router)
    v1.include_router(admin_workspace_settings_router)
    v1.include_router(admin_system_settings_router)
    v1.include_router(admin_webhooks_router)
    v1.include_router(admin_project_blueprint_router)
    v1.include_router(admin_principals_router)
    v1.include_router(admin_rbac_router)
    v1.include_router(admin_acl_router)
    v1.include_router(oauth_v1_router)
    v1.include_router(subscriptions_router)
    v1.include_router(notifications_router)
    v1.include_router(search_router)
    v1.include_router(custom_field_approvals_router)
    v1.include_router(repo_bindings_router)
    v1.include_router(webhooks_scm_router)
    v1.include_router(remote_runners_router)
    v1.include_router(reports_router)
    v1.include_router(workspaces_router)
    v1.include_router(system_router)
    v1.include_router(system_status_router)
    v1.include_router(admin_standalone_router)
    v1.include_router(user_settings_router)
    v1.include_router(achievements_router)
    v1.include_router(telemetry_metrics_router)
    v1.include_router(internal_gate_worker_router)
    v1.include_router(mcp_introspect_router)
    register_achievement_listener()
    return v1
