-- Sliced files are checked by the Bridge that prints them.
ALTER TABLE workshop.files ADD COLUMN sha256 text CHECK (sha256 ~ '^[0-9a-f]{64}$');

-- Prints asked to a Bridge (print.send): one row each, from the request to its outcome.
--   sent       the Bridge fetches the file and sends it to the machine; can still be cancelled
--   starting   the Bridge asked for the start and got it: too late to cancel here
--   unknown    the Bridge stopped at that very moment: only the machine knows
CREATE TABLE cloud.print_jobs (
    id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace(),
    device_id uuid NOT NULL,
    user_id uuid REFERENCES cloud.users(id) ON DELETE SET NULL,
    printer_id bigint NOT NULL, item_id bigint NOT NULL, print_id bigint NOT NULL,   -- no reference: a trace of what was asked
    printer_name text NOT NULL,
    file_key text NOT NULL, file_name text NOT NULL, size bigint NOT NULL, sha256 text NOT NULL,
    status text NOT NULL DEFAULT 'sent' CHECK (status IN ('sent','starting','started','failed','cancelled','unknown')),
    message text,
    created_at timestamptz NOT NULL DEFAULT now(), start_at timestamptz, finished_at timestamptz,
    FOREIGN KEY (workspace_id, device_id) REFERENCES cloud.devices(workspace_id, id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX one_print_at_a_time ON cloud.print_jobs(workspace_id, printer_id) WHERE status = 'sent';
CREATE INDEX ON cloud.print_jobs(workspace_id, print_id);
ALTER TABLE cloud.print_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON cloud.print_jobs USING (workspace_id = cloud.current_workspace())
    WITH CHECK (workspace_id = cloud.current_workspace());
GRANT SELECT, INSERT, UPDATE, DELETE ON cloud.print_jobs TO __APP_ROLE__;

-- For the scheduler, which has no workspace: only which ones have something to do.
CREATE FUNCTION cloud.workspaces_with_late_prints(seconds double precision) RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ SELECT DISTINCT workspace_id FROM cloud.print_jobs WHERE status = 'sent' AND created_at < now() - make_interval(secs => seconds) $$;
CREATE FUNCTION workshop.workspaces_with_a_plan() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ SELECT s.workspace_id FROM workshop.settings s WHERE s.key = 'planner'
          AND EXISTS (SELECT 1 FROM workshop.queue_items q WHERE q.workspace_id = s.workspace_id AND q.status = 'queued') $$;
REVOKE ALL ON FUNCTION cloud.workspaces_with_late_prints(double precision), workshop.workspaces_with_a_plan() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cloud.workspaces_with_late_prints(double precision), workshop.workspaces_with_a_plan() TO __APP_ROLE__;

-- A printer that no Bridge follows any more is one whose prints are started and ended by hand.
UPDATE workshop.printers p SET connection = '{"type": "none"}' WHERE p.connection::jsonb ->> 'type' = 'bridge'
    AND NOT EXISTS (SELECT 1 FROM workshop.device_printers d WHERE d.printer_id = p.id);
