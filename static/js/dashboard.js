/* Admin Dashboard logic (backed strictly by Flask /api/dashboard & SQLite) */

document.addEventListener("DOMContentLoaded", () => {
    loadDashboard();
    if (window.SmartOpdLive) {
        window.SmartOpdLive.onUpdate((_data, reason) => {
            if (["broadcast", "storage_ping", "poll"].includes(reason)) {
                loadDashboard();
            }
        });
    }
});

async function loadDashboard() {
    try {
        const data = await apiGet("/api/dashboard");
        const k = data.kpis;

        document.getElementById("kpi-total-patients").textContent = k.total_patients.toLocaleString();
        document.getElementById("kpi-avg-wait").textContent = `${k.avg_waiting_time} min`;
        document.getElementById("kpi-total-doctors").textContent = k.total_doctors;
        document.getElementById("kpi-avail-doctors").textContent = `${k.available_doctors} / ${k.total_doctors}`;
        document.getElementById("kpi-total-depts").textContent = k.total_departments;
        document.getElementById("kpi-avg-consult").textContent = `${k.avg_consult_duration} min`;

        const m = data.hospital_modules || {};
        if (document.getElementById("mod-kpi-appts")) {
            document.getElementById("mod-kpi-appts").textContent = m.upcoming_appts ?? 0;
            document.getElementById("mod-sub-appts").textContent = `${m.confirmed_appts ?? 0} confirmed · ${m.total_appts ?? 0} total`;
            document.getElementById("mod-kpi-billing").textContent = `₹${Number(m.billing_collected || 0).toLocaleString()}`;
            document.getElementById("mod-sub-billing").textContent = `₹${Number(m.billing_pending || 0).toLocaleString()} pending · ${m.total_invoices ?? 0} invoices`;
            document.getElementById("mod-kpi-pharmacy").textContent = m.total_medicines ?? 0;
            document.getElementById("mod-sub-pharmacy").textContent = `${m.pharmacy_low_stock ?? 0} low stock alerts`;
            document.getElementById("mod-kpi-labs").textContent = m.pending_labs ?? 0;
            document.getElementById("mod-sub-labs").textContent = `${m.released_labs ?? 0} released · ${m.total_labs ?? 0} total`;
        }

        // Department-wise load bars (Pure HTML/CSS)
        const barsEl = document.getElementById("dept-load-bars");
        const maxCount = Math.max(...data.department_load.map((d) => d.patient_count), 1);
        barsEl.innerHTML = data.department_load.map((d) => {
            const pct = Math.round((d.patient_count / maxCount) * 100);
            const color = DEPT_COLORS[d.department] || "#0f766e";
            return `
                <div class="bar-row">
                    <div class="bar-meta">
                        <span>${escapeHtml(d.department)}</span>
                        <span>${d.patient_count} patients &middot; ${d.avg_wait_mins} min avg wait &middot; ${d.delay_alerts} alerts</span>
                    </div>
                    <div class="bar-track">
                        <div class="bar-fill" style="width:${pct}%;background:${color};"></div>
                    </div>
                </div>
            `;
        }).join("");

        // Wait bucket summary
        const wbEl = document.getElementById("wait-bucket-summary");
        wbEl.innerHTML = `<div class="grid-4">${data.wait_buckets.map((b) => `
            <div style="padding:0.75rem;border:1px solid var(--border);border-radius:8px;background:#f8fafc;">
                <div style="font-size:0.78rem;color:var(--ink-500);font-weight:700;">${escapeHtml(b.wait_bucket)}</div>
                <div style="font-size:1.25rem;font-weight:700;color:var(--ink-900);">${b.count}</div>
            </div>
        `).join("")}</div>`;

        // Daily arrivals table
        const dailyBody = document.getElementById("daily-arrivals-body");
        dailyBody.innerHTML = data.daily_arrivals.map((d) => `
            <tr>
                <td>${escapeHtml(d.visit_date)}</td>
                <td><strong>${d.arrivals}</strong></td>
                <td>${d.avg_wait_mins} min</td>
            </tr>
        `).join("");

        // Recent records table
        const recBody = document.getElementById("recent-records-body");
        recBody.innerHTML = data.recent_records.map((r) => `
            <tr class="${Number(r.total_wait_mins) >= 60 ? "row-delay" : ""}">
                <td><strong>${escapeHtml(r.patient_id)}</strong></td>
                <td>${escapeHtml(r.visit_date)}</td>
                <td>
                    <strong>${escapeHtml(r.department)}</strong>
                    ${r.treatment_name ? `<div style="margin-top:0.15rem;"><span class="treatment-id-pill">${escapeHtml(r.treatment_id || "OPD")}</span> <span style="font-size:0.75rem;">${escapeHtml(r.treatment_name)}</span></div>` : ""}
                </td>
                <td>${escapeHtml(r.doctor_name)} <span style="color:var(--ink-400);font-size:0.8em;">(${escapeHtml(r.doctor_id)})</span></td>
                <td>${escapeHtml(r.registration_type)}</td>
                <td>${escapeHtml(r.checkin_time)}</td>
                <td><strong>${r.total_wait_mins !== null ? `${r.total_wait_mins} min` : "Waiting"}</strong></td>
                <td>${r.consultation_duration_mins !== null ? `${r.consultation_duration_mins} min` : "—"}</td>
                <td>${waitCategoryBadge(r.wait_flag || "Waiting")}</td>
                <td>${sourceBadge(r.data_source, 0)}</td>
            </tr>
        `).join("");

        const treatBox = document.getElementById("dash-treatment-summary");
        if (treatBox) {
            const tb = data.treatment_breakdown || [];
            if (!tb.length) {
                treatBox.innerHTML = `No specific treatments recorded on visits yet. Select a treatment during patient registration or queue check-in to track treatment utilization here.`;
            } else {
                treatBox.innerHTML = `<div class="grid-4">${tb.map((t) => `
                    <div style="padding:0.75rem;border:1px solid var(--border);border-radius:10px;background:#f8fcff;">
                        <div class="flex-between">
                            <span class="treatment-id-pill">${escapeHtml(t.treatment_id || "OPD")}</span>
                            <span class="badge badge-info">${t.visit_count} visit(s)</span>
                        </div>
                        <div style="font-weight:700;color:var(--ink-900);margin-top:0.35rem;font-size:0.88rem;">${escapeHtml(t.treatment_name)}</div>
                        <div style="font-size:0.76rem;color:var(--ink-500);">${escapeHtml(t.department)}</div>
                    </div>
                `).join("")}</div>`;
            }
        }
    } catch (err) {
        console.error(err);
    }
}
