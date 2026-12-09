# S2-IAM-002 · Request-scoped tenant context and cross-group data isolation

[![ci](https://github.com/c3l3st3maple7-netizen/clawhunt-2941-tenant-isolation/actions/workflows/ci.yml/badge.svg)](https://github.com/c3l3st3maple7-netizen/clawhunt-2941-tenant-isolation/actions/workflows/ci.yml)

A group's data must never reach another group because of one missing `WHERE` clause.
This delivery resolves the tenant **once per request** and enforces it **twice**: a
SQLAlchemy 2 ORM layer (`do_orm_execute` + `with_loader_criteria`) and PostgreSQL
row-level security. Reading a business table with no tenant raises — it never
returns everything.

Tokens are verified as **RS256 against the identity provider's JWKS** — public keys only,
there is no shared secret that could be leaked to mint tokens.

Stack: Python 3.11+, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16, pytest.
All data in this repository is fictional (Group Aurora / Group Borealis); no client
name, no real person or company appears anywhere.

---

## 本单交付对照

| 要求 | 交付物 |
| --- | --- |
| TenantContext 与中间件 | `app/tenant/context.py`, `app/tenant/middleware.py`, `app/tenant/token.py` |
| ORM 自动过滤 + INSERT 填充 | `app/tenant/filters.py` |
| 逃生口 `bypass_tenant_filter()`，每次一条日志 | `app/tenant/filters.py` + README 第 6 节 |
| RLS 迁移脚本（策略、非属主角色） | `alembic/versions/0002_row_level_security.py`, `app/tenant/rls.py` |
| 跨集团隔离 pytest（两个虚构集团各 3 条，5 条路径） | `tests/test_tenant_isolation.py` (19), `tests/test_rls.py` (10), `tests/test_site_header.py` (14), `tests/test_missing_context.py` (9), `tests/test_token.py` (10) |
| README（运行、测试、逃生口规范） | this file |

四条验收标准与测试的对应关系见第 5 节；本次实际测试输出见 `docs/test-results.txt`
与 CI（Actions 全绿）。

---

## 1. How a request flows

```
Authorization: Bearer <JWT>            X-Site-Id: <uuid>  (optional)
        │                                      │
        ▼                                      ▼
 TenantMiddleware ── decode(): RS256 vs JWKS ──► Claims(org_id, user_id, site_ids, ...)
        │               │
        │               └─ header site must be in site_ids → else 403 SITE_FORBIDDEN
        │                  malformed header → 422 INVALID_SITE_ID
        │                  no header → primary site
        ▼
 TenantContext(org_id, user_id, site_id)  ── set into a contextvars.ContextVar
        │
        ▼
 db_session() dependency
        ├─ set_config('app.org_id', <org_id>, is_local=true)   -- == SET LOCAL
        ├─ verifies the site row is visible inside the group → else 403
        └─ yields Session
              ├─ ORM layer:   do_orm_execute  → with_loader_criteria(org_id = current)
              │               before_flush    → fills org_id / created_by / site_id
              └─ RLS layer:   policy USING (org_id = current_setting('app.org_id')::uuid)
```

**Layer 1 — ORM.** For every statement that touches a tenant-scoped table,
`do_orm_execute` appends `with_loader_criteria` for every tenant model present in the
query (also for `joinedload` / `selectinload` relationship loads), or a plain
`WHERE org_id = :current` for Core statements built from a `Table`. ORM UPDATE /
DELETE statements get the same restriction, so a cross-group update affects **0 rows**.

**Layer 2 — PostgreSQL RLS.** `members`, `member_notes` and `sites` have
`ENABLE` **and** `FORCE ROW LEVEL SECURITY` with

```sql
CREATE POLICY tenant_isolation ON members FOR ALL
    USING (org_id = current_setting('app.org_id')::uuid)
    WITH CHECK (org_id = current_setting('app.org_id')::uuid);
```

The application connects as `app_tenant`: `NOSUPERUSER`, `NOBYPASSRLS`, and **not**
the table owner (the owner is the migration role, `postgres`). The migration also sets
a database-level default `app.org_id` of the nil UUID, so a connection that forgot to
pin a group reads **0 rows** — no error, no data, no fallback to "everything".

**Missing context.** With no `TenantContext`, the ORM layer raises
`TenantContextMissing` (a `RuntimeError`) naming the table. The RLS layer returns no
rows for the same statement, so the two layers agree.

---

## 2. Repository layout

```
app/
  config.py                 settings from environment variables only
  db.py                     engine / session factory (app role)
  models.py                 Organization, Site, Member, MemberNote + TenantScoped mixin
  main.py                   FastAPI app, error handlers
  api/deps.py               request session: pins app.org_id, verifies the site
  api/routes.py             whoami, members list/get/detail/create/update/delete
  tenant/
    context.py              TenantContext + contextvars helpers
    middleware.py           bearer token → tenant, X-Site-Id rules
    token.py                decode(token) -> Claims   ← RS256/JWKS verification
    filters.py              do_orm_execute, before_flush, bypass_tenant_filter
    rls.py                  set_local_org / current_local_org / policy DDL
    errors.py               TenantContextMissing, TenantIsolationError, SiteForbidden...
alembic/versions/
  0001_initial_business_schema.py
  0002_row_level_security.py      role, grants, policies, nil-uuid database default
tests/                            62 tests (see §4)
scripts/test.sh                   the QA gate used locally and in CI
scripts/pg_start.sh, pg_stop.sh   local PostgreSQL 16 for the gate
docs/test-results.txt             captured output of the gate
.github/workflows/ci.yml          same gate on GitHub Actions (postgres:16.4 service)
```

---

## 3. Running it

### 3.1 One command (recommended)

```sh
python -m pip install -r requirements.txt
sh scripts/test.sh
```

`scripts/test.sh`:

1. starts a local PostgreSQL 16 cluster on `127.0.0.1:55433` over TCP with SCRAM
   (`scripts/pg_start.sh`; set `PG_TEMPLATE` if `initdb` cannot run in your
   container — CI skips this step with `PG_SKIP_START=1`),
2. `ruff check app tests`,
3. `mypy app tests`,
4. `pytest` (the suite rebuilds the schema and runs the migrations as the owner),
5. `alembic upgrade head` → `alembic check` → `alembic downgrade base` →
   `alembic upgrade head`.

### 3.2 Against a PostgreSQL you already run

```sh
docker run -d --name pg2941 -e POSTGRES_PASSWORD=poc_local_pw \
  -e POSTGRES_DB=qa_2941 -p 55433:5432 postgres:16.4

export ADMIN_DATABASE_URL=postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55433/qa_2941
export DATABASE_URL=postgresql+psycopg://app_tenant:app_tenant_pw@127.0.0.1:55433/qa_2941
export APP_DB_ROLE=app_tenant APP_DB_ROLE_PASSWORD=app_tenant_pw
export PG_SKIP_START=1

sh scripts/test.sh
```

The migration creates `app_tenant` (login, `NOBYPASSRLS`) itself; the owner URL is
only used for DDL and fixtures.

### 3.3 Run the API

```sh
export DATABASE_URL=... ADMIN_DATABASE_URL=...
python -m alembic upgrade head
python -m uvicorn app.main:app --port 8000
```

```sh
curl -H "Authorization: Bearer $TOKEN" -H "X-Site-Id: $SITE" localhost:8000/api/v1/members
```

---

## 4. Test results

Captured on PostgreSQL **16.4** (TCP + SCRAM, app role `app_tenant`) with Python
3.12.16 — full output in [`docs/test-results.txt`](docs/test-results.txt):

```
All checks passed!                                  # ruff
Success: no issues found in 22 source files         # mypy
62 passed in ~52s                                   # pytest
No new upgrade operations detected.                 # alembic check
alembic: up/check/down/up CLEAN                     # migration round trip
```

Coverage of the five required paths, both groups with three rows each:

| Path | Test |
| --- | --- |
| query | `test_query_returns_only_own_group`, `test_get_other_group_row_returns_none`, `test_tenant_switch_between_queries_is_not_cached` |
| update | `test_update_other_group_affects_zero_rows`, `test_update_own_group_affects_one_row`, `test_update_and_delete_sql_carry_an_explicit_org_filter` |
| delete | `test_delete_other_group_affects_zero_rows`, `test_soft_deleted_rows_disappear_but_stay_in_the_table` |
| bulk query | `test_bulk_query_with_or_filter_stays_inside_group`, `test_bulk_scalars_with_limit_and_offset` |
| joinedload | `test_joinedload_filters_related_rows`, `test_joinedload_of_other_group_member_is_empty`, `test_selectinload_filters_related_rows` |

A background job may legitimately need to read every group; that is the only thing
`bypass_tenant_filter()` is for, and it still has to pin one group at a time (see §6).

---

## 5. Acceptance criteria and their evidence

### AC1 — group A gets nothing of group B on query, update, delete (0 rows)

`tests/test_tenant_isolation.py`

* the middleware fills `TenantContext(org_id, user_id, site_id)` from the token and
  `X-Site-Id`;
* `do_orm_execute` adds
  `with_loader_criteria(<model>, org_id == current_tenant().org_id, include_aliases=True)`
  for every tenant model in the statement (discovered from the `TenantScoped` mixin, so
  a new table cannot be forgotten); ORM UPDATE/DELETE additionally get an explicit
  `WHERE org_id = :current` (asserted by capturing the emitted SQL);
* `before_flush` fills `org_id`, `created_by` and `site_id` on INSERT and refuses a row
  that claims another group or tries to move to one.

Assertions: `select(Member)` as A returns exactly the three Aurora rows;
`session.get(Member, <B id>)` is `None`; ORM `update()`/`delete()` against a B row
return `rowcount == 0` and the B row is unchanged in the database; a bulk `or_()`
query and an ORM Core `select(Member.__table__)` stay inside the group; a
`joinedload`/`selectinload` of notes never returns a note of the other group, even
when such a note is deliberately attached to an A member by the owner.

The test `test_tenant_switch_between_queries_is_not_cached` runs A → B → A in one
process, so a compiled-statement cache that froze the first group would fail it.

### AC2 — with the ORM filter off, RLS alone still blocks (0 rows)

`tests/test_rls.py`

`filter_switch.enabled = False` (or the `filter_switch.disabled()` context manager)
removes the ORM layer; every query then runs with the app role:

* `relrowsecurity` **and** `relforcerowsecurity` are true for `members`,
  `member_notes`, `sites`; the policy name is `tenant_isolation` and its expression is
  `org_id = current_setting('app.org_id')::uuid`;
* the app role is not the table owner, `rolsuper = false`, `rolbypassrls = false`;
* an ORM select with the filter off returns the three A rows and `None` for a B id;
* a **direct SQL** `SELECT * FROM public.members` after
  `set_config('app.org_id', <A>, true)` returns three A rows; a raw `UPDATE`/`DELETE`
  of a B row returns `rowcount 0`; a raw `INSERT` with `org_id = B` raises
  `new row violates row-level security policy`;
* with no `SET LOCAL` at all, the policy evaluates to the nil UUID and reads **0
  rows** (the owner still sees both groups, which is what the fixtures use).

### AC3 — `X-Site-Id` outside the caller's sites is 403

`tests/test_site_header.py`

* own site → 200, `whoami.site_id` echoes it;
* a site of the other group → **403 `SITE_FORBIDDEN`** (never 404, so existence is not
  leaked); an unknown UUID → 403;
* missing header → the caller's primary site;
* malformed header → 422 `INVALID_SITE_ID`; missing token → 401 `TOKEN_MISSING`;
  a token with a broken signature, an expired token, `alg: none` or HS256 → 401
  `TOKEN_INVALID`; a missing JWKS configuration → 500 `TOKEN_CONFIG_ERROR` (fail closed);
* even a token that (wrongly) grants a site of another group is refused with 403: the
  request session re-checks the site row inside the group and RLS makes that row
  invisible.

### AC4 — no tenant context raises, never returns data

`tests/test_missing_context.py`

* `TenantContextMissing` (a `RuntimeError`) names the table, for SELECT, `get()` and
  UPDATE alike, before anything is sent to the database;
* `bypass_tenant_filter("reason")` writes **exactly one** log line per use (asserted
  with `caplog`) to the logger named by `TENANT_BYPASS_LOGGER`;
* the bypass does **not** touch RLS: inside it, a session pinned to A still sees only
  A;
* a system job pins one org per transaction
  (`for org in orgs: set_local_org(session, org)`), which the round-trip test shows
  returning each group exactly;
* an insert under bypass must pass `org_id` explicitly (no silent fallback).

---

## 6. The escape hatch — operating rules

```python
from app.tenant.filters import bypass_tenant_filter
from app.tenant.rls import set_local_org

with bypass_tenant_filter("nightly membership rollup"):   # one log line
    for org_id in org_ids:
        with session_scope(tenant_org_id=org_id) as session:   # SET LOCAL per org
            ...  # still sees this org only — RLS is not bypassed
```

Rules:

1. **Only system jobs** (scheduled reconciliation, exports, backfills). Never a request
   handler — a request must go through the middleware and its tenant.
2. **One reason string** per call; it lands in the log line together with the nesting
   depth, so the single legitimate escape is visible to operations.
3. **Still pin the group.** The bypass removes the ORM criteria only. Without
   `set_local_org()` the job reads nothing; with it the job reads one group at a time.
   Never connect the job as the table owner or as a `BYPASSRLS` role.
4. **Insert explicitly.** Under bypass `org_id` is not filled from a context; pass it
   yourself or the flush fails on purpose.
5. Keep the block as small as possible, and the log target configurable
   (`TENANT_BYPASS_LOGGER`, default `app.tenant.bypass`).

---

## 7. Environment variables

| Variable | Used by | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | app | app role connection (`app_tenant`) — never the owner |
| `ADMIN_DATABASE_URL` | alembic / tests | owner connection for DDL and fixtures (`ADMIN_…` > `MIGRATION_…` > `DATABASE_URL`) |
| `APP_DB_ROLE` | migration | app role name (default `app_tenant`) |
| `APP_DB_ROLE_PASSWORD` | migration | password set on that role |
| `TENANT_JWKS` | `token.py` | inline JWKS JSON (public keys) for deployments that pin keys |
| `TENANT_JWKS_URL` | `token.py` | JWKS endpoint of the IdP (cached 5 min); one of the two is required |
| `TENANT_JWT_ISSUER` | `token.py` | required `iss` |
| `TENANT_JWT_AUDIENCE` | `token.py` | expected `aud`, when the IdP issues one |
| `TENANT_BYPASS_LOGGER` | `filters.py` | logger name for bypass log lines |
| `PG_SKIP_START`, `PG_PORT`, `PG_DB`, `PG_TEMPLATE` | `scripts/test.sh` | local PostgreSQL launcher |

No secret is stored in the repository; everything is read from the environment.

---

## 8. Integrating with the rest of the platform

* **Identity provider** — `app/tenant/token.py::decode()` already verifies RS256 against
  the JWKS; point `TENANT_JWKS_URL` at the real IdP (or pin keys with `TENANT_JWKS`) and
  keep returning `Claims(org_id, user_id, site_ids, primary_site_id)`. Only HS256-free,
  asymmetric verification is accepted by design; `alg: none` and HS256 are rejected.
  Tests mint their tokens with a throw-away RSA key generated in the test session.
* **New tenant table** — inherit `TenantScoped` in `app/models.py`. The ORM listener
  discovers it from the registry automatically; add the table to `TENANT_TABLES` and to
  the policy/grant list in a new Alembic revision (`scripts/test.sh` runs
  `alembic check`, so a missing migration fails the gate).
* **Other tickets' APIs** — none are imported here. Member CRUD exists only to
  exercise the layers; swap the router for the real CRM module and keep the `deps.py`
  session + middleware.
* **Front-end / mini-program** — send `Authorization` and optionally `X-Site-Id`; the
  contract for 403/422 is in §5 AC3.

---

## 9. Design decisions

1. **Two independent layers.** The ORM layer gives a typed error and keeps queries
   honest; RLS is the guarantee when someone writes raw SQL or a new query path.
2. **The app role is not the owner.** An owner bypasses its own policies silently — the
   exact failure this ticket exists to prevent. `FORCE ROW LEVEL SECURITY` is enabled
   as well, so even an accidental owner connection is filtered (only a superuser isn't).
3. **Missing tenant raises** instead of returning an empty set: a forgotten context is
   a loud bug, not an empty screen. (RLS alone would return empty; the ORM layer makes
   it explicit.)
4. **A nil-uuid database default** turns "forgot `SET LOCAL`" into zero rows instead of
   a PostgreSQL error or a full table scan.
5. **Bypass logs every use**, including nested ones, so the one legitimate escape is
   auditable.
6. **Asymmetric verification only.** No HS256/shared-secret path exists, so a leaked
   configuration cannot be used to mint tokens; a missing JWKS fails closed with 500.
7. **404 for other groups' records**, 403 for sites: a member id from another group must
   look non-existent; a site id must look forbidden, because the caller already knows
   the site exists.

## 10. Limits / out of scope

* IAM roles, the permission matrix, token issuance and per-column masking are other
  tickets. This ticket only *verifies* tokens (RS256 vs JWKS); issuing them stays with
  the IdP.
* Soft delete is the only delete semantics exposed by the API; hard deletes are left to
  retention jobs.
* `organizations` is intentionally not tenant-scoped (it is the tenant list) and the app
  role is not granted access to it; the platform's org directory is a separate concern.
* No third-party SDK that ships data abroad is used; there is no outbound call in the
  code.
