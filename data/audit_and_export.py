"""Export the uploaded OPD Excel workbook to CSV and run a full data quality audit."""

import csv
import datetime as dt
import json
import os
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter

XLSX_PATH = (
    r"C:\Users\Neelam\.gemini\antigravity\brain\c6c6838a-737a-445c-a73e-add2e5e47ce8"
    r"\.user_uploaded\media_1797029208336_81d1fb53.xlsx"
)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_OUT = os.path.join(BASE_DIR, "opd_patient_data.csv")
AUDIT_OUT = os.path.join(BASE_DIR, "data_audit_report.json")

NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def col_to_index(col_ref: str) -> int:
    letters = "".join(ch for ch in col_ref if ch.isalpha())
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1


def excel_serial_to_date(val: float) -> str:
    base = dt.datetime(1899, 12, 30)
    d = base + dt.timedelta(days=float(val))
    return f"{d.month}/{d.day}/{d.year}"


def excel_fraction_to_time(val: float, include_seconds: bool = True) -> str:
    total_seconds = int(round((float(val) % 1.0) * 86400))
    if total_seconds >= 86400:
        total_seconds -= 86400
    h = total_seconds // 3600
    m = (total_seconds % 3600) // 60
    s = total_seconds % 60
    if include_seconds:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{h}:{m:02d}"


def extract_xlsx_rows(xlsx_path: str):
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        shared_strings = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("main:si", NS):
                parts = [t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")]
                shared_strings.append("".join(parts))

        sheet_xml = zf.read("xl/worksheets/sheet1.xml")
        sroot = ET.fromstring(sheet_xml)
        rows = []
        for row_el in sroot.findall(".//main:sheetData/main:row", NS):
            row_vals = {}
            max_col = 0
            for c_el in row_el.findall("main:c", NS):
                ref = c_el.attrib.get("r", "")
                c_idx = col_to_index(ref)
                max_col = max(max_col, c_idx)
                c_type = c_el.attrib.get("t", "")
                v_el = c_el.find("main:v", NS)
                if v_el is None or v_el.text is None:
                    is_el = c_el.find("main:is/main:t", NS)
                    val = is_el.text if is_el is not None else ""
                else:
                    raw = v_el.text
                    if c_type == "s":
                        val = shared_strings[int(raw)]
                    elif c_type in ("str", "b", "e"):
                        val = raw
                    else:
                        val = raw
                row_vals[c_idx] = val
            if row_vals:
                row = [row_vals.get(i, "") for i in range(max_col + 1)]
                rows.append(row)
    return rows


def main():
    raw_rows = extract_xlsx_rows(XLSX_PATH)
    headers = [h.strip() for h in raw_rows[0]]
    data_rows = raw_rows[1:]

    col_idx = {name: i for i, name in enumerate(headers)}
    formatted_rows = []
    for r in data_rows:
        r_copy = list(r)
        # Convert numeric Excel serial date & fractional times to clean readable strings
        vd = r_copy[col_idx["visit_date"]]
        if vd != "" and vd.replace(".", "", 1).isdigit():
            r_copy[col_idx["visit_date"]] = excel_serial_to_date(float(vd))

        for tcol, sec in [("checkin_time", True), ("doctor_entry_time", True), ("exit_time", False)]:
            tv = r_copy[col_idx[tcol]]
            if tv != "":
                try:
                    fval = float(tv)
                    r_copy[col_idx[tcol]] = excel_fraction_to_time(fval, include_seconds=sec)
                except ValueError:
                    pass
        formatted_rows.append(r_copy)

    with open(CSV_OUT, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(formatted_rows)

    # Audit
    missing_counts = {h: 0 for h in headers}
    for r in formatted_rows:
        for i, h in enumerate(headers):
            if i >= len(r) or str(r[i]).strip() == "":
                missing_counts[h] += 1

    patient_ids = [r[col_idx["patient_id"]] for r in formatted_rows]
    dup_ids = len(patient_ids) - len(set(patient_ids))
    dup_full_rows = len(formatted_rows) - len(set(tuple(r) for r in formatted_rows))

    wait_check_matches = 0
    dur_check_matches = 0
    for r in formatted_rows:
        reg = int(float(r[col_idx["registration_delay_mins"]]))
        docw = int(float(r[col_idx["doctor_wait_mins"]]))
        tot = int(float(r[col_idx["total_wait_mins"]]))
        if reg + docw == tot:
            wait_check_matches += 1
        cdur = int(float(r[col_idx["consultation_duration_mins"]]))
        entry_parts = [int(x) for x in r[col_idx["doctor_entry_time"]].split(":")]
        exit_parts = [int(x) for x in r[col_idx["exit_time"]].split(":")]
        entry_min = entry_parts[0] * 60 + entry_parts[1]
        exit_min = exit_parts[0] * 60 + exit_parts[1]
        if exit_min - entry_min == cdur:
            dur_check_matches += 1

    depts = Counter(r[col_idx["department"]] for r in formatted_rows)
    doctors = Counter(r[col_idx["doctor_name"]] for r in formatted_rows)
    shifts = Counter(r[col_idx["Shift"]] for r in formatted_rows)
    dates = [dt.datetime.strptime(r[col_idx["visit_date"]], "%m/%d/%Y") for r in formatted_rows]

    report = {
        "source_file": os.path.basename(XLSX_PATH),
        "csv_exported": CSV_OUT,
        "total_records": len(formatted_rows),
        "total_columns": len(headers),
        "columns": headers,
        "missing_values": missing_counts,
        "duplicate_patient_ids": dup_ids,
        "duplicate_full_rows": dup_full_rows,
        "date_range": {
            "min": min(dates).strftime("%Y-%m-%d"),
            "max": max(dates).strftime("%Y-%m-%d"),
        },
        "waiting_time_formula_verified_count": wait_check_matches,
        "consultation_duration_verified_count": dur_check_matches,
        "departments": dict(depts),
        "doctors": dict(doctors),
        "shifts": dict(shifts),
        "column_mapping_vs_spec": {
            "available_directly": [
                "patient_id -> Patient_ID",
                "visit_date -> Visit_Date",
                "department -> Department",
                "doctor_name -> mapped to Doctor_ID & Doctor_Name",
                "checkin_time -> Check-in time (also serves as Arrival_Time)",
                "doctor_entry_time -> Consultation start time",
                "exit_time -> Consultation end time",
                "consultation_duration_mins -> Consultation_Duration / Service duration",
                "total_wait_mins -> Actual_Waiting_Time (registration_delay_mins + doctor_wait_mins)",
                "Shift -> maps to Session_Number (Morning=1, Afternoon=2, Evening=3)",
            ],
            "missing_in_raw_csv": [
                "Appointment_Time (not recorded; registration_type is Online/Phone/Walk-in)",
                "Patients_Ahead (derivable chronologically per visit_date + doctor/department from checkin_time and exit_time)",
                "Doctor_Status (derivable historically from concurrent consultations at checkin_time; tracked live in SQLite)",
                "Doctor_Availability (tracked live in SQLite doctors table; not in raw CSV)",
                "Emergency_Cases (not recorded in raw CSV; tracked operationally in SQLite and prediction inputs)",
            ],
        },
    }

    with open(AUDIT_OUT, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
