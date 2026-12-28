-- What an analysis draws over a file sent to the assistant goes with that file, like the file itself (0010).
CREATE OR REPLACE FUNCTION workshop.attachment_deleted() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
    AS $$ BEGIN
        DELETE FROM workshop.files WHERE workspace_id = OLD.workspace_id
            AND key IN ('attachments/' || OLD.path, 'analysis/att-' || OLD.id || '.json');
        RETURN NULL;
    END $$;
