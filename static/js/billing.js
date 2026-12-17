/* OPD Billing & Payments Logic */

document.addEventListener("DOMContentLoaded", async () => {
    if (document.getElementById("inv-items-list")) {
        addBillingLineRow("Consultation", "OPD Specialist Consultation", 1, 500);
    }
    const autoBtn = document.getElementById("bill-autofetch-btn");
    if (autoBtn) autoBtn.addEventListener("click", handleAutofetchCharges);
    const addRowBtn = document.getElementById("add-bill-row-btn");
    if (addRowBtn) addRowBtn.addEventListener("click", () => addBillingLineRow("Service", "", 1, 0));

    const bForm = document.getElementById("billing-form");
    if (bForm) {
        bForm.addEventListener("submit", handleCreateInvoice);
        bForm.addEventListener("input", updateInvoicePreview);
    }

    document.getElementById("bill-search").addEventListener("input", loadInvoices);
    document.getElementById("bill-status-filter").addEventListener("change", loadInvoices);
    await loadInvoices();
});

function addBillingLineRow(category, desc, qty, price) {
    const list = document.getElementById("inv-items-list");
    if (!list) return;
    const row = document.createElement("div");
    row.className = "form-grid bill-item-row";
    row.style.alignItems = "center";
    row.innerHTML = `
        <select class="form-control bi-cat">
            ${["Consultation", "Follow-up", "Treatment", "Laboratory", "Pharmacy", "Service"].map((c) =>
                `<option value="${c}" ${c === category ? "selected" : ""}>${c}</option>`
            ).join("")}
        </select>
        <input type="text" class="form-control bi-desc" placeholder="Charge description" value="${escapeHtml(desc || "")}" required>
        <input type="number" class="form-control bi-qty" min="1" step="1" value="${qty || 1}" title="Quantity">
        <input type="number" class="form-control bi-price" min="0" step="0.01" value="${price ?? 0}" title="Unit Price (INR)">
        <button type="button" class="btn btn-secondary btn-sm" onclick="this.closest('.bill-item-row').remove(); updateInvoicePreview();">Remove</button>
    `;
    list.appendChild(row);
    updateInvoicePreview();
}

function updateInvoicePreview() {
    const out = document.getElementById("inv-preview-total");
    if (!out) return;
    let sub = 0;
    document.querySelectorAll(".bill-item-row").forEach((r) => {
        const q = Number(r.querySelector(".bi-qty").value || 0);
        const p = Number(r.querySelector(".bi-price").value || 0);
        sub += q * p;
    });
    const taxRate = Number(document.getElementById("inv-tax").value || 0);
    const disc = Number(document.getElementById("inv-discount").value || 0);
    const total = Math.max(0, sub + (sub * taxRate / 100) - disc);
    out.textContent = `Subtotal: ₹${sub.toFixed(2)} | Estimated Total: ₹${total.toFixed(2)}`;
}

async function handleAutofetchCharges() {
    const pid = document.getElementById("inv-pid").value.trim();
    const fb = document.getElementById("inv-feedback");
    if (!pid) {
        fb.textContent = "Enter Patient Unique ID first to auto-fetch charges.";
        fb.style.color = "var(--red-700)";
        return;
    }
    try {
        const data = await apiGet(`/api/billing/patient-charges/${encodeURIComponent(pid)}`);
        document.getElementById("inv-items-list").innerHTML = "";
        (data.suggested_items || []).forEach((it) => addBillingLineRow(it.category, it.description, it.quantity, it.unit_price));
        fb.textContent = `Loaded ${(data.suggested_items || []).length} charge(s) for ${data.patient.patient_name}.`;
        fb.style.color = "var(--teal-700)";
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

async function handleCreateInvoice(e) {
    e.preventDefault();
    const fb = document.getElementById("inv-feedback");
    const items = [];
    document.querySelectorAll(".bill-item-row").forEach((r) => {
        const desc = r.querySelector(".bi-desc").value.trim();
        if (desc) {
            items.push({
                category: r.querySelector(".bi-cat").value,
                description: desc,
                quantity: Number(r.querySelector(".bi-qty").value || 1),
                unit_price: Number(r.querySelector(".bi-price").value || 0),
            });
        }
    });
    try {
        const res = await apiSend("/api/billing/invoices", "POST", {
            patient_id: document.getElementById("inv-pid").value.trim(),
            tax_rate: Number(document.getElementById("inv-tax").value || 0),
            discount_amount: Number(document.getElementById("inv-discount").value || 0),
            discount_reason: document.getElementById("inv-discount-reason").value.trim(),
            payment_method: document.getElementById("inv-method").value,
            amount_paid_now: Number(document.getElementById("inv-paid-now").value || 0),
            items,
        });
        fb.textContent = res.message;
        fb.style.color = "var(--green-700)";
        await loadInvoices();
        showReceipt(res.invoice.id);
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

function paymentStatusBadge(st) {
    if (st === "Paid") return `<span class="badge badge-low">Paid</span>`;
    if (st === "Partially Paid") return `<span class="badge badge-moderate">Partially Paid</span>`;
    if (st === "Refunded") return `<span class="badge badge-info">Refunded</span>`;
    return `<span class="badge badge-high">Pending</span>`;
}

async function loadInvoices() {
    const qs = new URLSearchParams({
        q: document.getElementById("bill-search").value.trim(),
        status: document.getElementById("bill-status-filter").value,
    });
    const data = await apiGet(`/api/billing/invoices?${qs.toString()}`);
    const s = data.summary || {};
    document.getElementById("bill-kpi-count").textContent = s.count || 0;
    document.getElementById("bill-kpi-total").textContent = `₹${Number(s.billed_total || 0).toLocaleString()}`;
    document.getElementById("bill-kpi-paid").textContent = `₹${Number(s.collected_total || 0).toLocaleString()}`;
    document.getElementById("bill-kpi-pending").textContent = `₹${Number(s.pending_total || 0).toLocaleString()}`;

    const isStaff = ["admin", "receptionist", "doctor"].includes(window.SMART_OPD_ROLE);
    const tbody = document.getElementById("bill-table-body");
    const rows = data.invoices || [];
    if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--ink-500);">No invoices found.</td></tr>`;
        return;
    }

    tbody.innerHTML = rows.map((inv) => `
        <tr>
            <td><span class="token-pill">${escapeHtml(inv.invoice_number)}</span><div style="font-size:0.75rem;color:var(--ink-500);">${escapeHtml((inv.created_at || "").slice(0, 16))}</div></td>
            <td><strong>${escapeHtml(inv.patient_name)}</strong><div style="font-size:0.76rem;color:var(--ink-500);">${escapeHtml(inv.patient_id)}</div></td>
            <td>₹${inv.subtotal} + Tax ₹${inv.tax_amount} &minus; Disc ₹${inv.discount_amount}</td>
            <td><strong>₹${inv.total_amount}</strong></td>
            <td>Paid: <strong>₹${inv.amount_paid}</strong><div style="font-size:0.76rem;color:var(--ink-600);">Due: ₹${inv.balance_due}</div></td>
            <td>${paymentStatusBadge(inv.payment_status)}</td>
            <td>
                <div class="status-btn-group">
                    <button type="button" class="btn-status" onclick="showReceipt(${inv.id})">Receipt</button>
                    ${isStaff && Number(inv.balance_due) > 0 ? `<button type="button" class="btn-status current" onclick="payFull(${inv.id}, ${inv.balance_due})">Record Payment</button>` : ""}
                    ${["admin", "receptionist"].includes(window.SMART_OPD_ROLE) && Number(inv.amount_paid) > 0 && inv.payment_status !== "Refunded" ? `<button type="button" class="btn-status danger" onclick="refundInvoice(${inv.id}, ${inv.amount_paid})">Refund</button>` : ""}
                </div>
            </td>
        </tr>
    `).join("");
}

async function payFull(id, due) {
    await apiSend(`/api/billing/invoices/${id}/pay`, "POST", {
        amount: due,
        payment_method: "UPI",
        transaction_type: "Payment",
        reference_note: "Counter settlement",
    });
    await loadInvoices();
    await showReceipt(id);
}

async function refundInvoice(id, paidAmt) {
    await apiSend(`/api/billing/invoices/${id}/pay`, "POST", {
        amount: paidAmt,
        payment_method: "Cash",
        transaction_type: "Refund",
        reference_note: "Authorized OPD refund",
    });
    await loadInvoices();
    await showReceipt(id);
}

async function showReceipt(id) {
    const data = await apiGet(`/api/billing/invoices/${id}`);
    const inv = data.invoice;
    const card = document.getElementById("receipt-modal-card");
    card.style.display = "block";
    document.getElementById("receipt-content").innerHTML = `
        <div style="padding:0.75rem;">
            <div class="flex-between mb-2" style="border-bottom:2px solid var(--navy-900);padding-bottom:0.65rem;">
                <div>
                    <h3 style="font-size:1.25rem;color:var(--navy-900);">Smart OPD Medical Center — Official Payment Receipt</h3>
                    <div style="font-size:0.84rem;color:var(--ink-600);">Invoice: <strong>${escapeHtml(inv.invoice_number)}</strong> &middot; Latest Receipt: <strong>${escapeHtml(inv.receipt_number || "Pending Payment")}</strong></div>
                </div>
                <div>${paymentStatusBadge(inv.payment_status)}</div>
            </div>
            <p style="font-size:0.9rem;margin-bottom:0.75rem;">
                <strong>Patient:</strong> ${escapeHtml(inv.patient_name)} (${escapeHtml(inv.patient_id)}) &middot;
                <strong>Department:</strong> ${escapeHtml(inv.department || "OPD")} &middot;
                <strong>Method:</strong> ${escapeHtml(inv.payment_method || "Cash")}
            </p>
            <div class="table-wrap mb-2">
                <table>
                    <thead><tr><th>Category</th><th>Description</th><th>Qty</th><th>Unit Price</th><th>Line Total</th></tr></thead>
                    <tbody>
                        ${(inv.items || []).map((it) => `<tr><td>${escapeHtml(it.category)}</td><td>${escapeHtml(it.description)}</td><td>${it.quantity}</td><td>₹${it.unit_price}</td><td><strong>₹${it.line_total}</strong></td></tr>`).join("")}
                    </tbody>
                </table>
            </div>
            <div style="text-align:right;font-size:0.94rem;display:grid;gap:0.2rem;">
                <div>Subtotal: <strong>₹${inv.subtotal}</strong></div>
                <div>Tax (${inv.tax_rate}%): <strong>₹${inv.tax_amount}</strong></div>
                <div>Discount ${inv.discount_reason ? `(${escapeHtml(inv.discount_reason)})` : ""}: <strong>&minus;₹${inv.discount_amount}</strong></div>
                <div style="font-size:1.12rem;color:var(--navy-900);">Total Payable: <strong>₹${inv.total_amount}</strong> &middot; Paid: <strong>₹${inv.amount_paid}</strong> &middot; Balance: <strong>₹${inv.balance_due}</strong></div>
            </div>
        </div>
    `;
    card.scrollIntoView({ behavior: "smooth" });
}
