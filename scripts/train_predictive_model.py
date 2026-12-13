"""CLI utility to train & export Smart OPD predictive models from configured SQLite/PostgreSQL database."""

import argparse
import json
import os
import sqlite3
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config  # noqa: E402
from db.database import open_adapted_connection  # noqa: E402
from services.predictive_trainer import (  # noqa: E402
    MODEL_METADATA_PATH,
    fetch_historical_visits_from_db,
    train_and_export_from_db,
)


def main():
    parser = argparse.ArgumentParser(description="Train Smart OPD predictive models from DB history.")
    parser.add_argument(
        "--min-new-rows",
        type=int,
        default=0,
        help="Skip retraining unless completed visits grew by at least this many rows since last run.",
    )
    args = parser.parse_args()

    if config.USE_SQLALCHEMY_DAL:
        conn = open_adapted_connection()
    else:
        conn = sqlite3.connect(f"file:{os.path.abspath(config.DB_PATH).replace(chr(92), '/')}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    try:
        if args.min_new_rows > 0 and os.path.isfile(MODEL_METADATA_PATH):
            with open(MODEL_METADATA_PATH, "r", encoding="utf-8") as mf:
                prev_meta = json.load(mf)
            prev_rows = int(prev_meta.get("totalSourceRows") or 0)
            cur_rows = len(fetch_historical_visits_from_db(conn))
            if (cur_rows - prev_rows) < args.min_new_rows:
                print(json.dumps({
                    "status": "skipped",
                    "reason": f"Only {cur_rows - prev_rows} new completed visits (< --min-new-rows {args.min_new_rows}).",
                    "previousSourceRows": prev_rows,
                    "currentSourceRows": cur_rows,
                }, indent=2))
                return

        meta = train_and_export_from_db(conn)
        print(json.dumps(meta, indent=2))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
