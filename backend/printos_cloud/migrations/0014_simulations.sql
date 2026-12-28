-- Simulations computed by a computer of the workshop: a second kind of work, and the runs that are kept.
ALTER TABLE cloud.works DROP CONSTRAINT works_kind_check,
    ADD CHECK (kind IN ('slice','simulate')),
    ADD COLUMN about jsonb;                         -- what the kind needs to keep its outcome (simulations.py)
DROP INDEX cloud.one_work_at_a_time;                -- the same part may be simulated under several loads
CREATE UNIQUE INDEX one_work_at_a_time ON cloud.works(workspace_id, kind, row_id) WHERE status = 'running' AND kind = 'slice';

-- A run goes with the model, or with the file sent to the assistant, it was computed for.
CREATE TABLE workshop.simulations (
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace() REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    run_id text NOT NULL,
    model_id bigint,
    attachment_id bigint,
    summary jsonb NOT NULL,                         -- without what the viewer draws, which is a file: simulation/{run_id}.json
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, run_id),
    CHECK (num_nonnulls(model_id, attachment_id) = 1),
    FOREIGN KEY (workspace_id, model_id) REFERENCES workshop.models(workspace_id, id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, attachment_id) REFERENCES workshop.attachments(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX ON workshop.simulations(workspace_id, model_id);
CREATE INDEX ON workshop.simulations(workspace_id, attachment_id);
ALTER TABLE workshop.simulations ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON workshop.simulations USING (workspace_id = cloud.current_workspace())
    WITH CHECK (workspace_id = cloud.current_workspace());
-- as private as the file: its own policy says who sees it
CREATE POLICY own ON workshop.simulations AS RESTRICTIVE
    USING (attachment_id IS NULL OR EXISTS (SELECT 1 FROM workshop.attachments a WHERE a.workspace_id = simulations.workspace_id AND a.id = attachment_id));
GRANT SELECT, INSERT, DELETE ON workshop.simulations TO __APP_ROLE__;

CREATE FUNCTION workshop.simulation_deleted() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
    AS $$ BEGIN
        DELETE FROM workshop.files WHERE workspace_id = OLD.workspace_id AND key = 'simulation/' || OLD.run_id || '.json';
        RETURN NULL;
    END $$;
REVOKE ALL ON FUNCTION workshop.simulation_deleted() FROM PUBLIC;
CREATE TRIGGER simulation_deleted AFTER DELETE ON workshop.simulations FOR EACH ROW EXECUTE FUNCTION workshop.simulation_deleted();
