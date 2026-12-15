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
}

document.addEventListener("DOMContentLoaded", () => {
    const params = new URLSearchParams(window.location.search);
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
                email: document.getElementById("su-email") ? document.getElementById("su-email").value.trim() : "",
                mobile: document.getElementById("su-mobile") ? document.getElementById("su-mobile").value.trim() : "",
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

        const otpSendBtn = document.getElementById("rs-otp-send-btn");
        if (otpSendBtn) {
            otpSendBtn.addEventListener("click", async () => {
                const msg = document.getElementById("auth-feedback");
                const uid = document.getElementById("rs-uid").value.trim();
                const contact = document.getElementById("rs-contact").value.trim();
                if (!uid || !contact) {
                    msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">Enter both your Unique ID and registered Email or Mobile.</div>`;
                    return;
                }
                try {
                    const res = await apiSend("/api/auth/forgot-password/request", "POST", { unique_id: uid, contact });
                    msg.innerHTML = `<div class="alert alert-info" style="margin-top:0;">${escapeHtml(res.message)}</div>`;
                } catch (err) {
                    msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
                }
            });
        }

        const otpVerifyBtn = document.getElementById("rs-otp-verify-btn");
        if (otpVerifyBtn) {
            otpVerifyBtn.addEventListener("click", async () => {
                const msg = document.getElementById("auth-feedback");
                const uid = document.getElementById("rs-uid").value.trim();
                const otp = document.getElementById("rs-otp-code").value.trim();
                if (!uid || !otp) {
                    msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">Enter your Unique ID and 6-digit OTP.</div>`;
                    return;
                }
                try {
                    const res = await apiSend("/api/auth/forgot-password/verify-otp", "POST", { unique_id: uid, otp });
                    document.getElementById("rs-token").value = res.reset_token || "";
                    msg.innerHTML = `<div class="alert alert-success" style="margin-top:0;">${escapeHtml(res.message)}</div>`;
                } catch (err) {
                    msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
                }
            });
        }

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
