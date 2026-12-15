/* Alpha Verify — Teams content script.
 *
 * Fill-only assistant by default: it types the recipient + message into a new
 * Teams chat and NEVER presses Send. The admin verifies the person and presses
 * Send. After the send is detected, it notifies the background worker, which
 * tells the Discord tab to auto-click "Mark Sent".
 *
 * Payload sources (in priority order):
 * 1) Teams deep link: /l/chat/0/0?users=<email>&message=<text> — Teams opens
 *    the 1:1 chat and prefills the compose box itself. We detect that
 *    prefilled editor text and adopt it (no To-field driving, no re-typing).
 * 2) A #alpha-task= fragment (legacy).
 * 3) Extension storage set by discord.js when the admin clicked the task's
 *    "Open Teams" button.
 *
 * Auto-send (dashboard opt-in) presses Send once filling/prefill is complete;
 * send detection still verifies the sent bubble before reporting.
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
  let fillDisabled = false;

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

  function taskIdFromMessage(message, fallbackRecipient) {
    const m = (message || "").match(/Task:\s*(VFY-[A-Z0-9]+)/);
    if (m) return m[1];
    return fallbackRecipient ? `link-${fallbackRecipient}` : "link-unknown";
  }

  function parseDeepLink() {
    const sources = [];
    try {
      sources.push(new URLSearchParams(location.search));
    } catch {
      /* ignore */
    }
    // SPA form after redirect: /v2/#/l/chat/0/0?users=...&message=...
    const hash = location.hash || "";
    const qIndex = hash.indexOf("?");
    if (qIndex >= 0) sources.push(new URLSearchParams(hash.slice(qIndex + 1)));
    for (const params of sources) {
      const recipient = params.get("users") || params.get("user") || "";
      const message = params.get("message") || "";
      if (recipient || message) return { recipient, message };
    }
    return null;
  }

  async function loadTask() {
    const data = await AlphaExt.storageGet(["pendingTasks", "lastTaskId", "settings"]);
    autoSend = data.settings?.autoSend === true;
    fillDisabled = data.settings?.autoFill === false;
    if (fillDisabled) {
      task = null; // user opted out of all filling/watching
      return;
    }

    const deepLink = parseDeepLink();
    if (deepLink) {
      task = {
        taskId: taskIdFromMessage(deepLink.message, deepLink.recipient),
        recipient: deepLink.recipient,
        message: deepLink.message,
        executor: "extension",
        status: "pending",
        source: "deep-link",
      };
      return;
    }

    const fromHash = new URLSearchParams(location.hash.replace(/^#/, ""));
    if (fromHash.get("alpha-task")) {
      task = {
        taskId: fromHash.get("alpha-task"),
        recipient: fromHash.get("recipient") || "",
        message: fromHash.get("code") || "",
        executor: fromHash.get("executor") || "extension",
        status: "pending",
        source: "hash",
      };
      return;
    }

    const tasks = data.pendingTasks || {};
    const id = data.lastTaskId || Object.keys(tasks).pop();
    if (id && tasks[id] && tasks[id].status !== "sent") task = tasks[id];
    // Dashboard/auto-poll payloads may arrive only via the URL when storage
    // was written after this page loaded; the interval below re-checks the
    // editor (adoptPrefilled) against whatever task we have — or discovers
    // one from a Teams-prefilled compose box.
  }

  // If Teams itself prefilled the compose box from a deep link, adopt that
  // text as the task: the chat is already the right 1:1, so there is nothing
  // to type into a To-field. Returns true when the editor holds our message.
  function adoptPrefilled() {
    if (fillDisabled || reported) return false;
    const editor = firstVisible(MESSAGE_SELECTORS);
    if (!editor) return false;
    const current = (editor.innerText || editor.textContent || "").trim();
    if (!/Alpha verification code:/.test(current)) return false;
    const adoptedId = taskIdFromMessage(current, task?.recipient || "");
    if (!task) {
      task = {
        taskId: adoptedId,
        recipient: "",
        message: current,
        executor: "extension",
        status: "pending",
        source: "teams-editor",
      };
    } else {
      // Prefer Teams' normalised editor text for send detection, and upgrade
      // a placeholder link-* id to the real VFY- id from the message body.
      task.message = current;
      if (task.taskId && task.taskId.startsWith("link-") && !adoptedId.startsWith("link-")) {
        task.taskId = adoptedId;
      }
      if (!task.source) task.source = "teams-editor";
    }
    filledTo = true;
    filledMessage = true;
    return true;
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
    if (reported) return;

    const prefilled = adoptPrefilled();
    if (!prefilled) {
      if (!task) return;
      // Deep-link task whose chat/editor has not rendered yet: Teams is
      // opening the right 1:1 by itself — do not drive New chat / To-field.
      if (task.source === "deep-link" || task.source === "teams-editor") return;
    }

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
    if (fillDisabled) return;
    // Run even with no task yet: a deep-link prefill (or a poller-stored
    // task) may only appear in the editor seconds after load.
    const startedAt = Date.now();
    const timer = setInterval(async () => {
      if (reported) {
        clearInterval(timer);
        return;
      }
      if (!task && Date.now() - startedAt > 5 * 60 * 1000) {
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
