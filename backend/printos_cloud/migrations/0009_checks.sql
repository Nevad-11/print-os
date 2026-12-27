-- Alerts of the workshops' failure watch (watch.py), remembered by the name their Bridge gives them: told once, and
-- found again when someone says that one of them was a false alarm.
ALTER TABLE workshop.local_rows DROP CONSTRAINT local_rows_kind_check,
    ADD CONSTRAINT local_rows_kind_check CHECK (kind IN ('printer','material','consumable','profile','print','timelapse','check'));
