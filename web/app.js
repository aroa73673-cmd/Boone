/* Boone Control Centre — mobile-first client with chunked resumable upload,
 * package inspection, project workspace, AI proposals, and real build tracking.
 */
"use strict";

const state = {
  token: localStorage.getItem("boone.token") || "",
  upload: null,
  report: null,
  reportId: null,
  projectId: null,
  activeWorkspaceId: null,
  activeWorkspace: null,
  runs: [],
  jobs: [],
  settings: {},
  maxBytes: 2 * 1024 * 1024 * 1024,
  chunkSize: 8 * 1024 * 1024,
  uploadPaused: false,
  currentUploadId: null,
};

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

function escapeHtml(value) {
  return String(value === undefined || value === null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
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

function switchTab(tabName) {
  document.querySelectorAll(".tab").forEach(function (other) {
    other.classList.toggle("active", other.dataset.tab === tabName);
  });
  document.querySelectorAll("section").forEach(function (section) {
    section.classList.toggle("active", section.id === "tab-" + tabName);
  });
}

document.querySelectorAll(".tab").forEach(function (button) {
  button.addEventListener("click", function () { switchTab(button.dataset.tab); });
});

/* --------------------------------------------------------------- dashboard */

async function loadHealth() {
  try {
    const health = await api("/api/health");
    if (health.max_bytes) state.maxBytes = health.max_bytes;
    if (health.default_chunk_size) state.chunkSize = health.default_chunk_size;
    setText("file-limit-hint", "Tap to pick a file (max " + humanSize(state.maxBytes) + ", chunked & resumable)");
    setText("conn-status", "Connected · " + health.version);
    fillKv("health-kv", [
      ["Status", health.ok ? pill("ok", "ok") : pill("degraded", "warn")],
      ["Version", health.version],
      ["Analyzer", health.analyzer_version || "unknown"],
      ["GitHub", health.github_configured ? pill("configured", "ok") : pill("no token", "warn")],
      ["AI provider", health.ai_provider || "local"],
      ["Max upload", humanSize(health.max_bytes)],
      ["Free disk", humanSize(health.disk_free_bytes)],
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
      ["Incomplete", stats.incomplete_uploads || 0],
      ["Private bytes", humanSize(stats.bytes_stored)],
      ["Free disk", humanSize(stats.disk_free_bytes)],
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
    loadUploads();
  } catch (error) { toast(error.message, "err"); }
});

/* ----------------------------------------------------- chunked file upload */

let selectedFile = null;

$("file-input").addEventListener("change", function (event) {
  selectedFile = event.target.files && event.target.files[0] ? event.target.files[0] : null;
  if (!selectedFile) return;
  state.currentUploadId = null;
  state.uploadPaused = false;
  setText("file-label", selectedFile.name);
  $("btn-upload").disabled = false;
  $("upload-detail").textContent = humanSize(selectedFile.size) + " selected";
});

async function sha256Blob(blob) {
  if (!window.crypto || !window.crypto.subtle) return null;
  try {
    const buf = await blob.arrayBuffer();
    const digest = await crypto.subtle.digest("SHA-256", buf);
    return Array.from(new Uint8Array(digest)).map(function (b) {
      return b.toString(16).padStart(2, "0");
    }).join("");
  } catch (e) { return null; }
}

async function uploadChunkWithRetry(url, chunkBlob, chunkSha, onProgress) {
  const maxAttempts = 4;
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      return await new Promise(function (resolve, reject) {
        const xhr = new XMLHttpRequest();
        xhr.open("PUT", url);
        if (state.token) xhr.setRequestHeader("Authorization", "Bearer " + state.token);
        if (chunkSha) xhr.setRequestHeader("X-Chunk-SHA256", chunkSha);
        xhr.setRequestHeader("Content-Type", "application/octet-stream");
        xhr.upload.onprogress = function (ev) {
          if (ev.lengthComputable && onProgress) onProgress(ev.loaded);
        };
        xhr.onload = function () {
          if (xhr.status >= 200 && xhr.status < 300) {
            try { resolve(JSON.parse(xhr.responseText)); } catch (e) { resolve({}); }
          } else {
            let msg = "HTTP " + xhr.status;
            try { msg = JSON.parse(xhr.responseText).error || msg; } catch (e) {}
            const err = new Error(msg);
            err.status = xhr.status;
            reject(err);
          }
        };
        xhr.onerror = function () { reject(new Error("network error")); };
        xhr.send(chunkBlob);
      });
    } catch (err) {
      if (attempt === maxAttempts || (err.status && err.status >= 400 && err.status < 500 && err.status !== 408 && err.status !== 429)) {
        throw err;
      }
      await new Promise(function (r) { setTimeout(r, 800 * attempt); });
    }
  }
}

$("btn-pause-upload").addEventListener("click", function () {
  state.uploadPaused = true;
  $("btn-pause-upload").disabled = true;
  $("upload-detail").textContent = "Paused. Tap Start / Resume Upload to continue from received chunks.";
});

$("btn-upload").addEventListener("click", async function () {
  if (!selectedFile) return;
  const ttlHours = Number($("upload-ttl").value || 24);
  const button = $("btn-upload");
  button.disabled = true;
  $("btn-pause-upload").disabled = false;
  state.uploadPaused = false;
  $("upload-progress").hidden = false;

  try {
    const chunkSize = Math.min(state.chunkSize || 8 * 1024 * 1024, Math.max(256 * 1024, state.chunkSize));
    let slot;
    let receivedSet = new Set();

    if (state.currentUploadId) {
      slot = await api("/api/uploads/" + state.currentUploadId);
      (slot.received_chunks || []).forEach(function (i) { receivedSet.add(i); });
    } else {
      $("upload-detail").textContent = "Creating upload slot…";
      slot = await api("/api/uploads", {
        method: "POST",
        body: {
          filename: selectedFile.name,
          size: selectedFile.size,
          ttl_hours: ttlHours,
          chunk_size: chunkSize,
        },
      });
      state.currentUploadId = slot.upload_id;
    }

    const totalChunks = slot.total_chunks || Math.ceil(selectedFile.size / chunkSize);
    const activeChunkSize = slot.chunk_size || chunkSize;
    let completedBytes = 0;
    receivedSet.forEach(function (idx) {
      const start = idx * activeChunkSize;
      const end = Math.min(selectedFile.size, start + activeChunkSize);
      completedBytes += (end - start);
    });

    for (let index = 0; index < totalChunks; index++) {
      if (state.uploadPaused) {
        button.disabled = false;
        return;
      }
      if (receivedSet.has(index)) continue;
      const start = index * activeChunkSize;
      const end = Math.min(selectedFile.size, start + activeChunkSize);
      const blob = selectedFile.slice(start, end);
      const chunkSha = await sha256Blob(blob);
      await uploadChunkWithRetry(
        "/api/uploads/" + slot.upload_id + "/chunks/" + index,
        blob,
        chunkSha,
        function (loadedInChunk) {
          const current = completedBytes + loadedInChunk;
          const pct = Math.min(99, Math.round((current / selectedFile.size) * 100));
          $("upload-progress").value = pct;
          $("upload-detail").textContent = pct + "% · " + humanSize(current) + " of " + humanSize(selectedFile.size) + " (chunk " + (index + 1) + "/" + totalChunks + ")";
        }
      );
      completedBytes += blob.size;
    }

    $("upload-detail").textContent = "Finalising and verifying SHA-256 on server…";
    const finalized = await api("/api/uploads/" + slot.upload_id + "/finalize", {
      method: "POST",
      body: {},
    });

    state.upload = finalized.upload_id;
    state.currentUploadId = null;
    $("upload-progress").value = 100;
    $("upload-detail").textContent = "Upload complete and SHA-256 verified by server.";
    fillKv("upload-kv", [
      ["Filename", finalized.filename],
      ["Size", humanSize(finalized.size_bytes)],
      ["Upload id", finalized.upload_id],
      ["Expires", finalized.expires_at],
      ["SHA-256", finalized.sha256],
    ]);
    $("btn-analyze").disabled = false;
    $("btn-run-analysis").disabled = false;
    $("btn-import-workspace").disabled = false;
    toast("Upload verified", "ok");
    loadStats();
    loadUploads();
  } catch (error) {
    $("upload-detail").textContent = "Error: " + error.message + " (you can resume)";
    toast(error.message, "err");
  } finally {
    button.disabled = false;
    $("btn-pause-upload").disabled = true;
  }
});

async function loadUploads() {
  try {
    const res = await api("/api/uploads");
    const list = $("uploads-list");
    const items = res.uploads || [];
    if (!items.length) {
      list.innerHTML = "<p class='hint'>No active uploads.</p>";
      return;
    }
    list.innerHTML = "";
    items.forEach(function (u) {
      const card = document.createElement("div");
      card.className = "card";
      const pct = u.declared_size ? Math.round((u.received_bytes / u.declared_size) * 100) : (u.verified ? 100 : 0);
      card.innerHTML = "<h2>" + escapeHtml(u.filename) + "</h2>" +
        "<p class='hint'>" + escapeHtml(u.state) + " · " + pct + "% · " + humanSize(u.received_bytes) +
        (u.sha256 ? " · sha256:" + escapeHtml(u.sha256.slice(0, 12)) + "…" : "") + "</p>";
      const row = document.createElement("div");
      row.className = "row";
      if (u.state === "complete") {
        const useBtn = document.createElement("button");
        useBtn.textContent = "Inspect";
        useBtn.addEventListener("click", function () {
          state.upload = u.upload_id;
          $("btn-analyze").disabled = false;
          $("btn-run-analysis").disabled = false;
          $("btn-import-workspace").disabled = false;
          runAnalysis();
          switchTab("analyzer");
        });
        row.appendChild(useBtn);
      }
      const delBtn = document.createElement("button");
      delBtn.className = "secondary";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async function () {
        await api("/api/uploads/" + u.upload_id, { method: "DELETE" });
        loadUploads();
        loadStats();
      });
      row.appendChild(delBtn);
      card.appendChild(row);
      list.appendChild(card);
    });
  } catch (e) {}
}
$("btn-refresh-uploads").addEventListener("click", loadUploads);

/* ---------------------------------------------------------------- analysis */

async function runAnalysis() {
  if (!state.upload) { toast("Upload an IPA or ZIP first", "err"); return; }
  const buttons = [$("btn-analyze"), $("btn-run-analysis")];
  buttons.forEach(function (b) { b.disabled = true; });
  $("analysis-summary").innerHTML = "<p class='hint'>Inspecting…</p>";
  try {
    const result = await api("/api/uploads/" + state.upload + "/analyze", { method: "POST" });
    state.reportId = result.report_id;
    state.report = result.report;
    renderReport(result.report);
    toast("Inspection complete", "ok");
    ["btn-report-json", "btn-report-html", "btn-ai", "btn-import-workspace"].forEach(function (id) {
      if ($(id)) $(id).disabled = false;
    });
  } catch (error) {
    $("analysis-summary").innerHTML = "<p class='hint'>" + escapeHtml(error.message) + "</p>";
    toast(error.message, "err");
  } finally {
    buttons.forEach(function (b) { b.disabled = false; });
  }
}

$("btn-analyze").addEventListener("click", runAnalysis);
$("btn-run-analysis").addEventListener("click", runAnalysis);

function renderReport(report) {
  const app = report.app || {};
  const archive = report.archive || {};
  const caps = report.capabilities || {};

  $("analysis-summary").innerHTML =
    "<dl class='kv'>" +
    "<dt>Package kind</dt><dd>" + escapeHtml(report.package_kind || "unknown") + "</dd>" +
    "<dt>Source available</dt><dd>" + (caps.source_available ? "yes" : "no") + "</dd>" +
    "<dt>Rebuildable</dt><dd>" + (caps.rebuildable ? "yes (Xcode)" : "no") + "</dd>" +
    "<dt>Bundle</dt><dd>" + escapeHtml(app.bundle_id || "unknown") + "</dd>" +
    "<dt>Version</dt><dd>" + escapeHtml(app.version || "unknown") + " (" + escapeHtml(app.build || "?") + ")</dd>" +
    "<dt>Minimum iOS</dt><dd>" + escapeHtml(app.minimum_version || "unknown") + "</dd>" +
    "<dt>SHA-256</dt><dd><code>" + escapeHtml(report.file ? report.file.sha256 : "") + "</code></dd>" +
    "<dt>Archive</dt><dd>" + escapeHtml(archive.entries) + " entries · " + (archive.safe ? "safe" : "refused") + "</dd>" +
    "</dl>" +
    ((caps.limitations || []).length ? "<p class='hint'>" + escapeHtml(caps.limitations.join(" ")) + "</p>" : "");

  const conclusions = $("conclusion-list");
  conclusions.innerHTML = "";
  (report.conclusions || []).forEach(function (item) {
    const li = document.createElement("li");
    li.innerHTML = "<strong>" + escapeHtml(item.statement) + "</strong> " +
      "<span class='pill " + (item.basis === "observed" ? "ok" : "warn") + "'>" + escapeHtml(item.basis) + "</span>" +
      "<div class='sub'>" + escapeHtml(item.evidence) + "</div>";
    conclusions.appendChild(li);
  });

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
  if (!binaries.length) list.innerHTML = "<p class='hint'>No Mach-O binary (source project or unreadable).</p>";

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
  ]);

  const entitlements = {};
  binaries.forEach(function (entry) {
    (entry.architectures || []).forEach(function (arch) {
      ((arch.entitlements || {}).keys || []).forEach(function (key) { entitlements[key] = true; });
    });
  });
  const keys = Object.keys(entitlements).sort();
  $("entitlement-list").innerHTML = keys.length
    ? keys.map(function (key) { return "<li><code>" + escapeHtml(key) + "</code></li>"; }).join("")
    : "<li class='hint'>No entitlements were readable.</li>";

  $("latest-report").innerHTML = "<dl class='kv'><dt>Kind</dt><dd>" + escapeHtml(report.package_kind) +
    "</dd><dt>Bundle</dt><dd>" + escapeHtml(app.bundle_id || "unknown") + "</dd></dl>";
}

$("btn-report-json").addEventListener("click", function () {
  if (state.reportId) window.open("/api/reports/" + state.reportId, "_blank");
});
$("btn-report-html").addEventListener("click", function () {
  if (state.reportId) window.open("/api/reports/" + state.reportId + "/html", "_blank");
});

/* ----------------------------------------------------------------- signing */

async function loadSigning() {
  try {
    const s = await api("/api/signing");
    const pairs = [
      ["Signed export ready", s.signed_ready ? pill("ready", "ok") : pill("secrets missing", "warn")],
      ["Unsigned export", pill("available", "ok")],
      ["Missing secrets", (s.missing_secrets || []).join(", ") || "none"],
      ["Note", s.note],
    ];
    fillKv("signing-kv", pairs);
  } catch (e) {
    fillKv("signing-kv", [["Error", e.message]]);
  }
}
$("btn-refresh-signing").addEventListener("click", loadSigning);

/* ---------------------------------------------------------------- workspace */

$("btn-import-workspace").addEventListener("click", async function () {
  if (!state.upload) return;
  try {
    const proj = await api("/api/workspace/projects/import", {
      method: "POST",
      body: { upload_id: state.upload },
    });
    toast("Opened in workspace", "ok");
    await loadWorkspaceProjects();
    await openWorkspaceProject(proj.project_id);
    switchTab("workspace");
  } catch (err) { toast(err.message, "err"); }
});

async function loadWorkspaceProjects() {
  try {
    const res = await api("/api/workspace/projects");
    const list = $("ws-projects-list");
    const items = res.projects || [];
    if (!items.length) {
      list.innerHTML = "<p class='hint'>No workspace projects yet. Upload a project ZIP or generate one.</p>";
      return;
    }
    list.innerHTML = "";
    items.forEach(function (p) {
      const card = document.createElement("div");
      card.className = "card";
      card.innerHTML = "<h2>" + escapeHtml(p.name) + "</h2><p class='hint'>" +
        escapeHtml(p.package_kind) + " · " + escapeHtml(p.bundle_id || "no bundle id") + "</p>";
      const btn = document.createElement("button");
      btn.className = "secondary";
      btn.textContent = "Edit / Build";
      btn.addEventListener("click", function () { openWorkspaceProject(p.project_id); });
      card.appendChild(btn);
      list.appendChild(card);
    });
  } catch (e) {}
}
$("btn-refresh-ws").addEventListener("click", loadWorkspaceProjects);

async function openWorkspaceProject(projectId) {
  const proj = await api("/api/workspace/projects/" + projectId);
  state.activeWorkspaceId = projectId;
  state.activeWorkspace = proj;
  $("ws-editor-card").hidden = false;
  $("btn-ai-propose").disabled = false;
  setText("ws-active-title", proj.name);
  fillKv("ws-meta-kv", [
    ["Kind", proj.package_kind],
    ["Project", proj.project_path || proj.workspace_path || "—"],
    ["Scheme", proj.scheme || "auto"],
    ["Rebuildable", (proj.capabilities || {}).rebuildable ? "yes" : "no"],
  ]);
  $("ws-display-name").value = proj.display_name || "";
  $("ws-bundle-id").value = proj.bundle_id || "";
  $("ws-version").value = proj.version || "";
  $("ws-build-number").value = proj.build_number || "";
  $("ws-min-ios").value = proj.min_ios || "";

  const snaps = proj.snapshots || [];
  const snapDiv = $("ws-snapshots-list");
  snapDiv.innerHTML = snaps.length ? "<p class='hint'>Snapshots (" + snaps.length + "): " +
    snaps.map(function (s) { return escapeHtml(s.snapshot_id + " (" + s.label + ")"); }).join(", ") + "</p>" : "";

  if ((proj.capabilities || {}).source_available) {
    $("ws-files-card").hidden = false;
    const filesRes = await api("/api/workspace/projects/" + projectId + "/files");
    const sel = $("ws-file-select");
    sel.innerHTML = "";
    (filesRes.files || []).filter(function (f) { return f.editable; }).forEach(function (f) {
      const opt = document.createElement("option");
      opt.value = f.path;
      opt.textContent = f.path + " (" + humanSize(f.size_bytes) + ")";
      sel.appendChild(opt);
    });
    if (sel.value) await loadWorkspaceFile(sel.value);
  } else {
    $("ws-files-card").hidden = true;
  }
}

async function loadWorkspaceFile(relPath) {
  if (!state.activeWorkspaceId || !relPath) return;
  const f = await api("/api/workspace/projects/" + state.activeWorkspaceId + "/file?path=" + encodeURIComponent(relPath));
  $("ws-file-content").value = f.content || "";
}
$("ws-file-select").addEventListener("change", function (e) { loadWorkspaceFile(e.target.value); });

$("btn-ws-save-config").addEventListener("click", async function () {
  if (!state.activeWorkspaceId) return;
  try {
    await api("/api/workspace/projects/" + state.activeWorkspaceId + "/config", {
      method: "POST",
      body: {
        display_name: $("ws-display-name").value,
        bundle_id: $("ws-bundle-id").value,
        version: $("ws-version").value,
        build_number: $("ws-build-number").value,
        min_ios: $("ws-min-ios").value,
      },
    });
    toast("Config saved (snapshot created)", "ok");
    openWorkspaceProject(state.activeWorkspaceId);
  } catch (e) { toast(e.message, "err"); }
});

$("btn-ws-snapshot").addEventListener("click", async function () {
  if (!state.activeWorkspaceId) return;
  try {
    const snap = await api("/api/workspace/projects/" + state.activeWorkspaceId + "/snapshots", {
      method: "POST",
      body: { label: "manual" },
    });
    toast("Created " + snap.snapshot_id, "ok");
    openWorkspaceProject(state.activeWorkspaceId);
  } catch (e) { toast(e.message, "err"); }
});

$("btn-ws-save-file").addEventListener("click", async function () {
  if (!state.activeWorkspaceId) return;
  try {
    await api("/api/workspace/projects/" + state.activeWorkspaceId + "/file", {
      method: "PUT",
      body: { path: $("ws-file-select").value, content: $("ws-file-content").value, reason: "Edited in UI" },
    });
    toast("File saved (snapshot created)", "ok");
    openWorkspaceProject(state.activeWorkspaceId);
  } catch (e) { toast(e.message, "err"); }
});

/* ----------------------------------------------------------------------- AI */

$("btn-ai-propose").addEventListener("click", async function () {
  if (!state.activeWorkspaceId) return;
  try {
    const prop = await api("/api/ai/propose", {
      method: "POST",
      body: { project_id: state.activeWorkspaceId, goal: $("ai-question").value },
    });
    const box = $("ai-proposal-box");
    box.innerHTML = "<p class='hint'>" + escapeHtml(prop.summary) + "</p>";
    (prop.edits || []).forEach(function (ed) {
      const pre = document.createElement("pre");
      pre.textContent = (ed.path || "config") + " — " + ed.reason + "\n" + (ed.diff_preview || "");
      box.appendChild(pre);
    });
    if ((prop.edits || []).length) {
      const applyBtn = document.createElement("button");
      applyBtn.textContent = "Approve & Apply " + prop.edits.length + " Edit(s)";
      applyBtn.addEventListener("click", async function () {
        const applied = await api("/api/ai/apply", {
          method: "POST",
          body: { project_id: state.activeWorkspaceId, proposal_id: prop.proposal_id, approved: true },
        });
        toast(applied.summary, "ok");
        openWorkspaceProject(state.activeWorkspaceId);
      });
      box.appendChild(applyBtn);
    }
  } catch (e) { toast(e.message, "err"); }
});

$("btn-ai").addEventListener("click", async function () {
  if (!state.reportId) { toast("Run an inspection first", "err"); return; }
  $("ai-answer").hidden = false;
  $("ai-answer").textContent = "Thinking…";
  try {
    const result = await api("/api/ai/explain", {
      method: "POST",
      body: { report_id: state.reportId, question: $("ai-question").value },
    });
    $("ai-answer").textContent = result.answer + "\n\n— " + result.provider + "\n" + (result.note || "");
  } catch (error) { $("ai-answer").textContent = error.message; }
});

/* ---------------------------------------------------------------- generator */

function readGeneratorSpec() {
  const screens = $("spec-screens").value.split("\n").map(function (l) { return l.trim(); }).filter(Boolean).map(function (l) {
    const parts = l.split(":");
    return { name: (parts[0] || "Screen").trim(), title: (parts[1] || parts[0] || "Screen").trim() };
  });
  return {
    app_name: $("spec-app").value || "GeneratedApp",
    bundle_id: $("spec-bundle").value || "com.example.generated",
    minimum_ios: $("spec-ios").value || "17.0",
    screens: screens,
  };
}

$("btn-generate").addEventListener("click", async function () {
  try {
    const result = await api("/api/reconstruct", { method: "POST", body: { spec: readGeneratorSpec() } });
    state.projectId = result.project_id;
    $("generate-result").innerHTML = "<button id='btn-download-spec-project'>Download project zip</button>";
    $("btn-download-spec-project").addEventListener("click", function () {
      window.open("/api/projects/" + state.projectId + ".zip", "_blank");
    });
    toast("Project generated", "ok");
  } catch (error) { toast(error.message, "err"); }
});

$("btn-generate-ws").addEventListener("click", async function () {
  try {
    const proj = await api("/api/workspace/projects", { method: "POST", body: { spec: readGeneratorSpec() } });
    toast("Generated in workspace", "ok");
    await loadWorkspaceProjects();
    await openWorkspaceProject(proj.project_id);
    switchTab("workspace");
  } catch (error) { toast(error.message, "err"); }
});

/* ------------------------------------------------------------------- builds */

let activeBuildForLog = null;

async function loadRuns() {
  const list = $("runs-list");
  const artifacts = $("artifacts-list");
  list.innerHTML = "<p class='hint'>Loading…</p>";
  try {
    const result = await api("/api/builds");
    state.runs = result.runs || [];
    state.jobs = result.jobs || [];
    list.innerHTML = "";
    artifacts.innerHTML = "";

    state.jobs.forEach(function (job) {
      const card = document.createElement("div");
      card.className = "card";
      card.innerHTML = "<h2>" + escapeHtml(job.app_name) + " · " + escapeHtml(job.status) + "</h2>" +
        "<p class='hint'>" + escapeHtml(job.backend) + " · Xcode " + escapeHtml(job.xcode_version || "26") +
        (job.failure_reason ? " · " + escapeHtml(job.failure_reason) : "") + "</p>";
      const row = document.createElement("div");
      row.className = "row";
      const logBtn = document.createElement("button");
      logBtn.className = "secondary";
      logBtn.textContent = "Logs & Refresh";
      logBtn.addEventListener("click", async function () {
        await api("/api/builds/" + job.build_id + "?refresh=1");
        const lg = await api("/api/builds/" + job.build_id + "/logs");
        activeBuildForLog = job.build_id;
        $("build-log-card").hidden = false;
        $("build-log-pre").textContent = lg.logs || "(no logs yet)";
        loadRuns();
      });
      row.appendChild(logBtn);
      if (job.status === "queued" || job.status === "running") {
        const cancelBtn = document.createElement("button");
        cancelBtn.className = "secondary";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", async function () {
          await api("/api/builds/" + job.build_id + "/cancel", { method: "POST", body: {} });
          loadRuns();
        });
        row.appendChild(cancelBtn);
      }
      card.appendChild(row);
      list.appendChild(card);

      (job.artifacts || []).forEach(function (art) {
        const aCard = document.createElement("div");
        aCard.className = "card";
        aCard.innerHTML = "<h2>" + escapeHtml(art.name) + "</h2>" +
          "<p class='hint'>" + humanSize(art.size_bytes) + " · " + (art.verified ? "verified" : "unverified") +
          " · sha256: <code>" + escapeHtml(art.sha256 || "") + "</code></p>" +
          "<a href='" + escapeHtml(art.download_path) + "' target='_blank' rel='noreferrer'>Download IPA</a>";
        artifacts.appendChild(aCard);
      });
    });

    if (!state.jobs.length && !state.runs.length) {
      list.innerHTML = "<p class='hint'>No builds yet.</p>";
    }
    if (!artifacts.children.length) {
      artifacts.innerHTML = "<p class='hint'>No artifacts yet.</p>";
    }
  } catch (error) {
    list.innerHTML = "<p class='hint'>" + escapeHtml(error.message) + "</p>";
  }
}

$("btn-refresh-runs").addEventListener("click", loadRuns);

$("btn-diagnose-log").addEventListener("click", async function () {
  if (!activeBuildForLog) return;
  const diag = await api("/api/ai/diagnose", { method: "POST", body: { build_id: activeBuildForLog } });
  $("build-log-diag").hidden = false;
  $("build-log-diag").textContent = JSON.stringify(diag, null, 2);
});

$("btn-dispatch").addEventListener("click", async function () {
  const button = $("btn-dispatch");
  button.disabled = true;
  $("dispatch-result").innerHTML = "<p class='hint'>Starting build…</p>";
  try {
    const ttype = $("build-target-type").value;
    const signed = $("build-signing").value === "signed";
    const body = {
      target_type: ttype,
      app_slug: $("build-app").value || "boone",
      project_id: ttype === "workspace" ? state.activeWorkspaceId : null,
      lane: $("build-lane").value,
      backend: $("build-backend").value,
      build_unsigned: !signed,
      build_signed: signed,
    };
    const job = await api("/api/builds", { method: "POST", body: body });
    $("dispatch-result").innerHTML = "<p class='hint'>Started build " + escapeHtml(job.build_id) + " (" + escapeHtml(job.status) + ")</p>";
    toast("Build started", "ok");
    loadRuns();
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
  loadSigning();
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

if (state.token) $("api-token").value = state.token;
loadHealth();
loadStats();
loadSettings();
loadSigning();
loadUploads();
loadWorkspaceProjects();
loadRuns();
setInterval(loadHealth, 30000);
