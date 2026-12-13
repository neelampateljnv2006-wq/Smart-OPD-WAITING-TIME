/* Private Patient Portal (strictly isolated to signed-in patient's own Unique ID) */

document.addEventListener("DOMContentLoaded", async () => {
    document.getElementById("portal-refresh-btn").addEventListener("click", loadMyRecords);
    document.getElementById("self-checkin-btn").addEventListener("click", handleSelfCheckin);
    await loadMyRecords();
});

async function loadMyRecords() {
    try {
        const data = await apiGet(`/api/my-records?_=${Date.now()}`);
        const a = data.account || {};
        const q = data.active_queue;

        document.getElementById("portal-welcome").textContent = `Welcome, ${a.display_name || a.unique_id}`;
        document.getElementById("portal-meta").innerHTML =
            `Unique ID: <strong>${escapeHtml(a.unique_id)}</strong> &middot; Department: <strong>${escapeHtml(a.department || "OPD")}</strong>`;
        document.getElementById("history-uid-badge").textContent = a.unique_id || "My ID";

        const qBadge = document.getElementById("my-queue-badge");
        const qBody = document.getElementById("my-queue-body");
        const checkinWrap = document.getElementById("my-checkin-wrap");

        if (q) {
            checkinWrap.style.display = "none";
            qBadge.className = q.status === "In Consultation" ? "badge badge-info" : "badge badge-teal";
            qBadge.textContent = q.status;

            const delayAlertHtml = Number(q.delay_alert) === 1
                ? `<div class="alert alert-warning mt-2" style="margin-bottom:0;">
                    <strong>Delay Notice:</strong> Your projected or elapsed wait exceeds 60 minutes (${escapeHtml(q.delay_reason || "high clinic demand")}). Please remain near the waiting lounge.
                   </div>`
                : "";

            qBody.innerHTML = `
                <div style="display:flex;align-items:center;gap:0.75rem;flex-wrap:wrap;margin-bottom:1rem;">
                    <span class="token-pill" style="font-size:1rem;padding:0.35rem 0.75rem;">${escapeHtml(q.token_number)}</span>
                    <span class="badge ${q.priority_level === "Critical" || q.priority_level === "High" ? "badge-high" : "badge-low"}">
                        Priority: ${escapeHtml(q.priority_level)}
                    </span>
                </div>
                <div class="grid-3">
                    <div style="padding:0.75rem;background:var(--bg);border-radius:8px;border:1px solid var(--border);">
                        <div class="kpi-label">Patients Ahead</div>
                        <div style="font-size:1.35rem;font-weight:700;">${q.patients_ahead ?? 0}</div>
                    </div>
                    <div style="padding:0.75rem;background:var(--bg);border-radius:8px;border:1px solid var(--border);">
                        <div class="kpi-label">Est. Wait Time</div>
                        <div style="font-size:1.35rem;font-weight:700;color:var(--teal-700);">${q.estimated_wait_mins ?? 0} min</div>
                    </div>
                    <div style="padding:0.75rem;background:var(--bg);border-radius:8px;border:1px solid var(--border);">
                        <div class="kpi-label">Est. Start</div>
                        <div style="font-size:1.35rem;font-weight:700;">${escapeHtml(q.estimated_start_time || "Soon")}</div>
                    </div>
                </div>
                ${delayAlertHtml}
            `;
        } else {
            qBadge.className = "badge badge-muted";
            qBadge.textContent = "No Active Token";
            qBody.innerHTML = `<p style="color:var(--ink-600);font-size:0.92rem;">You do not currently have an active consultation token in today's queue.</p>`;
            if (a.role === "patient") {
                checkinWrap.style.display = "block";
            }
        }

        // Doctor card
        const docBadge = document.getElementById("my-doc-badge");
        const docBody = document.getElementById("my-doctor-body");
        if (a.doctor_name) {
            const docAvail = Number(a.doctor_available) === 1;
            docBadge.className = docAvail ? "badge badge-low" : "badge badge-high";
            docBadge.textContent = a.doctor_status || (docAvail ? "Available" : "Unavailable");
            docBody.innerHTML = `
                <div style="display:grid;gap:0.6rem;font-size:0.92rem;">
                    <div><strong>Consulting Doctor:</strong> ${escapeHtml(a.doctor_name)}</div>
                    <div><strong>Department:</strong> ${escapeHtml(a.department || "OPD")} &middot; ${escapeHtml(a.specialization || "Specialist")}</div>
                    <div><strong>Issued By:</strong> ${escapeHtml(a.issued_by_doctor_id || a.doctor_id)}</div>
                    <div><strong>Estimated Availability:</strong> ${escapeHtml(a.estimated_available_time || "Now")}</div>
                    ${a.notes ? `<div class="alert alert-info" style="margin-top:0.25rem;margin-bottom:0;"><strong>Clinic Note:</strong> ${escapeHtml(a.notes)}</div>` : ""}
                </div>
            `;
        } else {
            docBody.innerHTML = `<p style="color:var(--ink-500);">Doctor details will appear once assigned.</p>`;
        }

        // Visit History Table (Strictly Own Records)
        const visits = data.visits || [];
        const tbody = document.getElementById("my-visits-body");
        if (!visits.length) {
            tbody.innerHTML = `<tr><td colspan="9" style="text-align:center;color:var(--ink-500);">No outpatient visits recorded for ${escapeHtml(a.unique_id)} yet.</td></tr>`;
        } else {
            tbody.innerHTML = visits.map((v) => `
                <tr>
                    <td><strong>${escapeHtml(v.visit_date)}</strong></td>
                    <td>${escapeHtml(v.shift)}</td>
                    <td>${escapeHtml(v.department)}</td>
                    <td>${escapeHtml(v.doctor_name)}</td>
                    <td>${escapeHtml(v.checkin_time)}</td>
                    <td>${escapeHtml(v.exit_time || "In OPD")}</td>
                    <td>${v.total_wait_mins !== null ? `${v.total_wait_mins} min` : "Waiting"}</td>
                    <td>${v.consultation_duration_mins !== null ? `${v.consultation_duration_mins} min` : "—"}</td>
                    <td>
                        <span class="badge ${v.patient_status === "Discharged" ? "badge-low" : (v.patient_status === "Cancelled" ? "badge-muted" : "badge-moderate")}">
                            ${escapeHtml(v.patient_status || v.queue_status)}
                        </span>
                    </td>
                </tr>
            `).join("");
        }

        // Load own counts for integrated care modules
        Promise.allSettled([
            apiGet("/api/appointments"),
            apiGet("/api/laboratory/requests"),
            apiGet("/api/billing/invoices"),
        ]).then(([apRes, lbRes, biRes]) => {
            if (apRes.status === "fulfilled") {
                const activeAppts = (apRes.value.appointments || []).filter((x) => !["Cancelled", "Completed", "No Show"].includes(x.status)).length;
                const el = document.getElementById("pt-mod-appts");
                if (el) el.textContent = activeAppts;
            }
            if (lbRes.status === "fulfilled") {
                const relLabs = (lbRes.value.requests || []).filter((x) => x.status === "Report Released").length;
                const el = document.getElementById("pt-mod-labs");
                if (el) el.textContent = relLabs;
            }
            if (biRes.status === "fulfilled") {
                const invCount = (biRes.value.invoices || []).length;
                const el = document.getElementById("pt-mod-bills");
                if (el) el.textContent = invCount;
            }
        });
    } catch (err) {
        if (err.status === 401) {
            window.location.href = "/auth.html?mode=patient";
            return;
        }
        document.getElementById("my-queue-body").innerHTML = `<div class="alert alert-danger">${escapeHtml(err.message)}</div>`;
    }
}

async function handleSelfCheckin() {
    const msg = document.getElementById("self-checkin-msg");
    msg.textContent = "Checking you in...";
    try {
        const res = await apiSend("/api/my-checkin", "POST", {});
        msg.textContent = res.message;
        msg.style.color = "var(--green-700)";
        await loadMyRecords();
    } catch (err) {
        msg.textContent = err.message;
        msg.style.color = "var(--red-700)";
    }
}
