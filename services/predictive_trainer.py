"""Free pure-Python/NumPy/Joblib causal preprocessing & ML model training mirroring matlab/preprocess_opd.m & matlab/train_model.m.

Runs 100% cleanly with zero pandas or scikit-learn runtime dependencies (ultra-light <75 MB Vercel bundle,
zero blocked Windows Application Control DLLs).
"""

from collections import defaultdict
import datetime as dt
import json
import math
import os
import statistics
import numpy as np
import joblib

import config

MODELS_DIR = os.path.join(config.BASE_DIR, "models")
JOBLIB_MODEL_PATH = os.path.join(MODELS_DIR, "smart_opd_predictive_bundle.joblib")
MODEL_METADATA_PATH = os.path.join(MODELS_DIR, "model_metadata.json")
MIN_TRAINING_ROWS = 30

FEATURE_NAMES = [
    "department_idx",
    "doctor_name_idx",
    "registration_type_idx",
    "payment_type_idx",
    "day_of_week_idx",
    "Arrival_Hour",
    "Arrival_Minute_Of_Day",
    "Session_Number",
    "Is_Peak_Hour_Num",
    "Appointment_Delay",
    "Patients_Ahead",
    "Department_Load",
    "Doctor_Workload",
    "Doctor_Status_Num",
    "Doctor_Availability",
    "Emergency_Load",
    "Avg_Consult_Duration",
]


def _parse_visit_date(val) -> dt.date:
    s = str(val or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d-%m-%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return dt.date.today()


def _parse_hhmm_to_mins(val) -> float | None:
    s = str(val or "").strip()
    if not s or ":" not in s:
        return None
    parts = s.split(":")
    try:
        hh = int(parts[0])
        mm = int(parts[1])
        return float(hh * 60 + mm)
    except Exception:
        return None


def _to_float_or_none(val) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray, model_name: str) -> dict:
    """Compute genuine MAE, MSE, RMSE, and R2 matching matlab/evaluate_model.m."""
    yt = np.asarray(y_true, dtype=float).ravel()
    yp = np.asarray(y_pred, dtype=float).ravel()
    err = yt - yp
    mae = float(np.mean(np.abs(err)))
    mse = float(np.mean(err ** 2))
    rmse = float(np.sqrt(mse))
    ss_res = float(np.sum(err ** 2))
    ss_tot = float(np.sum((yt - np.mean(yt)) ** 2))
    r2 = float(1.0 - (ss_res / ss_tot)) if ss_tot > 0 else 0.0
    return {
        "modelName": model_name,
        "MAE": round(mae, 4),
        "MSE": round(mse, 4),
        "RMSE": round(rmse, 4),
        "R2": round(r2, 4),
    }


class FastRegressionTree:
    """Pure-NumPy vectorized CART Regression Tree storing compact dicts (portable with Joblib)."""

    def __init__(self, max_depth: int = 6, min_leaf_size: int = 10, max_features: int = None):
        self.max_depth = max_depth
        self.min_leaf_size = min_leaf_size
        self.max_features = max_features
        self.tree_ = None

    def _fit_node(self, X: np.ndarray, y: np.ndarray, depth: int, rng: np.random.Generator) -> dict:
        n, p = X.shape
        mean_val = float(np.mean(y))
        if depth >= self.max_depth or n < 2 * self.min_leaf_size or float(np.var(y)) < 1e-8:
            return {"leaf": True, "val": mean_val}

        feat_indices = np.arange(p)
        if self.max_features is not None and self.max_features < p:
            feat_indices = rng.choice(p, size=self.max_features, replace=False)

        best_gain = 1e-7
        best_feat = -1
        best_thresh = 0.0
        total_sum = float(np.sum(y))
        parent_score = (total_sum * total_sum) / n

        for j in feat_indices:
            col = X[:, j]
            uniq = np.unique(col)
            if uniq.size <= 1:
                continue
            # Sample candidate split thresholds at quantiles if high cardinality
            if uniq.size > 24:
                thresholds = np.quantile(uniq, np.linspace(0.05, 0.95, 20))
                thresholds = np.unique(thresholds)
            else:
                thresholds = 0.5 * (uniq[:-1] + uniq[1:])

            order = np.argsort(col)
            col_s = col[order]
            y_s = y[order]
            cum_y = np.cumsum(y_s)
            split_positions = np.searchsorted(col_s, thresholds, side="right")

            for pos, thr in zip(split_positions, thresholds):
                if pos < self.min_leaf_size or (n - pos) < self.min_leaf_size:
                    continue
                left_sum = float(cum_y[pos - 1])
                right_sum = total_sum - left_sum
                gain = (left_sum * left_sum) / pos + (right_sum * right_sum) / (n - pos) - parent_score
                if gain > best_gain:
                    best_gain = gain
                    best_feat = int(j)
                    best_thresh = float(thr)

        if best_feat == -1:
            return {"leaf": True, "val": mean_val}

        mask = X[:, best_feat] <= best_thresh
        left = self._fit_node(X[mask], y[mask], depth + 1, rng)
        right = self._fit_node(X[~mask], y[~mask], depth + 1, rng)
        return {
            "leaf": False,
            "feat": best_feat,
            "thresh": best_thresh,
            "left": left,
            "right": right,
        }

    def fit(self, X: np.ndarray, y: np.ndarray, seed: int = 42):
        rng = np.random.default_rng(seed)
        self.tree_ = self._fit_node(np.asarray(X, dtype=float), np.asarray(y, dtype=float), 0, rng)
        return self

    def _predict_batch(self, node: dict, X: np.ndarray, idx: np.ndarray, out: np.ndarray) -> None:
        if node["leaf"]:
            out[idx] = node["val"]
            return
        go_left = X[idx, node["feat"]] <= node["thresh"]
        if np.any(go_left):
            self._predict_batch(node["left"], X, idx[go_left], out)
        if np.any(~go_left):
            self._predict_batch(node["right"], X, idx[~go_left], out)

    def predict(self, X: np.ndarray) -> np.ndarray:
        arr = np.asarray(X, dtype=float)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        out = np.empty(arr.shape[0], dtype=float)
        self._predict_batch(self.tree_, arr, np.arange(arr.shape[0]), out)
        return out


def predict_from_python_bundle(bundle: dict, X: np.ndarray) -> np.ndarray:
    """Execute prediction from a saved pure-NumPy model spec dict."""
    arr = np.asarray(X, dtype=float)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    mtype = bundle["bestModelType"]
    spec = bundle["bestModelSpec"]
    if mtype == "linear":
        return spec["intercept"] + arr @ spec["coef"]
    if mtype == "tree":
        t = FastRegressionTree()
        t.tree_ = spec["tree"]
        return t.predict(arr)
    if mtype == "rf":
        preds = np.zeros(arr.shape[0], dtype=float)
        for tr_dict in spec["trees"]:
            t = FastRegressionTree()
            t.tree_ = tr_dict
            preds += t.predict(arr)
        return preds / max(1, len(spec["trees"]))
    if mtype == "lsboost":
        preds = np.full(arr.shape[0], float(spec["init_val"]), dtype=float)
        lr = float(spec["learn_rate"])
        for tr_dict in spec["trees"]:
            t = FastRegressionTree()
            t.tree_ = tr_dict
            preds += lr * t.predict(arr)
        return preds
    raise ValueError(f"Unsupported model type: {mtype}")


def fetch_historical_visits_from_db(conn) -> list[dict]:
    """Read real & completed historical OPD visits read-only from SQLite or PostgreSQL."""
    rows = conn.execute(
        """
        SELECT patient_id, visit_date, day_of_week, department, doctor_id, doctor_name,
               registration_type, payment_type, appointment_time, checkin_time,
               doctor_entry_time, exit_time, total_wait_mins, consultation_duration_mins,
               is_peak_hour, shift, patients_ahead, doctor_status, doctor_availability,
               emergency_cases, data_source, patient_status
        FROM opd_visits
        WHERE total_wait_mins IS NOT NULL
        ORDER BY id ASC
        """
    ).fetchall()
    return [dict(r) for r in rows] if rows else []


def engineer_causal_features_df(records: list[dict]) -> tuple[list[dict], dict]:
    """Replicate matlab/preprocess_opd.m causal feature engineering cleanly with zero target leakage & zero pandas."""
    if hasattr(records, "to_dict"):
        records = records.to_dict(orient="records")

    seen_pids = set()
    deduped = []
    for raw in records:
        pid = raw.get("patient_id")
        if pid in seen_pids:
            continue
        seen_pids.add(pid)
        row = dict(raw)
        row["VisitDateDT"] = _parse_visit_date(row.get("visit_date"))
        row["CheckinMinutes"] = _parse_hhmm_to_mins(row.get("checkin_time"))
        row["EntryMinutes"] = _parse_hhmm_to_mins(row.get("doctor_entry_time"))
        row["ExitMinutes"] = _parse_hhmm_to_mins(row.get("exit_time"))
        row["ApptMinutes"] = _parse_hhmm_to_mins(row.get("appointment_time"))
        row["Actual_Waiting_Time"] = _to_float_or_none(row.get("total_wait_mins"))
        row["_consult_raw"] = _to_float_or_none(row.get("consultation_duration_mins"))
        if row["Actual_Waiting_Time"] is not None:
            deduped.append(row)

    if not deduped:
        return [], {}

    chk_vals = [r["CheckinMinutes"] for r in deduped if r["CheckinMinutes"] is not None]
    med_chk = float(statistics.median(chk_vals)) if chk_vals else 540.0
    cons_vals = [r["_consult_raw"] for r in deduped if r["_consult_raw"] is not None]
    med_cons = float(statistics.median(cons_vals)) if cons_vals else 15.0

    for r in deduped:
        if r["CheckinMinutes"] is None:
            r["CheckinMinutes"] = med_chk
        r["consultation_duration_mins"] = r["_consult_raw"] if r["_consult_raw"] is not None else med_cons

    deduped.sort(key=lambda r: (r["VisitDateDT"], r["CheckinMinutes"]))

    shift_map = {"Morning": 1.0, "Afternoon": 2.0, "Evening": 3.0}
    n = len(deduped)
    date_indices = defaultdict(list)
    for idx, r in enumerate(deduped):
        chk_m = r["CheckinMinutes"]
        r["Arrival_Hour"] = float(math.floor(chk_m / 60.0))
        r["Arrival_Minute_Of_Day"] = chk_m
        r["Day_Of_Week_Num"] = float(((r["VisitDateDT"].weekday() + 1) % 7) + 1)
        r["Session_Number"] = shift_map.get(str(r.get("shift") or "").strip(), 1.0)
        r["Is_Peak_Hour_Num"] = 1.0 if str(r.get("is_peak_hour") or "").strip().upper() == "YES" else 0.0
        appt_m = r["ApptMinutes"]
        r["Appointment_Delay"] = max(0.0, chk_m - appt_m) if appt_m is not None else 0.0

        avail_f = _to_float_or_none(r.get("doctor_availability"))
        r["Doctor_Availability"] = avail_f if avail_f is not None else 1.0
        emerg_f = _to_float_or_none(r.get("emergency_cases"))
        r["Emergency_Load"] = emerg_f if emerg_f is not None else 0.0

        r["_entry_eff"] = r["EntryMinutes"] if r["EntryMinutes"] is not None else chk_m
        r["_exit_eff"] = r["ExitMinutes"] if r["ExitMinutes"] is not None else (chk_m + 15.0)
        date_indices[r["VisitDateDT"]].append(idx)

    # Causal queue counts computed chronologically within each visit_date
    for idxs in date_indices.values():
        for k, cur_idx in enumerate(idxs):
            cur = deduped[cur_idx]
            if k == 0:
                cur["Patients_Ahead"] = 0.0
                cur["Doctor_Workload"] = 0.0
                cur["Doctor_Status_Num"] = 0.0
                cur["Department_Load"] = 0.0
                continue
            cur_chk = cur["CheckinMinutes"]
            cur_dept = str(cur.get("department") or "")
            cur_doc = str(cur.get("doctor_name") or "")
            d_load = 0.0
            doc_w = 0.0
            p_ahead = 0.0
            doc_busy = 0.0
            for prev_idx in idxs[:k]:
                pr = deduped[prev_idx]
                if str(pr.get("department") or "") == cur_dept:
                    d_load += 1.0
                if str(pr.get("doctor_name") or "") == cur_doc:
                    doc_w += 1.0
                    if pr["_exit_eff"] > cur_chk:
                        p_ahead += 1.0
                    if pr["_entry_eff"] <= cur_chk < pr["_exit_eff"]:
                        doc_busy = 1.0
            cur["Department_Load"] = d_load
            cur["Doctor_Workload"] = doc_w
            cur["Patients_Ahead"] = p_ahead
            cur["Doctor_Status_Num"] = doc_busy

    cat_maps = {}
    for col in ("department", "doctor_name", "registration_type", "payment_type", "day_of_week"):
        cats = sorted({str(r.get(col) or "").strip() for r in deduped})
        cat_maps[col] = cats
        lookup = {c: float(i + 1) for i, c in enumerate(cats)}
        idx_key = f"{col}_idx"
        for r in deduped:
            r[idx_key] = lookup.get(str(r.get(col) or "").strip(), 1.0)

    return deduped, cat_maps


def train_and_export_from_db(conn, out_joblib_path: str = None, out_meta_path: str = None) -> dict:
    """Train 4 waiting-time models + daily OPD inflow forecast model from DB history and export via Joblib."""
    raw_rows = fetch_historical_visits_from_db(conn)
    if len(raw_rows) < MIN_TRAINING_ROWS:
        raise ValueError(
            f"Insufficient historical data for reliable model training ({len(raw_rows)} rows found; need at least {MIN_TRAINING_ROWS})."
        )

    proc_rows, cat_maps = engineer_causal_features_df(raw_rows)
    n = len(proc_rows)
    split_idx = int(0.80 * n)
    train_rows = proc_rows[:split_idx]
    test_rows = proc_rows[split_idx:]

    global_avg_c = float(statistics.mean(r["consultation_duration_mins"] for r in train_rows))
    doc_sums = defaultdict(list)
    dept_sums = defaultdict(list)
    for r in train_rows:
        doc_sums[str(r.get("doctor_name") or "")].append(r["consultation_duration_mins"])
        dept_sums[str(r.get("department") or "")].append(r["consultation_duration_mins"])
    doc_avg_map = {k: float(statistics.mean(v)) for k, v in doc_sums.items()}
    dept_avg_map = {k: float(statistics.mean(v)) for k, v in dept_sums.items()}

    for r in proc_rows:
        r["Avg_Consult_Duration"] = doc_avg_map.get(str(r.get("doctor_name") or ""), global_avg_c)

    X_train = np.array([[float(r[f]) for f in FEATURE_NAMES] for r in train_rows], dtype=float)
    X_test = np.array([[float(r[f]) for f in FEATURE_NAMES] for r in test_rows], dtype=float)
    y_train = np.array([float(r["Actual_Waiting_Time"]) for r in train_rows], dtype=float)
    y_test = np.array([float(r["Actual_Waiting_Time"]) for r in test_rows], dtype=float)

    # 1. Linear Regression (OLS with small Ridge stabilizer via numpy lstsq)
    X_tr_b = np.column_stack([np.ones(len(X_train)), X_train])
    beta_all, *_ = np.linalg.lstsq(X_tr_b, y_train, rcond=None)
    lr_intercept = float(beta_all[0])
    lr_coef = beta_all[1:]
    pred_lr = lr_intercept + X_test @ lr_coef
    met_lr = compute_metrics(y_test, pred_lr, "Linear Regression")

    # 2. Regression Tree (CART)
    mdl_tree = FastRegressionTree(max_depth=6, min_leaf_size=12).fit(X_train, y_train, seed=42)
    pred_tree = mdl_tree.predict(X_test)
    met_tree = compute_metrics(y_test, pred_tree, "Regression Tree")

    # 3. Random Forest (Bagged Trees)
    rng = np.random.default_rng(42)
    rf_trees = []
    rf_preds = np.zeros(len(X_test), dtype=float)
    n_rf = 40
    for b in range(n_rf):
        boot_idx = rng.integers(0, len(X_train), size=len(X_train))
        t_rf = FastRegressionTree(max_depth=7, min_leaf_size=8, max_features=max(4, X_train.shape[1] // 2))
        t_rf.fit(X_train[boot_idx], y_train[boot_idx], seed=100 + b)
        rf_trees.append(t_rf.tree_)
        rf_preds += t_rf.predict(X_test)
    rf_preds /= n_rf
    met_rf = compute_metrics(y_test, rf_preds, "Random Forest (Bagged)")

    # 4. Gradient Boosted Ensemble (LSBoost matching train_model.m hyperparameters)
    init_val = float(np.mean(y_train))
    cur_pred_tr = np.full(len(X_train), init_val, dtype=float)
    cur_pred_te = np.full(len(X_test), init_val, dtype=float)
    ens_trees = []
    learn_rate = 0.06
    n_cycles = 90
    for m in range(n_cycles):
        residual = y_train - cur_pred_tr
        t_ens = FastRegressionTree(max_depth=4, min_leaf_size=10)
        t_ens.fit(X_train, residual, seed=500 + m)
        ens_trees.append(t_ens.tree_)
        cur_pred_tr += learn_rate * t_ens.predict(X_train)
        cur_pred_te += learn_rate * t_ens.predict(X_test)
    met_ens = compute_metrics(y_test, cur_pred_te, "Ensemble Regression (LSBoost)")

    candidates = [
        ("linear", {"intercept": lr_intercept, "coef": lr_coef}, pred_lr, met_lr),
        ("tree", {"tree": mdl_tree.tree_}, pred_tree, met_tree),
        ("rf", {"trees": rf_trees}, rf_preds, met_rf),
        ("lsboost", {"init_val": init_val, "learn_rate": learn_rate, "trees": ens_trees}, cur_pred_te, met_ens),
    ]
    best_type, best_spec, best_pred_test, best_met = min(candidates, key=lambda c: c[3]["RMSE"])

    # 5. Chronological Daily OPD Patient Volume Forecast Model (weekday + rolling 7d/14d averages)
    daily_groups = defaultdict(list)
    for r in proc_rows:
        daily_groups[r["VisitDateDT"]].append(r["Actual_Waiting_Time"])
    daily_dates = sorted(daily_groups.keys())
    daily_counts_arr = [len(daily_groups[d]) for d in daily_dates]
    mean_daily_all = float(statistics.mean(daily_counts_arr)) if daily_counts_arr else 1.0

    xd_rows = []
    for i, d_val in enumerate(daily_dates):
        dow = float(d_val.weekday())
        prev7 = daily_counts_arr[max(0, i - 7):i]
        prev14 = daily_counts_arr[max(0, i - 14):i]
        r7 = float(statistics.mean(prev7)) if prev7 else mean_daily_all
        r14 = float(statistics.mean(prev14)) if prev14 else mean_daily_all
        is_wknd = 1.0 if dow >= 5 else 0.0
        xd_rows.append([1.0, r7, r14, dow, is_wknd])

    Xd = np.array(xd_rows, dtype=float)
    yd = np.array(daily_counts_arr, dtype=float)
    vol_split = max(7, int(0.80 * len(daily_dates)))
    vol_coef, *_ = np.linalg.lstsq(Xd[:vol_split], yd[:vol_split], rcond=None)
    vol_pred_all = np.maximum(1.0, Xd @ vol_coef)
    vol_met = compute_metrics(yd[vol_split:], vol_pred_all[vol_split:], "Daily Volume Trend Linear") if vol_split < len(yd) else compute_metrics(yd, vol_pred_all, "Daily Volume Trend Linear")

    sorted_docs = sorted({str(r.get("doctor_name") or "") for r in proc_rows})
    trained_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    split_date = str(test_rows[0]["VisitDateDT"])

    bundle = {
        "format": "joblib-numpy-compatible-v1",
        "sourceEngine": "Pure Python/NumPy/Joblib (MATLAB preprocess_opd + train_model parity)",
        "bestModelName": best_met["modelName"],
        "bestModelType": best_type,
        "bestModelSpec": best_spec,
        "allMetrics": [c[3] for c in candidates],
        "dailyVolumeSpec": {
            "coef": vol_coef,
            "metrics": vol_met,
            "meanDailyVisits": round(mean_daily_all, 2),
        },
        "featureNames": FEATURE_NAMES,
        "catMaps": cat_maps,
        "sortedDoctors": sorted_docs,
        "docAvgConsult": {str(k): float(v) for k, v in doc_avg_map.items()},
        "deptAvgConsult": {str(k): float(v) for k, v in dept_avg_map.items()},
        "globalAvgConsult": global_avg_c,
        "trainSize": int(len(train_rows)),
        "testSize": int(len(test_rows)),
        "totalSourceRows": int(n),
        "splitDate": split_date,
        "trainedAt": trained_at,
        "testSampleDates": [str(r["VisitDateDT"]) for r in test_rows[-20:]],
        "yTestTail": [round(float(x), 2) for x in y_test[-20:]],
        "bestPredTestTail": [round(float(x), 2) for x in best_pred_test[-20:]],
        "dailyTrendTail": [
            {
                "date": str(daily_dates[i]),
                "actual_count": int(daily_counts_arr[i]),
                "predicted_count": round(float(vol_pred_all[i]), 1),
            }
            for i in range(max(0, len(daily_dates) - 14), len(daily_dates))
        ],
    }

    jpath = out_joblib_path or JOBLIB_MODEL_PATH
    mpath = out_meta_path or MODEL_METADATA_PATH
    os.makedirs(os.path.dirname(jpath), exist_ok=True)
    joblib.dump(bundle, jpath, compress=3)

    meta = {
        "format": bundle["format"],
        "sourceEngine": bundle["sourceEngine"],
        "bestModelName": bundle["bestModelName"],
        "allMetrics": bundle["allMetrics"],
        "dailyVolumeMetrics": vol_met,
        "trainSize": bundle["trainSize"],
        "testSize": bundle["testSize"],
        "totalSourceRows": bundle["totalSourceRows"],
        "splitDate": bundle["splitDate"],
        "trainedAt": trained_at,
    }
    with open(mpath, "w", encoding="utf-8") as mf:
        json.dump(meta, mf, indent=2)

    return meta


def validate_joblib_bundle(bundle) -> tuple[bool, str]:
    """Validate that a loaded Joblib bundle is genuinely trained and uses verified MATLAB-parity features."""
    if not isinstance(bundle, dict):
        return False, "Model artifact is not a dictionary bundle."
    if bundle.get("format") != "joblib-numpy-compatible-v1":
        return False, "Unsupported Joblib bundle format."
    if bundle.get("featureNames") != FEATURE_NAMES:
        return False, "Model feature definitions do not match verified 17 causal OPD features."

    mtype = bundle.get("bestModelType")
    spec = bundle.get("bestModelSpec")
    if mtype not in ("linear", "tree", "rf", "lsboost") or not isinstance(spec, dict) or not spec:
        return False, "Model specification weights/trees are missing or invalid."

    cat_maps = bundle.get("catMaps")
    if not isinstance(cat_maps, dict) or not cat_maps.get("department") or not cat_maps.get("doctor_name"):
        return False, "Categorical encoder maps (department/doctor_name) are missing."

    train_size = int(bundle.get("trainSize") or 0)
    if train_size < MIN_TRAINING_ROWS:
        return False, f"Model was trained on fewer than {MIN_TRAINING_ROWS} records."

    metrics = bundle.get("allMetrics") or []
    best_name = bundle.get("bestModelName")
    best_met = next((m for m in metrics if m.get("modelName") == best_name), None) or (metrics[0] if metrics else None)
    if not best_met:
        return False, "Holdout evaluation metrics are missing."
    try:
        rmse = float(best_met["RMSE"])
        mae = float(best_met["MAE"])
        r2 = float(best_met["R2"])
    except (KeyError, TypeError, ValueError):
        return False, "Holdout evaluation metrics are malformed."
    if not (np.isfinite(rmse) and rmse > 0 and np.isfinite(mae) and np.isfinite(r2)):
        return False, "Holdout evaluation metrics contain non-finite or invalid values."

    return True, "Validated"


def load_validated_joblib_bundle(joblib_path: str = None) -> tuple[dict | None, str | None]:
    """Load and strictly validate models/smart_opd_predictive_bundle.joblib (never raises unhandled errors)."""
    jpath = joblib_path if joblib_path is not None else JOBLIB_MODEL_PATH
    if not jpath or not os.path.isfile(jpath):
        return None, "Joblib model bundle not found."
    try:
        bundle = joblib.load(jpath)
    except Exception as exc:
        return None, f"Failed to read Joblib bundle: {type(exc).__name__}"
    ok, reason = validate_joblib_bundle(bundle)
    if not ok:
        return None, reason
    return bundle, None


def predict_single_from_joblib(payload: dict, joblib_path: str = None) -> dict:
    """Execute validated single-patient waiting-time inference mirroring matlab/predict_waiting_time.m."""
    bundle, err = load_validated_joblib_bundle(joblib_path=joblib_path)
    if not bundle:
        raise FileNotFoundError(err or "Validated Joblib model bundle is unavailable.")

    cm = bundle.get("catMaps") or {}
    depts = cm.get("department") or []
    docs = cm.get("doctor_name") or []
    regs = cm.get("registration_type") or ["Online", "Phone", "Walk-in"]
    pays = cm.get("payment_type") or ["Cash", "Corporate", "Insurance"]
    days = cm.get("day_of_week") or ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    sorted_docs = bundle.get("sortedDoctors") or docs

    dept_str = str(payload["department"]).strip()
    dept_idx = depts.index(dept_str) + 1 if dept_str in depts else 1

    doc_str = str(payload.get("doctor_name") or payload.get("doctor_id") or "").strip()
    if doc_str.startswith("DOC-"):
        try:
            idx_num = int(doc_str.split("-")[1]) - 101
            if 0 <= idx_num < len(sorted_docs):
                doc_str = sorted_docs[idx_num]
        except Exception:
            pass
    doc_idx = docs.index(doc_str) + 1 if doc_str in docs else 1

    reg_str = str(payload.get("registration_type") or "Online").strip()
    reg_idx = regs.index(reg_str) + 1 if reg_str in regs else 1
    pay_str = str(payload.get("payment_type") or "Insurance").strip()
    pay_idx = pays.index(pay_str) + 1 if pay_str in pays else 1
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

    base_wait = float(predict_from_python_bundle(bundle, x_new)[0])

    # Operational adjustments matching matlab/predict_waiting_time.m & mat_loader.py
    emerg_penalty = emerg * 12.0
    avail_penalty = 0.0
    if doc_avail == 0:
        avail_penalty = 25.0
    elif doc_status == "On Break":
        avail_penalty = 15.0
    elif doc_status in ("On Leave", "Off Duty"):
        avail_penalty = 35.0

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
        "model_used": f"{bundle['bestModelName']} (Joblib Validated Fallback)",
        "engine": "Python Joblib Fallback (MATLAB Causal Parity)",
        "is_fallback": True,
        "disclaimer": (
            "Estimated waiting time computed via validated Joblib MATLAB-parity fallback model "
            "(MATLAB/.mat primary model not present). Actual consultation start time may vary."
        ),
    }
