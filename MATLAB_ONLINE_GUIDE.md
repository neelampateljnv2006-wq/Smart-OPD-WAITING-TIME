# Smart OPD — MATLAB Online Analysis, ML & Charts Specification

Use this guide when building or running the MATLAB pipeline on **MATLAB Online** (browser) and importing the generated files into this local Flask/SQLite web application.

---

## 1. Input Dataset
- Upload `data/opd_patient_data.csv` (`2,549` rows, `20` columns) into your MATLAB Online workspace.
- Chronologically sort by `visit_date` and `checkin_time` and use an **80/20 chronological train/test split** with strictly causal check-in predictors (no target leakage from `registration_delay_mins`, `doctor_wait_mins`, `doctor_entry_time`, `exit_time`, `Wait_Flag`, or `patient_satisfied`).

---

## 2. Where to Place Downloaded Files Locally

1. **Trained Model & Optional JSON Summaries** -> `matlab/outputs/`
   - `C:\Users\Neelam\.gemini\antigravity\scratch\smart_opd\matlab\outputs\smart_opd_model.mat` *(required for predictions & ML metrics)*
   - `C:\Users\Neelam\.gemini\antigravity\scratch\smart_opd\matlab\outputs\model_metrics.json` *(optional — Flask extracts metrics directly from `smart_opd_model.mat` if omitted)*
   - `C:\Users\Neelam\.gemini\antigravity\scratch\smart_opd\matlab\outputs\opd_analytics.json` *(optional)*

2. **8 Generated PNG Charts** -> `static/charts/` *(or drop into `matlab/outputs/` and click Reload — Flask auto-syncs them into `static/charts/`)*
   - `dept_waiting_time.png`
   - `hourly_arrivals.png`
   - `wait_time_distribution.png`
   - `doctor_workload.png`
   - `consultation_duration.png`
   - `emergency_impact.png`
   - `actual_vs_predicted.png`
   - `model_performance.png`

---

## 3. Exact Specification for the 8 MATLAB Charts (`.png`)

Export at high resolution (`exportgraphics(fig, filename, 'Resolution', 200)`) with `'Color', 'w'`, `Box`, `'off'`, and `YGrid`, `'on'`:

1. **`dept_waiting_time.png`** — *Average Waiting Time by Department*
   - Bar chart (`bar` / `barh`) of `mean(total_wait_mins)` across all 8 departments (`Cardiology`, `Dermatology`, `ENT`, `General Medicine`, `Gynecology`, `Neurology`, `Orthopedics`, `Pediatrics`).
   - Unique distinct color per department, value labels on bars, and a dashed red `yline(60)` Delay Alert threshold.

2. **`hourly_arrivals.png`** — *OPD Patient Arrivals by Hour*
   - Dual-axis (`yyaxis left` / `yyaxis right`) chart across check-in hours `8`–`19`.
   - Bars = total patient arrivals; line = mean `total_wait_mins` per hour.

3. **`wait_time_distribution.png`** — *Waiting Time Distribution*
   - `histogram` of `total_wait_mins` with `xline` markers for **Mean** and **Median** waiting times.

4. **`doctor_workload.png`** — *Doctor Workload & Wait Analysis*
   - Horizontal bar chart (`barh`) across all 17 doctors (`Dr. Bose` to `Dr. Verma`) showing consultation count and average patient wait time labels.

5. **`consultation_duration.png`** — *Consultation Duration Analysis*
   - Bar chart with `errorbar` (Mean ± SD) or `boxchart` of `consultation_duration_mins` by department, uniquely colored per department.

6. **`emergency_impact.png`** — *Emergency & Peak Load Analysis*
   - Two-panel `subplot(1, 2, ...)`:
     - Left: Avg waiting time by `registration_type` (`Online`, `Phone`, `Walk-in`).
     - Right: Avg waiting time for **Off-Peak** vs **Peak Hour (`is_peak_hour == "Yes"`)** (noting `Emergency_Cases = 0` baseline in historical CSV).

7. **`actual_vs_predicted.png`** — *Actual vs Predicted Waiting Time*
   - `scatter(yTest, bestPredTest)` on the chronological 20% test split with an ideal `y = x` diagonal reference line (`--r`).

8. **`model_performance.png`** — *MATLAB ML Model Comparison*
   - Side-by-side `subplot(1, 2, ...)` comparing `Linear Regression`, `Regression Tree`, `Random Forest (TreeBagger)`, and `Ensemble Regression (LSBoost)`:
     - Left: Grouped bar chart of **MAE** and **RMSE** (minutes).
     - Right: Bar chart of **R-squared ($R^2$)** with value labels.

---

## 4. Exact `smart_opd_model.mat` Schema

Save via `save('smart_opd_model.mat', '-struct', 'modelBundle')` containing:
- `bestModelName` (string, e.g. `"Random Forest (TreeBagger)"`)
- `allMetrics` (struct array with fields `modelName`, `MAE`, `MSE`, `RMSE`, `R2`)
- `catMaps` (struct with `department`, `doctor_name`, `registration_type`, `payment_type`, `day_of_week`)
- `sortedDoctors`, `globalAvgConsult`, `trainSize`, `testSize`, `splitDate`, `trainedAt`
- `yTest`, `bestPredTest`
- `lrIntercept`, `lrBeta` (optional plain numeric linear coefficients from `fitlm`)

---

## 5. Reloading in the Web App

Once the files are placed in `matlab/outputs/` and `static/charts/`, open `http://127.0.0.1:5000/analytics.html` and click **Reload MATLAB Outputs (.mat & PNGs)** to activate predictions on `prediction.html` and display all 8 charts on `analytics.html`.
