-- Migration: 013_handoffs.sql
-- Exact task identity is independent of thought content and lifecycle.
-- Idempotent and additive: existing thoughts and history are not modified.

CREATE TABLE IF NOT EXISTS handoffs (
    project TEXT NOT NULL CHECK (btrim(project) <> ''),
    task_id TEXT NOT NULL CHECK (btrim(task_id) <> ''),
    content TEXT NOT NULL CHECK (btrim(content) <> ''),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed')),
    revision BIGINT NOT NULL DEFAULT 1 CHECK (revision > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (project, task_id)
);
