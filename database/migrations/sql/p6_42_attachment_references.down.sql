-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Migration: p6_42_attachment_references (down)
-- Revert indexed attachment_references table, triggers, functions, and RLS policies.

DROP TRIGGER IF EXISTS stickies_attachment_refs_aiud_trg ON stickies;
DROP TRIGGER IF EXISTS pages_attachment_refs_aiud_trg ON pages;
DROP TRIGGER IF EXISTS docs_attachment_refs_aiud_trg ON docs;
DROP TRIGGER IF EXISTS issue_comments_attachment_refs_aiud_trg ON issue_comments;
DROP TRIGGER IF EXISTS issues_attachment_refs_aiud_trg ON issues;

DROP FUNCTION IF EXISTS stickies_attachment_refs_aiud();
DROP FUNCTION IF EXISTS pages_attachment_refs_aiud();
DROP FUNCTION IF EXISTS docs_attachment_refs_aiud();
DROP FUNCTION IF EXISTS issue_comments_attachment_refs_aiud();
DROP FUNCTION IF EXISTS issues_attachment_refs_aiud();
DROP FUNCTION IF EXISTS sync_attachment_references_for_source(TEXT, UUID, UUID, UUID, TEXT);
DROP FUNCTION IF EXISTS extract_attachment_reference_ids(TEXT);

DROP POLICY IF EXISTS attachment_references_delete_rls ON attachment_references;
DROP POLICY IF EXISTS attachment_references_update_rls ON attachment_references;
DROP POLICY IF EXISTS attachment_references_insert_rls ON attachment_references;
DROP POLICY IF EXISTS attachment_references_select_rls ON attachment_references;

ALTER TABLE IF EXISTS attachment_references NO FORCE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS attachment_references DISABLE ROW LEVEL SECURITY;

DROP INDEX IF EXISTS attachment_references_workspace_idx;
DROP INDEX IF EXISTS attachment_references_source_idx;
DROP INDEX IF EXISTS attachment_references_project_att_idx;

DROP TABLE IF EXISTS attachment_references;
