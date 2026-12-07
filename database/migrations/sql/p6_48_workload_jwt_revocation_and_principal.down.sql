-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

DROP FUNCTION IF EXISTS check_workload_policy_status(UUID, UUID, UUID);
DROP FUNCTION IF EXISTS ensure_workload_service_principal(UUID, UUID, TEXT);
DROP FUNCTION IF EXISTS revoke_workload_jwt_jti(UUID, UUID, TIMESTAMPTZ);

DROP INDEX IF EXISTS public.idx_workload_identity_policies_service_principal_id;
ALTER TABLE public.workload_identity_policies
    DROP COLUMN IF EXISTS service_principal_id;

DELETE FROM public.oauth_revoked_jtis WHERE grant_id IS NULL;
ALTER TABLE public.oauth_revoked_jtis
    ALTER COLUMN grant_id SET NOT NULL;
