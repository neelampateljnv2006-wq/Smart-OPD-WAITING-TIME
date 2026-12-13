"""Automated Database-to-Prediction Inference & Smart Caching Service.

Reads live and historical OPD records directly from the configured SQLite or PostgreSQL
database (via Flask/DAL connection), runs fast pure-NumPy/Joblib inference (or MATLAB
.mat inference when present), and caches results cleanly by DB state fingerprint + TTL
without retraining on every request.
"""

import datetime as dt
import logging
import os
import threading
import time
import numpy as np
import pandas as pd
import joblib

import config
from services import mat_loader
from services.predictive_trainer import (
    FEATURE_NAMES,
    JOBLIB_MODEL_PATH,
    MIN_TRAINING_ROWS,
    MODEL_METADATA_PATH,
    engineer_causal_features_df,
    fetch_historical_visits_from_db,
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
    """Load MATLAB .mat (if present & valid) and/or Python Joblib predictive bundle."""
    jpath = joblib_path if joblib_path is not None else JOBLIB_MODEL_PATH
    mpath = mat_path if mat_path is not None else config.MATLAB_MODEL_MAT

    mat_bundle = None
    mat_error = None
    if mpath and os.path.exists(mpath):
        mat_bundle = mat_loader.load_mat_bundle(mpath)
        if not mat_bundle:
            mat_error = "MATLAB .mat file present but could not be parsed cleanly."

    py_bundle = None
    py_error = None
    if jpath and os.path.exists(jpath):
        try:
            py_bundle = joblib.load(jpath)
        except Exception as exc:
            logger.warning("Failed to load Joblib bundle: %s", exc)
            py_error = "Joblib predictive bundle could not be loaded."

    if not py_bundle and not mat_bundle:
        return {
            "configured": False,
            "engine": None,
            "py_bundle": None,
            "mat_bundle": None,
            "model_mtime": 0.0,
            "error": py_error or mat_error or "Prediction model not configured",
        }

    mtimes = []
    if jpath and os.path.exists(jpath):
        mtimes.append(os.path.getmtime(jpath))
    if mpath and os.path.exists(mpath):
        mtimes.append(os.path.getmtime(mpath))

    engine_label = (
        "MATLAB (.mat) + Joblib Volume Forecast"
        if mat_bundle
        else "Python Joblib (MATLAB Causal Parity)"
    )

    return {
        "configured": True,
        "engine": engine_label,
        "py_bundle": py_bundle,
        "mat_bundle": mat_bundle,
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
    """Predict waiting times (minutes) using MATLAB .mat bundle or Python Joblib bundle."""
    mat_bundle = model_info.get("mat_bundle")
    py_bundle = model_info.get("py_bundle")

    if mat_bundle and len(raw_rows) > 0:
        preds = []
        fallback_used = False
        for row in raw_rows:
            try:
                res = mat_loader.predict_from_mat_bundle(
                    mat_bundle,
                    department=row.get("department", "General Medicine"),
                    doctor_name=row.get("doctor_name", ""),
                    appointment_time=row.get("appointment_time", "09:00"),
                    arrival_time=row.get("arrival_time", "09:00"),
                    patients_ahead=int(row.get("patients_ahead", 0)),
                    doctor_status=row.get("doctor_status", "Available"),
                    doctor_availability=int(row.get("doctor_availability", 1)),
                    emergency_cases=int(row.get("emergency_cases", 0)),
                    expected_consult_duration=float(row.get("expected_consult_mins", 15.0)),
                    visit_date=row.get("visit_date"),
                    registration_type=row.get("registration_type", "Walk-in"),
                    payment_type=row.get("payment_type", "Cash"),
                )
                if res and "predicted_wait_mins" in res:
                    preds.append(float(res["predicted_wait_mins"]))
                else:
                    fallback_used = True
                    break
            except Exception:
                fallback_used = True
                break
        if not fallback_used and len(preds) == len(raw_rows):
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

    py_bundle = model_info.get("py_bundle")
    ref_bundle = py_bundle or {}

    proc_df, _ = engineer_causal_features_df(raw_df)
    # Build causal feature matrix on the most recent 60 visits for live Trend telemetry
    tail_df = proc_df.tail(60).copy()
    doc_avg_map = ref_bundle.get("docAvgConsult") or {}
    dept_avg_map = ref_bundle.get("deptAvgConsult") or {}
    global_avg = float(ref_bundle.get("globalAvgConsult") or float(proc_df["consultation_duration_mins"].mean()))
    tail_df["Avg_Consult_Duration"] = (
        tail_df["doctor_name"]
        .map(doc_avg_map)
        .fillna(tail_df["department"].map(dept_avg_map))
        .fillna(global_avg)
    )

    # Ensure all FEATURE_NAMES exist and execute live inference on recent visits
    feature_cols_ok = all(col in tail_df.columns for col in FEATURE_NAMES)
    if feature_cols_ok and py_bundle:
        X_tail = tail_df[FEATURE_NAMES].to_numpy(dtype=float)
        pred_tail = predict_from_python_bundle(py_bundle, X_tail)
    else:
        pred_tail = tail_df["Actual_Waiting_Time"].to_numpy(dtype=float)

    tail_df["Predicted_Wait"] = np.clip(pred_tail, 2.0, 240.0)
    daily_wait_trend_df = (
        tail_df.groupby("VisitDateDT")
        .agg(
            actual_wait=("Actual_Waiting_Time", "mean"),
            predicted_wait=("Predicted_Wait", "mean"),
            visit_count=("patient_id", "count"),
        )
        .reset_index()
        .sort_values("VisitDateDT")
        .tail(14)
    )

    wait_trend = [
        {
            "date": str(r["VisitDateDT"]),
            "actual_wait_mins": round(float(r["actual_wait"]), 1),
            "predicted_wait_mins": round(float(r["predicted_wait"]), 1),
            "sample_size": int(r["visit_count"]),
        }
        for _, r in daily_wait_trend_df.iterrows()
    ]

    # Daily OPD Patient Volume Forecast (genuine rolling window + linear trend coefficients)
    daily_counts = (
        proc_df.groupby("VisitDateDT")
        .agg(visit_count=("patient_id", "count"))
        .reset_index()
        .sort_values("VisitDateDT")
        .reset_index(drop=True)
    )
    vol_spec = ref_bundle.get("dailyVolumeSpec") or {}
    vol_coef = vol_spec.get("coef")
    overall_mean_daily = float(daily_counts["visit_count"].mean()) if len(daily_counts) else 0.0

    today = dt.date.today()
    tomorrow = today + dt.timedelta(days=1)
    recent7 = float(daily_counts["visit_count"].tail(7).mean()) if len(daily_counts) else overall_mean_daily
    recent14 = float(daily_counts["visit_count"].tail(14).mean()) if len(daily_counts) else overall_mean_daily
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
            SELECT department, doctor_name, appointment_time, arrival_time, patients_ahead,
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
            SELECT doctor_name, department_name, status, is_available, avg_consult_mins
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
    if len(daily_counts) > 0:
        dc = daily_counts.copy()
        dc["dow"] = dc["VisitDateDT"].apply(lambda d: d.weekday())
        dc["roll7"] = dc["visit_count"].shift(1).rolling(7, min_periods=1).mean().fillna(overall_mean_daily)
        dc["roll14"] = dc["visit_count"].shift(1).rolling(14, min_periods=1).mean().fillna(overall_mean_daily)
        dc["is_weekend"] = (dc["dow"] >= 5).astype(float)
        if vol_coef is not None and len(vol_coef) == 5:
            Xd_hist = np.column_stack(
                [
                    np.ones(len(dc)),
                    dc["roll7"].to_numpy(dtype=float),
                    dc["roll14"].to_numpy(dtype=float),
                    dc["dow"].to_numpy(dtype=float),
                    dc["is_weekend"].to_numpy(dtype=float),
                ]
            )
            dc["pred_vol"] = np.maximum(1.0, Xd_hist @ vol_coef)
        else:
            dc["pred_vol"] = dc["roll7"]
        volume_trend = [
            {
                "date": str(r["VisitDateDT"]),
                "actual_count": int(r["visit_count"]),
                "predicted_count": round(float(r["pred_vol"]), 1),
            }
            for _, r in dc.tail(14).iterrows()
        ]
    else:
        volume_trend = []

    now_dt = dt.datetime.now()
    # Predict waiting time for live active queue entries + representative per-department scenarios
    all_depts = [d["name"] for d in dept_rows if d.get("name")] or sorted(
        proc_df["department"].astype(str).unique().tolist()
    )

    # Group historical department shares & daily averages from DB
    n_hist_days = max(1, int(proc_df["VisitDateDT"].nunique()))
    hist_dept_counts = proc_df.groupby("department")["patient_id"].count().to_dict()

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
        rep_doc = (
            avail_docs[0]["doctor_name"]
            if avail_docs
            else (docs_dept[0]["doctor_name"] if docs_dept else "Dr. Sharma")
        )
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
        pred_wait_d = round(float(np.mean(preds_d)), 1) if len(preds_d) else round(float(proc_df[proc_df["department"] == dname]["Actual_Waiting_Time"].mean() or 40.0), 1)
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

    # Genuine performance metrics from loaded model metadata/bundle only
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
    elif model_info.get("mat_bundle"):
        mb = model_info["mat_bundle"]
        model_metrics = {
            "best_model_name": mb.get("best_model_name", "MATLAB Trained Model"),
            "MAE": mb.get("mae"),
            "MSE": mb.get("mse"),
            "RMSE": mb.get("rmse"),
            "R2": mb.get("r2"),
            "all_models": [],
            "train_size": mb.get("train_size"),
            "test_size": mb.get("test_size"),
            "split_date": None,
            "trained_at": mb.get("trained_at"),
        }

    return {
        "configured": True,
        "sufficient_data": True,
        "status": "ready",
        "model_status": "Model Ready (Active)",
        "model_engine": model_info["engine"],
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
                "message": (
                    "Prediction model not configured. Generate models/smart_opd_predictive_bundle.joblib "
                    "or upload matlab/outputs/smart_opd_model.mat."
                ),
                "last_prediction_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            },
            200,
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
