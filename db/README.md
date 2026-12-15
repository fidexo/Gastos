# Base de datos de Fincheck

Esta carpeta contiene migraciones PostgreSQL portables. Supabase es el
proveedor inicial, pero el esquema no depende de sus tablas de autenticación.

## Reglas

- Aplicar los archivos de `migrations/` en orden lexicográfico.
- Cada request del backend debe abrir una transacción y ejecutar
  `SELECT fincheck.set_request_context(:user_id, :is_admin)` antes de acceder
  a datos. `SET LOCAL` evita que el contexto se filtre a otra conexión del pool.
- El rol normal del backend debe respetar RLS y recibir permiso explícito para
  ejecutar `set_request_context`, `activate_user` y `record_access_attempt`.
  Esas funciones nacen sin permisos para `PUBLIC`; los grants se configuran al
  crear el rol real del proyecto. El rol de migraciones no se usa en requests.
- Nunca otorgar `INSERT`, `UPDATE` ni `DELETE` directo sobre `audit_events` al
  rol del backend. El historial se escribe únicamente mediante triggers.
- Los tokens OAuth continúan cifrados por la aplicación antes de persistirse.
- Los dumps incluyen solamente el esquema `fincheck`; archivos temporales de
  PDFs nunca se guardan en PostgreSQL.

## Aplicación inicial

Con una conexión PostgreSQL administrativa:

```powershell
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0001_fincheck_foundation.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0002_fincheck_backend_role.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0003_allow_admin_role_testing.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0004_identity_lookup_and_rate_limit.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0005_fincheck_app_membership.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0006_database_hardening.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0007_seed_base_categories.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0008_transactions_source_ref_unique.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0009_shared_ledger_recurrences_and_closures.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0010_shared_ledger_source_ref.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0011_personal_mirror_gaps.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0012_family_payments.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0013_manual_charges.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0014_users_group_co_member_read.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0015_shared_ledger_settlement_atomicity.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0016_backfill_schema_migration_history.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0017_protect_user_privilege_fields.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0018_shared_recurrence_materialization.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0019_users_placeholder_claim.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0020_expected_email_no_pisa_usuario_real.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0021_economic_indicators.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0022_proyeccion_overrides.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0024_card_signatures.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0025_pdf_line_patterns.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0026_audit_titular_user_id.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0027_card_pending.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0028_card_pending_mes_str.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0029_asignar_email_integrante.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0030_transactions_external_ref.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0031_card_aliases.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0032_detected_movements.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0033_projection_actual_snapshots.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0034_manual_charges_normalized_concept.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0035_transactions_payment_rail.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0036_unique_active_additional_lumps.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0037_transactions_user_source_external_ref_index.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0038_pdf_master_resumen_identity.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0039_schema_audit_hardening.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0040_missing_audit_triggers.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0041_card_nickname.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0042_manual_charge_concepts.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0043_pending_changes.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0044_drop_unused_merchant_name.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0045_schema_migrations_read_policy.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0046_users_display_name_contract.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0047_transactions_shared_with_user_id.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0048_drop_transactions_shared_with.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0049_categories_drop_exact_duplicate_index.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0050_watcher_seen_items.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0051_fincheck_app_connection_limit.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0052_mutual_connection_requests.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0053_transactions_es_compra_cuotas.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0054_manual_charge_concept_versions.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0055_card_aliases_sinonimos_y_backfill.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0056_backfill_card_id_via_alias.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0057_manual_charge_concept_due_day.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0058_close_versions_for_already_archived_concepts.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0059_backfill_family_payments_concept.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0060_pending_changes_idempotency_key.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0061_card_backfill_ambiguity_review.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0062_oauth_single_active_connection.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0063_rls_backfill_review_tables.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0064_drop_legacy_transactions_external_ref_index.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0065_detected_movements_pdf_reconciliation.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0066_card_statements_next_closing_date.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0067_detected_movements_reconciliation_fk_compuesta.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0068_drop_projection_actual_snapshots.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0069_drop_projection_overrides.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0070_drop_proyeccion_overrides.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0071_detected_movements_vinculado.sql
psql $env:DATABASE_URL -v ON_ERROR_STOP=1 -f db/migrations/0072_transactions_replaced_by.sql
```

`0007` carga las 18 categorías base (espejo de `CATEGORIAS_BASE` en
`finance/constants.py`) como filas globales (`is_base=true`, `user_id NULL`),
para que `activate_user` deje a cualquier usuario nuevo con categorías
visibles desde el primer momento.

No ejecutar este comando contra producción hasta crear el proyecto, revisar la
región, configurar backups y ensayar primero en el proyecto de desarrollo.

### Despliegue escalonado de `0037`

Era un procedimiento operativo de la instancia original (backfill de marcadores
GCS y gates de rollback); en una base nueva basta con aplicar la migración en orden.

En una base nueva, el listado anterior se aplica completo antes de levantar la
aplicación. En producción, `0037` y el código que usa el nuevo conflict target
requieren este orden estricto:

1. Aplicar `0037_transactions_user_source_external_ref_index.sql` sin retirar
   `transactions_source_external_ref_uq`.
2. Verificar que el índice nuevo existe y es válido:

   ```sql
   SELECT indisvalid
   FROM pg_index
   WHERE indexrelid =
     'fincheck.transactions_user_source_external_ref_uq'::regclass;
   ```

   Debe devolver exactamente una fila con `indisvalid = true`.
3. Recién entonces desplegar el código cuyo `ON CONFLICT` usa
   `(user_id, source, external_ref)`.

El índice viejo permanece durante todo este release como vía de rollback. No se
lo debe retirar hasta completar un soak productivo, confirmar que ninguna
revisión anterior sigue activa o alcanzable y preparar un release posterior
separado. Esa retirada no forma parte de `0037`. La retiró `0064`, aplicada en
producción el 6-oct-26: hoy el único arbitro es el índice por usuario.

`0002` crea solamente el rol de permisos `fincheck_backend`, sin login ni
contraseña. El usuario de conexión de Cloud Run se crea por separado con una
contraseña generada para ese servicio y se hace miembro de ese rol. Nunca se
usa la contraseña administrativa `postgres` en la aplicación.

Antes de `0005`, crear `fincheck_app` como rol `LOGIN` sin ningún privilegio
administrativo. La contraseña se configura fuera de las migraciones con
`scripts/prepare_fincheck_app_password.py`, que emite solamente un verificador
SCRAM; la contraseña original no queda en SQL Editor, Git ni archivos locales.

`0003` permite que el administrador `postgres` asuma temporalmente ese rol
limitado para ejecutar los smoke tests de RLS desde SQL Editor. No otorga al
backend ningún privilegio adicional.

`0006` activa RLS en la tabla privada de versiones, fija el `search_path` de
las funciones auxiliares y revoca la ejecución pública de funciones de trigger.
No mueve `pg_trgm` fuera de `public`: hacerlo sobre una extensión ya instalada
es un cambio separado y no aporta exposición mientras `public` no recibe acceso
al esquema privado `fincheck`.

## Backup gratuito

El workflow `.github/workflows/database-backup.yml` genera diariamente un dump,
lo restaura en PostgreSQL 17 descartable para comprobarlo, lo cifra con AES-256
y conserva únicamente el archivo cifrado como artifact durante 14 días.

Este workflow y los dos `cron-*.yml` necesitan los secrets de Actions que
lista el README (sección "Usarlo como base para tu propia app").

Los tests de `tests/test_database_foundation.py` comprueban la estructura del
workflow y evitan que se eliminen accidentalmente sus pasos o flags críticas;
no ejecutan `pg_dump`/`pg_restore`. La garantía de restauración real proviene
del job de GitHub Actions y del ensayo manual descrito al final de esta sección,
no de pytest. Ambas capas son complementarias.

Antes de habilitarlo hay que crear estos secretos del repositorio:

- `FINCHECK_DATABASE_BACKUP_URL`: URL **Session pooler** de Supabase, puerto
  5432, con el usuario administrativo `postgres.<project-ref>`. El rol limitado
  `fincheck_app` respeta RLS y no puede respaldar las filas privadas de todos
  los usuarios. GitHub Actions no ofrece IPv6 y la conexión directa del plan
  gratuito es IPv6; no usar el pooler transaccional del puerto 6543 para
  `pg_dump`. Este secreto es exclusivo del backup y nunca se configura en
  Cloud Run.
- `FINCHECK_BACKUP_ENCRYPTION_KEY`: frase larga y aleatoria guardada también
fuera de GitHub. Perderla vuelve irrecuperables los dumps.

El dump preserva los ACL del esquema. La restauración descartable recrea los
roles sin contraseñas y reconstruye explícitamente la membresía
`fincheck_app -> fincheck_backend`, porque usuarios, contraseñas y membresías
son objetos del clúster y no forman parte de un dump limitado al esquema.

El esquema usa GitHub Actions y artifacts dentro de sus cuotas gratuitas; si el
repositorio supera esas cuotas, el job se detendrá en vez de contratar recursos
por su cuenta. La primera ejecución debe hacerse manualmente y descargarse para
ensayar una restauración fuera del workflow antes de confiar en la automatización.
