"""Super Admin governance, Hospital management, Database Explorer, Audit & Backup service."""

import csv
import io
import json
import os
import re
import sqlite3

import config
from db.backup_restore import create_database_backup, restore_database_backup
from db.database import mask_db_url
from db.models import MIGRATION_TABLE_ORDER, metadata
from services.auth_service import (
    DEFAULT_HOSPITAL_ID,
    normalize_email,
    normalize_mobile,
    normalize_unique_id,
    record_audit_log,
    validate_email,
    validate_mobile,
    validate_person_name,
)
from services.matlab_bridge import get_matlab_status

SENSITIVE_COLUMNS = {"password_hash", "token_hash", "otp_hash"}

# Strict whitelist of editable fields per table in Controlled Database Explorer (never PKs, hashes, or audit_logs)
SAFE_EDITABLE_FIELDS = {
    "hospitals": {"name", "city", "phone", "email", "status"},
    "departments": {"floor", "avg_consult_mins"},
    "doctors": {"specialization", "status", "is_available", "max_daily_capacity", "contact_phone", "email", "account_status"},
    "patients": {"patient_name", "registration_type", "payment_type"},
    "appointments": {"status", "reason"},
    "medicines": {"available_stock", "reorder_level", "unit_price"},
    "lab_tests": {"test_fee", "turnaround_hours", "is_active"},
}


def get_super_admin_overview(conn: sqlite3.Connection) -> dict:
    total_hospitals = int(conn.execute("SELECT COUNT(*) FROM hospitals").fetchone()[0])
    total_admins = int(conn.execute("SELECT COUNT(*) FROM user_accounts WHERE role = 'admin'").fetchone()[0])
    active_admins = int(conn.execute("SELECT COUNT(*) FROM user_accounts WHERE role = 'admin' AND is_active = 1").fetchone()[0])
    total_doctors = int(conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0])
    total_patients = int(conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0])
    total_visits = int(conn.execute("SELECT COUNT(*) FROM opd_visits").fetchone()[0])
    active_queue = int(conn.execute("SELECT COUNT(*) FROM opd_queue WHERE status IN ('Waiting', 'In Consultation')").fetchone()[0])
    registered_patient_accounts = int(
        conn.execute("SELECT COUNT(*) FROM user_accounts WHERE role = 'patient' AND is_registered = 1").fetchone()[0]
    )
    audit_count = int(conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0])

    dept_stats = [
        dict(r)
        for r in conn.execute(
            """
            SELECT d.name AS department, d.code, d.hospital_id, d.avg_consult_mins,
                   COUNT(DISTINCT doc.id) AS doctors_count,
                   (SELECT COUNT(*) FROM opd_visits v WHERE v.department = d.name) AS total_visits,
                   (SELECT COUNT(*) FROM opd_queue q WHERE q.department = d.name AND q.status IN ('Waiting', 'In Consultation')) AS active_queue
            FROM departments d
            LEFT JOIN doctors doc ON doc.department_id = d.id
            GROUP BY d.id
            ORDER BY total_visits DESC, d.name ASC
            """
        ).fetchall()
    ]

    recent_activity = [
        dict(r)
        for r in conn.execute(
            """
            SELECT patient_id, visit_date, department, doctor_id, doctor_name,
                   registration_type, total_wait_mins, queue_status, patient_status, data_source
            FROM opd_visits
            ORDER BY id DESC LIMIT 12
            """
        ).fetchall()
    ]

    db_mode = "postgresql" if (config.USE_SQLALCHEMY_DAL and config.get_database_url().startswith("postgresql")) else "sqlite"
    return {
        "kpis": {
            "total_hospitals": total_hospitals,
            "total_hospital_admins": total_admins,
            "active_hospital_admins": active_admins,
            "total_doctors": total_doctors,
            "total_patients": total_patients,
            "registered_patient_accounts": registered_patient_accounts,
            "total_opd_visits": total_visits,
            "active_queue": active_queue,
            "total_audit_logs": audit_count,
        },
        "department_stats": dept_stats,
        "recent_opd_activity": recent_activity,
        "database_health": {
            "engine": db_mode,
            "status": "connected",
            "target_masked": mask_db_url(config.get_database_url()) if config.USE_SQLALCHEMY_DAL else "sqlite:///db/smart_opd.db",
            "table_count": len(MIGRATION_TABLE_ORDER),
        },
        "matlab_status": get_matlab_status(),
    }


def list_hospitals(conn: sqlite3.Connection) -> list:
    rows = conn.execute(
        """
        SELECT h.id, h.hospital_id, h.name, h.code, h.city, h.phone, h.email, h.status, h.created_by, h.created_at,
               (SELECT COUNT(*) FROM user_accounts ua WHERE ua.hospital_id = h.hospital_id AND ua.role = 'admin') AS admin_count,
               (SELECT COUNT(*) FROM doctors d WHERE d.hospital_id = h.hospital_id) AS doctor_count,
               (SELECT COUNT(*) FROM patients p WHERE p.hospital_id = h.hospital_id) AS patient_count
        FROM hospitals h
        ORDER BY h.id ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def create_hospital(conn: sqlite3.Connection, actor_uid: str, actor_role: str, payload: dict):
    if actor_role != "super_admin":
        return None, ("Only Super Admin can register hospitals.", 403)
    name = (payload.get("name") or "").strip()
    code = normalize_unique_id(payload.get("code") or "")
    city = (payload.get("city") or "Main Campus").strip()
    phone = (payload.get("phone") or "").strip()
    email = (payload.get("email") or "").strip()

    if len(name) < 3 or len(name) > 120:
        return None, ("Hospital name must be 3-120 characters.", 400)
    if not re.match(r"^[A-Z0-9_-]{2,16}$", code):
        return None, ("Hospital code must be 2-16 alphanumeric characters.", 400)
    if email:
        e_err = validate_email(email)
        if e_err:
            return None, (e_err, 400)
    if phone:
        m_err = validate_mobile(phone)
        if m_err:
            return None, (m_err, 400)

    req_hid = normalize_unique_id(payload.get("hospital_id") or "")
    if not req_hid:
        rows = conn.execute("SELECT hospital_id FROM hospitals WHERE hospital_id LIKE 'HOSP-%'").fetchall()
        nums = [int(m.group(1)) for r in rows if (m := re.match(r"^HOSP-(\d+)$", r["hospital_id"]))]
        req_hid = f"HOSP-{(max(nums) if nums else 0) + 1:03d}"

    if conn.execute("SELECT 1 FROM hospitals WHERE hospital_id = ? OR code = ?", (req_hid, code)).fetchone():
        return None, (f"Hospital ID '{req_hid}' or code '{code}' already exists.", 409)

    conn.execute(
        """
        INSERT INTO hospitals (hospital_id, name, code, city, phone, email, status, created_by)
        VALUES (?, ?, ?, ?, ?, ?, 'active', ?)
        """,
        (req_hid, name, code, city, normalize_mobile(phone) if phone else None, normalize_email(email) if email else None, actor_uid),
    )
    record_audit_log(conn, actor_uid, actor_role, "HOSPITAL_CREATED", "hospitals", req_hid, f"name={name} code={code}")
    conn.commit()
    return dict(conn.execute("SELECT * FROM hospitals WHERE hospital_id = ?", (req_hid,)).fetchone()), None


def update_hospital(conn: sqlite3.Connection, actor_uid: str, actor_role: str, hospital_id: str, payload: dict):
    if actor_role != "super_admin":
        return None, ("Only Super Admin can update hospital settings.", 403)
    hid = normalize_unique_id(hospital_id)
    row = conn.execute("SELECT * FROM hospitals WHERE hospital_id = ?", (hid,)).fetchone()
    if not row:
        return None, ("Hospital not found.", 404)

    status = (payload.get("status") or row["status"]).strip().lower()
    if status not in ("active", "inactive"):
        return None, ("Hospital status must be 'active' or 'inactive'.", 400)
    name = (payload.get("name") or row["name"]).strip()
    city = (payload.get("city") or row["city"]).strip()
    phone = payload.get("phone") if "phone" in payload else row["phone"]
    email = payload.get("email") if "email" in payload else row["email"]

    conn.execute(
        "UPDATE hospitals SET name = ?, city = ?, phone = ?, email = ?, status = ? WHERE hospital_id = ?",
        (name, city, normalize_mobile(phone) if phone else None, normalize_email(email) if email else None, status, hid),
    )
    record_audit_log(conn, actor_uid, actor_role, "HOSPITAL_UPDATED", "hospitals", hid, f"status={status}")
    conn.commit()
    return dict(conn.execute("SELECT * FROM hospitals WHERE hospital_id = ?", (hid,)).fetchone()), None


def list_governance_users(
    conn: sqlite3.Connection,
    role_filter: str = "",
    hospital_filter: str = "",
    status_filter: str = "",
    search: str = "",
    page: int = 1,
    per_page: int = 50,
) -> dict:
    clauses = ["1=1"]
    params = []
    if role_filter:
        clauses.append("ua.role = ?")
        params.append(role_filter.strip().lower())
    if hospital_filter:
        clauses.append("ua.hospital_id = ?")
        params.append(normalize_unique_id(hospital_filter))
    if status_filter:
        clauses.append("ua.account_status = ?")
        params.append(status_filter.strip().lower())
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(ua.unique_id LIKE ? OR ua.display_name LIKE ? OR COALESCE(ua.email, '') LIKE ? OR COALESCE(ua.department, '') LIKE ?)")
        params.extend([like, like, like, like])

    where_sql = " AND ".join(clauses)
    total = int(conn.execute(f"SELECT COUNT(*) FROM user_accounts ua WHERE {where_sql}", params).fetchone()[0])
    offset = max(0, (max(1, page) - 1) * max(1, min(per_page, 200)))
    limit = max(1, min(per_page, 200))

    rows = conn.execute(
        f"""
        SELECT ua.id, ua.unique_id, ua.role, ua.display_name, ua.hospital_id, ua.department,
               ua.doctor_id, ua.issued_by_doctor_id, ua.email, ua.mobile,
               ua.is_registered, ua.is_active, ua.account_status, ua.must_change_password,
               ua.created_by, ua.created_at, ua.approved_by, ua.approved_at,
               ua.issued_at, ua.registered_at, ua.last_login_at
        FROM user_accounts ua
        WHERE {where_sql}
        ORDER BY CASE ua.role
            WHEN 'super_admin' THEN 1
            WHEN 'admin' THEN 2
            WHEN 'doctor' THEN 3
            WHEN 'receptionist' THEN 4
            WHEN 'pharmacist' THEN 5
            WHEN 'lab_tech' THEN 6
            ELSE 7 END, ua.id DESC
        LIMIT ? OFFSET ?
        """,
        params + [limit, offset],
    ).fetchall()
    return {"users": [dict(r) for r in rows], "total": total, "page": page, "per_page": limit}


def list_db_tables_summary(conn: sqlite3.Connection) -> list:
    is_pg = getattr(conn, "dialect_name", "sqlite") == "postgresql"
    out = []
    for tbl_name in MIGRATION_TABLE_ORDER:
        tbl = metadata.tables[tbl_name]
        cnt = int(conn.execute(f"SELECT COUNT(*) FROM {tbl_name}").fetchone()[0])
        cols = []
        for c in tbl.columns:
            if c.name in SENSITIVE_COLUMNS:
                continue
            fks = [f"{fk.column.table.name}.{fk.column.name}" for fk in c.foreign_keys]
            cols.append({"name": c.name, "type": str(c.type), "pk": bool(c.primary_key), "fk": fks})
        out.append({
            "table": tbl_name,
            "row_count": cnt,
            "columns": cols,
            "editable_fields": sorted(SAFE_EDITABLE_FIELDS.get(tbl_name, set())),
            "dialect": "postgresql" if is_pg else "sqlite",
        })
    return out


def _validate_whitelisted_table(table_name: str):
    clean = (table_name or "").strip().lower()
    if clean not in metadata.tables or clean not in MIGRATION_TABLE_ORDER:
        return None
    return metadata.tables[clean]


def query_db_table_records(
    conn: sqlite3.Connection,
    table_name: str,
    page: int = 1,
    per_page: int = 25,
    search: str = "",
    hospital_id: str = "",
    department: str = "",
    doctor_id: str = "",
    patient_id: str = "",
):
    tbl = _validate_whitelisted_table(table_name)
    if tbl is None:
        return None, (f"Table '{table_name}' is not accessible via Database Explorer.", 404)

    all_cols = [c.name for c in tbl.columns]
    visible_cols = [c for c in all_cols if c not in SENSITIVE_COLUMNS]
    clauses = ["1=1"]
    params = []

    if hospital_id and "hospital_id" in all_cols:
        clauses.append("hospital_id = ?")
        params.append(normalize_unique_id(hospital_id))
    if department:
        if "department" in all_cols:
            clauses.append("department = ?")
            params.append(department.strip())
        elif "department_name" in all_cols:
            clauses.append("department_name = ?")
            params.append(department.strip())
    if doctor_id and "doctor_id" in all_cols:
        clauses.append("doctor_id = ?")
        params.append(normalize_unique_id(doctor_id))
    if patient_id and "patient_id" in all_cols:
        clauses.append("patient_id = ?")
        params.append(normalize_unique_id(patient_id))
    if search:
        like = f"%{search.strip()}%"
        search_cols = [c for c in visible_cols[:10]]
        or_sql = " OR ".join(f"CAST({c} AS TEXT) LIKE ?" for c in search_cols)
        clauses.append(f"({or_sql})")
        params.extend([like] * len(search_cols))

    where_sql = " AND ".join(clauses)
    total = int(conn.execute(f"SELECT COUNT(*) FROM {tbl.name} WHERE {where_sql}", params).fetchone()[0])
    limit = max(1, min(int(per_page), 100))
    offset = max(0, (max(1, int(page)) - 1) * limit)
    order_col = "id DESC" if "id" in all_cols else f"{visible_cols[0]} ASC"

    rows = conn.execute(
        f"SELECT {', '.join(visible_cols)} FROM {tbl.name} WHERE {where_sql} ORDER BY {order_col} LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()
    return {
        "table": tbl.name,
        "columns": visible_cols,
        "editable_fields": sorted(SAFE_EDITABLE_FIELDS.get(tbl.name, set())),
        "rows": [dict(r) for r in rows],
        "total": total,
        "page": int(page),
        "per_page": limit,
    }, None


def get_record_with_relationships(conn: sqlite3.Connection, table_name: str, record_id: str):
    tbl = _validate_whitelisted_table(table_name)
    if tbl is None:
        return None, ("Unknown table.", 404)
    all_cols = [c.name for c in tbl.columns]
    visible_cols = [c for c in all_cols if c not in SENSITIVE_COLUMNS]
    pk_col = "limit_key" if tbl.name == "login_rate_limits" else ("test_id" if tbl.name == "lab_tests" else "id")
    row = conn.execute(f"SELECT {', '.join(visible_cols)} FROM {tbl.name} WHERE {pk_col} = ?", (record_id,)).fetchone()
    if not row:
        return None, ("Record not found.", 404)
    rec = dict(row)
    related = {}

    pid = rec.get("patient_id") or (rec.get("unique_id") if rec.get("role") == "patient" else None)
    did = rec.get("doctor_id") or (rec.get("unique_id") if rec.get("role") == "doctor" else None)
    if pid:
        related["patient_visits"] = [dict(r) for r in conn.execute("SELECT id, visit_date, department, doctor_id, total_wait_mins, patient_status FROM opd_visits WHERE patient_id = ? ORDER BY id DESC LIMIT 10", (pid,)).fetchall()]
        related["patient_appointments"] = [dict(r) for r in conn.execute("SELECT booking_ref, appointment_date, appointment_time, doctor_id, status FROM appointments WHERE patient_id = ? ORDER BY id DESC LIMIT 10", (pid,)).fetchall()]
        related["patient_invoices"] = [dict(r) for r in conn.execute("SELECT invoice_number, total_amount, amount_paid, payment_status FROM invoices WHERE patient_id = ? ORDER BY id DESC LIMIT 10", (pid,)).fetchall()]
        related["patient_lab_requests"] = [dict(r) for r in conn.execute("SELECT request_ref, test_name, status FROM lab_requests WHERE patient_id = ? ORDER BY id DESC LIMIT 10", (pid,)).fetchall()]
    if did:
        related["doctor_schedules"] = [dict(r) for r in conn.execute("SELECT available_days, start_time, end_time, daily_capacity, is_active FROM doctor_schedules WHERE doctor_id = ?", (did,)).fetchall()]
        related["doctor_active_queue"] = [dict(r) for r in conn.execute("SELECT token_number, patient_id, patient_name, status, priority_level FROM opd_queue WHERE doctor_id = ? AND status IN ('Waiting', 'In Consultation') LIMIT 15", (did,)).fetchall()]
    if tbl.name == "hospitals":
        hid = rec.get("hospital_id")
        related["hospital_admins"] = [dict(r) for r in conn.execute("SELECT unique_id, display_name, email, account_status, is_active FROM user_accounts WHERE hospital_id = ? AND role = 'admin'", (hid,)).fetchall()]
        related["hospital_doctors"] = [dict(r) for r in conn.execute("SELECT doctor_id, doctor_name, department_name, status FROM doctors WHERE hospital_id = ?", (hid,)).fetchall()]

    return {"table": tbl.name, "record": rec, "relationships": related}, None


def update_db_record_safe(
    conn: sqlite3.Connection,
    actor_uid: str,
    actor_role: str,
    table_name: str,
    record_id: str,
    updates: dict,
    confirmed: bool = False,
):
    if actor_role != "super_admin":
        return None, ("Only Super Admin can manage database records.", 403)
    if not confirmed:
        return None, ("Explicit confirmation is required before updating database records.", 400)
    tbl = _validate_whitelisted_table(table_name)
    if tbl is None:
        return None, ("Unknown table.", 404)
    allowed = SAFE_EDITABLE_FIELDS.get(tbl.name)
    if not allowed:
        return None, (f"Table '{tbl.name}' is read-only in Database Explorer to protect audit/clinical integrity.", 403)

    clean_updates = {k: v for k, v in (updates or {}).items() if k in allowed}
    if not clean_updates:
        return None, ("No permitted editable fields supplied.", 400)

    pk_col = "limit_key" if tbl.name == "login_rate_limits" else ("test_id" if tbl.name == "lab_tests" else "id")
    existing = conn.execute(f"SELECT {pk_col} FROM {tbl.name} WHERE {pk_col} = ?", (record_id,)).fetchone()
    if not existing:
        return None, ("Record not found.", 404)

    set_sql = ", ".join(f"{k} = ?" for k in clean_updates.keys())
    conn.execute(f"UPDATE {tbl.name} SET {set_sql} WHERE {pk_col} = ?", list(clean_updates.values()) + [record_id])
    record_audit_log(
        conn,
        actor_uid,
        actor_role,
        "DB_EXPLORER_RECORD_UPDATED",
        tbl.name,
        str(record_id),
        f"fields={','.join(sorted(clean_updates.keys()))}",
    )
    conn.commit()
    return get_record_with_relationships(conn, tbl.name, record_id)


def export_db_table_csv(conn: sqlite3.Connection, actor_uid: str, actor_role: str, table_name: str):
    tbl = _validate_whitelisted_table(table_name)
    if tbl is None:
        return None, ("Unknown table.", 404)
    visible_cols = [c.name for c in tbl.columns if c.name not in SENSITIVE_COLUMNS]
    rows = conn.execute(f"SELECT {', '.join(visible_cols)} FROM {tbl.name}").fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(visible_cols)
    for r in rows:
        writer.writerow([r[c] for c in visible_cols])
    record_audit_log(conn, actor_uid, actor_role, "DB_TABLE_EXPORTED", tbl.name, "csv", f"rows={len(rows)}")
    conn.commit()
    return buf.getvalue().encode("utf-8"), None


def list_verified_backups() -> list:
    root = os.environ.get("SMART_OPD_BACKUP_DIR") or config.BACKUPS_DIR
    if not os.path.isdir(root):
        return []
    items = []
    for name in sorted(os.listdir(root), reverse=True):
        mpath = os.path.join(root, name, "manifest.json")
        if os.path.isfile(mpath):
            try:
                with open(mpath, "r", encoding="utf-8") as fh:
                    m = json.load(fh)
                items.append({
                    "backup_name": name,
                    "created_at": m.get("created_at"),
                    "label": m.get("label"),
                    "total_rows": m.get("total_rows", 0),
                    "snapshot_sha256": m.get("snapshot_sha256"),
                    "source_masked": m.get("source_masked"),
                })
            except Exception:
                continue
    return items[:25]


def create_super_admin_backup(conn: sqlite3.Connection, actor_uid: str, actor_role: str, label: str = "super_admin") -> dict:
    db_url = config.get_database_url() if config.USE_SQLALCHEMY_DAL else None
    manifest = create_database_backup(db_url=db_url, sqlite_path=config.DB_PATH, label=re.sub(r"[^A-Za-z0-9_-]", "_", label or "super_admin"))
    record_audit_log(conn, actor_uid, actor_role, "DB_BACKUP_CREATED", "backups", os.path.basename(manifest["backup_dir"]), f"rows={manifest['total_rows']}")
    conn.commit()
    return {
        "backup_name": os.path.basename(manifest["backup_dir"]),
        "created_at": manifest["created_at"],
        "total_rows": manifest["total_rows"],
        "snapshot_sha256": manifest["snapshot_sha256"],
        "table_counts": manifest["table_counts"],
    }


def restore_super_admin_backup(conn: sqlite3.Connection, actor_uid: str, actor_role: str, backup_name: str, confirm_phrase: str):
    if actor_role != "super_admin":
        return None, ("Only Super Admin can restore database backups.", 403)
    if (confirm_phrase or "").strip() != "RESTORE":
        return None, ("Type confirmation phrase RESTORE to proceed.", 400)
    clean_name = os.path.basename((backup_name or "").strip())
    if not clean_name:
        return None, ("backup_name is required.", 400)
    root = os.environ.get("SMART_OPD_BACKUP_DIR") or config.BACKUPS_DIR
    bdir = os.path.realpath(os.path.join(root, clean_name))
    if not bdir.startswith(os.path.realpath(root)) or not os.path.isfile(os.path.join(bdir, "manifest.json")):
        return None, ("Selected backup manifest was not found.", 404)

    target_url = config.get_database_url() if config.USE_SQLALCHEMY_DAL else f"sqlite:///{config.DB_PATH.replace(chr(92), '/')}"
    res = restore_database_backup(bdir, target_url=target_url, overwrite_authorized=True, replace_existing=True)
    record_audit_log(conn, actor_uid, actor_role, "DB_BACKUP_RESTORED", "backups", clean_name, f"checksum_verified={res.get('checksum_verified')}")
    conn.commit()
    return res, None


def list_audit_logs(conn: sqlite3.Connection, search: str = "", action: str = "", page: int = 1, per_page: int = 50) -> dict:
    clauses = ["1=1"]
    params = []
    if action:
        clauses.append("action = ?")
        params.append(action.strip().upper())
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(actor_uid LIKE ? OR entity_type LIKE ? OR COALESCE(entity_id, '') LIKE ? OR COALESCE(details, '') LIKE ?)")
        params.extend([like, like, like, like])
    where_sql = " AND ".join(clauses)
    total = int(conn.execute(f"SELECT COUNT(*) FROM audit_logs WHERE {where_sql}", params).fetchone()[0])
    limit = max(1, min(int(per_page), 150))
    offset = max(0, (max(1, int(page)) - 1) * limit)
    rows = conn.execute(
        f"SELECT id, actor_uid, actor_role, action, entity_type, entity_id, details, created_at FROM audit_logs WHERE {where_sql} ORDER BY id DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()
    return {"logs": [dict(r) for r in rows], "total": total, "page": int(page), "per_page": limit}


def get_sanitized_system_config() -> dict:
    return {
        "env_mode": config.ENV_MODE,
        "flask_debug": bool(config.FLASK_DEBUG),
        "use_sqlalchemy_dal": bool(config.USE_SQLALCHEMY_DAL),
        "database_target_masked": mask_db_url(config.get_database_url()) if config.USE_SQLALCHEMY_DAL else "sqlite:///db/smart_opd.db",
        "storage_backend": config.STORAGE_BACKEND,
        "session_cookie_secure": bool(config.SESSION_COOKIE_SECURE),
        "session_timeout_mins": config.SESSION_TIMEOUT_MINS,
        "login_max_failures": config.LOGIN_MAX_FAILURES,
        "login_lockout_mins": config.LOGIN_LOCKOUT_MINS,
        "is_render": bool(config.IS_RENDER),
        "matlab_status": get_matlab_status(),
    }
