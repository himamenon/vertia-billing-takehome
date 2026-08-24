# DESIGN.md — Vertia Billing

## 1. Data model

The schema is `Customer` → `ApiKey` → `UsageEvent` → `UsageWindow` → `InvoiceLineItem` → `Invoice`,
with `Credit`, `AuditLog`, and `WebhookDelivery` as side tables.

**Money** is stored as integers everywhere: `amount_cents` (BigIntegerField) for
dollar amounts and `rate_micros` (micro-cents per unit, 1,000,000 = $0.01) for
per-unit prices. `rate_micros` exists specifically because $0.0005/unit cannot
be represented as an integer number of cents — it needs a finer unit, and an
integer finer unit rather than a float avoids rounding drift across millions
of line items.

**Grain choices**: `UsageEvent` is one row per API call — the immutable source
of truth. `UsageWindow` is customer × hour (per the brief), recomputed rather
than incremented on every aggregator run (see §2). `InvoiceLineItem` is one row
per pricing tier per invoice, not per window — a customer with 720 hourly
windows in a month gets 1-3 line items, not 720.

**Indexes**: `UsageEvent(customer, occurred_at)` and `UsageEvent(api_key,
occurred_at)` are the two queries that actually run — the aggregator scans by
customer+hour, and `/v1/usage` filters by api_key+date-range. `UsageWindow`
has a unique constraint on `(customer, hour_start)`, which does double duty as
both a correctness constraint (one row per hour, period) and the upsert target
for idempotent aggregation. `Invoice` has a unique constraint on `(customer,
period_start)` for the same reason. `AuditLog(target_type, target_id)` supports
"show me everything that happened to this line item" without a table scan.

**At 10×** (50k customers, 5B events/month): the event table needs monthly
range partitioning on `occurred_at` — Postgres can drop old partitions instead
of deleting rows, and the aggregator only needs to touch the current partition.
`UsageWindow` and `Invoice` stay small (customer × hour and customer × month
respectively) and don't need partitioning at this scale.

**At 100×**: `UsageEvent` ingestion likely needs to move off synchronous
Postgres writes entirely — see §4 (failure modes) for the migration path.
`UsageWindow` might need to be built from a stream/CDC pipeline rather than a
polling aggregator, since polling 500k customer×hour combinations every few
minutes starts to compete with ingestion for the same database.

## 2. Idempotency & concurrency

**Event ingestion replayed**: `UsageEvent.request_id` has a database-level
unique constraint. `POST /v1/events` inserts with `bulk_create(...,
ignore_conflicts=True)`. This is safe under true concurrency — two identical
batches arriving at the same instant both attempt to insert, Postgres allows
exactly one, the other's conflicting rows are silently dropped. No
check-then-write race window exists because there's no check; the constraint
*is* the check.

**Aggregator run twice**: `UsageWindow.total_units` is *recomputed* as
`SUM(units)` over the source events every run, never incremented. Running the
job 1 time or 50 times produces the same number, because the number is always
derived fresh from the same immutable source rows. A single-row advisory lock
(`AggregationJobRun`, acquired via `SELECT ... FOR UPDATE SKIP LOCKED`) stops
two *overlapping* scheduled runs from doing redundant work concurrently — not
required for correctness (recomputation is idempotent regardless), but avoids
wasted work and log noise from two runs racing.

**Webhook delivered three times**: same pattern as ingestion.
`WebhookDelivery.provider_event_id` is unique; the view tries to insert first
and only applies the invoice-paid side effect if the insert succeeded. A
`select_for_update()` on the `Invoice` row inside that effect also protects
against the webhook and a concurrent ops line-item override touching the same
invoice at once.

**Ops clicks "issue credit" twice**: `Credit.idempotency_key` is
client-supplied (generated once by the ops UI per action, resent on retry) and
unique. The view does insert-then-catch: attempt the create, and if Postgres
raises `IntegrityError`, fetch and return the *existing* row instead of
erroring. This is the same principle as ingestion — the guarantee lives in the
database constraint, not in an app-level "does this exist yet?" check that a
concurrent second request could race past.

**Line-item override concurrency**: this one needed a real lock, not just a
constraint, because the correctness property is subtler than "don't create a
duplicate" — it's "the audit trail's `before` value must be true." The view
takes `select_for_update()` on the invoice, then the line item, in that fixed
order (to avoid deadlocking against a concurrent override on a sibling line
item of the same invoice). Two concurrent overrides on the *same* line item
serialize: the second one's lock-wait means it reads the first override's
result as its own `before_amount`, so the audit log never records a stale or
duplicated "before."

## 3. Aggregation pipeline

Events (immutable) → Windows (recomputed, mutable until locked) → Line items
(generated once, then frozen unless explicitly overridden).

`UsageWindow.status` tracks the lifecycle: `OPEN` (still accepting
recomputation as more events for that hour arrive) → `CLOSED` (hour has
passed, stable, still recomputable if a late event shows up) → `INVOICED`
(consumed into a line item, permanently locked). The aggregator only writes to
`OPEN`/`CLOSED` windows; it never touches `INVOICED` ones.

**Reconciling drift between raw events and window totals**: because windows
are recomputed rather than incremented, drift can only happen if the
aggregator hasn't run recently — it can't happen from double-counting. A
simple check (`SUM(UsageEvent.units) WHERE customer=X AND hour=Y` vs.
`UsageWindow.total_units`) is the reconciliation query, and it's exact by
construction as long as the window isn't `INVOICED`.

**Late-arriving events after invoicing**: this is the one place drift becomes
real, because we deliberately don't allow a late event to rewrite an
`INVOICED` window. Instead it becomes a `UsageAdjustment` row, swept into the
*next* invoice as its own line item rather than mutating a bill the customer
may have already paid. I chose "adjust forward" over "reopen and re-invoice"
specifically because retroactively changing an issued invoice's numbers is
worse for a contractually-accurate system than being one cycle late — a
correction that shows up next month with a clear label is auditable and
explainable; a silently-changed historical invoice is not.

## 4. Failure modes at scale

1. **Ingestion writes become the bottleneck.** At 2,000 events/sec peak,
   synchronous `INSERT` (even batched) into a single Postgres primary is the
   first thing to strain, especially with `PROTECT` foreign keys forcing a
   join-check per write. Fix: put a queue (SQS/Kafka) in front of ingestion,
   have `POST /v1/events` write to the queue and return immediately, and have
   a separate consumer batch-write to Postgres. This changes the durability
   story slightly (ack-before-persisted) but is the standard fix and doesn't
   require a different database.

2. **The aggregator's polling query gets slow.** `_recompute_windows` scans
   recent events grouped by `(customer, hour)` every run; as the events table
   grows past tens of millions of rows even with the index, distinct-pair
   scanning over a wide time window degrades. Fix: narrow the grace window
   (already time-bounded at 48h) further, or move to a materialized,
   incrementally-maintained aggregate (Postgres trigger-based counters, or a
   real stream processor) instead of polling raw events.

3. **The anomaly check (`check_usage_anomaly`) runs a live aggregate query per
   `GET /ops/customers/{id}` request.** Fine at 5k customers; at 50k+ this is
   a full scan of 30 days of events per page view. Fix: precompute daily
   per-customer totals nightly into a small summary table and read from that
   instead of raw events.

## 5. Threat model

**Hostile customer.** Worst case: read another customer's usage/invoices, or
attribute usage to another customer's account. Stopped by:
`ApiKeyAuthentication` resolving `request.customer` from the key itself (never
trusting a client-supplied customer ID — `EventItemSerializer` doesn't even
accept one), and `TenantScopedViewSet.get_queryset()` filtering every `/v1`
queryset by `request.customer` automatically, so a new endpoint added later
inherits scoping rather than requiring each view to remember it. Cross-tenant
lookups return 404, not 403 — a 403 would confirm the ID exists, which is
itself information a hostile customer could use to enumerate valid IDs even
without reading their contents.

**Hostile internal user (ops).** Worst case: issue a fraudulent credit, alter
an invoice, or cover their tracks. Issuing/overriding both write an
`AuditLog` row in the *same transaction* as the effect (so one can't happen
without the other), and `AuditLog.save()`/`delete()` refuse to update or
delete an existing row — there is no application code path to erase or rewrite
history, only to append to it. This doesn't stop a bad actor with direct
database access, but it does mean no *application-level* action, including a
compromised ops session, can tamper with the record after the fact.

**Compromised webhook source.** Worst case: forge `invoice.paid` events to
falsely mark invoices paid, or replay a legitimate delivery to cause a double
effect. The signature check (`hmac.compare_digest` over the raw body against a
secret loaded from the environment) stops forgery; an attacker without the
secret cannot produce a valid signature no matter how many payloads they try,
and the comparison is constant-time to avoid leaking correctness byte-by-byte
via response timing. Replay is stopped independently, by the
`WebhookDelivery.provider_event_id` unique constraint — a *valid* signature on
a delivery we've already processed still doesn't re-apply the effect. These
are deliberately separate mechanisms: signature validity answers "is this
authentic," dedup answers "have we already acted on this," and a real
processor's legitimate retries need both checks to behave correctly.

**API key storage.** Keys are `sha256` hashes, not bcrypt/argon2 — a
deliberate non-default choice. Password hashing functions are deliberately
slow to resist brute-forcing a low-entropy human-chosen secret; an API key is
256 bits of random data generated by us, where the entropy itself is the
defense and every request needs a fast, constant-time lookup. A stolen
database dump yields hashes, not usable keys, and the plaintext exists only in
memory for the single response where it's created.

## 6. Trade-offs

**JSON tiers vs. a normalized `PriceTier` table.** I chose to store
`PricePlan.tiers` as a JSON list rather than a related table of tier rows. The
rejected alternative — a normalized table joined in on every pricing
calculation — would help if tiers were queried or edited individually across
plans, but they never are; they're always read as one ordered unit for one
plan. The deciding factor was `Invoice.price_plan_snapshot`: copying a JSON
blob onto the invoice at generation time is a single field copy, giving every
invoice a permanent, exact record of the rates in effect when it was billed,
immune to later plan edits. Normalizing would have made that snapshot a
row-copy operation across a variable number of related rows instead of one
field assignment.

**Recompute-based windows vs. incrementing counters.** An increment-based
aggregator (`UsageWindow.total_units += X` per new event) would avoid
re-scanning all of an hour's events on every run, which is cheaper at very
high volume. I rejected it because increments are not naturally idempotent —
re-running the job, or the same event landing in two overlapping runs, adds
the units twice. Recomputation is idempotent by construction, at the cost of
re-scanning events for any hour touched since the last run. Given the brief's
explicit emphasis on correctness over premature scale optimization, I took the
cost and kept the simpler, provably-correct version; the failure-mode fix in
§4 (materialized/incremental aggregation with proper dedup) is the honest
answer once event volume actually demands it.

## 7. What I didn't build, and would build next

Not built: multi-user customer accounts (identity is API-key-only, by design —
see §5); a plan-change UI (the model supports scheduled `CustomerPricePlan`
changes but there's no endpoint to create one); email delivery of invoices;
rate limiting on `/v1/events`; a real message queue in front of ingestion
(§4's first fix); precomputed anomaly aggregates (§4's third fix); pagination
tuning/load testing at the stated production volume.

Next, in priority order: (1) a queue in front of ingestion, since it's the
most immediate real bottleneck between this design and the stated 2,000
events/sec peak; (2) a durable watermark for late-event detection instead of
the current time-bounded lookback scan (`aggregate_usage_windows.py` notes
this explicitly); (3) precomputed anomaly signals; (4) an endpoint for
scheduling plan changes, since billing systems inevitably need customers to
upgrade/downgrade mid-cycle.
