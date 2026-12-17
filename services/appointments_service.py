"""Online Appointment Booking, Status Transitions, Double-Booking Guard & Check-In Bridge."""

import datetime as dt
import re
import sqlite3
from services.auth_service import generate_unique_patient_id, record_audit_log
from services.queue_service import (
    check_duplicate_active_queue,
    compute_elapsed_mins,
    current_hhmm,
    generate_token_number,
    recalculate_doctor_queue,
    sync_doctor_status_from_queue,
)
from services.schedule_service import get_available_dates_and_slots
from services.treatments_service import resolve_treatment

VALID_APPOINTMENT_STATUSES = (
    "Scheduled",
    "Confirmed",
    "Checked In",
    "In Consultation",
    "Completed",
    "Cancelled",
    "No Show",
)


def ensure_appointments_table(conn: sqlite3.Connection):
    """Idempotently create appointments table with unique active slot constraint."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS appointments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_ref TEXT NOT NULL UNIQUE,
            patient_id TEXT NOT NULL,
            patient_name TEXT NOT NULL,
            department TEXT NOT NULL,
            doctor_id TEXT NOT NULL,
            doctor_name TEXT NOT NULL,
            treatment_id TEXT,
            treatment_name TEXT,
            appointment_date TEXT NOT NULL,
            appointment_time TEXT NOT NULL,
            visit_type TEXT NOT NULL DEFAULT 'Consultation' CHECK (visit_type IN ('Consultation', 'Follow-up', 'Treatment', 'Checkup')),
            reason TEXT,
            status TEXT NOT NULL DEFAULT 'Scheduled' CHECK (
                status IN ('Scheduled', 'Confirmed', 'Checked In', 'In Consultation', 'Completed', 'Cancelled', 'No Show')
            ),
            queue_id INTEGER,
            token_number TEXT,
            created_by_uid TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (doctor_id) REFERENCES doctors(doctor_id)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_appt_date_dept ON appointments(appointment_date, department)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_appt_patient ON appointments(patient_id, appointment_date)")
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_appt_doctor_slot_unique
        ON appointments(doctor_id, appointment_date, appointment_time)
        WHERE status NOT IN ('Cancelled', 'No Show')
        """
    )
    conn.commit()


def _next_booking_ref(conn: sqlite3.Connection, date_str: str) -> str:
    compact = date_str.replace("-", "")
    rows = conn.execute("SELECT booking_ref FROM appointments WHERE booking_ref LIKE ?", (f"APT-{compact}-%",)).fetchall()
    max_seq = 0
    for r in rows:
        m = re.search(r"-(\d+)$", r["booking_ref"])
        if m:
            max_seq = max(max_seq, int(m.group(1)))
    return f"APT-{compact}-{max_seq + 1:03d}"


def book_appointment(conn: sqlite3.Connection, data: dict, actor_uid: str, actor_role: str):
    """Create a non-overlapping OPD appointment respecting doctor schedule, capacity, and double-booking."""
    dept = (data.get("department") or "").strip()
    doctor_id = (data.get("doctor_id") or "").strip()
    appt_date = (data.get("appointment_date") or "").strip()
    appt_time = (data.get("appointment_time") or "").strip()[:5]
    visit_type = (data.get("visit_type") or "Consultation").strip()
    if visit_type not in ("Consultation", "Follow-up", "Treatment", "Checkup"):
        visit_type = "Consultation"
    reason = (data.get("reason") or "").strip() or None

    if not dept or not doctor_id or not appt_date or not appt_time:
        return None, ("Department, doctor, date, and time slot are required.", 400)

    doc = conn.execute("SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,)).fetchone()
    if not doc:
        return None, ("Selected doctor not found.", 404)

    # Determine patient identity with strict role enforcement
    if actor_role == "patient":
        patient_id = actor_uid
        p_row = conn.execute("SELECT patient_name FROM patients WHERE patient_id = ?", (patient_id,)).fetchone()
        ua_row = conn.execute("SELECT display_name FROM user_accounts WHERE unique_id = ?", (patient_id,)).fetchone()
        patient_name = (p_row["patient_name"] if p_row else None) or (ua_row["display_name"] if ua_row else patient_id)
    else:
        patient_id = (data.get("patient_id") or "").strip()
        patient_name = (data.get("patient_name") or "").strip()
        if not patient_id:
            if not patient_name:
                return None, ("Patient Unique ID or Patient Name is required.", 400)
            patient_id = generate_unique_patient_id(conn)
            conn.execute(
                """
                INSERT INTO patients (patient_id, patient_name, department, doctor_id, doctor_name, registration_type, payment_type, data_source)
                VALUES (?, ?, ?, ?, ?, 'Online', 'Cash', 'live_entry')
                """,
                (patient_id, patient_name, dept, doc["doctor_id"], doc["doctor_name"]),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO user_accounts (unique_id, role, display_name, department, doctor_id, issued_by_doctor_id, is_registered)
                VALUES (?, 'patient', ?, ?, ?, ?, 0)
                """,
                (patient_id, patient_name, dept, doc["doctor_id"], actor_uid),
            )
        else:
            p_row = conn.execute("SELECT patient_name FROM patients WHERE UPPER(patient_id) = UPPER(?)", (patient_id,)).fetchone()
            if p_row:
                patient_name = patient_name or p_row["patient_name"]
            else:
                if not patient_name:
                    patient_name = f"OPD Patient {patient_id}"
                conn.execute(
                    """
                    INSERT INTO patients (patient_id, patient_name, department, doctor_id, doctor_name, registration_type, payment_type, data_source)
                    VALUES (?, ?, ?, ?, ?, 'Online', 'Cash', 'live_entry')
                    """,
                    (patient_id, patient_name, dept, doc["doctor_id"], doc["doctor_name"]),
                )

    # Validate slot availability against Doctor Schedule & double-booking
    slot_info = get_available_dates_and_slots(conn, doc["doctor_id"], date_str=appt_date, days_ahead=14)
    if slot_info.get("unavailable_reason"):
        return None, (f"Doctor unavailable on {appt_date}: {slot_info['unavailable_reason']}.", 409)

    valid_slots = {s["time"]: s for s in slot_info.get("slots", [])}
    if appt_time not in valid_slots:
        return None, (f"Time {appt_time} is outside Dr. {doc['doctor_name']}'s schedule or falls inside a break.", 400)
    if not valid_slots[appt_time]["available"]:
        return None, (f"Double-booking prevented: {appt_date} at {appt_time} is already {valid_slots[appt_time]['status']}.", 409)

    pat_dup = conn.execute(
        """
        SELECT booking_ref FROM appointments
        WHERE patient_id = ? AND appointment_date = ? AND appointment_time = ? AND status NOT IN ('Cancelled', 'No Show')
        """,
        (patient_id, appt_date, appt_time),
    ).fetchone()
    if pat_dup:
        return None, (f"You already have an appointment ({pat_dup['booking_ref']}) at {appt_date} {appt_time}.", 409)

    resolved_t = resolve_treatment(conn, data.get("treatment_id"), data.get("treatment_name"))
    booking_ref = _next_booking_ref(conn, appt_date)
    initial_status = "Confirmed" if (actor_role != "patient" and data.get("auto_confirm", True)) else "Scheduled"

    conn.execute(
        """
        INSERT INTO appointments (
            booking_ref, patient_id, patient_name, department, doctor_id, doctor_name,
            treatment_id, treatment_name, appointment_date, appointment_time,
            visit_type, reason, status, created_by_uid
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            booking_ref, patient_id, patient_name, dept, doc["doctor_id"], doc["doctor_name"],
            resolved_t["treatment_id"], resolved_t["treatment_name"], appt_date, appt_time,
            visit_type, reason, initial_status, actor_uid,
        ),
    )
    record_audit_log(
        conn, actor_uid, actor_role, "BOOK_APPOINTMENT", "appointments", booking_ref,
        f"{patient_id} -> {doc['doctor_id']} on {appt_date} {appt_time} ({initial_status})",
    )
    conn.commit()
    row = conn.execute("SELECT * FROM appointments WHERE booking_ref = ?", (booking_ref,)).fetchone()
    return dict(row), None


def list_appointments(conn: sqlite3.Connection, actor_uid: str, actor_role: str, filters: dict) -> list:
    where = []
    params = []
    if actor_role == "patient":
        where.append("a.patient_id = ?")
        params.append(actor_uid)
    else:
        if filters.get("patient_id"):
            where.append("a.patient_id = ?")
            params.append(filters["patient_id"])

    if filters.get("date"):
        where.append("a.appointment_date = ?")
        params.append(filters["date"])
    if filters.get("department"):
        where.append("a.department = ?")
        params.append(filters["department"])
    if filters.get("doctor_id"):
        where.append("a.doctor_id = ?")
        params.append(filters["doctor_id"])
    if filters.get("status"):
        where.append("a.status = ?")
        params.append(filters["status"])
    if filters.get("q"):
        like = f"%{filters['q'].strip()}%"
        where.append("(a.booking_ref LIKE ? OR a.patient_id LIKE ? OR a.patient_name LIKE ? OR a.doctor_name LIKE ? OR COALESCE(a.treatment_name,'') LIKE ?)")
        params.extend([like, like, like, like, like])

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    rows = conn.execute(
        f"""
        SELECT a.*, d.specialization, d.status AS doctor_live_status
        FROM appointments a
        LEFT JOIN doctors d ON d.doctor_id = a.doctor_id
        {where_sql}
        ORDER BY a.appointment_date DESC, a.appointment_time ASC, a.id DESC
        LIMIT 120
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def reschedule_appointment(conn: sqlite3.Connection, appt_id: int, new_date: str, new_time: str, actor_uid: str, actor_role: str):
    row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
    if not row:
        return None, ("Appointment not found.", 404)
    if actor_role == "patient" and row["patient_id"] != actor_uid:
        return None, ("Access denied. You can only reschedule your own appointments.", 403)
    if row["status"] in ("Checked In", "In Consultation", "Completed", "Cancelled"):
        return None, (f"Cannot reschedule an appointment that is already {row['status']}.", 400)

    new_time = (new_time or "").strip()[:5]
    slot_info = get_available_dates_and_slots(conn, row["doctor_id"], date_str=new_date, days_ahead=14)
    if slot_info.get("unavailable_reason"):
        return None, (f"Doctor unavailable on {new_date}: {slot_info['unavailable_reason']}.", 409)
    valid_slots = {s["time"]: s for s in slot_info.get("slots", [])}
    if new_time not in valid_slots or not valid_slots[new_time]["available"]:
        return None, (f"Requested slot {new_date} {new_time} is unavailable or already booked.", 409)

    conn.execute(
        """
        UPDATE appointments
        SET appointment_date = ?, appointment_time = ?, status = 'Scheduled', updated_at = datetime('now')
        WHERE id = ?
        """,
        (new_date, new_time, appt_id),
    )
    record_audit_log(
        conn, actor_uid, actor_role, "RESCHEDULE_APPOINTMENT", "appointments", row["booking_ref"],
        f"{row['appointment_date']} {row['appointment_time']} -> {new_date} {new_time}",
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()), None


def update_appointment_status(conn: sqlite3.Connection, appt_id: int, new_status: str, actor_uid: str, actor_role: str):
    row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
    if not row:
        return None, ("Appointment not found.", 404)
    if new_status not in VALID_APPOINTMENT_STATUSES:
        return None, (f"Invalid appointment status '{new_status}'.", 400)

    if actor_role == "patient":
        if row["patient_id"] != actor_uid:
            return None, ("Access denied.", 403)
        if new_status != "Cancelled":
            return None, ("Patients can only cancel their own appointments.", 403)

    if new_status == "Checked In":
        return checkin_confirmed_appointment(conn, appt_id, actor_uid, actor_role)

    conn.execute(
        "UPDATE appointments SET status = ?, updated_at = datetime('now') WHERE id = ?",
        (new_status, appt_id),
    )
    if row["queue_id"] and new_status in ("In Consultation", "Completed", "Cancelled"):
        q_st = new_status
        now_str = current_hhmm()
        if q_st == "Completed":
            from services.queue_service import discharge_patient_record

            discharge_patient_record(conn, queue_id=row["queue_id"])
        else:
            conn.execute(
                "UPDATE opd_queue SET status = ?, updated_at = datetime('now') WHERE id = ?",
                (q_st, row["queue_id"]),
            )
            sync_doctor_status_from_queue(conn, row["doctor_id"])
            recalculate_doctor_queue(conn, row["doctor_id"])

    record_audit_log(conn, actor_uid, actor_role, "UPDATE_APPOINTMENT_STATUS", "appointments", row["booking_ref"], f"status={new_status}")
    conn.commit()
    return dict(conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()), None


def checkin_confirmed_appointment(conn: sqlite3.Connection, appt_id: int, actor_uid: str, actor_role: str):
    """Integrate a Confirmed/Scheduled appointment straight into existing opd_visits & opd_queue."""
    row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
    if not row:
        return None, ("Appointment not found.", 404)
    if row["status"] in ("Cancelled", "No Show", "Completed"):
        return None, (f"Cannot check in appointment with status '{row['status']}'.", 400)
    if row["queue_id"]:
        return dict(row), None

    doc = conn.execute("SELECT * FROM doctors WHERE doctor_id = ?", (row["doctor_id"],)).fetchone()
    if not doc:
        return None, ("Assigned doctor not found.", 404)

    now = dt.datetime.now()
    visit_date = now.strftime("%Y-%m-%d")
    dup = check_duplicate_active_queue(conn, row["patient_id"], visit_date)
    if dup:
        return None, (f"Patient {row['patient_id']} is already active in queue ({dup['token_number']}).", 409)

    arrival_time = now.strftime("%H:%M")
    arr_hour = now.hour
    shift = "Morning" if arr_hour < 12 else ("Afternoon" if arr_hour < 17 else "Evening")
    session_num = 1 if shift == "Morning" else (2 if shift == "Afternoon" else 3)
    is_peak = "Yes" if (9 <= arr_hour <= 11 or 17 <= arr_hour <= 19) else "No"
    day_name = now.strftime("%A")
    ahead = conn.execute(
        "SELECT COUNT(*) FROM opd_queue WHERE doctor_id = ? AND status IN ('Waiting', 'In Consultation')",
        (doc["doctor_id"],),
    ).fetchone()[0]
    token_number = generate_token_number(conn, row["department"], visit_date)

    conn.execute(
        """
        INSERT INTO opd_visits (
            patient_id, visit_date, day_of_week, department, doctor_id, doctor_name,
            registration_type, payment_type, appointment_time, checkin_time,
            is_peak_hour, shift, session_number, patients_ahead, doctor_status,
            doctor_availability, emergency_cases, treatment_id, treatment_name,
            queue_status, patient_status, data_source
        ) VALUES (?, ?, ?, ?, ?, ?, 'Online', 'Cash', ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'Waiting', 'Active', 'live_entry')
        """,
        (
            row["patient_id"], visit_date, day_name, row["department"], doc["doctor_id"], doc["doctor_name"],
            row["appointment_time"], f"{arrival_time}:00", is_peak, shift, session_num, ahead,
            doc["status"], doc["is_available"], row["treatment_id"], row["treatment_name"],
        ),
    )
    cur = conn.execute(
        """
        INSERT INTO opd_queue (
            token_number, patient_id, patient_name, visit_date, department, doctor_id, doctor_name,
            appointment_time, arrival_time, priority_level, is_emergency, patients_ahead, doctor_status,
            doctor_availability, emergency_cases, expected_consult_mins, treatment_id, treatment_name,
            status, is_synthetic
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Normal', 0, ?, ?, ?, 0, ?, ?, ?, 'Waiting', 0)
        """,
        (
            token_number, row["patient_id"], row["patient_name"], visit_date, row["department"],
            doc["doctor_id"], doc["doctor_name"], row["appointment_time"], arrival_time, ahead,
            doc["status"], doc["is_available"], doc["avg_consult_mins"], row["treatment_id"], row["treatment_name"],
        ),
    )
    queue_id = cur.lastrowid
    recalculate_doctor_queue(conn, doc["doctor_id"])

    conn.execute(
        """
        UPDATE appointments
        SET status = 'Checked In', queue_id = ?, token_number = ?, updated_at = datetime('now')
        WHERE id = ?
        """,
        (queue_id, token_number, appt_id),
    )
    record_audit_log(
        conn, actor_uid, actor_role, "CHECKIN_APPOINTMENT", "appointments", row["booking_ref"],
        f"Token {token_number} created in queue ({row['patient_id']})",
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()), None
