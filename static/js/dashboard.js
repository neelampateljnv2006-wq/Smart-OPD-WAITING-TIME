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
                <td>${escapeHtml(r.department)}</td>
                <td>${escapeHtml(r.doctor_name)} <span style="color:var(--ink-400);font-size:0.8em;">(${escapeHtml(r.doctor_id)})</span></td>
                <td>${escapeHtml(r.registration_type)}</td>
                <td>${escapeHtml(r.checkin_time)}</td>
                <td><strong>${r.total_wait_mins !== null ? `${r.total_wait_mins} min` : "Waiting"}</strong></td>
                <td>${r.consultation_duration_mins !== null ? `${r.consultation_duration_mins} min` : "—"}</td>
                <td>${waitCategoryBadge(r.wait_flag || "Waiting")}</td>
                <td>${sourceBadge(r.data_source, 0)}</td>
            </tr>
        `).join("");
    } catch (err) {
        console.error(err);
    }
}
