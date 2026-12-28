-- The library of a workshop's computer (models, photos of prints, notes of the assistant) copied to its workspace, asked
-- by an administrator and brought by the Bridge one thing after the other (printos_cloud/copies.py).
CREATE TABLE cloud.copies (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace(),
    device_id uuid NOT NULL,
    user_id uuid REFERENCES cloud.users(id) ON DELETE SET NULL,
    what text[] NOT NULL,
    status text NOT NULL DEFAULT 'running' CHECK (status IN ('running','done','failed','cancelled')),
    message text,
    total integer,                                  -- told by the Bridge when it accepts
    done integer NOT NULL DEFAULT 0,                -- number of the last thing that was dealt with
    counts jsonb NOT NULL DEFAULT '{}',             -- what became of them: {"model.copied": 12, "photo.known": 3, "photo.missing": 1}
    offered jsonb,                                  -- the one whose file is being brought (protocol.CopyOffer)
    created_at timestamptz NOT NULL DEFAULT now(), seen_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
    FOREIGN KEY (workspace_id, device_id) REFERENCES cloud.devices(workspace_id, id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX one_copy_at_a_time ON cloud.copies(workspace_id) WHERE status = 'running';
ALTER TABLE cloud.copies ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON cloud.copies USING (workspace_id = cloud.current_workspace())
    WITH CHECK (workspace_id = cloud.current_workspace());
GRANT SELECT, INSERT, UPDATE, DELETE ON cloud.copies TO __APP_ROLE__;

CREATE FUNCTION cloud.workspaces_with_late_copies(seconds double precision) RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ SELECT workspace_id FROM cloud.copies WHERE status = 'running' AND seen_at < now() - make_interval(secs => seconds) $$;
REVOKE ALL ON FUNCTION cloud.workspaces_with_late_copies(double precision) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cloud.workspaces_with_late_copies(double precision) TO __APP_ROLE__;

ALTER TABLE workshop.local_rows DROP CONSTRAINT local_rows_kind_check,
    ADD CONSTRAINT local_rows_kind_check CHECK (kind IN ('printer','material','consumable','profile','print','timelapse','check','model','photo','memory'));
