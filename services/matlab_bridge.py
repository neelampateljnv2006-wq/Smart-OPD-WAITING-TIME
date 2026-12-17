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
    os.makedirs(config.STATIC_CHARTS_DIR, exist_ok=True)
    os.makedirs(config.MATLAB_OUTPUTS_DIR, exist_ok=True)
    synced = 0
    for fname, _ in config.CHART_FILES:
        src_out = os.path.join(config.MATLAB_OUTPUTS_DIR, fname)
        dst_static = os.path.join(config.STATIC_CHARTS_DIR, fname)
        if os.path.isfile(src_out):
            if (not os.path.isfile(dst_static)) or (os.path.getmtime(src_out) > os.path.getmtime(dst_static)):
                shutil.copy2(src_out, dst_static)
                synced += 1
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
    elif model_exists and mat_bundle is not None:
        mode = "pregenerated_mat"
    elif ready_count > 0:
        mode = "pregenerated_charts_only"
    else:
        mode = "unavailable"

    return {
        "matlab_installed": matlab_exe is not None,
        "matlab_executable": matlab_exe,
        "execution_mode": mode,
        "model_trained": model_exists,
        "model_loaded": mat_bundle is not None,
        "model_load_error": mat_load_error,
        "model_format": mat_bundle["format"] if mat_bundle else None,
        "best_model_name": mat_bundle["bestModelName"] if mat_bundle else (metrics.get("bestModelName") if metrics else None),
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
        "model_trained": full["model_trained"],
        "model_loaded": full["model_loaded"],
        "best_model_name": full["best_model_name"],
        "charts_generated": full["charts_generated"],
        "total_charts": full["total_charts"],
    }


def _escape_matlab_str(val: str) -> str:
    return str(val).replace("'", "''")


def run_matlab_pipeline() -> dict:
    """Execute run_all_pipeline.m if local MATLAB exists, else reload pre-generated .mat & PNG files."""
    matlab_exe = find_matlab_executable()
    if not matlab_exe:
        clear_mat_cache()
        synced = sync_charts_from_outputs()
        status = get_matlab_status()
        if not status["model_trained"] and status["charts_generated"] == 0:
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
    return {"status": "completed", "stdout": proc.stdout, "matlab_status": get_matlab_status()}


def predict_waiting_time_matlab(payload: dict) -> dict:
    """Run prediction using local MATLAB if installed, otherwise pre-generated smart_opd_model.mat."""
    status = get_matlab_status()
    matlab_exe = status["matlab_executable"]

    if not status["model_trained"]:
        raise MatlabUnavailableError(
            "Wait time prediction model is not yet loaded. Please upload smart_opd_model.mat and reload outputs from the Doctor Analytics portal.",
            get_sanitized_matlab_status(include_staff_details=False),
        )

    if not matlab_exe:
        return predict_from_mat_bundle(payload)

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
