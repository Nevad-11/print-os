-- AI assistant. A conversation belongs to the person who has it: the other members of the workspace do not see it,
-- not even its administrators. The database says so, on top of the workspace.
ALTER TABLE workshop.conversations ADD COLUMN owner_id uuid NOT NULL DEFAULT cloud.current_user_id()
    REFERENCES cloud.users(id) ON DELETE CASCADE;
ALTER TABLE workshop.attachments ADD COLUMN owner_id uuid NOT NULL DEFAULT cloud.current_user_id()
    REFERENCES cloud.users(id) ON DELETE CASCADE;
CREATE INDEX ON workshop.conversations(owner_id);
CREATE INDEX ON workshop.attachments(owner_id);
CREATE POLICY own ON workshop.conversations AS RESTRICTIVE USING (owner_id = cloud.current_user_id())
    WITH CHECK (owner_id = cloud.current_user_id());
CREATE POLICY own ON workshop.attachments AS RESTRICTIVE USING (owner_id = cloud.current_user_id())
    WITH CHECK (owner_id = cloud.current_user_id());
-- these two follow the conversation, which is read here through the policy above
CREATE POLICY own ON workshop.messages AS RESTRICTIVE
    USING (EXISTS (SELECT 1 FROM workshop.conversations c WHERE c.id = conversation_id));
CREATE POLICY own ON workshop.search_index AS RESTRICTIVE
    USING (kind <> 'conversation' OR EXISTS (SELECT 1 FROM workshop.conversations c WHERE c.id = ref_id));

-- What is sent to the assistant goes with the conversation: the record, its file (0005 then removes the content) and
-- what the search kept of it.
ALTER TABLE workshop.attachments DROP CONSTRAINT attachments_workspace_id_conversation_id_fkey,
    ADD FOREIGN KEY (workspace_id, conversation_id) REFERENCES workshop.conversations(workspace_id, id) ON DELETE CASCADE,
    ADD CONSTRAINT of_a_conversation CHECK (conversation_id IS NOT NULL);
CREATE INDEX ON workshop.attachments(workspace_id, conversation_id);
CREATE FUNCTION workshop.conversation_deleted() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
    AS $$ BEGIN
        DELETE FROM workshop.search_index WHERE workspace_id = OLD.workspace_id AND kind = 'conversation' AND ref_id = OLD.id;
        RETURN NULL;
    END $$;
CREATE TRIGGER conversation_deleted AFTER DELETE ON workshop.conversations FOR EACH ROW EXECUTE FUNCTION workshop.conversation_deleted();
CREATE FUNCTION workshop.attachment_deleted() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
    AS $$ BEGIN
        DELETE FROM workshop.files WHERE workspace_id = OLD.workspace_id AND key = 'attachments/' || OLD.path;
        RETURN NULL;
    END $$;
CREATE TRIGGER attachment_deleted AFTER DELETE ON workshop.attachments FOR EACH ROW EXECUTE FUNCTION workshop.attachment_deleted();

-- Someone who leaves a workspace leaves nothing that nobody could see or delete any more.
CREATE FUNCTION cloud.member_left() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
    AS $$ BEGIN
        IF TG_TABLE_NAME = 'workspace_members' THEN
            DELETE FROM workshop.conversations c WHERE c.workspace_id = OLD.workspace_id AND c.owner_id = OLD.user_id
                AND NOT EXISTS (SELECT 1 FROM cloud.organization_members m JOIN cloud.workspaces w ON w.organization_id = m.organization_id
                                WHERE w.id = OLD.workspace_id AND m.user_id = OLD.user_id AND m.role IN ('owner', 'admin'));
        ELSE
            DELETE FROM workshop.conversations c USING cloud.workspaces w
                WHERE w.id = c.workspace_id AND w.organization_id = OLD.organization_id AND c.owner_id = OLD.user_id;
        END IF;
        RETURN NULL;
    END $$;
CREATE TRIGGER member_left AFTER DELETE ON cloud.workspace_members FOR EACH ROW EXECUTE FUNCTION cloud.member_left();
CREATE TRIGGER member_left AFTER DELETE ON cloud.organization_members FOR EACH ROW EXECUTE FUNCTION cloud.member_left();

-- What the conversations of a workspace weigh, everyone's: they count in its storage. Only the total can be read.
CREATE FUNCTION workshop.conversations_size() RETURNS double precision LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
    AS $$ SELECT coalesce(sum(octet_length(native)), 0)::float8 FROM workshop.conversations WHERE workspace_id = cloud.current_workspace() $$;
REVOKE ALL ON FUNCTION workshop.conversation_deleted(), workshop.attachment_deleted(), cloud.member_left(), workshop.conversations_size() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION workshop.conversations_size() TO __APP_ROLE__;

-- What a workspace asked for, month by month (UTC). No reference to the person: the count stays when an account is deleted.
CREATE TABLE cloud.assistant_usage (
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace() REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    month date NOT NULL DEFAULT date_trunc('month', now() AT TIME ZONE 'UTC')::date,
    user_id uuid NOT NULL DEFAULT cloud.current_user_id(),
    messages integer NOT NULL DEFAULT 0,
    tokens_in bigint NOT NULL DEFAULT 0,         -- everything the model read, cache included
    tokens_out bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (workspace_id, month, user_id)
);

-- Keys of AI providers, encrypted by the service (vault.py): its key is not in the database.
CREATE TABLE cloud.workspace_secrets (
    workspace_id uuid NOT NULL DEFAULT cloud.current_workspace() REFERENCES cloud.workspaces(id) ON DELETE CASCADE,
    name text NOT NULL,
    value bytea NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, name)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['assistant_usage','workspace_secrets'] LOOP
        EXECUTE format('ALTER TABLE cloud.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant ON cloud.%I USING (workspace_id = cloud.current_workspace()) '
                       'WITH CHECK (workspace_id = cloud.current_workspace())', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT, UPDATE ON cloud.assistant_usage TO __APP_ROLE__;
GRANT SELECT, INSERT, UPDATE, DELETE ON cloud.workspace_secrets TO __APP_ROLE__;
