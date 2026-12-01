/* Boone Control Centre — client.
 *
 * Every control on this page performs a real request. When an endpoint is not
 * configured (for example GitHub Actions without a token) the UI says so
 * instead of faking a result.
 */
"use strict";

const state = {
  token: localStorage.getItem("boone.token") || "",
  upload: null,
  report: null,
  reportId: null,
  projectId: null,
  runs: [],
  settings: {},
};

/* ------------------------------------------------------------------ helpers */

function $(id) { return document.getElementById(id); }

function toast(message, kind) {
  const el = $("toast");
  el.textContent = message;
  el.className = "toast show " + (kind || "");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(function () { el.className = "toast"; }, 4200);
}

function pill(text, kind) {
  const span = document.createElement("span");
  span.className = "pill " + (kind || "");
  span.textContent = text;
  return span;
}

function humanSize(bytes) {
  if (!bytes && bytes !== 0) return "—";
  const units = ["B", "KiB", "MiB", "GiB"];
  let value = Number(bytes), index = 0;
  while (value >= 1024 && index < units.length - 1) { value /= 1024; index++; }
  return (index === 0 ? value : value.toFixed(1)) + " " + units[index];
}

async function api(path, options) {
  const opts = options || {};
  const headers = Object.assign({}, opts.headers || {});
  if (state.token) headers["Authorization"] = "Bearer " + state.token;
  if (opts.body && !(opts.body instanceof Blob) && typeof opts.body !== "string") {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  const response = await fetch(path, Object.assign({}, opts, { headers: headers }));
  let payload = null;
  const type = response.headers.get("content-type") || "";
  if (type.indexOf("application/json") !== -1) {
    payload = await response.json().catch(function () { return null; });
  } else {
    payload = await response.text();
  }
  if (!response.ok) {
    const detail = payload && payload.error ? payload.error : (typeof payload === "string" ? payload.slice(0, 300) : "HTTP " + response.status);
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return payload;
}

function setText(id, value) {
  const el = $(id);
  if (el) el.textContent = value;
}

function fillKv(id, pairs) {
  const el = $(id);
  if (!el) return;
  el.innerHTML = "";
  let shown = 0;
  pairs.forEach(function (pair) {
    if (pair[1] === undefined || pair[1] === null || pair[1] === "" || pair[1] === "—") return;
    const dt = document.createElement("dt");
    dt.textContent = pair[0];
    const dd = document.createElement("dd");
    if (pair[1] instanceof Node) dd.appendChild(pair[1]);
    else dd.textContent = String(pair[1]);
    el.appendChild(dt);
    el.appendChild(dd);
    shown++;
  });
  if (!shown) {
    const dt = document.createElement("dt");
    dt.textContent = "Data";
    const dd = document.createElement("dd");
    dd.textContent = "none recorded";
    el.appendChild(dt);
    el.appendChild(dd);
  }
}

/* -------------------------------------------------------------------- tabs */

document.querySelectorAll(".tab").forEach(function (button) {
  button.addEventListener("click", function () {
    document.querySelectorAll(".tab").forEach(function (other) { other.classList.remove("active"); });
    document.querySelectorAll("section").forEach(function (section) { section.classList.remove("active"); });
    button.classList.add("active");
    $("tab-" + button.dataset.tab).classList.add("active");
  });
});

/* --------------------------------------------------------------- dashboard */

async function loadHealth() {
  try {
    const health = await api("/api/health");
    setText("conn-status", "Connected · " + health.version);
    fillKv("health-kv", [
      ["Status", health.ok ? pill("ok", "ok") : pill("degraded", "warn")],
      ["Version", health.version],
      ["Analyzer", health.analyzer_version || "unknown"],
      ["GitHub", health.github_configured ? pill("configured", "ok") : pill("no token", "warn")],
      ["AI provider", health.ai_provider || "local"],
      ["Time", health.time],
    ]);
  } catch (error) {
    setText("conn-status", "Disconnected");
    fillKv("health-kv", [["Error", error.message]]);
  }
}

async function loadStats() {
  try {
    const stats = await api("/api/stats");
    fillKv("stats-kv", [
      ["Uploads", stats.uploads],
      ["Private bytes", humanSize(stats.bytes_stored)],
      ["Reports", stats.reports],
      ["Max per upload", humanSize(stats.max_bytes_per_upload)],
      ["Lifetime", (stats.ttl_seconds / 3600).toFixed(1) + " h"],
    ]);
  } catch (error) {
    fillKv("stats-kv", [["Error", error.message]]);
  }
}

$("btn-sweep").addEventListener("click", async function () {
  try {
    const result = await api("/api/sweep", { method: "POST" });
    toast("Removed " + result.removed_count + " expired upload(s)", "ok");
    loadStats();
  } catch (error) { toast(error.message, "err"); }
});

/* ------------------------------------------------------------------ upload */

let selectedFile = null;

$("file-input").addEventListener("change", function (event) {
  selectedFile = event.target.files && event.target.files[0] ? event.target.files[0] : null;
  if (!selectedFile) return;
  setText("file-label", selectedFile.name);
  $("btn-upload").disabled = false;
  $("upload-detail").textContent = humanSize(selectedFile.size) + " selected";
});

async function sha256Of(file) {
  // Browser hashing is a courtesy pre-check; the server always verifies too.
  if (!file || file.size > 128 * 1024 * 1024 || !window.crypto || !window.crypto.subtle) return null;
  try {
    const buffer = await file.arrayBuffer();
    const digest = await crypto.subtle.digest("SHA-256", buffer);
    return Array.from(new Uint8Array(digest)).map(function (byte) {
      return byte.toString(16).padStart(2, "0");
    }).join("");
  } catch (error) { return null; }
}

$("btn-upload").addEventListener("click", async function () {
  if (!selectedFile) return;
  const ttlHours = Number($("upload-ttl").value || 24);
  const button = $("btn-upload");
  button.disabled = true;
  $("upload-progress").hidden = false;
  $("upload-progress").value = 0;
  $("upload-detail").textContent = "Hashing…";
  try {
    const digest = await sha256Of(selectedFile);
    $("upload-detail").textContent = digest ? "SHA-256 " + digest.slice(0, 16) + "…" : "Uploading (server will hash)";
    const slot = await api("/api/uploads", {
      method: "POST",
      body: { filename: selectedFile.name, size: selectedFile.size, ttl_hours: ttlHours },
    });
    await new Promise(function (resolve, reject) {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", slot.upload_url);
      if (state.token) xhr.setRequestHeader("Authorization", "Bearer " + state.token);
      if (digest) xhr.setRequestHeader("X-Expected-SHA256", digest);
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = function (event) {
        if (event.lengthComputable) {
          $("upload-progress").value = Math.round((event.loaded / event.total) * 100);
          $("upload-detail").textContent = Math.round((event.loaded / event.total) * 100) + "% · " + humanSize(event.loaded) + " of " + humanSize(event.total);
        }
      };
      xhr.onload = function () {
        if (xhr.status >= 200 && xhr.status < 300) {
          try { resolve(JSON.parse(xhr.responseText)); } catch (e) { resolve({}); }
        } else {
          let message = "upload failed (" + xhr.status + ")";
          try { message = JSON.parse(xhr.responseText).error || message; } catch (e) {}
          reject(new Error(message));
        }
      };
      xhr.onerror = function () { reject(new Error("network error during upload")); };
      xhr.send(selectedFile);
    });
    state.upload = slot.upload_id;
    $("upload-progress").value = 100;
    $("upload-detail").textContent = "Upload complete and verified by the server.";
    fillKv("upload-kv", [
      ["Filename", selectedFile.name],
      ["Size", humanSize(selectedFile.size)],
      ["Upload id", slot.upload_id],
      ["Expires", slot.expires_at],
      ["SHA-256", digest || "verified server-side"],
    ]);
    $("btn-analyze").disabled = false;
    $("btn-run-analysis").disabled = false;
    toast("Uploaded", "ok");
    loadStats();
  } catch (error) {
    $("upload-detail").textContent = error.message;
    toast(error.message, "err");
  } finally {
    button.disabled = false;
  }
});

/* ---------------------------------------------------------------- analysis */

async function runAnalysis() {
  if (!state.upload) { toast("Upload an IPA first", "err"); return; }
  const buttons = [$("btn-analyze"), $("btn-run-analysis")];
  buttons.forEach(function (b) { b.disabled = true; });
  $("analysis-summary").innerHTML = "<p class='hint'>Analyzing…</p>";
  try {
    const result = await api("/api/uploads/" + state.upload + "/analyze", { method: "POST" });
    state.reportId = result.report_id;
    state.report = result.report;
    renderReport(result.report);
    toast("Analysis complete", "ok");
    ["btn-report-json", "btn-report-html", "btn-reconstruct", "btn-ai"].forEach(function (id) { $(id).disabled = false; });
  } catch (error) {
    $("analysis-summary").innerHTML = "<p class='hint'>" + escapeHtml(error.message) + "</p>";
    toast(error.message, "err");
  } finally {
    buttons.forEach(function (b) { b.disabled = false; });
  }
}

$("btn-analyze").addEventListener("click", runAnalysis);
$("btn-run-analysis").addEventListener("click", runAnalysis);

function escapeHtml(value) {
  return String(value === undefined || value === null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function renderReport(report) {
  const app = report.app || {};
  const archive = report.archive || {};

  $("analysis-summary").innerHTML =
    "<dl class='kv'>" +
    "<dt>Bundle</dt><dd>" + escapeHtml(app.bundle_id || "unknown") + "</dd>" +
    "<dt>Version</dt><dd>" + escapeHtml(app.version || "unknown") + " (" + escapeHtml(app.build || "?") + ")</dd>" +
    "<dt>Minimum iOS</dt><dd>" + escapeHtml(app.minimum_version || "unknown") + "</dd>" +
    "<dt>SHA-256</dt><dd><code>" + escapeHtml(report.file ? report.file.sha256 : "") + "</code></dd>" +
    "<dt>Archive</dt><dd>" + escapeHtml(archive.entries) + " entries · " + (archive.safe ? "safe" : "refused") + "</dd>" +
    "<dt>Warnings</dt><dd>" + escapeHtml((report.warnings || []).length) + "</dd>" +
    "</dl>";

  const conclusions = $("conclusion-list");
  conclusions.innerHTML = "";
  (report.conclusions || []).forEach(function (item) {
    const li = document.createElement("li");
    li.innerHTML = "<strong>" + escapeHtml(item.statement) + "</strong> " +
      "<span class='pill " + (item.basis === "observed" ? "ok" : "warn") + "'>" + escapeHtml(item.basis) + "</span>" +
      "<div class='sub'>" + escapeHtml(item.evidence) + "</div>";
    conclusions.appendChild(li);
  });
  if (!conclusions.children.length) conclusions.innerHTML = "<li class='hint'>No conclusions recorded.</li>";

  fillKv("metadata-kv", [
    ["Bundle identifier", app.bundle_id],
    ["Name", app.bundle_name],
    ["Display name", app.display_name],
    ["Version", app.version],
    ["Build", app.build],
    ["Minimum iOS", app.minimum_version],
    ["Executable", app.executable],
    ["Platforms", (app.platforms || []).join(", ")],
    ["URL schemes", (app.url_schemes || []).join(", ")],
    ["Info.plist keys", app.plist_key_count],
  ]);

  const binaries = report.binaries || [];
  const list = $("binary-list");
  list.innerHTML = "";
  binaries.forEach(function (entry) {
    const wrap = document.createElement("div");
    wrap.className = "card";
    const archs = (entry.architectures || []).map(function (arch) {
      return arch.cpu + " · " + arch.bits + "-bit · " + arch.filetype;
    }).join("<br>");
    wrap.innerHTML = "<h2>" + escapeHtml(entry.path) + "</h2>" +
      "<p class='hint'>" + humanSize(entry.size_bytes) + (entry.is_fat ? " · universal" : "") + "</p>" +
      "<div class='sub'>" + archs + "</div>";
    list.appendChild(wrap);
  });
  if (!binaries.length) list.innerHTML = "<p class='hint'>No Mach-O binary was readable.</p>";

  const cpus = {};
  binaries.forEach(function (entry) {
    (entry.cpu_names || []).forEach(function (cpu) { cpus[cpu] = true; });
  });
  fillKv("arch-kv", [["Architectures", Object.keys(cpus).sort().join(", ")]]);

  const profile = report.provisioning || {};
  fillKv("profile-kv", [
    ["Profile name", profile.name],
    ["UUID", profile.uuid],
    ["Team", (profile.team_identifiers || []).join(", ")],
    ["Expires", profile.expiration_date],
    ["Expired", profile.expired === true ? pill("yes", "bad") : (profile.expired === false ? pill("no", "ok") : null)],
    ["Devices", profile.device_count],
    ["get-task-allow", profile.get_task_allow ? "yes" : "no"],
  ]);

  const entitlements = {};
  binaries.forEach(function (entry) {
    (entry.architectures || []).forEach(function (arch) {
      ((arch.entitlements || {}).keys || []).forEach(function (key) { entitlements[key] = true; });
    });
  });
  const keys = Object.keys(entitlements).sort();
  const entitlementList = $("entitlement-list");
  entitlementList.innerHTML = keys.length
    ? keys.map(function (key) { return "<li><code>" + escapeHtml(key) + "</code></li>"; }).join("")
    : "<li class='hint'>No entitlements were readable.</li>";

  const latest = $("latest-report");
  latest.innerHTML = "<dl class='kv'><dt>Bundle</dt><dd>" + escapeHtml(app.bundle_id || "unknown") +
    "</dd><dt>Version</dt><dd>" + escapeHtml(app.version || "unknown") + "</dd></dl>";

  $("ai-provider").textContent = "Provider: " + ((state.settings && state.settings.ai_provider) || "local");
}

$("btn-report-json").addEventListener("click", function () {
  if (!state.reportId) return;
  window.open("/api/reports/" + state.reportId, "_blank");
});
$("btn-report-html").addEventListener("click", function () {
  if (!state.reportId) return;
  window.open("/api/reports/" + state.reportId + "/html", "_blank");
});

/* ----------------------------------------------------------- reconstruction */

$("btn-reconstruct").addEventListener("click", async function () {
  if (!state.reportId) { toast("Run an analysis first", "err"); return; }
  const button = $("btn-reconstruct");
  button.disabled = true;
  $("reconstruct-result").innerHTML = "<p class='hint'>Generating…</p>";
  try {
    const result = await api("/api/reconstruct", { method: "POST", body: { report_id: state.reportId } });
    state.projectId = result.project_id;
    $("reconstruct-result").innerHTML =
      "<dl class='kv'>" +
      "<dt>Module</dt><dd>" + escapeHtml(result.module) + "</dd>" +
      "<dt>Bundle</dt><dd>" + escapeHtml(result.bundle_id) + "</dd>" +
      "<dt>Files</dt><dd>" + escapeHtml((result.files || []).length) + "</dd>" +
      "<dt>Disclaimer</dt><dd>" + escapeHtml(result.disclaimer) + "</dd>" +
      "</dl><button id='btn-download-project'>Download project zip</button>";
    $("btn-download-project").addEventListener("click", function () {
      window.open("/api/projects/" + state.projectId + ".zip", "_blank");
    });
    toast("Project generated", "ok");
  } catch (error) {
    $("reconstruct-result").innerHTML = "<p class='hint'>" + escapeHtml(error.message) + "</p>";
    toast(error.message, "err");
  } finally { button.disabled = false; }
});

$("btn-ai").addEventListener("click", async function () {
  if (!state.reportId) { toast("Run an analysis first", "err"); return; }
  const button = $("btn-ai");
  button.disabled = true;
  $("ai-answer").hidden = false;
  $("ai-answer").textContent = "Thinking…";
  try {
    const result = await api("/api/ai/explain", {
      method: "POST",
      body: { report_id: state.reportId, question: $("ai-question").value },
    });
    $("ai-answer").textContent = result.answer + "\n\n— " + result.provider + (result.model ? " (" + result.model + ")" : "") + "\n" + (result.note || "");
    $("ai-provider").textContent = "Provider: " + result.provider;
  } catch (error) {
    $("ai-answer").textContent = error.message;
    toast(error.message, "err");
  } finally { button.disabled = false; }
});

/* ---------------------------------------------------------------- generator */

$("btn-generate").addEventListener("click", async function () {
  const screens = $("spec-screens").value.split("\n").map(function (line) { return line.trim(); }).filter(Boolean).map(function (line) {
    const parts = line.split(":");
    return { name: (parts[0] || "Screen").trim(), title: (parts[1] || parts[0] || "Screen").trim() };
  });
  const spec = {
    app_name: $("spec-app").value || "GeneratedApp",
    bundle_id: $("spec-bundle").value || "com.example.generated",
    minimum_ios: $("spec-ios").value || "16.0",
    screens: screens,
  };
  const button = $("btn-generate");
  button.disabled = true;
  $("generate-result").innerHTML = "<p class='hint'>Generating…</p>";
  try {
    const result = await api("/api/reconstruct", { method: "POST", body: { spec: spec } });
    state.projectId = result.project_id;
    $("generate-result").innerHTML =
      "<dl class='kv'><dt>Module</dt><dd>" + escapeHtml(result.module) +
      "</dd><dt>Files</dt><dd>" + escapeHtml((result.files || []).length) +
      "</dd></dl><button id='btn-download-spec-project'>Download project zip</button>";
    $("btn-download-spec-project").addEventListener("click", function () {
      window.open("/api/projects/" + state.projectId + ".zip", "_blank");
    });
    toast("Project generated", "ok");
  } catch (error) {
    $("generate-result").innerHTML = "<p class='hint'>" + escapeHtml(error.message) + "</p>";
    toast(error.message, "err");
  } finally { button.disabled = false; }
});

/* ------------------------------------------------------------------- builds */

async function loadRuns() {
  const list = $("runs-list");
  const artifacts = $("artifacts-list");
  list.innerHTML = "<p class='hint'>Loading…</p>";
  try {
    const result = await api("/api/builds");
    state.runs = result.runs || [];
    $("btn-dispatch").disabled = !result.dispatch_available;
    list.innerHTML = "";
    artifacts.innerHTML = "";
    if (!result.github_configured) {
      list.innerHTML = "<p class='hint'>GitHub is not configured on the server. Set <code>GITHUB_TOKEN</code> and <code>GITHUB_REPOSITORY</code> to list or dispatch runs.</p>";
      artifacts.innerHTML = "<p class='hint'>Unavailable without a GitHub token.</p>";
      return;
    }
    if (!state.runs.length) {
      list.innerHTML = "<p class='hint'>No runs returned.</p>";
    }
    state.runs.forEach(function (run) {
      const card = document.createElement("div");
      card.className = "card";
      card.innerHTML = "<h2>" + escapeHtml(run.name || "run") + " #" + escapeHtml(run.run_number) + "</h2>" +
        "<p class='hint'>" + escapeHtml(run.status) + " · " + escapeHtml(run.conclusion || "in progress") + " · " + escapeHtml(run.created_at) + "</p>" +
        "<a href='" + escapeHtml(run.html_url) + "' target='_blank' rel='noreferrer'>Open run</a>";
      list.appendChild(card);
      (run.artifacts || []).forEach(function (artifact) {
        const row = document.createElement("div");
        row.className = "card";
        row.innerHTML = "<h2>" + escapeHtml(artifact.name) + "</h2>" +
          "<p class='hint'>" + humanSize(artifact.size_in_bytes) + " · expires " + escapeHtml(artifact.expires_at) + "</p>" +
          "<a href='" + escapeHtml(artifact.archive_download_url) + "' target='_blank' rel='noreferrer'>Download</a>";
        artifacts.appendChild(row);
      });
    });
    if (!artifacts.children.length) artifacts.innerHTML = "<p class='hint'>No artifacts on the loaded runs.</p>";
  } catch (error) {
    list.innerHTML = "<p class='hint'>" + escapeHtml(error.message) + "</p>";
    artifacts.innerHTML = "<p class='hint'>" + escapeHtml(error.message) + "</p>";
  }
}

$("btn-refresh-runs").addEventListener("click", loadRuns);

$("btn-dispatch").addEventListener("click", async function () {
  const button = $("btn-dispatch");
  button.disabled = true;
  $("dispatch-result").innerHTML = "<p class='hint'>Dispatching…</p>";
  try {
    const result = await api("/api/builds", {
      method: "POST",
      body: { app: $("build-app").value || "boone", lane: $("build-lane").value, build_unsigned: true, build_signed: false },
    });
    $("dispatch-result").innerHTML = "<p class='hint'>Dispatched. " + escapeHtml(result.message || "") + "</p>";
    toast("Build dispatched", "ok");
    setTimeout(loadRuns, 2500);
  } catch (error) {
    $("dispatch-result").innerHTML = "<p class='hint'>" + escapeHtml(error.message) + "</p>";
    toast(error.message, "err");
  } finally { button.disabled = false; }
});

/* ----------------------------------------------------------------- settings */

$("btn-save-token").addEventListener("click", function () {
  state.token = $("api-token").value.trim();
  if (state.token) localStorage.setItem("boone.token", state.token);
  else localStorage.removeItem("boone.token");
  toast("Token saved on this device", "ok");
  loadHealth();
  loadSettings();
});

async function loadSettings() {
  try {
    const settings = await api("/api/settings");
    state.settings = settings;
    fillKv("settings-kv", [
      ["Repository", settings.repository],
      ["GitHub token", settings.github_configured ? pill("configured", "ok") : pill("missing", "warn")],
      ["Upload lifetime", settings.ttl_hours + " h"],
      ["Max upload", humanSize(settings.max_bytes)],
      ["AI provider", settings.ai_provider],
      ["Auth", settings.auth_required ? pill("token required", "ok") : pill("open (local only)", "warn")],
    ]);
    $("setting-provider").value = settings.ai_provider || "local";
    $("setting-model").value = settings.ai_model || "";
    $("setting-host").value = settings.ollama_host || "";
    $("setting-retention").value = settings.ttl_hours || 24;
    $("ai-provider").textContent = "Provider: " + (settings.ai_provider || "local");
  } catch (error) {
    fillKv("settings-kv", [["Error", error.message]]);
  }
}

$("btn-save-settings").addEventListener("click", async function () {
  try {
    await api("/api/settings", {
      method: "POST",
      body: {
        ai_provider: $("setting-provider").value,
        ai_model: $("setting-model").value,
        ollama_host: $("setting-host").value,
        ttl_hours: Number($("setting-retention").value || 24),
      },
    });
    toast("Settings saved", "ok");
    loadSettings();
  } catch (error) { toast(error.message, "err"); }
});

/* --------------------------------------------------------------------- boot */

if (state.token) $("api-token").value = state.token;
loadHealth();
loadStats();
loadSettings();
loadRuns();
setInterval(loadHealth, 30000);
