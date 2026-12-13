/* Digital Patient Medical History Frontend Logic */

let activePatientId = "";

document.addEventListener("DOMContentLoaded", async () => {
    const user = window.SMART_OPD_USER || {};
    if (user.role === "patient") {
        activePatientId = user.unique_id;
        await loadMedicalHistory(activePatientId);
    } else {
        const params = new URLSearchParams(window.location.search);
        const initialPid = params.get("patient_id") || "";
        await searchPatients();
        if (initialPid) {
            await loadMedicalHistory(initialPid);
        }
        const sBtn = document.getElementById("mr-search-btn");
        const sInp = document.getElementById("mr-search-input");
        if (sBtn) sBtn.addEventListener("click", searchPatients);
        if (sInp) sInp.addEventListener("keydown", (e) => { if (e.key === "Enter") searchPatients(); });
    }

    document.getElementById("mr-profile-form").addEventListener("submit", handleSaveProfile);
    const cForm = document.getElementById("mr-consult-form");
    if (cForm) cForm.addEventListener("submit", handleSaveConsultation);
    const uForm = document.getElementById("mr-upload-form");
    if (uForm) uForm.addEventListener("submit", handleUploadReport);
});

async function searchPatients() {
    const qEl = document.getElementById("mr-search-input");
    const box = document.getElementById("mr-search-results");
    if (!box) return;
    const q = encodeURIComponent((qEl && qEl.value.trim()) || "");
    const data = await apiGet(`/api/medical-records/search?q=${q}`);
    const list = data.patients || [];
    if (!list.length) {
        box.innerHTML = `<span style="color:var(--ink-500);">No matching patients found.</span>`;
        return;
    }
    box.innerHTML = list.slice(0, 12).map((p) => `
        <button type="button" class="dept-tab ${activePatientId === p.patient_id ? "active" : ""}" onclick="loadMedicalHistory('${escapeHtml(p.patient_id)}')">
            <span>${escapeHtml(p.patient_name)} (${escapeHtml(p.patient_id)})</span>
            <span class="tab-count">${escapeHtml(p.department)}</span>
        </button>
    `).join("");
    if (!activePatientId && list.length) {
        await loadMedicalHistory(list[0].patient_id);
    }
}

async function loadMedicalHistory(pid) {
    if (!pid) return;
    activePatientId = pid;
    const data = await apiGet(`/api/medical-records/${encodeURIComponent(pid)}`);
    const p = data.patient || {};
    const pr = data.profile || {};
    const c = data.consent || {};

    document.getElementById("mr-patient-title").textContent = `${p.patient_name || pid} (${p.patient_id})`;
    document.getElementById("mr-patient-meta").textContent =
        `Primary Dept: ${p.department || "—"} · Assigned Doctor: ${p.doctor_name || "—"}`;
    const cBadge = document.getElementById("mr-consent-badge");
    cBadge.textContent = Number(c.consent_given) ? "Consent: Recorded" : "Consent: Pending";
    cBadge.className = `badge ${Number(c.consent_given) ? "badge-low" : "badge-moderate"}`;

    document.getElementById("mp-phone").value = pr.contact_phone || "";
    document.getElementById("mp-email").value = pr.email || "";
    document.getElementById("mp-age").value = pr.age !== null && pr.age !== undefined ? pr.age : "";
    document.getElementById("mp-dob").value = pr.date_of_birth || "";
    document.getElementById("mp-blood").value = pr.blood_group || "";
    document.getElementById("mp-emerg").value = pr.emergency_contact || "";
    document.getElementById("mp-allergies").value = pr.allergies || "None Recorded";
    document.getElementById("mp-conditions").value = pr.chronic_conditions || "None Recorded";

    // Reports
    const rBody = document.getElementById("mr-reports-body");
    const reps = data.medical_reports || [];
    rBody.innerHTML = reps.length ? reps.map((r) => `
        <tr>
            <td><span class="token-pill">${escapeHtml(r.report_ref)}</span></td>
            <td><strong>${escapeHtml(r.title)}</strong><div style="font-size:0.76rem;color:var(--ink-500);">${escapeHtml(r.report_type)} · ${escapeHtml(r.original_filename)}</div></td>
            <td>${escapeHtml((r.created_at || "").slice(0, 10))}</td>
            <td><a class="btn btn-secondary btn-sm" href="/api/medical-records/reports/${r.id}/download">Download</a></td>
        </tr>
    `).join("") : `<tr><td colspan="4" style="text-align:center;color:var(--ink-500);">No uploaded medical reports yet.</td></tr>`;

    // Lab Requests
    const lBody = document.getElementById("mr-labs-body");
    const labs = data.lab_requests || [];
    lBody.innerHTML = labs.length ? labs.map((l) => `
        <tr>
            <td><span class="token-pill">${escapeHtml(l.request_ref)}</span></td>
            <td><strong>${escapeHtml(l.test_name)}</strong></td>
            <td><span class="badge badge-info">${escapeHtml(l.status)}</span></td>
            <td>${l.report_stored_filename ? `<a class="btn btn-secondary btn-sm" href="/api/laboratory/requests/${l.id}/download">Report</a>` : escapeHtml(l.result_summary || "Pending")}</td>
        </tr>
    `).join("") : `<tr><td colspan="4" style="text-align:center;color:var(--ink-500);">No laboratory records available.</td></tr>`;

    // Consultations
    const cBody = document.getElementById("mr-consults-body");
    const cons = data.consultations || [];
    cBody.innerHTML = cons.length ? cons.map((cn) => `
        <tr>
            <td><span class="token-pill">${escapeHtml(cn.consultation_ref)}</span><div style="font-size:0.76rem;">${escapeHtml(cn.visit_date)}</div></td>
            <td><strong>${escapeHtml(cn.doctor_name)}</strong><div>${escapeHtml(cn.department)}</div></td>
            <td><strong>${escapeHtml(cn.diagnosis)}</strong><div style="font-size:0.8rem;color:var(--ink-600);">${escapeHtml(cn.chief_complaint || "")} ${escapeHtml(cn.clinical_notes || "")}</div></td>
            <td>${cn.follow_up_date ? `<span class="badge badge-teal">${escapeHtml(cn.follow_up_date)}</span>` : "—"}</td>
        </tr>
    `).join("") : `<tr><td colspan="4" style="text-align:center;color:var(--ink-500);">No digital consultation records entered yet.</td></tr>`;

    // Prescriptions
    const rxBody = document.getElementById("mr-rx-body");
    const rxs = data.prescriptions || [];
    rxBody.innerHTML = rxs.length ? rxs.map((rx) => `
        <tr>
            <td><span class="token-pill">${escapeHtml(rx.prescription_ref)}</span></td>
            <td>${escapeHtml(rx.doctor_name)}</td>
            <td>${(rx.items || []).map((it) => `<div><strong>${escapeHtml(it.medicine_name)}</strong> (${escapeHtml(it.dosage)} &times; ${it.quantity})</div>`).join("")}</td>
            <td><span class="badge ${rx.status === "Dispensed" ? "badge-low" : "badge-teal"}">${escapeHtml(rx.status)}</span></td>
        </tr>
    `).join("") : `<tr><td colspan="4" style="text-align:center;color:var(--ink-500);">No prescriptions issued yet.</td></tr>`;

    // Visits
    const vBody = document.getElementById("mr-visits-body");
    const visits = data.visits || [];
    vBody.innerHTML = visits.length ? visits.map((v) => `
        <tr>
            <td><strong>${escapeHtml(v.visit_date)}</strong></td>
            <td><strong>${escapeHtml(v.department)}</strong>${v.treatment_name ? `<div><span class="treatment-id-pill">${escapeHtml(v.treatment_id || "OPD")}</span> ${escapeHtml(v.treatment_name)}</div>` : ""}</td>
            <td>${escapeHtml(v.doctor_name)}</td>
            <td>${escapeHtml(v.checkin_time)} &rarr; ${escapeHtml(v.exit_time || "In OPD")}</td>
            <td>${v.total_wait_mins !== null ? `${v.total_wait_mins} min` : "Waiting"}</td>
            <td><span class="badge badge-low">${escapeHtml(v.patient_status || v.queue_status)}</span></td>
        </tr>
    `).join("") : `<tr><td colspan="6" style="text-align:center;color:var(--ink-500);">No outpatient visits found.</td></tr>`;

    document.querySelectorAll("#mr-search-results .dept-tab").forEach((el) => {
        el.classList.toggle("active", el.textContent.includes(`(${pid})`));
    });
}

async function handleSaveProfile(e) {
    e.preventDefault();
    if (!activePatientId) return;
    const fb = document.getElementById("mp-feedback");
    fb.textContent = "Saving profile...";
    try {
        await apiSend(`/api/medical-records/${encodeURIComponent(activePatientId)}/profile`, "PUT", {
            contact_phone: document.getElementById("mp-phone").value.trim(),
            email: document.getElementById("mp-email").value.trim(),
            age: document.getElementById("mp-age").value,
            date_of_birth: document.getElementById("mp-dob").value,
            blood_group: document.getElementById("mp-blood").value,
            emergency_contact: document.getElementById("mp-emerg").value.trim(),
            allergies: document.getElementById("mp-allergies").value.trim(),
            chronic_conditions: document.getElementById("mp-conditions").value.trim(),
        });
        fb.textContent = "Saved!";
        fb.style.color = "var(--green-700)";
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

async function handleSaveConsultation(e) {
    e.preventDefault();
    if (!activePatientId) return;
    const fb = document.getElementById("mc-feedback");
    fb.textContent = "Saving consultation...";
    const medName = document.getElementById("rx-med-name").value.trim();
    const rxItems = medName ? [{
        medicine_name: medName,
        dosage: document.getElementById("rx-dosage").value.trim() || "1 tab",
        quantity: Number(document.getElementById("rx-qty").value || 10),
    }] : [];
    try {
        const res = await apiSend(`/api/medical-records/${encodeURIComponent(activePatientId)}/consultations`, "POST", {
            chief_complaint: document.getElementById("mc-complaint").value.trim(),
            diagnosis: document.getElementById("mc-diagnosis").value.trim(),
            follow_up_date: document.getElementById("mc-followup").value,
            clinical_notes: document.getElementById("mc-notes").value.trim(),
            prescription_items: rxItems,
        });
        fb.textContent = res.message;
        fb.style.color = "var(--green-700)";
        document.getElementById("mr-consult-form").reset();
        await loadMedicalHistory(activePatientId);
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

async function handleUploadReport(e) {
    e.preventDefault();
    if (!activePatientId) return;
    const fb = document.getElementById("rep-feedback");
    const fileInput = document.getElementById("rep-file");
    if (!fileInput.files || !fileInput.files.length) return;
    const formData = new FormData();
    formData.append("title", document.getElementById("rep-title").value.trim());
    formData.append("report_type", document.getElementById("rep-type").value);
    formData.append("file", fileInput.files[0]);

    fb.textContent = "Uploading report...";
    try {
        const res = await fetch(`/api/medical-records/${encodeURIComponent(activePatientId)}/reports`, {
            method: "POST",
            body: formData,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Upload failed");
        fb.textContent = data.message;
        fb.style.color = "var(--green-700)";
        document.getElementById("mr-upload-form").reset();
        await loadMedicalHistory(activePatientId);
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}
