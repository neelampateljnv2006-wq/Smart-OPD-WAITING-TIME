"""Pharmacy Inventory, Stock Purchases, Low-Stock/Expiry Alerts & Prescription-Authorized Dispensing."""

import datetime as dt
import re
import sqlite3
from db.database import DB_INTEGRITY_ERRORS
from services.auth_service import record_audit_log

SEED_MEDICINES = [
    ("MED-001", "Paracetamol 500mg", "Acetaminophen", "Cipla Care", "B-PCM-2601", "2027-08-30", 240, 30, 12.0, "MedLine Distributors", "+91-20-3300-1101"),
    ("MED-002", "Amoxicillin 500mg", "Amoxicillin Trihydrate", "Sun Pharma", "B-AMX-2604", "2027-06-15", 140, 25, 45.0, "MedLine Distributors", "+91-20-3300-1101"),
    ("MED-003", "Amlodipine 5mg", "Amlodipine Besylate", "Lupin Health", "B-AML-2602", "2027-10-20", 160, 25, 32.0, "Apollo Wholesale Pharma", "+91-20-3300-2202"),
    ("MED-004", "Metformin 500mg", "Metformin HCl", "USV Clinical", "B-MET-2605", "2027-09-12", 190, 30, 28.0, "Apollo Wholesale Pharma", "+91-20-3300-2202"),
    ("MED-005", "Cetirizine 10mg", "Cetirizine HCl", "Dr. Reddy's", "B-CET-2603", "2027-05-01", 18, 25, 18.0, "Apex Medical Supply", "+91-20-3300-3303"),
    ("MED-006", "Azithromycin 500mg", "Azithromycin", "Alkem Labs", "B-AZI-2609", "2027-07-18", 95, 20, 68.0, "Apex Medical Supply", "+91-20-3300-3303"),
    ("MED-007", "Ibuprofen 400mg", "Ibuprofen", "Abbott Health", "B-IBU-2607", "2027-04-22", 120, 25, 22.0, "MedLine Distributors", "+91-20-3300-1101"),
    ("MED-008", "Omeprazole 20mg", "Omeprazole", "Zydus Wellness", "B-OMP-2611", "2027-11-30", 150, 25, 35.0, "Apollo Wholesale Pharma", "+91-20-3300-2202"),
]


def ensure_pharmacy_tables(conn: sqlite3.Connection):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS medicines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            medicine_id TEXT NOT NULL UNIQUE,
            medicine_name TEXT NOT NULL,
            generic_name TEXT,
            manufacturer TEXT,
            batch_number TEXT NOT NULL,
            expiry_date TEXT NOT NULL,
            available_stock INTEGER NOT NULL DEFAULT 0,
            reorder_level INTEGER NOT NULL DEFAULT 25,
            unit_price REAL NOT NULL DEFAULT 0,
            supplier_name TEXT,
            supplier_contact TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS medicine_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            medicine_id TEXT NOT NULL,
            tx_type TEXT NOT NULL CHECK (tx_type IN ('Purchase', 'Dispense', 'Adjustment')),
            qty_change INTEGER NOT NULL,
            unit_price REAL NOT NULL DEFAULT 0,
            total_price REAL NOT NULL DEFAULT 0,
            patient_id TEXT,
            prescription_id INTEGER,
            prescription_ref TEXT,
            batch_number TEXT,
            performed_by_uid TEXT NOT NULL,
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (medicine_id) REFERENCES medicines(medicine_id)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_med_name ON medicines(medicine_name, generic_name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_med_tx_pat ON medicine_transactions(patient_id, tx_type)")

    for row in SEED_MEDICINES:
        conn.execute(
            """
            INSERT OR IGNORE INTO medicines (
                medicine_id, medicine_name, generic_name, manufacturer, batch_number,
                expiry_date, available_stock, reorder_level, unit_price, supplier_name, supplier_contact
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            row,
        )
    conn.commit()


def _next_medicine_id(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT medicine_id FROM medicines WHERE medicine_id LIKE 'MED-%'").fetchall()
    max_num = 8
    for r in rows:
        m = re.match(r"^MED-(\d+)$", r["medicine_id"])
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"MED-{max_num + 1:03d}"


def get_pharmacy_overview(conn: sqlite3.Connection, q: str = "") -> dict:
    where = ""
    params = []
    if q.strip():
        like = f"%{q.strip()}%"
        where = "WHERE (medicine_id LIKE ? OR medicine_name LIKE ? OR COALESCE(generic_name,'') LIKE ? OR batch_number LIKE ?)"
        params = [like, like, like, like]

    medicines = [dict(r) for r in conn.execute(f"SELECT * FROM medicines {where} ORDER BY medicine_id ASC", params).fetchall()]
    today = dt.date.today()
    warn_cutoff = (today + dt.timedelta(days=60)).strftime("%Y-%m-%d")
    today_str = today.strftime("%Y-%m-%d")

    low_stock = [m for m in medicines if int(m["available_stock"]) <= int(m["reorder_level"])]
    expiry_alerts = [m for m in medicines if (m["expiry_date"] or "") <= warn_cutoff]
    for m in medicines:
        m["is_low_stock"] = int(m["available_stock"]) <= int(m["reorder_level"])
        m["is_expired"] = (m["expiry_date"] or "") < today_str
        m["is_expiring_soon"] = (not m["is_expired"]) and ((m["expiry_date"] or "") <= warn_cutoff)

    pending_rx = []
    rx_rows = conn.execute(
        """
        SELECT rx.*, p.patient_name
        FROM prescriptions rx
        LEFT JOIN patients p ON p.patient_id = rx.patient_id
        WHERE rx.status IN ('Approved', 'Partially Dispensed')
        ORDER BY rx.id DESC LIMIT 40
        """
    ).fetchall()
    for rx in rx_rows:
        rd = dict(rx)
        rd["items"] = [dict(it) for it in conn.execute("SELECT * FROM prescription_items WHERE prescription_id = ?", (rx["id"],)).fetchall()]
        pending_rx.append(rd)

    transactions = [dict(r) for r in conn.execute(
        """
        SELECT mt.*, m.medicine_name
        FROM medicine_transactions mt
        LEFT JOIN medicines m ON m.medicine_id = mt.medicine_id
        ORDER BY mt.id DESC LIMIT 40
        """
    ).fetchall()]

    return {
        "medicines": medicines,
        "low_stock_alerts": low_stock,
        "expiry_alerts": expiry_alerts,
        "pending_prescriptions": pending_rx,
        "transactions": transactions,
        "summary": {
            "total_medicines": len(medicines),
            "low_stock_count": len(low_stock),
            "expiry_alert_count": len(expiry_alerts),
            "pending_rx_count": len(pending_rx),
        },
    }


def add_or_update_medicine(conn: sqlite3.Connection, data: dict, actor_uid: str, actor_role: str, medicine_id: str = None):
    mname = (data.get("medicine_name") or "").strip()
    batch = (data.get("batch_number") or "").strip()
    expiry = (data.get("expiry_date") or "").strip()
    if not medicine_id and (not mname or not batch or not expiry):
        return None, ("Medicine name, batch number, and expiry date are required.", 400)

    if medicine_id:
        existing = conn.execute("SELECT * FROM medicines WHERE medicine_id = ?", (medicine_id,)).fetchone()
        if not existing:
            return None, ("Medicine not found.", 404)
        conn.execute(
            """
            UPDATE medicines
            SET medicine_name = ?, generic_name = ?, manufacturer = ?, batch_number = ?,
                expiry_date = ?, available_stock = ?, reorder_level = ?, unit_price = ?,
                supplier_name = ?, supplier_contact = ?, updated_at = datetime('now')
            WHERE medicine_id = ?
            """,
            (
                mname or existing["medicine_name"],
                (data.get("generic_name") if "generic_name" in data else existing["generic_name"]),
                (data.get("manufacturer") if "manufacturer" in data else existing["manufacturer"]),
                batch or existing["batch_number"],
                expiry or existing["expiry_date"],
                int(data.get("available_stock", existing["available_stock"])),
                int(data.get("reorder_level", existing["reorder_level"])),
                float(data.get("unit_price", existing["unit_price"])),
                (data.get("supplier_name") if "supplier_name" in data else existing["supplier_name"]),
                (data.get("supplier_contact") if "supplier_contact" in data else existing["supplier_contact"]),
                medicine_id,
            ),
        )
        record_audit_log(conn, actor_uid, actor_role, "UPDATE_MEDICINE", "medicines", medicine_id, mname or existing["medicine_name"])
        conn.commit()
        return dict(conn.execute("SELECT * FROM medicines WHERE medicine_id = ?", (medicine_id,)).fetchone()), None

    mid = (data.get("medicine_id") or "").strip() or _next_medicine_id(conn)
    stock = max(0, int(data.get("available_stock") or 0))
    unit_price = max(0.0, float(data.get("unit_price") or 0.0))
    reorder = max(1, int(data.get("reorder_level") or 25))
    try:
        conn.execute(
            """
            INSERT INTO medicines (
                medicine_id, medicine_name, generic_name, manufacturer, batch_number, expiry_date,
                available_stock, reorder_level, unit_price, supplier_name, supplier_contact
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mid, mname, (data.get("generic_name") or "").strip() or None,
                (data.get("manufacturer") or "").strip() or None, batch, expiry,
                stock, reorder, unit_price,
                (data.get("supplier_name") or "").strip() or None,
                (data.get("supplier_contact") or "").strip() or None,
            ),
        )
        if stock > 0:
            conn.execute(
                """
                INSERT INTO medicine_transactions (medicine_id, tx_type, qty_change, unit_price, total_price, batch_number, performed_by_uid, notes)
                VALUES (?, 'Purchase', ?, ?, ?, ?, ?, 'Initial stock receipt')
                """,
                (mid, stock, unit_price, round(stock * unit_price, 2), batch, actor_uid),
            )
        record_audit_log(conn, actor_uid, actor_role, "ADD_MEDICINE", "medicines", mid, f"{mname} stock={stock}")
        conn.commit()
    except DB_INTEGRITY_ERRORS as exc:
        return None, (f"Medicine ID already exists: {exc}", 409)
    return dict(conn.execute("SELECT * FROM medicines WHERE medicine_id = ?", (mid,)).fetchone()), None


def record_stock_purchase(conn: sqlite3.Connection, medicine_id: str, qty: int, batch_number: str, expiry_date: str, supplier_note: str, actor_uid: str, actor_role: str):
    med = conn.execute("SELECT * FROM medicines WHERE medicine_id = ?", (medicine_id,)).fetchone()
    if not med:
        return None, ("Medicine not found.", 404)
    add_qty = int(qty or 0)
    if add_qty <= 0:
        return None, ("Purchase quantity must be greater than zero.", 400)

    new_stock = int(med["available_stock"]) + add_qty
    new_batch = (batch_number or "").strip() or med["batch_number"]
    new_expiry = (expiry_date or "").strip() or med["expiry_date"]
    conn.execute(
        """
        UPDATE medicines
        SET available_stock = ?, batch_number = ?, expiry_date = ?, updated_at = datetime('now')
        WHERE medicine_id = ?
        """,
        (new_stock, new_batch, new_expiry, medicine_id),
    )
    conn.execute(
        """
        INSERT INTO medicine_transactions (
            medicine_id, tx_type, qty_change, unit_price, total_price, batch_number, performed_by_uid, notes
        ) VALUES (?, 'Purchase', ?, ?, ?, ?, ?, ?)
        """,
        (medicine_id, add_qty, med["unit_price"], round(add_qty * float(med["unit_price"]), 2), new_batch, actor_uid, supplier_note or "Stock purchase"),
    )
    record_audit_log(conn, actor_uid, actor_role, "PURCHASE_MEDICINE_STOCK", "medicines", medicine_id, f"+{add_qty} batch={new_batch}")
    conn.commit()
    return dict(conn.execute("SELECT * FROM medicines WHERE medicine_id = ?", (medicine_id,)).fetchone()), None


def dispense_against_prescription(conn: sqlite3.Connection, data: dict, actor_uid: str, actor_role: str):
    """Strictly dispense medicine ONLY against a doctor-approved prescription with non-expired sufficient stock."""
    rx_ref = (data.get("prescription_ref") or "").strip()
    rx_id = data.get("prescription_id")
    medicine_id = (data.get("medicine_id") or "").strip()
    qty = int(data.get("quantity") or 0)

    if (not rx_ref and not rx_id) or not medicine_id or qty <= 0:
        return None, ("Approved Prescription reference, Medicine ID, and positive quantity are required.", 400)

    if rx_id:
        rx = conn.execute("SELECT * FROM prescriptions WHERE id = ?", (int(rx_id),)).fetchone()
    else:
        rx = conn.execute("SELECT * FROM prescriptions WHERE UPPER(prescription_ref) = UPPER(?)", (rx_ref,)).fetchone()

    if not rx:
        return None, ("Prescription authorization missing or not found. Dispensing without an approved doctor prescription is blocked.", 403)
    if rx["status"] not in ("Approved", "Partially Dispensed"):
        return None, (f"Prescription {rx['prescription_ref']} cannot be dispensed because its status is '{rx['status']}'.", 400)

    med = conn.execute("SELECT * FROM medicines WHERE medicine_id = ?", (medicine_id,)).fetchone()
    if not med:
        return None, ("Medicine not found in pharmacy inventory.", 404)

    today_str = dt.date.today().strftime("%Y-%m-%d")
    if (med["expiry_date"] or "") < today_str:
        return None, (f"Blocked: Batch {med['batch_number']} of {med['medicine_name']} expired on {med['expiry_date']}.", 400)
    if int(med["available_stock"]) < qty:
        return None, (f"Insufficient stock for {med['medicine_name']} (available: {med['available_stock']}, requested: {qty}).", 409)

    new_stock = int(med["available_stock"]) - qty
    conn.execute(
        "UPDATE medicines SET available_stock = ?, updated_at = datetime('now') WHERE medicine_id = ?",
        (new_stock, medicine_id),
    )
    conn.execute(
        """
        INSERT INTO medicine_transactions (
            medicine_id, tx_type, qty_change, unit_price, total_price, patient_id,
            prescription_id, prescription_ref, batch_number, performed_by_uid, notes
        ) VALUES (?, 'Dispense', ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            medicine_id, -qty, med["unit_price"], round(qty * float(med["unit_price"]), 2),
            rx["patient_id"], rx["id"], rx["prescription_ref"], med["batch_number"], actor_uid,
            (data.get("notes") or f"Dispensed for {rx['prescription_ref']}").strip(),
        ),
    )

    # Mark matching prescription item as dispensed & update Rx status
    rx_items = conn.execute("SELECT * FROM prescription_items WHERE prescription_id = ?", (rx["id"],)).fetchall()
    for it in rx_items:
        if it["medicine_id"] == medicine_id or med["medicine_name"].lower().split()[0] in (it["medicine_name"] or "").lower():
            conn.execute(
                "UPDATE prescription_items SET dispensed_qty = dispensed_qty + ?, medicine_id = COALESCE(medicine_id, ?) WHERE id = ?",
                (qty, medicine_id, it["id"]),
            )
    conn.execute("UPDATE prescriptions SET status = 'Dispensed' WHERE id = ?", (rx["id"],))

    record_audit_log(
        conn, actor_uid, actor_role, "DISPENSE_MEDICINE", "prescriptions", rx["prescription_ref"],
        f"patient={rx['patient_id']}, med={medicine_id}, qty={qty}",
    )
    conn.commit()
    return {
        "prescription_ref": rx["prescription_ref"],
        "patient_id": rx["patient_id"],
        "medicine_id": medicine_id,
        "medicine_name": med["medicine_name"],
        "dispensed_qty": qty,
        "remaining_stock": new_stock,
        "total_charge": round(qty * float(med["unit_price"]), 2),
    }, None
