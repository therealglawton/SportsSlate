const favoriteState = {
  account: null,
  items: null,
  pending: new Set(),
  loadFailed: false,
};
const favoriteDirectory = { query: "", sequence: 0, timer: null, data: null, failed: false };
const FAVORITE_LEAGUES = {
  mlb: ["MLB", "Major League Baseball"],
  nfl: ["NFL", "National Football League"],
  cfb: ["College football", "CFB NCAA"],
  cbb: ["Men’s college basketball", "CBB NCAAM NCAA"],
  nba: ["NBA", "National Basketball Association"],
  nhl: ["NHL", "National Hockey League"],
  mch: ["Men’s college hockey", "MCH NCAA ice hockey"],
  pga: ["PGA Tour", "Golf"],
  wvb: ["Women’s College Volleyball", "WVB NCAA"],
};

function favoriteSearchWords(text) {
  return text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f’']/g, "").match(/[a-z0-9]+/g) || [];
}

function favoriteLeagueMatches(sport, terms) {
  const words = favoriteSearchWords(FAVORITE_LEAGUES[sport].join(" "));
  return terms.every((term) => words.some((word) => word.startsWith(term)));
}

function wireFavoriteSearch() {
  favoritesChannel?.addEventListener("message", ({ data }) => {
    if (!favoriteState.account?.id || data?.accountId !== favoriteState.account.id || !data.item || !favoriteState.items) return;
    applyAccountFavorite(data.item);
    renderFavoriteManager();
    if (activeGameDetails) renderGameFavoriteButtons(activeGameDetails);
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && favoriteState.account) loadAccountFavorites();
  });
  const input = $("favoriteSearch");
  input?.addEventListener("input", () => {
    cancelFavoriteSearch();
    const query = input.value.trim();
    favoriteDirectory.query = query;
    renderFavoriteManager();
    if (query.length < 2 || !favoriteSearchWords(query).length) return;
    const sequence = favoriteDirectory.sequence;
    favoriteDirectory.timer = setTimeout(() => searchFavoriteTeams(query, sequence), 200);
  });
}

function cancelFavoriteSearch() {
  clearTimeout(favoriteDirectory.timer);
  favoriteDirectory.sequence++;
  favoriteDirectory.data = null;
  favoriteDirectory.failed = false;
}

async function searchFavoriteTeams(query, sequence) {
  try {
    const data = await fetchScoreData("/api/teams/search?" + new URLSearchParams({ q: query }));
    if (sequence !== favoriteDirectory.sequence) return;
    favoriteDirectory.data = data;
  } catch {
    if (sequence !== favoriteDirectory.sequence) return;
    favoriteDirectory.failed = true;
  }
  renderFavoriteManager({ teamsOnly: true });
}

function favoriteKey(item) {
  if (item.event_id) return item.sport + ":game:" + item.event_id;
  return item.sport + ":" + item.team_id;
}

function isFavoriteLiveGame(game) {
  const { sport, id, away_team_id, home_team_id } = game;
  const items = favoriteState.items;
  if (game.state !== "in" || !items?.size) return false;
  return items.has(favoriteKey({ sport, event_id: id })) || [away_team_id, home_team_id].some(
    team_id => team_id && items.has(favoriteKey({ sport, team_id })),
  );
}

function setFavoriteStatus(message) {
  for (const id of ["favoriteManagerStatus", "gameDetailsFavoriteStatus"]) {
    const status = $(id);
    if (status) status.textContent = message;
  }
}

function setFavoritesAccount(user) {
  if (!user && !favoriteState.account) {
    clearFavoritesSlate();
    return;
  }
  const previous = favoriteState.account;
  if (user?.id && previous?.id === user.id) return;
  favoriteState.account = user;
  if (previous || !user) clearFavoritesSlate();
  favoriteState.items = null;
  favoriteState.pending.clear();
  favoriteState.loadFailed = false;
  cancelFavoriteSearch();
  favoriteDirectory.query = "";
  const search = $("favoriteSearch");
  if (search) search.value = "";
  setFavoriteStatus("");
  if (!user && state.sport === "favorites") setSport("live");
  renderSportTabs();
  renderFavoriteManager();
  if (activeGameDetails) renderGameFavoriteButtons(activeGameDetails);
  refreshLiveSlateFavorites();
  if (user) loadAccountFavorites();
}

async function loadAccountFavorites() {
  const account = favoriteState.account;
  if (!account) return;
  favoriteState.loadFailed = false;
  renderFavoriteManager();
  setFavoriteStatus("");
  try {
    const { favorites } = await requestFavorites(account);
    if (favoriteState.account !== account) return;
    favoriteState.items = new Map(favorites.map((item) => [favoriteKey(item), item]));
  } catch {
    if (favoriteState.account !== account) return;
    favoriteState.loadFailed = true;
    setFavoriteStatus("Favorites are temporarily unavailable.");
  }
  renderFavoriteManager();
  if (activeGameDetails) renderGameFavoriteButtons(activeGameDetails);
  if (state.sport === "favorites") loadGames();
  else {
    refreshLiveSlateFavorites();
    if (!favoriteState.loadFailed) warmFavorites();
  }
}

function updateFavoriteButton(button, item, label, accessibleLabel = item.label || label) {
  const key = favoriteKey(item);
  const saved = favoriteState.items?.has(key) || false;
  button.dataset.favoriteKey = key;
  button.textContent = (saved ? "★ " : "☆ ") + label;
  button.setAttribute("aria-label", "Favorite " + accessibleLabel);
  button.setAttribute("aria-pressed", String(saved));
  button.disabled = !favoriteState.items || favoriteState.pending.has(key);
  button.hidden = false;
  button.onclick = () => saveAccountFavorite(item);
}

function renderFavoriteManager({ teamsOnly = false } = {}) {
  const container = $("favoriteManagerItems");
  if (!container) return;
  const teamResults = $("favoriteTeamResults");
  const focusScope = teamsOnly ? teamResults : container;
  const focusKey = focusScope.contains(document.activeElement) ? document.activeElement.dataset.favoriteKey : "";
  const { query, data, failed } = favoriteDirectory;
  const terms = favoriteSearchWords(query);
  const leagues = ALL_SPORTS.filter((sport) => favoriteLeagueMatches(sport, terms))
    .map((sport) => ({ sport, team_id: "", label: "" }));
  const savedGames = [...(favoriteState.items?.values() || [])].filter((item) => item.event_id &&
    terms.every((term) => favoriteSearchWords(item.label).some((word) => word.startsWith(term))));
  const groups = [
    [$("favoriteLeagueResults"), "Leagues", leagues],
    [teamResults, query ? "Teams" : "Saved teams", query ? data?.teams || []
      : [...(favoriteState.items?.values() || [])].filter((item) => item.team_id)],
    [$("favoriteGameResults"), "Saved games", savedGames],
  ];
  for (const [target, name, items] of groups) {
    if (!target) continue;
    if (teamsOnly && target !== teamResults) continue;
    if (!items.length) {
      target.replaceChildren();
      continue;
    }
    const group = document.createElement("div");
    group.className = "favorite-group";
    const heading = document.createElement("h3");
    heading.textContent = name;
    group.append(heading);
    for (const item of items) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "favorite-button";
      const league = FAVORITE_LEAGUES[item.sport][0];
      const label = item.event_id ? item.label + " · " + item.date
        : item.team_id ? item.label + " · " + league : league;
      updateFavoriteButton(button, item, label, label);
      group.append(button);
    }
    target.replaceChildren(group);
  }
  const directoryStatus = $("favoriteSearchStatus");
  if (directoryStatus) {
    let message = "";
    if (query && (query.length < 2 || !terms.length)) message = "Enter at least two characters to find teams.";
    else if (query && failed) message = "Team search is temporarily unavailable.";
    else if (query && !data) message = "Searching teams…";
    else if (data?.unavailable_sports?.length) message = "Some team results are unavailable.";
    else if (data?.has_more) message = "Type more to narrow your results.";
    else if (query && !leagues.length && !data?.teams.length && !savedGames.length) message = "No matching favorites.";
    if (directoryStatus.textContent !== message) directoryStatus.textContent = message;
  }
  $("retryFavorites").hidden = !favoriteState.loadFailed;
  if (focusKey) {
    const focused = [...container.querySelectorAll("[data-favorite-key]")].find((button) => button.dataset.favoriteKey === focusKey);
    (focused || $("favoriteSearch"))?.focus();
  }
}

function renderGameFavoriteButtons(selection) {
  const button = $("favoriteGame");
  if (!button) return;
  const { game, sport, eventId, date } = selection;
  button.hidden = !favoriteState.account || !game.away || !game.home || !/^[0-9]{1,20}$/.test(eventId);
  if (button.hidden) return;
  const item = { sport, event_id: eventId, date, label: gameDetailsTitle(game).slice(0, 120) };
  const saved = favoriteState.items?.has(favoriteKey(item));
  updateFavoriteButton(button, item, saved ? "Saved" : "Save game", "game");
}

async function saveAccountFavorite(item) {
  const account = favoriteState.account;
  const key = favoriteKey(item);
  if (!account || !favoriteState.items || favoriteState.pending.has(key)) return;
  const saved = !favoriteState.items.has(key);
  favoriteState.pending.add(key);
  setFavoriteStatus("");
  // Keep the triggering button in place while the mutation is in flight.
  document.querySelectorAll("[data-favorite-key]").forEach((button) => {
    if (button.dataset.favoriteKey === key) button.disabled = true;
  });
  try {
    const updated = await writeAccountFavorite(account, item, saved);
    if (favoriteState.account !== account) return;
    applyAccountFavorite(updated);
    publishFavoriteChange(account, updated);
  } catch {
    if (favoriteState.account === account) setFavoriteStatus("Couldn’t save favorite. Please try again.");
  } finally {
    if (favoriteState.account === account) {
      favoriteState.pending.delete(key);
      renderFavoriteManager();
      if (activeGameDetails) renderGameFavoriteButtons(activeGameDetails);
    }
  }
}

function applyAccountFavorite(updated) {
  clearFavoritesSlate();
  const key = favoriteKey(updated);
  if (updated.saved) {
    const { saved, ...item } = updated;
    favoriteState.items.set(key, item);
  }
  else favoriteState.items.delete(key);
  if (state.sport === "favorites") loadGames();
  else if (updated.event_id || updated.team_id) refreshLiveSlateFavorites();
}
