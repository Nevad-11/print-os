-- Second factor, change of e-mail address (printos_cloud/factor.py, account_security.py).
CREATE TABLE cloud.user_factors (
    user_id uuid PRIMARY KEY REFERENCES cloud.users(id) ON DELETE CASCADE,
    secret bytea NOT NULL,                       -- encrypted (vault.py): the service must compute the codes itself
    confirmed_at timestamptz,                    -- NULL: shown, not yet proved to be in the telephone
    last_step bigint NOT NULL DEFAULT 0,         -- a code serves once, and never one older than the last
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE cloud.recovery_codes (
    user_id uuid NOT NULL REFERENCES cloud.users(id) ON DELETE CASCADE,
    code_hash text NOT NULL,                     -- SHA-256 of 80 random bits; the row goes away with its use
    PRIMARY KEY (user_id, code_hash)
);
GRANT SELECT, INSERT, UPDATE, DELETE ON cloud.user_factors, cloud.recovery_codes TO __APP_ROLE__;

-- change_email: to the new address, `email` is that address; restore_email: to the former one, which it gives back
ALTER TABLE cloud.user_tokens DROP CONSTRAINT user_tokens_purpose_check,
    ADD CONSTRAINT user_tokens_purpose_check CHECK (purpose IN ('verify_email','reset_password','change_email','restore_email')),
    ADD COLUMN email text,
    ADD CONSTRAINT user_tokens_email CHECK ((email IS NOT NULL) = (purpose IN ('change_email','restore_email')));
CREATE INDEX ON cloud.user_tokens(user_id);
