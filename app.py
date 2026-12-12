"""Smart OPD - Python Flask Backend & REST API."""

import datetime as dt
import json
import os
import sqlite3
from functools import wraps
from flask import Flask, Response, g, jsonify, redirect, render_template, request, session, url_for

import config
from db.init_db import build_database, mins_to_hhmm, parse_time_to_mins
from services.auth_service import (
    DEFAULT_DOCTOR_PASSCODE,
    authenticate_account,
    generate_unique_patient_id,
    normalize_unique_id,
    signup_patient_with_issued_id,
    sync_single_doctor_account,
)
from services.catalog_service import DEPARTMENT_CHECKUPS_CATALOG
from services.export_service import build_opd_csv_bytes, build_opd_xlsx_bytes
from services.matlab_bridge import (
    MatlabUnavailableError,
    get_matlab_status,
    get_sanitized_matlab_status,
    predict_waiting_time_matlab,
    run_matlab_pipeline,
)
from services.queue_service import (
    PRIORITY_RANK,
    VALID_DOCTOR_STATUSES,
    VALID_PRIORITIES,
    VALID_QUEUE_STATUSES,
    check_duplicate_active_queue,
    compute_elapsed_mins,
    current_hhmm,
    discharge_patient_record,
    ensure_schema_upgrades,
    generate_token_number,
    recalculate_all_queues,
    recalculate_doctor_queue,
    sync_doctor_status_from_queue,
)

app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = os.environ.get("SMART_OPD_SECRET_KEY", "smart_opd_clinical_session_secret_v2")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


def _current_session_user() -> dict:
    role = session.get("role")
    uid = session.get("unique_id")
    if not role or not uid:
        return {"authenticated": False, "role": None, "unique_id": None, "doctor_id": None, "display_name": None, "department": None}
    return {
        "authenticated": True,
        "role": role,
        "unique_id": uid,
        "doctor_id": session.get("doctor_id"),
        "display_name": session.get("display_name") or uid,
        "department": session.get("department"),
    }


def require_auth_api(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        u = _current_session_user()
        if not u["authenticated"]:
            return jsonify({"error": "Authentication required. Please sign in with your Unique ID or Doctor credentials."}), 401
        return fn(*args, **kwargs)
    return wrapper


def require_doctor_api(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        u = _current_session_user()
        if not u["authenticated"]:
            return jsonify({"error": "Clinical staff authentication required. Please sign in as a Doctor."}), 401
        if u["role"] != "doctor":
            return jsonify({"error": "Access restricted to authenticated doctors. Patients can only access their own records."}), 403
        return fn(*args, **kwargs)
    return wrapper


def _doctor_page_guard(template_name: str, page_path: str):
    u = _current_session_user()
    if not u["authenticated"]:
        return redirect(url_for("page_auth", role="doctor", next=page_path))
    if u["role"] != "doctor":
        return redirect(url_for("page_patient_portal"))
    return render_template(template_name)


def get_db():
    if "db" not in g:
        conn = sqlite3.connect(config.DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# Ensure SQLite DB exists and schema upgrades are applied on startup
if not os.path.exists(config.DB_PATH):
    build_database(force_reset=False)
else:
    _init_conn = sqlite3.connect(config.DB_PATH)
    _init_conn.row_factory = sqlite3.Row
    ensure_schema_upgrades(_init_conn)
    _init_conn.close()


# ---------------------------------------------------------------------------
# Multipage HTML Routes (Public Landing, Auth, Patient Portal, Doctor Suite)
# ---------------------------------------------------------------------------
@app.route("/")
@app.route("/index.html")
def page_index():
    return render_template("index.html")


@app.route("/auth.html")
def page_auth():
    return render_template("auth.html")


@app.route("/patient-portal.html")
def page_patient_portal():
    u = _current_session_user()
    if not u["authenticated"]:
        return redirect(url_for("page_auth", role="patient", next="/patient-portal.html"))
    return render_template("patient_portal.html")


@app.route("/dashboard.html")
def page_dashboard():
    return _doctor_page_guard("dashboard.html", "/dashboard.html")


@app.route("/patients.html")
def page_patients():
    return _doctor_page_guard("patients.html", "/patients.html")


@app.route("/queue.html")
def page_queue():
    return _doctor_page_guard("queue.html", "/queue.html")


@app.route("/prediction.html")
def page_prediction():
    u = _current_session_user()
    if not u["authenticated"]:
        return redirect(url_for("page_auth", next="/prediction.html"))
    return render_template("prediction.html")


@app.route("/doctors.html")
def page_doctors():
    return _doctor_page_guard("doctors.html", "/doctors.html")


@app.route("/analytics.html")
def page_analytics():
    return _doctor_page_guard("analytics.html", "/analytics.html")


# ---------------------------------------------------------------------------
# System, Public Hospital Showcase & Auth Endpoints
# ---------------------------------------------------------------------------
@app.route("/api/health", methods=["GET"])
def api_health():
    db = get_db()
    u = _current_session_user()
    visits_count = db.execute("SELECT COUNT(*) FROM opd_visits").fetchone()[0]
    return jsonify({
        "status": "ok",
        "database": "sqlite",
        "visits_count": visits_count,
        "auth": u,
        "matlab": get_sanitized_matlab_status(include_staff_details=(u["role"] == "doctor")),
    })


@app.route("/api/public/catalog", methods=["GET"])
def api_public_catalog():
    """Public landing endpoint: hospital overview, Checkups & Treatments catalog, aggregate operational counts (no PII)."""
    db = get_db()
    agg = db.execute(
        """
        SELECT COUNT(*) AS total_visits_served,
               ROUND(AVG(total_wait_mins), 1) AS avg_waiting_time,
               ROUND(AVG(consultation_duration_mins), 1) AS avg_consult_duration
        FROM opd_visits
        """
    ).fetchone()
    doc_agg = db.execute(
        """
        SELECT COUNT(*) AS total_doctors,
               SUM(CASE WHEN is_available = 1 AND status != 'Off Duty' THEN 1 ELSE 0 END) AS available_doctors
        FROM doctors
        """
    ).fetchone()
    depts = db.execute(
        """
        SELECT d.name, d.code, d.floor, d.avg_consult_mins,
               COUNT(DISTINCT doc.id) AS doctor_count,
               SUM(CASE WHEN doc.is_available = 1 AND doc.status != 'Off Duty' THEN 1 ELSE 0 END) AS available_doctor_count
        FROM departments d
        LEFT JOIN doctors doc ON doc.department_id = d.id
        GROUP BY d.id
        ORDER BY d.name
        """
    ).fetchall()
    hero_exists = os.path.isfile(os.path.join(config.BASE_DIR, "static", "images", "hospital_hero.jpg"))
    return jsonify({
        "hospital": {
            "name": "Smart OPD Medical Center",
            "subtitle": "Outpatient Clinical Care & Smart Queue Center",
            "hero_image_url": "/static/images/hospital_hero.jpg" if hero_exists else None,
        },
        "summary": {
            "total_visits_served": agg["total_visits_served"] or 0,
            "avg_waiting_time": agg["avg_waiting_time"] or 0,
            "avg_consult_duration": agg["avg_consult_duration"] or 0,
            "total_doctors": doc_agg["total_doctors"] or 0,
            "available_doctors": doc_agg["available_doctors"] or 0,
            "total_departments": len(depts),
        },
        "departments": [dict(r) for r in depts],
        "catalog": DEPARTMENT_CHECKUPS_CATALOG,
    })


@app.route("/api/auth/me", methods=["GET"])
def api_auth_me():
    return jsonify(_current_session_user())


@app.route("/api/auth/signup", methods=["POST"])
def api_auth_signup():
    db = get_db()
    data = request.get_json(silent=True) or {}
    acct, err = signup_patient_with_issued_id(
        db,
        raw_unique_id=data.get("unique_id") or data.get("patient_id") or "",
        password=data.get("password") or "",
        confirm_password=data.get("confirm_password"),
        patient_name=data.get("patient_name"),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]

    session.clear()
    session["role"] = "patient"
    session["unique_id"] = acct["unique_id"]
    session["doctor_id"] = None
    session["display_name"] = acct["display_name"]
    session["department"] = acct["department"]

    return jsonify({
        "message": f"Account activated for Unique ID {acct['unique_id']}. Welcome, {acct['display_name']}.",
        "user": _current_session_user(),
        "redirect": "/patient-portal.html",
    }), 201


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    db = get_db()
    data = request.get_json(silent=True) or {}
    login_id = data.get("unique_id") or data.get("login_id") or data.get("doctor_id") or ""
    password = data.get("password") or ""
    expected_role = (data.get("role") or "").strip().lower() or None
    if expected_role not in (None, "patient", "doctor"):
        expected_role = None

    acct, err = authenticate_account(db, login_id, password, expected_role=expected_role)
    if err:
        return jsonify({"error": err[0]}), err[1]

    session.clear()
    session["role"] = acct["role"]
    session["unique_id"] = acct["unique_id"]
    session["doctor_id"] = acct["doctor_id"] if acct["role"] == "doctor" else None
    session["display_name"] = acct["display_name"]
    session["department"] = acct["department"]

    redirect_target = "/queue.html" if acct["role"] == "doctor" else "/patient-portal.html"
    return jsonify({
        "message": f"Signed in as {acct['display_name']} ({acct['role'].title()}).",
        "user": _current_session_user(),
        "redirect": redirect_target,
    })


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    session.clear()
    return jsonify({"message": "Signed out cleanly.", "redirect": "/index.html"})


@app.route("/api/departments", methods=["GET"])
def api_departments():
    db = get_db()
    rows = db.execute(
        """
        SELECT d.id, d.name, d.code, d.floor, d.avg_consult_mins,
               COUNT(v.id) AS total_visits,
               ROUND(AVG(v.total_wait_mins), 2) AS avg_wait_mins
        FROM departments d
        LEFT JOIN opd_visits v ON v.department = d.name
        GROUP BY d.id
        ORDER BY d.name
        """
    ).fetchall()
    return jsonify({"departments": [dict(r) for r in rows]})


# ---------------------------------------------------------------------------
# Dashboard API
# ---------------------------------------------------------------------------
@app.route("/api/dashboard", methods=["GET"])
@require_doctor_api
def api_dashboard():
    db = get_db()
    summary = db.execute(
        """
        SELECT
            COUNT(*) AS total_patients,
            ROUND(AVG(total_wait_mins), 2) AS avg_waiting_time,
            ROUND(AVG(consultation_duration_mins), 2) AS avg_consult_duration,
            SUM(CASE WHEN total_wait_mins >= 60 THEN 1 ELSE 0 END) AS delay_alert_count,
            ROUND(100.0 * SUM(CASE WHEN patient_satisfied = 'Yes' THEN 1 ELSE 0 END) / MAX(COUNT(*), 1), 1) AS satisfaction_rate
        FROM opd_visits
        """
    ).fetchone()

    doc_summary = db.execute(
        """
        SELECT
            COUNT(*) AS total_doctors,
            SUM(CASE WHEN is_available = 1 AND status != 'Off Duty' THEN 1 ELSE 0 END) AS available_doctors
        FROM doctors
        """
    ).fetchone()

    total_depts = db.execute("SELECT COUNT(*) FROM departments").fetchone()[0]
    active_queue_count = db.execute(
        "SELECT COUNT(*) FROM opd_queue WHERE status IN ('Waiting', 'In Consultation')"
    ).fetchone()[0]

    dept_load = db.execute(
        """
        SELECT
            department,
            COUNT(*) AS patient_count,
            ROUND(AVG(total_wait_mins), 2) AS avg_wait_mins,
            ROUND(AVG(consultation_duration_mins), 2) AS avg_consult_mins,
            SUM(CASE WHEN total_wait_mins >= 60 THEN 1 ELSE 0 END) AS delay_alerts
        FROM opd_visits
        GROUP BY department
        ORDER BY patient_count DESC
        """
    ).fetchall()

    daily_arrivals = db.execute(
        """
        SELECT
            visit_date,
            COUNT(*) AS arrivals,
            ROUND(AVG(total_wait_mins), 2) AS avg_wait_mins
        FROM opd_visits
        GROUP BY visit_date
        ORDER BY visit_date DESC
        LIMIT 20
        """
    ).fetchall()

    wait_buckets = db.execute(
        """
        SELECT wait_bucket, COUNT(*) AS count
        FROM opd_visits
        WHERE wait_bucket IS NOT NULL
        GROUP BY wait_bucket
        ORDER BY count DESC
        """
    ).fetchall()

    recent_records = db.execute(
        """
        SELECT patient_id, visit_date, department, doctor_id, doctor_name,
               registration_type, checkin_time, total_wait_mins,
               consultation_duration_mins, wait_flag, data_source
        FROM opd_visits
        ORDER BY id DESC
        LIMIT 15
        """
    ).fetchall()

    return jsonify({
        "kpis": {
            "total_patients": summary["total_patients"] or 0,
            "avg_waiting_time": summary["avg_waiting_time"] or 0,
            "total_doctors": doc_summary["total_doctors"] or 0,
            "available_doctors": doc_summary["available_doctors"] or 0,
            "total_departments": total_depts,
            "avg_consult_duration": summary["avg_consult_duration"] or 0,
            "delay_alert_count": summary["delay_alert_count"] or 0,
            "satisfaction_rate": summary["satisfaction_rate"] or 0,
            "active_queue_count": active_queue_count,
        },
        "department_load": [dict(r) for r in dept_load],
        "daily_arrivals": [dict(r) for r in reversed(daily_arrivals)],
        "wait_buckets": [dict(r) for r in wait_buckets],
        "recent_records": [dict(r) for r in recent_records],
    })


# ---------------------------------------------------------------------------
# Patients API (Clinical Staff Only + Strict Self-Isolation for /api/patients/<id>)
# ---------------------------------------------------------------------------
@app.route("/api/patients", methods=["GET"])
@require_doctor_api
def api_get_patients():
    db = get_db()
    q = request.args.get("q", "").strip()
    dept = request.args.get("department", "").strip()
    source = request.args.get("data_source", "").strip()
    limit = min(int(request.args.get("limit", 50)), 200)
    offset = max(int(request.args.get("offset", 0)), 0)

    where = []
    params = []
    if q:
        where.append("(v.patient_id LIKE ? OR v.doctor_name LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])
    if dept:
        where.append("v.department = ?")
        params.append(dept)
    if source:
        where.append("v.data_source = ?")
        params.append(source)

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    total = db.execute(f"SELECT COUNT(*) FROM opd_visits v {where_sql}", params).fetchone()[0]
    rows = db.execute(
        f"""
        SELECT v.id, v.patient_id, COALESCE(p.patient_name, v.patient_id) AS patient_name,
               v.visit_date, v.day_of_week, v.department,
               v.doctor_id, v.doctor_name, v.registration_type, v.payment_type,
               v.appointment_time, v.checkin_time, v.doctor_entry_time, v.exit_time,
               v.is_peak_hour, v.patients_ahead, v.total_wait_mins, v.consultation_duration_mins,
               v.shift, v.wait_flag, v.queue_status, v.patient_status, v.data_source
        FROM opd_visits v
        LEFT JOIN patients p ON p.patient_id = v.patient_id
        {where_sql}
        ORDER BY v.id DESC
        LIMIT ? OFFSET ?
        """,
        params + [limit, offset],
    ).fetchall()

    return jsonify({
        "total": total,
        "limit": limit,
        "offset": offset,
        "records": [dict(r) for r in rows],
    })


@app.route("/api/patients/<patient_id>", methods=["GET"])
@require_auth_api
def api_patient_detail(patient_id):
    u = _current_session_user()
    if u["role"] != "doctor" and normalize_unique_id(patient_id) != normalize_unique_id(u["unique_id"]):
        return jsonify({"error": "Access denied. You can only view records belonging to your own Unique ID."}), 403

    db = get_db()
    patient = db.execute("SELECT * FROM patients WHERE UPPER(patient_id) = UPPER(?)", (patient_id,)).fetchone()
    if not patient:
        return jsonify({"error": f"Patient {patient_id} not found"}), 404

    actual_pid = patient["patient_id"]
    visits = db.execute(
        "SELECT * FROM opd_visits WHERE patient_id = ? ORDER BY visit_date DESC, id DESC",
        (actual_pid,),
    ).fetchall()
    queue_entries = db.execute(
        "SELECT * FROM opd_queue WHERE patient_id = ? ORDER BY id DESC",
        (actual_pid,),
    ).fetchall()

    return jsonify({
        "patient": dict(patient),
        "visits": [dict(v) for v in visits],
        "queue_entries": [dict(q) for q in queue_entries],
    })


@app.route("/api/patients", methods=["POST"])
@require_doctor_api
def api_register_patient():
    db = get_db()
    data = request.get_json(silent=True) or {}

    dept = (data.get("department") or "").strip()
    doctor_id = (data.get("doctor_id") or "").strip()
    reg_type = (data.get("registration_type") or "Walk-in").strip()
    pay_type = (data.get("payment_type") or "Cash").strip()
    appt_time = (data.get("appointment_time") or "").strip()
    arrival_time = (data.get("arrival_time") or "").strip()
    emergency_cases = int(data.get("emergency_cases") or 0)
    is_emergency = 1 if (int(data.get("is_emergency") or 0) == 1 or emergency_cases > 0) else 0
    priority_level = (data.get("priority_level") or ("High" if is_emergency else "Normal")).strip()
    if priority_level not in VALID_PRIORITIES:
        priority_level = "Normal"

    if not dept or not doctor_id:
        return jsonify({"error": "Department and Doctor are required."}), 400

    doc = db.execute(
        "SELECT * FROM doctors WHERE doctor_id = ? OR doctor_name = ?",
        (doctor_id, doctor_id),
    ).fetchone()
    if not doc:
        return jsonify({"error": "Selected doctor not found."}), 404

    now = dt.datetime.now()
    visit_date = (data.get("visit_date") or now.strftime("%Y-%m-%d")).strip()
    if not arrival_time:
        arrival_time = now.strftime("%H:%M")
    if not appt_time:
        appt_time = arrival_time

    # Generate next unique anonymized Patient_ID if not supplied
    patient_id = (data.get("patient_id") or "").strip()
    if not patient_id:
        last_num = db.execute(
            "SELECT MAX(CAST(SUBSTR(patient_id, 2) AS INTEGER)) FROM patients WHERE patient_id LIKE 'P%' AND GLOB('P[0-9]*', patient_id)"
        ).fetchone()[0]
        next_num = (last_num or 3500) + 1
        patient_id = f"P{next_num}"

    # Prevent duplicate active queue entry for same patient on same day
    dup = check_duplicate_active_queue(db, patient_id, visit_date)
    if dup:
        return jsonify({
            "error": f"Patient {patient_id} is already active in the queue (Token {dup['token_number']}, status: {dup['status']}).",
            "duplicate_token": dup["token_number"],
        }), 409

    patient_name = (data.get("patient_name") or "").strip()
    existing = db.execute("SELECT * FROM patients WHERE patient_id = ?", (patient_id,)).fetchone()
    if not existing:
        if not patient_name:
            patient_name = f"OPD Patient {patient_id}"
        db.execute(
            """
            INSERT INTO patients (patient_id, patient_name, department, doctor_id, doctor_name, registration_type, payment_type, data_source)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'live_entry')
            """,
            (patient_id, patient_name, dept, doc["doctor_id"], doc["doctor_name"], reg_type, pay_type),
        )
    elif not patient_name:
        patient_name = existing["patient_name"]

    issuer_doc_id = (data.get("issued_by_doctor_id") or session.get("doctor_id") or doc["doctor_id"]).strip()
    db.execute(
        """
        INSERT OR IGNORE INTO user_accounts (
            unique_id, role, display_name, department, doctor_id, issued_by_doctor_id, notes, is_registered
        ) VALUES (?, 'patient', ?, ?, ?, ?, ?, 0)
        """,
        (patient_id, patient_name, dept, doc["doctor_id"], issuer_doc_id, (data.get("notes") or "").strip() or None),
    )

    # Calculate operational patients ahead in SQLite queue for this doctor
    ahead = db.execute(
        """
        SELECT COUNT(*) FROM opd_queue
        WHERE doctor_id = ? AND status IN ('Waiting', 'In Consultation')
        """,
        (doc["doctor_id"],),
    ).fetchone()[0]

    arr_hour = int(arrival_time.split(":")[0])
    shift = "Morning" if arr_hour < 12 else ("Afternoon" if arr_hour < 17 else "Evening")
    session_num = 1 if shift == "Morning" else (2 if shift == "Afternoon" else 3)
    is_peak = "Yes" if (9 <= arr_hour <= 11 or 17 <= arr_hour <= 19) else "No"
    day_name = dt.datetime.strptime(visit_date, "%Y-%m-%d").strftime("%A")

    # Estimate queue wait using MATLAB if available, else Smart Queue Formula
    est_wait = None
    est_start = None
    wait_cat = "Low"
    pred_engine = "Smart Queue Formula (Priority + Load)"
    try:
        mres = predict_waiting_time_matlab({
            "department": dept,
            "doctor_id": doc["doctor_id"],
            "appointment_time": appt_time,
            "arrival_time": arrival_time,
            "patients_ahead": ahead,
            "doctor_status": doc["status"],
            "doctor_availability": doc["is_available"],
            "emergency_cases": emergency_cases,
            "expected_consult_mins": doc["avg_consult_mins"],
        })
        est_wait = mres["predicted_wait_mins"]
        est_start = mres["expected_consultation_start_time"]
        wait_cat = mres["wait_category"]
        pred_engine = f"MATLAB ({mres['model_used']})"
    except MatlabUnavailableError:
        pass

    token_number = generate_token_number(db, dept, visit_date)

    db.execute(
        """
        INSERT INTO opd_visits (
            patient_id, visit_date, day_of_week, department, doctor_id, doctor_name,
            registration_type, payment_type, appointment_time, checkin_time,
            is_peak_hour, shift, session_number, patients_ahead, doctor_status,
            doctor_availability, emergency_cases, queue_status, patient_status, data_source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Waiting', 'Active', 'live_entry')
        """,
        (
            patient_id, visit_date, day_name, dept, doc["doctor_id"], doc["doctor_name"],
            reg_type, pay_type, appt_time, f"{arrival_time}:00" if len(arrival_time) == 5 else arrival_time,
            is_peak, shift, session_num, ahead, doc["status"], doc["is_available"], emergency_cases,
        ),
    )

    db.execute(
        """
        INSERT INTO opd_queue (
            token_number, patient_id, patient_name, visit_date, department, doctor_id, doctor_name,
            appointment_time, arrival_time, priority_level, is_emergency, patients_ahead, doctor_status,
            doctor_availability, emergency_cases, expected_consult_mins,
            estimated_wait_mins, estimated_start_time, wait_category, prediction_engine,
            status, is_synthetic
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Waiting', 0)
        """,
        (
            token_number, patient_id, patient_name, visit_date, dept, doc["doctor_id"], doc["doctor_name"],
            appt_time, arrival_time, priority_level, is_emergency, ahead, doc["status"], doc["is_available"],
            emergency_cases, doc["avg_consult_mins"], est_wait, est_start, wait_cat, pred_engine,
        ),
    )
    recalculate_doctor_queue(db, doc["doctor_id"])
    db.commit()

    q_created = db.execute(
        "SELECT * FROM opd_queue WHERE token_number = ? AND visit_date = ?",
        (token_number, visit_date),
    ).fetchone()

    return jsonify({
        "message": f"Patient {patient_name} ({patient_id}) registered with Token {token_number} in {dept}.",
        "patient_id": patient_id,
        "patient_name": patient_name,
        "token_number": token_number,
        "priority_level": priority_level,
        "patients_ahead": q_created["patients_ahead"] if q_created else ahead,
        "estimated_wait_mins": q_created["estimated_wait_mins"] if q_created else est_wait,
        "prediction_engine": q_created["prediction_engine"] if q_created else pred_engine,
    }), 201


# ---------------------------------------------------------------------------
# Queue Management API (Point 4)
# ---------------------------------------------------------------------------
@app.route("/api/queue", methods=["GET"])
@require_doctor_api
def api_get_queue():
    db = get_db()
    recalculate_all_queues(db)

    dept = request.args.get("department", "").strip()
    status_filter = request.args.get("status", "active").strip()
    priority_filter = request.args.get("priority", "").strip()
    search_q = request.args.get("q", "").strip()

    where = []
    params = []
    if dept:
        where.append("q.department = ?")
        params.append(dept)
    if priority_filter and priority_filter in VALID_PRIORITIES:
        where.append("q.priority_level = ?")
        params.append(priority_filter)
    if search_q:
        where.append("(q.patient_name LIKE ? OR q.token_number LIKE ? OR q.patient_id LIKE ? OR q.doctor_name LIKE ?)")
        like = f"%{search_q}%"
        params.extend([like, like, like, like])

    if status_filter == "active" or not status_filter:
        where.append("q.status IN ('Waiting', 'In Consultation')")
    elif status_filter != "All":
        where.append("q.status = ?")
        params.append(status_filter)

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    rows = db.execute(
        f"""
        SELECT q.*,
               d.status AS live_doctor_status,
               d.is_available AS live_doctor_available,
               d.specialization AS doctor_specialization,
               d.estimated_available_time AS doctor_estimated_available_time
        FROM opd_queue q
        LEFT JOIN doctors d ON d.doctor_id = q.doctor_id
        {where_sql}
        ORDER BY
            CASE q.status
                WHEN 'In Consultation' THEN 0
                WHEN 'Waiting' THEN 1
                WHEN 'Completed' THEN 2
                ELSE 3
            END,
            q.is_emergency DESC,
            CASE q.priority_level
                WHEN 'Critical' THEN 1
                WHEN 'High' THEN 2
                WHEN 'Moderate' THEN 3
                ELSE 4
            END,
            q.arrival_time ASC,
            q.id ASC
        """,
        params,
    ).fetchall()

    dept_summary = db.execute(
        """
        SELECT dep.name AS department,
               dep.code AS code,
               SUM(CASE WHEN q.status IN ('Waiting', 'In Consultation') THEN 1 ELSE 0 END) AS active_count,
               SUM(CASE WHEN q.status = 'Waiting' THEN 1 ELSE 0 END) AS waiting_count,
               SUM(CASE WHEN q.status = 'In Consultation' THEN 1 ELSE 0 END) AS in_consultation_count,
               SUM(CASE WHEN q.status IN ('Waiting', 'In Consultation') AND (q.is_emergency = 1 OR q.priority_level IN ('Critical', 'High')) THEN 1 ELSE 0 END) AS emergency_high_count,
               SUM(CASE WHEN q.status IN ('Waiting', 'In Consultation') AND q.delay_alert = 1 THEN 1 ELSE 0 END) AS high_delay_count,
               ROUND(AVG(CASE WHEN q.status = 'Waiting' THEN q.estimated_wait_mins END), 1) AS avg_est_wait
        FROM departments dep
        LEFT JOIN opd_queue q ON q.department = dep.name
        GROUP BY dep.id, dep.name, dep.code
        ORDER BY dep.name ASC
        """
    ).fetchall()

    doc_where = "WHERE d.department_name = ?" if dept else ""
    doc_params = [dept] if dept else []
    doctors_rows = db.execute(
        f"""
        SELECT d.*,
               (SELECT COUNT(*) FROM opd_queue q WHERE q.doctor_id = d.doctor_id AND q.status = 'Waiting') AS waiting_count,
               (SELECT q.patient_name || ' (' || q.token_number || ')' FROM opd_queue q
                WHERE q.doctor_id = d.doctor_id AND q.status = 'In Consultation'
                ORDER BY q.id ASC LIMIT 1) AS current_patient_label
        FROM doctors d
        {doc_where}
        ORDER BY d.department_name, d.doctor_name
        """,
        doc_params,
    ).fetchall()

    delay_alerts = db.execute(
        """
        SELECT id, token_number, patient_id, patient_name, department, doctor_id, doctor_name,
               arrival_time, actual_wait_mins, estimated_wait_mins, delay_reason,
               receptionist_notified, priority_level, status
        FROM opd_queue
        WHERE status IN ('Waiting', 'In Consultation') AND delay_alert = 1
        ORDER BY COALESCE(actual_wait_mins, estimated_wait_mins) DESC
        """
    ).fetchall()

    return jsonify({
        "queue": [dict(r) for r in rows],
        "department_queues": [dict(r) for r in dept_summary],
        "doctors": [dict(r) for r in doctors_rows],
        "delay_alerts": [dict(r) for r in delay_alerts],
        "server_time": current_hhmm(),
    })


@app.route("/api/queue", methods=["POST"])
@require_doctor_api
def api_add_to_queue():
    """Add an existing or new patient directly into the OPD Queue (prevents duplicates)."""
    return api_register_patient()


@app.route("/api/queue/<int:queue_id>/status", methods=["POST"])
@require_doctor_api
def api_update_queue_status(queue_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    new_status = (data.get("status") or "").strip()
    if new_status not in VALID_QUEUE_STATUSES:
        return jsonify({"error": f"Invalid queue status. Allowed: {', '.join(VALID_QUEUE_STATUSES)}"}), 400

    row = db.execute("SELECT * FROM opd_queue WHERE id = ?", (queue_id,)).fetchone()
    if not row:
        return jsonify({"error": "Queue item not found."}), 404

    if new_status == "Completed":
        discharged = discharge_patient_record(db, queue_id=queue_id)
        db.commit()
        return jsonify({
            "message": f"Token {row['token_number']} ({row['patient_name']}) discharged and marked Completed.",
            "status": "Completed",
            "patient_status": "Discharged",
            "discharge": discharged,
        })

    now_str = current_hhmm()
    c_start = row["consultation_start_time"]
    comp_time = row["completed_time"]
    actual_wait = row["actual_wait_mins"]

    if new_status == "In Consultation":
        c_start = now_str
        actual_wait = round(compute_elapsed_mins(row["arrival_time"], now_str), 1)
    elif new_status == "Waiting":
        c_start = None
        comp_time = None
        actual_wait = round(compute_elapsed_mins(row["arrival_time"], now_str), 1)
    elif new_status == "Cancelled":
        comp_time = now_str

    db.execute(
        """
        UPDATE opd_queue
        SET status = ?,
            consultation_start_time = ?,
            completed_time = ?,
            actual_wait_mins = ?,
            updated_at = datetime('now')
        WHERE id = ?
        """,
        (new_status, c_start, comp_time, actual_wait, queue_id),
    )

    p_status = "Cancelled" if new_status == "Cancelled" else "Active"
    db.execute(
        "UPDATE opd_visits SET queue_status = ?, patient_status = ? WHERE patient_id = ? AND visit_date = ?",
        (new_status, p_status, row["patient_id"], row["visit_date"]),
    )

    sync_doctor_status_from_queue(db, row["doctor_id"])
    recalculate_doctor_queue(db, row["doctor_id"])
    db.commit()
    return jsonify({
        "message": f"Token {row['token_number']} ({row['patient_name']}) updated to {new_status}.",
        "status": new_status,
        "patient_status": p_status,
    })


@app.route("/api/queue/<int:queue_id>", methods=["PATCH"])
@require_doctor_api
def api_update_queue_item(queue_id):
    """Reassign doctor, update triage priority, or acknowledge receptionist delay alert."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    row = db.execute("SELECT * FROM opd_queue WHERE id = ?", (queue_id,)).fetchone()
    if not row:
        return jsonify({"error": "Queue item not found."}), 404

    old_doctor_id = row["doctor_id"]
    new_doctor_id = old_doctor_id
    updates = []
    params = []

    if "doctor_id" in data and data["doctor_id"]:
        doc = db.execute(
            "SELECT * FROM doctors WHERE doctor_id = ? OR doctor_name = ?",
            (data["doctor_id"], data["doctor_id"]),
        ).fetchone()
        if not doc:
            return jsonify({"error": "Target doctor not found."}), 404
        new_doctor_id = doc["doctor_id"]
        updates.extend(["doctor_id = ?", "doctor_name = ?", "department = ?", "expected_consult_mins = ?"])
        params.extend([doc["doctor_id"], doc["doctor_name"], doc["department_name"], doc["avg_consult_mins"]])
        db.execute(
            "UPDATE opd_visits SET doctor_id = ?, doctor_name = ?, department = ? WHERE patient_id = ? AND visit_date = ?",
            (doc["doctor_id"], doc["doctor_name"], doc["department_name"], row["patient_id"], row["visit_date"]),
        )

    if "priority_level" in data and data["priority_level"] in VALID_PRIORITIES:
        updates.append("priority_level = ?")
        params.append(data["priority_level"])

    if "is_emergency" in data:
        updates.append("is_emergency = ?")
        params.append(1 if int(data["is_emergency"]) else 0)

    if "receptionist_notified" in data:
        updates.append("receptionist_notified = ?")
        params.append(1 if int(data["receptionist_notified"]) else 0)

    if not updates:
        return jsonify({"error": "No valid queue update fields supplied."}), 400

    updates.append("updated_at = datetime('now')")
    params.append(queue_id)
    db.execute(f"UPDATE opd_queue SET {', '.join(updates)} WHERE id = ?", params)

    sync_doctor_status_from_queue(db, old_doctor_id)
    recalculate_doctor_queue(db, old_doctor_id)
    if new_doctor_id != old_doctor_id:
        sync_doctor_status_from_queue(db, new_doctor_id)
        recalculate_doctor_queue(db, new_doctor_id)
    db.commit()

    return jsonify({"message": f"Queue entry {row['token_number']} updated successfully."})


# ---------------------------------------------------------------------------
# Doctors Management API
# ---------------------------------------------------------------------------
@app.route("/api/doctors", methods=["GET"])
def api_get_doctors():
    db = get_db()
    dept = request.args.get("department", "").strip()
    where_sql = "WHERE d.department_name = ?" if dept else ""
    params = [dept] if dept else []

    rows = db.execute(
        f"""
        SELECT d.*,
               COUNT(v.id) AS total_consultations,
               ROUND(AVG(v.total_wait_mins), 2) AS avg_patient_wait_mins,
               ROUND(AVG(v.consultation_duration_mins), 2) AS actual_avg_consult_mins,
               (SELECT COUNT(*) FROM opd_queue q WHERE q.doctor_id = d.doctor_id AND q.status = 'Waiting') AS current_queue_count
        FROM doctors d
        LEFT JOIN opd_visits v ON v.doctor_id = d.doctor_id
        {where_sql}
        GROUP BY d.id
        ORDER BY d.department_name, d.doctor_name
        """,
        params,
    ).fetchall()
    return jsonify({"doctors": [dict(r) for r in rows]})


@app.route("/api/doctors", methods=["POST"])
@require_doctor_api
def api_add_doctor():
    db = get_db()
    data = request.get_json(silent=True) or {}
    doctor_name = (data.get("doctor_name") or "").strip()
    dept_name = (data.get("department_name") or "").strip()
    specialization = (data.get("specialization") or f"{dept_name} Specialist").strip()
    status = (data.get("status") or "Available").strip()
    is_available = int(data.get("is_available", 1))
    capacity = int(data.get("max_daily_capacity") or 30)

    if not doctor_name or not dept_name:
        return jsonify({"error": "Doctor name and department are required."}), 400

    dept = db.execute("SELECT id FROM departments WHERE name = ?", (dept_name,)).fetchone()
    if not dept:
        return jsonify({"error": f"Department '{dept_name}' does not exist."}), 400

    last_id = db.execute(
        "SELECT MAX(CAST(SUBSTR(doctor_id, 5) AS INTEGER)) FROM doctors WHERE doctor_id LIKE 'DOC-%'"
    ).fetchone()[0]
    doctor_id = (data.get("doctor_id") or f"DOC-{(last_id or 117) + 1}").strip()

    try:
        db.execute(
            """
            INSERT INTO doctors (
                doctor_id, doctor_name, department_id, department_name,
                specialization, status, is_available, max_daily_capacity
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (doctor_id, doctor_name, dept["id"], dept_name, specialization, status, is_available, capacity),
        )
        sync_single_doctor_account(db, doctor_id, doctor_name, dept_name)
        db.commit()
    except sqlite3.IntegrityError as exc:
        return jsonify({"error": f"Doctor already exists or duplicate ID: {exc}"}), 409

    return jsonify({"message": f"Doctor {doctor_name} ({doctor_id}) added.", "doctor_id": doctor_id}), 201


@app.route("/api/doctors/<doctor_id>", methods=["PATCH"])
@require_doctor_api
def api_update_doctor(doctor_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    doc = db.execute("SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,)).fetchone()
    if not doc:
        return jsonify({"error": f"Doctor {doctor_id} not found."}), 404

    updates = []
    params = []

    if "department_name" in data and data["department_name"]:
        dept = db.execute("SELECT id, name FROM departments WHERE name = ?", (data["department_name"],)).fetchone()
        if not dept:
            return jsonify({"error": "Invalid department_name."}), 400
        updates.extend(["department_id = ?", "department_name = ?"])
        params.extend([dept["id"], dept["name"]])

    if "status" in data and data["status"] in VALID_DOCTOR_STATUSES:
        new_doc_status = data["status"]
        updates.append("status = ?")
        params.append(new_doc_status)
        if "is_available" not in data:
            auto_avail = 0 if new_doc_status in ("On Leave", "Off Duty") else 1
            updates.append("is_available = ?")
            params.append(auto_avail)

    if "is_available" in data:
        updates.append("is_available = ?")
        params.append(1 if int(data["is_available"]) else 0)

    if "max_daily_capacity" in data:
        updates.append("max_daily_capacity = ?")
        params.append(int(data["max_daily_capacity"]))

    if not updates:
        return jsonify({"error": "No valid update fields provided."}), 400

    updates.append("updated_at = datetime('now')")
    params.append(doctor_id)
    db.execute(f"UPDATE doctors SET {', '.join(updates)} WHERE doctor_id = ?", params)
    recalculate_doctor_queue(db, doctor_id)
    db.commit()
    return jsonify({"message": f"Doctor {doctor_id} updated and queue recalculated."})


# ---------------------------------------------------------------------------
# Strict MATLAB Prediction API
# ---------------------------------------------------------------------------
@app.route("/api/predict", methods=["POST"])
@require_auth_api
def api_predict():
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}

    required = [
        "department", "doctor_id", "appointment_time", "arrival_time",
        "patients_ahead", "doctor_status", "doctor_availability",
        "emergency_cases", "expected_consult_mins",
    ]
    missing = [k for k in required if k not in data or str(data[k]).strip() == ""]
    if missing:
        return jsonify({"error": f"Missing required prediction inputs: {', '.join(missing)}"}), 400

    payload = {
        "department": str(data["department"]).strip(),
        "doctor_id": str(data["doctor_id"]).strip(),
        "appointment_time": str(data["appointment_time"]).strip(),
        "arrival_time": str(data["arrival_time"]).strip(),
        "patients_ahead": int(data["patients_ahead"]),
        "doctor_status": str(data["doctor_status"]).strip(),
        "doctor_availability": int(data["doctor_availability"]),
        "emergency_cases": int(data["emergency_cases"]),
        "expected_consult_mins": float(data["expected_consult_mins"]),
    }

    try:
        result = predict_waiting_time_matlab(payload)
        db.execute(
            """
            INSERT INTO prediction_logs (
                department, doctor_id, appointment_time, arrival_time, patients_ahead,
                doctor_status, doctor_availability, emergency_cases, expected_consult_mins,
                predicted_wait_mins, expected_start_time, wait_category, model_used, status,
                requested_by_uid
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'success', ?)
            """,
            (
                payload["department"], payload["doctor_id"], payload["appointment_time"],
                payload["arrival_time"], payload["patients_ahead"], payload["doctor_status"],
                payload["doctor_availability"], payload["emergency_cases"], payload["expected_consult_mins"],
                result["predicted_wait_mins"], result["expected_consultation_start_time"],
                result["wait_category"], result["model_used"], u["unique_id"],
            ),
        )
        db.commit()
        return jsonify(result)
    except MatlabUnavailableError as exc:
        db.execute(
            """
            INSERT INTO prediction_logs (
                department, doctor_id, appointment_time, arrival_time, patients_ahead,
                doctor_status, doctor_availability, emergency_cases, expected_consult_mins,
                status, error_message, requested_by_uid
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'blocked_no_matlab', ?, ?)
            """,
            (
                payload["department"], payload["doctor_id"], payload["appointment_time"],
                payload["arrival_time"], payload["patients_ahead"], payload["doctor_status"],
                payload["doctor_availability"], payload["emergency_cases"], payload["expected_consult_mins"],
                str(exc), u["unique_id"],
            ),
        )
        db.commit()
        return jsonify({
            "error": str(exc),
            "strict_matlab_mode": True,
            "matlab_status": get_sanitized_matlab_status(include_staff_details=(u["role"] == "doctor")),
        }), 503
    except Exception as exc:
        return jsonify({"error": f"Prediction execution error: {exc}"}), 500


@app.route("/api/predictions/recent", methods=["GET"])
@require_auth_api
def api_recent_predictions():
    db = get_db()
    u = _current_session_user()
    if u["role"] == "doctor":
        rows = db.execute("SELECT * FROM prediction_logs ORDER BY id DESC LIMIT 12").fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM prediction_logs WHERE requested_by_uid = ? ORDER BY id DESC LIMIT 12",
            (u["unique_id"],),
        ).fetchall()
    return jsonify({"predictions": [dict(r) for r in rows]})


# ---------------------------------------------------------------------------
# Analytics & MATLAB Visualizations API (Doctor Only)
# ---------------------------------------------------------------------------
@app.route("/api/analytics", methods=["GET"])
@require_doctor_api
def api_analytics():
    db = get_db()
    audit = {}
    if os.path.isfile(config.AUDIT_PATH):
        with open(config.AUDIT_PATH, "r", encoding="utf-8") as f:
            audit = json.load(f)

    # SQLite operational aggregates for summary tables (charts remain strictly MATLAB-generated)
    dept_stats = db.execute(
        """
        SELECT department,
               COUNT(*) AS patient_count,
               ROUND(AVG(total_wait_mins), 2) AS avg_wait_mins,
               ROUND(AVG(registration_delay_mins), 2) AS avg_reg_delay_mins,
               ROUND(AVG(doctor_wait_mins), 2) AS avg_doc_wait_mins,
               ROUND(AVG(consultation_duration_mins), 2) AS avg_consult_mins,
               SUM(CASE WHEN wait_flag = 'Delay Alert' THEN 1 ELSE 0 END) AS delay_alerts
        FROM opd_visits
        GROUP BY department
        ORDER BY avg_wait_mins DESC
        """
    ).fetchall()

    hourly_stats = db.execute(
        """
        SELECT CAST(SUBSTR(checkin_time, 1, INSTR(checkin_time, ':') - 1) AS INTEGER) AS hour,
               COUNT(*) AS arrivals,
               ROUND(AVG(total_wait_mins), 2) AS avg_wait_mins
        FROM opd_visits
        GROUP BY hour
        ORDER BY hour ASC
        """
    ).fetchall()

    matlab_status = get_matlab_status()

    return jsonify({
        "dataset_audit": audit,
        "sqlite_department_stats": [dict(r) for r in dept_stats],
        "sqlite_hourly_stats": [dict(r) for r in hourly_stats],
        "matlab_status": matlab_status,
    })


@app.route("/api/matlab/run-pipeline", methods=["POST"])
@require_doctor_api
def api_run_matlab_pipeline():
    try:
        res = run_matlab_pipeline()
        return jsonify(res)
    except MatlabUnavailableError as exc:
        return jsonify({"error": str(exc), "matlab_status": exc.details}), 503
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ---------------------------------------------------------------------------
# Doctor Unique ID Issuance & Patient Self-Service Portal (Strict Isolation)
# ---------------------------------------------------------------------------
@app.route("/api/doctor/issued-ids", methods=["GET"])
@require_doctor_api
def api_list_issued_ids():
    db = get_db()
    rows = db.execute(
        """
        SELECT ua.id, ua.unique_id, ua.display_name AS patient_name, ua.department,
               ua.doctor_id, doc.doctor_name, ua.issued_by_doctor_id, ua.notes,
               ua.is_registered, ua.issued_at, ua.registered_at, ua.last_login_at,
               (SELECT q.token_number FROM opd_queue q WHERE q.patient_id = ua.unique_id ORDER BY q.id DESC LIMIT 1) AS latest_token,
               (SELECT q.status FROM opd_queue q WHERE q.patient_id = ua.unique_id ORDER BY q.id DESC LIMIT 1) AS latest_queue_status
        FROM user_accounts ua
        LEFT JOIN doctors doc ON doc.doctor_id = ua.doctor_id
        WHERE ua.role = 'patient'
        ORDER BY ua.id DESC
        LIMIT 50
        """
    ).fetchall()
    return jsonify({"issued_ids": [dict(r) for r in rows]})


@app.route("/api/doctor/issue-id", methods=["POST"])
@require_doctor_api
def api_doctor_issue_id():
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}

    patient_name = (data.get("patient_name") or "").strip()
    if not patient_name:
        return jsonify({"error": "Patient name is required to issue a Unique ID."}), 400

    issuer_doc_id = (data.get("doctor_id") or u.get("doctor_id") or "").strip()
    doc = db.execute("SELECT * FROM doctors WHERE doctor_id = ?", (issuer_doc_id,)).fetchone()
    if not doc:
        return jsonify({"error": "Assigned doctor not found."}), 404

    dept = (data.get("department") or doc["department_name"]).strip()
    requested_uid = normalize_unique_id(data.get("unique_id") or "")
    unique_id = requested_uid or generate_unique_patient_id(db)

    existing_uid = db.execute(
        "SELECT unique_id FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)",
        (unique_id,),
    ).fetchone()
    if existing_uid:
        return jsonify({"error": f"Unique ID '{unique_id}' is already issued."}), 409

    reg_type = (data.get("registration_type") or "Walk-in").strip()
    pay_type = (data.get("payment_type") or "Cash").strip()
    notes = (data.get("notes") or "").strip() or None
    check_in_now = bool(data.get("check_in_now", True))
    now = dt.datetime.now()
    visit_date = (data.get("visit_date") or now.strftime("%Y-%m-%d")).strip()
    arrival_time = (data.get("arrival_time") or now.strftime("%H:%M")).strip()
    appt_time = (data.get("appointment_time") or arrival_time).strip()
    emergency_cases = int(data.get("emergency_cases") or 0)
    is_emergency = 1 if (int(data.get("is_emergency") or 0) == 1 or emergency_cases > 0) else 0
    priority_level = (data.get("priority_level") or ("High" if is_emergency else "Normal")).strip()
    if priority_level not in VALID_PRIORITIES:
        priority_level = "Normal"

    db.execute(
        """
        INSERT INTO patients (patient_id, patient_name, department, doctor_id, doctor_name, registration_type, payment_type, data_source)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'live_entry')
        """,
        (unique_id, patient_name, dept, doc["doctor_id"], doc["doctor_name"], reg_type, pay_type),
    )
    db.execute(
        """
        INSERT INTO user_accounts (
            unique_id, role, display_name, department, doctor_id, issued_by_doctor_id, notes, is_registered
        ) VALUES (?, 'patient', ?, ?, ?, ?, ?, 0)
        """,
        (unique_id, patient_name, dept, doc["doctor_id"], u.get("doctor_id") or doc["doctor_id"], notes),
    )

    token_number = None
    est_wait = None
    if check_in_now:
        ahead = db.execute(
            "SELECT COUNT(*) FROM opd_queue WHERE doctor_id = ? AND status IN ('Waiting', 'In Consultation')",
            (doc["doctor_id"],),
        ).fetchone()[0]
        arr_hour = int(arrival_time.split(":")[0])
        shift = "Morning" if arr_hour < 12 else ("Afternoon" if arr_hour < 17 else "Evening")
        session_num = 1 if shift == "Morning" else (2 if shift == "Afternoon" else 3)
        is_peak = "Yes" if (9 <= arr_hour <= 11 or 17 <= arr_hour <= 19) else "No"
        day_name = dt.datetime.strptime(visit_date, "%Y-%m-%d").strftime("%A")
        token_number = generate_token_number(db, dept, visit_date)

        db.execute(
            """
            INSERT INTO opd_visits (
                patient_id, visit_date, day_of_week, department, doctor_id, doctor_name,
                registration_type, payment_type, appointment_time, checkin_time,
                is_peak_hour, shift, session_number, patients_ahead, doctor_status,
                doctor_availability, emergency_cases, queue_status, patient_status, data_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Waiting', 'Active', 'live_entry')
            """,
            (
                unique_id, visit_date, day_name, dept, doc["doctor_id"], doc["doctor_name"],
                reg_type, pay_type, appt_time, f"{arrival_time}:00" if len(arrival_time) == 5 else arrival_time,
                is_peak, shift, session_num, ahead, doc["status"], doc["is_available"], emergency_cases,
            ),
        )
        db.execute(
            """
            INSERT INTO opd_queue (
                token_number, patient_id, patient_name, visit_date, department, doctor_id, doctor_name,
                appointment_time, arrival_time, priority_level, is_emergency, patients_ahead, doctor_status,
                doctor_availability, emergency_cases, expected_consult_mins, status, is_synthetic
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Waiting', 0)
            """,
            (
                token_number, unique_id, patient_name, visit_date, dept, doc["doctor_id"], doc["doctor_name"],
                appt_time, arrival_time, priority_level, is_emergency, ahead, doc["status"],
                doc["is_available"], emergency_cases, doc["avg_consult_mins"],
            ),
        )
        recalculate_doctor_queue(db, doc["doctor_id"])
        q_row = db.execute("SELECT estimated_wait_mins FROM opd_queue WHERE token_number = ? AND visit_date = ?", (token_number, visit_date)).fetchone()
        est_wait = q_row["estimated_wait_mins"] if q_row else None

    db.commit()
    return jsonify({
        "message": f"Issued Unique ID {unique_id} for {patient_name}" + (f" (Token {token_number})" if token_number else "") + ".",
        "unique_id": unique_id,
        "patient_name": patient_name,
        "department": dept,
        "doctor_id": doc["doctor_id"],
        "doctor_name": doc["doctor_name"],
        "token_number": token_number,
        "estimated_wait_mins": est_wait,
    }), 201


@app.route("/api/my-records", methods=["GET"])
@require_auth_api
def api_my_records():
    """Strict self-scoped endpoint returning ONLY the signed-in user's own Unique ID records."""
    u = _current_session_user()
    db = get_db()
    uid = u["unique_id"]

    if u["role"] == "doctor":
        return jsonify({
            "account": u,
            "active_queue": None,
            "visits": [],
            "message": "Doctor session active. Use Doctor Queue & Records views.",
        })

    recalculate_all_queues(db)
    acct = db.execute(
        """
        SELECT ua.unique_id, ua.role, ua.display_name, ua.department, ua.doctor_id,
               ua.issued_by_doctor_id, ua.notes, ua.issued_at, ua.registered_at,
               doc.doctor_name, doc.specialization, doc.status AS doctor_status,
               doc.is_available AS doctor_available, doc.estimated_available_time
        FROM user_accounts ua
        LEFT JOIN doctors doc ON doc.doctor_id = ua.doctor_id
        WHERE ua.unique_id = ?
        """,
        (uid,),
    ).fetchone()
    if not acct:
        return jsonify({"error": "Account record not found."}), 404

    active_queue = db.execute(
        """
        SELECT q.token_number, q.patient_id, q.patient_name, q.visit_date, q.department,
               q.doctor_id, q.doctor_name, q.appointment_time, q.arrival_time,
               q.priority_level, q.is_emergency, q.patients_ahead,
               q.estimated_wait_mins, q.actual_wait_mins, q.estimated_start_time,
               q.wait_category, q.delay_alert, q.delay_reason, q.status,
               d.status AS live_doctor_status, d.is_available AS live_doctor_available,
               d.estimated_available_time AS doctor_estimated_available_time
        FROM opd_queue q
        LEFT JOIN doctors d ON d.doctor_id = q.doctor_id
        WHERE q.patient_id = ? AND q.status IN ('Waiting', 'In Consultation')
        ORDER BY q.id DESC LIMIT 1
        """,
        (uid,),
    ).fetchone()

    visits = db.execute(
        """
        SELECT visit_date, day_of_week, department, doctor_id, doctor_name,
               registration_type, payment_type, appointment_time, checkin_time,
               doctor_entry_time, exit_time, total_wait_mins,
               consultation_duration_mins, shift, wait_flag, queue_status, patient_status
        FROM opd_visits
        WHERE patient_id = ?
        ORDER BY visit_date DESC, id DESC
        """,
        (uid,),
    ).fetchall()

    resp = jsonify({
        "account": dict(acct),
        "active_queue": dict(active_queue) if active_queue else None,
        "visits": [dict(v) for v in visits],
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/my-checkin", methods=["POST"])
@require_auth_api
def api_my_checkin():
    """Allow a signed-in patient to check in strictly for their own Unique ID."""
    u = _current_session_user()
    if u["role"] != "patient":
        return jsonify({"error": "Self check-in is for patient accounts."}), 400

    db = get_db()
    uid = u["unique_id"]
    data = request.get_json(silent=True) or {}
    acct = db.execute("SELECT * FROM user_accounts WHERE unique_id = ?", (uid,)).fetchone()
    pat = db.execute("SELECT * FROM patients WHERE patient_id = ?", (uid,)).fetchone()
    if not acct or not pat:
        return jsonify({"error": "Patient profile not found."}), 404

    now = dt.datetime.now()
    visit_date = now.strftime("%Y-%m-%d")
    dup = check_duplicate_active_queue(db, uid, visit_date)
    if dup:
        return jsonify({"error": f"You already have an active queue token ({dup['token_number']}) today."}), 409

    dept = (data.get("department") or pat["department"]).strip()
    doc_id = (data.get("doctor_id") or pat["doctor_id"]).strip()
    doc = db.execute("SELECT * FROM doctors WHERE doctor_id = ?", (doc_id,)).fetchone()
    if not doc:
        return jsonify({"error": "Selected doctor not found."}), 404

    arrival_time = now.strftime("%H:%M")
    appt_time = (data.get("appointment_time") or arrival_time).strip()
    ahead = db.execute(
        "SELECT COUNT(*) FROM opd_queue WHERE doctor_id = ? AND status IN ('Waiting', 'In Consultation')",
        (doc["doctor_id"],),
    ).fetchone()[0]
    arr_hour = now.hour
    shift = "Morning" if arr_hour < 12 else ("Afternoon" if arr_hour < 17 else "Evening")
    session_num = 1 if shift == "Morning" else (2 if shift == "Afternoon" else 3)
    is_peak = "Yes" if (9 <= arr_hour <= 11 or 17 <= arr_hour <= 19) else "No"
    day_name = now.strftime("%A")
    token_number = generate_token_number(db, dept, visit_date)

    db.execute(
        """
        INSERT INTO opd_visits (
            patient_id, visit_date, day_of_week, department, doctor_id, doctor_name,
            registration_type, payment_type, appointment_time, checkin_time,
            is_peak_hour, shift, session_number, patients_ahead, doctor_status,
            doctor_availability, emergency_cases, queue_status, patient_status, data_source
        ) VALUES (?, ?, ?, ?, ?, ?, 'Online', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'Waiting', 'Active', 'live_entry')
        """,
        (
            uid, visit_date, day_name, dept, doc["doctor_id"], doc["doctor_name"],
            pat["payment_type"], appt_time, f"{arrival_time}:00",
            is_peak, shift, session_num, ahead, doc["status"], doc["is_available"],
        ),
    )
    db.execute(
        """
        INSERT INTO opd_queue (
            token_number, patient_id, patient_name, visit_date, department, doctor_id, doctor_name,
            appointment_time, arrival_time, priority_level, is_emergency, patients_ahead, doctor_status,
            doctor_availability, emergency_cases, expected_consult_mins, status, is_synthetic
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Normal', 0, ?, ?, ?, 0, ?, 'Waiting', 0)
        """,
        (
            token_number, uid, acct["display_name"], visit_date, dept, doc["doctor_id"], doc["doctor_name"],
            appt_time, arrival_time, ahead, doc["status"], doc["is_available"], doc["avg_consult_mins"],
        ),
    )
    recalculate_doctor_queue(db, doc["doctor_id"])
    db.commit()
    return jsonify({"message": f"Checked in cleanly with Token {token_number}.", "token_number": token_number}), 201


@app.route("/api/patients/<patient_id>/discharge", methods=["POST"])
@require_doctor_api
def api_discharge_patient(patient_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    consult_mins = data.get("consult_mins")
    result = discharge_patient_record(db, patient_id=patient_id, consult_mins=consult_mins)
    if not result:
        return jsonify({"error": f"No patient record found for {patient_id}."}), 404
    db.commit()
    return jsonify({
        "message": f"Patient {result['patient_name']} ({patient_id}) discharged at {result['exit_time']}.",
        "discharge": result,
    })


@app.route("/api/queue/<int:queue_id>/discharge", methods=["POST"])
@require_doctor_api
def api_discharge_queue_item(queue_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    consult_mins = data.get("consult_mins")
    result = discharge_patient_record(db, queue_id=queue_id, consult_mins=consult_mins)
    if not result:
        return jsonify({"error": f"Queue entry {queue_id} not found."}), 404
    db.commit()
    return jsonify({
        "message": f"Token {result['token_number'] or queue_id} ({result['patient_name']}) discharged at {result['exit_time']}.",
        "discharge": result,
    })


@app.route("/api/live-status", methods=["GET"])
@require_doctor_api
def api_live_status():
    db = get_db()

    visit_active = db.execute("SELECT COUNT(*) FROM opd_visits WHERE patient_status = 'Active'").fetchone()[0]
    visit_discharged = db.execute("SELECT COUNT(*) FROM opd_visits WHERE patient_status = 'Discharged'").fetchone()[0]
    visit_cancelled = db.execute("SELECT COUNT(*) FROM opd_visits WHERE patient_status = 'Cancelled'").fetchone()[0]
    sim_active = db.execute(
        "SELECT COUNT(*) FROM opd_queue WHERE is_synthetic = 1 AND status IN ('Waiting', 'In Consultation')"
    ).fetchone()[0]
    sim_discharged = db.execute(
        "SELECT COUNT(*) FROM opd_queue WHERE is_synthetic = 1 AND status = 'Completed'"
    ).fetchone()[0]

    active_count = int(visit_active + sim_active)
    discharged_count = int(visit_discharged + sim_discharged)
    total_count = int(active_count + discharged_count + visit_cancelled)

    by_department = db.execute(
        """
        SELECT department,
               COUNT(*) AS total,
               SUM(CASE WHEN patient_status = 'Active' THEN 1 ELSE 0 END) AS active,
               SUM(CASE WHEN patient_status = 'Discharged' THEN 1 ELSE 0 END) AS discharged,
               ROUND(AVG(total_wait_mins), 2) AS avg_wait_mins,
               ROUND(AVG(consultation_duration_mins), 2) AS avg_consult_mins
        FROM opd_visits
        GROUP BY department
        ORDER BY total DESC
        """
    ).fetchall()

    by_hour = db.execute(
        """
        SELECT CAST(SUBSTR(checkin_time, 1, INSTR(checkin_time, ':') - 1) AS INTEGER) AS hour,
               COUNT(*) AS arrivals,
               SUM(CASE WHEN patient_status = 'Active' THEN 1 ELSE 0 END) AS active,
               ROUND(AVG(total_wait_mins), 2) AS avg_wait_mins
        FROM opd_visits
        WHERE INSTR(checkin_time, ':') > 0
        GROUP BY hour
        ORDER BY hour ASC
        """
    ).fetchall()

    by_doctor = db.execute(
        """
        SELECT d.doctor_id,
               d.doctor_name,
               d.department_name AS department,
               d.status,
               d.is_available,
               COUNT(v.id) AS total_consultations,
               SUM(CASE WHEN v.patient_status = 'Active' THEN 1 ELSE 0 END) AS active_visits,
               ROUND(AVG(v.total_wait_mins), 2) AS avg_wait_mins,
               (SELECT COUNT(*) FROM opd_queue q WHERE q.doctor_id = d.doctor_id AND q.status IN ('Waiting', 'In Consultation')) AS live_queue_count
        FROM doctors d
        LEFT JOIN opd_visits v ON v.doctor_id = d.doctor_id
        GROUP BY d.doctor_id
        ORDER BY total_consultations DESC, d.doctor_name ASC
        """
    ).fetchall()

    by_reg_type = db.execute(
        """
        SELECT registration_type,
               COUNT(*) AS total,
               SUM(CASE WHEN patient_status = 'Active' THEN 1 ELSE 0 END) AS active,
               ROUND(AVG(total_wait_mins), 2) AS avg_wait_mins
        FROM opd_visits
        GROUP BY registration_type
        ORDER BY total DESC
        """
    ).fetchall()

    by_peak_hour = db.execute(
        """
        SELECT CASE WHEN UPPER(TRIM(COALESCE(is_peak_hour, 'No'))) = 'YES' THEN 'Yes' ELSE 'No' END AS is_peak_hour,
               COUNT(*) AS total,
               SUM(CASE WHEN patient_status = 'Active' THEN 1 ELSE 0 END) AS active,
               ROUND(AVG(total_wait_mins), 2) AS avg_wait_mins
        FROM opd_visits
        GROUP BY 1
        ORDER BY is_peak_hour ASC
        """
    ).fetchall()

    pred_count = db.execute("SELECT COUNT(*) FROM prediction_logs").fetchone()[0]

    payload = {
        "updated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "counts": {
            "active": active_count,
            "discharged": discharged_count,
            "cancelled": int(visit_cancelled),
            "total": total_count,
            "visits_total": int(visit_active + visit_discharged + visit_cancelled),
            "queue_active": int(
                db.execute("SELECT COUNT(*) FROM opd_queue WHERE status IN ('Waiting', 'In Consultation')").fetchone()[0]
            ),
            "predictions_logged": int(pred_count),
        },
        "by_department": [dict(r) for r in by_department],
        "by_hour": [dict(r) for r in by_hour],
        "by_doctor": [dict(r) for r in by_doctor],
        "by_registration_type": [dict(r) for r in by_reg_type],
        "by_peak_hour": [dict(r) for r in by_peak_hour],
        "matlab_status": get_matlab_status(),
    }
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/api/export-opd", methods=["GET"])
@require_doctor_api
def api_export_opd():
    db = get_db()
    fmt = (request.args.get("format") or "csv").strip().lower()
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    if fmt == "xlsx":
        content = build_opd_xlsx_bytes(db)
        return Response(
            content,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="smart_opd_export_{stamp}.xlsx"',
                "Cache-Control": "no-store",
            },
        )
    content = build_opd_csv_bytes(db)
    return Response(
        content,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="smart_opd_export_{stamp}.csv"',
            "Cache-Control": "no-store",
        },
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
