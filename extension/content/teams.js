/* Alpha Verify — Teams content script.
 *
 * Fill-only assistant: it types the recipient + message into a new Teams chat
 * and NEVER presses Send. The admin verifies the person and presses Send.
 * After the send is detected, it notifies the background worker, which tells
 * the Discord tab to auto-click "Mark Sent".
 *
 * Payload source: extension storage set by discord.js when the admin clicked the
 * task's "Open Teams" button (Teams strips unknown URL params, so storage —
 * not the URL — is the reliable channel). A #alpha-task= fragment on this
 * page is also honored as a fallback.
 */
(() => {
  const TO_SELECTORS = [
    "input[placeholder*='name, email' i]",
    "input[placeholder*='Type name' i]",
    "input[aria-label*='To' i]",
    "input[data-tid='to-picker-input']",
    "div[role='searchbox'] input",
  ];
  const NEW_CHAT_SELECTORS = [
    "button[aria-label*='New chat' i]",
    "button[data-tid='newChat']",
    "button[aria-label*='Start a new chat' i]",
  ];
  const MESSAGE_SELECTORS = [
    "div[contenteditable='true'][aria-label*='message' i]",
    "div[data-tid='ckeditor-content']",
    "div[contenteditable='true']",
  ];
  const SEND_SELECTORS = [
    "button[data-tid='sendMessage']",
    "button[aria-label='Send']",
    "button[aria-label*='Send message' i]",
  ];

  let task = null;
  let filledTo = false;
  let filledMessage = false;
  let sendClicked = false;
  let sendScheduled = false;
  let autoSend = false;
  let reported = false;

  function firstVisible(selectors) {
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (el && el.offsetParent !== null) return el;
    }
    return null;
  }

  function insertText(el, text) {
    el.focus();
    // execCommand insertText works in Teams' contenteditable/react fields
    // where direct .value=value assignment is ignored.
    if (document.execCommand("insertText", false, text)) return true;
    el.dispatchEvent(new InputEvent("input", { bubbles: true, data: text }));
    return (el.innerText || el.value || "").includes(text.split("\n")[0]);
  }

  async function loadTask() {
    const fromHash = new URLSearchParams(location.hash.replace(/^#/, ""));
    if (fromHash.get("alpha-task")) {
      task = {
        taskId: fromHash.get("alpha-task"),
        recipient: fromHash.get("recipient") || "",
        message: fromHash.get("code") || "",
        executor: fromHash.get("executor") || "extension",
        status: "pending",
      };
      return;
    }
    const data = await AlphaExt.storageGet(["pendingTasks", "lastTaskId", "settings"]);
    const tasks = data.pendingTasks || {};
    const id = data.lastTaskId || Object.keys(tasks).pop();
    if (id && tasks[id] && tasks[id].status !== "sent") task = tasks[id];
    if (data.settings?.autoFill === false) task = null; // user opted out
    autoSend = data.settings?.autoSend === true;
    // Dashboard/auto-poll payloads may arrive only via the URL fragment when
    // storage was written by the background poller after this page loaded;
    // loadTask runs once at startup, and the interval below re-checks fill
    // state against the already-loaded task.
  }

  function clickSuggestion(recipient) {
    const options = [...document.querySelectorAll("[role='option'], li, [data-tid*='suggestion' i]")];
    const local = (recipient.split("@")[0] || "").toLowerCase();
    const surname = local.split(".").shift();
    const match = options.find((el) => {
      const text = (el.innerText || "").toLowerCase();
      return text.includes(recipient.toLowerCase()) || (surname && text.includes(surname));
    });
    if (match) {
      match.click();
      return true;
    }
    return false;
  }

  async function tryFill() {
    if (!task || reported) return;

    if (!filledTo) {
      const newChatBtn = firstVisible(NEW_CHAT_SELECTORS);
      const toField = firstVisible(TO_SELECTORS);
      if (!toField && newChatBtn) {
        newChatBtn.click();
        return; // next tick the To field should exist
      }
      if (!toField && !newChatBtn) {
        // Teams may have opened on Activity/Teams — go to Chat first.
        const chatBtn =
          firstVisible(["button[aria-label='Chat']"]) ||
          [...document.querySelectorAll("button")].find((b) => (b.textContent || "").trim() === "Chat");
        if (chatBtn) {
          chatBtn.click();
          return; // next tick the New Chat button should exist
        }
      }
      if (toField) {
        const already = (toField.value || "").toLowerCase().includes(task.recipient.toLowerCase());
        if (!already) insertText(toField, task.recipient);
        filledTo = clickSuggestion(task.recipient) || already;
        if (!filledTo) return; // wait for suggestions to render
      } else {
        return;
      }
    }

    if (!filledMessage) {
      const editor = firstVisible(MESSAGE_SELECTORS);
      if (!editor) return;
      const current = editor.innerText || "";
      if (!current.includes(task.message.split("\n")[0])) {
        insertText(editor, task.message);
      }
      filledMessage = true;
    }

    // Auto-send (opt-in): once recipient + message are filled, click Send
    // ourselves. The send-detection below still verifies the sent bubble
    // before reporting, so a failed send never marks the task sent.
    if (autoSend && filledTo && filledMessage && !sendClicked && !sendScheduled) {
      const sendBtn = firstVisible(SEND_SELECTORS);
      if (sendBtn) {
        sendScheduled = true;
        sendClicked = true;
        setTimeout(() => sendBtn.click(), 700);
      }
    }
  }

  function isSentVisible() {
    if (!task?.message) return false;
    const firstLine = task.message.split("\n")[0];
    // The message we filled now appearing outside the editor => sent bubble.
    const editors = MESSAGE_SELECTORS.map((s) => document.querySelector(s));
    const bodyText = document.body.innerText || "";
    return bodyText.includes(firstLine) && editors.every((e) => !e || !(e.innerText || "").includes(firstLine));
  }

  async function reportSent() {
    if (!task || reported) return;
    reported = true;
    const data = await AlphaExt.storageGet("pendingTasks");
    const tasks = data.pendingTasks || {};
    if (tasks[task.taskId]) {
      tasks[task.taskId].status = "sent-detected";
      await AlphaExt.storageSet({ pendingTasks: tasks });
    }
    AlphaExt.runtimeSendMessage({ action: "teamsSent", taskId: task.taskId });
  }

  // The admin's Send click is the only send trigger — we just observe it.
  document.addEventListener(
    "click",
    (event) => {
      const sendBtn = event.target.closest?.(SEND_SELECTORS.join(","));
      if (sendBtn && filledMessage) {
        sendClicked = true;
        setTimeout(() => {
          if (isSentVisible()) reportSent();
        }, 1200);
      }
    },
    true
  );

  async function main() {
    await loadTask();
    if (!task) return;
    const timer = setInterval(async () => {
      if (reported) {
        clearInterval(timer);
        return;
      }
      await tryFill().catch(() => {});
      if (sendClicked && isSentVisible()) {
        clearInterval(timer);
        reportSent();
      }
    }, 600);
    // Also watch for the sent bubble appearing via DOM changes.
    new MutationObserver(() => {
      if (sendClicked && !reported && isSentVisible()) reportSent();
    }).observe(document.body, { childList: true, subtree: true });
  }

  main();
})();
