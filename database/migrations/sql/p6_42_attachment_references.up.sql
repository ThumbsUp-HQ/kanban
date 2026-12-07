-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Migration: p6_42_attachment_references (up)
-- Add indexed attachment_references table and triggers for public share reference tracking.

SET LOCAL ROLE kanban_migrator;

CREATE TABLE IF NOT EXISTS attachment_references (
    attachment_id UUID NOT NULL,
    source_type   TEXT NOT NULL CHECK (source_type IN ('issue', 'issue_comment', 'doc', 'page', 'sticky')),
    source_id     UUID NOT NULL,
    workspace_id  UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id    UUID REFERENCES projects(id) ON DELETE CASCADE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (attachment_id, source_type, source_id)
);

CREATE INDEX IF NOT EXISTS attachment_references_project_att_idx
    ON attachment_references (project_id, attachment_id, source_type)
    WHERE project_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS attachment_references_source_idx
    ON attachment_references (source_type, source_id);

CREATE INDEX IF NOT EXISTS attachment_references_workspace_idx
    ON attachment_references (workspace_id);

REVOKE ALL ON TABLE attachment_references FROM PUBLIC;
ALTER TABLE attachment_references ENABLE ROW LEVEL SECURITY;
ALTER TABLE attachment_references FORCE ROW LEVEL SECURITY;

CREATE POLICY attachment_references_select_rls ON attachment_references
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
    );

CREATE POLICY attachment_references_insert_rls ON attachment_references
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
    );

CREATE POLICY attachment_references_update_rls ON attachment_references
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
    );

CREATE POLICY attachment_references_delete_rls ON attachment_references
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
    );

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE attachment_references TO kanban_app;
GRANT SELECT ON TABLE attachment_references TO app_rls_reader;

-- Extract canonical attachment UUIDs referenced via URI-02 attachment:// or /api/v1/.../attachments/ links.
CREATE OR REPLACE FUNCTION extract_attachment_reference_ids(md TEXT)
RETURNS UUID[]
LANGUAGE sql
IMMUTABLE
SET search_path = public, pg_temp
AS $$
    SELECT COALESCE(
        ARRAY(
            SELECT DISTINCT lower(m[1])::uuid
            FROM regexp_matches(
                coalesce(md, ''),
                '(?:attachment://(?:att_)?|/api/v1/(?:public/shares/[^/\s]+/)?attachments/)([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})',
                'gi'
            ) AS m
        ),
        ARRAY[]::uuid[]
    );
$$;

REVOKE ALL ON FUNCTION extract_attachment_reference_ids(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION extract_attachment_reference_ids(TEXT) TO kanban_app, app_rls_reader;

CREATE OR REPLACE FUNCTION sync_attachment_references_for_source(
    p_source_type TEXT,
    p_source_id UUID,
    p_workspace_id UUID,
    p_project_id UUID,
    p_markdown TEXT
)
RETURNS void
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
    v_att_ids UUID[];
BEGIN
    DELETE FROM attachment_references
    WHERE source_type = p_source_type
      AND source_id = p_source_id;

    IF p_markdown IS NULL OR p_markdown = '' THEN
        RETURN;
    END IF;

    v_att_ids := extract_attachment_reference_ids(p_markdown);
    IF cardinality(v_att_ids) IS NULL OR cardinality(v_att_ids) = 0 THEN
        RETURN;
    END IF;

    INSERT INTO attachment_references (
        attachment_id,
        source_type,
        source_id,
        workspace_id,
        project_id
    )
    SELECT DISTINCT
        att_id,
        p_source_type,
        p_source_id,
        p_workspace_id,
        p_project_id
    FROM unnest(v_att_ids) AS att_id
    ON CONFLICT (attachment_id, source_type, source_id) DO UPDATE
        SET workspace_id = EXCLUDED.workspace_id,
            project_id = EXCLUDED.project_id;
END;
$$;

REVOKE ALL ON FUNCTION sync_attachment_references_for_source(TEXT, UUID, UUID, UUID, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sync_attachment_references_for_source(TEXT, UUID, UUID, UUID, TEXT) TO kanban_app;

CREATE OR REPLACE FUNCTION issues_attachment_refs_aiud()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM attachment_references
        WHERE source_type = 'issue'
          AND source_id = OLD.id;
        RETURN OLD;
    END IF;

    PERFORM sync_attachment_references_for_source(
        'issue',
        NEW.id,
        NEW.workspace_id,
        NEW.project_id,
        NEW.description_markdown
    );
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION issue_comments_attachment_refs_aiud()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
    v_project_id UUID;
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM attachment_references
        WHERE source_type = 'issue_comment'
          AND source_id = OLD.id;
        RETURN OLD;
    END IF;

    IF NEW.deleted_at IS NOT NULL THEN
        DELETE FROM attachment_references
        WHERE source_type = 'issue_comment'
          AND source_id = NEW.id;
        RETURN NEW;
    END IF;

    SELECT i.project_id INTO v_project_id
    FROM issues i
    WHERE i.id = NEW.issue_id;

    PERFORM sync_attachment_references_for_source(
        'issue_comment',
        NEW.id,
        NEW.workspace_id,
        v_project_id,
        NEW.body_markdown
    );
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION docs_attachment_refs_aiud()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM attachment_references
        WHERE source_type = 'doc'
          AND source_id = OLD.id;
        RETURN OLD;
    END IF;

    PERFORM sync_attachment_references_for_source(
        'doc',
        NEW.id,
        NEW.workspace_id,
        NEW.project_id,
        NEW.body_markdown
    );

    IF TG_OP = 'UPDATE' AND NEW.project_id IS DISTINCT FROM OLD.project_id THEN
        UPDATE attachment_references
        SET project_id = NEW.project_id
        WHERE source_type = 'page'
          AND source_id IN (SELECT id FROM pages WHERE doc_id = NEW.id);
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION pages_attachment_refs_aiud()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
    v_project_id UUID;
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM attachment_references
        WHERE source_type = 'page'
          AND source_id = OLD.id;
        RETURN OLD;
    END IF;

    SELECT d.project_id INTO v_project_id
    FROM docs d
    WHERE d.id = NEW.doc_id;

    PERFORM sync_attachment_references_for_source(
        'page',
        NEW.id,
        NEW.workspace_id,
        v_project_id,
        NEW.body_markdown
    );
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION stickies_attachment_refs_aiud()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM attachment_references
        WHERE source_type = 'sticky'
          AND source_id = OLD.id;
        RETURN OLD;
    END IF;

    PERFORM sync_attachment_references_for_source(
        'sticky',
        NEW.id,
        NEW.workspace_id,
        NEW.project_id,
        NEW.body_markdown
    );
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS issues_attachment_refs_aiud_trg ON issues;
CREATE TRIGGER issues_attachment_refs_aiud_trg
    AFTER INSERT OR DELETE OR UPDATE OF description_markdown, project_id ON issues
    FOR EACH ROW EXECUTE FUNCTION issues_attachment_refs_aiud();

DROP TRIGGER IF EXISTS issue_comments_attachment_refs_aiud_trg ON issue_comments;
CREATE TRIGGER issue_comments_attachment_refs_aiud_trg
    AFTER INSERT OR DELETE OR UPDATE OF body_markdown, issue_id, deleted_at ON issue_comments
    FOR EACH ROW EXECUTE FUNCTION issue_comments_attachment_refs_aiud();

DROP TRIGGER IF EXISTS docs_attachment_refs_aiud_trg ON docs;
CREATE TRIGGER docs_attachment_refs_aiud_trg
    AFTER INSERT OR DELETE OR UPDATE OF body_markdown, project_id ON docs
    FOR EACH ROW EXECUTE FUNCTION docs_attachment_refs_aiud();

DROP TRIGGER IF EXISTS pages_attachment_refs_aiud_trg ON pages;
CREATE TRIGGER pages_attachment_refs_aiud_trg
    AFTER INSERT OR DELETE OR UPDATE OF body_markdown, doc_id ON pages
    FOR EACH ROW EXECUTE FUNCTION pages_attachment_refs_aiud();

DROP TRIGGER IF EXISTS stickies_attachment_refs_aiud_trg ON stickies;
CREATE TRIGGER stickies_attachment_refs_aiud_trg
    AFTER INSERT OR DELETE OR UPDATE OF body_markdown, project_id ON stickies
    FOR EACH ROW EXECUTE FUNCTION stickies_attachment_refs_aiud();

-- Backfill existing references across active prose surfaces.
INSERT INTO attachment_references (attachment_id, source_type, source_id, workspace_id, project_id)
SELECT DISTINCT att_id, 'issue', i.id, i.workspace_id, i.project_id
FROM issues i,
     unnest(extract_attachment_reference_ids(i.description_markdown)) AS att_id
WHERE i.description_markdown LIKE '%/attachments/%'
   OR i.description_markdown LIKE '%attachment://%'
ON CONFLICT DO NOTHING;

INSERT INTO attachment_references (attachment_id, source_type, source_id, workspace_id, project_id)
SELECT DISTINCT att_id, 'issue_comment', ic.id, ic.workspace_id, i.project_id
FROM issue_comments ic
JOIN issues i ON i.id = ic.issue_id,
     unnest(extract_attachment_reference_ids(ic.body_markdown)) AS att_id
WHERE ic.deleted_at IS NULL
  AND (ic.body_markdown LIKE '%/attachments/%' OR ic.body_markdown LIKE '%attachment://%')
ON CONFLICT DO NOTHING;

INSERT INTO attachment_references (attachment_id, source_type, source_id, workspace_id, project_id)
SELECT DISTINCT att_id, 'doc', d.id, d.workspace_id, d.project_id
FROM docs d,
     unnest(extract_attachment_reference_ids(d.body_markdown)) AS att_id
WHERE d.body_markdown LIKE '%/attachments/%'
   OR d.body_markdown LIKE '%attachment://%'
ON CONFLICT DO NOTHING;

INSERT INTO attachment_references (attachment_id, source_type, source_id, workspace_id, project_id)
SELECT DISTINCT att_id, 'page', p.id, p.workspace_id, d.project_id
FROM pages p
JOIN docs d ON d.id = p.doc_id,
     unnest(extract_attachment_reference_ids(p.body_markdown)) AS att_id
WHERE p.body_markdown LIKE '%/attachments/%'
   OR p.body_markdown LIKE '%attachment://%'
ON CONFLICT DO NOTHING;

INSERT INTO attachment_references (attachment_id, source_type, source_id, workspace_id, project_id)
SELECT DISTINCT att_id, 'sticky', s.id, s.workspace_id, s.project_id
FROM stickies s,
     unnest(extract_attachment_reference_ids(s.body_markdown)) AS att_id
WHERE s.body_markdown LIKE '%/attachments/%'
   OR s.body_markdown LIKE '%attachment://%'
ON CONFLICT DO NOTHING;
