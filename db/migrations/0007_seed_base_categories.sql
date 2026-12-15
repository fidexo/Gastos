BEGIN;

-- Catalogo base universal, espejo de CATEGORIAS_BASE en finance/constants.py.
-- Filas globales (user_id NULL, is_base true), visibles para todos los
-- usuarios via la policy categories_read existente.
INSERT INTO fincheck.categories (name, is_base, user_id)
SELECT name, true, NULL
FROM unnest(ARRAY[
    'Hogar', 'Supermercado', 'Farmacia', 'Carnicería', 'Servicios casa',
    'Internet', 'Celular', 'Servicios digitales', 'Transportes', 'Seguros',
    'Comidas salidas', 'Ropa', 'Espectáculos', 'Regalos', 'Viajes',
    'Trámites', 'Desconocido', 'Ajustes'
]) AS name
ON CONFLICT DO NOTHING;

INSERT INTO fincheck.schema_migrations(version)
VALUES ('0007_seed_base_categories')
ON CONFLICT (version) DO NOTHING;

COMMIT;
