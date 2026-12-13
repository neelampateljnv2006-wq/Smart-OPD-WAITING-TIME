/* OPD Pharmacy Inventory, Alerts & Authorized Dispensing */

let PHARMACY_MEDS = [];

document.addEventListener("DOMContentLoaded", async () => {
    const searchEl = document.getElementById("ph-search");
    if (searchEl) searchEl.addEventListener("input", loadPharmacyOverview);

    const dispForm = document.getElementById("ph-dispense-form");
    if (dispForm) dispForm.addEventListener("submit", handleDispense);

    const purForm = document.getElementById("ph-purchase-form");
    if (purForm) purForm.addEventListener("submit", handlePurchase);

    const medForm = document.getElementById("ph-med-form");
    if (medForm) medForm.addEventListener("submit", handleSaveMedicine);

    const resetBtn = document.getElementById("med-reset-btn");
    if (resetBtn) resetBtn.addEventListener("click", resetMedicineForm);

    await loadPharmacyOverview();
});

async function loadPharmacyOverview() {
    const q = (document.getElementById("ph-search")?.value || "").trim();
    const qs = q ? `?q=${encodeURIComponent(q)}` : "";
    try {
        const data = await apiGet(`/api/pharmacy/overview${qs}`);
        const s = data.summary || {};
        document.getElementById("ph-kpi-total").textContent = s.total_medicines ?? 0;
        document.getElementById("ph-kpi-low").textContent = s.low_stock_count ?? 0;
        document.getElementById("ph-kpi-exp").textContent = s.expiry_alert_count ?? 0;
        document.getElementById("ph-kpi-rx").textContent = s.pending_rx_count ?? 0;

        PHARMACY_MEDS = data.medicines || [];
        renderAlertsBanner(data.low_stock_alerts || [], data.expiry_alerts || []);
        renderMedicineDropdowns(PHARMACY_MEDS);
        renderPendingPrescriptions(data.pending_prescriptions || []);
        renderInventoryTable(PHARMACY_MEDS);
        renderTransactionsTable(data.transactions || []);
    } catch (err) {
        console.error(err);
    }
}

function renderAlertsBanner(low, exp) {
    const banner = document.getElementById("ph-alerts-banner");
    if (!banner) return;
    if (!low.length && !exp.length) {
        banner.style.display = "none";
        return;
    }
    banner.style.display = "block";
    const lowNames = low.map((m) => `${m.medicine_name} (${m.available_stock}/${m.reorder_level})`).join(", ");
    const expNames = exp.map((m) => `${m.medicine_name} [Exp ${m.expiry_date}]`).join(", ");
    banner.innerHTML = `
        <div style="display:flex;flex-wrap:wrap;gap:0.75rem;align-items:center;">
            <strong style="color:var(--amber-700);">Pharmacy Stock &amp; Expiry Alerts:</strong>
            ${low.length ? `<span class="badge badge-amber">Low Stock: ${escapeHtml(lowNames)}</span>` : ""}
            ${exp.length ? `<span class="badge badge-red">Expiry Alert: ${escapeHtml(expNames)}</span>` : ""}
        </div>
    `;
}

function renderMedicineDropdowns(meds) {
    const opts = meds.map((m) =>
        `<option value="${escapeHtml(m.medicine_id)}">${escapeHtml(m.medicine_id)} — ${escapeHtml(m.medicine_name)} (Stock: ${m.available_stock}, Exp: ${escapeHtml(m.expiry_date)})</option>`
    ).join("");
    ["disp-med-id", "pur-med-id"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) {
            const cur = el.value;
            el.innerHTML = opts;
            if (cur) el.value = cur;
        }
    });
}

function renderPendingPrescriptions(list) {
    const host = document.getElementById("ph-pending-rx-list");
    if (!host) return;
    if (!list.length) {
        host.innerHTML = `<div class="muted-note" style="padding:0.5rem;">No pending approved prescriptions awaiting dispense.</div>`;
        return;
    }
    host.innerHTML = list.map((rx) => {
        const itemsText = (rx.items || []).map((it) => `${it.medicine_name} (${it.dosage || ""} x ${it.duration_days || 5}d)`).join("; ");
        return `
            <div style="border:1px solid var(--border);border-radius:8px;padding:0.55rem 0.7rem;margin-bottom:0.45rem;background:#f8fcff;display:flex;justify-content:space-between;align-items:center;gap:0.6rem;">
                <div style="font-size:0.84rem;">
                    <strong>${escapeHtml(rx.prescription_ref)}</strong> &middot; ${escapeHtml(rx.patient_name || rx.patient_id)} (<code>${escapeHtml(rx.patient_id)}</code>)<br>
                    <span style="color:var(--slate-600);">${escapeHtml(itemsText || "See consultation record")}</span>
                </div>
                <button type="button" class="btn btn-secondary btn-sm" onclick="selectRxForDispense('${escapeHtml(rx.prescription_ref)}')">Use Rx</button>
            </div>
        `;
    }).join("");
}

window.selectRxForDispense = function (rxRef) {
    const el = document.getElementById("disp-rx-ref");
    if (el) el.value = rxRef;
};

function renderInventoryTable(meds) {
    const tbody = document.getElementById("ph-med-tbody");
    const isEditor = window.SMART_OPD_ROLE === "pharmacist" || window.SMART_OPD_ROLE === "admin";
    if (!meds.length) {
        tbody.innerHTML = `<tr><td colspan="${isEditor ? 8 : 7}" style="text-align:center;">No medicines matched.</td></tr>`;
        return;
    }
    tbody.innerHTML = meds.map((m) => {
        const alerts = [];
        if (m.is_expired) alerts.push(`<span class="badge badge-red">EXPIRED</span>`);
        else if (m.is_expiring_soon) alerts.push(`<span class="badge badge-amber">Expiring Soon</span>`);
        if (m.is_low_stock) alerts.push(`<span class="badge badge-amber">Low Stock</span>`);
        if (!alerts.length) alerts.push(`<span class="badge badge-green">Healthy</span>`);

        return `
            <tr>
                <td><strong>${escapeHtml(m.medicine_id)}</strong></td>
                <td><strong>${escapeHtml(m.medicine_name)}</strong><br><small style="color:var(--slate-500);">${escapeHtml(m.generic_name || "—")}</small></td>
                <td>${escapeHtml(m.manufacturer || "—")}<br><small style="color:var(--slate-500);">${escapeHtml(m.supplier_name || "")}</small></td>
                <td><code>${escapeHtml(m.batch_number)}</code><br><small>${escapeHtml(m.expiry_date)}</small></td>
                <td><strong>${m.available_stock}</strong> <small style="color:var(--slate-500);">/ min ${m.reorder_level}</small></td>
                <td>&#8377;${Number(m.unit_price || 0).toFixed(2)}</td>
                <td>${alerts.join(" ")}</td>
                ${isEditor ? `<td><button type="button" class="btn btn-secondary btn-sm" onclick="editMedicine('${escapeHtml(m.medicine_id)}')">Edit</button></td>` : ""}
            </tr>
        `;
    }).join("");
}

function renderTransactionsTable(txs) {
    const tbody = document.getElementById("ph-tx-tbody");
    if (!txs.length) {
        tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;">No medicine transactions yet.</td></tr>`;
        return;
    }
    tbody.innerHTML = txs.map((t) => {
        const badge = t.tx_type === "Dispense" ? "badge-blue" : "badge-green";
        const qtyStr = t.qty_change > 0 ? `+${t.qty_change}` : `${t.qty_change}`;
        return `
            <tr>
                <td>${escapeHtml(t.created_at || "")}</td>
                <td><span class="badge ${badge}">${escapeHtml(t.tx_type)}</span></td>
                <td>${escapeHtml(t.medicine_name || t.medicine_id)}</td>
                <td><strong>${qtyStr}</strong></td>
                <td>${t.patient_id ? `<code>${escapeHtml(t.patient_id)}</code>` : "—"} ${t.prescription_ref ? `<br><small>${escapeHtml(t.prescription_ref)}</small>` : ""}</td>
                <td><code>${escapeHtml(t.batch_number || "")}</code></td>
                <td>&#8377;${Number(t.total_price || 0).toFixed(2)}</td>
                <td>${escapeHtml(t.notes || "")}</td>
            </tr>
        `;
    }).join("");
}

window.editMedicine = function (medId) {
    const m = PHARMACY_MEDS.find((x) => x.medicine_id === medId);
    if (!m) return;
    document.getElementById("med-edit-id").value = m.medicine_id;
    document.getElementById("med-form-title").textContent = `Edit Medicine (${m.medicine_id})`;
    document.getElementById("med-submit-btn").textContent = "Update Medicine";
    document.getElementById("med-name").value = m.medicine_name || "";
    document.getElementById("med-generic").value = m.generic_name || "";
    document.getElementById("med-mfg").value = m.manufacturer || "";
    document.getElementById("med-batch").value = m.batch_number || "";
    document.getElementById("med-expiry").value = m.expiry_date || "";
    document.getElementById("med-stock").value = m.available_stock ?? 0;
    document.getElementById("med-reorder").value = m.reorder_level ?? 25;
    document.getElementById("med-price").value = m.unit_price ?? 0;
    document.getElementById("med-supplier").value = m.supplier_name || "";
    document.getElementById("med-supplier-contact").value = m.supplier_contact || "";
    document.getElementById("ph-med-form").scrollIntoView({ behavior: "smooth" });
};

function resetMedicineForm() {
    document.getElementById("ph-med-form").reset();
    document.getElementById("med-edit-id").value = "";
    document.getElementById("med-form-title").textContent = "Add New Medicine to Formulary";
    document.getElementById("med-submit-btn").textContent = "Save Medicine";
}

async function handleSaveMedicine(e) {
    e.preventDefault();
    const fb = document.getElementById("med-feedback");
    const editId = document.getElementById("med-edit-id").value.trim();
    const payload = {
        medicine_name: document.getElementById("med-name").value.trim(),
        generic_name: document.getElementById("med-generic").value.trim(),
        manufacturer: document.getElementById("med-mfg").value.trim(),
        batch_number: document.getElementById("med-batch").value.trim(),
        expiry_date: document.getElementById("med-expiry").value,
        available_stock: Number(document.getElementById("med-stock").value || 0),
        reorder_level: Number(document.getElementById("med-reorder").value || 25),
        unit_price: Number(document.getElementById("med-price").value || 0),
        supplier_name: document.getElementById("med-supplier").value.trim(),
        supplier_contact: document.getElementById("med-supplier-contact").value.trim(),
    };
    try {
        const res = editId
            ? await apiSend(`/api/pharmacy/medicines/${encodeURIComponent(editId)}`, "PUT", payload)
            : await apiSend("/api/pharmacy/medicines", "POST", payload);
        fb.textContent = res.message;
        fb.style.color = "var(--teal-700)";
        resetMedicineForm();
        await loadPharmacyOverview();
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

async function handlePurchase(e) {
    e.preventDefault();
    const fb = document.getElementById("pur-feedback");
    const medId = document.getElementById("pur-med-id").value;
    try {
        const res = await apiSend(`/api/pharmacy/medicines/${encodeURIComponent(medId)}/purchase`, "POST", {
            quantity: Number(document.getElementById("pur-qty").value || 0),
            batch_number: document.getElementById("pur-batch").value.trim(),
            expiry_date: document.getElementById("pur-expiry").value,
            notes: document.getElementById("pur-note").value.trim(),
        });
        fb.textContent = res.message;
        fb.style.color = "var(--teal-700)";
        await loadPharmacyOverview();
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

async function handleDispense(e) {
    e.preventDefault();
    const fb = document.getElementById("disp-feedback");
    try {
        const res = await apiSend("/api/pharmacy/dispense", "POST", {
            prescription_ref: document.getElementById("disp-rx-ref").value.trim(),
            medicine_id: document.getElementById("disp-med-id").value,
            quantity: Number(document.getElementById("disp-qty").value || 0),
            notes: document.getElementById("disp-notes").value.trim(),
        });
        fb.textContent = res.message;
        fb.style.color = "var(--teal-700)";
        await loadPharmacyOverview();
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}
