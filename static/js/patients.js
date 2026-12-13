/* Patient Management logic */

let allDoctors = [];

document.addEventListener("DOMContentLoaded", async () => {
    const now = new Date();
    const hhmm = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
    document.getElementById("reg-appt").value = hhmm;
    document.getElementById("reg-arrival").value = hhmm;

    await loadMetaOptions();
    await loadPatients();

    document.getElementById("reg-dept").addEventListener("change", () => {
        syncDoctorDropdown();
        syncTreatmentDropdown();
    });
    document.getElementById("search-btn").addEventListener("click", loadPatients);
    document.getElementById("filter-dept").addEventListener("change", loadPatients);
    document.getElementById("search-patient-id").addEventListener("keydown", (e) => {
        if (e.key === "Enter") loadPatients();
    });
    document.getElementById("close-history-btn").addEventListener("click", () => {
        document.getElementById("patient-history-panel").style.display = "none";
    });
    const toggleTBtn = document.getElementById("toggle-patients-treatments-btn");
    const closeTBtn = document.getElementById("close-patients-treatments-btn");
    if (toggleTBtn) {
        toggleTBtn.addEventListener("click", () => {
            const p = document.getElementById("patients-treatments-panel");
            p.style.display = p.style.display === "none" ? "block" : "none";
        });
    }
    if (closeTBtn) {
        closeTBtn.addEventListener("click", () => {
            document.getElementById("patients-treatments-panel").style.display = "none";
        });
    }
    document.getElementById("patient-register-form").addEventListener("submit", handleRegister);

    if (window.SmartOpdLive) {
        window.SmartOpdLive.onUpdate((_data, reason) => {
            if (["broadcast", "storage_ping"].includes(reason)) {
                loadPatients();
            }
        });
    }
});

async function loadMetaOptions() {
    const [deptRes, docRes, treatData] = await Promise.all([
        apiGet("/api/departments"),
        apiGet("/api/doctors"),
        window.SmartOpdTreatments.loadTreatmentsCatalog()
    ]);
    allDoctors = docRes.doctors || [];

    const regDept = document.getElementById("reg-dept");
    const filterDept = document.getElementById("filter-dept");
    const pTreatDept = document.getElementById("patient-treat-dept");

    deptRes.departments.forEach((d) => {
        regDept.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(d.name)}">${escapeHtml(d.name)}</option>`);
        filterDept.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(d.name)}">${escapeHtml(d.name)}</option>`);
    });
    (treatData.departments || []).forEach((g) => {
        if (pTreatDept) {
            pTreatDept.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(g.department)}">${escapeHtml(g.display_department)}</option>`);
        }
    });

    // Apply pre-selected treatment from landing showcase if present
    try {
        const pending = JSON.parse(sessionStorage.getItem("smart_opd_selected_treatment") || "null");
        if (pending && pending.department && [...regDept.options].some((o) => o.value === pending.department)) {
            regDept.value = pending.department;
        }
    } catch {
        // ignore storage errors
    }

    syncDoctorDropdown();
    syncTreatmentDropdown();

    try {
        const pending = JSON.parse(sessionStorage.getItem("smart_opd_selected_treatment") || "null");
        const tSel = document.getElementById("reg-treatment");
        if (pending && pending.treatment_id && tSel && [...tSel.options].some((o) => o.value === pending.treatment_id)) {
            tSel.value = pending.treatment_id;
        }
    } catch {
        // ignore storage errors
    }

    const ptCfg = {
        deptGridId: "patient-catalog-grid",
        servicesGridId: "patient-services-grid",
        deptCountId: "pt-count-depts",
        treatCountId: "pt-count-total",
        serviceCountId: "pt-count-services",
        deptFilterId: "patient-treat-dept",
        searchInputId: "patient-treat-search",
        onSelectTreatment: (sel) => {
            if ([...regDept.options].some((o) => o.value === sel.department)) {
                regDept.value = sel.department;
                syncDoctorDropdown();
                syncTreatmentDropdown();
            }
            const tSel = document.getElementById("reg-treatment");
            if (tSel) tSel.value = sel.treatment_id;
            const msgEl = document.getElementById("reg-feedback");
            if (msgEl) {
                msgEl.textContent = `Selected [${sel.treatment_id}] ${sel.treatment_name} (${sel.department})`;
                msgEl.style.color = "var(--teal-700)";
            }
            document.getElementById("patient-register-form").scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
    };
    window.SmartOpdTreatments.renderInteractiveDirectory(ptCfg);
    if (pTreatDept) pTreatDept.addEventListener("change", () => window.SmartOpdTreatments.renderInteractiveDirectory(ptCfg));
    const ptSearch = document.getElementById("patient-treat-search");
    if (ptSearch) ptSearch.addEventListener("input", () => window.SmartOpdTreatments.renderInteractiveDirectory(ptCfg));
}

function syncDoctorDropdown() {
    const selectedDept = document.getElementById("reg-dept").value;
    const docSel = document.getElementById("reg-doctor");
    const filtered = allDoctors.filter((d) => !selectedDept || d.department_name === selectedDept);
    docSel.innerHTML = filtered.map((d) =>
        `<option value="${escapeHtml(d.doctor_id)}">${escapeHtml(d.doctor_name)} (${escapeHtml(d.doctor_id)} &middot; ${escapeHtml(d.status)})</option>`
    ).join("");
}

function syncTreatmentDropdown() {
    const selectedDept = document.getElementById("reg-dept").value;
    const tSel = document.getElementById("reg-treatment");
    window.SmartOpdTreatments.populateTreatmentSelect(tSel, selectedDept, true);
}

async function handleRegister(e) {
    e.preventDefault();
    const msgEl = document.getElementById("reg-feedback");
    msgEl.textContent = "Registering patient...";
    msgEl.style.color = "var(--ink-600)";

    try {
        const isEmerg = Number(document.getElementById("reg-emerg").value || 0);
        const treatPayload = window.SmartOpdTreatments.getSelectedTreatmentPayload(document.getElementById("reg-treatment"));
        const res = await apiSend("/api/patients", "POST", {
            patient_name: document.getElementById("reg-name").value.trim(),
            department: document.getElementById("reg-dept").value,
            doctor_id: document.getElementById("reg-doctor").value,
            treatment_id: treatPayload.treatment_id,
            treatment_name: treatPayload.treatment_name,
            priority_level: document.getElementById("reg-priority").value,
            registration_type: document.getElementById("reg-type").value,
            payment_type: document.getElementById("reg-payment").value,
            appointment_time: document.getElementById("reg-appt").value,
            arrival_time: document.getElementById("reg-arrival").value,
            is_emergency: isEmerg,
            emergency_cases: isEmerg
        });
        msgEl.textContent = `${res.message} (Ahead: ${res.patients_ahead} | Est Wait: ${res.estimated_wait_mins} min | ${res.prediction_engine})`;
        msgEl.style.color = "var(--green-700)";
        document.getElementById("reg-name").value = "";
        await loadPatients();
        if (window.SmartOpdLive) {
            await window.SmartOpdLive.notifyLiveUpdate("patient_registered");
        }
    } catch (err) {
        msgEl.textContent = err.message;
        msgEl.style.color = "var(--red-700)";
    }
}

async function loadPatients() {
    const q = encodeURIComponent(document.getElementById("search-patient-id").value.trim());
    const dept = encodeURIComponent(document.getElementById("filter-dept").value);
    const data = await apiGet(`/api/patients?q=${q}&department=${dept}&limit=60`);

    document.getElementById("patients-total").textContent = data.total.toLocaleString();
    const tbody = document.getElementById("patients-table-body");
    if (!data.records.length) {
        tbody.innerHTML = `<tr><td colspan="10" style="text-align:center;color:var(--ink-500);">No matching patient records found.</td></tr>`;
        return;
    }

    tbody.innerHTML = data.records.map((r) => {
        const pStatus = r.patient_status || (r.queue_status === "Completed" ? "Discharged" : "Active");
        const isActive = pStatus === "Active";
        const statusBadge = isActive
            ? `<span class="badge badge-moderate">Active (${escapeHtml(r.queue_status)})</span>`
            : `<span class="badge badge-low">${escapeHtml(pStatus)}</span>`;
        const nameHint = r.patient_name && r.patient_name !== r.patient_id
            ? `<div style="font-size:0.78rem;color:var(--ink-500);">${escapeHtml(r.patient_name)}</div>`
            : "";
        const treatBadge = r.treatment_name
            ? `<div style="margin-top:0.2rem;"><span class="treatment-id-pill">${escapeHtml(r.treatment_id || "OPD")}</span> <span style="font-size:0.78rem;color:var(--ink-700);">${escapeHtml(r.treatment_name)}</span></div>`
            : "";
        return `
        <tr>
            <td><strong>${escapeHtml(r.patient_id)}</strong>${nameHint}</td>
            <td>${escapeHtml(r.visit_date)}</td>
            <td><strong>${escapeHtml(r.department)}</strong>${treatBadge}</td>
            <td>${escapeHtml(r.doctor_name)} <span style="color:var(--ink-400);font-size:0.8em;">(${escapeHtml(r.doctor_id)})</span></td>
            <td>${escapeHtml(r.checkin_time)} <div style="font-size:0.76rem;color:var(--ink-500);">Exit: ${escapeHtml(r.exit_time || "In OPD")}</div></td>
            <td>${r.patients_ahead}</td>
            <td>${r.total_wait_mins !== null ? `${r.total_wait_mins} min` : "Pending"}</td>
            <td>${statusBadge}</td>
            <td>${sourceBadge(r.data_source, 0)}</td>
            <td>
                <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
                    ${isActive ? `<button type="button" class="btn btn-primary btn-sm" onclick="dischargePatient('${escapeHtml(r.patient_id)}')">Discharge</button>` : ""}
                    <button type="button" class="btn btn-secondary btn-sm" onclick="viewHistory('${escapeHtml(r.patient_id)}')">History</button>
                </div>
            </td>
        </tr>`;
    }).join("");
}

async function dischargePatient(patientId) {
    const msgEl = document.getElementById("reg-feedback");
    try {
        const res = await apiSend(`/api/patients/${encodeURIComponent(patientId)}/discharge`, "POST", {});
        if (msgEl) {
            msgEl.textContent = res.message;
            msgEl.style.color = "var(--green-700)";
        }
        await loadPatients();
        if (window.SmartOpdLive) {
            await window.SmartOpdLive.notifyLiveUpdate("patient_discharged");
        }
    } catch (err) {
        if (msgEl) {
            msgEl.textContent = err.message;
            msgEl.style.color = "var(--red-700)";
        }
    }
}

async function viewHistory(patientId) {
    const panel = document.getElementById("patient-history-panel");
    const content = document.getElementById("history-content");
    document.getElementById("history-pid").textContent = patientId;
    panel.style.display = "block";
    content.innerHTML = "Loading patient history...";

    try {
        const data = await apiGet(`/api/patients/${encodeURIComponent(patientId)}`);
        const p = data.patient;
        content.innerHTML = `
            <p class="mb-2" style="font-size:0.92rem;color:var(--ink-700);">
                <strong>Patient:</strong> ${escapeHtml(p.patient_id)} &middot;
                <strong>Primary Department:</strong> ${escapeHtml(p.department)} &middot;
                <strong>Channel:</strong> ${escapeHtml(p.registration_type)} &middot;
                <strong>Payment:</strong> ${escapeHtml(p.payment_type)} &middot;
                ${sourceBadge(p.data_source, 0)}
            </p>
            <div class="table-wrap">
                <table>
                    <thead>
                        <tr><th>Visit Date</th><th>Shift</th><th>Doctor</th><th>Check-in</th><th>Doctor Entry</th><th>Exit</th><th>Patients Ahead</th><th>Total Wait</th><th>Consult</th></tr>
                    </thead>
                    <tbody>
                        ${data.visits.map((v) => `
                            <tr>
                                <td>${escapeHtml(v.visit_date)}</td>
                                <td>${escapeHtml(v.shift)}</td>
                                <td>${escapeHtml(v.doctor_name)}</td>
                                <td>${escapeHtml(v.checkin_time)}</td>
                                <td>${escapeHtml(v.doctor_entry_time || "—")}</td>
                                <td>${escapeHtml(v.exit_time || "—")}</td>
                                <td>${v.patients_ahead}</td>
                                <td>${v.total_wait_mins !== null ? `${v.total_wait_mins} min` : "Waiting"}</td>
                                <td>${v.consultation_duration_mins !== null ? `${v.consultation_duration_mins} min` : "—"}</td>
                            </tr>
                        `).join("")}
                    </tbody>
                </table>
            </div>
        `;
        panel.scrollIntoView({ behavior: "smooth" });
    } catch (err) {
        content.innerHTML = `<div class="alert alert-danger">${escapeHtml(err.message)}</div>`;
    }
}
