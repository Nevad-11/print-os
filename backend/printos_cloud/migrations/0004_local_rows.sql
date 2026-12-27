-- Which record of a workshop's own database a row comes from, whether a Bridge reported it or a file from the
-- application brought it. A machine or a print keeps one row here, however it arrives and however often its Bridge
-- is associated again. A row that is deleted here leaves its line, which is then ignored. Two Bridges may name the
-- same record (a copied folder): each has its own row.
CREATE TABLE workshop.local_rows (
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace() REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('printer','material','consumable','profile','print')),
    ref text NOT NULL,                           -- printos/bridge/protocol.py, ref()
    row_id bigint NOT NULL,
    imported boolean NOT NULL DEFAULT false,     -- came in a file from the application
    PRIMARY KEY (workspace_id, kind, row_id)
);
CREATE INDEX idx_local_rows ON workshop.local_rows(workspace_id, kind, ref);
ALTER TABLE workshop.local_rows ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON workshop.local_rows USING (workspace_id = cloud.current_workspace())
    WITH CHECK (workspace_id = cloud.current_workspace());
GRANT SELECT, INSERT, UPDATE, DELETE ON workshop.local_rows TO __APP_ROLE__;

INSERT INTO workshop.local_rows(workspace_id, kind, ref, row_id)
    SELECT workspace_id, 'printer', local_id, printer_id FROM workshop.device_printers ON CONFLICT DO NOTHING;
INSERT INTO workshop.local_rows(workspace_id, kind, ref, row_id)
    SELECT workspace_id, 'print', local_id, print_id FROM workshop.device_prints ON CONFLICT DO NOTHING;
DROP TABLE workshop.device_prints;               -- the same thing, for one Bridge only
