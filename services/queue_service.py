"""Smart Patient Queue Management, Priority Ordering, and Wait Estimation Engine."""

import datetime as dt
import sqlite3

PRIORITY_RANK = {
    "Critical": 1,
    "High": 2,
    "Moderate": 3,
    "Normal": 4,
}

PRIORITY_MULTIPLIER = {
    "Critical": 0.60,
    "High": 0.85,
    "Moderate": 1.00,
    "Normal": 1.05,
}

VALID_PRIORITIES = tuple(PRIORITY_RANK.keys())
VALID_QUEUE_STATUSES = ("Waiting", "In Consultation", "Completed", "Cancelled")
VALID_DOCTOR_STATUSES = ("Available", "Busy", "On Break", "On Leave", "Off Duty")


def parse_hhmm_to_mins(t_str: str) -> int:
    parts = [int(x) for x in str(t_str).strip().split(":")]
    return parts[0] * 60 + parts[1]


def mins_to_hhmm(mins: float) -> str:
    total = int(round(mins)) % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


def current_hhmm() -> str:
    return dt.datetime.now().strftime("%H:%M")


def compute_elapsed_mins(start_hhmm: str, end_hhmm: str) -> float:
    """Return non-negative minutes elapsed between start_hhmm and end_hhmm (handles midnight rollover)."""
    try:
        s = parse_hhmm_to_mins(start_hhmm)
        e = parse_hhmm_to_mins(end_hhmm)
        diff = e - s
        if diff < -720:
            diff += 24 * 60
        return float(max(0, diff))
    except Exception:
        return 0.0


def generate_token_number(conn: sqlite3.Connection, department: str, visit_date: str) -> str:
    """Generate sequential daily department token (e.g., OPD-CARD-001)."""
    row = conn.execute("SELECT code FROM departments WHERE name = ?", (department,)).fetchone()
    code = row["code"] if row else department[:4].upper()
    count = conn.execute(
        "SELECT COUNT(*) FROM opd_queue WHERE department = ? AND visit_date = ?",
        (department, visit_date),
    ).fetchone()[0]
    return f"OPD-{code}-{count + 1:03d}"


def ensure_schema_upgrades(conn: sqlite3.Connection):
    """Idempotently upgrade an existing SQLite DB to support Smart Queue Management."""
    # Check doctors columns
    doc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(doctors)").fetchall()}
    if "estimated_available_time" not in doc_cols:
        conn.execute("ALTER TABLE doctors ADD COLUMN estimated_available_time TEXT")

    # Check patients columns
    pat_cols = {r["name"] for r in conn.execute("PRAGMA table_info(patients)").fetchall()}
    if "patient_name" not in pat_cols:
        conn.execute("ALTER TABLE patients ADD COLUMN patient_name TEXT NOT NULL DEFAULT 'Walk-in Patient'")

    # Check opd_visits columns
    visit_cols = {r["name"] for r in conn.execute("PRAGMA table_info(opd_visits)").fetchall()}
    if "patient_status" not in visit_cols:
        conn.execute("ALTER TABLE opd_visits ADD COLUMN patient_status TEXT NOT NULL DEFAULT 'Discharged'")
        conn.execute(
            """
            UPDATE opd_visits
            SET patient_status = CASE
                WHEN queue_status IN ('Waiting', 'In Consultation') THEN 'Active'
                WHEN queue_status = 'Cancelled' THEN 'Cancelled'
                ELSE 'Discharged'
            END
            """
        )

    # Check opd_queue columns
    q_cols = {r["name"] for r in conn.execute("PRAGMA table_info(opd_queue)").fetchall()}
    add_q_cols = [
        ("token_number", "TEXT NOT NULL DEFAULT 'OPD-000'"),
        ("patient_name", "TEXT NOT NULL DEFAULT 'Walk-in Patient'"),
        ("consultation_start_time", "TEXT"),
        ("completed_time", "TEXT"),
        ("priority_level", "TEXT NOT NULL DEFAULT 'Normal'"),
        ("is_emergency", "INTEGER NOT NULL DEFAULT 0"),
        ("actual_wait_mins", "REAL"),
        ("delay_alert", "INTEGER NOT NULL DEFAULT 0"),
        ("delay_reason", "TEXT"),
        ("receptionist_notified", "INTEGER NOT NULL DEFAULT 0"),
        ("updated_at", "TEXT NOT NULL DEFAULT ''"),
    ]
    for cname, cdef in add_q_cols:
        if cname not in q_cols:
            conn.execute(f"ALTER TABLE opd_queue ADD COLUMN {cname} {cdef}")

    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_queue_active_unique
        ON opd_queue(patient_id, visit_date)
        WHERE status IN ('Waiting', 'In Consultation')
        """
    )
    from services.auth_service import ensure_auth_tables_and_seed
    from services.treatments_service import ensure_treatments_and_ophthalmology
    from services.schedule_service import ensure_schedule_tables
    from services.appointments_service import ensure_appointments_table
    from services.medical_records_service import ensure_medical_history_tables
    from services.billing_service import ensure_billing_tables
    from services.pharmacy_service import ensure_pharmacy_tables
    from services.lab_service import ensure_lab_tables

    ensure_auth_tables_and_seed(conn)
    ensure_treatments_and_ophthalmology(conn)
    ensure_schedule_tables(conn)
    ensure_appointments_table(conn)
    ensure_medical_history_tables(conn)
    ensure_billing_tables(conn)
    ensure_pharmacy_tables(conn)
    ensure_lab_tables(conn)
    conn.commit()


def check_duplicate_active_queue(conn: sqlite3.Connection, patient_id: str, visit_date: str):
    """Return existing active queue row if patient is already Waiting or In Consultation today."""
    return conn.execute(
        """
        SELECT id, token_number, status, department
        FROM opd_queue
        WHERE patient_id = ? AND visit_date = ? AND status IN ('Waiting', 'In Consultation')
        """,
        (patient_id, visit_date),
    ).fetchone()


def _derive_delay_reason(
    doc_status: str,
    doc_available: int,
    patients_ahead: int,
    emergency_ahead: int,
    expected_consult: float,
    priority_level: str,
) -> str:
    if not doc_available or doc_status in ("On Leave", "Off Duty"):
        return f"Assigned doctor is {doc_status} — reassignment recommended"
    if doc_status == "On Break":
        return "Assigned doctor currently On Break"
    if emergency_ahead > 0 and priority_level not in ("Critical",):
        return f"{emergency_ahead} emergency/higher-priority case(s) prioritized ahead"
    if patients_ahead >= 3:
        return f"High queue backlog ({patients_ahead} patients ahead)"
    if expected_consult >= 20:
        return "Extended consultation duration in current queue"
    return "Cumulative OPD arrival & consultation delay (>60 min)"


def recalculate_doctor_queue(conn: sqlite3.Connection, doctor_id: str, now_hhmm: str = None):
    """Recalculate patients_ahead, estimated_wait_mins, actual_wait_mins, delay alerts,
    and doctor estimated availability time for a single doctor."""
    if now_hhmm is None:
        now_hhmm = current_hhmm()
    now_mins = parse_hhmm_to_mins(now_hhmm)

    doc = conn.execute("SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,)).fetchone()
    if not doc:
        return

    doc_status = doc["status"]
    doc_avail = int(doc["is_available"])
    avg_consult = float(doc["avg_consult_mins"] or 16.0)

    active_rows = conn.execute(
        """
        SELECT * FROM opd_queue
        WHERE doctor_id = ? AND status IN ('In Consultation', 'Waiting')
        """,
        (doctor_id,),
    ).fetchall()

    # Separate In Consultation vs Waiting
    in_consult = [r for r in active_rows if r["status"] == "In Consultation"]
    waiting = [r for r in active_rows if r["status"] == "Waiting"]

    # Sort Waiting strictly by emergency flag -> clinical priority -> arrival time -> id
    # IMPORTANT: Never auto-promote priority based on wait time!
    waiting.sort(
        key=lambda r: (
            0 if int(r["is_emergency"] or 0) == 1 else 1,
            PRIORITY_RANK.get(r["priority_level"] or "Normal", 4),
            parse_hhmm_to_mins(r["arrival_time"]),
            r["id"],
        )
    )

    # Compute remaining time for current consultation & doctor's estimated availability time
    remaining_consult = 0.0
    if in_consult:
        cur = in_consult[0]
        start_str = cur["consultation_start_time"] or now_hhmm
        elapsed_consult = compute_elapsed_mins(start_str, now_hhmm)
        cur_dur = float(cur["expected_consult_mins"] or avg_consult)
        remaining_consult = max(3.0, round(cur_dur - elapsed_consult, 1))
        est_avail_time = mins_to_hhmm(now_mins + remaining_consult)

        # Update actual wait for the patient currently in consultation
        actual_w = compute_elapsed_mins(cur["arrival_time"], start_str)
        conn.execute(
            """
            UPDATE opd_queue
            SET patients_ahead = 0,
                actual_wait_mins = ?,
                estimated_wait_mins = 0,
                wait_category = 'Low',
                doctor_status = ?,
                doctor_availability = ?,
                delay_alert = ?,
                delay_reason = ?,
                updated_at = datetime('now')
            WHERE id = ?
            """,
            (
                round(actual_w, 1),
                doc_status,
                doc_avail,
                1 if actual_w > 60 else 0,
                "Waited >60 min prior to consultation start" if actual_w > 60 else None,
                cur["id"],
            ),
        )
    elif not doc_avail or doc_status in ("On Leave", "Off Duty"):
        est_avail_time = f"Unavailable ({doc_status})"
    elif doc_status == "On Break":
        est_avail_time = mins_to_hhmm(now_mins + 15)
    elif doc_status == "Busy":
        remaining_consult = round(avg_consult * 0.5, 1)
        est_avail_time = mins_to_hhmm(now_mins + remaining_consult)
    else:
        est_avail_time = "Now"

    conn.execute(
        "UPDATE doctors SET estimated_available_time = ?, updated_at = datetime('now') WHERE doctor_id = ?",
        (est_avail_time, doctor_id),
    )

    # Walk through waiting list in priority order and compute cumulative predicted wait
    cumulative_queue_mins = remaining_consult
    status_penalty = 0.0
    if not doc_avail or doc_status in ("On Leave", "Off Duty"):
        status_penalty = 45.0
    elif doc_status == "On Break":
        status_penalty = 15.0

    emergency_count_ahead = sum(1 for r in in_consult if int(r["is_emergency"] or 0) == 1)

    for idx, w in enumerate(waiting):
        ahead = idx + len(in_consult)
        prio = w["priority_level"] or "Normal"
        mult = PRIORITY_MULTIPLIER.get(prio, 1.0)
        exp_c = float(w["expected_consult_mins"] or avg_consult)

        # Predicted / Estimated waiting time (distinct from Actual elapsed waiting time)
        if prio == "Critical" and idx == 0 and doc_avail and doc_status not in ("On Leave", "Off Duty"):
            est_wait = round(max(2.0, remaining_consult * 0.5), 1)
        else:
            est_wait = round(max(0.0, (cumulative_queue_mins * mult) + status_penalty), 1)

        actual_wait = round(compute_elapsed_mins(w["arrival_time"], now_hhmm), 1)
        arr_mins = parse_hhmm_to_mins(w["arrival_time"])
        base_clock = max(now_mins, arr_mins)
        est_start = mins_to_hhmm(base_clock + est_wait)

        wait_cat = "High" if est_wait >= 60 else ("Moderate" if est_wait >= 30 else "Low")
        is_delayed = 1 if (actual_wait > 60 or est_wait > 60) else 0

        delay_reason = None
        if is_delayed:
            delay_reason = _derive_delay_reason(
                doc_status, doc_avail, ahead, emergency_count_ahead, exp_c, prio
            )

        # Keep MATLAB engine label if already set by MATLAB, else Smart Queue Engine
        eng = w["prediction_engine"] or "Smart Queue Formula"
        if "MATLAB" not in eng:
            eng = "Smart Queue Formula (Priority + Load)"

        conn.execute(
            """
            UPDATE opd_queue
            SET patients_ahead = ?,
                doctor_status = ?,
                doctor_availability = ?,
                estimated_wait_mins = ?,
                actual_wait_mins = ?,
                estimated_start_time = ?,
                wait_category = ?,
                prediction_engine = ?,
                delay_alert = ?,
                delay_reason = ?,
                receptionist_notified = CASE WHEN ? = 1 THEN 1 ELSE receptionist_notified END,
                updated_at = datetime('now')
            WHERE id = ?
            """,
            (
                ahead,
                doc_status,
                doc_avail,
                est_wait,
                actual_wait,
                est_start,
                wait_cat,
                eng,
                is_delayed,
                delay_reason,
                is_delayed,
                w["id"],
            ),
        )

        cumulative_queue_mins += exp_c
        if int(w["is_emergency"] or 0) == 1 or prio in ("Critical", "High"):
            emergency_count_ahead += 1


def recalculate_all_queues(conn: sqlite3.Connection, now_hhmm: str = None):
    """Recalculate active queues across all doctors."""
    doc_ids = [r["doctor_id"] for r in conn.execute("SELECT doctor_id FROM doctors").fetchall()]
    for did in doc_ids:
        recalculate_doctor_queue(conn, did, now_hhmm=now_hhmm)
    conn.commit()


def sync_doctor_status_from_queue(conn: sqlite3.Connection, doctor_id: str):
    """Auto-sync doctor Available/Busy state when consultations start or finish."""
    doc = conn.execute("SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,)).fetchone()
    if not doc:
        return
    if doc["status"] in ("On Leave", "Off Duty", "On Break"):
        return

    in_consult_count = conn.execute(
        "SELECT COUNT(*) FROM opd_queue WHERE doctor_id = ? AND status = 'In Consultation'",
        (doctor_id,),
    ).fetchone()[0]

    new_status = "Busy" if in_consult_count > 0 else "Available"
    conn.execute(
        "UPDATE doctors SET status = ?, is_available = 1, updated_at = datetime('now') WHERE doctor_id = ?",
        (new_status, doctor_id),
    )


def wait_bucket_label(wait_mins: float) -> str:
    w = float(wait_mins or 0.0)
    if w <= 15:
        return "0-15 min"
    if w <= 30:
        return "16-30 min"
    if w <= 60:
        return "31-60 min"
    return "60+min"


def discharge_patient_record(
    conn: sqlite3.Connection,
    queue_id: int = None,
    patient_id: str = None,
    consult_mins: float = None,
) -> dict:
    """Discharge an active patient consistently across opd_queue, opd_visits, and doctors."""
    now_str = current_hhmm()
    q_row = None

    if queue_id is not None:
        q_row = conn.execute("SELECT * FROM opd_queue WHERE id = ?", (queue_id,)).fetchone()
    elif patient_id:
        q_row = conn.execute(
            """
            SELECT * FROM opd_queue
            WHERE patient_id = ? AND status IN ('Waiting', 'In Consultation')
            ORDER BY id DESC LIMIT 1
            """,
            (patient_id,),
        ).fetchone()
        if not q_row:
            q_row = conn.execute(
                "SELECT * FROM opd_queue WHERE patient_id = ? ORDER BY id DESC LIMIT 1",
                (patient_id,),
            ).fetchone()

    v_row = None
    target_pid = (q_row["patient_id"] if q_row else patient_id)
    if target_pid:
        if q_row:
            v_row = conn.execute(
                "SELECT * FROM opd_visits WHERE patient_id = ? AND visit_date = ? ORDER BY id DESC LIMIT 1",
                (target_pid, q_row["visit_date"]),
            ).fetchone()
        if not v_row:
            v_row = conn.execute(
                "SELECT * FROM opd_visits WHERE patient_id = ? ORDER BY id DESC LIMIT 1",
                (target_pid,),
            ).fetchone()

    if not q_row and not v_row:
        return None

    arr_time = (q_row["arrival_time"] if q_row else v_row["checkin_time"][:5])
    c_start = (q_row["consultation_start_time"] if q_row else None)
    if not c_start:
        c_start = now_str

    actual_wait = round(compute_elapsed_mins(arr_time, c_start), 1)
    if q_row and q_row["actual_wait_mins"] is not None and q_row["status"] == "In Consultation":
        actual_wait = round(float(q_row["actual_wait_mins"]), 1)

    if consult_mins is not None:
        dur = round(max(1.0, float(consult_mins)), 1)
    elif q_row and q_row["consultation_start_time"]:
        elapsed_c = compute_elapsed_mins(q_row["consultation_start_time"], now_str)
        dur = round(max(float(q_row["expected_consult_mins"] or 15.0), elapsed_c), 1)
    else:
        dur = round(float((q_row["expected_consult_mins"] if q_row else v_row["consultation_duration_mins"]) or 15.0), 1)

    w_flag = "Delay Alert" if actual_wait >= 60 else "Normal"
    w_bucket = wait_bucket_label(actual_wait)
    doctor_id = q_row["doctor_id"] if q_row else v_row["doctor_id"]

    if q_row:
        conn.execute(
            """
            UPDATE opd_queue
            SET status = 'Completed',
                consultation_start_time = ?,
                completed_time = ?,
                actual_wait_mins = ?,
                updated_at = datetime('now')
            WHERE id = ?
            """,
            (c_start, now_str, actual_wait, q_row["id"]),
        )

    if v_row:
        conn.execute(
            """
            UPDATE opd_visits
            SET patient_status = 'Discharged',
                queue_status = 'Completed',
                doctor_entry_time = COALESCE(doctor_entry_time, ?),
                exit_time = ?,
                doctor_wait_mins = COALESCE(doctor_wait_mins, ?),
                total_wait_mins = COALESCE(total_wait_mins, ?),
                consultation_duration_mins = COALESCE(consultation_duration_mins, ?),
                wait_flag = ?,
                bottleneck_source = COALESCE(bottleneck_source, 'Doctor Delay'),
                wait_bucket = ?
            WHERE id = ?
            """,
            (f"{c_start}:00", now_str, actual_wait, actual_wait, dur, w_flag, w_bucket, v_row["id"]),
        )

    if doctor_id:
        sync_doctor_status_from_queue(conn, doctor_id)
        recalculate_doctor_queue(conn, doctor_id)

    return {
        "patient_id": target_pid,
        "patient_name": q_row["patient_name"] if q_row else target_pid,
        "token_number": q_row["token_number"] if q_row else None,
        "doctor_id": doctor_id,
        "patient_status": "Discharged",
        "exit_time": now_str,
        "total_wait_mins": actual_wait,
        "consultation_duration_mins": dur,
    }
