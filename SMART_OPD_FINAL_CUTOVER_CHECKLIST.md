# Smart OPD — Final PostgreSQL Cutover Safety Checklist (RE-VERIFIED)

**Audit Verdict:** **GO — READY FOR APPROVED CUTOVER (`14 / 14` CHECKS PASS)**  
**Current Runtime State:** SQLite remains safely active (`USE_SQLALCHEMY_DAL=0` in `.env`) and local `db/smart_opd.db` is preserved intact until you explicitly approve enabling `USE_SQLALCHEMY_DAL=1`.  
**MATLAB Preservation Verified:** `matlab/*.m`, `services/matlab_bridge.py`, `services/mat_loader.py`, `static/charts/`, and `/api/predict`, `/api/analytics`, `/api/matlab/run-pipeline` remain completely intact and passing.

---

## Summary Table (Checks 1–14)

| # | Verification Check | Status | Verified Observation |
|---|---|---|---|
| 1 | Supabase PostgreSQL reachable from Flask backend | **PASS** | Connected over SSL (`pg8000` + `QueuePool`) to Supabase (`db.feyapohwryddbbmiuivr.supabase.co:5432`, PostgreSQL `17.12`). |
| 2 | All required 24 database tables exist in PostgreSQL | **PASS** | `27` tables verified in `public` schema (all `24` application tables + `login_rate_limits`, `password_reset_tokens`, and `alembic_version`); `0` missing tables. |
| 3 | Compare SQLite and PostgreSQL row counts for every table | **PASS** | Exact parity across all `26` data tables (`5,260` total rows matched, `0` mismatches). |
| 4 | Verify all 2,549 patient records and 2,549 OPD visits | **PASS** | `patients`: `sqlite=2549`, `pg=2549`; `opd_visits`: `sqlite=2549`, `pg=2549`. |
| 5 | Verify doctors, departments, treatments, schedules & queue | **PASS** | `doctors=18`, `departments=9`, `opd_treatments=60`, `doctor_schedules=18`, `opd_queue=10` matched identically. |
| 6 | Verify users, invoices, pharmacy, laboratory & audit logs | **PASS** | `user_accounts=22`, `invoices=1`, `invoice_items=1`, `medicines=8`, `lab_tests=8`, `audit_logs=5`, `prediction_logs=1`, `login_rate_limits=1` matched identically. |
| 7 | Verify primary keys, foreign keys & relationships | **PASS** | `27` primary keys and `18` foreign keys verified in `information_schema.table_constraints`; `0` orphan rows across `opd_visits`, `doctors`, `doctor_schedules`, `invoices`, `consultation_records`, and `lab_requests`. |
| 8 | Check for duplicate or missing records | **PASS** | `0` duplicate `patient_id`, `doctor_id`, or `unique_id` rows; `0` missing rows. |
| 9 | Verify password hashes & authentication compatibility | **PASS** | `22/22` `user_accounts` records share identical salted Werkzeug `password_hash`, `role`, and `must_change_password` flags between SQLite and PostgreSQL (`HASH_PARITY=True`). |
| 10 | Verify all existing Flask services support SQLAlchemy DAL | **PASS** | Patched all SQLite-only syntax (`ROUND(CAST(... AS NUMERIC), N)`, `ON CONFLICT DO UPDATE` upserts, dual-dialect `table_exists(...)`, portable hour/ID extraction without `INSTR`/`GLOB`, `GROUP BY ... ORDER BY MAX(id)`, `SELECT DISTINCT` compliance, strict `GROUP BY`, `DB_INTEGRITY_ERRORS`). Verified live against Supabase PostgreSQL (`4/4` `tests/test_migration.py` OK, zero errors across `/api/health`, `/api/public/catalog`, `/api/departments`, `/api/doctors`, `/api/dashboard`, `/api/analytics`, `/api/live-status`, `/api/queue`, `/api/patients`, `/api/billing/patient-charges/P1000`, `/api/billing/invoices`, `/api/pharmacy/overview`, `/api/laboratory/*`, `/api/schedules`, `/api/appointments`, plus rolled-back EMR & `ON CONFLICT` checks). |
| 11 | Verify uploaded reports remain accessible cleanly | **PASS** | `uploads/reports/` directory exists cleanly with path-containment (`_safe_send_upload`) and RBAC release checks active. |
| 12 | Confirm PostgreSQL transactions & concurrent operations work | **PASS** | Verified PostgreSQL `ROLLBACK` isolation and `8`-thread simultaneous pooled `QueuePool` queries cleanly returning `(2549, 2549)` against live Supabase alongside multi-threaded write/workflow tests (`tests/test_migration.py`). |
| 13 | Verify SQLite database backup remains intact | **PASS** | `backups/pre_pg_mig_20261213_052046/smart_opd.db` passes `PRAGMA integrity_check == ok` (`2,549` patients, `2,549` visits, SHA-256 prefix `e2e19f3d7db013d0`); live Supabase backup snapshot verified SHA-256 match (`5,260` rows). |
| 14 | Confirm application can roll back to SQLite cleanly | **PASS** | `USE_SQLALCHEMY_DAL` remains `False`, live `db/smart_opd.db` passes `PRAGMA integrity_check == ok`, and disabling `USE_SQLALCHEMY_DAL=0` immediately routes Flask back to SQLite. |

---

## Verified MATLAB Integration Status
- `services/matlab_bridge.py`, `services/mat_loader.py`, and `matlab/*.m` remain unmodified (`0` diffs).
- Live `/api/analytics` on Supabase PostgreSQL verified returning `matlab_status`, `sqlite_department_stats`, and `sqlite_hourly_stats` cleanly.
- `tests/test_app.py` passed **`26 / 26` (`OK`)**, verifying `test_pregenerated_mat_loading_prediction_and_chart_sync`, `test_strict_matlab_prediction_without_runtime_returns_503`, and `test_analytics_endpoint`.

---

## Cutover Execution Steps (Awaiting Your Explicit Approval)
1. Approve switching `.env` to `USE_SQLALCHEMY_DAL=1`.
2. Restart Smart OPD Flask server and verify `/api/health` reports `"database": "postgresql"`.
3. Keep `db/smart_opd.db` intact on disk as an offline rollback copy, and rotate the Supabase database password in **Project Settings $\rightarrow$ Database** (updating `.env`) afterward.
