-- Accounts, organisations, workspaces, roles, subscriptions and Bridges.
-- Runs as the owner role; the service itself connects with __APP_ROLE__, which owns nothing.

CREATE SCHEMA cloud;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- The workspace / user / device the current transaction works for (set by database.py on every transaction).
CREATE FUNCTION cloud.current_workspace() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.workspace_id', true), '')::uuid $$;
CREATE FUNCTION cloud.current_user_id() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$;
CREATE FUNCTION cloud.current_device() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.device_id', true), '')::uuid $$;
CREATE FUNCTION cloud.current_code() RETURNS text LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.code_hash', true), '') $$;

-- ------------------------------------------------------------------ people

CREATE TABLE cloud.users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL,
    email_key text NOT NULL UNIQUE,              -- lower case, what sign-in compares
    name text NOT NULL,
    password_hash text NOT NULL,                 -- Argon2id (PHC string)
    lang text NOT NULL DEFAULT 'fr' CHECK (lang IN ('fr','en','es')),
    email_verified_at timestamptz,
    disabled_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE cloud.sessions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES cloud.users(id) ON DELETE CASCADE,
    token_hash text NOT NULL UNIQUE,             -- SHA-256: the token itself is only in the browser's cookie
    user_agent text,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX ON cloud.sessions(user_id);

-- one-time links sent by e-mail
CREATE TABLE cloud.user_tokens (
    token_hash text PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES cloud.users(id) ON DELETE CASCADE,
    purpose text NOT NULL CHECK (purpose IN ('verify_email','reset_password')),
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE cloud.rate_limits (
    key text NOT NULL, window_start timestamptz NOT NULL, hits integer NOT NULL,
    PRIMARY KEY (key, window_start)
);

-- ------------------------------------------------------------------ organisations and workspaces

CREATE TABLE cloud.organizations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('personal','business')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE cloud.organization_members (
    organization_id uuid NOT NULL REFERENCES cloud.organizations(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES cloud.users(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('owner','admin','billing','member')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (organization_id, user_id)
);
CREATE INDEX ON cloud.organization_members(user_id);

CREATE TABLE cloud.subscriptions (
    organization_id uuid PRIMARY KEY REFERENCES cloud.organizations(id) ON DELETE CASCADE,
    plan text NOT NULL,                          -- key of the plans file (limits and features, no price)
    status text NOT NULL CHECK (status IN ('active','trialing','past_due','canceled')),
    provider text, provider_customer text, provider_subscription text,
    period_end timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE cloud.workspaces (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES cloud.organizations(id) ON DELETE CASCADE,
    name text NOT NULL,
    timezone text NOT NULL DEFAULT 'UTC',
    lang text NOT NULL DEFAULT 'fr' CHECK (lang IN ('fr','en','es')),     -- messages written without a person asking
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, id)
);

-- organisation owners and admins are administrators of all its workspaces; the others are listed here
CREATE TABLE cloud.workspace_members (
    workspace_id uuid NOT NULL REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES cloud.users(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('admin','operator','viewer')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX ON cloud.workspace_members(user_id);

CREATE TABLE cloud.invitations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    email text NOT NULL, email_key text NOT NULL,
    role text NOT NULL CHECK (role IN ('admin','operator','viewer')),
    token_hash text NOT NULL UNIQUE,
    invited_by uuid REFERENCES cloud.users(id) ON DELETE SET NULL,
    expires_at timestamptz NOT NULL,
    accepted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON cloud.invitations(workspace_id);

-- who did what to accounts, members, devices (never updated nor deleted by the service)
CREATE TABLE cloud.security_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now(),
    user_id uuid, organization_id uuid, workspace_id uuid, device_id uuid,
    action text NOT NULL, ip text, details jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ON cloud.security_log(workspace_id, at);
CREATE INDEX ON cloud.security_log(user_id, at);

-- ------------------------------------------------------------------ Bridges

CREATE TABLE cloud.devices (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace() REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    name text NOT NULL,
    public_key text NOT NULL UNIQUE,             -- Ed25519; the private key never leaves the Bridge
    status text NOT NULL CHECK (status IN ('pending','active','revoked')),
    app_version text, platform text,
    policy jsonb NOT NULL DEFAULT '{}',          -- what the Bridge accepts, as it declares it (decided locally)
    approved_by uuid REFERENCES cloud.users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    approved_at timestamptz, revoked_at timestamptz,
    last_seen_at timestamptz,
    epoch text, acked_seq bigint NOT NULL DEFAULT 0,
    UNIQUE (workspace_id, id)
);

CREATE TABLE cloud.pairing_codes (
    code_hash text PRIMARY KEY,
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace() REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    created_by uuid REFERENCES cloud.users(id) ON DELETE CASCADE,
    device_id uuid,                              -- set when used: a code works once
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- commands sent to a Bridge (closed list, see printos/bridge/protocol.py)
CREATE TABLE cloud.device_commands (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace(),
    device_id uuid NOT NULL,
    user_id uuid REFERENCES cloud.users(id) ON DELETE SET NULL,
    name text NOT NULL, args jsonb NOT NULL DEFAULT '{}',
    status text NOT NULL CHECK (status IN ('sent','ok','error','refused','unknown')),
    message text,
    created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, finished_at timestamptz,
    FOREIGN KEY (workspace_id, device_id) REFERENCES cloud.devices(workspace_id, id) ON DELETE CASCADE
);
CREATE INDEX ON cloud.device_commands(workspace_id, created_at);

-- events already applied: a Bridge resends what was not acknowledged
CREATE TABLE cloud.device_events (
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace(),
    device_id uuid NOT NULL,
    epoch text NOT NULL, seq bigint NOT NULL,
    type text NOT NULL, received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (device_id, epoch, seq),
    FOREIGN KEY (workspace_id, device_id) REFERENCES cloud.devices(workspace_id, id) ON DELETE CASCADE
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['devices','pairing_codes','device_commands','device_events'] LOOP
        EXECUTE format('ALTER TABLE cloud.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant ON cloud.%I USING (workspace_id = cloud.current_workspace()) '
                       'WITH CHECK (workspace_id = cloud.current_workspace())', t);
    END LOOP;
END $$;
-- before its workspace is known, a Bridge sees only its own record, or the code it was given
CREATE POLICY own_device ON cloud.devices FOR SELECT USING (id = cloud.current_device());
CREATE POLICY own_code ON cloud.pairing_codes FOR SELECT USING (code_hash = cloud.current_code());

GRANT USAGE ON SCHEMA cloud TO __APP_ROLE__;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA cloud TO __APP_ROLE__;
REVOKE UPDATE, DELETE ON cloud.security_log FROM __APP_ROLE__;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA cloud TO __APP_ROLE__;
