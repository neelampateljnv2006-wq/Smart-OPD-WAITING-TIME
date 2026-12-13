/* Shared Live Status Poller, Cross-Tab Sync & Chart.js Manager for Smart OPD */
(function () {
    const CHANNEL_NAME = "smart_opd_live";
    const channel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(CHANNEL_NAME) : null;
    const listeners = [];
    const charts = {};
    let latestPayload = null;
    let pollTimer = null;

    function upsertChart(canvasId, configBuilder) {
        const canvas = document.getElementById(canvasId);
        if (!canvas || typeof window.Chart === "undefined") return;
        const cfg = configBuilder();
        const existing = charts[canvasId];
        if (existing) {
            existing.data = cfg.data;
            if (cfg.options) {
                existing.options = cfg.options;
            }
            existing.update("none");
            return;
        }
        charts[canvasId] = new window.Chart(canvas.getContext("2d"), cfg);
    }

    function setText(id, val) {
        const el = document.getElementById(id);
        if (el) el.textContent = val;
    }

    function renderCommonStrips(data) {
        if (!data || !data.counts) return;
        const c = data.counts;
        setText("live-count-active", c.active);
        setText("live-count-discharged", c.discharged);
        setText("live-count-total", c.total);
        setText("live-count-queue", c.queue_active);
        setText("live-count-predictions", c.predictions_logged);
        setText("live-updated-at", data.updated_at || "Just now");
        const sbBadge = document.getElementById("sidebar-queue-badge");
        if (sbBadge && c.queue_active !== undefined) {
            sbBadge.textContent = c.queue_active;
            sbBadge.style.display = Number(c.queue_active) > 0 ? "inline-block" : "none";
        }
    }

    function renderLiveCharts(data) {
        if (!data || typeof window.Chart === "undefined") return;

        // 1. Live Department Workload & Active Patients
        const depts = data.by_department || [];
        upsertChart("live-dept-chart", () => ({
            type: "bar",
            data: {
                labels: depts.map((d) => d.department),
                datasets: [
                    {
                        label: "Total Visits",
                        data: depts.map((d) => d.total || 0),
                        backgroundColor: "rgba(15, 118, 110, 0.82)",
                        borderRadius: 4,
                        yAxisID: "y",
                    },
                    {
                        label: "Active Now",
                        data: depts.map((d) => d.active || 0),
                        backgroundColor: "rgba(234, 88, 12, 0.90)",
                        borderRadius: 4,
                        yAxisID: "y",
                    },
                    {
                        label: "Avg Wait (min)",
                        type: "line",
                        data: depts.map((d) => d.avg_wait_mins || 0),
                        borderColor: "#dc2626",
                        backgroundColor: "#dc2626",
                        tension: 0.25,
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
                    y: { beginAtZero: true, title: { display: true, text: "Patients" } },
                    y1: {
                        beginAtZero: true,
                        position: "right",
                        grid: { drawOnChartArea: false },
                        title: { display: true, text: "Mean Wait (min)" },
                    },
                },
            },
        }));

        // 2. Live Arrivals & Mean Wait by Hour
        const hours = data.by_hour || [];
        upsertChart("live-hourly-chart", () => ({
            type: "bar",
            data: {
                labels: hours.map((h) => `${String(h.hour).padStart(2, "0")}:00`),
                datasets: [
                    {
                        label: "Patient Arrivals",
                        data: hours.map((h) => h.arrivals || 0),
                        backgroundColor: "rgba(37, 99, 235, 0.78)",
                        borderRadius: 4,
                        yAxisID: "y",
                    },
                    {
                        label: "Mean Wait (min)",
                        type: "line",
                        data: hours.map((h) => h.avg_wait_mins || 0),
                        borderColor: "#ea580c",
                        backgroundColor: "#ea580c",
                        tension: 0.25,
                        yAxisID: "y1",
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: "index", intersect: false },
                scales: {
                    y: { beginAtZero: true, title: { display: true, text: "Arrivals" } },
                    y1: {
                        beginAtZero: true,
                        position: "right",
                        grid: { drawOnChartArea: false },
                        title: { display: true, text: "Mean Wait (min)" },
                    },
                },
            },
        }));

        // 3. Active vs Discharged Patient Status Breakdown
        const counts = data.counts || {};
        upsertChart("live-status-chart", () => ({
            type: "doughnut",
            data: {
                labels: ["Active", "Discharged", "Cancelled"],
                datasets: [
                    {
                        data: [counts.active || 0, counts.discharged || 0, counts.cancelled || 0],
                        backgroundColor: ["#ea580c", "#0f766e", "#64748b"],
                        borderWidth: 1,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { position: "bottom" } },
            },
        }));

        // 4. Registration Type & Peak vs Off-Peak Wait
        const reg = data.by_registration_type || [];
        const peak = data.by_peak_hour || [];
        const labels = [
            ...reg.map((r) => `Reg: ${r.registration_type}`),
            ...peak.map((p) => (p.is_peak_hour === "Yes" ? "Peak Hour (Yes)" : "Off-Peak (No)")),
        ];
        const values = [
            ...reg.map((r) => r.avg_wait_mins || 0),
            ...peak.map((p) => p.avg_wait_mins || 0),
        ];
        const colors = [
            ...reg.map(() => "rgba(15, 118, 110, 0.85)"),
            ...peak.map((p) => (p.is_peak_hour === "Yes" ? "rgba(220, 38, 38, 0.85)" : "rgba(37, 99, 235, 0.85)")),
        ];
        upsertChart("live-reg-peak-chart", () => ({
            type: "bar",
            data: {
                labels,
                datasets: [
                    {
                        label: "Mean Wait (mins)",
                        data: values,
                        backgroundColor: colors,
                        borderRadius: 4,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: { y: { beginAtZero: true, title: { display: true, text: "Mean Wait (min)" } } },
            },
        }));
    }

    async function refreshNow(reason) {
        try {
            const res = await fetch(`/api/live-status?_=${Date.now()}`, { cache: "no-store" });
            if (!res.ok) return null;
            const data = await res.json();
            latestPayload = data;
            renderCommonStrips(data);
            renderLiveCharts(data);
            listeners.forEach((fn) => {
                try {
                    fn(data, reason || "refresh");
                } catch (err) {
                    console.error("SmartOpdLive listener error:", err);
                }
            });
            return data;
        } catch (err) {
            console.warn("Live status refresh skipped:", err);
            return null;
        }
    }

    async function notifyLiveUpdate(reason) {
        const data = await refreshNow(reason || "mutation");
        const msg = { reason: reason || "mutation", ts: Date.now() };
        if (channel) {
            try {
                channel.postMessage(msg);
            } catch {
                // ignore channel close errors
            }
        }
        try {
            localStorage.setItem("smart_opd_live_ping", JSON.stringify(msg));
        } catch {
            // ignore storage errors
        }
        return data;
    }

    function onUpdate(fn) {
        if (typeof fn === "function") {
            listeners.push(fn);
            if (latestPayload) fn(latestPayload, "initial_cache");
        }
    }

    if (channel) {
        channel.onmessage = () => refreshNow("broadcast");
    }
    window.addEventListener("storage", (ev) => {
        if (ev.key === "smart_opd_live_ping") refreshNow("storage_ping");
    });

    function hasLiveTargets() {
        return Boolean(
            document.getElementById("live-count-active") ||
            document.getElementById("live-dept-chart") ||
            document.getElementById("live-hourly-chart") ||
            document.getElementById("live-status-chart") ||
            document.getElementById("live-reg-peak-chart")
        );
    }

    document.addEventListener("DOMContentLoaded", () => {
        if (!hasLiveTargets()) return;
        refreshNow("dom_ready");
        if (!pollTimer) {
            pollTimer = window.setInterval(() => {
                if (document.visibilityState !== "hidden") {
                    refreshNow("poll");
                }
            }, 45000);
        }
    });

    window.SmartOpdLive = {
        refreshNow,
        notifyLiveUpdate,
        onUpdate,
        getLatest: () => latestPayload,
    };
})();
