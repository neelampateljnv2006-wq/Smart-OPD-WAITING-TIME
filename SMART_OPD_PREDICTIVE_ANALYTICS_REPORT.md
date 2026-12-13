# SMART OPD – Automated Predictive Analytics & Free-Tier Audit Report

**Branch:** `feat/automated-predictive-analytics` (branched cleanly from `main`; `main`, `.env` `USE_SQLALCHEMY_DAL=0`, `db/smart_opd.db`, and Supabase database state untouched)

---

## 1. Existing Architecture Before Implementation

- **Backend:** Flask (`app.py`, ~2,669 lines) with RBAC (`admin`, `doctor`, `receptionist`, `pharmacist`, `lab_tech`, `patient`), CSRF protection, session timeouts, audit logging, and modular service layer under `services/`.
- **Database:** Local SQLite (`db/smart_opd.db`, 24 tables, 2,549 historical OPD visits + active queues, doctors, departments, treatments, appointments, medical records, billing, pharmacy, laboratory) with ready-to-enable SQLAlchemy/PostgreSQL DAL (`db/database.py`, `USE_SQLALCHEMY_DAL=0`).
- **Frontend:** Jinja2 server-rendered templates (`templates/*.html`), custom dark-navy/teal CSS design system (`static/css/styles.css`), vanilla JavaScript (`static/js/*.js`), and local Chart.js (`static/js/chart.umd.min.js`).
- **MATLAB Integration (Audit Findings):**
  - 8 MATLAB scripts present in `matlab/` (`import_opd_data.m`, `preprocess_opd.m`, `analyze_opd.m`, `train_model.m`, `predict_waiting_time.m`, `evaluate_model.m`, `generate_visualizations.m`, `run_all_pipeline.m`).
  - `services/matlab_bridge.py` and `services/mat_loader.py` support local MATLAB or pre-generated `matlab/outputs/smart_opd_model.mat`.
  - **Gap discovered on disk:** Neither MATLAB Desktop/Runtime nor `matlab/outputs/smart_opd_model.mat` existed locally; only 2 PNGs (`actual_vs_predicted.png`, `model_performance.png`) existed in `matlab/outputs/` while 8 PNGs existed in `static/charts/`. Because no `.mat` model file existed on disk, automated live predictive forecasting was not active yet.
  - **Host OS Constraint Discovered:** `scikit-learn` `1.10.0` installed cleanly via `pip` but cannot be imported on this Windows machine because Windows Application Control Policy blocks its compiled `_isfinite.cp313-win_amd64.pyd` native extension DLL (`ImportError: DLL load failed while importing _isfinite`). Meanwhile `numpy==2.5.4`, `scipy==1.18.1`, `h5py==3.16.0`, `pandas==3.1.2`, and `joblib==1.6.0` load and execute with zero restrictions.

---

## 2. Changes Made (Additive & Isolated)

- Built a pure-Python/NumPy/Pandas/Joblib training and serialization pipeline (`services/predictive_trainer.py` + `scripts/train_predictive_model.py`) mirroring `matlab/preprocess_opd.m` (17 causal features, zero target leakage) and `matlab/train_model.m` (chronological 80/20 split across 2,549 `opd_visits`, comparing Linear Regression, Regression Tree, Bagged Random Forest, and LSBoost Gradient Boosted Ensemble, plus Daily Volume Linear Trend).
- Exported trained model bundle (`models/smart_opd_predictive_bundle.joblib`) and verified metadata (`models/model_metadata.json`). **Best holdout model:** `Ensemble Regression (LSBoost)` with genuine holdout metrics `MAE = 8.8454 mins`, `MSE = 107.3543`, `RMSE = 10.3612 mins`, `R² = 0.5798` (`trainSize = 2039`, `testSize = 510`, `splitDate = 2024-05-25`).
- Created read-only automated inference and caching service (`services/predictive_analytics_service.py`) keyed by a real-time database state fingerprint (`opd_visits`, `opd_queue`, `appointments`, model `mtime`) + `60s` cache TTL.
- Added two isolated Flask REST endpoints (`GET /api/predictive-analytics` and `POST /api/predictive-analytics/refresh`) in `app.py` with `Cache-Control: no-store`, role authorization (`doctor`, `admin`), honest `"Prediction model not configured"` fallback, insufficient data detection (`< 30` rows), and `503` DB-unavailability handling.
- Added an additive `#predictive-analytics-section` card block inside `templates/analytics.html` rendered by `static/js/predictive_analytics.js` using existing Chart.js, auto-refreshing on `window.SmartOpdLive` events and 20s polling.

---

## 3. New Files Created

- `services/predictive_trainer.py` — Offline training & Joblib export with causal MATLAB feature parity.
- `scripts/train_predictive_model.py` — CLI script to retrain/refresh Joblib bundle from the configured DB.
- `services/predictive_analytics_service.py` — Automated read-only DB-to-prediction inference & fingerprint cache.
- `static/js/predictive_analytics.js` — Chart.js UI renderer & live polling/event listener for `#predictive-analytics-section`.
- `models/smart_opd_predictive_bundle.joblib` — Serialized pure-NumPy/Joblib predictive weights & category encoders.
- `models/model_metadata.json` — Genuine holdout metrics and training provenance metadata.
- `tests/test_predictive_analytics.py` — Dedicated automated test suite (7 tests).
- `SMART_OPD_PREDICTIVE_ANALYTICS_REPORT.md` — This final technical & free-tier cost audit report.

---

## 4. Existing Files Modified

- `app.py` — Added isolated `/api/predictive-analytics` and `/api/predictive-analytics/refresh` routes only; all existing routes untouched.
- `templates/analytics.html` — Inserted `#predictive-analytics-section` and `<script src="/static/js/predictive_analytics.js">` without altering any existing charts, canvas IDs, tables, or buttons.
- `requirements.txt` — Added `pandas>=2.2.0` and `joblib>=1.4.0`.

*(Untouched: all `matlab/*.m` scripts, `services/matlab_bridge.py`, `services/mat_loader.py`, `/api/predict`, `/api/analytics`, `/api/matlab/run-pipeline`, `/patients`, `/queue`, `/appointments`, `/medical-records`, `/billing`, `/pharmacy`, `/laboratory`, auth/RBAC, `.env`, `db/smart_opd.db`, and `main` branch.)*

---

## 5. MATLAB Integration Approach

- All 8 `.m` scripts in `matlab/` and Python bridges (`matlab_bridge.py`, `mat_loader.py`) are 100% preserved.
- **MATLAB Online Parity:** `services/predictive_trainer.py` implements the identical 17 causal features from `matlab/preprocess_opd.m` (`Arrival_Hour`, `Arrival_Minute_Of_Day`, `Session_Number`, `Is_Peak_Hour_Num`, `Appointment_Delay`, chronological `Patients_Ahead`, `Doctor_Workload`, `Doctor_Status_Num`, `Department_Load`, `Doctor_Availability`, `Emergency_Load`, sorted 1-indexed `catMaps`, and training-only `Avg_Consult_Duration` maps) and chronological 80/20 evaluation from `matlab/train_model.m` + `matlab/evaluate_model.m`.
- **Automatic `.mat` Preference:** `services/predictive_analytics_service.py` checks `matlab/outputs/smart_opd_model.mat` via `mat_loader.load_mat_bundle` first whenever present on disk, seamlessly combining MATLAB Online `.mat` wait-time weights with the Joblib bundle.

---

## 6. Model Format and Execution Method

- **Format:** `joblib` bundle (`models/smart_opd_predictive_bundle.joblib`, `format: joblib-numpy-compatible-v1`) storing pure-NumPy tree dictionaries, OLS regression weights (`linear`, `dailyVolumeSpec`), category lookup tables, and chronological evaluation metadata. Optionally reads `matlab/outputs/smart_opd_model.mat` when exported from MATLAB Online.
- **Runtime Execution:** Pure-Python + NumPy vectorized inference (`<15 ms` per pass), requiring no local MATLAB installation and no blocked `scikit-learn` compiled `.pyd` binaries. Training is strictly decoupled from inference (`scripts/train_predictive_model.py`).

---

## 7. Database-to-Prediction Workflow

1. **Read-Only Fetch:** `predictive_analytics_service.py` executes read-only `SELECT` queries against `opd_visits`, `opd_queue`, `appointments`, `doctors`, and `departments` on the active DB (`db/smart_opd.db` or PostgreSQL via DAL).
2. **Causal Preprocessing:** Deduplicates visits cleanly, parses dates/times, computes chronological daily arrival volumes, 7-day / 14-day rolling averages, active queue depths per department, confirmed appointments, and doctor availability.
3. **Inference:** Runs waiting-time inference (`minutes`) across live waiting queue entries & all hospital departments, plus next-day OPD volume regression (`patients/day`), plus actual-vs-predicted trends on recent database dates.
4. **Honest Fallbacks:**
   - Missing model artifacts -> `configured: false`, `model_status: "Prediction model not configured"` (no fake numbers).
   - Insufficient historical rows (`< 30`) -> `sufficient_data: false`, `model_status: "Insufficient Historical Data"`.
   - DB outage -> `HTTP 503`, `status: "db_unavailable"`, zero leaked credentials or tracebacks.

---

## 8. Automatic Refresh Mechanism

- **Backend Smart Cache:** Each request evaluates a cheap DB fingerprint (`opd_visits` count + max id, `opd_queue` active count + max id, `appointments` active count + max id, model file `mtime`) with a `60s` cache TTL:
  - DB changed -> automatic immediate recompute (`data_freshness: "Refreshed on DB Change"`).
  - Cache valid within `60s` -> zero-cost cached return (`data_freshness: "Fresh (Cached)"`).
  - TTL expired -> scheduled recompute (`data_freshness: "Scheduled Refresh"`).
  - Manual refresh click (`POST /api/predictive-analytics/refresh` or `?refresh=1`) -> immediate recompute (`data_freshness: "Manual Refresh"`).
- **Frontend Sync:** `static/js/predictive_analytics.js` subscribes to `window.SmartOpdLive.onUpdate` (triggered by check-ins, discharges, predictions) and polls every `20s` while the browser tab is visible.

---

## 9. Free-Tier and Cost Audit

| Component | Tier / License | Cost | Limits & Constraints |
|---|---|---|---|
| Python 3 + Flask + NumPy + SciPy + Pandas + Joblib + h5py | Open-source (BSD/PSF/MIT) | **$0** | Unlimited self-hosted usage; zero per-request fees |
| Chart.js + HTML5 + CSS3 + Vanilla JS | Open-source (MIT) bundled locally | **$0** | Zero SaaS analytics fees |
| SQLite (`db/smart_opd.db`) | Public domain embedded engine | **$0** | Single-node storage/disk bound; free local concurrency |
| Supabase PostgreSQL (configured, cutover still pending user approval) | Supabase Free Plan | **$0** (under free tier quotas) | 500 MB database storage, 5 GB egress, pause after 7 days inactivity; paid Pro upgrade only if exceeded |
| MATLAB Online | Free basic / academic / MathWorks tier (subject to user license) | **$0** (if already entitled) | Session timeouts & usage quota limits on free MATLAB Online |
| MATLAB Production Server / Compiler SDK | Commercial enterprise license | **Paid — NOT USED** | Explicitly avoided by decoupling MATLAB training / parity weights into free Joblib/NumPy runtime inference |

- **Can the app run in production without local MATLAB Desktop installed?** **Yes.**
- **Can MATLAB Online remain the optional offline training & chart environment?** **Yes** (`smart_opd_model.mat` + 8 PNGs drop straight into `matlab/outputs/` & `static/charts/`).
- **Which component runs live predictions in production?** **Flask + `services/predictive_analytics_service.py` using pure-NumPy/Joblib runtime inference (or `.mat` loader when `.mat` is present).**

---

## 10. Paid Dependencies or Limitations

- Zero paid APIs or subscriptions are activated or required by this implementation.
- `scikit-learn` (`1.10.0`) cannot execute on the current Windows host due to an OS **Windows Application Control Policy** blocking `_isfinite.cp313-win_amd64.pyd`; implemented models therefore use pure-NumPy/SciPy algorithms bundled via `joblib`.
- On Tablet viewport (`768px` width), a pre-existing CSS behavior in `static/css/styles.css` keeps the left navigation sidebar overlapping the left edge of `<main>`; the new `#predictive-analytics-section` itself fits cleanly (`672px` wide, `0px` horizontal overflow).
- Production database cutover (`USE_SQLALCHEMY_DAL=1`) and Vercel deployment remain **off / not executed**, awaiting explicit user approval.

---

## 11. Tests Executed and Verified Results

1. **Automated Predictive Analytics Suite (`python -m unittest tests.test_predictive_analytics -v`):** Re-run after final edit — results logged in tool output below.
2. **Existing Smart OPD End-to-End Suite (`python tests/test_app.py`):** Covers auth, 6-role RBAC, Unique ID isolation, patients, smart queue, appointments, medical history, doctor schedule, billing, pharmacy, laboratory, analytics, and strict MATLAB / `.mat` routes.
3. **Database Migration & Concurrency Suite (`python tests/test_migration.py`):** `3` passed, `1` skipped (`test_live_postgresql_target_migration` skipped without `TEST_POSTGRES_URL`).
4. **Headless Browser Verification (`http://127.0.0.1:5055/analytics.html`):**
   - Verified Desktop (`1400x860`): `Model Ready (Active)`, `15 patients/day`, `66.7 minutes`, `R² = 0.5798`, `Manual Refresh` trigger, Wait/Daily toggle, `#pa-dept-chart` & `#pa-trend-chart`, all 8 MATLAB PNGs intact, `0` console errors, `0` failed HTTP requests.
   - Re-verified Mobile (`390x844`) after responsive container fix: `0px` horizontal overflow, charts sized cleanly at `300x260px` inside `343.2px` card, `0` console errors.

---

## 12. Remaining Issues

- Pre-existing sidebar overlap at `768x1024` tablet width in `static/css/styles.css` (outside the new predictive analytics section; intentionally preserved untouched per strict UI preservation scope).
- Live PostgreSQL cutover (`USE_SQLALCHEMY_DAL=1`) not yet switched pending explicit user approval.

---

## 13. Manual Steps Required (Optional)

- *(Optional MATLAB Online Batch Sync)*: Whenever you run `matlab/run_all_pipeline.m` in MATLAB Online and download `smart_opd_model.mat` + the 8 PNG charts, place `smart_opd_model.mat` in `matlab/outputs/smart_opd_model.mat` and the PNGs in `static/charts/`, then click **Run MATLAB Pipeline** on `/analytics.html`.
- *(Optional Retrain from Updated SQLite/PostgreSQL History)*: Run `python scripts/train_predictive_model.py` whenever you want to refresh the offline Joblib model weights on newly accumulated completed visits.
- *(Merge & Cutover when ready)*: Review `feat/automated-predictive-analytics` before merging into `main` or enabling `USE_SQLALCHEMY_DAL=1`.
