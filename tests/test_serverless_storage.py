"""Verification tests for ultra-light Vercel serverless compatibility & Private Supabase Storage."""

import io
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy.pool import NullPool

import config
from db.database import create_smart_engine
from db.init_db import build_database
import app as smart_opd_app
from services import matlab_bridge, storage_service
from tests.test_app import _CsrfTestClient


class _FakeHttpResp:
    def __init__(self, status: int, data: bytes, headers: dict = None):
        self.status = status
        self._data = data
        self.headers = headers or {"Content-Type": "application/octet-stream"}

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class ServerlessStorageTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="smart_opd_srv_test_")
        cls.orig_db_path = config.DB_PATH
        cls.seed_db_path = os.path.join(cls.tmp_dir, "seed_smart_opd.db")
        cls._prev_pw = os.environ.get("SMART_OPD_BOOTSTRAP_DOC_PW")
        os.environ["SMART_OPD_BOOTSTRAP_DOC_PW"] = "Doctor@123"
        config.DB_PATH = cls.seed_db_path
        build_database(force_reset=True)
        smart_opd_app.app.test_client_class = _CsrfTestClient
        smart_opd_app.app.config["TESTING"] = True

    @classmethod
    def tearDownClass(cls):
        config.DB_PATH = cls.orig_db_path
        if cls._prev_pw is None:
            os.environ.pop("SMART_OPD_BOOTSTRAP_DOC_PW", None)
        else:
            os.environ["SMART_OPD_BOOTSTRAP_DOC_PW"] = cls._prev_pw
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def setUp(self):
        self.test_db_path = os.path.join(self.tmp_dir, f"{self._testMethodName}.db")
        shutil.copyfile(self.seed_db_path, self.test_db_path)
        config.DB_PATH = self.test_db_path
        self.client = smart_opd_app.app.test_client()

    def _login_doctor(self, client=None):
        c = client or self.client
        res = c.post(
            "/api/auth/login",
            json={"login_id": "DOC-101", "password": "Doctor@123", "role": "doctor"},
        )
        self.assertEqual(res.status_code, 200)
        if (res.get_json() or {}).get("must_change_password"):
            ch = c.post(
                "/api/auth/change-password",
                json={
                    "current_password": "Doctor@123",
                    "new_password": "DocRotated#2026",
                    "confirm_password": "DocRotated#2026",
                },
            )
            self.assertEqual(ch.status_code, 200)

    def test_01_vercel_wsgi_entrypoint_and_readonly_fs_safety(self):
        from api.index import app as wsgi_app

        self.assertIsNotNone(wsgi_app)
        with patch.object(config, "IS_CLOUD_EPHEMERAL", True), patch.object(config, "IS_SERVERLESS", True):
            # Must never write to read-only static/charts or matlab/outputs
            self.assertEqual(matlab_bridge.sync_charts_from_outputs(), 0)
            st = matlab_bridge.get_matlab_status()
            self.assertTrue(st["fallback_model_loaded"])
            self.assertEqual(st["charts_generated"], 8)

            # Health endpoint stays clean and leaks zero secrets or bucket keys
            with patch.object(config, "SUPABASE_SERVICE_ROLE_KEY", "secret-service-role-key-do-not-leak"):
                h = self.client.get("/api/health").get_json()
                self.assertEqual(h["status"], "ok")
                self.assertNotIn("secret-service-role-key", str(h))

        # Serverless engine uses NullPool
        with patch.object(config, "IS_SERVERLESS", True):
            eng = create_smart_engine("postgresql+pg8000://postgres:pw@pooler.example.com:6543/postgres?sslmode=require")
            self.assertIsInstance(eng.pool, NullPool)
            eng.dispose()

    def test_02_serverless_refuses_tmp_for_medical_and_lab_uploads(self):
        self._login_doctor()
        with patch.object(config, "IS_CLOUD_EPHEMERAL", True), patch.object(
            config, "IS_SERVERLESS", True
        ), patch.object(config, "SUPABASE_URL", ""), patch.object(
            config, "SUPABASE_SERVICE_ROLE_KEY", ""
        ):
            r = self.client.post(
                "/api/medical-records/P1001/reports",
                data={"title": "Synthetic ECG", "file": (io.BytesIO(b"%PDF-1.4\n%synth"), "ecg.pdf")},
                content_type="multipart/form-data",
            )
            self.assertEqual(r.status_code, 503)
            self.assertIn("Supabase Storage", r.get_json()["error"])

    def test_03_private_supabase_storage_upload_rbac_and_download(self):
        self._login_doctor()

        # Issue two synthetic patient UIDs and create owning + other patient sessions
        iss1 = self.client.post("/api/doctor/issue-id", json={"patient_name": "Synthetic Pat A", "department": "Cardiology"}).get_json()
        pid1 = iss1["unique_id"]
        iss2 = self.client.post("/api/doctor/issue-id", json={"patient_name": "Synthetic Pat B", "department": "Cardiology"}).get_json()
        pid2 = iss2["unique_id"]

        p1_cli = smart_opd_app.app.test_client()
        self.assertEqual(
            p1_cli.post(
                "/api/auth/signup",
                json={"unique_id": pid1, "password": "PatPass#2026", "confirm_password": "PatPass#2026"},
            ).status_code,
            201,
        )
        p2_cli = smart_opd_app.app.test_client()
        self.assertEqual(
            p2_cli.post(
                "/api/auth/signup",
                json={"unique_id": pid2, "password": "PatPass#2026", "confirm_password": "PatPass#2026"},
            ).status_code,
            201,
        )

        stored_objects = {}
        seen_headers = []

        def fake_urlopen(req, timeout=20, context=None):
            seen_headers.append(dict(req.headers))
            method = req.get_method()
            full_url = req.full_url
            if "/storage/v1/bucket/" in full_url and method == "GET":
                return _FakeHttpResp(200, json.dumps({"id": "smart-opd-reports", "public": False}).encode("utf-8"))
            if "/storage/v1/object/authenticated/" in full_url and method == "GET":
                key = full_url.split("/storage/v1/object/authenticated/smart-opd-reports/", 1)[1]
                return _FakeHttpResp(200, stored_objects[key], {"Content-Type": "application/pdf"})
            if "/storage/v1/object/smart-opd-reports/" in full_url and method == "POST":
                key = full_url.split("/storage/v1/object/smart-opd-reports/", 1)[1]
                stored_objects[key] = req.data
                return _FakeHttpResp(200, b'{"Key":"ok"}')
            raise AssertionError(f"Unexpected URL: {method} {full_url}")

        with patch.object(config, "IS_SERVERLESS", True), patch.object(
            config, "SUPABASE_URL", "https://feyapohwryddbbmiuivr.supabase.co"
        ), patch.object(config, "SUPABASE_SERVICE_ROLE_KEY", "srv-secret-key"), patch.object(
            config, "SUPABASE_STORAGE_BUCKET", "smart-opd-reports"
        ), patch("services.storage_service.urllib.request.urlopen", side_effect=fake_urlopen):
            bkt = storage_service.ensure_private_bucket()
            self.assertFalse(bkt["public"])

            # Upload synthetic medical report for Synthetic Pat A
            up = self.client.post(
                f"/api/medical-records/{pid1}/reports",
                data={"title": "Synthetic Blood Panel", "file": (io.BytesIO(b"%PDF-1.4\nSYNTHETIC_REPORT"), "synth_panel.pdf")},
                content_type="multipart/form-data",
            )
            self.assertEqual(up.status_code, 201)
            rep = up.get_json()["report"]
            self.assertTrue(rep["stored_filename"].startswith("sb://medical_reports/"))

            # Owning patient can download via authenticated backend proxy
            dl1 = p1_cli.get(f"/api/medical-records/reports/{rep['id']}/download")
            self.assertEqual(dl1.status_code, 200)
            self.assertEqual(dl1.data, b"%PDF-1.4\nSYNTHETIC_REPORT")

            # Other patient MUST be blocked (403)
            dl2 = p2_cli.get(f"/api/medical-records/reports/{rep['id']}/download")
            self.assertEqual(dl2.status_code, 403)

            # Check server-side service role key was sent to Supabase REST API and never returned in JSON
            self.assertTrue(any("Bearer srv-secret-key" in str(h) for h in seen_headers))
            self.assertNotIn("srv-secret-key", str(up.get_json()))

    def test_04_render_ephemeral_guards_pool_sizing_and_json_errors(self):
        from sqlalchemy.pool import QueuePool

        self._login_doctor()
        # 1. Render mode enforces private Supabase Storage and skips chart disk sync
        with patch.object(config, "IS_RENDER", True), patch.object(config, "IS_CLOUD_EPHEMERAL", True), patch.object(
            config, "SUPABASE_URL", ""
        ), patch.object(config, "SUPABASE_SERVICE_ROLE_KEY", ""):
            self.assertEqual(matlab_bridge.sync_charts_from_outputs(), 0)
            r = self.client.post(
                "/api/medical-records/P1001/reports",
                data={"title": "Render Ephemeral Block", "file": (io.BytesIO(b"%PDF-1.4\n%test"), "r.pdf")},
                content_type="multipart/form-data",
            )
            self.assertEqual(r.status_code, 503)
            self.assertIn("Supabase Storage", r.get_json()["error"])

        # 2. Render QueuePool uses capped connection pool suitable for free-tier Supabase pooler
        with patch.object(config, "IS_RENDER", True), patch.object(config, "IS_SERVERLESS", False):
            eng = create_smart_engine("postgresql+pg8000://postgres:pw@pooler.example.com:6543/postgres?sslmode=require")
            self.assertIsInstance(eng.pool, QueuePool)
            self.assertLessEqual(eng.pool.size(), 3)
            eng.dispose()

        # 3. Unknown /api/ route returns clean JSON 404 (no HTML/stack traces)
        nf = self.client.get("/api/nonexistent-endpoint-check")
        self.assertEqual(nf.status_code, 404)
        self.assertEqual(nf.get_json()["error"], "Requested API endpoint was not found.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
