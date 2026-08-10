const API_BASE = window.location.protocol === "file:" ? "http://localhost:8002" : "";
const AUTO_REFRESH_MS = 30000;

const elements = {
  grid: document.getElementById("service-grid"),
  scanButton: document.getElementById("scan-button"),
  scanSpinner: document.getElementById("scan-spinner"),
  healthText: document.getElementById("health-text"),
  healthPill: document.getElementById("health-pill"),
  lastUpdated: document.getElementById("last-updated"),
  detailPanel: document.getElementById("detail-panel"),
  detailTitle: document.getElementById("detail-title"),
  detailMeta: document.getElementById("detail-meta"),
  detailBody: document.getElementById("detail-body"),
  closePanel: document.getElementById("close-panel"),
  errorBanner: document.getElementById("error-banner"),
  serviceCardTemplate: document.getElementById("service-card-template"),
  issueTemplate: document.getElementById("issue-template"),
  taskTemplate: document.getElementById("task-template"),
};

const state = {
  services: [],
  selectedService: null,
  refreshing: false,
};

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, options);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = payload.detail?.detail || payload.detail || payload.error || "Request failed";
    throw new Error(message);
  }
  return payload;
}

function formatTime(value) {
  if (!value) {
    return "Unknown update time";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString();
}

function statusColor(status) {
  return {
    healthy: "var(--healthy)",
    degraded: "var(--degraded)",
    critical: "var(--critical)",
  }[status] || "var(--info)";
}

function setRefreshing(isRefreshing) {
  state.refreshing = isRefreshing;
  elements.scanButton.disabled = isRefreshing;
  elements.scanSpinner.classList.toggle("hidden", !isRefreshing);
}

function showError(message) {
  elements.errorBanner.textContent = message;
  elements.errorBanner.classList.remove("hidden");
}

function clearError() {
  elements.errorBanner.classList.add("hidden");
  elements.errorBanner.textContent = "";
}

function renderSkeletons() {
  elements.grid.innerHTML = "";
  for (let index = 0; index < 6; index += 1) {
    const card = document.createElement("div");
    card.className = "skeleton-card";
    elements.grid.appendChild(card);
  }
}

function renderEmptyState(message) {
  elements.grid.innerHTML = `<div class="empty-state">${message}</div>`;
}

function renderHealthSummary() {
  const total = state.services.length;
  const healthy = state.services.filter((service) => service.status === "healthy").length;
  const degraded = state.services.filter((service) => service.status === "degraded").length;
  const critical = state.services.filter((service) => service.status === "critical").length;

  let label = "No services found";
  let dotColor = "#64748b";
  if (total > 0) {
    label = `${healthy}/${total} services healthy`;
    if (critical > 0) {
      label += `, ${critical} critical`;
      dotColor = "var(--critical)";
    } else if (degraded > 0) {
      label += `, ${degraded} degraded`;
      dotColor = "var(--degraded)";
    } else {
      dotColor = "var(--healthy)";
    }
  }

  elements.healthText.textContent = label;
  const dot = elements.healthPill.querySelector(".health-dot");
  dot.style.background = dotColor;
}

function renderServices() {
  if (!state.services.length) {
    renderEmptyState("No Swarm services found on this manager.");
    return;
  }

  elements.grid.innerHTML = "";
  state.services.forEach((service) => {
    const fragment = elements.serviceCardTemplate.content.cloneNode(true);
    const card = fragment.querySelector(".service-card");
    const badge = fragment.querySelector(".status-badge");
    const issueChip = fragment.querySelector(".issue-chip");
    const fill = fragment.querySelector(".replica-bar-fill");

    fragment.querySelector(".service-name").textContent = service.name;
    fragment.querySelector(".service-image").textContent = service.image;
    fragment.querySelector(".replica-text").textContent = `${service.running_replicas}/${service.desired_replicas} replicas`;
    fragment.querySelector(".last-update").textContent = `Updated ${formatTime(service.last_update_time)}`;

    badge.textContent = service.status;
    badge.style.color = statusColor(service.status);
    badge.style.background = `${statusColor(service.status)}22`;

    const desired = service.desired_replicas || 1;
    fill.style.width = `${Math.min(100, (service.running_replicas / desired) * 100)}%`;
    fill.style.background = statusColor(service.status);

    if (service.issue_count > 0) {
      issueChip.textContent = `${service.issue_count} issue${service.issue_count > 1 ? "s" : ""}`;
      issueChip.classList.remove("hidden");
      issueChip.style.background = "rgba(245, 158, 11, 0.16)";
      issueChip.style.color = "#fcd34d";
    }

    if (state.selectedService === service.name) {
      card.classList.add("is-active");
    }

    card.addEventListener("click", () => openServiceDetail(service.name));
    elements.grid.appendChild(fragment);
  });
}

function buildTasksSection(tasks) {
  const wrapper = document.createElement("section");
  wrapper.className = "task-list";
  wrapper.innerHTML = "<h4>Tasks</h4>";

  if (!tasks.length) {
    wrapper.innerHTML += "<p class='task-message'>No tasks returned for this service.</p>";
    return wrapper;
  }

  tasks.forEach((task) => {
    const fragment = elements.taskTemplate.content.cloneNode(true);
    fragment.querySelector(".task-state").textContent = task.state;
    fragment.querySelector(".task-state").style.color = statusColor(
      task.state === "running" ? "healthy" : task.state === "pending" || task.state === "starting" ? "degraded" : "critical"
    );
    fragment.querySelector(".task-name").textContent = `${task.name || task.id.slice(0, 12)} on ${task.node_name || "unknown-node"}`;
    fragment.querySelector(".task-message").textContent =
      task.error || task.message || `Desired=${task.desired_state} Current=${task.current_state}`;
    wrapper.appendChild(fragment);
  });

  return wrapper;
}

function buildLogsSection(logs) {
  const section = document.createElement("section");
  section.className = "log-block";
  section.innerHTML = "<h4>Recent Logs</h4>";
  const viewer = document.createElement("pre");
  viewer.className = "log-viewer";
  viewer.textContent = logs.length ? logs.join("\n") : "No logs captured from recent failed tasks.";
  section.appendChild(viewer);
  return section;
}

function wireCopyButton(button, text) {
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      const original = button.textContent;
      button.textContent = "Copied!";
      setTimeout(() => {
        button.textContent = original;
      }, 1400);
    } catch (error) {
      button.textContent = "Copy failed";
      setTimeout(() => {
        button.textContent = "Copy";
      }, 1400);
    }
  });
}

function buildIssueCard(issue) {
  const fragment = elements.issueTemplate.content.cloneNode(true);
  fragment.querySelector(".issue-title").textContent = issue.title;
  fragment.querySelector(".issue-code").textContent = issue.code;
  fragment.querySelector(".issue-explanation").textContent = issue.explanation;
  fragment.querySelector(".issue-root-cause").textContent = `Likely root cause: ${issue.root_cause}`;
  fragment.querySelector(".issue-severity-dot").style.background =
    issue.severity === "critical" ? "var(--critical)" : "var(--degraded)";

  const commandCode = fragment.querySelector(".command-code");
  commandCode.textContent = issue.fix_command;
  wireCopyButton(fragment.querySelector(".copy-button"), issue.fix_command);

  if (issue.evidence && issue.evidence.length) {
    const evidenceBlock = fragment.querySelector(".evidence-block");
    const evidenceList = fragment.querySelector(".evidence-list");
    evidenceBlock.classList.remove("hidden");
    issue.evidence.forEach((entry) => {
      const item = document.createElement("li");
      item.textContent = entry;
      evidenceList.appendChild(item);
    });
  }

  if (issue.investigate_command) {
    const investigateRow = fragment.querySelector(".investigate-row");
    investigateRow.classList.remove("hidden");
    fragment.querySelector(".investigate-code").textContent = issue.investigate_command;
  }

  return fragment;
}

async function openServiceDetail(serviceName) {
  state.selectedService = serviceName;
  renderServices();
  elements.detailPanel.setAttribute("aria-hidden", "false");
  elements.detailTitle.textContent = serviceName;
  elements.detailMeta.textContent = "Loading diagnosis and task history...";
  elements.detailBody.innerHTML = '<div class="skeleton-card"></div><div class="skeleton-card"></div>';

  try {
    const [diagnosis, tasks] = await Promise.all([
      request(`/api/services/${encodeURIComponent(serviceName)}/diagnose`),
      request(`/api/services/${encodeURIComponent(serviceName)}/tasks`),
    ]);

    elements.detailTitle.textContent = diagnosis.service.name;
    elements.detailMeta.textContent = `${diagnosis.service.running_replicas}/${diagnosis.service.desired_replicas} replicas running • last update ${formatTime(diagnosis.service.last_update_time)}`;
    elements.detailBody.innerHTML = "";

    if (!diagnosis.issues.length) {
      const panel = document.createElement("div");
      panel.className = "empty-panel";
      panel.textContent = "No rule-based issues detected for this service right now.";
      elements.detailBody.appendChild(panel);
    } else {
      diagnosis.issues.forEach((issue) => {
        elements.detailBody.appendChild(buildIssueCard(issue));
      });
    }

    elements.detailBody.appendChild(buildTasksSection(tasks));
    elements.detailBody.appendChild(buildLogsSection(diagnosis.logs));
  } catch (error) {
    elements.detailMeta.textContent = "Unable to load service diagnosis.";
    elements.detailBody.innerHTML = `<div class="empty-panel">${error.message}</div>`;
  }
}

async function refreshServices(forceScan = false) {
  setRefreshing(forceScan);
  if (!state.services.length) {
    renderSkeletons();
  }

  try {
    clearError();
    const path = forceScan ? "/api/scan" : "/api/services";
    state.services = await request(path, forceScan ? { method: "POST" } : {});
    renderHealthSummary();
    renderServices();
    elements.lastUpdated.textContent = `Last updated ${new Date().toLocaleTimeString()}`;

    if (state.selectedService && state.services.some((service) => service.name === state.selectedService)) {
      openServiceDetail(state.selectedService);
    }
  } catch (error) {
    showError(error.message);
    renderEmptyState(error.message);
  } finally {
    setRefreshing(false);
  }
}

elements.scanButton.addEventListener("click", () => refreshServices(true));
elements.closePanel.addEventListener("click", () => {
  state.selectedService = null;
  renderServices();
  elements.detailPanel.setAttribute("aria-hidden", "true");
  elements.detailTitle.textContent = "Select a service";
  elements.detailMeta.textContent = "";
  elements.detailBody.innerHTML = '<div class="empty-panel"><p>Choose a service card to inspect issues, fix commands, and recent logs.</p></div>';
});

renderSkeletons();
refreshServices(false);
setInterval(() => refreshServices(false), AUTO_REFRESH_MS);
