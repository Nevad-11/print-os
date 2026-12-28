-- Notifications pushed to the browsers that asked for them (push.py).

-- one browser of one person, for one workspace
CREATE TABLE cloud.push_devices (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES cloud.users(id) ON DELETE CASCADE,
    session_id uuid NOT NULL REFERENCES cloud.sessions(id) ON DELETE CASCADE,     -- signed out: nothing more is sent there
    endpoint text NOT NULL CHECK (length(endpoint) <= 2000),
    key bytea NOT NULL CHECK (octet_length(key) = 65),
    auth bytea NOT NULL CHECK (octet_length(auth) = 16),
    alerts_only boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (session_id, workspace_id)
);
CREATE INDEX ON cloud.push_devices(workspace_id);
CREATE INDEX ON cloud.push_devices(user_id);
CREATE INDEX ON cloud.push_devices(md5(endpoint));

-- what is still to send; a line goes as soon as it is sent, or given up
CREATE TABLE cloud.pushes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    device_id uuid NOT NULL REFERENCES cloud.push_devices(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES cloud.users(id) ON DELETE CASCADE,
    content jsonb NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    next_at timestamptz NOT NULL DEFAULT now(),
    working_until timestamptz
);
CREATE INDEX ON cloud.pushes(next_at);
CREATE INDEX ON cloud.pushes(device_id);
CREATE INDEX ON cloud.pushes(workspace_id);
CREATE INDEX ON cloud.pushes(user_id);

ALTER TABLE cloud.push_devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE cloud.pushes ENABLE ROW LEVEL SECURITY;
CREATE POLICY own ON cloud.push_devices USING (user_id = cloud.current_user_id()) WITH CHECK (user_id = cloud.current_user_id());
CREATE POLICY own ON cloud.pushes USING (user_id = cloud.current_user_id()) WITH CHECK (user_id = cloud.current_user_id());
GRANT SELECT, INSERT, UPDATE, DELETE ON cloud.push_devices TO __APP_ROLE__;
GRANT SELECT, INSERT, UPDATE, DELETE ON cloud.pushes TO __APP_ROLE__;

-- whatever writes a notification, in the same transaction
CREATE FUNCTION cloud.push_notification() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
    AS $$ BEGIN
        INSERT INTO cloud.pushes(device_id, workspace_id, user_id, content)
            SELECT d.id, d.workspace_id, d.user_id, jsonb_build_object('id', NEW.id, 'title', left(NEW.title, 200), 'body', left(coalesce(NEW.body, ''), 500), 'level', NEW.level)
            FROM cloud.push_devices d WHERE d.workspace_id = NEW.workspace_id AND (NOT d.alerts_only OR NEW.level IN ('warning', 'error'));
        RETURN NULL;
    END $$;
CREATE TRIGGER pushed AFTER INSERT ON workshop.notifications FOR EACH ROW EXECUTE FUNCTION cloud.push_notification();

-- Someone else now sits at that browser: whoever knows its address holds it.
CREATE FUNCTION cloud.take_push_endpoint(address text, by_session uuid) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ DELETE FROM cloud.push_devices d WHERE md5(d.endpoint) = md5(address) AND d.endpoint = address AND d.session_id <> by_session $$;

-- Which one is next, never what it says; one at a time per workspace, whose slow server does not hold up the others.
-- What waited for more than an hour is no news any more.
CREATE FUNCTION cloud.next_push(seconds double precision) RETURNS TABLE (id bigint, user_id uuid, workspace_id uuid)
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ DELETE FROM cloud.pushes p WHERE p.created_at < now() - interval '1 hour' AND coalesce(p.working_until, '-infinity') < now();
          UPDATE cloud.pushes p SET attempts = p.attempts + 1, working_until = now() + make_interval(secs => seconds)
          WHERE p.id = (SELECT x.id FROM cloud.pushes x WHERE x.next_at <= now() AND coalesce(x.working_until, '-infinity') < now()
                        AND NOT EXISTS (SELECT 1 FROM cloud.pushes y WHERE y.workspace_id = x.workspace_id AND y.working_until > now())
                        ORDER BY x.next_at LIMIT 1 FOR UPDATE SKIP LOCKED)
          RETURNING p.id, p.user_id, p.workspace_id $$;
REVOKE ALL ON FUNCTION cloud.push_notification(), cloud.take_push_endpoint(text, uuid), cloud.next_push(double precision) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cloud.take_push_endpoint(text, uuid), cloud.next_push(double precision) TO __APP_ROLE__;
