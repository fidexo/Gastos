BEGIN;

SET LOCAL lock_timeout = '5s';

-- Creada en 0001 para overrides manuales de PROYECCION, nunca se uso desde
-- la migracion a Postgres: 0 filas y ningun codigo la lee ni escribe
-- (auditorias 19-28 nov-26). Su unica dependencia es la policy owner_all,
-- que cae con la tabla.
DROP TABLE IF EXISTS fincheck.projection_overrides;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0069_drop_projection_overrides')
ON CONFLICT (version) DO NOTHING;

COMMIT;
