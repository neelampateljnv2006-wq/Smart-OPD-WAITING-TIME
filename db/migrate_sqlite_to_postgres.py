"""Safe SQLite -> PostgreSQL migration, sequence synchronization & parity verification pipeline."""

import argparse
import os
import sqlite3
import sys

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config  # noqa: E402
from db.database import create_smart_engine, mask_db_url  # noqa: E402
from db.models import MIGRATION_TABLE_ORDER, metadata  # noqa: E402


def run_alembic_upgrade(target_url: str) -> None:
    """Apply Alembic migrations cleanly to target database URL."""
    alembic_ini = os.path.join(ROOT_DIR, "alembic.ini")
    cfg = AlembicConfig(alembic_ini)
    # Pass via attributes (avoids ConfigParser '%' interpolation errors on URL-encoded passwords)
    cfg.attributes["target_url"] = target_url
    alembic_command.upgrade(cfg, "head")


def _open_sqlite_readonly(sqlite_path: str) -> sqlite3.Connection:
    norm = os.path.abspath(sqlite_path).replace("\\", "/")
    conn = sqlite3.connect(f"file:{norm}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def get_sqlite_counts(sqlite_path: str) -> dict:
    conn = _open_sqlite_readonly(sqlite_path)
    try:
        counts = {}
        existing = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
        }
        for t in MIGRATION_TABLE_ORDER:
            counts[t] = conn.execute(f"SELECT COUNT(*) FROM [{t}]").fetchone()[0] if t in existing else 0
        return counts
    finally:
        conn.close()


def verify_migration_parity(sqlite_path: str, target_url: str, allow_superset: bool = False) -> dict:
    """Compare source SQLite and destination row counts and verify key foreign-key relationships."""
    src_counts = get_sqlite_counts(sqlite_path)
    engine = create_smart_engine(target_url)
    try:
        dst_counts = {}
        mismatches = []
        fk_orphans = {}
        with engine.connect() as conn:
            for t in MIGRATION_TABLE_ORDER:
                tbl = metadata.tables[t]
                cnt = conn.execute(select(func.count()).select_from(tbl)).scalar_one()
                dst_counts[t] = int(cnt)
                expected = int(src_counts[t])
                ok = (cnt >= expected) if allow_superset else (cnt == expected)
                if not ok:
                    mismatches.append({"table": t, "source": expected, "target": int(cnt)})

            # Verify referential integrity explicitly
            fk_checks = {
                "opd_visits_missing_patient": "SELECT COUNT(*) FROM opd_visits v LEFT JOIN patients p ON p.patient_id = v.patient_id WHERE p.patient_id IS NULL",
                "doctors_missing_department": "SELECT COUNT(*) FROM doctors d LEFT JOIN departments dep ON dep.id = d.department_id WHERE dep.id IS NULL",
                "doctor_schedules_missing_doctor": "SELECT COUNT(*) FROM doctor_schedules s LEFT JOIN doctors d ON d.doctor_id = s.doctor_id WHERE d.doctor_id IS NULL",
                "invoices_missing_patient": "SELECT COUNT(*) FROM invoices i LEFT JOIN patients p ON p.patient_id = i.patient_id WHERE p.patient_id IS NULL",
                "consultations_missing_patient": "SELECT COUNT(*) FROM consultation_records c LEFT JOIN patients p ON p.patient_id = c.patient_id WHERE p.patient_id IS NULL",
                "lab_requests_missing_patient": "SELECT COUNT(*) FROM lab_requests l LEFT JOIN patients p ON p.patient_id = l.patient_id WHERE p.patient_id IS NULL",
            }
            for label, sql in fk_checks.items():
                fk_orphans[label] = int(conn.execute(text(sql)).scalar_one())

        total_orphans = sum(fk_orphans.values())
        return {
            "passed": len(mismatches) == 0 and total_orphans == 0,
            "target_masked": mask_db_url(target_url),
            "source_counts": src_counts,
            "target_counts": dst_counts,
            "mismatches": mismatches,
            "fk_orphans": fk_orphans,
        }
    finally:
        engine.dispose()


def _reset_postgres_sequences(conn) -> None:
    for tbl_name in MIGRATION_TABLE_ORDER:
        tbl = metadata.tables[tbl_name]
        if "id" not in tbl.c:
            continue
        conn.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence(:tbl, 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {tbl_name}), 1), "
                f"(SELECT COUNT(*) > 0 FROM {tbl_name}))"
            ),
            {"tbl": tbl_name},
        )


def migrate_sqlite_to_target(
    sqlite_path: str = None,
    target_url: str = None,
    overwrite_authorized: bool = False,
    dry_run: bool = False,
    batch_size: int = 500,
) -> dict:
    """Safely migrate all SQLite tables cleanly in topological FK order with duplicate protection and verification."""
    src_path = sqlite_path or config.DB_PATH
    dst_url = (target_url or config.get_database_url()).strip()
    if dst_url.startswith("sqlite:///") and os.path.abspath(dst_url.replace("sqlite:///", "")) == os.path.abspath(src_path):
        raise ValueError("Target URL must point to a distinct destination database, never back onto source SQLite.")

    src_counts = get_sqlite_counts(src_path)
    if dry_run:
        return {
            "dry_run": True,
            "source_path": src_path,
            "target_masked": mask_db_url(dst_url),
            "planned_counts": src_counts,
            "total_rows": sum(src_counts.values()),
        }

    # Apply Alembic DDL on target cleanly before loading rows
    run_alembic_upgrade(dst_url)
    engine = create_smart_engine(dst_url)
    src_conn = _open_sqlite_readonly(src_path)

    try:
        is_pg = engine.dialect.name == "postgresql"
        with engine.begin() as dst_conn:
            # Safety rule: refuse to overwrite populated target tables unless explicitly authorized
            if not overwrite_authorized:
                non_empty = []
                for t in MIGRATION_TABLE_ORDER:
                    tbl = metadata.tables[t]
                    cnt = dst_conn.execute(select(func.count()).select_from(tbl)).scalar_one()
                    if cnt > 0:
                        non_empty.append(f"{t}={cnt}")
                if non_empty:
                    raise RuntimeError(
                        "Target database already contains data ("
                        + ", ".join(non_empty[:5])
                        + "). Aborting to prevent unauthorized overwrite. Pass --overwrite-authorized to permit idempotent merge."
                    )

            src_tables = {
                r[0]
                for r in src_conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
            }

            migrated_rows = {}
            for tbl_name in MIGRATION_TABLE_ORDER:
                if tbl_name not in src_tables:
                    migrated_rows[tbl_name] = 0
                    continue
                tbl = metadata.tables[tbl_name]
                src_cols = {r[1] for r in src_conn.execute(f"PRAGMA table_info([{tbl_name}])").fetchall()}
                col_names = [c.name for c in tbl.columns if c.name in src_cols]
                select_cols = ", ".join(f"[{c}]" for c in col_names)
                cur = src_conn.execute(f"SELECT {select_cols} FROM [{tbl_name}]")
                total_for_tbl = 0

                while True:
                    rows = cur.fetchmany(batch_size)
                    if not rows:
                        break
                    records = [{c: r[c] for c in col_names} for r in rows]
                    if is_pg:
                        stmt = pg_insert(tbl).values(records).on_conflict_do_nothing()
                    else:
                        stmt = sqlite_insert(tbl).values(records).on_conflict_do_nothing()
                    dst_conn.execute(stmt)
                    total_for_tbl += len(records)

                migrated_rows[tbl_name] = total_for_tbl

            if is_pg:
                _reset_postgres_sequences(dst_conn)

        # Defense in depth on managed Postgres/Supabase (outside bulk DML lock, only if not already enabled)
        if engine.dialect.name == "postgresql":
            with engine.begin() as rls_conn:
                rls_off = {
                    r[0]
                    for r in rls_conn.execute(
                        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND rowsecurity = false")
                    ).fetchall()
                }
                for t_name in MIGRATION_TABLE_ORDER + ["alembic_version"]:
                    if t_name in rls_off:
                        rls_conn.execute(text(f"ALTER TABLE {t_name} ENABLE ROW LEVEL SECURITY"))
                if rls_off:
                    try:
                        rls_conn.execute(text("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated"))
                    except Exception:
                        pass

        parity = verify_migration_parity(src_path, dst_url, allow_superset=overwrite_authorized)
        parity["migrated_rows_processed"] = migrated_rows
        return parity
    finally:
        src_conn.close()
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="Smart OPD SQLite -> PostgreSQL safe migration & parity verifier")
    parser.add_argument("--source", default=config.DB_PATH, help="Source SQLite DB path (read-only)")
    parser.add_argument("--target", default=None, help="Target DATABASE_URL (defaults to DATABASE_URL env var)")
    parser.add_argument("--dry-run", action="store_true", help="Inspect source row counts without writing target")
    parser.add_argument("--overwrite-authorized", action="store_true", help="Allow idempotent merge into non-empty target")
    parser.add_argument("--verify-only", action="store_true", help="Verify row count and FK parity only")
    args = parser.parse_args()

    target_url = args.target or config.get_database_url()
    if args.verify_only:
        res = verify_migration_parity(args.source, target_url, allow_superset=args.overwrite_authorized)
    else:
        res = migrate_sqlite_to_target(
            sqlite_path=args.source,
            target_url=target_url,
            overwrite_authorized=args.overwrite_authorized,
            dry_run=args.dry_run,
        )
    import json
    print(json.dumps(res, indent=2))
    if not res.get("dry_run") and not res.get("passed", False):
        sys.exit(2)


if __name__ == "__main__":
    main()
