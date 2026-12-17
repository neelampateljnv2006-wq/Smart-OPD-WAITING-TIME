/* Shared Interactive OPD Departments, 51 Treatments & 9 Additional Services Manager */
(function () {
    let cachedCatalog = null;

    const DEPT_ICONS = {
        stethoscope: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4.8 2.3A.3.3 0 1 0 5 2H4a2 2 0 0 0-2 2v5a6 6 0 0 0 6 6v0a6 6 0 0 0 6-6V4a2 2 0 0 0-2-2h-1"/><path d="M8 15v1a6 6 0 0 0 6 6v0a6 6 0 0 0 6-6v-4"/><circle cx="20" cy="10" r="2"/></svg>',
        bone: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 10c.7-.7 1.69 0 2.5 0a2.5 2.5 0 1 0 0-5 .5.5 0 0 1-.5-.5 2.5 2.5 0 1 0-5 0c0 .81.7 1.8 0 2.5l-7 7c-.7.7-1.69 0-2.5 0a2.5 2.5 0 0 0 0 5c.28 0 .5.22.5.5a2.5 2.5 0 1 0 5 0c0-.81-.7-1.8 0-2.5Z"/></svg>',
        heart: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/></svg>',
        shield: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
        baby: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="8" r="5"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/></svg>',
        flower: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M12 2a4 4 0 0 0 0 7 4 4 0 0 0 0-7zM12 15a4 4 0 0 0 0 7 4 4 0 0 0 0-7zM2 12a4 4 0 0 0 7 0 4 4 0 0 0-7 0zM15 12a4 4 0 0 0 7 0 4 4 0 0 0-7 0z"/></svg>',
        ear: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 8.5a6.5 6.5 0 1 1 13 0c0 6-6 6-6 10a3.5 3.5 0 1 1-7 0"/><path d="M15 8.5a2.5 2.5 0 0 0-5 0v1a2 2 0 1 1 0 4"/></svg>',
        eye: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>',
    };

    async function loadTreatmentsCatalog(forceRefresh) {
        if (cachedCatalog && !forceRefresh) return cachedCatalog;
        cachedCatalog = await apiGet("/api/treatments");
        return cachedCatalog;
    }

    function populateTreatmentSelect(selectEl, department, includeServices) {
        if (!selectEl || !cachedCatalog) return;
        const prevVal = selectEl.value;
        const all = cachedCatalog.all_treatments || [];
        const deptItems = all.filter((t) => t.category === "department" && (!department || t.department === department));
        const svcItems = includeServices === false ? [] : all.filter((t) => t.category === "service");

        let html = `<option value="">-- Select Treatment / Consultation Type --</option>`;
        if (deptItems.length) {
            html += `<optgroup label="${escapeHtml(department || "Department")} Treatments">`;
            html += deptItems.map((t) =>
                `<option value="${escapeHtml(t.treatment_id)}" data-name="${escapeHtml(t.treatment_name)}" data-dept="${escapeHtml(t.department)}">[${escapeHtml(t.treatment_id)}] ${escapeHtml(t.treatment_name)} (${t.default_duration_mins}m)</option>`
            ).join("");
            html += `</optgroup>`;
        }
        if (svcItems.length) {
            html += `<optgroup label="Additional OPD Services">`;
            html += svcItems.map((s) =>
                `<option value="${escapeHtml(s.treatment_id)}" data-name="${escapeHtml(s.treatment_name)}" data-dept="${escapeHtml(department || "General Medicine")}">[${escapeHtml(s.treatment_id)}] ${escapeHtml(s.treatment_name)} (${s.default_duration_mins}m)</option>`
            ).join("");
            html += `</optgroup>`;
        }
        selectEl.innerHTML = html;
        if (prevVal && [...selectEl.options].some((o) => o.value === prevVal)) {
            selectEl.value = prevVal;
        }
    }

    function getSelectedTreatmentPayload(selectEl) {
        if (!selectEl || !selectEl.value) return { treatment_id: "", treatment_name: "" };
        const opt = selectEl.options[selectEl.selectedIndex];
        return {
            treatment_id: selectEl.value,
            treatment_name: opt ? (opt.getAttribute("data-name") || opt.textContent) : "",
        };
    }

    function renderInteractiveDirectory(configObj) {
        const deptGrid = document.getElementById(configObj.deptGridId || "catalog-grid");
        const svcGrid = document.getElementById(configObj.servicesGridId || "additional-services-grid");
        const countDepts = document.getElementById(configObj.deptCountId || "treat-count-depts");
        const countTreats = document.getElementById(configObj.treatCountId || "treat-count-total");
        const countSvcs = document.getElementById(configObj.serviceCountId || "treat-count-services");
        const deptFilterEl = document.getElementById(configObj.deptFilterId || "catalog-dept-filter");
        const searchEl = document.getElementById(configObj.searchInputId || "treatment-search");
        const selectedTid = configObj.selectedTreatmentId || "";

        if (!cachedCatalog) return;
        const q = ((searchEl && searchEl.value) || "").trim().toLowerCase();
        const deptF = ((deptFilterEl && deptFilterEl.value) || "").trim().toLowerCase();

        if (countDepts) countDepts.textContent = cachedCatalog.departments_count || 8;
        if (countTreats) countTreats.textContent = cachedCatalog.treatments_count || 51;
        if (countSvcs) countSvcs.textContent = cachedCatalog.services_count || 9;

        const depts = (cachedCatalog.departments || []).filter((g) => {
            if (deptF && deptF !== "services" && g.department.toLowerCase() !== deptF && g.display_department.toLowerCase() !== deptF) {
                return false;
            }
            if (deptF === "services") return false;
            if (!q) return true;
            if (g.department.toLowerCase().includes(q) || g.display_department.toLowerCase().includes(q)) return true;
            return (g.treatments || []).some((t) =>
                t.treatment_name.toLowerCase().includes(q) ||
                t.treatment_id.toLowerCase().includes(q) ||
                (t.description || "").toLowerCase().includes(q)
            );
        });

        if (deptGrid) {
            if (!depts.length) {
                deptGrid.innerHTML = deptF === "services"
                    ? ""
                    : `<div class="card" style="grid-column:1/-1;text-align:center;color:var(--ink-600);">No department treatments matched "${escapeHtml(q)}".</div>`;
            } else {
                deptGrid.innerHTML = depts.map((g) => {
                    const iconSvg = DEPT_ICONS[g.icon] || DEPT_ICONS.stethoscope;
                    const items = (g.treatments || []).filter((t) =>
                        !q ||
                        g.department.toLowerCase().includes(q) ||
                        g.display_department.toLowerCase().includes(q) ||
                        t.treatment_name.toLowerCase().includes(q) ||
                        t.treatment_id.toLowerCase().includes(q) ||
                        (t.description || "").toLowerCase().includes(q)
                    );
                    return `
                        <article class="catalog-dept-card">
                            <div class="flex-between" style="align-items:flex-start;">
                                <div style="display:flex;align-items:center;gap:0.65rem;">
                                    <span class="kpi-icon-orb" style="width:40px;height:40px;color:var(--teal-700);background:var(--teal-50);border:1px solid #a5f3fc;">
                                        ${iconSvg}
                                    </span>
                                    <div>
                                        <div style="font-size:0.72rem;font-weight:700;color:var(--teal-700);text-transform:uppercase;letter-spacing:0.04em;">
                                            ${escapeHtml(g.floor)} &middot; ${escapeHtml(g.code)}
                                        </div>
                                        <h3 style="margin-top:0.1rem;font-size:1.02rem;">${escapeHtml(g.display_department)}</h3>
                                    </div>
                                </div>
                                <span class="badge ${Number(g.available_doctor_count) > 0 ? "badge-low" : "badge-moderate"}">
                                    ${g.available_doctor_count || 0}/${g.doctor_count || 0} Docs &middot; ${items.length} Treatments
                                </span>
                            </div>
                            <p style="font-size:0.84rem;color:var(--ink-600);">${escapeHtml(g.tagline)}</p>
                            <div class="checkup-list">
                                ${items.map((t) => `
                                    <button type="button"
                                            class="treatment-chip ${selectedTid === t.treatment_id ? "selected" : ""}"
                                            data-tid="${escapeHtml(t.treatment_id)}"
                                            data-tname="${escapeHtml(t.treatment_name)}"
                                            data-dept="${escapeHtml(g.department)}">
                                        <div class="treatment-chip-top">
                                            <span style="font-weight:700;font-size:0.86rem;color:var(--ink-900);">${escapeHtml(t.treatment_name)}</span>
                                            <span style="display:inline-flex;align-items:center;gap:0.35rem;">
                                                <span class="treatment-id-pill">${escapeHtml(t.treatment_id)}</span>
                                                <span class="badge badge-info" style="font-size:0.7rem;">${t.default_duration_mins}m</span>
                                            </span>
                                        </div>
                                        <div class="checkup-item-notes">${escapeHtml(t.description || "")}</div>
                                    </button>
                                `).join("")}
                            </div>
                        </article>
                    `;
                }).join("");
            }
        }

        if (svcGrid) {
            const svcs = (cachedCatalog.services || []).filter((s) =>
                (!deptF || deptF === "services") &&
                (!q || s.treatment_name.toLowerCase().includes(q) || s.treatment_id.toLowerCase().includes(q) || (s.description || "").toLowerCase().includes(q))
            );
            if (!svcs.length) {
                svcGrid.innerHTML = `<div class="card" style="grid-column:1/-1;text-align:center;color:var(--ink-600);">No additional OPD services matched current filters.</div>`;
            } else {
                svcGrid.innerHTML = svcs.map((s) => `
                    <button type="button"
                            class="service-card ${selectedTid === s.treatment_id ? "selected" : ""}"
                            data-tid="${escapeHtml(s.treatment_id)}"
                            data-tname="${escapeHtml(s.treatment_name)}"
                            data-dept="General Medicine">
                        <div class="treatment-chip-top" style="width:100%;">
                            <strong style="font-size:0.9rem;color:var(--ink-900);">${escapeHtml(s.treatment_name)}</strong>
                            <span class="treatment-id-pill">${escapeHtml(s.treatment_id)}</span>
                        </div>
                        <span style="font-size:0.8rem;color:var(--ink-600);text-align:left;">${escapeHtml(s.description || "")}</span>
                        <span class="badge badge-teal" style="align-self:flex-start;margin-top:0.2rem;">~${s.default_duration_mins} min</span>
                    </button>
                `).join("");
            }
        }

        // Bind click handlers for selecting a treatment cleanly
        const bindSelect = (selector) => {
            document.querySelectorAll(selector).forEach((el) => {
                el.addEventListener("click", () => {
                    const tid = el.dataset.tid;
                    const tname = el.dataset.tname;
                    const dept = el.dataset.dept;
                    configObj.selectedTreatmentId = tid;
                    document.querySelectorAll(".treatment-chip, .service-card").forEach((b) => b.classList.remove("selected"));
                    el.classList.add("selected");
                    try {
                        sessionStorage.setItem("smart_opd_selected_treatment", JSON.stringify({
                            treatment_id: tid,
                            treatment_name: tname,
                            department: dept
                        }));
                    } catch {
                        // ignore storage restrictions
                    }
                    if (typeof configObj.onSelectTreatment === "function") {
                        configObj.onSelectTreatment({ treatment_id: tid, treatment_name: tname, department: dept });
                    }
                });
            });
        };
        if (deptGrid) bindSelect(`#${deptGrid.id} .treatment-chip`);
        if (svcGrid) bindSelect(`#${svcGrid.id} .service-card`);
    }

    window.SmartOpdTreatments = {
        loadTreatmentsCatalog,
        populateTreatmentSelect,
        getSelectedTreatmentPayload,
        renderInteractiveDirectory,
    };
})();
