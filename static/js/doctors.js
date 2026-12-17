/* Doctor Management logic */

let departmentOptions = [];

document.addEventListener("DOMContentLoaded", async () => {
    const deptRes = await apiGet("/api/departments");
    departmentOptions = deptRes.departments.map((d) => d.name);

    const filterSel = document.getElementById("doc-dept-filter");
    const addSel = document.getElementById("doc-dept");
    departmentOptions.forEach((name) => {
        filterSel.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`);
<<<<<<< HEAD
        if (addSel) addSel.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`);
    });

    filterSel.addEventListener("change", loadDoctors);
    const addForm = document.getElementById("add-doctor-form"); // only rendered for the Head of Hospital
    if (addForm) addForm.addEventListener("submit", handleAddDoctor);
=======
        addSel.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`);
    });

    filterSel.addEventListener("change", loadDoctors);
    document.getElementById("add-doctor-form").addEventListener("submit", handleAddDoctor);
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
    await loadDoctors();
});

async function loadDoctors() {
    const dept = encodeURIComponent(document.getElementById("doc-dept-filter").value);
    const data = await apiGet(`/api/doctors?department=${dept}`);
    const doctors = data.doctors || [];

    document.getElementById("doctor-count-badge").textContent = `${doctors.length} Doctors`;
    const tbody = document.getElementById("doctors-table-body");

    tbody.innerHTML = doctors.map((d) => `
        <tr>
            <td><strong>${escapeHtml(d.doctor_id)}</strong></td>
            <td>${escapeHtml(d.doctor_name)}</td>
            <td>
                <select class="form-control" style="padding:0.3rem 0.5rem;font-size:0.84rem;" onchange="updateDoctor('${escapeHtml(d.doctor_id)}', { department_name: this.value })">
                    ${departmentOptions.map((opt) => `<option value="${escapeHtml(opt)}" ${opt === d.department_name ? "selected" : ""}>${escapeHtml(opt)}</option>`).join("")}
                </select>
            </td>
            <td>
                <select class="form-control" style="padding:0.3rem 0.5rem;font-size:0.84rem;" onchange="updateDoctor('${escapeHtml(d.doctor_id)}', { status: this.value })">
                    ${["Available", "Busy", "On Break", "On Leave", "Off Duty"].map((st) => `<option value="${st}" ${st === d.status ? "selected" : ""}>${st}</option>`).join("")}
                </select>
            </td>
            <td>
                <span class="badge ${d.is_available ? "badge-low" : "badge-high"}">${d.is_available ? "Available" : "Unavailable"}</span>
            </td>
            <td><strong>${d.current_queue_count}</strong></td>
            <td>${d.total_consultations}</td>
            <td>${d.avg_patient_wait_mins !== null ? `${d.avg_patient_wait_mins} min` : "—"}</td>
            <td>${d.actual_avg_consult_mins !== null ? `${d.actual_avg_consult_mins} min` : `${d.avg_consult_mins} min`}</td>
            <td>
                <button class="btn btn-secondary btn-sm" onclick="updateDoctor('${escapeHtml(d.doctor_id)}', { is_available: ${d.is_available ? 0 : 1} })">
                    ${d.is_available ? "Mark Unavailable" : "Mark Available"}
                </button>
            </td>
        </tr>
    `).join("");
}

async function handleAddDoctor(e) {
    e.preventDefault();
    const msg = document.getElementById("doc-form-msg");
    msg.textContent = "Adding doctor...";
<<<<<<< HEAD
    const docName = document.getElementById("doc-name").value.trim();
=======
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
    try {
        const res = await apiSend("/api/doctors", "POST", {
            doctor_name: document.getElementById("doc-name").value.trim(),
            department_name: document.getElementById("doc-dept").value,
            specialization: document.getElementById("doc-spec").value.trim(),
<<<<<<< HEAD
            email: document.getElementById("doc-email").value.trim(),
            status: document.getElementById("doc-status").value,
            max_daily_capacity: Number(document.getElementById("doc-cap").value || 30)
        });
        msg.textContent = res.message + " ";
        msg.style.color = "var(--green-700)";
        const printBtn = document.createElement("button");
        printBtn.type = "button";
        printBtn.className = "btn btn-secondary btn-sm";
        printBtn.textContent = "Print login slip";
        printBtn.addEventListener("click", () => printCredentialSlip({
            name: docName || res.doctor_id,
            unique_id: res.doctor_id, temporary_password: res.temporary_password
        }));
        msg.appendChild(printBtn);
=======
            status: document.getElementById("doc-status").value,
            max_daily_capacity: Number(document.getElementById("doc-cap").value || 30)
        });
        msg.textContent = res.message;
        msg.style.color = "var(--green-700)";
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
        document.getElementById("add-doctor-form").reset();
        await loadDoctors();
    } catch (err) {
        msg.textContent = err.message;
        msg.style.color = "var(--red-700)";
    }
}

async function updateDoctor(doctorId, payload) {
    await apiSend(`/api/doctors/${encodeURIComponent(doctorId)}`, "PATCH", payload);
    await loadDoctors();
}
