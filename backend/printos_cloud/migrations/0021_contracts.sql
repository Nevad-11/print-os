-- The end of a paid contract, asked for from the service itself (printos_cloud/contracts.py).
ALTER TABLE cloud.subscriptions
    ADD COLUMN started_at timestamptz,               -- the days to withdraw are counted from there
    ADD COLUMN period_start timestamptz,
    ADD COLUMN renewal_told timestamptz;             -- the period_end that its customer has been reminded of

-- What someone asked for, written down before Stripe is told: it counts from that moment, even if Stripe does not answer.
CREATE TABLE cloud.contract_ends (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES cloud.organizations(id) ON DELETE CASCADE,
    user_id uuid REFERENCES cloud.users(id) ON DELETE SET NULL,
    kind text NOT NULL CHECK (kind IN ('termination','withdrawal')),
    provider text NOT NULL,                          -- 'stripe' or 'stripe-test'
    subscription text NOT NULL,
    plan text NOT NULL,                              -- its name that day
    name text NOT NULL, email text NOT NULL,         -- as typed: who asks, and where the acknowledgement goes
    lang text NOT NULL,
    asked_at timestamptz NOT NULL DEFAULT now(),
    ends_at timestamptz NOT NULL,
    done_at timestamptz,                             -- Stripe has done it
    refunded bigint, currency text,                  -- smallest unit of the currency
    told_at timestamptz,                             -- the acknowledgement has left
    problem text
);
CREATE UNIQUE INDEX one_request_at_a_time ON cloud.contract_ends(organization_id, kind) WHERE done_at IS NULL;
CREATE INDEX ON cloud.contract_ends(organization_id);
CREATE INDEX ON cloud.contract_ends(user_id);
CREATE INDEX ON cloud.contract_ends(asked_at) WHERE done_at IS NULL OR told_at IS NULL;
GRANT SELECT, INSERT, UPDATE ON cloud.contract_ends TO __APP_ROLE__;

ALTER TABLE cloud.user_tokens DROP CONSTRAINT user_tokens_purpose_check,
    ADD CONSTRAINT user_tokens_purpose_check CHECK (purpose IN ('verify_email','reset_password','change_email','restore_email','end_contract'));
