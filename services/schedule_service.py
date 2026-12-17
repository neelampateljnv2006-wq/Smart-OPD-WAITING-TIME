"""Doctor Schedule, Working Hours, Break Windows, Leave Dates & Slot Generator."""

import datetime as dt
import sqlite3
from services.auth_service import record_audit_log

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _parse_hhmm(val: str) -> int:
    parts = str(val).strip().split(":")
    return int(parts[0]) * 60 + int(parts[1])


def _fmt_hhmm(mins: int) -> str:
    return f"{(mins // 60) % 24:02d}:{mins % 60:02d}"


def ensure_schedule_tables(conn: sqlite3.Connection):
    """Idempotently add doctor profile contact fields, doctor_schedules, and doctor_leaves."""
    doc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(doctors)").fetchall()}
    if "contact_phone" not in doc_cols:
        conn.execute("ALTER TABLE doctors ADD COLUMN contact_phone TEXT DEFAULT '+91-20-4000-0100'")
    if "email" not in doc_cols:
        conn.execute("ALTER TABLE doctors ADD COLUMN email TEXT")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS doctor_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doctor_id TEXT NOT NULL UNIQUE,
            available_days TEXT NOT NULL DEFAULT 'Mon,Tue,Wed,Thu,Fri,Sat',
            start_time TEXT NOT NULL DEFAULT '09:00',
            end_time TEXT NOT NULL DEFAULT '17:00',
            break_start TEXT DEFAULT '13:00',
            break_end TEXT DEFAULT '14:00',
            slot_duration_mins INTEGER NOT NULL DEFAULT 20,
            daily_capacity INTEGER NOT NULL DEFAULT 24,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (doctor_id) REFERENCES doctors(doctor_id)
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS doctor_leaves (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doctor_id TEXT NOT NULL,
            leave_date TEXT NOT NULL,
            reason TEXT DEFAULT 'Unavailable / Leave',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(doctor_id, leave_date),
            FOREIGN KEY (doctor_id) REFERENCES doctors(doctor_id)
        )
        """
    )

    # Ensure every doctor has a default schedule and clean contact email
    docs = conn.execute("SELECT doctor_id, doctor_name, avg_consult_mins, max_daily_capacity, email FROM doctors").fetchall()
    for idx, d in enumerate(docs, start=1):
        did = d["doctor_id"]
        if not d["email"]:
            slug = d["doctor_name"].lower().replace("dr.", "").replace(" ", "").strip()
            conn.execute(
                "UPDATE doctors SET email = ?, contact_phone = COALESCE(contact_phone, ?) WHERE doctor_id = ?",
                (f"{slug}@smartopd.org", f"+91-20-4100-{1000 + idx}", did),
            )
        slot_dur = max(10, min(60, int(round(float(d["avg_consult_mins"] or 16.0)))))
        cap = int(d["max_daily_capacity"] or 24)
        conn.execute(
            """
            INSERT OR IGNORE INTO doctor_schedules (
                doctor_id, available_days, start_time, end_time, break_start, break_end,
                slot_duration_mins, daily_capacity, is_active
            ) VALUES (?, 'Mon,Tue,Wed,Thu,Fri,Sat', '09:00', '17:00', '13:00', '14:00', ?, ?, 1)
            """,
            (did, slot_dur, cap),
        )
    conn.commit()


def get_doctor_schedules(conn: sqlite3.Connection, doctor_id: str = "", department: str = "") -> list:
    where = []
    params = []
    if doctor_id:
        where.append("d.doctor_id = ?")
        params.append(doctor_id)
    if department:
        where.append("d.department_name = ?")
        params.append(department)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    rows = conn.execute(
        f"""
        SELECT d.doctor_id, d.doctor_name, d.department_name, d.specialization,
               d.status, d.is_available, d.contact_phone, d.email,
               d.avg_consult_mins, d.max_daily_capacity,
               s.available_days, s.start_time, s.end_time, s.break_start, s.break_end,
               s.slot_duration_mins, s.daily_capacity, s.is_active
        FROM doctors d
        LEFT JOIN doctor_schedules s ON s.doctor_id = d.doctor_id
        {where_sql}
        ORDER BY d.department_name, d.doctor_name
        """,
        params,
    ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        leaves = conn.execute(
            "SELECT id, leave_date, reason FROM doctor_leaves WHERE doctor_id = ? ORDER BY leave_date ASC",
            (r["doctor_id"],),
        ).fetchall()
        item["leaves"] = [dict(lv) for lv in leaves]
        out.append(item)
    return out


def upsert_doctor_schedule(conn: sqlite3.Connection, doctor_id: str, data: dict, actor_uid: str, actor_role: str):
    doc = conn.execute("SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,)).fetchone()
    if not doc:
        return None, ("Doctor not found.", 404)

    available_days = (data.get("available_days") or "Mon,Tue,Wed,Thu,Fri,Sat").strip()
    start_time = (data.get("start_time") or "09:00").strip()
    end_time = (data.get("end_time") or "17:00").strip()
    break_start = (data.get("break_start") or "").strip() or None
    break_end = (data.get("break_end") or "").strip() or None
    slot_duration = int(data.get("slot_duration_mins") or 15)
    daily_capacity = int(data.get("daily_capacity") or 24)
    is_active = 1 if int(data.get("is_active", 1)) else 0

    if _parse_hhmm(start_time) >= _parse_hhmm(end_time):
        return None, ("Working start_time must be earlier than end_time.", 400)
    if break_start and break_end and _parse_hhmm(break_start) >= _parse_hhmm(break_end):
        return None, ("Break start_time must be earlier than break end_time.", 400)
    if slot_duration < 5 or slot_duration > 120:
        return None, ("Consultation duration must be between 5 and 120 minutes.", 400)
    if daily_capacity < 1 or daily_capacity > 120:
        return None, ("Daily capacity must be between 1 and 120.", 400)

    conn.execute(
        """
        INSERT INTO doctor_schedules (
            doctor_id, available_days, start_time, end_time, break_start, break_end,
            slot_duration_mins, daily_capacity, is_active, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(doctor_id) DO UPDATE SET
            available_days = excluded.available_days,
            start_time = excluded.start_time,
            end_time = excluded.end_time,
            break_start = excluded.break_start,
            break_end = excluded.break_end,
            slot_duration_mins = excluded.slot_duration_mins,
            daily_capacity = excluded.daily_capacity,
            is_active = excluded.is_active,
            updated_at = datetime('now')
        """,
        (doctor_id, available_days, start_time, end_time, break_start, break_end, slot_duration, daily_capacity, is_active),
    )

    doc_updates = ["max_daily_capacity = ?", "avg_consult_mins = ?"]
    doc_params = [daily_capacity, float(slot_duration)]
    if "contact_phone" in data and data["contact_phone"]:
        doc_updates.append("contact_phone = ?")
        doc_params.append(str(data["contact_phone"]).strip())
    if "email" in data and data["email"]:
        doc_updates.append("email = ?")
        doc_params.append(str(data["email"]).strip())
    if "specialization" in data and data["specialization"]:
        doc_updates.append("specialization = ?")
        doc_params.append(str(data["specialization"]).strip())
    doc_params.append(doctor_id)
    conn.execute(f"UPDATE doctors SET {', '.join(doc_updates)}, updated_at = datetime('now') WHERE doctor_id = ?", doc_params)

    record_audit_log(
        conn, actor_uid, actor_role, "UPDATE_DOCTOR_SCHEDULE", "doctor_schedules", doctor_id,
        f"{available_days} {start_time}-{end_time} cap={daily_capacity} dur={slot_duration}m",
    )
    conn.commit()
    return get_doctor_schedules(conn, doctor_id=doctor_id)[0], None


def add_doctor_leave(conn: sqlite3.Connection, doctor_id: str, leave_date: str, reason: str, actor_uid: str, actor_role: str):
    if not leave_date:
        return None, ("Leave date (YYYY-MM-DD) is required.", 400)
    doc = conn.execute("SELECT doctor_id FROM doctors WHERE doctor_id = ?", (doctor_id,)).fetchone()
    if not doc:
        return None, ("Doctor not found.", 404)
    conn.execute(
        """
        INSERT INTO doctor_leaves (doctor_id, leave_date, reason) VALUES (?, ?, ?)
        ON CONFLICT (doctor_id, leave_date) DO UPDATE SET reason = excluded.reason
        """,
        (doctor_id, leave_date.strip(), (reason or "Marked Leave").strip()),
    )
    record_audit_log(conn, actor_uid, actor_role, "ADD_DOCTOR_LEAVE", "doctor_leaves", doctor_id, f"{leave_date}: {reason}")
    conn.commit()
    return {"doctor_id": doctor_id, "leave_date": leave_date, "reason": reason}, None


def remove_doctor_leave(conn: sqlite3.Connection, leave_id: int, actor_uid: str, actor_role: str):
    row = conn.execute("SELECT * FROM doctor_leaves WHERE id = ?", (leave_id,)).fetchone()
    if not row:
        return False
    conn.execute("DELETE FROM doctor_leaves WHERE id = ?", (leave_id,))
    record_audit_log(conn, actor_uid, actor_role, "REMOVE_DOCTOR_LEAVE", "doctor_leaves", row["doctor_id"], row["leave_date"])
    conn.commit()
    return True


def get_available_dates_and_slots(conn: sqlite3.Connection, doctor_id: str, date_str: str = None, days_ahead: int = 7) -> dict:
    """Compute available dates & concrete non-overlapping slots respecting schedule, breaks, leaves, capacity & booked appointments."""
    schedules = get_doctor_schedules(conn, doctor_id=doctor_id)
    if not schedules:
        return {"error": "Doctor not found", "available_dates": [], "slots": []}
    sch = schedules[0]

    avail_days = {d.strip()[:3].lower() for d in (sch.get("available_days") or "").split(",") if d.strip()}
    leave_map = {lv["leave_date"]: lv["reason"] for lv in sch.get("leaves", [])}
    today = dt.date.today()

    avail_dates = []
    for offset in range(days_ahead):
        d_obj = today + dt.timedelta(days=offset)
        d_iso = d_obj.strftime("%Y-%m-%d")
        day_short = DAY_NAMES[d_obj.weekday()].lower()
        is_working = (day_short in avail_days) and (d_iso not in leave_map) and bool(sch.get("is_active", 1))
        avail_dates.append({
            "date": d_iso,
            "day": DAY_NAMES[d_obj.weekday()],
            "is_available": is_working,
            "reason": leave_map.get(d_iso) or (None if is_working else "Doctor weekly off"),
        })

    target_date = date_str or next((x["date"] for x in avail_dates if x["is_available"]), today.strftime("%Y-%m-%d"))
    t_obj = dt.datetime.strptime(target_date, "%Y-%m-%d").date()
    t_day = DAY_NAMES[t_obj.weekday()].lower()

    if not sch.get("is_active", 1) or t_day not in avail_days or target_date in leave_map or not int(sch.get("is_available", 1)) and sch.get("status") in ("On Leave", "Off Duty"):
        reason = leave_map.get(target_date) or (f"Doctor is {sch.get('status')}" if sch.get("status") in ("On Leave", "Off Duty") else f"Not scheduled on {DAY_NAMES[t_obj.weekday()]}")
        return {
            "doctor": sch,
            "date": target_date,
            "available_dates": avail_dates,
            "slots": [],
            "booked_count": 0,
            "remaining_capacity": 0,
            "unavailable_reason": reason,
        }

    # Check active appointments on that date
    booked_rows = conn.execute(
        """
        SELECT appointment_time FROM appointments
        WHERE doctor_id = ? AND appointment_date = ? AND status NOT IN ('Cancelled', 'No Show')
        """,
        (doctor_id, target_date),
    ).fetchall()
    booked_times = {r["appointment_time"][:5] for r in booked_rows}
    cap = int(sch.get("daily_capacity") or 24)
    remaining_cap = max(0, cap - len(booked_times))

    start_m = _parse_hhmm(sch.get("start_time") or "09:00")
    end_m = _parse_hhmm(sch.get("end_time") or "17:00")
    brk_s = _parse_hhmm(sch["break_start"]) if sch.get("break_start") else None
    brk_e = _parse_hhmm(sch["break_end"]) if sch.get("break_end") else None
    step = max(5, int(sch.get("slot_duration_mins") or 15))

    slots = []
    cur = start_m
    while cur + step <= end_m:
        in_break = (brk_s is not None and brk_e is not None and not (cur + step <= brk_s or cur >= brk_e))
        hhmm = _fmt_hhmm(cur)
        is_booked = hhmm in booked_times
        is_open = (not in_break) and (not is_booked) and (remaining_cap > 0)
        slots.append({
            "time": hhmm,
            "available": is_open,
            "status": "Booked" if is_booked else ("Break" if in_break else ("Full" if remaining_cap <= 0 else "Available")),
        })
        cur += step

    return {
        "doctor": sch,
        "date": target_date,
        "available_dates": avail_dates,
        "slots": slots,
        "booked_count": len(booked_times),
        "remaining_capacity": remaining_cap,
        "unavailable_reason": None if remaining_cap > 0 else "Daily appointment capacity reached",
    }
