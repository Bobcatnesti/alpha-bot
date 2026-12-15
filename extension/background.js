/* Alpha Verify — background (Chrome MV3 service worker / Firefox MV3 event page).
 *
 * Two jobs:
 * 1) teamsSent relay: teams.js reports a sent Teams message; we mark the task
 *    sent — first via the bot's local API (POST /api/tasks/{id}/sent), falling
 *    back to auto-clicking "Mark Sent" in the Discord tab.
 * 2) Optional auto-send poller: when enabled in the dashboard options, poll
 *    the local API for pending tasks, open Teams for each, and let teams.js
 *    fill + (if autoSend) press Send itself.
 *
 * Chromium: loaded via manifest background.service_worker (api.js pulled in
 * via importScripts below). Firefox: background.scripts = ["api.js", ...].
 */
if (typeof importScripts === "function") {
  try {
    importScripts("api.js");
  } catch {
    /* api.js may already be loaded (Firefox scripts array) */
  }
}

const DEFAULT_API_URL = "http://127.0.0.1:8765";
const DEFAULT_TEAMS_URL = "https://teams.microsoft.com/";

async function getSettings() {
  const data = await AlphaExt.storageGet("settings");
  return data.settings || {};
}

async function apiFetch(path, options = {}) {
  const settings = await getSettings();
  const base = (settings.apiUrl || DEFAULT_API_URL).replace(/\/+$/, "");
  const headers = { ...(options.headers || {}) };
  if (settings.apiToken) headers["X-Alpha-Token"] = settings.apiToken;
  return fetch(base + path, { ...options, headers });
}

async function clearInProgress(taskId) {
  const data = await AlphaExt.storageGet("inProgress");
  const inProgress = data.inProgress || {};
  delete inProgress[taskId];
  await AlphaExt.storageSet({ inProgress });
}

async function pollTasks() {
  const settings = await getSettings();
  if (!settings.autoSend) return;
  let tasks;
  try {
    const resp = await apiFetch("/api/tasks");
    if (!resp.ok) return;
    tasks = (await resp.json()).tasks || [];
  } catch {
    return; // bot API not running — try again next alarm
  }
  if (!tasks.length) return;
  const data = await AlphaExt.storageGet("inProgress");
  const inProgress = data.inProgress || {};
  const teamsBase = (settings.teamsUrl || DEFAULT_TEAMS_URL).replace(/\/?$/, "/");
  for (const t of tasks) {
    if (inProgress[t.task_id]) continue;
    inProgress[t.task_id] = Date.now();
    await AlphaExt.storageSet({ inProgress });
    const params = new URLSearchParams({
      "alpha-task": t.task_id,
      recipient: t.recipient || "",
      code: t.message || "",
      executor: "extension",
    });
    await AlphaExt.tabsCreate({ url: `${teamsBase}#${params.toString()}`, active: false });
  }
}

try {
  AlphaExt.alarmsCreate("alpha-poll", 0.5);
} catch {
  /* alarms unavailable in this context — dashboard button still works */
}
AlphaExt.onAlarmAdd((alarm) => {
  if (alarm?.name === "alpha-poll") pollTasks();
});

AlphaExt.onMessageAdd(async (message) => {
  if (message?.action !== "teamsSent" || !message.taskId) return;

  // Preferred: mark sent directly via the bot local API.
  try {
    const resp = await apiFetch(`/api/tasks/${encodeURIComponent(message.taskId)}/sent`, { method: "POST" });
    if (resp.ok) {
      await clearInProgress(message.taskId);
      return;
    }
  } catch {
    /* fall through to Discord-tab auto-click */
  }

  const tabs = await AlphaExt.tabsQuery({ url: ["https://discord.com/*"] });
  const discordTab = tabs.find((t) => t.active) || tabs[0];

  if (discordTab?.id) {
    try {
      await AlphaExt.tabsSendMessage(discordTab.id, {
        action: "autoMarkSent",
        taskId: message.taskId,
      });
      await AlphaExt.tabsUpdate(discordTab.id, { active: true });
      await clearInProgress(message.taskId);
      return;
    } catch {
      // Content script may not be injected yet; fall through to opening a tab.
    }
  }

  const data = await AlphaExt.storageGet("pendingTasks");
  const task = (data.pendingTasks || {})[message.taskId];
  const url = task?.discordUrl || "https://discord.com/channels/@me";
  const tab = await AlphaExt.tabsCreate({ url, active: true });
  if (!tab?.id) return;
  AlphaExt.onTabUpdatedAdd(function handler(tabId, changeInfo) {
    if (tabId === tab.id && changeInfo.status === "complete") {
      AlphaExt.onTabUpdatedRemove(handler);
      AlphaExt.tabsSendMessage(tab.id, { action: "autoMarkSent", taskId: message.taskId });
      clearInProgress(message.taskId);
    }
  });
});
