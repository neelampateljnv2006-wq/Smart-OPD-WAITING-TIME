-- Smart OPD SQLite Database Schema
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS hospitals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hospital_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    code TEXT NOT NULL UNIQUE,
    city TEXT DEFAULT 'Main Campus',
    phone TEXT,
    email TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_by TEXT DEFAULT 'system',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS departments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hospital_id TEXT NOT NULL DEFAULT 'HOSP-001',
    name TEXT NOT NULL UNIQUE,
    code TEXT NOT NULL UNIQUE,
    floor TEXT NOT NULL DEFAULT 'Floor 1',
    avg_consult_mins REAL NOT NULL DEFAULT 16.0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id TEXT NOT NULL UNIQUE,
    doctor_name TEXT NOT NULL UNIQUE,
    hospital_id TEXT NOT NULL DEFAULT 'HOSP-001',
    department_id INTEGER NOT NULL,
    department_name TEXT NOT NULL,
    specialization TEXT NOT NULL DEFAULT 'Consultant',
    status TEXT NOT NULL DEFAULT 'Available' CHECK (status IN ('Available', 'Busy', 'On Break', 'On Leave', 'Off Duty')),
    is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1)),
    max_daily_capacity INTEGER NOT NULL DEFAULT 30,
    avg_consult_mins REAL NOT NULL DEFAULT 16.0,
    estimated_available_time TEXT,
    contact_phone TEXT DEFAULT '+91-20-4000-0100',
    email TEXT,
    account_status TEXT NOT NULL DEFAULT 'active',
    created_by TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (department_id) REFERENCES departments(id)
);

CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id TEXT NOT NULL UNIQUE,
    patient_name TEXT NOT NULL DEFAULT 'Walk-in Patient',
    hospital_id TEXT NOT NULL DEFAULT 'HOSP-001',
    department TEXT NOT NULL,
    doctor_id TEXT NOT NULL,
    doctor_name TEXT NOT NULL,
    registration_type TEXT NOT NULL DEFAULT 'Walk-in',
    payment_type TEXT NOT NULL DEFAULT 'Cash',
    treatment_id TEXT,
    treatment_name TEXT,
    data_source TEXT NOT NULL DEFAULT 'real_csv' CHECK (data_source IN ('real_csv', 'live_entry', 'synthetic')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS opd_visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id TEXT NOT NULL,
    visit_date TEXT NOT NULL,
    day_of_week TEXT NOT NULL,
    department TEXT NOT NULL,
    doctor_id TEXT NOT NULL,
    doctor_name TEXT NOT NULL,
    registration_type TEXT NOT NULL,
    payment_type TEXT NOT NULL,
    appointment_time TEXT,
    checkin_time TEXT NOT NULL,
    doctor_entry_time TEXT,
    exit_time TEXT,
    registration_delay_mins REAL DEFAULT 0,
    doctor_wait_mins REAL DEFAULT 0,
    total_wait_mins REAL,
    consultation_duration_mins REAL,
    is_peak_hour TEXT DEFAULT 'No',
    patient_satisfied TEXT,
    shift TEXT NOT NULL,
    session_number INTEGER NOT NULL DEFAULT 1,
    wait_flag TEXT DEFAULT 'Normal',
    bottleneck_source TEXT,
    wait_bucket TEXT,
    patients_ahead INTEGER DEFAULT 0,
    doctor_status TEXT DEFAULT 'Available',
    doctor_availability INTEGER DEFAULT 1,
    emergency_cases INTEGER DEFAULT 0,
    treatment_id TEXT,
    treatment_name TEXT,
    patient_status TEXT NOT NULL DEFAULT 'Discharged' CHECK (patient_status IN ('Active', 'Discharged', 'Cancelled')),
    queue_status TEXT NOT NULL DEFAULT 'Completed' CHECK (queue_status IN ('Completed', 'Waiting', 'In Consultation', 'Cancelled')),
    data_source TEXT NOT NULL DEFAULT 'real_csv' CHECK (data_source IN ('real_csv', 'live_entry', 'synthetic')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
);

CREATE TABLE IF NOT EXISTS opd_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_number TEXT NOT NULL,
    patient_id TEXT NOT NULL,
    patient_name TEXT NOT NULL DEFAULT 'Walk-in Patient',
    visit_date TEXT NOT NULL,
    department TEXT NOT NULL,
    doctor_id TEXT NOT NULL,
    doctor_name TEXT NOT NULL,
    appointment_time TEXT NOT NULL,
    arrival_time TEXT NOT NULL,
    consultation_start_time TEXT,
    completed_time TEXT,
    priority_level TEXT NOT NULL DEFAULT 'Normal' CHECK (priority_level IN ('Critical', 'High', 'Moderate', 'Normal')),
    is_emergency INTEGER NOT NULL DEFAULT 0 CHECK (is_emergency IN (0, 1)),
    patients_ahead INTEGER NOT NULL DEFAULT 0,
    doctor_status TEXT NOT NULL DEFAULT 'Available',
    doctor_availability INTEGER NOT NULL DEFAULT 1,
    emergency_cases INTEGER NOT NULL DEFAULT 0,
    expected_consult_mins REAL NOT NULL DEFAULT 16.0,
    treatment_id TEXT,
    treatment_name TEXT,
    estimated_wait_mins REAL DEFAULT 0,
    actual_wait_mins REAL,
    estimated_start_time TEXT,
    wait_category TEXT DEFAULT 'Low',
    prediction_engine TEXT DEFAULT 'Smart Queue Engine',
    delay_alert INTEGER NOT NULL DEFAULT 0 CHECK (delay_alert IN (0, 1)),
    delay_reason TEXT,
    receptionist_notified INTEGER NOT NULL DEFAULT 0 CHECK (receptionist_notified IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'Waiting' CHECK (status IN ('Waiting', 'In Consultation', 'Completed', 'Cancelled')),
    is_synthetic INTEGER NOT NULL DEFAULT 0 CHECK (is_synthetic IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS prediction_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    department TEXT NOT NULL,
    doctor_id TEXT NOT NULL,
    appointment_time TEXT NOT NULL,
    arrival_time TEXT NOT NULL,
    patients_ahead INTEGER NOT NULL,
    doctor_status TEXT NOT NULL,
    doctor_availability INTEGER NOT NULL,
    emergency_cases INTEGER NOT NULL,
    expected_consult_mins REAL NOT NULL,
    predicted_wait_mins REAL,
    expected_start_time TEXT,
    wait_category TEXT,
    model_used TEXT,
    status TEXT NOT NULL,
    error_message TEXT,
    requested_by_uid TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS opd_treatments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    treatment_id TEXT NOT NULL UNIQUE,
    department TEXT NOT NULL,
    display_department TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'department' CHECK (category IN ('department', 'service')),
    treatment_name TEXT NOT NULL,
    default_duration_mins REAL NOT NULL DEFAULT 16.0,
    description TEXT,
    UNIQUE(department, treatment_name)
);

CREATE TABLE IF NOT EXISTS user_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unique_id TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('super_admin', 'admin', 'doctor', 'receptionist', 'pharmacist', 'lab_tech', 'patient')),
    display_name TEXT NOT NULL,
    hospital_id TEXT NOT NULL DEFAULT 'HOSP-001',
    department TEXT,
    doctor_id TEXT,
    issued_by_doctor_id TEXT,
    email TEXT,
    mobile TEXT,
    notes TEXT,
    password_hash TEXT,
    is_registered INTEGER NOT NULL DEFAULT 0 CHECK (is_registered IN (0, 1)),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    account_status TEXT NOT NULL DEFAULT 'active' CHECK (account_status IN ('pending', 'active', 'deactivated', 'suspended')),
    consent_given INTEGER NOT NULL DEFAULT 0 CHECK (consent_given IN (0, 1)),
    consent_timestamp TEXT,
    must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
    failed_login_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    password_updated_at TEXT,
    session_version INTEGER NOT NULL DEFAULT 1,
    created_by TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    approved_by TEXT,
    approved_at TEXT,
    issued_at TEXT NOT NULL DEFAULT (datetime('now')),
    registered_at TEXT,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_uid TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT,
    details TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_type, entity_id);

CREATE INDEX IF NOT EXISTS idx_visits_date ON opd_visits(visit_date);
CREATE INDEX IF NOT EXISTS idx_visits_dept ON opd_visits(department);
CREATE INDEX IF NOT EXISTS idx_visits_doc ON opd_visits(doctor_id);
CREATE INDEX IF NOT EXISTS idx_visits_patient ON opd_visits(patient_id);
CREATE INDEX IF NOT EXISTS idx_queue_dept ON opd_queue(department, status);
CREATE INDEX IF NOT EXISTS idx_accounts_uid ON user_accounts(unique_id, role);
CREATE UNIQUE INDEX IF NOT EXISTS idx_queue_active_unique
    ON opd_queue(patient_id, visit_date)
    WHERE status IN ('Waiting', 'In Consultation');
