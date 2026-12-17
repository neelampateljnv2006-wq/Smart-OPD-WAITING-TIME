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
}

document.addEventListener("DOMContentLoaded", () => {
    const params = new URLSearchParams(window.location.search);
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
