/* Alpha Verify — background service worker.
 *
 * teams.js reports "teamsSent" after the admin presses Send in Teams.
 * We then find the Discord tab and ask discord.js to auto-click the task's
 * "Mark Sent" button. If no Discord tab is open, we open the stored Discord
 * URL (or Discord home) so the auto-click can still happen after load.
 */
chrome.runtime.onMessage.addListener(async (message) => {
  if (message?.action !== "teamsSent" || !message.taskId) return;

  const tabs = await chrome.tabs.query({ url: ["https://discord.com/*"] });
  const discordTab = tabs.find((t) => t.active) || tabs[0];

  if (discordTab?.id) {
    try {
      await chrome.tabs.sendMessage(discordTab.id, {
        action: "autoMarkSent",
        taskId: message.taskId,
      });
      await chrome.tabs.update(discordTab.id, { active: true });
      return;
    } catch {
      // Content script may not be injected yet; fall through to opening a tab.
    }
  }

  const data = await chrome.storage.local.get("pendingTasks");
  const task = (data.pendingTasks || {})[message.taskId];
  const url = task?.discordUrl || "https://discord.com/channels/@me";
  const tab = await chrome.tabs.create({ url, active: true });
  // Once loaded, ask the fresh Discord tab to click Mark Sent.
  chrome.tabs.onUpdated.addListener(function handler(tabId, changeInfo) {
    if (tabId === tab.id && changeInfo.status === "complete") {
      chrome.tabs.onUpdated.removeListener(handler);
      chrome.tabs
        .sendMessage(tab.id, { action: "autoMarkSent", taskId: message.taskId })
        .catch(() => {});
    }
  });
});
