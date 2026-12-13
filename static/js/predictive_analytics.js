(function () {
    "use strict";

    let paDeptChart = null;
    let paTrendChart = null;
    let currentPayload = null;
    let trendMode = "wait";
    let pollTimer = null;
    let isLoadingPa = false;

    function esc(s) {
        return String(s ?? "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function setBanner(type, html) {
        const el = document.getElementById("pa-status-banner");
        if (!el) return;
        if (!html) {
            el.innerHTML = "";
            return;
        }
        el.innerHTML = `<div class="alert alert-${esc(type)}">${html}</div>`;
    }

    function applyStatusBadges(data) {
        const statusEl = document.getElementById("pa-model-status");
        const freshEl = document.getElementById("pa-freshness-badge");
        const updEl = document.getElementById("pa-last-updated");

        if (statusEl) {
            statusEl.textContent = data.model_status || "Unknown";
            statusEl.className = "badge " + (
                data.status === "ready" ? "badge-low" :
                data.status === "insufficient_data" ? "badge-moderate" :
                "badge-high"
            );
        }
        if (freshEl) {
            freshEl.textContent = data.data_freshness || "Unknown";
            freshEl.className = "badge " + (
                data.status === "ready" ? "badge-teal" : "badge-info"
            );
        }
        if (updEl) {
            updEl.textContent = data.last_prediction_at || "—";
        }
    }

    function resetUnavailableKpis(data) {
        const setTxt = (id, txt) => {
            const el = document.getElementById(id);
            if (el) el.textContent = txt;
        };
        setTxt("pa-kpi-daily-val", "N/A");
        setTxt("pa-kpi-daily-sub", "Horizon: Next OPD Day · Unit: patients/day");
        setTxt("pa-kpi-wait-val", "N/A");
        setTxt("pa-kpi-wait-sub", "Horizon: Active Shift · Unit: minutes");
        setTxt("pa-kpi-engine", data.model_status || "Prediction model not configured");
        setTxt("pa-kpi-records", `Source records: ${data.historical_row_count ?? 0}`);
        setTxt("pa-kpi-r2", "—");
        setTxt("pa-kpi-rmse", "Genuine evaluation metrics unavailable");

        const tbody = document.getElementById("pa-dept-table-body");
        if (tbody) {
            tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:var(--ink-500);">${esc(data.message || data.error || data.model_status || "Unavailable")}</td></tr>`;
        }
        const mBody = document.getElementById("pa-metrics-body");
        if (mBody) {
            mBody.innerHTML = `<div style="padding:0.75rem;border-radius:10px;background:rgba(15,41,66,0.04);color:var(--ink-600);">${esc(data.model_status || "Prediction model not configured")}</div>`;
        }
        if (paDeptChart) { paDeptChart.destroy(); paDeptChart = null; }
        if (paTrendChart) { paTrendChart.destroy(); paTrendChart = null; }
    }

    function renderDeptChart(workloads) {
        const canvas = document.getElementById("pa-dept-chart");
        if (!canvas || typeof Chart === "undefined") return;
        const labels = workloads.map(w => w.department);
        const loads = workloads.map(w => w.predicted_patient_load);
        const waits = workloads.map(w => w.predicted_avg_wait_mins);

        if (paDeptChart) paDeptChart.destroy();
        paDeptChart = new Chart(canvas, {
            type: "bar",
            data: {
                labels,
                datasets: [
                    {
                        label: "Predicted Daily Load (patients)",
                        data: loads,
                        backgroundColor: "rgba(13, 148, 136, 0.72)",
                        borderColor: "#0d9488",
                        borderWidth: 1,
                        borderRadius: 6,
                        yAxisID: "y",
                    },
                    {
                        label: "Predicted Wait (minutes)",
                        data: waits,
                        type: "line",
                        borderColor: "#2563eb",
                        backgroundColor: "rgba(37, 99, 235, 0.14)",
                        tension: 0.3,
                        pointRadius: 4,
                        yAxisID: "y1",
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: "index", intersect: false },
                plugins: { legend: { position: "top" } },
                scales: {
                    y: {
                        type: "linear",
                        position: "left",
                        beginAtZero: true,
                        title: { display: true, text: "Patients" },
                    },
                    y1: {
                        type: "linear",
                        position: "right",
                        beginAtZero: true,
                        grid: { drawOnChartArea: false },
                        title: { display: true, text: "Minutes" },
                    },
                },
            },
        });
    }

    function renderTrendChart(data) {
        const canvas = document.getElementById("pa-trend-chart");
        if (!canvas || typeof Chart === "undefined" || !data) return;

        const isVolume = trendMode === "volume";
        const series = isVolume
            ? (data.actual_vs_predicted_volume_trend || [])
            : (data.actual_vs_predicted_wait_trend || []);

        const labels = series.map(item => item.date);
        const actualVals = series.map(item => isVolume ? item.actual_count : item.actual_wait_mins);
        const predVals = series.map(item => isVolume ? item.predicted_count : item.predicted_wait_mins);
        const unitLabel = isVolume ? "Patients / Day" : "Waiting Time (minutes)";

        if (paTrendChart) paTrendChart.destroy();
        paTrendChart = new Chart(canvas, {
            type: "line",
            data: {
                labels,
                datasets: [
                    {
                        label: isVolume ? "Actual OPD Volume" : "Actual Avg Wait",
                        data: actualVals,
                        borderColor: "#0f2942",
                        backgroundColor: "rgba(15, 41, 66, 0.10)",
                        borderWidth: 2,
                        tension: 0.25,
                        pointRadius: 3,
                    },
                    {
                        label: isVolume ? "Predicted OPD Volume" : "Predicted Avg Wait",
                        data: predVals,
                        borderColor: "#06b6d4",
                        backgroundColor: "rgba(6, 182, 212, 0.15)",
                        borderDash: [5, 4],
                        borderWidth: 2,
                        tension: 0.25,
                        pointRadius: 3,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: "index", intersect: false },
                plugins: { legend: { position: "top" } },
                scales: {
                    y: {
                        beginAtZero: true,
                        title: { display: true, text: unitLabel },
                    },
                },
            },
        });
    }

    function renderReadyPayload(data) {
        const daily = data.predicted_daily_patient_count || {};
        const wait = data.predicted_avg_wait_mins || {};
        const metrics = data.model_metrics;

        const dailyVal = document.getElementById("pa-kpi-daily-val");
        const dailySub = document.getElementById("pa-kpi-daily-sub");
        if (dailyVal) dailyVal.textContent = `${daily.value ?? "—"} ${daily.unit || "patients/day"}`;
        if (dailySub) {
            dailySub.textContent = `Horizon: ${daily.horizon || "Next OPD Day"} · 7d avg: ${daily.historical_7d_avg ?? "—"}`;
        }

        const waitVal = document.getElementById("pa-kpi-wait-val");
        const waitSub = document.getElementById("pa-kpi-wait-sub");
        if (waitVal) waitVal.textContent = `${wait.value ?? "—"} ${wait.unit || "minutes"}`;
        if (waitSub) {
            waitSub.textContent = `Horizon: ${wait.horizon || "Current Shift"}`;
        }

        const engineEl = document.getElementById("pa-kpi-engine");
        const recEl = document.getElementById("pa-kpi-records");
        if (engineEl) engineEl.textContent = data.model_engine || "Active Bundle";
        if (recEl) recEl.textContent = `DB visits evaluated: ${data.historical_row_count ?? "—"}`;

        const r2El = document.getElementById("pa-kpi-r2");
        const rmseEl = document.getElementById("pa-kpi-rmse");
        if (metrics && metrics.R2 !== null && metrics.R2 !== undefined) {
            if (r2El) r2El.textContent = Number(metrics.R2).toFixed(4);
            if (rmseEl) rmseEl.textContent = `Holdout RMSE: ${Number(metrics.RMSE).toFixed(2)} mins · MAE: ${Number(metrics.MAE).toFixed(2)} mins`;
        } else {
            if (r2El) r2El.textContent = "—";
            if (rmseEl) rmseEl.textContent = "No holdout metric metadata recorded";
        }

        const workloads = data.department_workloads || [];
        renderDeptChart(workloads);
        renderTrendChart(data);

        const tbody = document.getElementById("pa-dept-table-body");
        if (tbody) {
            tbody.innerHTML = workloads.map(w => {
                const badgeCls = w.workload_status === "High"
                    ? "badge-high"
                    : (w.workload_status === "Moderate" ? "badge-moderate" : "badge-low");
                return `<tr>
                    <td><strong>${esc(w.department)}</strong></td>
                    <td>${esc(w.active_queue_count)}</td>
                    <td>${esc(w.upcoming_appointments)}</td>
                    <td><strong>${esc(w.predicted_patient_load)}</strong> pts</td>
                    <td><strong>${esc(w.predicted_avg_wait_mins)}</strong> mins</td>
                    <td><span class="badge ${badgeCls}">${esc(w.workload_status)}</span></td>
                </tr>`;
            }).join("") || `<tr><td colspan="6" style="text-align:center;">No department rows available.</td></tr>`;
        }

        const mBody = document.getElementById("pa-metrics-body");
        if (mBody) {
            if (metrics && (metrics.all_models || []).length > 0) {
                const rows = metrics.all_models.map(m => {
                    const isBest = m.modelName === metrics.best_model_name;
                    return `<tr style="${isBest ? "background:rgba(13,148,136,0.08);font-weight:700;" : ""}">
                        <td>${esc(m.modelName)} ${isBest ? '<span class="badge badge-teal">Selected</span>' : ""}</td>
                        <td>${Number(m.MAE).toFixed(3)}</td>
                        <td>${Number(m.RMSE).toFixed(3)}</td>
                        <td>${Number(m.R2).toFixed(4)}</td>
                    </tr>`;
                }).join("");
                mBody.innerHTML = `
                    <div style="font-size:0.8rem;color:var(--ink-500);margin-bottom:0.45rem;">
                        Train rows: <strong>${esc(metrics.train_size ?? "—")}</strong> ·
                        Holdout test rows: <strong>${esc(metrics.test_size ?? "—")}</strong> ·
                        Split date: <strong>${esc(metrics.split_date ?? "—")}</strong>
                    </div>
                    <table>
                        <thead><tr><th>Model</th><th>MAE (min)</th><th>RMSE (min)</th><th>R²</th></tr></thead>
                        <tbody>${rows}</tbody>
                    </table>`;
            } else if (metrics && metrics.RMSE != null) {
                mBody.innerHTML = `<table>
                    <tbody>
                        <tr><td>Selected Model</td><td><strong>${esc(metrics.best_model_name)}</strong></td></tr>
                        <tr><td>MAE</td><td><strong>${Number(metrics.MAE).toFixed(3)} min</strong></td></tr>
                        <tr><td>RMSE</td><td><strong>${Number(metrics.RMSE).toFixed(3)} min</strong></td></tr>
                        <tr><td>R²</td><td><strong>${Number(metrics.R2).toFixed(4)}</strong></td></tr>
                    </tbody>
                </table>`;
            } else {
                mBody.innerHTML = `<div style="color:var(--ink-500);">Verified holdout metrics not available for active model.</div>`;
            }
        }
    }

    async function loadPredictiveAnalytics(forceRefresh) {
        if (isLoadingPa) return;
        isLoadingPa = true;
        const url = forceRefresh
            ? "/api/predictive-analytics?refresh=1"
            : "/api/predictive-analytics";
        try {
            const resp = await fetch(url, { cache: "no-store" });
            const data = await resp.json();
            currentPayload = data;
            applyStatusBadges(data);

            if (!data.configured || data.status === "not_configured") {
                setBanner("warning", `<strong>Prediction model not configured:</strong> ${esc(data.message || data.error || "No trained MATLAB/.mat or validated Joblib model was found.")}`);
                resetUnavailableKpis(data);
                return;
            }

            if (!resp.ok || data.status === "db_unavailable" || data.status === "error") {
                setBanner("danger", `<strong>Service Notice:</strong> ${esc(data.error || "Unable to fetch predictions right now.")}`);
                resetUnavailableKpis(data);
                return;
            }

            if (!data.sufficient_data || data.status === "insufficient_data") {
                setBanner("warning", `<strong>Insufficient Historical Data:</strong> ${esc(data.message || "More completed OPD visits are needed.")}`);
                resetUnavailableKpis(data);
                return;
            }

            setBanner("", "");
            renderReadyPayload(data);
        } catch (err) {
            setBanner("danger", `<strong>Network Notice:</strong> Could not reach automated predictive analytics endpoint.`);
        } finally {
            isLoadingPa = false;
        }
    }

    function bindEvents() {
        const refreshBtn = document.getElementById("pa-refresh-btn");
        if (refreshBtn) {
            refreshBtn.addEventListener("click", async () => {
                refreshBtn.disabled = true;
                refreshBtn.textContent = "Refreshing...";
                try {
                    const res = await fetch("/api/predictive-analytics/refresh", { method: "POST" });
                    const data = await res.json();
                    currentPayload = data;
                    applyStatusBadges(data);
                    if (res.ok && data.status === "ready") {
                        setBanner("", "");
                        renderReadyPayload(data);
                        if (window.SmartOpdLive && typeof window.SmartOpdLive.notifyLiveUpdate === "function") {
                            window.SmartOpdLive.notifyLiveUpdate("predictive_refresh");
                        }
                    } else if (!data.configured || data.status === "not_configured") {
                        setBanner("warning", `<strong>Prediction model not configured:</strong> ${esc(data.message || data.error || "No trained model configured.")}`);
                        resetUnavailableKpis(data);
                    } else {
                        await loadPredictiveAnalytics(true);
                    }
                } finally {
                    refreshBtn.disabled = false;
                    refreshBtn.textContent = "Refresh Predictions";
                }
            });
        }

        document.querySelectorAll(".pa-trend-toggle").forEach(btn => {
            btn.addEventListener("click", () => {
                document.querySelectorAll(".pa-trend-toggle").forEach(b => {
                    b.classList.remove("active", "btn-primary");
                    b.classList.add("btn-secondary");
                });
                btn.classList.add("active", "btn-primary");
                btn.classList.remove("btn-secondary");
                trendMode = btn.getAttribute("data-mode") === "volume" ? "volume" : "wait";
                if (currentPayload && currentPayload.status === "ready") {
                    renderTrendChart(currentPayload);
                }
            });
        });

        // Automatically recompute whenever live OPD queue/patient actions broadcast an update
        if (window.SmartOpdLive && typeof window.SmartOpdLive.onUpdate === "function") {
            window.SmartOpdLive.onUpdate((_data, reason) => {
                if (reason === "predictive_refresh") return;
                loadPredictiveAnalytics(false);
            });
        }

        // Lightweight scheduled polling (60s) cleanly honoring backend DB-fingerprint cache
        pollTimer = setInterval(() => {
            if (document.visibilityState !== "hidden") {
                loadPredictiveAnalytics(false);
            }
        }, 60000);
    }

    document.addEventListener("DOMContentLoaded", () => {
        if (!document.getElementById("predictive-analytics-section")) return;
        bindEvents();
        loadPredictiveAnalytics(false);
    });
})();
