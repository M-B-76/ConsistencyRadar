// Served by the API at /app: same origin. Served separately (e.g. port 5500): the local API.
const apiBase = window.location.pathname.startsWith("/app") ? "" : "http://127.0.0.1:8000";
let projectId = null;
let allFindings = [];
let allGroups = [];
let currentView = "issues";

const $ = (id) => document.getElementById(id);

async function request(path, options = {}) {
  // credentials: the session cookie when API_TOKEN protects the API.
  const response = await fetch(`${apiBase}${path}`, {credentials: "include", ...options});
  const body = await response.json().catch(() => ({}));
  if (response.status === 401 && body.auth === "token") showAuthForm();
  if (response.status === 401 && body.detail?.auth === "users") showLoginForm();
  if (!response.ok) {
    const detail = body.detail;
    const message = typeof detail === "string" ? detail : detail?.message || "The request failed.";
    const error = new Error(message);
    error.status = response.status;
    error.detail = detail;
    throw error;
  }
  return body;
}

function showMessage(text) {
  $("message").textContent = text;
}

async function refreshDashboard() {
  const documents = await request(`/api/projects/${projectId}/documents`);
  $("sources-list").replaceChildren(...documents.map(renderSource));
  if (!documents.length) $("sources-list").innerHTML = '<p class="empty">No sources uploaded yet.</p>';
  const summary = await request(`/api/projects/${projectId}/findings/summary`);
  $("total").textContent = summary.total;
  $("high").textContent = (summary.by_severity.CRITICAL || 0) + (summary.by_severity.HIGH || 0);
  $("medium").textContent = summary.by_severity.MEDIUM || 0;
  $("needs-review").textContent = summary.by_status.needs_review || 0;
  $("resolved").textContent = summary.by_status.resolved || 0;
  let rules;
  [allFindings, allGroups, rules] = await Promise.all([
    request(`/api/projects/${projectId}/findings`),
    request(`/api/projects/${projectId}/finding-groups`),
    request(`/api/projects/${projectId}/rules`),
  ]);
  renderRules(rules);
  renderFindings();
  renderRunHistory(await request(`/api/projects/${projectId}/analysis-runs?limit=10`));
  renderUnsupported(await request(`/api/projects/${projectId}/unsupported-claims`));
  renderExportLinks();
}

// The API returns UTC timestamps, without a zone when they come from SQLite.
function parseUtc(value) {
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`);
}

function renderRunHistory(runs) {
  $("run-history").hidden = !runs.length;
  $("run-history-list").replaceChildren(...runs.map((run) => {
    const item = document.createElement("li");
    const when = parseUtc(run.created_at);
    const seconds = run.started_at && run.completed_at
      ? ` · ${Math.round((parseUtc(run.completed_at) - parseUtc(run.started_at)) / 1000)} s` : "";
    const outcome = run.status === "failed"
      ? `failed: ${escapeHtml(run.error || "")}`
      : `${run.new_findings} new, ${run.resolved_findings} resolved`;
    item.innerHTML = `<strong>${when.toLocaleString()}</strong> · ${escapeHtml(run.provider)} · ${escapeHtml(run.status)}${seconds} · ${outcome}`;
    return item;
  }));
}

function renderUnsupported(checks) {
  $("unsupported").hidden = !checks.length;
  $("unsupported-list").replaceChildren(...checks.map((check) => {
    const article = document.createElement("article");
    article.className = `finding severity-${check.verdict === "contradicted" ? "high" : "medium"}`;
    const searched = [...new Set(check.searched.map((excerpt) => excerpt.filename))];
    const label = check.verdict === "contradicted" ? "Contradicted by other sources" : "No supporting evidence found";
    article.innerHTML = `
      <h3>${label} · ${Math.round(check.confidence * 100)}% confidence</h3>
      <p class="meta">${escapeHtml(check.status.replace("_", " "))} · searched ${searched.map(escapeHtml).join(", ") || "nothing"} · ${escapeHtml(check.model)}</p>
      <p>${escapeHtml(check.explanation)}</p>
      <div class="evidence">${renderClaim("CLAIM", check.claim)}</div>
      <div class="status-control">
        <label for="check-status-${check.id}">Status</label>
        <select id="check-status-${check.id}">${renderStatusOptions(check.status)}</select>
        <button type="button" class="save-status">Save status</button>
      </div>`;
    article.querySelector(".save-status").addEventListener("click", async () => {
      try {
        await request(`/api/projects/${projectId}/unsupported-claims/${check.id}`, {
          method: "PATCH",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({status: $(`check-status-${check.id}`).value}),
        });
        showMessage("Status updated.");
        await refreshDashboard();
      } catch (error) { showMessage(error.message); }
    });
    return article;
  }));
}

$("search-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const query = $("search-query").value.trim();
  if (!query) return;
  try {
    const results = await request(`/api/projects/${projectId}/search?query=${encodeURIComponent(query)}&limit=5`);
    $("search-results").replaceChildren(...results.map((result) => {
      const item = document.createElement("div");
      item.className = "claim";
      const location = (result.page_number ? ` · page ${result.page_number}` : "")
        + (result.section ? ` · § ${escapeHtml(result.section)}` : "");
      const snippet = result.content.length > 280 ? `${result.content.slice(0, 280)}…` : result.content;
      item.innerHTML = `<small>${escapeHtml(result.filename)}${location} · ${Math.round(result.score * 100)}% match</small>
        <p>${escapeHtml(snippet)}</p>
        <div class="claim-links"><button type="button" class="link-button view-context"
          data-document-id="${escapeHtml(result.document_id)}" data-start="${result.start_offset}"
          data-end="${result.end_offset}" data-label="${escapeHtml(result.filename)}${location}">View in context</button></div>`;
      return item;
    }));
    if (!results.length) $("search-results").innerHTML = '<p class="empty">No matching passages.</p>';
  } catch (error) { showMessage(error.message); }
});

function renderExportLinks() {
  const base = `${apiBase}/api/projects/${projectId}/report`;
  const links = [
    ["HTML report", `${base}?format=html`, "Opens a printable report; use Print → Save as PDF"],
    ["Markdown", `${base}?format=markdown&download=true`, "Download the report as Markdown"],
    ["CSV", `${base}?format=csv&download=true`, "Download one row per finding"],
  ];
  $("export-links").innerHTML = "Export: " + links
    .map(([label, href, title]) => `<a href="${href}" target="_blank" rel="noreferrer" title="${title}">${label}</a>`)
    .join(" · ");
}

const BOUND_LABELS = {min: "at least", max: "at most", exact: "exactly"};

function renderRules(rules) {
  const list = $("rules-list");
  if (!rules.length) {
    list.innerHTML = '<p class="empty">No rules yet. Rules are checked on every analysis run.</p>';
    return;
  }
  list.replaceChildren(...rules.map((rule) => {
    const item = document.createElement("div");
    item.className = `rule${rule.enabled ? "" : " disabled"}`;
    const topic = (rule.key_terms || []).join(" ");
    item.innerHTML = `
      <div>
        <p class="rule-text">${escapeHtml(rule.text)}</p>
        <p class="muted">Checks: ${escapeHtml(topic)} · ${BOUND_LABELS[rule.bound] || ""} ${escapeHtml(rule.value)} · ${escapeHtml(rule.severity)}</p>
      </div>
      <div class="rule-actions">
        <label><input type="checkbox" ${rule.enabled ? "checked" : ""} /> Enabled</label>
        <button type="button" class="link-button">Delete</button>
      </div>`;
    item.querySelector("input").addEventListener("change", (event) => updateRule(rule.id, {enabled: event.target.checked}));
    item.querySelector("button").addEventListener("click", () => deleteRule(rule.id));
    return item;
  }));
}

async function updateRule(ruleId, changes) {
  try {
    await request(`/api/projects/${projectId}/rules/${ruleId}`, {
      method: "PATCH",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(changes),
    });
    showMessage("Rule updated. Run the analysis again to apply it.");
    await refreshDashboard();
  } catch (error) { showMessage(error.message); }
}

async function deleteRule(ruleId) {
  try {
    await request(`/api/projects/${projectId}/rules/${ruleId}`, {method: "DELETE"});
    showMessage("Rule and its findings deleted.");
    await refreshDashboard();
  } catch (error) { showMessage(error.message); }
}

$("rule-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const lines = $("rule-text").value.split("\n").map((line) => line.trim()).filter(Boolean);
  const severity = $("rule-severity").value;
  const rejectedLines = [];
  const reasons = [];
  for (const text of lines) {
    try {
      await request(`/api/projects/${projectId}/rules`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({text, severity}),
      });
    } catch (error) {
      rejectedLines.push(text);
      reasons.push(`"${text}": ${error.message}`);
    }
  }
  // Keep rejected rules in the box so they can be rephrased.
  $("rule-text").value = rejectedLines.join("\n");
  await refreshDashboard();
  const added = lines.length - rejectedLines.length;
  showMessage(rejectedLines.length
    ? `${added} rule(s) added. Not added: ${reasons.join(" ")}`
    : `${added} rule(s) added. Run the analysis to check them.`);
});

function renderFindings() {
  const severity = $("severity-filter").value;
  const status = $("status-filter").value;
  const grouped = currentView === "issues";
  const items = grouped ? allGroups : allFindings;
  const visible = items.filter((item) => {
    const statusMatches = grouped ? !status || (item.status_counts[status] || 0) > 0 : !status || item.status === status;
    return (!severity || item.severity === severity) && statusMatches;
  });
  $("findings").replaceChildren(...visible.map(grouped ? renderGroup : renderFinding));
  const noun = grouped ? "issues" : "findings";
  $("filter-count").textContent = items.length ? `Showing ${visible.length} of ${items.length} ${noun}` : "";
  if (!items.length) {
    $("findings").innerHTML = '<p class="empty">No findings yet. Upload sources and run analysis.</p>';
  } else if (!visible.length) {
    $("findings").innerHTML = `<p class="empty">No ${noun} match the selected filters.</p>`;
  }
}

function renderGroup(group) {
  const article = document.createElement("article");
  article.className = `finding severity-${String(group.severity).toLowerCase()}`;
  const statusText = group.status === "mixed"
    ? Object.entries(group.status_counts).map(([name, count]) => `${count} ${name.replace("_", " ")}`).join(", ")
    : group.status.replace("_", " ");
  const values = group.values.map((value, index) => `
    <li class="${value.includes_rule ? "rule-value" : index === 0 && group.values.length > 1 && value.claim_count > group.values[1].claim_count ? "majority" : ""}">
      <strong>${escapeHtml(value.label)}</strong>${value.includes_rule ? ' <span class="tag">rule</span>' : ""} · ${value.claim_count} claim${value.claim_count === 1 ? "" : "s"}
      <span class="muted">in ${value.filenames.map(escapeHtml).join(", ")}</span>
    </li>`).join("");
  const groupKey = group.id.replace(/[^a-zA-Z0-9-]/g, "");
  article.innerHTML = `
    <h3>${escapeHtml(group.title)} · ${escapeHtml(group.severity)}</h3>
    <p class="meta">${group.finding_count} finding${group.finding_count === 1 ? "" : "s"} across ${group.claim_count} claims · ${escapeHtml(statusText)} · up to ${Math.round(group.max_confidence * 100)}% confidence</p>
    <ul class="value-list">${values}</ul>
    ${group.resolution_note ? `<p class="resolution">${escapeHtml(group.resolution_note)}</p>` : ""}
    <p class="recommendation"><span>Recommendation</span>${escapeHtml(group.recommendation)}</p>
    <div class="status-control">
      <label for="group-status-${groupKey}">Set status for all</label>
      <select id="group-status-${groupKey}">${renderStatusOptions(group.status === "mixed" ? "needs_review" : group.status)}</select>
      <button type="button">Save</button>
      <button type="button" class="link-button">Show findings</button>
    </div>`;
  const [saveButton, showButton] = article.querySelectorAll(".status-control button");
  saveButton.addEventListener("click", () => updateGroupStatus(group.id, $(`group-status-${groupKey}`).value));
  showButton.addEventListener("click", () => {
    const existing = article.querySelector(".group-findings");
    if (existing) { existing.remove(); showButton.textContent = "Show findings"; return; }
    const container = document.createElement("div");
    container.className = "findings group-findings";
    const members = new Set(group.finding_ids);
    container.replaceChildren(...allFindings.filter((finding) => members.has(finding.id)).map(renderFinding));
    article.append(container);
    showButton.textContent = "Hide findings";
  });
  return article;
}

async function updateGroupStatus(groupId, status) {
  try {
    await request(`/api/projects/${projectId}/finding-groups/${encodeURIComponent(groupId)}`, {
      method: "PATCH",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({status}),
    });
    showMessage("Issue status updated for all its findings.");
    await refreshDashboard();
  } catch (error) { showMessage(error.message); }
}

function setView(view) {
  currentView = view;
  $("view-issues").setAttribute("aria-pressed", String(view === "issues"));
  $("view-findings").setAttribute("aria-pressed", String(view === "findings"));
  renderFindings();
}

function renderSource(sourceDocument) {
  const item = document.createElement("div");
  item.className = "source";
  const version = sourceDocument.version > 1 ? ` <span class="tag">v${sourceDocument.version}</span>` : "";
  item.innerHTML = `
    <span class="source-name">${escapeHtml(sourceDocument.filename)}${version}</span>
    <span class="source-meta">${escapeHtml(sourceDocument.source_type)}${sourceDocument.document_date ? ` · updated ${escapeHtml(sourceDocument.document_date)}` : ""} · ${sourceDocument.content.length} characters
      ${sourceDocument.version > 1 ? '<button type="button" class="link-button changes-button">What changed</button>' : ""}
      <button type="button" class="link-button danger delete-source">Delete</button></span>`;
  const button = item.querySelector(".changes-button");
  if (button) button.addEventListener("click", () => toggleChanges(item, sourceDocument.source_id, button));
  const remove = item.querySelector(".delete-source");
  confirmClick(remove, async () => {
    await request(`/api/projects/${projectId}/sources/${sourceDocument.source_id}?all_versions=true`, {method: "DELETE"});
    documentCache.clear();
    showMessage(`${sourceDocument.filename} and its findings were deleted.`);
    await refreshDashboard();
  });
  return item;
}

// Destructive buttons ask for a second click instead of a browser dialog.
function confirmClick(button, action) {
  const label = button.textContent;
  let armed = null;
  button.addEventListener("click", async () => {
    if (!armed) {
      button.textContent = "Click again to delete";
      armed = setTimeout(() => { button.textContent = label; armed = null; }, 4000);
      return;
    }
    clearTimeout(armed);
    armed = null;
    button.disabled = true;
    try { await action(); } catch (error) { showMessage(error.message); }
    finally { button.disabled = false; button.textContent = label; }
  });
}

async function toggleChanges(item, sourceId, button) {
  const existing = item.nextElementSibling;
  if (existing?.classList.contains("changes")) {
    existing.remove();
    button.textContent = "What changed";
    return;
  }
  try {
    const changes = await request(`/api/projects/${projectId}/sources/${sourceId}/changes`);
    const panel = document.createElement("div");
    panel.className = "changes";
    const rows = [
      ...changes.changed.map((c) => `<li><strong>changed</strong> ${escapeHtml(c.before.value)} → ${escapeHtml(c.after.value)}<span class="muted"> · ${escapeHtml(c.after.text)}</span></li>`),
      ...changes.added.map((c) => `<li><strong>added</strong> ${escapeHtml(c.text)}</li>`),
      ...changes.removed.map((c) => `<li><strong>removed</strong> ${escapeHtml(c.text)}</li>`),
    ];
    panel.innerHTML = `<p class="muted">Version ${changes.version} compared with version ${changes.previous_version} · ${changes.unchanged_count} claim(s) unchanged</p>
      <ul>${rows.join("") || "<li>No claim changes.</li>"}</ul>`;
    item.after(panel);
    button.textContent = "Hide changes";
  } catch (error) { showMessage(error.message); }
}

function renderFinding(finding) {
  const article = document.createElement("article");
  article.className = `finding severity-${String(finding.severity).toLowerCase()}`;
  article.innerHTML = `
    <h3>${escapeHtml(finding.finding_type)} · ${escapeHtml(finding.severity)}</h3>
    <p class="meta">${escapeHtml(finding.status)} · ${Math.round(finding.confidence * 100)}% confidence</p>
    <p>${escapeHtml(finding.explanation)}</p>
    ${finding.resolution_note ? `<p class="resolution">${escapeHtml(finding.resolution_note)}</p>` : ""}
    ${finding.outdated && !finding.resolution_note ? '<p class="resolution">One of these claims comes from a replaced source version.</p>' : ""}
    ${finding.recommendation ? `<p class="recommendation"><span>Recommendation</span>${escapeHtml(finding.recommendation)}</p>` : ""}
    <div class="evidence">
      ${renderClaim("CLAIM A", finding.claim_a)}
      ${renderClaim("CLAIM B", finding.claim_b)}
    </div>
    <div class="status-control">
      <label for="status-${finding.id}">Status</label>
      <select id="status-${finding.id}">
        ${renderStatusOptions(finding.status)}
      </select>
      <button type="button" class="save-status" data-finding-id="${finding.id}">Save status</button>
    </div>`;
  article.querySelector(".save-status").addEventListener("click", () => updateFindingStatus(finding.id));
  return article;
}

function renderStatusOptions(current) {
  return ["needs_review", "confirmed", "dismissed", "resolved"]
    .map((status) => `<option value="${status}" ${status === current ? "selected" : ""}>${status.replace("_", " ")}</option>`)
    .join("");
}

async function updateFindingStatus(findingId) {
  const select = $(`status-${findingId}`);
  try {
    await request(`/api/projects/${projectId}/findings/${findingId}`, {
      method: "PATCH",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({status: select.value}),
    });
    showMessage("Finding status updated.");
    await refreshDashboard();
  } catch (error) { showMessage(error.message); }
}

function renderClaim(label, claim) {
  const page = (claim.page_number ? ` · page ${claim.page_number}` : "")
    + (claim.section ? ` · § ${escapeHtml(claim.section)}` : "");
  return `<div class="claim"><small>${label} · ${escapeHtml(claim.category)}${page}</small><p>${escapeHtml(claim.text)}</p>
    <div class="claim-links">
      <button type="button" class="link-button view-context" data-document-id="${escapeHtml(claim.document_id)}"
        data-start="${claim.start_offset}" data-end="${claim.end_offset}" data-label="${escapeHtml(claim.filename)}${page}">View in context</button>
      <a href="${apiBase}${claim.download_url}" target="_blank" rel="noreferrer">Original: ${escapeHtml(claim.filename)}</a>
    </div></div>`;
}

// ---- Evidence viewer: the document text around a claim, with the claim highlighted.
const documentCache = new Map();
const CONTEXT_CHARACTERS = 700;

document.addEventListener("click", async (event) => {
  const button = event.target.closest(".view-context");
  if (!button) return;
  const {documentId, start, end, label} = button.dataset;
  try {
    if (!documentCache.has(documentId)) {
      documentCache.set(documentId, await request(`/api/projects/${projectId}/documents/${documentId}`));
    }
    showEvidence(documentCache.get(documentId), Number(start), Number(end), label, false);
  } catch (error) { showMessage(error.message); }
});

function showEvidence(sourceDocument, start, end, label, full) {
  const text = sourceDocument.content;
  let from = full ? 0 : Math.max(0, start - CONTEXT_CHARACTERS);
  let to = full ? text.length : Math.min(text.length, end + CONTEXT_CHARACTERS);
  // Snap the excerpt to whitespace so it does not start or end mid-word.
  if (from > 0) from = text.indexOf(" ", from) + 1 || from;
  if (to < text.length) to = text.lastIndexOf(" ", to) > end ? text.lastIndexOf(" ", to) : to;
  $("evidence-title").textContent = label;
  $("evidence-text").innerHTML =
    (from > 0 ? "… " : "")
    + escapeHtml(text.slice(from, start))
    + `<mark id="evidence-mark">${escapeHtml(text.slice(start, end))}</mark>`
    + escapeHtml(text.slice(end, to))
    + (to < text.length ? " …" : "");
  $("evidence-meta").textContent = `Characters ${start}–${end} of ${text.length}${sourceDocument.version > 1 ? ` · version ${sourceDocument.version}` : ""}${sourceDocument.superseded ? " · replaced by a newer version" : ""}`;
  const toggle = $("evidence-toggle");
  toggle.textContent = full ? "Show excerpt" : "Show full document";
  toggle.hidden = !full && from === 0 && to === text.length;
  toggle.onclick = () => showEvidence(sourceDocument, start, end, label, !full);
  const dialog = $("evidence-dialog");
  if (!dialog.open) dialog.showModal();
  $("evidence-mark").scrollIntoView({block: "center"});
}

$("evidence-close").addEventListener("click", () => $("evidence-dialog").close());
$("evidence-dialog").addEventListener("click", (event) => {
  if (event.target === $("evidence-dialog")) $("evidence-dialog").close();  // backdrop click
});

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
  }[character]));
}

$("project-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const project = await request("/api/projects", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name: $("project-name").value.trim()}),
    });
    $("project-name").value = "";
    await loadProjectList(project.id);
    await openProject(project);
    showMessage("Project created.");
  } catch (error) { showMessage(error.message); }
});

const LAST_PROJECT_KEY = "consistency-radar:last-project";

async function openProject(project) {
  projectId = project.id;
  $("project-id").textContent = `Project: ${project.name}`;
  $("project-select").value = project.id;
  for (const id of ["workspace", "rules-panel", "metrics", "analysis-panel", "delete-project", "external-llm-setting"]) $(id).hidden = false;
  $("allow-external-llm").checked = Boolean(project.allow_external_llm);
  try { localStorage.setItem(LAST_PROJECT_KEY, project.id); } catch { /* storage unavailable */ }
  await refreshDashboard();
  await refreshMembers();
}

async function loadProjectList(selectedId) {
  const projects = await request("/api/projects");
  const select = $("project-select");
  select.replaceChildren(new Option(projects.length ? "Open a project…" : "No projects yet", ""));
  for (const project of projects) select.append(new Option(project.name, project.id));
  select.value = selectedId || "";
  return projects;
}

confirmClick($("delete-project"), async () => {
  const name = $("project-select").selectedOptions[0]?.textContent || "Project";
  await request(`/api/projects/${projectId}`, {method: "DELETE"});
  projectId = null;
  try { localStorage.removeItem(LAST_PROJECT_KEY); } catch { /* storage unavailable */ }
  for (const id of ["workspace", "rules-panel", "metrics", "analysis-panel", "delete-project", "external-llm-setting", "members-panel"]) $(id).hidden = true;
  $("project-id").textContent = `${name} was deleted.`;
  await loadProjectList();
});

$("allow-external-llm").addEventListener("change", async (event) => {
  const allowed = event.target.checked;
  try {
    await request(`/api/projects/${projectId}`, {
      method: "PATCH",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({allow_external_llm: allowed}),
    });
    showMessage(allowed
      ? "External LLM providers are now allowed for this project: claim text may leave your network."
      : "External LLM providers are disabled for this project.");
  } catch (error) {
    event.target.checked = !allowed;
    showMessage(error.message);
  }
});

$("project-select").addEventListener("change", async (event) => {
  if (!event.target.value) return;
  try {
    await openProject(await request(`/api/projects/${event.target.value}`));
  } catch (error) { showMessage(error.message); }
});

function showAuthForm() {
  $("auth-form").hidden = false;
  $("project-id").textContent = "This server requires an access token.";
  $("auth-token").focus();
}

$("auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await request("/api/session", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({token: $("auth-token").value}),
    });
    $("auth-token").value = "";
    $("auth-form").hidden = true;
    await startDashboard();
  } catch (error) { $("project-id").textContent = error.message; }
});

let currentUser = null;

function showLoginForm() {
  $("login-form").hidden = false;
  $("signed-in").hidden = true;
  $("project-id").textContent = "Sign in to see your projects.";
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const result = await request("/api/auth/login", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({username: $("login-username").value.trim(), password: $("login-password").value}),
    });
    $("login-password").value = "";
    $("login-form").hidden = true;
    showSignedIn(result.user);
    await startDashboard();
  } catch (error) { $("project-id").textContent = error.message; }
});

$("sign-out").addEventListener("click", async () => {
  try { await request("/api/auth/logout", {method: "POST"}); } catch { /* already signed out */ }
  currentUser = null;
  window.location.reload();
});

function showSignedIn(user) {
  currentUser = user;
  $("signed-in-name").textContent = user.username + (user.is_admin ? " (administrator)" : "");
  $("signed-in").hidden = false;
}

async function refreshMembers() {
  if (!currentUser) return;
  let members;
  try { members = await request(`/api/projects/${projectId}/members`); } catch { return; }
  $("members-panel").hidden = false;
  const myRole = currentUser.is_admin ? "owner" : members.find((m) => m.id === currentUser.id)?.role;
  $("member-form").hidden = myRole !== "owner";
  $("members-list").replaceChildren(...members.map((member) => {
    const item = document.createElement("div");
    item.className = "rule";
    item.innerHTML = `<div><p class="rule-text">${escapeHtml(member.username)}</p><p class="muted">${escapeHtml(member.role)}</p></div>
      ${myRole === "owner" ? '<div class="rule-actions"><button type="button" class="link-button danger">Remove</button></div>' : ""}`;
    const remove = item.querySelector("button");
    if (remove) confirmClick(remove, async () => {
      await request(`/api/projects/${projectId}/members/${member.id}`, {method: "DELETE"});
      showMessage(`${member.username} was removed from the project.`);
      await refreshMembers();
    });
    return item;
  }));
}

$("member-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await request(`/api/projects/${projectId}/members`, {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({username: $("member-username").value.trim(), role: $("member-role").value}),
    });
    $("member-username").value = "";
    showMessage("Member saved.");
    await refreshMembers();
  } catch (error) { showMessage(error.message); }
});

async function startDashboard() {
  try {
    const me = await request("/api/auth/me").catch(() => null);
    if (me?.user) showSignedIn(me.user);
    const projects = await loadProjectList();
    // A ?project=<id> link opens that project; otherwise reopen the last one.
    let lastId = new URLSearchParams(window.location.search).get("project");
    if (!lastId) {
      try { lastId = localStorage.getItem(LAST_PROJECT_KEY); } catch { /* storage unavailable */ }
    }
    const last = projects.find((project) => project.id === lastId);
    if (last) await openProject(last);
  } catch (error) {
    if (error.status !== 401) {
      $("project-id").textContent = `API not reachable at ${apiBase || window.location.origin}: ${error.message}`;
    }
  }
}

startDashboard();

$("upload-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = $("source-file").files[0];
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  try {
    const source = await request(`/api/projects/${projectId}/sources`, {method: "POST", body: form});
    $("source-file").value = "";
    await refreshDashboard();
    const stats = source.ingestion;
    const seconds = stats ? Object.values(stats.timings).reduce((sum, ms) => sum + ms, 0) / 1000 : 0;
    const warnings = stats?.warnings?.length ? ` Warning: ${stats.warnings.join(" ")}` : "";
    showMessage(stats
      ? `${file.name} uploaded: ${stats.claim_count} claims in ${stats.chunk_count} chunks (${seconds.toFixed(1)} s).${warnings}`
      : `${file.name} uploaded.`);
  } catch (error) { showMessage(error.message); }
});

$("analyze").addEventListener("click", async () => {
  try {
    $("analyze").disabled = true;
    showMessage("Analyzing sources...");
    const provider = $("analysis-provider").value;
    let runId;
    try {
      const run = await request(
        `/api/projects/${projectId}/analysis-runs?provider=${encodeURIComponent(provider)}`,
        {method: "POST"},
      );
      runId = run.id;
    } catch (error) {
      if (error.status !== 409 || !error.detail?.run_id) throw error;
      // An analysis is already running for this project: follow it instead.
      runId = error.detail.run_id;
      showMessage("An analysis is already running for this project; showing its progress.");
    }
    const run = await waitForAnalysis(runId);
    await refreshDashboard();
    const warnings = [];
    if (run.failed_pair_count) warnings.push(`${run.failed_pair_count} pair(s) got an invalid model answer`);
    if (run.pair_limit_reached) warnings.push("the candidate pair limit was reached (ANALYSIS_MAX_PAIRS)");
    showMessage(`Analysis complete.${warnings.length ? ` Note: ${warnings.join("; ")}.` : ""}`);
  } catch (error) { showMessage(error.message); }
  finally {
    $("analyze").disabled = false;
  }
});

let currentRunId = null;

$("cancel-run").addEventListener("click", async () => {
  if (!currentRunId) return;
  try {
    await request(`/api/projects/${projectId}/analysis-runs/${currentRunId}/cancel`, {method: "POST"});
    $("cancel-run").hidden = true;
    showMessage("Cancelling: the run stops after its current step.");
  } catch (error) { showMessage(error.message); }
});

const PHASE_LABELS = {
  queued: "Queued",
  semantic_extraction: "Extracting statements with the model",
  loading_claims: "Loading claims",
  deterministic: "Comparing values",
  compliance: "Checking compliance rules",
  evidence_check: "Checking claims against evidence",
  retrieval: "Finding similar claims",
  semantic: "Comparing with the model",
  saving_findings: "Saving findings",
  completed: "Completed",
};

async function waitForAnalysis(runId) {
  // The server enforces ANALYSIS_TIMEOUT_SECONDS, so poll until the run ends.
  $("run-progress").hidden = false;
  try {
    for (;;) {
      const run = await request(`/api/projects/${projectId}/analysis-runs/${runId}`);
      renderRunProgress(run);
      if (run.status === "completed") return run;
      if (run.status === "failed") throw new Error(run.error || "Analysis failed.");
      if (run.status === "cancelled") throw new Error(run.error || "The analysis was cancelled.");
      currentRunId = run.id;
      $("cancel-run").hidden = run.cancel_requested;
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  } finally {
    currentRunId = null;
    $("cancel-run").hidden = true;
    setTimeout(() => { $("run-progress").hidden = true; }, 4000);
  }
}

function renderRunProgress(run) {
  const label = PHASE_LABELS[run.phase] || run.phase || run.status;
  const counting = run.progress_total > 0;
  $("run-phase").textContent = counting
    ? `${label}: ${run.progress_current} / ${run.progress_total}`
    : label;
  const bar = $("run-bar");
  bar.max = counting ? run.progress_total : 1;
  bar.value = counting ? run.progress_current : (run.status === "completed" ? 1 : 0);
  const details = [`${run.claim_count} claims`];
  if (run.candidate_pair_count) details.push(`${run.candidate_pair_count} candidate pairs`);
  if (run.compared_pair_count) details.push(`${run.compared_pair_count} compared`);
  if (run.cached_pair_count) details.push(`${run.cached_pair_count} reused`);
  if (run.failed_pair_count) details.push(`${run.failed_pair_count} invalid answers`);
  const mean = run.timings?.llm_request_mean;
  if (mean) details.push(`~${(mean / 1000).toFixed(1)} s per model call`);
  if (mean && run.phase === "semantic" && run.progress_total > run.progress_current) {
    const seconds = ((run.progress_total - run.progress_current) * mean) / 1000;
    details.push(seconds < 90 ? `about ${Math.ceil(seconds)} s left` : `about ${Math.ceil(seconds / 60)} min left`);
  }
  $("run-details").textContent = details.join(" · ");
}

$("view-issues").addEventListener("click", () => setView("issues"));
$("view-findings").addEventListener("click", () => setView("findings"));
$("severity-filter").addEventListener("change", renderFindings);
$("status-filter").addEventListener("change", renderFindings);

window.addEventListener("error", (event) => {
  showMessage(`Frontend error: ${event.message}`);
});
