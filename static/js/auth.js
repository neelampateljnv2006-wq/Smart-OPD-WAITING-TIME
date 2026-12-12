/* Smart OPD Sign Up & Sign In logic */

let currentMode = "patient";

function switchAuthMode(mode) {
    currentMode = ["signup", "patient", "doctor"].includes(mode) ? mode : "patient";
    document.querySelectorAll(".auth-tab").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.mode === currentMode);
    });
    document.getElementById("form-signup").style.display = currentMode === "signup" ? "block" : "none";
    document.getElementById("form-patient").style.display = currentMode === "patient" ? "block" : "none";
    document.getElementById("form-doctor").style.display = currentMode === "doctor" ? "block" : "none";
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
                password: document.getElementById("su-pass").value,
                confirm_password: document.getElementById("su-confirm").value
            });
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
        await submitLogin("doctor", document.getElementById("di-uid").value.trim(), document.getElementById("di-pass").value);
    });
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
        msg.innerHTML = `<div class="alert alert-success" style="margin-top:0;">${escapeHtml(res.message)} Redirecting...</div>`;
        if (nextUrl && nextUrl.startsWith("/") && role === "doctor") {
            window.location.href = nextUrl;
        } else {
            window.location.href = res.redirect || "/patient-portal.html";
        }
    } catch (err) {
        msg.innerHTML = `<div class="alert alert-danger" style="margin-top:0;">${escapeHtml(err.message)}</div>`;
    }
}
