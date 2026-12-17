"""Test stand-in for the MATLAB worker (NOT MATLAB): lets you check the live link without MATLAB.

    python tools/fake_matlab_worker.py            # answers every 2 s with a simple formula

Answers are labelled "Simulation (live)" on the website so they can never be mistaken for the real model.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.environ.get("SMART_OPD_URL", "http://127.0.0.1:5000").rstrip("/")
POLL_SECS = 2


def read_key() -> str:
    key = os.environ.get("SMART_OPD_MATLAB_KEY", "").strip()
    if key:
        return key
    with open(os.path.join(ROOT, "instance", "matlab_worker_key.txt"), encoding="utf-8") as fh:
        return fh.read().strip()


def call(path: str, key: str, body=None):
    req = urllib.request.Request(
        SERVER + path, data=None if body is None else json.dumps(body).encode(),
        headers={"X-Worker-Key": key, "Content-Type": "application/json"}, method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode())


def estimate(p: dict) -> dict:
    wait = max(5.0, 6 + 4.5 * p["patients_ahead"] + 12 * p["emergency_cases"] + (25 if not p["doctor_availability"] else 0))
    h, m = divmod(int(round(wait)), 60)
    arr_h, arr_m = (int(x) for x in p["arrival_time"].split(":"))
    start = (arr_h * 60 + arr_m + int(round(wait))) % 1440
    return {
        "predicted_wait_mins": round(wait, 1), "base_model_wait_mins": round(wait, 1),
        "formatted_duration": f"{h} hr {m} min", "expected_consultation_start_time": f"{start // 60:02d}:{start % 60:02d}",
        "wait_category": "Low" if wait < 30 else ("Moderate" if wait < 60 else "High"),
        "model_used": "Simple formula (test only)", "engine": "Simulation",
        "disclaimer": "Simulated answer from tools/fake_matlab_worker.py - not the MATLAB model.",
    }


def main() -> None:
    key = read_key()
    print(f"Simulated worker polling {SERVER} every {POLL_SECS}s (Ctrl+C to stop)")
    while True:
        try:
            for item in call("/api/live-matlab/next?limit=5&host=fake-worker&ver=test", key)["requests"]:
                call("/api/live-matlab/result", key, {"id": item["id"], "ok": True, "result": estimate(item["payload"])})
                print(f"answered #{item['id']}")
        except (urllib.error.URLError, OSError) as exc:
            print(f"cannot reach website: {exc}")
        time.sleep(POLL_SECS)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
