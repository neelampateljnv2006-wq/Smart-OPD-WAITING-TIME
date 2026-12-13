"""Tests for Automated Database-to-Prediction Analytics & Integration Preservation."""

import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import config
from db.init_db import build_database
import app as smart_opd_app
from services import predictive_analytics_service as pas
from services.predictive_trainer import JOBLIB_MODEL_PATH, MODEL_METADATA_PATH, train_and_export_from_db
from tests.test_app import _CsrfTestClient


class PredictiveAnalyticsTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="smart_opd_pa_test_")
        cls.orig_db_path = config.DB_PATH
        cls.seed_db_path = os.path.join(cls.tmp_dir, "seed_smart_opd.db")
        cls._prev_doc_pw = os.environ.get("SMART_OPD_BOOTSTRAP_DOC_PW")
        os.environ["SMART_OPD_BOOTSTRAP_DOC_PW"] = "Doctor@123"
        config.DB_PATH = cls.seed_db_path
        build_database(force_reset=True)
        smart_opd_app.app.test_client_class = _CsrfTestClient
        smart_opd_app.app.config["TESTING"] = True

    @classmethod
    def tearDownClass(cls):
        config.DB_PATH = cls.orig_db_path
        if cls._prev_doc_pw is None:
            os.environ.pop("SMART_OPD_BOOTSTRAP_DOC_PW", None)
        else:
            os.environ["SMART_OPD_BOOTSTRAP_DOC_PW"] = cls._prev_doc_pw
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def setUp(self):
        self.test_db_path = os.path.join(self.tmp_dir, f"{self._testMethodName}.db")
        shutil.copyfile(self.seed_db_path, self.test_db_path)
        config.DB_PATH = self.test_db_path
        pas.clear_prediction_cache()
        self.client = smart_opd_app.app.test_client()

    def _login_doctor(self, client=None):
        c = client or self.client
        resp = c.post(
            "/api/auth/login",
            json={"login_id": "DOC-101", "password": "Doctor@123", "role": "doctor"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json() or {}
        if data.get("must_change_password"):
            ch = c.post(
                "/api/auth/change-password",
                json={
                    "current_password": "Doctor@123",
                    "new_password": "DocRotated#2026",
                    "confirm_password": "DocRotated#2026",
                },
            )
            self.assertEqual(ch.status_code, 200)

    def test_01_model_artifacts_and_metrics_validity(self):
        self.assertTrue(os.path.exists(JOBLIB_MODEL_PATH), "Joblib predictive bundle should exist.")
        self.assertTrue(os.path.exists(MODEL_METADATA_PATH), "Model metadata JSON should exist.")

        tmp_joblib = os.path.join(self.tmp_dir, "verify_bundle.joblib")
        tmp_meta = os.path.join(self.tmp_dir, "verify_meta.json")
        conn = sqlite3.connect(self.test_db_path)
        conn.row_factory = sqlite3.Row
        try:
            meta = train_and_export_from_db(conn, out_joblib_path=tmp_joblib, out_meta_path=tmp_meta)
        finally:
            conn.close()

        self.assertTrue(os.path.exists(tmp_joblib))
        self.assertGreaterEqual(meta["totalSourceRows"], 2549)
        best = next(m for m in meta["allMetrics"] if m["modelName"] == meta["bestModelName"])
        self.assertGreater(best["MAE"], 0)
        self.assertGreater(best["RMSE"], 0)
        self.assertGreater(best["R2"], 0.3)

    def test_02_rbac_and_ready_predictive_api_payload(self):
        unauth = self.client.get("/api/predictive-analytics")
        self.assertEqual(unauth.status_code, 401)

        self._login_doctor()
        resp = self.client.get("/api/predictive-analytics")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("no-store", resp.headers.get("Cache-Control", ""))
        data = resp.get_json()

        self.assertTrue(data["configured"])
        self.assertTrue(data["sufficient_data"])
        self.assertEqual(data["status"], "ready")
        self.assertIn(data["model_status"], ("Model Ready (Validated Fallback)", "MATLAB Primary Active"))
        self.assertIn("last_prediction_at", data)
        self.assertIn("data_freshness", data)

        daily = data["predicted_daily_patient_count"]
        self.assertGreater(daily["value"], 0)
        self.assertEqual(daily["unit"], "patients/day")
        self.assertIn("Next OPD Day", daily["horizon"])

        wait = data["predicted_avg_wait_mins"]
        self.assertGreater(wait["value"], 0)
        self.assertEqual(wait["unit"], "minutes")

        depts = data["department_workloads"]
        self.assertGreaterEqual(len(depts), 8)
        for d in depts:
            self.assertIn("department", d)
            self.assertIn("predicted_patient_load", d)
            self.assertIn("predicted_avg_wait_mins", d)

        self.assertGreater(len(data["actual_vs_predicted_wait_trend"]), 0)
        self.assertGreater(len(data["actual_vs_predicted_volume_trend"]), 0)
        self.assertIsNotNone(data["model_metrics"])
        self.assertGreater(data["model_metrics"]["R2"], 0)

        # Second call within TTL hits cache cleanly
        resp2 = self.client.get("/api/predictive-analytics")
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.get_json()["data_freshness"], "Fresh (Cached)")

    def test_03_auto_refresh_on_new_opd_record_and_manual_refresh(self):
        self._login_doctor()
        first = self.client.get("/api/predictive-analytics").get_json()
        initial_q = first["predicted_avg_wait_mins"]["active_queue_size"]

        # Check in a brand new OPD patient through real queue API
        add_res = self.client.post(
            "/api/queue",
            json={
                "patient_id": "PA-TEST-9901",
                "patient_name": "Auto Refresh Verification",
                "department": "Orthopedics",
                "doctor_id": "DOC-104",
                "priority_level": "High",
                "is_emergency": 0,
                "expected_consult_mins": 18,
            },
        )
        self.assertIn(add_res.status_code, (200, 201))

        # DB fingerprint changed -> next GET recomputes automatically without needing restart
        after = self.client.get("/api/predictive-analytics").get_json()
        self.assertEqual(after["data_freshness"], "Refreshed on DB Change")
        self.assertEqual(after["predicted_avg_wait_mins"]["active_queue_size"], initial_q + 1)

        # Explicit POST refresh executes fresh inference cleanly
        man = self.client.post("/api/predictive-analytics/refresh")
        self.assertEqual(man.status_code, 200)
        self.assertEqual(man.get_json()["data_freshness"], "Manual Refresh")

    def test_04_missing_or_invalid_model_returns_503_no_fake_predictions(self):
        self._login_doctor()
        import joblib as _jl
        from services import predictive_trainer as pt

        missing_joblib = os.path.join(self.tmp_dir, "does_not_exist.joblib")
        missing_mat = os.path.join(self.tmp_dir, "does_not_exist.mat")

        with patch.object(pas, "JOBLIB_MODEL_PATH", missing_joblib), patch.object(
            pt, "JOBLIB_MODEL_PATH", missing_joblib
        ), patch.object(config, "MATLAB_MODEL_MAT", missing_mat):
            pas.clear_prediction_cache()
            resp = self.client.get("/api/predictive-analytics")
            self.assertEqual(resp.status_code, 503)
            data = resp.get_json()
            self.assertFalse(data["configured"])
            self.assertEqual(data["status"], "not_configured")
            self.assertEqual(data["model_status"], "Prediction model not configured")
            self.assertNotIn("predicted_daily_patient_count", data)
            self.assertNotIn("model_metrics", data)

            pred = self.client.post(
                "/api/predict",
                json={
                    "department": "Cardiology",
                    "doctor_id": "DOC-108",
                    "appointment_time": "09:30",
                    "arrival_time": "09:40",
                    "patients_ahead": 2,
                    "doctor_status": "Available",
                    "doctor_availability": 1,
                    "emergency_cases": 0,
                    "expected_consult_mins": 15,
                },
            )
            self.assertEqual(pred.status_code, 503)

        # Tampered/unvalidated Joblib bundle (wrong featureNames) must be rejected -> 503
        invalid_joblib = os.path.join(self.tmp_dir, "invalid_features.joblib")
        _jl.dump({"format": "joblib-numpy-compatible-v1", "featureNames": ["fake_col"]}, invalid_joblib)
        with patch.object(pas, "JOBLIB_MODEL_PATH", invalid_joblib), patch.object(
            pt, "JOBLIB_MODEL_PATH", invalid_joblib
        ), patch.object(config, "MATLAB_MODEL_MAT", missing_mat):
            pas.clear_prediction_cache()
            inv_resp = self.client.get("/api/predictive-analytics")
            self.assertEqual(inv_resp.status_code, 503)
            inv_pred = self.client.post(
                "/api/predict",
                json={
                    "department": "Cardiology",
                    "doctor_id": "DOC-108",
                    "appointment_time": "09:30",
                    "arrival_time": "09:40",
                    "patients_ahead": 2,
                    "doctor_status": "Available",
                    "doctor_availability": 1,
                    "emergency_cases": 0,
                    "expected_consult_mins": 15,
                },
            )
            self.assertEqual(inv_pred.status_code, 503)

    def test_05_insufficient_historical_data_handling(self):
        self._login_doctor()
        conn = sqlite3.connect(self.test_db_path)
        conn.execute("DELETE FROM opd_visits WHERE id > 10")
        conn.commit()
        conn.close()

        pas.clear_prediction_cache()
        resp = self.client.get("/api/predictive-analytics")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["configured"])
        self.assertFalse(data["sufficient_data"])
        self.assertEqual(data["status"], "insufficient_data")
        self.assertEqual(data["model_status"], "Insufficient Historical Data")
        self.assertLess(data["historical_row_count"], 30)

    def test_06_database_unavailable_returns_clean_503(self):
        self._login_doctor()
        with patch.object(
            smart_opd_app, "get_db", side_effect=RuntimeError("Simulated postgresql://user:secret@db:5432 outage")
        ):
            resp = self.client.get("/api/predictive-analytics")
            self.assertEqual(resp.status_code, 503)
            data = resp.get_json()
            self.assertEqual(data["status"], "db_unavailable")
            self.assertEqual(data["model_status"], "Database Temporarily Unavailable")
            self.assertNotIn("secret", str(data))
            self.assertNotIn("postgresql://", str(data))

    def test_07_existing_analytics_page_and_matlab_routes_preserved(self):
        self._login_doctor()

        page = self.client.get("/analytics.html")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        for marker in (
            "live-dept-chart",
            "live-hourly-chart",
            "predictive-analytics-section",
            "pa-dept-chart",
            "pa-trend-chart",
            "/static/js/analytics.js",
            "/static/js/predictive_analytics.js",
        ):
            self.assertIn(marker, html)

        # Preserved existing APIs
        self.assertEqual(self.client.get("/api/analytics").status_code, 200)
        self.assertEqual(self.client.get("/api/live-status").status_code, 200)
        pred = self.client.post(
            "/api/predict",
            json={
                "department": "Cardiology",
                "doctor_id": "DOC-108",
                "appointment_time": "09:30",
                "arrival_time": "09:40",
                "patients_ahead": 2,
                "doctor_status": "Available",
                "doctor_availability": 1,
                "emergency_cases": 0,
                "expected_consult_mins": 15,
            },
        )
        # Uses primary MATLAB/.mat if present or validated Joblib fallback when .mat is absent
        self.assertEqual(pred.status_code, 200)
        pj = pred.get_json()
        self.assertIn("predicted_wait_mins", pj)
        self.assertTrue(pj.get("is_fallback") is True or pj.get("is_fallback") is False)

    def test_08_matlab_mat_primary_takes_precedence_over_joblib(self):
        self._login_doctor()
        import numpy as np
        from scipy.io import savemat
        from services.mat_loader import clear_mat_cache

        mat_path = os.path.join(self.tmp_dir, "primary_test_model.mat")
        savemat(mat_path, {
            "bestModelName": "Ensemble Regression (LSBoost)",
            "globalAvgConsult": 16.0,
            "trainSize": 2039,
            "testSize": 510,
            "splitDate": "2024-05-25",
            "trainedAt": "2026-12-13 21:00:00",
            "lrIntercept": 20.0,
            "lrBeta": np.zeros(17, dtype=float),
            "sortedDoctors": np.array(["Dr. Bose", "Dr. Mehta", "Dr. Sharma"], dtype=object),
            "catMaps": {
                "department": np.array(["Cardiology", "General Medicine", "Orthopedics"], dtype=object),
                "doctor_name": np.array(["Dr. Bose", "Dr. Mehta", "Dr. Sharma"], dtype=object),
                "registration_type": np.array(["Online", "Phone", "Walk-in"], dtype=object),
                "payment_type": np.array(["Cash", "Corporate", "Insurance"], dtype=object),
                "day_of_week": np.array(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"], dtype=object),
            },
            "allMetrics": np.array([
                {"modelName": "Ensemble Regression (LSBoost)", "MAE": 8.4, "MSE": 98.0, "RMSE": 9.9, "R2": 0.61},
            ], dtype=object),
        })

        with patch.object(config, "MATLAB_MODEL_MAT", mat_path):
            clear_mat_cache()
            pas.clear_prediction_cache()

            # 1. /api/predict must choose MATLAB .mat primary over Joblib fallback
            pred = self.client.post(
                "/api/predict",
                json={
                    "department": "Cardiology",
                    "doctor_id": "DOC-108",
                    "appointment_time": "09:30",
                    "arrival_time": "09:40",
                    "patients_ahead": 2,
                    "doctor_status": "Available",
                    "doctor_availability": 1,
                    "emergency_cases": 0,
                    "expected_consult_mins": 15,
                },
            )
            self.assertEqual(pred.status_code, 200)
            pj = pred.get_json()
            self.assertFalse(pj["is_fallback"])
            self.assertIn("MATLAB .mat", pj["engine"])

            # 2. /api/predictive-analytics must also prioritize MATLAB .mat primary
            pa = self.client.get("/api/predictive-analytics")
            self.assertEqual(pa.status_code, 200)
            paj = pa.get_json()
            self.assertEqual(paj["model_status"], "MATLAB Primary Active")
            self.assertEqual(paj["model_engine"], "MATLAB (.mat) Primary Model")
            self.assertFalse(paj["is_fallback"])
            self.assertEqual(paj["model_metrics"]["R2"], 0.61)

        clear_mat_cache()
        pas.clear_prediction_cache()


if __name__ == "__main__":
    unittest.main(verbosity=2)
