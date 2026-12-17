"""End-to-end tests for Smart OPD Flask pages, REST APIs, SQLite CRUD, and MATLAB bridge."""

import datetime as dt
import os
import shutil
<<<<<<< HEAD
import sqlite3
=======
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

<<<<<<< HEAD
os.environ["SMART_OPD_CAPTCHA"] = "0"  # captcha has its own dedicated test
from flask.testing import FlaskClient  # noqa: E402
import config  # noqa: E402
from db.init_db import build_database  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402
=======
from flask.testing import FlaskClient  # noqa: E402
import config  # noqa: E402
from db.init_db import build_database  # noqa: E402
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
import app as smart_opd_app  # noqa: E402


class _CsrfTestClient(FlaskClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._csrf_token = None

    def open(self, *args, **kwargs):
        skip_csrf = kwargs.pop("skip_csrf", False)
        method = (kwargs.get("method") or (args[1] if len(args) > 1 else "GET") or "GET").upper()
        if method in ("POST", "PUT", "PATCH", "DELETE") and not skip_csrf:
            headers = dict(kwargs.get("headers") or {})
            if "X-CSRF-Token" not in headers:
                if not self._csrf_token:
                    tok_res = super().open("/api/auth/csrf-token", method="GET")
                    self._csrf_token = tok_res.get_json()["csrf_token"]
                headers["X-CSRF-Token"] = self._csrf_token
            kwargs["headers"] = headers
        resp = super().open(*args, **kwargs)
        if resp.is_json:
            payload = resp.get_json(silent=True) or {}
            if payload.get("csrf_token"):
                self._csrf_token = payload["csrf_token"]
        return resp


class SmartOpdTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="smart_opd_test_")
        cls.orig_db_path = config.DB_PATH
        cls.seed_db_path = os.path.join(cls.tmp_dir, "seed_smart_opd.db")
        cls._prev_env = {k: os.environ.get(k) for k in (
            "SMART_OPD_BOOTSTRAP_DOC_PW",
            "SMART_OPD_BOOTSTRAP_ADMIN_PW",
            "SMART_OPD_BOOTSTRAP_REC_PW",
            "SMART_OPD_BOOTSTRAP_PHARM_PW",
            "SMART_OPD_BOOTSTRAP_LAB_PW",
        )}
        # Test-only isolated fixture passcodes (never used in production runtime code)
        os.environ["SMART_OPD_BOOTSTRAP_DOC_PW"] = "Doctor@123"
        os.environ["SMART_OPD_BOOTSTRAP_ADMIN_PW"] = "Admin@123"
        os.environ["SMART_OPD_BOOTSTRAP_REC_PW"] = "Reception@123"
        os.environ["SMART_OPD_BOOTSTRAP_PHARM_PW"] = "Pharma@123"
        os.environ["SMART_OPD_BOOTSTRAP_LAB_PW"] = "Lab@123"

        config.DB_PATH = cls.seed_db_path
        build_database(force_reset=True)
        smart_opd_app.app.test_client_class = _CsrfTestClient
        smart_opd_app.app.config["TESTING"] = True

    def setUp(self):
        self.test_db_path = os.path.join(self.tmp_dir, f"{self._testMethodName}.db")
        shutil.copyfile(self.seed_db_path, self.test_db_path)
        config.DB_PATH = self.test_db_path
        self.client = smart_opd_app.app.test_client()

    @classmethod
    def tearDownClass(cls):
        config.DB_PATH = cls.orig_db_path
        for k, v in cls._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

<<<<<<< HEAD
    def _activate(self, client, uid, password, email=None):
        """Complete a patient's first sign-in: temporary password -> own password + consent."""
        temp = "Temp#Pass2026"
        conn = sqlite3.connect(config.DB_PATH)
        try:
            conn.execute(
                "UPDATE user_accounts SET password_hash = ?, must_change_password = 1, is_registered = 1, consent_given = 0, "
                "password_updated_at = datetime('now'), email = COALESCE(?, email) WHERE unique_id = ?",
                (generate_password_hash(temp), email, uid),
            )
            conn.commit()
        finally:
            conn.close()
        login = client.post("/api/auth/login", json={"login_id": uid, "password": temp})
        self.assertEqual(login.status_code, 200, login.data)
        self.assertTrue(login.get_json()["must_change_password"])
        self.assertTrue(login.get_json()["needs_consent"])
        return client.post("/api/auth/change-password", json={
            "current_password": temp, "new_password": password, "confirm_password": password, "consent_given": True})

=======
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
    def _login_doctor(self, client=None, doctor_id="DOC-101"):
        c = client or self.client
        resp = c.post("/api/auth/login", json={
            "login_id": doctor_id,
            "password": "Doctor@123",
            "role": "doctor",
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json() or {}
        if data.get("must_change_password"):
            ch = c.post("/api/auth/change-password", json={
                "current_password": "Doctor@123",
                "new_password": "DocRotated#2026",
                "confirm_password": "DocRotated#2026",
            })
            self.assertEqual(ch.status_code, 200)
        return resp

    def _staff_client(self, login_id, password, role="staff"):
        c = smart_opd_app.app.test_client()
        resp = c.post("/api/auth/login", json={
            "login_id": login_id,
            "password": password,
            "role": role,
        })
        self.assertEqual(resp.status_code, 200, f"Login failed for {login_id}: {resp.data}")
        data = resp.get_json() or {}
        if data.get("must_change_password"):
            new_pw = "StaffRotated#2026"
            ch = c.post("/api/auth/change-password", json={
                "current_password": password,
                "new_password": new_pw,
                "confirm_password": new_pw,
            })
            self.assertEqual(ch.status_code, 200, f"Forced password change failed: {ch.data}")
        return c

    def test_public_landing_checkups_and_privacy_isolation(self):
        # (a) First-visit hospital landing & public catalog (no PII, no host file paths)
        for p in ["/", "/index.html", "/auth.html"]:
            resp = self.client.get(p)
            self.assertEqual(resp.status_code, 200, f"Failed page {p}")
            self.assertIn(b"Smart OPD", resp.data)
            self.assertNotIn(b"matlab\\outputs", resp.data.lower())
            self.assertNotIn(b"c:\\users", resp.data.lower())

        cat = self.client.get("/api/public/catalog")
        self.assertEqual(cat.status_code, 200)
        cdata = cat.get_json()
        self.assertEqual(cdata["summary"]["total_visits_served"], 2549)
        self.assertGreaterEqual(cdata["summary"]["total_departments"], 8)
        self.assertEqual(len(cdata["catalog"]), 8)
        self.assertTrue(all(len(group["treatments"]) >= 6 for group in cdata["catalog"]))
        self.assertEqual(len(cdata["services"]), 9)

        # Staff pages must redirect unauthenticated users cleanly; sensitive APIs return 401
        for staff_page in ["/dashboard.html", "/patients.html", "/queue.html", "/doctors.html", "/analytics.html"]:
            r = self.client.get(staff_page)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/auth.html", r.headers["Location"])

        for protected_api in ["/api/dashboard", "/api/patients", "/api/queue", "/api/live-status", "/api/export-opd", "/api/analytics"]:
            r = self.client.get(protected_api)
            self.assertEqual(r.status_code, 401, f"Expected 401 for unauthenticated {protected_api}")

        # Health endpoint must NOT leak raw filesystem paths to public callers
        h = self.client.get("/api/health").get_json()
        self.assertEqual(h["status"], "ok")
        self.assertNotIn("model_path", h["matlab"])
        self.assertNotIn("charts_dir", h["matlab"])

    def test_doctor_issue_uid_patient_signup_and_strict_isolation(self):
        # Unauthenticated or patient cannot issue Unique IDs
        unauth_issue = self.client.post("/api/doctor/issue-id", json={"patient_name": "Unauthorized"})
        self.assertEqual(unauth_issue.status_code, 401)

        # (b) Doctor signs in and issues two separate Unique IDs
        doc_client = smart_opd_app.app.test_client()
        self._login_doctor(doc_client, "DOC-101")

        issue_a = doc_client.post("/api/doctor/issue-id", json={
            "patient_name": "Patient Alpha",
            "department": "Neurology",
            "doctor_id": "DOC-101",
            "priority_level": "Normal",
            "check_in_now": True,
        })
        self.assertEqual(issue_a.status_code, 201)
        uid_a = issue_a.get_json()["unique_id"]
        self.assertTrue(uid_a.startswith("OPD-UID-"))

        issue_b = doc_client.post("/api/doctor/issue-id", json={
            "patient_name": "Patient Beta",
            "department": "Cardiology",
            "doctor_id": "DOC-108",
            "check_in_now": True,
        })
        self.assertEqual(issue_b.status_code, 201)
        uid_b = issue_b.get_json()["unique_id"]
        self.assertNotEqual(uid_a, uid_b)

<<<<<<< HEAD
        # (c) An ID nobody issued cannot sign in, and public self sign-up no longer exists
        pat_client = smart_opd_app.app.test_client()
        bad = pat_client.post("/api/auth/login", json={"login_id": "OPD-UID-9999", "password": "MyPassword1"})
        self.assertEqual(bad.status_code, 401)
        self.assertIn(pat_client.post("/api/auth/signup", json={"unique_id": "OPD-UID-9999"}).status_code, (404, 405))

        # Patient Alpha completes first sign-in with the doctor-issued temporary password
        good_su = self._activate(pat_client, uid_a, "AlphaPass!1")
        self.assertEqual(good_su.status_code, 200)
=======
        # (c) Patient Sign Up rejects unissued Unique ID
        pat_client = smart_opd_app.app.test_client()
        bad_su = pat_client.post("/api/auth/signup", json={
            "unique_id": "OPD-UID-9999",
            "password": "MyPassword1",
            "confirm_password": "MyPassword1",
        })
        self.assertEqual(bad_su.status_code, 404)

        # Patient Alpha signs up with doctor-issued Unique ID
        good_su = pat_client.post("/api/auth/signup", json={
            "unique_id": uid_a,
            "password": "AlphaPass!1",
            "confirm_password": "AlphaPass!1",
        })
        self.assertEqual(good_su.status_code, 201)
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb

        # Verify hashed password stored in SQLite (never plaintext)
        import sqlite3
        with sqlite3.connect(config.DB_PATH) as conn:
            pw_hash = conn.execute("SELECT password_hash FROM user_accounts WHERE unique_id = ?", (uid_a,)).fetchone()[0]
        self.assertTrue(pw_hash and pw_hash != "AlphaPass!1")

        # Sign Out & Sign In again as Patient Alpha
        pat_client.post("/api/auth/logout")
        relogin = pat_client.post("/api/auth/login", json={
            "unique_id": uid_a,
            "password": "AlphaPass!1",
            "role": "patient",
        })
        self.assertEqual(relogin.status_code, 200)

        # Patient Alpha CAN inspect ONLY their own portal records & patient detail
        my_rec = pat_client.get("/api/my-records")
        self.assertEqual(my_rec.status_code, 200)
        self.assertEqual(my_rec.get_json()["account"]["unique_id"], uid_a)
        self.assertEqual(my_rec.get_json()["active_queue"]["patient_id"], uid_a)

        own_detail = pat_client.get(f"/api/patients/{uid_a}")
        self.assertEqual(own_detail.status_code, 200)

        # Strict isolation: Patient Alpha MUST NOT view Patient Beta, all-patients, queue, live-status, export, or staff pages
        other_detail = pat_client.get(f"/api/patients/{uid_b}")
        self.assertEqual(other_detail.status_code, 403)
        self.assertEqual(pat_client.get("/api/patients").status_code, 403)
        self.assertEqual(pat_client.get("/api/queue").status_code, 403)
        self.assertEqual(pat_client.get("/api/live-status").status_code, 403)
        self.assertEqual(pat_client.get("/api/export-opd").status_code, 403)
        self.assertEqual(pat_client.post("/api/doctor/issue-id", json={"patient_name": "Hack"}).status_code, 403)
        self.assertEqual(pat_client.get("/queue.html").status_code, 302)

    def test_all_staff_pages_render_for_doctor(self):
        self._login_doctor()
        pages = [
            "/", "/index.html", "/patient-portal.html", "/dashboard.html", "/patients.html",
            "/queue.html", "/prediction.html", "/doctors.html", "/analytics.html",
        ]
        for p in pages:
            resp = self.client.get(p)
            self.assertEqual(resp.status_code, 200, f"Failed page {p}")
            self.assertIn(b"Smart OPD", resp.data)

    def test_health_and_dashboard_kpis(self):
        self._login_doctor()
        health = self.client.get("/api/health").get_json()
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["visits_count"], 2549)

        dash = self.client.get("/api/dashboard").get_json()
        kpis = dash["kpis"]
        self.assertEqual(kpis["total_patients"], 2549)
        self.assertEqual(kpis["total_departments"], 9)
        self.assertEqual(kpis["total_doctors"], 18)
        self.assertGreater(kpis["avg_waiting_time"], 30)
        self.assertEqual(len(dash["department_load"]), 8)

    def test_patient_search_register_and_queue_flow(self):
        self._login_doctor()
        # Search existing CSV patient
        res = self.client.get("/api/patients?q=P1000").get_json()
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["records"][0]["patient_id"], "P1000")
        self.assertEqual(res["records"][0]["data_source"], "real_csv")

        # Register new patient -> creates live_entry + active queue item
        create = self.client.post("/api/patients", json={
            "department": "Cardiology",
            "doctor_id": "DOC-108",
            "registration_type": "Online",
            "payment_type": "Insurance",
            "appointment_time": "10:15",
            "arrival_time": "10:20",
            "emergency_cases": 1,
        })
        self.assertEqual(create.status_code, 201)
        created_pid = create.get_json()["patient_id"]

        # Verify in patient detail
        detail = self.client.get(f"/api/patients/{created_pid}").get_json()
        self.assertEqual(detail["patient"]["data_source"], "live_entry")
        self.assertEqual(len(detail["queue_entries"]), 1)

        # Verify in active queue
        qdata = self.client.get("/api/queue?department=Cardiology").get_json()
        pids = [item["patient_id"] for item in qdata["queue"]]
        self.assertIn(created_pid, pids)

    def test_doctor_add_and_update(self):
        self._login_doctor()
<<<<<<< HEAD
        payload = {
=======
        add_res = self.client.post("/api/doctors", json={
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
            "doctor_name": "Dr. Kulkarni",
            "department_name": "Cardiology",
            "specialization": "Interventional Cardiology",
            "status": "Available",
<<<<<<< HEAD
        }
        # Only the Head (admin) may create doctors; a doctor cannot.
        self.assertEqual(self.client.post("/api/doctors", json=payload).status_code, 403)
        head = self._staff_client("ADMIN-01", "Admin@123", role="admin")
        add_res = head.post("/api/doctors", json=payload)
        self.assertEqual(add_res.status_code, 201)
        doc_id = add_res.get_json()["doctor_id"]
        temp_pw = add_res.get_json()["temporary_password"]
        # The new doctor can sign in with the temporary password and is forced to change it.
        newdoc = smart_opd_app.app.test_client()
        login = newdoc.post("/api/auth/login", json={"login_id": doc_id, "password": temp_pw})
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.get_json()["must_change_password"])
=======
        })
        self.assertEqual(add_res.status_code, 201)
        doc_id = add_res.get_json()["doctor_id"]
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb

        patch_res = self.client.patch(f"/api/doctors/{doc_id}", json={
            "status": "On Break",
            "is_available": 0,
        })
        self.assertEqual(patch_res.status_code, 200)

        docs = self.client.get("/api/doctors?department=Cardiology").get_json()["doctors"]
        target = [d for d in docs if d["doctor_id"] == doc_id][0]
        self.assertEqual(target["status"], "On Break")
        self.assertEqual(target["is_available"], 0)

    def test_strict_matlab_prediction_without_runtime_returns_503(self):
        self._login_doctor()
        resp = self.client.post("/api/predict", json={
            "department": "Cardiology",
            "doctor_id": "DOC-111",
            "appointment_time": "10:00",
            "arrival_time": "10:05",
            "patients_ahead": 3,
            "doctor_status": "Available",
            "doctor_availability": 1,
            "emergency_cases": 0,
            "expected_consult_mins": 16,
        })
        # On a machine without MATLAB installed, strict mode returns 503 with explicit gap info
        self.assertEqual(resp.status_code, 503)
        payload = resp.get_json()
        self.assertTrue(payload["strict_matlab_mode"])
        self.assertFalse(payload["matlab_status"]["matlab_installed"])

    def test_analytics_endpoint(self):
        self._login_doctor()
        res = self.client.get("/api/analytics")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["dataset_audit"]["total_records"], 2549)
        self.assertEqual(len(data["sqlite_department_stats"]), 8)
        self.assertEqual(len(data["matlab_status"]["charts"]), 8)

    def test_smart_queue_priority_duplicates_delays_and_status(self):
        self._login_doctor()
        # 1. Add routine patient and emergency critical patient to DOC-104 (Orthopedics)
        now = dt.datetime.now()
        old_arr = (now - dt.timedelta(minutes=75)).strftime("%H:%M")
        cur_arr = now.strftime("%H:%M")

        r1 = self.client.post("/api/queue", json={
            "patient_id": "P-QTEST-1",
            "patient_name": "Routine Delayed Patient",
            "department": "Orthopedics",
            "doctor_id": "DOC-104",
            "priority_level": "Normal",
            "is_emergency": 0,
            "appointment_time": old_arr,
            "arrival_time": old_arr,
        })
        self.assertEqual(r1.status_code, 201)
        tok1 = r1.get_json()["token_number"]

        # Duplicate active queue entry must be rejected (409)
        dup = self.client.post("/api/queue", json={
            "patient_id": "P-QTEST-1",
            "patient_name": "Routine Delayed Patient",
            "department": "Orthopedics",
            "doctor_id": "DOC-104",
            "priority_level": "Normal",
            "is_emergency": 0,
            "appointment_time": cur_arr,
            "arrival_time": cur_arr,
        })
        self.assertEqual(dup.status_code, 409)

        # Add Critical emergency patient arriving later -> must jump ahead of routine patient
        r2 = self.client.post("/api/queue", json={
            "patient_id": "P-QTEST-2",
            "patient_name": "Emergency Critical Patient",
            "department": "Orthopedics",
            "doctor_id": "DOC-104",
            "priority_level": "Critical",
            "is_emergency": 1,
            "appointment_time": cur_arr,
            "arrival_time": cur_arr,
        })
        self.assertEqual(r2.status_code, 201)
        tok2 = r2.get_json()["token_number"]

        # Inspect Orthopedics queue
        qdata = self.client.get("/api/queue?department=Orthopedics").get_json()
        ortho_tokens = [item["token_number"] for item in qdata["queue"]]
        self.assertLess(ortho_tokens.index(tok2), ortho_tokens.index(tok1))

        # Check delayed patient (>60m) triggers delay_alert WITHOUT auto-promoting priority to Critical
        delayed_row = [item for item in qdata["queue"] if item["token_number"] == tok1][0]
        self.assertEqual(delayed_row["priority_level"], "Normal")
        self.assertEqual(delayed_row["delay_alert"], 1)
        self.assertTrue(delayed_row["delay_reason"])

        # Search by token and by name
        search_tok = self.client.get(f"/api/queue?q={tok2}").get_json()
        self.assertEqual(len(search_tok["queue"]), 1)
        self.assertEqual(search_tok["queue"][0]["patient_name"], "Emergency Critical Patient")

        # Update doctor DOC-104 to On Leave -> queue recalculates with On Leave delay penalty
        leave_res = self.client.patch("/api/doctors/DOC-104", json={"status": "On Leave"})
        self.assertEqual(leave_res.status_code, 200)
        q_after_leave = self.client.get(f"/api/queue?q={tok2}").get_json()["queue"][0]
        self.assertEqual(q_after_leave["live_doctor_status"], "On Leave")
        self.assertGreaterEqual(q_after_leave["estimated_wait_mins"], 45.0)

        # Reassign patient to available doctor DOC-114 (Dr. Reddy)
        re_res = self.client.patch(f"/api/queue/{q_after_leave['id']}", json={"doctor_id": "DOC-114"})
        self.assertEqual(re_res.status_code, 200)

        # Transition statuses: In Consultation -> Completed, and Cancelled on tok1
        s1 = self.client.post(f"/api/queue/{q_after_leave['id']}/status", json={"status": "In Consultation"})
        self.assertEqual(s1.status_code, 200)
        s2 = self.client.post(f"/api/queue/{q_after_leave['id']}/status", json={"status": "Completed"})
        self.assertEqual(s2.status_code, 200)
        s3 = self.client.post(f"/api/queue/{delayed_row['id']}/status", json={"status": "Cancelled"})
        self.assertEqual(s3.status_code, 200)

        # Verify Completed and Cancelled filter views
        comp = self.client.get("/api/queue?status=Completed").get_json()["queue"]
        self.assertIn(tok2, [c["token_number"] for c in comp])
        canc = self.client.get("/api/queue?status=Cancelled").get_json()["queue"]
        self.assertIn(tok1, [c["token_number"] for c in canc])

    def test_pregenerated_mat_loading_prediction_and_chart_sync(self):
        self._login_doctor()
        import numpy as np
        from scipy.io import savemat
        from services.mat_loader import clear_mat_cache

        orig_mat = config.MATLAB_MODEL_MAT
        orig_out_dir = config.MATLAB_OUTPUTS_DIR
        orig_charts_dir = config.STATIC_CHARTS_DIR
        orig_metrics = config.MATLAB_METRICS_JSON

        tmp_out = os.path.join(self.tmp_dir, "mat_out")
        tmp_charts = os.path.join(self.tmp_dir, "static_charts")
        os.makedirs(tmp_out, exist_ok=True)
        os.makedirs(tmp_charts, exist_ok=True)

        mat_file = os.path.join(tmp_out, "smart_opd_model.mat")
        savemat(mat_file, {
            "bestModelName": "Random Forest (TreeBagger)",
            "globalAvgConsult": 16.5,
            "trainSize": 2039,
            "testSize": 510,
            "splitDate": "2024-05-24",
            "trainedAt": "2026-12-12 04:55:00",
            "lrIntercept": 18.0,
            "lrBeta": np.zeros(17, dtype=float),
            "sortedDoctors": np.array(["Dr. Bose", "Dr. Das", "Dr. Gupta", "Dr. Iyer", "Dr. Joshi",
                                       "Dr. Kapoor", "Dr. Khan", "Dr. Mehta", "Dr. Menon", "Dr. Nair",
                                       "Dr. Patel", "Dr. Pillai", "Dr. Rao", "Dr. Reddy", "Dr. Sharma",
                                       "Dr. Singh", "Dr. Verma"], dtype=object),
            "catMaps": {
                "department": np.array(["Cardiology", "Dermatology", "ENT", "General Medicine",
                                        "Gynecology", "Neurology", "Orthopedics", "Pediatrics"], dtype=object),
                "doctor_name": np.array(["Dr. Bose", "Dr. Das", "Dr. Gupta", "Dr. Iyer", "Dr. Joshi",
                                         "Dr. Kapoor", "Dr. Khan", "Dr. Mehta", "Dr. Menon", "Dr. Nair",
                                         "Dr. Patel", "Dr. Pillai", "Dr. Rao", "Dr. Reddy", "Dr. Sharma",
                                         "Dr. Singh", "Dr. Verma"], dtype=object),
                "registration_type": np.array(["Online", "Phone", "Walk-in"], dtype=object),
                "payment_type": np.array(["Cash", "Corporate", "Insurance"], dtype=object),
                "day_of_week": np.array(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"], dtype=object),
            },
            "allMetrics": np.array([
                {"modelName": "Linear Regression", "MAE": 7.5, "MSE": 85.0, "RMSE": 9.2, "R2": 0.61},
                {"modelName": "Random Forest (TreeBagger)", "MAE": 6.1, "MSE": 58.0, "RMSE": 7.6, "R2": 0.74},
            ], dtype=object),
        })

        # Place one PNG chart inside matlab/outputs to verify auto-sync into static/charts
        with open(os.path.join(tmp_out, "dept_waiting_time.png"), "wb") as pf:
            pf.write(b"\x89PNG\r\n\x1a\n")

        try:
            config.MATLAB_MODEL_MAT = mat_file
            config.MATLAB_OUTPUTS_DIR = tmp_out
            config.STATIC_CHARTS_DIR = tmp_charts
            config.MATLAB_METRICS_JSON = os.path.join(tmp_out, "nonexistent_metrics.json")
            clear_mat_cache()

            # Reload endpoint should succeed without local MATLAB
            rel = self.client.post("/api/matlab/run-pipeline", json={})
            self.assertEqual(rel.status_code, 200)
            rel_json = rel.get_json()
            self.assertEqual(rel_json["status"], "reloaded")
            self.assertTrue(rel_json["matlab_status"]["model_loaded"])
            self.assertEqual(rel_json["matlab_status"]["charts_generated"], 1)
            self.assertTrue(os.path.isfile(os.path.join(tmp_charts, "dept_waiting_time.png")))
            self.assertEqual(rel_json["matlab_status"]["metrics"]["bestModelName"], "Random Forest (TreeBagger)")

            # Prediction endpoint should now succeed using smart_opd_model.mat
            pred = self.client.post("/api/predict", json={
                "department": "Cardiology",
                "doctor_id": "DOC-108",
                "appointment_time": "10:00",
                "arrival_time": "10:05",
                "patients_ahead": 3,
                "doctor_status": "Busy",
                "doctor_availability": 1,
                "emergency_cases": 1,
                "expected_consult_mins": 16,
            })
            self.assertEqual(pred.status_code, 200)
            pdata = pred.get_json()
            self.assertIn("predicted_wait_mins", pdata)
            self.assertIn("Random Forest", pdata["model_used"])
            self.assertIn("MATLAB .mat", pdata["engine"])
        finally:
            config.MATLAB_MODEL_MAT = orig_mat
            config.MATLAB_OUTPUTS_DIR = orig_out_dir
            config.STATIC_CHARTS_DIR = orig_charts_dir
            config.MATLAB_METRICS_JSON = orig_metrics
            clear_mat_cache()

    def test_live_add_discharge_and_live_status_sync(self):
        self._login_doctor()
        # 1. Baseline /api/live-status
        r0 = self.client.get("/api/live-status")
        self.assertEqual(r0.status_code, 200)
        self.assertIn("no-store", r0.headers.get("Cache-Control", ""))
        d0 = r0.get_json()
        self.assertEqual(d0["counts"]["active"], 10)
        self.assertEqual(d0["counts"]["discharged"], 2549)
        self.assertEqual(d0["counts"]["total"], 2559)
        self.assertTrue(len(d0["by_department"]) == 8)
        self.assertTrue(len(d0["by_hour"]) >= 10)
        self.assertTrue(len(d0["by_doctor"]) >= 17)
        self.assertTrue(len(d0["by_registration_type"]) >= 3)
        self.assertEqual(sorted([p["is_peak_hour"] for p in d0["by_peak_hour"]]), ["No", "Yes"])

        # 2. Register/Add patient -> becomes Active in SQLite opd_visits + opd_queue
        reg = self.client.post("/api/patients", json={
            "patient_name": "Kavita Live Sync",
            "department": "Neurology",
            "doctor_id": "DOC-111",
            "registration_type": "Walk-in",
            "payment_type": "Cash",
            "appointment_time": "10:00",
            "arrival_time": "10:12",
            "is_emergency": 0,
            "emergency_cases": 0,
        })
        self.assertEqual(reg.status_code, 201)
        pid = reg.get_json()["patient_id"]

        p_list = self.client.get(f"/api/patients?q={pid}").get_json()
        self.assertEqual(p_list["total"], 1)
        self.assertEqual(p_list["records"][0]["patient_status"], "Active")

        d1 = self.client.get("/api/live-status").get_json()
        self.assertEqual(d1["counts"]["active"], 11)
        self.assertEqual(d1["counts"]["discharged"], 2549)
        self.assertEqual(d1["counts"]["total"], 2560)

        # 3. Discharge patient -> updates patient_status to Discharged + records exit_time
        dis = self.client.post(f"/api/patients/{pid}/discharge", json={"consult_mins": 14})
        self.assertEqual(dis.status_code, 200)
        dis_json = dis.get_json()["discharge"]
        self.assertEqual(dis_json["patient_status"], "Discharged")
        self.assertTrue(dis_json["exit_time"])

        p_after = self.client.get(f"/api/patients?q={pid}").get_json()
        self.assertEqual(p_after["records"][0]["patient_status"], "Discharged")
        self.assertTrue(p_after["records"][0]["exit_time"])

        d2 = self.client.get("/api/live-status").get_json()
        self.assertEqual(d2["counts"]["active"], 10)
        self.assertEqual(d2["counts"]["discharged"], 2550)

        # 4. Discharge a queue item via /api/queue/<id>/discharge
        q_items = self.client.get("/api/queue?status=active").get_json()["queue"]
        self.assertTrue(len(q_items) > 0)
        q_dis = self.client.post(f"/api/queue/{q_items[0]['id']}/discharge", json={})
        self.assertEqual(q_dis.status_code, 200)
        d3 = self.client.get("/api/live-status").get_json()
        self.assertEqual(d3["counts"]["active"], 9)
        self.assertEqual(d3["counts"]["discharged"], 2551)

    def test_export_opd_csv_and_xlsx(self):
        self._login_doctor()
        import io
        import zipfile
        from services.export_service import OPD_EXPORT_COLUMNS

        csv_res = self.client.get("/api/export-opd?format=csv")
        self.assertEqual(csv_res.status_code, 200)
        self.assertIn("text/csv", csv_res.headers.get("Content-Type", ""))
        lines = csv_res.data.decode("utf-8-sig").splitlines()
        self.assertGreaterEqual(len(lines), 2550)
        self.assertEqual(lines[0].split(","), OPD_EXPORT_COLUMNS)

        xlsx_res = self.client.get("/api/export-opd?format=xlsx")
        self.assertEqual(xlsx_res.status_code, 200)
        self.assertIn("spreadsheetml", xlsx_res.headers.get("Content-Type", ""))
        self.assertTrue(xlsx_res.data.startswith(b"PK"))
        with zipfile.ZipFile(io.BytesIO(xlsx_res.data), "r") as zf:
            self.assertIn("xl/worksheets/sheet1.xml", zf.namelist())

    def test_opd_departments_treatments_and_checkin_integration(self):
        # 1. Verify looping carousel present on Home showcase
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn(b"hospital-carousel", home.data)
        self.assertIn(b"carousel-track", home.data)

        # 2. Verify all 8 OPD departments, 51 treatments & 9 additional services exist with unique IDs
        t_res = self.client.get("/api/treatments")
        self.assertEqual(t_res.status_code, 200)
        tdata = t_res.get_json()
        self.assertEqual(tdata["departments_count"], 8)
        self.assertEqual(tdata["treatments_count"], 51)
        self.assertEqual(tdata["services_count"], 9)
        dept_names = [d["display_department"] for d in tdata["departments"]]
        for expected in [
            "General Medicine", "Orthopedics", "Cardiology", "Dermatology",
            "Pediatrics", "Gynecology", "ENT (Ear, Nose and Throat)", "Ophthalmology (Eye)",
        ]:
            self.assertIn(expected, dept_names)

        all_ids = {t["treatment_id"] for t in tdata["all_treatments"]}
        self.assertEqual(len(all_ids), 60)
        for req_id in ["GEN-001", "ORT-001", "CAR-001", "DERM-001", "PED-001", "GYN-001", "ENT-001", "OPH-001", "SRV-001"]:
            self.assertIn(req_id, all_ids)

        # 3. Search & department filter
        search_res = self.client.get("/api/treatments?q=Cataract").get_json()
        self.assertEqual(len(search_res["departments"]), 1)
        self.assertEqual(search_res["departments"][0]["treatments"][0]["treatment_id"], "OPH-003")

        # 4. Doctor checks in patient with Ophthalmology (Eye) + Dr. Malhotra (DOC-118) + OPH-003
        self._login_doctor()
        reg = self.client.post("/api/patients", json={
            "patient_name": "Neha Eye Clinic",
            "department": "Ophthalmology (Eye)",
            "doctor_id": "DOC-118",
            "treatment_id": "OPH-003",
            "registration_type": "Walk-in",
            "payment_type": "Cash",
            "appointment_time": "11:00",
            "arrival_time": "11:05",
        })
        self.assertEqual(reg.status_code, 201)
        rj = reg.get_json()
        pid = rj["patient_id"]
        self.assertEqual(rj["treatment_id"], "OPH-003")
        self.assertEqual(rj["treatment_name"], "Cataract Evaluation")

        # Verify persisted across patient detail, queue, dashboard, and analytics
        det = self.client.get(f"/api/patients/{pid}").get_json()
        self.assertEqual(det["patient"]["treatment_id"], "OPH-003")
        self.assertEqual(det["visits"][0]["treatment_name"], "Cataract Evaluation")
        self.assertEqual(det["queue_entries"][0]["treatment_id"], "OPH-003")

        qdata = self.client.get("/api/queue?department=Ophthalmology (Eye)").get_json()["queue"]
        matched_q = [item for item in qdata if item["patient_id"] == pid]
        self.assertEqual(len(matched_q), 1)
        self.assertEqual(matched_q[0]["treatment_name"], "Cataract Evaluation")

        dash = self.client.get("/api/dashboard").get_json()
        self.assertIn("Cataract Evaluation", [t["treatment_name"] for t in dash["treatment_breakdown"]])

        an = self.client.get("/api/analytics").get_json()
        self.assertIn("OPH-003", [t["treatment_id"] for t in an["sqlite_treatment_stats"]])

    def test_phase1_appointment_booking_reschedule_checkin_and_double_booking(self):
        # 1. Inspect open slots for DOC-101 (Neurology)
        slots_res = self.client.get("/api/appointments/slots?doctor_id=DOC-101").get_json()
        open_dates = [d["date"] for d in slots_res["available_dates"] if d["is_available"]]
        self.assertTrue(len(open_dates) >= 2)
        target_date = open_dates[0]
        slots_day = self.client.get(f"/api/appointments/slots?doctor_id=DOC-101&date={target_date}").get_json()
        open_times = [s["time"] for s in slots_day["slots"] if s["available"]]
        self.assertTrue(len(open_times) >= 2)
        t1, t2 = open_times[0], open_times[1]

        # 2. Doctor issues Unique ID for Patient X (without immediate check-in) & Patient X signs up
        doc_c = smart_opd_app.app.test_client()
        self._login_doctor(doc_c, "DOC-101")
        issue = doc_c.post("/api/doctor/issue-id", json={
            "patient_name": "Appt Patient One",
            "department": "Neurology",
            "doctor_id": "DOC-101",
            "check_in_now": False,
        })
        self.assertEqual(issue.status_code, 201)
        uid_1 = issue.get_json()["unique_id"]

        pat_c = smart_opd_app.app.test_client()
<<<<<<< HEAD
        self.assertEqual(self._activate(pat_c, uid_1, "PatPass!1").status_code, 200)
=======
        self.assertEqual(pat_c.post("/api/auth/signup", json={
            "unique_id": uid_1, "password": "PatPass!1", "confirm_password": "PatPass!1",
        }).status_code, 201)
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb

        # Patient X books slot t1
        book1 = pat_c.post("/api/appointments", json={
            "department": "Neurology",
            "doctor_id": "DOC-101",
            "treatment_id": "GEN-006",
            "appointment_date": target_date,
            "appointment_time": t1,
            "reason": "Migraine Follow-up",
        })
        self.assertEqual(book1.status_code, 201)
        a1 = book1.get_json()["appointment"]
        self.assertEqual(a1["status"], "Scheduled")

        # Double booking same doctor/date/slot by Receptionist must fail (409)
        rec_c = self._staff_client("REC-01", "Reception@123")
        dup_book = rec_c.post("/api/appointments", json={
            "patient_name": "Second Patient",
            "department": "Neurology",
            "doctor_id": "DOC-101",
            "appointment_date": target_date,
            "appointment_time": t1,
        })
        self.assertEqual(dup_book.status_code, 409)

        # Patient reschedules to t2
        rs = pat_c.post(f"/api/appointments/{a1['id']}/reschedule", json={
            "appointment_date": target_date,
            "appointment_time": t2,
        })
        self.assertEqual(rs.status_code, 200)
        self.assertEqual(rs.get_json()["appointment"]["appointment_time"], t2)

        # Receptionist confirms & checks in -> enters opd_queue cleanly
        self.assertEqual(rec_c.post(f"/api/appointments/{a1['id']}/status", json={"status": "Confirmed"}).status_code, 200)
        ci = rec_c.post(f"/api/appointments/{a1['id']}/checkin", json={})
        self.assertEqual(ci.status_code, 200)
        self.assertEqual(ci.get_json()["appointment"]["status"], "Checked In")
        self.assertTrue(ci.get_json()["appointment"]["token_number"])

    def test_phase2_digital_medical_history_prescriptions_and_reports(self):
        import io

        orig_uploads = config.UPLOADS_DIR
        config.UPLOADS_DIR = os.path.join(self.tmp_dir, "uploads_p2")
        os.makedirs(config.UPLOADS_DIR, exist_ok=True)
        try:
            doc_c = smart_opd_app.app.test_client()
            self._login_doctor(doc_c, "DOC-101")

            # Doctor issues two Unique IDs; Patient A activates
            uid_a = doc_c.post("/api/doctor/issue-id", json={"patient_name": "Meera EMR", "department": "Cardiology", "doctor_id": "DOC-108"}).get_json()["unique_id"]
            uid_b = doc_c.post("/api/doctor/issue-id", json={"patient_name": "Other EMR", "department": "Cardiology", "doctor_id": "DOC-108"}).get_json()["unique_id"]

            # Doctor updates medical profile + adds consultation & approved Rx + uploads report
            prof = doc_c.put(f"/api/medical-records/{uid_a}/profile", json={
                "contact_phone": "+91-9876543210", "age": 38, "blood_group": "O+",
                "allergies": "Penicillin", "chronic_conditions": "Mild Hypertension",
            })
            self.assertEqual(prof.status_code, 200)

            con = doc_c.post(f"/api/medical-records/{uid_a}/consultations", json={
                "chief_complaint": "Elevated BP", "diagnosis": "Stage 1 Hypertension",
                "clinical_notes": "Monitor daily morning BP", "follow_up_date": "2026-12-28",
                "prescription_items": [{"medicine_name": "Amlodipine 5mg", "dosage": "1 tab OD", "quantity": 30}],
            })
            self.assertEqual(con.status_code, 201)
            self.assertTrue(con.get_json()["prescription_ref"].startswith("RX-"))

            up = doc_c.post(f"/api/medical-records/{uid_a}/reports", data={
                "title": "ECG Summary PDF", "report_type": "Diagnostic Scan",
                "file": (io.BytesIO(b"%PDF-1.4\nDummy ECG"), "ecg_summary.pdf"),
            }, content_type="multipart/form-data")
            self.assertEqual(up.status_code, 201)
            rep_id = up.get_json()["report"]["id"]

            # Patient A signs up and views/downloads ONLY own record; blocked (403) from Patient B
            pat_c = smart_opd_app.app.test_client()
<<<<<<< HEAD
            self.assertEqual(self._activate(pat_c, uid_a, "EmrPass!1").status_code, 200)
=======
            self.assertEqual(pat_c.post("/api/auth/signup", json={
                "unique_id": uid_a, "password": "EmrPass!1", "confirm_password": "EmrPass!1",
            }).status_code, 201)
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb

            own = pat_c.get(f"/api/medical-records/{uid_a}")
            self.assertEqual(own.status_code, 200)
            oj = own.get_json()
            self.assertEqual(oj["profile"]["allergies"], "Penicillin")
            self.assertEqual(oj["consultations"][0]["diagnosis"], "Stage 1 Hypertension")
            self.assertEqual(len(oj["prescriptions"]), 1)

            dl = pat_c.get(f"/api/medical-records/reports/{rep_id}/download")
            self.assertEqual(dl.status_code, 200)
            self.assertIn(b"Dummy ECG", dl.data)

            self.assertEqual(pat_c.get(f"/api/medical-records/{uid_b}").status_code, 403)
            self.assertEqual(pat_c.post(f"/api/medical-records/{uid_a}/consultations", json={"diagnosis": "SelfEdit"}).status_code, 403)
        finally:
            config.UPLOADS_DIR = orig_uploads

    def test_phase3_doctor_schedule_breaks_leaves_reflect_in_appointments(self):
        doc_c = smart_opd_app.app.test_client()
        self._login_doctor(doc_c, "DOC-101")

        # Update DOC-101 working hours & break cleanly
        upd = doc_c.put("/api/schedules/DOC-101", json={
            "available_days": "Mon,Tue,Wed,Thu,Fri,Sat,Sun",
            "start_time": "10:00",
            "end_time": "14:00",
            "break_start": "12:00",
            "break_end": "13:00",
            "slot_duration_mins": 30,
            "daily_capacity": 6,
            "contact_phone": "+91-20-9999-1111",
        })
        self.assertEqual(upd.status_code, 200)

        today_iso = dt.date.today().strftime("%Y-%m-%d")
        slots = self.client.get(f"/api/appointments/slots?doctor_id=DOC-101&date={today_iso}").get_json()
        times = {s["time"]: s for s in slots["slots"]}
        # Break slot 12:00 and 12:30 must NOT be available
        self.assertFalse(times["12:00"]["available"])
        self.assertEqual(times["12:00"]["status"], "Break")
        self.assertTrue(times["10:00"]["available"])

        # Mark leave for tomorrow -> slots on tomorrow must be empty with unavailable_reason
        tmrw = (dt.date.today() + dt.timedelta(days=1)).strftime("%Y-%m-%d")
        lv = doc_c.post("/api/schedules/DOC-101/leaves", json={"leave_date": tmrw, "reason": "Annual CME"})
        self.assertEqual(lv.status_code, 201)
        slots_tmrw = self.client.get(f"/api/appointments/slots?doctor_id=DOC-101&date={tmrw}").get_json()
        self.assertEqual(len(slots_tmrw["slots"]), 0)
        self.assertIn("Annual CME", slots_tmrw["unavailable_reason"])

    def test_phase4_billing_invoices_discounts_payments_and_receipts(self):
        rec_c = self._staff_client("REC-01", "Reception@123")

        # Register patient with treatment so auto-fetch gathers Consultation + Treatment
        reg = rec_c.post("/api/patients", json={
            "patient_name": "Kiran Billing",
            "department": "Cardiology",
            "doctor_id": "DOC-108",
            "treatment_id": "CAR-004",
        })
        pid = reg.get_json()["patient_id"]

        sug = rec_c.get(f"/api/billing/patient-charges/{pid}").get_json()
        self.assertTrue(len(sug["suggested_items"]) >= 2)

        # Generate itemized invoice with 10% tax, Rs 50 discount, partial Rs 400 payment
        inv_res = rec_c.post("/api/billing/invoices", json={
            "patient_id": pid,
            "tax_rate": 10,
            "discount_amount": 50,
            "discount_reason": "OPD Checkup Coupon",
            "payment_method": "UPI",
            "amount_paid_now": 400,
            "items": [
                {"category": "Consultation", "description": "Cardiology Consultation", "quantity": 1, "unit_price": 500},
                {"category": "Treatment", "description": "ECG Examination", "quantity": 1, "unit_price": 300},
            ],
        })
        self.assertEqual(inv_res.status_code, 201)
        inv = inv_res.get_json()["invoice"]
        # subtotal=800, tax(10%)=80, discount=50 => total=830, paid=400, balance=430
        self.assertEqual(inv["subtotal"], 800.0)
        self.assertEqual(inv["tax_amount"], 80.0)
        self.assertEqual(inv["total_amount"], 830.0)
        self.assertEqual(inv["payment_status"], "Partially Paid")
        self.assertEqual(inv["balance_due"], 430.0)

        # Pay remaining 430 -> Paid + receipt
        pay2 = rec_c.post(f"/api/billing/invoices/{inv['id']}/pay", json={
            "amount": 430, "payment_method": "Card", "transaction_type": "Payment",
        })
        self.assertEqual(pay2.status_code, 200)
        self.assertEqual(pay2.get_json()["invoice"]["payment_status"], "Paid")
        self.assertEqual(len(pay2.get_json()["invoice"]["transactions"]), 2)

    def test_phase5_pharmacy_inventory_alerts_and_prescription_dispensing(self):
        # 1. Non-pharmacist cannot add medicines or dispense
        doc_c = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        deny_add = doc_c.post("/api/pharmacy/medicines", json={
            "medicine_name": "Unauthorized Drug", "batch_number": "B1", "expiry_date": "2028-01-01",
        })
        self.assertEqual(deny_add.status_code, 403)

        # 2. Pharmacist adds medicine, views pharmacy UI, and records stock purchase
        ph_c = self._staff_client("PHARM-01", "Pharma@123")
        self.assertEqual(ph_c.get("/pharmacy.html").status_code, 200)
        ov = ph_c.get("/api/pharmacy/overview")
        self.assertEqual(ov.status_code, 200)
        self.assertGreaterEqual(ov.get_json()["summary"]["total_medicines"], 8)

        add_m = ph_c.post("/api/pharmacy/medicines", json={
            "medicine_name": "TestCefixime 200mg",
            "generic_name": "Cefixime",
            "manufacturer": "Cipla",
            "batch_number": "TCF-2026",
            "expiry_date": "2028-06-30",
            "available_stock": 20,
            "reorder_level": 25,
            "unit_price": 15.0,
            "supplier_name": "MedPlus Dist",
        })
        self.assertEqual(add_m.status_code, 201)
        new_med_id = add_m.get_json()["medicine"]["medicine_id"]

        pur = ph_c.post(f"/api/pharmacy/medicines/{new_med_id}/purchase", json={
            "quantity": 40, "batch_number": "TCF-2026B", "notes": "PO-101",
        })
        self.assertEqual(pur.status_code, 200)
        self.assertEqual(pur.get_json()["medicine"]["available_stock"], 60)

        # 3. Dispensing without an approved prescription is strictly blocked (403)
        no_rx = ph_c.post("/api/pharmacy/dispense", json={
            "prescription_ref": "RX-FAKE-9999",
            "medicine_id": new_med_id,
            "quantity": 5,
        })
        self.assertEqual(no_rx.status_code, 403)

        # 4. Doctor creates patient + consultation + approved Rx, then Pharmacist dispenses
        issued = doc_c.post("/api/doctor/issue-id", json={
            "patient_name": "Phase5 Pharm Patient", "department": "General Medicine",
            "doctor_id": "DOC-101", "priority_level": "Normal",
        })
        self.assertEqual(issued.status_code, 201)
        pid = issued.get_json()["unique_id"]

        consult = doc_c.post(f"/api/medical-records/{pid}/consultations", json={
            "chief_complaint": "Bacterial fever",
            "diagnosis": "Acute pharyngitis",
            "consultation_notes": "Prescribed Cefixime course",
            "prescription_items": [{
                "medicine_id": new_med_id,
                "medicine_name": "TestCefixime 200mg",
                "dosage": "1-0-1",
                "duration_days": 5,
                "quantity": 10,
            }],
        })
        self.assertEqual(consult.status_code, 201)
        rx_ref = consult.get_json()["prescription_ref"]

        disp = ph_c.post("/api/pharmacy/dispense", json={
            "prescription_ref": rx_ref,
            "medicine_id": new_med_id,
            "quantity": 10,
            "notes": "Dispensed counter A",
        })
        self.assertEqual(disp.status_code, 200)
        ddata = disp.get_json()["dispense"]
        self.assertEqual(ddata["remaining_stock"], 50)
        self.assertAlmostEqual(ddata["total_charge"], 150.0, places=2)

        # 5. Billing auto-fetch sees dispensed pharmacy charge
        rec_c = self._staff_client("REC-01", "Reception@123")
        ch = rec_c.get(f"/api/billing/patient-charges/{pid}")
        self.assertEqual(ch.status_code, 200)
        cats = [it["category"] for it in ch.get_json()["suggested_items"]]
        self.assertIn("Pharmacy", cats)

    def test_phase6_laboratory_workflow_report_upload_and_patient_release(self):
        import io
        orig_uploads = config.UPLOADS_DIR
        config.UPLOADS_DIR = os.path.join(self.tmp_dir, "uploads_p6")
        try:
            lab_c = self._staff_client("LAB-01", "Lab@123")
            self.assertEqual(lab_c.get("/laboratory.html").status_code, 200)

            # 1. Lab Tech adds custom diagnostic test
            add_t = lab_c.post("/api/laboratory/tests", json={
                "test_name": "Serum Vitamin D3",
                "category": "Biochemistry",
                "sample_type": "Serum",
                "turnaround_hours": 6,
                "test_fee": 800,
                "normal_range": "30-100 ng/mL",
            })
            self.assertEqual(add_t.status_code, 201)
            vitd_id = add_t.get_json()["test"]["test_id"]

            # 2. Doctor issues Unique ID, adds consultation, and orders Lab Test
            doc_c = self._staff_client("DOC-101", "Doctor@123", role="doctor")
            issued = doc_c.post("/api/doctor/issue-id", json={
                "patient_name": "Phase6 Lab Patient", "department": "General Medicine", "doctor_id": "DOC-101",
            })
            uid = issued.get_json()["unique_id"]
            c_res = doc_c.post(f"/api/medical-records/{uid}/consultations", json={
                "chief_complaint": "Fatigue", "diagnosis": "Rule out Vitamin D deficiency",
            })
            self.assertEqual(c_res.status_code, 201)
            consult_id = c_res.get_json()["history"]["consultations"][0]["id"]

            req_res = doc_c.post("/api/laboratory/requests", json={
                "patient_id": uid, "test_id": vitd_id, "consultation_id": consult_id, "priority": "Urgent",
            })
            self.assertEqual(req_res.status_code, 201)
            req_id = req_res.get_json()["request"]["id"]

            # 3. Patient signs up and checks unreleased status -> download MUST be 403
            pat_c = smart_opd_app.app.test_client()
<<<<<<< HEAD
            self.assertEqual(self._activate(pat_c, uid, "LabPass!1").status_code, 200)
=======
            self.assertEqual(pat_c.post("/api/auth/signup", json={
                "unique_id": uid, "password": "LabPass!1", "confirm_password": "LabPass!1", "consent_given": True,
            }).status_code, 201)
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb

            # Lab Tech collects sample, processes, and uploads PDF report
            self.assertEqual(lab_c.post(f"/api/laboratory/requests/{req_id}/status", json={"status": "Sample Collected"}).status_code, 200)
            self.assertEqual(lab_c.post(f"/api/laboratory/requests/{req_id}/status", json={"status": "Processing"}).status_code, 200)
            up = lab_c.post(
                f"/api/laboratory/requests/{req_id}/upload",
                data={"result_summary": "25-OH Vit D: 18 ng/mL (Low)", "file": (io.BytesIO(b"%PDF-1.4 VitD Report"), "vitd.pdf")},
                content_type="multipart/form-data",
            )
            self.assertEqual(up.status_code, 200)
            self.assertEqual(up.get_json()["request"]["status"], "Completed")

            # Lab Tech CANNOT verify or release report (doctor-only gate)
            self.assertEqual(lab_c.post(f"/api/laboratory/requests/{req_id}/status", json={"status": "Report Verified"}).status_code, 403)
            # Patient CANNOT download before Report Released
            self.assertEqual(pat_c.get(f"/api/laboratory/requests/{req_id}/download").status_code, 403)
            pat_list = pat_c.get("/api/laboratory/requests").get_json()["requests"]
            self.assertIn("Pending doctor verification", pat_list[0]["result_summary"])

            # 4. Doctor verifies and releases report -> Patient CAN access & download + Medical History & Billing see it
            self.assertEqual(doc_c.post(f"/api/laboratory/requests/{req_id}/status", json={"status": "Report Verified"}).status_code, 200)
            self.assertEqual(doc_c.post(f"/api/laboratory/requests/{req_id}/status", json={"status": "Report Released"}).status_code, 200)

            pat_list_rel = pat_c.get("/api/laboratory/requests").get_json()["requests"]
            self.assertIn("18 ng/mL", pat_list_rel[0]["result_summary"])
            dl = pat_c.get(f"/api/laboratory/requests/{req_id}/download")
            self.assertEqual(dl.status_code, 200)
            self.assertIn(b"VitD Report", dl.data)
            dl.close()

            emr = pat_c.get(f"/api/medical-records/{uid}").get_json()
            self.assertEqual(len(emr["lab_requests"]), 1)

            rec_c = self._staff_client("REC-01", "Reception@123")
            ch = rec_c.get(f"/api/billing/patient-charges/{uid}").get_json()
            self.assertIn("Laboratory", [it["category"] for it in ch["suggested_items"]])
        finally:
            config.UPLOADS_DIR = orig_uploads

    def test_all_6_roles_rbac_enforcement_and_dashboard_summary(self):
        # 1. Admin can access all 6 module pages + dashboard module metrics
        admin_c = self._staff_client("ADMIN-01", "Admin@123")
        for pg in ["/dashboard.html", "/appointments.html", "/schedules.html", "/medical-records.html", "/billing.html", "/pharmacy.html", "/laboratory.html"]:
            r = admin_c.get(pg)
            self.assertEqual(r.status_code, 200, f"Admin blocked on {pg}")

        dash = admin_c.get("/api/dashboard").get_json()
        self.assertIn("hospital_modules", dash)
        self.assertGreaterEqual(dash["hospital_modules"]["total_medicines"], 8)

        # 2. Receptionist can access Queue/Patients/Appointments/Schedules/MedicalRecords/Billing, blocked from Pharmacy & Lab APIs
        rec_c = self._staff_client("REC-01", "Reception@123")
        self.assertEqual(rec_c.get("/appointments.html").status_code, 200)
        self.assertEqual(rec_c.get("/billing.html").status_code, 200)
        self.assertEqual(rec_c.get("/pharmacy.html").status_code, 302)
        self.assertEqual(rec_c.get("/api/pharmacy/overview").status_code, 403)
        self.assertEqual(rec_c.get("/api/laboratory/requests").status_code, 403)

        # 3. Pharmacist can access Pharmacy ONLY, blocked from Billing & Lab APIs
        ph_c = self._staff_client("PHARM-01", "Pharma@123")
        self.assertEqual(ph_c.get("/pharmacy.html").status_code, 200)
        self.assertEqual(ph_c.get("/billing.html").status_code, 302)
        self.assertEqual(ph_c.get("/api/billing/invoices").status_code, 403)
        self.assertEqual(ph_c.get("/api/laboratory/requests").status_code, 403)

        # 4. Lab Tech can access Laboratory ONLY, blocked from Pharmacy & Billing APIs
        lab_c = self._staff_client("LAB-01", "Lab@123")
        self.assertEqual(lab_c.get("/laboratory.html").status_code, 200)
        self.assertEqual(lab_c.get("/pharmacy.html").status_code, 302)
        self.assertEqual(lab_c.get("/api/pharmacy/overview").status_code, 403)
        self.assertEqual(lab_c.get("/api/billing/invoices").status_code, 403)

        # 5. Doctor has clinical suite + pharmacy read/lab verification, cannot access Reception-only billing creation? (Doctor allowed consultation billing; blocked from adding pharmacy drugs or lab test SKUs)
        doc_c = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        self.assertEqual(doc_c.post("/api/laboratory/tests", json={"test_name": "ShouldFail"}).status_code, 403)
        self.assertEqual(doc_c.post("/api/pharmacy/medicines", json={"medicine_name": "ShouldFail", "batch_number": "B", "expiry_date": "2028-01-01"}).status_code, 403)

    def test_security_no_hardcoded_secret_in_prod_and_security_headers(self):
        # 1. Production mode MUST raise RuntimeError if SECRET_KEY env var is missing
        orig_env = config.ENV_MODE
        orig_sk = os.environ.pop("SECRET_KEY", None)
        orig_smart_sk = os.environ.pop("SMART_OPD_SECRET_KEY", None)
        try:
            config.ENV_MODE = "production"
            with self.assertRaises(RuntimeError):
                config.get_secret_key()
            os.environ["SECRET_KEY"] = "test-prod-secret-key-at-least-32-chars"
            self.assertEqual(config.get_secret_key(), "test-prod-secret-key-at-least-32-chars")
        finally:
            config.ENV_MODE = orig_env
            os.environ.pop("SECRET_KEY", None)
            if orig_sk is not None:
                os.environ["SECRET_KEY"] = orig_sk
            if orig_smart_sk is not None:
                os.environ["SMART_OPD_SECRET_KEY"] = orig_smart_sk

        # 2. Verify security headers & auth.html has zero exposed demo passwords
        r = self.client.get("/auth.html")
        self.assertEqual(r.status_code, 200)
        for forbidden in (b"Admin@123", b"Doctor@123", b"Reception@123", b"Pharma@123", b"Lab@123"):
            self.assertNotIn(forbidden, r.data)
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("default-src 'self'", r.headers.get("Content-Security-Policy", ""))
        api_r = self.client.get("/api/health")
        self.assertIn("no-store", api_r.headers.get("Cache-Control", ""))

    def test_security_csrf_protection_blocks_missing_token(self):
        # Missing X-CSRF-Token on POST/PUT/PATCH/DELETE must return 403
        bad = self.client.post("/api/auth/login", json={"login_id": "ADMIN-01", "password": "x"}, skip_csrf=True)
        self.assertEqual(bad.status_code, 403)
        self.assertIn("CSRF", bad.get_json()["error"])

        admin_c = self._staff_client("ADMIN-01", "Admin@123")
        bad_patch = admin_c.patch("/api/doctors/DOC-101", json={"status": "Busy"}, skip_csrf=True)
        self.assertEqual(bad_patch.status_code, 403)

    def test_security_forced_password_change_and_strong_policy(self):
        # Staff initial login returns must_change_password=True and blocks clinical APIs until rotated
        c = smart_opd_app.app.test_client()
        login_res = c.post("/api/auth/login", json={"login_id": "ADMIN-01", "password": "Admin@123", "role": "staff"})
        self.assertEqual(login_res.status_code, 200)
        self.assertTrue(login_res.get_json()["must_change_password"])

        # Protected API and dashboard HTML blocked until password changed
        blocked_api = c.get("/api/dashboard")
        self.assertEqual(blocked_api.status_code, 403)
        self.assertTrue(blocked_api.get_json()["must_change_password"])
        blocked_pg = c.get("/dashboard.html")
        self.assertEqual(blocked_pg.status_code, 302)
        self.assertIn("change-password", blocked_pg.headers["Location"])

        # Weak password rejected cleanly
        weak = c.post("/api/auth/change-password", json={
            "current_password": "Admin@123", "new_password": "weak", "confirm_password": "weak",
        })
        self.assertEqual(weak.status_code, 400)

        # Valid strong password unlocks full session access & updates password_hash
        ok = c.post("/api/auth/change-password", json={
            "current_password": "Admin@123", "new_password": "StrongAdmin#2026", "confirm_password": "StrongAdmin#2026",
        })
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(c.get("/api/dashboard").status_code, 200)

    def test_security_login_rate_limit_and_account_lockout(self):
        import sqlite3
        c = smart_opd_app.app.test_client()
        for attempt in range(config.LOGIN_MAX_FAILURES):
            r = c.post("/api/auth/login", json={"login_id": "REC-01", "password": f"WrongPass!{attempt}", "role": "staff"})
            self.assertIn(r.status_code, (401, 423, 429))

        # Subsequent login with EVEN VALID password must be rejected (423 Locked)
        locked = c.post("/api/auth/login", json={"login_id": "REC-01", "password": "Reception@123", "role": "staff"})
        self.assertEqual(locked.status_code, 423)

        # Verify audit_logs logged LOGIN_LOCKED without storing attempted passwords
        with sqlite3.connect(config.DB_PATH) as conn:
            logs = conn.execute("SELECT action, details FROM audit_logs WHERE actor_uid = 'REC-01'").fetchall()
        actions = [r[0] for r in logs]
        self.assertIn("LOGIN_LOCKED", actions)
        for _, det in logs:
            self.assertNotIn("WrongPass", det or "")

    def test_security_password_reset_flow(self):
        # 1. Self-service request returns uniform non-enumerating message and does not expose token
        req = self.client.post("/api/auth/password-reset/request", json={"unique_id": "DOC-102"})
        self.assertEqual(req.status_code, 200)
        self.assertNotIn("reset_token", req.get_json())

        # 2. Doctor cannot reset another staff member's password (403); Admin CAN
        doc_c = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        deny = doc_c.post("/api/auth/password-reset/admin-issue", json={"unique_id": "DOC-102"})
        self.assertEqual(deny.status_code, 403)

        admin_c = self._staff_client("ADMIN-01", "Admin@123")
        iss = admin_c.post("/api/auth/password-reset/admin-issue", json={"unique_id": "DOC-102"})
        self.assertEqual(iss.status_code, 200)
        tok = iss.get_json()["reset"]["reset_token"]

        # 3. Confirm password reset with issued token -> single-use consumption & new login works
        conf = self.client.post("/api/auth/password-reset/confirm", json={
            "unique_id": "DOC-102",
            "reset_token": tok,
            "new_password": "ResetDoc#2026",
            "confirm_password": "ResetDoc#2026",
        })
        self.assertEqual(conf.status_code, 200)

        # Reusing same token fails
        reuse = self.client.post("/api/auth/password-reset/confirm", json={
            "unique_id": "DOC-102",
            "reset_token": tok,
            "new_password": "ResetDoc#2027",
            "confirm_password": "ResetDoc#2027",
        })
        self.assertEqual(reuse.status_code, 400)

        relogin = self.client.post("/api/auth/login", json={"login_id": "DOC-102", "password": "ResetDoc#2026", "role": "doctor"})
        self.assertEqual(relogin.status_code, 200)
        self.assertFalse(relogin.get_json()["must_change_password"])

    def test_security_session_idle_expiration_and_report_protection(self):
        import time
        admin_c = self._staff_client("ADMIN-01", "Admin@123")
        with admin_c.session_transaction() as sess:
            sess["last_activity_ts"] = int(time.time()) - ((config.SESSION_TIMEOUT_MINS + 5) * 60)

        expired = admin_c.get("/api/dashboard")
        self.assertEqual(expired.status_code, 401)
        self.assertTrue(expired.get_json()["session_expired"])

        # Path traversal & pharmacist EMR block check
        ph_c = self._staff_client("PHARM-01", "Pharma@123")
        self.assertEqual(ph_c.get("/api/medical-records/P1000").status_code, 403)
        self.assertEqual(ph_c.get("/api/medical-records/reports/1/download").status_code, 403)
        with smart_opd_app.app.app_context():
            resp = smart_opd_app.app.make_response(smart_opd_app._safe_send_upload("../../config.py", "leak.py"))
            self.assertEqual(resp.status_code, 404)


<<<<<<< HEAD
    # ------------------------------------------------------------------
    # Head console, MITS-style login, temporary-password first sign-in
    # ------------------------------------------------------------------
    def test_head_console_permissions_and_account_management(self):
        doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        for path in ("/api/admin/overview", "/api/admin/users", "/api/admin/db/tables", "/api/admin/audit"):
            self.assertEqual(doc.get(path).status_code, 403, path)
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 401)
        self.assertEqual(doc.get("/admin.html").status_code, 302)

        head = self._staff_client("ADMIN-01", "Admin@123", role="admin")
        self.assertEqual(head.get("/admin.html").status_code, 200)
        ov = head.get("/api/admin/overview").get_json()
        self.assertGreaterEqual(ov["tables"], 10)

        created = head.post("/api/admin/users", json={"role": "receptionist", "display_name": "Desk Two"})
        self.assertEqual(created.status_code, 201)
        acct = created.get_json()["account"]
        self.assertTrue(acct["unique_id"].startswith("REC-"))
        c = smart_opd_app.app.test_client()
        self.assertEqual(c.post("/api/auth/login", json={"login_id": acct["unique_id"], "password": acct["temporary_password"]}).status_code, 200)

        reset = head.post(f"/api/admin/users/{acct['unique_id']}/reset-password", json={})
        self.assertEqual(reset.status_code, 200)
        self.assertNotEqual(reset.get_json()["account"]["temporary_password"], acct["temporary_password"])
        self.assertEqual(head.post("/api/admin/users/NOPE-1/unlock", json={}).status_code, 404)
        self.assertEqual(head.post("/api/admin/users", json={"role": "doctor", "display_name": "X"}).status_code, 400)

    def test_head_database_browser_is_read_only_and_hides_secrets(self):
        head = self._staff_client("ADMIN-01", "Admin@123", role="admin")
        tables = [t["name"] for t in head.get("/api/admin/db/tables").get_json()["tables"]]
        self.assertIn("user_accounts", tables)
        data = head.get("/api/admin/db/table/user_accounts?limit=5").get_json()
        self.assertNotIn("password_hash", data["columns"])
        self.assertIn("password_hash", data["hidden_columns"])
        self.assertNotIn("pbkdf2", str(data["rows"]) + "scrypt" * 0)
        self.assertNotIn("scrypt:", str(data["rows"]))
        self.assertEqual(head.get("/api/admin/db/table/user_accounts;DROP TABLE patients").status_code, 404)
        self.assertEqual(head.get("/api/admin/db/table/not_a_table").status_code, 404)
        self.assertEqual(head.get("/api/admin/db/table/patients?q=P100&limit=3").get_json()["limit"], 3)
        self.assertEqual(head.post("/api/admin/db/table/patients", json={}).status_code, 405)

    def test_head_backup_creates_a_file(self):
        head = self._staff_client("ADMIN-01", "Admin@123", role="admin")
        orig = config.BACKUPS_DIR
        config.BACKUPS_DIR = os.path.join(self.tmp_dir, "bk")
        try:
            res = head.post("/api/admin/backup", json={})
            self.assertEqual(res.status_code, 200)
            self.assertTrue(os.path.isfile(os.path.join(config.BACKUPS_DIR, res.get_json()["file"])))
        finally:
            config.BACKUPS_DIR = orig

    def test_patient_first_signin_with_temporary_password_and_consent(self):
        doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        issued = doc.post("/api/doctor/issue-id", json={"patient_name": "First Login", "doctor_id": "DOC-101"}).get_json()
        uid, temp = issued["unique_id"], issued["temporary_password"]
        self.assertGreaterEqual(len(temp), 12)
        self.assertNotIn("activation_code", issued)
        pat = smart_opd_app.app.test_client()
        self.assertEqual(pat.post("/api/auth/login", json={"login_id": uid, "password": "Wrong#Pass1"}).status_code, 401)
        login = pat.post("/api/auth/login", json={"login_id": uid, "password": temp})
        self.assertEqual(login.status_code, 200)
        body = login.get_json()
        self.assertTrue(body["must_change_password"] and body["needs_consent"])
        # blocked from every module until the password is replaced
        self.assertEqual(pat.get("/api/my-records").status_code, 403)
        change = {"current_password": temp, "new_password": "MyOwn#Pass9", "confirm_password": "MyOwn#Pass9"}
        self.assertEqual(pat.post("/api/auth/change-password", json=change).status_code, 400)  # consent missing
        self.assertEqual(pat.post("/api/auth/change-password", json={**change, "consent_given": True, "new_password": "abc123", "confirm_password": "abc123"}).status_code, 400)
        self.assertEqual(pat.post("/api/auth/change-password", json={**change, "consent_given": True}).status_code, 200)
        self.assertEqual(pat.get("/api/my-records").status_code, 200)
        with sqlite3.connect(config.DB_PATH) as conn:
            row = conn.execute("SELECT consent_given, consent_timestamp, must_change_password, password_hash FROM user_accounts WHERE unique_id = ?", (uid,)).fetchone()
        self.assertEqual((row[0], row[2]), (1, 0))
        self.assertTrue(row[1])
        self.assertNotIn(temp, row[3])
        other = smart_opd_app.app.test_client()
        self.assertEqual(other.post("/api/auth/login", json={"login_id": uid, "password": temp}).status_code, 401)
        self.assertEqual(other.post("/api/auth/login", json={"login_id": uid, "password": "MyOwn#Pass9"}).status_code, 200)
        # once the patient owns a password the desk can no longer overwrite it
        self.assertEqual(doc.post(f"/api/doctor/issued-ids/{uid}/temporary-password", json={}).status_code, 409)

    def test_public_signup_endpoint_is_gone(self):
        c = smart_opd_app.app.test_client()
        self.assertIn(c.post("/api/auth/signup", json={"unique_id": "X", "password": "Abcdef12"}).status_code, (404, 405))

    def test_temporary_password_expires_and_head_can_reissue(self):
        doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        issued = doc.post("/api/doctor/issue-id", json={"patient_name": "Late Patient", "doctor_id": "DOC-101"}).get_json()
        uid, temp = issued["unique_id"], issued["temporary_password"]
        with sqlite3.connect(config.DB_PATH) as conn:
            conn.execute("UPDATE user_accounts SET password_updated_at = datetime('now', '-8 days') WHERE unique_id = ?", (uid,))
        pat = smart_opd_app.app.test_client()
        expired = pat.post("/api/auth/login", json={"login_id": uid, "password": temp})
        self.assertEqual(expired.status_code, 403)
        self.assertIn("expired", expired.get_json()["error"])
        fresh = doc.post(f"/api/doctor/issued-ids/{uid}/temporary-password", json={})
        self.assertEqual(fresh.status_code, 200)
        self.assertEqual(smart_opd_app.app.test_client().post("/api/auth/login", json={"login_id": uid, "password": fresh.get_json()["temporary_password"]}).status_code, 200)

    def test_desk_issues_password_for_patient_created_without_one(self):
        with sqlite3.connect(config.DB_PATH) as conn:
            conn.execute("INSERT INTO user_accounts (unique_id, role, display_name, is_registered) VALUES ('OPD-UID-7777', 'patient', 'No Pass', 0)")
        c = smart_opd_app.app.test_client()
        self.assertEqual(c.post("/api/auth/login", json={"login_id": "OPD-UID-7777", "password": "Whatever#1"}).status_code, 403)
        doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        res = doc.post("/api/doctor/issued-ids/OPD-UID-7777/temporary-password", json={})
        self.assertEqual(res.status_code, 200)
        login = smart_opd_app.app.test_client().post("/api/auth/login", json={"login_id": "OPD-UID-7777", "password": res.get_json()["temporary_password"]})
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.get_json()["needs_consent"])
        self.assertEqual(doc.post("/api/doctor/issued-ids/NOPE-1/temporary-password", json={}).status_code, 404)

    def test_captcha_is_enforced_when_enabled(self):
        os.environ["SMART_OPD_CAPTCHA"] = "1"
        try:
            c = smart_opd_app.app.test_client()
            img = c.get("/api/auth/captcha")
            self.assertEqual(img.status_code, 200)
            self.assertIn(b"<svg", img.data)
            self.assertEqual(c.post("/api/auth/login", json={"login_id": "DOC-101", "password": "Doctor@123"}).status_code, 400)
            self.assertEqual(c.post("/api/auth/login", json={"login_id": "DOC-101", "password": "Doctor@123", "captcha": "WRONG"}).status_code, 400)
            # a captcha is single-use: even a repeated wrong guess needs a fresh image
            with c.session_transaction() as sess:
                from services.captcha_service import _digest
                sess["captcha"] = {"h": _digest("ABCDE", "s"), "s": "s", "exp": 9999999999}
            ok = c.post("/api/auth/login", json={"login_id": "DOC-101", "password": "Doctor@123", "captcha": "abcde"})
            self.assertEqual(ok.status_code, 200)
            with c.session_transaction() as sess:
                self.assertNotIn("captcha", sess)
        finally:
            os.environ["SMART_OPD_CAPTCHA"] = "0"

    def test_head_bootstrap_only_touches_unused_account(self):
        from services.auth_service import ensure_head_account
        conn = sqlite3.connect(config.DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            pw = ensure_head_account(conn, "HEAD-X", "Dr. Head", password="HeadPass12")
            self.assertEqual(pw, "HeadPass12")
            self.assertTrue(ensure_head_account(conn, "HEAD-X", "Dr. Head"))  # never used -> reissued
            conn.execute("UPDATE user_accounts SET last_login_at = datetime('now') WHERE unique_id = 'HEAD-X'")
            conn.commit()
            self.assertIsNone(ensure_head_account(conn, "HEAD-X", "Dr. Head"))  # in use -> left alone
            with self.assertRaises(ValueError):
                ensure_head_account(conn, "DOC-101")  # cannot hijack a doctor id
        finally:
            conn.close()


    # ------------------------------------------------------------------
    # E-mailed one-time code for password reset
    # ------------------------------------------------------------------
    def _registered_patient_with_email(self, email="asha@example.com", doc=None):
        doc = doc or self._staff_client("DOC-101", "Doctor@123", role="doctor")
        uid = doc.post("/api/doctor/issue-id", json={"patient_name": "Otp Patient", "doctor_id": "DOC-101"}).get_json()["unique_id"]
        pat = smart_opd_app.app.test_client()
        res = self._activate(pat, uid, "OldPass#123", email=email or None)
        self.assertEqual(res.status_code, 200, res.data)
        return uid

    def test_email_otp_password_reset_flow(self):
        from unittest import mock
        uid = self._registered_patient_with_email()
        c = smart_opd_app.app.test_client()
        with mock.patch.object(smart_opd_app, "send_email", return_value=True) as sent:
            res = c.post("/api/auth/password-reset/request", json={"unique_id": uid})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(sent.call_count, 1)
            to_addr, _subject, body = sent.call_args[0]
            self.assertEqual(to_addr, "asha@example.com")
            import re as _re
            code = _re.search(r"\b(\d{6})\b", body).group(1)

        bad = c.post("/api/auth/password-reset/confirm", json={"unique_id": uid, "reset_token": "000000" if code != "000000" else "111111",
                                                              "new_password": "NewPass#456", "confirm_password": "NewPass#456"})
        self.assertEqual(bad.status_code, 400)
        ok = c.post("/api/auth/password-reset/confirm", json={"unique_id": uid, "reset_token": code,
                                                             "new_password": "NewPass#456", "confirm_password": "NewPass#456"})
        self.assertEqual(ok.status_code, 200, ok.data)
        # code is single-use
        again = c.post("/api/auth/password-reset/confirm", json={"unique_id": uid, "reset_token": code,
                                                                "new_password": "Third#Pass789", "confirm_password": "Third#Pass789"})
        self.assertEqual(again.status_code, 400)
        self.assertEqual(smart_opd_app.app.test_client().post("/api/auth/login", json={"login_id": uid, "password": "OldPass#123"}).status_code, 401)
        self.assertEqual(smart_opd_app.app.test_client().post("/api/auth/login", json={"login_id": uid, "password": "NewPass#456"}).status_code, 200)

    def test_otp_request_does_not_reveal_accounts_and_sends_only_when_email_exists(self):
        from unittest import mock
        doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        uid = self._registered_patient_with_email(doc=doc)
        no_email_uid = self._registered_patient_with_email(email="", doc=doc)
        c = smart_opd_app.app.test_client()
        with mock.patch.object(smart_opd_app, "send_email", return_value=True) as sent:
            msgs = [c.post("/api/auth/password-reset/request", json={"unique_id": x}).get_json()["message"]
                    for x in ("NO-SUCH-ID", no_email_uid, uid)]
            self.assertEqual(len(set(msgs)), 1)       # identical answer for all three
            self.assertEqual(sent.call_count, 1)      # only the account with an e-mail got a message

    def test_otp_brute_force_and_request_flooding_are_limited(self):
        from unittest import mock
        uid = self._registered_patient_with_email()
        c = smart_opd_app.app.test_client()
        with mock.patch.object(smart_opd_app, "send_email", return_value=True) as sent:
            for _ in range(6):
                c.post("/api/auth/password-reset/request", json={"unique_id": uid})
            self.assertEqual(sent.call_count, 3)      # only 3 codes per window
        statuses = [c.post("/api/auth/password-reset/confirm", json={
            "unique_id": uid, "reset_token": f"{i:06d}", "new_password": "NewPass#456", "confirm_password": "NewPass#456"}).status_code
            for i in range(1, 8)]
        self.assertEqual(statuses[:5], [400] * 5)
        self.assertEqual(statuses[-1], 429)

    def test_email_validation_and_head_can_set_email(self):
        doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        uid = doc.post("/api/doctor/issue-id", json={"patient_name": "Bad Mail", "doctor_id": "DOC-101"}).get_json()["unique_id"]
        bad = doc.post("/api/doctor/issue-id", json={"patient_name": "Bad Mail", "doctor_id": "DOC-101", "email": "not-an-email"})
        self.assertEqual(bad.status_code, 400)
        head = self._staff_client("ADMIN-01", "Admin@123", role="admin")
        self.assertEqual(head.post("/api/admin/users/DOC-101/email", json={"email": "bad"}).status_code, 400)
        self.assertEqual(head.post("/api/admin/users/DOC-101/email", json={"email": "Dr.Bose@Hospital.org"}).status_code, 200)
        users = head.get("/api/admin/users?q=DOC-101").get_json()["users"]
        self.assertEqual(users[0]["email"], "dr.bose@hospital.org")
        self.assertEqual(doc.post("/api/admin/users/DOC-101/email", json={"email": "x@y.zz"}).status_code, 403)

    def test_mail_service_modes(self):
        from services import mail_service
        keep = {k: os.environ.get(k) for k in ("SMTP_HOST", "SMART_OPD_ENV")}
        try:
            os.environ.pop("SMTP_HOST", None)
            os.environ["SMART_OPD_ENV"] = "development"
            self.assertEqual(mail_service.delivery_mode(), "console")
            os.environ["SMART_OPD_ENV"] = "production"
            self.assertEqual(mail_service.delivery_mode(), "off")
            self.assertFalse(mail_service.send_email("a@b.co", "s", "b"))
            os.environ["SMTP_HOST"] = "smtp.example.com"
            self.assertEqual(mail_service.delivery_mode(), "smtp")
        finally:
            for k, v in keep.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


    # ------------------------------------------------------------------
    # Live MATLAB worker link (website <-> SQLite <-> MATLAB desktop app)
    # ------------------------------------------------------------------
    PRED_BODY = {"department": "Neurology", "doctor_id": "DOC-101", "appointment_time": "10:00", "arrival_time": "10:10",
                 "patients_ahead": 3, "doctor_status": "Available", "doctor_availability": 1,
                 "emergency_cases": 0, "expected_consult_mins": 15}
    LIVE_KEY = "test-worker-key-123"

    def _live_env(self):
        os.environ["SMART_OPD_MATLAB_KEY"] = self.LIVE_KEY
        os.environ["SMART_OPD_MATLAB_WAIT_SECS"] = "4"
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("SMART_OPD_MATLAB_KEY", "SMART_OPD_MATLAB_WAIT_SECS")])

    def _worker_thread(self, result_builder, stop):
        import threading, time as _t
        def run():
            c = smart_opd_app.app.test_client()
            while not stop.is_set():
                got = c.get("/api/live-matlab/next?limit=5&host=TEST-PC&ver=R2025a", headers={"X-Worker-Key": self.LIVE_KEY}).get_json()
                for item in got.get("requests", []):
                    c.post("/api/live-matlab/result", headers={"X-Worker-Key": self.LIVE_KEY}, json=result_builder(item))
                _t.sleep(0.1)
        th = threading.Thread(target=run, daemon=True)
        th.start()
        return th

    def test_live_worker_answers_prediction(self):
        import threading
        self._live_env()
        stop = threading.Event()
        good = lambda item: {"id": item["id"], "ok": True, "result": {
            "predicted_wait_mins": 31.4, "base_model_wait_mins": 31.4, "formatted_duration": "0 hr 31 min",
            "expected_consultation_start_time": "10:41", "wait_category": "Moderate", "model_used": "Random Forest", "engine": "MATLAB"}}
        self._worker_thread(good, stop)
        self.addCleanup(stop.set)
        doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        import time as _t
        _t.sleep(0.4)  # worker has announced itself
        res = doc.post("/api/predict", json=self.PRED_BODY)
        self.assertEqual(res.status_code, 200, res.data)
        body = res.get_json()
        self.assertEqual(body["predicted_wait_mins"], 31.4)
        self.assertEqual(body["engine"], "MATLAB (live)")
        self.assertEqual(body["model_used"], "Random Forest")
        head = self._staff_client("ADMIN-01", "Admin@123", role="admin")
        status = head.get("/api/admin/matlab").get_json()
        self.assertTrue(status["online"])
        self.assertEqual((status["host"], status["answered"]), ("TEST-PC", 1))
        self.assertTrue(head.get("/api/health").get_json()["matlab_live"])

    def test_worker_endpoints_need_the_secret_key(self):
        self._live_env()
        c = smart_opd_app.app.test_client()
        self.assertEqual(c.get("/api/live-matlab/next").status_code, 401)
        self.assertEqual(c.get("/api/live-matlab/next", headers={"X-Worker-Key": "wrong"}).status_code, 401)
        self.assertEqual(c.post("/api/live-matlab/result", json={"id": 1, "ok": True}).status_code, 401)
        self.assertEqual(c.get("/api/live-matlab/next", headers={"X-Worker-Key": self.LIVE_KEY}).status_code, 200)

    def test_no_worker_or_slow_worker_falls_back_to_saved_model_path(self):
        self._live_env()
        os.environ["SMART_OPD_MATLAB_WAIT_SECS"] = "1"
        doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        # nobody online -> immediate fallback (test DB has no saved model -> the documented 503)
        self.assertEqual(doc.post("/api/predict", json=self.PRED_BODY).status_code, 503)
        # a worker that checks in but never answers -> website waits ~1 s, then falls back
        smart_opd_app.app.test_client().get("/api/live-matlab/next", headers={"X-Worker-Key": self.LIVE_KEY})
        import time as _t
        t0 = _t.monotonic()
        self.assertEqual(doc.post("/api/predict", json=self.PRED_BODY).status_code, 503)
        self.assertLess(_t.monotonic() - t0, 4)
        with sqlite3.connect(config.DB_PATH) as conn:
            self.assertEqual(conn.execute("SELECT status FROM prediction_requests ORDER BY id DESC LIMIT 1").fetchone()[0], "expired")

    def test_bad_worker_results_are_rejected(self):
        import threading
        self._live_env()
        stop = threading.Event()
        bad = lambda item: {"id": item["id"], "ok": True, "result": {"predicted_wait_mins": 99999, "wait_category": "x"}}
        self._worker_thread(bad, stop)
        self.addCleanup(stop.set)
        doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
        import time as _t
        _t.sleep(0.4)
        self.assertEqual(doc.post("/api/predict", json=self.PRED_BODY).status_code, 503)   # rejected -> fallback
        with sqlite3.connect(config.DB_PATH) as conn:
            self.assertEqual(conn.execute("SELECT status FROM prediction_requests ORDER BY id DESC LIMIT 1").fetchone()[0], "failed")

    def test_worker_can_report_failure_and_requests_close_once(self):
        from services import matlab_live
        self._live_env()
        c = smart_opd_app.app.test_client()
        H = {"X-Worker-Key": self.LIVE_KEY}
        c.get("/api/live-matlab/next", headers=H)
        with sqlite3.connect(config.DB_PATH) as conn:
            conn.execute("INSERT INTO prediction_requests (payload_json) VALUES ('{}')")
        claimed = c.get("/api/live-matlab/next", headers=H).get_json()["requests"]
        self.assertEqual(len(claimed), 1)
        rid = claimed[0]["id"]
        self.assertEqual(c.get("/api/live-matlab/next", headers=H).get_json()["requests"], [])  # already claimed
        self.assertEqual(c.post("/api/live-matlab/result", headers=H, json={"id": rid, "ok": False, "error": "model missing"}).status_code, 200)
        self.assertEqual(c.post("/api/live-matlab/result", headers=H, json={"id": rid, "ok": False, "error": "again"}).status_code, 400)
        self.assertEqual(c.post("/api/live-matlab/result", headers=H, json={"id": 99999, "ok": True}).status_code, 400)

    def test_head_matlab_card_and_key_rotation(self):
        os.environ.pop("SMART_OPD_MATLAB_KEY", None)
        from services import matlab_live
        orig = matlab_live.KEY_FILE
        matlab_live.KEY_FILE = os.path.join(self.tmp_dir, "key.txt")
        try:
            doc = self._staff_client("DOC-101", "Doctor@123", role="doctor")
            self.assertEqual(doc.get("/api/admin/matlab").status_code, 403)
            self.assertEqual(smart_opd_app.app.test_client().get("/api/admin/matlab").status_code, 401)
            head = self._staff_client("ADMIN-01", "Admin@123", role="admin")
            first = head.get("/api/admin/matlab").get_json()
            self.assertFalse(first["online"])
            self.assertGreaterEqual(len(first["key"]), 20)
            new = head.post("/api/admin/matlab/key", json={}).get_json()["key"]
            self.assertNotEqual(first["key"], new)
            c = smart_opd_app.app.test_client()
            self.assertEqual(c.get("/api/live-matlab/next", headers={"X-Worker-Key": first["key"]}).status_code, 401)
            self.assertEqual(c.get("/api/live-matlab/next", headers={"X-Worker-Key": new}).status_code, 200)
        finally:
            matlab_live.KEY_FILE = orig


=======
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
if __name__ == "__main__":
    unittest.main(verbosity=2)
