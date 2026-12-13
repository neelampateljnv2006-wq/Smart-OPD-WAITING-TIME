"""Verification tests for Alembic schema migrations, SQLAlchemy DAL, SQLite->Target parity, concurrency, and backup/restore."""

from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import io
import os
import shutil
import sys
import tempfile
import unittest

from flask.testing import FlaskClient

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config  # noqa: E402
import app as smart_opd_app  # noqa: E402
from db.backup_restore import create_database_backup, restore_database_backup  # noqa: E402
from db.database import _translate_sql_and_params, dispose_all_engines, mask_db_url, transaction_scope  # noqa: E402
from db.migrate_sqlite_to_postgres import migrate_sqlite_to_target, verify_migration_parity  # noqa: E402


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


class DatabaseMigrationTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="smart_opd_pg_mig_")
        cls.source_db = os.path.join(cls.tmp_dir, "source_copy.db")
        # Copy live SQLite database into isolated read-only test source (never modifies db/smart_opd.db)
        shutil.copyfile(config.DB_PATH, cls.source_db)
        cls.orig_use_sa = config.USE_SQLALCHEMY_DAL
        cls.orig_db_url = os.environ.get("DATABASE_URL")
        cls.orig_uploads = config.UPLOADS_DIR
        smart_opd_app.app.test_client_class = _CsrfClient
        smart_opd_app.app.config["TESTING"] = True

    @classmethod
    def tearDownClass(cls):
        config.USE_SQLALCHEMY_DAL = cls.orig_use_sa
        config.UPLOADS_DIR = cls.orig_uploads
        if cls.orig_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = cls.orig_db_url
        dispose_all_engines()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def _pg_target_sqlite_url(self, filename: str) -> str:
        path = os.path.join(self.tmp_dir, filename).replace("\\", "/")
        return f"sqlite:///{path}"

    def test_postgres_dialect_sql_translation_and_credential_masking(self):
        masked = mask_db_url("postgresql+pg8000://postgres:SuperSecret99@db.feyapohwryddbbmiuivr.supabase.co:5432/postgres?sslmode=require")
        self.assertNotIn("SuperSecret99", masked)
        self.assertIn("db.feyapohwryddbbmiuivr.supabase.co", masked)

        sql, params = _translate_sql_and_params(
            "INSERT OR IGNORE INTO departments (name, code, created_at) VALUES (?, ?, datetime('now'))",
            ("Cardiology", "CARD"),
            "postgresql",
        )
        self.assertIn("ON CONFLICT DO NOTHING", sql)
        self.assertIn("CURRENT_TIMESTAMP", sql)
        self.assertIn(":p0", sql)
        self.assertEqual(params, {"p0": "Cardiology", "p1": "CARD"})

    def test_alembic_migration_parity_duplicate_protection_and_backup_restore(self):
        target_url = self._pg_target_sqlite_url("migrated_target.db")
        res = migrate_sqlite_to_target(sqlite_path=self.source_db, target_url=target_url)
        self.assertTrue(res["passed"], f"Parity mismatches: {res}")
        self.assertEqual(res["source_counts"]["patients"], 2549)
        self.assertEqual(res["target_counts"]["patients"], 2549)
        self.assertEqual(res["source_counts"]["opd_visits"], 2549)
        self.assertEqual(res["target_counts"]["opd_visits"], 2549)
        self.assertEqual(res["target_counts"]["doctors"], 18)
        self.assertEqual(res["target_counts"]["doctor_schedules"], 18)
        self.assertEqual(res["target_counts"]["opd_treatments"], 60)
        self.assertEqual(res["target_counts"]["departments"], 9)
        self.assertEqual(res["target_counts"]["medicines"], 8)
        self.assertEqual(res["target_counts"]["lab_tests"], 8)
        self.assertTrue(all(v == 0 for v in res["fk_orphans"].values()))

        # Overwrite guard: second migration without overwrite_authorized MUST fail cleanly
        with self.assertRaises(RuntimeError):
            migrate_sqlite_to_target(sqlite_path=self.source_db, target_url=target_url, overwrite_authorized=False)

        # Idempotent authorized re-run MUST NOT duplicate rows
        res_dup = migrate_sqlite_to_target(sqlite_path=self.source_db, target_url=target_url, overwrite_authorized=True)
        self.assertTrue(res_dup["passed"])
        self.assertEqual(res_dup["target_counts"]["patients"], 2549)

        # Automated Backup + SHA-256 Verification + Restore into fresh DB
        bak = create_database_backup(db_url=target_url, backup_root=os.path.join(self.tmp_dir, "backups"), label="mig_test")
        self.assertGreaterEqual(bak["table_counts"]["patients"], 2549)
        self.assertTrue(os.path.isfile(bak["snapshot_file"]))

        restore_url = self._pg_target_sqlite_url("restored_target.db")
        rest = restore_database_backup(bak["manifest_path"], target_url=restore_url)
        self.assertTrue(rest["passed"])
        self.assertTrue(rest["checksum_verified"])
        self.assertEqual(rest["restored_counts"]["patients"], 2549)
        self.assertEqual(rest["restored_counts"]["opd_visits"], 2549)

    def test_sqlalchemy_dal_clinical_workflows_and_simultaneous_operations(self):
        dal_url = self._pg_target_sqlite_url("dal_workflows.db")
        migrate_sqlite_to_target(sqlite_path=self.source_db, target_url=dal_url)

        # Temporarily route DAL to isolated test database to verify every module over SQLAlchemy pool
        os.environ["DATABASE_URL"] = dal_url
        config.USE_SQLALCHEMY_DAL = True
        config.UPLOADS_DIR = os.path.join(self.tmp_dir, "uploads_dal")
        os.makedirs(config.UPLOADS_DIR, exist_ok=True)
        dispose_all_engines()
        try:
            # 1. Reset Admin & Doctor credentials cleanly in isolated test target for workflow verification
            with transaction_scope(dal_url) as conn:
                from werkzeug.security import generate_password_hash
                conn.execute(
                    "UPDATE user_accounts SET password_hash = ?, must_change_password = 0 WHERE unique_id IN ('ADMIN-01', 'DOC-101', 'PHARM-01', 'LAB-01')",
                    (generate_password_hash("TestDal#2026"),),
                )

            admin_c = smart_opd_app.app.test_client()
            self.assertEqual(admin_c.post("/api/auth/login", json={"login_id": "ADMIN-01", "password": "TestDal#2026", "role": "staff"}).status_code, 200)

            # 2. Patient Registration
            reg = admin_c.post("/api/patients", json={
                "patient_name": "DAL Migration Patient",
                "department": "Cardiology",
                "doctor_id": "DOC-108",
                "treatment_id": "CAR-004",
            })
            self.assertEqual(reg.status_code, 201)
            pid = reg.get_json()["patient_id"]

            # 3. Queue Management
            q_res = admin_c.get("/api/queue")
            self.assertEqual(q_res.status_code, 200)
            self.assertTrue(any(r["patient_id"] == pid for r in q_res.get_json()["queue"]))

            # 4. Appointment Creation
            slots = admin_c.get("/api/appointments/slots?doctor_id=DOC-101").get_json()
            open_dates = [d["date"] for d in slots["available_dates"] if d["is_available"]]
            target_date = open_dates[0]
            open_time = next(s["time"] for s in admin_c.get(f"/api/appointments/slots?doctor_id=DOC-101&date={target_date}").get_json()["slots"] if s["available"])
            appt = admin_c.post("/api/appointments", json={
                "patient_id": pid, "patient_name": "DAL Migration Patient",
                "department": "Neurology", "doctor_id": "DOC-101",
                "appointment_date": target_date, "appointment_time": open_time,
            })
            self.assertEqual(appt.status_code, 201)

            # 5. Consultation + Approved Rx -> Pharmacy Dispense
            consult = admin_c.post(f"/api/medical-records/{pid}/consultations", json={
                "chief_complaint": "Checkup", "diagnosis": "Migrated Profile OK",
                "prescription_items": [{"medicine_id": "MED-001", "medicine_name": "Paracetamol 500mg", "quantity": 5}],
            })
            self.assertEqual(consult.status_code, 201)
            rx_ref = consult.get_json()["prescription_ref"]

            disp = admin_c.post("/api/pharmacy/dispense", json={"prescription_ref": rx_ref, "medicine_id": "MED-001", "quantity": 5})
            self.assertEqual(disp.status_code, 200)

            # 6. Laboratory Request + Upload + Release
            lab_r = admin_c.post("/api/laboratory/requests", json={"patient_id": pid, "test_id": "LABT-001"})
            self.assertEqual(lab_r.status_code, 201)
            lab_id = lab_r.get_json()["request"]["id"]
            self.assertEqual(
                admin_c.post(f"/api/laboratory/requests/{lab_id}/upload", data={"result_summary": "CBC Normal", "file": (io.BytesIO(b"%PDF-1.4 OK"), "cbc.pdf")}, content_type="multipart/form-data").status_code,
                200,
            )
            self.assertEqual(admin_c.post(f"/api/laboratory/requests/{lab_id}/status", json={"status": "Report Released"}).status_code, 200)

            # 7. Billing Invoice + Payment
            inv = admin_c.post("/api/billing/invoices", json={
                "patient_id": pid, "payment_method": "UPI", "amount_paid": 850,
                "items": [{"category": "Consultation", "description": "Cardiology Visit", "quantity": 1, "unit_price": 850}],
            })
            self.assertEqual(inv.status_code, 201)

            # 8. Simultaneous Multi-User Pooled Database Operations (8 concurrent threads)
            def _worker(idx: int):
                with transaction_scope(dal_url) as conn:
                    cnt = conn.execute("SELECT COUNT(*) AS c FROM patients").fetchone()["c"]
                    conn.execute(
                        "INSERT INTO audit_logs (actor_uid, actor_role, action, entity_type, entity_id, details) VALUES (?, ?, ?, ?, ?, ?)",
                        (f"WORKER-{idx}", "admin", "CONCURRENT_TEST", "patients", pid, f"count={cnt}"),
                    )
                return cnt

            with ThreadPoolExecutor(max_workers=8) as pool:
                counts = list(pool.map(_worker, range(8)))
            self.assertTrue(all(c >= 2550 for c in counts))
        finally:
            config.USE_SQLALCHEMY_DAL = self.orig_use_sa
            os.environ.pop("DATABASE_URL", None)
            dispose_all_engines()

    @unittest.skipUnless(os.environ.get("TEST_POSTGRES_URL"), "Set TEST_POSTGRES_URL to execute against live PostgreSQL")
    def test_live_postgresql_target_migration(self):
        pg_url = os.environ["TEST_POSTGRES_URL"]
        res = migrate_sqlite_to_target(sqlite_path=self.source_db, target_url=pg_url, overwrite_authorized=True)
        self.assertTrue(res["passed"], f"PostgreSQL parity failed: {res}")
        self.assertTrue(verify_migration_parity(self.source_db, pg_url, allow_superset=True)["passed"])

        # Simultaneous 8-thread pooled reads & sequence verification against live Supabase Postgres
        def _pg_worker(_idx: int):
            with transaction_scope(pg_url) as conn:
                p_cnt = conn.execute("SELECT COUNT(*) AS c FROM patients").fetchone()["c"]
                v_cnt = conn.execute("SELECT COUNT(*) AS c FROM opd_visits").fetchone()["c"]
            return (p_cnt, v_cnt)

        with ThreadPoolExecutor(max_workers=8) as pool:
            res_list = list(pool.map(_pg_worker, range(8)))
        self.assertTrue(all(p >= 2549 and v >= 2549 for p, v in res_list))

        # Live Flask Read-Only Endpoint + MATLAB Analytics + DAL Query Compatibility Verification against PostgreSQL
        os.environ["DATABASE_URL"] = pg_url
        config.USE_SQLALCHEMY_DAL = True
        dispose_all_engines()
        try:
            pg_client = smart_opd_app.app.test_client()
            with pg_client.session_transaction() as sess:
                sess["role"] = "admin"
                sess["unique_id"] = "ADMIN-01"
                sess["display_name"] = "Hospital Administrator"
                sess["department"] = "Administration"
                sess["must_change_password"] = False
                sess["last_activity_ts"] = int(dt.datetime.now().timestamp())

            for ep in [
                "/api/health",
                "/api/public/catalog",
                "/api/departments",
                "/api/doctors",
                "/api/dashboard",
                "/api/analytics",
                "/api/live-status",
                "/api/queue",
                "/api/patients",
                "/api/billing/patient-charges/P1000",
                "/api/billing/invoices",
                "/api/pharmacy/overview",
                "/api/laboratory/tests",
                "/api/laboratory/requests",
                "/api/schedules",
                "/api/appointments",
            ]:
                resp = pg_client.get(ep)
                self.assertEqual(resp.status_code, 200, f"PostgreSQL DAL endpoint failed on {ep}: {resp.data}")

            # Verify MATLAB bridge / analytics output still served cleanly on PostgreSQL
            an_json = pg_client.get("/api/analytics").get_json()
            self.assertIn("matlab_status", an_json)
            self.assertEqual(len(an_json["sqlite_department_stats"]), 8)
            self.assertTrue(len(an_json["sqlite_hourly_stats"]) >= 10)

            # Verify ON CONFLICT upserts, table_exists, and EMR medical history on live PostgreSQL with full ROLLBACK
            from db.database import open_adapted_connection, table_exists
            from services.auth_service import _record_ip_failure
            from services.medical_records_service import get_full_medical_history
            pg_conn = open_adapted_connection(pg_url)
            try:
                self.assertTrue(table_exists(pg_conn, "lab_requests"))
                self.assertTrue(table_exists(pg_conn, "medicine_transactions"))
                self.assertFalse(table_exists(pg_conn, "nonexistent_table_xyz"))
                self.assertIsNotNone(get_full_medical_history(pg_conn, "P1000", include_unreleased_labs=True))
                _record_ip_failure(pg_conn, "198.51.100.99", dt.datetime.now())
                pg_conn.execute(
                    """
                    INSERT INTO doctor_leaves (doctor_id, leave_date, reason) VALUES (?, ?, ?)
                    ON CONFLICT (doctor_id, leave_date) DO UPDATE SET reason = excluded.reason
                    """,
                    ("DOC-101", "2099-12-31", "Rollback Probe"),
                )
            finally:
                pg_conn.rollback()
                pg_conn.close()
        finally:
            config.USE_SQLALCHEMY_DAL = self.orig_use_sa
            os.environ.pop("DATABASE_URL", None)
            dispose_all_engines()


if __name__ == "__main__":
    unittest.main(verbosity=2)
