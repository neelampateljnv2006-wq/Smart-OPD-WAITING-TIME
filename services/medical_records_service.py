"""Digital Patient Medical Profile, Consultations, Prescriptions & Report Uploads."""

import datetime as dt
import os
import re
import sqlite3
import uuid
from werkzeug.utils import secure_filename
import config
from db.database import table_exists
from services.auth_service import normalize_unique_id, record_audit_log
from services.storage_service import (
    StorageBackendError,
    StorageConfigurationError,
    save_report_bytes,
)

ALLOWED_REPORT_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".csv", ".doc", ".docx"}


def ensure_medical_history_tables(conn: sqlite3.Connection):
    """Idempotently create digital medical profile, consultation, prescription & report tables."""
    if not config.IS_CLOUD_EPHEMERAL:
        try:
            os.makedirs(config.UPLOADS_DIR, exist_ok=True)
        except OSError:
            pass
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS patient_medical_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL UNIQUE,
            contact_phone TEXT,
            email TEXT,
            age INTEGER,
            date_of_birth TEXT,
            blood_group TEXT,
            emergency_contact TEXT,
            allergies TEXT DEFAULT 'None Recorded',
            chronic_conditions TEXT DEFAULT 'None Recorded',
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS consultation_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            consultation_ref TEXT NOT NULL UNIQUE,
            patient_id TEXT NOT NULL,
            visit_date TEXT NOT NULL,
            department TEXT NOT NULL,
            doctor_id TEXT NOT NULL,
            doctor_name TEXT NOT NULL,
            chief_complaint TEXT,
            symptoms TEXT,
            diagnosis TEXT NOT NULL,
            clinical_notes TEXT,
            follow_up_date TEXT,
            follow_up_notes TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS prescriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prescription_ref TEXT NOT NULL UNIQUE,
            patient_id TEXT NOT NULL,
            consultation_id INTEGER,
            doctor_id TEXT NOT NULL,
            doctor_name TEXT NOT NULL,
            department TEXT NOT NULL,
            notes TEXT,
            status TEXT NOT NULL DEFAULT 'Approved' CHECK (status IN ('Approved', 'Partially Dispensed', 'Dispensed', 'Cancelled')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id),
            FOREIGN KEY (consultation_id) REFERENCES consultation_records(id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS prescription_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prescription_id INTEGER NOT NULL,
            medicine_id TEXT,
            medicine_name TEXT NOT NULL,
            dosage TEXT NOT NULL DEFAULT '1 tab',
            frequency TEXT NOT NULL DEFAULT 'Twice Daily',
            duration_days INTEGER NOT NULL DEFAULT 5,
            quantity INTEGER NOT NULL DEFAULT 10,
            dispensed_qty INTEGER NOT NULL DEFAULT 0,
            instructions TEXT,
            FOREIGN KEY (prescription_id) REFERENCES prescriptions(id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS medical_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_ref TEXT NOT NULL UNIQUE,
            patient_id TEXT NOT NULL,
            consultation_id INTEGER,
            report_type TEXT NOT NULL DEFAULT 'Consultation Summary',
            title TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            stored_filename TEXT NOT NULL,
            uploaded_by_uid TEXT NOT NULL,
            is_released INTEGER NOT NULL DEFAULT 1 CHECK (is_released IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_consult_patient ON consultation_records(patient_id, visit_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_rx_patient ON prescriptions(patient_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_rep_patient ON medical_reports(patient_id)")
    conn.commit()


def search_patients_for_records(conn: sqlite3.Connection, q: str = "", limit: int = 30) -> list:
    like = f"%{(q or '').strip()}%"
    where = "WHERE (p.patient_id LIKE ? OR p.patient_name LIKE ? OR p.department LIKE ?)" if q.strip() else ""
    params = [like, like, like] if q.strip() else []
    rows = conn.execute(
        f"""
        SELECT p.patient_id, p.patient_name, p.department, p.doctor_id, p.doctor_name,
               p.data_source, pr.contact_phone, pr.age, pr.blood_group, pr.allergies
        FROM patients p
        LEFT JOIN patient_medical_profiles pr ON pr.patient_id = p.patient_id
        {where}
        ORDER BY p.id DESC
        LIMIT ?
        """,
        params + [limit],
    ).fetchall()
    return [dict(r) for r in rows]


def get_full_medical_history(conn: sqlite3.Connection, patient_id: str, include_unreleased_labs: bool = True) -> dict:
    """Assemble full patient demographics, medical profile, chronological visits, appointments, consultations, Rx & reports."""
    pat = conn.execute("SELECT * FROM patients WHERE UPPER(patient_id) = UPPER(?)", (patient_id.strip(),)).fetchone()
    if not pat:
        return None
    pid = pat["patient_id"]

    profile = conn.execute("SELECT * FROM patient_medical_profiles WHERE patient_id = ?", (pid,)).fetchone()
    acct = conn.execute(
        "SELECT unique_id, consent_given, consent_timestamp, is_registered FROM user_accounts WHERE unique_id = ?",
        (pid,),
    ).fetchone()

    visits = [dict(r) for r in conn.execute(
        "SELECT * FROM opd_visits WHERE patient_id = ? ORDER BY visit_date DESC, id DESC",
        (pid,),
    ).fetchall()]

    appointments = [dict(r) for r in conn.execute(
        "SELECT * FROM appointments WHERE patient_id = ? ORDER BY appointment_date DESC, appointment_time DESC",
        (pid,),
    ).fetchall()]

    consultations = [dict(r) for r in conn.execute(
        "SELECT * FROM consultation_records WHERE patient_id = ? ORDER BY visit_date DESC, id DESC",
        (pid,),
    ).fetchall()]

    rx_rows = conn.execute(
        "SELECT * FROM prescriptions WHERE patient_id = ? ORDER BY id DESC",
        (pid,),
    ).fetchall()
    prescriptions = []
    for rx in rx_rows:
        item_dict = dict(rx)
        item_dict["items"] = [dict(it) for it in conn.execute(
            "SELECT * FROM prescription_items WHERE prescription_id = ?",
            (rx["id"],),
        ).fetchall()]
        prescriptions.append(item_dict)

    med_reports = [dict(r) for r in conn.execute(
        "SELECT * FROM medical_reports WHERE patient_id = ? AND (? = 1 OR is_released = 1) ORDER BY id DESC",
        (pid, 1 if include_unreleased_labs else 0),
    ).fetchall()]

    # Include Laboratory Requests if lab_requests table exists (Phase 6 integration)
    lab_requests = []
    if table_exists(conn, "lab_requests"):
        lab_sql = "SELECT * FROM lab_requests WHERE patient_id = ?"
        if not include_unreleased_labs:
            lab_sql += " AND status = 'Report Released'"
        lab_sql += " ORDER BY id DESC"
        lab_requests = [dict(r) for r in conn.execute(lab_sql, (pid,)).fetchall()]

    return {
        "patient": dict(pat),
        "profile": dict(profile) if profile else {
            "patient_id": pid,
            "contact_phone": None,
            "email": None,
            "age": None,
            "date_of_birth": None,
            "blood_group": None,
            "emergency_contact": None,
            "allergies": "None Recorded",
            "chronic_conditions": "None Recorded",
        },
        "consent": dict(acct) if acct else {"consent_given": 1, "consent_timestamp": None},
        "visits": visits,
        "appointments": appointments,
        "consultations": consultations,
        "prescriptions": prescriptions,
        "medical_reports": med_reports,
        "lab_requests": lab_requests,
    }


def upsert_medical_profile(conn: sqlite3.Connection, patient_id: str, data: dict, actor_uid: str, actor_role: str):
    pat = conn.execute("SELECT * FROM patients WHERE UPPER(patient_id) = UPPER(?)", (patient_id,)).fetchone()
    if not pat:
        return None, ("Patient not found.", 404)
    pid = pat["patient_id"]

    if "patient_name" in data and (data["patient_name"] or "").strip():
        new_name = data["patient_name"].strip()
        conn.execute("UPDATE patients SET patient_name = ? WHERE patient_id = ?", (new_name, pid))
        conn.execute("UPDATE user_accounts SET display_name = ? WHERE unique_id = ?", (new_name, pid))

    age_val = data.get("age")
    age_int = int(age_val) if (age_val is not None and str(age_val).strip() != "") else None

    conn.execute(
        """
        INSERT INTO patient_medical_profiles (
            patient_id, contact_phone, email, age, date_of_birth, blood_group,
            emergency_contact, allergies, chronic_conditions, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(patient_id) DO UPDATE SET
            contact_phone = COALESCE(excluded.contact_phone, patient_medical_profiles.contact_phone),
            email = COALESCE(excluded.email, patient_medical_profiles.email),
            age = COALESCE(excluded.age, patient_medical_profiles.age),
            date_of_birth = COALESCE(excluded.date_of_birth, patient_medical_profiles.date_of_birth),
            blood_group = COALESCE(excluded.blood_group, patient_medical_profiles.blood_group),
            emergency_contact = COALESCE(excluded.emergency_contact, patient_medical_profiles.emergency_contact),
            allergies = COALESCE(excluded.allergies, patient_medical_profiles.allergies),
            chronic_conditions = COALESCE(excluded.chronic_conditions, patient_medical_profiles.chronic_conditions),
            updated_at = datetime('now')
        """,
        (
            pid,
            (data.get("contact_phone") or "").strip() or None,
            (data.get("email") or "").strip() or None,
            age_int,
            (data.get("date_of_birth") or "").strip() or None,
            (data.get("blood_group") or "").strip() or None,
            (data.get("emergency_contact") or "").strip() or None,
            (data.get("allergies") or "").strip() or None,
            (data.get("chronic_conditions") or "").strip() or None,
        ),
    )
    record_audit_log(conn, actor_uid, actor_role, "UPDATE_MEDICAL_PROFILE", "patient_medical_profiles", pid)
    conn.commit()
    return get_full_medical_history(conn, pid), None


def add_consultation_with_prescription(conn: sqlite3.Connection, patient_id: str, data: dict, actor_uid: str, actor_role: str):
    pat = conn.execute("SELECT * FROM patients WHERE UPPER(patient_id) = UPPER(?)", (patient_id,)).fetchone()
    if not pat:
        return None, ("Patient not found.", 404)
    pid = pat["patient_id"]

    diagnosis = (data.get("diagnosis") or "").strip()
    if not diagnosis:
        return None, ("Clinical diagnosis is required.", 400)

    doctor_id = (data.get("doctor_id") or pat["doctor_id"] or actor_uid).strip()
    doc = conn.execute("SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,)).fetchone()
    doc_name = doc["doctor_name"] if doc else (pat["doctor_name"] or doctor_id)
    dept = (data.get("department") or (doc["department_name"] if doc else pat["department"])).strip()
    visit_date = (data.get("visit_date") or dt.datetime.now().strftime("%Y-%m-%d")).strip()

    con_ref = f"CON-{visit_date.replace('-', '')}-{uuid.uuid4().hex[:5].upper()}"
    cur = conn.execute(
        """
        INSERT INTO consultation_records (
            consultation_ref, patient_id, visit_date, department, doctor_id, doctor_name,
            chief_complaint, symptoms, diagnosis, clinical_notes, follow_up_date, follow_up_notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            con_ref, pid, visit_date, dept, doctor_id, doc_name,
            (data.get("chief_complaint") or "").strip() or None,
            (data.get("symptoms") or "").strip() or None,
            diagnosis,
            (data.get("clinical_notes") or "").strip() or None,
            (data.get("follow_up_date") or "").strip() or None,
            (data.get("follow_up_notes") or "").strip() or None,
        ),
    )
    consultation_id = cur.lastrowid

    rx_items = data.get("prescription_items") or []
    rx_ref = None
    if isinstance(rx_items, list) and len(rx_items) > 0:
        rx_ref = f"RX-{visit_date.replace('-', '')}-{uuid.uuid4().hex[:5].upper()}"
        rx_cur = conn.execute(
            """
            INSERT INTO prescriptions (
                prescription_ref, patient_id, consultation_id, doctor_id, doctor_name, department, notes, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Approved')
            """,
            (rx_ref, pid, consultation_id, doctor_id, doc_name, dept, (data.get("prescription_notes") or "").strip() or None),
        )
        rx_id = rx_cur.lastrowid
        for it in rx_items:
            m_name = (it.get("medicine_name") or "").strip()
            if not m_name:
                continue
            conn.execute(
                """
                INSERT INTO prescription_items (
                    prescription_id, medicine_id, medicine_name, dosage, frequency, duration_days, quantity, instructions
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rx_id,
                    (it.get("medicine_id") or "").strip() or None,
                    m_name,
                    (it.get("dosage") or "1 tab").strip(),
                    (it.get("frequency") or "Twice Daily").strip(),
                    max(1, int(it.get("duration_days") or 5)),
                    max(1, int(it.get("quantity") or 10)),
                    (it.get("instructions") or "").strip() or None,
                ),
            )

    record_audit_log(
        conn, actor_uid, actor_role, "ADD_CONSULTATION", "consultation_records", con_ref,
        f"patient={pid}, diagnosis={diagnosis}, rx={rx_ref or 'None'}",
    )
    conn.commit()
    return {"consultation_ref": con_ref, "prescription_ref": rx_ref, "history": get_full_medical_history(conn, pid)}, None


def save_uploaded_medical_report(conn: sqlite3.Connection, patient_id: str, file_storage, title: str, report_type: str, actor_uid: str, actor_role: str):
    pat = conn.execute("SELECT patient_id FROM patients WHERE UPPER(patient_id) = UPPER(?)", (patient_id,)).fetchone()
    if not pat:
        return None, ("Patient not found.", 404)
    pid = pat["patient_id"]

    if not file_storage or not file_storage.filename:
        return None, ("Please attach a valid report file.", 400)
    safe_orig = secure_filename(file_storage.filename)
    _, ext = os.path.splitext(safe_orig.lower())
    if ext not in ALLOWED_REPORT_EXTS:
        return None, (f"Unsupported file extension '{ext}'. Allowed: {', '.join(sorted(ALLOWED_REPORT_EXTS))}", 400)

    raw_bytes = file_storage.read()
    if not raw_bytes:
        return None, ("Uploaded report file is empty.", 400)

    stored_name = f"{pid}_{uuid.uuid4().hex[:10]}{ext}"
    try:
        stored_ref = save_report_bytes(
            "medical_reports",
            stored_name,
            raw_bytes,
            getattr(file_storage, "mimetype", None),
        )
    except (StorageConfigurationError, StorageBackendError) as exc:
        return None, (str(exc), 503)

    rep_ref = f"REP-{dt.datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:5].upper()}"
    conn.execute(
        """
        INSERT INTO medical_reports (
            report_ref, patient_id, report_type, title, original_filename, stored_filename, uploaded_by_uid, is_released
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        """,
        (rep_ref, pid, (report_type or "Consultation Summary").strip(), (title or safe_orig).strip(), safe_orig, stored_ref, actor_uid),
    )
    record_audit_log(conn, actor_uid, actor_role, "UPLOAD_MEDICAL_REPORT", "medical_reports", rep_ref, f"patient={pid}")
    conn.commit()
    return dict(conn.execute("SELECT * FROM medical_reports WHERE report_ref = ?", (rep_ref,)).fetchone()), None
