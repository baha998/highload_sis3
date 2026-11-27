CREATE SCHEMA outbox_lab;

CREATE TABLE outbox_lab.bounds (
    name name PRIMARY KEY,
    lower_bound timestamptz NOT NULL,
    upper_bound timestamptz NOT NULL UNIQUE,
    CHECK (lower_bound < upper_bound)
);

CREATE FUNCTION outbox_lab.ensure_partitions(first_day date,last_day date,grain text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE
    step integer;
    start_day date;
    suffix text;
    child_name name;
    lo timestamptz;
    hi timestamptz;
BEGIN
    IF grain NOT IN ('daily','weekly') OR first_day IS NULL OR last_day IS NULL
        OR last_day<first_day OR last_day-first_day>120 THEN
        RAISE EXCEPTION 'invalid partition range or grain';
    END IF;
    step:=CASE WHEN grain='daily' THEN 1 ELSE 7 END;
    start_day:=CASE WHEN step=1 THEN first_day ELSE date_trunc('week',first_day::timestamp)::date END;
    LOCK TABLE ONLY outbox_lab.events IN ACCESS EXCLUSIVE MODE;
    WHILE start_day<=last_day LOOP
        lo:=start_day::timestamp AT TIME ZONE 'UTC';
        hi:=(start_day+step)::timestamp AT TIME ZONE 'UTC';
        suffix:=to_char(start_day,'YYYYMMDD');
        child_name:='events_'||suffix;
        IF NOT EXISTS (SELECT FROM outbox_lab.bounds b WHERE b.name=child_name
                       AND b.lower_bound=lo AND b.upper_bound=hi) THEN
            EXECUTE format('CREATE TABLE outbox_lab.%I PARTITION OF outbox_lab.events FOR VALUES FROM (%L) TO (%L)',child_name,lo,hi);
            INSERT INTO outbox_lab.bounds VALUES(child_name,lo,hi);
        END IF;
        start_day:=start_day+step;
    END LOOP;
END $$;

CREATE FUNCTION outbox_lab.drop_expired(partition_name name,cutoff timestamptz)
RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE
    upper_at timestamptz;
    pending boolean;
    child oid;
BEGIN
    -- Block new routed inserts before checking, then wait for existing direct child writers.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'partition cleanup requires read committed isolation';
    END IF;
    LOCK TABLE ONLY outbox_lab.events IN ACCESS EXCLUSIVE MODE;
    SELECT b.upper_bound INTO upper_at FROM outbox_lab.bounds b WHERE b.name=partition_name;
    IF upper_at IS NULL OR cutoff IS NULL OR upper_at>cutoff THEN
        RETURN false;
    END IF;
    child:=to_regclass(format('outbox_lab.%I',partition_name));
    IF child IS NULL OR NOT EXISTS (
        SELECT 1 FROM pg_inherits WHERE inhparent='outbox_lab.events'::regclass AND inhrelid=child
    ) THEN
        RAISE EXCEPTION 'registered relation is not a child of outbox_lab.events: %',partition_name;
    END IF;
    EXECUTE format('LOCK TABLE outbox_lab.%I IN ACCESS EXCLUSIVE MODE',partition_name);
    EXECUTE format('SELECT EXISTS (SELECT 1 FROM outbox_lab.%I WHERE processed_at IS NULL)',partition_name) INTO pending;
    IF pending THEN RETURN false; END IF;
    EXECUTE format('DROP TABLE outbox_lab.%I',partition_name);
    DELETE FROM outbox_lab.bounds WHERE name=partition_name;
    RETURN true;
END $$;
