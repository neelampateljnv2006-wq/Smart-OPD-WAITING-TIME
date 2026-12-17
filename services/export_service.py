"""Export current SQLite OPD records as CSV or Excel (.xlsx) matching the OPD dataset columns."""

import csv
import datetime as dt
import io
import sqlite3
import zipfile
from xml.sax.saxutils import escape

OPD_EXPORT_COLUMNS = [
    "patient_id",
    "visit_date",
    "day_of_week",
    "department",
    "doctor_name",
    "registration_type",
    "payment_type",
    "checkin_time",
    "doctor_entry_time",
    "exit_time",
    "registration_delay_mins",
    "doctor_wait_mins",
    "total_wait_mins",
    "consultation_duration_mins",
    "is_peak_hour",
    "patient_satisfied",
    "Shift",
    "Wait_Flag",
    "Bottleneck_Source",
    "Wait_Bucket",
]


def _format_export_date(iso_date: str) -> str:
    try:
        d = dt.datetime.strptime(iso_date.strip(), "%Y-%m-%d")
        return f"{d.month}/{d.day}/{d.year}"
    except Exception:
        return iso_date or ""


def fetch_opd_export_rows(conn: sqlite3.Connection) -> list:
    rows = conn.execute(
        """
        SELECT patient_id, visit_date, day_of_week, department, doctor_name,
               registration_type, payment_type, checkin_time, doctor_entry_time, exit_time,
               registration_delay_mins, doctor_wait_mins, total_wait_mins,
               consultation_duration_mins, is_peak_hour, patient_satisfied,
               shift, wait_flag, bottleneck_source, wait_bucket
        FROM opd_visits
        ORDER BY id ASC
        """
    ).fetchall()

    out = []
    for r in rows:
        out.append([
            r["patient_id"],
            _format_export_date(r["visit_date"]),
            r["day_of_week"],
            r["department"],
            r["doctor_name"],
            r["registration_type"],
            r["payment_type"],
            r["checkin_time"] or "",
            r["doctor_entry_time"] or "",
            r["exit_time"] or "",
            r["registration_delay_mins"] if r["registration_delay_mins"] is not None else 0,
            r["doctor_wait_mins"] if r["doctor_wait_mins"] is not None else 0,
            r["total_wait_mins"] if r["total_wait_mins"] is not None else "",
            r["consultation_duration_mins"] if r["consultation_duration_mins"] is not None else "",
            r["is_peak_hour"] or "No",
            r["patient_satisfied"] or "",
            r["shift"] or "",
            r["wait_flag"] or "Normal",
            r["bottleneck_source"] or "",
            r["wait_bucket"] or "",
        ])
    return out


def build_opd_csv_bytes(conn: sqlite3.Connection) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(OPD_EXPORT_COLUMNS)
    writer.writerows(fetch_opd_export_rows(conn))
    return buf.getvalue().encode("utf-8")


def _col_letter(idx_zero_based: int) -> str:
    res = ""
    n = idx_zero_based + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def build_opd_xlsx_bytes(conn: sqlite3.Connection) -> bytes:
    """Create a valid minimal .xlsx workbook with sheet name 'opd_patient_data'."""
    all_rows = [OPD_EXPORT_COLUMNS] + fetch_opd_export_rows(conn)

    row_xml_parts = []
    for r_idx, row in enumerate(all_rows, start=1):
        cells = []
        for c_idx, val in enumerate(row):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if r_idx > 1 and isinstance(val, (int, float)):
                cells.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                text = escape(str(val))
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')
        row_xml_parts.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml_parts)}</sheetData>'
        '</worksheet>'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )

    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )

    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '</Relationships>'
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="opd_patient_data" sheetId="1" r:id="rId1"/></sheets>'
        '</workbook>'
    )

    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return bio.getvalue()
