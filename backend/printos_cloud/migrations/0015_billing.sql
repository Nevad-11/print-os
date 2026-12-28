-- What is known of a subscription paid through Stripe (printos_cloud/billing.py). Prices and cards stay at Stripe.
ALTER TABLE cloud.subscriptions
    ADD COLUMN provider_status text,                 -- as the provider says it: "unpaid" and "canceled" both give no right here
    ADD COLUMN ends_at timestamptz,                  -- cancelled, but paid until then
    ADD COLUMN checked_at timestamptz,               -- last time the state was read from the provider
    ADD COLUMN revision bigint NOT NULL DEFAULT 0;   -- two readings at once: the older one must not win
-- 'stripe' or 'stripe-test': a customer of the test mode does not exist in the other one
CREATE UNIQUE INDEX one_organisation_per_customer ON cloud.subscriptions(provider, provider_customer);
CREATE INDEX ON cloud.subscriptions(checked_at) WHERE provider_customer IS NOT NULL;

-- Events already dealt with: Stripe may send one several times.
CREATE TABLE cloud.billing_events (
    id text PRIMARY KEY,
    type text NOT NULL,
    organization_id uuid NOT NULL REFERENCES cloud.organizations(id) ON DELETE CASCADE,
    received_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON cloud.billing_events(received_at);
CREATE INDEX ON cloud.billing_events(organization_id);
GRANT SELECT, INSERT, DELETE ON cloud.billing_events TO __APP_ROLE__;
