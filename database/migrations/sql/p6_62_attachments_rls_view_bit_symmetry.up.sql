-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Require VIEW bit symmetry in attachments_insert_rls and the uploader self-delete branch
-- of attachments_delete_rls (defense-in-depth parity with attachments_update_rls).
-- Capability bits: VIEW=1, COMMENT=2, VIEW|COMMENT=3, EDIT=4, VIEW|EDIT=5, ADMIN=64, DELETE=128.

DROP POLICY IF EXISTS attachments_insert_rls ON public.attachments;
CREATE POLICY attachments_insert_rls ON public.attachments
    FOR INSERT WITH CHECK (
        workspace_id = public.app_current_workspace_id()
        AND uploaded_by_id = public.app_current_principal_id()
        AND (
            (
                owner_object_id IS NOT NULL
                AND (
                    public.app_attachment_owner_has_capability(
                        workspace_id, owner_object_id, owner_object_type, 5, FALSE
                    )
                    OR (
                        owner_object_type = 'issue'
                        AND public.app_attachment_owner_has_capability(
                            workspace_id, owner_object_id, owner_object_type, 3, FALSE
                        )
                    )
                )
            )
            OR (
                owner_object_id IS NULL
                AND (
                    public.app_attachment_owner_has_capability(
                        workspace_id, project_id, 'project'::public.object_kind, 5, FALSE
                    )
                    OR public.app_attachment_owner_has_capability(
                        workspace_id, project_id, 'project'::public.object_kind, 3, FALSE
                    )
                )
            )
        )
    );

DROP POLICY IF EXISTS attachments_delete_rls ON public.attachments;
CREATE POLICY attachments_delete_rls ON public.attachments
    FOR DELETE USING (
        workspace_id = public.app_current_workspace_id()
        AND (
            (
                owner_object_id IS NOT NULL
                AND (
                    public.app_attachment_owner_has_capability(
                        workspace_id, owner_object_id, owner_object_type, 128, TRUE
                    )
                    OR public.app_attachment_owner_has_capability(
                        workspace_id, owner_object_id, owner_object_type, 64, TRUE
                    )
                    OR (
                        uploaded_by_id = public.app_current_principal_id()
                        AND (
                            public.app_attachment_owner_has_capability(
                                workspace_id, owner_object_id, owner_object_type, 5, FALSE
                            )
                            OR (
                                owner_object_type = 'issue'
                                AND public.app_attachment_owner_has_capability(
                                    workspace_id, owner_object_id, owner_object_type, 3, FALSE
                                )
                            )
                        )
                    )
                )
            )
            OR (
                owner_object_id IS NULL
                AND (
                    public.app_attachment_owner_has_capability(
                        workspace_id, project_id, 'project'::public.object_kind, 128, TRUE
                    )
                    OR public.app_attachment_owner_has_capability(
                        workspace_id, project_id, 'project'::public.object_kind, 64, TRUE
                    )
                    OR (
                        uploaded_by_id = public.app_current_principal_id()
                        AND public.app_attachment_owner_has_capability(
                            workspace_id, project_id, 'project'::public.object_kind, 1, FALSE
                        )
                    )
                )
            )
        )
    );
