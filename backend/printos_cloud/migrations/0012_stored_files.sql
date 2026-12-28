-- A print started from a file already on the machine: asked like the others, with nothing to fetch and no place in the queue.
ALTER TABLE cloud.print_jobs ALTER COLUMN item_id DROP NOT NULL, ALTER COLUMN file_key DROP NOT NULL,
    ALTER COLUMN size DROP NOT NULL, ALTER COLUMN sha256 DROP NOT NULL,
    ADD CHECK (num_nulls(item_id, file_key, size, sha256) IN (0, 4));
