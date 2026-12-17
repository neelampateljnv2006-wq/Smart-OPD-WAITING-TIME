/* OPD Laboratory Requests, Sample Tracking, Upload & Doctor Verification */

document.addEventListener("DOMContentLoaded", async () => {
    await Promise.all([loadLabCatalogAndDoctors(), loadLabRequests()]);

    const orderForm = document.getElementById("lab-order-form");
    if (orderForm) orderForm.addEventListener("submit", handleCreateLabRequest);

    const uploadForm = document.getElementById("lab-upload-form");
    if (uploadForm) uploadForm.addEventListener("submit", handleUploadLabReport);

    const newTestForm = document.getElementById("lab-new-test-form");
    if (newTestForm) newTestForm.addEventListener("submit", handleAddLabTest);

    document.getElementById("lab-search").addEventListener("input", loadLabRequests);
    document.getElementById("lab-status-filter").addEventListener("change", loadLabRequests);
});

async function loadLabCatalogAndDoctors() {
    try {
        const testData = await apiGet("/api/laboratory/tests");
        const tests = testData.tests || [];
        const loTest = document.getElementById("lo-test");
        if (loTest) {
            loTest.innerHTML = tests.map((t) =>
                `<option value="${escapeHtml(t.test_id)}">${escapeHtml(t.test_name)} (&#8377;${Number(t.test_fee).toFixed(0)})</option>`
            ).join("");
        }

        const catBody = document.getElementById("lab-tests-tbody");
        if (catBody) {
            catBody.innerHTML = tests.map((t) => `
                <tr>
                    <td><strong>${escapeHtml(t.test_id)}</strong></td>
                    <td><strong>${escapeHtml(t.test_name)}</strong></td>
                    <td><span class="badge badge-blue">${escapeHtml(t.category)}</span></td>
                    <td>${escapeHtml(t.sample_type)}</td>
                    <td>${t.turnaround_hours} hrs</td>
                    <td>&#8377;${Number(t.test_fee || 0).toFixed(2)}</td>
                    <td><small style="color:var(--slate-600);">${escapeHtml(t.normal_range || "—")}</small></td>
                </tr>
            `).join("");
        }

        const loDoc = document.getElementById("lo-doctor");
        if (loDoc) {
            const docRes = await apiGet("/api/public/catalog");
            const docs = docRes.doctors || [];
            loDoc.innerHTML = `<option value="">(Use Patient Assigned Doctor)</option>` +
                docs.map((d) => `<option value="${escapeHtml(d.doctor_id)}">${escapeHtml(d.doctor_name)} — ${escapeHtml(d.department)}</option>`).join("");
        }
    } catch (err) {
        console.error(err);
    }
}

async function loadLabRequests() {
    const q = document.getElementById("lab-search").value.trim();
    const status = document.getElementById("lab-status-filter").value;
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (status) params.set("status", status);

    try {
        const data = await apiGet(`/api/laboratory/requests?${params.toString()}`);
        const s = data.summary || {};
        document.getElementById("lab-kpi-total").textContent = s.total ?? 0;
        document.getElementById("lab-kpi-pending").textContent = s.pending_processing ?? 0;
        document.getElementById("lab-kpi-verify").textContent = s.awaiting_verification ?? 0;
        document.getElementById("lab-kpi-released").textContent = s.released ?? 0;

        const reqs = data.requests || [];
        const luSel = document.getElementById("lu-req-id");
        if (luSel) {
            luSel.innerHTML = reqs.length
                ? reqs.map((r) => `<option value="${r.id}">${escapeHtml(r.request_ref)} — ${escapeHtml(r.patient_name || r.patient_id)} (${escapeHtml(r.test_name)}) [${escapeHtml(r.status)}]</option>`).join("")
                : `<option value="">No lab requests found</option>`;
        }

        const tbody = document.getElementById("lab-req-tbody");
        if (!reqs.length) {
            tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;">No laboratory requests matched.</td></tr>`;
            return;
        }

        const role = window.SMART_OPD_ROLE;
        tbody.innerHTML = reqs.map((r) => {
            const statusClass = {
                "Requested": "badge-amber",
                "Sample Collected": "badge-blue",
                "Processing": "badge-blue",
                "Completed": "badge-teal",
                "Report Verified": "badge-green",
                "Report Released": "badge-green",
            }[r.status] || "badge-blue";

            const priClass = r.priority === "STAT" ? "badge-red" : (r.priority === "Urgent" ? "badge-amber" : "badge-green");

            const actions = [];
            if (role !== "patient") {
                if (r.status === "Requested") {
                    actions.push(`<button type="button" class="btn btn-secondary btn-sm" onclick="changeLabStatus(${r.id}, 'Sample Collected')">Collect Sample</button>`);
                }
                if (r.status === "Sample Collected") {
                    actions.push(`<button type="button" class="btn btn-secondary btn-sm" onclick="changeLabStatus(${r.id}, 'Processing')">Start Processing</button>`);
                }
                if (r.status === "Processing") {
                    actions.push(`<button type="button" class="btn btn-secondary btn-sm" onclick="changeLabStatus(${r.id}, 'Completed')">Mark Completed</button>`);
                }
                if ((role === "doctor" || role === "admin") && r.status === "Completed") {
                    actions.push(`<button type="button" class="btn btn-primary btn-sm" onclick="changeLabStatus(${r.id}, 'Report Verified')">Verify</button>`);
                }
                if ((role === "doctor" || role === "admin") && (r.status === "Report Verified" || r.status === "Completed")) {
                    actions.push(`<button type="button" class="btn btn-primary btn-sm" onclick="changeLabStatus(${r.id}, 'Report Released')">Release</button>`);
                }
            }

            if (r.report_stored_filename && (role !== "patient" || r.status === "Report Released")) {
                actions.push(`<a class="btn btn-secondary btn-sm" href="/api/laboratory/requests/${r.id}/download">Download</a>`);
            }

            return `
                <tr>
                    <td><strong>${escapeHtml(r.request_ref)}</strong><br><small style="color:var(--slate-500);">${escapeHtml(r.created_at || "")}</small></td>
                    <td><strong>${escapeHtml(r.patient_name || "")}</strong> (<code>${escapeHtml(r.patient_id)}</code>)<br><small style="color:var(--slate-500);">${escapeHtml(r.doctor_name || r.doctor_id || "OPD")}</small></td>
                    <td><strong>${escapeHtml(r.test_name)}</strong><br><small style="color:var(--slate-500);">${escapeHtml(r.sample_type || "")}</small></td>
                    <td><span class="badge ${priClass}">${escapeHtml(r.priority)}</span><br><small>&#8377;${Number(r.test_fee || 0).toFixed(0)}</small></td>
                    <td><span class="badge ${statusClass}">${escapeHtml(r.status)}</span></td>
                    <td>
                        <div style="font-size:0.84rem;max-width:250px;">${escapeHtml(r.result_summary || "Awaiting lab findings")}</div>
                        ${r.report_original_filename ? `<small style="color:var(--teal-700);">File: ${escapeHtml(r.report_original_filename)}</small>` : ""}
                    </td>
                    <td><div class="status-btn-group">${actions.join("") || "<span style='color:var(--slate-500);font-size:0.82rem;'>Awaiting Release</span>"}</div></td>
                </tr>
            `;
        }).join("");
    } catch (err) {
        console.error(err);
    }
}

async function handleCreateLabRequest(e) {
    e.preventDefault();
    const fb = document.getElementById("lo-feedback");
    try {
        const res = await apiSend("/api/laboratory/requests", "POST", {
            patient_id: document.getElementById("lo-pid").value.trim(),
            test_id: document.getElementById("lo-test").value,
            doctor_id: document.getElementById("lo-doctor").value,
            priority: document.getElementById("lo-priority").value,
            consultation_id: document.getElementById("lo-consult").value.trim() || null,
            notes: document.getElementById("lo-notes").value.trim(),
        });
        fb.textContent = res.message;
        fb.style.color = "var(--teal-700)";
        document.getElementById("lo-notes").value = "";
        await loadLabRequests();
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

async function handleUploadLabReport(e) {
    e.preventDefault();
    const fb = document.getElementById("lu-feedback");
    const reqId = document.getElementById("lu-req-id").value;
    const fileInput = document.getElementById("lu-file");
    if (!reqId || !fileInput.files.length) {
        fb.textContent = "Select a lab request and choose a report file.";
        fb.style.color = "var(--red-700)";
        return;
    }
    const fd = new FormData();
    fd.append("file", fileInput.files[0]);
    fd.append("result_summary", document.getElementById("lu-summary").value.trim());

    try {
        const resp = await fetch(`/api/laboratory/requests/${encodeURIComponent(reqId)}/upload`, {
            method: "POST",
            credentials: "same-origin",
            body: fd,
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || "Upload failed");
        fb.textContent = data.message;
        fb.style.color = "var(--teal-700)";
        document.getElementById("lab-upload-form").reset();
        await loadLabRequests();
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

async function handleAddLabTest(e) {
    e.preventDefault();
    const fb = document.getElementById("lt-feedback");
    try {
        const res = await apiSend("/api/laboratory/tests", "POST", {
            test_name: document.getElementById("lt-name").value.trim(),
            category: document.getElementById("lt-cat").value,
            sample_type: document.getElementById("lt-sample").value.trim(),
            turnaround_hours: Number(document.getElementById("lt-tat").value || 4),
            test_fee: Number(document.getElementById("lt-fee").value || 450),
            normal_range: document.getElementById("lt-range").value.trim(),
        });
        fb.textContent = res.message;
        fb.style.color = "var(--teal-700)";
        document.getElementById("lab-new-test-form").reset();
        await loadLabCatalogAndDoctors();
    } catch (err) {
        fb.textContent = err.message;
        fb.style.color = "var(--red-700)";
    }
}

window.changeLabStatus = async function (reqId, newStatus) {
    try {
        await apiSend(`/api/laboratory/requests/${reqId}/status`, "POST", { status: newStatus });
        await loadLabRequests();
    } catch (err) {
        alert(err.message);
    }
};
