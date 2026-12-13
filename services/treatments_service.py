"""OPD Departments, Standardized Treatments (51), and Additional OPD Services (9)."""

import sqlite3

# Canonical 8 OPD Treatment Departments & exact requested treatment lists
# Note: 'ENT' keeps canonical CSV department key 'ENT' with display_department 'ENT (Ear, Nose and Throat)'
# while 'Ophthalmology (Eye)' is added cleanly alongside existing CSV departments (like Neurology).
OPD_DEPARTMENTS_TREATMENTS = [
    {
        "department": "General Medicine",
        "display_department": "General Medicine",
        "code": "GEN",
        "floor": "Floor 1 - Wing A",
        "icon": "stethoscope",
        "tagline": "Primary adult consultations, acute fevers, and chronic disease management.",
        "treatments": [
            ("GEN-001", "Fever and Infections", 15, "Acute viral/bacterial fever triage, vitals panel & targeted lab orders"),
            ("GEN-002", "Cough and Cold", 14, "Upper respiratory symptom assessment & airway care"),
            ("GEN-003", "Diabetes Management", 18, "HbA1c, fasting glucose review & medication titration"),
            ("GEN-004", "Blood Pressure Management", 15, "BP monitoring, cardiovascular risk check & regimen adjustment"),
            ("GEN-005", "Thyroid Disorders", 16, "TSH/T3/T4 endocrine evaluation & hormone dosing follow-up"),
            ("GEN-006", "Headache and Migraine", 18, "Trigger assessment, neurological screen & prophylaxis plan"),
            ("GEN-007", "Digestive Problems", 16, "Gastric, reflux, and abdominal symptom consultation"),
        ],
    },
    {
        "department": "Orthopedics",
        "display_department": "Orthopedics",
        "code": "ORT",
        "floor": "Floor 2 - Wing B",
        "icon": "bone",
        "tagline": "Musculoskeletal pain, joint care, fractures, and sports injury rehabilitation.",
        "treatments": [
            ("ORT-001", "Joint Pain Treatment", 18, "Comprehensive knee, hip, shoulder, or ankle joint examination"),
            ("ORT-002", "Arthritis Management", 18, "Inflammatory & degenerative joint care and mobility planning"),
            ("ORT-003", "Back and Neck Pain", 20, "Cervical & lumbar spine posture, nerve & X-ray evaluation"),
            ("ORT-004", "Fracture Follow-up", 16, "Cast inspection, bone healing X-ray check & immobilization care"),
            ("ORT-005", "Sports Injuries", 20, "Athletic strain, tear assessment & return-to-sport rehab"),
            ("ORT-006", "Muscle Pain", 15, "Acute myalgia evaluation & targeted physical therapy guidance"),
            ("ORT-007", "Sprain and Ligament Injuries", 18, "Ligament stability testing, bracing & recovery protocol"),
        ],
    },
    {
        "department": "Cardiology",
        "display_department": "Cardiology",
        "code": "CAR",
        "floor": "Floor 2 - Wing A",
        "icon": "heart",
        "tagline": "Non-invasive cardiac diagnostics, ECG evaluation, and hypertension care.",
        "treatments": [
            ("CAR-001", "Hypertension Evaluation", 16, "Ambulatory BP profile review & organ-protective cardiology plan"),
            ("CAR-002", "Chest Pain Evaluation", 22, "Rapid cardiac risk triage, ECG & enzyme screening"),
            ("CAR-003", "Heart Rhythm Assessment", 20, "Arrhythmia, palpitation & Holter monitoring evaluation"),
            ("CAR-004", "ECG Examination", 15, "12-lead resting ECG capture & cardiologist interpretation"),
            ("CAR-005", "Heart Disease Follow-up", 18, "Post-stent, valve & chronic coronary stability follow-up"),
            ("CAR-006", "Cholesterol Management", 15, "Lipid panel review, statin optimization & lifestyle guidance"),
        ],
    },
    {
        "department": "Dermatology",
        "display_department": "Dermatology",
        "code": "DERM",
        "floor": "Floor 1 - Wing B",
        "icon": "shield",
        "tagline": "Clinical dermatology, skin allergy testing, and hair/scalp diagnostics.",
        "treatments": [
            ("DERM-001", "Acne Treatment", 15, "Targeted comedonal/inflammatory acne therapy & skincare regimen"),
            ("DERM-002", "Eczema Management", 16, "Barrier repair protocol & flare-control treatment plan"),
            ("DERM-003", "Psoriasis Management", 18, "Plaque grading, topical/systemic & biologic coordination"),
            ("DERM-004", "Fungal Infections", 14, "KOH/clinical diagnosis & antifungal course management"),
            ("DERM-005", "Skin Allergies", 16, "Contact dermatitis, urticaria & patch-test consultation"),
            ("DERM-006", "Hair and Scalp Disorders", 16, "Alopecia, dandruff & trichoscopy scalp evaluation"),
            ("DERM-007", "Skin Infection Evaluation", 15, "Acute bacterial/viral lesion triage & wound dressing care"),
        ],
    },
    {
        "department": "Pediatrics",
        "display_department": "Pediatrics",
        "code": "PED",
        "floor": "Floor 2 - Wing C",
        "icon": "baby",
        "tagline": "Child wellness clinics, immunizations, growth tracking, and acute care.",
        "treatments": [
            ("PED-001", "Child Fever Treatment", 15, "Weight-based pediatric triage, hydration & respiratory check"),
            ("PED-002", "Vaccination", 12, "Scheduled childhood immunization & vaccine registry update"),
            ("PED-003", "Growth Monitoring", 15, "Height, weight & BMI percentile charting across milestones"),
            ("PED-004", "Nutritional Assessment", 16, "Pediatric micronutrient, iron & feeding counseling"),
            ("PED-005", "Childhood Infections", 15, "Ear, throat, GI & viral rash assessment for infants and kids"),
            ("PED-006", "Developmental Assessment", 20, "Motor, speech & behavioral milestone evaluation"),
        ],
    },
    {
        "department": "Gynecology",
        "display_department": "Gynecology",
        "code": "GYN",
        "floor": "Floor 3 - Wing A",
        "icon": "flower",
        "tagline": "Women's preventive screenings, antenatal clinics, and endocrine care.",
        "treatments": [
            ("GYN-001", "Menstrual Disorder Evaluation", 18, "Cycle irregularity, dysmenorrhea & pelvic ultrasound review"),
            ("GYN-002", "PCOS Management", 18, "Hormonal, metabolic & lifestyle management roadmap"),
            ("GYN-003", "Pregnancy Check-ups", 20, "Routine trimester vitals, fetal growth & lab monitoring"),
            ("GYN-004", "Antenatal Care", 20, "Comprehensive prenatal wellness, nutrition & anomaly review"),
            ("GYN-005", "Menopause Consultation", 18, "Vasomotor symptom support & bone health screening"),
            ("GYN-006", "Reproductive Health Consultation", 18, "Preventive screening, Pap counseling & wellness care"),
        ],
    },
    {
        "department": "ENT",
        "display_department": "ENT (Ear, Nose and Throat)",
        "code": "ENT",
        "floor": "Floor 1 - Wing C",
        "icon": "ear",
        "tagline": "Ear, nose, throat endoscopy, audiometry, and sinus relief.",
        "treatments": [
            ("ENT-001", "Ear Infection Treatment", 15, "Video otoscopy, ear canal cleaning & targeted drops"),
            ("ENT-002", "Hearing Assessment", 18, "Pure-tone audiometry & middle-ear tympanometry check"),
            ("ENT-003", "Sinusitis Management", 16, "Nasal endoscopy & acute/chronic sinus relief protocol"),
            ("ENT-004", "Tonsillitis Treatment", 15, "Throat culture triage & airway inflammation care"),
            ("ENT-005", "Throat Infection Evaluation", 15, "Pharyngitis, voice hoarseness & laryngoscopy exam"),
            ("ENT-006", "Nasal Allergy Management", 16, "Allergic rhinitis control & nasal spray desensitization"),
        ],
    },
    {
        "department": "Ophthalmology (Eye)",
        "display_department": "Ophthalmology (Eye)",
        "code": "OPH",
        "floor": "Floor 3 - Wing C",
        "icon": "eye",
        "tagline": "Comprehensive vision testing, glaucoma screening, and ocular care.",
        "treatments": [
            ("OPH-001", "Eye Infection Treatment", 15, "Slit-lamp conjunctivitis/corneal infection evaluation"),
            ("OPH-002", "Vision Testing", 15, "Visual acuity chart, digital autorefractometry & checkup"),
            ("OPH-003", "Cataract Evaluation", 20, "Lens opacity slit-lamp assessment & surgical readiness"),
            ("OPH-004", "Glaucoma Screening", 18, "Intraocular pressure (IOP) & optic disc examination"),
            ("OPH-005", "Dry Eye Treatment", 15, "Tear-film assessment & ocular surface lubrication plan"),
            ("OPH-006", "Refractive Error Assessment", 16, "Myopia, hyperopia, astigmatism & prescription check"),
        ],
    },
]

ADDITIONAL_OPD_SERVICES = [
    ("SRV-001", "General Examination", 15, "Comprehensive outpatient vital signs & physical screening"),
    ("SRV-002", "Laboratory Tests", 12, "Blood, urine, and clinical pathology sample collection"),
    ("SRV-003", "ECG", 10, "Rapid 12-lead electrocardiogram recording desk"),
    ("SRV-004", "X-ray", 15, "Digital musculoskeletal and chest radiography imaging"),
    ("SRV-005", "Ultrasound", 20, "Abdominal, pelvic, and soft-tissue diagnostic sonography"),
    ("SRV-006", "Physiotherapy", 25, "Post-injury mobility, electrotherapy & guided rehab session"),
    ("SRV-007", "Wound Dressing", 15, "Sterile surgical suture care, dressing change & inspection"),
    ("SRV-008", "Vaccination", 10, "Adult and pediatric immunization administration desk"),
    ("SRV-009", "Follow-up Consultation", 12, "Post-treatment report review & prescription renewal"),
]


def ensure_treatments_and_ophthalmology(conn: sqlite3.Connection):
    """Idempotently ensure Ophthalmology department, doctor, treatment columns, and opd_treatments catalog exist."""
    conn.execute(
        """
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
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_treatments_dept ON opd_treatments(department, category)")

    # Add Ophthalmology (Eye) safely without altering existing CSV departments (like Neurology)
    conn.execute(
        "INSERT OR IGNORE INTO departments (name, code, floor, avg_consult_mins) VALUES (?, ?, ?, ?)",
        ("Ophthalmology (Eye)", "OPH", "Floor 3 - Wing C", 16.5),
    )
    oph_dept = conn.execute("SELECT id FROM departments WHERE name = ?", ("Ophthalmology (Eye)",)).fetchone()
    if oph_dept:
        conn.execute(
            """
            INSERT OR IGNORE INTO doctors (
                doctor_id, doctor_name, department_id, department_name,
                specialization, status, is_available, max_daily_capacity, avg_consult_mins, estimated_available_time
            ) VALUES ('DOC-118', 'Dr. Malhotra', ?, 'Ophthalmology (Eye)', 'Senior Ophthalmologist', 'Available', 1, 28, 16.5, 'Now')
            """,
            (oph_dept["id"],),
        )
        from services.auth_service import sync_single_doctor_account

        sync_single_doctor_account(conn, "DOC-118", "Dr. Malhotra", "Ophthalmology (Eye)")

    # Add treatment_id & treatment_name columns to patients, opd_visits, and opd_queue
    for tbl in ("patients", "opd_visits", "opd_queue"):
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if "treatment_id" not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN treatment_id TEXT")
        if "treatment_name" not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN treatment_name TEXT")

    # Seed the 51 department treatments
    for group in OPD_DEPARTMENTS_TREATMENTS:
        for tid, tname, dur, desc in group["treatments"]:
            conn.execute(
                """
                INSERT OR IGNORE INTO opd_treatments (
                    treatment_id, department, display_department, category,
                    treatment_name, default_duration_mins, description
                ) VALUES (?, ?, ?, 'department', ?, ?, ?)
                """,
                (tid, group["department"], group["display_department"], tname, dur, desc),
            )

    # Seed the 9 Additional OPD Services
    for sid, sname, dur, desc in ADDITIONAL_OPD_SERVICES:
        conn.execute(
            """
            INSERT OR IGNORE INTO opd_treatments (
                treatment_id, department, display_department, category,
                treatment_name, default_duration_mins, description
            ) VALUES (?, 'Additional OPD Services', 'Additional OPD Services', 'service', ?, ?, ?)
            """,
            (sid, sname, dur, desc),
        )
    conn.commit()


def resolve_treatment(conn: sqlite3.Connection, treatment_id: str = None, treatment_name: str = None):
    """Resolve canonical treatment_id and treatment_name from SQLite opd_treatments."""
    tid = (treatment_id or "").strip()
    tname = (treatment_name or "").strip()
    if tid:
        row = conn.execute(
            "SELECT treatment_id, treatment_name, department, default_duration_mins FROM opd_treatments WHERE UPPER(treatment_id) = UPPER(?)",
            (tid,),
        ).fetchone()
        if row:
            return dict(row)
    if tname:
        row = conn.execute(
            "SELECT treatment_id, treatment_name, department, default_duration_mins FROM opd_treatments WHERE LOWER(treatment_name) = LOWER(?)",
            (tname,),
        ).fetchone()
        if row:
            return dict(row)
        return {"treatment_id": tid or None, "treatment_name": tname, "department": None, "default_duration_mins": None}
    return {"treatment_id": None, "treatment_name": None, "department": None, "default_duration_mins": None}


def get_treatments_payload(conn: sqlite3.Connection, department: str = "", query: str = "") -> dict:
    """Return all 8 OPD departments with their treatments, additional services, counts, and live stats."""
    dept_f = (department or "").strip().lower()
    q_f = (query or "").strip().lower()

    all_rows = [dict(r) for r in conn.execute("SELECT * FROM opd_treatments ORDER BY id ASC").fetchall()]
    dept_rows = [r for r in all_rows if r["category"] == "department"]
    svc_rows = [r for r in all_rows if r["category"] == "service"]

    doc_avail_rows = conn.execute(
        """
        SELECT department_name,
               COUNT(*) AS doctor_count,
               SUM(CASE WHEN is_available = 1 AND status != 'Off Duty' THEN 1 ELSE 0 END) AS available_doctor_count
        FROM doctors
        GROUP BY department_name
        """
    ).fetchall()
    doc_map = {r["department_name"]: dict(r) for r in doc_avail_rows}

    meta_by_dept = {g["department"]: g for g in OPD_DEPARTMENTS_TREATMENTS}
    grouped = []
    for g in OPD_DEPARTMENTS_TREATMENTS:
        dname = g["department"]
        if dept_f and dept_f not in (dname.lower(), g["display_department"].lower()):
            continue
        items = [r for r in dept_rows if r["department"] == dname]
        if q_f:
            dept_matches = (q_f in dname.lower()) or (q_f in g["display_department"].lower())
            if not dept_matches:
                items = [
                    it for it in items
                    if q_f in it["treatment_name"].lower()
                    or q_f in it["treatment_id"].lower()
                    or q_f in (it["description"] or "").lower()
                ]
        if not items:
            continue
        dinfo = doc_map.get(dname, {})
        grouped.append({
            "department": dname,
            "display_department": g["display_department"],
            "code": g["code"],
            "floor": g["floor"],
            "icon": g["icon"],
            "tagline": g["tagline"],
            "doctor_count": dinfo.get("doctor_count", 0),
            "available_doctor_count": dinfo.get("available_doctor_count", 0),
            "treatments": items,
        })

    filtered_services = svc_rows
    if dept_f and dept_f not in ("additional opd services", "services", "all"):
        filtered_services = []
    elif q_f:
        filtered_services = [
            s for s in svc_rows
            if q_f in s["treatment_name"].lower()
            or q_f in s["treatment_id"].lower()
            or q_f in (s["description"] or "").lower()
        ]

    # Meta info preserved
    _ = meta_by_dept
    return {
        "departments_count": len(OPD_DEPARTMENTS_TREATMENTS),
        "treatments_count": len(dept_rows),
        "services_count": len(svc_rows),
        "total_offerings_count": len(dept_rows) + len(svc_rows),
        "departments": grouped,
        "services": filtered_services,
        "all_treatments": all_rows,
    }
