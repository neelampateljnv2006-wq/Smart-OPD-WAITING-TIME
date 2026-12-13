/* Waiting Time Prediction logic (Strict MATLAB Execution via Flask API) */

let predDoctors = [];

document.addEventListener("DOMContentLoaded", async () => {
    const [deptRes, docRes] = await Promise.all([apiGet("/api/departments"), apiGet("/api/doctors")]);
    predDoctors = docRes.doctors || [];

    const deptSel = document.getElementById("pred-dept");
    deptRes.departments.forEach((d) => {
        deptSel.insertAdjacentHTML("beforeend", `<option value="${escapeHtml(d.name)}">${escapeHtml(d.name)}</option>`);
    });

    deptSel.addEventListener("change", syncPredDoctors);
    document.getElementById("pred-doctor").addEventListener("change", syncDoctorDefaults);
    syncPredDoctors();

    document.getElementById("prediction-form").addEventListener("submit", handlePredict);
    document.getElementById("refresh-pred-logs").addEventListener("click", loadPredictionLogs);
    await loadPredictionLogs();

    if (window.SmartOpdLive) {
        window.SmartOpdLive.onUpdate((_data, reason) => {
            if (["broadcast", "storage_ping"].includes(reason)) {
                loadPredictionLogs();
            }
        });
    }
});

function syncPredDoctors() {
    const dept = document.getElementById("pred-dept").value;
    const docSel = document.getElementById("pred-doctor");
    const list = predDoctors.filter((d) => !dept || d.department_name === dept);
    docSel.innerHTML = list.map((d) =>
        `<option value="${escapeHtml(d.doctor_id)}">${escapeHtml(d.doctor_id)} — ${escapeHtml(d.doctor_name)}</option>`
    ).join("");
    syncDoctorDefaults();
}

function syncDoctorDefaults() {
    const docId = document.getElementById("pred-doctor").value;
    const doc = predDoctors.find((d) => d.doctor_id === docId);
    if (!doc) return;
    document.getElementById("pred-doc-status").value = doc.status === "Off Duty" ? "Busy" : doc.status;
    document.getElementById("pred-doc-avail").value = String(doc.is_available);
    document.getElementById("pred-consult").value = Math.round(doc.avg_consult_mins || 16);
    if (doc.current_queue_count !== undefined) {
        document.getElementById("pred-ahead").value = doc.current_queue_count;
    }
}

async function handlePredict(e) {
    e.preventDefault();
    const out = document.getElementById("pred-output-area");
    const badge = document.getElementById("pred-model-badge");
    const btn = document.getElementById("predict-btn");

    btn.disabled = true;
    btn.textContent = "Running MATLAB Prediction...";
    badge.className = "badge badge-info";
    badge.textContent = "Executing MATLAB";

    try {
        const res = await apiSend("/api/predict", "POST", {
            department: document.getElementById("pred-dept").value,
            doctor_id: document.getElementById("pred-doctor").value,
            appointment_time: document.getElementById("pred-appt").value,
            arrival_time: document.getElementById("pred-arrival").value,
            patients_ahead: Number(document.getElementById("pred-ahead").value),
            doctor_status: document.getElementById("pred-doc-status").value,
            doctor_availability: Number(document.getElementById("pred-doc-avail").value),
            emergency_cases: Number(document.getElementById("pred-emerg").value),
            expected_consult_mins: Number(document.getElementById("pred-consult").value)
        });

        badge.className = res.is_fallback ? "badge badge-moderate" : "badge badge-teal";
        badge.textContent = res.is_fallback ? `Fallback: ${res.model_used}` : `MATLAB: ${res.model_used}`;

        out.innerHTML = `
            <div style="display:grid;gap:1rem;">
                <div>
                    <div class="kpi-label">Predicted Waiting Time</div>
                    <div class="pred-big">${res.predicted_wait_mins} minutes</div>
                    <div style="color:var(--ink-600);font-weight:600;margin-top:0.25rem;">
                        Estimated Duration: ${escapeHtml(res.formatted_duration || formatDuration(res.predicted_wait_mins))}
                    </div>
                </div>
                <div class="grid-2">
                    <div style="padding:0.85rem;background:#f8fafc;border-radius:8px;border:1px solid var(--border);">
                        <div class="kpi-label">Expected Consultation Start</div>
                        <div style="font-size:1.35rem;font-weight:700;color:var(--ink-900);margin-top:0.2rem;">
                            ${escapeHtml(res.expected_consultation_start_time)}
                        </div>
                    </div>
                    <div style="padding:0.85rem;background:#f8fafc;border-radius:8px;border:1px solid var(--border);">
                        <div class="kpi-label">Waiting Category</div>
                        <div style="margin-top:0.35rem;">${waitCategoryBadge(res.wait_category)}</div>
                    </div>
                </div>
            </div>
        `;
    } catch (err) {
        badge.className = "badge badge-high";
        badge.textContent = err.status === 503 ? "MATLAB Required" : "Error";

        const ms = (err.payload && err.payload.matlab_status) || {};
        out.innerHTML = `
            <div class="alert alert-warning" style="margin-top:0;">
                <strong>Prediction Model Temporarily Unavailable:</strong><br>
                ${escapeHtml(err.message)}
                <div class="mt-1" style="font-size:0.84rem;">
                    &bull; Trained Model Ready: <strong>${ms.model_trained ? "Yes" : "Pending Upload"}</strong><br>
                    &bull; Please consult your assigned OPD clinic or try again once the predictive model is loaded.
                </div>
            </div>
        `;
    } finally {
        btn.disabled = false;
        btn.textContent = "Predict Waiting Time (MATLAB ML)";
        await loadPredictionLogs();
        if (window.SmartOpdLive) {
            await window.SmartOpdLive.notifyLiveUpdate("prediction_logged");
        }
    }
}

async function loadPredictionLogs() {
    try {
        const data = await apiGet("/api/predictions/recent");
        const body = document.getElementById("pred-logs-body");
        if (!data.predictions.length) {
            body.innerHTML = `<tr><td colspan="10" style="text-align:center;color:var(--ink-500);">No prediction requests logged yet.</td></tr>`;
            return;
        }
        body.innerHTML = data.predictions.map((p) => `
            <tr>
                <td>${escapeHtml(p.created_at)}</td>
                <td>${escapeHtml(p.department)}</td>
                <td>${escapeHtml(p.doctor_id)}</td>
                <td>${escapeHtml(p.arrival_time)}</td>
                <td>${p.patients_ahead}</td>
                <td>${p.emergency_cases}</td>
                <td>${p.predicted_wait_mins !== null ? `${p.predicted_wait_mins} min` : "—"}</td>
                <td>${escapeHtml(p.expected_start_time || "—")}</td>
                <td>${waitCategoryBadge(p.wait_category || "Blocked")}</td>
                <td><span class="badge ${p.status === "success" ? "badge-low" : "badge-high"}">${escapeHtml(p.status)}</span></td>
            </tr>
        `).join("");
    } catch (e) {
        console.error(e);
    }
}
