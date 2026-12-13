"""SQLAlchemy engine factory, connection pooling, safe transaction scope & SQL compatibility layer."""

from contextlib import contextmanager
from decimal import Decimal
import re
import sqlite3
import ssl
import threading
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError as SAIntegrityError
from sqlalchemy.pool import NullPool, QueuePool, StaticPool

import config

DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError, SAIntegrityError)

_ENGINE_LOCK = threading.Lock()
_ENGINES = {}


def mask_db_url(raw_url: str) -> str:
    """Redact credentials from a SQLAlchemy/PostgreSQL URL before logging or display."""
    if not raw_url:
        return ""
    try:
        parts = urlsplit(raw_url)
        if parts.password or parts.username:
            host_part = parts.hostname or ""
            if parts.port:
                host_part = f"{host_part}:{parts.port}"
            netloc = f"***:***@{host_part}" if host_part else "***:***"
            return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except Exception:
        pass
    return re.sub(r"://([^:@]+):([^@]+)@", "://***:***@", raw_url)


def create_smart_engine(db_url: str = None):
    """Create a configured SQLAlchemy Engine with PostgreSQL QueuePool or SQLite concurrency pragmas."""
    url = (db_url or config.get_database_url()).strip()
    is_sqlite = url.startswith("sqlite:")

    if is_sqlite:
        connect_args = {"check_same_thread": False, "timeout": 15}
        if ":memory:" in url or "mode=memory" in url:
            engine = create_engine(
                url,
                poolclass=StaticPool,
                connect_args=connect_args,
                future=True,
            )
        else:
            engine = create_engine(
                url,
                pool_pre_ping=True,
                connect_args=connect_args,
                future=True,
            )

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _conn_record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys = ON")
            cur.execute("PRAGMA journal_mode = WAL")
            cur.execute("PRAGMA busy_timeout = 15000")
            cur.close()

        return engine

    # PostgreSQL / client-server relational engine with QueuePool
    connect_args = {}
    if "+pg8000" in url:
        parts = urlsplit(url)
        qs = parse_qs(parts.query)
        sslmode = (qs.pop("sslmode", ["prefer"])[0] or "prefer").lower()
        if sslmode in ("require", "verify-ca", "verify-full"):
            ctx = ssl.create_default_context()
            if sslmode == "require":
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            connect_args["ssl_context"] = ctx
        clean_query = urlencode({k: v[0] for k, v in qs.items()})
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, clean_query, parts.fragment))

    if config.IS_SERVERLESS:
        return create_engine(
            url,
            poolclass=NullPool,
            pool_pre_ping=True,
            connect_args=connect_args,
            future=True,
        )

    pool_size = min(config.DB_POOL_SIZE, 3) if config.IS_RENDER else config.DB_POOL_SIZE
    max_overflow = min(config.DB_MAX_OVERFLOW, 5) if config.IS_RENDER else config.DB_MAX_OVERFLOW
    pool_recycle = min(config.DB_POOL_RECYCLE, 300) if config.IS_RENDER else config.DB_POOL_RECYCLE

    return create_engine(
        url,
        poolclass=QueuePool,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=config.DB_POOL_TIMEOUT,
        pool_recycle=pool_recycle,
        pool_pre_ping=True,
        connect_args=connect_args,
        future=True,
    )


def get_engine(db_url: str = None):
    """Return a cached pooled Engine per resolved URL."""
    resolved = (db_url or config.get_database_url()).strip()
    with _ENGINE_LOCK:
        eng = _ENGINES.get(resolved)
        if eng is None:
            eng = create_smart_engine(resolved)
            _ENGINES[resolved] = eng
        return eng


def dispose_all_engines():
    with _ENGINE_LOCK:
        for eng in _ENGINES.values():
            eng.dispose()
        _ENGINES.clear()


class AdaptedRow(dict):
    """Supports both dict lookup row['col'] and positional index row[0] like sqlite3.Row."""

    def __init__(self, mapping):
        normalized = {k: (float(v) if isinstance(v, Decimal) else v) for k, v in mapping.items()}
        super().__init__(normalized)
        self._values = list(normalized.values())

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)

    def keys(self):
        return list(super().keys())


class AdaptedCursor:
    """Cursor-compatible wrapper around SQLAlchemy Result."""

    def __init__(self, result, lastrowid=None):
        self._result = result
        self.lastrowid = lastrowid
        self.rowcount = result.rowcount if result is not None else 0

    def fetchone(self):
        if self._result is None or not self._result.returns_rows:
            return None
        row = self._result.mappings().fetchone()
        return AdaptedRow(row) if row is not None else None

    def fetchall(self):
        if self._result is None or not self._result.returns_rows:
            return []
        return [AdaptedRow(r) for r in self._result.mappings().fetchall()]


_QMARK_RE = re.compile(r"'[^']*'|\?")


def _translate_sql_and_params(sql: str, params, dialect_name: str):
    """Safely convert positional ? placeholders to SQLAlchemy bound :pN parameters without touching string literals."""
    bound = {}
    idx = 0
    seq = list(params) if params is not None else []

    def _repl(match):
        nonlocal idx
        tok = match.group(0)
        if tok != "?":
            return tok
        pname = f"p{idx}"
        bound[pname] = seq[idx] if idx < len(seq) else None
        idx += 1
        return f":{pname}"

    translated = _QMARK_RE.sub(_repl, sql)

    if dialect_name == "postgresql":
        translated = translated.replace("datetime('now')", "CURRENT_TIMESTAMP")
        if re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+", translated, flags=re.IGNORECASE):
            translated = re.sub(
                r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+",
                "INSERT INTO ",
                translated,
                flags=re.IGNORECASE,
            ).rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"

    return translated, bound


_STRING_PK_TABLES = {"login_rate_limits", "lab_tests"}
_INSERT_TABLE_RE = re.compile(r"^\s*INSERT\s+INTO\s+([a-zA-Z0-9_]+)", flags=re.IGNORECASE)


class DbConnectionAdapter:
    """Wraps a SQLAlchemy Connection to execute parameterized queries, transactions & multi-dialect SQL cleanly."""

    def __init__(self, sa_conn, engine=None):
        self.sa_conn = sa_conn
        self.engine = engine
        self.dialect_name = sa_conn.dialect.name

    def execute(self, sql: str, params=()):
        translated, bound = _translate_sql_and_params(sql, params, self.dialect_name)
        m_ins = _INSERT_TABLE_RE.match(translated)
        lastrowid = None

        if (
            m_ins
            and self.dialect_name == "postgresql"
            and m_ins.group(1).lower() not in _STRING_PK_TABLES
            and "RETURNING" not in translated.upper()
            and "ON CONFLICT DO NOTHING" not in translated.upper()
        ):
            res = self.sa_conn.execute(text(translated.rstrip().rstrip(";") + " RETURNING id"), bound)
            row = res.fetchone()
            lastrowid = row[0] if row else None
            return AdaptedCursor(res, lastrowid=lastrowid)

        res = self.sa_conn.execute(text(translated), bound)
        if m_ins and self.dialect_name == "sqlite":
            lastrowid = getattr(res, "lastrowid", None)
        return AdaptedCursor(res, lastrowid=lastrowid)

    def executescript(self, script_sql: str):
        for stmt in [s.strip() for s in script_sql.split(";") if s.strip()]:
            if self.dialect_name == "postgresql" and stmt.upper().startswith("PRAGMA"):
                continue
            self.execute(stmt)

    def commit(self):
        self.sa_conn.commit()

    def rollback(self):
        self.sa_conn.rollback()

    def close(self):
        self.sa_conn.close()


def open_adapted_connection(db_url: str = None) -> DbConnectionAdapter:
    eng = get_engine(db_url)
    sa_conn = eng.connect()
    return DbConnectionAdapter(sa_conn, engine=eng)


def table_exists(conn, table_name: str) -> bool:
    """Check table existence across both SQLite and PostgreSQL connections cleanly."""
    if getattr(conn, "dialect_name", "sqlite") == "postgresql":
        row = conn.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = ?",
            (table_name,),
        ).fetchone()
        return bool(row)
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return bool(row)


@contextmanager
def transaction_scope(db_url: str = None):
    """Context manager checking out a pooled connection, committing cleanly or rolling back on error."""
    conn = open_adapted_connection(db_url)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
