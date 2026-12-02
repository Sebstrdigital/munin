-- Exact live deduplication and explicit, non-destructive lifecycle operations.
-- Apply after 011. The table lock keeps the index cutover and backfill atomic.
-- No existing row, content, embedding, or metadata is deleted or overwritten.
BEGIN;
LOCK TABLE thoughts IN ACCESS EXCLUSIVE MODE;

DROP INDEX IF EXISTS idx_thoughts_fingerprint;
UPDATE thoughts SET content_fingerprint = md5(content)
WHERE content_fingerprint IS DISTINCT FROM md5(content);

-- Legacy NULL fingerprints could have allowed identical live rows. Keep the
-- oldest live row and retire only its exact copies, preserving every row.
WITH duplicates AS (
    SELECT id,
           first_value(id) OVER (
               PARTITION BY project, content ORDER BY created_at, id
           ) AS keeper
    FROM thoughts
    WHERE superseded_by IS NULL AND valid_to IS NULL
)
UPDATE thoughts t SET superseded_by = d.keeper, valid_to = now()
FROM duplicates d WHERE t.id = d.id AND d.id <> d.keeper;

CREATE UNIQUE INDEX IF NOT EXISTS idx_thoughts_live_fingerprint
    ON thoughts (project, content_fingerprint)
    WHERE content_fingerprint IS NOT NULL
      AND superseded_by IS NULL AND valid_to IS NULL;

-- Project advisory locks serialize lifecycle writes, including concurrent
-- duplicate inserts. The unique index also protects against direct SQL races.
-- Hash collisions fail safely rather than treating different bytes as equal.
CREATE OR REPLACE FUNCTION upsert_thought(
    p_content text, p_embedding vector(768), p_project text,
    p_scope text DEFAULT NULL, p_tags text[] DEFAULT '{}',
    p_metadata jsonb DEFAULT '{}'::jsonb
) RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE
    existing thoughts%ROWTYPE;
    result uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project, 0));
    SELECT * INTO existing FROM thoughts
    WHERE project = p_project AND content_fingerprint = md5(p_content)
      AND superseded_by IS NULL AND valid_to IS NULL FOR UPDATE;
    IF FOUND THEN
        IF existing.content IS DISTINCT FROM p_content THEN
            RAISE EXCEPTION 'content fingerprint collision; no changes made';
        END IF;
        RETURN existing.id;
    END IF;
    INSERT INTO thoughts (content, embedding, project, scope, tags, metadata, content_fingerprint)
    VALUES (p_content, p_embedding, p_project, p_scope, p_tags, p_metadata, md5(p_content))
    RETURNING id INTO result;
    RETURN result;
END;
$$;

CREATE OR REPLACE FUNCTION replace_thought(
    p_id uuid, p_content text, p_embedding vector(768), p_project text
) RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE
    original thoughts%ROWTYPE;
    result uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project, 0));
    SELECT * INTO original FROM thoughts WHERE id = p_id FOR UPDATE;
    IF NOT FOUND OR original.project IS DISTINCT FROM p_project THEN
        RAISE EXCEPTION 'thought not found in project';
    END IF;
    IF original.superseded_by IS NOT NULL OR original.valid_to IS NOT NULL THEN
        RAISE EXCEPTION 'thought is retired; replacement requires a live ID';
    END IF;
    IF original.content = p_content THEN
        RETURN original.id;
    END IF;
    IF EXISTS (
        SELECT 1 FROM thoughts WHERE project = p_project
        AND content_fingerprint = md5(p_content)
        AND superseded_by IS NULL AND valid_to IS NULL
    ) THEN
        RAISE EXCEPTION 'replacement conflicts with existing live content';
    END IF;
    INSERT INTO thoughts (content, embedding, project, scope, tags, metadata, content_fingerprint)
    VALUES (p_content, p_embedding, p_project, original.scope, original.tags,
            original.metadata, md5(p_content))
    RETURNING id INTO result;
    UPDATE thoughts SET superseded_by = result, valid_to = now()
    WHERE id = original.id;
    RETURN result;
END;
$$;

CREATE OR REPLACE FUNCTION restore_thought(p_id uuid, p_project text)
RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE
    original thoughts%ROWTYPE;
    result uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project, 0));
    SELECT * INTO original FROM thoughts WHERE id = p_id FOR UPDATE;
    IF NOT FOUND OR original.project IS DISTINCT FROM p_project THEN
        RAISE EXCEPTION 'thought not found in project';
    END IF;
    IF original.superseded_by IS NULL AND original.valid_to IS NULL THEN
        RAISE EXCEPTION 'thought is already live';
    END IF;
    IF EXISTS (
        SELECT 1 FROM thoughts WHERE project = p_project
        AND content_fingerprint = md5(original.content)
        AND superseded_by IS NULL AND valid_to IS NULL
    ) THEN
        RAISE EXCEPTION 'restore conflicts with existing live content';
    END IF;
    INSERT INTO thoughts (content, embedding, project, scope, tags, metadata, content_fingerprint)
    VALUES (original.content, original.embedding, p_project, original.scope,
            original.tags, original.metadata || jsonb_build_object('restored_from', original.id),
            md5(original.content))
    RETURNING id INTO result;
    RETURN result;
END;
$$;
-- Ingestion may intentionally converge on an exact live duplicate. Retire the
-- prior source version, but do not attach new provenance to the duplicate.
-- The expected source ID prevents a delayed batch from overwriting newer work.
CREATE OR REPLACE FUNCTION ingest_thought(
    p_content text, p_embedding vector(768), p_project text, p_scope text,
    p_tags text[], p_metadata jsonb, p_expected_id uuid
) RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE
    current_id uuid;
    result uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project, 0));
    SELECT id INTO current_id FROM thoughts
    WHERE project = p_project
      AND metadata->>'source_path' = p_metadata->>'source_path'
      AND metadata->>'heading' = p_metadata->>'heading'
      AND superseded_by IS NULL AND valid_to IS NULL
    ORDER BY created_at, id LIMIT 1 FOR UPDATE;
    IF current_id IS DISTINCT FROM p_expected_id THEN
        RAISE EXCEPTION 'source changed during ingestion; no changes made';
    END IF;
    result := upsert_thought(p_content, p_embedding, p_project, p_scope, p_tags, p_metadata);
    IF current_id IS NOT NULL AND current_id <> result THEN
        UPDATE thoughts SET superseded_by = result, valid_to = now()
        WHERE id = current_id;
    END IF;
    RETURN result;
END;
$$;
COMMIT;
