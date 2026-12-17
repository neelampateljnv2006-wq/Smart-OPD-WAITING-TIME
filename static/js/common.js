/* Shared Vanilla JS helpers for Smart OPD */

function getCsrfToken() {
    if (window.SMART_OPD_CSRF) return window.SMART_OPD_CSRF;
    const m = document.querySelector('meta[name="csrf-token"]');
    return m ? m.getAttribute("content") : "";
}

// Automatically attach CSRF token & same-origin credentials to all state-changing fetch calls (including multipart uploads)
(function installCsrfFetchInterceptor() {
    const origFetch = window.fetch;
    if (typeof origFetch !== "function") return;
    window.fetch = async function (input, init) {
        const opts = Object.assign({}, init || {});
        const method = String(opts.method || "GET").toUpperCase();
        const urlStr = typeof input === "string" ? input : (input && input.url) || "";
        const isSameOrigin = urlStr.startsWith("/") || urlStr.startsWith(window.location.origin);
        if (isSameOrigin && ["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
            if (!getCsrfToken()) {
                try {
                    const tokRes = await origFetch("/api/auth/csrf-token", { credentials: "same-origin" });
                    const tokJson = await tokRes.json();
                    if (tokJson && tokJson.csrf_token) window.SMART_OPD_CSRF = tokJson.csrf_token;
                } catch { /* handled by backend CSRF check */ }
            }
            const headers = new Headers(opts.headers || {});
            if (!headers.has("X-CSRF-Token") && getCsrfToken()) {
                headers.set("X-CSRF-Token", getCsrfToken());
            }
            opts.headers = headers;
            opts.credentials = opts.credentials || "same-origin";
        }
        return origFetch.call(window, input, opts);
    };
})();

const DEPT_COLORS = {
    "Cardiology": "#0f766e",
    "Dermatology": "#2563eb",
    "ENT": "#8b5cf6",
    "General Medicine": "#059669",
    "Gynecology": "#db2777",
    "Neurology": "#ea580c",
    "Orthopedics": "#0284c7",
    "Pediatrics": "#4f46e5"
};

<<<<<<< HEAD
async function parseApiResponse(res) {
    let data = null;
    try {
        data = await res.json();
    } catch {
        data = null; // server returned HTML or an empty body
    }
    if (!res.ok) {
        const fallback = res.status === 403 ? "You do not have access to this action."
            : res.status === 401 ? "Please sign in to continue."
            : `Request failed (${res.status}). Please try again.`;
        const err = new Error((data && data.error) || fallback);
        err.status = res.status;
        err.payload = data || {};
        throw err;
    }
    return data === null ? {} : data;
}

async function apiGet(url) {
    let res;
    try {
        res = await fetch(url);
    } catch {
        throw new Error("Cannot reach the Smart OPD server. Check that it is running.");
    }
    return parseApiResponse(res);
}

async function apiSend(url, method, body) {
    let res;
    try {
        res = await fetch(url, {
            method,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body)
        });
    } catch {
        throw new Error("Cannot reach the Smart OPD server. Check that it is running.");
    }
    return parseApiResponse(res);
=======
async function apiGet(url) {
    const res = await fetch(url);
    const data = await res.json();
    if (!res.ok) {
        const err = new Error(data.error || `Request failed (${res.status})`);
        err.status = res.status;
        err.payload = data;
        throw err;
    }
    return data;
}

async function apiSend(url, method, body) {
    const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body)
    });
    const data = await res.json();
    if (!res.ok) {
        const err = new Error(data.error || `Request failed (${res.status})`);
        err.status = res.status;
        err.payload = data;
        throw err;
    }
    return data;
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
}

function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

function waitCategoryBadge(category) {
    const c = (category || "").toLowerCase();
    if (c === "low") return '<span class="badge badge-low">Low</span>';
    if (c === "moderate") return '<span class="badge badge-moderate">Moderate</span>';
    if (c === "high" || c === "delay alert") return `<span class="badge badge-high">${escapeHtml(category)}</span>`;
    return `<span class="badge badge-muted">${escapeHtml(category || "Pending")}</span>`;
}

function sourceBadge(source, isSynthetic) {
    if (isSynthetic === 1 || source === "synthetic") {
        return '<span class="badge badge-moderate">Simulated Queue</span>';
    }
    if (source === "live_entry") {
        return '<span class="badge badge-teal">Live Entry</span>';
    }
    return '<span class="badge badge-info">Real CSV</span>';
}

function formatDuration(mins) {
    if (mins === null || mins === undefined || Number.isNaN(Number(mins))) return "—";
    const total = Math.round(Number(mins));
    const h = Math.floor(total / 60);
    const m = total % 60;
    return h > 0 ? `${h} hr ${m} min` : `${m} min`;
}

async function updateNavMatlabStatus() {
    const pill = document.getElementById("matlab-status-pill");
    if (!pill) return;
    try {
        const data = await apiGet("/api/health");
        const m = data.matlab || {};
        const dot = pill.querySelector(".status-dot");
        const label = pill.querySelector(".status-text");
<<<<<<< HEAD
        if (data.matlab_live) {
            dot.classList.add("online");
            label.textContent = "MATLAB Live";
        } else if (m.matlab_installed && m.model_trained) {
=======
        if (m.matlab_installed && m.model_trained) {
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
            dot.classList.add("online");
            label.textContent = "MATLAB Ready";
        } else if (m.model_loaded) {
            dot.classList.add("online");
            label.textContent = "MATLAB .mat Ready";
        } else if (m.charts_generated > 0) {
            label.textContent = `MATLAB Charts (${m.charts_generated}/${m.total_charts})`;
        } else if (m.matlab_installed) {
            label.textContent = "MATLAB Installed (Train Model)";
        } else {
            label.textContent = "Awaiting MATLAB Outputs";
        }
    } catch {
        const label = pill.querySelector(".status-text");
        if (label) label.textContent = "API Offline";
    }
}

async function signOutUser() {
    try {
        await apiSend("/api/auth/logout", "POST", {});
    } finally {
        window.location.href = "/index.html";
    }
}

function toggleMobileSidebar(forceState) {
    const sb = document.getElementById("app-sidebar");
    const bd = document.getElementById("sidebar-backdrop");
    if (!sb || !bd) return;
    const open = forceState !== undefined ? Boolean(forceState) : !sb.classList.contains("open");
    sb.classList.toggle("open", open);
    bd.classList.toggle("open", open);
}

function updateTopbarClock() {
    const el = document.getElementById("topbar-clock");
    if (!el) return;
    const now = new Date();
    el.textContent = now.toLocaleString([], {
        weekday: "short",
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit"
    });
}

document.addEventListener("DOMContentLoaded", () => {
    const current = window.location.pathname.split("/").pop() || "index.html";
    document.querySelectorAll(".nav-links a").forEach((a) => {
        const rawHref = (a.getAttribute("href") || "").split("#")[0];
        const filePart = rawHref.split("/").pop() || "index.html";
        if (filePart === current && !(a.getAttribute("href") || "").includes("#")) {
            a.classList.add("active");
        }
    });
    updateTopbarClock();
    window.setInterval(updateTopbarClock, 30000);
    updateNavMatlabStatus();
});
<<<<<<< HEAD


/* Printable login slip for a newly issued account (the temporary password is never stored in the browser). */
function printCredentialSlip(info) {
    let slip = document.getElementById("credential-slip");
    if (!slip) {
        slip = document.createElement("div");
        slip.id = "credential-slip";
        document.body.appendChild(slip);
    }
    const origin = window.location.origin;
    slip.innerHTML = `
        <h2>Smart OPD &mdash; Your Login</h2>
        <p><strong>Name:</strong> ${escapeHtml(info.name || "")}</p>
        <p><strong>User ID:</strong> <code>${escapeHtml(info.unique_id)}</code></p>
        <p><strong>Temporary password:</strong> <code>${escapeHtml(info.temporary_password)}</code></p>
        <p>Sign in at <strong>${escapeHtml(origin)}/auth.html</strong>. You will be asked to choose your own password
        at first sign-in. The temporary password expires in ${escapeHtml(info.valid_days || 7)} days.</p>
        <p style="font-size:0.85em">Keep this slip private. Do not share your password with anyone.</p>`;
    document.body.classList.add("printing-slip");
    window.addEventListener("afterprint", () => document.body.classList.remove("printing-slip"), { once: true });
    window.print();
}
=======
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
