-- Timelapses recorded in the workshops, whose finished film is kept here (films.py). One line for each film that is
-- not here although its recording is finished:
--   awaited   the Bridge is about to bring it up
--   full      it will come once the workspace has room
--   kept      it stays in the workshop; timelapses.error says why
CREATE TABLE workshop.films_to_come (
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace() REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    timelapse_id bigint NOT NULL,
    state text NOT NULL CHECK (state IN ('awaited','full','kept')),
    sha256 text CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (workspace_id, timelapse_id),
    FOREIGN KEY (workspace_id, timelapse_id) REFERENCES workshop.timelapses(workspace_id, id) ON DELETE CASCADE,
    CHECK (state = 'kept' OR sha256 IS NOT NULL)
);
ALTER TABLE workshop.films_to_come ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON workshop.films_to_come USING (workspace_id = cloud.current_workspace())
    WITH CHECK (workspace_id = cloud.current_workspace());
GRANT SELECT, INSERT, UPDATE, DELETE ON workshop.films_to_come TO __APP_ROLE__;

ALTER TABLE workshop.local_rows DROP CONSTRAINT local_rows_kind_check,
    ADD CONSTRAINT local_rows_kind_check CHECK (kind IN ('printer','material','consumable','profile','print','timelapse'));
