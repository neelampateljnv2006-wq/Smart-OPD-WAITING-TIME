"""Comprehensive tests for Super Admin, Hospital Admin, Doctor & Patient hierarchy, OTP reset, DB Explorer & Backups."""

import os
import shutil
import sqlite3
import tempfile
import unittest

from flask.testing import FlaskClient
from werkzeug.security import generate_password_hash

import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config  # noqa: E402
import app as smart_opd_app  # noqa: E402
from services.queue_service import ensure_schema_upgrades  # noqa: E402


class _CsrfClient(FlaskClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._csrf_token = None

    def open(self, *args, **kwargs):
        method = (kwargs.get("method") or (args[1] if len(args) > 1 else "GET") or "GET").upper()
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            headers = dict(kwargs.get("headers") or {})
            if "X-CSRF-Token" not in headers:
                if not self._csrf_token:
                    tok = super().open("/api/auth/csrf-token", method="GET")
                    self._csrf_token = tok.get_json()["csrf_token"]
                headers["X-CSRF-Token"] = self._csrf_token
            kwargs["headers"] = headers
        resp = super().open(*args, **kwargs)
        if resp.is_json:
            payload = resp.get_json(silent=True) or {}
            if payload.get("csrf_token"):
                self._csrf_token = payload["csrf_token"]
        return resp


class SuperAdminGovernanceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="smart_opd_sa_test_")
        self.orig_db = config.DB_PATH
        self.orig_backups = config.BACKUPS_DIR
        self.orig_use_sa = config.USE_SQLALCHEMY_DAL
        self.orig_setup_tok = os.environ.get("SMART_OPD_SETUP_TOKEN")

        config.USE_SQLALCHEMY_DAL = False
        config.DB_PATH = os.path.join(self.tmp_dir, "smart_opd.db")
        config.BACKUPS_DIR = os.path.join(self.tmp_dir, "backups")
        os.makedirs(config.BACKUPS_DIR, exist_ok=True)
        shutil.copyfile(self.orig_db, config.DB_PATH)

        with sqlite3.connect(config.DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            ensure_schema_upgrades(conn)
            conn.execute(
                "UPDATE user_accounts SET password_hash = ?, must_change_password = 0, email = ?, mobile = ? WHERE unique_id = 'ADMIN-01'",
                (generate_password_hash("AdminPass#2026"), "admin01@smartopd.local", "+919800000001"),
            )
            conn.execute(
                "UPDATE user_accounts SET password_hash = ?, must_change_password = 0, email = ?, mobile = ? WHERE unique_id = 'DOC-101'",
                (generate_password_hash("DoctorPass#2026"), "doc101@smartopd.local", "+919800000101"),
            )
            conn.commit()

        smart_opd_app.app.test_client_class = _CsrfClient
        smart_opd_app.app.config["TESTING"] = True
        self.client = smart_opd_app.app.test_client()
        self.dispatched_otps = []
        smart_opd_app.app.otp_delivery_hook = lambda **kw: self.dispatched_otps.append(kw)

    def tearDown(self):
        smart_opd_app.app.otp_delivery_hook = None
        config.DB_PATH = self.orig_db
        config.BACKUPS_DIR = self.orig_backups
        config.USE_SQLALCHEMY_DAL = self.orig_use_sa
        if self.orig_setup_tok is None:
            os.environ.pop("SMART_OPD_SETUP_TOKEN", None)
        else:
            os.environ["SMART_OPD_SETUP_TOKEN"] = self.orig_setup_tok
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _login(self, uid: str, pw: str, role: str = "staff"):
        c = smart_opd_app.app.test_client()
        r = c.post("/api/auth/login", json={"login_id": uid, "password": pw, "role": role})
        self.assertEqual(r.status_code, 200, f"Login failed for {uid}: {r.get_json()}")
        return c

    def _bootstrap_owner(self):
        os.environ["SMART_OPD_SETUP_TOKEN"] = "InitSetupToken#991"
        r = self.client.post("/api/auth/super-admin/bootstrap", json={
            "setup_token": "InitSetupToken#991",
            "unique_id": "SUPER-01",
            "display_name": "Neelam Patel",
            "email": "owner@smartopd.org",
            "mobile": "+919911223344",
            "password": "OwnerStrong#2026",
            "confirm_password": "OwnerStrong#2026",
        })
        self.assertEqual(r.status_code, 201, r.get_json())
        return self._login("SUPER-01", "OwnerStrong#2026", "super_admin")

    def test_01_controlled_super_admin_bootstrap_and_no_public_duplicate(self):
        # 1. Missing/invalid setup token is rejected
        bad = self.client.post("/api/auth/super-admin/bootstrap", json={
            "setup_token": "wrong",
            "unique_id": "SUPER-01",
            "display_name": "Neelam Patel",
            "email": "owner@smartopd.org",
            "mobile": "+919911223344",
            "password": "OwnerStrong#2026",
        })
        self.assertEqual(bad.status_code, 403)

        # 2. First bootstrap succeeds
        sa = self._bootstrap_owner()
        self.assertEqual(sa.get("/super-admin.html").status_code, 200)

        # 3. Second bootstrap attempt is permanently blocked even with setup token
        dup = self.client.post("/api/auth/super-admin/bootstrap", json={
            "setup_token": "InitSetupToken#991",
            "unique_id": "SUPER-02",
            "display_name": "Attacker",
            "email": "x@smartopd.org",
            "mobile": "+919911223345",
            "password": "OwnerStrong#2026",
        })
        self.assertEqual(dup.status_code, 403)

    def test_02_role_hierarchy_hospital_admin_lifecycle_and_doctor_scoping(self):
        sa = self._bootstrap_owner()
        admin1 = self._login("ADMIN-01", "AdminPass#2026")
        doc1 = self._login("DOC-101", "DoctorPass#2026", "doctor")

        # 1. Create second hospital HOSP-002 (Super Admin only)
        self.assertEqual(admin1.post("/api/super-admin/hospitals", json={"name": "Nope", "code": "NO"}).status_code, 403)
        self.assertEqual(doc1.get("/super-admin.html").status_code, 302)
        self.assertEqual(doc1.get("/api/super-admin/overview").status_code, 403)
        self.assertEqual(admin1.get("/api/super-admin/overview").status_code, 403)

        h2 = sa.post("/api/super-admin/hospitals", json={
            "name": "Smart OPD West Wing",
            "code": "WEST02",
            "city": "Mumbai",
            "phone": "+919811100022",
            "email": "west@smartopd.org",
        })
        self.assertEqual(h2.status_code, 201)
        h2_id = h2.get_json()["hospital"]["hospital_id"]

        # 2. Doctor & Admin CANNOT create Hospital Admin; Super Admin creates pending Hospital Admin
        self.assertEqual(doc1.post("/api/super-admin/hospital-admins", json={"display_name": "Doc Rogue"}).status_code, 403)
        self.assertEqual(admin1.post("/api/super-admin/hospital-admins", json={"display_name": "Adm Rogue"}).status_code, 403)

        adm_res = sa.post("/api/super-admin/hospital-admins", json={
            "display_name": "Riya Verma",
            "hospital_id": h2_id,
            "email": "riya@smartopd.org",
            "mobile": "+919877665544",
            "initial_password": "RiyaAdmin#2026",
            "activate_immediately": False,
        })
        self.assertEqual(adm_res.status_code, 201)
        adm2_uid = adm_res.get_json()["admin"]["unique_id"]
        self.assertEqual(adm_res.get_json()["admin"]["account_status"], "pending")

        # Pending Hospital Admin cannot sign in until Super Admin authorizes/activates
        pending_login = self.client.post("/api/auth/login", json={"login_id": adm2_uid, "password": "RiyaAdmin#2026", "role": "staff"})
        self.assertEqual(pending_login.status_code, 403)

        act = sa.post(f"/api/super-admin/users/{adm2_uid}/status", json={"account_status": "active"})
        self.assertEqual(act.status_code, 200)
        adm2 = self._login(adm2_uid, "RiyaAdmin#2026")
        self.assertEqual(adm2.post("/api/auth/change-password", json={
            "current_password": "RiyaAdmin#2026",
            "new_password": "RiyaFinal#2026",
            "confirm_password": "RiyaFinal#2026",
        }).status_code, 200)

        # 3. Hospital Admin cannot create doctors in ANOTHER hospital (HOSP-001 vs HOSP-002), nor can Doctor call /api/hospital-admin/doctors
        self.assertEqual(doc1.post("/api/hospital-admin/doctors", json={"doctor_name": "Dr. Block"}).status_code, 403)
        cross_hosp = adm2.post("/api/hospital-admin/doctors", json={
            "doctor_name": "Dr. Cross Campus",
            "hospital_id": "HOSP-001",
            "department_name": "Cardiology",
            "email": "cross@smartopd.org",
            "mobile": "+919833445566",
        })
        self.assertEqual(cross_hosp.status_code, 403)

        own_doc = adm2.post("/api/hospital-admin/doctors", json={
            "doctor_name": "Dr. Kiran Deshmukh",
            "hospital_id": h2_id,
            "department_name": "Cardiology",
            "email": "kiran@smartopd.org",
            "mobile": "+919833445577",
            "initial_password": "KiranDoc#2026",
        })
        self.assertEqual(own_doc.status_code, 201, own_doc.get_json())
        d_payload = own_doc.get_json()["doctor"]
        self.assertEqual(d_payload["created_by"], adm2_uid)
        self.assertEqual(d_payload["hospital_id"], h2_id)

        # 4. Deactivating Hospital Admin immediately invalidates existing session
        self.assertEqual(sa.post(f"/api/super-admin/users/{adm2_uid}/status", json={"account_status": "deactivated"}).status_code, 200)
        kicked = adm2.get("/api/dashboard")
        self.assertEqual(kicked.status_code, 401)
        self.assertTrue(kicked.get_json().get("session_invalidated"))

    def test_03_self_service_otp_forgot_password_rate_limit_and_session_invalidation(self):
        doc1 = self._login("DOC-101", "DoctorPass#2026", "doctor")

        # 1. Wrong contact never dispatches OTP (no name-only fallback)
        no_match = self.client.post("/api/auth/forgot-password/request", json={"unique_id": "DOC-101", "contact": "wrong@example.com"})
        self.assertEqual(no_match.status_code, 200)
        self.assertEqual(len(self.dispatched_otps), 0)

        # 2. Valid Unique ID + registered email dispatches 6-digit OTP
        ok_req = self.client.post("/api/auth/forgot-password/request", json={"unique_id": "DOC-101", "contact": "doc101@smartopd.local"})
        self.assertEqual(ok_req.status_code, 200)
        self.assertEqual(len(self.dispatched_otps), 1)
        otp = self.dispatched_otps[0]["otp"]

        # 3. Wrong OTP fails cleanly and invalidates after 5 attempts
        for _ in range(5):
            bad_v = self.client.post("/api/auth/forgot-password/verify-otp", json={"unique_id": "DOC-101", "otp": "000000"})
            self.assertIn(bad_v.status_code, (400, 429))

        # Request fresh OTP, verify, and complete password reset
        self.client.post("/api/auth/forgot-password/request", json={"unique_id": "DOC-101", "contact": "+919800000101"})
        fresh_otp = self.dispatched_otps[-1]["otp"]
        ver = self.client.post("/api/auth/forgot-password/verify-otp", json={"unique_id": "DOC-101", "otp": fresh_otp})
        self.assertEqual(ver.status_code, 200)
        reset_tok = ver.get_json()["reset_token"]

        conf = self.client.post("/api/auth/forgot-password/confirm", json={
            "unique_id": "DOC-101",
            "reset_token": reset_tok,
            "new_password": "DocResetNew#2026",
            "confirm_password": "DocResetNew#2026",
        })
        self.assertEqual(conf.status_code, 200)

        # 4. Prior logged-in session is invalidated immediately after password reset
        self.assertEqual(doc1.get("/api/dashboard").status_code, 401)

        # 5. Reusing single-use token fails, new password succeeds
        reuse = self.client.post("/api/auth/forgot-password/confirm", json={
            "unique_id": "DOC-101",
            "reset_token": reset_tok,
            "new_password": "DocResetNew2#2026",
            "confirm_password": "DocResetNew2#2026",
        })
        self.assertEqual(reuse.status_code, 400)
        self._login("DOC-101", "DocResetNew#2026", "doctor")

    def test_04_super_admin_db_explorer_export_backup_restore_and_audit(self):
        sa = self._bootstrap_owner()
        doc1 = self._login("DOC-101", "DoctorPass#2026", "doctor")

        # Issue a patient unique ID & verify patient isolation
        iss = doc1.post("/api/doctor/issue-id", json={"patient_name": "Test Patient Alpha", "department": "Neurology", "check_in_now": False})
        self.assertEqual(iss.status_code, 201)
        p_uid = iss.get_json()["unique_id"]
        self.assertEqual(self.client.post("/api/auth/signup", json={
            "unique_id": p_uid,
            "email": "alpha@patient.org",
            "mobile": "+919855443322",
            "password": "PatientPass#2026",
            "confirm_password": "PatientPass#2026",
            "consent_given": True,
        }).status_code, 201)
        pat_c = self._login(p_uid, "PatientPass#2026", "patient")
        self.assertEqual(pat_c.get("/api/super-admin/db/tables").status_code, 403)
        self.assertEqual(pat_c.get("/api/super-admin/audit-logs").status_code, 403)

        # 1. Overview & DB Explorer table listing + hash redaction
        ov = sa.get("/api/super-admin/overview").get_json()
        self.assertGreaterEqual(ov["kpis"]["total_patients"], 2549)
        self.assertEqual(ov["database_health"]["status"], "connected")

        ua_tbl = sa.get("/api/super-admin/db/table/user_accounts?search=SUPER-01").get_json()
        self.assertNotIn("password_hash", ua_tbl["columns"])
        self.assertEqual(ua_tbl["rows"][0]["unique_id"], "SUPER-01")

        # 2. Relationships & confirmed safe update
        pat_rows = sa.get(f"/api/super-admin/db/table/patients?patient_id={p_uid}").get_json()["rows"]
        self.assertEqual(len(pat_rows), 1)
        rec_id = pat_rows[0]["id"]
        rel = sa.get(f"/api/super-admin/db/record/patients/{rec_id}").get_json()
        self.assertIn("relationships", rel)

        upd = sa.post(f"/api/super-admin/db/record/patients/{rec_id}/update", json={
            "updates": {"patient_name": "Test Patient Verified"},
            "confirmed": True,
        })
        self.assertEqual(upd.status_code, 200)

        # 3. CSV export redacts sensitive columns
        csv_resp = sa.get("/api/super-admin/db/export?table=user_accounts")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertNotIn(b"password_hash", csv_resp.data)
        csv_resp.close()

        # 4. Create verified backup, mutate a record, restore verified backup & confirm restoration
        bak = sa.post("/api/super-admin/backups", json={"label": "sa_e2e"}).get_json()["backup"]
        sa.post(f"/api/super-admin/db/record/patients/{rec_id}/update", json={
            "updates": {"patient_name": "Temporary Before Restore"},
            "confirmed": True,
        })
        rest = sa.post("/api/super-admin/backups/restore", json={
            "backup_name": bak["backup_name"],
            "confirm_phrase": "RESTORE",
        })
        self.assertEqual(rest.status_code, 200, rest.get_json())
        after_rel = sa.get(f"/api/super-admin/db/record/patients/{rec_id}").get_json()
        self.assertEqual(after_rel["record"]["patient_name"], "Test Patient Verified")

        # 5. Audit logs & sanitized config
        logs = sa.get("/api/super-admin/audit-logs?action=DB_BACKUP_RESTORED").get_json()["logs"]
        self.assertGreaterEqual(len(logs), 1)
        cfg = sa.get("/api/super-admin/config").get_json()["config"]
        self.assertNotIn("password", str(cfg).lower())


if __name__ == "__main__":
    unittest.main()
