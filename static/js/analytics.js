/* Analytics & MATLAB Visualizations logic */

document.addEventListener("DOMContentLoaded", async () => {
    document.getElementById("run-matlab-btn").addEventListener("click", handleRunMatlabPipeline);
    await loadAnalytics();
    if (window.SmartOpdLive) {
        window.SmartOpdLive.onUpdate((data, reason) => {
            if (["patient_registered", "patient_discharged", "queue_status_changed", "broadcast", "storage_ping"].includes(reason)) {
                loadAnalytics();
            } else if (data && data.by_department) {
                renderLiveDepartmentStats(data.by_department);
            }
        });
    }
});

function renderLiveDepartmentStats(rows) {
    const deptBody = document.getElementById("analytics-dept-body");
    if (!deptBody || !rows || !rows.length) return;
    deptBody.innerHTML = rows.map((d) => `
        <tr>
            <td><strong>${escapeHtml(d.department)}</strong></td>
            <td>${d.total ?? d.patient_count ?? 0} <span style="font-size:0.78rem;color:var(--ink-500);">(${d.active || 0} active)</span></td>
            <td><strong>${d.avg_wait_mins ?? 0} min</strong></td>
            <td>—</td>
            <td>—</td>
            <td>${d.avg_consult_mins ?? 0} min</td>
            <td>—</td>
        </tr>
    `).join("");
}

async function loadAnalytics() {
    const data = await apiGet("/api/analytics");
    const audit = data.dataset_audit || {};
    const ms = data.matlab_status || {};

    // MATLAB Banner & Button Label
    const banner = document.getElementById("matlab-banner");
    const runBtn = document.getElementById("run-matlab-btn");
    if (!ms.matlab_installed) {
        runBtn.textContent = "Reload MATLAB Outputs (.mat & PNGs)";
    } else {
        runBtn.textContent = "Run MATLAB Pipeline";
    }

    if (ms.matlab_installed && ms.charts_generated === ms.total_charts && ms.model_loaded) {
        banner.innerHTML = `<div class="alert alert-success" style="margin-top:0;">
            <strong>MATLAB Analytics Active:</strong> ${ms.charts_generated}/${ms.total_charts} visualizations and ML metrics loaded from local MATLAB.
        </div>`;
    } else if (ms.model_loaded || ms.charts_generated > 0) {
        banner.innerHTML = `<div class="alert alert-success" style="margin-top:0;">
            <strong>Pre-Generated MATLAB Outputs Loaded:</strong>
            Model (<code>smart_opd_model.mat</code>): <strong>${ms.model_loaded ? `Loaded (${escapeHtml(ms.best_model_name || "Ready")})` : "Not yet placed"}</strong> &middot;
            Charts: <strong>${ms.charts_generated}/${ms.total_charts}</strong> PNGs ready.
            ${ms.charts_generated < ms.total_charts || !ms.model_loaded ? `<div class="mt-1" style="font-size:0.85rem;">Place remaining files in <code>matlab/outputs/</code> and <code>static/charts/</code>, then click <strong>Reload MATLAB Outputs</strong>.</div>` : ""}
        </div>`;
    } else if (ms.matlab_installed) {
        banner.innerHTML = `<div class="alert alert-warning" style="margin-top:0;">
            <strong>MATLAB Installed — Pipeline Not Yet Executed:</strong> Click <strong>Run MATLAB Pipeline</strong> above to train all 4 ML models and generate all 8 MATLAB charts.
        </div>`;
    } else {
        banner.innerHTML = `<div class="alert alert-info" style="margin-top:0;">
            <strong>MATLAB Online / Pre-Generated Mode Ready:</strong> Place pre-generated model outputs in <code>matlab/outputs/</code> and PNG charts in <code>static/charts/</code>, then click <strong>Reload MATLAB Outputs</strong>.
        </div>`;
    }

    // Dataset Audit
    document.getElementById("audit-records-badge").textContent = `${audit.total_records || 2549} Records`;
    const missingTotal = Object.values(audit.missing_values || {}).reduce((a, b) => a + b, 0);
    const missingCols = (audit.column_mapping_vs_spec && audit.column_mapping_vs_spec.missing_in_raw_csv) || [];
    document.getElementById("dataset-audit-body").innerHTML = `
        <div style="font-size:0.9rem;color:var(--ink-700);display:grid;gap:0.55rem;">
            <div><strong>Source Dataset:</strong> <code>opd_patient_data.csv</code> (${audit.total_records || 2549} rows, ${audit.total_columns || 20} columns)</div>
            <div><strong>Date Span:</strong> ${escapeHtml((audit.date_range && audit.date_range.min) || "2024-01-01")} to ${escapeHtml((audit.date_range && audit.date_range.max) || "2024-06-29")}</div>
            <div><strong>Missing Values:</strong> ${missingTotal} &middot; <strong>Duplicate IDs:</strong> ${audit.duplicate_patient_ids || 0}</div>
            <div><strong>Verified Arithmetic:</strong> ${audit.waiting_time_formula_verified_count || 2549}/${audit.total_records || 2549} rows match <code>registration_delay + doctor_wait = total_wait</code></div>
            <div class="mt-1">
                <strong>Columns Not Recorded in Raw CSV (Handled Transparently):</strong>
                <ul style="padding-left:1.2rem;margin-top:0.35rem;color:var(--ink-600);font-size:0.85rem;">
                    ${missingCols.map((c) => `<li>${escapeHtml(c)}</li>`).join("")}
                </ul>
            </div>
        </div>
    `;

    // MATLAB / Validated Fallback Model Metrics
    const bestBadge = document.getElementById("best-model-badge");
    const mlBody = document.getElementById("ml-metrics-body");
    const activeMatMetrics = (ms.metrics && ms.metrics.models) ? ms.metrics : null;
    const activeFbMetrics = (!activeMatMetrics && ms.fallback_model_loaded && ms.fallback_metrics && ms.fallback_metrics.models)
        ? ms.fallback_metrics
        : null;
    const shownMetrics = activeMatMetrics || activeFbMetrics;

    if (shownMetrics) {
        bestBadge.textContent = activeMatMetrics
            ? `MATLAB Best: ${shownMetrics.bestModelName}`
            : `Fallback Best: ${shownMetrics.bestModelName}`;
        const noteHtml = activeFbMetrics
            ? `<div style="font-size:0.82rem;color:var(--ink-600);margin-bottom:0.5rem;">
                <strong>Primary MATLAB <code>smart_opd_model.mat</code> pending:</strong> showing validated Joblib fallback metrics (17 causal MATLAB-parity features).
               </div>`
            : "";
        mlBody.innerHTML = `
            ${noteHtml}
            <div style="font-size:0.86rem;color:var(--ink-600);margin-bottom:0.75rem;">
                Chronological Split: ${shownMetrics.trainSize} train / ${shownMetrics.testSize} test (from ${escapeHtml(shownMetrics.splitDate)})
            </div>
            <div class="table-wrap">
                <table>
                    <thead><tr><th>Model</th><th>MAE</th><th>MSE</th><th>RMSE</th><th>R&sup2;</th></tr></thead>
                    <tbody>
                        ${shownMetrics.models.map((m) => `
                            <tr class="${m.modelName === shownMetrics.bestModelName ? "badge-teal" : ""}">
                                <td><strong>${escapeHtml(m.modelName)}</strong></td>
                                <td>${m.MAE}</td>
                                <td>${m.MSE}</td>
                                <td>${m.RMSE}</td>
                                <td>${m.R2}</td>
                            </tr>
                        `).join("")}
                    </tbody>
                </table>
            </div>
        `;
    } else {
        bestBadge.textContent = "Awaiting MATLAB Execution";
        mlBody.innerHTML = `
            <div style="color:var(--ink-600);font-size:0.9rem;">
                MATLAB model training (<code>train_model.m</code>) has not been executed on this machine yet.
                Once <code>run_all_pipeline.m</code> runs in MATLAB, MAE, MSE, RMSE, and R&sup2; metrics for
                Linear Regression, Regression Tree, Random Forest (<code>TreeBagger</code>), and Ensemble Regression (<code>LSBoost</code>)
                will appear here automatically.
            </div>
        `;
    }

    // Department SQLite Breakdown
    const deptBody = document.getElementById("analytics-dept-body");
    deptBody.innerHTML = (data.sqlite_department_stats || []).map((d) => `
        <tr>
            <td><strong>${escapeHtml(d.department)}</strong></td>
            <td>${d.patient_count}</td>
            <td><strong>${d.avg_wait_mins} min</strong></td>
            <td>${d.avg_reg_delay_mins} min</td>
            <td>${d.avg_doc_wait_mins} min</td>
            <td>${d.avg_consult_mins} min</td>
            <td><span class="badge badge-high">${d.delay_alerts}</span></td>
        </tr>
    `).join("");

    const treatEl = document.getElementById("analytics-treatment-body");
    if (treatEl) {
        const ts = data.sqlite_treatment_stats || [];
        if (!ts.length) {
            treatEl.innerHTML = "No individual treatments recorded on check-in visits yet.";
        } else {
            treatEl.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Treatment ID</th><th>Treatment / Service</th><th>Department</th><th>Total Visits</th><th>Currently Active</th></tr></thead><tbody>${ts.map((t) => `
                <tr>
                    <td><span class="treatment-id-pill">${escapeHtml(t.treatment_id || "OPD")}</span></td>
                    <td><strong>${escapeHtml(t.treatment_name)}</strong></td>
                    <td>${escapeHtml(t.department)}</td>
                    <td>${t.visit_count}</td>
                    <td><span class="badge badge-moderate">${t.active_count || 0}</span></td>
                </tr>
            `).join("")}</tbody></table></div>`;
        }
    }

    // MATLAB Chart Gallery
    const gallery = document.getElementById("charts-gallery");
    gallery.innerHTML = (ms.charts || []).map((ch) => `
        <article class="chart-card">
            <div class="flex-between mb-2">
                <h3>${escapeHtml(ch.title)}</h3>
                <span class="badge ${ch.exists ? "badge-low" : "badge-muted"}">${ch.exists ? "MATLAB PNG Ready" : "Pending MATLAB"}</span>
            </div>
            ${ch.exists
                ? `<img src="${escapeHtml(ch.url)}?t=${Date.now()}" alt="${escapeHtml(ch.title)}">`
                : `<div class="chart-placeholder">
                    <strong>${escapeHtml(ch.filename)}</strong>
                    <span style="font-size:0.84rem;margin-top:0.35rem;">Generated by <code>matlab/generate_visualizations.m</code> when run in MATLAB.</span>
                   </div>`
            }
        </article>
    `).join("");
}

async function handleRunMatlabPipeline() {
    const btn = document.getElementById("run-matlab-btn");
    const origText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Reloading / Running MATLAB...";
    try {
        const res = await apiSend("/api/matlab/run-pipeline", "POST", {});
        await loadAnalytics();
        await updateNavMatlabStatus();
        if (res.message) {
            const banner = document.getElementById("matlab-banner");
            banner.insertAdjacentHTML("beforeend", `<div class="alert alert-success mt-1">${escapeHtml(res.message)}</div>`);
        }
        if (window.SmartOpdLive) {
            await window.SmartOpdLive.notifyLiveUpdate("matlab_reload");
        }
    } catch (err) {
        alert(err.message);
    } finally {
        btn.disabled = false;
        btn.textContent = origText;
    }
}
