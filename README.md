# Fincheck

Personal and household finance tracker: logs expenses (cards, cash,
transfers), imports credit-card statement PDFs, keeps its own shared-expense
ledger (who owes whom), projects income and spending, and categorizes with a
dictionary that learns from the user's choices.

Product and design principles: [PRODUCT.md](PRODUCT.md) · visual system:
[DESIGN.md](DESIGN.md).

> The app's UI, the code identifiers, the comments and the `Skills/` docs are
> in Spanish (Argentina). This README is the English entry point.

## Stack

| Layer | Technology |
|---|---|
| Frontend | React + Vite, Tailwind, shadcn/radix components, PWA (`webapp/frontend`) |
| Backend | FastAPI on Python 3.13 (`webapp/backend`), served by uvicorn |
| Data | PostgreSQL on Supabase, with per-user RLS (`db/`), the only source of truth |
| Integrations | Mercado Pago, Gmail (bank notification emails), BCRA/DolarAPI, Telegram (notifications only), Google Sheets (legacy mirror) |
| Hosting | One Docker image on Cloud Run; Firebase Hosting rewrites everything to that service |

## Layout

```
webapp/backend/    FastAPI API (routers, auth, user context)
webapp/frontend/   React SPA
services/          domain logic and access to Postgres/Sheets/external APIs
finance/           bank PDF and email parsers, ledger, utilities
db/migrations/     SQL migrations, applied in lexicographic order (see db/README.md)
scripts/           operational tools and one-off migrations already run
tests/             backend tests (pytest); frontend tests live next to each component
Skills/            per-subsystem docs (business rules, gotchas, history)
```

## Local setup

Requirements: Python 3.13 and Node 20.

```bash
python -m venv .venv          # deploy.ps1 expects .venv\Scripts\python.exe
.venv\Scripts\activate        # on macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
npm install --prefix webapp/frontend
```

Configuration is read from a `.env` file at the repo root: copy
[.env.example](.env.example), which is already enough to run the tests (each
variable is documented in [config.py](config.py)). The minimum to run the
webapp against your own database is `DATABASE_URL` and `BOT_OWNER_USER_ID`.
Google login turns on only once `GOOGLE_OAUTH_CLIENT_ID`,
`GOOGLE_OAUTH_CLIENT_SECRET`, `SESSION_SECRET_KEY` and either
`USUARIOS_WEBAPP` or `DATABASE_AUTH_ENABLED` are set. Without login, the API
acts as `ALLOWED_GOOGLE_EMAIL`. Never commit the `.env`.

```bash
uvicorn webapp.backend.main:app --reload --port 8000
npm run dev --prefix webapp/frontend
```

## Tests

```bash
python scripts/test_compacto.py backend
python scripts/test_compacto.py frontend
```

The normal suite never connects to a real database (`tests/conftest.py`
enforces it). Three integration tests are opt-in: they only run with
`DATABASE_URL` set and `FINCHECK_ALLOW_PROD_DB_TEST=I_UNDERSTAND`, and roll
back their writes.

## Deploy

`deploy.ps1` runs the tests, checks that the production migrations are
applied, deploys to Cloud Run and only then moves traffic to the new
revision. Migrations are applied separately, before deploying.

## Using it as a base for your own app

This code started as one household's finance app in Argentina and is
published as a starting point, with no real data: the names, amounts, emails
and cards in the tests and docs are fictitious. MIT license (see
[LICENSE](LICENSE)).

Steps to run your own instance:

1. **Database.** Create a Supabase project (or any Postgres 15+) and apply
   `db/migrations/` in order, following [db/README.md](db/README.md) (it
   covers the app role and the RLS policies). A fresh install from an empty
   database hasn't been tested end to end: if a migration fails, it's usually
   an extension or a role that has to be created first.
2. **Local config.** Copy `.env.example` to `.env` and fill in at least
   `DATABASE_URL` and `BOT_OWNER_USER_ID` (your user's `id` in
   `fincheck.users`). That runs the webapp without login, for local testing
   only: the shared-expense ledger (`/api/ledger`, the Compartido screens)
   needs login and answers 503 without it. Google login and the Mercado
   Pago/Gmail connections need the variables commented there.
   The migrations don't create any user. Without login, create one by hand
   and use the returned id as `BOT_OWNER_USER_ID`:
   `SELECT fincheck.activate_user('local-owner', 'you@example.com', 'Your name');`
   Don't reuse that email for a Google login later: emails are unique, so the
   Google sign-in would fail. Pick one mode per database. With Google login (`DATABASE_AUTH_ENABLED=true`), the first sign-in
   creates the user after entering the access keyword whose hash is in
   `ACCESS_INVITE_SECRET_HASH`; then copy that user's id from
   `fincheck.users`.
3. **Deploy (optional).** `deploy.ps1` uses Google Cloud Run and reads your
   settings from environment variables: `FINCHECK_GCP_PROJECT`,
   `FINCHECK_URL` and optionally `FINCHECK_REGION` and `FINCHECK_SERVICIO`.
   The production `DATABASE_URL` is read from Secret Manager, secret
   `fincheck-database-url`. For Firebase Hosting, replace `mi-proyecto-gcp`
   and `mi-sitio-firebase` in `.firebaserc`.

   `deploy.ps1` does **not** set the service's runtime configuration: it
   reads `DATABASE_URL` only to check the migrations and then runs
   `gcloud run deploy` without env vars or secrets. Before the first deploy,
   set them on the Cloud Run service once (console, or
   `gcloud run services update --set-env-vars/--set-secrets`); later deploys
   keep them. Set at least:
   - `TELEGRAM_TOKEN`, `GOOGLE_CREDENTIALS`, `SHEET_ID`, `ANTHROPIC_API_KEY`
     (checked at startup by `config.py`; if you don't use Telegram, Sheets or
     Anthropic, placeholder values let it start and those features won't
     work);
   - `DATABASE_URL` (use a secret), and `BOT_OWNER_USER_ID` (not
     checked at startup, but the app needs it);
   - full Google login: `GOOGLE_OAUTH_CLIENT_ID`,
     `GOOGLE_OAUTH_CLIENT_SECRET`, `SESSION_SECRET_KEY`, and
     `DATABASE_AUTH_ENABLED=true` with `ACCESS_INVITE_SECRET_HASH` (or
     `USUARIOS_WEBAPP`); the open no-login mode is blocked in production;
   - `OAUTH_TOKEN_ENCRYPTION_KEY`;
   - `WEBAPP_FRONTEND_URL` set to your public URL (the trusted host defaults
     to its host; override with `WEBAPP_TRUSTED_HOSTS` if needed).
   `config.py` and `.env.example` list the optional ones (Mercado Pago,
   background PDF import).
4. **Scheduled jobs (optional).** The workflows in `.github/workflows/` (BCRA
   indicators, ledger recurrences and database backup) need the secrets
   `FINCHECK_CLOUD_RUN_URL`, `FINCHECK_CRON_SECRET`,
   `FINCHECK_DATABASE_BACKUP_URL` and `FINCHECK_BACKUP_ENCRYPTION_KEY`. The
   cron endpoints also need the same value as `FINCHECK_CRON_SECRET` set on
   the Cloud Run service as `CRON_SECRET`; without it they answer 503. Keep
   the backup encryption key outside GitHub too: without it backups can't be
   restored.

Worth knowing before adapting it:

- The statement and email importers are built for Argentine banks (Banco
  Nación Visa/Mastercard, Santander, Mercado Pago). Other banks need new
  parsers in `finance/`.
- There's leftover code from when the data lived in Google Sheets
  (`services/sheets.py` and the mirror to Sheets). Postgres is the source of
  truth; the mirror is optional and can be removed carefully.
- Some rules reflect the original use case: a single owner user
  (`BOT_OWNER_USER_ID`), a household summary per card, and additional
  cardholders.
- Some data migrations and `scripts/` backfills were written for the original
  instance; on a fresh install they insert nothing.
- `Skills/` documents each subsystem, including real bugs and decisions; it's
  the best way to understand why the code is the way it is.

## Working in the repo

The working rules (verification, compatibility across surfaces, PDF parser
changes) are in [AGENTS.md](AGENTS.md). Before touching a subsystem, read its
skill in `Skills/`; the entry point is
[Skills/fincheck-arquitectura/SKILL.md](Skills/fincheck-arquitectura/SKILL.md).
