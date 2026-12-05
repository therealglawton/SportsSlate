(() => {
  const form = document.getElementById("directorySearch");
  if (!form) return;

  const input = document.getElementById("directoryQuery");
  const popover = document.getElementById("directoryPopover");
  const list = document.getElementById("directorySuggestions");
  const message = document.getElementById("directoryMessage");
  const allResults = document.getElementById("directoryAllResults");
  let timer;
  let request;
  let query = null;
  let options = [];
  let active = -1;

  function select(index) {
    if (active !== -1) options[active].setAttribute("aria-selected", "false");
    active = index;
    if (active === -1) {
      input.removeAttribute("aria-activedescendant");
      return;
    }
    const option = options[active];
    option.setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", option.id);
    option.scrollIntoView({ block: "nearest" });
  }

  function setOpen(open) {
    popover.hidden = !open;
    input.setAttribute("aria-expanded", String(open && options.length > 0));
    if (!open) select(-1);
  }

  function showMessage(text) {
    message.textContent = text;
    message.hidden = !text;
  }

  function renderResults(data) {
    select(-1);
    options = [];
    list.replaceChildren();
    for (const [label, rows] of [["Teams", data.teams], ["Players", data.players]]) {
      if (!rows.length) continue;
      const group = document.createElement("div");
      group.setAttribute("role", "group");
      group.setAttribute("aria-label", label);
      const heading = document.createElement("div");
      heading.className = "directory-result-heading";
      heading.textContent = label;
      heading.setAttribute("aria-hidden", "true");
      group.appendChild(heading);
      for (const row of rows) {
        const option = document.createElement("div");
        option.id = "directory-option-" + options.length;
        option.className = "directory-option";
        option.dataset.url = row.url;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", "false");
        const name = document.createElement("strong");
        const detail = document.createElement("span");
        name.textContent = row.label;
        detail.textContent = row.detail;
        option.append(name, detail);
        group.appendChild(option);
        options.push(option);
      }
      list.appendChild(group);
    }
    list.hidden = !options.length;
    input.setAttribute("aria-expanded", String(!popover.hidden && options.length > 0));
  }

  async function load(value) {
    const controller = new AbortController();
    request = controller;
    try {
      const response = await fetch("/api/directory/search?" + new URLSearchParams({ q: value }), {
        signal: controller.signal,
      });
      if (!response.ok) throw new Error("Search is unavailable");
      const data = await response.json();
      if (controller !== request) return;
      renderResults(data);
      showMessage(options.length ? "" : data.unavailable ? "Some results are unavailable." : "No teams or players found.");
    } catch {
      if (controller !== request) return;
      query = null;
      showMessage("Search is temporarily unavailable.");
    }
  }

  function update() {
    const value = input.value.trim();
    setOpen(true);
    if (value === query) return;
    query = value;
    clearTimeout(timer);
    request?.abort();
    request = null;
    renderResults({ teams: [], players: [] });
    allResults.hidden = value.length < 2;
    allResults.href = "/explore?" + new URLSearchParams({ q: value });
    showMessage("");
    if (value.length >= 2) {
      showMessage("Searching…");
      timer = setTimeout(() => load(value), 220);
    }
  }

  input.addEventListener("focus", update);
  input.addEventListener("click", update);
  input.addEventListener("input", (event) => {
    if (!event.isComposing) update();
  });
  input.addEventListener("compositionend", update);
  form.addEventListener("focusout", (event) => {
    if (!form.contains(event.relatedTarget)) setOpen(false);
  });
  document.addEventListener("pointerdown", (event) => {
    if (!form.contains(event.target)) setOpen(false);
  });
  form.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !popover.hidden) {
      event.preventDefault();
      if (document.activeElement !== input) input.focus();
      setOpen(false);
      return;
    }
    if (event.target !== input || event.isComposing || !["ArrowDown", "ArrowUp"].includes(event.key)) return;
    event.preventDefault();
    setOpen(true);
    if (!options.length) return;
    const next = event.key === "ArrowDown" ? (active + 1) % options.length
      : active <= 0 ? options.length - 1 : active - 1;
    select(next);
  });
  list.addEventListener("mousedown", (event) => {
    if (event.target.closest("[data-url]")) event.preventDefault();
  });
  list.addEventListener("click", (event) => {
    const option = event.target.closest("[data-url]");
    if (option) window.location.assign(option.dataset.url);
  });
  form.addEventListener("submit", (event) => {
    if (active !== -1 && !popover.hidden) {
      event.preventDefault();
      window.location.assign(options[active].dataset.url);
    } else if (input.value.trim().length < 2) {
      event.preventDefault();
    }
  });
})();
