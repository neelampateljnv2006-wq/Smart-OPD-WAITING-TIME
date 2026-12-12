"""Role-based authentication, doctor-issued Unique ID lifecycle, and session isolation."""

import re
import sqlite3
from werkzeug.security import check_password_hash, generate_password_hash

DEFAULT_DOCTOR_PASSCODE = "Doctor@123"
_DEFAULT_DOC_HASH = generate_password_hash(DEFAULT_DOCTOR_PASSCODE)


def ensure_auth_tables_and_seed(conn: sqlite3.Connection):
    """Idempotently create auth tables/columns and ensure every doctor has a login account."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unique_id TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL CHECK (role IN ('patient', 'doctor')),
            display_name TEXT NOT NULL,
            department TEXT,
            doctor_id TEXT,
            issued_by_doctor_id TEXT,
            notes TEXT,
            password_hash TEXT,
            is_registered INTEGER NOT NULL DEFAULT 0 CHECK (is_registered IN (0, 1)),
            issued_at TEXT NOT NULL DEFAULT (datetime('now')),
            registered_at TEXT,
            last_login_at TEXT
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_accounts_uid ON user_accounts(unique_id, role)")

    pred_cols = {r["name"] for r in conn.execute("PRAGMA table_info(prediction_logs)").fetchall()}
    if "requested_by_uid" not in pred_cols:
        conn.execute("ALTER TABLE prediction_logs ADD COLUMN requested_by_uid TEXT")

    doctors = conn.execute("SELECT doctor_id, doctor_name, department_name FROM doctors").fetchall()
    for d in doctors:
        conn.execute(
            """
            INSERT OR IGNORE INTO user_accounts (
                unique_id, role, display_name, department, doctor_id, password_hash, is_registered, registered_at
            ) VALUES (?, 'doctor', ?, ?, ?, ?, 1, datetime('now'))
            """,
            (d["doctor_id"], d["doctor_name"], d["department_name"], d["doctor_id"], _DEFAULT_DOC_HASH),
        )
    conn.commit()


def sync_single_doctor_account(conn: sqlite3.Connection, doctor_id: str, doctor_name: str, department: str, passcode: str = None):
    """Create or update a doctor login account cleanly when a doctor is added or updated."""
    pw_hash = generate_password_hash(passcode) if passcode else _DEFAULT_DOC_HASH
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
        conn.execute(
            """
            INSERT INTO user_accounts (
                unique_id, role, display_name, department, doctor_id, password_hash, is_registered, registered_at
            ) VALUES (?, 'doctor', ?, ?, ?, ?, 1, datetime('now'))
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
):
    """Activate a doctor-issued Unique ID with a hashed password. Strict role='patient'."""
    uid = normalize_unique_id(raw_unique_id)
    if not uid:
        return None, ("Please enter your doctor-issued Unique ID.", 400)
    if not password or len(password) < 6:
        return None, ("Password must be at least 6 characters.", 400)
    if confirm_password is not None and password != confirm_password:
        return None, ("Password and Confirm Password do not match.", 400)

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
            registered_at = datetime('now'),
            last_login_at = datetime('now')
        WHERE id = ?
        """,
        (pw_hash, final_name, acct["id"]),
    )
    conn.execute("UPDATE patients SET patient_name = ? WHERE patient_id = ?", (final_name, acct["unique_id"]))
    conn.execute("UPDATE opd_queue SET patient_name = ? WHERE patient_id = ?", (final_name, acct["unique_id"]))
    conn.commit()

    updated = conn.execute("SELECT * FROM user_accounts WHERE id = ?", (acct["id"],)).fetchone()
    return dict(updated), None


def authenticate_account(conn: sqlite3.Connection, raw_login_id: str, password: str, expected_role: str = None):
    """Authenticate either a patient (using doctor-issued Unique ID) or doctor."""
    login_id = normalize_unique_id(raw_login_id)
    if not login_id or not password:
        return None, ("Unique ID / Doctor ID and password are required.", 400)

    acct = conn.execute(
        "SELECT * FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)",
        (login_id,),
    ).fetchone()
    if not acct:
        return None, ("Invalid credentials. Account not found.", 401)

    if expected_role and acct["role"] != expected_role:
        label = "Doctor Sign In" if acct["role"] == "doctor" else "Patient Sign In"
        return None, (f"This account belongs to {label}. Please use the matching sign-in tab.", 403)

    if not int(acct["is_registered"] or 0) or not acct["password_hash"]:
        return None, (
            f"Unique ID '{acct['unique_id']}' has not completed Sign Up yet. Click Sign Up first to set your password.",
            403,
        )

    if not check_password_hash(acct["password_hash"], password):
        return None, ("Invalid password. Please verify and try again.", 401)

    conn.execute("UPDATE user_accounts SET last_login_at = datetime('now') WHERE id = ?", (acct["id"],))
    conn.commit()
    return dict(acct), None
