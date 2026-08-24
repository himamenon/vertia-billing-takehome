# Vertia Billing — Metered API Billing

A metered usage billing system: ingest usage events, aggregate them into hourly
windows, generate tiered monthly invoices, and expose customer + ops front-ends.
See `DESIGN.md` for the full reasoning behind the schema, concurrency model,
failure modes, and threat model.

## Stack

- Backend: Django + DRF + PostgreSQL
- Frontend: React + Vite + TypeScript (two views: customer dashboard, ops console)
- Background jobs: Django management commands + a simple loop-based scheduler
  (an advisory-locked job table, per the brief's "simple cron + locked job
  table is fine")

## Running it

```bash
cp backend/.env.example backend/.env   # edit if you want non-default secrets
docker compose up --build
```

This starts:
- `db` — Postgres
- `backend` — Django, runs migrations then `runserver` on `:8000`
- `scheduler` — loops every 60s: rolls up usage windows, then generates and
  issues any invoices for the previous month that are ready (both are cheap
  no-ops most days — they only do real work right after a month rolls over)
- `frontend` — Vite dev server on `:5173`

**First-time verification step** (the migration in this repo was hand-written,
not machine-generated — see `backend/billing/migrations/0001_initial.py` for
why):

```bash
docker compose exec backend python manage.py makemigrations --check --dry-run
```
"No changes detected" confirms it matches `models.py` exactly.

### Seed data

```bash
docker compose exec backend python manage.py generate_seed_data --reset
```

Prints customer API keys and an ops auth token to stdout — copy them into the
frontend at `http://localhost:5173` (Customer Dashboard / Ops Console tabs each
have a field for their respective credential). The seed script deliberately
includes duplicate `request_id`s, a usage spike (to trigger the anomaly
signal), and very old events (to demonstrate the late-event path once you run
the jobs below).

### Running the billing pipeline manually

The scheduler container already runs the aggregator, invoice generator, and
issuer every minute (invoicing defaults to "the previous UTC calendar month,"
so it's a no-op most days). Since the seed script generates recent data, to
see an invoice for that data immediately, generate it for the current period
explicitly:

```bash
docker compose exec backend python manage.py generate_invoices --period-start 2026-01-01T00:00:00Z
docker compose exec backend python manage.py issue_invoices --period-start 2026-01-01T00:00:00Z
```

### Running tests

```bash
docker compose exec backend python manage.py test
```

`billing/tests/test_concurrency.py` uses real threads against real DB
connections (`TransactionTestCase`) to exercise actual row-locking — this only
proves what it claims to prove when run against Postgres (the docker-compose
default), not SQLite.

## Ops login

The seed script creates a staff user (`ops_admin` / `ops_admin_pw123`) and
prints a DRF auth token — the ops console frontend uses the token directly
(paste it into the "Ops Auth Token" field), not username/password.

## Debugging a wrong invoice (as ops)

1. `GET /ops/customers/{id}` — see the customer's invoices with line items and
   the current anomaly signal.
2. Check `AuditLog` (via Django admin at `/admin/`, logged in as the ops
   superuser) filtered by `target_type=invoice_line_item` or `target_type=credit`
   for that customer's IDs — every override and credit has a before/after and a
   reason.
3. If the line item itself looks wrong (not an override, the original
   computed number), check `UsageWindow` for that customer+hour: `status`
   tells you if it's still open to recomputation, and `computed_at` tells you
   when it was last rolled up. Compare against raw `UsageEvent` rows for that
   hour to spot-check the sum.
4. `UsageAdjustment` rows show events that arrived too late to hit their
   original window — these are swept into the next invoice, not applied
   retroactively.

## What's stubbed / out of scope

See DESIGN.md section 7. Notably: no email delivery of invoices, no plan
upgrade/downgrade UI (the data model supports scheduled plan changes via
`CustomerPricePlan.effective_from`, but there's no endpoint to create one), and
the anomaly check runs live per-request rather than being precomputed — fine
at this scale, called out as a scaling concern in DESIGN.md.

## Issues found and fixed during local verification

Three integration bugs surfaced when actually running this end to end (as
opposed to just reading the code), and are worth naming rather than hiding:

1. **Missing CORS configuration.** The frontend (`:5173`) and backend
   (`:8000`) are different origins; nothing in the initial settings allowed
   the browser to call across them. Fixed with `django-cors-headers`,
   scoped to the known local dev origin (`CORS_ALLOWED_ORIGINS`), not a
   wildcard — see `config/settings.py`.

2. **`CursorPagination` needs `ordering` on a dedicated pagination class, not
   the viewset.** DRF's cursor paginator has its own `ordering` attribute
   (defaulting to `-created`, which none of these models have) and does not
   pick up a viewset's `queryset.order_by(...)`. Fixed by adding
   `billing/pagination.py` with one small `CursorPagination` subclass per
   resource, each pointing at the actual ordering field, and setting
   `pagination_class` on each viewset.

3. **`ApiKeyAuthentication` was missing `authenticate_header()`.** DRF
   silently downgrades a 401 (`NotAuthenticated`/`AuthenticationFailed`) to
   403 whenever no configured authenticator implements
   `authenticate_header()`, because a 401 without a `WWW-Authenticate` header
   is technically invalid HTTP. This meant every unauthenticated or
   invalid-key request on `/v1/*` was reporting 403 instead of 401 — same
   security outcome (access still denied), but the wrong status code. Fixed
   by adding `authenticate_header()` to return `"Bearer"`.

All three are fixed in the code as submitted; the full test suite (30 tests,
including real-thread concurrency tests against Postgres) passes cleanly
after the fixes.
