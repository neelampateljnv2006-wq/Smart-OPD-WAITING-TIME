/* Doctor Schedule Management UI */

let allSchedules = [];

document.addEventListener("DOMContentLoaded", async () => {
    const deptRes = await apiGet("/api/departments");
    const filterEl = document.getElementById("sch-dept-filter");
    deptRes.departments.forEach((d) => {
        filterEl.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(d.name)}">${escapeHtml(d.name)}</option>`);
    });

    await loadSchedules();

    document.getElementById("sch-doctor").addEventListener("change", populateSelectedSchedule);
    document.getElementById("lv-doctor").addEventListener("change", renderDoctorLeaves);
    filterEl.addEventListener("change", loadSchedules);
    document.getElementById("sch-form").addEventListener("submit", handleSaveSchedule);
    document.getElementById("leave-form").addEventListener("submit", handleAddLeave);
});

async function loadSchedules() {
    const dept = encodeURIComponent(document.getElementById("sch-dept-filter").value);
    const data = await apiGet(`/api/schedules?department=${dept}`);
    allSchedules = data.schedules || [];

    const docSel = document.getElementById("sch-doctor");
    const lvSel = document.getElementById("lv-doctor");
    const prevDoc = docSel.value;

    const u = window.SMART_OPD_USER || {};
    const optionsHtml = allSchedules.map((s) =>
        `<option value="${escapeHtml(s.doctor_id)}">${escapeHtml(s.doctor_name)} (${escapeHtml(s.department_name)})</option>`
    ).join("");
    docSel.innerHTML = optionsHtml;
    lvSel.innerHTML = optionsHtml;

    if (prevDoc && allSchedules.some((s) => s.doctor_id === prevDoc)) {
        docSel.value = prevDoc;
        lvSel.value = prevDoc;
    } else if (u.role === "doctor" && u.doctor_id && allSchedules.some((s) => s.doctor_id === u.doctor_id)) {
        docSel.value = u.doctor_id;
        lvSel.value = u.doctor_id;
    }

    populateSelectedSchedule();
    renderScheduleTable();
}

function populateSelectedSchedule() {
    const docId = document.getElementById("sch-doctor").value;
    const sch = allSchedules.find((s) => s.doctor_id === docId);
    if (!sch) return;
    document.getElementById("sch-days").value = sch.available_days || "Mon,Tue,Wed,Thu,Fri,Sat";
    document.getElementById("sch-start").value = sch.start_time || "09:00";
    document.getElementById("sch-end").value = sch.end_time || "17:00";
    document.getElementById("sch-brk-start").value = sch.break_start || "";
    document.getElementById("sch-brk-end").value = sch.break_end || "";
    document.getElementById("sch-dur").value = sch.slot_duration_mins || 16;
    document.getElementById("sch-cap").value = sch.daily_capacity || 24;
    document.getElementById("sch-phone").value = sch.contact_phone || "";
    document.getElementById("sch-email").value = sch.email || "";
    document.getElementById("lv-doctor").value = docId;
    renderDoctorLeaves();
}

function renderDoctorLeaves() {
    const docId = document.getElementById("lv-doctor").value;
    const sch = allSchedules.find((s) => s.doctor_id === docId);
    const box = document.getElementById("lv-list");
    const leaves = (sch && sch.leaves) || [];
    if (!leaves.length) {
        box.innerHTML = `<span style="color:var(--ink-500);font-size:0.86rem;">No upcoming leave dates marked for this doctor.</span>`;
        return;
    }
    box.innerHTML = leaves.map((lv) => `
        <span class="badge badge-high" style="gap:0.45rem;">
            ${escapeHtml(lv.leave_date)} (${escapeHtml(lv.reason)})
            <button type="button" style="border:none;background:transparent;color:inherit;font-weight:800;cursor:pointer;" onclick="removeLeave(${lv.id})">&times;</button>
        </span>
    `).join("");
}

function renderScheduleTable() {
    const tbody = document.getElementById("sch-table-body");
    tbody.innerHTML = allSchedules.map((s) => `
        <tr>
            <td><strong>${escapeHtml(s.doctor_name)}</strong><div style="font-size:0.76rem;color:var(--ink-500);">${escapeHtml(s.doctor_id)} &middot; ${escapeHtml(s.specialization)}</div></td>
            <td><strong>${escapeHtml(s.department_name)}</strong><div style="font-size:0.76rem;color:var(--ink-500);">${escapeHtml(s.contact_phone || "—")} &middot; ${escapeHtml(s.email || "—")}</div></td>
            <td><span class="badge badge-teal">${escapeHtml(s.available_days)}</span></td>
            <td><strong>${escapeHtml(s.start_time)} – ${escapeHtml(s.end_time)}</strong><div style="font-size:0.76rem;color:var(--ink-500);">Break: ${escapeHtml(s.break_start || "—")} – ${escapeHtml(s.break_end || "—")}</div></td>
            <td>${s.slot_duration_mins} min &middot; Cap <strong>${s.daily_capacity}</strong>/day</td>
            <td>${(s.leaves || []).length ? s.leaves.map((l) => `<span class="badge badge-high">${escapeHtml(l.leave_date)}</span>`).join(" ") : '<span class="badge badge-low">Active</span>'}</td>
        </tr>
    `).join("");
}

async function handleSaveSchedule(e) {
    e.preventDefault();
    const docId = document.getElementById("sch-doctor").value;
    const fb = document.getElementById("sch-feedback");
    fb.textContent = "Saving schedule...";
    try {
        const res = await apiSend(`/api/schedules/${encodeURIComponent(docId)}`, "PUT", {
            available_days: document.getElementById("sch-days").value.trim(),
            start_time: document.getElementById("sch-start").value,
            end_time: document.getElementById("sch-end").value,
            break_start: document.getElementById("sch-brk-start").value,
            break_end: document.getElementById("sch-brk-end").value,
            slot_duration_mins: Number(document.getElementById("sch-dur").value),
            daily_capacity: Number(document.getElementById("sch-cap").value),
            contact_phone: document.getElementById("sch-phone").value.trim(),
            email: document.getElementById("sch-email").value.trim(),
        });
        fb.textContent = res.message;
        fb.style.color = "var(--green-700)";
        await loadSchedules();
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

async function handleAddLeave(e) {
    e.preventDefault();
    const docId = document.getElementById("lv-doctor").value;
    const fb = document.getElementById("lv-feedback");
    try {
        const res = await apiSend(`/api/schedules/${encodeURIComponent(docId)}/leaves`, "POST", {
            leave_date: document.getElementById("lv-date").value,
            reason: document.getElementById("lv-reason").value.trim() || "Doctor Leave",
        });
        fb.textContent = res.message;
        fb.style.color = "var(--green-700)";
        document.getElementById("lv-reason").value = "";
        await loadSchedules();
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

async function removeLeave(leaveId) {
    await apiSend(`/api/schedules/leaves/${leaveId}`, "DELETE", {});
    await loadSchedules();
}
