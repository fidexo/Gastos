BEGIN;

SET LOCAL lock_timeout = '5s';

-- Tabla de "adelantos" manuales de PROYECCION (0022, no confundir con la
-- projection_overrides de 0001 que borro 0069). Sin lectores ni escritores
-- desde el 2-sep-26 y con 0 filas en produccion (verificado 4-dic-26): el
-- motivo para conservarla ("auditar lo cargado a mano") ya no aplica. Su
-- unica dependencia es la policy owner_all, que cae con la tabla.
DROP TABLE IF EXISTS fincheck.proyeccion_overrides;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0070_drop_proyeccion_overrides')
ON CONFLICT (version) DO NOTHING;

COMMIT;
