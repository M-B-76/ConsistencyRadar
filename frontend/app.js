const apiBase = "http://127.0.0.1:8000";
let projectId = null;
let allFindings = [];

const $ = (id) => document.getElementById(id);

async function request(path, options = {}) {
  const response = await fetch(`${apiBase}${path}`, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "The request failed.");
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
  allFindings = await request(`/api/projects/${projectId}/findings`);
  renderFindings();
}

function renderFindings() {
  const severity = $("severity-filter").value;
  const status = $("status-filter").value;
  const visible = allFindings.filter(
    (finding) => (!severity || finding.severity === severity) && (!status || finding.status === status),
  );
  $("findings").replaceChildren(...visible.map(renderFinding));
  $("filter-count").textContent = allFindings.length ? `Showing ${visible.length} of ${allFindings.length}` : "";
  if (!allFindings.length) {
    $("findings").innerHTML = '<p class="empty">No findings yet. Upload sources and run analysis.</p>';
  } else if (!visible.length) {
    $("findings").innerHTML = '<p class="empty">No findings match the selected filters.</p>';
  }
}

function renderSource(sourceDocument) {
  const item = document.createElement("div");
  item.className = "source";
  item.innerHTML = `
    <span class="source-name">${escapeHtml(sourceDocument.filename)}</span>
    <span class="source-meta">${escapeHtml(sourceDocument.source_type)} · ${sourceDocument.content.length} characters</span>`;
  return item;
}

function renderFinding(finding) {
  const article = document.createElement("article");
  article.className = `finding severity-${String(finding.severity).toLowerCase()}`;
  article.innerHTML = `
    <h3>${escapeHtml(finding.finding_type)} · ${escapeHtml(finding.severity)}</h3>
    <p class="meta">${escapeHtml(finding.status)} · ${Math.round(finding.confidence * 100)}% confidence</p>
    <p>${escapeHtml(finding.explanation)}</p>
    <div class="evidence">
      ${renderClaim("CLAIM A", finding.claim_a)}
      ${renderClaim("CLAIM B", finding.claim_b)}
    </div>
    <div class="status-control">
      <label for="status-${finding.id}">Status</label>
      <select id="status-${finding.id}">
        ${renderStatusOptions(finding.status)}
      </select>
      <button type="button" data-finding-id="${finding.id}">Save status</button>
    </div>`;
  article.querySelector("button").addEventListener("click", () => updateFindingStatus(finding.id));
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
  const page = claim.page_number ? ` · page ${claim.page_number}` : "";
  return `<div class="claim"><small>${label} · ${escapeHtml(claim.category)}${page}</small><p>${escapeHtml(claim.text)}</p><a href="${apiBase}${claim.download_url}" target="_blank" rel="noreferrer">Open original: ${escapeHtml(claim.filename)}</a></div>`;
}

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
    projectId = project.id;
    $("project-id").textContent = `Project: ${project.name}`;
    $("workspace").hidden = false;
    $("metrics").hidden = false;
    $("analysis-panel").hidden = false;
    showMessage("Project created.");
    await refreshDashboard();
  } catch (error) { showMessage(error.message); }
});

$("upload-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = $("source-file").files[0];
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  try {
    await request(`/api/projects/${projectId}/sources`, {method: "POST", body: form});
    $("source-file").value = "";
    await refreshDashboard();
    showMessage(`${file.name} uploaded.`);
  } catch (error) { showMessage(error.message); }
});

$("analyze").addEventListener("click", async () => {
  try {
    $("analyze").disabled = true;
    showMessage("Analyzing sources...");
    const provider = $("analysis-provider").value;
    const run = await request(
      `/api/projects/${projectId}/analysis-runs?provider=${encodeURIComponent(provider)}`,
      {method: "POST"},
    );
    await waitForAnalysis(run.id);
    await refreshDashboard();
    showMessage("Analysis complete.");
  } catch (error) { showMessage(error.message); }
  finally { $("analyze").disabled = false; }
});

async function waitForAnalysis(runId) {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    const run = await request(`/api/projects/${projectId}/analysis-runs/${runId}`);
    if (run.status === "completed") return run;
    if (run.status === "failed") throw new Error(run.error || "Analysis failed.");
    showMessage(`Analysis ${run.status}...`);
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw new Error("Analysis timed out after two minutes.");
}

$("severity-filter").addEventListener("change", renderFindings);
$("status-filter").addEventListener("change", renderFindings);

window.addEventListener("error", (event) => {
  showMessage(`Frontend error: ${event.message}`);
});
