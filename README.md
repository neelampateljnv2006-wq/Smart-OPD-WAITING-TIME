# Smart OPD — OPD Patient Waiting Time Prediction & Management System

## Technology Stack
- **Frontend**: HTML5, CSS3, Vanilla JavaScript + Chart.js (16 multipage routes)
- **Backend**: Python Flask REST API (`app.py`, Gunicorn WSGI for Render)
- **Databases**:
  - Local VS Code Development: SQLite (`db/smart_opd.db`, `USE_SQLALCHEMY_DAL=0`)
  - Cloud Preview / PostgreSQL Mode: Supabase PostgreSQL Pooler via SQLAlchemy + `pg8000` (`USE_SQLALCHEMY_DAL=1`)
- **Report Storage**: Local `uploads/reports/` in dev; Private Supabase Storage bucket (`smart-opd-reports-preview`, `public: false`) in cloud
- **Predictive Engine**:
  - **MATLAB (`matlab/*.m`)**: Original dataset analysis, causal preprocessing (`preprocess_opd.m`), 4-model evaluation (`train_model.m`), `.mat` inference (`predict_waiting_time.m`), and static chart generation (`generate_visualizations.m` -> `static/charts/*.png`).
  - **Deployed Python Fallback (`models/smart_opd_predictive_bundle.joblib`)**: Validated pure-Python/NumPy/Joblib parity model trained on the exact 17 causal MATLAB features so deployed cloud environments run cleanly without MATLAB Desktop.

---

## Local VS Code Execution (Unchanged SQLite Fallback)

```powershell
# Install local packages (includes optional scipy/pandas/alembic for local .mat loading & migrations)
pip install -r requirements-local.txt

# Initialize SQLite database (optional if db/smart_opd.db already exists)
python db\init_db.py

# Start local development server (127.0.0.1:5000, SQLite active via USE_SQLALCHEMY_DAL=0)
python app.py
```

---

## Render Preview Deployment Configuration

1. Keep production/local `.env` out of GitHub (already excluded in `.gitignore`).
2. Create a **Render Python Web Service** pointing to branch `feat/automated-predictive-analytics` (configured in `render.yaml`):
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120`
   - **Health Check Path**: `/api/health`
3. Configure secrets strictly in **Render Dashboard -> Environment Variables** (pointing Preview ONLY to a separate Supabase Test project & IPv4 Pooler `DATABASE_URL`):
   - `USE_SQLALCHEMY_DAL=1`
   - `SECRET_KEY` & `SMART_OPD_SECRET_KEY` (random 64-hex secret)
   - `DATABASE_URL` (Supabase Test Pooler URI: `postgresql+pg8000://postgres.<TEST_REF>:<PW>@aws-0-<REGION>.pooler.supabase.com:6543/postgres?sslmode=require`)
   - `SUPABASE_URL` (your Test Supabase project URL)
   - `SUPABASE_SERVICE_ROLE_KEY` (server-side only; never exposed to browser)
   - `SUPABASE_STORAGE_BUCKET=smart-opd-reports-preview` (`public: false`)
   - `STORAGE_BACKEND=supabase`
