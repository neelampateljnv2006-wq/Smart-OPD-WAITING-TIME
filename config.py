"""Central configuration for the Smart OPD application."""

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_DIR = os.path.join(BASE_DIR, "db")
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
