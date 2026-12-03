-- One JSON line that describes the content of a database. backup runs it in the
-- snapshot it dumps; restore and drill run it again and compare.
-- Each table has its row count and an order-independent checksum of its rows.
SELECT jsonb_build_object(
    'alembic_revision', (SELECT version_num FROM public.alembic_version),
    'capacity_violations', (
        SELECT count(*) FROM (
            SELECT s.id
            FROM public.event_sessions s
            JOIN public.participations p
              ON p.session_id = s.id AND p.state IN ('HELD', 'OFFERED', 'CONFIRMED')
            GROUP BY s.id, s.capacity
            HAVING count(p.id) > s.capacity
        ) v
    ),
    'constraints', (
        SELECT count(*) FROM pg_constraint
        WHERE connamespace = 'public'::regnamespace AND conrelid <> 0
    ),
    'indexes', (SELECT count(*) FROM pg_indexes WHERE schemaname = 'public'),
    'triggers', (
        SELECT count(*) FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        WHERE NOT t.tgisinternal AND t.tgenabled = 'O'
          AND c.relnamespace = 'public'::regnamespace
    ),
    'tables', (
        SELECT jsonb_object_agg(relname, jsonb_build_object(
            'rows', (xpath('/row/n/text()', x))[1]::text::bigint,
            'checksum', (xpath('/row/h/text()', x))[1]::text
        ))
        FROM (
            SELECT c.relname, query_to_xml(format(
                'SELECT count(*) AS n, coalesce(sum((''x'' || left(md5(t::text), 16))'
                '::bit(64)::bigint::numeric), 0) AS h FROM public.%I t', c.relname
            ), false, true, '') AS x
            FROM pg_class c
            WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace
        ) q
    )
);
