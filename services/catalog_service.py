"""Public hospital Checkups & Treatments catalog grouped by clinical department."""

DEPARTMENT_CHECKUPS_CATALOG = [
    {
        "department": "General Medicine",
        "code": "GMED",
        "floor": "Floor 1 - Wing A",
        "tagline": "Primary adult diagnostics, preventive screenings, and chronic care.",
        "checkups": [
            {"name": "Comprehensive Executive Health Checkup", "duration": "20 min", "notes": "Vitals, CBC, fasting glucose, lipid & physician review"},
            {"name": "Fever & Acute Infection Evaluation", "duration": "15 min", "notes": "Rapid triage, vitals panel & targeted lab orders"},
            {"name": "Diabetes & Hypertension Follow-Up", "duration": "15 min", "notes": "HbA1c review, BP monitoring & medication titration"},
        ],
    },
    {
        "department": "Cardiology",
        "code": "CARD",
        "floor": "Floor 2 - Wing A",
        "tagline": "Non-invasive cardiac screening, ECG evaluation, and vascular follow-up.",
        "checkups": [
            {"name": "12-Lead ECG & Cardiac Risk Consultation", "duration": "18 min", "notes": "Resting ECG interpretation & specialist assessment"},
            {"name": "2D Echocardiography & Valve Screening", "duration": "25 min", "notes": "Ultrasound heart function and chamber assessment"},
            {"name": "Post-Procedure Blood Pressure & Lipid Review", "duration": "15 min", "notes": "Preventive cardiovascular stabilization check"},
        ],
    },
    {
        "department": "Orthopedics",
        "code": "ORTH",
        "floor": "Floor 2 - Wing B",
        "tagline": "Joint pain diagnostics, fracture care, and sports injury rehabilitation.",
        "checkups": [
            {"name": "Joint & Spine Mobility Evaluation", "duration": "18 min", "notes": "Clinical orthopedic exam & digital X-ray review"},
            {"name": "Acute Fracture & Sprain Dressing Care", "duration": "20 min", "notes": "Immobilization, cast check & pain protocol"},
            {"name": "Arthritis & Bone Density Checkup", "duration": "16 min", "notes": "Vitamin D, calcium & physiotherapy planning"},
        ],
    },
    {
        "department": "Neurology",
        "code": "NEUR",
        "floor": "Floor 3 - Wing B",
        "tagline": "Headache, nerve conduction, seizure, and neuro-recovery outpatient clinics.",
        "checkups": [
            {"name": "Migraine & Chronic Headache Workup", "duration": "20 min", "notes": "Trigger mapping & targeted prophylaxis consultation"},
            {"name": "Peripheral Neuropathy & Nerve Check", "duration": "22 min", "notes": "Sensory-motor exam & EMG scheduling"},
            {"name": "Post-Stroke & Mobility Follow-Up", "duration": "18 min", "notes": "Cognitive screening & rehab progress review"},
        ],
    },
    {
        "department": "Dermatology",
        "code": "DERM",
        "floor": "Floor 1 - Wing B",
        "tagline": "Clinical skin diagnostics, allergy evaluation, and minor OPD procedures.",
        "checkups": [
            {"name": "Skin Allergy & Rash Diagnostic Panel", "duration": "15 min", "notes": "Dermoscopy examination & patch-test planning"},
            {"name": "Acne, Pigmentation & Hairline Treatment", "duration": "15 min", "notes": "Evidence-based topical & systemic regimen"},
            {"name": "Mole & Lesion Dermoscopic Screening", "duration": "18 min", "notes": "Digital magnification review & preventive follow-up"},
        ],
    },
    {
        "department": "ENT",
        "code": "ENT",
        "floor": "Floor 1 - Wing C",
        "tagline": "Ear, nose, throat endoscopy, sinus relief, and pediatric airway care.",
        "checkups": [
            {"name": "Sinus & Nasal Endoscopy Consultation", "duration": "16 min", "notes": "Targeted airway assessment & medical therapy"},
            {"name": "Pure-Tone Hearing & Ear Canal Care", "duration": "16 min", "notes": "Otoscopy exam, wax removal & audiometry review"},
            {"name": "Chronic Tonsil & Voice Box Checkup", "duration": "15 min", "notes": "Throat examination & swallowing assessment"},
        ],
    },
    {
        "department": "Pediatrics",
        "code": "PED",
        "floor": "Floor 2 - Wing C",
        "tagline": "Childhood immunization clinics, growth milestones, and gentle acute care.",
        "checkups": [
            {"name": "Child Immunization & Well-Baby Checkup", "duration": "16 min", "notes": "Growth percentile charting & scheduled vaccines"},
            {"name": "Pediatric Fever & Respiratory Triage", "duration": "15 min", "notes": "Rapid oxygen check, auscultation & parent guidance"},
            {"name": "Nutrition & Developmental Milestone Review", "duration": "18 min", "notes": "Iron/vitamin check & age-appropriate nutrition plan"},
        ],
    },
    {
        "department": "Gynecology",
        "code": "GYN",
        "floor": "Floor 3 - Wing A",
        "tagline": "Women's preventive wellness, prenatal checkups, and hormonal care.",
        "checkups": [
            {"name": "Routine Antenatal & Maternal Wellness Visit", "duration": "20 min", "notes": "Vitals, trimester scan review & supplement plan"},
            {"name": "Women's Preventive Screening & Wellness", "duration": "18 min", "notes": "Pap/pelvic screening & preventive counseling"},
            {"name": "PCOS & Hormonal Balance Consultation", "duration": "18 min", "notes": "Endocrine lab review & lifestyle care roadmap"},
        ],
    },
]
