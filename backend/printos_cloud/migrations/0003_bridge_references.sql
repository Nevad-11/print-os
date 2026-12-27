-- A Bridge names its printers and prints by number and creation date (printos/bridge/protocol.py, Ref): the number
-- alone can be given to something else after a backup is restored in the workshop.
ALTER TABLE workshop.device_printers ALTER COLUMN local_id TYPE text USING local_id::text;
ALTER TABLE workshop.device_prints ALTER COLUMN local_id TYPE text USING local_id::text;
