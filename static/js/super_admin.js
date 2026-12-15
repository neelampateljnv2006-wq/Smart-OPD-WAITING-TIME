/* Super Admin Governance Console, Database Explorer, Backups & System Audit */

let saDbPage = 1;
let saDbCurrentMeta = null;
let saDbSelectedRecord = null;
let saTablesCache = [];

document.addEventListener("DOMContentLoaded", async () => {
    document.querySelectorAll(".sa-tab").forEach((btn) => {
        btn.addEventListener("click", () => {
            document.querySelectorAll(".sa-tab").forEach((b) => {
                b.classList.toggle("btn-primary", b === btn);
                b.classList.toggle("btn-secondary", b !== btn);
            });
            const target = btn.dataset.target;
            document.querySelectorAll(".sa-panel").forEach((panel) => {
                panel.style.display = panel.id === target ? "block" : "none";
            });
        });
    });

    document.getElementById("sa-refresh-all-btn").addEventListener("click", loadAllSuperAdminData);
    document.getElementById("sa-create-hospital-form").addEventListener("submit", handleCreateHospital);
    document.getElementById("sa-create-admin-form").addEventListener("submit", handleCreateAdmin);
    document.getElementById("sa-create-doctor-form").addEventListener("submit", handleCreateDoctor);
    document.getElementById("sa-user-filter-btn").addEventListener("click", loadUsers);

    document.getElementById("sa-db-query-btn").addEventListener("click", () => { saDbPage = 1; loadDbTableRecords(); });
    document.getElementById("sa-db-table-select").addEventListener("change", () => { saDbPage = 1; loadDbTableRecords(); });
    document.getElementById("sa-db-prev-btn").addEventListener("click", () => { if (saDbPage > 1) { saDbPage -= 1; loadDbTableRecords(); } });
    document.getElementById("sa-db-next-btn").addEventListener("click", () => { saDbPage += 1; loadDbTableRecords(); });
    document.getElementById("sa-db-export-btn").addEventListener("click", exportCurrentTableCsv);
    document.getElementById("sa-db-update-form").addEventListener("submit", handleUpdateDbRecord);

    document.getElementById("sa-create-backup-form").addEventListener("submit", handleCreateBackup);
    document.getElementById("sa-restore-backup-form").addEventListener("submit", handleRestoreBackup);
    document.getElementById("sa-audit-btn").addEventListener("click", loadAuditLogs);

    await loadAllSuperAdminData();
});

function showSaMsg(msg, isError = false) {
    const box = document.getElementById("sa-global-msg");
    box.innerHTML = `<div class="alert ${isError ? "alert-danger" : "alert-success"}" style="margin:0;">${escapeHtml(msg)}</div>`;
}

async function loadAllSuperAdminData() {
    await Promise.all([
        loadOverview(),
        loadHospitals(),
        loadDepartmentsDropdown(),
        loadUsers(),
        loadDbTables(),
        loadBackups(),
        loadAuditLogs(),
        loadSystemConfig(),
        loadMatlabAnalyticsSummary(),
    ]);
}

async function loadOverview() {
    const data = await apiGet("/api/super-admin/overview");
    const k = data.kpis || {};
    document.getElementById("sa-kpi-hospitals").textContent = k.total_hospitals ?? "0";
    document.getElementById("sa-kpi-admins").textContent = k.total_hospital_admins ?? "0";
    document.getElementById("sa-kpi-admins-sub").textContent = `${k.active_hospital_admins ?? 0} active`;
    document.getElementById("sa-kpi-doctors").textContent = k.total_doctors ?? "0";
    document.getElementById("sa-kpi-patients").textContent = k.total_patients ?? "0";
    document.getElementById("sa-kpi-pat-accts").textContent = `${k.registered_patient_accounts ?? 0} portal accounts`;
    document.getElementById("sa-kpi-visits").textContent = k.total_opd_visits ?? "0";
    document.getElementById("sa-kpi-queue").textContent = `${k.active_queue ?? 0} active in queue`;

    const dbh = data.database_health || {};
    document.getElementById("sa-kpi-db-engine").textContent = (dbh.engine || "sqlite").toUpperCase();
    document.getElementById("sa-kpi-db-sub").textContent = `${dbh.status || "connected"} (${dbh.table_count || 0} tables)`;

    document.getElementById("sa-dept-body").innerHTML = (data.department_stats || []).map((d) => `
        <tr>
            <td><strong>${escapeHtml(d.department)}</strong></td>
            <td>${escapeHtml(d.code)}</td>
            <td>${escapeHtml(d.hospital_id || "HOSP-001")}</td>
            <td>${d.doctors_count}</td>
            <td>${d.total_visits}</td>
            <td>${d.active_queue}</td>
            <td>${d.avg_consult_mins}</td>
        </tr>
    `).join("");

    document.getElementById("sa-activity-body").innerHTML = (data.recent_opd_activity || []).map((v) => `
        <tr>
            <td><strong>${escapeHtml(v.patient_id)}</strong></td>
            <td>${escapeHtml(v.visit_date)}</td>
            <td>${escapeHtml(v.department)}</td>
            <td>${escapeHtml(v.doctor_name)} (${escapeHtml(v.doctor_id)})</td>
            <td>${escapeHtml(v.registration_type)}</td>
            <td>${v.total_wait_mins !== null ? `${v.total_wait_mins} min` : "—"}</td>
            <td><span class="badge badge-info">${escapeHtml(v.patient_status || v.queue_status || "Active")}</span></td>
        </tr>
    `).join("");
}

async function loadHospitals() {
    const data = await apiGet("/api/super-admin/hospitals");
    const list = data.hospitals || [];
    document.getElementById("sa-hosp-count").textContent = `${list.length} Hospitals`;

    const admSel = document.getElementById("adm-hospital");
    const docSel = document.getElementById("sdoc-hosp");
    const opts = list.map((h) => `<option value="${escapeHtml(h.hospital_id)}">${escapeHtml(h.name)} (${escapeHtml(h.hospital_id)})</option>`).join("");
    admSel.innerHTML = opts;
    docSel.innerHTML = opts;

    document.getElementById("sa-hospitals-body").innerHTML = list.map((h) => `
        <tr>
            <td><strong>${escapeHtml(h.hospital_id)}</strong></td>
            <td>${escapeHtml(h.name)}</td>
            <td>${escapeHtml(h.code)}</td>
            <td>${escapeHtml(h.city || "—")}</td>
            <td>${h.admin_count}</td>
            <td>${h.doctor_count}</td>
            <td>${h.patient_count}</td>
            <td><span class="badge ${h.status === "active" ? "badge-low" : "badge-high"}">${escapeHtml(h.status)}</span></td>
            <td>${escapeHtml(h.created_by || "system")}</td>
            <td>
                <button type="button" class="btn btn-secondary btn-sm" onclick="toggleHospitalStatus('${escapeHtml(h.hospital_id)}', '${h.status === "active" ? "inactive" : "active"}')">
                    ${h.status === "active" ? "Deactivate" : "Activate"}
                </button>
            </td>
        </tr>
    `).join("");
}

async function loadDepartmentsDropdown() {
    const res = await apiGet("/api/departments");
    const sel = document.getElementById("sdoc-dept");
    sel.innerHTML = (res.departments || []).map((d) => `<option value="${escapeHtml(d.name)}">${escapeHtml(d.name)}</option>`).join("");
}

async function handleCreateHospital(e) {
    e.preventDefault();
    try {
        const res = await apiSend("/api/super-admin/hospitals", "POST", {
            name: document.getElementById("hosp-name").value.trim(),
            code: document.getElementById("hosp-code").value.trim(),
            city: document.getElementById("hosp-city").value.trim(),
            phone: document.getElementById("hosp-phone").value.trim(),
            email: document.getElementById("hosp-email").value.trim(),
        });
        showSaMsg(res.message);
        e.target.reset();
        await Promise.all([loadHospitals(), loadOverview()]);
    } catch (err) {
        showSaMsg(err.message, true);
    }
}

async function toggleHospitalStatus(hospitalId, status) {
    try {
        const res = await apiSend(`/api/super-admin/hospitals/${encodeURIComponent(hospitalId)}`, "POST", { status });
        showSaMsg(res.message);
        await loadHospitals();
    } catch (err) {
        showSaMsg(err.message, true);
    }
}

async function handleCreateAdmin(e) {
    e.preventDefault();
    try {
        const res = await apiSend("/api/super-admin/hospital-admins", "POST", {
            display_name: document.getElementById("adm-name").value.trim(),
            hospital_id: document.getElementById("adm-hospital").value,
            email: document.getElementById("adm-email").value.trim(),
            mobile: document.getElementById("adm-mobile").value.trim(),
            unique_id: document.getElementById("adm-uid").value.trim() || null,
            initial_password: document.getElementById("adm-pass").value || null,
            activate_immediately: document.getElementById("adm-activate").checked,
        });
        showSaMsg(res.message);
        e.target.reset();
        await Promise.all([loadUsers(), loadHospitals(), loadOverview()]);
    } catch (err) {
        showSaMsg(err.message, true);
    }
}

async function handleCreateDoctor(e) {
    e.preventDefault();
    try {
        const res = await apiSend("/api/hospital-admin/doctors", "POST", {
            doctor_name: document.getElementById("sdoc-name").value.trim(),
            hospital_id: document.getElementById("sdoc-hosp").value,
            department_name: document.getElementById("sdoc-dept").value,
            email: document.getElementById("sdoc-email").value.trim(),
            mobile: document.getElementById("sdoc-mobile").value.trim(),
            initial_password: document.getElementById("sdoc-pw").value || null,
        });
        showSaMsg(res.message);
        e.target.reset();
        await Promise.all([loadUsers(), loadOverview(), loadHospitals()]);
    } catch (err) {
        showSaMsg(err.message, true);
    }
}

async function loadUsers() {
    const role = encodeURIComponent(document.getElementById("sa-user-role-filter").value);
    const st = encodeURIComponent(document.getElementById("sa-user-status-filter").value);
    const q = encodeURIComponent(document.getElementById("sa-user-search").value.trim());
    const data = await apiGet(`/api/super-admin/users?role=${role}&status=${st}&q=${q}`);
    document.getElementById("sa-users-body").innerHTML = (data.users || []).map((u) => `
        <tr>
            <td><strong>${escapeHtml(u.unique_id)}</strong></td>
            <td><span class="badge badge-info">${escapeHtml(u.role)}</span></td>
            <td>${escapeHtml(u.display_name)}</td>
            <td>${escapeHtml(u.hospital_id || "HOSP-001")}</td>
            <td>${escapeHtml(u.department || "—")}</td>
            <td>${escapeHtml(u.email || u.mobile || "—")}</td>
            <td><span class="badge ${u.account_status === "active" ? "badge-low" : "badge-high"}">${escapeHtml(u.account_status)}</span></td>
            <td>${escapeHtml(u.created_by || "system")}</td>
            <td style="white-space:nowrap;">
                ${u.role !== "super_admin" ? `
                    <button type="button" class="btn btn-secondary btn-sm" onclick="setAccountStatus('${escapeHtml(u.unique_id)}', '${u.account_status === "active" ? "deactivated" : "active"}')">
                        ${u.account_status === "active" ? "Deactivate" : "Activate"}
                    </button>
                ` : "<span style='font-size:0.8rem;color:var(--ink-500);'>Owner</span>"}
            </td>
        </tr>
    `).join("");
}

async function setAccountStatus(uid, status) {
    try {
        const res = await apiSend(`/api/super-admin/users/${encodeURIComponent(uid)}/status`, "POST", { account_status: status });
        showSaMsg(res.message);
        await Promise.all([loadUsers(), loadOverview()]);
    } catch (err) {
        showSaMsg(err.message, true);
    }
}

async function loadDbTables() {
    const data = await apiGet("/api/super-admin/db/tables");
    saTablesCache = data.tables || [];
    const sel = document.getElementById("sa-db-table-select");
    const prevVal = sel.value || "patients";
    sel.innerHTML = saTablesCache.map((t) => `<option value="${escapeHtml(t.table)}">${escapeHtml(t.table)} (${t.row_count})</option>`).join("");
    if (saTablesCache.some((t) => t.table === prevVal)) sel.value = prevVal;
    await loadDbTableRecords();
}

async function loadDbTableRecords() {
    const tbl = document.getElementById("sa-db-table-select").value || "patients";
    const q = encodeURIComponent(document.getElementById("sa-db-search").value.trim());
    const h = encodeURIComponent(document.getElementById("sa-db-hosp").value.trim());
    const d = encodeURIComponent(document.getElementById("sa-db-dept").value.trim());
    const doc = encodeURIComponent(document.getElementById("sa-db-doc").value.trim());
    const pat = encodeURIComponent(document.getElementById("sa-db-pat").value.trim());

    const data = await apiGet(`/api/super-admin/db/table/${encodeURIComponent(tbl)}?page=${saDbPage}&per_page=15&q=${q}&hospital_id=${h}&department=${d}&doctor_id=${doc}&patient_id=${pat}`);
    saDbCurrentMeta = data;
    const cols = data.columns || [];
    const pkField = tbl === "login_rate_limits" ? "limit_key" : (tbl === "lab_tests" ? "test_id" : "id");
    document.getElementById("sa-db-page-info").textContent = `Page ${data.page} (${data.total} rows)`;
    document.getElementById("sa-db-thead").innerHTML = `<tr>${cols.slice(0, 8).map((c) => `<th>${escapeHtml(c)}</th>`).join("")}<th>Inspect</th></tr>`;
    document.getElementById("sa-db-tbody").innerHTML = (data.rows || []).map((row) => {
        const rid = row[pkField];
        return `
            <tr>
                ${cols.slice(0, 8).map((c) => `<td>${escapeHtml(row[c] ?? "")}</td>`).join("")}
                <td><button type="button" class="btn btn-secondary btn-sm" onclick="inspectDbRecord('${escapeHtml(tbl)}', '${escapeHtml(String(rid))}')">Inspect / Edit</button></td>
            </tr>
        `;
    }).join("");
}

async function inspectDbRecord(tableName, recordId) {
    const data = await apiGet(`/api/super-admin/db/record/${encodeURIComponent(tableName)}/${encodeURIComponent(recordId)}`);
    saDbSelectedRecord = { tableName, recordId, data };
    document.getElementById("sa-db-detail-card").style.display = "block";
    document.getElementById("sa-db-detail-title").textContent = `${tableName} #${recordId} — Relationships`;
    document.getElementById("sa-db-detail-json").textContent = JSON.stringify(data, null, 2);

    const editable = (saDbCurrentMeta && saDbCurrentMeta.editable_fields) || [];
    const form = document.getElementById("sa-db-update-form");
    const fieldsBox = document.getElementById("sa-db-edit-fields");
    if (editable.length > 0) {
        form.style.display = "block";
        fieldsBox.innerHTML = editable.map((f) => `
            <div class="form-group">
                <label for="sa-edit-${escapeHtml(f)}">${escapeHtml(f)}</label>
                <input type="text" id="sa-edit-${escapeHtml(f)}" data-field="${escapeHtml(f)}" class="form-control sa-edit-input" value="${escapeHtml(data.record[f] ?? "")}">
            </div>
        `).join("");
    } else {
        form.style.display = "none";
    }
}

async function handleUpdateDbRecord(e) {
    e.preventDefault();
    if (!saDbSelectedRecord) return;
    const updates = {};
    document.querySelectorAll(".sa-edit-input").forEach((inp) => {
        updates[inp.dataset.field] = inp.value;
    });
    try {
        const res = await apiSend(
            `/api/super-admin/db/record/${encodeURIComponent(saDbSelectedRecord.tableName)}/${encodeURIComponent(saDbSelectedRecord.recordId)}/update`,
            "POST",
            { updates, confirmed: document.getElementById("sa-db-confirm-check").checked }
        );
        showSaMsg(res.message);
        await loadDbTableRecords();
        await inspectDbRecord(saDbSelectedRecord.tableName, saDbSelectedRecord.recordId);
    } catch (err) {
        showSaMsg(err.message, true);
    }
}

function exportCurrentTableCsv() {
    const tbl = document.getElementById("sa-db-table-select").value || "opd_visits";
    window.location.href = `/api/super-admin/db/export?table=${encodeURIComponent(tbl)}`;
}

async function loadBackups() {
    const data = await apiGet("/api/super-admin/backups");
    const list = data.backups || [];
    document.getElementById("res-backup-select").innerHTML = list.map((b) => `<option value="${escapeHtml(b.backup_name)}">${escapeHtml(b.backup_name)} (${b.total_rows} rows)</option>`).join("");
    document.getElementById("sa-backups-body").innerHTML = list.map((b) => `
        <tr>
            <td><strong>${escapeHtml(b.backup_name)}</strong></td>
            <td>${escapeHtml(b.created_at || "—")}</td>
            <td>${escapeHtml(b.label || "—")}</td>
            <td>${b.total_rows}</td>
            <td><code>${escapeHtml((b.snapshot_sha256 || "").slice(0, 16))}...</code></td>
        </tr>
    `).join("");
}

async function handleCreateBackup(e) {
    e.preventDefault();
    try {
        const res = await apiSend("/api/super-admin/backups", "POST", {
            label: document.getElementById("bak-label").value.trim(),
        });
        showSaMsg(res.message);
        await loadBackups();
    } catch (err) {
        showSaMsg(err.message, true);
    }
}

async function handleRestoreBackup(e) {
    e.preventDefault();
    try {
        const res = await apiSend("/api/super-admin/backups/restore", "POST", {
            backup_name: document.getElementById("res-backup-select").value,
            confirm_phrase: document.getElementById("res-confirm-phrase").value.trim(),
        });
        showSaMsg(res.message);
        e.target.reset();
        await loadAllSuperAdminData();
    } catch (err) {
        showSaMsg(err.message, true);
    }
}

async function loadAuditLogs() {
    const q = encodeURIComponent(document.getElementById("sa-audit-search").value.trim());
    const data = await apiGet(`/api/super-admin/audit-logs?q=${q}`);
    document.getElementById("sa-audit-body").innerHTML = (data.logs || []).map((l) => `
        <tr>
            <td>${escapeHtml(l.created_at)}</td>
            <td><strong>${escapeHtml(l.actor_uid)}</strong></td>
            <td>${escapeHtml(l.actor_role)}</td>
            <td><span class="badge badge-info">${escapeHtml(l.action)}</span></td>
            <td>${escapeHtml(l.entity_type)}</td>
            <td>${escapeHtml(l.entity_id || "—")}</td>
            <td>${escapeHtml(l.details || "—")}</td>
        </tr>
    `).join("");
}

async function loadSystemConfig() {
    const data = await apiGet("/api/super-admin/config");
    const cfg = data.config || {};
    const entries = [
        ["Environment", cfg.env_mode],
        ["Database Mode", cfg.use_sqlalchemy_dal ? "SQLAlchemy DAL" : "Local SQLite"],
        ["Database Target", cfg.database_target_masked],
        ["Storage Backend", cfg.storage_backend],
        ["Session Timeout", `${cfg.session_timeout_mins} min`],
        ["Lockout Policy", `${cfg.login_max_failures} fails / ${cfg.login_lockout_mins} min`],
        ["Debug Mode", cfg.flask_debug ? "ON" : "OFF"],
        ["Secure Cookies", cfg.session_cookie_secure ? "ENABLED" : "LOCAL HTTP"],
    ];
    document.getElementById("sa-config-grid").innerHTML = entries.map(([k, v]) => `
        <div class="kpi-card">
            <div class="kpi-label">${escapeHtml(k)}</div>
            <div class="kpi-value" style="font-size:1.02rem;word-break:break-all;">${escapeHtml(String(v ?? "—"))}</div>
        </div>
    `).join("");
}

async function loadMatlabAnalyticsSummary() {
    const res = await apiGet("/api/predictive-analytics");
    const m = res.metrics || {};
    const cards = [
        ["Active Engine", res.model_status || res.active_engine || "Configured"],
        ["Model Name", res.best_model_name || "Ensemble Regression (LSBoost)"],
        ["Test MAE / RMSE", `${m.mae ?? "—"} / ${m.rmse ?? "—"} min`],
        ["Predicted Today Load", `${(res.daily_forecast && res.daily_forecast.predicted_daily_patients) ?? "—"} visits`],
    ];
    document.getElementById("sa-matlab-grid").innerHTML = cards.map(([k, v]) => `
        <div class="kpi-card">
            <div class="kpi-label">${escapeHtml(k)}</div>
            <div class="kpi-value" style="font-size:1.08rem;">${escapeHtml(String(v))}</div>
        </div>
    `).join("");
}
