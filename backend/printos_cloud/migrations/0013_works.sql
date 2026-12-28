-- Works given to a computer of the workshop (work.start): one row each, from the request to its outcome.
-- "running" covers everything until then; how far it is lives in memory only (printos_cloud/works.py).
CREATE TABLE cloud.works (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace(),
    device_id uuid NOT NULL,
    user_id uuid REFERENCES cloud.users(id) ON DELETE SET NULL,
    kind text NOT NULL CHECK (kind IN ('slice')),
    row_id bigint,                                  -- the record it works for; no reference: a trace of what was asked
    label text NOT NULL,
    inputs jsonb NOT NULL,                          -- [{"key", "size"}], in the order of the command
    outputs jsonb,                                  -- {name: {"size", "sha256"}}, once the Bridge announced them
    status text NOT NULL DEFAULT 'running' CHECK (status IN ('running','done','failed','cancelled')),
    message text,
    result jsonb,
    created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
    FOREIGN KEY (workspace_id, device_id) REFERENCES cloud.devices(workspace_id, id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX one_work_at_a_time ON cloud.works(workspace_id, kind, row_id) WHERE status = 'running';
CREATE INDEX ON cloud.works(workspace_id, created_at);
ALTER TABLE cloud.works ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON cloud.works USING (workspace_id = cloud.current_workspace())
    WITH CHECK (workspace_id = cloud.current_workspace());
GRANT SELECT, INSERT, UPDATE, DELETE ON cloud.works TO __APP_ROLE__;

CREATE FUNCTION cloud.workspaces_with_late_works(seconds double precision) RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ SELECT DISTINCT workspace_id FROM cloud.works WHERE status = 'running' AND created_at < now() - make_interval(secs => seconds) $$;
REVOKE ALL ON FUNCTION cloud.workspaces_with_late_works(double precision) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cloud.workspaces_with_late_works(double precision) TO __APP_ROLE__;
