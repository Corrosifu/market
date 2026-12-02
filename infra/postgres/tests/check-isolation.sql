-- Contrôle sans secret : exécuter avec psql -v ON_ERROR_STOP=1 -U postgres -d market.
DO $$
DECLARE
    schemas text[] := ARRAY['auth', 'orders', 'inventory', 'payment', 'delivery', 'realtime'];
    own_schema text;
    other_schema text;
    service_role text;
BEGIN
    FOREACH own_schema IN ARRAY schemas LOOP
        service_role := own_schema || '_svc';
        IF NOT EXISTS (
            SELECT 1 FROM pg_roles
            WHERE rolname = service_role AND rolcanlogin
              AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole
              AND NOT rolreplication AND NOT rolbypassrls
        ) THEN
            RAISE EXCEPTION 'Rôle de connexion trop privilégié ou absent : %', service_role;
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM pg_namespace
            WHERE nspname = own_schema AND nspowner = service_role::regrole
        ) THEN
            RAISE EXCEPTION 'Propriétaire incorrect : %', own_schema;
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM pg_db_role_setting AS settings
            JOIN pg_database AS db ON db.oid = settings.setdatabase
            WHERE db.datname = 'market' AND settings.setrole = service_role::regrole
              AND ('search_path=' || own_schema) = ANY(settings.setconfig)
        ) THEN
            RAISE EXCEPTION 'search_path incorrect pour % dans market', service_role;
        END IF;
        IF NOT has_database_privilege(service_role, 'market', 'CONNECT')
           OR has_database_privilege(service_role, 'market', 'CREATE')
           OR has_database_privilege(service_role, 'market', 'TEMP') THEN
            RAISE EXCEPTION 'Droits de base incorrects : %', service_role;
        END IF;
        IF NOT has_schema_privilege(service_role, own_schema, 'USAGE')
           OR NOT has_schema_privilege(service_role, own_schema, 'CREATE') THEN
            RAISE EXCEPTION 'Schéma propre inutilisable : %', service_role;
        END IF;
        FOREACH other_schema IN ARRAY schemas || ARRAY['public'] LOOP
            IF service_role = 'realtime_svc' AND other_schema = 'delivery' THEN
                CONTINUE;
            END IF;
            IF other_schema <> own_schema AND (
                has_schema_privilege(service_role, other_schema, 'USAGE')
                OR has_schema_privilege(service_role, other_schema, 'CREATE')
            ) THEN
                RAISE EXCEPTION 'Accès croisé interdit : % vers %', service_role, other_schema;
            END IF;
        END LOOP;
    END LOOP;

    IF NOT has_schema_privilege('realtime_svc', 'delivery', 'USAGE')
       OR has_schema_privilege('realtime_svc', 'delivery', 'CREATE, USAGE WITH GRANT OPTION')
       OR NOT has_column_privilege('realtime_svc', 'delivery.hub_occupancy', 'hub_id', 'SELECT')
       OR NOT has_column_privilege('realtime_svc', 'delivery.hub_occupancy', 'capacity', 'SELECT') THEN
        RAISE EXCEPTION 'Droits de schéma ou de lecture de la capacité incorrects pour realtime_svc';
    END IF;

    IF EXISTS (
        SELECT FROM pg_class AS relation
        JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        WHERE namespace.nspname = 'delivery' AND CASE
            WHEN relation.relkind = 'S' THEN
                has_sequence_privilege('realtime_svc', relation.oid, 'USAGE, SELECT, UPDATE')
            WHEN relation.relkind IN ('r', 'p', 'v', 'm', 'f') THEN
                has_table_privilege('realtime_svc', relation.oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')
            ELSE false
        END
    ) OR EXISTS (
        SELECT FROM pg_attribute AS attribute
        JOIN pg_class AS relation ON relation.oid = attribute.attrelid
        JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        WHERE namespace.nspname = 'delivery' AND relation.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND attribute.attnum > 0 AND NOT attribute.attisdropped
          AND (has_column_privilege('realtime_svc', relation.oid, attribute.attnum,
                                    'INSERT, UPDATE, REFERENCES, SELECT WITH GRANT OPTION')
               OR (NOT (relation.relname = 'hub_occupancy' AND attribute.attname IN ('hub_id', 'capacity'))
                   AND has_column_privilege('realtime_svc', relation.oid, attribute.attnum, 'SELECT')))
    ) OR EXISTS (
        SELECT FROM pg_proc AS routine
        JOIN pg_namespace AS namespace ON namespace.oid = routine.pronamespace
        WHERE namespace.nspname = 'delivery' AND has_function_privilege('realtime_svc', routine.oid, 'EXECUTE')
    ) THEN
        RAISE EXCEPTION 'Droits croisés excédentaires dans delivery pour realtime_svc';
    END IF;

    -- Installations sans DASHBOARD_DB_PASSWORD : le rôle est facultatif.
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'dashboard_svc') THEN
        IF NOT EXISTS (
            SELECT FROM pg_roles WHERE rolname = 'dashboard_svc' AND rolcanlogin
              AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole
              AND NOT rolreplication AND NOT rolbypassrls
        ) OR NOT EXISTS (
            SELECT FROM pg_db_role_setting AS settings
            JOIN pg_database AS db ON db.oid = settings.setdatabase
            WHERE db.datname = 'market' AND settings.setrole = 'dashboard_svc'::regrole
              AND 'search_path=realtime' = ANY(settings.setconfig)
        ) OR NOT has_database_privilege('dashboard_svc', 'market', 'CONNECT')
          OR has_database_privilege('dashboard_svc', 'market', 'CREATE, TEMP, CONNECT WITH GRANT OPTION')
          OR NOT has_schema_privilege('dashboard_svc', 'realtime', 'USAGE')
          OR has_schema_privilege('dashboard_svc', 'realtime', 'CREATE, USAGE WITH GRANT OPTION')
          OR NOT has_table_privilege('dashboard_svc', 'realtime.stream_progress', 'SELECT')
          OR NOT has_table_privilege('dashboard_svc', 'realtime.hub_occupancy_window', 'SELECT') THEN
            RAISE EXCEPTION 'Droits de lecture incorrects pour dashboard_svc';
        END IF;

        FOREACH other_schema IN ARRAY array_remove(schemas, 'realtime') || ARRAY['public', 'hive_svc'] LOOP
            IF EXISTS (
                SELECT FROM pg_namespace WHERE nspname = other_schema
                  AND has_schema_privilege('dashboard_svc', oid, 'USAGE, CREATE')
            ) THEN
                RAISE EXCEPTION 'Accès croisé interdit : dashboard_svc vers %', other_schema;
            END IF;
        END LOOP;

        IF EXISTS (
            SELECT FROM pg_class AS relation
            JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
            WHERE namespace.nspname = 'realtime' AND CASE
                WHEN relation.relkind = 'S' THEN
                    has_sequence_privilege('dashboard_svc', relation.oid, 'USAGE, SELECT, UPDATE')
                WHEN relation.relkind IN ('r', 'p', 'v', 'm', 'f') THEN
                    has_table_privilege('dashboard_svc', relation.oid, 'DELETE, TRUNCATE, TRIGGER')
                    OR has_any_column_privilege('dashboard_svc', relation.oid,
                                               'INSERT, UPDATE, REFERENCES, SELECT WITH GRANT OPTION')
                    OR (relation.relname NOT IN ('stream_progress', 'hub_occupancy_window')
                        AND has_any_column_privilege('dashboard_svc', relation.oid, 'SELECT'))
                ELSE false
            END
        ) THEN
            RAISE EXCEPTION 'Droits excédentaires dans realtime pour dashboard_svc';
        END IF;
    END IF;
END;
$$;
