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

let runPath = location.pathname.startsWith("/run/") ? location.pathname : null;
let journalPending = false;
let runPending = false;

async function fetchPage(path, signal) {
  const response = await fetch(path, {cache: "no-store", signal});
  if (!response.ok) throw new Error(`Запрос завершился с кодом ${response.status}.`);
  return new DOMParser().parseFromString(await response.text(), "text/html");
}

async function showKeyConflicts() {
  const block = detail.querySelector("[data-key-conflicts]");
  if (!block) return;
  const message = block.querySelector("[data-conflict-message]");
  const retry = block.querySelector("[data-conflict-retry]");
  if (!message || !retry) return;
  retry.hidden = true;
  message.textContent = "Сравниваем записи с одинаковым ключом…";
  try {
    const page = await fetchPage(block.dataset.keyConflicts, AbortSignal.timeout(12000));
    const results = page.querySelector(".key-conflict-results");
    if (!results) throw new Error("Сводка расхождений недоступна.");
    block.replaceChildren(results);
  } catch {
    message.textContent = "Сводка не загрузилась.";
    retry.hidden = false;
    retry.onclick = showKeyConflicts;
  }
}

showKeyConflicts();

async function updateJournal() {
  if (!journal || dashboard.hidden || journalPending) return;
  journalPending = true;
  try {
    const page = await fetchPage("/journal");
    const next = page.querySelector(".journal");
    if (!next || journal.innerHTML === next.innerHTML || journal.contains(document.activeElement)) return;
    const scrollLeft = journal.querySelector(".scroll")?.scrollLeft ?? 0;
    journal.replaceChildren(...next.childNodes);
    const table = journal.querySelector(".scroll");
    if (table) table.scrollLeft = scrollLeft;
  } catch {
    // При следующем обновлении журнал будет запрошен снова.
  } finally {
    journalPending = false;
  }
}

async function updateRun({navigate = false} = {}) {
  const path = runPath;
  if (!path || runPending) return;
  runPending = true;
  try {
    const page = await fetchPage(path);
    if (runPath !== path) return;
    const next = page.querySelector(".run-content");
    if (!next) throw new Error("Карточка запуска недоступна.");
    const current = detail.querySelector(".run-content");
    if (!current) {
      detail.replaceChildren(next);
      showKeyConflicts();
    } else if (current.innerHTML !== next.innerHTML && !current.contains(document.activeElement)) {
      const scrollPositions = Array.from(current.querySelectorAll(".scroll"), table => table.scrollLeft);
      const openDisclosures = new Set(Array.from(current.querySelectorAll("details[open][data-disclosure]"),
        disclosure => disclosure.dataset.disclosure));
      next.querySelectorAll("details[data-disclosure]").forEach(disclosure => {
        disclosure.open = openDisclosures.has(disclosure.dataset.disclosure);
      });
      current.replaceWith(next);
      next.querySelectorAll(".scroll").forEach((table, i) => { table.scrollLeft = scrollPositions[i] ?? 0; });
      showKeyConflicts();
    }
    document.title = page.title;
  } catch {
    if (navigate && runPath === path) location.assign(path);
  } finally {
    runPending = false;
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
    if (!link || link.hasAttribute("download") || link.hasAttribute("data-native-navigation") || link.origin !== location.origin ||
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
  const serviceRows = Array.from(dashboard.querySelectorAll(".service-state[data-service]"));
  const availability = new Map(serviceRows.map(row => [row.dataset.service, row.classList.contains("online")]));
  const info = document.querySelector("#folder-info");
  const help = document.querySelector("#launch-help");
  const result = folderForm.querySelector(".launch-result");
  let csvFiles = [];
  let submitting = false;
  let healthPending = false;
  function setButtonState() {
    buttons.forEach(button => {
      const online = availability.get(button.value);
      button.disabled = submitting || csvFiles.length === 0 || !online;
      button.title = online ? "" : "Сервис недоступен";
    });
    const message = submitting ? "Отправляем файлы…"
      : !folder.files.length ? "Выберите папку, чтобы запустить сервис"
      : !csvFiles.length ? "В выбранной папке нет CSV"
      : !serviceRows.some(row => availability.get(row.dataset.service)) ? "Сервисы недоступны" : "";
    if (help.textContent !== message) help.textContent = message;
    help.hidden = !message;
  }
  async function updateAvailability() {
    if (healthPending || document.hidden || dashboard.hidden) return;
    healthPending = true;
    let services = {};
    try {
      const response = await fetch("/health", {cache: "no-store"});
      if (response.ok) services = (await response.json()).services ?? {};
    } catch {
      // Пока нет связи с оркестратором, запуск недоступен.
    } finally {
      serviceRows.forEach(row => {
        const online = services[row.dataset.service] === true;
        const label = row.querySelector(".service-status");
        availability.set(row.dataset.service, online);
        row.classList.toggle("online", online);
        row.classList.toggle("offline", !online);
        const text = online ? "Активен" : "Недоступен";
        if (label.textContent !== text) label.textContent = text;
      });
      healthPending = false;
      setButtonState();
    }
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
    if (!button || submitting || !csvFiles.length || !availability.get(button.value)) return;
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
      if (response.status === 503) updateAvailability();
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
  window.setInterval(updateAvailability, 3000);
}

window.setInterval(() => {
  if (document.hidden) return;
  if (runPath) {
    if (detail.querySelector(".run-content")?.dataset.active !== "false") updateRun();
  } else {
    updateJournal();
  }
}, 800);
