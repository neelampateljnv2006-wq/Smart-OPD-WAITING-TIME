/* Smart OPD: Head of Hospital console. */

const adminState = { offset: 0, limit: 50, total: 0 };

function adFeedback(kind, html) {
    document.getElementById("ad-feedback").innerHTML = `<div class="alert alert-${kind}" style="margin-top:0;">${html}</div>`;
}

function showCredentials(title, account) {
    adFeedback("success", `<strong>${escapeHtml(title)}</strong><br>
        User ID: <code>${escapeHtml(account.unique_id)}</code> &middot;
        Temporary password: <code>${escapeHtml(account.temporary_password)}</code>
        <div style="font-size:0.82rem;margin-top:0.2rem;">Shown only once. Valid 7 days; the user chooses a new password at first sign-in.</div>
        <button type="button" class="btn btn-secondary btn-sm" id="ad-print-slip" style="margin-top:0.5rem;">Print login slip</button>`);
    document.getElementById("ad-print-slip").addEventListener("click", () => printCredentialSlip({
        name: account.display_name || "", unique_id: account.unique_id, temporary_password: account.temporary_password
    }));
}

async function loadOverview() {
    const d = await apiGet("/api/admin/overview");
    const roles = d.accounts_by_role || {};
    const staffTotal = Object.entries(roles).filter(([r]) => r !== "patient").reduce((a, [, n]) => a + n, 0);
    const cards = [
        ["Staff Logins", staffTotal],
        ["Patient Accounts", roles.patient || 0],
        ["Awaiting First Sign-In", d.patients_awaiting_first_signin],
        ["Locked Accounts", d.locked_accounts],
        ["Doctors", d.doctors],
        ["Patients on Record", d.patients],
        ["Waiting in Queue", d.queue_waiting],
        ["Database Tables", d.tables],
        ["Password-Reset E-mail", { smtp: "Real e-mail", console: "Terminal (dev)", off: "Not set up" }[d.email_delivery] || d.email_delivery]
    ];
    document.getElementById("ad-overview").innerHTML = cards.map(([label, value]) =>
        `<div class="kpi-card"><div class="kpi-label">${escapeHtml(label)}</div><div class="kpi-value">${escapeHtml(value)}</div></div>`
    ).join("");
    document.getElementById("ad-dbfile").textContent =
        `Database file: ${d.database_file || "—"}${d.database_size_kb != null ? ` (${d.database_size_kb} KB)` : ""}`;
}

function userStatus(u) {
    if (u.locked_until && u.locked_until > new Date().toISOString().replace("T", " ").slice(0, 19)) {
        return '<span class="badge badge-high">Locked</span>';
    }
    if (!u.is_registered) return '<span class="badge badge-moderate">No password yet</span>';
    if (u.must_change_password) return '<span class="badge badge-info">Awaiting first sign-in</span>';
    return '<span class="badge badge-low">Active</span>';
}

async function loadUsers() {
    const role = document.getElementById("ad-filter-role").value;
    const q = document.getElementById("ad-filter-q").value.trim();
    const d = await apiGet(`/api/admin/users?role=${encodeURIComponent(role)}&q=${encodeURIComponent(q)}`);
    document.getElementById("ad-users").innerHTML = d.users.map((u) => {
        const uid = escapeHtml(u.unique_id);
        const reset = `<button class="btn btn-secondary" data-act="reset" data-uid="${uid}">Reset password</button>`;
        return `<tr>
            <td><span class="token-pill">${uid}</span></td>
            <td>${escapeHtml(u.role.replace("_", " "))}</td>
            <td>${escapeHtml(u.display_name)}</td>
            <td>${escapeHtml(u.email || "—")}</td>
            <td>${userStatus(u)}</td>
            <td>${escapeHtml(u.last_login_at || "—")}</td>
            <td style="white-space:nowrap;">${reset} <button class="btn btn-secondary" data-act="email" data-uid="${uid}">Set e-mail</button> <button class="btn btn-secondary" data-act="unlock" data-uid="${uid}">Unlock</button></td>
        </tr>`;
    }).join("") || `<tr><td colspan="7">No accounts match.</td></tr>`;
}

async function handleUserAction(e) {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    const uid = btn.dataset.uid;
    const enc = encodeURIComponent(uid);
    try {
        if (btn.dataset.act === "reset") {
            if (!window.confirm(`Issue a new temporary password for ${uid}? Their current password stops working.`)) return;
            const r = await apiSend(`/api/admin/users/${enc}/reset-password`, "POST", {});
            showCredentials(r.message, r.account);
        } else if (btn.dataset.act === "email") {
            const value = window.prompt(`E-mail address for ${uid} (leave empty to remove):`, "");
            if (value === null) return;
            const r = await apiSend(`/api/admin/users/${enc}/email`, "POST", { email: value.trim() });
            adFeedback("success", escapeHtml(r.message));
        } else if (btn.dataset.act === "unlock") {
            const r = await apiSend(`/api/admin/users/${enc}/unlock`, "POST", {});
            adFeedback("success", escapeHtml(r.message));
        }
        await Promise.all([loadUsers(), loadOverview(), loadAudit()]);
    } catch (err) {
        adFeedback("danger", escapeHtml(err.message));
    }
}

function syncRoleFields() {
    const isDoctor = document.getElementById("ad-role").value === "doctor";
    document.getElementById("ad-dept-select-wrap").style.display = isDoctor ? "" : "none";
    document.getElementById("ad-dept-text-wrap").style.display = isDoctor ? "none" : "";
    document.getElementById("ad-uid").disabled = isDoctor;  // doctor IDs (DOC-1xx) are generated automatically
    if (isDoctor) document.getElementById("ad-uid").value = "";
}

async function loadDepartmentChoices() {
    const d = await apiGet("/api/departments");
    document.getElementById("ad-dept-select").innerHTML = d.departments.map((x) =>
        `<option value="${escapeHtml(x.name)}">${escapeHtml(x.name)}</option>`).join("");
}

async function handleCreate(e) {
    e.preventDefault();
    const form = e.target;
    const role = document.getElementById("ad-role").value;
    const name = document.getElementById("ad-name").value.trim();
    const email = document.getElementById("ad-email").value.trim();
    try {
        let message, account;
        if (role === "doctor") {
            const r = await apiSend("/api/doctors", "POST", {
                doctor_name: name,
                department_name: document.getElementById("ad-dept-select").value,
                email
            });
            message = `Doctor ${name} created.`;
            account = { unique_id: r.doctor_id, temporary_password: r.temporary_password, display_name: name };
        } else {
            const r = await apiSend("/api/admin/users", "POST", {
                role, display_name: name, email,
                unique_id: document.getElementById("ad-uid").value.trim(),
                department: document.getElementById("ad-dept").value.trim()
            });
            message = r.message.split(".")[0] + ".";
            account = { ...r.account };
        }
        showCredentials(message, account);
        form.reset();
        syncRoleFields();
        await Promise.all([loadUsers(), loadOverview(), loadAudit()]);
    } catch (err) {
        adFeedback("danger", escapeHtml(err.message));
    }
}

async function loadMatlab() {
    const d = await apiGet("/api/admin/matlab");
    const badge = document.getElementById("ml-badge");
    badge.className = `badge ${d.online ? "badge-low" : "badge-moderate"}`;
    badge.textContent = d.online ? "Online" : "Offline";
    document.getElementById("ml-detail").textContent = d.online
        ? `MATLAB ${d.version || ""} on ${d.host || "this computer"} is answering predictions (${d.answered} answered so far).`
        : (d.last_seen ? `Last seen ${d.last_seen} UTC.` : "The MATLAB worker has not connected yet.") +
          " Predictions use the saved model until it connects. Start it in MATLAB with:  smart_opd_live_worker";
    document.getElementById("ml-key").value = d.key;
    document.getElementById("ml-new").disabled = d.key_from_env;
}

async function loadTableList() {
    const d = await apiGet("/api/admin/db/tables");
    const sel = document.getElementById("ad-table");
    sel.innerHTML = d.tables.map((t) => `<option value="${escapeHtml(t.name)}">${escapeHtml(t.name)} (${escapeHtml(t.rows)})</option>`).join("");
    adminState.offset = 0;
    await loadTableRows();
}

async function loadTableRows() {
    const table = document.getElementById("ad-table").value;
    if (!table) return;
    const q = document.getElementById("ad-table-q").value.trim();
    try {
        const d = await apiGet(`/api/admin/db/table/${encodeURIComponent(table)}?limit=${adminState.limit}&offset=${adminState.offset}&q=${encodeURIComponent(q)}`);
        adminState.total = d.total;
        document.getElementById("ad-table-head").innerHTML = `<tr>${d.columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr>`;
        document.getElementById("ad-table-body").innerHTML = d.rows.map((r) =>
            `<tr>${r.map((v) => `<td>${escapeHtml(v === null ? "" : v)}</td>`).join("")}</tr>`
        ).join("") || `<tr><td colspan="${d.columns.length}">No rows.</td></tr>`;
        const from = d.total ? d.offset + 1 : 0;
        const to = Math.min(d.offset + d.limit, d.total);
        document.getElementById("ad-table-info").textContent = `${from}-${to} of ${d.total}` +
            (d.hidden_columns.length ? ` · hidden: ${d.hidden_columns.join(", ")}` : "");
    } catch (err) {
        adFeedback("danger", escapeHtml(err.message));
    }
}

async function loadAudit() {
    const d = await apiGet("/api/admin/audit?limit=100");
    document.getElementById("ad-audit").innerHTML = d.audit.map((a) => `<tr>
        <td>${escapeHtml(a.created_at)}</td>
        <td>${escapeHtml(a.actor_uid)} <small>(${escapeHtml(a.actor_role)})</small></td>
        <td>${escapeHtml(a.action)}</td>
        <td>${escapeHtml(a.entity_id || a.entity_type)}</td>
        <td>${escapeHtml(a.details || "")}</td>
    </tr>`).join("");
}

async function handleBackup() {
    try {
        const r = await apiSend("/api/admin/backup", "POST", {});
        adFeedback("success", escapeHtml(r.message));
        await loadAudit();
    } catch (err) {
        adFeedback("danger", escapeHtml(err.message));
    }
}

document.addEventListener("DOMContentLoaded", async () => {
    document.getElementById("ad-create-form").addEventListener("submit", handleCreate);
    document.getElementById("ad-role").addEventListener("change", syncRoleFields);
    document.getElementById("ad-users").addEventListener("click", handleUserAction);
    document.getElementById("ad-backup-btn").addEventListener("click", handleBackup);
    document.getElementById("ml-show").addEventListener("click", (e) => {
        const input = document.getElementById("ml-key");
        input.type = input.type === "password" ? "text" : "password";
        e.target.textContent = input.type === "password" ? "Show" : "Hide";
    });
    document.getElementById("ml-new").addEventListener("click", async () => {
        if (!window.confirm("Create a new worker key? The running MATLAB app must be restarted afterwards.")) return;
        try {
            const r = await apiSend("/api/admin/matlab/key", "POST", {});
            adFeedback("success", escapeHtml(r.message));
            await loadMatlab();
        } catch (err) {
            adFeedback("danger", escapeHtml(err.message));
        }
    });
    document.getElementById("ad-filter-role").addEventListener("change", loadUsers);
    document.getElementById("ad-filter-q").addEventListener("input", () => { clearTimeout(window._adQ); window._adQ = setTimeout(loadUsers, 250); });
    document.getElementById("ad-table").addEventListener("change", () => { adminState.offset = 0; loadTableRows(); });
    document.getElementById("ad-table-q").addEventListener("input", () => { clearTimeout(window._adT); window._adT = setTimeout(() => { adminState.offset = 0; loadTableRows(); }, 300); });
    document.getElementById("ad-prev").addEventListener("click", () => { adminState.offset = Math.max(0, adminState.offset - adminState.limit); loadTableRows(); });
    document.getElementById("ad-next").addEventListener("click", () => {
        if (adminState.offset + adminState.limit < adminState.total) { adminState.offset += adminState.limit; loadTableRows(); }
    });
    try {
        await Promise.all([loadOverview(), loadUsers(), loadTableList(), loadAudit(), loadDepartmentChoices(), loadMatlab()]);
        setInterval(() => loadMatlab().catch(() => {}), 5000);
    } catch (err) {
        adFeedback("danger", escapeHtml(err.message));
    }
});
