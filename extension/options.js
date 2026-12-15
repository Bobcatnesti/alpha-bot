const els = {
  apiUrl: document.getElementById("apiUrl"),
  apiToken: document.getElementById("apiToken"),
  teamsUrl: document.getElementById("teamsUrl"),
  autoFill: document.getElementById("autoFill"),
  autoMark: document.getElementById("autoMark"),
  autoSend: document.getElementById("autoSend"),
  refresh: document.getElementById("refresh"),
  dashLink: document.getElementById("dashLink"),
  status: document.getElementById("status"),
  tasks: document.getElementById("tasks"),
};

const DEFAULTS = {
  apiUrl: "http://127.0.0.1:8765",
  apiToken: "",
  teamsUrl: "https://teams.microsoft.com/",
  autoFill: true,
  autoMark: true,
  autoSend: false,
};

async function loadSettings() {
  const data = await AlphaExt.storageGet("settings");
  return { ...DEFAULTS, ...(data.settings || {}) };
}

async function saveSettings() {
  const settings = {
    apiUrl: els.apiUrl.value.trim() || DEFAULTS.apiUrl,
    apiToken: els.apiToken.value.trim(),
    teamsUrl: els.teamsUrl.value.trim() || DEFAULTS.teamsUrl,
    autoFill: els.autoFill.checked,
    autoMark: els.autoMark.checked,
    autoSend: els.autoSend.checked,
  };
  await AlphaExt.storageSet({ settings });
  els.dashLink.href = settings.apiUrl.replace(/\/+$/, "") + "/";
  return settings;
}

function teamsUrlForTask(task, settings) {
  const base = (settings.teamsUrl || DEFAULTS.teamsUrl).replace(/\/?$/, "/");
  const params = new URLSearchParams({
    "alpha-task": task.task_id,
    recipient: task.recipient || "",
    code: task.message || "",
    executor: "extension",
  });
  return `${base}#${params.toString()}`;
}

async function refreshTasks() {
  const settings = await saveSettings();
  els.status.textContent = "Loading…";
  els.tasks.innerHTML = "";
  let tasks;
  try {
    const headers = {};
    if (settings.apiToken) headers["X-Alpha-Token"] = settings.apiToken;
    const resp = await fetch(settings.apiUrl.replace(/\/+$/, "") + "/api/tasks", { headers });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    tasks = (await resp.json()).tasks || [];
  } catch (err) {
    els.status.textContent = `Could not reach bot API at ${settings.apiUrl} (${err.message}). Is the bot running with LOCAL_API_ENABLED=true?`;
    return;
  }
  els.status.textContent = tasks.length ? `${tasks.length} pending task(s).` : "No pending code tasks.";
  for (const task of tasks) {
    const div = document.createElement("div");
    div.className = "task";
    const title = document.createElement("div");
    title.textContent = `${task.task_id} → ${task.recipient}`;
    const meta = document.createElement("div");
    meta.className = "hint";
    meta.textContent = `Expires ${task.expires_at || "—"} · ${task.message ? "message ready" : "no message"}`;
    const btn = document.createElement("button");
    btn.textContent = settings.autoSend ? "Send via Teams now (auto-send)" : "Open Teams (fill only)";
    btn.addEventListener("click", async () => {
      await AlphaExt.tabsCreate({ url: teamsUrlForTask(task, settings), active: true });
    });
    div.append(title, meta, btn);
    els.tasks.appendChild(div);
  }
}

async function init() {
  const settings = await loadSettings();
  els.apiUrl.value = settings.apiUrl;
  els.apiToken.value = settings.apiToken;
  els.teamsUrl.value = settings.teamsUrl;
  els.autoFill.checked = settings.autoFill !== false;
  els.autoMark.checked = settings.autoMark !== false;
  els.autoSend.checked = settings.autoSend === true;
  els.dashLink.href = settings.apiUrl.replace(/\/+$/, "") + "/";
  for (const el of [els.apiUrl, els.apiToken, els.teamsUrl]) el.addEventListener("change", saveSettings);
  for (const el of [els.autoFill, els.autoMark, els.autoSend]) el.addEventListener("change", saveSettings);
  els.refresh.addEventListener("click", refreshTasks);
  refreshTasks();
}

init();
