"""Smart OPD - Python Flask Backend & REST API."""

import datetime as dt
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from functools import wraps
from flask import Flask, Response, g, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

import config
from db.database import DB_INTEGRITY_ERRORS
from db.init_db import build_database, mins_to_hhmm, parse_time_to_mins
from services.auth_service import (
    STAFF_ROLES,
    VALID_ROLES,
    authenticate_account,
    bootstrap_super_admin,
    change_account_password,
    confirm_password_reset,
    create_doctor_by_admin,
    create_hospital_admin_account,
    generate_unique_patient_id,
    issue_password_reset_token,
    normalize_unique_id,
    record_audit_log,
    request_self_password_reset,
    request_self_service_otp,
    signup_patient_with_issued_id,
    sync_single_doctor_account,
    update_account_governance_status,
    verify_self_service_otp,
)
from services.super_admin_service import (
    create_hospital,
    create_super_admin_backup,
    export_db_table_csv,
    get_record_with_relationships,
    get_sanitized_system_config,
    get_super_admin_overview,
    list_audit_logs,
    list_db_tables_summary,
    list_governance_users,
    list_hospitals,
    list_verified_backups,
    query_db_table_records,
    restore_super_admin_backup,
    update_db_record_safe,
    update_hospital,
)
from services.catalog_service import DEPARTMENT_CHECKUPS_CATALOG
from services.treatments_service import (
    get_treatments_payload,
    resolve_treatment,
)
from services.schedule_service import (
    add_doctor_leave,
    get_available_dates_and_slots,
    get_doctor_schedules,
    remove_doctor_leave,
    upsert_doctor_schedule,
)
from services.appointments_service import (
    VALID_APPOINTMENT_STATUSES,
    book_appointment,
    checkin_confirmed_appointment,
    list_appointments,
    reschedule_appointment,
    update_appointment_status,
)
from services.medical_records_service import (
    add_consultation_with_prescription,
    get_full_medical_history,
    save_uploaded_medical_report,
    search_patients_for_records,
    upsert_medical_profile,
)
from services.billing_service import (
    create_invoice,
    gather_chargeable_items_for_patient,
    get_invoice_detail,
    list_invoices,
    record_invoice_payment,
)
from services.pharmacy_service import (
    add_or_update_medicine,
    dispense_against_prescription,
    get_pharmacy_overview,
    record_stock_purchase,
)
from services.lab_service import (
    VALID_LAB_STATUSES,
    add_lab_test,
    create_lab_request,
    list_lab_requests,
    list_lab_tests,
    update_lab_request_status,
    upload_lab_report,
)
from services.export_service import build_opd_csv_bytes, build_opd_xlsx_bytes
from services.matlab_bridge import (
    MatlabUnavailableError,
    get_matlab_status,
    get_sanitized_matlab_status,
    predict_waiting_time_matlab,
    run_matlab_pipeline,
)
from services.predictive_analytics_service import get_predictive_analytics_payload
from services.storage_service import (
    StorageBackendError,
    StorageConfigurationError,
    read_report_bytes,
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

class _SensitiveLogFilter(logging.Filter):
    """Redact credentials, tokens, secrets, and sensitive payloads from server logs."""

    _PATTERN = re.compile(
        r"(password|passwd|secret_key|secret|reset_token|csrf_token|authorization|cookie)\s*[:=]\s*[^\s,;]+",
        flags=re.IGNORECASE,
    )

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = self._PATTERN.sub(lambda m: f"{m.group(1)}=[REDACTED]", msg)
            record.msg = redacted
            record.args = ()
        except Exception:
            pass
        return True


app = Flask(__name__, template_folder="templates", static_folder="static")
if config.IS_CLOUD_EPHEMERAL:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
app.secret_key = config.get_secret_key()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = config.SESSION_COOKIE_SECURE
app.config["PERMANENT_SESSION_LIFETIME"] = dt.timedelta(minutes=config.SESSION_TIMEOUT_MINS)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB upload cap

for _logger_name in ("", "werkzeug", app.logger.name):
    logging.getLogger(_logger_name).addFilter(_SensitiveLogFilter())


def _get_or_create_csrf_token() -> str:
    tok = session.get("csrf_token")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["csrf_token"] = tok
    return tok


def _client_ip() -> str:
    fwd = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return fwd or request.remote_addr or "unknown"


@app.context_processor
def inject_security_context():
    return {"csrf_token": _get_or_create_csrf_token()}


@app.before_request
def enforce_session_timeout_csrf_and_password_policy():
    if request.path.startswith("/static/"):
        return None

    # 1. Idle session expiration & real-time session_version / deactivation validation
    now_ts = int(time.time())
    if session.get("unique_id") and session.get("role"):
        last_ts = session.get("last_activity_ts")
        timeout_secs = config.SESSION_TIMEOUT_MINS * 60
        if last_ts is not None and (now_ts - int(last_ts)) > timeout_secs:
            uid = session.get("unique_id")
            role = session.get("role")
            try:
                db = get_db()
                record_audit_log(db, uid, role, "SESSION_EXPIRED", "session", uid, "Idle session expired")
                db.commit()
            except Exception:
                pass
            session.clear()
            if request.path.startswith("/api/"):
                return jsonify({"error": "Session expired due to inactivity. Please sign in again.", "session_expired": True}), 401
            return redirect(url_for("page_auth", mode="patient", reason="expired"))
        try:
            db = get_db()
            acct_chk = db.execute(
                "SELECT is_active, account_status, session_version, role, hospital_id FROM user_accounts WHERE UPPER(unique_id) = UPPER(?)",
                (session.get("unique_id"),),
            ).fetchone()
            sess_ver = int(session.get("session_version") or 1)
            db_ver = int(acct_chk["session_version"] or 1) if acct_chk else -1
            db_active = (int(acct_chk["is_active"]) if acct_chk["is_active"] is not None else 1) if acct_chk else 0
            db_status = (acct_chk["account_status"] or "active").strip().lower() if acct_chk else "missing"
            if not acct_chk or db_active == 0 or db_status != "active" or db_ver != sess_ver:
                uid = session.get("unique_id")
                role = session.get("role")
                record_audit_log(db, uid, role, "SESSION_INVALIDATED", "user_accounts", uid, f"status={db_status} ver={db_ver}/{sess_ver}")
                db.commit()
                session.clear()
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Your session was invalidated (password reset or account status change). Please sign in again.", "session_invalidated": True}), 401
                return redirect(url_for("page_auth", mode="patient", reason="invalidated"))
        except Exception:
            pass
        session["last_activity_ts"] = now_ts
        session.permanent = True

    # 2. CSRF protection on all state-changing requests
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        expected = session.get("csrf_token") or ""
        provided = (
            request.headers.get("X-CSRF-Token")
            or request.form.get("csrf_token")
            or ""
        ).strip()
        if not expected or not provided or not hmac.compare_digest(str(expected), str(provided)):
            try:
                u = _current_session_user()
                db = get_db()
                record_audit_log(db, u.get("unique_id") or "anonymous", u.get("role") or "anonymous", "CSRF_REJECTED", "http", request.path, f"method={request.method}")
                db.commit()
            except Exception:
                pass
            return jsonify({"error": "CSRF security validation failed. Refresh the page and retry."}), 403

    # 3. Enforce mandatory password change for flagged default/reset accounts before clinical/app access
    if session.get("must_change_password") and session.get("unique_id"):
        allowed_api = {
            "/api/auth/change-password",
            "/api/auth/logout",
            "/api/auth/me",
            "/api/auth/csrf-token",
            "/api/health",
        }
        if request.path.startswith("/api/"):
            if request.path not in allowed_api:
                return jsonify({
                    "error": "Default or temporary password change is required before accessing application APIs.",
                    "must_change_password": True,
                }), 403
        elif request.path not in ("/auth.html", "/index.html", "/"):
            return redirect(url_for("page_auth", mode="change-password"))
    return None


@app.after_request
def apply_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; font-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self';",
    )
    if request.is_secure or config.FORCE_HSTS:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def _safe_send_upload(stored_filename: str, download_name: str):
    """Serve private reports safely from Supabase Storage (sb://) or local UPLOADS_DIR without path traversal."""
    if not stored_filename:
        return jsonify({"error": "Report file not found."}), 404
    try:
        raw_bytes, ctype = read_report_bytes(stored_filename)
    except ValueError:
        return jsonify({"error": "Invalid report path."}), 403
    except (StorageConfigurationError, StorageBackendError) as exc:
        return jsonify({"error": str(exc)}), 503

    if raw_bytes is None:
        return jsonify({"error": "Report file not found in storage."}), 404

    safe_dl = re.sub(r'[^A-Za-z0-9._-]', '_', os.path.basename(download_name or stored_filename))
    return Response(
        raw_bytes,
        mimetype=ctype or "application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_dl}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


def _current_session_user() -> dict:
    role = session.get("role")
    uid = session.get("unique_id")
    if not role or not uid:
        return {"authenticated": False, "role": None, "unique_id": None, "doctor_id": None, "hospital_id": None, "display_name": None, "department": None, "must_change_password": False}
    return {
        "authenticated": True,
        "role": role,
        "unique_id": uid,
        "doctor_id": session.get("doctor_id"),
        "hospital_id": session.get("hospital_id") or "HOSP-001",
        "display_name": session.get("display_name") or uid,
        "department": session.get("department"),
        "must_change_password": bool(session.get("must_change_password")),
    }


def _role_matches(user_role: str, allowed_roles: tuple) -> bool:
    if user_role in allowed_roles:
        return True
    # Super Admin retains system-wide oversight across Hospital Admin modules unless explicitly excluded
    if user_role == "super_admin" and "admin" in allowed_roles:
        return True
    return False


def require_auth_api(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        u = _current_session_user()
        if not u["authenticated"]:
            return jsonify({"error": "Authentication required. Please sign in with your Unique ID or Doctor credentials."}), 401
        return fn(*args, **kwargs)
    return wrapper


def require_roles_api(*allowed_roles):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            u = _current_session_user()
            if not u["authenticated"]:
                return jsonify({"error": "Authentication required. Please sign in cleanly."}), 401
            if not _role_matches(u["role"], allowed_roles):
                try:
                    db = get_db()
                    record_audit_log(db, u["unique_id"], u["role"], "ACCESS_DENIED", "api", request.path, f"required={','.join(allowed_roles)}")
                    db.commit()
                except Exception:
                    pass
                return jsonify({"error": f"Access restricted. Required role: {', '.join(allowed_roles)}."}), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def require_doctor_api(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        u = _current_session_user()
        if not u["authenticated"]:
            return jsonify({"error": "Clinical staff authentication required. Please sign in as a Doctor."}), 401
        if u["role"] not in ("doctor", "admin", "super_admin"):
            return jsonify({"error": "Access restricted to authenticated clinical staff. Patients can only access their own records."}), 403
        return fn(*args, **kwargs)
    return wrapper


def _default_home_for_role(role: str) -> str:
    return {
        "super_admin": "/super-admin.html",
        "admin": "/dashboard.html",
        "doctor": "/queue.html",
        "receptionist": "/queue.html",
        "pharmacist": "/pharmacy.html",
        "lab_tech": "/laboratory.html",
        "patient": "/patient-portal.html",
    }.get(role, "/index.html")


def _roles_page_guard(template_name: str, page_path: str, *allowed_roles):
    u = _current_session_user()
    if not u["authenticated"]:
        return redirect(url_for("page_auth", mode="doctor", next=page_path))
    if not _role_matches(u["role"], allowed_roles):
        return redirect(_default_home_for_role(u["role"]))
    return render_template(template_name)


def _doctor_page_guard(template_name: str, page_path: str):
    return _roles_page_guard(template_name, page_path, "doctor", "admin", "super_admin")


def get_db():
    if "db" not in g:
        if config.USE_SQLALCHEMY_DAL:
            from db.database import open_adapted_connection
            g.db = open_adapted_connection()
        else:
            conn = sqlite3.connect(config.DB_PATH)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        if exception is not None and hasattr(db, "rollback"):
            try:
                db.rollback()
            except Exception:
                pass
        db.close()


# Ensure SQLite DB exists and schema upgrades are applied on startup (SQLite remains active until explicit PostgreSQL cutover)
if not config.USE_SQLALCHEMY_DAL:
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
    return _roles_page_guard("patients.html", "/patients.html", "doctor", "admin", "receptionist")


@app.route("/queue.html")
def page_queue():
    return _roles_page_guard("queue.html", "/queue.html", "doctor", "admin", "receptionist")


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
        "database": "postgresql" if (config.USE_SQLALCHEMY_DAL and config.get_database_url().startswith("postgresql")) else "sqlite",
        "visits_count": visits_count,
        "auth": u,
        "matlab": get_sanitized_matlab_status(include_staff_details=(u["role"] in ("doctor", "admin", "super_admin"))),
    })


@app.route("/api/public/catalog", methods=["GET"])
def api_public_catalog():
    """Public landing endpoint: hospital overview, Checkups & Treatments catalog, aggregate operational counts (no PII)."""
    db = get_db()
    agg = db.execute(
        """
        SELECT COUNT(*) AS total_visits_served,
               ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 1) AS avg_waiting_time,
               ROUND(CAST(AVG(consultation_duration_mins) AS NUMERIC), 1) AS avg_consult_duration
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
    t_data = get_treatments_payload(db)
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
            "treatment_departments_count": t_data["departments_count"],
            "treatments_count": t_data["treatments_count"],
            "services_count": t_data["services_count"],
        },
        "departments": [dict(r) for r in depts],
        "catalog": t_data["departments"],
        "services": t_data["services"],
        "checkups_overview": DEPARTMENT_CHECKUPS_CATALOG,
    })


@app.route("/api/treatments", methods=["GET"])
def api_get_treatments():
    """Return all 8 OPD departments, 51 treatments, and 9 additional OPD services with search/filter."""
    db = get_db()
    dept = request.args.get("department", "").strip()
    q = request.args.get("q", "").strip()
    return jsonify(get_treatments_payload(db, department=dept, query=q))


@app.route("/api/auth/csrf-token", methods=["GET"])
def api_csrf_token():
    return jsonify({"csrf_token": _get_or_create_csrf_token()})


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
        consent_given=data.get("consent_given", True),
        email=data.get("email"),
        mobile=data.get("mobile"),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]

    session.clear()
    session.permanent = True
    session["role"] = "patient"
    session["unique_id"] = acct["unique_id"]
    session["doctor_id"] = None
    session["hospital_id"] = acct.get("hospital_id") or "HOSP-001"
    session["session_version"] = int(acct.get("session_version") or 1)
    session["display_name"] = acct["display_name"]
    session["department"] = acct["department"]
    session["must_change_password"] = False
    session["last_activity_ts"] = int(time.time())
    csrf_tok = _get_or_create_csrf_token()

    return jsonify({
        "message": f"Account activated for Unique ID {acct['unique_id']}. Welcome, {acct['display_name']}.",
        "user": _current_session_user(),
        "csrf_token": csrf_tok,
        "redirect": "/patient-portal.html",
    }), 201


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    db = get_db()
    data = request.get_json(silent=True) or {}
    login_id = data.get("unique_id") or data.get("login_id") or data.get("doctor_id") or ""
    password = data.get("password") or ""
    expected_role = (data.get("role") or "").strip().lower() or None
    if expected_role not in (None, "patient", "doctor", "staff", "admin", "super_admin", "receptionist", "pharmacist", "lab_tech"):
        expected_role = None

    acct, err = authenticate_account(db, login_id, password, expected_role=expected_role, client_ip=_client_ip())
    if err:
        return jsonify({"error": err[0]}), err[1]

    must_change = bool(int(acct.get("must_change_password") or 0))
    session.clear()
    session.permanent = True
    session["role"] = acct["role"]
    session["unique_id"] = acct["unique_id"]
    session["doctor_id"] = acct["doctor_id"] if acct["role"] == "doctor" else None
    session["hospital_id"] = acct.get("hospital_id") or "HOSP-001"
    session["session_version"] = int(acct.get("session_version") or 1)
    session["display_name"] = acct["display_name"]
    session["department"] = acct["department"]
    session["must_change_password"] = must_change
    session["last_activity_ts"] = int(time.time())
    csrf_tok = _get_or_create_csrf_token()

    if must_change:
        return jsonify({
            "message": "Security policy requires updating your temporary or default password before proceeding.",
            "must_change_password": True,
            "user": _current_session_user(),
            "csrf_token": csrf_tok,
            "redirect": "/auth.html?mode=change-password",
        })

    redirect_target = _default_home_for_role(acct["role"])
    return jsonify({
        "message": f"Signed in as {acct['display_name']} ({acct['role'].replace('_', ' ').title()}).",
        "must_change_password": False,
        "user": _current_session_user(),
        "csrf_token": csrf_tok,
        "redirect": redirect_target,
    })


@app.route("/api/auth/change-password", methods=["POST"])
@require_auth_api
def api_auth_change_password():
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    updated, err = change_account_password(
        db,
        unique_id=u["unique_id"],
        current_password=data.get("current_password") or "",
        new_password=data.get("new_password") or "",
        confirm_password=data.get("confirm_password"),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]

    session["must_change_password"] = False
    session["session_version"] = int(updated.get("session_version") or 1)
    session["last_activity_ts"] = int(time.time())
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify({
        "message": "Password updated cleanly. You now have full authorized access.",
        "csrf_token": session["csrf_token"],
        "redirect": _default_home_for_role(updated["role"]),
    })


@app.route("/api/auth/password-reset/request", methods=["POST"])
def api_password_reset_request():
    db = get_db()
    data = request.get_json(silent=True) or {}
    request_self_password_reset(db, data.get("unique_id") or "", client_ip=_client_ip())
    return jsonify({
        "message": "If the User ID is registered, a password reset request has been logged for verification at the Hospital Admin or Reception Desk.",
    })


@app.route("/api/auth/password-reset/admin-issue", methods=["POST"])
@require_roles_api("super_admin", "admin", "doctor", "receptionist")
def api_password_reset_admin_issue():
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    res, err = issue_password_reset_token(
        db,
        raw_target_uid=data.get("unique_id") or "",
        actor_uid=u["unique_id"],
        actor_role=u["role"],
        client_ip=_client_ip(),
        actor_hospital_id=u.get("hospital_id"),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({
        "message": f"Single-use password reset token issued for {res['unique_id']}.",
        "reset": res,
    })


@app.route("/api/auth/password-reset/confirm", methods=["POST"])
def api_password_reset_confirm():
    db = get_db()
    data = request.get_json(silent=True) or {}
    res, err = confirm_password_reset(
        db,
        raw_uid=data.get("unique_id") or "",
        raw_token=data.get("reset_token") or "",
        new_password=data.get("new_password") or "",
        confirm_password=data.get("confirm_password"),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Password reset completed cleanly for {res['unique_id']}. You may now sign in."})


@app.route("/api/auth/forgot-password/request", methods=["POST"])
def api_forgot_password_request():
    db = get_db()
    data = request.get_json(silent=True) or {}
    res, err = request_self_service_otp(
        db,
        raw_uid=data.get("unique_id") or "",
        contact_value=data.get("contact") or data.get("email") or data.get("mobile") or "",
        client_ip=_client_ip(),
        otp_delivery_hook=getattr(app, "otp_delivery_hook", None),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify(res)


@app.route("/api/auth/forgot-password/verify-otp", methods=["POST"])
def api_forgot_password_verify_otp():
    db = get_db()
    data = request.get_json(silent=True) or {}
    res, err = verify_self_service_otp(
        db,
        raw_uid=data.get("unique_id") or "",
        otp_code=data.get("otp") or "",
        client_ip=_client_ip(),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": "OTP verified cleanly. Set your new strong password.", **res})


@app.route("/api/auth/forgot-password/confirm", methods=["POST"])
def api_forgot_password_confirm():
    db = get_db()
    data = request.get_json(silent=True) or {}
    res, err = confirm_password_reset(
        db,
        raw_uid=data.get("unique_id") or "",
        raw_token=data.get("reset_token") or "",
        new_password=data.get("new_password") or "",
        confirm_password=data.get("confirm_password"),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Password reset completed cleanly for {res['unique_id']}. All prior sessions have been invalidated."})


@app.route("/api/auth/super-admin/bootstrap", methods=["POST"])
def api_super_admin_bootstrap():
    """Env-token-gated one-time setup endpoint; permanently disabled once initialized or if setup token is unset."""
    expected_setup_token = (os.environ.get("SMART_OPD_SETUP_TOKEN") or "").strip()
    data = request.get_json(silent=True) or {}
    provided_token = (data.get("setup_token") or request.headers.get("X-Setup-Token") or "").strip()
    if not expected_setup_token or not provided_token or not hmac.compare_digest(expected_setup_token, provided_token):
        return jsonify({"error": "Super Admin bootstrap requires valid SMART_OPD_SETUP_TOKEN authorization."}), 403

    db = get_db()
    res, err = bootstrap_super_admin(
        db,
        unique_id=data.get("unique_id") or "SUPER-01",
        display_name=data.get("display_name") or "",
        password=data.get("password") or "",
        email=data.get("email") or "",
        mobile=data.get("mobile") or "",
        confirm_password=data.get("confirm_password"),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Super Admin '{res['unique_id']}' initialized cleanly.", "super_admin": res}), 201


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    u = _current_session_user()
    if u["authenticated"]:
        try:
            db = get_db()
            record_audit_log(db, u["unique_id"], u["role"], "LOGOUT", "session", u["unique_id"], "Signed out cleanly")
            db.commit()
        except Exception:
            pass
    session.clear()
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify({"message": "Signed out cleanly.", "csrf_token": session["csrf_token"], "redirect": "/index.html"})


@app.route("/api/departments", methods=["GET"])
def api_departments():
    db = get_db()
    rows = db.execute(
        """
        SELECT d.id, d.name, d.code, d.floor, d.avg_consult_mins,
               COUNT(v.id) AS total_visits,
               ROUND(CAST(AVG(v.total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins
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
            ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 2) AS avg_waiting_time,
            ROUND(CAST(AVG(consultation_duration_mins) AS NUMERIC), 2) AS avg_consult_duration,
            SUM(CASE WHEN total_wait_mins >= 60 THEN 1 ELSE 0 END) AS delay_alert_count,
            ROUND(CAST(100.0 * SUM(CASE WHEN patient_satisfied = 'Yes' THEN 1 ELSE 0 END) / (CASE WHEN COUNT(*) > 0 THEN COUNT(*) ELSE 1 END) AS NUMERIC), 1) AS satisfaction_rate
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
            ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins,
            ROUND(CAST(AVG(consultation_duration_mins) AS NUMERIC), 2) AS avg_consult_mins,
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
            ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins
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
               consultation_duration_mins, wait_flag, treatment_id, treatment_name, data_source
        FROM opd_visits
        ORDER BY id DESC
        LIMIT 15
        """
    ).fetchall()

    treatment_breakdown = db.execute(
        """
        SELECT COALESCE(treatment_id, '') AS treatment_id,
               COALESCE(treatment_name, 'General Consultation') AS treatment_name,
               department,
               COUNT(*) AS visit_count
        FROM opd_visits
        WHERE treatment_name IS NOT NULL AND treatment_name != ''
        GROUP BY treatment_id, treatment_name, department
        ORDER BY visit_count DESC
        LIMIT 15
        """
    ).fetchall()

    t_summary = get_treatments_payload(db)

    appt_stats = db.execute(
        """
        SELECT
            SUM(CASE WHEN status IN ('Scheduled', 'Confirmed') THEN 1 ELSE 0 END) AS upcoming_appts,
            SUM(CASE WHEN status = 'Confirmed' THEN 1 ELSE 0 END) AS confirmed_appts,
            COUNT(*) AS total_appts
        FROM appointments
        """
    ).fetchone()
    bill_stats = db.execute(
        """
        SELECT
            COUNT(*) AS total_invoices,
            ROUND(CAST(COALESCE(SUM(amount_paid), 0) AS NUMERIC), 2) AS collected_inr,
            ROUND(CAST(COALESCE(SUM(balance_due), 0) AS NUMERIC), 2) AS pending_inr
        FROM invoices
        """
    ).fetchone()
    pharm_stats = db.execute(
        """
        SELECT
            COUNT(*) AS total_medicines,
            SUM(CASE WHEN available_stock <= reorder_level THEN 1 ELSE 0 END) AS low_stock_count
        FROM medicines
        """
    ).fetchone()
    lab_stats = db.execute(
        """
        SELECT
            SUM(CASE WHEN status IN ('Requested', 'Sample Collected', 'Processing', 'Completed') THEN 1 ELSE 0 END) AS pending_labs,
            SUM(CASE WHEN status = 'Report Released' THEN 1 ELSE 0 END) AS released_labs,
            COUNT(*) AS total_labs
        FROM lab_requests
        """
    ).fetchone()

    hospital_modules = {
        "upcoming_appts": int(appt_stats["upcoming_appts"] or 0),
        "confirmed_appts": int(appt_stats["confirmed_appts"] or 0),
        "total_appts": int(appt_stats["total_appts"] or 0),
        "total_invoices": int(bill_stats["total_invoices"] or 0),
        "billing_collected": float(bill_stats["collected_inr"] or 0),
        "billing_pending": float(bill_stats["pending_inr"] or 0),
        "total_medicines": int(pharm_stats["total_medicines"] or 0),
        "pharmacy_low_stock": int(pharm_stats["low_stock_count"] or 0),
        "pending_labs": int(lab_stats["pending_labs"] or 0),
        "released_labs": int(lab_stats["released_labs"] or 0),
        "total_labs": int(lab_stats["total_labs"] or 0),
    }

    return jsonify({
        "kpis": {
            "total_patients": summary["total_patients"] or 0,
            "avg_waiting_time": summary["avg_waiting_time"] or 0,
            "total_doctors": doc_summary["total_doctors"] or 0,
            "available_doctors": doc_summary["available_doctors"] or 0,
            "total_departments": total_depts,
            "total_treatments": t_summary["treatments_count"],
            "total_services": t_summary["services_count"],
            "avg_consult_duration": summary["avg_consult_duration"] or 0,
            "delay_alert_count": summary["delay_alert_count"] or 0,
            "satisfaction_rate": summary["satisfaction_rate"] or 0,
            "active_queue_count": active_queue_count,
        },
        "hospital_modules": hospital_modules,
        "department_load": [dict(r) for r in dept_load],
        "daily_arrivals": [dict(r) for r in reversed(daily_arrivals)],
        "wait_buckets": [dict(r) for r in wait_buckets],
        "recent_records": [dict(r) for r in recent_records],
        "treatment_breakdown": [dict(r) for r in treatment_breakdown],
    })


# ---------------------------------------------------------------------------
# Patients API (Clinical Staff Only + Strict Self-Isolation for /api/patients/<id>)
# ---------------------------------------------------------------------------
@app.route("/api/patients", methods=["GET"])
@require_roles_api("doctor", "admin", "receptionist")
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
               v.shift, v.wait_flag, v.treatment_id, v.treatment_name,
               v.queue_status, v.patient_status, v.data_source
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
    if u["role"] not in ("doctor", "admin", "receptionist") and normalize_unique_id(patient_id) != normalize_unique_id(u["unique_id"]):
        return jsonify({"error": "Access denied. You can only view records belonging to your own Unique ID."}), 403

    db = get_db()
    patient = db.execute("SELECT * FROM patients WHERE UPPER(patient_id) = UPPER(?)", (patient_id,)).fetchone()
    if not patient:
        return jsonify({"error": f"Patient {patient_id} not found"}), 404

    actual_pid = patient["patient_id"]
    record_audit_log(db, u["unique_id"], u["role"], "VIEW_PATIENT_RECORD", "patients", actual_pid, "Viewed patient detail")
    db.commit()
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
@require_roles_api("doctor", "admin", "receptionist")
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
        p_rows = db.execute("SELECT patient_id FROM patients WHERE patient_id LIKE 'P%'").fetchall()
        nums = [int(str(r[0])[1:]) for r in p_rows if len(str(r[0])) > 1 and str(r[0])[1:].isdigit()]
        next_num = (max(nums) if nums else 3500) + 1
        patient_id = f"P{next_num}"

    # Prevent duplicate active queue entry for same patient on same day
    dup = check_duplicate_active_queue(db, patient_id, visit_date)
    if dup:
        return jsonify({
            "error": f"Patient {patient_id} is already active in the queue (Token {dup['token_number']}, status: {dup['status']}).",
            "duplicate_token": dup["token_number"],
        }), 409

    patient_name = (data.get("patient_name") or "").strip()
    resolved_t = resolve_treatment(db, data.get("treatment_id"), data.get("treatment_name"))
    t_id = resolved_t["treatment_id"]
    t_name = resolved_t["treatment_name"]
    exp_consult = float(resolved_t["default_duration_mins"] or doc["avg_consult_mins"] or 16.0)

    existing = db.execute("SELECT * FROM patients WHERE patient_id = ?", (patient_id,)).fetchone()
    if not existing:
        if not patient_name:
            patient_name = f"OPD Patient {patient_id}"
        db.execute(
            """
            INSERT INTO patients (patient_id, patient_name, department, doctor_id, doctor_name, registration_type, payment_type, treatment_id, treatment_name, data_source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'live_entry')
            """,
            (patient_id, patient_name, dept, doc["doctor_id"], doc["doctor_name"], reg_type, pay_type, t_id, t_name),
        )
    else:
        if not patient_name:
            patient_name = existing["patient_name"]
        if t_name:
            db.execute(
                "UPDATE patients SET department = ?, doctor_id = ?, doctor_name = ?, treatment_id = ?, treatment_name = ? WHERE patient_id = ?",
                (dept, doc["doctor_id"], doc["doctor_name"], t_id, t_name, patient_id),
            )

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
            doctor_availability, emergency_cases, treatment_id, treatment_name,
            queue_status, patient_status, data_source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Waiting', 'Active', 'live_entry')
        """,
        (
            patient_id, visit_date, day_name, dept, doc["doctor_id"], doc["doctor_name"],
            reg_type, pay_type, appt_time, f"{arrival_time}:00" if len(arrival_time) == 5 else arrival_time,
            is_peak, shift, session_num, ahead, doc["status"], doc["is_available"], emergency_cases, t_id, t_name,
        ),
    )

    db.execute(
        """
        INSERT INTO opd_queue (
            token_number, patient_id, patient_name, visit_date, department, doctor_id, doctor_name,
            appointment_time, arrival_time, priority_level, is_emergency, patients_ahead, doctor_status,
            doctor_availability, emergency_cases, expected_consult_mins, treatment_id, treatment_name,
            estimated_wait_mins, estimated_start_time, wait_category, prediction_engine,
            status, is_synthetic
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Waiting', 0)
        """,
        (
            token_number, patient_id, patient_name, visit_date, dept, doc["doctor_id"], doc["doctor_name"],
            appt_time, arrival_time, priority_level, is_emergency, ahead, doc["status"], doc["is_available"],
            emergency_cases, exp_consult, t_id, t_name, est_wait, est_start, wait_cat, pred_engine,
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
        "department": dept,
        "treatment_id": t_id,
        "treatment_name": t_name,
        "priority_level": priority_level,
        "patients_ahead": q_created["patients_ahead"] if q_created else ahead,
        "estimated_wait_mins": q_created["estimated_wait_mins"] if q_created else est_wait,
        "prediction_engine": q_created["prediction_engine"] if q_created else pred_engine,
    }), 201


# ---------------------------------------------------------------------------
# Queue Management API (Point 4)
# ---------------------------------------------------------------------------
@app.route("/api/queue", methods=["GET"])
@require_roles_api("doctor", "admin", "receptionist")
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
               ROUND(CAST(AVG(CASE WHEN q.status = 'Waiting' THEN q.estimated_wait_mins END) AS NUMERIC), 1) AS avg_est_wait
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
@require_roles_api("doctor", "admin", "receptionist")
def api_add_to_queue():
    """Add an existing or new patient directly into the OPD Queue (prevents duplicates)."""
    return api_register_patient()


@app.route("/api/queue/<int:queue_id>/status", methods=["POST"])
@require_roles_api("doctor", "admin", "receptionist")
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
@require_roles_api("doctor", "admin", "receptionist")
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
               ROUND(CAST(AVG(v.total_wait_mins) AS NUMERIC), 2) AS avg_patient_wait_mins,
               ROUND(CAST(AVG(v.consultation_duration_mins) AS NUMERIC), 2) AS actual_avg_consult_mins,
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
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    doctor_name = (data.get("doctor_name") or "").strip()
    dept_name = (data.get("department_name") or "").strip()
    specialization = (data.get("specialization") or f"{dept_name} Specialist").strip()
    status = (data.get("status") or "Available").strip()
    is_available = int(data.get("is_available", 1))
    capacity = int(data.get("max_daily_capacity") or 30)
    hospital_id = normalize_unique_id(data.get("hospital_id") or u.get("hospital_id") or "HOSP-001")
    if u["role"] == "admin" and hospital_id != normalize_unique_id(u.get("hospital_id") or "HOSP-001"):
        return jsonify({"error": "Hospital Admin can only add doctors inside their authorized hospital."}), 403

    if not doctor_name or not dept_name:
        return jsonify({"error": "Doctor name and department are required."}), 400

    dept = db.execute("SELECT id FROM departments WHERE name = ?", (dept_name,)).fetchone()
    if not dept:
        return jsonify({"error": f"Department '{dept_name}' does not exist."}), 400

    d_rows = db.execute("SELECT doctor_id FROM doctors WHERE doctor_id LIKE 'DOC-%'").fetchall()
    d_nums = [int(str(r[0])[4:]) for r in d_rows if len(str(r[0])) > 4 and str(r[0])[4:].isdigit()]
    last_id = max(d_nums) if d_nums else None
    doctor_id = (data.get("doctor_id") or f"DOC-{(last_id or 117) + 1}").strip()
    email = (data.get("email") or "").strip() or None
    mobile = (data.get("mobile") or data.get("contact_phone") or "").strip() or "+91-20-4000-0100"

    try:
        db.execute(
            """
            INSERT INTO doctors (
                doctor_id, doctor_name, hospital_id, department_id, department_name,
                specialization, status, is_available, max_daily_capacity,
                contact_phone, email, account_status, created_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
            """,
            (doctor_id, doctor_name, hospital_id, dept["id"], dept_name, specialization, status, is_available, capacity, mobile, email, u["unique_id"]),
        )
        sync_single_doctor_account(
            db,
            doctor_id,
            doctor_name,
            dept_name,
            hospital_id=hospital_id,
            email=email,
            mobile=mobile,
            created_by=u["unique_id"],
        )
        record_audit_log(db, u["unique_id"], u["role"], "DOCTOR_CREATED", "doctors", doctor_id, f"hospital={hospital_id} dept={dept_name}")
        db.commit()
    except DB_INTEGRITY_ERRORS as exc:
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
    if u["role"] in ("doctor", "admin"):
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
               ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins,
               ROUND(CAST(AVG(registration_delay_mins) AS NUMERIC), 2) AS avg_reg_delay_mins,
               ROUND(CAST(AVG(doctor_wait_mins) AS NUMERIC), 2) AS avg_doc_wait_mins,
               ROUND(CAST(AVG(consultation_duration_mins) AS NUMERIC), 2) AS avg_consult_mins,
               SUM(CASE WHEN wait_flag = 'Delay Alert' THEN 1 ELSE 0 END) AS delay_alerts
        FROM opd_visits
        GROUP BY department
        ORDER BY avg_wait_mins DESC
        """
    ).fetchall()

    hourly_stats = db.execute(
        """
        SELECT CASE
                   WHEN SUBSTR(checkin_time, 2, 1) = ':' THEN CAST(SUBSTR(checkin_time, 1, 1) AS INTEGER)
                   ELSE CAST(SUBSTR(checkin_time, 1, 2) AS INTEGER)
               END AS hour,
               COUNT(*) AS arrivals,
               ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins
        FROM opd_visits
        WHERE checkin_time LIKE '%:%'
        GROUP BY 1
        ORDER BY 1 ASC
        """
    ).fetchall()

    treatment_stats = db.execute(
        """
        SELECT COALESCE(treatment_id, '') AS treatment_id,
               treatment_name,
               department,
               COUNT(*) AS visit_count,
               SUM(CASE WHEN patient_status = 'Active' THEN 1 ELSE 0 END) AS active_count
        FROM opd_visits
        WHERE treatment_name IS NOT NULL AND treatment_name != ''
        GROUP BY treatment_id, treatment_name, department
        ORDER BY visit_count DESC
        """
    ).fetchall()

    matlab_status = get_matlab_status()

    return jsonify({
        "dataset_audit": audit,
        "sqlite_department_stats": [dict(r) for r in dept_stats],
        "sqlite_hourly_stats": [dict(r) for r in hourly_stats],
        "sqlite_treatment_stats": [dict(r) for r in treatment_stats],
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
@require_roles_api("doctor", "admin", "receptionist")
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
@require_roles_api("doctor", "admin", "receptionist")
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

    resolved_t = resolve_treatment(db, data.get("treatment_id"), data.get("treatment_name"))
    t_id = resolved_t["treatment_id"]
    t_name = resolved_t["treatment_name"]

    db.execute(
        """
        INSERT INTO patients (patient_id, patient_name, department, doctor_id, doctor_name, registration_type, payment_type, treatment_id, treatment_name, data_source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'live_entry')
        """,
        (unique_id, patient_name, dept, doc["doctor_id"], doc["doctor_name"], reg_type, pay_type, t_id, t_name),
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
                doctor_availability, emergency_cases, treatment_id, treatment_name,
                queue_status, patient_status, data_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Waiting', 'Active', 'live_entry')
            """,
            (
                unique_id, visit_date, day_name, dept, doc["doctor_id"], doc["doctor_name"],
                reg_type, pay_type, appt_time, f"{arrival_time}:00" if len(arrival_time) == 5 else arrival_time,
                is_peak, shift, session_num, ahead, doc["status"], doc["is_available"], emergency_cases, t_id, t_name,
            ),
        )
        db.execute(
            """
            INSERT INTO opd_queue (
                token_number, patient_id, patient_name, visit_date, department, doctor_id, doctor_name,
                appointment_time, arrival_time, priority_level, is_emergency, patients_ahead, doctor_status,
                doctor_availability, emergency_cases, expected_consult_mins, treatment_id, treatment_name,
                status, is_synthetic
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Waiting', 0)
            """,
            (
                token_number, unique_id, patient_name, visit_date, dept, doc["doctor_id"], doc["doctor_name"],
                appt_time, arrival_time, priority_level, is_emergency, ahead, doc["status"],
                doc["is_available"], emergency_cases, float(resolved_t["default_duration_mins"] or doc["avg_consult_mins"]),
                t_id, t_name,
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
        "treatment_id": t_id,
        "treatment_name": t_name,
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
               q.wait_category, q.delay_alert, q.delay_reason, q.treatment_id, q.treatment_name, q.status,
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
               consultation_duration_mins, shift, wait_flag, treatment_id, treatment_name,
               queue_status, patient_status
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

    resolved_t = resolve_treatment(db, data.get("treatment_id") or pat["treatment_id"], data.get("treatment_name") or pat["treatment_name"])
    t_id = resolved_t["treatment_id"]
    t_name = resolved_t["treatment_name"]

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
            doctor_availability, emergency_cases, treatment_id, treatment_name,
            queue_status, patient_status, data_source
        ) VALUES (?, ?, ?, ?, ?, ?, 'Online', ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'Waiting', 'Active', 'live_entry')
        """,
        (
            uid, visit_date, day_name, dept, doc["doctor_id"], doc["doctor_name"],
            pat["payment_type"], appt_time, f"{arrival_time}:00",
            is_peak, shift, session_num, ahead, doc["status"], doc["is_available"], t_id, t_name,
        ),
    )
    db.execute(
        """
        INSERT INTO opd_queue (
            token_number, patient_id, patient_name, visit_date, department, doctor_id, doctor_name,
            appointment_time, arrival_time, priority_level, is_emergency, patients_ahead, doctor_status,
            doctor_availability, emergency_cases, expected_consult_mins, treatment_id, treatment_name,
            status, is_synthetic
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Normal', 0, ?, ?, ?, 0, ?, ?, ?, 'Waiting', 0)
        """,
        (
            token_number, uid, acct["display_name"], visit_date, dept, doc["doctor_id"], doc["doctor_name"],
            appt_time, arrival_time, ahead, doc["status"], doc["is_available"],
            float(resolved_t["default_duration_mins"] or doc["avg_consult_mins"]), t_id, t_name,
        ),
    )
    recalculate_doctor_queue(db, doc["doctor_id"])
    db.commit()
    return jsonify({"message": f"Checked in cleanly with Token {token_number}.", "token_number": token_number}), 201


@app.route("/api/patients/<patient_id>/discharge", methods=["POST"])
@require_roles_api("doctor", "admin", "receptionist")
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
@require_roles_api("doctor", "admin", "receptionist")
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
@require_roles_api("doctor", "admin", "receptionist")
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
               ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins,
               ROUND(CAST(AVG(consultation_duration_mins) AS NUMERIC), 2) AS avg_consult_mins
        FROM opd_visits
        GROUP BY department
        ORDER BY total DESC
        """
    ).fetchall()

    by_hour = db.execute(
        """
        SELECT CASE
                   WHEN SUBSTR(checkin_time, 2, 1) = ':' THEN CAST(SUBSTR(checkin_time, 1, 1) AS INTEGER)
                   ELSE CAST(SUBSTR(checkin_time, 1, 2) AS INTEGER)
               END AS hour,
               COUNT(*) AS arrivals,
               SUM(CASE WHEN patient_status = 'Active' THEN 1 ELSE 0 END) AS active,
               ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins
        FROM opd_visits
        WHERE checkin_time LIKE '%:%'
        GROUP BY 1
        ORDER BY 1 ASC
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
               ROUND(CAST(AVG(v.total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins,
               (SELECT COUNT(*) FROM opd_queue q WHERE q.doctor_id = d.doctor_id AND q.status IN ('Waiting', 'In Consultation')) AS live_queue_count
        FROM doctors d
        LEFT JOIN opd_visits v ON v.doctor_id = d.doctor_id
        GROUP BY d.id, d.doctor_id, d.doctor_name, d.department_name, d.status, d.is_available
        ORDER BY total_consultations DESC, d.doctor_name ASC
        """
    ).fetchall()

    by_reg_type = db.execute(
        """
        SELECT registration_type,
               COUNT(*) AS total,
               SUM(CASE WHEN patient_status = 'Active' THEN 1 ELSE 0 END) AS active,
               ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins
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
               ROUND(CAST(AVG(total_wait_mins) AS NUMERIC), 2) AS avg_wait_mins
        FROM opd_visits
        GROUP BY 1
        ORDER BY is_peak_hour ASC
        """
    ).fetchall()

    pred_count = db.execute("SELECT COUNT(*) FROM prediction_logs").fetchone()[0]

    by_treatment = db.execute(
        """
        SELECT COALESCE(treatment_id, '') AS treatment_id,
               COALESCE(treatment_name, 'General Consultation') AS treatment_name,
               department,
               COUNT(*) AS total,
               SUM(CASE WHEN patient_status = 'Active' THEN 1 ELSE 0 END) AS active
        FROM opd_visits
        WHERE treatment_name IS NOT NULL AND treatment_name != ''
        GROUP BY treatment_id, treatment_name, department
        ORDER BY total DESC
        LIMIT 12
        """
    ).fetchall()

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
        "by_treatment": [dict(r) for r in by_treatment],
        "matlab_status": get_matlab_status(),
    }
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/api/export-opd", methods=["GET"])
@require_doctor_api
def api_export_opd():
    db = get_db()
    u = _current_session_user()
    fmt = (request.args.get("format") or "csv").strip().lower()
    record_audit_log(db, u["unique_id"], u["role"], "EXPORT_OPD_DATA", "opd_visits", "bulk", f"format={fmt}")
    db.commit()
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


@app.route("/appointments.html")
def page_appointments():
    return _roles_page_guard("appointments.html", "/appointments.html", "patient", "doctor", "admin", "receptionist")


@app.route("/api/appointments/slots", methods=["GET"])
def api_appointment_slots():
    db = get_db()
    doctor_id = (request.args.get("doctor_id") or "").strip()
    date_str = (request.args.get("date") or "").strip() or None
    if not doctor_id:
        return jsonify({"error": "doctor_id is required."}), 400
    res = get_available_dates_and_slots(db, doctor_id, date_str=date_str, days_ahead=14)
    if res.get("error"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/appointments", methods=["GET"])
@require_roles_api("patient", "doctor", "admin", "receptionist")
def api_list_appointments():
    db = get_db()
    u = _current_session_user()
    filters = {
        "date": (request.args.get("date") or "").strip(),
        "department": (request.args.get("department") or "").strip(),
        "doctor_id": (request.args.get("doctor_id") or "").strip(),
        "status": (request.args.get("status") or "").strip(),
        "q": (request.args.get("q") or "").strip(),
    }
    rows = list_appointments(db, u["unique_id"], u["role"], filters)
    return jsonify({"appointments": rows, "statuses": list(VALID_APPOINTMENT_STATUSES)})


@app.route("/api/appointments", methods=["POST"])
@require_roles_api("patient", "doctor", "admin", "receptionist")
def api_create_appointment():
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    appt, err = book_appointment(db, data, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({
        "message": f"Appointment {appt['booking_ref']} confirmed for {appt['appointment_date']} at {appt['appointment_time']}.",
        "appointment": appt,
    }), 201


@app.route("/api/appointments/<int:appt_id>/reschedule", methods=["POST"])
@require_roles_api("patient", "doctor", "admin", "receptionist")
def api_reschedule_appointment(appt_id):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    appt, err = reschedule_appointment(
        db,
        appt_id,
        (data.get("appointment_date") or "").strip(),
        (data.get("appointment_time") or "").strip(),
        u["unique_id"],
        u["role"],
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Appointment {appt['booking_ref']} rescheduled cleanly.", "appointment": appt})


@app.route("/api/appointments/<int:appt_id>/status", methods=["POST"])
@require_roles_api("patient", "doctor", "admin", "receptionist")
def api_update_appointment_status(appt_id):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    new_status = (data.get("status") or "").strip()
    appt, err = update_appointment_status(db, appt_id, new_status, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Appointment {appt['booking_ref']} updated to {appt['status']}.", "appointment": appt})


@app.route("/api/appointments/<int:appt_id>/checkin", methods=["POST"])
@require_roles_api("doctor", "admin", "receptionist")
def api_checkin_appointment(appt_id):
    db = get_db()
    u = _current_session_user()
    appt, err = checkin_confirmed_appointment(db, appt_id, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({
        "message": f"Checked in {appt['patient_name']} with Queue Token {appt['token_number']}.",
        "appointment": appt,
    })


@app.route("/medical-records.html")
def page_medical_records():
    return _roles_page_guard("medical_records.html", "/medical-records.html", "patient", "doctor", "admin", "receptionist")


@app.route("/api/medical-records/search", methods=["GET"])
@require_roles_api("doctor", "admin", "receptionist")
def api_search_medical_records():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    return jsonify({"patients": search_patients_for_records(db, q=q, limit=30)})


@app.route("/api/medical-records/<patient_id>", methods=["GET"])
@require_roles_api("patient", "doctor", "admin", "receptionist", "lab_tech")
def api_get_patient_medical_history(patient_id):
    u = _current_session_user()
    if u["role"] == "patient" and normalize_unique_id(patient_id) != normalize_unique_id(u["unique_id"]):
        return jsonify({"error": "Access denied. Patients can only inspect their own digital medical history."}), 403
    db = get_db()
    include_unreleased = u["role"] in ("doctor", "admin", "super_admin", "lab_tech")
    history = get_full_medical_history(db, patient_id, include_unreleased_labs=include_unreleased)
    if not history:
        return jsonify({"error": f"Patient '{patient_id}' not found."}), 404
    record_audit_log(db, u["unique_id"], u["role"], "VIEW_MEDICAL_HISTORY", "patients", history["patient"]["patient_id"], "Accessed digital EMR")
    db.commit()
    return jsonify(history)


@app.route("/api/medical-records/<patient_id>/profile", methods=["PUT", "POST"])
@require_roles_api("patient", "doctor", "admin", "receptionist")
def api_update_patient_medical_profile(patient_id):
    u = _current_session_user()
    if u["role"] == "patient" and normalize_unique_id(patient_id) != normalize_unique_id(u["unique_id"]):
        return jsonify({"error": "Access denied. Patients can update only their own contact/profile details."}), 403
    db = get_db()
    data = request.get_json(silent=True) or {}
    if u["role"] == "patient":
        # Patients update demographic/contact fields; clinical allergies/chronic edits reserved for doctors/admin
        safe_data = {k: data[k] for k in ("contact_phone", "email", "age", "date_of_birth", "blood_group", "emergency_contact") if k in data}
        data = safe_data
    res, err = upsert_medical_profile(db, patient_id, data, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": "Patient medical profile updated cleanly.", "history": res})


@app.route("/api/medical-records/<patient_id>/consultations", methods=["POST"])
@require_roles_api("doctor", "admin")
def api_add_consultation_record(patient_id):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    res, err = add_consultation_with_prescription(db, patient_id, data, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({
        "message": f"Consultation {res['consultation_ref']} saved cleanly" + (f" (Rx: {res['prescription_ref']})" if res.get("prescription_ref") else "") + ".",
        "consultation_ref": res["consultation_ref"],
        "prescription_ref": res.get("prescription_ref"),
        "history": res["history"],
    }), 201


@app.route("/api/medical-records/<patient_id>/reports", methods=["POST"])
@require_roles_api("doctor", "admin", "lab_tech", "receptionist")
def api_upload_medical_report(patient_id):
    db = get_db()
    u = _current_session_user()
    file_obj = request.files.get("file")
    title = request.form.get("title") or ""
    report_type = request.form.get("report_type") or "Consultation Summary"
    rep, err = save_uploaded_medical_report(db, patient_id, file_obj, title, report_type, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Medical report {rep['report_ref']} uploaded cleanly.", "report": rep}), 201


@app.route("/api/medical-records/reports/<int:report_id>/download", methods=["GET"])
@require_roles_api("patient", "doctor", "admin", "lab_tech")
def api_download_medical_report(report_id):
    db = get_db()
    u = _current_session_user()
    rep = db.execute("SELECT * FROM medical_reports WHERE id = ?", (report_id,)).fetchone()
    if not rep:
        return jsonify({"error": "Medical report not found."}), 404
    if u["role"] == "patient":
        if normalize_unique_id(rep["patient_id"]) != normalize_unique_id(u["unique_id"]) or not int(rep["is_released"] or 0):
            record_audit_log(db, u["unique_id"], u["role"], "ACCESS_DENIED", "medical_reports", str(report_id), "Unauthorized report download")
            db.commit()
            return jsonify({"error": "Access denied to this medical report."}), 403
    record_audit_log(db, u["unique_id"], u["role"], "DOWNLOAD_MEDICAL_REPORT", "medical_reports", rep["report_ref"], rep["patient_id"])
    db.commit()
    return _safe_send_upload(rep["stored_filename"], rep["original_filename"])


@app.route("/schedules.html")
def page_schedules():
    return _roles_page_guard("schedules.html", "/schedules.html", "doctor", "admin", "receptionist")


@app.route("/api/schedules", methods=["GET"])
@require_roles_api("doctor", "admin", "receptionist")
def api_get_schedules():
    db = get_db()
    dept = (request.args.get("department") or "").strip()
    doc_id = (request.args.get("doctor_id") or "").strip()
    return jsonify({"schedules": get_doctor_schedules(db, doctor_id=doc_id, department=dept)})


@app.route("/api/schedules/<doctor_id>", methods=["PUT", "POST"])
@require_roles_api("doctor", "admin")
def api_save_doctor_schedule(doctor_id):
    db = get_db()
    u = _current_session_user()
    if u["role"] == "doctor" and u.get("doctor_id") and u["doctor_id"] != doctor_id:
        # Allow doctors to manage their own schedule; admins can manage any doctor
        return jsonify({"error": "Doctors can only modify their own schedule unless signed in as Admin."}), 403
    data = request.get_json(silent=True) or {}
    sch, err = upsert_doctor_schedule(db, doctor_id, data, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Schedule updated for {sch['doctor_name']} ({doctor_id}).", "schedule": sch})


@app.route("/api/schedules/<doctor_id>/leaves", methods=["POST"])
@require_roles_api("doctor", "admin")
def api_add_doctor_leave(doctor_id):
    db = get_db()
    u = _current_session_user()
    if u["role"] == "doctor" and u.get("doctor_id") and u["doctor_id"] != doctor_id:
        return jsonify({"error": "Doctors can only mark leave on their own calendar."}), 403
    data = request.get_json(silent=True) or {}
    lv, err = add_doctor_leave(db, doctor_id, data.get("leave_date") or "", data.get("reason") or "", u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Leave marked for {doctor_id} on {lv['leave_date']}.", "leave": lv}), 201


@app.route("/api/schedules/leaves/<int:leave_id>", methods=["DELETE"])
@require_roles_api("doctor", "admin")
def api_delete_doctor_leave(leave_id):
    db = get_db()
    u = _current_session_user()
    ok = remove_doctor_leave(db, leave_id, u["unique_id"], u["role"])
    if not ok:
        return jsonify({"error": "Leave entry not found."}), 404
    return jsonify({"message": "Leave entry removed cleanly."})


@app.route("/billing.html")
def page_billing():
    return _roles_page_guard("billing.html", "/billing.html", "patient", "admin", "receptionist", "doctor")


@app.route("/api/billing/patient-charges/<patient_id>", methods=["GET"])
@require_roles_api("admin", "receptionist", "doctor")
def api_billing_patient_charges(patient_id):
    db = get_db()
    res = gather_chargeable_items_for_patient(db, patient_id)
    if not res:
        return jsonify({"error": f"Patient '{patient_id}' not found."}), 404
    return jsonify(res)


@app.route("/api/billing/invoices", methods=["GET"])
@require_roles_api("patient", "admin", "receptionist", "doctor")
def api_list_invoices():
    db = get_db()
    u = _current_session_user()
    st = (request.args.get("status") or "").strip()
    q = (request.args.get("q") or "").strip()
    return jsonify(list_invoices(db, u["unique_id"], u["role"], status_filter=st, q=q))


@app.route("/api/billing/invoices", methods=["POST"])
@require_roles_api("admin", "receptionist", "doctor")
def api_create_invoice():
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    inv, err = create_invoice(db, data, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Invoice {inv['invoice_number']} generated ({inv['payment_status']}).", "invoice": inv}), 201


@app.route("/api/billing/invoices/<int:invoice_id>", methods=["GET"])
@require_roles_api("patient", "admin", "receptionist", "doctor")
def api_get_invoice_detail(invoice_id):
    db = get_db()
    u = _current_session_user()
    inv = get_invoice_detail(db, invoice_id)
    if not inv:
        return jsonify({"error": "Invoice not found."}), 404
    if u["role"] == "patient" and inv["patient_id"] != u["unique_id"]:
        return jsonify({"error": "Access denied to another patient's invoice."}), 403
    return jsonify({"invoice": inv})


@app.route("/api/billing/invoices/<int:invoice_id>/pay", methods=["POST"])
@require_roles_api("admin", "receptionist", "doctor")
def api_pay_invoice(invoice_id):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    inv, err = record_invoice_payment(
        db, invoice_id,
        data.get("amount"),
        data.get("payment_method") or "Cash",
        data.get("transaction_type") or "Payment",
        data.get("reference_note") or "",
        u["unique_id"], u["role"],
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Payment status updated to {inv['payment_status']}.", "invoice": inv})


@app.route("/pharmacy.html")
def page_pharmacy():
    return _roles_page_guard("pharmacy.html", "/pharmacy.html", "pharmacist", "admin", "doctor")


@app.route("/api/pharmacy/overview", methods=["GET"])
@require_roles_api("pharmacist", "admin", "doctor")
def api_pharmacy_overview():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    return jsonify(get_pharmacy_overview(db, q=q))


@app.route("/api/pharmacy/medicines", methods=["POST"])
@require_roles_api("pharmacist", "admin")
def api_add_medicine():
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    med, err = add_or_update_medicine(db, data, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Medicine {med['medicine_name']} ({med['medicine_id']}) added cleanly.", "medicine": med}), 201


@app.route("/api/pharmacy/medicines/<medicine_id>", methods=["PUT", "PATCH"])
@require_roles_api("pharmacist", "admin")
def api_update_medicine(medicine_id):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    med, err = add_or_update_medicine(db, data, u["unique_id"], u["role"], medicine_id=medicine_id)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Updated {med['medicine_name']}.", "medicine": med})


@app.route("/api/pharmacy/medicines/<medicine_id>/purchase", methods=["POST"])
@require_roles_api("pharmacist", "admin")
def api_purchase_medicine_stock(medicine_id):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    med, err = record_stock_purchase(
        db, medicine_id, data.get("quantity"), data.get("batch_number") or "",
        data.get("expiry_date") or "", data.get("notes") or "", u["unique_id"], u["role"],
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Stock updated for {med['medicine_name']} (Now: {med['available_stock']}).", "medicine": med})


@app.route("/api/pharmacy/dispense", methods=["POST"])
@require_roles_api("pharmacist", "admin")
def api_dispense_medicine():
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    res, err = dispense_against_prescription(db, data, u["unique_id"], u["role"])
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({
        "message": f"Dispensed {res['dispensed_qty']} x {res['medicine_name']} against Rx {res['prescription_ref']}.",
        "dispense": res,
    })


# ==============================================================================
# PHASE 6: LABORATORY MANAGEMENT
# ==============================================================================

@app.route("/laboratory.html")
def laboratory_page():
    return _roles_page_guard("laboratory.html", "/laboratory.html", "lab_tech", "doctor", "admin", "patient")


@app.route("/api/laboratory/tests", methods=["GET", "POST"])
@require_roles_api("lab_tech", "doctor", "admin", "patient", "receptionist")
def api_lab_tests():
    db = get_db()
    if request.method == "POST":
        if session.get("role") not in ("lab_tech", "admin", "super_admin"):
            return jsonify({"error": "Only Lab Technicians or Admin can add lab tests."}), 403
        data = request.get_json(silent=True) or {}
        test, err = add_lab_test(db, data, session.get("unique_id"), session.get("role"))
        if err:
            return jsonify({"error": err[0]}), err[1]
        return jsonify({"message": f"Lab test {test['test_id']} added.", "test": test}), 201
    return jsonify({"tests": list_lab_tests(db), "statuses": VALID_LAB_STATUSES})


@app.route("/api/laboratory/requests", methods=["GET", "POST"])
@require_roles_api("lab_tech", "doctor", "admin", "patient")
def api_lab_requests():
    db = get_db()
    role = session.get("role")
    uid = session.get("unique_id")
    if request.method == "POST":
        if role == "patient":
            return jsonify({"error": "Patients cannot create lab orders directly."}), 403
        data = request.get_json(silent=True) or {}
        req_row, err = create_lab_request(db, data, uid, role)
        if err:
            return jsonify({"error": err[0]}), err[1]
        return jsonify({"message": f"Lab request {req_row['request_ref']} created.", "request": req_row}), 201

    reqs = list_lab_requests(
        db,
        role=role,
        unique_id=uid,
        status=request.args.get("status", ""),
        q=request.args.get("q", ""),
        patient_id=request.args.get("patient_id", ""),
    )
    summary = {
        "total": len(reqs),
        "pending_processing": sum(1 for r in reqs if r["status"] in ("Requested", "Sample Collected", "Processing")),
        "awaiting_verification": sum(1 for r in reqs if r["status"] == "Completed"),
        "released": sum(1 for r in reqs if r["status"] == "Report Released"),
    }
    return jsonify({"requests": reqs, "summary": summary, "statuses": VALID_LAB_STATUSES})


@app.route("/api/laboratory/requests/<int:req_id>/status", methods=["POST"])
@require_roles_api("lab_tech", "doctor", "admin")
def api_update_lab_status(req_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    req_row, err = update_lab_request_status(db, req_id, data, session.get("unique_id"), session.get("role"))
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Lab request {req_row['request_ref']} updated to {req_row['status']}.", "request": req_row})


@app.route("/api/laboratory/requests/<int:req_id>/upload", methods=["POST"])
@require_roles_api("lab_tech", "doctor", "admin")
def api_upload_lab_report(req_id):
    db = get_db()
    file_obj = request.files.get("file")
    result_summary = request.form.get("result_summary", "")
    req_row, err = upload_lab_report(db, req_id, file_obj, result_summary, session.get("unique_id"), session.get("role"))
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Report uploaded for {req_row['request_ref']}.", "request": req_row})


@app.route("/api/laboratory/requests/<int:req_id>/download", methods=["GET"])
@require_roles_api("lab_tech", "doctor", "admin", "patient")
def api_download_lab_report(req_id):
    db = get_db()
    u = _current_session_user()
    req_row = db.execute("SELECT * FROM lab_requests WHERE id = ?", (req_id,)).fetchone()
    if not req_row or not req_row["report_stored_filename"]:
        return jsonify({"error": "Laboratory report file not found."}), 404
    if u["role"] == "patient":
        if normalize_unique_id(req_row["patient_id"]) != normalize_unique_id(u["unique_id"]):
            record_audit_log(db, u["unique_id"], u["role"], "ACCESS_DENIED", "lab_requests", req_row["request_ref"], "Cross-patient lab access blocked")
            db.commit()
            return jsonify({"error": "Patients can only access their own laboratory reports."}), 403
        if req_row["status"] != "Report Released":
            return jsonify({"error": "This report is not yet verified and released by a doctor."}), 403
    record_audit_log(db, u["unique_id"], u["role"], "DOWNLOAD_LAB_REPORT", "lab_requests", req_row["request_ref"], req_row["patient_id"])
    db.commit()
    return _safe_send_upload(req_row["report_stored_filename"], req_row["report_original_filename"])


@app.route("/api/predictive-analytics", methods=["GET"])
@require_doctor_api
def api_predictive_analytics():
    force = str(request.args.get("refresh", "")).strip().lower() in ("1", "true", "yes")
    try:
        db = get_db()
    except Exception:
        resp = jsonify({
            "configured": False,
            "status": "db_unavailable",
            "model_status": "Database Temporarily Unavailable",
            "data_freshness": "Unavailable",
            "error": "Database temporarily unavailable. Please retry shortly.",
        })
        resp.headers["Cache-Control"] = "no-store"
        return resp, 503
    payload, status = get_predictive_analytics_payload(db, force_refresh=force)
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store"
    return resp, status


@app.route("/api/predictive-analytics/refresh", methods=["POST"])
@require_roles_api("admin", "doctor")
def api_refresh_predictive_analytics():
    try:
        db = get_db()
    except Exception:
        resp = jsonify({
            "configured": False,
            "status": "db_unavailable",
            "model_status": "Database Temporarily Unavailable",
            "data_freshness": "Unavailable",
            "error": "Database temporarily unavailable. Please retry shortly.",
        })
        resp.headers["Cache-Control"] = "no-store"
        return resp, 503
    payload, status = get_predictive_analytics_payload(db, force_refresh=True)
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store"
    return resp, status


# ==============================================================================
# HOSPITAL ADMIN DOCTOR MANAGEMENT & SUPER ADMIN GOVERNANCE CONSOLE
# ==============================================================================

@app.route("/api/hospital-admin/doctors", methods=["GET", "POST"])
@require_roles_api("admin", "super_admin")
def api_hospital_admin_doctors():
    db = get_db()
    u = _current_session_user()
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        doc, err = create_doctor_by_admin(db, u["unique_id"], u["role"], u.get("hospital_id"), data)
        if err:
            return jsonify({"error": err[0]}), err[1]
        return jsonify({"message": f"Doctor {doc['doctor_name']} ({doc['doctor_id']}) authorized & registered.", "doctor": doc}), 201

    hosp_filter = normalize_unique_id(request.args.get("hospital_id") or "") if u["role"] == "super_admin" else normalize_unique_id(u.get("hospital_id") or "HOSP-001")
    clauses = ["1=1"]
    params = []
    if hosp_filter:
        clauses.append("d.hospital_id = ?")
        params.append(hosp_filter)
    rows = db.execute(
        f"""
        SELECT d.doctor_id, d.doctor_name, d.hospital_id, d.department_name, d.specialization,
               d.status, d.is_available, d.contact_phone, d.email, d.account_status,
               d.created_by, d.created_at, ua.is_active AS login_active, ua.last_login_at
        FROM doctors d
        LEFT JOIN user_accounts ua ON ua.unique_id = d.doctor_id
        WHERE {' AND '.join(clauses)}
        ORDER BY d.doctor_id ASC
        """,
        params,
    ).fetchall()
    return jsonify({"doctors": [dict(r) for r in rows], "hospital_id": hosp_filter or "ALL"})


@app.route("/api/hospital-admin/users/<target_uid>/status", methods=["POST"])
@require_roles_api("admin", "super_admin")
def api_hospital_admin_user_status(target_uid):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    res, err = update_account_governance_status(
        db,
        u["unique_id"],
        u["role"],
        target_uid,
        data.get("account_status") or "",
        actor_hospital_id=u.get("hospital_id"),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Account {res['unique_id']} updated to {res['account_status']}.", "account": res})


@app.route("/super-admin.html")
def page_super_admin():
    return _roles_page_guard("super_admin.html", "/super-admin.html", "super_admin")


@app.route("/api/super-admin/overview", methods=["GET"])
@require_roles_api("super_admin")
def api_super_admin_overview():
    db = get_db()
    return jsonify(get_super_admin_overview(db))


@app.route("/api/super-admin/hospitals", methods=["GET", "POST"])
@require_roles_api("super_admin")
def api_super_admin_hospitals():
    db = get_db()
    u = _current_session_user()
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        hosp, err = create_hospital(db, u["unique_id"], u["role"], data)
        if err:
            return jsonify({"error": err[0]}), err[1]
        return jsonify({"message": f"Hospital {hosp['name']} ({hosp['hospital_id']}) created.", "hospital": hosp}), 201
    return jsonify({"hospitals": list_hospitals(db)})


@app.route("/api/super-admin/hospitals/<hospital_id>", methods=["PATCH", "POST"])
@require_roles_api("super_admin")
def api_super_admin_update_hospital(hospital_id):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    hosp, err = update_hospital(db, u["unique_id"], u["role"], hospital_id, data)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Hospital {hosp['hospital_id']} updated.", "hospital": hosp})


@app.route("/api/super-admin/hospital-admins", methods=["GET", "POST"])
@require_roles_api("super_admin")
def api_super_admin_hospital_admins():
    db = get_db()
    u = _current_session_user()
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        acct, err = create_hospital_admin_account(
            db,
            actor_uid=u["unique_id"],
            actor_role=u["role"],
            display_name=data.get("display_name") or "",
            hospital_id=data.get("hospital_id") or "HOSP-001",
            email=data.get("email") or "",
            mobile=data.get("mobile") or "",
            requested_uid=data.get("unique_id"),
            initial_password=data.get("initial_password"),
            activate_immediately=bool(data.get("activate_immediately", True)),
        )
        if err:
            return jsonify({"error": err[0]}), err[1]
        return jsonify({"message": f"Hospital Admin {acct['unique_id']} created ({acct['account_status']}).", "admin": acct}), 201
    return jsonify(list_governance_users(db, role_filter="admin", per_page=100))


@app.route("/api/super-admin/users", methods=["GET"])
@require_roles_api("super_admin")
def api_super_admin_users():
    db = get_db()
    return jsonify(
        list_governance_users(
            db,
            role_filter=request.args.get("role", ""),
            hospital_filter=request.args.get("hospital_id", ""),
            status_filter=request.args.get("status", ""),
            search=request.args.get("q") or request.args.get("search") or "",
            page=int(request.args.get("page") or 1),
            per_page=int(request.args.get("per_page") or 50),
        )
    )


@app.route("/api/super-admin/users/<target_uid>/status", methods=["POST"])
@require_roles_api("super_admin")
def api_super_admin_user_status(target_uid):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    res, err = update_account_governance_status(
        db,
        u["unique_id"],
        u["role"],
        target_uid,
        data.get("account_status") or "",
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Account {res['unique_id']} set to {res['account_status']}.", "account": res})


@app.route("/api/super-admin/db/tables", methods=["GET"])
@require_roles_api("super_admin")
def api_super_admin_db_tables():
    db = get_db()
    return jsonify({"tables": list_db_tables_summary(db)})


@app.route("/api/super-admin/db/table/<table_name>", methods=["GET"])
@require_roles_api("super_admin")
def api_super_admin_db_table_records(table_name):
    db = get_db()
    res, err = query_db_table_records(
        db,
        table_name=table_name,
        page=int(request.args.get("page") or 1),
        per_page=int(request.args.get("per_page") or 25),
        search=request.args.get("q") or request.args.get("search") or "",
        hospital_id=request.args.get("hospital_id", ""),
        department=request.args.get("department", ""),
        doctor_id=request.args.get("doctor_id", ""),
        patient_id=request.args.get("patient_id", ""),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify(res)


@app.route("/api/super-admin/db/record/<table_name>/<record_id>", methods=["GET"])
@require_roles_api("super_admin")
def api_super_admin_db_record_detail(table_name, record_id):
    db = get_db()
    res, err = get_record_with_relationships(db, table_name, record_id)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify(res)


@app.route("/api/super-admin/db/record/<table_name>/<record_id>/update", methods=["POST"])
@require_roles_api("super_admin")
def api_super_admin_db_record_update(table_name, record_id):
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    res, err = update_db_record_safe(
        db,
        u["unique_id"],
        u["role"],
        table_name,
        record_id,
        updates=data.get("updates") or {},
        confirmed=bool(data.get("confirmed")),
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": f"Record {record_id} in {table_name} updated cleanly.", **res})


@app.route("/api/super-admin/db/export", methods=["GET"])
@require_roles_api("super_admin")
def api_super_admin_db_export():
    db = get_db()
    u = _current_session_user()
    tbl = (request.args.get("table") or "opd_visits").strip().lower()
    raw, err = export_db_table_csv(db, u["unique_id"], u["role"], tbl)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return Response(
        raw,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="smart_opd_{tbl}.csv"',
            "Cache-Control": "no-store",
        },
    )


@app.route("/api/super-admin/backups", methods=["GET", "POST"])
@require_roles_api("super_admin")
def api_super_admin_backups():
    db = get_db()
    u = _current_session_user()
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        res = create_super_admin_backup(db, u["unique_id"], u["role"], label=data.get("label") or "super_admin")
        return jsonify({"message": f"Verified backup '{res['backup_name']}' created ({res['total_rows']} rows).", "backup": res}), 201
    return jsonify({"backups": list_verified_backups()})


@app.route("/api/super-admin/backups/restore", methods=["POST"])
@require_roles_api("super_admin")
def api_super_admin_backup_restore():
    db = get_db()
    u = _current_session_user()
    data = request.get_json(silent=True) or {}
    res, err = restore_super_admin_backup(
        db,
        u["unique_id"],
        u["role"],
        backup_name=data.get("backup_name") or "",
        confirm_phrase=data.get("confirm_phrase") or "",
    )
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"message": "Verified database backup restored cleanly.", "restore": res})


@app.route("/api/super-admin/audit-logs", methods=["GET"])
@require_roles_api("super_admin")
def api_super_admin_audit_logs():
    db = get_db()
    return jsonify(
        list_audit_logs(
            db,
            search=request.args.get("q") or request.args.get("search") or "",
            action=request.args.get("action", ""),
            page=int(request.args.get("page") or 1),
            per_page=int(request.args.get("per_page") or 50),
        )
    )


@app.route("/api/super-admin/config", methods=["GET"])
@require_roles_api("super_admin")
def api_super_admin_config():
    return jsonify({"config": get_sanitized_system_config()})


@app.errorhandler(404)
def handle_not_found(_err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Requested API endpoint was not found."}), 404
    return redirect(url_for("page_index"))


@app.errorhandler(413)
def handle_payload_too_large(_err):
    return jsonify({"error": "Uploaded file exceeds the 10 MB maximum size limit."}), 413


@app.errorhandler(500)
def handle_internal_error(_err):
    return jsonify({"error": "An unexpected internal server error occurred."}), 500


if __name__ == "__main__":
    host = os.environ.get("SMART_OPD_HOST") or ("0.0.0.0" if (config.IS_CLOUD_EPHEMERAL or os.environ.get("PORT")) else "127.0.0.1")
    port = int(os.environ.get("PORT") or os.environ.get("SMART_OPD_PORT") or "5000")
    app.run(host=host, port=port, debug=config.FLASK_DEBUG, use_reloader=config.FLASK_DEBUG)
