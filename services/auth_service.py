"""Role-based authentication, lockout/rate-limiting, password policy, reset tokens, consent & audit logging."""

import datetime as dt
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from werkzeug.security import check_password_hash, generate_password_hash

import config

VALID_ROLES = ("super_admin", "admin", "doctor", "receptionist", "pharmacist", "lab_tech", "patient")
STAFF_ROLES = ("super_admin", "admin", "doctor", "receptionist", "pharmacist", "lab_tech")

DEFAULT_HOSPITAL_ID = "HOSP-001"
DEFAULT_HOSPITAL_NAME = "Smart OPD Medical Center"

STAFF_SEEDS = [
    ("ADMIN-01", "admin", "Hospital Administrator", "Administration"),
    ("REC-01", "receptionist", "OPD Reception Desk", "Front Desk"),
    ("PHARM-01", "pharmacist", "OPD Chief Pharmacist", "Pharmacy"),
    ("LAB-01", "lab_tech", "Central Lab Technologist", "Laboratory"),
]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,99}$")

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


def normalize_email(raw_email: str) -> str:
    return (raw_email or "").strip().lower()


def validate_email(raw_email: str) -> str:
    email = normalize_email(raw_email)
    if not email or len(email) > 160 or not _EMAIL_RE.match(email):
        return "A valid email address is required."
    return None


def normalize_mobile(raw_mobile: str) -> str:
    cleaned = re.sub(r"[\s\-()]+", "", (raw_mobile or "").strip())
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    return cleaned


def validate_mobile(raw_mobile: str) -> str:
    mob = normalize_mobile(raw_mobile)
    digits = mob[1:] if mob.startswith("+") else mob
    if not digits.isdigit() or len(digits) < 10 or len(digits) > 15:
        return "A valid mobile number (10-15 digits) is required."
    return None


def validate_person_name(name: str, label: str = "Full name") -> str:
    clean = (name or "").strip()
    if len(clean) < 2 or len(clean) > 100 or not _NAME_RE.match(clean):
        return f"{label} must be 2-100 alphabetic characters."
    return None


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
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(user_accounts)").fetchall()}
    needs_rebuild = (
        "'super_admin'" not in ddl
        or "'admin'" not in ddl
        or "consent_given" not in cols
        or "session_version" not in cols
        or "account_status" not in cols
    )
    if needs_rebuild:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            """
            CREATE TABLE user_accounts_v3 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unique_id TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL CHECK (role IN ('super_admin', 'admin', 'doctor', 'receptionist', 'pharmacist', 'lab_tech', 'patient')),
                display_name TEXT NOT NULL,
                hospital_id TEXT NOT NULL DEFAULT 'HOSP-001',
                department TEXT,
                doctor_id TEXT,
                issued_by_doctor_id TEXT,
                email TEXT,
                mobile TEXT,
                notes TEXT,
                password_hash TEXT,
                is_registered INTEGER NOT NULL DEFAULT 0 CHECK (is_registered IN (0, 1)),
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                account_status TEXT NOT NULL DEFAULT 'active' CHECK (account_status IN ('pending', 'active', 'deactivated', 'suspended')),
                consent_given INTEGER NOT NULL DEFAULT 0 CHECK (consent_given IN (0, 1)),
                consent_timestamp TEXT,
                must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
                failed_login_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT,
                password_updated_at TEXT,
                session_version INTEGER NOT NULL DEFAULT 1,
                created_by TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                approved_by TEXT,
                approved_at TEXT,
                issued_at TEXT NOT NULL DEFAULT (datetime('now')),
                registered_at TEXT,
                last_login_at TEXT
            )
            """
        )
        select_exprs = [
            "id",
            "unique_id",
            "role",
            "display_name",
            "COALESCE(hospital_id, 'HOSP-001')" if "hospital_id" in cols else "'HOSP-001'",
            "department" if "department" in cols else "NULL",
            "doctor_id" if "doctor_id" in cols else "NULL",
            "issued_by_doctor_id" if "issued_by_doctor_id" in cols else "NULL",
            "email" if "email" in cols else "NULL",
            "mobile" if "mobile" in cols else "NULL",
            "notes" if "notes" in cols else "NULL",
            "password_hash" if "password_hash" in cols else "NULL",
            "COALESCE(is_registered, 0)" if "is_registered" in cols else "0",
            "COALESCE(is_active, 1)" if "is_active" in cols else "1",
            "COALESCE(account_status, 'active')" if "account_status" in cols else "'active'",
            "COALESCE(consent_given, 0)" if "consent_given" in cols else "COALESCE(is_registered, 0)",
            "consent_timestamp" if "consent_timestamp" in cols else ("registered_at" if "registered_at" in cols else "NULL"),
            "COALESCE(must_change_password, 0)" if "must_change_password" in cols else "0",
            "COALESCE(failed_login_attempts, 0)" if "failed_login_attempts" in cols else "0",
            "locked_until" if "locked_until" in cols else "NULL",
            "password_updated_at" if "password_updated_at" in cols else "NULL",
            "COALESCE(session_version, 1)" if "session_version" in cols else "1",
            "created_by" if "created_by" in cols else "issued_by_doctor_id",
            "COALESCE(created_at, issued_at, datetime('now'))" if "created_at" in cols else "COALESCE(issued_at, datetime('now'))",
            "approved_by" if "approved_by" in cols else "NULL",
            "approved_at" if "approved_at" in cols else "NULL",
            "COALESCE(issued_at, datetime('now'))" if "issued_at" in cols else "datetime('now')",
            "registered_at" if "registered_at" in cols else "NULL",
            "last_login_at" if "last_login_at" in cols else "NULL",
        ]
        conn.execute(
            f"""
            INSERT INTO user_accounts_v3 (
                id, unique_id, role, display_name, hospital_id, department, doctor_id,
                issued_by_doctor_id, email, mobile, notes, password_hash, is_registered,
                is_active, account_status, consent_given, consent_timestamp,
                must_change_password, failed_login_attempts, locked_until,
                password_updated_at, session_version, created_by, created_at,
                approved_by, approved_at, issued_at, registered_at, last_login_at
            )
            SELECT {', '.join(select_exprs)} FROM user_accounts
            """
        )
        conn.execute("DROP TABLE user_accounts")
        conn.execute("ALTER TABLE user_accounts_v3 RENAME TO user_accounts")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_accounts_uid ON user_accounts(unique_id, role)")
        conn.execute("PRAGMA foreign_keys = ON")

    if "must_change_password" not in cols:
        conn.execute(
            """
            UPDATE user_accounts
            SET must_change_password = 1
            WHERE role IN ('admin', 'doctor', 'receptionist', 'pharmacist', 'lab_tech')
              AND password_updated_at IS NULL
            """
        )


def ensure_auth_tables_and_seed(conn: sqlite3.Connection):
    """Idempotently create auth/security/governance/audit tables and seed hospital & staff accounts cleanly."""
    is_pg = getattr(conn, "dialect_name", "sqlite") == "postgresql"
    if not is_pg:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS hospitals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hospital_id TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                code TEXT NOT NULL UNIQUE,
                city TEXT DEFAULT 'Main Campus',
                phone TEXT,
                email TEXT,
                status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
                created_by TEXT DEFAULT 'system',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        for tbl_sql in (
            "ALTER TABLE departments ADD COLUMN hospital_id TEXT NOT NULL DEFAULT 'HOSP-001'",
        ):
            dept_cols = {r["name"] for r in conn.execute("PRAGMA table_info(departments)").fetchall()}
            if "hospital_id" not in dept_cols:
                conn.execute(tbl_sql)
        pat_cols = {r["name"] for r in conn.execute("PRAGMA table_info(patients)").fetchall()}
        if "hospital_id" not in pat_cols:
            conn.execute("ALTER TABLE patients ADD COLUMN hospital_id TEXT NOT NULL DEFAULT 'HOSP-001'")
        doc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(doctors)").fetchall()}
        if "hospital_id" not in doc_cols:
            conn.execute("ALTER TABLE doctors ADD COLUMN hospital_id TEXT NOT NULL DEFAULT 'HOSP-001'")
        if "account_status" not in doc_cols:
            conn.execute("ALTER TABLE doctors ADD COLUMN account_status TEXT NOT NULL DEFAULT 'active'")
        if "created_by" not in doc_cols:
            conn.execute("ALTER TABLE doctors ADD COLUMN created_by TEXT")

    conn.execute(
        """
        INSERT OR IGNORE INTO hospitals (hospital_id, name, code, city, phone, email, status, created_by)
        VALUES (?, ?, 'MAIN', 'Main Campus', '+91-20-4000-0100', 'admin@smartopd.local', 'active', 'system')
        """,
        (DEFAULT_HOSPITAL_ID, DEFAULT_HOSPITAL_NAME),
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unique_id TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL CHECK (role IN ('super_admin', 'admin', 'doctor', 'receptionist', 'pharmacist', 'lab_tech', 'patient')),
            display_name TEXT NOT NULL,
            hospital_id TEXT NOT NULL DEFAULT 'HOSP-001',
            department TEXT,
            doctor_id TEXT,
            issued_by_doctor_id TEXT,
            email TEXT,
            mobile TEXT,
            notes TEXT,
            password_hash TEXT,
            is_registered INTEGER NOT NULL DEFAULT 0 CHECK (is_registered IN (0, 1)),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            account_status TEXT NOT NULL DEFAULT 'active' CHECK (account_status IN ('pending', 'active', 'deactivated', 'suspended')),
            consent_given INTEGER NOT NULL DEFAULT 0 CHECK (consent_given IN (0, 1)),
            consent_timestamp TEXT,
            must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
            failed_login_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT,
            password_updated_at TEXT,
            session_version INTEGER NOT NULL DEFAULT 1,
            created_by TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            approved_by TEXT,
            approved_at TEXT,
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
            otp_hash TEXT,
            verification_channel TEXT,
            request_type TEXT NOT NULL DEFAULT 'admin_token',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 5,
            verified_at TEXT,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            created_by_uid TEXT,
            request_ip TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    if not is_pg:
        prt_cols = {r["name"] for r in conn.execute("PRAGMA table_info(password_reset_tokens)").fetchall()}
        for cname, cdef in (
            ("otp_hash", "TEXT"),
            ("verification_channel", "TEXT"),
            ("request_type", "TEXT NOT NULL DEFAULT 'admin_token'"),
            ("attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("max_attempts", "INTEGER NOT NULL DEFAULT 5"),
            ("verified_at", "TEXT"),
        ):
            if cname not in prt_cols:
                conn.execute(f"ALTER TABLE password_reset_tokens ADD COLUMN {cname} {cdef}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pwd_reset_uid ON password_reset_tokens(unique_id)")

    pred_cols = {r["name"] for r in conn.execute("PRAGMA table_info(prediction_logs)").fetchall()}
    if "requested_by_uid" not in pred_cols:
        conn.execute("ALTER TABLE prediction_logs ADD COLUMN requested_by_uid TEXT")

    doctors = conn.execute("SELECT doctor_id, doctor_name, department_name, email, contact_phone FROM doctors").fetchall()
    doc_hash = None
    for d in doctors:
        exists = conn.execute("SELECT 1 FROM user_accounts WHERE unique_id = ?", (d["doctor_id"],)).fetchone()
        if not exists:
            if doc_hash is None:
                doc_hash = _bootstrap_password_hash("SMART_OPD_BOOTSTRAP_DOC_PW")
            conn.execute(
                """
                INSERT INTO user_accounts (
                    unique_id, role, display_name, hospital_id, department, doctor_id,
                    email, mobile, password_hash, is_registered, is_active, account_status,
                    consent_given, must_change_password, created_by, registered_at
                ) VALUES (?, 'doctor', ?, ?, ?, ?, ?, ?, ?, 1, 1, 'active', 1, 1, 'system_seed', datetime('now'))
                """,
                (
                    d["doctor_id"],
                    d["doctor_name"],
                    DEFAULT_HOSPITAL_ID,
                    d["department_name"],
                    d["doctor_id"],
                    d["email"],
                    d["contact_phone"],
                    doc_hash,
                ),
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
                    unique_id, role, display_name, hospital_id, department, password_hash,
                    is_registered, is_active, account_status, consent_given, must_change_password,
                    created_by, approved_by, approved_at, registered_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, 1, 'active', 1, 1, 'system_seed', 'system_seed', datetime('now'), datetime('now'))
                """,
                (uid, role, name, DEFAULT_HOSPITAL_ID, dept, pw_hash),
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


def sync_single_doctor_account(
    conn: sqlite3.Connection,
    doctor_id: str,
    doctor_name: str,
    department: str,
    passcode: str = None,
    hospital_id: str = DEFAULT_HOSPITAL_ID,
    email: str = None,
    mobile: str = None,
    created_by: str = None,
):
    """Create or update a doctor login account cleanly without static default credentials."""
    existing = conn.execute(
        "SELECT id FROM user_accounts WHERE UPPER(unique_id) = UPPER(?) AND role = 'doctor'",
        (doctor_id,),
    ).fetchone()
    norm_email = normalize_email(email) if email else None
    norm_mob = normalize_mobile(mobile) if mobile else None
    if existing:
        conn.execute(
            """
            UPDATE user_accounts
            SET display_name = ?,
                department = ?,
                hospital_id = COALESCE(?, hospital_id),
                email = COALESCE(?, email),
                mobile = COALESCE(?, mobile)
            WHERE id = ?
            """,
            (doctor_name, department, hospital_id, norm_email, norm_mob, existing["id"]),
        )
    else:
        pw_hash = generate_password_hash(passcode) if passcode else _bootstrap_password_hash("SMART_OPD_BOOTSTRAP_DOC_PW")
        conn.execute(
            """
            INSERT INTO user_accounts (
                unique_id, role, display_name, hospital_id, department, doctor_id,
                email, mobile, password_hash, is_registered, is_active, account_status,
                consent_given, must_change_password, created_by, registered_at
            ) VALUES (?, 'doctor', ?, ?, ?, ?, ?, ?, ?, 1, 1, 'active', 1, 1, ?, datetime('now'))
            """,
            (doctor_id, doctor_name, hospital_id or DEFAULT_HOSPITAL_ID, department, doctor_id, norm_email, norm_mob, pw_hash, created_by),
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
    email: str = None,
    mobile: str = None,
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

    norm_email = normalize_email(email) if (email or "").strip() else None
    if norm_email:
        e_err = validate_email(norm_email)
        if e_err:
            return None, (e_err, 400)
    norm_mobile = normalize_mobile(mobile) if (mobile or "").strip() else None
    if norm_mobile:
        m_err = validate_mobile(norm_mobile)
        if m_err:
            return None, (m_err, 400)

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
            email = COALESCE(?, email),
            mobile = COALESCE(?, mobile),
            is_registered = 1,
            is_active = 1,
            account_status = 'active',
            consent_given = 1,
            consent_timestamp = datetime('now'),
            must_change_password = 0,
            password_updated_at = datetime('now'),
            registered_at = datetime('now'),
            last_login_at = datetime('now')
        WHERE id = ?
        """,
        (pw_hash, final_name, norm_email, norm_mobile, acct["id"]),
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

    # 2. Account status & lockout checks
    is_active = int(acct["is_active"]) if acct["is_active"] is not None else 1
    acct_status = (acct["account_status"] or "active").strip().lower()
    if is_active == 0 or acct_status != "active":
        record_audit_log(conn, acct["unique_id"], acct["role"], "LOGIN_BLOCKED_INACTIVE", "user_accounts", acct["unique_id"], f"status={acct_status} from {client_ip}")
        conn.commit()
        return None, (f"Account '{acct['unique_id']}' is currently {acct_status}. Contact Super Admin / Hospital Admin for activation.", 403)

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
            locked_until = NULL, password_updated_at = datetime('now'),
            session_version = COALESCE(session_version, 1) + 1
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
        INSERT INTO password_reset_tokens (unique_id, token_hash, request_type, expires_at, created_by_uid, request_ip)
        VALUES (?, ?, 'admin_token', ?, 'self-request', ?)
        """,
        (acct["unique_id"], _hash_reset_token(raw_token), expires, client_ip),
    )
    record_audit_log(conn, acct["unique_id"], acct["role"], "PASSWORD_RESET_REQUESTED", "user_accounts", acct["unique_id"], f"Reset requested from {client_ip}")
    conn.commit()


def issue_password_reset_token(conn: sqlite3.Connection, raw_target_uid: str, actor_uid: str, actor_role: str, client_ip: str = "unknown", actor_hospital_id: str = None):
    """Authorized Super Admin / Hospital Admin / clinical desk issuance of a single-use 15-minute password reset token."""
    uid = normalize_unique_id(raw_target_uid)
    if not uid:
        return None, ("Target User ID is required.", 400)
    acct = conn.execute("SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone()
    if not acct:
        return None, ("Account not found.", 404)

    target_role = acct["role"]
    if target_role in ("super_admin", "admin"):
        if actor_role != "super_admin":
            return None, ("Only Super Admin can issue password reset tokens for Admin accounts.", 403)
    elif target_role in STAFF_ROLES:
        if actor_role not in ("super_admin", "admin"):
            return None, ("Only Super Admin or Hospital Admin can issue password reset tokens for staff accounts.", 403)
        if actor_role == "admin" and actor_hospital_id and (acct["hospital_id"] or DEFAULT_HOSPITAL_ID) != actor_hospital_id:
            return None, ("Hospital Admin can only reset staff within their assigned hospital.", 403)
    elif target_role == "patient":
        if actor_role not in ("super_admin", "admin", "doctor", "receptionist"):
            return None, ("Insufficient privileges to issue a patient password reset token.", 403)

    raw_token = secrets.token_urlsafe(24)
    expires = (_utcnow() + dt.timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("UPDATE password_reset_tokens SET used_at = datetime('now') WHERE unique_id = ? AND used_at IS NULL", (acct["unique_id"],))
    conn.execute(
        """
        INSERT INTO password_reset_tokens (unique_id, token_hash, verification_channel, request_type, expires_at, created_by_uid, request_ip)
        VALUES (?, ?, 'admin_desk', 'admin_token', ?, ?, ?)
        """,
        (acct["unique_id"], _hash_reset_token(raw_token), expires, actor_uid, client_ip),
    )
    record_audit_log(conn, actor_uid, actor_role, "PASSWORD_RESET_ISSUED", "user_accounts", acct["unique_id"], "Issued single-use 15-min reset token")
    conn.commit()
    return {"unique_id": acct["unique_id"], "reset_token": raw_token, "expires_at": expires}, None


def confirm_password_reset(conn: sqlite3.Connection, raw_uid: str, raw_token: str, new_password: str, confirm_password: str = None):
    """Consume a valid single-use reset token, update password securely, and invalidate active sessions."""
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
            failed_login_attempts = 0, locked_until = NULL,
            password_updated_at = datetime('now'),
            session_version = COALESCE(session_version, 1) + 1
        WHERE id = ?
        """,
        (generate_password_hash(new_password), acct["id"]),
    )
    record_audit_log(conn, acct["unique_id"], acct["role"], "PASSWORD_RESET_COMPLETED", "user_accounts", acct["unique_id"], "Password reset completed cleanly; sessions invalidated")
    conn.commit()
    return {"unique_id": acct["unique_id"], "role": acct["role"]}, None


def _check_otp_rate_limit(conn: sqlite3.Connection, key: str, now_dt: dt.datetime, max_hits: int = 5) -> bool:
    """Rate-limit OTP issuance and OTP verification attempts across 15-minute windows."""
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    window_cutoff = (now_dt - dt.timedelta(minutes=config.LOGIN_LOCKOUT_MINS)).strftime("%Y-%m-%d %H:%M:%S")
    row = conn.execute("SELECT * FROM login_rate_limits WHERE limit_key = ?", (key,)).fetchone()
    if row and row["locked_until"] and row["locked_until"] > now_str:
        return True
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
    cnt = int(row["failed_count"] or 0) + 1
    locked_until = None
    triggered = False
    if cnt > max_hits:
        locked_until = (now_dt + dt.timedelta(minutes=config.LOGIN_LOCKOUT_MINS)).strftime("%Y-%m-%d %H:%M:%S")
        triggered = True
    conn.execute(
        "UPDATE login_rate_limits SET failed_count = ?, locked_until = ? WHERE limit_key = ?",
        (cnt, locked_until, key),
    )
    return triggered


def _mask_contact(channel: str, contact_value: str) -> str:
    if channel == "email" and "@" in contact_value:
        local, dom = contact_value.split("@", 1)
        head = local[:2] if len(local) >= 2 else local[:1]
        return f"{head}***@{dom}"
    digits = re.sub(r"\D", "", contact_value or "")
    return f"***{digits[-4:]}" if len(digits) >= 4 else "***"


def request_self_service_otp(
    conn: sqlite3.Connection,
    raw_uid: str,
    contact_value: str,
    client_ip: str = "unknown",
    otp_delivery_hook=None,
):
    """Verify Unique ID + registered email/mobile (never name-only) and issue a rate-limited 10-min OTP."""
    uid = normalize_unique_id(raw_uid)
    contact_raw = (contact_value or "").strip()
    if not uid or not contact_raw:
        return None, ("Unique ID and your registered email or mobile number are required.", 400)

    now_dt = _utcnow()
    if _check_otp_rate_limit(conn, f"otp_req_ip:{client_ip}", now_dt, max_hits=10) or _check_otp_rate_limit(conn, f"otp_req_uid:{uid}", now_dt, max_hits=5):
        conn.commit()
        return None, ("Too many password reset requests. Please try again later.", 429)

    acct = conn.execute("SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone()
    matched_channel = None
    matched_contact = None
    if acct and int(acct["is_registered"] or 0) == 1 and (int(acct["is_active"]) if acct["is_active"] is not None else 1) == 1:
        reg_email = normalize_email(acct["email"] or "")
        reg_mobile = normalize_mobile(acct["mobile"] or "")
        if acct["role"] == "doctor" and (not reg_email or not reg_mobile):
            doc_row = conn.execute("SELECT email, contact_phone FROM doctors WHERE doctor_id = ?", (acct["unique_id"],)).fetchone()
            if doc_row:
                reg_email = reg_email or normalize_email(doc_row["email"] or "")
                reg_mobile = reg_mobile or normalize_mobile(doc_row["contact_phone"] or "")

        cand_email = normalize_email(contact_raw)
        cand_mobile = normalize_mobile(contact_raw)
        if "@" in contact_raw and reg_email and hmac.compare_digest(cand_email, reg_email):
            matched_channel = "email"
            matched_contact = reg_email
        elif reg_mobile and len(re.sub(r"\D", "", cand_mobile)) >= 10 and hmac.compare_digest(cand_mobile, reg_mobile):
            matched_channel = "mobile"
            matched_contact = reg_mobile

    if matched_channel and matched_contact:
        otp_code = f"{secrets.randbelow(900000) + 100000}"
        raw_reset_tok = secrets.token_urlsafe(24)
        expires = (now_dt + dt.timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute("UPDATE password_reset_tokens SET used_at = datetime('now') WHERE unique_id = ? AND used_at IS NULL", (acct["unique_id"],))
        conn.execute(
            """
            INSERT INTO password_reset_tokens (
                unique_id, token_hash, otp_hash, verification_channel, request_type,
                attempts, max_attempts, expires_at, created_by_uid, request_ip
            ) VALUES (?, ?, ?, ?, 'self_otp', 0, 5, ?, 'self-otp', ?)
            """,
            (acct["unique_id"], _hash_reset_token(raw_reset_tok), _hash_reset_token(otp_code), matched_channel, expires, client_ip),
        )
        record_audit_log(
            conn,
            acct["unique_id"],
            acct["role"],
            "SELF_OTP_ISSUED",
            "user_accounts",
            acct["unique_id"],
            f"channel={matched_channel} dest={_mask_contact(matched_channel, matched_contact)} ip={client_ip}",
        )
        conn.commit()
        if callable(otp_delivery_hook):
            otp_delivery_hook(unique_id=acct["unique_id"], channel=matched_channel, destination=matched_contact, otp=otp_code, expires_at=expires)
        return {
            "requested": True,
            "channel_hint": _mask_contact(matched_channel, matched_contact),
            "message": "If your Unique ID and registered contact match, a 6-digit verification OTP has been dispatched (expires in 10 minutes).",
        }, None

    # Uniform non-enumerating response even on unknown ID or mismatched contact
    record_audit_log(conn, uid, "anonymous", "SELF_OTP_UNMATCHED", "user_accounts", uid, f"Unmatched forgot-password verification from {client_ip}")
    conn.commit()
    return {
        "requested": True,
        "message": "If your Unique ID and registered contact match, a 6-digit verification OTP has been dispatched (expires in 10 minutes).",
    }, None


def verify_self_service_otp(conn: sqlite3.Connection, raw_uid: str, otp_code: str, client_ip: str = "unknown"):
    """Verify a 6-digit OTP with attempt limits and return a single-use reset token only upon valid OTP proof."""
    uid = normalize_unique_id(raw_uid)
    clean_otp = re.sub(r"\s+", "", (otp_code or "").strip())
    if not uid or not clean_otp:
        return None, ("Unique ID and 6-digit OTP are required.", 400)

    now_dt = _utcnow()
    if _check_otp_rate_limit(conn, f"otp_ver_ip:{client_ip}", now_dt, max_hits=12):
        conn.commit()
        return None, ("Too many OTP verification attempts. Please try again later.", 429)

    acct = conn.execute("SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone()
    if not acct:
        return None, ("Invalid or expired OTP.", 400)

    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    tok = conn.execute(
        """
        SELECT * FROM password_reset_tokens
        WHERE unique_id = ? AND request_type = 'self_otp' AND used_at IS NULL AND expires_at >= ?
        ORDER BY id DESC LIMIT 1
        """,
        (acct["unique_id"], now_str),
    ).fetchone()
    if not tok or not tok["otp_hash"]:
        record_audit_log(conn, acct["unique_id"], acct["role"], "SELF_OTP_FAILED", "user_accounts", acct["unique_id"], "No active OTP")
        conn.commit()
        return None, ("Invalid or expired OTP.", 400)

    attempts = int(tok["attempts"] or 0)
    max_attempts = int(tok["max_attempts"] or 5)
    if attempts >= max_attempts:
        conn.execute("UPDATE password_reset_tokens SET used_at = datetime('now') WHERE id = ?", (tok["id"],))
        conn.commit()
        return None, ("OTP invalidated after too many wrong attempts. Request a new OTP.", 429)

    if not hmac.compare_digest(tok["otp_hash"], _hash_reset_token(clean_otp)):
        new_attempts = attempts + 1
        invalidate = new_attempts >= max_attempts
        conn.execute(
            "UPDATE password_reset_tokens SET attempts = ?, used_at = CASE WHEN ? THEN datetime('now') ELSE used_at END WHERE id = ?",
            (new_attempts, 1 if invalidate else 0, tok["id"]),
        )
        record_audit_log(conn, acct["unique_id"], acct["role"], "SELF_OTP_FAILED", "user_accounts", acct["unique_id"], f"Wrong OTP attempt {new_attempts}/{max_attempts}")
        conn.commit()
        if invalidate:
            return None, ("OTP invalidated after too many wrong attempts. Request a new OTP.", 429)
        return None, ("Invalid OTP code.", 400)

    raw_reset_tok = secrets.token_urlsafe(24)
    conn.execute(
        "UPDATE password_reset_tokens SET token_hash = ?, verified_at = datetime('now') WHERE id = ?",
        (_hash_reset_token(raw_reset_tok), tok["id"]),
    )
    record_audit_log(conn, acct["unique_id"], acct["role"], "SELF_OTP_VERIFIED", "user_accounts", acct["unique_id"], "Self-service OTP verified")
    conn.commit()
    return {"unique_id": acct["unique_id"], "reset_token": raw_reset_tok, "expires_at": tok["expires_at"]}, None


def bootstrap_super_admin(
    conn: sqlite3.Connection,
    unique_id: str,
    display_name: str,
    password: str,
    email: str,
    mobile: str,
    confirm_password: str = None,
):
    """One-time controlled Super Admin initialization. Refuses if any Super Admin already exists."""
    existing_count = conn.execute("SELECT COUNT(*) FROM user_accounts WHERE role = 'super_admin'").fetchone()[0]
    if int(existing_count or 0) > 0:
        return None, ("A Super Admin account already exists. Duplicate or public Super Admin creation is prohibited.", 403)

    uid = normalize_unique_id(unique_id or "SUPER-01")
    if not uid or len(uid) < 4:
        return None, ("Super Admin ID must be at least 4 characters.", 400)
    name_err = validate_person_name(display_name, "Full name")
    if name_err:
        return None, (name_err, 400)
    e_err = validate_email(email)
    if e_err:
        return None, (e_err, 400)
    m_err = validate_mobile(mobile)
    if m_err:
        return None, (m_err, 400)
    pw_err = validate_password_strength(password, unique_id=uid)
    if pw_err:
        return None, (pw_err, 400)
    if confirm_password is not None and password != confirm_password:
        return None, ("Password and Confirm Password do not match.", 400)

    dup = conn.execute("SELECT 1 FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone()
    if dup:
        return None, (f"Unique ID '{uid}' is already assigned to another account.", 409)

    conn.execute(
        """
        INSERT INTO user_accounts (
            unique_id, role, display_name, hospital_id, department,
            email, mobile, password_hash, is_registered, is_active, account_status,
            consent_given, consent_timestamp, must_change_password, session_version,
            created_by, approved_by, approved_at, registered_at, password_updated_at
        ) VALUES (?, 'super_admin', ?, ?, 'System Governance', ?, ?, ?, 1, 1, 'active', 1, datetime('now'), 0, 1, 'bootstrap', 'bootstrap', datetime('now'), datetime('now'), datetime('now'))
        """,
        (uid, display_name.strip(), DEFAULT_HOSPITAL_ID, normalize_email(email), normalize_mobile(mobile), generate_password_hash(password)),
    )
    record_audit_log(conn, uid, "super_admin", "SUPER_ADMIN_BOOTSTRAPPED", "user_accounts", uid, "Initialized primary Super Admin account")
    conn.commit()
    return dict(conn.execute("SELECT id, unique_id, role, display_name, hospital_id, email, mobile, account_status, is_active, created_at FROM user_accounts WHERE unique_id = ?", (uid,)).fetchone()), None


def create_hospital_admin_account(
    conn: sqlite3.Connection,
    actor_uid: str,
    actor_role: str,
    display_name: str,
    hospital_id: str,
    email: str,
    mobile: str,
    requested_uid: str = None,
    initial_password: str = None,
    activate_immediately: bool = True,
):
    """Super Admin-only creation and authorization of Hospital Admin accounts."""
    if actor_role != "super_admin":
        record_audit_log(conn, actor_uid, actor_role, "UNAUTHORIZED_ADMIN_CREATE", "user_accounts", requested_uid or "new", "Blocked non-SuperAdmin")
        conn.commit()
        return None, ("Only Super Admin can create and authorize Hospital Admin accounts.", 403)

    name_err = validate_person_name(display_name, "Admin full name")
    if name_err:
        return None, (name_err, 400)
    e_err = validate_email(email)
    if e_err:
        return None, (e_err, 400)
    m_err = validate_mobile(mobile)
    if m_err:
        return None, (m_err, 400)

    hosp_id = normalize_unique_id(hospital_id or DEFAULT_HOSPITAL_ID)
    hosp = conn.execute("SELECT hospital_id, status FROM hospitals WHERE hospital_id = ?", (hosp_id,)).fetchone()
    if not hosp:
        return None, (f"Hospital '{hosp_id}' not found.", 404)

    uid = normalize_unique_id(requested_uid or "")
    if not uid:
        rows = conn.execute("SELECT unique_id FROM user_accounts WHERE unique_id LIKE 'HOSP-ADM-%'").fetchall()
        nums = [int(m.group(1)) for r in rows if (m := re.match(r"^HOSP-ADM-(\d+)$", r["unique_id"]))]
        uid = f"HOSP-ADM-{(max(nums) if nums else 100) + 1}"

    if conn.execute("SELECT 1 FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone():
        return None, (f"Unique ID '{uid}' already exists.", 409)

    if initial_password:
        pw_err = validate_password_strength(initial_password, unique_id=uid)
        if pw_err:
            return None, (pw_err, 400)
        pw_hash = generate_password_hash(initial_password)
        mcp = 1
    else:
        pw_hash = _bootstrap_password_hash("SMART_OPD_BOOTSTRAP_ADMIN_PW")
        mcp = 1

    status_str = "active" if activate_immediately else "pending"
    is_act = 1 if activate_immediately else 0
    conn.execute(
        """
        INSERT INTO user_accounts (
            unique_id, role, display_name, hospital_id, department,
            email, mobile, password_hash, is_registered, is_active, account_status,
            consent_given, must_change_password, session_version,
            created_by, approved_by, approved_at, registered_at
        ) VALUES (?, 'admin', ?, ?, 'Administration', ?, ?, ?, 1, ?, ?, 1, ?, 1, ?, ?, CASE WHEN ? = 1 THEN datetime('now') ELSE NULL END, datetime('now'))
        """,
        (
            uid,
            display_name.strip(),
            hosp_id,
            normalize_email(email),
            normalize_mobile(mobile),
            pw_hash,
            is_act,
            status_str,
            mcp,
            actor_uid,
            actor_uid if activate_immediately else None,
            is_act,
        ),
    )
    record_audit_log(conn, actor_uid, actor_role, "HOSPITAL_ADMIN_CREATED", "user_accounts", uid, f"hospital={hosp_id} status={status_str}")
    conn.commit()
    row = conn.execute(
        "SELECT id, unique_id, role, display_name, hospital_id, email, mobile, account_status, is_active, created_by, created_at, approved_by, approved_at FROM user_accounts WHERE unique_id = ?",
        (uid,),
    ).fetchone()
    return dict(row), None


def update_account_governance_status(
    conn: sqlite3.Connection,
    actor_uid: str,
    actor_role: str,
    target_uid: str,
    new_status: str,
    actor_hospital_id: str = None,
):
    """Authorize/activate, deactivate, or suspend user accounts with strict hierarchy enforcement."""
    uid = normalize_unique_id(target_uid)
    clean_status = (new_status or "").strip().lower()
    if clean_status not in ("active", "pending", "deactivated", "suspended"):
        return None, ("Invalid account_status. Use active, pending, deactivated, or suspended.", 400)

    acct = conn.execute("SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (uid,)).fetchone()
    if not acct:
        return None, (f"Account '{uid}' not found.", 404)

    target_role = acct["role"]
    if target_role == "super_admin":
        if actor_role != "super_admin":
            return None, ("Only Super Admin can manage Super Admin accounts.", 403)
        if clean_status != "active":
            active_sa = conn.execute("SELECT COUNT(*) FROM user_accounts WHERE role = 'super_admin' AND is_active = 1").fetchone()[0]
            if int(active_sa or 0) <= 1:
                return None, ("Cannot deactivate the sole active Super Admin account.", 400)
    elif target_role == "admin":
        if actor_role != "super_admin":
            return None, ("Only Super Admin can activate, authorize, or deactivate Hospital Admin accounts.", 403)
    elif actor_role == "super_admin":
        pass
    elif actor_role == "admin":
        if actor_hospital_id and (acct["hospital_id"] or DEFAULT_HOSPITAL_ID) != actor_hospital_id:
            return None, ("Hospital Admin can only manage accounts inside their assigned hospital.", 403)
    else:
        return None, ("Insufficient privileges to change account status.", 403)

    if uid == normalize_unique_id(actor_uid) and clean_status != "active":
        return None, ("You cannot deactivate your own currently signed-in account.", 400)

    new_active = 1 if clean_status == "active" else 0
    bump_session = 1 if new_active == 0 else 0
    conn.execute(
        """
        UPDATE user_accounts
        SET is_active = ?,
            account_status = ?,
            approved_by = CASE WHEN ? = 1 THEN ? ELSE approved_by END,
            approved_at = CASE WHEN ? = 1 THEN datetime('now') ELSE approved_at END,
            session_version = COALESCE(session_version, 1) + ?
        WHERE id = ?
        """,
        (new_active, clean_status, new_active, actor_uid, new_active, bump_session, acct["id"]),
    )
    if target_role == "doctor":
        conn.execute("UPDATE doctors SET account_status = ? WHERE doctor_id = ?", (clean_status, acct["unique_id"]))
    if new_active == 0:
        conn.execute("UPDATE password_reset_tokens SET used_at = datetime('now') WHERE unique_id = ? AND used_at IS NULL", (acct["unique_id"],))

    record_audit_log(conn, actor_uid, actor_role, "ACCOUNT_STATUS_UPDATED", "user_accounts", acct["unique_id"], f"status={clean_status} active={new_active}")
    conn.commit()
    row = conn.execute(
        "SELECT id, unique_id, role, display_name, hospital_id, email, mobile, account_status, is_active, created_by, created_at, approved_by, approved_at FROM user_accounts WHERE id = ?",
        (acct["id"],),
    ).fetchone()
    return dict(row), None


def create_doctor_by_admin(
    conn: sqlite3.Connection,
    actor_uid: str,
    actor_role: str,
    actor_hospital_id: str,
    payload: dict,
):
    """Hospital Admin or Super Admin doctor creation with verified contact, hospital scoping, and audit provenance."""
    if actor_role not in ("admin", "super_admin"):
        record_audit_log(conn, actor_uid, actor_role, "UNAUTHORIZED_DOCTOR_CREATE", "doctors", "new", "Doctor/patient blocked from admin doctor creation")
        conn.commit()
        return None, ("Only Hospital Admin or Super Admin can create authorized Doctor accounts.", 403)

    doctor_name = (payload.get("doctor_name") or "").strip()
    dept_name = (payload.get("department_name") or "").strip()
    specialization = (payload.get("specialization") or f"{dept_name} Specialist").strip()
    email = (payload.get("email") or "").strip()
    mobile = (payload.get("mobile") or payload.get("contact_phone") or "").strip()
    target_hosp = normalize_unique_id(payload.get("hospital_id") or actor_hospital_id or DEFAULT_HOSPITAL_ID)

    if actor_role == "admin" and actor_hospital_id and target_hosp != normalize_unique_id(actor_hospital_id):
        return None, ("Hospital Admin can only register doctors for their own authorized hospital.", 403)

    name_err = validate_person_name(doctor_name, "Doctor full name")
    if name_err:
        return None, (name_err, 400)
    if not dept_name:
        return None, ("Department is required.", 400)
    e_err = validate_email(email)
    if e_err:
        return None, (e_err, 400)
    m_err = validate_mobile(mobile)
    if m_err:
        return None, (m_err, 400)

    hosp = conn.execute("SELECT hospital_id FROM hospitals WHERE hospital_id = ? AND status = 'active'", (target_hosp,)).fetchone()
    if not hosp:
        return None, (f"Active hospital '{target_hosp}' not found.", 404)

    dept = conn.execute("SELECT id, name FROM departments WHERE name = ?", (dept_name,)).fetchone()
    if not dept:
        return None, (f"Department '{dept_name}' does not exist.", 400)

    req_doc_id = normalize_unique_id(payload.get("doctor_id") or "")
    if req_doc_id:
        doctor_id = req_doc_id
    else:
        d_rows = conn.execute("SELECT doctor_id FROM doctors WHERE doctor_id LIKE 'DOC-%'").fetchall()
        d_nums = [int(str(r[0])[4:]) for r in d_rows if len(str(r[0])) > 4 and str(r[0])[4:].isdigit()]
        doctor_id = f"DOC-{(max(d_nums) if d_nums else 117) + 1}"

    if conn.execute("SELECT 1 FROM doctors WHERE UPPER(doctor_id) = UPPER(?)", (doctor_id,)).fetchone() or conn.execute(
        "SELECT 1 FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)", (doctor_id,)
    ).fetchone():
        return None, (f"Doctor Unique ID '{doctor_id}' already exists.", 409)
    if conn.execute("SELECT 1 FROM doctors WHERE LOWER(doctor_name) = LOWER(?)", (doctor_name,)).fetchone():
        return None, (f"Doctor name '{doctor_name}' is already registered.", 409)

    init_pw = payload.get("initial_password")
    if init_pw:
        pw_err = validate_password_strength(init_pw, unique_id=doctor_id)
        if pw_err:
            return None, (pw_err, 400)

    norm_email = normalize_email(email)
    norm_mob = normalize_mobile(mobile)
    capacity = int(payload.get("max_daily_capacity") or 30)
    status = (payload.get("status") or "Available").strip()
    is_available = int(payload.get("is_available", 1))

    conn.execute(
        """
        INSERT INTO doctors (
            doctor_id, doctor_name, hospital_id, department_id, department_name,
            specialization, status, is_available, max_daily_capacity,
            contact_phone, email, account_status, created_by
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
        """,
        (doctor_id, doctor_name, target_hosp, dept["id"], dept["name"], specialization, status, is_available, capacity, norm_mob, norm_email, actor_uid),
    )
    sync_single_doctor_account(
        conn,
        doctor_id,
        doctor_name,
        dept["name"],
        passcode=init_pw,
        hospital_id=target_hosp,
        email=norm_email,
        mobile=norm_mob,
        created_by=actor_uid,
    )
    record_audit_log(conn, actor_uid, actor_role, "DOCTOR_ACCOUNT_CREATED", "doctors", doctor_id, f"hospital={target_hosp} dept={dept['name']}")
    conn.commit()
    return {
        "doctor_id": doctor_id,
        "doctor_name": doctor_name,
        "department_name": dept["name"],
        "hospital_id": target_hosp,
        "email": norm_email,
        "mobile": norm_mob,
        "account_status": "active",
        "created_by": actor_uid,
    }, None
