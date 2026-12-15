const state = {
  services: [],
  incidents: [],
  healthFilter: "all",
  incidentFilter: "all",
  searchQuery: "",
  autoRefreshTimer: null,
};

function escapeHtml(value) {
  const str = String(value ?? "");
  return str
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatTime(isoString) {
  if (!isoString) return "—";
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) return isoString;
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function formatDuration(seconds) {
  const s = Math.max(0, Math.round(Number(seconds || 0)));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  if (m < 60) return `${m}m ${rem}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

function showToast(message, type = "info") {
  const region = document.getElementById("toast-region");
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.textContent = message;
  region.appendChild(toast);
  setTimeout(() => {
    toast.remove();
  }, 3800);
}

async function apiRequest(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (resp.status === 204) return null;
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = data.detail || `Request failed (${resp.status})`;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

async function refreshApiHealth() {
  const pill = document.getElementById("api-health-pill");
  try {
    const data = await apiRequest("/health");
    pill.textContent = `API: ${data.status.toUpperCase()}`;
    pill.className = "health-pill healthy";
  } catch (err) {
    pill.textContent = "API: UNREACHABLE";
    pill.className = "health-pill error";
  }
}

function renderOverview(overview) {
  document.getElementById("kpi-total-services").textContent = overview.total_services;
  document.getElementById("kpi-enabled-sub").textContent = `${overview.enabled_services} enabled`;
  document.getElementById("kpi-up-count").textContent = `${overview.up_count} Up`;
  document.getElementById("kpi-degraded-count").textContent = `${overview.degraded_count} Degraded`;
  document.getElementById("kpi-down-count").textContent = `${overview.down_count} Down`;
  document.getElementById("kpi-unknown-sub").textContent = `${overview.unknown_count} unprobed`;
  document.getElementById("kpi-global-uptime").textContent = `${overview.global_uptime_pct.toFixed(2)}%`;
  document.getElementById("kpi-total-probes").textContent = `${overview.total_probes_recorded} probe runs recorded`;
  document.getElementById("kpi-fleet-p95").textContent = `${overview.fleet_p95_ms.toFixed(2)} ms`;
  document.getElementById("kpi-open-incidents").textContent = overview.open_incidents;
  document.getElementById("kpi-resolved-sub").textContent = `${overview.resolved_incidents} resolved total`;
}

function renderServices() {
  const container = document.getElementById("services-container");
  const query = state.searchQuery.trim().toLowerCase();

  const filtered = state.services.filter((svc) => {
    if (state.healthFilter !== "all" && svc.health_state !== state.healthFilter) {
      return false;
    }
    if (!query) return true;
    return (
      svc.name.toLowerCase().includes(query) ||
      svc.url.toLowerCase().includes(query) ||
      svc.owner_team.toLowerCase().includes(query) ||
      svc.environment.toLowerCase().includes(query)
    );
  });

  if (filtered.length === 0) {
    container.innerHTML = `<div class="empty-state">No services match the current filter. Click <strong>Load Demo Targets</strong> or <strong>+ Register Endpoint</strong> to begin monitoring.</div>`;
    return;
  }

  container.innerHTML = filtered
    .map((svc) => {
      const m = svc.metrics;
      const latest = svc.latest_probe;
      const p95Breach = m.sample_count > 0 && m.p95_ms > svc.sla_latency_ms;
      const errBreach = m.sample_count > 0 && m.error_rate_pct > svc.sla_error_rate_pct;

      const dotsHtml = [...svc.recent_probes]
        .reverse()
        .map((p) => {
          const cls = !p.success ? "fail" : p.sla_breached ? "slow" : "ok";
          const tip = `${formatTime(p.checked_at)} • HTTP ${p.status_code ?? "ERR"} • ${p.latency_ms.toFixed(1)}ms`;
          return `<span class="probe-dot ${cls}" title="${escapeHtml(tip)}"></span>`;
        })
        .join("");

      const latestLabel = latest
        ? `Last: HTTP ${latest.status_code ?? "ERR"} in ${latest.latency_ms.toFixed(1)} ms at ${formatTime(latest.checked_at)}`
        : "Not probed yet";

      return `
        <article class="service-card ${svc.enabled ? "" : "paused"}">
          <div class="service-top">
            <div>
              <div class="service-title-row">
                <span class="badge badge-${svc.health_state}">${svc.health_state}</span>
                <span class="service-name">${escapeHtml(svc.name)}</span>
                <span class="meta-pill">${escapeHtml(svc.environment)}</span>
                <span class="meta-pill">${escapeHtml(svc.owner_team)}</span>
                ${svc.enabled ? "" : `<span class="meta-pill">PAUSED</span>`}
                ${svc.open_incident_count > 0 ? `<span class="badge badge-open">${svc.open_incident_count} open incident</span>` : ""}
              </div>
              <div class="service-url mono">${escapeHtml(svc.method)} ${escapeHtml(svc.url)} <span class="meta-pill">expect ${svc.expected_status}</span></div>
            </div>
            <div class="service-actions">
              <button class="btn btn-primary btn-sm" data-action="probe" data-id="${svc.id}" type="button">Probe Now</button>
              <button class="btn btn-secondary btn-sm" data-action="inspect" data-id="${svc.id}" type="button">Inspect</button>
              <button class="btn btn-secondary btn-sm" data-action="edit" data-id="${svc.id}" type="button">Edit SLA</button>
              <button class="btn btn-secondary btn-sm" data-action="toggle" data-id="${svc.id}" data-enabled="${svc.enabled}" type="button">${svc.enabled ? "Pause" : "Resume"}</button>
              <button class="btn btn-danger btn-sm" data-action="delete" data-id="${svc.id}" type="button">Delete</button>
            </div>
          </div>

          <div class="metrics-row">
            <div class="metric-cell">
              <div class="metric-cell-label">Uptime</div>
              <div class="metric-cell-value mono">${m.uptime_pct.toFixed(2)}%</div>
            </div>
            <div class="metric-cell">
              <div class="metric-cell-label">Error Rate (SLA &le; ${svc.sla_error_rate_pct}%)</div>
              <div class="metric-cell-value mono ${errBreach ? "metric-breach" : ""}">${m.error_rate_pct.toFixed(2)}%</div>
            </div>
            <div class="metric-cell">
              <div class="metric-cell-label">P50 Latency</div>
              <div class="metric-cell-value mono">${m.p50_ms.toFixed(1)} ms</div>
            </div>
            <div class="metric-cell">
              <div class="metric-cell-label">P95 (SLA &le; ${svc.sla_latency_ms} ms)</div>
              <div class="metric-cell-value mono ${p95Breach ? "metric-breach" : ""}">${m.p95_ms.toFixed(1)} ms</div>
            </div>
            <div class="metric-cell">
              <div class="metric-cell-label">P99 Latency</div>
              <div class="metric-cell-value mono">${m.p99_ms.toFixed(1)} ms</div>
            </div>
          </div>

          <div class="spark-strip">
            <div class="probe-dots">${dotsHtml || '<span class="probe-summary-text">No samples yet</span>'}</div>
            <div class="probe-summary-text mono">${escapeHtml(latestLabel)} (${m.sample_count} samples)</div>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderIncidents() {
  const container = document.getElementById("incidents-container");
  const filtered = state.incidents.filter((inc) => {
    if (state.incidentFilter === "all") return true;
    return inc.status === state.incidentFilter;
  });

  if (filtered.length === 0) {
    container.innerHTML = `<div class="empty-state">No ${state.incidentFilter === "all" ? "" : state.incidentFilter + " "}incidents found.</div>`;
    return;
  }

  container.innerHTML = filtered
    .map((inc) => {
      const cardCls = inc.status === "resolved" ? "resolved" : inc.severity;
      const ackLabel = inc.acknowledged_at
        ? `Ack by ${escapeHtml(inc.acknowledged_by)} at ${formatTime(inc.acknowledged_at)}`
        : "Unacknowledged";

      return `
        <article class="incident-card ${cardCls}">
          <div class="incident-head">
            <div class="incident-badges">
              <span class="badge badge-${inc.status}">${inc.status}</span>
              <span class="badge badge-${inc.severity}">${inc.severity}</span>
            </div>
            <span class="meta-pill mono">Breaches: ${inc.breach_count}</span>
          </div>
          <h3 class="incident-title">${escapeHtml(inc.title)}</h3>
          <p class="incident-reason">${escapeHtml(inc.trigger_reason)}</p>
          ${inc.resolution_note ? `<p class="incident-reason" style="margin-top:6px;color:#6ee7b7;">Resolution: ${escapeHtml(inc.resolution_note)}</p>` : ""}
          <div class="incident-meta mono">
            <span>Opened: ${formatTime(inc.opened_at)}</span>
            <span>Duration: ${formatDuration(inc.duration_seconds)}</span>
            <span>${ackLabel}</span>
          </div>
          ${
            inc.status === "open"
              ? `<div class="incident-actions">
                  ${
                    inc.acknowledged_at
                      ? ""
                      : `<button class="btn btn-secondary btn-sm" data-inc-action="ack" data-id="${inc.id}" type="button">Acknowledge</button>`
                  }
                  <button class="btn btn-primary btn-sm" data-inc-action="resolve" data-id="${inc.id}" type="button">Resolve</button>
                </div>`
              : ""
          }
        </article>
      `;
    })
    .join("");
}

async function refreshDashboard() {
  try {
    const [overview, services, incidents] = await Promise.all([
      apiRequest("/api/overview"),
      apiRequest("/api/services"),
      apiRequest("/api/incidents?limit=100"),
    ]);
    state.services = services;
    state.incidents = incidents;
    renderOverview(overview);
    renderServices();
    renderIncidents();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}

function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

function openCreateModal() {
  document.getElementById("service-modal-title").textContent = "Register Monitored Endpoint";
  document.getElementById("service-submit-btn").textContent = "Register Endpoint";
  document.getElementById("svc-id").value = "";
  document.getElementById("service-form").reset();
  document.getElementById("svc-expected-status").value = "200";
  document.getElementById("svc-sla-latency").value = "250";
  document.getElementById("svc-sla-error").value = "5.0";
  document.getElementById("svc-failure-threshold").value = "1";
  document.getElementById("svc-timeout").value = "5.0";
  document.getElementById("svc-environment").value = "production";
  document.getElementById("svc-owner").value = "platform-sre";
  openModal("service-modal");
}

function openEditModal(serviceId) {
  const svc = state.services.find((s) => s.id === serviceId);
  if (!svc) return;
  document.getElementById("service-modal-title").textContent = `Edit SLA: ${svc.name}`;
  document.getElementById("service-submit-btn").textContent = "Update Endpoint";
  document.getElementById("svc-id").value = String(svc.id);
  document.getElementById("svc-name").value = svc.name;
  document.getElementById("svc-url").value = svc.url;
  document.getElementById("svc-method").value = svc.method;
  document.getElementById("svc-expected-status").value = svc.expected_status;
  document.getElementById("svc-sla-latency").value = svc.sla_latency_ms;
  document.getElementById("svc-sla-error").value = svc.sla_error_rate_pct;
  document.getElementById("svc-failure-threshold").value = svc.failure_threshold;
  document.getElementById("svc-timeout").value = svc.timeout_sec;
  document.getElementById("svc-environment").value = svc.environment;
  document.getElementById("svc-owner").value = svc.owner_team;
  openModal("service-modal");
}

async function openInspectModal(serviceId) {
  try {
    const detail = await apiRequest(`/api/services/${serviceId}?limit=25`);
    const svc = detail.service;
    const m = svc.metrics;
    document.getElementById("detail-modal-title").textContent = svc.name;
    document.getElementById("detail-modal-subtitle").textContent = `${svc.method} ${svc.url} • SLA <= ${svc.sla_latency_ms}ms / ${svc.sla_error_rate_pct}% error`;

    const maxScale = Math.max(svc.sla_latency_ms * 1.4, m.p99_ms, 50);
    const barRow = (label, value) => {
      const pct = Math.min(100, Math.round((value / maxScale) * 100));
      const breached = value > svc.sla_latency_ms;
      return `
        <div class="pbar-row">
          <span class="mono">${label}</span>
          <div class="pbar-track"><div class="pbar-fill ${breached ? "breached" : ""}" style="width:${pct}%"></div></div>
          <span class="mono">${value.toFixed(2)} ms</span>
        </div>
      `;
    };

    const probesRows = detail.probes
      .map(
        (p) => `
          <tr>
            <td class="mono">${escapeHtml(formatTime(p.checked_at))}</td>
            <td class="mono">${p.status_code ?? "ERR"}</td>
            <td class="mono">${p.latency_ms.toFixed(2)} ms</td>
            <td><span class="badge ${p.success ? (p.sla_breached ? "badge-degraded" : "badge-up") : "badge-down"}">${p.success ? (p.sla_breached ? "SLA BREACH" : "OK") : "FAIL"}</span></td>
            <td>${escapeHtml(p.error_message || "—")}</td>
          </tr>
        `
      )
      .join("");

    document.getElementById("detail-modal-body").innerHTML = `
      <div class="percentile-bars">
        ${barRow("P50", m.p50_ms)}
        ${barRow("P95", m.p95_ms)}
        ${barRow("P99", m.p99_ms)}
      </div>
      <div>
        <h4 style="margin:0 0 8px;">Recent Probe Telemetry (${detail.probes.length})</h4>
        ${
          detail.probes.length
            ? `<table class="probe-table">
                <thead><tr><th>Time</th><th>Status</th><th>Latency</th><th>Outcome</th><th>Detail</th></tr></thead>
                <tbody>${probesRows}</tbody>
              </table>`
            : `<div class="empty-state">No probe runs recorded yet for this endpoint.</div>`
        }
      </div>
    `;
    openModal("detail-modal");
  } catch (err) {
    showToast(err.message, "error");
  }
}

function bindEvents() {
  document.getElementById("open-register-btn").addEventListener("click", openCreateModal);

  document.querySelectorAll("[data-close-modal]").forEach((el) => {
    el.addEventListener("click", () => closeModal(el.getAttribute("data-close-modal")));
  });

  document.querySelectorAll("[data-demo-path]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const path = btn.getAttribute("data-demo-path");
      document.getElementById("svc-url").value = `${window.location.origin}${path}`;
    });
  });

  document.getElementById("service-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const svcId = document.getElementById("svc-id").value;
    const payload = {
      name: document.getElementById("svc-name").value.trim(),
      url: document.getElementById("svc-url").value.trim(),
      method: document.getElementById("svc-method").value,
      expected_status: Number(document.getElementById("svc-expected-status").value),
      sla_latency_ms: Number(document.getElementById("svc-sla-latency").value),
      sla_error_rate_pct: Number(document.getElementById("svc-sla-error").value),
      failure_threshold: Number(document.getElementById("svc-failure-threshold").value),
      timeout_sec: Number(document.getElementById("svc-timeout").value),
      environment: document.getElementById("svc-environment").value.trim(),
      owner_team: document.getElementById("svc-owner").value.trim(),
    };

    try {
      if (svcId) {
        await apiRequest(`/api/services/${svcId}`, { method: "PATCH", body: JSON.stringify(payload) });
        showToast("Service SLA configuration updated.", "success");
      } else {
        await apiRequest("/api/services", { method: "POST", body: JSON.stringify(payload) });
        showToast("Endpoint registered for monitoring.", "success");
      }
      closeModal("service-modal");
      await refreshDashboard();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("seed-demo-btn").addEventListener("click", async () => {
    const btn = document.getElementById("seed-demo-btn");
    btn.disabled = true;
    try {
      const created = await apiRequest("/api/demo/seed", { method: "POST" });
      await apiRequest("/api/probes/run-all", { method: "POST" });
      showToast(
        created.length
          ? `Loaded ${created.length} demo endpoint(s) and executed initial probe sweep.`
          : "Demo endpoints already present; executed probe sweep.",
        "success"
      );
      await refreshDashboard();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("run-all-btn").addEventListener("click", async () => {
    const btn = document.getElementById("run-all-btn");
    btn.disabled = true;
    btn.textContent = "Probing...";
    try {
      const sweep = await apiRequest("/api/probes/run-all", { method: "POST" });
      showToast(
        `Probed ${sweep.probed_count} service(s): ${sweep.up_count} up, ${sweep.degraded_count} degraded, ${sweep.down_count} down.`,
        sweep.down_count > 0 ? "error" : "success"
      );
      await refreshDashboard();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Run All Probes";
    }
  });

  document.getElementById("service-search").addEventListener("input", (e) => {
    state.searchQuery = e.target.value;
    renderServices();
  });

  document.querySelectorAll("[data-health]").forEach((pill) => {
    pill.addEventListener("click", () => {
      document.querySelectorAll("[data-health]").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      state.healthFilter = pill.getAttribute("data-health");
      renderServices();
    });
  });

  document.querySelectorAll("[data-incident-status]").forEach((pill) => {
    pill.addEventListener("click", () => {
      document.querySelectorAll("[data-incident-status]").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      state.incidentFilter = pill.getAttribute("data-incident-status");
      renderIncidents();
    });
  });

  document.getElementById("services-container").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.getAttribute("data-action");
    const id = Number(btn.getAttribute("data-id"));

    try {
      if (action === "probe") {
        btn.disabled = true;
        const result = await apiRequest(`/api/services/${id}/probe`, { method: "POST" });
        const msg = `Probe: HTTP ${result.probe.status_code ?? "ERR"} in ${result.probe.latency_ms.toFixed(1)}ms (${result.health_state.toUpperCase()})`;
        showToast(msg, result.health_state === "down" ? "error" : "success");
        await refreshDashboard();
      } else if (action === "inspect") {
        await openInspectModal(id);
      } else if (action === "edit") {
        openEditModal(id);
      } else if (action === "toggle") {
        const currentlyEnabled = btn.getAttribute("data-enabled") === "true";
        await apiRequest(`/api/services/${id}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: !currentlyEnabled }),
        });
        showToast(currentlyEnabled ? "Service monitoring paused." : "Service monitoring resumed.", "success");
        await refreshDashboard();
      } else if (action === "delete") {
        await apiRequest(`/api/services/${id}`, { method: "DELETE" });
        showToast("Endpoint removed.", "success");
        await refreshDashboard();
      }
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("incidents-container").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-inc-action]");
    if (!btn) return;
    const action = btn.getAttribute("data-inc-action");
    const id = Number(btn.getAttribute("data-id"));
    try {
      if (action === "ack") {
        await apiRequest(`/api/incidents/${id}/acknowledge`, {
          method: "POST",
          body: JSON.stringify({ acknowledged_by: "oncall-sre" }),
        });
        showToast(`Incident #${id} acknowledged.`, "success");
      } else if (action === "resolve") {
        await apiRequest(`/api/incidents/${id}/resolve`, {
          method: "POST",
          body: JSON.stringify({ resolution_note: "Resolved manually from SRE console." }),
        });
        showToast(`Incident #${id} resolved.`, "success");
      }
      await refreshDashboard();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("auto-refresh-toggle").addEventListener("change", (e) => {
    if (e.target.checked) {
      state.autoRefreshTimer = setInterval(() => {
        refreshDashboard();
        refreshApiHealth();
      }, 15000);
      showToast("Auto-refresh enabled (15s).", "info");
    } else if (state.autoRefreshTimer) {
      clearInterval(state.autoRefreshTimer);
      state.autoRefreshTimer = null;
      showToast("Auto-refresh paused.", "info");
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  await Promise.all([refreshApiHealth(), refreshDashboard()]);
});
