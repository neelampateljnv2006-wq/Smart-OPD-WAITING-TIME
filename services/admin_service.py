"""Head-of-hospital console helpers: system overview, user directory, read-only database browser, backups."""

import datetime as dt
import os
import sqlite3

import config
from services.mail_service import delivery_mode

HIDDEN_COLUMNS = {"password_hash", "token_hash"}
MAX_PAGE = 200


def _is_sqlite(conn) -> bool:
    return getattr(conn, "dialect_name", "sqlite") == "sqlite"


def list_tables(conn):
    """Every user table with its row count (read-only)."""
    names = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    out = []
    for n in names:
        try:
            cnt = conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]
        except Exception:
            cnt = None
        out.append({"name": n, "rows": cnt})
    return out


def browse_table(conn, table: str, limit: int = 50, offset: int = 0, query: str = ""):
    """Return a page of rows. Table/columns are validated against the schema; secrets are never returned."""
    known = {t["name"] for t in list_tables(conn)}
    if table not in known:
        return None, ("Unknown table.", 404)
    limit = max(1, min(int(limit or 50), MAX_PAGE))
    offset = max(0, int(offset or 0))
    cols_info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    all_cols = [c[1] for c in cols_info]
    cols = [c for c in all_cols if c.lower() not in HIDDEN_COLUMNS]
    if not cols:
        return None, ("This table has no viewable columns.", 400)
    col_sql = ", ".join(f'"{c}"' for c in cols)

    where, params = "", []
    q = (query or "").strip()
    if q:
        like_cols = cols[:14]
        where = " WHERE " + " OR ".join(f'CAST("{c}" AS TEXT) LIKE ?' for c in like_cols)
        params = [f"%{q}%"] * len(like_cols)

    total = conn.execute(f'SELECT COUNT(*) FROM "{table}"{where}', params).fetchone()[0]
    rows = conn.execute(
        f'SELECT {col_sql} FROM "{table}"{where} ORDER BY 1 DESC LIMIT ? OFFSET ?',
        params + [limit, offset],
    ).fetchall()
    return {
        "table": table,
        "columns": cols,
        "hidden_columns": [c for c in all_cols if c.lower() in HIDDEN_COLUMNS],
        "rows": [[(None if v is None else (v if isinstance(v, (int, float, str)) else str(v))) for v in tuple(r)] for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }, None


def list_users(conn, role: str = "", q: str = "", limit: int = 300):
    sql = (
        "SELECT unique_id, role, display_name, department, email, is_registered, must_change_password, "
        "failed_login_attempts, locked_until, issued_at, registered_at, last_login_at FROM user_accounts WHERE 1=1"
    )
    params = []
    if role:
        sql += " AND role = ?"
        params.append(role)
    if q:
        sql += " AND (UPPER(unique_id) LIKE UPPER(?) OR UPPER(display_name) LIKE UPPER(?))"
        params += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'doctor' THEN 1 WHEN 'patient' THEN 9 ELSE 2 END, id DESC LIMIT ?"
    params.append(int(limit))
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def overview(conn):
    roles = {r["role"]: r["n"] for r in conn.execute("SELECT role, COUNT(*) AS n FROM user_accounts GROUP BY role").fetchall()}
    pending = conn.execute(
        "SELECT COUNT(*) FROM user_accounts WHERE role = 'patient' AND last_login_at IS NULL"
    ).fetchone()[0]
    locked_now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
    locked = conn.execute("SELECT COUNT(*) FROM user_accounts WHERE locked_until IS NOT NULL AND locked_until > ?", (locked_now,)).fetchone()[0]
    db_path = config.DB_PATH
    size_kb = round(os.path.getsize(db_path) / 1024, 1) if os.path.isfile(db_path) else None
    return {
        "accounts_by_role": roles,
        "patients_awaiting_first_signin": pending,
        "locked_accounts": locked,
        "database_file": db_path,
        "database_size_kb": size_kb,
        "tables": len(list_tables(conn)),
        "email_delivery": delivery_mode(),
        "queue_waiting": conn.execute("SELECT COUNT(*) FROM opd_queue WHERE status = 'Waiting'").fetchone()[0],
        "doctors": conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0],
        "patients": conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0],
    }


def recent_audit(conn, limit: int = 200):
    return [dict(r) for r in conn.execute(
        "SELECT id, created_at, actor_uid, actor_role, action, entity_type, entity_id, details FROM audit_logs ORDER BY id DESC LIMIT ?",
        (max(1, min(int(limit), 1000)),),
    ).fetchall()]


def make_backup() -> str:
    """Consistent online SQLite backup into ./backups (safe while the app is running)."""
    os.makedirs(config.BACKUPS_DIR, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = os.path.join(config.BACKUPS_DIR, f"smart_opd_{stamp}.db")
    src = sqlite3.connect(config.DB_PATH)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()
    return dest
