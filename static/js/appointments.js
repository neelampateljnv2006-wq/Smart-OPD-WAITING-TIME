/* Online Appointment Booking & Schedule Slot Selector */

let apDoctors = [];

document.addEventListener("DOMContentLoaded", async () => {
    await initAppointmentMeta();
    await loadAppointments();

    document.getElementById("ap-dept").addEventListener("change", () => {
        syncApDoctors();
        syncApTreatments();
        loadDoctorSlots();
    });
    document.getElementById("ap-doctor").addEventListener("change", loadDoctorSlots);
    document.getElementById("ap-date").addEventListener("change", () => loadDoctorSlots(document.getElementById("ap-date").value));
    document.getElementById("book-appointment-form").addEventListener("submit", handleBookAppointment);
    document.getElementById("reschedule-form").addEventListener("submit", handleRescheduleSubmit);
    document.getElementById("rs-date").addEventListener("change", loadRescheduleSlots);

    document.getElementById("ap-filter-btn").addEventListener("click", loadAppointments);
    document.getElementById("ap-filter-dept").addEventListener("change", loadAppointments);
    document.getElementById("ap-filter-status").addEventListener("change", loadAppointments);
    document.getElementById("ap-filter-date").addEventListener("change", loadAppointments);
    document.getElementById("ap-search").addEventListener("keydown", (e) => {
        if (e.key === "Enter") loadAppointments();
    });
});

async function initAppointmentMeta() {
    const [deptRes, docRes, treatData] = await Promise.all([
        apiGet("/api/departments"),
        apiGet("/api/doctors"),
        window.SmartOpdTreatments.loadTreatmentsCatalog()
    ]);
    apDoctors = docRes.doctors || [];

    const deptSel = document.getElementById("ap-dept");
    const filterDept = document.getElementById("ap-filter-dept");
    deptRes.departments.forEach((d) => {
        deptSel.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(d.name)}">${escapeHtml(d.name)}</option>`);
        filterDept.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(d.name)}">${escapeHtml(d.name)}</option>`);
    });

    const filterSt = document.getElementById("ap-filter-status");
    ["Scheduled", "Confirmed", "Checked In", "In Consultation", "Completed", "Cancelled", "No Show"].forEach((s) => {
        filterSt.insertAdjacentHTML("beforeend", `<option value="${s}">${s}</option>`);
    });

    try {
        const pending = JSON.parse(sessionStorage.getItem("smart_opd_selected_treatment") || "null");
        if (pending && pending.department && [...deptSel.options].some((o) => o.value === pending.department)) {
            deptSel.value = pending.department;
        }
    } catch {
        // ignore storage restrictions
    }

    syncApDoctors();
    syncApTreatments();
    await loadDoctorSlots();
    void treatData;
}

function syncApDoctors() {
    const dept = document.getElementById("ap-dept").value;
    const sel = document.getElementById("ap-doctor");
    const filtered = apDoctors.filter((d) => !dept || d.department_name === dept);
    sel.innerHTML = filtered.map((d) =>
        `<option value="${escapeHtml(d.doctor_id)}">${escapeHtml(d.doctor_name)} (${escapeHtml(d.doctor_id)} &middot; ${escapeHtml(d.status)})</option>`
    ).join("");
}

function syncApTreatments() {
    const dept = document.getElementById("ap-dept").value;
    const tSel = document.getElementById("ap-treatment");
    window.SmartOpdTreatments.populateTreatmentSelect(tSel, dept, true);
}

async function loadDoctorSlots(explicitDate) {
    const docId = document.getElementById("ap-doctor").value;
    if (!docId) return;
    const qs = new URLSearchParams({ doctor_id: docId });
    if (explicitDate) qs.set("date", explicitDate);
    const data = await apiGet(`/api/appointments/slots?${qs.toString()}`);

    const dateSel = document.getElementById("ap-date");
    const strip = document.getElementById("ap-dates-strip");
    const dates = data.available_dates || [];
    dateSel.innerHTML = dates.map((d) =>
        `<option value="${escapeHtml(d.date)}" ${d.date === data.date ? "selected" : ""} ${!d.is_available ? "disabled" : ""}>${escapeHtml(d.date)} (${escapeHtml(d.day)})${!d.is_available ? ` — ${escapeHtml(d.reason || "Off")}` : ""}</option>`
    ).join("");

    strip.innerHTML = dates.slice(0, 7).map((d) => `
        <button type="button"
                class="dept-tab ${d.date === data.date ? "active" : ""}"
                style="${!d.is_available ? "opacity:0.45;cursor:not-allowed;" : ""}"
                ${!d.is_available ? "disabled" : ""}
                onclick="loadDoctorSlots('${escapeHtml(d.date)}')">
            ${escapeHtml(d.day)} ${escapeHtml(d.date.slice(5))}
        </button>
    `).join("");

    const doc = data.doctor || {};
    document.getElementById("ap-slot-meta").textContent =
        `${doc.doctor_name || docId} · Working ${doc.start_time || "09:00"}–${doc.end_time || "17:00"} · Consult ${doc.slot_duration_mins || 16}m`;

    const slots = data.slots || [];
    const openCount = slots.filter((s) => s.available).length;
    document.getElementById("ap-cap-badge").textContent = `${openCount} Open · Cap Left: ${data.remaining_capacity ?? 0}`;

    const grid = document.getElementById("ap-slots-grid");
    const chosenTime = document.getElementById("ap-time");
    chosenTime.value = "";

    if (data.unavailable_reason && !slots.length) {
        grid.innerHTML = `<div class="alert alert-warning" style="grid-column:1/-1;margin-top:0;">${escapeHtml(data.unavailable_reason)}</div>`;
        return;
    }
    if (!slots.length) {
        grid.innerHTML = `<div style="grid-column:1/-1;color:var(--ink-500);">No open slots available on ${escapeHtml(data.date)}.</div>`;
        return;
    }

    grid.innerHTML = slots.map((s) => {
        if (!s.available) {
            return `<button type="button" class="btn btn-secondary btn-sm" disabled style="opacity:0.45;cursor:not-allowed;" title="${escapeHtml(s.status)}">${escapeHtml(s.time)} (${escapeHtml(s.status)})</button>`;
        }
        return `<button type="button" class="btn btn-secondary btn-sm slot-open-btn" data-time="${escapeHtml(s.time)}">${escapeHtml(s.time)}</button>`;
    }).join("");

    document.querySelectorAll(".slot-open-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
            document.querySelectorAll(".slot-open-btn").forEach((b) => b.classList.remove("btn-primary"));
            btn.classList.add("btn-primary");
            chosenTime.value = btn.dataset.time;
        });
    });
}

async function handleBookAppointment(e) {
    e.preventDefault();
    const fb = document.getElementById("ap-feedback");
    const slotTime = document.getElementById("ap-time").value.trim();
    if (!slotTime) {
        fb.textContent = "Please click an available time slot on the right.";
        fb.style.color = "var(--red-700)";
        return;
    }
    fb.textContent = "Booking appointment...";
    fb.style.color = "var(--ink-600)";

    try {
        const treat = window.SmartOpdTreatments.getSelectedTreatmentPayload(document.getElementById("ap-treatment"));
        const payload = {
            department: document.getElementById("ap-dept").value,
            doctor_id: document.getElementById("ap-doctor").value,
            treatment_id: treat.treatment_id,
            treatment_name: treat.treatment_name,
            visit_type: document.getElementById("ap-type").value,
            appointment_date: document.getElementById("ap-date").value,
            appointment_time: slotTime,
            reason: document.getElementById("ap-reason").value.trim(),
        };
        const pidEl = document.getElementById("ap-pid");
        const pnameEl = document.getElementById("ap-pname");
        if (pidEl) payload.patient_id = pidEl.value.trim();
        if (pnameEl) payload.patient_name = pnameEl.value.trim();

        const res = await apiSend("/api/appointments", "POST", payload);
        fb.innerHTML = `<span style="color:var(--green-700);font-weight:700;">${escapeHtml(res.message)}</span>`;
        document.getElementById("ap-reason").value = "";
        if (pidEl) pidEl.value = "";
        if (pnameEl) pnameEl.value = "";
        await Promise.all([loadDoctorSlots(payload.appointment_date), loadAppointments()]);
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

function apptStatusBadge(st) {
    if (st === "Completed" || st === "Confirmed") return `<span class="badge badge-low">${escapeHtml(st)}</span>`;
    if (st === "Checked In" || st === "In Consultation") return `<span class="badge badge-teal">${escapeHtml(st)}</span>`;
    if (st === "Scheduled") return `<span class="badge badge-info">${escapeHtml(st)}</span>`;
    if (st === "Cancelled" || st === "No Show") return `<span class="badge badge-high">${escapeHtml(st)}</span>`;
    return `<span class="badge badge-muted">${escapeHtml(st)}</span>`;
}

async function loadAppointments() {
    const params = new URLSearchParams({
        q: document.getElementById("ap-search").value.trim(),
        department: document.getElementById("ap-filter-dept").value,
        status: document.getElementById("ap-filter-status").value,
        date: document.getElementById("ap-filter-date").value,
    });
    const data = await apiGet(`/api/appointments?${params.toString()}`);
    const rows = data.appointments || [];
    document.getElementById("ap-total-count").textContent = rows.length;
    const tbody = document.getElementById("ap-table-body");

    if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;color:var(--ink-500);">No appointments found.</td></tr>`;
        return;
    }

    const isStaff = ["admin", "doctor", "receptionist"].includes(window.SMART_OPD_ROLE);
    tbody.innerHTML = rows.map((a) => {
        const canResched = !["Checked In", "In Consultation", "Completed", "Cancelled"].includes(a.status);
        const canCancel = !["Completed", "Cancelled"].includes(a.status);
        const treatHtml = a.treatment_name
            ? `<div style="margin-top:0.2rem;"><span class="treatment-id-pill">${escapeHtml(a.treatment_id || "OPD")}</span> <span style="font-size:0.76rem;">${escapeHtml(a.treatment_name)}</span></div>`
            : "";

        return `
            <tr>
                <td><span class="token-pill">${escapeHtml(a.booking_ref)}</span></td>
                <td><strong>${escapeHtml(a.patient_name)}</strong><div style="font-size:0.76rem;color:var(--ink-500);">${escapeHtml(a.patient_id)}</div></td>
                <td><strong>${escapeHtml(a.department)}</strong>${treatHtml}</td>
                <td>${escapeHtml(a.doctor_name)}</td>
                <td><strong>${escapeHtml(a.appointment_date)}</strong><div>${escapeHtml(a.appointment_time)} (${escapeHtml(a.visit_type)})</div></td>
                <td>${apptStatusBadge(a.status)}</td>
                <td>${a.token_number ? `<span class="token-pill">${escapeHtml(a.token_number)}</span>` : "—"}</td>
                <td>
                    <div class="status-btn-group">
                        ${isStaff && a.status === "Scheduled" ? `<button type="button" class="btn-status" onclick="changeApptStatus(${a.id}, 'Confirmed')">Confirm</button>` : ""}
                        ${isStaff && (a.status === "Scheduled" || a.status === "Confirmed") ? `<button type="button" class="btn-status current" onclick="checkinAppt(${a.id})">Check In</button>` : ""}
                        ${isStaff && a.status === "Confirmed" ? `<button type="button" class="btn-status danger" onclick="changeApptStatus(${a.id}, 'No Show')">No Show</button>` : ""}
                        ${canResched ? `<button type="button" class="btn-status" onclick="openReschedule(${a.id}, '${escapeHtml(a.booking_ref)}', '${escapeHtml(a.doctor_id)}', '${escapeHtml(a.appointment_date)}')">Reschedule</button>` : ""}
                        ${canCancel ? `<button type="button" class="btn-status danger" onclick="changeApptStatus(${a.id}, 'Cancelled')">Cancel</button>` : ""}
                    </div>
                </td>
            </tr>
        `;
    }).join("");
}

async function changeApptStatus(id, status) {
    await apiSend(`/api/appointments/${id}/status`, "POST", { status });
    await Promise.all([loadAppointments(), loadDoctorSlots(document.getElementById("ap-date").value)]);
}

async function checkinAppt(id) {
    const res = await apiSend(`/api/appointments/${id}/checkin`, "POST", {});
    document.getElementById("ap-feedback").innerHTML = `<span style="color:var(--green-700);font-weight:700;">${escapeHtml(res.message)}</span>`;
    await loadAppointments();
    if (window.SmartOpdLive) await window.SmartOpdLive.notifyLiveUpdate("appointment_checked_in");
}

async function openReschedule(id, ref, docId, curDate) {
    document.getElementById("rs-id").value = id;
    document.getElementById("rs-ref").textContent = ref;
    document.getElementById("rs-doc-id").value = docId;
    document.getElementById("rs-date").value = curDate;
    document.getElementById("rs-feedback").textContent = "";
    document.getElementById("reschedule-panel").style.display = "block";
    await loadRescheduleSlots();
}

async function loadRescheduleSlots() {
    const docId = document.getElementById("rs-doc-id").value;
    const dStr = document.getElementById("rs-date").value;
    if (!docId || !dStr) return;
    const data = await apiGet(`/api/appointments/slots?doctor_id=${encodeURIComponent(docId)}&date=${encodeURIComponent(dStr)}`);
    const open = (data.slots || []).filter((s) => s.available);
    const sel = document.getElementById("rs-time");
    sel.innerHTML = open.length
        ? open.map((s) => `<option value="${escapeHtml(s.time)}">${escapeHtml(s.time)}</option>`).join("")
        : `<option value="">No open slots on ${escapeHtml(dStr)}</option>`;
}

async function handleRescheduleSubmit(e) {
    e.preventDefault();
    const id = document.getElementById("rs-id").value;
    const dStr = document.getElementById("rs-date").value;
    const tStr = document.getElementById("rs-time").value;
    const fb = document.getElementById("rs-feedback");
    if (!tStr) {
        fb.textContent = "Select a valid open time slot.";
        fb.style.color = "var(--red-700)";
        return;
    }
    try {
        const res = await apiSend(`/api/appointments/${id}/reschedule`, "POST", {
            appointment_date: dStr,
            appointment_time: tStr
        });
        fb.textContent = res.message;
        fb.style.color = "var(--green-700)";
        document.getElementById("reschedule-panel").style.display = "none";
        await Promise.all([loadAppointments(), loadDoctorSlots(document.getElementById("ap-date").value)]);
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}
