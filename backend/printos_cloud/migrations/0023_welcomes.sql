-- The person who runs the service invites someone who belongs to no workspace yet (`printos_cloud invite`, operate.py).
CREATE TABLE cloud.welcomes (
    email_key text PRIMARY KEY, email text NOT NULL,
    token_hash text NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
-- written by the owner role only; the service reads it, and removes what has served
GRANT SELECT, DELETE ON cloud.welcomes TO __APP_ROLE__;
