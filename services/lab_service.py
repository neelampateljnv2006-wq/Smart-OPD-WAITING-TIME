"""Laboratory management service: test catalog, test requests, sample tracking, report upload & doctor verification/release."""

import datetime as dt
import os
import secrets
import sqlite3

from werkzeug.utils import secure_filename

import config
from db.database import DB_INTEGRITY_ERRORS
from services.auth_service import record_audit_log
from services.storage_service import (
    StorageBackendError,
    StorageConfigurationError,
    save_report_bytes,
)

ALLOWED_LAB_EXTS = {"pdf", "png", "jpg", "jpeg", "txt"}

DEFAULT_LAB_TESTS = [
    ("LABT-001", "Complete Blood Count (CBC)", "Hematology", "Whole Blood (EDTA)", 2, 350.0, "Hb: 12-17 g/dL, WBC: 4k-11k/uL"),
    ("LABT-002", "Lipid Profile", "Biochemistry", "Serum (Fasting)", 4, 650.0, "Total Chol < 200 mg/dL, LDL < 100 mg/dL"),
    ("LABT-003", "HbA1c (Glycated Hemoglobin)", "Endocrinology", "Whole Blood (EDTA)", 4, 550.0, "< 5.7% Normal, >= 6.5% Diabetic"),
    ("LABT-004", "Thyroid Profile (TSH, T3, T4)", "Endocrinology", "Serum", 6, 750.0, "TSH: 0.4 - 4.2 mIU/L"),
    ("LABT-005", "12-Lead ECG Report", "Cardiology", "Point-of-Care Lead Trace", 1, 400.0, "Normal Sinus Rhythm 60-100 bpm"),
    ("LABT-006", "Chest X-Ray (PA View)", "Radiology", "Imaging", 2, 600.0, "Clear lung fields, normal cardiothoracic ratio"),
    ("LABT-007", "Liver Function Test (LFT)", "Biochemistry", "Serum", 4, 700.0, "SGOT/SGPT < 40 U/L, Bilirubin < 1.2 mg/dL"),
    ("LABT-008", "Kidney Function Test (KFT / RFT)", "Biochemistry", "Serum", 4, 650.0, "Creatinine: 0.6 - 1.3 mg/dL"),
]

VALID_LAB_STATUSES = [
    "Requested",
    "Sample Collected",
    "Processing",
    "Completed",
    "Report Verified",
    "Report Released",
]


def ensure_lab_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS lab_tests (
            test_id TEXT PRIMARY KEY,
            test_name TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL,
            sample_type TEXT NOT NULL,
            turnaround_hours INTEGER NOT NULL DEFAULT 4,
            test_fee REAL NOT NULL DEFAULT 350,
            normal_range TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS lab_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_ref TEXT UNIQUE NOT NULL,
            patient_id TEXT NOT NULL REFERENCES patients(patient_id),
            patient_name TEXT,
            doctor_id TEXT,
            consultation_id INTEGER REFERENCES consultation_records(id),
            test_id TEXT NOT NULL REFERENCES lab_tests(test_id),
            test_name TEXT NOT NULL,
            test_fee REAL NOT NULL DEFAULT 0,
            sample_type TEXT,
            priority TEXT NOT NULL DEFAULT 'Routine',
            status TEXT NOT NULL DEFAULT 'Requested'
                CHECK (status IN ('Requested', 'Sample Collected', 'Processing', 'Completed', 'Report Verified', 'Report Released')),
            sample_collected_at TEXT,
            completed_at TEXT,
            result_summary TEXT,
            notes TEXT,
            report_original_filename TEXT,
            report_stored_filename TEXT,
            uploaded_by_uid TEXT,
            verified_by_uid TEXT,
            released_by_uid TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_lab_req_patient ON lab_requests(patient_id);
        CREATE INDEX IF NOT EXISTS idx_lab_req_status ON lab_requests(status);
        """
    )

    for tid, tname, cat, sample, tat, fee, nrange in DEFAULT_LAB_TESTS:
        conn.execute(
            """
            INSERT OR IGNORE INTO lab_tests (test_id, test_name, category, sample_type, turnaround_hours, test_fee, normal_range)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (tid, tname, cat, sample, tat, fee, nrange),
        )


def list_lab_tests(conn: sqlite3.Connection):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM lab_tests WHERE is_active = 1 ORDER BY test_id ASC"
    ).fetchall()]


def add_lab_test(conn: sqlite3.Connection, data: dict, actor_uid: str, actor_role: str):
    tname = (data.get("test_name") or "").strip()
    cat = (data.get("category") or "Biochemistry").strip()
    sample = (data.get("sample_type") or "Serum").strip()
    if not tname:
        return None, ("Test name is required.", 400)
    tat = max(1, int(data.get("turnaround_hours") or 4))
    fee = max(0.0, float(data.get("test_fee") or 350.0))
    nrange = (data.get("normal_range") or "").strip() or None

    rows = conn.execute("SELECT test_id FROM lab_tests").fetchall()
    max_num = 0
    for r in rows:
        if r["test_id"].startswith("LABT-") and r["test_id"][5:].isdigit():
            max_num = max(max_num, int(r["test_id"][5:]))
    tid = f"LABT-{max_num + 1:03d}"

    try:
        conn.execute(
            """
            INSERT INTO lab_tests (test_id, test_name, category, sample_type, turnaround_hours, test_fee, normal_range)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (tid, tname, cat, sample, tat, fee, nrange),
        )
        record_audit_log(conn, actor_uid, actor_role, "ADD_LAB_TEST", "lab_tests", tid, tname)
        conn.commit()
    except DB_INTEGRITY_ERRORS:
        return None, (f"Lab test '{tname}' already exists.", 409)
    return dict(conn.execute("SELECT * FROM lab_tests WHERE test_id = ?", (tid,)).fetchone()), None


def _next_request_ref(conn: sqlite3.Connection) -> str:
    prefix = f"LAB-{dt.date.today().strftime('%Y%m%d')}-"
    row = conn.execute(
        "SELECT request_ref FROM lab_requests WHERE request_ref LIKE ? ORDER BY id DESC LIMIT 1",
        (prefix + "%",),
    ).fetchone()
    seq = int(row["request_ref"].split("-")[-1]) + 1 if row else 1001
    return f"{prefix}{seq}"


def create_lab_request(conn: sqlite3.Connection, data: dict, actor_uid: str, actor_role: str):
    pid = (data.get("patient_id") or "").strip()
    test_id = (data.get("test_id") or "").strip()
    if not pid or not test_id:
        return None, ("patient_id and test_id are required.", 400)

    pat = conn.execute("SELECT * FROM patients WHERE UPPER(patient_id) = UPPER(?)", (pid,)).fetchone()
    if not pat:
        return None, (f"Patient '{pid}' not found.", 404)
    pid = pat["patient_id"]

    test = conn.execute("SELECT * FROM lab_tests WHERE test_id = ? AND is_active = 1", (test_id,)).fetchone()
    if not test:
        return None, (f"Lab test '{test_id}' not found.", 404)

    doc_id = (data.get("doctor_id") or pat["doctor_id"] or actor_uid or "").strip() or None
    consult_id = data.get("consultation_id")
    if consult_id is not None and str(consult_id).strip() != "":
        consult_id = int(consult_id)
        c_row = conn.execute("SELECT id FROM consultation_records WHERE id = ? AND patient_id = ?", (consult_id, pid)).fetchone()
        if not c_row:
            consult_id = None
    else:
        consult_id = None

    priority = (data.get("priority") or "Routine").strip()
    if priority not in ("Routine", "Urgent", "STAT"):
        priority = "Routine"
    req_ref = _next_request_ref(conn)

    cur = conn.execute(
        """
        INSERT INTO lab_requests (
            request_ref, patient_id, patient_name, doctor_id, consultation_id,
            test_id, test_name, test_fee, sample_type, priority, status, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Requested', ?)
        """,
        (
            req_ref, pid, pat["patient_name"], doc_id, consult_id,
            test["test_id"], test["test_name"], float(test["test_fee"]),
            test["sample_type"], priority, (data.get("notes") or "").strip() or None,
        ),
    )
    req_id = cur.lastrowid
    record_audit_log(conn, actor_uid, actor_role, "CREATE_LAB_REQUEST", "lab_requests", req_ref, f"{pid} {test['test_name']}")
    conn.commit()
    return dict(conn.execute("SELECT * FROM lab_requests WHERE id = ?", (req_id,)).fetchone()), None


def list_lab_requests(conn: sqlite3.Connection, role: str, unique_id: str = None, status: str = "", q: str = "", patient_id: str = ""):
    clauses, params = [], []
    if role == "patient":
        clauses.append("lr.patient_id = ?")
        params.append(unique_id or "")
    else:
        if patient_id.strip():
            clauses.append("UPPER(lr.patient_id) = UPPER(?)")
            params.append(patient_id.strip())
    if status.strip():
        clauses.append("lr.status = ?")
        params.append(status.strip())
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(lr.request_ref LIKE ? OR lr.patient_id LIKE ? OR lr.patient_name LIKE ? OR lr.test_name LIKE ?)")
        params.extend([like, like, like, like])

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        f"""
        SELECT lr.*, lt.category, lt.normal_range, d.doctor_name
        FROM lab_requests lr
        LEFT JOIN lab_tests lt ON lt.test_id = lr.test_id
        LEFT JOIN doctors d ON d.doctor_id = lr.doctor_id
        {where}
        ORDER BY lr.id DESC
        LIMIT 120
        """,
        params,
    ).fetchall()

    results = []
    for r in rows:
        item = dict(r)
        # Strict clinical gating: patients only see result summary/report filename once Report Released
        if role == "patient" and item["status"] != "Report Released":
            item["result_summary"] = "Pending doctor verification & release."
            item["report_original_filename"] = None
            item["report_stored_filename"] = None
        results.append(item)
    return results


def update_lab_request_status(conn: sqlite3.Connection, req_id: int, data: dict, actor_uid: str, actor_role: str):
    req = conn.execute("SELECT * FROM lab_requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        return None, ("Lab request not found.", 404)

    new_status = (data.get("status") or "").strip()
    if new_status not in VALID_LAB_STATUSES:
        return None, (f"Invalid lab status '{new_status}'.", 400)

    # Doctor / Admin verification gate
    if new_status in ("Report Verified", "Report Released") and actor_role not in ("doctor", "admin"):
        return None, ("Only an authorized doctor or admin can verify or release laboratory reports.", 403)

    sample_at = req["sample_collected_at"]
    comp_at = req["completed_at"]
    verified_by = req["verified_by_uid"]
    released_by = req["released_by_uid"]
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if new_status == "Sample Collected" and not sample_at:
        sample_at = now_str
    if new_status == "Completed" and not comp_at:
        comp_at = now_str
    if new_status == "Report Verified":
        verified_by = actor_uid
    if new_status == "Report Released":
        verified_by = verified_by or actor_uid
        released_by = actor_uid

    result_summary = data.get("result_summary") if "result_summary" in data else req["result_summary"]
    notes = data.get("notes") if "notes" in data else req["notes"]

    conn.execute(
        """
        UPDATE lab_requests
        SET status = ?, sample_collected_at = ?, completed_at = ?, result_summary = ?, notes = ?,
            verified_by_uid = ?, released_by_uid = ?, updated_at = datetime('now')
        WHERE id = ?
        """,
        (new_status, sample_at, comp_at, result_summary, notes, verified_by, released_by, req_id),
    )
    record_audit_log(conn, actor_uid, actor_role, "UPDATE_LAB_STATUS", "lab_requests", req["request_ref"], f"{req['status']} -> {new_status}")
    conn.commit()
    return dict(conn.execute("SELECT * FROM lab_requests WHERE id = ?", (req_id,)).fetchone()), None


def upload_lab_report(conn: sqlite3.Connection, req_id: int, file_storage, result_summary: str, actor_uid: str, actor_role: str):
    req = conn.execute("SELECT * FROM lab_requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        return None, ("Lab request not found.", 404)
    if not file_storage or not file_storage.filename:
        return None, ("Please attach a laboratory report file.", 400)

    orig_name = secure_filename(file_storage.filename)
    ext = orig_name.rsplit(".", 1)[-1].lower() if "." in orig_name else ""
    if ext not in ALLOWED_LAB_EXTS:
        return None, (f"Unsupported file type '.{ext}'. Allowed: PDF, PNG, JPG, TXT.", 400)

    raw_bytes = file_storage.read()
    if not raw_bytes:
        return None, ("Uploaded laboratory file is empty.", 400)

    stored_name = f"LAB_{req['request_ref']}_{secrets.token_hex(5)}.{ext}"
    try:
        stored_ref = save_report_bytes(
            "lab_reports",
            stored_name,
            raw_bytes,
            getattr(file_storage, "mimetype", None),
        )
    except (StorageConfigurationError, StorageBackendError) as exc:
        return None, (str(exc), 503)

    new_status = req["status"]
    comp_at = req["completed_at"]
    if new_status in ("Requested", "Sample Collected", "Processing"):
        new_status = "Completed"
        comp_at = comp_at or dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn.execute(
        """
        UPDATE lab_requests
        SET report_original_filename = ?, report_stored_filename = ?, uploaded_by_uid = ?,
            result_summary = COALESCE(NULLIF(?, ''), result_summary),
            status = ?, completed_at = ?, updated_at = datetime('now')
        WHERE id = ?
        """,
        (orig_name, stored_ref, actor_uid, (result_summary or "").strip(), new_status, comp_at, req_id),
    )
    record_audit_log(conn, actor_uid, actor_role, "UPLOAD_LAB_REPORT", "lab_requests", req["request_ref"], orig_name)
    conn.commit()
    return dict(conn.execute("SELECT * FROM lab_requests WHERE id = ?", (req_id,)).fetchone()), None
