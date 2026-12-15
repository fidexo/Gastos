BEGIN;

SET LOCAL lock_timeout = '5s';

-- H1 de la auditoría 7-sep-26: hoy conviven DOS índices únicos sobre
-- fincheck.categories para categorías de usuario -- categories_user_name_uq
-- (0001, sobre lower(name), case-insensitive) y categories_user_id_name_uq
-- (0011, sobre name exacto, agregado sin notar que el de 0001 ya cubría el
-- caso "sin ningún constraint único por usuario" que decía su comentario).
-- services/personal_data_db.py::agregar_categoria_propia apunta su
-- ON CONFLICT (user_id, name) al índice exacto de la 0011 -- si alguien
-- agrega "mascotas" cuando ya existe "Mascotas", el ON CONFLICT no lo
-- atrapa (nombres distintos) pero el índice case-insensitive de la 0001 SÍ
-- lo bloquea, y el resultado es un psycopg.errors.UniqueViolation sin
-- manejar en vez del no-op silencioso que el código asume. Verificado
-- contra producción (7-sep-26): 0 categorías duplicadas case-insensitive
-- hoy, así que este DROP no requiere reconciliar datos primero.
--
-- Se elimina el índice exacto (redundante y más permisivo) y se deja el
-- case-insensitive como única fuente de verdad -- coincide con el criterio
-- de lectura ya usado en personal_data_db.py::resolver_categoria/
-- listar_categorias (ambos comparan con lower()). El código que apunta el
-- ON CONFLICT al nuevo índice se actualiza en el mismo commit que esta
-- migración, no por separado, para no dejar una ventana con el código
-- viejo corriendo contra el índice ya borrado.
DROP INDEX IF EXISTS fincheck.categories_user_id_name_uq;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0049_categories_drop_exact_duplicate_index')
ON CONFLICT (version) DO NOTHING;

COMMIT;
