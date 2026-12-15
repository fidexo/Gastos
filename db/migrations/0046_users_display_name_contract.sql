BEGIN;

-- display_name es la unica fuente de nombre de una identidad. Contiene el
-- nombre completo canonico; los nombres cortos se derivan en la aplicacion y
-- nunca se persisten como alias.
ALTER TABLE fincheck.users
    ALTER COLUMN display_name DROP DEFAULT,
    ADD CONSTRAINT users_display_name_nonblank_ck
        CHECK (btrim(display_name) <> '');

COMMENT ON COLUMN fincheck.users.display_name IS
    'Nombre completo canonico de la persona (nombre y apellido). Fuente unica para full_name; first_name se deriva en la aplicacion.';

COMMIT;
