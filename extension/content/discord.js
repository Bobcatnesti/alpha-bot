/* Alpha Verify — Discord content script.
 *
 * 1) Captures code-task payloads: the "Open Teams" link button in a Discord
 *    task is a Teams deep link (/l/chat/0/0?users=...&message=...); the legacy
 *    #alpha-task=... fragment form is also honored. On click/scan we store the
 *    payload (per task id) for teams.js.
 * 2) Auto-clicks "Mark Sent": when the background worker reports the Teams
 *    message was sent, we find the task message containing the task id and
 *    click its Mark Sent button — the bot then DMs the student.
 */
(() => {
  const PAYLOAD_MARKER = "alpha-task=";

  function parsePayloadFromHref(href) {
    try {
      const url = new URL(href, window.location.href);
      const hash = url.hash.startsWith("#") ? url.hash.slice(1) : url.hash;
      const params = new URLSearchParams(hash);
      const taskId = params.get("alpha-task");
      if (taskId) {
        return {
          taskId,
          recipient: params.get("recipient") || "",
          message: params.get("code") || "",
          executor: params.get("executor") || "extension",
          discordUrl: window.location.href,
          status: "pending",
          storedAt: Date.now(),
        };
      }
      // Teams deep link: /l/chat/0/0?users=<email>&message=<text>
      if (url.pathname.includes("/l/chat/")) {
        const recipient = url.searchParams.get("users") || "";
        const message = url.searchParams.get("message") || "";
        if (recipient || message) {
          const m = message.match(/Task:\s*(VFY-[A-Z0-9]+)/);
          return {
            taskId: m ? m[1] : `link-${recipient}`,
            recipient,
            message,
            executor: "extension",
            discordUrl: window.location.href,
            status: "pending",
            storedAt: Date.now(),
          };
        }
      }
      return null;
    } catch {
      return null;
    }
  }

  async function storePayload(payload) {
    const data = await AlphaExt.storageGet("pendingTasks");
    const tasks = data.pendingTasks || {};
    tasks[payload.taskId] = payload;
    await AlphaExt.storageSet({ pendingTasks: tasks, lastTaskId: payload.taskId });
  }

  // Remember payloads from existing links (e.g. after a page reload).
  function scanExistingLinks() {
    document.querySelectorAll('a[href*="#alpha-task="], a[href*="/l/chat/0/0?"]').forEach((a) => {
      const payload = parsePayloadFromHref(a.getAttribute("href") || "");
      if (payload) storePayload(payload);
    });
  }
  scanExistingLinks();
  new MutationObserver(scanExistingLinks).observe(document.body, { childList: true, subtree: true });

  // Capture the click that opens Teams — this is the reliable moment to store.
  document.addEventListener(
    "click",
    (event) => {
      const anchor = event.target.closest?.('a[href*="#alpha-task="], a[href*="/l/chat/0/0?"]');
      if (!anchor) return;
      const payload = parsePayloadFromHref(anchor.getAttribute("href") || "");
      if (payload) storePayload(payload);
    },
    true
  );

  function findMarkSentButton(taskId) {
    const buttons = [...document.querySelectorAll("button")];
    const candidates = buttons.filter((b) => /mark sent/i.test(b.textContent || ""));
    for (const btn of candidates) {
      let node = btn;
      for (let depth = 0; node && depth < 14; depth++, node = node.parentElement) {
        if ((node.innerText || "").includes(taskId)) return btn;
      }
    }
    return candidates[0] || null;
  }

  async function autoClickMarkSent(taskId, attempts = 24) {
    const settings = (await AlphaExt.storageGet("settings")).settings || {};
    if (settings.autoMark === false) return false; // admin opted out in options
    for (let i = 0; i < attempts; i++) {
      const btn = findMarkSentButton(taskId);
      if (btn && !btn.disabled) {
        btn.focus();
        btn.click();
        const data = await AlphaExt.storageGet("pendingTasks");
        const tasks = data.pendingTasks || {};
        if (tasks[taskId]) {
          tasks[taskId].status = "sent";
          await AlphaExt.storageSet({ pendingTasks: tasks });
        }
        return true;
      }
      await new Promise((r) => setTimeout(r, 500));
    }
    return false;
  }

  AlphaExt.onMessageAdd((message, _sender, sendResponse) => {
    if (message?.action === "autoMarkSent" && message.taskId) {
      autoClickMarkSent(message.taskId).then((ok) => sendResponse({ ok }));
      return true; // async response
    }
    return false;
  });
})();
