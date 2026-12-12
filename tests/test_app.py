"""End-to-end tests for Smart OPD Flask pages, REST APIs, SQLite CRUD, and MATLAB bridge."""

import datetime as dt
import os
import shutil
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config  # noqa: E402
from db.init_db import build_database  # noqa: E402
import app as smart_opd_app  # noqa: E402


class SmartOpdTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="smart_opd_test_")
        cls.orig_db_path = config.DB_PATH
        cls.seed_db_path = os.path.join(cls.tmp_dir, "seed_smart_opd.db")
        config.DB_PATH = cls.seed_db_path
        build_database(force_reset=True)
        smart_opd_app.app.config["TESTING"] = True

    def setUp(self):
        self.test_db_path = os.path.join(self.tmp_dir, f"{self._testMethodName}.db")
        shutil.copyfile(self.seed_db_path, self.test_db_path)
        config.DB_PATH = self.test_db_path
        self.client = smart_opd_app.app.test_client()

    @classmethod
    def tearDownClass(cls):
        config.DB_PATH = cls.orig_db_path
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def _login_doctor(self, client=None, doctor_id="DOC-101"):
        c = client or self.client
        resp = c.post("/api/auth/login", json={
            "login_id": doctor_id,
            "password": "Doctor@123",
            "role": "doctor",
        })
        self.assertEqual(resp.status_code, 200)
        return resp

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
        self.assertEqual(cdata["summary"]["total_departments"], 8)
        self.assertEqual(len(cdata["catalog"]), 8)
        self.assertTrue(all(len(group["checkups"]) >= 3 for group in cdata["catalog"]))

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
        self.assertEqual(kpis["total_departments"], 8)
        self.assertEqual(kpis["total_doctors"], 17)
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
        add_res = self.client.post("/api/doctors", json={
            "doctor_name": "Dr. Kulkarni",
            "department_name": "Cardiology",
            "specialization": "Interventional Cardiology",
            "status": "Available",
        })
        self.assertEqual(add_res.status_code, 201)
        doc_id = add_res.get_json()["doctor_id"]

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
