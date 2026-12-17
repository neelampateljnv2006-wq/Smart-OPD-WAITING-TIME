"""Initialize the SQLite database from the schema and OPD CSV dataset."""

import csv
import datetime as dt
import os
import sqlite3
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config  # noqa: E402
from services.queue_service import (  # noqa: E402
    generate_token_number,
    recalculate_all_queues,
    sync_doctor_status_from_queue,
)

SHIFT_TO_SESSION = {"Morning": 1, "Afternoon": 2, "Evening": 3}


def parse_time_to_mins(t_str: str) -> int:
    parts = [int(x) for x in t_str.strip().split(":")]
    return parts[0] * 60 + parts[1]


def mins_to_hhmm(mins: float) -> str:
    total = int(round(mins)) % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


def normalize_date(d_str: str) -> str:
    return dt.datetime.strptime(d_str.strip(), "%m/%d/%Y").strftime("%Y-%m-%d")


def build_database(force_reset: bool = False) -> dict:
    if force_reset and os.path.exists(config.DB_PATH):
        os.remove(config.DB_PATH)

    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    with open(config.SCHEMA_PATH, "r", encoding="utf-8") as sf:
        conn.executescript(sf.read())

    # Check if already seeded
    existing = conn.execute("SELECT COUNT(*) FROM opd_visits").fetchone()[0]
    if existing > 0 and not force_reset:
        conn.close()
        return {"status": "already_initialized", "opd_visits": existing}

    # 1. Read CSV
    with open(config.CSV_PATH, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    # 2. Compute per-department and per-doctor averages
    dept_durs = {}
    doc_dept_map = {}
    doc_durs = {}
    for r in rows:
        dept = r["department"].strip()
        doc = r["doctor_name"].strip()
        dur = float(r["consultation_duration_mins"])
        dept_durs.setdefault(dept, []).append(dur)
        doc_dept_map[doc] = dept
        doc_durs.setdefault(doc, []).append(dur)

    # 3. Insert departments
    dept_id_by_name = {}
    for name, code, floor in config.DEPARTMENTS:
        durs = dept_durs.get(name, [16.0])
        avg_c = round(sum(durs) / len(durs), 2)
        conn.execute(
            "INSERT INTO departments (name, code, floor, avg_consult_mins) VALUES (?, ?, ?, ?)",
            (name, code, floor, avg_c),
        )
        dept_id_by_name[name] = conn.execute(
            "SELECT id FROM departments WHERE name = ?", (name,)
        ).fetchone()[0]

    # 4. Insert doctors (canonical DOC-101..DOC-117 sorted deterministically)
    sorted_docs = sorted(doc_dept_map.keys())
    doc_id_by_name = {}
    for idx, doc_name in enumerate(sorted_docs, start=101):
        doc_code = f"DOC-{idx}"
        dept_name = doc_dept_map[doc_name]
        dept_id = dept_id_by_name[dept_name]
        avg_c = round(sum(doc_durs[doc_name]) / len(doc_durs[doc_name]), 2)
        status = "Busy" if idx % 4 == 0 else "Available"
        is_avail = 0 if status == "Off Duty" else 1
        conn.execute(
            """
            INSERT INTO doctors (
                doctor_id, doctor_name, department_id, department_name,
                specialization, status, is_available, max_daily_capacity, avg_consult_mins
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (doc_code, doc_name, dept_id, dept_name, f"{dept_name} Specialist", status, is_avail, 30, avg_c),
        )
        doc_id_by_name[doc_name] = doc_code

    # 5. Derive chronological patients_ahead & doctor_status per (visit_date, doctor_name)
    grouped = {}
    for i, r in enumerate(rows):
        vdate = normalize_date(r["visit_date"])
        key = (vdate, r["doctor_name"].strip())
        grouped.setdefault(key, []).append((parse_time_to_mins(r["checkin_time"]), i, r))

    derived_ahead = [0] * len(rows)
    derived_doc_status = ["Available"] * len(rows)

    for key, items in grouped.items():
        items.sort(key=lambda x: x[0])
        active_intervals = []  # (entry_mins, exit_mins)
        for checkin_m, orig_idx, r in items:
            # Count earlier patients still in queue/consultation at this patient's checkin_time
            ahead = sum(1 for (_, ex_m) in active_intervals if ex_m > checkin_m)
            in_consult = any(en_m <= checkin_m < ex_m for (en_m, ex_m) in active_intervals)
            derived_ahead[orig_idx] = ahead
            derived_doc_status[orig_idx] = "Busy" if in_consult else "Available"
            entry_m = parse_time_to_mins(r["doctor_entry_time"])
            exit_m = parse_time_to_mins(r["exit_time"])
            active_intervals.append((entry_m, exit_m))

    # 6. Insert patients & opd_visits
    for i, r in enumerate(rows):
        pid = r["patient_id"].strip()
        dept = r["department"].strip()
        doc_name = r["doctor_name"].strip()
        doc_id = doc_id_by_name[doc_name]
        vdate = normalize_date(r["visit_date"])
        shift = r["Shift"].strip()
        session_num = SHIFT_TO_SESSION.get(shift, 1)

        conn.execute(
            """
            INSERT INTO patients (patient_id, patient_name, department, doctor_id, doctor_name, registration_type, payment_type, data_source)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'real_csv')
            """,
            (pid, f"Anonymized Patient ({pid})", dept, doc_id, doc_name, r["registration_type"].strip(), r["payment_type"].strip()),
        )

        conn.execute(
            """
            INSERT INTO opd_visits (
                patient_id, visit_date, day_of_week, department, doctor_id, doctor_name,
                registration_type, payment_type, appointment_time, checkin_time, doctor_entry_time, exit_time,
                registration_delay_mins, doctor_wait_mins, total_wait_mins, consultation_duration_mins,
                is_peak_hour, patient_satisfied, shift, session_number, wait_flag, bottleneck_source, wait_bucket,
                patients_ahead, doctor_status, doctor_availability, emergency_cases, patient_status, queue_status, data_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, 'Discharged', 'Completed', 'real_csv')
            """,
            (
                pid,
                vdate,
                r["day_of_week"].strip(),
                dept,
                doc_id,
                doc_name,
                r["registration_type"].strip(),
                r["payment_type"].strip(),
                r["checkin_time"].strip(),
                r["doctor_entry_time"].strip(),
                r["exit_time"].strip(),
                float(r["registration_delay_mins"]),
                float(r["doctor_wait_mins"]),
                float(r["total_wait_mins"]),
                float(r["consultation_duration_mins"]),
                r["is_peak_hour"].strip(),
                r["patient_satisfied"].strip(),
                shift,
                session_num,
                r["Wait_Flag"].strip(),
                r["Bottleneck_Source"].strip(),
                r["Wait_Bucket"].strip(),
                derived_ahead[i],
                derived_doc_status[i],
            ),
        )

    # 7. Seed clearly labeled simulated live queue records for Queue Management demo
    now_dt = dt.datetime.now()
    today_str = now_dt.strftime("%Y-%m-%d")

    def rel_hhmm(mins_ago: int) -> str:
        t = now_dt - dt.timedelta(minutes=mins_ago)
        # Keep same-day HH:MM bounded at 00:00 if tested right after midnight
        if t.date() < now_dt.date():
            return "00:01"
        return t.strftime("%H:%M")

    # (pid, pname, dept, dname, mins_ago_appt, mins_ago_arr, priority, is_emerg, status, exp_c)
    sample_queue = [
        ("Q-SIM-01", "Rajesh Verma (Sim)", "Cardiology", "Dr. Mehta", 20, 12, "Normal", 0, "In Consultation", 18.0),
        ("Q-SIM-02", "Meera Nair (Sim)", "Cardiology", "Dr. Mehta", 75, 72, "High", 1, "Waiting", 18.0),
        ("Q-SIM-03", "Ananya Rao (Sim)", "Cardiology", "Dr. Sharma", 35, 30, "Critical", 1, "Waiting", 16.0),
        ("Q-SIM-04", "Suresh Patel (Sim)", "General Medicine", "Dr. Nair", 80, 68, "Moderate", 0, "Waiting", 17.0),
        ("Q-SIM-05", "Kavita Singh (Sim)", "General Medicine", "Dr. Singh", 25, 18, "Normal", 0, "Waiting", 16.0),
        ("Q-SIM-06", "Vikram Joshi (Sim)", "Neurology", "Dr. Bose", 40, 35, "High", 1, "Waiting", 17.0),
        ("Q-SIM-07", "Pooja Kulkarni (Sim)", "Orthopedics", "Dr. Iyer", 15, 10, "Normal", 0, "Waiting", 16.0),
        ("Q-SIM-08", "Aarav Das (Sim)", "Pediatrics", "Dr. Das", 22, 16, "Moderate", 0, "Waiting", 15.0),
        ("Q-SIM-09", "Neha Kapoor (Sim)", "Dermatology", "Dr. Joshi", 18, 12, "Normal", 0, "Waiting", 14.0),
        ("Q-SIM-10", "Imran Khan (Sim)", "ENT", "Dr. Khan", 30, 24, "Normal", 0, "Waiting", 15.0),
    ]
    for pid, pname, dept, dname, m_appt, m_arr, prio, is_emerg, qstatus, exp_c in sample_queue:
        did = doc_id_by_name[dname]
        token = generate_token_number(conn, dept, today_str)
        appt = rel_hhmm(m_appt)
        arr = rel_hhmm(m_arr)
        c_start = rel_hhmm(max(1, m_arr - 8)) if qstatus == "In Consultation" else None
        conn.execute(
            """
            INSERT INTO opd_queue (
                token_number, patient_id, patient_name, visit_date, department, doctor_id, doctor_name,
                appointment_time, arrival_time, consultation_start_time, priority_level, is_emergency,
                emergency_cases, expected_consult_mins, prediction_engine, status, is_synthetic
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Smart Queue Formula (Priority + Load)', ?, 1)
            """,
            (token, pid, pname, today_str, dept, did, dname, appt, arr, c_start, prio, is_emerg, is_emerg, exp_c, qstatus),
        )
        sync_doctor_status_from_queue(conn, did)

    recalculate_all_queues(conn, now_hhmm=now_dt.strftime("%H:%M"))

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
    counts = {
        "status": "initialized",
        "departments": conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0],
        "doctors": conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0],
        "patients": conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0],
        "opd_visits": conn.execute("SELECT COUNT(*) FROM opd_visits").fetchone()[0],
        "opd_queue_simulated": conn.execute("SELECT COUNT(*) FROM opd_queue WHERE is_synthetic = 1").fetchone()[0],
    }
    conn.close()
    return counts


if __name__ == "__main__":
    import json
    print(json.dumps(build_database(force_reset=True), indent=2))
