const API_URL = window.FOG_MODE_API_URL || "http://127.0.0.1:8000";
const STATUS_COLORS = {
  SAFE: "#20d69a",
  TIGHT: "#ffb547",
  "AT RISK": "#ff7d43",
  CRITICAL: "#ff5263",
};
const ALERT_COLORS = {
  INFO: "#32b8e9",
  WARNING: "#ffb547",
  HIGH: "#ff7d43",
  CRITICAL: "#ff5263",
};
const STATION_COORDS = {
  Chennai: [875, 145],
  Katpadi: [744, 265],
  Salem: [594, 415],
  Erode: [493, 520],
  Coimbatore: [355, 622],
  Mettupalayam: [414, 722],
  Jolarpettai: [654, 340],
  Bengaluru: [508, 455],
  Tiruppur: [432, 590],
  Villupuram: [757, 370],
  Madurai: [680, 692],
  Tiruchirappalli: [700, 555],
  Mangaluru: [170, 535],
};
const STATION_CODES = {
  Chennai: "MAS",
  Katpadi: "KPD",
  Salem: "SA",
  Erode: "ED",
  Coimbatore: "CBE",
  Mettupalayam: "MTP",
  Jolarpettai: "JTJ",
  Bengaluru: "SBC",
  Tiruppur: "TUP",
  Villupuram: "VM",
  Madurai: "MDU",
  Tiruchirappalli: "TPJ",
  Mangaluru: "MAQ",
};
const ROUTE_COLORS = ["#20d69a", "#00d5ff", "#ff9d48", "#aa8cff", "#55a0ff"];
const state = {
  dashboard: null,
  activeView: "overview",
  sortBy: "risk",
  scenarioResult: null,
  alertSeverity: "ALL",
  activeAlertsOnly: false,
  selectedTrainId: null,
  mapZoom: 1,
  digitalTwin: null,
  twinTimer: null,
  twinRequestActive: false,
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const escapeHTML = (value) =>
  String(value ?? "—").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);

function setView(viewName) {
  state.activeView = viewName;
  $$(".view").forEach((view) => {
    view.classList.toggle("active", view.dataset.page === viewName);
  });
  $$(".nav-link[data-view]").forEach((link) => {
    link.classList.toggle("active", link.dataset.view === viewName);
  });
  $("#sidebar").classList.remove("sidebar-open");
  window.scrollTo({ top: 0, behavior: "smooth" });
  requestAnimationFrame(renderCharts);
  if (viewName === "map") renderMap();
  if (viewName === "twin") void loadDigitalTwin();
  if (viewName === "scenario") void loadScenarioHistory();
}

function statusClass(status) {
  return String(status || "SAFE").toLowerCase().replaceAll(" ", "-");
}

function formatTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "—"
    : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function formatDateTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "—"
    : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

function currentTrains() {
  return state.dashboard?.trains || [];
}

function renderDashboard() {
  if (!state.dashboard) return;
  populateScenarioTrainSelectors(state.dashboard.trains);
  renderHeader();
  renderKPIs();
  renderTrainTables();
  renderRisk();
  renderEnvironment();
  renderAlerts();
  renderRecommendations();
  renderSettings();
  renderMap();
  renderCharts();
  $("#footer-updated").textContent =
    `Sample refreshed ${formatDateTime(state.dashboard.train_data.timestamp)}`;
}

function populateScenarioTrainSelectors(trains) {
  if (!Array.isArray(trains)) return;
  const options = trains
    .map(
      (train) =>
        `<option value="${escapeHTML(train.train_id)}">${escapeHTML(train.train_id)} · ${escapeHTML(train.train_name)}</option>`,
    )
    .join("");
  const delaySelector = $("#scenario-delay-train");
  const prioritySelector = $("#scenario-priority-train");
  const delaySelection = delaySelector.value;
  const prioritySelection = prioritySelector.value;
  delaySelector.innerHTML = `<option value="">All trains</option>${options}`;
  prioritySelector.innerHTML = `<option value="">No priority selected</option>${options}`;
  if (trains.some((train) => String(train.train_id) === delaySelection)) {
    delaySelector.value = delaySelection;
  }
  if (trains.some((train) => String(train.train_id) === prioritySelection)) {
    prioritySelector.value = prioritySelection;
  }
}

function renderHeader() {
  const system = state.dashboard.system || {};
  const lead = state.dashboard.train_data;
  $("#system-status").textContent = "SYSTEM ONLINE";
  $("#connection-mode").textContent = system.mode || "LOCAL MODE";
  $("#connection-mode").closest(".mode-readout").dataset.connectionState =
    system.aws_connected ? "connected" : system.aws_configured ? "configured" : "local";
  $("#weather-status").textContent =
    `${String(lead.weather_condition || "SIMULATED").replaceAll("_", " ")} · ${lead.visibility} M`;
  $("#settings-api-status").textContent = "API status: online";
  const activeAlerts = (state.dashboard.alerts || []).length;
  $("#nav-alert-count").textContent = String(activeAlerts);
  $("#nav-alert-count").hidden = activeAlerts === 0;
  $("#notification-dot").hidden = activeAlerts === 0;
  $("#api-error").hidden = true;
}

function renderKPIs() {
  const summary = state.dashboard.summary;
  $("#kpi-active").textContent = summary.active_trains;
  $("#kpi-safe").textContent = summary.safe_trains;
  $("#kpi-at-risk").textContent = summary.tight_trains + summary.at_risk_trains;
  $("#kpi-critical").textContent = summary.critical_trains;
  $("#kpi-delay").textContent = `${summary.average_delay_minutes} min`;
  $("#kpi-visibility").textContent = Number(summary.current_visibility).toLocaleString();
}

function filteredTrains(search, status) {
  const query = search.trim().toLowerCase();
  const selectedStatus = status.toUpperCase();
  return currentTrains()
    .filter((train) => {
      const matchesStatus =
        selectedStatus === "ALL" || train.operational_status === selectedStatus;
      const searchable =
        `${train.train_id} ${train.train_name} ${train.source} ${train.destination} ${train.location}`.toLowerCase();
      return matchesStatus && (!query || searchable.includes(query));
    })
    .sort((left, right) => {
      const leftValue =
        state.sortBy === "delay"
          ? left.delay_minutes
          : left.risk_assessment.risk_score;
      const rightValue =
        state.sortBy === "delay"
          ? right.delay_minutes
          : right.risk_assessment.risk_score;
      return rightValue - leftValue;
    });
}

function trainRow(train, detailButton = true, compact = false) {
  const risk = train.risk_assessment;
  const leadingCells = compact
    ? `<td><div class="train-cell"><strong>${escapeHTML(train.train_id)}</strong><span>${escapeHTML(train.train_name)}</span><small class="table-subtext">${escapeHTML(train.source)} → ${escapeHTML(train.destination)}</small></div></td>
       <td>${formatTime(train.estimated_arrival)}</td>`
    : `<td><div class="train-cell"><strong>${escapeHTML(train.train_id)}</strong><span>${escapeHTML(train.train_name)}</span></div></td>
       <td><span class="route-cell">${escapeHTML(train.source)} <i>→</i> ${escapeHTML(train.destination)}</span><small class="table-subtext">${escapeHTML(train.location)}</small></td>
       <td>${formatTime(train.scheduled_arrival)}</td><td>${formatTime(train.estimated_arrival)}</td>`;
  return `<tr class="${risk.status === "CRITICAL" ? "critical-row" : ""}">
    ${leadingCells}
    <td>${escapeHTML(train.speed)} <small>km/h</small></td>
    <td>${Number(train.visibility).toLocaleString()} <small>m</small></td>
    <td class="${train.delay_minutes > 15 ? "delay-warning" : ""}">${escapeHTML(train.delay_minutes)} <small>min</small></td>
    <td><span class="risk-score-cell">${escapeHTML(risk.risk_score)}</span></td>
    <td><span class="status-badge ${statusClass(risk.status)}"><i></i>${escapeHTML(risk.status)}</span></td>
    <td>${detailButton ? `<button class="row-action" data-action="train-detail" data-train-id="${escapeHTML(train.train_id)}" type="button">Inspect</button>` : ""}</td>
  </tr>`;
}

function renderTrainTables() {
  const overviewRows = filteredTrains(
    $("#overview-search").value,
    $("#overview-status-filter").value,
  );
  const monitorRows = filteredTrains(
    $("#monitor-search").value,
    $("#monitor-status-filter").value,
  );
  $("#overview-train-rows").innerHTML = overviewRows.length
    ? overviewRows.slice(0, 5).map((train) => trainRow(train, true, true)).join("")
    : '<tr><td colspan="8" class="table-empty">No trains match this search.</td></tr>';
  $("#monitor-train-rows").innerHTML = monitorRows.length
    ? monitorRows.map((train) => trainRow(train)).join("")
    : '<tr><td colspan="10" class="table-empty">No trains match this search.</td></tr>';
  $("#train-result-count").textContent = `${monitorRows.length} trains`;
}

function selectMapTrain(trainId) {
  state.selectedTrainId = trainId === "ALL" ? null : trainId;
  renderMap();
}

function renderMap() {
  if (!state.dashboard) return;
  const trains = currentTrains();
  if (!trains.some((train) => train.train_id === state.selectedTrainId)) {
    state.selectedTrainId = null;
  }

  const selector = $("#map-train-select");
  selector.innerHTML = [
    '<option value="ALL">All network trains</option>',
    ...trains.map((train) =>
      `<option value="${escapeHTML(train.train_id)}">${escapeHTML(train.train_id)} · ${escapeHTML(train.train_name)}</option>`,
    ),
  ].join("");
  selector.value = state.selectedTrainId || "ALL";
  $("#map-train-count").textContent = `${trains.length} trains`;
  $("#map-update-status").textContent =
    `Position sample · ${formatDateTime(state.dashboard.train_data.timestamp)}`;

  const selected = trains.find((train) => train.train_id === state.selectedTrainId);
  $("#map-title").textContent = selected
    ? `${selected.train_id} · ${selected.train_name}`
    : "All simulated routes";
  $("#map-selected-card").innerHTML = selected
    ? `<p class="eyebrow">SELECTED TRAIN</p>
      <div class="map-selected-heading"><div><strong>${escapeHTML(selected.train_id)}</strong><span>${escapeHTML(selected.train_name)}</span></div><span class="status-badge ${statusClass(selected.operational_status)}"><i></i>${escapeHTML(selected.operational_status)}</span></div>
      <div class="map-location-callout"><span class="map-pulse"></span><div><small>CURRENT SIMULATED STATION</small><strong>${escapeHTML(selected.location)}</strong></div></div>
      <div class="map-detail-grid"><div><span>RISK SCORE</span><b>${escapeHTML(selected.risk_assessment.risk_score)} / 100</b></div><div><span>SPEED</span><b>${escapeHTML(selected.speed)} km/h</b></div><div><span>VISIBILITY</span><b>${Number(selected.visibility).toLocaleString()} m</b></div><div><span>LAST SAMPLE</span><b>${formatTime(selected.timestamp)}</b></div></div>
      <div class="map-route-summary"><small>SIMULATED ROUTE</small><p>${(selected.route_stops || [selected.source, selected.destination]).map(escapeHTML).join(" <i>→</i> ")}</p></div>`
    : '<p class="eyebrow">SELECTED TRAIN</p><div class="map-selection-placeholder">Choose a train from the selector or map to inspect its simulated position.</div>';

  $("#map-train-list").innerHTML = trains
    .slice()
    .sort((left, right) => left.train_id.localeCompare(right.train_id))
    .map((train) => `
      <button class="map-roster-item ${train.train_id === state.selectedTrainId ? "selected" : ""}" type="button" data-action="select-map-train" data-train-id="${escapeHTML(train.train_id)}">
        <span class="map-roster-dot ${statusClass(train.operational_status)}"></span>
        <span class="map-roster-info"><strong>${escapeHTML(train.train_id)} <small>${escapeHTML(train.train_name)}</small></strong><span>${escapeHTML(train.location)} · ${escapeHTML(train.speed)} km/h</span></span>
        <span class="map-roster-risk">${escapeHTML(train.risk_assessment.risk_score)}</span>
      </button>`)
    .join("");

  const center = (selected && STATION_COORDS[selected.location]) || [500, 400];
  const viewWidth = 1000 / state.mapZoom;
  const viewHeight = 800 / state.mapZoom;
  const viewX = Math.max(0, Math.min(1000 - viewWidth, center[0] - viewWidth / 2));
  const viewY = Math.max(0, Math.min(800 - viewHeight, center[1] - viewHeight / 2));
  const svg = $("#network-map");
  svg.setAttribute("viewBox", `${viewX} ${viewY} ${viewWidth} ${viewHeight}`);

  const texture = `
    <defs>
      <pattern id="map-grid" width="48" height="48" patternUnits="userSpaceOnUse">
        <path d="M48 0H0V48" fill="none" stroke="#1b2a3a" stroke-width="0.7"/>
      </pattern>
      <filter id="train-glow" x="-100%" y="-100%" width="300%" height="300%">
        <feGaussianBlur stdDeviation="4" result="blur"/>
        <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
      </filter>
    </defs>
    <rect width="1000" height="800" fill="#09121d"/>
    <rect width="1000" height="800" fill="url(#map-grid)" opacity=".55"/>
    <path class="map-contour" d="M-50 130C100 60 170 180 295 118S500 60 612 135 832 170 1030 64"/>
    <path class="map-contour" d="M-40 270C95 205 210 310 340 248S525 210 660 282 835 295 1040 205"/>
    <path class="map-contour" d="M-30 454C120 360 245 500 382 420S564 375 706 455 880 472 1030 387"/>
    <path class="map-contour" d="M-40 625C100 545 220 654 355 585S565 545 705 625 865 650 1040 555"/>
    <text class="map-region-label" x="86" y="115">SIMULATED RAIL CORRIDOR</text>
    <text class="map-region-label" x="690" y="744">SOUTHERN NETWORK · SCHEMATIC</text>`;

  const routes = trains.map((train, index) => {
    const stops = train.route_stops || [train.source, train.location, train.destination];
    const points = stops
      .map((station) => STATION_COORDS[station])
      .filter(Boolean)
      .map(([x, y]) => `${x},${y}`)
      .join(" ");
    const isSelected = !selected || selected.train_id === train.train_id;
    const color = ROUTE_COLORS[index % ROUTE_COLORS.length];
    return `<polyline class="map-route-line ${selected?.train_id === train.train_id ? "route-selected" : ""}" points="${points}" stroke="${color}" opacity="${isSelected ? 0.62 : 0.12}"><title>${escapeHTML(train.train_id)} simulated route</title></polyline>`;
  }).join("");

  const stations = Object.entries(STATION_COORDS).map(([name, [x, y]]) => `
    <g class="map-station" aria-label="${escapeHTML(name)}">
      <circle cx="${x}" cy="${y}" r="5"/>
      <text class="station-code" x="${x + 10}" y="${y - 7}">${escapeHTML(STATION_CODES[name])}</text>
      <text class="station-name" x="${x + 10}" y="${y + 6}">${escapeHTML(name.toUpperCase())}</text>
    </g>`).join("");

  const offsets = [[-12, -9], [12, -9], [-12, 12], [12, 12], [0, -17], [0, 18]];
  const markers = trains.map((train, index) => {
    const position =
      STATION_COORDS[train.location] || STATION_COORDS[train.source] || [500, 400];
    const sameStation = trains
      .filter((other) => other.location === train.location)
      .findIndex((other) => other.train_id === train.train_id);
    const [offsetX, offsetY] = offsets[sameStation % offsets.length];
    const x = position[0] + offsetX;
    const y = position[1] + offsetY;
    const isSelected = train.train_id === state.selectedTrainId;
    const color = STATUS_COLORS[train.operational_status] || STATUS_COLORS.SAFE;
    const radius = isSelected ? 18 : 13;
    return `<g class="map-train-marker ${isSelected ? "marker-selected" : ""} ${statusClass(train.operational_status)}" transform="translate(${x} ${y})" tabindex="0" role="button" data-map-train="${escapeHTML(train.train_id)}" aria-label="Select train ${escapeHTML(train.train_id)} at ${escapeHTML(train.location)}">
      <title>${escapeHTML(train.train_id)} · ${escapeHTML(train.train_name)} · ${escapeHTML(train.location)} · risk ${escapeHTML(train.risk_assessment.risk_score)}</title>
      <circle class="marker-halo" r="${radius + 7}" fill="${color}" opacity="${isSelected ? ".23" : ".1"}"/>
      <circle class="marker-core" r="${radius}" fill="${color}"/>
      <path d="M-4 -5 5 0-4 5Z" fill="#07101b"/>
      <text class="marker-label" x="${-radius - 6}" y="${-radius - 6}" text-anchor="end">${escapeHTML(train.train_id)}</text>
    </g>`;
  }).join("");

  svg.innerHTML = `${texture}<g class="route-layer">${routes}</g><g class="station-layer">${stations}</g><g class="train-layer">${markers}</g>`;
}

function renderRisk() {
  const summary = state.dashboard.summary;
  const lead = state.dashboard.train_data;
  const networkRisk = summary.network_risk_score ?? summary.average_risk;
  const status = networkRisk < 30
    ? "SAFE"
    : networkRisk < 50
      ? "TIGHT"
      : networkRisk < 75
        ? "AT RISK"
        : "CRITICAL";
  $("#network-risk-score").textContent = networkRisk;
  $("#network-risk-label").textContent = status;
  $("#network-risk-label").className = `risk-pill ${statusClass(status)}`;
  $("#network-risk-meter").style.width = `${networkRisk}%`;
  $("#risk-page-score").textContent = networkRisk;
  $("#risk-page-status").textContent = status;
  $("#risk-page-status").className = `risk-pill ${statusClass(status)}`;
  $("#risk-page-meter").style.width = `${networkRisk}%`;
  $("#breakdown-train-title").textContent = `Train ${lead.train_id} · ${lead.train_name}`;

  $("#risk-breakdown").innerHTML = lead.risk_assessment.breakdown.map((factor) => `
    <div class="factor-row">
      <div class="factor-label"><span>${escapeHTML(factor.factor.replaceAll("_", " "))}</span><b>${escapeHTML(factor.contribution)} pts</b></div>
      <div class="factor-meter"><i style="width:${Math.min(100, factor.contribution * 4)}%"></i></div>
      <small>${escapeHTML(factor.input)} <span>${Math.round(factor.weight * 100)}% weight</span></small>
    </div>`).join("");
  renderNetworkIntelligence();
}

function renderNetworkIntelligence() {
  const conflicts = state.dashboard.conflicts || [];
  const analytics = state.dashboard.analytics || {};
  const projection = state.dashboard.risk_projections || {};
  $("#conflict-count").textContent = `${conflicts.length} detected`;
  $("#network-conflict-rows").innerHTML = conflicts.length
    ? conflicts.map((conflict) => {
      const window = conflict.scheduled_time_window || {};
      const impact = Object.entries(conflict.estimated_impact || {})
        .map(([name, value]) => `${name.replaceAll("_", " ")}: ${value}`)
        .join(" · ");
      return `<tr>
        <td><span class="severity-pill severity-${String(conflict.severity || "low").toLowerCase()}">${escapeHTML(conflict.severity)}</span><small>${escapeHTML(String(conflict.category || conflict.conflict_type).replaceAll("_", " "))}</small></td>
        <td>${escapeHTML((conflict.train_ids || []).join(", "))}</td>
        <td>${escapeHTML(formatDateTime(window.start))}<small>to ${escapeHTML(formatDateTime(window.end))}</small></td>
        <td>${escapeHTML(impact || "Operational review")}</td>
        <td>${escapeHTML(conflict.suggested_resolution || "Operator review")}</td>
      </tr>`;
    }).join("")
    : '<tr><td colspan="5" class="table-empty">No conflicts detected in this simulated snapshot.</td></tr>';

  const heatmap = analytics.conflict_heatmap || [];
  $("#conflict-heatmap-rows").innerHTML = heatmap.length
    ? heatmap.map((cell) => `<tr><td>${escapeHTML(cell.station)}</td><td>${escapeHTML(String(cell.category).replaceAll("_", " "))}</td><td>${escapeHTML(cell.count)}</td><td>${escapeHTML((cell.train_ids || []).join(", "))}</td></tr>`).join("")
    : '<tr><td colspan="4" class="table-empty">No conflict hotspots detected.</td></tr>';

  const trainRiskRows = currentTrains();
  $("#train-risk-breakdown-rows").innerHTML = trainRiskRows.length
    ? trainRiskRows.map((train) => {
      const topFactors = (train.risk_assessment.breakdown || [])
        .slice()
        .sort((left, right) => Number(right.contribution) - Number(left.contribution))
        .slice(0, 3)
        .map((factor) => `${String(factor.factor).replaceAll("_", " ")} ${factor.contribution}`)
        .join(" · ");
      return `<tr><td><strong>${escapeHTML(train.train_id)}</strong><small>${escapeHTML(train.train_name)}</small></td><td><span class="projection-score ${statusClass(train.operational_status)}">${escapeHTML(train.risk_assessment.risk_score)}</span><small>${escapeHTML(train.operational_status)}</small></td><td>${escapeHTML(topFactors || "No factor breakdown")}</td><td>${escapeHTML(train.risk_assessment.recommendation)}</td></tr>`;
    }).join("")
    : '<tr><td colspan="4" class="table-empty">No train risk assessments available.</td></tr>';

  const utilization = analytics.platform_utilization || [];
  $("#platform-utilization-rows").innerHTML = utilization.length
    ? utilization.map((station) => `<tr><td>${escapeHTML(station.station)}</td><td>${escapeHTML(station.scheduled_arrivals)}</td><td>${escapeHTML(station.peak_concurrent_arrivals)} / ${escapeHTML(station.platform_capacity)}</td><td><span class="utilization-value">${escapeHTML(station.utilization_percent)}%</span></td></tr>`).join("")
    : '<tr><td colspan="4" class="table-empty">No arrival windows available.</td></tr>';

  const propagation = analytics.delay_propagation || [];
  $("#delay-propagation-rows").innerHTML = propagation.length
    ? propagation.map((item) => `<tr><td>${escapeHTML(item.delayed_train_id)}</td><td>${escapeHTML(item.affected_train_id)}</td><td>${escapeHTML(item.resource_id || "Shared resource")}</td><td>${escapeHTML(item.estimated_impact_minutes)} min</td></tr>`).join("")
    : '<tr><td colspan="4" class="table-empty">No delay propagation detected.</td></tr>';

  $("#projection-disclaimer").textContent = projection.disclaimer ||
    "Rule-based projections only; they are not machine-learning predictions or real-world safety forecasts.";
  const projections = projection.trains || [];
  const scenarioKeys = ["CURRENT", "MODERATE_FOG", "DENSE_FOG", "EXTREME_FOG"];
  $("#risk-projection-rows").innerHTML = projections.length
    ? projections.map((train) => {
      const byCondition = Object.fromEntries(
        (train.projections || []).map((item) => [item.condition, item]),
      );
      const riskCells = scenarioKeys.map((key) => {
        const item = byCondition[key];
        if (!item) return "<td>—</td>";
        const delta = Number(item.risk_change || 0);
        const deltaLabel = key === "CURRENT"
          ? "baseline"
          : `${delta > 0 ? "+" : ""}${delta} pts`;
        return `<td><span class="projection-score ${statusClass(item.status)}">${escapeHTML(item.risk_score)}</span><small>${escapeHTML(item.status)} · ${escapeHTML(deltaLabel)}</small></td>`;
      }).join("");
      return `<tr><td><strong>${escapeHTML(train.train_id)}</strong><small>${escapeHTML(train.train_name)}</small></td>${riskCells}</tr>`;
    }).join("")
    : '<tr><td colspan="5" class="table-empty">Risk projections are unavailable.</td></tr>';
}

function renderEnvironment() {
  const trains = currentTrains();
  const fog = Math.max(...trains.map((train) => train.fog_intensity));
  const lead = state.dashboard.train_data;
  const safeCapacity = Math.round(
    (trains.filter((train) => train.platform_available).length /
      Math.max(1, trains.length)) *
      100,
  );
  $("#environment-fog").textContent = `${fog}%`;
  $("#fog-meter").style.width = `${fog}%`;
  $("#environment-weather").textContent =
    String(lead.weather_condition).replaceAll("_", " ");
  $("#environment-track").textContent =
    String(lead.track_condition).replaceAll("_", " ");
  $("#environment-capacity").textContent = `${safeCapacity}%`;
}

function alertMarkup(alert, allowAcknowledge = false) {
  const severity = String(alert.severity || "INFO").toUpperCase();
  return `<article class="alert-item ${alert.active ? "" : "alert-resolved"}">
    <span class="alert-severity ${severity.toLowerCase()}">${escapeHTML(severity)}</span>
    <div class="alert-copy"><div class="alert-title-row"><strong>${escapeHTML(alert.category)} · Train ${escapeHTML(alert.train_id)}</strong><time>${formatDateTime(alert.last_seen || alert.timestamp)}</time></div>
      <p>${escapeHTML(alert.message)}</p><small>${escapeHTML(alert.recommended_action)}</small>
      ${alert.acknowledged ? '<span class="acknowledged-label">ACKNOWLEDGED</span>' : ""}
    </div>
    ${allowAcknowledge && alert.active && !alert.acknowledged ? `<button class="row-action acknowledge-button" data-action="acknowledge" data-alert-id="${escapeHTML(alert.id)}" type="button">Acknowledge</button>` : ""}
    ${!alert.active ? '<span class="resolved-label">RESOLVED</span>' : ""}
  </article>`;
}

function renderAlerts() {
  const activeAlerts = state.dashboard.alerts || [];
  const history = state.dashboard.alert_history || [];
  const priorityAlerts = [...activeAlerts].sort((a, b) => {
    const order = { CRITICAL: 0, HIGH: 1, WARNING: 2, INFO: 3 };
    return order[a.severity] - order[b.severity];
  });
  $("#overview-alerts").innerHTML = priorityAlerts.length
    ? priorityAlerts.slice(0, 4).map((alert) => alertMarkup(alert)).join("")
    : '<p class="empty-note">No active alerts in the latest simulated sample.</p>';

  const selectedSeverity = state.alertSeverity;
  const showActiveOnly = state.activeAlertsOnly;
  const filtered = history.filter((alert) =>
    (selectedSeverity === "ALL" || alert.severity === selectedSeverity) &&
    (!showActiveOnly || alert.active),
  );
  $("#alerts-page-list").innerHTML = filtered.length
    ? filtered.map((alert) => alertMarkup(alert, true)).join("")
    : '<div class="empty-state">No alerts match the selected filters.</div>';
  $("#alert-history-count").textContent = `${filtered.length} events`;
}

function renderRecommendations() {
  const recommendations = state.dashboard.recommendations || [];
  $("#recommendation-list").innerHTML = recommendations.length
    ? recommendations.map((item) => {
      const detected = item.detected_risk || {};
      const detectedSummary = [
        detected.status,
        detected.risk_score === undefined ? null : `${detected.risk_score}/100`,
        Array.isArray(detected.conflicts) && detected.conflicts.length
          ? detected.conflicts.join(", ")
          : null,
      ].filter(Boolean).join(" · ");
      return `
      <article class="panel recommendation-card">
        <div class="recommendation-top"><div><p class="eyebrow">TRAIN ${escapeHTML(item.train_id)}</p><h2>${escapeHTML(item.problem)}</h2></div><span class="risk-pill ${Number(item.risk_before) >= 75 ? "critical" : "at-risk"}">${escapeHTML(item.risk_before)} RISK</span></div>
        <div class="recommendation-detail-grid">
          <div><span>DETECTED RISK</span><p>${escapeHTML(item.problem)}</p><small>${escapeHTML(detectedSummary || "Elevated train risk")}</small></div>
          <div><span>SUGGESTED ACTION</span><p>${escapeHTML(item.recommended_action)}</p></div>
          <div><span>WHY THIS MAY HELP</span><p>${escapeHTML(item.reason)}</p></div>
          <div><span>EXPECTED IMPACT</span><p>${escapeHTML(item.expected_impact || item.expected_benefit)}</p></div>
        </div>
        <div class="decision-risk-row"><span>Risk before <b>${escapeHTML(item.risk_before)}</b></span><i>→</i><span>Estimated after <b>${escapeHTML(item.risk_after)}</b></span><small>Estimate only · action not executed</small></div>
        ${Array.isArray(item.candidate_interventions) && item.candidate_interventions.length ? `
          <details class="candidate-comparison">
            <summary>Compare ${item.candidate_interventions.length} candidate interventions</summary>
            <div class="intelligence-table-wrap"><table class="intelligence-table"><thead><tr><th>INTERVENTION</th><th>FEASIBLE</th><th>RISK AFTER</th><th>CONFLICTS ADDRESSED</th><th>NEW CONFLICTS</th><th>DELAY IMPACT</th><th>TRADE-OFF</th></tr></thead><tbody>
              ${item.candidate_interventions.map((candidate) => `<tr><td>${escapeHTML(candidate.recommended_action)}</td><td>${candidate.feasible ? "Yes" : "No"}</td><td>${escapeHTML(item.risk_before)} → ${escapeHTML(candidate.risk_after)}</td><td>${escapeHTML(candidate.conflicts_resolved)}</td><td>${candidate.simulation_complete ? escapeHTML(candidate.new_conflicts.length) : "Not assessed"}</td><td>${escapeHTML(candidate.expected_delay_impact_minutes)} min</td><td>${escapeHTML((candidate.operational_trade_offs || []).join("; "))}</td></tr>`).join("")}
            </tbody></table></div>
          </details>` : ""}
      </article>`;
    }).join("")
    : '<div class="panel empty-state">No trains currently meet the recommendation threshold in this simulated snapshot.</div>';
}

function renderSettings() {
  const system = state.dashboard.system || {};
  const weights = state.dashboard.system?.risk_weights || {};
  const maximumWeight = Math.max(...Object.values(weights), 0.01);
  $("#weight-settings").innerHTML = Object.entries(weights).map(([name, weight]) => `
    <div class="weight-row"><span>${escapeHTML(name.replaceAll("_", " "))}</span><div class="weight-meter"><i style="width:${Number(weight) * 100 / maximumWeight}%"></i></div><b>${Math.round(Number(weight) * 100)}%</b></div>`).join("");
  $("#settings-storage-mode").textContent = system.mode || "LOCAL MODE";
  const awsStatus = system.aws_connected
    ? "AWS CONNECTED"
    : system.aws_configured
      ? "AWS CONFIGURED"
      : "NOT CONFIGURED";
  $("#settings-aws-status").textContent = awsStatus;
  $("#settings-aws-status").classList.toggle("not-connected", !system.aws_connected);
  $("#settings-mode-note").textContent = system.aws_connected
    ? "A successful operation has verified the configured AWS DynamoDB connection."
    : system.aws_configured
      ? "AWS settings are present, but no successful AWS connection has been verified."
      : system.storage_backend === "dynamodb-local"
        ? "Using DynamoDB Local on this machine. No AWS resources or credentials are used."
        : "Using local file storage. No AWS account, credentials, or cloud resource is configured.";
  $("#api-url-display").textContent = API_URL;
}

function sizeCanvas(canvas) {
  const rect = canvas.getBoundingClientRect();
  const ratio = window.devicePixelRatio || 1;
  const width = Math.max(260, rect.width);
  const height = Number(canvas.getAttribute("height")) || 210;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const context = canvas.getContext("2d");
  context.scale(ratio, ratio);
  context.clearRect(0, 0, width, height);
  return { context, width, height };
}

function drawDonut(canvasId, values, legendId) {
  const canvas = $(`#${canvasId}`);
  if (!canvas || canvas.offsetParent === null) return;
  const { context: ctx, width, height } = sizeCanvas(canvas);
  const entries = Object.entries(values);
  const total = entries.reduce((sum, [, count]) => sum + count, 0);
  const colors = entries.map(([name]) => STATUS_COLORS[name] || "#32b8e9");
  const centerX = width / 2;
  const centerY = height / 2;
  const radius = Math.min(height * 0.36, width * 0.24);
  let start = -Math.PI / 2;
  ctx.lineWidth = Math.max(12, radius * 0.24);
  ctx.lineCap = "butt";
  if (!total) {
    ctx.strokeStyle = "#26364b";
    ctx.beginPath();
    ctx.arc(centerX, centerY, radius, 0, Math.PI * 2);
    ctx.stroke();
  } else {
    entries.forEach(([, count], index) => {
      const end = start + (count / total) * Math.PI * 2;
      ctx.strokeStyle = colors[index];
      ctx.beginPath();
      ctx.arc(centerX, centerY, radius, start, end);
      ctx.stroke();
      start = end;
    });
  }
  ctx.fillStyle = "#f2f5fa";
  ctx.textAlign = "center";
  ctx.font = "700 22px system-ui";
  ctx.fillText(String(total), centerX, centerY + 2);
  ctx.fillStyle = "#8c9bb0";
  ctx.font = "9px system-ui";
  ctx.fillText("TRAINS", centerX, centerY + 19);
  const legend = $(`#${legendId}`);
  if (legend) {
    legend.innerHTML = entries.map(([name, count]) =>
      `<span><i style="background:${STATUS_COLORS[name] || "#32b8e9"}"></i>${escapeHTML(name)} <b>${count}</b></span>`,
    ).join("");
  }
}

function drawBars(canvasId, entries, color = "#00d5ff") {
  const canvas = $(`#${canvasId}`);
  if (!canvas || canvas.offsetParent === null) return;
  const { context: ctx, width, height } = sizeCanvas(canvas);
  const padding = { top: 16, right: 12, bottom: 38, left: 30 };
  const plotWidth = width - padding.left - padding.right;
  const plotHeight = height - padding.top - padding.bottom;
  const maxValue = Math.max(1, ...entries.map((entry) => entry.value));
  ctx.strokeStyle = "#26364b";
  ctx.fillStyle = "#7e8da3";
  ctx.font = "9px system-ui";
  ctx.textAlign = "right";
  for (let line = 0; line <= 4; line += 1) {
    const y = padding.top + (plotHeight * line) / 4;
    ctx.beginPath();
    ctx.moveTo(padding.left, y);
    ctx.lineTo(width - padding.right, y);
    ctx.stroke();
    ctx.fillText(String(Math.round(maxValue * (4 - line) / 4)), padding.left - 5, y + 3);
  }
  const gap = 9;
  const barWidth = Math.max(10, (plotWidth - gap * (entries.length - 1)) / Math.max(1, entries.length));
  entries.forEach((entry, index) => {
    const barHeight = (entry.value / maxValue) * plotHeight;
    const x = padding.left + index * (barWidth + gap);
    const y = padding.top + plotHeight - barHeight;
    ctx.fillStyle = entry.color || color;
    ctx.beginPath();
    if (typeof ctx.roundRect === "function") {
      ctx.roundRect(x, y, barWidth, barHeight, [3, 3, 0, 0]);
    } else {
      ctx.rect(x, y, barWidth, barHeight);
    }
    ctx.fill();
    ctx.fillStyle = "#9aa9bd";
    ctx.textAlign = "center";
    ctx.font = "9px system-ui";
    ctx.fillText(entry.label.slice(0, 9), x + barWidth / 2, height - 19);
    ctx.fillStyle = "#dce5f0";
    ctx.fillText(String(entry.value), x + barWidth / 2, Math.max(11, y - 5));
  });
}

function drawScatter(canvasId, points) {
  const canvas = $(`#${canvasId}`);
  if (!canvas || canvas.offsetParent === null) return;
  const { context: ctx, width, height } = sizeCanvas(canvas);
  const padding = { top: 14, right: 16, bottom: 32, left: 38 };
  const plotWidth = width - padding.left - padding.right;
  const plotHeight = height - padding.top - padding.bottom;
  ctx.font = "9px system-ui";
  ctx.strokeStyle = "#26364b";
  ctx.fillStyle = "#7e8da3";
  ctx.textAlign = "right";
  for (let index = 0; index <= 4; index += 1) {
    const y = padding.top + (plotHeight * index) / 4;
    ctx.beginPath();
    ctx.moveTo(padding.left, y);
    ctx.lineTo(width - padding.right, y);
    ctx.stroke();
    ctx.fillText(String(100 - index * 25), padding.left - 6, y + 3);
  }
  ctx.textAlign = "center";
  [0, 500, 1000, 1500].forEach((visibility) => {
    const x = padding.left + (visibility / 1500) * plotWidth;
    ctx.fillText(String(visibility), x, height - 12);
  });
  points.forEach((point) => {
    const x = padding.left + (Math.min(1500, point.visibility) / 1500) * plotWidth;
    const y = padding.top + (1 - point.risk_score / 100) * plotHeight;
    ctx.fillStyle = STATUS_COLORS[point.status] || "#00d5ff";
    ctx.beginPath();
    ctx.arc(x, y, 4, 0, Math.PI * 2);
    ctx.fill();
  });
}

function drawLineChart(canvasId, trend) {
  const canvas = $(`#${canvasId}`);
  if (!canvas || canvas.offsetParent === null) return;
  const { context: ctx, width, height } = sizeCanvas(canvas);
  const values = trend.average_delay_minutes;
  const periods = trend.periods;
  const padding = { top: 18, right: 18, bottom: 34, left: 36 };
  const plotWidth = width - padding.left - padding.right;
  const plotHeight = height - padding.top - padding.bottom;
  const maxValue = Math.max(5, ...values);
  ctx.font = "9px system-ui";
  ctx.strokeStyle = "#26364b";
  ctx.fillStyle = "#7e8da3";
  ctx.textAlign = "right";
  for (let line = 0; line <= 4; line += 1) {
    const y = padding.top + (plotHeight * line) / 4;
    ctx.beginPath();
    ctx.moveTo(padding.left, y);
    ctx.lineTo(width - padding.right, y);
    ctx.stroke();
    ctx.fillText(String(Math.round(maxValue * (4 - line) / 4)), padding.left - 6, y + 3);
  }
  const coordinates = values.map((value, index) => ({
    x: padding.left + (index / Math.max(1, values.length - 1)) * plotWidth,
    y: padding.top + (1 - value / maxValue) * plotHeight,
  }));
  ctx.beginPath();
  coordinates.forEach((point, index) => {
    if (index === 0) ctx.moveTo(point.x, point.y);
    else ctx.lineTo(point.x, point.y);
  });
  ctx.strokeStyle = "#00d5ff";
  ctx.lineWidth = 2;
  ctx.stroke();
  coordinates.forEach((point, index) => {
    ctx.fillStyle = "#00d5ff";
    ctx.beginPath();
    ctx.arc(point.x, point.y, 3.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#dce5f0";
    ctx.textAlign = "center";
    ctx.fillText(String(values[index]), point.x, point.y - 9);
    ctx.fillStyle = "#8797ad";
    ctx.fillText(periods[index], point.x, height - 12);
  });
}

function renderCharts() {
  if (!state.dashboard) return;
  const analytics = state.dashboard.analytics;
  drawDonut("overview-risk-chart", analytics.risk_distribution, "overview-risk-legend");
  drawDonut("risk-distribution-chart", analytics.risk_distribution, "risk-page-legend");
  drawDonut("analytics-risk-chart", analytics.risk_distribution, "analytics-risk-legend");
  const statusById = Object.fromEntries(
    currentTrains().map((train) => [train.train_id, train.operational_status]),
  );
  const visibilityPoints = analytics.visibility_risk.map((point) => ({
    ...point,
    status: statusById[point.train_id],
  }));
  drawScatter("visibility-chart", visibilityPoints);
  drawScatter("analytics-visibility-chart", visibilityPoints);
  drawBars(
    "delay-chart",
    analytics.delay_by_train.map((item) => ({
      label: item.train_id,
      value: item.delay_minutes,
      color: item.delay_minutes > 15 ? "#ff7d43" : "#327bff",
    })),
    "#327bff",
  );
  drawLineChart("delay-trend-chart", analytics.delay_trend);
  const alertFrequency = analytics.alert_history_frequency || {};
  const severityRows = Object.entries(alertFrequency).map(([category, count]) =>
    `<div class="alert-frequency"><span><i style="background:${ALERT_COLORS[category === "RISK" ? "HIGH" : "INFO"]}"></i>${category}</span><b>${count}</b></div>`,
  );
  $("#alert-analytics").innerHTML = severityRows.join("");
}

function showTrainDetails(trainId) {
  const train = currentTrains().find((item) => item.train_id === trainId);
  if (!train) return;
  const detail = $("#train-detail");
  detail.hidden = false;
  detail.innerHTML = `
    <div class="detail-heading"><div><p class="eyebrow">TRAIN DETAIL / ${escapeHTML(train.train_id)}</p><h2>${escapeHTML(train.train_name)}</h2><p>${escapeHTML(train.source)} → ${escapeHTML(train.destination)} · Current location ${escapeHTML(train.location)}</p></div><button class="icon-button close-detail" data-action="close-detail" type="button" aria-label="Close train details">×</button></div>
    <div class="detail-kpis"><div><span>RISK SCORE</span><strong>${escapeHTML(train.risk_assessment.risk_score)}</strong></div><div><span>STATUS</span><strong>${escapeHTML(train.operational_status)}</strong></div><div><span>SPEED</span><strong>${escapeHTML(train.speed)} km/h</strong></div><div><span>PLATFORM</span><strong>${escapeHTML(train.platform_number)} · ${train.platform_available ? "Available" : "Unavailable"}</strong></div></div>
    <div class="detail-content-grid"><div><h3>Risk factor contributions</h3>${train.risk_assessment.breakdown.map((item) => `<div class="detail-factor"><span>${escapeHTML(item.factor.replaceAll("_", " "))}</span><b>${escapeHTML(item.contribution)} pts</b><small>${escapeHTML(item.input)}</small></div>`).join("")}</div><div><h3>Operational assessment</h3><p>${escapeHTML(train.risk_assessment.recommendation)}</p><h3>Recent status history</h3><p class="muted-copy">No historical train-state records are stored. Current simulated observation: <b>${escapeHTML(train.operational_status)}</b> at ${formatDateTime(train.timestamp)}.</p></div></div>`;
  detail.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

const PRESETS = {
  normal: {
    scenario: "Normal Conditions", fog_intensity: 10, visibility: 1600,
    train_speed: 55, train_delay: 0, platform_available: true,
    weather_condition: "CLEAR", track_condition: "NORMAL",
  },
  moderate: {
    scenario: "Moderate Fog", fog_intensity: 60, visibility: 350,
    train_speed: 50, train_delay: 5, platform_available: true,
    weather_condition: "MIST", track_condition: "DAMP",
  },
  dense: {
    scenario: "Dense Fog", fog_intensity: 85, visibility: 150,
    train_speed: 45, train_delay: 10, platform_available: true,
    weather_condition: "FOGGY", track_condition: "DAMP",
  },
  extreme: {
    scenario: "Extreme Fog", fog_intensity: 100, visibility: 70,
    train_speed: 35, train_delay: 20, platform_available: true,
    weather_condition: "HEAVY_FOG", track_condition: "RESTRICTED",
  },
  delay: {
    scenario: "Sudden Train Delay", fog_intensity: 10, visibility: 1200,
    train_speed: 65, train_delay: 40, platform_available: true,
    weather_condition: "CLEAR", track_condition: "NORMAL",
  },
  platform: {
    scenario: "Platform Unavailability", fog_intensity: 10, visibility: 1200,
    train_speed: 50, train_delay: 5, platform_available: false,
    weather_condition: "CLEAR", track_condition: "NORMAL",
  },
};

function syncScenarioInputs(values) {
  $("#fog-intensity").value = values.fog_intensity;
  $("#fog-intensity-value").value = `${values.fog_intensity}%`;
  $("#scenario-visibility").value = values.visibility;
  $("#scenario-visibility-value").value = `${Number(values.visibility).toLocaleString()} m`;
  $("#scenario-speed").value = values.train_speed;
  $("#scenario-speed-value").value = `${values.train_speed} km/h`;
  $("#scenario-delay").value = values.train_delay;
  $("#scenario-delay-value").value = `${values.train_delay} min`;
  $("#scenario-weather").value = values.weather_condition;
  $("#scenario-track").value = values.track_condition;
  $("#scenario-platform").checked = values.platform_available;
}

function scenarioPayload() {
  const presetKey = $("#scenario-preset").value;
  const presetName = PRESETS[presetKey]?.scenario || "Custom Scenario";
  return {
    scenario: presetName,
    fog_intensity: Number($("#fog-intensity").value),
    visibility: Number($("#scenario-visibility").value),
    train_speed: Number($("#scenario-speed").value),
    train_delay: Number($("#scenario-delay").value),
    delay_train_id: $("#scenario-delay-train").value || null,
    priority_train_id: $("#scenario-priority-train").value || null,
    platform_available: $("#scenario-platform").checked,
    weather_condition: $("#scenario-weather").value,
    track_condition: $("#scenario-track").value,
  };
}

function renderScenarioResult(result) {
  state.scenarioResult = result;
  $("#scenario-placeholder").hidden = true;
  $("#scenario-comparison").hidden = false;
  $("#scenario-result-label").textContent = result.scenario.scenario.toUpperCase();
  $("#scenario-before-risk").textContent =
    result.before.network_risk_score ?? result.before.average_risk;
  $("#scenario-after-risk").textContent =
    result.after.network_risk_score ?? result.after.average_risk;
  $("#scenario-before-counts").textContent =
    `${result.before.safe_trains} safe · ${result.before.at_risk_trains + result.before.tight_trains} at risk · ${result.before.critical_trains} critical · ${result.before.conflict_count} conflicts`;
  $("#scenario-after-counts").textContent =
    `${result.after.safe_trains} safe · ${result.after.at_risk_trains + result.after.tight_trains} at risk · ${result.after.critical_trains} critical · ${result.after.conflict_count} conflicts`;
  const impact = result.network_impact || {};
  const delayBefore = Number(
    impact.total_delay_before_minutes ??
      Number(result.before.average_delay_minutes) * Number(result.before.active_trains),
  );
  const delayAfter = Number(
    impact.total_delay_after_minutes ??
      Number(result.after.average_delay_minutes) * Number(result.after.active_trains),
  );
  const delayDelta = delayAfter - delayBefore;
  $("#scenario-delay-change").textContent =
    `${delayDelta > 0 ? "+" : ""}${delayDelta} min · ${delayBefore} → ${delayAfter}`;
  $("#scenario-delay-change").className = delayDelta > 0 ? "negative-delta" : "positive-delta";
  $("#scenario-train-count").textContent =
    `${impact.affected_train_count ?? 0} affected · ${impact.affected_section_count ?? 0} sections`;
  const propagation = result.delay_propagation || [];
  const affectedSections = (impact.affected_sections || []).join(", ");
  $("#scenario-impact-detail").textContent =
    `${impact.new_conflict_count ?? 0} new / ${impact.resolved_conflict_count ?? 0} resolved conflicts · ` +
    `${impact.propagated_delay_minutes ?? 0} min propagated` +
    (propagation.length
      ? ` (${propagation.map((item) => `${item.source_train_id} → ${item.affected_train_id} +${item.delay_minutes} min`).join("; ")})`
      : "") +
    (result.priority_train_id
      ? ` · ${result.priority_train_id} marked high priority; ${result.priority_rule}`
      : "") +
    (affectedSections ? ` · affected sections: ${affectedSections}` : "");
  const changes = new Map(
    (result.train_changes || []).map((item) => [String(item.train_id), item]),
  );
  $("#scenario-train-results").innerHTML = result.trains
    .slice()
    .sort((a, b) => b.risk_assessment.risk_score - a.risk_assessment.risk_score)
    .map((train) => {
      const change = changes.get(String(train.train_id));
      const riskBefore = change?.risk_before ?? "—";
      const delayChange = Number(change?.delay_change_minutes || 0);
      const reasons = (change?.affected_reasons || []).join(", ") || "unchanged";
      const priority = change?.operational_priority === "HIGH" ? " · HIGH PRIORITY" : "";
      return `<div class="scenario-train-row"><span><b>${escapeHTML(train.train_id)}</b> ${escapeHTML(train.train_name)}<small>Risk ${escapeHTML(riskBefore)} → ${escapeHTML(train.risk_assessment.risk_score)} · delay ${delayChange > 0 ? "+" : ""}${delayChange} min · ${escapeHTML(reasons)}${priority}</small></span><span class="risk-change"><i>${escapeHTML(train.risk_assessment.risk_score)}</i><small>${escapeHTML(train.operational_status)}</small></span></div>`;
    })
    .join("");
  const recommendations = result.recommendations || [];
  $("#scenario-recommendation-list").innerHTML = recommendations.length
    ? recommendations
        .slice(0, 6)
        .map((item) => {
          const feasibility =
            item.action_feasible && item.simulation_complete
              ? "FEASIBLE ESTIMATE"
              : "NOT VERIFIED";
          const tradeOffs = (item.operational_trade_offs || []).join("; ");
          return `<article class="scenario-recommendation${item.action_feasible ? "" : " unverified"}"><div><strong>Train ${escapeHTML(item.train_id)} · ${escapeHTML(item.recommended_action)}</strong><p>${escapeHTML(item.reason || item.explanation)}</p></div><small>${feasibility} · ${escapeHTML(item.risk_before)} → ${escapeHTML(item.risk_after)} risk · ${escapeHTML(item.conflicts_resolved)} conflicts resolved · ${escapeHTML(item.expected_delay_impact_minutes)} min delay impact · advisory estimate</small>${tradeOffs ? `<p>Trade-off: ${escapeHTML(tradeOffs)}</p>` : ""}</article>`;
        })
        .join("")
    : '<p class="muted-copy">No intervention candidates were generated for this scenario.</p>';
  $("#scenario-notice").textContent = result.notice;
}

async function loadScenarioHistory() {
  const status = $("#scenario-history-status");
  const list = $("#scenario-history-list");
  const count = $("#scenario-history-count");
  try {
    const response = await fetch(`${API_URL}/scenario-history`);
    const data = await response.json();
    if (!response.ok) {
      const message = data.detail || `The API returned HTTP ${response.status}.`;
      throw new Error(typeof message === "string" ? message : JSON.stringify(message));
    }
    if (!Array.isArray(data.scenarios)) {
      throw new Error("The API response is missing scenario history.");
    }
    count.textContent = `${data.scenarios.length} saved`;
    status.textContent = data.scenarios.length ? "" : "No saved scenarios yet.";
    list.innerHTML = data.scenarios.map((scenario) => {
      const baselineRisk = scenario.baseline_results?.summary?.network_risk_score;
      const simulatedRisk = scenario.simulated_results?.summary?.network_risk_score;
      const riskChange = Number.isFinite(baselineRisk) && Number.isFinite(simulatedRisk)
        ? `${baselineRisk} → ${simulatedRisk} network risk`
        : "Risk comparison unavailable";
      const baselineConflicts =
        scenario.baseline_results?.summary?.conflict_count ?? "—";
      const simulatedConflicts =
        scenario.simulated_results?.summary?.conflict_count ?? "—";
      const affectedCount =
        scenario.simulated_results?.network_impact?.affected_train_count;
      return `<article class="scenario-history-item">
        <div><strong>${escapeHTML(scenario.scenario_name)}</strong><small>${escapeHTML(formatDateTime(scenario.timestamp))}</small></div>
        <span>${escapeHTML(riskChange)} · ${escapeHTML(baselineConflicts)} → ${escapeHTML(simulatedConflicts)} conflicts${Number.isInteger(affectedCount) ? ` · ${affectedCount} affected` : ""}</span>
      </article>`;
    }).join("");
  } catch (error) {
    count.textContent = "Unavailable";
    status.textContent = `Scenario history unavailable: ${error.message}`;
    list.innerHTML = "";
  }
}

async function loadDashboard() {
  const overlay = $("#loading-overlay");
  if (!state.dashboard) overlay.classList.add("visible");
  $("#refresh-button").disabled = true;
  try {
    const response = await fetch(`${API_URL}/dashboard-data`);
    const responseText = await response.text();
    let data;
    try {
      data = JSON.parse(responseText);
    } catch {
      throw new Error(
        response.ok
          ? "The API returned an invalid JSON response."
          : `The API returned HTTP ${response.status} without a JSON error message.`,
      );
    }
    if (!response.ok) {
      const message = data.detail || `The API returned HTTP ${response.status}.`;
      throw new Error(typeof message === "string" ? message : JSON.stringify(message));
    }
    if (!data.simulated || !Array.isArray(data.trains) || !data.summary) {
      throw new Error("The API response is missing dashboard fields.");
    }
    state.dashboard = data;
    renderDashboard();
  } catch (error) {
    $("#system-status").textContent = "API UNAVAILABLE";
    $("#settings-api-status").textContent = "API status: unavailable";
    $("#api-error").textContent =
      `Could not load local simulator data. ${error.message} Start the FastAPI backend at ${API_URL}.`;
    $("#api-error").hidden = false;
  } finally {
    overlay.classList.remove("visible");
    $("#refresh-button").disabled = false;
  }
}

async function digitalTwinRequest(path, method = "GET", body = null) {
  const options = { method, headers: {} };
  if (body !== null) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(`${API_URL}/digital-twin${path}`, options);
  const responseText = await response.text();
  let data;
  try {
    data = JSON.parse(responseText);
  } catch {
    throw new Error(
      response.ok
        ? "The digital twin returned an invalid JSON response."
        : `The API returned HTTP ${response.status} without a JSON error message.`,
    );
  }
  if (!response.ok) {
    const message = data.detail || `The API returned HTTP ${response.status}.`;
    throw new Error(typeof message === "string" ? message : JSON.stringify(message));
  }
  return data;
}

function showDigitalTwinError(message = "") {
  const alert = $("#twin-error");
  alert.textContent = message;
  alert.hidden = !message;
}

async function loadDigitalTwin() {
  try {
    const [twin, comparison, timeline] = await Promise.all([
      digitalTwinRequest("/state"),
      digitalTwinRequest("/comparison"),
      digitalTwinRequest("/events"),
    ]);
    twin.comparisons = comparison.comparisons;
    twin.events = timeline.events;
    state.digitalTwin = twin;
    renderDigitalTwin();
    configureDigitalTwinTimer();
    showDigitalTwinError("");
  } catch (error) {
    showDigitalTwinError(`Digital twin unavailable: ${error.message}`);
  }
}

function configureDigitalTwinTimer() {
  if (state.twinTimer) window.clearInterval(state.twinTimer);
  state.twinTimer = null;
  if (!state.digitalTwin?.running) return;
  const speed = Number($("#twin-speed").value || 1);
  const interval = Math.max(100, Math.round(1000 / speed));
  state.twinTimer = window.setInterval(() => {
    void advanceDigitalTwin();
  }, interval);
}

async function advanceDigitalTwin() {
  if (state.twinRequestActive || !state.digitalTwin?.running) return;
  state.twinRequestActive = true;
  try {
    state.digitalTwin = await digitalTwinRequest("/tick", "POST", { ticks: 1 });
    renderDigitalTwin();
    showDigitalTwinError("");
  } catch (error) {
    if (state.twinTimer) window.clearInterval(state.twinTimer);
    state.twinTimer = null;
    showDigitalTwinError(`Simulation tick failed: ${error.message}`);
  } finally {
    state.twinRequestActive = false;
  }
}

async function controlDigitalTwin(action) {
  if (state.twinTimer) window.clearInterval(state.twinTimer);
  state.twinTimer = null;
  while (state.twinRequestActive) {
    await new Promise((resolve) => window.setTimeout(resolve, 25));
  }
  try {
    state.digitalTwin = await digitalTwinRequest(`/${action}`, "POST");
    renderDigitalTwin();
    configureDigitalTwinTimer();
    showDigitalTwinError("");
  } catch (error) {
    configureDigitalTwinTimer();
    showDigitalTwinError(`Could not ${action} simulation: ${error.message}`);
  }
}

async function setDigitalTwinSpeed() {
  try {
    state.digitalTwin = await digitalTwinRequest("/speed", "POST", {
      speed: Number($("#twin-speed").value),
    });
    renderDigitalTwin();
    configureDigitalTwinTimer();
    showDigitalTwinError("");
  } catch (error) {
    showDigitalTwinError(`Could not change simulation speed: ${error.message}`);
  }
}

async function injectDigitalTwinEnvironment() {
  try {
    state.digitalTwin = await digitalTwinRequest("/environment", "POST", {
      condition: $("#twin-environment").value,
    });
    renderDigitalTwin();
    showDigitalTwinError("");
  } catch (error) {
    showDigitalTwinError(`Could not inject fog event: ${error.message}`);
  }
}

async function injectDigitalTwinDelay() {
  try {
    state.digitalTwin = await digitalTwinRequest("/delay", "POST", {
      train_id: $("#twin-delay-train").value,
      delay_minutes: Number($("#twin-delay-minutes").value),
    });
    renderDigitalTwin();
    showDigitalTwinError("");
  } catch (error) {
    showDigitalTwinError(`Could not inject train delay: ${error.message}`);
  }
}

async function compareDigitalTwinRecommendations() {
  const button = $("#twin-compare-recommendations");
  button.disabled = true;
  try {
    await digitalTwinRequest("/compare-recommendations", "POST");
    state.digitalTwin = await digitalTwinRequest("/state");
    renderDigitalTwin();
    showDigitalTwinError("");
  } catch (error) {
    showDigitalTwinError(`Could not calculate recommendation estimate: ${error.message}`);
  } finally {
    button.disabled = false;
  }
}

function renderDigitalTwin() {
  const twin = state.digitalTwin;
  if (!twin) return;
  const metrics = twin.metrics || {};
  $("#twin-network-risk").textContent = metrics.network_risk_score ?? "—";
  $("#twin-total-delay").textContent = metrics.total_network_delay_minutes ?? "—";
  $("#twin-conflicts").textContent = metrics.conflict_count ?? "—";
  $("#twin-critical").textContent = metrics.critical_train_count ?? "—";
  $("#twin-active-trains").textContent = metrics.active_train_count ?? "—";
  $("#twin-completed-trains").textContent = metrics.completed_train_count ?? "—";
  $("#twin-delayed-trains").textContent = metrics.delayed_train_count ?? "—";
  $("#twin-active-alerts").textContent = (twin.alerts || []).length;
  $("#twin-time").textContent = formatTime(twin.simulation_time);
  $("#twin-tick").textContent = `Tick ${twin.tick} · ${twin.running ? "running" : "paused"}`;
  $("#twin-run-status").textContent = twin.running ? "RUNNING" : "PAUSED";
  $("#twin-train-count").textContent = `${twin.trains.length} simulated trains`;
  $("#twin-event-count").textContent = `${twin.events.length} events`;
  $("#twin-environment").value = twin.environment.condition;
  $("#twin-speed").value = String(twin.simulation_speed);

  const previousTrainId = $("#twin-delay-train").value;
  $("#twin-delay-train").innerHTML = twin.trains
    .map(
      (train) =>
        `<option value="${escapeHTML(train.train_id)}">${escapeHTML(train.train_id)} · ${escapeHTML(train.train_name)}</option>`,
    )
    .join("");
  if (twin.trains.some((train) => train.train_id === previousTrainId)) {
    $("#twin-delay-train").value = previousTrainId;
  }

  renderDigitalTwinNetwork(twin);
  renderDigitalTwinPlatforms(twin);
  renderDigitalTwinTrains(twin);
  renderDigitalTwinTimeline();
  renderDigitalTwinComparisons(twin);
  renderDigitalTwinProjections(twin);
}

function renderDigitalTwinNetwork(twin) {
  const svg = $("#digital-twin-network");
  const stations = new Map(twin.network.stations.map((station) => [station.name, station]));
  const sections = twin.network.sections
    .map((section) => {
      const from = stations.get(section.from);
      const to = stations.get(section.to);
      if (!from || !to) return "";
      const midX = (from.x + to.x) / 2;
      const midY = (from.y + to.y) / 2;
      return `<g><line class="twin-section${section.occupied_by ? " occupied" : ""}" x1="${from.x}" y1="${from.y}" x2="${to.x}" y2="${to.y}"></line><text class="twin-section-label" x="${midX}" y="${midY - 5}">${section.occupied_by ? `TRAIN ${escapeHTML(section.occupied_by)}` : escapeHTML(section.travel_minutes) + "m"}</text></g>`;
    })
    .join("");
  const stationMarkers = twin.network.stations
    .map(
      (station) =>
        `<g><circle class="twin-station-dot${station.occupied_platform_count ? " occupied" : ""}" cx="${station.x}" cy="${station.y}" r="12"></circle><text class="twin-station-count" x="${station.x}" y="${station.y}">${station.occupied_platform_count}/${station.platform_count}</text><text class="twin-station-label" x="${station.x + 15}" y="${station.y - 14}">${escapeHTML(station.name)}</text></g>`,
    )
    .join("");
  const trainMarkers = twin.trains
    .map((train) => {
      let x;
      let y;
      let directionFrom;
      let directionTo;
      if (train.section_id) {
        directionFrom = stations.get(train.route[train.route_index]);
        directionTo = stations.get(train.route[train.route_index + 1]);
        const from = directionFrom;
        const to = directionTo;
        if (!from || !to) return "";
        const progress = Math.max(0, Math.min(1, Number(train.current_position.progress) || 0));
        x = from.x + (to.x - from.x) * progress;
        y = from.y + (to.y - from.y) * progress;
      } else {
        const station = stations.get(train.current_station);
        if (!station) return "";
        directionFrom = station;
        directionTo = stations.get(train.route[train.route_index + 1]);
        const atStation = twin.trains.filter((item) => item.current_station === train.current_station);
        const slot = atStation.findIndex((item) => item.train_id === train.train_id);
        x = station.x + ((slot % 3) - 1) * 10;
        y = station.y + (Math.floor(slot / 3) - 0.5) * 10;
      }
      const score = Number(train.risk_assessment.risk_score);
      const riskClass = score >= 75 ? " severe" : score >= 50 ? " high" : score >= 30 ? " medium" : "";
      const angle = directionFrom && directionTo
        ? Math.atan2(directionTo.y - directionFrom.y, directionTo.x - directionFrom.x) * 180 / Math.PI
        : 0;
      return `<g><g transform="translate(${x} ${y}) rotate(${angle})"><circle class="twin-train-marker${riskClass}" r="8"></circle><path class="twin-train-direction" d="M -3 -4 L 4 0 L -3 4 Z"></path></g><text class="twin-train-label" x="${x + 9}" y="${y + 4}">${escapeHTML(train.train_id)}</text></g>`;
    })
    .join("");
  svg.innerHTML = `${sections}${stationMarkers}${trainMarkers}`;
}

function renderDigitalTwinPlatforms(twin) {
  $("#twin-platform-rows").innerHTML = twin.network.stations
    .map((station) => {
      const trains = station.occupied_platforms
        .map((item) => `${item.platform}: ${item.train_id}`)
        .join(", ");
      return `<tr><td>${escapeHTML(station.name)}</td><td>${station.occupied_platform_count}</td><td>${station.platform_count}</td><td>${escapeHTML(trains || "—")}</td></tr>`;
    })
    .join("");
}

function renderDigitalTwinTrains(twin) {
  $("#twin-train-rows").innerHTML = twin.trains
    .map((train) => {
      const position = train.section_id
        ? `${train.route[train.route_index]} → ${train.route[train.route_index + 1]}`
        : train.current_station;
      const platform = train.platform_assignment
        ? `${train.platform_assignment.station} · ${train.platform_assignment.platform}`
        : "—";
      return `<tr><td><strong>${escapeHTML(train.train_id)}</strong><br>${escapeHTML(train.train_name)}</td><td>${escapeHTML(position)}<br><small>${escapeHTML(train.route[0])} → ${escapeHTML(train.route.at(-1))}</small></td><td>${train.current_speed_kmh} / ${train.target_speed_kmh} km/h</td><td>${formatTime(train.estimated_arrival)}<br><small>${train.delay_minutes} min delay</small></td><td>${escapeHTML(platform)}</td><td><span class="risk-pill ${statusClass(train.risk_assessment.status)}">${train.risk_assessment.risk_score} · ${escapeHTML(train.risk_assessment.status)}</span></td><td>${escapeHTML(train.status)}</td></tr>`;
    })
    .join("");
}

function renderDigitalTwinTimeline() {
  const events = state.digitalTwin?.events || [];
  $("#twin-timeline").innerHTML = events.length
    ? [...events]
        .reverse()
        .slice(0, 100)
        .map(
          (event) =>
            `<article class="twin-event"><time>${formatTime(event.timestamp)}</time><div><strong>${escapeHTML(event.message)}</strong><p>${event.train_ids.length ? `Train${event.train_ids.length > 1 ? "s" : ""} ${escapeHTML(event.train_ids.join(", "))}` : "Network"} · Tick ${event.tick}</p></div><small class="twin-event-type">${escapeHTML(event.event_type.replaceAll("_", " "))}</small></article>`,
        )
        .join("")
    : '<p class="muted-copy">Start the simulation to generate events.</p>';
}

function renderDigitalTwinComparisons(twin) {
  const comparison = twin.comparisons || {};
  const cards = [];
  if (comparison.baseline) {
    cards.push({
      title: "Normal network baseline",
      note: `Captured ${formatTime(comparison.baseline.captured_at)} · simulated outcome`,
      metrics: comparison.baseline.metrics,
    });
  }
  if (comparison.fog_affected) {
    cards.push({
      title: `${comparison.fog_affected.condition.replaceAll("_", " ")} conditions`,
      note: `Captured ${formatTime(comparison.fog_affected.captured_at)} · actual simulated state`,
      metrics: comparison.fog_affected.metrics,
    });
  }
  if (comparison.current) {
    cards.push({
      title: "Current simulated network",
      note: `${comparison.current.condition.replaceAll("_", " ")} · captured ${formatTime(comparison.current.captured_at)}`,
      metrics: comparison.current.metrics,
    });
  }
  if (comparison.recommendation_estimate) {
    const estimated = comparison.recommendation_estimate;
    cards.push({
      title: "Intervention estimate",
      note: estimated.action
        ? `${estimated.action.train_id}: ${estimated.action.action} · estimate only`
        : "No feasible action · unchanged counterfactual estimate",
      metrics: estimated.after,
      estimated: true,
    });
  }
  $("#twin-comparison-cards").innerHTML = cards.length
    ? cards
        .map(
          (card) =>
            `<article class="twin-comparison-card${card.estimated ? " estimated" : ""}"><h3>${escapeHTML(card.title)}</h3><small>${escapeHTML(card.note)}</small><dl><dt>Total delay</dt><dd>${card.metrics.total_network_delay_minutes} min</dd><dt>Conflicts</dt><dd>${card.metrics.conflict_count}</dd><dt>Critical trains</dt><dd>${card.metrics.critical_train_count}</dd><dt>Average risk</dt><dd>${card.metrics.average_risk}/100</dd><dt>Platform utilization</dt><dd>${card.metrics.platform_utilization_percent}%</dd></dl></article>`,
        )
        .join("")
    : '<p class="muted-copy">No comparison snapshots are available yet.</p>';
}

function renderDigitalTwinProjections(twin) {
  const scenarios = twin.risk_projections?.scenarios || [];
  $("#twin-projection-rows").innerHTML = scenarios.length
    ? scenarios
        .map(
          (scenario) =>
            `<tr><td>${escapeHTML(scenario.label)}</td><td>${scenario.visibility_m ?? "—"} m</td><td>${scenario.network_risk_score}/100</td><td>${scenario.average_risk}/100</td><td>${scenario.conflict_count}</td></tr>`,
        )
        .join("")
    : '<tr><td colspan="5" class="table-empty">Projection results are unavailable.</td></tr>';
}

async function runScenario() {
  const button = $("#run-scenario");
  button.disabled = true;
  button.textContent = "Calculating network impact…";
  $("#scenario-placeholder").hidden = false;
  $("#scenario-placeholder").innerHTML = '<span class="spinner"></span><strong>Recalculating risk scores</strong><p>Applying the selected conditions to a temporary network copy.</p>';
  $("#scenario-comparison").hidden = true;
  try {
    const response = await fetch(`${API_URL}/scenario`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(scenarioPayload()),
    });
    const data = await response.json();
    if (!response.ok) {
      const message = data.detail || `The API returned HTTP ${response.status}.`;
      throw new Error(typeof message === "string" ? message : JSON.stringify(message));
    }
    renderScenarioResult(data);
    await loadScenarioHistory();
  } catch (error) {
    $("#scenario-placeholder").hidden = false;
    $("#scenario-placeholder").innerHTML = `<strong>Scenario could not be calculated</strong><p>${escapeHTML(error.message)}</p>`;
  } finally {
    button.disabled = false;
    button.innerHTML = 'Run simulation <svg><use href="#icon-arrow"></use></svg>';
  }
}

async function acknowledgeAlert(alertId) {
  try {
    const response = await fetch(
      `${API_URL}/alerts/${encodeURIComponent(alertId)}/acknowledge`,
      { method: "POST" },
    );
    if (!response.ok) {
      const data = await response.json();
      throw new Error(data.detail || `The API returned HTTP ${response.status}.`);
    }
    await loadDashboard();
    setView("alerts");
  } catch (error) {
    $("#api-error").textContent = `Could not acknowledge alert: ${error.message}`;
    $("#api-error").hidden = false;
  }
}

function updateClock() {
  $("#live-date").textContent = new Date().toLocaleDateString([], {
    month: "short",
    day: "2-digit",
    year: "numeric",
  });
  $("#live-clock").textContent = new Date().toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

document.addEventListener("click", (event) => {
  const viewLink = event.target.closest("[data-view-link]");
  if (viewLink) {
    event.preventDefault();
    setView(viewLink.dataset.viewLink);
    return;
  }
  const nav = event.target.closest(".nav-link[data-view]");
  if (nav) {
    setView(nav.dataset.view);
    return;
  }
  const sortButton = event.target.closest("[data-sort]");
  if (sortButton) {
    state.sortBy = sortButton.dataset.sort;
    $("#overview-sort").value = state.sortBy;
    $("#monitor-sort").value = state.sortBy;
    renderTrainTables();
    return;
  }
  const mapMarker = event.target.closest("[data-map-train]");
  if (mapMarker) {
    selectMapTrain(mapMarker.dataset.mapTrain);
    return;
  }
  const mapZoomButton = event.target.closest("[data-map-zoom]");
  if (mapZoomButton) {
    state.mapZoom = Math.max(
      1,
      Math.min(2.5, state.mapZoom + (mapZoomButton.dataset.mapZoom === "in" ? 0.3 : -0.3)),
    );
    renderMap();
    return;
  }
  const action = event.target.closest("[data-action]");
  if (!action) return;
  if (action.dataset.action === "train-detail") showTrainDetails(action.dataset.trainId);
  if (action.dataset.action === "close-detail") $("#train-detail").hidden = true;
  if (action.dataset.action === "acknowledge") acknowledgeAlert(action.dataset.alertId);
  if (action.dataset.action === "select-map-train") selectMapTrain(action.dataset.trainId);
});

$("#refresh-button").addEventListener("click", loadDashboard);
$("#map-refresh").addEventListener("click", loadDashboard);
$("#twin-start").addEventListener("click", () => controlDigitalTwin("start"));
$("#twin-pause").addEventListener("click", () => controlDigitalTwin("pause"));
$("#twin-resume").addEventListener("click", () => controlDigitalTwin("resume"));
$("#twin-reset").addEventListener("click", () => controlDigitalTwin("reset"));
$("#twin-speed").addEventListener("change", setDigitalTwinSpeed);
$("#twin-inject-fog").addEventListener("click", injectDigitalTwinEnvironment);
$("#twin-inject-delay").addEventListener("click", injectDigitalTwinDelay);
$("#twin-compare-recommendations").addEventListener(
  "click",
  compareDigitalTwinRecommendations,
);
$("#map-train-select").addEventListener("change", (event) => {
  state.mapZoom = 1;
  selectMapTrain(event.target.value);
});
$("#notification-button").addEventListener("click", () => setView("alerts"));
$("#menu-toggle").addEventListener("click", () => {
  const sidebar = $("#sidebar");
  if (window.innerWidth <= 760) sidebar.classList.toggle("sidebar-open");
  else document.body.classList.toggle("sidebar-collapsed");
});
["overview-search", "overview-status-filter", "monitor-search", "monitor-status-filter"].forEach((id) => {
  $(`#${id}`).addEventListener("input", renderTrainTables);
  $(`#${id}`).addEventListener("change", renderTrainTables);
});
["overview-sort", "monitor-sort"].forEach((id) => {
  $(`#${id}`).addEventListener("change", (event) => {
    state.sortBy = event.target.value;
    $("#overview-sort").value = state.sortBy;
    $("#monitor-sort").value = state.sortBy;
    renderTrainTables();
  });
});
$("#alert-severity-filter").addEventListener("change", (event) => {
  state.alertSeverity = event.target.value;
  renderAlerts();
});
$("#alert-active-filter").addEventListener("change", (event) => {
  state.activeAlertsOnly = event.target.checked;
  renderAlerts();
});
$("#scenario-preset").addEventListener("change", (event) => {
  if (PRESETS[event.target.value]) syncScenarioInputs(PRESETS[event.target.value]);
});
$("#fog-intensity").addEventListener("input", (event) => {
  const intensity = Number(event.target.value);
  $("#fog-intensity-value").value = `${intensity}%`;
  const visibility = Math.round(2000 - intensity * 19.5);
  $("#scenario-visibility").value = visibility;
  $("#scenario-visibility-value").value = `${visibility.toLocaleString()} m`;
  $("#scenario-preset").value = "custom";
});
$("#scenario-visibility").addEventListener("input", (event) => {
  const visibility = Number(event.target.value);
  const intensity = Math.round((2000 - visibility) / 19.5);
  $("#scenario-visibility-value").value = `${visibility.toLocaleString()} m`;
  $("#fog-intensity").value = intensity;
  $("#fog-intensity-value").value = `${intensity}%`;
  $("#scenario-preset").value = "custom";
});
[
  ["scenario-speed", "scenario-speed-value", " km/h"],
  ["scenario-delay", "scenario-delay-value", " min"],
].forEach(([inputId, outputId, unit]) => {
  $(`#${inputId}`).addEventListener("input", (event) => {
    $(`#${outputId}`).value = `${event.target.value}${unit}`;
    $("#scenario-preset").value = "custom";
  });
});
["scenario-weather", "scenario-track", "scenario-platform"].forEach((id) => {
  $(`#${id}`).addEventListener("change", () => {
    $("#scenario-preset").value = "custom";
  });
});
$("#run-scenario").addEventListener("click", runScenario);
$("#reset-scenario").addEventListener("click", () => {
  $("#scenario-preset").value = "normal";
  syncScenarioInputs(PRESETS.normal);
  state.scenarioResult = null;
  $("#scenario-comparison").hidden = true;
  $("#scenario-placeholder").hidden = false;
  $("#scenario-placeholder").innerHTML = '<span class="placeholder-icon"><svg><use href="#icon-sliders"></use></svg></span><strong>Configure a scenario to begin</strong><p>Choose a preset or adjust the conditions, then run the simulation to compare network impact.</p>';
  $("#scenario-result-label").textContent = "AWAITING SIMULATION";
});
window.addEventListener("resize", () => requestAnimationFrame(renderCharts));
document.addEventListener("keydown", (event) => {
  const marker = event.target.closest?.("[data-map-train]");
  if (marker && (event.key === "Enter" || event.key === " ")) {
    event.preventDefault();
    selectMapTrain(marker.dataset.mapTrain);
  }
});

$("#api-url-display").textContent = API_URL;
syncScenarioInputs(PRESETS.normal);
$("#scenario-preset").value = "normal";
updateClock();
window.setInterval(updateClock, 1000);
loadDashboard();
