"""OPD Billing, Itemized Invoices, Taxes, Discounts, Offline Payment Recording & Printable Receipts."""

import datetime as dt
import sqlite3
import uuid
from services.auth_service import record_audit_log

VALID_PAYMENT_STATUSES = ("Pending", "Partially Paid", "Paid", "Refunded")
VALID_PAYMENT_METHODS = ("Cash", "Card", "UPI", "Insurance", "Corporate")
VALID_FEE_CATEGORIES = ("Consultation", "Follow-up", "Treatment", "Laboratory", "Pharmacy", "Service")


def ensure_billing_tables(conn: sqlite3.Connection):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_number TEXT NOT NULL UNIQUE,
            patient_id TEXT NOT NULL,
            patient_name TEXT NOT NULL,
            department TEXT,
            subtotal REAL NOT NULL DEFAULT 0,
            tax_rate REAL NOT NULL DEFAULT 5.0,
            tax_amount REAL NOT NULL DEFAULT 0,
            discount_amount REAL NOT NULL DEFAULT 0,
            discount_reason TEXT,
            discount_authorized_by TEXT,
            total_amount REAL NOT NULL DEFAULT 0,
            amount_paid REAL NOT NULL DEFAULT 0,
            balance_due REAL NOT NULL DEFAULT 0,
            payment_method TEXT DEFAULT 'Cash',
            payment_status TEXT NOT NULL DEFAULT 'Pending' CHECK (payment_status IN ('Pending', 'Partially Paid', 'Paid', 'Refunded')),
            receipt_number TEXT,
            created_by_uid TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS invoice_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            category TEXT NOT NULL DEFAULT 'Consultation',
            description TEXT NOT NULL,
            quantity REAL NOT NULL DEFAULT 1,
            unit_price REAL NOT NULL DEFAULT 0,
            line_total REAL NOT NULL DEFAULT 0,
            FOREIGN KEY (invoice_id) REFERENCES invoices(id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS payment_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            receipt_number TEXT NOT NULL UNIQUE,
            amount REAL NOT NULL,
            transaction_type TEXT NOT NULL DEFAULT 'Payment' CHECK (transaction_type IN ('Payment', 'Refund')),
            payment_method TEXT NOT NULL DEFAULT 'Cash',
            reference_note TEXT,
            recorded_by_uid TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (invoice_id) REFERENCES invoices(id)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_inv_patient ON invoices(patient_id, payment_status)")
    conn.commit()


def gather_chargeable_items_for_patient(conn: sqlite3.Connection, patient_id: str) -> dict:
    """Collect suggested Consultation, Treatment, Lab & Pharmacy items from the patient's live OPD records."""
    pat = conn.execute("SELECT * FROM patients WHERE UPPER(patient_id) = UPPER(?)", (patient_id.strip(),)).fetchone()
    if not pat:
        return None
    pid = pat["patient_id"]
    items = [{"category": "Consultation", "description": f"OPD Specialist Consultation ({pat['department']} - {pat['doctor_name']})", "quantity": 1, "unit_price": 500.0}]

    # Latest visits / treatments
    visits = conn.execute(
        "SELECT DISTINCT treatment_id, treatment_name FROM opd_visits WHERE patient_id = ? AND treatment_name IS NOT NULL AND treatment_name != '' ORDER BY id DESC LIMIT 5",
        (pid,),
    ).fetchall()
    for v in visits:
        items.append({
            "category": "Treatment",
            "description": f"[{v['treatment_id'] or 'OPD'}] {v['treatment_name']}",
            "quantity": 1,
            "unit_price": 350.0,
        })

    # Laboratory charges if lab_requests exists
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lab_requests'").fetchone():
        labs = conn.execute(
            "SELECT request_ref, test_name, test_fee FROM lab_requests WHERE patient_id = ? AND status != 'Cancelled'",
            (pid,),
        ).fetchall()
        for lb in labs:
            items.append({
                "category": "Laboratory",
                "description": f"Lab Test [{lb['request_ref']}]: {lb['test_name']}",
                "quantity": 1,
                "unit_price": float(lb["test_fee"] or 450.0),
            })

    # Pharmacy charges if medicine_transactions exists
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='medicine_transactions'").fetchone():
        meds = conn.execute(
            """
            SELECT mt.medicine_id, m.medicine_name, ABS(mt.qty_change) AS qty, mt.unit_price
            FROM medicine_transactions mt
            JOIN medicines m ON m.medicine_id = mt.medicine_id
            WHERE mt.patient_id = ? AND mt.tx_type = 'Dispense'
            """,
            (pid,),
        ).fetchall()
        for md in meds:
            items.append({
                "category": "Pharmacy",
                "description": f"Pharmacy [{md['medicine_id']}]: {md['medicine_name']}",
                "quantity": int(md["qty"] or 1),
                "unit_price": float(md["unit_price"] or 0.0),
            })

    return {"patient": dict(pat), "suggested_items": items}


def create_invoice(conn: sqlite3.Connection, data: dict, actor_uid: str, actor_role: str):
    pid = (data.get("patient_id") or "").strip()
    if not pid:
        return None, ("patient_id is required.", 400)
    pat = conn.execute("SELECT * FROM patients WHERE UPPER(patient_id) = UPPER(?)", (pid,)).fetchone()
    if not pat:
        return None, (f"Patient '{pid}' not found.", 404)
    pid = pat["patient_id"]

    raw_items = data.get("items") or []
    if not isinstance(raw_items, list) or not raw_items:
        return None, ("At least one billing line item is required.", 400)

    clean_items = []
    subtotal = 0.0
    for it in raw_items:
        desc = (it.get("description") or "").strip()
        if not desc:
            continue
        cat = (it.get("category") or "Consultation").strip()
        if cat not in VALID_FEE_CATEGORIES:
            cat = "Service"
        qty = max(1.0, float(it.get("quantity") or 1))
        price = max(0.0, float(it.get("unit_price") or 0))
        line_total = round(qty * price, 2)
        subtotal += line_total
        clean_items.append((cat, desc, qty, price, line_total))

    if not clean_items:
        return None, ("No valid billing line items supplied.", 400)

    subtotal = round(subtotal, 2)
    tax_rate = max(0.0, float(data.get("tax_rate", 5.0)))
    tax_amount = round(subtotal * (tax_rate / 100.0), 2)
    discount = max(0.0, float(data.get("discount_amount") or 0.0))
    if discount > 0 and actor_role not in ("admin", "doctor", "receptionist"):
        return None, ("Unauthorized discount application.", 403)
    if discount > (subtotal + tax_amount):
        discount = subtotal + tax_amount

    total_amount = round(max(0.0, subtotal + tax_amount - discount), 2)
    pay_method = (data.get("payment_method") or "Cash").strip()
    if pay_method not in VALID_PAYMENT_METHODS:
        pay_method = "Cash"

    paid_now = max(0.0, float(data.get("amount_paid_now") or 0.0))
    if paid_now > total_amount:
        paid_now = total_amount
    balance = round(max(0.0, total_amount - paid_now), 2)

    if paid_now <= 0:
        p_status = "Pending"
    elif balance == 0:
        p_status = "Paid"
    else:
        p_status = "Partially Paid"

    inv_num = f"INV-{dt.datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:5].upper()}"
    rec_num = f"RCPT-{dt.datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:5].upper()}" if paid_now > 0 else None

    cur = conn.execute(
        """
        INSERT INTO invoices (
            invoice_number, patient_id, patient_name, department,
            subtotal, tax_rate, tax_amount, discount_amount, discount_reason,
            discount_authorized_by, total_amount, amount_paid, balance_due,
            payment_method, payment_status, receipt_number, created_by_uid
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            inv_num, pid, pat["patient_name"], pat["department"],
            subtotal, tax_rate, tax_amount, discount, (data.get("discount_reason") or "").strip() or None,
            actor_uid if discount > 0 else None, total_amount, paid_now, balance,
            pay_method, p_status, rec_num, actor_uid,
        ),
    )
    inv_id = cur.lastrowid

    for cat, desc, qty, price, line_total in clean_items:
        conn.execute(
            "INSERT INTO invoice_items (invoice_id, category, description, quantity, unit_price, line_total) VALUES (?, ?, ?, ?, ?, ?)",
            (inv_id, cat, desc, qty, price, line_total),
        )

    if paid_now > 0 and rec_num:
        conn.execute(
            """
            INSERT INTO payment_transactions (invoice_id, receipt_number, amount, transaction_type, payment_method, reference_note, recorded_by_uid)
            VALUES (?, ?, ?, 'Payment', ?, 'Initial invoice payment', ?)
            """,
            (inv_id, rec_num, paid_now, pay_method, actor_uid),
        )

    record_audit_log(
        conn, actor_uid, actor_role, "CREATE_INVOICE", "invoices", inv_num,
        f"patient={pid}, total={total_amount}, status={p_status}",
    )
    conn.commit()
    return get_invoice_detail(conn, inv_id), None


def record_invoice_payment(conn: sqlite3.Connection, invoice_id: int, amount: float, payment_method: str, tx_type: str, note: str, actor_uid: str, actor_role: str):
    inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if not inv:
        return None, ("Invoice not found.", 404)

    tx_type = "Refund" if (tx_type or "").strip().lower() == "refund" else "Payment"
    if tx_type == "Refund" and actor_role not in ("admin", "receptionist"):
        return None, ("Only Admin or Receptionist can authorize refunds.", 403)

    amt = round(float(amount or 0), 2)
    if amt <= 0:
        return None, ("Payment/Refund amount must be greater than zero.", 400)

    pay_method = (payment_method or inv["payment_method"] or "Cash").strip()
    if pay_method not in VALID_PAYMENT_METHODS:
        pay_method = "Cash"

    cur_paid = float(inv["amount_paid"] or 0)
    total = float(inv["total_amount"] or 0)

    if tx_type == "Refund":
        if amt > cur_paid:
            return None, (f"Cannot refund more than amount paid ({cur_paid}).", 400)
        new_paid = round(cur_paid - amt, 2)
        new_balance = round(max(0.0, total - new_paid), 2)
        new_status = "Refunded" if new_paid == 0 else "Partially Paid"
    else:
        if cur_paid + amt > total + 0.01:
            amt = round(max(0.0, total - cur_paid), 2)
            if amt <= 0:
                return None, ("Invoice is already fully paid.", 400)
        new_paid = round(cur_paid + amt, 2)
        new_balance = round(max(0.0, total - new_paid), 2)
        new_status = "Paid" if new_balance == 0 else "Partially Paid"

    rec_num = f"RCPT-{dt.datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:5].upper()}"
    conn.execute(
        """
        INSERT INTO payment_transactions (invoice_id, receipt_number, amount, transaction_type, payment_method, reference_note, recorded_by_uid)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (invoice_id, rec_num, amt, tx_type, pay_method, (note or "").strip() or None, actor_uid),
    )
    conn.execute(
        """
        UPDATE invoices
        SET amount_paid = ?, balance_due = ?, payment_status = ?, payment_method = ?,
            receipt_number = ?, updated_at = datetime('now')
        WHERE id = ?
        """,
        (new_paid, new_balance, new_status, pay_method, rec_num, invoice_id),
    )
    record_audit_log(
        conn, actor_uid, actor_role, f"INVOICE_{tx_type.upper()}", "invoices", inv["invoice_number"],
        f"amount={amt}, method={pay_method}, status={new_status}",
    )
    conn.commit()
    return get_invoice_detail(conn, invoice_id), None


def get_invoice_detail(conn: sqlite3.Connection, invoice_id: int) -> dict:
    inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if not inv:
        return None
    d = dict(inv)
    d["items"] = [dict(r) for r in conn.execute("SELECT * FROM invoice_items WHERE invoice_id = ? ORDER BY id ASC", (invoice_id,)).fetchall()]
    d["transactions"] = [dict(r) for r in conn.execute("SELECT * FROM payment_transactions WHERE invoice_id = ? ORDER BY id DESC", (invoice_id,)).fetchall()]
    return d


def list_invoices(conn: sqlite3.Connection, actor_uid: str, actor_role: str, status_filter: str = "", q: str = "") -> dict:
    where = []
    params = []
    if actor_role == "patient":
        where.append("patient_id = ?")
        params.append(actor_uid)
    if status_filter and status_filter in VALID_PAYMENT_STATUSES:
        where.append("payment_status = ?")
        params.append(status_filter)
    if q.strip():
        like = f"%{q.strip()}%"
        where.append("(invoice_number LIKE ? OR patient_id LIKE ? OR patient_name LIKE ? OR COALESCE(receipt_number,'') LIKE ?)")
        params.extend([like, like, like, like])

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM invoices {where_sql} ORDER BY id DESC LIMIT 100",
        params,
    ).fetchall()]

    totals = conn.execute(
        f"""
        SELECT COUNT(*) AS count,
               ROUND(COALESCE(SUM(total_amount), 0), 2) AS billed_total,
               ROUND(COALESCE(SUM(amount_paid), 0), 2) AS collected_total,
               ROUND(COALESCE(SUM(balance_due), 0), 2) AS pending_total
        FROM invoices {where_sql}
        """,
        params,
    ).fetchone()
    return {"invoices": rows, "summary": dict(totals) if totals else {"count": 0, "billed_total": 0, "collected_total": 0, "pending_total": 0}}
