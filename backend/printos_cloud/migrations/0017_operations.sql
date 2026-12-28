-- What grows without end is forgotten after a while (scheduler.py), and what the service measures of itself (metrics.py).
CREATE INDEX ON cloud.security_log(at);
CREATE INDEX ON cloud.device_events(received_at);
CREATE INDEX ON cloud.device_commands(created_at);
CREATE INDEX ON cloud.print_jobs(finished_at);
CREATE INDEX ON cloud.works(finished_at);
CREATE INDEX ON workshop.printer_events(ts);
CREATE INDEX ON workshop.audit_log(ts);

-- A few thousand rows of each at a time, so that nobody waits; returns how many went. The service, which may not touch the
-- security log, can only ask for this, and never for less than thirty days. workshop_days = 0: the workshops' logs are kept.
CREATE FUNCTION cloud.forget_old(security_days integer, workshop_days integer, at_most integer) RETURNS bigint
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
    AS $$
DECLARE
    n bigint; most bigint := 0;
BEGIN
    DELETE FROM cloud.security_log WHERE ctid = ANY(ARRAY(SELECT ctid FROM cloud.security_log
        WHERE at < now() - make_interval(days => greatest(security_days, 30)) LIMIT at_most));
    GET DIAGNOSTICS n = ROW_COUNT; most := greatest(most, n);
    -- marks of the events already applied: past the last one acknowledged, devices.acked_seq is enough
    DELETE FROM cloud.device_events WHERE ctid = ANY(ARRAY(SELECT ctid FROM cloud.device_events
        WHERE received_at < now() - interval '30 days' LIMIT at_most));
    GET DIAGNOSTICS n = ROW_COUNT; most := greatest(most, n);
    DELETE FROM cloud.device_commands WHERE ctid = ANY(ARRAY(SELECT ctid FROM cloud.device_commands
        WHERE created_at < now() - interval '90 days' LIMIT at_most));
    GET DIAGNOSTICS n = ROW_COUNT; most := greatest(most, n);
    -- traces of what was asked to the Bridges: the prints, slices and simulations themselves are elsewhere, and stay
    DELETE FROM cloud.print_jobs WHERE ctid = ANY(ARRAY(SELECT ctid FROM cloud.print_jobs
        WHERE finished_at < now() - interval '365 days' LIMIT at_most));
    GET DIAGNOSTICS n = ROW_COUNT; most := greatest(most, n);
    DELETE FROM cloud.works WHERE ctid = ANY(ARRAY(SELECT ctid FROM cloud.works
        WHERE status <> 'running' AND finished_at < now() - interval '90 days' LIMIT at_most));
    GET DIAGNOSTICS n = ROW_COUNT; most := greatest(most, n);
    -- addresses of people who were invited
    DELETE FROM cloud.invitations WHERE coalesce(accepted_at, expires_at) < now() - interval '30 days';
    DELETE FROM cloud.pairing_codes WHERE expires_at < now() - interval '1 day';
    IF workshop_days > 0 THEN
        DELETE FROM workshop.printer_events WHERE ctid = ANY(ARRAY(SELECT ctid FROM workshop.printer_events
            WHERE ts < extract(epoch FROM now()) - workshop_days * 86400.0 LIMIT at_most));
        GET DIAGNOSTICS n = ROW_COUNT; most := greatest(most, n);
        DELETE FROM workshop.audit_log WHERE ctid = ANY(ARRAY(SELECT ctid FROM workshop.audit_log
            WHERE ts < extract(epoch FROM now()) - workshop_days * 86400.0 LIMIT at_most));
        GET DIAGNOSTICS n = ROW_COUNT; most := greatest(most, n);
    END IF;
    RETURN most;
END $$;

-- Totals for whoever runs the service: numbers only, of nobody in particular.
CREATE FUNCTION cloud.totals() RETURNS TABLE(name text, value double precision)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
    AS $$
    SELECT 'people', count(*)::float8 FROM cloud.users
    UNION ALL SELECT 'workspaces', count(*) FROM cloud.workspaces
    UNION ALL SELECT 'bridges', count(*) FROM cloud.devices WHERE status = 'active'
    UNION ALL SELECT 'file_bytes', coalesce(sum(size), 0) FROM workshop.files
    UNION ALL SELECT 'files_to_delete', count(*) FROM cloud.files_to_delete
    UNION ALL SELECT 'messages_waiting', count(*) FROM cloud.outgoing WHERE done_at IS NULL
    UNION ALL SELECT 'messages_oldest_seconds', coalesce(extract(epoch FROM now() - min(created_at)), 0) FROM cloud.outgoing WHERE done_at IS NULL
    UNION ALL SELECT 'messages_given_up_day', count(*) FROM cloud.outgoing WHERE problem IS NOT NULL AND done_at > now() - interval '1 day'
    UNION ALL SELECT 'database_bytes', pg_database_size(current_database()) $$;
REVOKE ALL ON FUNCTION cloud.forget_old(integer, integer, integer), cloud.totals() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cloud.forget_old(integer, integer, integer), cloud.totals() TO __APP_ROLE__;
