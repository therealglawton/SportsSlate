(() => {
  const form = document.getElementById("standingsFilters");
  if (!form) return;

  const sport = form.elements.namedItem("sport");
  const division = form.elements.namedItem("division");
  const group = form.elements.namedItem("group");
  const view = form.elements.namedItem("view");
  const conference = form.querySelector("[data-standing-conference-filter]");
  const proDivision = form.querySelector("[data-standing-division-filter]");
  const divisionOptions = proDivision ? [...proDivision.options] : [];
  const initialConference = conference?.value;
  const initialDivision = proDivision?.value;
  const result = document.getElementById("standingsResults");
  const season = document.getElementById("standingsSeason");
  const loading = document.getElementById("standingsLoading");
  const panels = result.querySelectorAll("[data-standings-group]");
  const tables = result.querySelectorAll(".sortable-standings");
  const viewLinks = document.querySelectorAll("[data-standings-view]");
  const tableFilters = [group, conference, proDivision].filter(Boolean);
  const controls = [sport, division, ...tableFilters].filter(Boolean);
  let sortColumn = Number(result.dataset.primaryColumn);
  let sortDirection = result.dataset.primaryDirection;
  document.getElementById("applyStandings").hidden = true;

  function updateDivisions(selected = proDivision?.value) {
    if (!proDivision) return;
    const options = divisionOptions.filter((option) => !option.value || !conference.value
      || option.dataset.conferences.split(" ").includes(conference.value));
    proDivision.replaceChildren(...options);
    proDivision.value = options.some((option) => option.value === selected) ? selected : "";
  }

  function filterGroups() {
    for (const panel of panels) {
      panel.hidden = Boolean(
        (group?.value && panel.dataset.standingsGroup !== group.value)
        || (conference?.value && panel.dataset.standingConference !== conference.value)
        || (proDivision?.value && panel.dataset.standingDivision !== proDivision.value)
      );
    }
  }

  function updateViewLinks() {
    if (!conference) return;
    for (const link of viewLinks) {
      if (link.hasAttribute("aria-current")) {
        link.href = location.href;
        continue;
      }
      const url = new URL(link.href);
      if (conference.value) url.searchParams.set(conference.name, conference.value);
      else url.searchParams.delete(conference.name);
      link.href = url.href;
    }
  }

  result.addEventListener("click", (event) => {
    const button = event.target.closest("[data-sort-column]");
    if (!button) return;
    const column = Number(button.dataset.sortColumn);
    const direction = column === sortColumn
      ? (sortDirection === "ascending" ? "descending" : "ascending")
      : button.dataset.sortDirection;
    applySort(column, direction);
    history.replaceState({ ...history.state, sportsSlateStandingsSort: { column, direction } }, "");
  });

  function applySort(column, order) {
    sortColumn = column;
    sortDirection = order;
    const direction = sortDirection === "ascending" ? 1 : -1;
    for (const table of tables) {
      const body = table.tBodies[0];
      const rows = Array.from(body.rows);
      rows.sort((first, second) => {
        const a = first.cells[column].dataset.sortValue;
        const b = second.cells[column].dataset.sortValue;
        const original = Number(first.dataset.standingOrder) - Number(second.dataset.standingOrder);
        if (a === undefined || b === undefined) {
          return a === b ? original : a === undefined ? 1 : -1;
        }
        const compare = column === 0 ? a.localeCompare(b, undefined, { sensitivity: "base" }) : Number(a) - Number(b);
        return compare * direction || original;
      });
      body.append(...rows);
      for (const header of table.tHead.rows[0].cells) {
        if (header.cellIndex === column) header.setAttribute("aria-sort", sortDirection);
        else header.removeAttribute("aria-sort");
      }
    }
  }

  function navigate() {
    if (sport.value === form.dataset.sport && (!division || division.value === form.dataset.division)) return;
    const next = new URL(form.action);
    next.searchParams.set("sport", sport.value);
    if (view?.value === "wild-card" && ["nfl", "mlb"].includes(sport.value)) {
      next.searchParams.set("view", "wild-card");
    }
    if (sport.value === "cfb" && form.dataset.sport === "cfb" && division) {
      next.searchParams.set("division", division.value);
    }
    for (const control of controls) control.disabled = true;
    for (const filter of tableFilters) filter.hidden = true;
    if (division && sport.value !== form.dataset.sport) division.hidden = true;
    result.hidden = true;
    if (season) season.hidden = true;
    loading.hidden = false;
    window.location.assign(next.href);
  }

  form.addEventListener("change", (event) => {
    if (!tableFilters.includes(event.target)) {
      navigate();
      return;
    }
    if (event.target === conference) updateDivisions();
    const url = new URL(location.href);
    if (conference) url.searchParams.delete("group");
    for (const filter of tableFilters) {
      if (filter.value) url.searchParams.set(filter.name, filter.value);
      else url.searchParams.delete(filter.name);
    }
    filterGroups();
    history.replaceState(history.state, "", url);
    updateViewLinks();
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    navigate();
  });
  window.addEventListener("pageshow", () => {
    for (const control of controls) {
      control.disabled = false;
      control.hidden = false;
    }
    form.reset();
    const params = new URLSearchParams(location.search);
    if (conference) {
      const legacy = params.has("group") && !params.has(conference.name) && !params.has(proDivision?.name || "");
      const selected = legacy ? initialConference : params.get(conference.name) || "";
      conference.value = [...conference.options].some((option) => option.value === selected) ? selected : "";
      if (proDivision) updateDivisions(legacy ? initialDivision : params.get(proDivision.name) || "");
    } else if (group) {
      const selected = params.get(group.name) || "";
      group.value = [...group.options].some((option) => option.value === selected) ? selected : "";
    }
    filterGroups();
    updateViewLinks();
    const sort = history.state?.sportsSlateStandingsSort;
    if (sort && Number.isInteger(sort.column) && sort.column >= 0
        && sort.column < (tables[0]?.tHead.rows[0].cells.length ?? 0)
        && ["ascending", "descending"].includes(sort.direction)) {
      applySort(sort.column, sort.direction);
    }
    result.hidden = false;
    if (season) season.hidden = false;
    loading.hidden = true;
  });
})();
