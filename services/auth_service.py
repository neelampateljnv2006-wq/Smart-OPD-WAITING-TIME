"""Role-based authentication, lockout/rate-limiting, password policy, reset tokens, consent & audit logging."""

import datetime as dt
import hashlib
import os
import re
import secrets
import sqlite3
from werkzeug.security import check_password_hash, generate_password_hash

import config

VALID_ROLES = ("admin", "doctor", "receptionist", "pharmacist", "lab_tech", "patient")
STAFF_ROLES = ("admin", "doctor", "receptionist", "pharmacist", "lab_tech")

STAFF_SEEDS = [
    ("ADMIN-01", "admin", "Hospital Administrator", "Administration"),
    ("REC-01", "receptionist", "OPD Reception Desk", "Front Desk"),
    ("PHARM-01", "pharmacist", "OPD Chief Pharmacist", "Pharmacy"),
    ("LAB-01", "lab_tech", "Central Lab Technologist", "Laboratory"),
]

_SENSITIVE_DETAIL_RE = re.compile(
    r"(password|passwd|secret|token|bearer|authorization)\s*[:=]\s*\S+",
    flags=re.IGNORECASE,
)


def _bootstrap_password_hash(env_var_name: str = None) -> str:
    """Resolve bootstrap hash from explicit environment provisioning or generate a strong random secret."""
    raw = ""
    if env_var_name:
        raw = (os.environ.get(env_var_name) or "").strip()
    if not raw:
        raw = (os.environ.get("SMART_OPD_BOOTSTRAP_STAFF_PW") or "").strip()
    if not raw:
        # Cryptographically random initial credential — never static or logged
        raw = f"Init#{secrets.token_urlsafe(12)}9A"
    return generate_password_hash(raw)


def _hash_reset_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").strip().encode("utf-8")).hexdigest()


def _sanitize_audit_details(details: str) -> str:
    if not details:
        return details
    return _SENSITIVE_DETAIL_RE.sub(lambda m: f"{m.group(1)}=[REDACTED]", str(details))[:500]


def validate_password_strength(password: str, unique_id: str = None):
    """Enforce strong password rules (min 8 chars, upper, lower, digit)."""
    if not password or len(password) < 8:
        return "Password must be at least 8 characters long."
    if len(password) > 128:
        return "Password must not exceed 128 characters."
    if not re.search(r"[A-Z]", password):
        return "Password must contain at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return "Password must contain at least one lowercase letter."
    if not re.search(r"\d", password):
        return "Password must contain at least one number."
    if unique_id and normalize_unique_id(password) == normalize_unique_id(unique_id):
        return "Password must not be identical to your User ID."
    return None


def _migrate_user_accounts_table_if_needed(conn: sqlite3.Connection):
    """Non-destructively upgrade user_accounts schema cleanly on SQLite (PostgreSQL uses Alembic)."""
    if getattr(conn, "dialect_name", "sqlite") == "postgresql":
        return
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'user_accounts'"
    ).fetchone()
    if not row:
        return
    ddl = row["sql"] or ""
    if "'admin'" not in ddl or "consent_given" not in ddl:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(user_accounts)").fetchall()}
        has_consent = "consent_given" in cols
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            """
            CREATE TABLE user_accounts_v2 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unique_id TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL CHECK (role IN ('admin', 'doctor', 'receptionist', 'pharmacist', 'lab_tech', 'patient')),
                display_name TEXT NOT NULL,
                department TEXT,
                doctor_id TEXT,
                issued_by_doctor_id TEXT,
                notes TEXT,
                password_hash TEXT,
                is_registered INTEGER NOT NULL DEFAULT 0 CHECK (is_registered IN (0, 1)),
                consent_given INTEGER NOT NULL DEFAULT 0 CHECK (consent_given IN (0, 1)),
                consent_timestamp TEXT,
                must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
                failed_login_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT,
                password_updated_at TEXT,
                issued_at TEXT NOT NULL DEFAULT (datetime('now')),
                registered_at TEXT,
                last_login_at TEXT
            )
            """
        )
        if has_consent:
            conn.execute(
                """
                INSERT INTO user_accounts_v2 (
                    id, unique_id, role, display_name, department, doctor_id, issued_by_doctor_id,
                    notes, password_hash, is_registered, consent_given, consent_timestamp,
                    issued_at, registered_at, last_login_at
                )
                SELECT id, unique_id, role, display_name, department, doctor_id, issued_by_doctor_id,
                       notes, password_hash, is_registered, consent_given, consent_timestamp,
                       issued_at, registered_at, last_login_at
                FROM user_accounts
                """
            )
        else:
            conn.execute(
                """
                INSERT INTO user_accounts_v2 (
                    id, unique_id, role, display_name, department, doctor_id, issued_by_doctor_id,
                    notes, password_hash, is_registered, consent_given, consent_timestamp,
                    issued_at, registered_at, last_login_at
                )
                SELECT id, unique_id, role, display_name, department, doctor_id, issued_by_doctor_id,
                       notes, password_hash, is_registered, is_registered, registered_at,
                       issued_at, registered_at, last_login_at
                FROM user_accounts
                """
            )
        conn.execute("DROP TABLE user_accounts")
        conn.execute("ALTER TABLE user_accounts_v2 RENAME TO user_accounts")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_accounts_uid ON user_accounts(unique_id, role)")
        conn.execute("PRAGMA foreign_keys = ON")

    cols = {r["name"] for r in conn.execute("PRAGMA table_info(user_accounts)").fetchall()}
    added_policy_cols = False
    if "must_change_password" not in cols:
        conn.execute("ALTER TABLE user_accounts ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0")
        added_policy_cols = True
    if "failed_login_attempts" not in cols:
        conn.execute("ALTER TABLE user_accounts ADD COLUMN failed_login_attempts INTEGER NOT NULL DEFAULT 0")
    if "locked_until" not in cols:
        conn.execute("ALTER TABLE user_accounts ADD COLUMN locked_until TEXT")
    if "password_updated_at" not in cols:
        conn.execute("ALTER TABLE user_accounts ADD COLUMN password_updated_at TEXT")
        added_policy_cols = True

    # Force default/initial staff accounts (which have not explicitly rotated passwords yet) to change password first
    if added_policy_cols:
        conn.execute(
            """
            UPDATE user_accounts
            SET must_change_password = 1
            WHERE role IN ('admin', 'doctor', 'receptionist', 'pharmacist', 'lab_tech')
              AND password_updated_at IS NULL
            """
        )


def ensure_auth_tables_and_seed(conn: sqlite3.Connection):
    """Idempotently create auth/security/audit tables and seed staff & doctor accounts cleanly."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unique_id TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL CHECK (role IN ('admin', 'doctor', 'receptionist', 'pharmacist', 'lab_tech', 'patient')),
            display_name TEXT NOT NULL,
            department TEXT,
            doctor_id TEXT,
            issued_by_doctor_id TEXT,
            notes TEXT,
            password_hash TEXT,
            is_registered INTEGER NOT NULL DEFAULT 0 CHECK (is_registered IN (0, 1)),
            consent_given INTEGER NOT NULL DEFAULT 0 CHECK (consent_given IN (0, 1)),
            consent_timestamp TEXT,
            must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
            failed_login_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT,
            password_updated_at TEXT,
            issued_at TEXT NOT NULL DEFAULT (datetime('now')),
            registered_at TEXT,
            last_login_at TEXT
        )
        """
    )
    _migrate_user_accounts_table_if_needed(conn)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_accounts_uid ON user_accounts(unique_id, role)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_uid TEXT NOT NULL,
            actor_role TEXT NOT NULL,
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT,
            details TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_type, entity_id)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS login_rate_limits (
            limit_key TEXT PRIMARY KEY,
            failed_count INTEGER NOT NULL DEFAULT 0,
            window_start TEXT NOT NULL,
            locked_until TEXT
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS password_reset_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unique_id TEXT NOT NULL,
            token_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            created_by_uid TEXT,
            request_ip TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pwd_reset_uid ON password_reset_tokens(unique_id)")

    pred_cols = {r["name"] for r in conn.execute("PRAGMA table_info(prediction_logs)").fetchall()}
    if "requested_by_uid" not in pred_cols:
        conn.execute("ALTER TABLE prediction_logs ADD COLUMN requested_by_uid TEXT")

    doctors = conn.execute("SELECT doctor_id, doctor_name, department_name FROM doctors").fetchall()
    doc_hash = None
    for d in doctors:
        exists = conn.execute("SELECT 1 FROM user_accounts WHERE unique_id = ?", (d["doctor_id"],)).fetchone()
        if not exists:
            if doc_hash is None:
                doc_hash = _bootstrap_password_hash("SMART_OPD_BOOTSTRAP_DOC_PW")
            conn.execute(
                """
                INSERT INTO user_accounts (
                    unique_id, role, display_name, department, doctor_id, password_hash,
                    is_registered, consent_given, must_change_password, registered_at
                ) VALUES (?, 'doctor', ?, ?, ?, ?, 1, 1, 1, datetime('now'))
                """,
                (d["doctor_id"], d["doctor_name"], d["department_name"], d["doctor_id"], doc_hash),
            )

    for uid, role, name, dept in STAFF_SEEDS:
        exists = conn.execute("SELECT 1 FROM user_accounts WHERE unique_id = ?", (uid,)).fetchone()
        if not exists:
            env_map = {
                "admin": "SMART_OPD_BOOTSTRAP_ADMIN_PW",
                "receptionist": "SMART_OPD_BOOTSTRAP_REC_PW",
                "pharmacist": "SMART_OPD_BOOTSTRAP_PHARM_PW",
                "lab_tech": "SMART_OPD_BOOTSTRAP_LAB_PW",
            }
            pw_hash = _bootstrap_password_hash(env_map.get(role))
            conn.execute(
                """
                INSERT INTO user_accounts (
                    unique_id, role, display_name, department, password_hash,
                    is_registered, consent_given, must_change_password, registered_at
                ) VALUES (?, ?, ?, ?, ?, 1, 1, 1, datetime('now'))
                """,
                (uid, role, name, dept, pw_hash),
            )
    conn.commit()


def record_audit_log(
    conn: sqlite3.Connection,
    actor_uid: str,
    actor_role: str,
    action: str,
    entity_type: str,
    entity_id: str = None,
    details: str = None,
):
    """Persist critical operational & security events cleanly without exposing sensitive secrets."""
    conn.execute(
        """
        INSERT INTO audit_logs (actor_uid, actor_role, action, entity_type, entity_id, details)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            actor_uid or "system",
            actor_role or "system",
            action,
            entity_type,
            entity_id,
            _sanitize_audit_details(details),
        ),
    )


def sync_single_doctor_account(conn: sqlite3.Connection, doctor_id: str, doctor_name: str, department: str, passcode: str = None):
    """Create or update a doctor login account cleanly without static default credentials."""
    existing = conn.execute(
        "SELECT id FROM user_accounts WHERE UPPER(unique_id) = UPPER(?) AND role = 'doctor'",
        (doctor_id,),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE user_accounts SET display_name = ?, department = ? WHERE id = ?",
            (doctor_name, department, existing["id"]),
        )
    else:
        pw_hash = generate_password_hash(passcode) if passcode else _bootstrap_password_hash("SMART_OPD_BOOTSTRAP_DOC_PW")
        conn.execute(
            """
            INSERT INTO user_accounts (
                unique_id, role, display_name, department, doctor_id, password_hash,
                is_registered, consent_given, must_change_password, registered_at
            ) VALUES (?, 'doctor', ?, ?, ?, ?, 1, 1, 1, datetime('now'))
            """,
            (doctor_id, doctor_name, department, doctor_id, pw_hash),
        )


def generate_unique_patient_id(conn: sqlite3.Connection) -> str:
    """Generate the next clean doctor-issued patient Unique ID (e.g., OPD-UID-4001)."""
    rows = conn.execute(
        """
        SELECT unique_id AS uid FROM user_accounts WHERE unique_id LIKE 'OPD-UID-%'
        UNION
        SELECT patient_id AS uid FROM patients WHERE patient_id LIKE 'OPD-UID-%'
        """
    ).fetchall()
    max_num = 4000
    for r in rows:
        m = re.match(r"^OPD-UID-(\d+)$", str(r["uid"]).strip(), flags=re.IGNORECASE)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"OPD-UID-{max_num + 1:04d}"


def normalize_unique_id(raw_uid: str) -> str:
    return re.sub(r"\s+", "", (raw_uid or "").strip()).upper()


def signup_patient_with_issued_id(
    conn: sqlite3.Connection,
    raw_unique_id: str,
    password: str,
    confirm_password: str = None,
    patient_name: str = None,
    consent_given: bool = True,
):
    """Activate a doctor-issued Unique ID with a strong hashed password and explicit privacy consent."""
    uid = normalize_unique_id(raw_unique_id)
    if not uid:
        return None, ("Please enter your doctor-issued Unique ID.", 400)
    pw_err = validate_password_strength(password, unique_id=uid)
    if pw_err:
        return None, (pw_err, 400)
    if confirm_password is not None and password != confirm_password:
        return None, ("Password and Confirm Password do not match.", 400)
    if consent_given is False:
        return None, ("Patient consent is required to activate digital outpatient medical records.", 400)

    acct = conn.execute(
        "SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?) AND role = 'patient'",
        (uid,),
    ).fetchone()
    if not acct:
        return None, (
            f"Unique ID '{uid}' was not found among doctor-issued IDs. Obtain a valid Unique ID from your OPD doctor first.",
            404,
        )
    if int(acct["is_registered"] or 0) == 1:
        return None, (
            f"Unique ID '{acct['unique_id']}' is already registered. Please use Sign In instead.",
            409,
        )

    final_name = (patient_name or "").strip() or acct["display_name"]
    pw_hash = generate_password_hash(password)

    conn.execute(
        """
        UPDATE user_accounts
        SET password_hash = ?,
            display_name = ?,
            is_registered = 1,
            consent_given = 1,
            consent_timestamp = datetime('now'),
            must_change_password = 0,
            password_updated_at = datetime('now'),
            registered_at = datetime('now'),
            last_login_at = datetime('now')
        WHERE id = ?
        """,
        (pw_hash, final_name, acct["id"]),
    )
    conn.execute("UPDATE patients SET patient_name = ? WHERE patient_id = ?", (final_name, acct["unique_id"]))
    conn.execute("UPDATE opd_queue SET patient_name = ? WHERE patient_id = ?", (final_name, acct["unique_id"]))
    record_audit_log(conn, acct["unique_id"], "patient", "SIGNUP_WITH_CONSENT", "user_accounts", acct["unique_id"], "Activated account with explicit consent")
    conn.commit()

    updated = conn.execute("SELECT * FROM user_accounts WHERE id = ?", (acct["id"],)).fetchone()
    return dict(updated), None


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _record_ip_failure(conn: sqlite3.Connection, client_ip: str, now_dt: dt.datetime) -> bool:
    """Increment per-IP failed attempt counter; return True if IP rate limit triggered."""
    key = f"ip:{client_ip or 'unknown'}"
    row = conn.execute("SELECT * FROM login_rate_limits WHERE limit_key = ?", (key,)).fetchone()
    window_cutoff = (now_dt - dt.timedelta(minutes=config.LOGIN_LOCKOUT_MINS)).strftime("%Y-%m-%d %H:%M:%S")
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

    if not row or (row["window_start"] or "") < window_cutoff:
        conn.execute(
            """
            INSERT INTO login_rate_limits (limit_key, failed_count, window_start, locked_until)
            VALUES (?, 1, ?, NULL)
            ON CONFLICT (limit_key) DO UPDATE SET
                failed_count = 1,
                window_start = excluded.window_start,
                locked_until = NULL
            """,
            (key, now_str),
        )
        return False

    new_count = int(row["failed_count"] or 0) + 1
    locked_until = None
    is_locked = False
    if new_count >= config.LOGIN_MAX_FAILURES * 2:
        locked_until = (now_dt + dt.timedelta(minutes=config.LOGIN_LOCKOUT_MINS)).strftime("%Y-%m-%d %H:%M:%S")
        is_locked = True
    conn.execute(
        "UPDATE login_rate_limits SET failed_count = ?, locked_until = ? WHERE limit_key = ?",
        (new_count, locked_until, key),
    )
    return is_locked


def authenticate_account(
    conn: sqlite3.Connection,
    raw_login_id: str,
    password: str,
    expected_role: str = None,
    client_ip: str = "unknown",
):
    """Authenticate any supported Smart OPD role with brute-force rate limiting & account lockout."""
    login_id = normalize_unique_id(raw_login_id)
    if not login_id or not password:
        return None, ("Unique ID / Staff ID and password are required.", 400)

    now_dt = _utcnow()
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

    # 1. Network IP rate limit check
    ip_row = conn.execute("SELECT * FROM login_rate_limits WHERE limit_key = ?", (f"ip:{client_ip or 'unknown'}",)).fetchone()
    if ip_row and ip_row["locked_until"] and ip_row["locked_until"] > now_str:
        return None, ("Too many failed sign-in attempts from this address. Please try again later.", 429)

    acct = conn.execute(
        "SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)",
        (login_id,),
    ).fetchone()
    if not acct:
        ip_locked = _record_ip_failure(conn, client_ip, now_dt)
        record_audit_log(conn, login_id, "anonymous", "LOGIN_FAILED", "user_accounts", login_id, f"Unknown ID from {client_ip}")
        conn.commit()
        if ip_locked:
            return None, ("Too many failed sign-in attempts. Temporarily rate-limited.", 429)
        return None, ("Invalid credentials.", 401)

    # 2. Account lockout check
    if acct["locked_until"] and acct["locked_until"] > now_str:
        record_audit_log(conn, acct["unique_id"], acct["role"], "LOGIN_BLOCKED_LOCKED", "user_accounts", acct["unique_id"], f"Attempt while locked from {client_ip}")
        conn.commit()
        return None, ("Account is temporarily locked due to repeated failed attempts. Try again later or ask an Admin to reset your password.", 423)

    if expected_role:
        if expected_role == "staff":
            if acct["role"] not in STAFF_ROLES:
                return None, ("This account belongs to Patient Sign In.", 403)
        elif acct["role"] != expected_role:
            label = "Staff Sign In" if acct["role"] in STAFF_ROLES else "Patient Sign In"
            return None, (f"This account belongs to {label}. Please use the matching sign-in tab.", 403)

    if not int(acct["is_registered"] or 0) or not acct["password_hash"]:
        return None, (
            f"Unique ID '{acct['unique_id']}' has not completed Sign Up yet. Click Sign Up first to set your password.",
            403,
        )

    if not check_password_hash(acct["password_hash"], password):
        fails = int(acct["failed_login_attempts"] or 0) + 1
        lock_until = None
        if fails >= config.LOGIN_MAX_FAILURES:
            lock_until = (now_dt + dt.timedelta(minutes=config.LOGIN_LOCKOUT_MINS)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "UPDATE user_accounts SET failed_login_attempts = ?, locked_until = ? WHERE id = ?",
            (fails, lock_until, acct["id"]),
        )
        ip_locked = _record_ip_failure(conn, client_ip, now_dt)
        action = "LOGIN_LOCKED" if (lock_until or ip_locked) else "LOGIN_FAILED"
        record_audit_log(conn, acct["unique_id"], acct["role"], action, "user_accounts", acct["unique_id"], f"Failed attempt #{fails} from {client_ip}")
        conn.commit()
        if lock_until:
            return None, (f"Account temporarily locked for {config.LOGIN_LOCKOUT_MINS} minutes after {fails} failed attempts.", 423)
        if ip_locked:
            return None, ("Too many failed sign-in attempts. Temporarily rate-limited.", 429)
        return None, ("Invalid credentials. Please verify and try again.", 401)

    # Clear lockouts on valid auth
    conn.execute(
        "UPDATE user_accounts SET failed_login_attempts = 0, locked_until = NULL, last_login_at = datetime('now') WHERE id = ?",
        (acct["id"],),
    )
    conn.execute("DELETE FROM login_rate_limits WHERE limit_key = ?", (f"ip:{client_ip or 'unknown'}",))
    record_audit_log(conn, acct["unique_id"], acct["role"], "LOGIN_SUCCESS", "user_accounts", acct["unique_id"], f"Authenticated from {client_ip}")
    conn.commit()
    refreshed = conn.execute("SELECT * FROM user_accounts WHERE id = ?", (acct["id"],)).fetchone()
    return dict(refreshed), None


def change_account_password(
    conn: sqlite3.Connection,
    unique_id: str,
    current_password: str,
    new_password: str,
    confirm_password: str = None,
):
    """Verify current password, enforce complexity policy, update hash, and clear must_change_password flag."""
    uid = normalize_unique_id(unique_id)
    if not uid or not current_password or not new_password:
        return None, ("Current password and new password are required.", 400)
    if confirm_password is not None and new_password != confirm_password:
        return None, ("New password and confirm password do not match.", 400)
    if new_password == current_password:
        return None, ("New password must be different from your current password.", 400)

    pw_err = validate_password_strength(new_password, unique_id=uid)
    if pw_err:
        return None, (pw_err, 400)

    acct = conn.execute("SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone()
    if not acct or not acct["password_hash"]:
        return None, ("Account not found.", 404)
    if not check_password_hash(acct["password_hash"], current_password):
        record_audit_log(conn, acct["unique_id"], acct["role"], "PASSWORD_CHANGE_FAILED", "user_accounts", acct["unique_id"], "Incorrect current password")
        conn.commit()
        return None, ("Current password is incorrect.", 401)

    conn.execute(
        """
        UPDATE user_accounts
        SET password_hash = ?, must_change_password = 0, failed_login_attempts = 0,
            locked_until = NULL, password_updated_at = datetime('now')
        WHERE id = ?
        """,
        (generate_password_hash(new_password), acct["id"]),
    )
    record_audit_log(conn, acct["unique_id"], acct["role"], "PASSWORD_CHANGED", "user_accounts", acct["unique_id"], "Password rotated cleanly")
    conn.commit()
    return dict(conn.execute("SELECT * FROM user_accounts WHERE id = ?", (acct["id"],)).fetchone()), None


def request_self_password_reset(conn: sqlite3.Connection, raw_uid: str, client_ip: str = "unknown") -> None:
    """Record a hashed password reset request cleanly without enumerating accounts."""
    uid = normalize_unique_id(raw_uid)
    if not uid:
        return
    acct = conn.execute("SELECT unique_id, role, is_registered FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone()
    if not acct or not int(acct["is_registered"] or 0):
        return
    expires = (_utcnow() + dt.timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
    raw_token = secrets.token_urlsafe(24)
    conn.execute("UPDATE password_reset_tokens SET used_at = datetime('now') WHERE unique_id = ? AND used_at IS NULL", (acct["unique_id"],))
    conn.execute(
        """
        INSERT INTO password_reset_tokens (unique_id, token_hash, expires_at, created_by_uid, request_ip)
        VALUES (?, ?, ?, 'self-request', ?)
        """,
        (acct["unique_id"], _hash_reset_token(raw_token), expires, client_ip),
    )
    record_audit_log(conn, acct["unique_id"], acct["role"], "PASSWORD_RESET_REQUESTED", "user_accounts", acct["unique_id"], f"Reset requested from {client_ip}")
    conn.commit()


def issue_password_reset_token(conn: sqlite3.Connection, raw_target_uid: str, actor_uid: str, actor_role: str, client_ip: str = "unknown"):
    """Authorized admin/clinical desk issuance of a single-use 15-minute password reset token."""
    uid = normalize_unique_id(raw_target_uid)
    if not uid:
        return None, ("Target User ID is required.", 400)
    acct = conn.execute("SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone()
    if not acct:
        return None, ("Account not found.", 404)
    if acct["role"] in STAFF_ROLES and actor_role != "admin":
        return None, ("Only Hospital Admin can issue password reset tokens for staff accounts.", 403)
    if acct["role"] == "patient" and actor_role not in ("admin", "doctor", "receptionist"):
        return None, ("Insufficient privileges to issue a patient password reset token.", 403)

    raw_token = secrets.token_urlsafe(24)
    expires = (_utcnow() + dt.timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("UPDATE password_reset_tokens SET used_at = datetime('now') WHERE unique_id = ? AND used_at IS NULL", (acct["unique_id"],))
    conn.execute(
        """
        INSERT INTO password_reset_tokens (unique_id, token_hash, expires_at, created_by_uid, request_ip)
        VALUES (?, ?, ?, ?, ?)
        """,
        (acct["unique_id"], _hash_reset_token(raw_token), expires, actor_uid, client_ip),
    )
    record_audit_log(conn, actor_uid, actor_role, "PASSWORD_RESET_ISSUED", "user_accounts", acct["unique_id"], "Issued single-use 15-min reset token")
    conn.commit()
    return {"unique_id": acct["unique_id"], "reset_token": raw_token, "expires_at": expires}, None


def confirm_password_reset(conn: sqlite3.Connection, raw_uid: str, raw_token: str, new_password: str, confirm_password: str = None):
    """Consume a valid single-use reset token and update password securely."""
    uid = normalize_unique_id(raw_uid)
    if not uid or not (raw_token or "").strip() or not new_password:
        return None, ("User ID, reset token, and new password are required.", 400)
    if confirm_password is not None and new_password != confirm_password:
        return None, ("New password and confirm password do not match.", 400)

    pw_err = validate_password_strength(new_password, unique_id=uid)
    if pw_err:
        return None, (pw_err, 400)

    acct = conn.execute("SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone()
    if not acct:
        return None, ("Invalid or expired reset token.", 400)

    now_str = _utcnow().strftime("%Y-%m-%d %H:%M:%S")
    tok_hash = _hash_reset_token(raw_token)
    tok = conn.execute(
        """
        SELECT * FROM password_reset_tokens
        WHERE unique_id = ? AND token_hash = ? AND used_at IS NULL AND expires_at >= ?
        ORDER BY id DESC LIMIT 1
        """,
        (acct["unique_id"], tok_hash, now_str),
    ).fetchone()
    if not tok:
        record_audit_log(conn, acct["unique_id"], acct["role"], "PASSWORD_RESET_FAILED", "user_accounts", acct["unique_id"], "Invalid or expired reset token")
        conn.commit()
        return None, ("Invalid or expired reset token.", 400)

    conn.execute("UPDATE password_reset_tokens SET used_at = datetime('now') WHERE id = ?", (tok["id"],))
    conn.execute(
        """
        UPDATE user_accounts
        SET password_hash = ?, is_registered = 1, must_change_password = 0,
            failed_login_attempts = 0, locked_until = NULL, password_updated_at = datetime('now')
        WHERE id = ?
        """,
        (generate_password_hash(new_password), acct["id"]),
    )
    record_audit_log(conn, acct["unique_id"], acct["role"], "PASSWORD_RESET_COMPLETED", "user_accounts", acct["unique_id"], "Password reset completed cleanly")
    conn.commit()
    return {"unique_id": acct["unique_id"], "role": acct["role"]}, None
