const GAME_DETAILS_SPORTS = new Set(["nfl", "cfb", "cbb", "nba"]);
let activeGameDetails = null;

function gameDetailsTitle(game) {
  const away = game.away_full_name || game.away;
  const home = game.home_full_name || game.home;
  return away && home ? away + " at " + home : (game.title || away || home || "Game details");
}

function wireGameDetails() {
  const dialog = $("gameDetails");
  function finish() {
    const selection = activeGameDetails;
    if (!selection) return;
    activeGameDetails = null;
    syncPollingTimer();
    restoreGameDetailsFocus(selection.key);
  }
  function close(event) {
    event.preventDefault();
    dialog.close();
    finish();
  }
  dialog.addEventListener("submit", close);
  dialog.addEventListener("cancel", close);
  dialog.addEventListener("close", () => {
    if (!dialog.open) finish();
  });
  dialog.addEventListener("click", (event) => {
    const control = event.target.closest("[data-game-section], [data-game-stats-view]");
    const selection = activeGameDetails;
    if (!control || !selection) return;
    if (control.dataset.gameSection) selection.section = control.dataset.gameSection;
    else selection.statsView = control.dataset.gameStatsView;
    $("gameDetailsBody").scrollTop = 0;
    renderGameDetailsPanels(selection);
  });
}

function focusedGameDetailsKey(board) {
  const trigger = document.activeElement;
  return board.contains(trigger) ? trigger.dataset?.gameDetailsKey : null;
}

function restoreGameDetailsFocus(key) {
  if (!key) return;
  // A refresh can replace a tile or remove it from Live Now after the final.
  const trigger = [...document.querySelectorAll("[data-game-details-key]")]
    .find((button) => button.dataset.gameDetailsKey === key);
  const fallback = document.querySelector('.tabs [aria-selected="true"]');
  (trigger || fallback)?.focus({ preventScroll: true });
}

function bindGameDetails(button, sport, date, game) {
  const eventId = String(game.event_id || "");
  if (!GAME_DETAILS_SPORTS.has(sport) || !date || !eventId) return false;
  const key = sport + ":" + eventId;
  button.dataset.gameDetailsKey = key;
  button.setAttribute("aria-haspopup", "dialog");
  button.addEventListener("click", () => {
    const dialog = $("gameDetails");
    activeGameDetails = {
      key, sport, date, eventId, game, plays: null, boxScore: null,
      section: "plays", statsView: "team", loading: false, nextRefreshAt: 0,
    };
    renderGameDetails(activeGameDetails, "Loading game details…");
    if (!dialog.open) {
      button.focus({ preventScroll: true });
      dialog.showModal();
    }
    syncPollingTimer();
    refreshGameDetails(true);
  });
  return true;
}

function gameDetailsRefreshDelay() {
  if (!activeGameDetails) return Infinity;
  const { game, date } = activeGameDetails;
  if (game.status_state === "in") return POLL_DELAYS.live;
  if (game.status_state === "pre" && date === todayIsoLocal()) return POLL_DELAYS.idle;
  return Infinity;
}

async function refreshGameDetails(force = false) {
  const selection = activeGameDetails;
  if (!selection || selection.loading) return;
  const delay = gameDetailsRefreshDelay();
  const startedAt = Date.now();
  if (!force && (!Number.isFinite(delay) || startedAt + 50 < selection.nextRefreshAt)) return;
  selection.loading = true;
  selection.nextRefreshAt = startedAt + delay;

  try {
    const url = "/api/game-details/" + selection.sport + "/" + encodeURIComponent(selection.eventId)
      + "?" + new URLSearchParams({ date: selection.date });
    const data = await fetchScoreData(url);
    if (activeGameDetails !== selection) return;
    selection.receivedReply = true;
    // The selected game can finish while Live Now drops it from the board.
    if (!data.snapshot?.stale || !selection.receivedDetails) {
      selection.game = data.game;
      selection.receivedDetails = true;
    }
    if (Array.isArray(data.plays)) selection.plays = data.plays;
    if (data.box_score) selection.boxScore = data.box_score;
    selection.nextRefreshAt = startedAt + gameDetailsRefreshDelay();

    const status = data.snapshot?.stale
      ? "Showing the last available score."
      : data.summary_stale || (data.plays == null && (selection.plays?.length || selection.boxScore))
        ? "Recent plays and stats may be out of date."
        : "";
    renderGameDetails(selection, status);
  } catch {
    if (activeGameDetails === selection) {
      selection.receivedReply = true;
      renderGameDetails(selection, selection.receivedDetails
        ? "Showing the last available game details."
        : "Game details are temporarily unavailable.");
    }
  } finally {
    selection.loading = false;
    if (activeGameDetails === selection) syncPollingTimer();
  }
}

function gamePeriodLabel(sport, period) {
  const halves = sport === "cbb";
  const regulation = halves ? 2 : 4;
  if (!Number.isInteger(period) || period < 1) return "";
  if (period <= regulation) return (halves ? "H" : "Q") + period;
  return period === regulation + 1 ? "OT" : (period - regulation) + "OT";
}

function gameTeamName(game, side) {
  return game[side + "_full_name"] || game[side] || (side === "away" ? "Away" : "Home");
}

function gameStatHeading(row, label, scope, description = "") {
  const cell = document.createElement("th");
  cell.scope = scope;
  cell.textContent = label;
  if (description && description !== label) cell.title = description;
  row.appendChild(cell);
  return cell;
}

function renderGamePeriodScores(selection) {
  const container = $("gameDetailsPeriods");
  const { game, sport } = selection;
  const scores = game.period_scores || [];
  container.replaceChildren();

  // Long overtime games wrap to another line-score table without side scrolling.
  for (let offset = 0; offset < Math.max(scores.length, 1); offset += 6) {
    const periods = scores.slice(offset, offset + 6);
    const showTotal = offset === 0;
    const table = document.createElement("table");
    const label = sport === "cbb" ? "Score by half" : "Score by quarter";
    table.setAttribute("aria-label", offset ? "Additional overtime periods" : periods.length ? label : "Game score");
    const header = table.createTHead().insertRow();
    gameStatHeading(header, "Team", "col");
    for (const { period } of periods) {
      const cell = gameStatHeading(header, gamePeriodLabel(sport, period), "col");
      if (game.status_state === "in" && period === game.period) cell.classList.add("game-details-period-current");
    }
    if (showTotal) gameStatHeading(header, "Total", "col").classList.add("game-details-total-heading");

    const body = table.createTBody();
    for (const side of ["away", "home"]) {
      const row = body.insertRow();
      const teamName = gameTeamName(game, side);
      const team = gameStatHeading(row, "", "row");
      const token = buildFootballTeamWithLogo(teamName, game[side + "_logo"]);

      const hasPossession = game.status_state === "in" && game.football_live?.possession === side;
      team.setAttribute("aria-label", hasPossession ? teamName + ", possession" : teamName);
      if (hasPossession) {
        const dot = document.createElement("span");
        dot.className = "game-details-possession-dot";
        dot.title = "Possession";
        dot.setAttribute("aria-hidden", "true");
        token.appendChild(dot);
      }
      team.appendChild(token);
      for (const period of periods) {
        const cell = row.insertCell();
        cell.textContent = String(period[side] ?? "—");
        if (game.status_state === "in" && period.period === game.period) cell.classList.add("game-details-period-current");
      }
      if (showTotal) {
        const total = row.insertCell();
        total.className = "game-details-total";
        total.textContent = game.status_state === "pre" ? "—" : String(game[side + "_score"] ?? "—");
      }
    }
    container.appendChild(table);
  }
}

function gameStatsEmpty(selection, teamName = "") {
  const note = document.createElement("p");
  note.className = "muted";
  if (!selection.receivedReply) note.textContent = "Loading stats…";
  else if (selection.game.status_state === "pre") note.textContent = "Stats appear once the game starts.";
  else note.textContent = teamName ? "Player stats are unavailable for " + teamName + "." : "Team stats are unavailable for this game.";
  return note;
}

function renderGameTeamStats(selection) {
  const panel = $("gameDetailsTeamPanel");
  const rows = selection.boxScore?.team || [];
  if (!rows.length) {
    panel.replaceChildren(gameStatsEmpty(selection));
    return;
  }

  const table = document.createElement("table");
  table.className = "game-details-stat-table game-details-team-stats";
  table.setAttribute("aria-label", "Team stat comparison");
  const header = table.createTHead().insertRow();
  const { game } = selection;
  gameStatHeading(header, gameTeamName(game, "away"), "col");
  gameStatHeading(header, "Stat", "col");
  gameStatHeading(header, gameTeamName(game, "home"), "col");
  const body = table.createTBody();
  for (const stat of rows) {
    const row = body.insertRow();
    row.insertCell().textContent = stat.away ?? "—";
    gameStatHeading(row, stat.label, "row");
    row.insertCell().textContent = stat.home ?? "—";
  }
  panel.replaceChildren(table);
}

function renderGamePlayerStats(selection) {
  const container = $("gameDetailsPlayerTables");
  const side = selection.statsView;
  const groups = selection.boxScore?.players?.[side] || [];
  const teamName = gameTeamName(selection.game, side);
  const key = JSON.stringify([side, teamName, selection.receivedReply, selection.game.status_state === "pre", groups]);
  if (selection.playerTablesKey === key) return;
  selection.playerTablesKey = key;
  const scrollLeft = [...container.querySelectorAll("[data-player-table]")].map((table) => table.scrollLeft);
  container.replaceChildren();
  if (!groups.length) {
    container.appendChild(gameStatsEmpty(selection, teamName));
    return;
  }

  for (const [index, group] of groups.entries()) {
    const section = document.createElement("section");
    section.className = "game-details-player-group";
    const title = document.createElement("h3");
    title.textContent = group.name;
    const scroll = document.createElement("div");
    scroll.className = "game-details-player-scroll";
    scroll.dataset.playerTable = "";
    const table = document.createElement("table");
    table.className = "game-details-stat-table";
    table.setAttribute("aria-label", teamName + " " + group.name);
    const header = table.createTHead().insertRow();
    gameStatHeading(header, "Player", "col");
    for (const column of group.columns) gameStatHeading(header, column.label, "col", column.description);
    const body = table.createTBody();
    for (const player of group.rows) {
      const row = body.insertRow();
      gameStatHeading(row, player.name, "row");
      for (let i = 0; i < group.columns.length; i++) {
        row.insertCell().textContent = player.values[i] ?? "—";
      }
    }
    scroll.appendChild(table);
    section.append(title, scroll);
    container.appendChild(section);
    if (scrollLeft[index]) scroll.scrollLeft = scrollLeft[index];
  }
}

function renderGameDetailsPanels(selection) {
  const panel = selection.section || "plays";
  const showStats = panel === "stats";
  const views = $("gameDetailsStatsViews");
  $("gameDetailsPlayPanel").hidden = showStats;
  $("gameDetailsStatsPanel").hidden = !showStats;
  views.hidden = !showStats;
  for (const button of $("gameDetails").querySelectorAll("[data-game-section]")) {
    button.setAttribute("aria-pressed", String(button.dataset.gameSection === panel));
  }
  if (!showStats) return;

  const showTeamStats = selection.statsView === "team";
  $("gameDetailsTeamPanel").hidden = !showTeamStats;
  $("gameDetailsPlayerPanel").hidden = showTeamStats;
  for (const button of views.querySelectorAll("[data-game-stats-view]")) {
    const view = button.dataset.gameStatsView;
    if (view !== "team") button.textContent = gameTeamName(selection.game, view);
    button.setAttribute("aria-pressed", String(view === selection.statsView));
  }
  if (showTeamStats) renderGameTeamStats(selection);
  else renderGamePlayerStats(selection);
}

function renderGameDetails(selection, status) {
  const { game, sport } = selection;
  const live = game.status_state === "in";
  const final = game.status_name === "STATUS_FINAL" || (game.status_state === "post" && !game.status_name);
  const scheduled = game.status_state === "pre" && (!game.status_name || game.status_name === "STATUS_SCHEDULED");
  $("gameDetailsTitle").textContent = gameDetailsTitle(game);
  $("gameDetailsLeague").textContent = SPORT_LABELS[sport];
  const badge = $("gameDetailsState");
  badge.textContent = live ? "Live" : final ? "Final" : scheduled ? "Scheduled" : game.status_detail || "Game details";
  badge.classList.toggle("is-live", live);
  $("gameDetailsClock").textContent = live ? (game.status_detail || "") :
    scheduled && game.start_utc ? formatLocalTime(game.start_utc) : "";
  const statusLine = $("gameDetailsStatus");
  if (statusLine.textContent !== status) statusLine.textContent = status;
  statusLine.hidden = !status;
  $("gameDetailsNetwork").textContent = game.network || "";
  const espn = $("gameDetailsEspn");
  espn.hidden = !game.url;
  if (game.url) espn.href = game.url;
  else espn.removeAttribute("href");

  const situation = game.football_live;
  const field = $("gameDetailsField");
  field.replaceChildren();
  const hasSpot = situation?.down_distance || situation?.ball_position;
  field.hidden = !live || !(hasSpot || situation?.possession);
  if (!field.hidden) {
    if (situation.possession) {
      const possession = document.createElement("p");
      possession.className = "game-details-possession-label";
      possession.textContent = gameTeamName(game, situation.possession) + " possession";
      field.appendChild(possession);
    }
    if (hasSpot) {
      const teamNames = [gameTeamName(game, "away"), gameTeamName(game, "home")];
      field.appendChild(buildFootballSituation({ ...situation, last_play: "" }, teamNames));
    }
  }
  renderGamePeriodScores(selection);

  const lastPlay = game.football_live?.last_play;
  const plays = selection.plays?.length ? selection.plays : lastPlay ? [{ text: lastPlay }] : [];
  $("gameDetailsPlays").hidden = !plays.length;
  $("gameDetailsNoPlays").hidden = plays.length > 0 || game.status_state === "pre" || !selection.receivedReply;
  const list = $("gameDetailsPlayList");
  list.replaceChildren();
  for (const play of plays) {
    const item = document.createElement("li");
    const time = document.createElement("span");
    time.className = "muted";
    time.textContent = [gamePeriodLabel(sport, play.period), play.clock].filter(Boolean).join(" · ");
    const description = document.createElement(play.scoring ? "strong" : "span");
    description.textContent = play.text;
    item.append(time, description);
    list.appendChild(item);
  }
  renderGameDetailsPanels(selection);
}
