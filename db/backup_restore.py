"""Automated database backup & verified restore utility for Smart OPD (SQLite + PostgreSQL)."""

import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config  # noqa: E402
from db.database import create_smart_engine, mask_db_url  # noqa: E402
from db.migrate_sqlite_to_postgres import _reset_postgres_sequences, run_alembic_upgrade  # noqa: E402
from db.models import MIGRATION_TABLE_ORDER, metadata  # noqa: E402


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_database_backup(
    db_url: str = None,
    sqlite_path: str = None,
    backup_root: str = None,
    label: str = "automated",
) -> dict:
    """Create a verified compressed JSON snapshot + SHA-256 manifest (and hot SQLite copy or pg_dump when available)."""
    root = backup_root or os.environ.get("SMART_OPD_BACKUP_DIR") or config.BACKUPS_DIR
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out_dir = os.path.join(root, f"{label}_{stamp}")
    os.makedirs(out_dir, exist_ok=True)

    resolved_url = (db_url or "").strip()
    if not resolved_url:
        src_sqlite = sqlite_path or config.DB_PATH
        resolved_url = f"sqlite:///{src_sqlite.replace(chr(92), '/')}"

    artifacts = {}
    # 1. If SQLite file exists on disk, perform native SQLite online backup API copy
    if resolved_url.startswith("sqlite:///"):
        src_file = resolved_url.replace("sqlite:///", "", 1)
        if os.path.isfile(src_file):
            raw_copy = os.path.join(out_dir, "smart_opd.db")
            src = sqlite3.connect(f"file:{os.path.abspath(src_file).replace(chr(92), '/')}?mode=ro", uri=True)
            dst = sqlite3.connect(raw_copy)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            artifacts["sqlite_file"] = {"path": raw_copy, "sha256": _sha256_file(raw_copy)}

    # 2. If PostgreSQL & pg_dump binary exists on host, create native custom dump (best effort alongside logical JSON snapshot)
    pg_dump_exe = shutil.which("pg_dump")
    if resolved_url.startswith("postgresql") and pg_dump_exe:
        dump_path = os.path.join(out_dir, "smart_opd_pg.dump")
        clean_pg_url = resolved_url.replace("+pg8000", "").replace("+psycopg2", "")
        proc = subprocess.run([pg_dump_exe, "-Fc", "-f", dump_path, clean_pg_url], capture_output=True, text=True, check=False)
        if proc.returncode == 0 and os.path.isfile(dump_path):
            artifacts["pg_dump_file"] = {"path": dump_path, "sha256": _sha256_file(dump_path)}

    # 3. Portable, dialect-neutral compressed logical snapshot via SQLAlchemy (works on every host/cloud DB)
    engine = create_smart_engine(resolved_url)
    table_counts = {}
    snapshot = {}
    try:
        with engine.connect() as conn:
            for tbl_name in MIGRATION_TABLE_ORDER:
                tbl = metadata.tables[tbl_name]
                rows = conn.execute(select(tbl)).mappings().fetchall()
                snapshot[tbl_name] = [dict(r) for r in rows]
                table_counts[tbl_name] = len(snapshot[tbl_name])
    finally:
        engine.dispose()

    gz_path = os.path.join(out_dir, "smart_opd_snapshot.json.gz")
    with gzip.open(gz_path, "wt", encoding="utf-8") as gz:
        json.dump(snapshot, gz)

    gz_hash = _sha256_file(gz_path)
    manifest = {
        "created_at": dt.datetime.now().isoformat(),
        "label": label,
        "source_masked": mask_db_url(resolved_url),
        "snapshot_file": gz_path,
        "snapshot_sha256": gz_hash,
        "table_counts": table_counts,
        "total_rows": sum(table_counts.values()),
        "artifacts": artifacts,
    }
    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as mf:
        json.dump(manifest, mf, indent=2)

    manifest["backup_dir"] = out_dir
    manifest["manifest_path"] = manifest_path
    return manifest


def restore_database_backup(
    backup_dir_or_manifest: str,
    target_url: str,
    overwrite_authorized: bool = False,
    replace_existing: bool = False,
) -> dict:
    """Verify backup SHA-256 integrity and restore all tables safely into target SQLite or PostgreSQL DB."""
    manifest_path = (
        backup_dir_or_manifest
        if backup_dir_or_manifest.endswith(".json")
        else os.path.join(backup_dir_or_manifest, "manifest.json")
    )
    if not os.path.isfile(manifest_path):
        raise FileNotFoundError(f"Backup manifest not found: {manifest_path}")

    with open(manifest_path, "r", encoding="utf-8") as mf:
        manifest = json.load(mf)

    gz_path = manifest["snapshot_file"]
    if not os.path.isfile(gz_path):
        gz_path = os.path.join(os.path.dirname(manifest_path), os.path.basename(gz_path))
    actual_hash = _sha256_file(gz_path)
    if actual_hash != manifest["snapshot_sha256"]:
        raise RuntimeError("Backup integrity verification FAILED (SHA-256 checksum mismatch). Aborting restore.")

    with gzip.open(gz_path, "rt", encoding="utf-8") as gz:
        snapshot = json.load(gz)

    run_alembic = True
    if target_url.startswith("sqlite:///"):
        tgt_file = target_url.replace("sqlite:///", "", 1)
        if os.path.isfile(tgt_file):
            chk = sqlite3.connect(tgt_file)
            try:
                tbls = {r[0] for r in chk.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "user_accounts" in tbls and "alembic_version" not in tbls:
                    run_alembic = False
                    chk.row_factory = sqlite3.Row
                    from services.queue_service import ensure_schema_upgrades
                    ensure_schema_upgrades(chk)
            finally:
                chk.close()
    if run_alembic:
        run_alembic_upgrade(target_url)
    engine = create_smart_engine(target_url)
    try:
        is_pg = engine.dialect.name == "postgresql"
        with engine.begin() as conn:
            if not overwrite_authorized:
                for t in MIGRATION_TABLE_ORDER:
                    cnt = conn.execute(select(func.count()).select_from(metadata.tables[t])).scalar_one()
                    if cnt > 0:
                        raise RuntimeError(
                            f"Restore target table '{t}' already contains {cnt} rows. Pass --overwrite-authorized to permit restore."
                        )

            if replace_existing and overwrite_authorized:
                for t in reversed(MIGRATION_TABLE_ORDER):
                    conn.execute(metadata.tables[t].delete())

            for tbl_name in MIGRATION_TABLE_ORDER:
                rows = snapshot.get(tbl_name) or []
                if not rows:
                    continue
                tbl = metadata.tables[tbl_name]
                valid_cols = {c.name for c in tbl.columns}
                filtered_rows = [{k: v for k, v in r.items() if k in valid_cols} for r in rows]
                for i in range(0, len(filtered_rows), 500):
                    chunk = filtered_rows[i : i + 500]
                    if is_pg:
                        conn.execute(pg_insert(tbl).values(chunk).on_conflict_do_nothing())
                    else:
                        conn.execute(sqlite_insert(tbl).values(chunk).on_conflict_do_nothing())

            if is_pg:
                _reset_postgres_sequences(conn)

            restored_counts = {}
            for tbl_name in MIGRATION_TABLE_ORDER:
                restored_counts[tbl_name] = int(
                    conn.execute(select(func.count()).select_from(metadata.tables[tbl_name])).scalar_one()
                )

        mismatches = [
            {"table": t, "expected": manifest["table_counts"].get(t, 0), "restored": restored_counts[t]}
            for t in MIGRATION_TABLE_ORDER
            if restored_counts[t] < manifest["table_counts"].get(t, 0)
        ]
        return {
            "passed": len(mismatches) == 0,
            "checksum_verified": True,
            "target_masked": mask_db_url(target_url),
            "restored_counts": restored_counts,
            "mismatches": mismatches,
        }
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="Smart OPD Automated Backup & Verified Restore CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bak = sub.add_parser("backup", help="Create a verified backup snapshot")
    p_bak.add_argument("--url", default=None, help="Source DATABASE_URL (defaults to SQLite DB_PATH)")
    p_bak.add_argument("--out", default=None, help="Backup root folder")
    p_bak.add_argument("--label", default="scheduled", help="Backup label prefix")

    p_res = sub.add_parser("restore", help="Verify checksum & restore snapshot into target database")
    p_res.add_argument("--manifest", required=True, help="Backup folder or manifest.json path")
    p_res.add_argument("--target", required=True, help="Target DATABASE_URL")
    p_res.add_argument("--overwrite-authorized", action="store_true", help="Permit idempotent restore onto populated target")

    args = parser.parse_args()
    if args.cmd == "backup":
        res = create_database_backup(db_url=args.url, backup_root=args.out, label=args.label)
        print(json.dumps(res, indent=2))
    elif args.cmd == "restore":
        res = restore_database_backup(args.manifest, args.target, overwrite_authorized=args.overwrite_authorized)
        print(json.dumps(res, indent=2))
        if not res.get("passed"):
            sys.exit(2)


if __name__ == "__main__":
    main()
