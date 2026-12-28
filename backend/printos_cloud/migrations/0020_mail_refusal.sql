-- No more e-mails of a workspace, in one click and without signing in (RFC 8058): each person has an address of their own
-- for each workspace, written in the e-mails that they receive. It can do nothing else.
CREATE TABLE cloud.mail_links (
    token uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES cloud.users(id) ON DELETE CASCADE,
    UNIQUE (workspace_id, user_id)
);
CREATE INDEX ON cloud.mail_links(user_id);
ALTER TABLE cloud.mail_links ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON cloud.mail_links USING (workspace_id = cloud.current_workspace()) WITH CHECK (workspace_id = cloud.current_workspace());
GRANT SELECT, INSERT ON cloud.mail_links TO __APP_ROLE__;

-- The name of the workspace that writes no more to that person; nothing when the address is not one of ours.
CREATE FUNCTION cloud.refuse_mail(given uuid) RETURNS text
    LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ INSERT INTO cloud.email_refusals(workspace_id, user_id) SELECT l.workspace_id, l.user_id FROM cloud.mail_links l WHERE l.token = given ON CONFLICT DO NOTHING;
          SELECT w.name FROM cloud.mail_links l JOIN cloud.workspaces w ON w.id = l.workspace_id WHERE l.token = given $$;
REVOKE ALL ON FUNCTION cloud.refuse_mail(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cloud.refuse_mail(uuid) TO __APP_ROLE__;
