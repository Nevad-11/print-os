-- What the automations of a workspace send (e-mails to its members, webhooks): written with the run that asks for it,
-- sent afterwards, tried again when the other side does not answer.
CREATE TABLE cloud.outgoing (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace() REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    run_id bigint NOT NULL,                      -- no reference: an automation can be deleted meanwhile
    kind text NOT NULL CHECK (kind IN ('email','webhook')),
    user_id uuid REFERENCES cloud.users(id) ON DELETE CASCADE,            -- who receives the e-mail
    content jsonb NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    next_at timestamptz NOT NULL DEFAULT now(),
    working_until timestamptz,                   -- someone is sending it; past that, they stopped on the way
    created_at timestamptz NOT NULL DEFAULT now(),
    done_at timestamptz,
    problem text,                                -- why it was given up
    CHECK ((kind = 'email') = (user_id IS NOT NULL))
);
CREATE INDEX outgoing_waiting ON cloud.outgoing(next_at) WHERE done_at IS NULL;
CREATE INDEX ON cloud.outgoing(workspace_id, run_id);
ALTER TABLE cloud.outgoing ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON cloud.outgoing USING (workspace_id = cloud.current_workspace())
    WITH CHECK (workspace_id = cloud.current_workspace());
GRANT SELECT, INSERT, UPDATE, DELETE ON cloud.outgoing TO __APP_ROLE__;

-- People who do not want the e-mails of a workspace.
CREATE TABLE cloud.email_refusals (
    workspace_id uuid NOT NULL REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES cloud.users(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, user_id)
);
GRANT SELECT, INSERT, DELETE ON cloud.email_refusals TO __APP_ROLE__;

-- A Bridge that has been away for a while is reported once.
ALTER TABLE cloud.devices ADD COLUMN away_told_at timestamptz;

-- For the work done without a workspace: only which row or workspace is next, never its content.
-- One message of a kind at a time per workspace: a slow server chosen by one does not hold up the others.
CREATE FUNCTION cloud.next_outgoing(wanted text, seconds double precision) RETURNS TABLE (id bigint, workspace_id uuid)
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ UPDATE cloud.outgoing o SET attempts = o.attempts + 1, working_until = now() + make_interval(secs => seconds)
          WHERE o.id = (SELECT x.id FROM cloud.outgoing x WHERE x.kind = wanted AND x.done_at IS NULL AND x.next_at <= now()
                        AND coalesce(x.working_until, '-infinity') < now()
                        AND NOT EXISTS (SELECT 1 FROM cloud.outgoing y WHERE y.workspace_id = x.workspace_id AND y.kind = wanted AND y.done_at IS NULL AND y.working_until > now())
                        ORDER BY x.next_at LIMIT 1 FOR UPDATE SKIP LOCKED)
          RETURNING o.id, o.workspace_id $$;
CREATE FUNCTION workshop.workspaces_with_schedules() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ SELECT DISTINCT a.workspace_id FROM workshop.automations a WHERE a.enabled = 1 AND a.trigger::jsonb ->> 'type' = 'schedule' $$;
CREATE FUNCTION workshop.workspaces_with_old_runs() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ SELECT r.workspace_id FROM workshop.automation_runs r WHERE r.ts < extract(epoch FROM now()) - 90 * 86400
          UNION SELECT f.workspace_id FROM workshop.files f WHERE f.key LIKE 'reports/%' AND f.created_at < now() - interval '90 days' $$;
CREATE FUNCTION cloud.workspaces_with_bridges_away(seconds double precision, connected uuid[]) RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ SELECT DISTINCT d.workspace_id FROM cloud.devices d WHERE d.status = 'active' AND d.away_told_at IS NULL
          AND d.last_seen_at < now() - make_interval(secs => seconds) AND d.id <> ALL (connected) $$;
REVOKE ALL ON FUNCTION cloud.next_outgoing(text, double precision), workshop.workspaces_with_schedules(), workshop.workspaces_with_old_runs(),
    cloud.workspaces_with_bridges_away(double precision, uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cloud.next_outgoing(text, double precision), workshop.workspaces_with_schedules(), workshop.workspaces_with_old_runs(),
    cloud.workspaces_with_bridges_away(double precision, uuid[]) TO __APP_ROLE__;
