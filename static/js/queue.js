/* Smart OPD Queue Management Frontend Logic (Point 4) */

let queueDoctors = [];
let queueDepartments = [];
let autoRefreshTimer = null;

const DEPT_DISPLAY_LABELS = {
    "Orthopedics": "Orthopedics (Orthopaedics)",
    "Pediatrics": "Pediatrics (Paediatrics)"
};

function displayDeptName(name) {
    return DEPT_DISPLAY_LABELS[name] || name;
}

function priorityBadge(priority, isEmergency) {
    const p = priority || "Normal";
    const clsMap = {
        "Critical": "prio-critical",
        "High": "prio-high",
        "Moderate": "prio-moderate",
        "Normal": "prio-normal"
    };
    const cls = clsMap[p] || "prio-normal";
    const emergTag = Number(isEmergency) === 1
        ? ` <span class="badge-emergency">EMERGENCY</span>`
        : "";
    return `<span class="badge ${cls}">${escapeHtml(p)}</span>${emergTag}`;
}

function queueStatusBadge(status) {
    if (status === "In Consultation") return '<span class="badge badge-info">In Consultation</span>';
    if (status === "Waiting") return '<span class="badge badge-teal">Waiting</span>';
    if (status === "Completed") return '<span class="badge badge-low">Completed</span>';
    if (status === "Cancelled") return '<span class="badge badge-muted">Cancelled</span>';
    return `<span class="badge badge-muted">${escapeHtml(status)}</span>`;
}

function doctorStatusBadge(status, isAvailable) {
    if (!Number(isAvailable) || status === "On Leave" || status === "Off Duty") {
        return `<span class="badge badge-high">${escapeHtml(status)}</span>`;
    }
    if (status === "Busy" || status === "On Break") {
        return `<span class="badge badge-moderate">${escapeHtml(status)}</span>`;
    }
    return `<span class="badge badge-low">${escapeHtml(status)}</span>`;
}

document.addEventListener("DOMContentLoaded", async () => {
    const now = new Date();
    const hhmm = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
    document.getElementById("qc-appt").value = hhmm;
    document.getElementById("qc-arr").value = hhmm;

    await initQueueMetadata();
    await loadQueue();

    document.getElementById("queue-dept-filter").addEventListener("change", loadQueue);
    document.getElementById("queue-priority-filter").addEventListener("change", loadQueue);
    document.getElementById("queue-status-filter").addEventListener("change", loadQueue);
    document.getElementById("queue-search").addEventListener("input", debounce(loadQueue, 250));
    document.getElementById("refresh-queue-btn").addEventListener("click", loadQueue);

    document.getElementById("toggle-checkin-btn").addEventListener("click", () => {
        const card = document.getElementById("queue-checkin-card");
        card.style.display = card.style.display === "none" ? "block" : "none";
    });
    document.getElementById("close-checkin-btn").addEventListener("click", () => {
        document.getElementById("queue-checkin-card").style.display = "none";
    });
    document.getElementById("qc-dept").addEventListener("change", syncCheckinDoctors);
    document.getElementById("queue-checkin-form").addEventListener("submit", handleQueueCheckin);

    const toggleIssueBtn = document.getElementById("toggle-issue-uid-btn");
    if (toggleIssueBtn) {
        toggleIssueBtn.addEventListener("click", async () => {
            const card = document.getElementById("issue-uid-card");
            const show = card.style.display === "none";
            card.style.display = show ? "block" : "none";
            if (show) await loadIssuedIds();
        });
    }
    const closeIssueBtn = document.getElementById("close-issue-uid-btn");
    if (closeIssueBtn) {
        closeIssueBtn.addEventListener("click", () => {
            document.getElementById("issue-uid-card").style.display = "none";
        });
    }
    const iuDept = document.getElementById("iu-dept");
    if (iuDept) iuDept.addEventListener("change", syncIssueDoctors);
    const iuForm = document.getElementById("issue-uid-form");
    if (iuForm) iuForm.addEventListener("submit", handleIssueUniqueId);

    const autoToggle = document.getElementById("auto-refresh-toggle");
    autoToggle.addEventListener("change", setupAutoRefresh);
    setupAutoRefresh();

    if (window.SmartOpdLive) {
        window.SmartOpdLive.onUpdate((_data, reason) => {
            if (["broadcast", "storage_ping"].includes(reason)) {
                loadQueue();
            }
        });
    }
});

function debounce(fn, ms) {
    let t = null;
    return (...args) => {
        clearTimeout(t);
        t = setTimeout(() => fn(...args), ms);
    };
}

function setupAutoRefresh() {
    if (autoRefreshTimer) {
        clearInterval(autoRefreshTimer);
        autoRefreshTimer = null;
    }
    if (document.getElementById("auto-refresh-toggle").checked) {
        autoRefreshTimer = setInterval(loadQueue, 10000);
    }
}

async function initQueueMetadata() {
    const [deptRes, docRes] = await Promise.all([
        apiGet("/api/departments"),
        apiGet("/api/doctors"),
        window.SmartOpdTreatments.loadTreatmentsCatalog()
    ]);
    queueDepartments = deptRes.departments || [];
    queueDoctors = docRes.doctors || [];

    const filterSel = document.getElementById("queue-dept-filter");
    const qcDept = document.getElementById("qc-dept");
    const iuDept = document.getElementById("iu-dept");
    queueDepartments.forEach((d) => {
        const label = displayDeptName(d.name);
        filterSel.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(d.name)}">${escapeHtml(label)}</option>`);
        qcDept.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(d.name)}">${escapeHtml(label)}</option>`);
        if (iuDept) iuDept.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(d.name)}">${escapeHtml(label)}</option>`);
    });
    syncCheckinDoctors();
    syncCheckinTreatments();
    if (iuDept) {
        syncIssueDoctors();
        syncIssueTreatments();
    }
}

function syncIssueDoctors() {
    const dept = document.getElementById("iu-dept").value;
    const docSel = document.getElementById("iu-doctor");
    const list = queueDoctors.filter((d) => !dept || d.department_name === dept);
    docSel.innerHTML = list.map((d) =>
        `<option value="${escapeHtml(d.doctor_id)}">${escapeHtml(d.doctor_name)} (${escapeHtml(d.doctor_id)})</option>`
    ).join("");
    syncIssueTreatments();
}

function syncIssueTreatments() {
    const dept = document.getElementById("iu-dept") ? document.getElementById("iu-dept").value : "";
    const tSel = document.getElementById("iu-treatment");
    if (tSel && window.SmartOpdTreatments) {
        window.SmartOpdTreatments.populateTreatmentSelect(tSel, dept, true);
    }
}

async function loadIssuedIds() {
    const tbody = document.getElementById("issued-ids-body");
    if (!tbody) return;
    try {
        const data = await apiGet("/api/doctor/issued-ids");
        const rows = data.issued_ids || [];
        if (!rows.length) {
            tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:var(--ink-500);">No doctor-issued Unique IDs yet. Use the form above to generate one.</td></tr>`;
            return;
        }
        tbody.innerHTML = rows.slice(0, 15).map((r) => `
            <tr>
                <td><span class="token-pill">${escapeHtml(r.unique_id)}</span></td>
                <td><strong>${escapeHtml(r.patient_name)}</strong></td>
                <td>${escapeHtml(r.department || "—")}</td>
                <td>${escapeHtml(r.doctor_name || r.doctor_id || "—")}</td>
<<<<<<< HEAD
                <td><span class="badge ${r.last_login_at ? "badge-low" : "badge-moderate"}">${r.last_login_at ? "Account Active" : "Awaiting First Sign-In"}</span>
                    ${r.last_login_at ? "" : `<button type="button" class="btn btn-secondary btn-sm" data-newpw="${escapeHtml(r.unique_id)}" style="margin-left:0.4rem;">New password</button>`}</td>
=======
                <td><span class="badge ${r.is_registered ? "badge-low" : "badge-moderate"}">${r.is_registered ? "Account Activated" : "Awaiting Patient Sign Up"}</span></td>
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
                <td>${escapeHtml(r.latest_token || "—")} ${r.latest_queue_status ? `(${escapeHtml(r.latest_queue_status)})` : ""}</td>
            </tr>
        `).join("");
    } catch (err) {
        tbody.innerHTML = `<tr><td colspan="6" style="color:var(--red-700);">${escapeHtml(err.message)}</td></tr>`;
    }
}

async function handleIssueUniqueId(e) {
    e.preventDefault();
    const msg = document.getElementById("iu-feedback");
    msg.innerHTML = `<span style="color:var(--ink-600);">Issuing Unique ID...</span>`;
    try {
        const iuTreat = window.SmartOpdTreatments.getSelectedTreatmentPayload(document.getElementById("iu-treatment"));
        const res = await apiSend("/api/doctor/issue-id", "POST", {
            patient_name: document.getElementById("iu-name").value.trim(),
            unique_id: document.getElementById("iu-custom-uid").value.trim(),
            department: document.getElementById("iu-dept").value,
            doctor_id: document.getElementById("iu-doctor").value,
            treatment_id: iuTreat.treatment_id,
            treatment_name: iuTreat.treatment_name,
            priority_level: document.getElementById("iu-priority").value,
            notes: document.getElementById("iu-notes").value.trim(),
            check_in_now: document.getElementById("iu-checkin-now").checked
        });
        msg.innerHTML = `<div class="alert alert-success" style="margin-top:0;">
            <strong>Issued Unique ID:</strong> <code>${escapeHtml(res.unique_id)}</code> for <strong>${escapeHtml(res.patient_name)}</strong>
            ${res.token_number ? ` &middot; Queue Token: <strong>${escapeHtml(res.token_number)}</strong>` : ""}
<<<<<<< HEAD
            <div style="font-size:0.82rem;margin-top:0.2rem;">Give the patient <strong>User ID ${escapeHtml(res.unique_id)}</strong> and <strong>Temporary password <code>${escapeHtml(res.temporary_password)}</code></strong> (shown only once, valid ${escapeHtml(res.temp_password_valid_days)} days). They sign in, choose their own password and see only their own visit status.</div>
            <button type="button" class="btn btn-secondary btn-sm" id="iu-print-slip" style="margin-top:0.5rem;">Print login slip</button>
        </div>`;
        document.getElementById("iu-print-slip").addEventListener("click", () => printCredentialSlip({
            name: res.patient_name, unique_id: res.unique_id,
            temporary_password: res.temporary_password, valid_days: res.temp_password_valid_days
        }));
=======
            <div style="font-size:0.82rem;margin-top:0.2rem;">Share <strong>${escapeHtml(res.unique_id)}</strong> with the patient so they can sign up and view only their own visit status.</div>
        </div>`;
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
        document.getElementById("iu-name").value = "";
        document.getElementById("iu-custom-uid").value = "";
        document.getElementById("iu-notes").value = "";
        await Promise.all([loadIssuedIds(), loadQueue()]);
        if (window.SmartOpdLive) {
            await window.SmartOpdLive.notifyLiveUpdate("unique_id_issued");
        }
    } catch (err) {
        msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
    }
}

function syncCheckinDoctors() {
    const dept = document.getElementById("qc-dept").value;
    const docSel = document.getElementById("qc-doctor");
    const list = queueDoctors.filter((d) => !dept || d.department_name === dept);
    docSel.innerHTML = list.map((d) =>
        `<option value="${escapeHtml(d.doctor_id)}">${escapeHtml(d.doctor_name)} (${escapeHtml(d.status)})</option>`
    ).join("");
    syncCheckinTreatments();
}

function syncCheckinTreatments() {
    const dept = document.getElementById("qc-dept") ? document.getElementById("qc-dept").value : "";
    const tSel = document.getElementById("qc-treatment");
    if (tSel && window.SmartOpdTreatments) {
        window.SmartOpdTreatments.populateTreatmentSelect(tSel, dept, true);
    }
}

async function loadQueue() {
    const dept = document.getElementById("queue-dept-filter").value;
    const priority = document.getElementById("queue-priority-filter").value;
    const status = document.getElementById("queue-status-filter").value;
    const q = document.getElementById("queue-search").value.trim();

    const params = new URLSearchParams({
        department: dept,
        priority: priority,
        status: status,
        q: q
    });
    const data = await apiGet(`/api/queue?${params.toString()}`);
    if (data.doctors) {
        queueDoctors = data.doctors;
    }

    document.getElementById("queue-clock").textContent = `Live Sync (${data.server_time || ""})`;

    renderKpis(data);
    renderDepartmentTabs(data.department_queues || [], dept);
    renderDelayAlertCenter(data.delay_alerts || [], data.doctors || []);
    renderDoctorAvailability(data.doctors || []);
    renderQueueTable(data.queue || [], data.doctors || []);
}

function renderKpis(data) {
    const rows = data.queue || [];
    const waitingCount = rows.filter((r) => r.status === "Waiting").length;
    const consultingCount = rows.filter((r) => r.status === "In Consultation").length;
    const emergCount = rows.filter((r) =>
        ["Waiting", "In Consultation"].includes(r.status) &&
        (Number(r.is_emergency) === 1 || ["Critical", "High"].includes(r.priority_level))
    ).length;
    const delayCount = (data.delay_alerts || []).length;

    document.getElementById("q-kpi-waiting").textContent = waitingCount;
    document.getElementById("q-kpi-consulting").textContent = consultingCount;
    document.getElementById("q-kpi-emergency").textContent = emergCount;
    document.getElementById("q-kpi-delays").textContent = delayCount;
}

function renderDepartmentTabs(deptQueues, selectedDept) {
    const tabsEl = document.getElementById("dept-tabs");
    const totalActive = deptQueues.reduce((sum, d) => sum + Number(d.active_count || 0), 0);

    let html = `
        <button type="button" class="dept-tab ${selectedDept === "" ? "active" : ""}" onclick="selectDeptTab('')">
            All Departments <span class="tab-count">${totalActive}</span>
        </button>
    `;
    deptQueues.forEach((dq) => {
        const isActive = selectedDept === dq.department;
        html += `
            <button type="button" class="dept-tab ${isActive ? "active" : ""}" onclick="selectDeptTab('${escapeHtml(dq.department)}')">
                ${escapeHtml(displayDeptName(dq.department))}
                <span class="tab-count">${dq.active_count || 0}</span>
            </button>
        `;
    });
    tabsEl.innerHTML = html;
}

function selectDeptTab(deptName) {
    document.getElementById("queue-dept-filter").value = deptName;
    loadQueue();
}

function renderDelayAlertCenter(alerts, doctors) {
    const panel = document.getElementById("receptionist-delay-panel");
    if (!alerts.length) {
        panel.style.display = "none";
        panel.innerHTML = "";
        return;
    }

    const availDocs = doctors.filter((d) => Number(d.is_available) === 1 && d.status === "Available");
    panel.style.display = "block";
    panel.innerHTML = `
        <div class="flex-between">
            <div>
                <strong style="color:#991b1b;font-size:1rem;">Receptionist Delay Notification (&gt; 60 Minutes)</strong>
                <div style="font-size:0.84rem;color:#7f1d1d;">
                    ${alerts.length} patient(s) currently exceed the 60-minute waiting threshold. Notify receptionist or reassign an available doctor.
                </div>
            </div>
            <span class="badge badge-high">${alerts.length} Active Alert(s)</span>
        </div>
        ${alerts.map((a) => `
            <div class="delay-alert-item">
                <div>
                    <span class="token-pill">${escapeHtml(a.token_number)}</span>
                    <strong>${escapeHtml(a.patient_name)}</strong> (${escapeHtml(a.patient_id)})
                    &middot; ${escapeHtml(displayDeptName(a.department))} &middot; ${escapeHtml(a.doctor_name)}
                    <div style="font-size:0.82rem;color:#991b1b;margin-top:0.2rem;">
                        <strong>Actual Wait:</strong> ${a.actual_wait_mins ?? 0} min &middot;
                        <strong>Est. Wait:</strong> ${a.estimated_wait_mins ?? 0} min &middot;
                        <strong>Reason:</strong> ${escapeHtml(a.delay_reason || "Queue wait > 60 minutes")}
                    </div>
                </div>
                <div style="display:flex;gap:0.4rem;align-items:center;flex-wrap:wrap;">
                    ${availDocs.length ? `
                        <select class="form-control" style="padding:0.25rem 0.5rem;font-size:0.8rem;" onchange="if(this.value) reassignDoctor(${a.id}, this.value)">
                            <option value="">Reassign to Available Doctor...</option>
                            ${availDocs.map((d) => `<option value="${escapeHtml(d.doctor_id)}">${escapeHtml(d.doctor_name)} (${escapeHtml(displayDeptName(d.department_name))})</option>`).join("")}
                        </select>
                    ` : ""}
                    <span class="badge ${a.receptionist_notified ? "badge-low" : "badge-high"}">
                        ${a.receptionist_notified ? "Receptionist Notified" : "Pending Notification"}
                    </span>
                </div>
            </div>
        `).join("")}
    `;
}

function renderDoctorAvailability(doctors) {
    const grid = document.getElementById("doctor-avail-grid");
    if (!doctors.length) {
        grid.innerHTML = `<div style="color:var(--ink-500);">No doctors matched the selected department.</div>`;
        return;
    }

    grid.innerHTML = doctors.map((d) => {
        const isLeave = d.status === "On Leave" || d.status === "Off Duty" || !Number(d.is_available);
        const cardCls = isLeave ? "doc-avail-card on-leave" : (d.status === "Busy" ? "doc-avail-card busy" : "doc-avail-card");
        return `
            <div class="${cardCls}">
                <div class="flex-between">
                    <strong>${escapeHtml(d.doctor_name)}</strong>
                    ${doctorStatusBadge(d.status, d.is_available)}
                </div>
                <div style="font-size:0.82rem;color:var(--ink-600);">
                    ${escapeHtml(displayDeptName(d.department_name))} &middot; ${escapeHtml(d.specialization)}
                </div>
                <div style="font-size:0.82rem;color:var(--ink-700);">
                    <strong>Current Patient:</strong> ${escapeHtml(d.current_patient_label || "None")}
                </div>
                <div style="font-size:0.82rem;color:var(--ink-700);">
                    <strong>Est. Availability:</strong> ${escapeHtml(d.estimated_available_time || "Now")}
                    &middot; <strong>Waiting:</strong> ${d.waiting_count || 0}
                </div>
                <div class="status-btn-group mt-1">
                    <button type="button" class="btn-status ${d.status === "Available" ? "current" : ""}" onclick="setDoctorAvailability('${escapeHtml(d.doctor_id)}', 'Available', 1)">Available</button>
                    <button type="button" class="btn-status ${d.status === "Busy" ? "current" : ""}" onclick="setDoctorAvailability('${escapeHtml(d.doctor_id)}', 'Busy', 1)">Busy</button>
                    <button type="button" class="btn-status danger ${d.status === "On Leave" ? "current" : ""}" onclick="setDoctorAvailability('${escapeHtml(d.doctor_id)}', 'On Leave', 0)">On Leave</button>
                </div>
            </div>
        `;
    }).join("");
}

function renderQueueTable(rows, doctors) {
    const tbody = document.getElementById("queue-table-body");
    if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="11" style="text-align:center;color:var(--ink-500);padding:1.5rem;">No patients match the current queue filters.</td></tr>`;
        return;
    }

    tbody.innerHTML = rows.map((q) => {
        const isDelayed = Number(q.delay_alert) === 1 || Number(q.actual_wait_mins || 0) > 60 || Number(q.estimated_wait_mins || 0) > 60;
        const isEmerg = Number(q.is_emergency) === 1 || q.priority_level === "Critical";
        const rowClass = isDelayed ? "row-delay" : (isEmerg ? "row-emergency" : "");
        const deptDocs = doctors.filter((d) => d.department_name === q.department);
        const docChoices = deptDocs.length ? deptDocs : doctors;

        const actualStr = q.actual_wait_mins !== null && q.actual_wait_mins !== undefined
            ? `${q.actual_wait_mins} min`
            : "0 min";
        const estStr = q.estimated_wait_mins !== null && q.estimated_wait_mins !== undefined
            ? `${q.estimated_wait_mins} min`
            : "0 min";

        return `
            <tr class="${rowClass}">
                <td><span class="token-pill">${escapeHtml(q.token_number)}</span></td>
                <td>
                    <strong>${escapeHtml(q.patient_name)}</strong>
                    <div style="font-size:0.78rem;color:var(--ink-500);">ID: ${escapeHtml(q.patient_id)} &middot; ${sourceBadge("queue", q.is_synthetic)}</div>
                </td>
                <td>
                    <strong>${escapeHtml(displayDeptName(q.department))}</strong>
                    ${q.treatment_name ? `<div style="margin-top:0.2rem;"><span class="treatment-id-pill">${escapeHtml(q.treatment_id || "OPD")}</span> <span style="font-size:0.76rem;color:var(--ink-700);">${escapeHtml(q.treatment_name)}</span></div>` : ""}
                </td>
                <td>${priorityBadge(q.priority_level, q.is_emergency)}</td>
                <td>
                    <select class="form-control" style="padding:0.25rem 0.45rem;font-size:0.82rem;min-width:135px;" onchange="reassignDoctor(${q.id}, this.value)">
                        ${docChoices.map((d) => `<option value="${escapeHtml(d.doctor_id)}" ${d.doctor_id === q.doctor_id ? "selected" : ""}>${escapeHtml(d.doctor_name)} (${escapeHtml(d.status)})</option>`).join("")}
                    </select>
                </td>
                <td>
                    <strong>${escapeHtml(q.arrival_time)}</strong>
                    <div style="font-size:0.76rem;color:var(--ink-500);">Appt: ${escapeHtml(q.appointment_time)}</div>
                </td>
                <td>
                    <strong>${actualStr}</strong>
                    <div style="font-size:0.75rem;color:var(--ink-500);">Elapsed</div>
                </td>
                <td><strong>${q.patients_ahead}</strong></td>
                <td>
                    <strong>${estStr}</strong>
                    <div style="font-size:0.75rem;color:var(--ink-500);">
                        Start: ${escapeHtml(q.estimated_start_time || "—")} &middot; ${escapeHtml((q.prediction_engine || "").includes("MATLAB") ? "MATLAB" : "Formula")}
                    </div>
                </td>
                <td>
                    ${queueStatusBadge(q.status)}
                    ${isDelayed ? `<div style="margin-top:0.25rem;"><span class="badge badge-high">DELAY &gt; 60 MIN</span><div style="font-size:0.74rem;color:#991b1b;margin-top:0.15rem;">${escapeHtml(q.delay_reason || "Wait threshold exceeded")}</div></div>` : ""}
                </td>
                <td>
                    <div class="status-btn-group">
                        <button type="button" class="btn-status ${q.status === "Waiting" ? "current" : ""}" onclick="updateQueueStatus(${q.id}, 'Waiting')">Waiting</button>
                        <button type="button" class="btn-status ${q.status === "In Consultation" ? "current" : ""}" onclick="updateQueueStatus(${q.id}, 'In Consultation')">In Consultation</button>
                        <button type="button" class="btn-status ${q.status === "Completed" ? "current" : ""}" onclick="dischargeQueuePatient(${q.id})">Discharge / Completed</button>
                        <button type="button" class="btn-status danger ${q.status === "Cancelled" ? "current" : ""}" onclick="updateQueueStatus(${q.id}, 'Cancelled')">Cancelled</button>
                    </div>
                </td>
            </tr>
        `;
    }).join("");
}

async function handleQueueCheckin(e) {
    e.preventDefault();
    const msg = document.getElementById("qc-feedback");
    msg.textContent = "Adding patient to queue...";
    msg.style.color = "var(--ink-600)";

    try {
        const isEmerg = Number(document.getElementById("qc-emerg").value || 0);
        const qcTreat = window.SmartOpdTreatments.getSelectedTreatmentPayload(document.getElementById("qc-treatment"));
        const res = await apiSend("/api/queue", "POST", {
            patient_id: document.getElementById("qc-pid").value.trim(),
            patient_name: document.getElementById("qc-name").value.trim(),
            department: document.getElementById("qc-dept").value,
            doctor_id: document.getElementById("qc-doctor").value,
            treatment_id: qcTreat.treatment_id,
            treatment_name: qcTreat.treatment_name,
            priority_level: document.getElementById("qc-priority").value,
            is_emergency: isEmerg,
            emergency_cases: isEmerg,
            appointment_time: document.getElementById("qc-appt").value,
            arrival_time: document.getElementById("qc-arr").value
        });
        msg.textContent = `${res.message} (Est. Wait: ${res.estimated_wait_mins} min)`;
        msg.style.color = "var(--green-700)";
        document.getElementById("qc-pid").value = "";
        document.getElementById("qc-name").value = "";
        await loadQueue();
        if (window.SmartOpdLive) {
            await window.SmartOpdLive.notifyLiveUpdate("queue_checkin");
        }
    } catch (err) {
        msg.textContent = err.message;
        msg.style.color = "var(--red-700)";
    }
}

async function dischargeQueuePatient(queueId) {
    await apiSend(`/api/queue/${queueId}/discharge`, "POST", {});
    await loadQueue();
    if (window.SmartOpdLive) {
        await window.SmartOpdLive.notifyLiveUpdate("patient_discharged");
    }
}

async function updateQueueStatus(queueId, newStatus) {
    await apiSend(`/api/queue/${queueId}/status`, "POST", { status: newStatus });
    await loadQueue();
    if (window.SmartOpdLive) {
        await window.SmartOpdLive.notifyLiveUpdate("queue_status_changed");
    }
}

async function reassignDoctor(queueId, newDoctorId) {
    await apiSend(`/api/queue/${queueId}`, "PATCH", { doctor_id: newDoctorId });
    await loadQueue();
    if (window.SmartOpdLive) {
        await window.SmartOpdLive.notifyLiveUpdate("doctor_reassigned");
    }
}

async function setDoctorAvailability(doctorId, status, isAvailable) {
    await apiSend(`/api/doctors/${encodeURIComponent(doctorId)}`, "PATCH", {
        status: status,
        is_available: isAvailable
    });
    await loadQueue();
    if (window.SmartOpdLive) {
        await window.SmartOpdLive.notifyLiveUpdate("doctor_availability_changed");
    }
}
<<<<<<< HEAD

// "New password" for a patient who has not signed in yet (lost slip, or account created elsewhere).
document.addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-newpw]");
    if (!btn) return;
    const msg = document.getElementById("iu-feedback");
    try {
        const res = await apiSend(`/api/doctor/issued-ids/${encodeURIComponent(btn.dataset.newpw)}/temporary-password`, "POST", {});
        msg.innerHTML = `<div class="alert alert-success" style="margin-top:0;">
            <strong>${escapeHtml(res.message)}</strong><br>User ID: <code>${escapeHtml(res.unique_id)}</code> &middot;
            Temporary password: <code>${escapeHtml(res.temporary_password)}</code> (valid ${escapeHtml(res.temp_password_valid_days)} days)
            <br><button type="button" class="btn btn-secondary btn-sm" id="iu-print-slip2" style="margin-top:0.5rem;">Print login slip</button></div>`;
        document.getElementById("iu-print-slip2").addEventListener("click", () => printCredentialSlip({
            name: res.patient_name, unique_id: res.unique_id,
            temporary_password: res.temporary_password, valid_days: res.temp_password_valid_days
        }));
        msg.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
        msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
    }
});
=======
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
