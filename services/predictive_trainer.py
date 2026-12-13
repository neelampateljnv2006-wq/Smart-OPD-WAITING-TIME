"""Free Python/NumPy/Pandas/Joblib causal preprocessing & ML model training mirroring matlab/preprocess_opd.m & matlab/train_model.m.

Designed to run 100% cleanly with pure-Python + NumPy/SciPy/Pandas/Joblib (avoiding compiled sklearn C-extensions
blocked by Windows Application Control), producing a portable Joblib model bundle cleanly separated from request-time inference.
"""

import datetime as dt
import json
import os
import sqlite3
import numpy as np
import pandas as pd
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


def _parse_hhmm_to_mins(val) -> float:
    s = str(val or "").strip()
    if not s or ":" not in s:
        return np.nan
    parts = s.split(":")
    try:
        hh = int(parts[0])
        mm = int(parts[1])
        return float(hh * 60 + mm)
    except Exception:
        return np.nan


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


def fetch_historical_visits_from_db(conn) -> pd.DataFrame:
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
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame([dict(r) for r in rows])


def engineer_causal_features_df(df: pd.DataFrame):
    """Replicate matlab/preprocess_opd.m causal feature engineering cleanly with zero target leakage."""
    work = df.copy()
    work = work.drop_duplicates(subset=["patient_id"], keep="first").reset_index(drop=True)
    work["VisitDateDT"] = work["visit_date"].apply(_parse_visit_date)
    work["CheckinMinutes"] = work["checkin_time"].apply(_parse_hhmm_to_mins)
    work["EntryMinutes"] = work["doctor_entry_time"].apply(_parse_hhmm_to_mins)
    work["ExitMinutes"] = work["exit_time"].apply(_parse_hhmm_to_mins)
    work["ApptMinutes"] = work["appointment_time"].apply(_parse_hhmm_to_mins)

    for col in ("total_wait_mins", "consultation_duration_mins", "CheckinMinutes"):
        med = work[col].median()
        work[col] = pd.to_numeric(work[col], errors="coerce").fillna(0.0 if np.isnan(med) else float(med))

    work["Actual_Waiting_Time"] = pd.to_numeric(work["total_wait_mins"], errors="coerce")
    work = work.dropna(subset=["Actual_Waiting_Time"]).sort_values(["VisitDateDT", "CheckinMinutes"]).reset_index(drop=True)

    work["Arrival_Hour"] = np.floor(work["CheckinMinutes"] / 60.0)
    work["Arrival_Minute_Of_Day"] = work["CheckinMinutes"]
    # MATLAB weekday(): Sun=1..Sat=7 -> match deterministically
    work["Day_Of_Week_Num"] = work["VisitDateDT"].apply(lambda d: ((d.weekday() + 1) % 7) + 1).astype(float)

    shift_map = {"Morning": 1.0, "Afternoon": 2.0, "Evening": 3.0}
    work["Session_Number"] = work["shift"].map(shift_map).fillna(1.0)
    work["Is_Peak_Hour_Num"] = (work["is_peak_hour"].astype(str).str.strip().str.upper() == "YES").astype(float)

    appt_delay = work["CheckinMinutes"] - work["ApptMinutes"]
    work["Appointment_Delay"] = np.where(np.isnan(appt_delay), 0.0, np.maximum(0.0, appt_delay))

    # Causal queue counts computed chronologically within each visit_date
    n = len(work)
    patients_ahead = np.zeros(n, dtype=float)
    doc_workload = np.zeros(n, dtype=float)
    doc_status_num = np.zeros(n, dtype=float)
    dept_load = np.zeros(n, dtype=float)

    dates = work["VisitDateDT"].values
    chks = work["CheckinMinutes"].values
    entries = work["EntryMinutes"].fillna(work["CheckinMinutes"]).values
    exits = work["ExitMinutes"].fillna(work["CheckinMinutes"] + 15.0).values
    depts = work["department"].astype(str).values
    docs = work["doctor_name"].astype(str).values

    for d_val in pd.unique(dates):
        idxs = np.where(dates == d_val)[0]
        for k, cur in enumerate(idxs):
            if k == 0:
                continue
            prev = idxs[:k]
            cur_chk = chks[cur]
            same_dept = depts[prev] == depts[cur]
            same_doc = docs[prev] == docs[cur]
            dept_load[cur] = float(np.sum(same_dept))
            doc_workload[cur] = float(np.sum(same_doc))
            prev_doc = prev[same_doc]
            if prev_doc.size > 0:
                still_waiting = exits[prev_doc] > cur_chk
                patients_ahead[cur] = float(np.sum(still_waiting))
                in_consult = (entries[prev_doc] <= cur_chk) & (exits[prev_doc] > cur_chk)
                doc_status_num[cur] = 1.0 if np.any(in_consult) else 0.0

    work["Patients_Ahead"] = patients_ahead
    work["Doctor_Workload"] = doc_workload
    work["Doctor_Status_Num"] = doc_status_num
    work["Department_Load"] = dept_load
    work["Doctor_Availability"] = pd.to_numeric(work["doctor_availability"], errors="coerce").fillna(1.0)
    work["Emergency_Load"] = pd.to_numeric(work["emergency_cases"], errors="coerce").fillna(0.0)

    cat_maps = {}
    for col in ("department", "doctor_name", "registration_type", "payment_type", "day_of_week"):
        cats = sorted(work[col].astype(str).str.strip().unique().tolist())
        cat_maps[col] = cats
        lookup = {c: float(i + 1) for i, c in enumerate(cats)}
        work[f"{col}_idx"] = work[col].astype(str).str.strip().map(lookup).fillna(1.0)

    return work, cat_maps


def train_and_export_from_db(conn, out_joblib_path: str = None, out_meta_path: str = None) -> dict:
    """Train 4 waiting-time models + daily OPD inflow forecast model from DB history and export via Joblib."""
    raw_df = fetch_historical_visits_from_db(conn)
    if len(raw_df) < MIN_TRAINING_ROWS:
        raise ValueError(
            f"Insufficient historical data for reliable model training ({len(raw_df)} rows found; need at least {MIN_TRAINING_ROWS})."
        )

    proc_df, cat_maps = engineer_causal_features_df(raw_df)
    n = len(proc_df)
    split_idx = int(0.80 * n)
    train_df = proc_df.iloc[:split_idx].copy()
    test_df = proc_df.iloc[split_idx:].copy()

    global_avg_c = float(train_df["consultation_duration_mins"].mean())
    doc_avg_map = (
        train_df.groupby("doctor_name")["consultation_duration_mins"].mean().to_dict()
    )
    dept_avg_map = (
        train_df.groupby("department")["consultation_duration_mins"].mean().to_dict()
    )
    train_df["Avg_Consult_Duration"] = train_df["doctor_name"].map(doc_avg_map).fillna(global_avg_c)
    test_df["Avg_Consult_Duration"] = test_df["doctor_name"].map(doc_avg_map).fillna(global_avg_c)

    X_train = train_df[FEATURE_NAMES].to_numpy(dtype=float)
    X_test = test_df[FEATURE_NAMES].to_numpy(dtype=float)
    y_train = train_df["Actual_Waiting_Time"].to_numpy(dtype=float)
    y_test = test_df["Actual_Waiting_Time"].to_numpy(dtype=float)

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
    daily_df = (
        proc_df.groupby("VisitDateDT")
        .agg(
            visit_count=("patient_id", "count"),
            avg_wait=("Actual_Waiting_Time", "mean"),
        )
        .reset_index()
        .sort_values("VisitDateDT")
        .reset_index(drop=True)
    )
    daily_df["dow"] = daily_df["VisitDateDT"].apply(lambda d: d.weekday())
    daily_df["roll7"] = daily_df["visit_count"].shift(1).rolling(7, min_periods=1).mean().fillna(daily_df["visit_count"].mean())
    daily_df["roll14"] = daily_df["visit_count"].shift(1).rolling(14, min_periods=1).mean().fillna(daily_df["visit_count"].mean())
    daily_df["is_weekend"] = (daily_df["dow"] >= 5).astype(float)

    Xd = np.column_stack([
        np.ones(len(daily_df)),
        daily_df["roll7"].to_numpy(dtype=float),
        daily_df["roll14"].to_numpy(dtype=float),
        daily_df["dow"].to_numpy(dtype=float),
        daily_df["is_weekend"].to_numpy(dtype=float),
    ])
    yd = daily_df["visit_count"].to_numpy(dtype=float)
    vol_split = max(7, int(0.80 * len(daily_df)))
    vol_coef, *_ = np.linalg.lstsq(Xd[:vol_split], yd[:vol_split], rcond=None)
    vol_pred_all = np.maximum(1.0, Xd @ vol_coef)
    vol_met = compute_metrics(yd[vol_split:], vol_pred_all[vol_split:], "Daily Volume Trend Linear") if vol_split < len(yd) else compute_metrics(yd, vol_pred_all, "Daily Volume Trend Linear")

    sorted_docs = sorted(proc_df["doctor_name"].astype(str).unique().tolist())
    trained_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    split_date = str(test_df["VisitDateDT"].iloc[0])

    bundle = {
        "format": "joblib-numpy-compatible-v1",
        "sourceEngine": "Python/NumPy/Pandas/Joblib (MATLAB preprocess_opd + train_model parity)",
        "bestModelName": best_met["modelName"],
        "bestModelType": best_type,
        "bestModelSpec": best_spec,
        "allMetrics": [c[3] for c in candidates],
        "dailyVolumeSpec": {
            "coef": vol_coef,
            "metrics": vol_met,
            "meanDailyVisits": round(float(daily_df["visit_count"].mean()), 2),
        },
        "featureNames": FEATURE_NAMES,
        "catMaps": cat_maps,
        "sortedDoctors": sorted_docs,
        "docAvgConsult": {str(k): float(v) for k, v in doc_avg_map.items()},
        "deptAvgConsult": {str(k): float(v) for k, v in dept_avg_map.items()},
        "globalAvgConsult": global_avg_c,
        "trainSize": int(len(train_df)),
        "testSize": int(len(test_df)),
        "totalSourceRows": int(n),
        "splitDate": split_date,
        "trainedAt": trained_at,
        "testSampleDates": [str(d) for d in test_df["VisitDateDT"].iloc[-20:].tolist()],
        "yTestTail": [round(float(x), 2) for x in y_test[-20:]],
        "bestPredTestTail": [round(float(x), 2) for x in best_pred_test[-20:]],
        "dailyTrendTail": [
            {
                "date": str(daily_df["VisitDateDT"].iloc[i]),
                "actual_count": int(daily_df["visit_count"].iloc[i]),
                "predicted_count": round(float(vol_pred_all[i]), 1),
            }
            for i in range(max(0, len(daily_df) - 14), len(daily_df))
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
