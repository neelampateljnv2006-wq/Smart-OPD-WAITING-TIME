"""MATLAB execution & pre-generated .mat/PNG artifact bridge for Smart OPD."""

import json
import os
import shutil
import subprocess
import tempfile

import config
from services.mat_loader import (
    clear_mat_cache,
    load_mat_bundle,
    predict_from_mat_bundle,
)
from services.predictive_trainer import (
    load_validated_joblib_bundle,
    predict_single_from_joblib,
)


class MatlabUnavailableError(RuntimeError):
    """Raised when neither local MATLAB runtime nor pre-generated MATLAB artifacts are present."""

    def __init__(self, message: str, details: dict):
        super().__init__(message)
        self.details = details


def find_matlab_executable():
    """Locate matlab executable from MATLAB_EXE env var or PATH."""
    env_exe = os.environ.get("MATLAB_EXE")
    if env_exe and os.path.isfile(env_exe):
        return env_exe
    return shutil.which("matlab")


def _load_json_if_exists(path: str):
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def sync_charts_from_outputs():
    """Ensure any MATLAB-generated PNG charts placed in matlab/outputs/ are synced to static/charts/."""
    if config.IS_CLOUD_EPHEMERAL:
        return 0
    try:
        os.makedirs(config.STATIC_CHARTS_DIR, exist_ok=True)
        os.makedirs(config.MATLAB_OUTPUTS_DIR, exist_ok=True)
    except OSError:
        return 0
    synced = 0
    for fname, _ in config.CHART_FILES:
        src_out = os.path.join(config.MATLAB_OUTPUTS_DIR, fname)
        dst_static = os.path.join(config.STATIC_CHARTS_DIR, fname)
        if os.path.isfile(src_out):
            if (not os.path.isfile(dst_static)) or (os.path.getmtime(src_out) > os.path.getmtime(dst_static)):
                try:
                    shutil.copy2(src_out, dst_static)
                    synced += 1
                except OSError:
                    pass
    return synced


def get_matlab_status() -> dict:
    """Return availability of local MATLAB, pre-generated .mat model, metrics, and PNG charts."""
    sync_charts_from_outputs()
    matlab_exe = find_matlab_executable()
    model_exists = os.path.isfile(config.MATLAB_MODEL_MAT)
    metrics = _load_json_if_exists(config.MATLAB_METRICS_JSON)
    analytics = _load_json_if_exists(config.MATLAB_ANALYTICS_JSON)

    mat_bundle = None
    mat_load_error = None
    if model_exists:
        try:
            mat_bundle = load_mat_bundle()
        except Exception as exc:
            mat_load_error = str(exc)

    # If model_metrics.json wasn't copied manually, extract metrics directly from smart_opd_model.mat
    if metrics is None and mat_bundle is not None and mat_bundle.get("allMetrics"):
        metrics = {
            "bestModelName": mat_bundle["bestModelName"],
            "trainSize": mat_bundle["trainSize"],
            "testSize": mat_bundle["testSize"],
            "splitDate": mat_bundle["splitDate"],
            "trainedAt": mat_bundle["trainedAt"],
            "models": mat_bundle["allMetrics"],
            "source": f"Extracted from smart_opd_model.mat ({mat_bundle['format']})",
        }

    fallback_bundle, fallback_error = load_validated_joblib_bundle()
    fallback_metrics = None
    if fallback_bundle is not None:
        fallback_metrics = {
            "bestModelName": fallback_bundle["bestModelName"],
            "trainSize": fallback_bundle["trainSize"],
            "testSize": fallback_bundle["testSize"],
            "splitDate": fallback_bundle["splitDate"],
            "trainedAt": fallback_bundle["trainedAt"],
            "models": fallback_bundle["allMetrics"],
            "source": "Validated Python Joblib Fallback (MATLAB Causal Parity)",
        }

    charts_status = []
    ready_count = 0
    for fname, title in config.CHART_FILES:
        chart_path = os.path.join(config.STATIC_CHARTS_DIR, fname)
        exists = os.path.isfile(chart_path)
        if exists:
            ready_count += 1
        charts_status.append({
            "filename": fname,
            "title": title,
            "exists": exists,
            "url": f"/static/charts/{fname}" if exists else None,
        })

    if matlab_exe is not None:
        mode = "local_matlab"
        pred_engine = "local_matlab"
    elif model_exists and mat_bundle is not None:
        mode = "pregenerated_mat"
        pred_engine = "pregenerated_mat"
    elif fallback_bundle is not None:
        mode = "validated_joblib_fallback" if ready_count == 0 else "pregenerated_charts_plus_joblib_fallback"
        pred_engine = "validated_joblib_fallback"
    elif ready_count > 0:
        mode = "pregenerated_charts_only"
        pred_engine = "unavailable"
    else:
        mode = "unavailable"
        pred_engine = "unavailable"

    return {
        "matlab_installed": matlab_exe is not None,
        "matlab_executable": matlab_exe,
        "execution_mode": mode,
        "active_prediction_engine": pred_engine,
        "prediction_ready": pred_engine != "unavailable",
        "model_trained": model_exists and (mat_bundle is not None or matlab_exe is not None),
        "model_loaded": mat_bundle is not None,
        "model_load_error": mat_load_error,
        "model_format": mat_bundle["format"] if mat_bundle else None,
        "fallback_model_loaded": fallback_bundle is not None,
        "fallback_model_error": fallback_error,
        "fallback_model_name": fallback_bundle["bestModelName"] if fallback_bundle else None,
        "fallback_metrics": fallback_metrics,
        "best_model_name": (
            mat_bundle["bestModelName"]
            if mat_bundle
            else (metrics.get("bestModelName") if metrics else (fallback_bundle["bestModelName"] if fallback_bundle else None))
        ),
        "model_path": config.MATLAB_MODEL_MAT,
        "charts_dir": config.STATIC_CHARTS_DIR,
        "metrics_available": metrics is not None,
        "analytics_available": analytics is not None,
        "charts_generated": ready_count,
        "total_charts": len(config.CHART_FILES),
        "charts": charts_status,
        "metrics": metrics,
        "analytics": analytics,
    }


def get_sanitized_matlab_status(include_staff_details: bool = False) -> dict:
    """Return MATLAB readiness without leaking host filesystem paths to public or patient sessions."""
    full = get_matlab_status()
    if include_staff_details:
        return full
    return {
        "matlab_installed": full["matlab_installed"],
        "execution_mode": full["execution_mode"],
        "active_prediction_engine": full["active_prediction_engine"],
        "prediction_ready": full["prediction_ready"],
        "model_trained": full["model_trained"],
        "model_loaded": full["model_loaded"],
        "fallback_model_loaded": full["fallback_model_loaded"],
        "best_model_name": full["best_model_name"],
        "charts_generated": full["charts_generated"],
        "total_charts": full["total_charts"],
    }


def _escape_matlab_str(val: str) -> str:
    return str(val).replace("'", "''")


def run_matlab_pipeline() -> dict:
    """Execute run_all_pipeline.m if local MATLAB exists, else reload pre-generated .mat & PNG files."""
    from services.predictive_analytics_service import clear_prediction_cache

    matlab_exe = find_matlab_executable()
    if not matlab_exe:
        clear_mat_cache()
        clear_prediction_cache()
        synced = sync_charts_from_outputs()
        status = get_matlab_status()
        if not status["prediction_ready"] and status["charts_generated"] == 0:
            raise MatlabUnavailableError(
                "No trained prediction model or analytical charts were found in the project artifacts folder.",
                status,
            )
        return {
            "status": "reloaded",
            "mode": "pregenerated_reload",
            "synced_charts": synced,
            "message": (
                f"Reloaded pre-generated MATLAB artifacts: "
                f"model_loaded={status['model_loaded']}, charts={status['charts_generated']}/{status['total_charts']}."
            ),
            "matlab_status": status,
        }

    pipeline_script = os.path.join(config.MATLAB_DIR, "run_all_pipeline.m")
    cmd = [
        matlab_exe,
        "-batch",
        f"addpath('{_escape_matlab_str(config.MATLAB_DIR)}'); run('{_escape_matlab_str(pipeline_script)}');",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"MATLAB pipeline failed (exit {proc.returncode}): {proc.stderr or proc.stdout}")

    clear_mat_cache()
    clear_prediction_cache()
    return {"status": "completed", "stdout": proc.stdout, "matlab_status": get_matlab_status()}


def predict_waiting_time_matlab(payload: dict) -> dict:
    """Run waiting-time prediction:
    1) Primary: local MATLAB executable or pre-generated smart_opd_model.mat
    2) Fallback: validated Joblib model bundle (strictly verified preprocessing/features)
    3) Missing/Invalid: raise MatlabUnavailableError -> HTTP 503 (never fake predictions)
    """
    status = get_matlab_status()
    matlab_exe = status["matlab_executable"]

    if not matlab_exe and status["model_loaded"]:
        try:
            res = predict_from_mat_bundle(payload)
            res["is_fallback"] = False
            orig_eng = res.get("engine") or "v7"
            res["engine"] = f"Primary MATLAB .mat ({orig_eng})"
            return res
        except Exception:
            if not status["fallback_model_loaded"]:
                raise MatlabUnavailableError(
                    "Primary MATLAB .mat model could not execute prediction and no validated fallback model is available.",
                    get_sanitized_matlab_status(include_staff_details=False),
                )

    if not matlab_exe:
        if status["fallback_model_loaded"]:
            return predict_single_from_joblib(payload)
        raise MatlabUnavailableError(
            "Prediction model not configured: neither MATLAB/.mat nor a validated Joblib model is available.",
            get_sanitized_matlab_status(include_staff_details=False),
        )

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
        out_json = tf.name

    try:
        m_call = (
            f"addpath('{_escape_matlab_str(config.MATLAB_DIR)}'); "
            f"predict_waiting_time("
            f"'{_escape_matlab_str(payload['department'])}', "
            f"'{_escape_matlab_str(payload['doctor_id'])}', "
            f"'{_escape_matlab_str(payload['appointment_time'])}', "
            f"'{_escape_matlab_str(payload['arrival_time'])}', "
            f"{int(payload['patients_ahead'])}, "
            f"'{_escape_matlab_str(payload['doctor_status'])}', "
            f"{int(payload['doctor_availability'])}, "
            f"{int(payload['emergency_cases'])}, "
            f"{float(payload['expected_consult_mins'])}, "
            f"'{_escape_matlab_str(out_json)}');"
        )
        cmd = [matlab_exe, "-batch", m_call]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if proc.returncode != 0:
            raise RuntimeError(f"MATLAB prediction failed: {proc.stderr or proc.stdout}")

        with open(out_json, "r", encoding="utf-8") as rf:
            return json.load(rf)
    finally:
        if os.path.exists(out_json):
            os.remove(out_json)
