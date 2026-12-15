"""One-time controlled Super Admin initialization CLI (no hardcoded passwords)."""

import getpass
import os
import sqlite3
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config  # noqa: E402
from db.database import open_adapted_connection  # noqa: E402
from services.auth_service import bootstrap_super_admin  # noqa: E402
from services.queue_service import ensure_schema_upgrades  # noqa: E402


def main():
    uid = os.environ.get("SMART_OPD_SUPER_ADMIN_ID") or input("Super Admin Unique ID [SUPER-01]: ").strip() or "SUPER-01"
    name = os.environ.get("SMART_OPD_SUPER_ADMIN_NAME") or input("Full Name: ").strip()
    email = os.environ.get("SMART_OPD_SUPER_ADMIN_EMAIL") or input("Verified Email: ").strip()
    mobile = os.environ.get("SMART_OPD_SUPER_ADMIN_MOBILE") or input("Verified Mobile (+91...): ").strip()
    pw = os.environ.get("SMART_OPD_BOOTSTRAP_SUPER_ADMIN_PW") or getpass.getpass("Strong Password (8+ chars, upper/lower/digit): ")
    confirm = pw if os.environ.get("SMART_OPD_BOOTSTRAP_SUPER_ADMIN_PW") else getpass.getpass("Confirm Password: ")

    if config.USE_SQLALCHEMY_DAL:
        conn = open_adapted_connection()
    else:
        conn = sqlite3.connect(config.DB_PATH)
        conn.row_factory = sqlite3.Row
        ensure_schema_upgrades(conn)

    try:
        res, err = bootstrap_super_admin(conn, uid, name, pw, email, mobile, confirm_password=confirm)
        if err:
            print(f"ERROR ({err[1]}): {err[0]}", file=sys.stderr)
            sys.exit(1)
        print(f"Super Admin '{res['unique_id']}' ({res['display_name']}) created cleanly.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
