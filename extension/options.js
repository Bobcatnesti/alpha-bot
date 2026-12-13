const autoFill = document.getElementById("autoFill");
const autoMark = document.getElementById("autoMark");

async function load() {
  const data = await chrome.storage.local.get("settings");
  const settings = data.settings || {};
  autoFill.checked = settings.autoFill !== false;
  autoMark.checked = settings.autoMark !== false;
}

async function save() {
  await chrome.storage.local.set({
    settings: { autoFill: autoFill.checked, autoMark: autoMark.checked },
  });
}

autoFill.addEventListener("change", save);
autoMark.addEventListener("change", save);
load();
