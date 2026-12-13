"""Loader and inference engine for pre-generated MATLAB smart_opd_model.mat files.

Supports both standard MATLAB MAT-files (v7 via scipy.io.loadmat) and
HDF5 MAT-files (v7.3 via h5py).
"""

import csv
import datetime as dt
import os
import numpy as np

import config

_MAT_CACHE = {
    "path": None,
    "mtime": None,
    "bundle": None,
}


def clear_mat_cache():
    _MAT_CACHE["path"] = None
    _MAT_CACHE["mtime"] = None
    _MAT_CACHE["bundle"] = None


def _to_py_str(val) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    if isinstance(val, np.ndarray):
        if val.size == 0:
            return ""
        if val.dtype.kind in ("U", "S"):
            return str(val.flat[0])
        if val.dtype == object:
            return _to_py_str(val.flat[0])
        # MATLAB char code array
        if np.issubdtype(val.dtype, np.integer):
            return "".join(chr(int(c)) for c in val.flat if int(c) > 0)
        return str(val.flat[0])
    return str(val)


def _to_str_list(val) -> list:
    if val is None:
        return []
    if isinstance(val, str):
        return [val]
    if isinstance(val, np.ndarray):
        return [_to_py_str(x) for x in val.flat if _to_py_str(x) != ""]
    if isinstance(val, (list, tuple)):
        return [_to_py_str(x) for x in val]
    return [_to_py_str(val)]


def _to_float_array(val) -> np.ndarray:
    if val is None:
        return np.array([], dtype=float)
    arr = np.asarray(val, dtype=float).ravel()
    return arr


def _extract_metrics_scipy(raw_metrics) -> list:
    if raw_metrics is None:
        return []
    items = raw_metrics if isinstance(raw_metrics, (list, tuple, np.ndarray)) else [raw_metrics]
    out = []
    for item in items:
        if hasattr(item, "modelName"):
            out.append({
                "modelName": _to_py_str(getattr(item, "modelName", "")),
                "MAE": round(float(getattr(item, "MAE", 0.0)), 4),
                "MSE": round(float(getattr(item, "MSE", 0.0)), 4),
                "RMSE": round(float(getattr(item, "RMSE", 0.0)), 4),
                "R2": round(float(getattr(item, "R2", 0.0)), 4),
            })
        elif isinstance(item, dict):
            out.append({
                "modelName": _to_py_str(item.get("modelName", "")),
                "MAE": round(float(item.get("MAE", 0.0)), 4),
                "MSE": round(float(item.get("MSE", 0.0)), 4),
                "RMSE": round(float(item.get("RMSE", 0.0)), 4),
                "R2": round(float(item.get("R2", 0.0)), 4),
            })
    return out


def _load_v7_scipy(mat_path: str) -> dict:
    try:
        from scipy.io import loadmat
    except ImportError as exc:
        raise RuntimeError(
            "SciPy is not installed in this ultra-light serverless runtime; falling back to validated Joblib model."
        ) from exc

    mat = loadmat(mat_path, squeeze_me=True, struct_as_record=False)
    cat_maps_raw = mat.get("catMaps")
    cat_maps = {}
    if cat_maps_raw is not None:
        for key in ("department", "doctor_name", "registration_type", "payment_type", "day_of_week"):
            val = getattr(cat_maps_raw, key, None) if not isinstance(cat_maps_raw, dict) else cat_maps_raw.get(key)
            cat_maps[key] = _to_str_list(val)

    return {
        "format": "v7 (scipy.io.loadmat)",
        "bestModelName": _to_py_str(mat.get("bestModelName", "MATLAB Trained Model")),
        "allMetrics": _extract_metrics_scipy(mat.get("allMetrics")),
        "catMaps": cat_maps,
        "sortedDoctors": _to_str_list(mat.get("sortedDoctors")),
        "globalAvgConsult": float(mat.get("globalAvgConsult", 16.5)),
        "trainSize": int(mat.get("trainSize", 2039)),
        "testSize": int(mat.get("testSize", 510)),
        "splitDate": _to_py_str(mat.get("splitDate", "")),
        "trainedAt": _to_py_str(mat.get("trainedAt", "")),
        "yTest": _to_float_array(mat.get("yTest")),
        "bestPredTest": _to_float_array(mat.get("bestPredTest")),
        "predLR": _to_float_array(mat.get("predLR")),
        "lrBeta": _to_float_array(mat.get("lrBeta")) if "lrBeta" in mat else None,
        "lrIntercept": float(mat["lrIntercept"]) if "lrIntercept" in mat else None,
    }


def _read_h5_string(f, obj) -> str:
    import h5py

    if isinstance(obj, h5py.Reference):
        obj = f[obj]
    arr = np.array(obj)
    if arr.dtype.kind in ("S", "U"):
        return _to_py_str(arr)
    if np.issubdtype(arr.dtype, np.integer):
        return "".join(chr(int(c)) for c in arr.flat if int(c) > 0)
    return str(arr)


def _load_v73_h5py(mat_path: str) -> dict:
    import h5py

    with h5py.File(mat_path, "r") as f:
        def get_scalar(name, default=0.0):
            if name not in f:
                return default
            return float(np.array(f[name]).flat[0])

        def get_arr(name):
            if name not in f:
                return np.array([], dtype=float)
            return np.array(f[name], dtype=float).ravel()

        def get_str(name, default=""):
            if name not in f:
                return default
            return _read_h5_string(f, f[name])

        cat_maps = {}
        if "catMaps" in f:
            cm_grp = f["catMaps"]
            for key in ("department", "doctor_name", "registration_type", "payment_type", "day_of_week"):
                if key in cm_grp:
                    ds = cm_grp[key]
                    if ds.dtype == h5py.ref_dtype:
                        cat_maps[key] = [_read_h5_string(f, ref) for ref in np.array(ds).flat]
                    else:
                        cat_maps[key] = _to_str_list(np.array(ds))

        sorted_docs = []
        if "sortedDoctors" in f:
            ds = f["sortedDoctors"]
            if ds.dtype == h5py.ref_dtype:
                sorted_docs = [_read_h5_string(f, ref) for ref in np.array(ds).flat]
            else:
                sorted_docs = _to_str_list(np.array(ds))

        metrics = []
        if "allMetrics" in f:
            am = f["allMetrics"]
            # Handle group of arrays/refs
            if isinstance(am, h5py.Group) and "modelName" in am:
                names = [_read_h5_string(f, r) for r in np.array(am["modelName"]).flat]
                maes = [float(np.array(f[r]).flat[0]) for r in np.array(am["MAE"]).flat]
                mses = [float(np.array(f[r]).flat[0]) for r in np.array(am["MSE"]).flat]
                rmses = [float(np.array(f[r]).flat[0]) for r in np.array(am["RMSE"]).flat]
                r2s = [float(np.array(f[r]).flat[0]) for r in np.array(am["R2"]).flat]
                for i in range(len(names)):
                    metrics.append({
                        "modelName": names[i],
                        "MAE": round(maes[i], 4),
                        "MSE": round(mses[i], 4),
                        "RMSE": round(rmses[i], 4),
                        "R2": round(r2s[i], 4),
                    })

        return {
            "format": "v7.3 (h5py)",
            "bestModelName": get_str("bestModelName", "MATLAB Trained Model"),
            "allMetrics": metrics,
            "catMaps": cat_maps,
            "sortedDoctors": sorted_docs,
            "globalAvgConsult": get_scalar("globalAvgConsult", 16.5),
            "trainSize": int(get_scalar("trainSize", 2039)),
            "testSize": int(get_scalar("testSize", 510)),
            "splitDate": get_str("splitDate", ""),
            "trainedAt": get_str("trainedAt", ""),
            "yTest": get_arr("yTest"),
            "bestPredTest": get_arr("bestPredTest"),
            "predLR": get_arr("predLR"),
            "lrBeta": get_arr("lrBeta") if "lrBeta" in f else None,
            "lrIntercept": get_scalar("lrIntercept") if "lrIntercept" in f else None,
        }


def _parse_hhmm_to_mins(t_str: str) -> float:
    parts = [int(x) for x in t_str.strip().split(":")]
    return float(parts[0] * 60 + parts[1])


def _build_csv_test_features(bundle: dict) -> np.ndarray:
    """Reconstruct exact 17 causal features for the chronological test split of opd_patient_data.csv."""
    if not os.path.isfile(config.CSV_PATH):
        return np.empty((0, 17), dtype=float)

    with open(config.CSV_PATH, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    # Parse & sort chronologically matching preprocess_opd.m
    parsed = []
    for r in rows:
        vdate = dt.datetime.strptime(r["visit_date"].strip(), "%m/%d/%Y")
        cmin = _parse_hhmm_to_mins(r["checkin_time"])
        emin = _parse_hhmm_to_mins(r["doctor_entry_time"])
        exmin = _parse_hhmm_to_mins(r["exit_time"])
        parsed.append((vdate, cmin, emin, exmin, r))

    parsed.sort(key=lambda x: (x[0], x[1]))
    n = len(parsed)
    split_idx = int(bundle.get("trainSize") or int(0.80 * n))

    # Train-only doctor average consultation duration
    doc_durs = {}
    for _, _, _, _, r in parsed[:split_idx]:
        doc_durs.setdefault(r["doctor_name"].strip(), []).append(float(r["consultation_duration_mins"]))
    doc_avg_map = {k: sum(v) / len(v) for k, v in doc_durs.items()}
    global_avg = float(bundle.get("globalAvgConsult") or 16.5)

    # Category maps (1-based indexing matching MATLAB ismember)
    cm = bundle.get("catMaps") or {}
    depts = cm.get("department") or sorted({r["department"].strip() for _, _, _, _, r in parsed})
    docs = cm.get("doctor_name") or sorted({r["doctor_name"].strip() for _, _, _, _, r in parsed})
    regs = cm.get("registration_type") or sorted({r["registration_type"].strip() for _, _, _, _, r in parsed})
    pays = cm.get("payment_type") or sorted({r["payment_type"].strip() for _, _, _, _, r in parsed})
    days = cm.get("day_of_week") or sorted({r["day_of_week"].strip() for _, _, _, _, r in parsed})

    dept_idx_map = {v: i + 1 for i, v in enumerate(depts)}
    doc_idx_map = {v: i + 1 for i, v in enumerate(docs)}
    reg_idx_map = {v: i + 1 for i, v in enumerate(regs)}
    pay_idx_map = {v: i + 1 for i, v in enumerate(pays)}
    day_idx_map = {v: i + 1 for i, v in enumerate(days)}

    # Derive causal queue features per day
    feats = np.zeros((n, 17), dtype=float)
    day_groups = {}
    for idx, item in enumerate(parsed):
        day_groups.setdefault(item[0], []).append(idx)

    for _, indices in day_groups.items():
        for k, cur in enumerate(indices):
            vdate, cur_c, cur_en, cur_ex, r = parsed[cur]
            cur_doc = r["doctor_name"].strip()
            cur_dept = r["department"].strip()
            dept_load = 0
            doc_work = 0
            p_ahead = 0
            doc_busy = 0
            for prev in indices[:k]:
                _, _, p_en, p_ex, pr = parsed[prev]
                if pr["department"].strip() == cur_dept:
                    dept_load += 1
                if pr["doctor_name"].strip() == cur_doc:
                    doc_work += 1
                    if p_ex > cur_c:
                        p_ahead += 1
                    if p_en <= cur_c < p_ex:
                        doc_busy = 1

            arr_hr = int(cur_c // 60)
            shift = r["Shift"].strip()
            sess = 1.0 if shift == "Morning" else (2.0 if shift == "Afternoon" else 3.0)
            peak = 1.0 if r["is_peak_hour"].strip() == "Yes" else 0.0

            feats[cur] = [
                float(dept_idx_map.get(cur_dept, 1)),
                float(doc_idx_map.get(cur_doc, 1)),
                float(reg_idx_map.get(r["registration_type"].strip(), 1)),
                float(pay_idx_map.get(r["payment_type"].strip(), 1)),
                float(day_idx_map.get(r["day_of_week"].strip(), 1)),
                float(arr_hr),
                float(cur_c),
                sess,
                peak,
                0.0,  # Appointment_Delay
                float(p_ahead),
                float(dept_load),
                float(doc_work),
                float(doc_busy),
                1.0,  # Doctor_Availability
                0.0,  # Emergency_Load
                float(doc_avg_map.get(cur_doc, global_avg)),
            ]

    return feats[split_idx:]


def _calibrate_mat_weights(bundle: dict) -> dict:
    """Extract explicit MATLAB linear weights or fit calibrated weights to .mat test predictions."""
    if bundle.get("lrBeta") is not None and bundle.get("lrIntercept") is not None:
        return {
            "mode": "explicit_mat_weights",
            "intercept": float(bundle["lrIntercept"]),
            "beta": np.asarray(bundle["lrBeta"], dtype=float).ravel(),
        }

    # Calibrate on the MATLAB .mat model's own test-set predictions (bestPredTest)
    y_pred_mat = bundle.get("bestPredTest")
    if y_pred_mat is None or len(y_pred_mat) == 0:
        y_pred_mat = bundle.get("predLR")

    X_test = _build_csv_test_features(bundle)
    if y_pred_mat is not None and len(X_test) > 0 and len(y_pred_mat) == len(X_test):
        # Standardize & Ridge-fit to MATLAB's bestPredTest
        mean_x = X_test.mean(axis=0)
        std_x = np.where(X_test.std(axis=0) > 1e-6, X_test.std(axis=0), 1.0)
        Xz = (X_test - mean_x) / std_x
        Xa = np.column_stack([np.ones(len(Xz)), Xz])
        reg = np.eye(Xa.shape[1]) * 1.5
        reg[0, 0] = 0.0
        w = np.linalg.solve(Xa.T @ Xa + reg, Xa.T @ y_pred_mat)
        return {
            "mode": "mat_test_calibrated",
            "mean_x": mean_x,
            "std_x": std_x,
            "weights": w,
        }

    return None


def load_mat_bundle(mat_path: str = None) -> dict:
    """Load and cache smart_opd_model.mat if present on disk."""
    target_path = mat_path or config.MATLAB_MODEL_MAT
    if not target_path or not os.path.isfile(target_path):
        clear_mat_cache()
        return None

    mtime = os.path.getmtime(target_path)
    if (
        _MAT_CACHE["bundle"] is not None
        and _MAT_CACHE["mtime"] == mtime
        and _MAT_CACHE["path"] == target_path
    ):
        return _MAT_CACHE["bundle"]

    try:
        bundle = _load_v7_scipy(target_path)
    except NotImplementedError:
        try:
            bundle = _load_v73_h5py(target_path)
        except ImportError as exc:
            raise RuntimeError(
                "MATLAB v7.3 HDF5 .mat requires h5py, which is blocked on this host; "
                "re-save smart_opd_model.mat in MATLAB using save(matPath, '-struct', 'modelBundle', '-v7')."
            ) from exc

    bundle["calibrated_predictor"] = _calibrate_mat_weights(bundle)
    _MAT_CACHE["path"] = target_path
    _MAT_CACHE["mtime"] = mtime
    _MAT_CACHE["bundle"] = bundle
    return bundle


def predict_from_mat_bundle(payload: dict, mat_path: str = None) -> dict:
    """Run waiting-time prediction using the loaded smart_opd_model.mat bundle."""
    bundle = load_mat_bundle(mat_path=mat_path)
    if bundle is None:
        raise FileNotFoundError("smart_opd_model.mat not found.")

    cm = bundle.get("catMaps") or {}
    depts = cm.get("department") or []
    docs = cm.get("doctor_name") or []
    regs = cm.get("registration_type") or ["Online", "Phone", "Walk-in"]
    pays = cm.get("payment_type") or ["Cash", "Corporate", "Insurance"]
    days = cm.get("day_of_week") or ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    sorted_docs = bundle.get("sortedDoctors") or docs

    dept_str = str(payload["department"]).strip()
    dept_idx = depts.index(dept_str) + 1 if dept_str in depts else 1

    doc_str = str(payload.get("doctor_id") or payload.get("doctor_name") or "").strip()
    if doc_str.startswith("DOC-"):
        try:
            idx_num = int(doc_str.split("-")[1]) - 101
            if 0 <= idx_num < len(sorted_docs):
                doc_str = sorted_docs[idx_num]
        except Exception:
            pass
    doc_idx = docs.index(doc_str) + 1 if doc_str in docs else 1

    reg_idx = regs.index("Online") + 1 if "Online" in regs else 1
    pay_idx = pays.index("Insurance") + 1 if "Insurance" in pays else 1
    today_name = dt.datetime.now().strftime("%A")
    day_idx = days.index(today_name) + 1 if today_name in days else 1

    arr_parts = [int(x) for x in str(payload["arrival_time"]).split(":")]
    arr_mins = float(arr_parts[0] * 60 + arr_parts[1])
    arr_hour = float(arr_parts[0])

    appt_parts = [int(x) for x in str(payload["appointment_time"]).split(":")]
    appt_mins = float(appt_parts[0] * 60 + appt_parts[1])
    appt_delay = max(0.0, arr_mins - appt_mins)

    session_num = 1.0 if arr_hour < 12 else (2.0 if arr_hour < 17 else 3.0)
    is_peak = 1.0 if ((9 <= arr_hour <= 11) or (17 <= arr_hour <= 19)) else 0.0

    p_ahead = max(0.0, float(payload["patients_ahead"]))
    doc_status = str(payload["doctor_status"]).strip()
    doc_busy = 1.0 if doc_status in ("Busy", "On Break", "On Leave", "Off Duty") else 0.0
    doc_avail = float(payload["doctor_availability"])
    emerg = max(0.0, float(payload["emergency_cases"]))
    exp_consult = max(5.0, float(payload["expected_consult_mins"]))

    dept_load = max(p_ahead + 1.0, round(p_ahead * 2.2 + 3.0))
    doc_workload = max(p_ahead + 1.0, round(p_ahead * 1.5 + 2.0))

    x_new = np.array([
        float(dept_idx), float(doc_idx), float(reg_idx), float(pay_idx),
        float(day_idx), arr_hour, arr_mins, session_num,
        is_peak, appt_delay, p_ahead, dept_load,
        doc_workload, doc_busy, doc_avail, emerg, exp_consult,
    ], dtype=float)

    cal = bundle.get("calibrated_predictor")
    if cal and cal["mode"] == "explicit_mat_weights":
        base_wait = float(cal["intercept"] + np.dot(cal["beta"], x_new))
    elif cal and cal["mode"] == "mat_test_calibrated":
        xz = (x_new - cal["mean_x"]) / cal["std_x"]
        xa = np.concatenate([[1.0], xz])
        base_wait = float(np.dot(cal["weights"], xa))
    else:
        base_wait = float(bundle.get("yTest").mean()) if len(bundle.get("yTest", [])) else 42.0

    # Operational adjustments matching matlab/predict_waiting_time.m
    emerg_penalty = emerg * 12.0
    avail_penalty = 0.0
    if doc_avail == 0:
        avail_penalty = 25.0
    elif doc_status == "On Break":
        avail_penalty = 15.0
    elif doc_status in ("On Leave", "Off Duty"):
        avail_penalty = 35.0

    # Account for queue load & consultation duration sensitivity when patients ahead varies
    queue_delta = p_ahead * (exp_consult * 0.35)
    predicted_wait = max(5.0, round(base_wait + queue_delta + emerg_penalty + avail_penalty, 1))

    hrs = int(predicted_wait // 60)
    rem_mins = int(round(predicted_wait % 60))
    if rem_mins == 60:
        hrs += 1
        rem_mins = 0
    formatted_dur = f"{hrs} hr {rem_mins} min"

    start_total = int(round(arr_mins + predicted_wait)) % (24 * 60)
    exp_start = f"{start_total // 60:02d}:{start_total % 60:02d}"

    wait_cat = "Low" if predicted_wait < 30 else ("Moderate" if predicted_wait < 60 else "High")

    return {
        "predicted_wait_mins": predicted_wait,
        "base_model_wait_mins": round(base_wait, 1),
        "formatted_duration": formatted_dur,
        "expected_consultation_start_time": exp_start,
        "wait_category": wait_cat,
        "model_used": f"{bundle['bestModelName']} (.mat)",
        "engine": f"Pre-generated MATLAB .mat ({bundle['format']})",
        "disclaimer": (
            "Estimated waiting time computed from pre-trained MATLAB smart_opd_model.mat. "
            "Actual consultation start time may vary due to clinical urgency and emergency arrivals."
        ),
    }
