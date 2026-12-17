<<<<<<< HEAD
/* Smart OPD: Sign In, first-sign-in password change (with patient consent) & reset. */

const AUTH_MODES = {
    login: "form-login",
    reset: "form-reset",
    "change-password": "form-change-password"
};
// Old links (?mode=patient / doctor / signup) keep working.
const MODE_ALIASES = { patient: "login", doctor: "login", staff: "login", signup: "login", register: "login" };

let currentMode = "login";

function authFeedback(html) {
    document.getElementById("auth-feedback").innerHTML = html;
}

function authAlert(kind, text) {
    authFeedback(`<div class="alert alert-${kind}" style="margin-top:0;">${escapeHtml(text)}</div>`);
}

function loadCaptcha() {
    document.querySelectorAll("[data-captcha-img]").forEach((img) => {
        img.src = `/api/auth/captcha?t=${Date.now()}`;
    });
    document.querySelectorAll("[data-captcha] input").forEach((i) => { i.value = ""; });
}

function switchAuthMode(mode) {
    const wanted = MODE_ALIASES[mode] || mode;
    currentMode = AUTH_MODES[wanted] ? wanted : "login";
    Object.entries(AUTH_MODES).forEach(([name, formId]) => {
        const form = document.getElementById(formId);
        if (form) form.style.display = name === currentMode ? "block" : "none";
    });
    authFeedback("");
    if (currentMode === "login" || currentMode === "reset") loadCaptcha();
}

async function submitLogin() {
    authFeedback(`<span style="color:var(--ink-600);">Signing in...</span>`);
    const params = new URLSearchParams(window.location.search);
    const nextUrl = params.get("next");
    try {
        const res = await apiSend("/api/auth/login", "POST", {
            login_id: document.getElementById("li-uid").value.trim(),
            password: document.getElementById("li-pass").value,
            captcha: document.getElementById("li-captcha").value.trim()
        });
        if (res.csrf_token) window.SMART_OPD_CSRF = res.csrf_token;
        if (res.must_change_password) {
            document.getElementById("cp-current").value = document.getElementById("li-pass").value;
            switchAuthMode("change-password");
            const wrap = document.getElementById("cp-consent-wrap");
            wrap.style.display = res.needs_consent ? "flex" : "none";
            document.getElementById("cp-consent").required = Boolean(res.needs_consent);
            authAlert("warning", res.message);
            return;
        }
        authAlert("success", `${res.message} Redirecting...`);
        const role = res.user && res.user.role;
        const safeNext = nextUrl && nextUrl.startsWith("/") && !nextUrl.startsWith("//");
        window.location.href = (safeNext && role !== "patient") ? nextUrl : (res.redirect || "/index.html");
    } catch (err) {
        authAlert("danger", err.message);
        loadCaptcha();
    }
}

async function submitChangePassword() {
    try {
        const res = await apiSend("/api/auth/change-password", "POST", {
            current_password: document.getElementById("cp-current").value,
            new_password: document.getElementById("cp-new").value,
            confirm_password: document.getElementById("cp-confirm").value,
            consent_given: document.getElementById("cp-consent").checked === true
        });
        if (res.csrf_token) window.SMART_OPD_CSRF = res.csrf_token;
        authAlert("success", `${res.message} Redirecting...`);
        window.location.href = res.redirect || "/index.html";
    } catch (err) {
        authAlert("danger", err.message);
    }
}

async function submitResetConfirm(form) {
    try {
        const res = await apiSend("/api/auth/password-reset/confirm", "POST", {
            unique_id: document.getElementById("rs-uid").value.trim(),
            reset_token: document.getElementById("rs-token").value.trim(),
            new_password: document.getElementById("rs-new").value,
            confirm_password: document.getElementById("rs-confirm").value
        });
        authAlert("success", res.message);
        form.reset();
    } catch (err) {
        authAlert("danger", err.message);
    }
}

async function requestResetCode() {
    const uid = document.getElementById("rs-uid").value.trim();
    const captcha = document.getElementById("rs-captcha").value.trim();
    if (!uid || !captcha) {
        authAlert("danger", "Enter your User ID and the captcha letters first.");
        return;
    }
    try {
        const res = await apiSend("/api/auth/password-reset/request", "POST", { unique_id: uid, captcha });
        authAlert("info", res.message);
    } catch (err) {
        authAlert("danger", err.message);
    }
    loadCaptcha();
=======
/* Smart OPD Sign Up, Sign In, Forced Password Change & Reset Logic */

let currentMode = "patient";

function switchAuthMode(mode) {
    const allowed = ["signup", "patient", "doctor", "reset", "change-password"];
    currentMode = allowed.includes(mode) ? mode : "patient";
    document.querySelectorAll(".auth-tab").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.mode === currentMode);
    });
    document.getElementById("form-signup").style.display = currentMode === "signup" ? "block" : "none";
    document.getElementById("form-patient").style.display = currentMode === "patient" ? "block" : "none";
    document.getElementById("form-doctor").style.display = currentMode === "doctor" ? "block" : "none";
    const cpForm = document.getElementById("form-change-password");
    if (cpForm) cpForm.style.display = currentMode === "change-password" ? "block" : "none";
    const rsForm = document.getElementById("form-reset");
    if (rsForm) rsForm.style.display = currentMode === "reset" ? "block" : "none";
    document.getElementById("auth-feedback").innerHTML = "";
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
}

document.addEventListener("DOMContentLoaded", () => {
    const params = new URLSearchParams(window.location.search);
<<<<<<< HEAD
    switchAuthMode(params.get("mode") || params.get("role") || "login");
    if (params.get("reason") === "expired") {
        authAlert("warning", "Your session expired due to inactivity. Please sign in again.");
    }

    const onSubmit = (id, handler) => {
        const form = document.getElementById(id);
        form.addEventListener("submit", (e) => { e.preventDefault(); handler(form); });
    };
    onSubmit("form-login", submitLogin);
    onSubmit("form-change-password", submitChangePassword);
    onSubmit("form-reset", submitResetConfirm);
    document.getElementById("rs-request-btn").addEventListener("click", requestResetCode);
    document.querySelectorAll("[data-captcha-refresh]").forEach((b) => b.addEventListener("click", loadCaptcha));
});
=======
    const modeParam = params.get("mode") || params.get("role") || "patient";
    switchAuthMode(modeParam);

    document.querySelectorAll(".auth-tab").forEach((btn) => {
        btn.addEventListener("click", () => switchAuthMode(btn.dataset.mode));
    });

    document.getElementById("form-signup").addEventListener("submit", async (e) => {
        e.preventDefault();
        const msg = document.getElementById("auth-feedback");
        msg.innerHTML = `<span style="color:var(--ink-600);">Verifying Unique ID and activating account...</span>`;
        try {
            const res = await apiSend("/api/auth/signup", "POST", {
                unique_id: document.getElementById("su-uid").value.trim(),
                patient_name: document.getElementById("su-name").value.trim(),
                password: document.getElementById("su-pass").value,
                confirm_password: document.getElementById("su-confirm").value,
                consent_given: document.getElementById("su-consent") ? document.getElementById("su-consent").checked : true
            });
            if (res.csrf_token) window.SMART_OPD_CSRF = res.csrf_token;
            msg.innerHTML = `<div class="alert alert-success" style="margin-top:0;">${escapeHtml(res.message)} Redirecting...</div>`;
            window.location.href = res.redirect || "/patient-portal.html";
        } catch (err) {
            msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
        }
    });

    document.getElementById("form-patient").addEventListener("submit", async (e) => {
        e.preventDefault();
        await submitLogin("patient", document.getElementById("pi-uid").value.trim(), document.getElementById("pi-pass").value);
    });

    document.getElementById("form-doctor").addEventListener("submit", async (e) => {
        e.preventDefault();
        await submitLogin("staff", document.getElementById("di-uid").value.trim(), document.getElementById("di-pass").value);
    });

    const cpForm = document.getElementById("form-change-password");
    if (cpForm) {
        cpForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const msg = document.getElementById("auth-feedback");
            try {
                const res = await apiSend("/api/auth/change-password", "POST", {
                    current_password: document.getElementById("cp-current").value,
                    new_password: document.getElementById("cp-new").value,
                    confirm_password: document.getElementById("cp-confirm").value
                });
                if (res.csrf_token) window.SMART_OPD_CSRF = res.csrf_token;
                msg.innerHTML = `<div class="alert alert-success" style="margin-top:0;">${escapeHtml(res.message)} Redirecting...</div>`;
                window.location.href = res.redirect || "/index.html";
            } catch (err) {
                msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
            }
        });
    }

    const rsForm = document.getElementById("form-reset");
    if (rsForm) {
        rsForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const msg = document.getElementById("auth-feedback");
            try {
                const res = await apiSend("/api/auth/password-reset/confirm", "POST", {
                    unique_id: document.getElementById("rs-uid").value.trim(),
                    reset_token: document.getElementById("rs-token").value.trim(),
                    new_password: document.getElementById("rs-new").value,
                    confirm_password: document.getElementById("rs-confirm").value
                });
                msg.innerHTML = `<div class="alert alert-success" style="margin-top:0;">${escapeHtml(res.message)}</div>`;
                rsForm.reset();
            } catch (err) {
                msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
            }
        });

        document.getElementById("rs-request-btn").addEventListener("click", async () => {
            const msg = document.getElementById("auth-feedback");
            const uid = document.getElementById("rs-uid").value.trim();
            if (!uid) {
                msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">Enter your User / Unique ID first.</div>`;
                return;
            }
            try {
                const res = await apiSend("/api/auth/password-reset/request", "POST", { unique_id: uid });
                msg.innerHTML = `<div class="alert alert-info" style="margin-top:0;">${escapeHtml(res.message)}</div>`;
            } catch (err) {
                msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
            }
        });
    }
});

async function submitLogin(role, loginId, password) {
    const msg = document.getElementById("auth-feedback");
    const params = new URLSearchParams(window.location.search);
    const nextUrl = params.get("next");
    msg.innerHTML = `<span style="color:var(--ink-600);">Signing in...</span>`;
    try {
        const res = await apiSend("/api/auth/login", "POST", {
            login_id: loginId,
            password,
            role
        });
        if (res.csrf_token) window.SMART_OPD_CSRF = res.csrf_token;
        if (res.must_change_password) {
            switchAuthMode("change-password");
            document.getElementById("auth-feedback").innerHTML = `<div class="alert alert-warning" style="margin-top:0;">${escapeHtml(res.message)}</div>`;
            return;
        }
        msg.innerHTML = `<div class="alert alert-success" style="margin-top:0;">${escapeHtml(res.message)} Redirecting...</div>`;
        if (nextUrl && nextUrl.startsWith("/") && !nextUrl.startsWith("//") && role !== "patient") {
            window.location.href = nextUrl;
        } else {
            window.location.href = res.redirect || "/patient-portal.html";
        }
    } catch (err) {
        msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
    }
}
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
