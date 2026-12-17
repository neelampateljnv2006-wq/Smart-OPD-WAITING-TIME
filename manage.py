"""Smart OPD management commands for the Head of Hospital (run on the machine hosting the app).

    python manage.py setup-head                 create / reset the Head login (prompts for details)
    python manage.py reset-password USER_ID     issue a new temporary password for any account
    python manage.py list-users [ROLE]          show all logins
    python manage.py backup                     save a consistent copy of the database to ./backups
    python manage.py check                      verify the installation
"""

import argparse
import getpass
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import config  # noqa: E402
from db.init_db import build_database  # noqa: E402
from services import admin_service  # noqa: E402
from services.auth_service import (  # noqa: E402
    admin_reset_password,
    ensure_auth_tables_and_seed,
    ensure_head_account,
    normalize_unique_id,
    validate_password_strength,
)


def _connect() -> sqlite3.Connection:
    if not os.path.exists(config.DB_PATH):
        print("Creating the database for the first time...")
        build_database(force_reset=False)
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    ensure_auth_tables_and_seed(conn)
    return conn


def cmd_setup_head(args) -> int:
    uid = normalize_unique_id(args.user_id or input("Head user name [ADMIN-01]: ") or "ADMIN-01")
    name = args.name or input("Full name [Head of Hospital]: ") or "Head of Hospital"
    password = args.password
    if not password:
        password = getpass.getpass("Temporary password (blank = generate one): ") or None
    if password:
        problem = validate_password_strength(password, unique_id=uid)
        if problem:
            print(f"Password rejected: {problem}")
            return 1
    conn = _connect()
    try:
        issued = ensure_head_account(conn, unique_id=uid, display_name=name, password=password, force=True)
    except ValueError as exc:
        print(f"Error: {exc}")
        return 1
    finally:
        conn.close()
    print(f"\nHead login ready.\n  User name : {uid}\n  Password  : {issued}\nYou will be asked to choose a new password at first sign-in.")
    return 0


def cmd_reset_password(args) -> int:
    conn = _connect()
    try:
        res, err = admin_reset_password(conn, args.user_id, "manage.py", "admin")
        if err:
            print(f"Error: {err[0]}")
            return 1
        conn.commit()
    finally:
        conn.close()
    print(f"New temporary password for {res['unique_id']}: {res['temporary_password']}")
    return 0


def cmd_list_users(args) -> int:
    conn = _connect()
    try:
        users = admin_service.list_users(conn, role=args.role or "")
    finally:
        conn.close()
    for u in users:
        state = "active" if u["is_registered"] else "awaiting activation"
        print(f"{u['unique_id']:<16} {u['role']:<13} {u['display_name']:<30} {state}")
    print(f"\n{len(users)} account(s).")
    return 0


def cmd_backup(_args) -> int:
    _connect().close()
    print(f"Backup saved: {admin_service.make_backup()}")
    return 0


def cmd_check(_args) -> int:
    ok = True
    try:
        conn = _connect()
        n = conn.execute("SELECT COUNT(*) FROM user_accounts WHERE role = 'admin'").fetchone()[0]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        conn.close()
        print(f"Database file : {config.DB_PATH}")
        print(f"Integrity     : {integrity}")
        print(f"Admin logins  : {n}" + ("" if n else "  <- run: python manage.py setup-head"))
        ok = integrity == "ok" and n > 0
    except Exception as exc:  # noqa: BLE001 - diagnostic tool
        print(f"Problem: {exc}")
        ok = False
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("setup-head")
    p.add_argument("--user-id")
    p.add_argument("--name")
    p.add_argument("--password")
    p.set_defaults(func=cmd_setup_head)
    p = sub.add_parser("reset-password")
    p.add_argument("user_id")
    p.set_defaults(func=cmd_reset_password)
    p = sub.add_parser("list-users")
    p.add_argument("role", nargs="?")
    p.set_defaults(func=cmd_list_users)
    sub.add_parser("backup").set_defaults(func=cmd_backup)
    sub.add_parser("check").set_defaults(func=cmd_check)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
