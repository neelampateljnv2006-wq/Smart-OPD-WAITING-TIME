"""Automated Database-to-Prediction Inference & Smart Caching Service.

Reads live and historical OPD records directly from the configured SQLite or PostgreSQL
database (via Flask/DAL connection), runs fast pure-NumPy/Joblib inference (or MATLAB
.mat inference when present), and caches results cleanly by DB state fingerprint + TTL
without retraining on every request.
"""

from collections import defaultdict
import datetime as dt
import logging
import os
import statistics
import threading
import time
import numpy as np

import config
from services import mat_loader
from services.predictive_trainer import (
    FEATURE_NAMES,
    JOBLIB_MODEL_PATH,
    MIN_TRAINING_ROWS,
    MODEL_METADATA_PATH,
    engineer_causal_features_df,
    fetch_historical_visits_from_db,
    load_validated_joblib_bundle,
    predict_from_python_bundle,
)

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 60
_CACHE_LOCK = threading.Lock()
_PREDICTION_CACHE: dict = {}
_LAST_SEEN_FINGERPRINT: str | None = None


def clear_prediction_cache() -> None:
    """Clear in-memory predictive analytics cache (useful for tests or manual resets)."""
    global _LAST_SEEN_FINGERPRINT
    with _CACHE_LOCK:
        _PREDICTION_CACHE.clear()
        _LAST_SEEN_FINGERPRINT = None


def _encode_category(cat_maps: dict, col: str, val: str, default: float = 1.0) -> float:
    cats = cat_maps.get(col) or []
    s = str(val or "").strip()
    if s in cats:
        return float(cats.index(s) + 1)
    # Case-insensitive fallback before defaulting
    low = s.lower()
    for i, c in enumerate(cats):
        if str(c).lower() == low:
            return float(i + 1)
    return default


def _parse_hhmm_minutes(val, fallback_mins: float) -> float:
    s = str(val or "").strip()
    if ":" not in s:
        return fallback_mins
    try:
        hh, mm = s.split(":", 1)
        return float(int(hh) * 60 + int(mm))
    except (ValueError, TypeError):
        return fallback_mins


def _load_active_model(joblib_path: str = None, mat_path: str = None) -> dict:
    """Load MATLAB .mat (primary) and/or validated Python Joblib predictive bundle (fallback)."""
    jpath = joblib_path if joblib_path is not None else JOBLIB_MODEL_PATH
    mpath = mat_path if mat_path is not None else config.MATLAB_MODEL_MAT

    mat_bundle = None
    mat_error = None
    if mpath and os.path.isfile(mpath):
        try:
            mat_bundle = mat_loader.load_mat_bundle(mat_path=mpath)
            if not mat_bundle:
                mat_error = "MATLAB .mat file present but could not be parsed cleanly."
        except Exception as exc:
            logger.warning("Failed to load MATLAB .mat bundle: %s", type(exc).__name__)
            mat_error = "MATLAB .mat file present but could not be loaded cleanly."

    py_bundle, py_error = load_validated_joblib_bundle(joblib_path=jpath)
    if not py_bundle and py_error and jpath and os.path.isfile(jpath):
        logger.warning("Rejected invalid Joblib bundle: %s", py_error)

    if not py_bundle and not mat_bundle:
        return {
            "configured": False,
            "engine": None,
            "is_fallback": False,
            "py_bundle": None,
            "mat_bundle": None,
            "mat_path": mpath,
            "model_mtime": 0.0,
            "error": mat_error or py_error or "Prediction model not configured",
        }

    mtimes = []
    if jpath and os.path.isfile(jpath):
        mtimes.append(os.path.getmtime(jpath))
    if mpath and os.path.isfile(mpath):
        mtimes.append(os.path.getmtime(mpath))

    is_fallback = not bool(mat_bundle)
    if mat_bundle:
        engine_label = "MATLAB (.mat) Primary Model"
    else:
        engine_label = "Python Joblib Fallback (MATLAB Causal Parity)"

    return {
        "configured": True,
        "engine": engine_label,
        "is_fallback": is_fallback,
        "py_bundle": py_bundle,
        "mat_bundle": mat_bundle,
        "mat_path": mpath,
        "model_mtime": max(mtimes) if mtimes else 0.0,
        "error": None,
    }


def _safe_scalar(db, sql: str, params=(), default=0):
    row = db.execute(sql, params).fetchone()
    if not row:
        return default
    # Support both tuple/sqlite3.Row and AdaptedRow mappings
    try:
        return row[0] if row[0] is not None else default
    except (KeyError, IndexError, TypeError):
        vals = list(dict(row).values())
        return vals[0] if vals and vals[0] is not None else default


def _compute_db_fingerprint(db, model_mtime: float) -> tuple[str, dict]:
    """Compute cheap read-only DB state fingerprint so new records invalidate stale cache automatically."""
    visits_count = int(_safe_scalar(db, "SELECT COUNT(*) FROM opd_visits", default=0))
    visits_max_id = int(_safe_scalar(db, "SELECT COALESCE(MAX(id), 0) FROM opd_visits", default=0))
    queue_active = int(
        _safe_scalar(
            db,
            "SELECT COUNT(*) FROM opd_queue WHERE status IN ('Waiting', 'In Consultation')",
            default=0,
        )
    )
    queue_max_id = int(_safe_scalar(db, "SELECT COALESCE(MAX(id), 0) FROM opd_queue", default=0))
    appts_active = int(
        _safe_scalar(
            db,
            "SELECT COUNT(*) FROM appointments WHERE status IN ('Scheduled', 'Confirmed', 'Checked In')",
            default=0,
        )
    )
    appts_max_id = int(_safe_scalar(db, "SELECT COALESCE(MAX(id), 0) FROM appointments", default=0))

    counts = {
        "visits_count": visits_count,
        "visits_max_id": visits_max_id,
        "queue_active": queue_active,
        "queue_max_id": queue_max_id,
        "appts_active": appts_active,
        "appts_max_id": appts_max_id,
    }
    fp = (
        f"v:{visits_count}:{visits_max_id}|"
        f"q:{queue_active}:{queue_max_id}|"
        f"a:{appts_active}:{appts_max_id}|"
        f"m:{int(model_mtime)}"
    )
    return fp, counts


def _predict_wait_vector(model_info: dict, feature_matrix: np.ndarray, raw_rows: list[dict]) -> np.ndarray:
    """Predict waiting times (minutes): primary MATLAB .mat -> validated Python Joblib fallback."""
    mat_bundle = model_info.get("mat_bundle")
    py_bundle = model_info.get("py_bundle")
    mat_path = model_info.get("mat_path")

    if mat_bundle and len(raw_rows) > 0:
        preds = []
        mat_failed = False
        for row in raw_rows:
            try:
                mat_payload = {
                    "department": row.get("department", "General Medicine"),
                    "doctor_id": str(row.get("doctor_id") or row.get("doctor_name") or "DOC-101"),
                    "doctor_name": str(row.get("doctor_name") or ""),
                    "appointment_time": str(row.get("appointment_time") or row.get("arrival_time") or "09:00"),
                    "arrival_time": str(row.get("arrival_time") or "09:00"),
                    "patients_ahead": int(row.get("patients_ahead") or 0),
                    "doctor_status": str(row.get("doctor_status") or "Available"),
                    "doctor_availability": int(row.get("doctor_availability") if row.get("doctor_availability") is not None else 1),
                    "emergency_cases": int(row.get("emergency_cases") or 0),
                    "expected_consult_mins": float(row.get("expected_consult_mins") or row.get("consultation_duration_mins") or 15.0),
                }
                res = mat_loader.predict_from_mat_bundle(mat_payload, mat_path=mat_path)
                if res and "predicted_wait_mins" in res:
                    preds.append(float(res["predicted_wait_mins"]))
                else:
                    mat_failed = True
                    break
            except Exception as exc:
                logger.warning("MATLAB .mat batch inference failed cleanly (%s); checking fallback.", type(exc).__name__)
                mat_failed = True
                break
        if not mat_failed and len(preds) == len(raw_rows):
            return np.clip(np.array(preds, dtype=float), 2.0, 240.0)

    if py_bundle and feature_matrix.size > 0:
        preds = predict_from_python_bundle(py_bundle, feature_matrix)
        return np.clip(np.asarray(preds, dtype=float), 2.0, 240.0)

    return np.array([], dtype=float)


def _build_feature_row(bundle: dict, row: dict, now_dt: dt.datetime) -> list[float]:
    """Assemble 17 causal features matching FEATURE_NAMES in predictive_trainer.py."""
    cat_maps = bundle.get("catMaps") or {}
    dept = str(row.get("department") or "General Medicine")
    doc = str(row.get("doctor_name") or (bundle.get("sortedDoctors") or ["Dr. Sharma"])[0])
    reg = str(row.get("registration_type") or "Walk-in")
    pay = str(row.get("payment_type") or "Cash")

    now_mins = float(now_dt.hour * 60 + now_dt.minute)
    arr_mins = _parse_hhmm_minutes(row.get("arrival_time"), now_mins)
    appt_mins = _parse_hhmm_minutes(row.get("appointment_time"), arr_mins)
    arr_hour = float(int(arr_mins // 60))
    day_name = now_dt.strftime("%A")
    day_num = float(((now_dt.weekday() + 1) % 7) + 1)

    if arr_hour < 12:
        sess = 1.0
    elif arr_hour < 17:
        sess = 2.0
    else:
        sess = 3.0
    is_peak = 1.0 if (9 <= arr_hour <= 11 or 17 <= arr_hour <= 19) else 0.0
    appt_delay = max(0.0, arr_mins - appt_mins)

    p_ahead = float(row.get("patients_ahead", 0))
    dept_load = float(row.get("department_load", max(1.0, p_ahead)))
    doc_work = float(row.get("doctor_workload", max(1.0, p_ahead)))
    doc_stat_str = str(row.get("doctor_status") or "Available").strip().lower()
    doc_stat_num = 1.0 if doc_stat_str == "busy" else 0.0
    doc_avail = float(row.get("doctor_availability", 1))
    emerg = float(row.get("emergency_cases", 0))

    doc_avg_map = bundle.get("docAvgConsult") or {}
    dept_avg_map = bundle.get("deptAvgConsult") or {}
    global_avg = float(bundle.get("globalAvgConsult") or 16.0)
    avg_c = float(
        row.get("expected_consult_mins")
        or doc_avg_map.get(doc)
        or dept_avg_map.get(dept)
        or global_avg
    )

    return [
        _encode_category(cat_maps, "department", dept),
        _encode_category(cat_maps, "doctor_name", doc),
        _encode_category(cat_maps, "registration_type", reg),
        _encode_category(cat_maps, "payment_type", pay),
        _encode_category(cat_maps, "day_of_week", day_name, default=day_num),
        arr_hour,
        arr_mins,
        sess,
        is_peak,
        appt_delay,
        p_ahead,
        dept_load,
        doc_work,
        doc_stat_num,
        doc_avail,
        emerg,
        avg_c,
    ]


def _run_live_inference(db, model_info: dict, db_counts: dict) -> dict:
    """Fetch read-only DB data and generate genuine automated predictions."""
    raw_df = fetch_historical_visits_from_db(db)
    hist_count = int(len(raw_df))

    if hist_count < MIN_TRAINING_ROWS:
        return {
            "configured": True,
            "sufficient_data": False,
            "status": "insufficient_data",
            "model_status": "Insufficient Historical Data",
            "model_engine": model_info["engine"],
            "historical_row_count": hist_count,
            "minimum_required_rows": MIN_TRAINING_ROWS,
            "live_counts": db_counts,
            "message": (
                f"Prediction requires at least {MIN_TRAINING_ROWS} completed historical OPD visits; "
                f"currently {hist_count} available in the database."
            ),
            "last_prediction_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    mat_bundle = model_info.get("mat_bundle")
    py_bundle = model_info.get("py_bundle")
    ref_bundle = mat_bundle or py_bundle or {}

    proc_rows, _ = engineer_causal_features_df(raw_df)
    if not proc_rows:
        return {
            "configured": True,
            "sufficient_data": False,
            "status": "insufficient_data",
            "model_status": "Insufficient Historical Data",
            "model_engine": model_info["engine"],
            "historical_row_count": 0,
            "minimum_required_rows": MIN_TRAINING_ROWS,
            "live_counts": db_counts,
            "message": "No valid historical waiting-time records found.",
            "last_prediction_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    # Build causal feature matrix on the most recent 60 visits for live Trend telemetry
    tail_rows = proc_rows[-60:]
    raw_doc_map = ref_bundle.get("docAvgConsult") or {}
    doc_avg_map = raw_doc_map if isinstance(raw_doc_map, dict) else {}
    raw_dept_map = ref_bundle.get("deptAvgConsult") or {}
    dept_avg_map = raw_dept_map if isinstance(raw_dept_map, dict) else {}
    global_avg = float(
        ref_bundle.get("globalAvgConsult")
        or statistics.mean(r["consultation_duration_mins"] for r in proc_rows)
    )
    for r in tail_rows:
        d_name = str(r.get("doctor_name") or "")
        dp_name = str(r.get("department") or "")
        r["Avg_Consult_Duration"] = float(
            doc_avg_map.get(d_name) or dept_avg_map.get(dp_name) or global_avg
        )

    # Execute genuine inference on recent visits via primary (.mat) or validated fallback (.joblib)
    X_tail = (
        np.array([[float(r[col]) for col in FEATURE_NAMES] for r in tail_rows], dtype=float)
        if py_bundle
        else np.empty((0, len(FEATURE_NAMES)))
    )
    tail_raw_rows = [
        {
            "department": r.get("department"),
            "doctor_id": r.get("doctor_id") or r.get("doctor_name"),
            "doctor_name": r.get("doctor_name"),
            "appointment_time": r.get("appointment_time") or r.get("checkin_time") or "09:00",
            "arrival_time": r.get("checkin_time") or "09:00",
            "patients_ahead": int(r.get("Patients_Ahead") or 0),
            "doctor_status": r.get("doctor_status") or ("Busy" if r.get("Doctor_Status_Num") else "Available"),
            "doctor_availability": int(r.get("Doctor_Availability") if r.get("Doctor_Availability") is not None else 1),
            "emergency_cases": int(r.get("Emergency_Load") or 0),
            "expected_consult_mins": float(r.get("Avg_Consult_Duration") or global_avg),
        }
        for r in tail_rows
    ]
    pred_tail = _predict_wait_vector(model_info, X_tail, tail_raw_rows)
    if len(pred_tail) != len(tail_rows):
        raise RuntimeError("No valid inference engine produced predictions.")

    pred_tail_clipped = np.clip(pred_tail, 2.0, 240.0)
    wait_by_date = defaultdict(lambda: {"actual": [], "pred": []})
    for r, p_val in zip(tail_rows, pred_tail_clipped):
        d_dt = r["VisitDateDT"]
        wait_by_date[d_dt]["actual"].append(float(r["Actual_Waiting_Time"]))
        wait_by_date[d_dt]["pred"].append(float(p_val))

    wait_trend = [
        {
            "date": str(d_dt),
            "actual_wait_mins": round(float(statistics.mean(wait_by_date[d_dt]["actual"])), 1),
            "predicted_wait_mins": round(float(statistics.mean(wait_by_date[d_dt]["pred"])), 1),
            "sample_size": len(wait_by_date[d_dt]["actual"]),
        }
        for d_dt in sorted(wait_by_date.keys())[-14:]
    ]

    # Daily OPD Patient Volume Forecast (genuine rolling window + linear trend coefficients)
    daily_date_counts = defaultdict(int)
    for r in proc_rows:
        daily_date_counts[r["VisitDateDT"]] += 1
    sorted_daily_dates = sorted(daily_date_counts.keys())
    daily_vol_vals = [daily_date_counts[d] for d in sorted_daily_dates]

    vol_spec = ref_bundle.get("dailyVolumeSpec") or {}
    vol_coef = vol_spec.get("coef")
    overall_mean_daily = float(statistics.mean(daily_vol_vals)) if daily_vol_vals else 0.0

    today = dt.date.today()
    tomorrow = today + dt.timedelta(days=1)
    recent7 = float(statistics.mean(daily_vol_vals[-7:])) if daily_vol_vals else overall_mean_daily
    recent14 = float(statistics.mean(daily_vol_vals[-14:])) if daily_vol_vals else overall_mean_daily
    tom_dow = float(tomorrow.weekday())
    tom_is_wknd = 1.0 if tomorrow.weekday() >= 5 else 0.0

    if vol_coef is not None and len(vol_coef) == 5:
        x_next = np.array([1.0, recent7, recent14, tom_dow, tom_is_wknd], dtype=float)
        predicted_daily_count = max(1, int(round(float(x_next @ vol_coef))))
    else:
        predicted_daily_count = max(1, int(round(recent7)))

    # Fetch live operational queue, appointments, doctors, and departments from DB
    active_queue_rows = [
        dict(r)
        for r in db.execute(
            """
            SELECT department, doctor_id, doctor_name, appointment_time, arrival_time, patients_ahead,
                   doctor_status, doctor_availability, emergency_cases, expected_consult_mins,
                   priority_level, status, visit_date
            FROM opd_queue
            WHERE status IN ('Waiting', 'In Consultation')
            ORDER BY id ASC
            """
        ).fetchall()
    ]
    upcoming_appt_rows = [
        dict(r)
        for r in db.execute(
            """
            SELECT department, doctor_name, appointment_date, appointment_time, status
            FROM appointments
            WHERE status IN ('Scheduled', 'Confirmed', 'Checked In')
            """
        ).fetchall()
    ]
    dept_rows = [
        dict(r)
        for r in db.execute(
            "SELECT name, avg_consult_mins FROM departments ORDER BY id ASC"
        ).fetchall()
    ]
    doctor_rows = [
        dict(r)
        for r in db.execute(
            """
            SELECT doctor_id, doctor_name, department_name, status, is_available, avg_consult_mins
            FROM doctors
            ORDER BY id ASC
            """
        ).fetchall()
    ]

    today_str = today.strftime("%Y-%m-%d")
    today_appts_cnt = sum(
        1 for a in upcoming_appt_rows if str(a.get("appointment_date") or "") == today_str
    )
    tom_appts_cnt = sum(
        1
        for a in upcoming_appt_rows
        if str(a.get("appointment_date") or "") == tomorrow.strftime("%Y-%m-%d")
    )
    # Incorporate confirmed next-day appointments as a causal floor if bookings exceed trend
    predicted_daily_count = max(predicted_daily_count, tom_appts_cnt)

    # Volume Actual vs Predicted trend (last 14 dates from DB)
    if sorted_daily_dates:
        xd_rows = []
        r7_list = []
        for i, d_dt in enumerate(sorted_daily_dates):
            dow = float(d_dt.weekday())
            prev7 = daily_vol_vals[max(0, i - 7):i]
            prev14 = daily_vol_vals[max(0, i - 14):i]
            r7 = float(statistics.mean(prev7)) if prev7 else overall_mean_daily
            r14 = float(statistics.mean(prev14)) if prev14 else overall_mean_daily
            r7_list.append(r7)
            xd_rows.append([1.0, r7, r14, dow, 1.0 if dow >= 5 else 0.0])

        if vol_coef is not None and len(vol_coef) == 5:
            pred_vol_arr = np.maximum(1.0, np.array(xd_rows, dtype=float) @ vol_coef)
        else:
            pred_vol_arr = np.array(r7_list, dtype=float)

        start_idx = max(0, len(sorted_daily_dates) - 14)
        volume_trend = [
            {
                "date": str(sorted_daily_dates[i]),
                "actual_count": int(daily_vol_vals[i]),
                "predicted_count": round(float(pred_vol_arr[i]), 1),
            }
            for i in range(start_idx, len(sorted_daily_dates))
        ]
    else:
        volume_trend = []

    now_dt = dt.datetime.now()
    # Predict waiting time for live active queue entries + representative per-department scenarios
    all_depts = [d["name"] for d in dept_rows if d.get("name")] or sorted(
        {str(r.get("department") or "") for r in proc_rows}
    )

    # Group historical department shares & daily averages from DB
    n_hist_days = max(1, len(sorted_daily_dates))
    hist_dept_counts = defaultdict(int)
    hist_dept_waits = defaultdict(list)
    for r in proc_rows:
        dn = str(r.get("department") or "")
        hist_dept_counts[dn] += 1
        hist_dept_waits[dn].append(float(r["Actual_Waiting_Time"]))

    dept_workloads = []
    dept_pred_waits = []
    for dname in all_depts:
        q_dept = [q for q in active_queue_rows if str(q.get("department") or "") == dname]
        a_dept = [a for a in upcoming_appt_rows if str(a.get("department") or "") == dname]
        docs_dept = [d for d in doctor_rows if str(d.get("department_name") or "") == dname]

        hist_total_d = int(hist_dept_counts.get(dname, 0))
        hist_share = (hist_total_d / max(1, hist_count)) if hist_count else (1.0 / max(1, len(all_depts)))
        hist_daily_avg = round(hist_total_d / n_hist_days, 2)

        avail_docs = [d for d in docs_dept if int(d.get("is_available") or 0) == 1]
        rep_doc_row = avail_docs[0] if avail_docs else (docs_dept[0] if docs_dept else None)
        rep_doc = rep_doc_row["doctor_name"] if rep_doc_row else "Dr. Sharma"
        rep_doc_id = rep_doc_row.get("doctor_id") if rep_doc_row else "DOC-101"
        rep_consult = float(
            (docs_dept[0].get("avg_consult_mins") if docs_dept else None)
            or dept_avg_map.get(dname)
            or global_avg
        )

        emerg_in_dept = sum(
            1
            for q in q_dept
            if int(q.get("is_emergency") or 0) == 1 or int(q.get("emergency_cases") or 0) > 0
        )

        # Predict waiting time for an arriving patient or active waiting patients in this dept
        sample_rows = []
        if q_dept:
            for q in q_dept:
                sample_rows.append(
                    {
                        "department": dname,
                        "doctor_id": q.get("doctor_id") or rep_doc_id,
                        "doctor_name": q.get("doctor_name") or rep_doc,
                        "appointment_time": q.get("appointment_time") or now_dt.strftime("%H:%M"),
                        "arrival_time": q.get("arrival_time") or now_dt.strftime("%H:%M"),
                        "patients_ahead": int(q.get("patients_ahead") or 0),
                        "department_load": max(len(q_dept), hist_daily_avg),
                        "doctor_workload": len(q_dept),
                        "doctor_status": q.get("doctor_status") or ("Available" if avail_docs else "Busy"),
                        "doctor_availability": int(q.get("doctor_availability") if q.get("doctor_availability") is not None else (1 if avail_docs else 0)),
                        "emergency_cases": int(q.get("emergency_cases") or emerg_in_dept),
                        "expected_consult_mins": float(q.get("expected_consult_mins") or rep_consult),
                        "registration_type": "Walk-in",
                        "payment_type": "Cash",
                        "visit_date": str(q.get("visit_date") or today_str),
                    }
                )
        else:
            # No active queue right now -> forecast wait under current doctor availability & baseline load
            sample_rows.append(
                {
                    "department": dname,
                    "doctor_id": rep_doc_id,
                    "doctor_name": rep_doc,
                    "appointment_time": now_dt.strftime("%H:%M"),
                    "arrival_time": now_dt.strftime("%H:%M"),
                    "patients_ahead": len(a_dept),
                    "department_load": max(1.0, hist_daily_avg + len(a_dept)),
                    "doctor_workload": max(1.0, len(a_dept)),
                    "doctor_status": "Available" if avail_docs else "Busy",
                    "doctor_availability": 1 if avail_docs else 0,
                    "emergency_cases": 0,
                    "expected_consult_mins": rep_consult,
                    "registration_type": "Online" if a_dept else "Walk-in",
                    "payment_type": "Cash",
                    "visit_date": today_str,
                }
            )

        X_dept = (
            np.array([_build_feature_row(ref_bundle, r, now_dt) for r in sample_rows], dtype=float)
            if py_bundle
            else np.empty((0, len(FEATURE_NAMES)))
        )
        preds_d = _predict_wait_vector(model_info, X_dept, sample_rows)
        fallback_dept_mean = statistics.mean(hist_dept_waits[dname]) if hist_dept_waits[dname] else 40.0
        pred_wait_d = round(float(np.mean(preds_d)), 1) if len(preds_d) else round(float(fallback_dept_mean), 1)
        dept_pred_waits.append(pred_wait_d)

        pred_dept_load = max(
            len(q_dept) + len(a_dept),
            int(round(predicted_daily_count * hist_share + 0.35 * len(q_dept))),
        )
        load_level = (
            "High"
            if (len(q_dept) >= 5 or pred_wait_d >= 55.0)
            else ("Moderate" if (len(q_dept) >= 2 or pred_wait_d >= 35.0) else "Normal")
        )

        dept_workloads.append(
            {
                "department": dname,
                "active_queue_count": len(q_dept),
                "upcoming_appointments": len(a_dept),
                "available_doctors": len(avail_docs),
                "total_doctors": len(docs_dept),
                "historical_daily_avg": hist_daily_avg,
                "predicted_patient_load": pred_dept_load,
                "predicted_avg_wait_mins": pred_wait_d,
                "workload_status": load_level,
            }
        )

    # Live active queue weighted average wait if active patients exist, else mean across departments
    if active_queue_rows:
        q_X = (
            np.array(
                [
                    _build_feature_row(
                        ref_bundle,
                        {
                            **q,
                            "department_load": max(1, len(active_queue_rows) // max(1, len(all_depts))),
                            "doctor_workload": int(q.get("patients_ahead") or 0) + 1,
                        },
                        now_dt,
                    )
                    for q in active_queue_rows
                ],
                dtype=float,
            )
            if py_bundle
            else np.empty((0, len(FEATURE_NAMES)))
        )
        q_preds = _predict_wait_vector(model_info, q_X, active_queue_rows)
        predicted_avg_wait_mins = round(float(np.mean(q_preds)), 1) if len(q_preds) else round(float(np.mean(dept_pred_waits)), 1)
    else:
        predicted_avg_wait_mins = round(float(np.mean(dept_pred_waits)), 1) if dept_pred_waits else 0.0

    # Genuine performance metrics from loaded primary (.mat) or validated fallback (.joblib) bundle only
    model_metrics = None
    best_metrics = None
    all_metrics = ref_bundle.get("allMetrics") or []
    best_name = ref_bundle.get("bestModelName")
    for m in all_metrics:
        if m.get("modelName") == best_name:
            best_metrics = m
            break
    if not best_metrics and all_metrics:
        best_metrics = min(all_metrics, key=lambda x: x.get("RMSE", 9999))

    if best_metrics:
        model_metrics = {
            "best_model_name": best_metrics.get("modelName"),
            "MAE": best_metrics.get("MAE"),
            "MSE": best_metrics.get("MSE"),
            "RMSE": best_metrics.get("RMSE"),
            "R2": best_metrics.get("R2"),
            "all_models": all_metrics,
            "train_size": ref_bundle.get("trainSize"),
            "test_size": ref_bundle.get("testSize"),
            "split_date": ref_bundle.get("splitDate"),
            "trained_at": ref_bundle.get("trainedAt"),
        }

    return {
        "configured": True,
        "sufficient_data": True,
        "status": "ready",
        "model_status": "MATLAB Primary Active" if not model_info.get("is_fallback") else "Model Ready (Validated Fallback)",
        "model_engine": model_info["engine"],
        "is_fallback": bool(model_info.get("is_fallback")),
        "predicted_daily_patient_count": {
            "value": int(predicted_daily_count),
            "unit": "patients/day",
            "horizon": f"Next OPD Day ({tomorrow.strftime('%Y-%m-%d')})",
            "historical_7d_avg": round(recent7, 1),
            "historical_14d_avg": round(recent14, 1),
            "today_confirmed_appointments": today_appts_cnt,
            "tomorrow_confirmed_appointments": tom_appts_cnt,
        },
        "predicted_avg_wait_mins": {
            "value": predicted_avg_wait_mins,
            "unit": "minutes",
            "horizon": (
                f"Active OPD Queue ({len(active_queue_rows)} waiting)"
                if active_queue_rows
                else "Current Shift Department Baseline"
            ),
            "active_queue_size": len(active_queue_rows),
        },
        "department_workloads": sorted(
            dept_workloads,
            key=lambda x: x["predicted_patient_load"],
            reverse=True,
        ),
        "actual_vs_predicted_wait_trend": wait_trend,
        "actual_vs_predicted_volume_trend": volume_trend,
        "model_metrics": model_metrics,
        "historical_row_count": hist_count,
        "live_counts": db_counts,
        "last_prediction_at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
    }


def get_predictive_analytics_payload(
    db,
    force_refresh: bool = False,
    joblib_path: str = None,
    mat_path: str = None,
) -> tuple[dict, int]:
    """Return automated predictive analytics payload + HTTP status code (200 or 503)."""
    global _LAST_SEEN_FINGERPRINT

    model_info = _load_active_model(joblib_path=joblib_path, mat_path=mat_path)

    # Check DB availability safely without exposing credentials or tracebacks
    try:
        fingerprint, db_counts = _compute_db_fingerprint(db, model_info["model_mtime"])
    except Exception as exc:
        logger.error("Predictive analytics DB read error: %s", type(exc).__name__)
        return (
            {
                "configured": bool(model_info["configured"]),
                "status": "db_unavailable",
                "model_status": "Database Temporarily Unavailable",
                "data_freshness": "Unavailable",
                "error": "Database temporarily unavailable. Please retry shortly.",
                "last_prediction_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            },
            503,
        )

    if not model_info["configured"]:
        return (
            {
                "configured": False,
                "sufficient_data": False,
                "status": "not_configured",
                "model_status": "Prediction model not configured",
                "data_freshness": "Unavailable",
                "live_counts": db_counts,
                "error": model_info.get("error") or "Prediction model not configured.",
                "message": (
                    "Prediction model not configured. Provide a valid MATLAB smart_opd_model.mat "
                    "or validated models/smart_opd_predictive_bundle.joblib."
                ),
                "last_prediction_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            },
            503,
        )

    now_mono = time.monotonic()
    with _CACHE_LOCK:
        cached = _PREDICTION_CACHE.get(fingerprint)
        fp_changed = _LAST_SEEN_FINGERPRINT is not None and _LAST_SEEN_FINGERPRINT != fingerprint

        if cached and not force_refresh:
            age_secs = now_mono - cached["computed_monotonic"]
            if age_secs <= CACHE_TTL_SECONDS:
                payload = dict(cached["payload"])
                payload["data_freshness"] = "Fresh (Cached)"
                payload["cache_age_seconds"] = round(age_secs, 1)
                payload["cache_ttl_seconds"] = CACHE_TTL_SECONDS
                payload["db_fingerprint"] = fingerprint
                return payload, 200

    # Cache miss, DB change, TTL expiry, or explicit refresh -> execute inference safely
    try:
        payload = _run_live_inference(db, model_info, db_counts)
    except Exception as exc:
        logger.error("Predictive inference failed: %s", type(exc).__name__)
        return (
            {
                "configured": True,
                "status": "error",
                "model_status": "Inference Execution Error",
                "data_freshness": "Stale",
                "error": "Unable to complete predictive inference on current records.",
                "last_prediction_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            },
            500,
        )

    freshness = (
        "Manual Refresh"
        if force_refresh
        else ("Refreshed on DB Change" if fp_changed else "Scheduled Refresh")
    )
    payload["data_freshness"] = freshness
    payload["cache_age_seconds"] = 0.0
    payload["cache_ttl_seconds"] = CACHE_TTL_SECONDS
    payload["db_fingerprint"] = fingerprint

    with _CACHE_LOCK:
        _PREDICTION_CACHE[fingerprint] = {
            "payload": dict(payload),
            "computed_monotonic": time.monotonic(),
        }
        # Keep cache bounded cleanly to latest states
        if len(_PREDICTION_CACHE) > 8:
            oldest_key = next(iter(_PREDICTION_CACHE))
            if oldest_key != fingerprint:
                _PREDICTION_CACHE.pop(oldest_key, None)
        _LAST_SEEN_FINGERPRINT = fingerprint

    return payload, 200
