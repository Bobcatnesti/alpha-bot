const autoFill = document.getElementById("autoFill");
const autoMark = document.getElementById("autoMark");

async function load() {
  const data = await AlphaExt.storageGet("settings");
  const settings = data.settings || {};
  autoFill.checked = settings.autoFill !== false;
  autoMark.checked = settings.autoMark !== false;
}

async function save() {
  await AlphaExt.storageSet({
    settings: { autoFill: autoFill.checked, autoMark: autoMark.checked },
  });
}

autoFill.addEventListener("change", save);
autoMark.addEventListener("change", save);
load();
