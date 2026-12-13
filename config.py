"""Central configuration & environment security loader for the Smart OPD application."""

import os
import secrets


def _load_dotenv_if_present(env_path: str) -> None:
    """Safely load key=value pairs from a local .env file without overriding OS environment variables."""
    if not os.path.isfile(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_load_dotenv_if_present(os.path.join(BASE_DIR, ".env"))

DATA_DIR = os.path.join(BASE_DIR, "data")
DB_DIR = os.path.join(BASE_DIR, "db")
UPLOADS_DIR = os.path.join(BASE_DIR, "uploads", "reports")
BACKUPS_DIR = os.path.join(BASE_DIR, "backups")
MATLAB_DIR = os.path.join(BASE_DIR, "matlab")
MATLAB_OUTPUTS_DIR = os.path.join(MATLAB_DIR, "outputs")
STATIC_CHARTS_DIR = os.path.join(BASE_DIR, "static", "charts")

CSV_PATH = os.path.join(DATA_DIR, "opd_patient_data.csv")
AUDIT_PATH = os.path.join(DATA_DIR, "data_audit_report.json")
DB_PATH = os.path.join(DB_DIR, "smart_opd.db")
SCHEMA_PATH = os.path.join(DB_DIR, "schema.sql")

MATLAB_MODEL_MAT = os.path.join(MATLAB_OUTPUTS_DIR, "smart_opd_model.mat")
MATLAB_METRICS_JSON = os.path.join(MATLAB_OUTPUTS_DIR, "model_metrics.json")
MATLAB_ANALYTICS_JSON = os.path.join(MATLAB_OUTPUTS_DIR, "opd_analytics.json")

# Security & runtime settings (loaded strictly from environment variables)
ENV_MODE = (os.environ.get("SMART_OPD_ENV") or os.environ.get("FLASK_ENV") or "development").strip().lower()
IS_RENDER = bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
IS_SERVERLESS = bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))
IS_CLOUD_EPHEMERAL = IS_RENDER or IS_SERVERLESS
FLASK_DEBUG = (ENV_MODE != "production") and (
    os.environ.get("FLASK_DEBUG", "0").strip().lower() in ("1", "true", "yes")
)

# Private Persistent Storage (Supabase Storage REST API; local disk used in VS Code dev unless configured)
SUPABASE_URL = (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
SUPABASE_STORAGE_BUCKET = (os.environ.get("SUPABASE_STORAGE_BUCKET") or "smart-opd-reports").strip()
STORAGE_BACKEND = (os.environ.get("STORAGE_BACKEND") or "auto").strip().lower()
SESSION_TIMEOUT_MINS = max(5, int(os.environ.get("SESSION_TIMEOUT_MINS", "30")))
LOGIN_MAX_FAILURES = max(3, int(os.environ.get("LOGIN_MAX_FAILURES", "5")))
LOGIN_LOCKOUT_MINS = max(1, int(os.environ.get("LOGIN_LOCKOUT_MINS", "15")))
SESSION_COOKIE_SECURE = (
    os.environ.get("SESSION_COOKIE_SECURE", "1" if ENV_MODE == "production" else "0").strip().lower()
    in ("1", "true", "yes")
)
FORCE_HSTS = (
    os.environ.get("FORCE_HSTS", "1" if ENV_MODE == "production" else "0").strip().lower()
    in ("1", "true", "yes")
)


# Database & SQLAlchemy pooling settings (SQLite kept active until USE_SQLALCHEMY_DAL=1 cutover approval)
USE_SQLALCHEMY_DAL = (
    os.environ.get("USE_SQLALCHEMY_DAL", "0").strip().lower() in ("1", "true", "yes")
)
DB_POOL_SIZE = max(2, int(os.environ.get("DB_POOL_SIZE", "10")))
DB_MAX_OVERFLOW = max(0, int(os.environ.get("DB_MAX_OVERFLOW", "20")))
DB_POOL_TIMEOUT = max(5, int(os.environ.get("DB_POOL_TIMEOUT", "30")))
DB_POOL_RECYCLE = max(60, int(os.environ.get("DB_POOL_RECYCLE", "1800")))


def get_database_url(prefer_env: bool = True) -> str:
    """Resolve DATABASE_URL safely (normalizing postgres:// to pure-Python pg8000) or fallback to local SQLite path."""
    raw = (os.environ.get("DATABASE_URL") or "").strip() if prefer_env else ""
    if raw:
        if raw.startswith("postgres://"):
            raw = "postgresql+pg8000://" + raw[len("postgres://"):]
        elif raw.startswith("postgresql://") and "+" not in raw.split("://", 1)[0]:
            raw = "postgresql+pg8000://" + raw[len("postgresql://"):]
        elif raw.startswith("postgresql+psycopg2://"):
            # On hosts without psycopg2 C-extension support, pg8000 works cleanly in pure Python
            try:
                import psycopg2  # noqa: F401
            except ImportError:
                raw = "postgresql+pg8000://" + raw[len("postgresql+psycopg2://"):]
        return raw
    sqlite_uri_path = DB_PATH.replace("\\", "/")
    return f"sqlite:///{sqlite_uri_path}"


def get_secret_key() -> str:
    """Return SECRET_KEY from environment, refusing hardcoded fallbacks and enforcing strict presence in production."""
    env_key = (os.environ.get("SECRET_KEY") or os.environ.get("SMART_OPD_SECRET_KEY") or "").strip()
    if env_key:
        if ENV_MODE == "production" and len(env_key) < 16:
            raise RuntimeError("SECRET_KEY must be at least 16 characters long in production mode.")
        return env_key
    if ENV_MODE == "production":
        raise RuntimeError(
            "SECRET_KEY environment variable is required when running Smart OPD in production mode."
        )
    # Ephemeral cryptographically random key for non-production sessions (no hardcoded fallback secret in code)
    return secrets.token_hex(32)


DEPARTMENTS = [
    ("Cardiology", "CARD", "Floor 2 - Wing A"),
    ("Dermatology", "DERM", "Floor 1 - Wing B"),
    ("ENT", "ENT", "Floor 1 - Wing C"),
    ("General Medicine", "GMED", "Floor 1 - Wing A"),
    ("Gynecology", "GYN", "Floor 3 - Wing A"),
    ("Neurology", "NEUR", "Floor 3 - Wing B"),
    ("Orthopedics", "ORTH", "Floor 2 - Wing B"),
    ("Pediatrics", "PED", "Floor 2 - Wing C"),
]

CHART_FILES = [
    ("dept_waiting_time.png", "Average Waiting Time by Department"),
    ("hourly_arrivals.png", "OPD Patient Arrivals by Hour"),
    ("wait_time_distribution.png", "Waiting Time Distribution"),
    ("doctor_workload.png", "Doctor Workload & Wait Analysis"),
    ("consultation_duration.png", "Consultation Duration Analysis"),
    ("emergency_impact.png", "Emergency & Peak Load Analysis"),
    ("actual_vs_predicted.png", "Actual vs Predicted Waiting Time"),
    ("model_performance.png", "MATLAB ML Model Comparison"),
]
