# Smart OPD — OPD Patient Waiting Time Prediction & Management System

## Technology Stack
- **Frontend**: HTML5, CSS3, Vanilla JavaScript (7 multipage modules)
- **Backend**: Python Flask REST API
- **Database**: SQLite (`db/smart_opd.db`)
- **Data Analysis, ML & Visualization**: MATLAB (`matlab/*.m`)

## Project Structure
- `app.py` — Flask server & REST APIs
- `config.py` — Central path and department configuration
- `data/opd_patient_data.csv` — Verified 2,549-record OPD operational dataset
- `data/data_audit_report.json` — Automated audit report & missing-column provenance
- `db/schema.sql` & `db/init_db.py` — SQLite schema & CSV loader
- `matlab/`:
  - `import_opd_data.m`
  - `preprocess_opd.m`
  - `analyze_opd.m`
  - `train_model.m`
  - `predict_waiting_time.m`
  - `evaluate_model.m`
  - `generate_visualizations.m`
  - `run_all_pipeline.m`
- `services/matlab_bridge.py` — Strict MATLAB execution bridge (`matlab -batch`)
- `templates/` — `index.html`, `dashboard.html`, `patients.html`, `queue.html`, `prediction.html`, `doctors.html`, `analytics.html`
- `static/css/styles.css` & `static/js/*.js`

## Running the Application

### 1. Run the MATLAB ML & Visualization Pipeline (Required on a MATLAB workstation)
Open MATLAB and run:
```matlab
cd('matlab')
run_all_pipeline
```
This trains Linear Regression, Regression Tree, Random Forest (`TreeBagger`), and Ensemble Regression (`LSBoost`) on an 80/20 chronological split, saves `matlab/outputs/smart_opd_model.mat` & `model_metrics.json`, and generates all 8 PNG charts into `static/charts/`.

### 2. Start the Flask Web Application
```powershell
python db\init_db.py
python app.py
```
Then open `http://127.0.0.1:5000` in your browser.
