-- Files of a workspace (models, thumbnails, photos): one row for each, written in the transaction that writes the
-- record it belongs to. Their total is what the plan limits. The contents are in the store (storage.py).
CREATE TABLE workshop.files (
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace() REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    key text NOT NULL,
    size bigint NOT NULL CHECK (size >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, key)
);
ALTER TABLE workshop.files ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON workshop.files USING (workspace_id = cloud.current_workspace())
    WITH CHECK (workspace_id = cloud.current_workspace());
GRANT SELECT, INSERT, UPDATE, DELETE ON workshop.files TO __APP_ROLE__;

-- Contents to remove from the store, noted by the deletion itself, a whole workspace included: a service that stops
-- between the two finishes the work when it starts again. The service cannot add to this list.
CREATE TABLE cloud.files_to_delete (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id uuid NOT NULL,                  -- no reference: it may be gone
    key text NOT NULL
);
GRANT SELECT, DELETE ON cloud.files_to_delete TO __APP_ROLE__;
CREATE FUNCTION workshop.note_deleted_file() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
    AS $$ BEGIN
        INSERT INTO cloud.files_to_delete(workspace_id, key) VALUES (OLD.workspace_id, OLD.key);
        RETURN NULL;
    END $$;
REVOKE ALL ON FUNCTION workshop.note_deleted_file() FROM PUBLIC;
CREATE TRIGGER note_deleted_file AFTER DELETE ON workshop.files FOR EACH ROW EXECUTE FUNCTION workshop.note_deleted_file();
