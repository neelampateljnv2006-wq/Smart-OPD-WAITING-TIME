"""Live link between the website and the MATLAB desktop worker.

    Patient page -> Flask API -> SQLite (prediction_requests) <- polled every 2 s by the MATLAB worker
                                         ^ result is written back by the worker, Flask returns it to the page

The database is the only meeting point (no shared Excel file), so nothing can be half-written or locked.
The MATLAB worker authenticates with a secret key; if no worker answers in time the website falls back to
the saved-model prediction path.
"""

import datetime as dt
import json
import math
import os
import secrets
import sqlite3
import time

import config

WORKER_ONLINE_SECS = 8        # worker counts as online if it asked for work within this time
CLAIM_STALE_SECS = 20         # a claimed request nobody finished goes back to "pending"
DEFAULT_WAIT_SECS = 6.0       # how long the website waits for MATLAB before using the fallback
WAIT_CATEGORIES = ("Low", "Moderate", "High")
KEY_FILE = os.path.join(config.BASE_DIR, "instance", "matlab_worker_key.txt")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS prediction_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'done', 'failed', 'expired')),
    payload_json  TEXT NOT NULL,
    result_json   TEXT,
    error_message TEXT,
    requested_by  TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    claimed_at    TEXT,
    completed_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_prediction_requests_status ON prediction_requests (status, id);
CREATE TABLE IF NOT EXISTS matlab_worker (
    id        INTEGER PRIMARY KEY CHECK (id = 1),
    last_seen TEXT,
    host      TEXT,
    version   TEXT
);
INSERT OR IGNORE INTO matlab_worker (id) VALUES (1);
"""


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _ts(moment: dt.datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


_ready_paths = set()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    if config.DB_PATH not in _ready_paths:  # create the two small tables on first use of any database file
        ensure_live_tables(conn)
        _ready_paths.add(config.DB_PATH)
    return conn


def ensure_live_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    conn.commit()


def live_enabled() -> bool:
    return not config.USE_SQLALCHEMY_DAL and os.environ.get("SMART_OPD_MATLAB_LIVE", "1").strip().lower() not in ("0", "false", "no", "off")


# ---------------------------------------------------------------- worker key
def get_worker_key() -> str:
    """Secret the MATLAB app uses. Env var wins; otherwise a random key is created once in instance/."""
    env_key = os.environ.get("SMART_OPD_MATLAB_KEY", "").strip()
    if env_key:
        return env_key
    try:
        with open(KEY_FILE, "r", encoding="utf-8") as fh:
            key = fh.read().strip()
            if key:
                return key
    except FileNotFoundError:
        pass
    return regenerate_worker_key()


def regenerate_worker_key() -> str:
    key = secrets.token_urlsafe(24)
    os.makedirs(os.path.dirname(KEY_FILE), exist_ok=True)
    with open(KEY_FILE, "w", encoding="utf-8") as fh:
        fh.write(key)
    try:
        os.chmod(KEY_FILE, 0o600)
    except OSError:
        pass
    return key


def key_is_valid(provided: str) -> bool:
    return bool(provided) and secrets.compare_digest(str(provided), get_worker_key())


# ---------------------------------------------------------- worker-side API
def _touch_worker(conn, host: str = "", version: str = "") -> None:
    conn.execute(
        "UPDATE matlab_worker SET last_seen = ?, host = COALESCE(NULLIF(?, ''), host), version = COALESCE(NULLIF(?, ''), version) WHERE id = 1",
        (_ts(_now()), host[:80], version[:40]),
    )


def claim_pending(limit: int = 5, host: str = "", version: str = ""):
    """Heartbeat + hand out pending requests (marked 'processing' so nobody else takes them)."""
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _touch_worker(conn, host, version)
        stale = _ts(_now() - dt.timedelta(seconds=CLAIM_STALE_SECS))
        conn.execute("UPDATE prediction_requests SET status = 'pending', claimed_at = NULL WHERE status = 'processing' AND claimed_at < ?", (stale,))
        rows = conn.execute(
            "SELECT id, payload_json FROM prediction_requests WHERE status = 'pending' ORDER BY id LIMIT ?", (max(1, min(int(limit), 20)),)
        ).fetchall()
        for r in rows:
            conn.execute("UPDATE prediction_requests SET status = 'processing', claimed_at = ? WHERE id = ?", (_ts(_now()), r["id"]))
        conn.commit()
        return [{"id": r["id"], "payload": json.loads(r["payload_json"])} for r in rows]
    finally:
        conn.close()


def _clean_result(raw) -> dict:
    """Accept only the fields the website understands, with sane values."""
    if not isinstance(raw, dict):
        raise ValueError("result must be an object")
    wait = float(raw.get("predicted_wait_mins"))
    if not math.isfinite(wait) or not 0 <= wait <= 1440:
        raise ValueError("predicted_wait_mins out of range")
    category = str(raw.get("wait_category") or "")
    if category not in WAIT_CATEGORIES:
        category = "Low" if wait < 30 else ("Moderate" if wait < 60 else "High")
    base = raw.get("base_model_wait_mins")
    return {
        "predicted_wait_mins": round(wait, 1),
        "base_model_wait_mins": round(float(base), 1) if base is not None and math.isfinite(float(base)) else None,
        "formatted_duration": str(raw.get("formatted_duration") or f"{int(wait // 60)} hr {int(round(wait % 60))} min")[:40],
        "expected_consultation_start_time": str(raw.get("expected_consultation_start_time") or "")[:8],
        "wait_category": category,
        "model_used": str(raw.get("model_used") or "MATLAB model")[:60],
        "engine": f"{str(raw.get('engine') or 'MATLAB')[:30]} (live)",
        "disclaimer": str(raw.get("disclaimer") or "Estimated waiting time generated by the MATLAB ML model. Actual consultation start time may vary due to clinical urgency and emergency arrivals.")[:300],
    }


def store_result(request_id, ok: bool, result=None, error: str = ""):
    """Worker posts the answer. Returns (True, None) or (False, message)."""
    try:
        request_id = int(request_id)
    except (TypeError, ValueError):
        return False, "Invalid request id."
    cleaned, err = None, None
    if ok:
        try:
            cleaned = _clean_result(result)
        except (TypeError, ValueError) as exc:
            ok, err = False, f"Worker returned an invalid result: {exc}"
    conn = _connect()
    try:
        row = conn.execute("SELECT status FROM prediction_requests WHERE id = ?", (request_id,)).fetchone()
        if not row:
            return False, "Unknown request."
        if row["status"] not in ("processing", "pending"):
            return False, "Request is no longer open."
        if ok:
            conn.execute("UPDATE prediction_requests SET status = 'done', result_json = ?, completed_at = ? WHERE id = ?",
                         (json.dumps(cleaned), _ts(_now()), request_id))
        else:
            conn.execute("UPDATE prediction_requests SET status = 'failed', error_message = ?, completed_at = ? WHERE id = ?",
                         ((err or error or "MATLAB error")[:300], _ts(_now()), request_id))
        conn.commit()
        return True, None
    finally:
        conn.close()


# ----------------------------------------------------------- website-side API
def worker_status() -> dict:
    conn = _connect()
    try:
        row = conn.execute("SELECT last_seen, host, version FROM matlab_worker WHERE id = 1").fetchone()
        counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM prediction_requests GROUP BY status").fetchall()}
    finally:
        conn.close()
    last_seen = row["last_seen"] if row else None
    online = False
    seconds_ago = None
    if last_seen:
        seconds_ago = int((_now() - dt.datetime.strptime(last_seen, "%Y-%m-%d %H:%M:%S")).total_seconds())
        online = seconds_ago <= WORKER_ONLINE_SECS
    return {
        "online": online, "last_seen": last_seen, "seconds_ago": seconds_ago,
        "host": row["host"] if row else None, "version": row["version"] if row else None,
        "answered": counts.get("done", 0), "failed": counts.get("failed", 0) + counts.get("expired", 0),
    }


def worker_online() -> bool:
    return live_enabled() and worker_status()["online"]


def predict_via_worker(payload: dict, requested_by: str = "", wait_secs: float = None):
    """Queue a request and wait briefly for MATLAB. Returns the result dict, or None to use the fallback."""
    if not live_enabled() or not worker_online():
        return None
    wait_secs = float(os.environ.get("SMART_OPD_MATLAB_WAIT_SECS", DEFAULT_WAIT_SECS)) if wait_secs is None else wait_secs
    conn = _connect()
    try:
        conn.execute("DELETE FROM prediction_requests WHERE created_at < datetime('now', '-1 day')")
        cur = conn.execute("INSERT INTO prediction_requests (payload_json, requested_by) VALUES (?, ?)", (json.dumps(payload), requested_by or None))
        request_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    deadline = time.monotonic() + max(0.5, wait_secs)
    while time.monotonic() < deadline:
        time.sleep(0.15)
        conn = _connect()
        try:
            row = conn.execute("SELECT status, result_json FROM prediction_requests WHERE id = ?", (request_id,)).fetchone()
        finally:
            conn.close()
        if row and row["status"] == "done":
            return json.loads(row["result_json"])
        if row and row["status"] == "failed":
            return None

    conn = _connect()
    try:
        conn.execute("UPDATE prediction_requests SET status = 'expired' WHERE id = ? AND status IN ('pending', 'processing')", (request_id,))
        conn.commit()
    finally:
        conn.close()
    return None
