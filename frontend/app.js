const apiBase = "http://127.0.0.1:8000";
let projectId = null;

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
  const summary = await request(`/api/projects/${projectId}/findings/summary`);
  $("total").textContent = summary.total;
  $("high").textContent = summary.by_severity.HIGH || 0;
  $("needs-review").textContent = summary.by_status.needs_review || 0;
  $("resolved").textContent = summary.by_status.resolved || 0;
  const findings = await request(`/api/projects/${projectId}/findings`);
  $("findings").replaceChildren(...findings.map(renderFinding));
  if (!findings.length) $("findings").innerHTML = '<p class="empty">No findings yet. Upload sources and run analysis.</p>';
}

function renderFinding(finding) {
  const article = document.createElement("article");
  article.className = "finding";
  article.innerHTML = `
    <h3>${escapeHtml(finding.finding_type)} · ${escapeHtml(finding.severity)}</h3>
    <p class="meta">${escapeHtml(finding.status)} · ${Math.round(finding.confidence * 100)}% confidence</p>
    <p>${escapeHtml(finding.explanation)}</p>
    <div class="evidence">
      ${renderClaim("CLAIM A", finding.claim_a)}
      ${renderClaim("CLAIM B", finding.claim_b)}
    </div>`;
  return article;
}

function renderClaim(label, claim) {
  return `<div class="claim"><small>${label} · ${escapeHtml(claim.category)}</small><p>${escapeHtml(claim.text)}</p></div>`;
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
    showMessage(`${file.name} uploaded.`);
  } catch (error) { showMessage(error.message); }
});

$("analyze").addEventListener("click", async () => {
  try {
    $("analyze").disabled = true;
    showMessage("Analyzing sources...");
    await request(`/api/projects/${projectId}/analyze`, {method: "POST"});
    await refreshDashboard();
    showMessage("Analysis complete.");
  } catch (error) { showMessage(error.message); }
  finally { $("analyze").disabled = false; }
});
