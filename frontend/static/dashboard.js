const resetForm = document.querySelector("form[data-confirm]");
resetForm?.addEventListener("submit", (event) => {
  if (!window.confirm(resetForm.dataset.confirm)) event.preventDefault();
});

const dashboard = document.querySelector("#dashboard");
const journal = dashboard.querySelector(".journal");
const homeTitle = document.title;
const detail = journal ? document.createElement("main") : dashboard;
if (journal) {
  detail.className = "shell";
  detail.hidden = true;
  dashboard.after(detail);
}

let runPath = journal ? null : location.pathname.startsWith("/run/") ? location.pathname : null;
let journalPending = false;
let runRequest;

async function fetchPage(path) {
  const response = await fetch(path, {cache: "no-store"});
  if (!response.ok) throw new Error(`Запрос завершился с кодом ${response.status}.`);
  return new DOMParser().parseFromString(await response.text(), "text/html");
}

function updateJournal() {
  if (!journal || dashboard.hidden || journalPending) return;
  journalPending = true;
  fetch("/journal", {cache: "no-store"})
    .then(async response => {
      if (!response.ok) return;
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const next = page.querySelector(".journal");
      if (!next || journal.innerHTML === next.innerHTML) return;
      if (journal.contains(document.activeElement)) return;
      const scrollLeft = journal.querySelector(".scroll")?.scrollLeft ?? 0;
      journal.replaceChildren(...next.childNodes);
      const table = journal.querySelector(".scroll");
      if (table) table.scrollLeft = scrollLeft;
    })
    .catch(() => {})
    .finally(() => { journalPending = false; });
}

async function updateRun({navigate = false} = {}) {
  const path = runPath;
  if (!path || runRequest) return;
  runRequest = path;
  try {
    const page = await fetchPage(path);
    if (runPath !== path) return;
    const next = page.querySelector(".run-content");
    if (!next) throw new Error("Карточка запуска недоступна.");
    const current = detail.querySelector(".run-content");
    if (!current) detail.replaceChildren(next);
    else if (current.innerHTML !== next.innerHTML && !current.contains(document.activeElement)) {
      const positions = Array.from(current.querySelectorAll(".scroll"), table => table.scrollLeft);
      current.replaceWith(next);
      next.querySelectorAll(".scroll").forEach((table, i) => { table.scrollLeft = positions[i] ?? 0; });
    }
    document.title = page.title;
  } catch {
    if (navigate && runPath === path) location.assign(path);
  } finally {
    runRequest = null;
    if (runPath && runPath !== path) updateRun({navigate: true});
  }
}

function showLocation() {
  runPath = location.pathname.startsWith("/run/") ? location.pathname : null;
  dashboard.hidden = Boolean(runPath);
  detail.hidden = !runPath;
  if (runPath) {
    detail.replaceChildren();
    updateRun({navigate: true});
  } else {
    document.title = homeTitle;
    updateJournal();
  }
}

if (journal) {
  document.addEventListener("click", event => {
    const link = event.target.closest("a[href]");
    if (!link || link.hasAttribute("download") || link.origin !== location.origin ||
        (link.pathname !== "/" && !link.pathname.startsWith("/run/")) ||
        event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (link.pathname === location.pathname) return;
    history.pushState(null, "", link.pathname);
    showLocation();
    window.scrollTo(0, 0);
  });
  window.addEventListener("popstate", showLocation);
}

const folderForm = document.querySelector("#folder-launch");
const folder = document.querySelector("#folder");
if (folderForm && folder) {
  const buttons = folderForm.querySelectorAll("button[type=submit]");
  const info = document.querySelector("#folder-info");
  const result = folderForm.querySelector(".launch-result");
  let csvFiles = [];
  let submitting = false;
  function setButtonState() {
    buttons.forEach(button => { button.disabled = submitting || csvFiles.length === 0; });
  }
  function updateFolder() {
    csvFiles = Array.from(folder.files).filter(file =>
      file.webkitRelativePath.split("/").length === 2 && /\.csv$/i.test(file.name)
    );
    const name = folder.files[0]?.webkitRelativePath.split("/")[0];
    info.textContent = name ? `${name} (CSV: ${csvFiles.length})` : "";
    setButtonState();
  }
  folder.addEventListener("change", updateFolder);
  folderForm.addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.submitter;
    if (!button || submitting || !csvFiles.length) return;
    const data = new FormData();
    data.append("service", button.value);
    for (const file of csvFiles) data.append("files", file);
    submitting = true;
    setButtonState();
    result.hidden = false;
    result.textContent = "Отправляем CSV…";
    try {
      const response = await fetch(folderForm.action, {method: "POST", body: data});
      const run = await response.json();
      if (!response.ok) throw new Error(typeof run.detail === "string" ? run.detail : "Не удалось запустить раскладку.");
      const link = document.createElement("a");
      link.href = `/run/${run.process_id}`;
      link.textContent = run.process_id.slice(0, 8);
      result.replaceChildren("Запуск добавлен в журнал: ", link);
      updateJournal();
    } catch (error) {
      result.textContent = error.message || "Не удалось запустить раскладку.";
    } finally {
      submitting = false;
      setButtonState();
    }
  });
  updateFolder();
}

window.setInterval(() => {
  if (document.hidden) return;
  if (runPath) updateRun();
  else updateJournal();
}, 800);
