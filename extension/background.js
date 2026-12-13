/* Alpha Verify — background (Chrome MV3 service worker / Firefox MV3 event page).
 *
 * Chromium: loaded via manifest background.service_worker (api.js pulled in
 * via importScripts below). Firefox: loaded via manifest.firefox.json
 * background.scripts = ["api.js", "background.js"] — importScripts is skipped
 * there because api.js already ran.
 *
 * teams.js reports "teamsSent" after the admin presses Send in Teams.
 * We then find the Discord tab and ask discord.js to auto-click the task's
 * "Mark Sent" button. If no Discord tab is open, we open the stored Discord
 * URL (or Discord home) so the auto-click can still happen after load.
 */
if (typeof importScripts === "function") {
  try {
    importScripts("api.js");
  } catch {
    /* api.js may already be loaded (Firefox scripts array) */
  }
}

AlphaExt.onMessageAdd(async (message) => {
  if (message?.action !== "teamsSent" || !message.taskId) return;

  const tabs = await AlphaExt.tabsQuery({ url: ["https://discord.com/*"] });
  const discordTab = tabs.find((t) => t.active) || tabs[0];

  if (discordTab?.id) {
    try {
      await AlphaExt.tabsSendMessage(discordTab.id, {
        action: "autoMarkSent",
        taskId: message.taskId,
      });
      await AlphaExt.tabsUpdate(discordTab.id, { active: true });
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
  // Once loaded, ask the fresh Discord tab to click Mark Sent.
  AlphaExt.onTabUpdatedAdd(function handler(tabId, changeInfo) {
    if (tabId === tab.id && changeInfo.status === "complete") {
      AlphaExt.onTabUpdatedRemove(handler);
      AlphaExt.tabsSendMessage(tab.id, { action: "autoMarkSent", taskId: message.taskId });
    }
  });
});
