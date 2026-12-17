# Smart OPD — SQLite to PostgreSQL Cloud Database Migration Report

## 1. Migration Execution & Current Active Cutover Status
- **Live Migration Executed to Supabase (`feyapohwryddbbmiuivr`):** Successfully executed Alembic revision `497d115f7d3e` and migrated all **5,260 rows** across **26 tables** (`2,549` patients, `2,549` OPD visits, `18` doctors, `18` schedules, `60` treatments, `9` departments, `8` medicines, `8` lab tests, `22` users, `10` queue items, `1` invoice, `1` invoice item, `5` audit logs, `1` prediction log, `1` rate-limit entry) into `db.feyapohwryddbbmiuivr.supabase.co:5432` over SSL (`pg8000` + `QueuePool`).
- **Supabase Security Hardening Applied:** Enabled **Row-Level Security (`RLS`)** across all public schema tables (`0` tables with RLS off) and revoked public `anon` / `authenticated` Data API table privileges so patient/EMR/billing records cannot be exposed via PostgREST while the Flask backend connects over SSL.
- **Active Runtime Cutover Status:** **SQLite 3** ([db/smart_opd.db](file:///C:/Users/Neelam/.gemini/antigravity/scratch/smart_opd/db/smart_opd.db)) remains preserved and active (`USE_SQLALCHEMY_DAL=0` in gitignored `.env`) until you explicitly approve switching runtime traffic (`USE_SQLALCHEMY_DAL=1`).
- **Verified Backups:**
  - Pre-migration SQLite backup: `backups/pre_pg_mig_20261213_052046/smart_opd.db` (`1,433,600` bytes).
  - Post-migration live Supabase snapshot backup verified (`5,260` rows, `2,549` patients, SHA-256 checksum prefix `4afdb7f173e77a15`).

---

## 2. Architecture & Migration Deliverables Implemented

| Component | Purpose & Implementation | File(s) |
|---|---|---|
| **Environment & Pool Config** | Resolves `DATABASE_URL` (normalizing `postgres://` / `postgresql://` -> `postgresql+pg8000://`), `SMART_OPD_SECRET_KEY` / `SECRET_KEY`, connection pool tuning (`DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=20`, `DB_POOL_TIMEOUT=30`, `DB_POOL_RECYCLE=1800`), and cutover guard `USE_SQLALCHEMY_DAL=0`. | `config.py`, `.env.example`, `requirements.txt` |
| **SQLAlchemy 2.0 Schema** | Complete relational `MetaData` covering all **24 tables**, primary keys, foreign keys, `CHECK` constraints, `UNIQUE` constraints, and **21 indexes** (including partial unique indexes `idx_appt_doctor_slot_unique` and `idx_queue_active_unique` for both SQLite & PostgreSQL). | `db/models.py` |
| **Connection Pooling & Compatibility DAL** | Pooled SQLAlchemy engine factory (`QueuePool` + `pool_pre_ping=True` + SSL context support for `pg8000` / Supabase) + `transaction_scope()` + `DbConnectionAdapter` translating positional `?` params, `datetime('now')`, `INSERT OR IGNORE`, and PostgreSQL `RETURNING id` safely. Credential masking (`mask_db_url`) prevents leaking secrets in logs. | `db/database.py`, `app.py` |
| **Alembic Migrations** | Version-controlled schema migrations loading `DATABASE_URL` dynamically (`alembic.ini` stores zero credentials) with initial revision `497d115f7d3e` creating all 24 tables and indexes. | `alembic.ini`, `alembic/env.py`, `alembic/versions/497d115f7d3e_initial_smart_opd_schema.py` |
| **Migration & Parity Pipeline** | Reads SQLite strictly read-only (`mode=ro`), enforces overwrite protection (`--overwrite-authorized` required if target is non-empty), inserts in strict FK topological order (`MIGRATION_TABLE_ORDER`), deduplicates via `ON CONFLICT DO NOTHING`, resets PostgreSQL `setval` sequences, and verifies 24-table row-count parity + FK orphan counts. | `db/migrate_sqlite_to_postgres.py` |
| **Automated Backup & Restore** | Creates verified compressed logical snapshots (`smart_opd_snapshot.json.gz`) + SHA-256 `manifest.json` (plus SQLite online backup / `pg_dump` when available) and restores cleanly with checksum validation before writing. | `db/backup_restore.py` |

---

## 3. Verified Test Results

### A. Application Functional & Security Suite (`tests/test_app.py`)
- Executed: `python tests/test_app.py`
- **Result:** **`26 / 26` tests passed** (`OK`).

### B. Migration, Live Supabase Parity, Concurrency & Backup/Restore Suite (`tests/test_migration.py`)
- Executed: `python tests/test_migration.py` (with `TEST_POSTGRES_URL` pointing to live Supabase `db.feyapohwryddbbmiuivr.supabase.co:5432`)
- **Result:** **`4 / 4` tests passed (`OK`, 0 skipped)**:
  - `test_alembic_migration_parity_duplicate_protection_and_backup_restore` — **OK**:
    - Verified `alembic upgrade head` (`497d115f7d3e`), full copy of `2,549` patients, `2,549` OPD visits, `18` doctors, `18` schedules, `60` treatments, `9` departments, `8` medicines, `8` lab tests, `22` user accounts, `10` queue rows, and `0` foreign-key orphans.
    - Verified unauthorized overwrite raises `RuntimeError`, authorized re-run produces zero duplicate rows, and Backup + SHA-256 verification + Restore into a clean target preserves exact `2,549` row counts.
  - `test_sqlalchemy_dal_clinical_workflows_and_simultaneous_operations` — **OK**:
    - Verified end-to-end Patient Registration, Queue Management, Appointment Creation, Consultation + Pharmacy Dispensing, Laboratory Request/Upload/Release, Billing Invoice/Payment, and 8 concurrent worker threads via SQLAlchemy DAL.
  - `test_live_postgresql_target_migration` — **OK (Live Supabase)**:
    - Verified idempotent sync, exact 26-table row-count parity, `0` foreign-key orphans, and 8-thread simultaneous `QueuePool` reads directly against live Supabase PostgreSQL.
  - `test_postgres_dialect_sql_translation_and_credential_masking` — **OK**.

---

## 4. Exact Runbook to Migrate & Cut Over to Supabase (`feyapohwryddbbmiuivr`)

1. **Create `.env` locally (never commit it):**
   Copy `.env.example` to `.env`, set a 64-char `SECRET_KEY` / `SMART_OPD_SECRET_KEY`, and set your Supabase `DATABASE_URL`:
   ```env
   DATABASE_URL=postgresql+pg8000://postgres:<YOUR_SUPABASE_DB_PASSWORD>@db.feyapohwryddbbmiuivr.supabase.co:5432/postgres?sslmode=require
   USE_SQLALCHEMY_DAL=0
   ```
   *(If your host is IPv4-only and `db.*.supabase.co` resolves IPv6-only, use the Supabase **Session Pooler** URI from Supabase Dashboard -> Connect -> Session Pooler.)*

2. **Dry-run & migrate SQLite -> Supabase PostgreSQL:**
   ```powershell
   python db/migrate_sqlite_to_postgres.py --dry-run
   python db/migrate_sqlite_to_postgres.py
   ```

3. **Run live PostgreSQL integration & parity verification:**
   ```powershell
   $env:TEST_POSTGRES_URL = $env:DATABASE_URL
   python tests/test_migration.py
   ```

4. **Approve & execute cutover (after parity checks pass):**
   - Create a final SQLite backup: `python db/backup_restore.py backup --label pre_cutover`
   - Update `.env`: `USE_SQLALCHEMY_DAL=1`
   - Restart Smart OPD and verify `/api/health` reports `"database": "postgresql"`.
   - Keep `db/smart_opd.db` archived on disk as a fallback copy until steady-state production operation is confirmed.
