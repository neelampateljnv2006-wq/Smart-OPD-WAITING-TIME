"""CLI utility to train & export Smart OPD predictive models from configured SQLite/PostgreSQL database."""

import json
import os
import sqlite3
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config  # noqa: E402
from db.database import open_adapted_connection  # noqa: E402
from services.predictive_trainer import train_and_export_from_db  # noqa: E402


def main():
    if config.USE_SQLALCHEMY_DAL:
        conn = open_adapted_connection()
    else:
        conn = sqlite3.connect(f"file:{os.path.abspath(config.DB_PATH).replace(chr(92), '/')}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    try:
        meta = train_and_export_from_db(conn)
        print(json.dumps(meta, indent=2))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
