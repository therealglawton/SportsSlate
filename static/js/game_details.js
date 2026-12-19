const HOCKEY_SPORTS = new Set(["nhl", "mch"]);
const GAME_DETAILS_SPORTS = new Set(["nfl", "cfb", "cbb", "nba", "mlb", ...HOCKEY_SPORTS, "wvb"]);
let activeGameDetails = null;

function gameDetailsTitle(game) {
  const away = rankedTeamName(game, "away", game.away_full_name || game.away);
  const home = rankedTeamName(game, "home", game.home_full_name || game.home);
  return away && home ? away + " at " + home : (game.title || away || home || "Game details");
}

function gameEntityLink(text, section, sport, id, params = null) {
  if (!/^[0-9]{1,20}$/.test(id ?? "")) return document.createTextNode(text);
  const link = document.createElement("a");
  link.className = "game-details-entity-link";
  link.href = `/${section}/${sport}/${id}`;
  if (params?.size) link.href += "?" + params;
  link.textContent = text;
  return link;
}

function gameReturnParams(selection) {
  const params = new URLSearchParams({
    sport: selection.sport, date: selection.date, game: selection.eventId,
  });
  if (selection.teamId) params.set("team", selection.teamId);
  if (selection.playerStatsSide) params.set("stats", selection.playerStatsSide);
  return params;
}

function renderGameDetailsTitle(selection) {
  const { game, sport } = selection;
  const title = $("gameDetailsTitle");
  const matchup = $("gameDetailsMatchup");
  const liveSet = sport === "wvb" && game.status_state === "in";
  const points = liveSet && game.period_scores?.find(set => set.period === game.period);
  const showScores = liveSet || (["in", "post"].includes(game.status_state) &&
    (game.away_score != null || game.home_score != null));
  matchup.classList.toggle("has-team-scores", showScores);
  for (const [side, id] of [["away", "gameDetailsAwayScore"], ["home", "gameDetailsHomeScore"]]) {
    const score = $(id);
    score.hidden = !showScores;
    if (showScores) {
      const value = String((liveSet ? points?.[side] : game[side + "_score"]) ?? "—");
      if (score.textContent !== value) score.textContent = value;
      score.setAttribute("aria-label", gameTeamName(game, side) + " score " + value);
    }
  }
  const text = gameDetailsTitle(game);
  const params = gameReturnParams(selection);
  const key = JSON.stringify([params.toString(), text, game.away_team_id, game.home_team_id, game.away_logo, game.home_logo]);
  if (title.dataset.teamLinks === key) return;
  title.dataset.teamLinks = key;
  title.textContent = text;
  matchup.hidden = !(game.away || game.away_full_name) || !(game.home || game.home_full_name);
  title.classList.toggle("game-details-accessible-title", !matchup.hidden);
  if (matchup.hidden) return;

  params.delete("sport");
  for (const side of ["away", "home"]) {
    const name = gameTeamName(game, side);
    const id = game[side + "_team_id"];
    const identity = document.createElement(/^[0-9]{1,20}$/.test(id ?? "") ? "a" : "span");
    identity.className = "game-details-team-identity";
    if (identity.tagName === "A") {
      identity.href = `/teams/${sport}/${id}?${params}`;
      identity.dataset.gameTeamLink = "";
    }

    const logoUrl = game[side + "_logo"];
    if (logoUrl) {
      const logo = document.createElement("img");
      logo.src = logoUrl;
      logo.alt = "";
      logo.width = 36;
      logo.height = 36;
      logo.className = "game-details-team-logo";
      identity.appendChild(logo);
    }
    const label = document.createElement("span");
    label.textContent = name;
    identity.appendChild(label);
    $(side === "away" ? "gameDetailsAwayTeam" : "gameDetailsHomeTeam").replaceChildren(identity);
  }
}

function isGamePregame(game) {
  return game.status_state === "pre" && (!game.status_name || game.status_name === "STATUS_SCHEDULED");
}

function gameSpreadLabel(sport) {
  return sport === "mlb" ? "Run line" : "Spread";
}

function appendPregameSpread(card, sport, game) {
  const spread = game.pregame_odds?.spread_label;
  if (!isGamePregame(game) || !spread) return;

  const line = document.createElement("p");
  line.className = "game-card-pregame-line";
  const label = document.createElement("span");
  label.textContent = gameSpreadLabel(sport);
  const value = document.createElement("strong");
  value.textContent = spread;
  line.append(label, value);
  card.appendChild(line);
}

function wireGameDetails() {
  const dialog = $("gameDetails");
  function finish() {
    const selection = activeGameDetails;
    if (!selection) return;
    activeGameDetails = null;
    if (new URLSearchParams(location.search).has("game")) {
      history.replaceState(history.state, "", history.state?.sportsSlateGameOrigin || "/ui");
    }
    syncPollingTimer();
    restoreGameDetailsFocus(selection.key);
  }
  function close(event) {
    event.preventDefault();
    const selection = activeGameDetails;
    if (selection?.fromSchedule) {
      const schedule = `/teams/${selection.sport}/${selection.teamId}`;
      const referrer = new URL(document.referrer || "/", window.location.origin);
      if (referrer.origin === window.location.origin && referrer.pathname === schedule && window.history.length > 1) {
        window.history.back();
      } else {
        window.location.replace(schedule);
      }
      return;
    }
    dialog.close();
    finish();
  }
  dialog.addEventListener("submit", close);
  dialog.addEventListener("cancel", close);
  dialog.addEventListener("close", () => {
    if (!dialog.open) finish();
  });
  dialog.addEventListener("click", (event) => {
    const selection = activeGameDetails;
    if (!selection) return;
    if (event.target.closest("[data-game-team-link]") && !event.defaultPrevented && event.button === 0 &&
        !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
      const original = history.state?.sportsSlateGameOrigin || (new URLSearchParams(location.search).has("game")
        ? "/ui" : location.pathname + location.search + location.hash);
      history.replaceState({ ...history.state, sportsSlateGameOrigin: original }, "", "/ui?" + gameReturnParams(selection));
      return;
    }
    const setButton = event.target.closest("[data-stats-set]");
    if (setButton) {
      selection.statsSet = setButton.dataset.statsSet;
      renderGameDetailsPanels(selection);
      return;
    }
    const filter = event.target.closest("[data-play-filter]");
    if (filter) {
      selection.playFilter = filter.dataset.playFilter;
      renderGamePlayLog(selection);
      return;
    }
    const control = event.target.closest("[data-game-section], [data-game-stats-view]");
    if (!control) return;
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
  const supportsDetails = GAME_DETAILS_SPORTS.has(sport);
  if (!supportsDetails || !date || !eventId) return false;
  const key = sport + ":" + eventId;
  button.dataset.gameDetailsKey = key;
  button.setAttribute("aria-haspopup", "dialog");
  button.addEventListener("click", () => openGameDetails({ sport, date, eventId, game, trigger: button }));
  return true;
}

function openGameDetails({ sport, date, eventId, game, trigger, teamId = "", playerStatsSide = "" }) {
  const dialog = $("gameDetails");
  activeGameDetails = {
    key: sport + ":" + eventId, sport, date, eventId, teamId, playerStatsSide, game, plays: null, boxScore: null,
    matchupPredictor: null, winProbability: null,
    fromSchedule: Boolean(teamId && !playerStatsSide),
    section: playerStatsSide ? "stats" : "plays", statsView: playerStatsSide || "team",
    loading: false, nextRefreshAt: 0,
  };
  renderGameDetails(activeGameDetails, "Loading game details…");
  if (!dialog.open) {
    trigger?.focus({ preventScroll: true });
    dialog.showModal();
  }
  syncPollingTimer();
  return refreshGameDetails(true);
}

function openScheduleGame(params) {
  const sport = params.get("sport");
  const date = params.get("date") || "";
  const eventId = params.get("game") || "";
  const teamId = params.get("team") || "";
  const playerStatsSide = params.get("stats") || "";
  if (!GAME_DETAILS_SPORTS.has(sport)
      || !/^\d{4}-\d{2}-\d{2}$/.test(date)
      || !/^[0-9]{1,20}$/.test(eventId)
      || (teamId && !/^[0-9]{1,20}$/.test(teamId))
      || (playerStatsSide && !["away", "home"].includes(playerStatsSide))) return;
  return openGameDetails({ sport, date, eventId, teamId, playerStatsSide, game: { title: "Game details" } });
}

function addGameDetailsTrigger(card, sport, date, game) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "game-card-details-trigger";
  button.setAttribute("aria-label", "Game details for " + gameDetailsTitle(game));
  if (!bindGameDetails(button, sport, date, game)) return false;
  card.classList.add("has-game-details");
  card.appendChild(button);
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
    const params = new URLSearchParams({ date: selection.date });
    if (selection.teamId) params.set("team", selection.teamId);
    const url = "/api/game-details/" + selection.sport + "/" + encodeURIComponent(selection.eventId)
      + "?" + params;
    const data = await fetchScoreData(url);
    if (activeGameDetails !== selection) return;
    selection.receivedReply = true;
    // The selected game can finish while Live Now drops it from the board.
    if (!data.snapshot?.stale || !selection.receivedDetails) {
      selection.game = selection.sport === "cfb" || selection.sport === "nfl"
        ? keepFootballSituation(data.game, selection.game) : data.game;
      selection.receivedDetails = true;
    }
    if (selection.sport === "wvb") {
      if (selection.game === data.game) {
        selection.plays = data.plays || [];
        selection.boxScore = data.box_score;
      }
    } else if (Array.isArray(data.plays)) {
      selection.plays = data.plays;
      selection.playDrives = data.play_drives;
    }
    if (selection.sport !== "wvb" && data.box_score) selection.boxScore = data.box_score;
    selection.basketballSituation = data.basketball_situation || null;
    const missingPredictor = isGamePregame(selection.game) && !data.matchup_predictor && selection.matchupPredictor;
    const missingProbability = selection.game.status_state === "in" && !data.win_probability && selection.winProbability;
    selection.matchupPredictor = isGamePregame(selection.game) ? data.matchup_predictor || selection.matchupPredictor : null;
    selection.winProbability = selection.game.status_state === "in" ? data.win_probability || selection.winProbability : null;
    selection.nextRefreshAt = startedAt + gameDetailsRefreshDelay();

    const status = data.snapshot?.stale
      ? "Showing the last available score."
      : data.summary_stale || missingPredictor || missingProbability || (data.plays == null && (selection.plays?.length || selection.boxScore))
        ? "Some game details may be out of date."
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

function gamePeriodLabel(sport, period, statusDetail = "") {
  if (!Number.isInteger(period) || period < 1) return "";
  if (sport === "mlb") return String(period);
  if (sport === "wvb") return "S" + period;
  const [regulation, prefix] = HOCKEY_SPORTS.has(sport) ? [3, "P"] : sport === "cbb" ? [2, "H"] : [4, "Q"];
  if (period <= regulation) return prefix + period;
  if (HOCKEY_SPORTS.has(sport) && period === 5 && /\b(?:SO|shootout)\b/i.test(statusDetail)) return "SO";
  return period === regulation + 1 ? "OT" : (period - regulation) + "OT";
}

function isTop25Rank(rank) {
  return Number.isInteger(rank) && rank >= 1 && rank <= 25;
}

function rankedTeamName(game, side, name = game[side]) {
  const rank = game[side + "_rank"];
  return name && isTop25Rank(rank) ? `#${rank} ${name}` : name;
}

function gameTeamName(game, side) {
  return rankedTeamName(game, side, game[side + "_full_name"] || game[side])
    || (side === "away" ? "Away" : "Home");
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
    const label = sport === "mlb" ? "Score by inning" : sport === "cbb" ? "Score by half"
      : HOCKEY_SPORTS.has(sport) ? "Score by period" : sport === "wvb" ? "Score by set" : "Score by quarter";
    const continuation = sport === "mlb" ? "Remaining innings" : "Additional overtime periods";
    table.setAttribute("aria-label", offset ? continuation : periods.length ? label : "Game score");
    const header = table.createTHead().insertRow();
    gameStatHeading(header, "Team", "col");
    for (const { period } of periods) {
      const cell = gameStatHeading(header, gamePeriodLabel(sport, period, game.status_detail), "col");
      if (game.status_state === "in" && period === game.period) cell.classList.add("game-details-period-current");
    }
    if (showTotal) gameStatHeading(header, sport === "wvb" ? "Sets" : "Total", "col").classList.add("game-details-total-heading");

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

function volleyballStats(selection) {
  const controls = $("volleyballSets");
  const sets = selection.sport === "wvb" && selection.boxScore?.sets;
  const numbers = Object.keys(sets || {});
  controls.hidden = !numbers.length;
  if (!numbers.length) return selection;
  if (!sets[selection.statsSet]) selection.statsSet = "match";
  if (controls.dataset.sets !== numbers.join()) {
    controls.dataset.sets = numbers.join();
    controls.replaceChildren();
    for (const value of ["match", ...numbers]) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.statsSet = value;
      button.textContent = value === "match" ? "Match" : "Set " + value;
      controls.appendChild(button);
    }
  }
  for (const button of controls.children) {
    button.setAttribute("aria-pressed", String(button.dataset.statsSet === selection.statsSet));
  }
  return { ...selection, boxScore: sets[selection.statsSet] || selection.boxScore };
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
  const teamId = selection.game[side + "_team_id"];
  const key = JSON.stringify([side, teamName, teamId, selection.receivedReply, selection.game.status_state === "pre", groups]);
  if (selection.playerTablesKey === key) return;
  selection.playerTablesKey = key;
  const scrollLeft = [...container.querySelectorAll("[data-player-table]")].map((table) => table.scrollLeft);
  container.replaceChildren();
  if (!groups.length) {
    container.appendChild(gameStatsEmpty(selection, teamName));
    return;
  }

  const profileParams = new URLSearchParams({ game: selection.eventId, date: selection.date, stats: side });
  if (/^[0-9]{1,20}$/.test(teamId)) profileParams.set("team", teamId);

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
      const name = gameStatHeading(row, player.name, "row");
      if (player.id) name.replaceChildren(gameEntityLink(
        player.name, "players", selection.sport, player.id, profileParams,
      ));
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

function formatAmericanOdds(price) {
  return price > 0 ? "+" + price : String(price).replace("-", "−");
}

function formatEspnProbability(chance) {
  if (chance > 0 && chance < 0.1) return "<0.1%";
  if (chance > 99.9 && chance < 100) return ">99.9%";
  return fmtPct(chance, 1);
}

function buildEspnProbability(game, chances, heading) {
  const section = document.createElement("section");
  section.className = "game-details-probability";
  section.setAttribute("aria-label", heading);
  const header = document.createElement("div");
  header.className = "game-details-probability-header";
  const title = document.createElement("h3");
  title.textContent = heading;
  const source = document.createElement("span");
  source.textContent = "ESPN Analytics";
  header.append(title, source);

  const labels = document.createElement("div");
  labels.className = "game-details-probability-labels";
  for (const side of ["away", "home"]) {
    const team = document.createElement("div");
    const name = document.createElement("span");
    name.textContent = gameTeamName(game, side);
    const chance = document.createElement("strong");
    chance.textContent = formatEspnProbability(chances[side]);
    team.append(name, chance);
    labels.appendChild(team);
  }

  const bar = document.createElement("div");
  bar.className = "game-details-probability-bar";
  bar.setAttribute("aria-hidden", "true");
  for (const outcome of ["away", "tie", "home"]) {
    if (!(chances[outcome] > 0)) continue;
    const segment = document.createElement("span");
    segment.className = "probability-" + outcome;
    segment.style.flexGrow = chances[outcome];
    bar.appendChild(segment);
  }
  section.append(header, labels, bar);
  if (chances.tie > 0) {
    const tie = document.createElement("p");
    tie.className = "game-details-probability-tie";
    tie.textContent = "Tie " + formatEspnProbability(chances.tie);
    section.appendChild(tie);
  }
  return section;
}

async function loadGameTorvik(selection) {
  const { game, date } = selection;
  const params = new URLSearchParams({ date, away: game.away || "", home: game.home || "" });
  try {
    selection.torvikMetrics = await fetchScoreData("/api/torvik/comparison?" + params, 8000);
  } catch {
    selection.torvikMetrics = null;
  }
  if (activeGameDetails !== selection) return;
  if (isGamePregame(selection.game)) renderGamePregame(selection);
  else if (selection.section === "torvik") renderGameDetailsPanels(selection);
}

function buildTorvikComparison(selection) {
  const section = document.createElement("div");
  section.className = "game-details-torvik-comparison";
  const heading = document.createElement("h3");
  heading.textContent = "Torvik team comparison";
  section.appendChild(heading);
  const { game } = selection;
  const homeChance = game.kp_home_wp;
  const hasChance = isGamePregame(game) && Number.isFinite(homeChance) && homeChance >= 0 && homeChance <= 100;
  const metrics = selection.torvikMetrics;
  const hasMetrics = Boolean(metrics?.away || metrics?.home);
  if (metrics === undefined) selection.torvikRequest ??= loadGameTorvik(selection);
  const note = document.createElement("p");
  note.className = "muted";
  if (!hasMetrics) {
    note.textContent = metrics === undefined ? "Loading Torvik ratings…" : "Torvik ratings are unavailable for this matchup.";
    section.appendChild(note);
    if (!hasChance) return section;
  } else {
    note.textContent = metrics.stale
      ? "Last available national ranks · Tempo #1 is fastest"
      : "National season ranks · Tempo #1 is fastest";
    section.appendChild(note);
  }
  const table = document.createElement("table");
  table.className = "game-details-stat-table game-details-team-stats game-details-torvik-table";
  table.setAttribute("aria-label", "Torvik team comparison");
  const header = table.createTHead().insertRow();
  gameStatHeading(header, game.away_full_name || game.away || "Away", "col");
  gameStatHeading(header, "Metric", "col");
  gameStatHeading(header, game.home_full_name || game.home || "Home", "col");
  const body = table.createTBody();
  if (hasChance) {
    const row = body.insertRow();
    row.insertCell().textContent = fmtPct(100 - homeChance, 0);
    gameStatHeading(row, "Win chance", "row");
    row.insertCell().textContent = fmtPct(homeChance, 0);
  }
  const rows = hasMetrics ? [
    ["rank", "Torvik overall"],
    ["adj_offense_rank", "Adj. offense"],
    ["adj_defense_rank", "Adj. defense"],
    ["adj_tempo_rank", "Adj. tempo"],
  ] : [];
  for (const [key, label] of rows) {
    const row = body.insertRow();
    const away = metrics.away?.[key];
    const home = metrics.home?.[key];
    row.insertCell().textContent = away == null ? "—" : "#" + away;
    gameStatHeading(row, label, "row");
    row.insertCell().textContent = home == null ? "—" : "#" + home;
  }
  section.appendChild(table);
  return section;
}

function renderGamePregameOdds(container, selection) {
  const { game, sport } = selection;
  const odds = game.pregame_odds;
  const section = document.createElement("section");
  section.className = "game-details-pregame-odds";
  section.setAttribute("aria-label", "Betting lines");
  const headerBlock = document.createElement("div");
  headerBlock.className = "game-details-probability-header";
  const title = document.createElement("h3");
  title.textContent = "Betting lines";
  headerBlock.appendChild(title);
  if (odds?.provider) {
    const source = document.createElement("span");
    source.textContent = odds.provider;
    headerBlock.appendChild(source);
  }
  section.appendChild(headerBlock);
  container.appendChild(section);
  if (!odds) {
    const note = document.createElement("p");
    note.className = "muted";
    note.textContent = "No betting lines available for this matchup.";
    section.appendChild(note);
    return;
  }

  const spreadLabel = gameSpreadLabel(sport);
  const table = document.createElement("table");
  table.className = "game-details-stat-table game-details-odds-table";
  table.setAttribute("aria-label", "Moneyline and " + spreadLabel.toLowerCase());
  const header = table.createTHead().insertRow();
  gameStatHeading(header, "Team", "col");
  gameStatHeading(header, "Moneyline", "col");
  gameStatHeading(header, spreadLabel, "col");
  const body = table.createTBody();
  for (const side of ["away", "home"]) {
    const row = body.insertRow();
    const team = odds[side];
    gameStatHeading(row, gameTeamName(game, side), "row");
    const moneyline = row.insertCell();
    moneyline.textContent = team.moneyline ? formatAmericanOdds(team.moneyline) : "—";
    const spread = row.insertCell();
    spread.textContent = team.spread == null ? "—" : team.spread === 0 ? "PK" : formatAmericanOdds(team.spread);
    if (team.spread != null && team.spread_price) {
      const price = document.createElement("small");
      price.textContent = formatAmericanOdds(team.spread_price);
      spread.appendChild(price);
    }
  }
  section.appendChild(table);

  if (odds.total != null) {
    const total = document.createElement("div");
    total.className = "game-details-odds-total";
    const label = document.createElement("strong");
    label.textContent = "Total " + odds.total;
    total.appendChild(label);
    for (const [side, name] of [["over", "Over"], ["under", "Under"]]) {
      const price = odds[side + "_price"];
      if (!price) continue;
      const quote = document.createElement("span");
      quote.textContent = name + " " + formatAmericanOdds(price);
      total.appendChild(quote);
    }
    section.appendChild(total);
  }
}

function renderGamePregame(selection) {
  const container = $("gameDetailsPregamePanel");
  container.replaceChildren();
  if (!isGamePregame(selection.game) || selection.sport === "wvb") return;
  const analytics = document.createElement("div");
  analytics.className = "game-details-pregame-analytics";
  if (selection.matchupPredictor) {
    analytics.appendChild(buildEspnProbability(selection.game, selection.matchupPredictor, "Matchup Predictor"));
  }
  if (selection.sport === "cbb") analytics.appendChild(buildTorvikComparison(selection));

  const layout = document.createElement("div");
  layout.className = "game-details-pregame-layout";
  if (analytics.childElementCount) layout.appendChild(analytics);
  if (selection.game.pregame_odds || (selection.receivedReply && selection.sport !== "mch")) renderGamePregameOdds(layout, selection);
  container.appendChild(layout);
}

function collegeHockeyCoverage(selection) {
  const box = selection.boxScore;
  return {
    plays: Boolean(selection.plays?.length),
    stats: Boolean(box?.team?.length || box?.players?.away?.length || box?.players?.home?.length),
  };
}

function renderGameDetailsPanels(selection) {
  const pregame = selection.sport !== "wvb" && isGamePregame(selection.game);
  const showGameSections = !pregame && ["in", "post"].includes(selection.game.status_state);
  const limited = selection.sport === "mch" && selection.receivedReply;
  const coverage = limited ? collegeHockeyCoverage(selection) : { plays: true, stats: true };
  const showPlays = showGameSections && coverage.plays && (selection.sport !== "wvb" || Boolean(selection.plays?.length));
  const hasBoxStats = selection.sport === "wvb" ? Boolean(selection.boxScore) : coverage.stats && selection.sport !== "mlb";
  const hasLineScore = Boolean(selection.game.period_scores?.length);
  const showStatsTab = showGameSections && (hasBoxStats || hasLineScore);
  const showStats = showStatsTab && (selection.section === "stats" || !showPlays);
  const hasTorvik = selection.sport === "cbb" && selection.game.status_state === "in";
  const showTorvik = hasTorvik && selection.section === "torvik";
  const panel = pregame ? "pregame" : showStats ? "stats" : showTorvik ? "torvik" : "plays";
  const views = $("gameDetailsStatsViews");
  const torvikPanel = $("gameDetailsTorvikPanel");
  $("gameDetailsNavigation").hidden = !pregame && !showPlays && !showStatsTab;
  $("gameDetailsPregamePanel").hidden = !pregame;
  $("gameDetailsPlayPanel").hidden = !showPlays || panel !== "plays";
  $("gameDetailsStatsPanel").hidden = !showStats;
  torvikPanel.hidden = !showTorvik;
  if (showTorvik) torvikPanel.replaceChildren(buildTorvikComparison(selection));
  views.hidden = !showStats || !hasBoxStats;
  for (const button of $("gameDetails").querySelectorAll("[data-game-section]")) {
    const section = button.dataset.gameSection;
    button.hidden = section === "pregame" ? !pregame : section === "torvik" ? !hasTorvik
      : section === "stats" ? !showStatsTab : !showPlays;
    button.setAttribute("aria-pressed", String(!button.hidden && section === panel));
  }
  const showScores = hasLineScore && (showStats || (selection.sport === "wvb" && showPlays));
  $("gameDetailsScore").hidden = !showScores;
  if (showScores) renderGamePeriodScores(selection);
  if (!showStats) return;

  const showTeamStats = hasBoxStats && selection.statsView === "team";
  $("gameDetailsTeamPanel").hidden = !showTeamStats;
  $("gameDetailsPlayerPanel").hidden = !hasBoxStats || showTeamStats;
  const stats = volleyballStats(selection);
  if (!hasBoxStats) return;
  for (const button of views.querySelectorAll("[data-game-stats-view]")) {
    const view = button.dataset.gameStatsView;
    if (view !== "team") button.textContent = gameTeamName(selection.game, view);
    button.setAttribute("aria-pressed", String(view === selection.statsView));
  }
  if (showTeamStats) renderGameTeamStats(stats);
  else renderGamePlayerStats(stats);
}

function renderGameHeaderSituation(selection) {
  const { game, sport, basketballSituation } = selection;
  const matchup = $("gameDetailsMatchup");
  const liveScore = game.status_state === "in" && !matchup.hidden && matchup.classList.contains("has-team-scores");
  const center = $("gameDetailsMatchupCenter");
  const ticking = liveScore && game.display_clock && (!game.status_name || game.status_name === "STATUS_IN_PROGRESS");
  const period = gamePeriodLabel(sport, game.period, game.status_detail);
  const centerLines = liveScore
    ? (ticking && sport !== "mlb" ? [period, game.display_clock].filter(Boolean) : [game.status_detail || "Live"])
    : ["at"];
  const basketball = liveScore && basketballSituation?.period === game.period ? basketballSituation : {};
  const powerPlaySide = liveScore && sport === "nhl" ? game.power_play?.side : null;
  const shotsOnGoal = liveScore ? game.shots_on_goal : null;
  const key = JSON.stringify([centerLines, liveScore, basketball, game.timeouts_remaining, powerPlaySide, shotsOnGoal]);
  if (selection.headerSituationKey !== key) {
    selection.headerSituationKey = key;
    center.classList.toggle("game-details-live-clock", liveScore);
    center.replaceChildren(...centerLines.map((label) => {
      const line = document.createElement("span");
      line.textContent = label;
      return line;
    }));
    for (const [side, suffix] of [["away", "Away"], ["home", "Home"]]) {
      const stats = basketball[side] || {};
      const timeouts = liveScore ? game.timeouts_remaining?.[side] ?? stats.timeouts : null;
      const target = $("gameDetails" + suffix + "Situation");
      target.replaceChildren();
      if (Number.isInteger(timeouts)) {
        const dots = document.createElement("span");
        dots.className = "game-details-timeouts";
        const label = timeouts + " timeouts remaining";
        dots.setAttribute("role", "img");
        dots.setAttribute("aria-label", label);
        dots.title = label;
        const capacity = sport === "nba" ? 7 : sport === "cbb" ? 4 : 3;
        for (let index = 0; index < Math.max(timeouts, capacity); index++) {
          const dot = document.createElement("span");
          if (index < timeouts) dot.className = "is-remaining";
          dots.appendChild(dot);
        }
        target.appendChild(dots);
      }
      if (Number.isInteger(shotsOnGoal?.[side])) {
        const label = document.createElement("span");
        label.textContent = "SOG " + shotsOnGoal[side];
        label.setAttribute("aria-label", shotsOnGoal[side] + " shots on goal");
        target.appendChild(label);
      }
      if (powerPlaySide === side) {
        const label = document.createElement("span");
        label.className = "matchup-power-play";
        label.textContent = "Power play";
        target.appendChild(label);
      }
      for (const label of [Number.isInteger(stats.fouls) ? "Fouls: " + stats.fouls : "", stats.bonus]) {
        if (!label) continue;
        const line = document.createElement("span");
        line.textContent = label;
        target.appendChild(line);
      }
      target.hidden = !target.childElementCount;
    }
  }
  return liveScore;
}

function renderGameDetails(selection, status) {
  const { game, sport } = selection;
  const live = game.status_state === "in";
  const final = /^STATUS_FINAL(?:$|_)/.test(game.status_name || "") || (game.status_state === "post" && !game.status_name);
  const scheduled = isGamePregame(game);
  renderGameDetailsTitle(selection);
  const clockInScore = renderGameHeaderSituation(selection);
  if (typeof renderGameFavoriteButtons === "function") renderGameFavoriteButtons(selection);
  $("gameDetailsLeague").textContent = SPORT_LABELS[sport];
  const badge = $("gameDetailsState");
  badge.textContent = live ? "Live" : final ? (sport === "mch" ? game.status_detail || "Final" : "Final")
    : scheduled ? "Scheduled" : game.status_detail || "Game details";
  badge.classList.toggle("is-live", live);
  $("gameDetailsClock").textContent = live ? (clockInScore ? game.football_live?.down_distance || "" : footballClockText(game)) :
    scheduled && game.start_utc ? formatLocalTime(game.start_utc) : "";
  const statusLine = $("gameDetailsStatus");
  if (!status && sport === "mch" && selection.receivedReply && (live || final)) {
    const coverage = collegeHockeyCoverage(selection);
    if (!coverage.plays && !coverage.stats) status = "Play-by-play and box scores aren’t available for this game.";
  }
  if (statusLine.textContent !== status) statusLine.textContent = status;
  statusLine.hidden = !status;
  $("gameDetailsNetwork").textContent = game.network || "";
  const eventInfo = $("gameDetailsEventInfo");
  eventInfo.textContent = ["wvb", "mch"].includes(sport) ? [game.match_round, game.venue].filter(Boolean).join(" · ")
    : sport === "cfb" ? (game.match_round || "") : "";
  eventInfo.hidden = !eventInfo.textContent;
  const espn = $("gameDetailsEspn");
  espn.hidden = !game.url;
  espn.textContent = sport === "wvb" ? "ESPN scoreboard ↗" : "Open on ESPN ↗";
  if (game.url) espn.href = game.url;
  else espn.removeAttribute("href");

  const situation = game.football_live;
  const field = $("gameDetailsField");
  field.replaceChildren();
  const hasSpot = situation?.next_action || situation?.ball_position;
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
  const liveProbability = $("gameDetailsWinProbability");
  liveProbability.replaceChildren();
  liveProbability.hidden = !live || !selection.winProbability;
  if (!liveProbability.hidden) {
    liveProbability.appendChild(buildEspnProbability(game, selection.winProbability, "Live win probability"));
  }
  renderGamePregame(selection);

  renderGamePlayLog(selection);
  renderGameDetailsPanels(selection);
}

function gamePlayFilters(sport, plays, statusDetail) {
  if (sport === "mlb") return [["all", "All plays"], ["scoring", "Scoring plays"]];
  const periods = [...new Set(plays.map(play => play.period))]
    .filter(period => Number.isInteger(period) && period > 0).sort((a, b) => a - b);
  const filters = periods.map(period => [String(period), gamePeriodLabel(sport, period, statusDetail)]);
  if (!filters.length || plays.some(play => !Number.isInteger(play.period) || play.period < 1)) {
    filters.unshift(["unassigned", "Game plays"]);
  }
  if (sport !== "wvb") filters.push(["scoring", "Scoring plays"]);
  return filters;
}

function renderGamePlayLog(selection) {
  const { sport, game } = selection;
  const football = sport === "nfl" || sport === "cfb";
  const lastPlay = game.football_live?.last_play;
  const plays = selection.plays?.length ? selection.plays : lastPlay ? [{ text: lastPlay }] : [];
  $("gameDetailsPlays").hidden = !plays.length;
  $("gameDetailsNoPlays").hidden = plays.length > 0 || game.status_state === "pre" || !selection.receivedReply;
  const filters = gamePlayFilters(sport, plays, game.status_detail);
  const defaultFilter = filters.at(sport === "wvb" ? -1 : -2)[0];
  const filter = filters.some(([value]) => value === selection.playFilter) ? selection.playFilter : defaultFilter;
  const scoring = filter === "scoring";
  const list = $("gameDetailsPlayList");
  const away = game.away_abbr || game.away || "Away";
  const home = game.home_abbr || game.home || "Home";
  const key = JSON.stringify([filter, plays, selection.playDrives, game.status_state, game.status_detail, away, home]);
  if (selection.playLogKey === key) return;
  const driveOverrides = selection.driveOverrides ||= new Map();
  const focusedDrive = selection.playLogKey ? document.activeElement?.closest("details[data-drive]")?.dataset.drive : null;
  selection.playLogKey = key;
  const controls = $("gameDetailsPlayFilters");
  const filtersKey = JSON.stringify(filters);
  if (controls.dataset.filters !== filtersKey) {
    const focusedFilter = document.activeElement?.dataset.playFilter;
    controls.replaceChildren(...filters.map(([value, label]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.playFilter = value;
      button.textContent = label;
      return button;
    }));
    controls.dataset.filters = filtersKey;
    [...controls.children].find(button => button.dataset.playFilter === focusedFilter)?.focus({ preventScroll: true });
  }
  for (const button of controls.children) {
    button.setAttribute("aria-pressed", String(button.dataset.playFilter === filter));
  }
  const groups = new Map();
  for (const play of plays) {
    if (scoring && !play.scoring) continue;
    const periodFilter = Number.isInteger(play.period) && play.period > 0 ? String(play.period) : "unassigned";
    if (!scoring && filter !== "all" && filter !== periodFilter) continue;
    const groupKey = play.drive_id || "period-" + play.period;
    if (!groups.has(groupKey)) groups.set(groupKey, []);
    groups.get(groupKey).push(play);
  }
  const content = document.createDocumentFragment();
  let focus;
  for (const [groupKey, entries] of groups) {
    const drive = selection.playDrives?.[groupKey];
    const group = document.createElement(drive ? "details" : "section");
    group.className = "game-details-play-group";
    const heading = document.createElement(drive ? "summary" : "h4");
    const period = entries[0].period;
    const periodLabel = gamePeriodLabel(sport, period, game.status_detail);
    if (drive) {
      group.dataset.drive = groupKey;
      group.open = driveOverrides.get(groupKey) ?? (game.status_state === "in" && drive.current === true);
      heading.addEventListener("click", () => driveOverrides.set(groupKey, !group.open));
      const title = document.createElement("strong");
      title.textContent = [drive.team || "Drive", drive.result].filter(Boolean).join(" · ");
      const stats = document.createElement("span");
      stats.className = "muted";
      stats.textContent = [
        drive.plays != null ? drive.plays + (drive.plays === 1 ? " play" : " plays") : "",
        drive.possession ? drive.possession + " possession" : "",
      ].filter(Boolean).join(" · ");
      heading.append(title, stats);
      if (focusedDrive === groupKey) focus = heading;
    } else {
      heading.textContent = (sport === "mlb" && periodLabel ? "Inning " + periodLabel : periodLabel) || "Game";
    }
    const rows = document.createElement("ol");
    for (const play of entries) {
      const item = document.createElement("li");
      const time = document.createElement("span");
      time.className = "muted";
      time.textContent = [
        football ? gamePeriodLabel(sport, play.period, game.status_detail) : play.inning_half,
        play.snap_clock || play.clock,
        football ? play.down_distance || play.play_type : "",
      ].filter(Boolean).join(" · ");
      if (football && !play.snap_clock && play.clock) time.title = "ESPN recorded game clock";
      const description = document.createElement(play.scoring ? "strong" : "span");
      description.textContent = play.text;
      if (time.textContent) item.append(time);
      item.append(description);
      if (play.score_after) {
        const score = document.createElement("span");
        score.className = "game-details-play-score";
        score.textContent = `${away} ${play.score_after.away} · ${home} ${play.score_after.home}`;
        item.append(score);
      }
      rows.appendChild(item);
    }
    if (drive || scoring || filter === "all") group.append(heading);
    group.append(rows);
    content.appendChild(group);
  }
  if (scoring && !groups.size) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No scoring plays yet.";
    content.appendChild(empty);
  }
  list.replaceChildren(content);
  focus?.focus({ preventScroll: true });
}
