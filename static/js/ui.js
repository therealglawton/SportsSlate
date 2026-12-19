// =====================================================
// College Basketball Dashboard UI (drop-in replacement)
// Adds: Hi/Mid + per-conference filter that only shows conferences with games that day
// Adds (this change): Future-day tiles render compact (no KP/thrill/score content)
// Adds (this change): Top tabs for CBB / MLB + MLB fetch + MLB card render
// =====================================================

// ---------------------
// DOM helper
// ---------------------
const $ = (id) => document.getElementById(id);

// ---------------------
// App state (single source of truth)
// ---------------------
const scoreboardStorageKey = key => (globalThis.busySaturday ? "busySaturday_" : "") + "sportsSlate_" + key;
const STORAGE_KEY_SPORT = scoreboardStorageKey("sport");
const STORAGE_KEY_DATE = scoreboardStorageKey("date");
const STORAGE_KEY_VISIBLE_SPORTS = scoreboardStorageKey("visibleSports");
const STORAGE_KEY_LIVE_MAJOR_ONLY = scoreboardStorageKey("liveMajorOnly");
const STORAGE_KEY_GAME_CARD_VIEW = scoreboardStorageKey("gameCardView");
const SPORT_TABS = {
  mlb: "tabMlb",
  nfl: "tabNfl",
  cfb: "tabCfb",
  cbb: "tabCbb",
  nba: "tabNba",
  nhl: "tabNhl",
  mch: "tabMch",
  pga: "tabPga",
  wvb: "tabWvb",
};
const ALL_SPORTS = Object.keys(SPORT_TABS);
const SPORT_LABELS = { mlb: "MLB", nfl: "NFL", cfb: "CFB", cbb: "CBB", nba: "NBA", nhl: "NHL", mch: "Men’s College Hockey", pga: "PGA Tour", wvb: "Women’s College Volleyball" };
const POLL_DELAYS = { live: 3000, golf: 15000, idle: 60000 };

const state = {
  sport: "live",
  visibleSports: ALL_SPORTS,
  manualLeagues: ALL_SPORTS,
  automaticLeagues: ALL_SPORTS,
  leagueSelectionMode: "manual",
  liveMajorOnly: false,
  gameCardView: "compact",
  games: [],            // Basketball, football, and hockey games
  mlbGames: [],         // MLB games
  predictionsAvailable: false,
  pgaDate: "",
  nflWeekDate: "",
  nflWeekCurrent: false,
  viewKey: "",
  latestRequest: 0,
  loading: false,
  hasData: false,

  sort: { key: "time", dir: "asc" }, // default: time asc (thrill tiebreaker desc)

  filters: {
    cbb: { minThrill: 0, confChoice: "" },
    cfb: { confChoice: "", division: "fbs" },
  },

  timers: {
    mode: "off",
    tickDelay: Infinity,
    nextBoardAt: 0,
    poll: null,
  },
};

// =====================================================
// Sport tabs
// =====================================================
function persistSport(sport) {
  try {
    localStorage.setItem(STORAGE_KEY_SPORT, sport);
  } catch {
    // ignore if not available
  }
}

function persistDate(yyyymmdd) {
  try {
    localStorage.setItem(STORAGE_KEY_DATE, yyyymmdd);
  } catch {
    // ignore if not available
  }
}

function getPersistedSport() {
  try {
    return localStorage.getItem(STORAGE_KEY_SPORT) || null;
  } catch {
    return null;
  }
}

function getPersistedDate() {
  try {
    return localStorage.getItem(STORAGE_KEY_DATE) || null;
  } catch {
    return null;
  }
}

function getPersistedVisibleSports(fallback = ALL_SPORTS) {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY_VISIBLE_SPORTS));
    if (Array.isArray(saved)) {
      const visibleSports = ALL_SPORTS.filter((sport) => saved.includes(sport));
      if (visibleSports.length) return visibleSports;
    }
  } catch {
    // Storage can be unavailable or contain an invalid value.
  }
  return fallback;
}

// One display-only snapshot. Never use it to authenticate or initialize an account.
const preferenceKey = scoreboardStorageKey("lastPreferences");
let restoredAccount = null;

function rememberPreferences(id, saved) {
  try {
    if (!id) {
      localStorage.removeItem(preferenceKey);
      return;
    }
    const { visible_sports, live_major_only, game_card_view, cbb_min_thrill,
      cbb_conference, cfb_conference, cfb_division } = saved;
    localStorage.setItem(preferenceKey, JSON.stringify({ id, preferences: {
      league_selection_mode: saved.league_selection_mode ?? "manual", automatic_leagues: saved.automatic_leagues,
      visible_sports, live_major_only, game_card_view, cbb_min_thrill,
      cbb_conference, cfb_conference, cfb_division,
    } }));
  } catch {
    // Storage may be disabled or full. Account sync still works.
  }
}

function initialPreferences(accountsEnabled) {
  waitingForLivePreferences = accountsEnabled;
  restoredAccount = null;
  if (accountsEnabled) {
    try {
      const { id, preferences } = JSON.parse(localStorage.getItem(preferenceKey) || "{}");
      const sports = preferences?.visible_sports;
      const automatic = preferences?.automatic_leagues;
      if (typeof id === "string" && id && preferences && typeof preferences === "object"
          && !Array.isArray(preferences)
          && (automatic == null || (Array.isArray(automatic) && automatic.length
              && automatic.every(sport => ALL_SPORTS.includes(sport))))
          && (sports == null || (Array.isArray(sports) && sports.length
              && sports.every(sport => ALL_SPORTS.includes(sport))))) {
        restoredAccount = id;
        waitingForLivePreferences = false;
        return preferences;
      }
    } catch {
      // Missing or unreadable storage uses the normal first-launch path.
    }
  }
  return guestScoreboardPreferences();
}

let preferenceSync = null;
let waitingForLivePreferences = false;

function finishLivePreferencesCheck() {
  if (!waitingForLivePreferences) return;
  waitingForLivePreferences = false;
  if (state.sport === "live") loadGames();
}

function showLivePreferencesError() {
  setPreferenceSyncError(true);
  finishLivePreferencesCheck();
}

function guestScoreboardPreferences() {
  const preferences = {};
  const sports = getPersistedVisibleSports(null);
  if (sports) preferences.visible_sports = sports;
  try {
    const cardView = localStorage.getItem(STORAGE_KEY_GAME_CARD_VIEW);
    if (cardView === "compact" || cardView === "expanded") preferences.game_card_view = cardView;
    const majorOnly = localStorage.getItem(STORAGE_KEY_LIVE_MAJOR_ONLY);
    if (majorOnly === "true" || majorOnly === "false") {
      preferences.live_major_only = majorOnly === "true";
    }
  } catch {
    // Guests can use the default filters without browser storage.
  }
  return preferences;
}

function setGameCardView(view) {
  state.gameCardView = view === "expanded" ? "expanded" : "compact";
  document.documentElement.classList.toggle("expanded-game-cards", state.gameCardView === "expanded");
}

function applyScoreboardPreferences(preferences, initial = false) {
  setGameCardView(preferences.game_card_view);
  state.manualLeagues = preferences.visible_sports ?? ALL_SPORTS;
  state.automaticLeagues = preferences.automatic_leagues ?? ALL_SPORTS;
  const canRestore = initial && restoredAccount;
  state.leagueSelectionMode = (preferenceSync || canRestore) && preferences.league_selection_mode === "automatic"
    ? "automatic" : "manual";
  if (state.leagueSelectionMode === "automatic") restoreLeagueSchedule();
  const visibleSports = selectedScoreboardLeagues();
  updateAutomaticEmpty(visibleSports);
  if (state.leagueSelectionMode === "automatic") refreshLeagueSchedule();
  const sportsChanged = state.visibleSports.join(",") !== visibleSports.join(",");
  const majorOnly = preferences.live_major_only ?? false;
  const majorChanged = state.liveMajorOnly !== majorOnly;
  const cbb = { minThrill: preferences.cbb_min_thrill ?? 0, confChoice: preferences.cbb_conference ?? "" };
  const cfb = { division: preferences.cfb_division ?? "fbs", confChoice: preferences.cfb_conference ?? "" };
  const divisionChanged = state.filters.cfb.division !== cfb.division;
  const currentFilters = state.filters[state.sport];
  const nextFilters = { cbb, cfb }[state.sport];
  const filtersChanged = currentFilters && (
    currentFilters.confChoice !== nextFilters.confChoice || currentFilters.minThrill !== nextFilters.minThrill
  );

  state.visibleSports = visibleSports;
  if (!initial) pausePrefetch(visibleSports);
  state.liveMajorOnly = majorOnly;
  state.filters = { cbb, cfb };
  if ($("liveMajorOnly")) $("liveMajorOnly").checked = majorOnly;
  syncThrillControl();
  if ($("cfbDivision")) $("cfbDivision").value = cfb.division;

  if (initial) return;
  if (sportsChanged && SPORT_TABS[state.sport] && !visibleSports.includes(state.sport)) {
    setSport(visibleSports[0] ?? "live");
    return;
  }
  if (sportsChanged) renderSportTabs();
  if ((state.sport === "live" && (sportsChanged || majorChanged)) || (state.sport === "cfb" && divisionChanged)) {
    loadGames();
  } else if (filtersChanged && state.hasData) {
    buildConferenceOptions();
    applySortAndRender();
  }
}

function setScoreboardPreferencesAccount(user) {
  prefetchReady = true;
  schedulePrefetch();
  const changedAccount = restoredAccount && restoredAccount !== user?.id;
  restoredAccount = null;
  if (!user || changedAccount || (preferenceSync && preferenceSync.id !== user.id)) {
    rememberPreferences(null);
  }
  if (!user && !preferenceSync) {
    if (changedAccount) applyScoreboardPreferences(guestScoreboardPreferences());
    setPreferenceSyncError(false);
    finishLivePreferencesCheck();
    return;
  }
  if (preferenceSync?.id === user?.id) return;
  const previous = preferenceSync;
  preferenceSync = user ? { id: user.id, loaded: false, running: false, pending: {} } : null;
  setPreferenceSyncError(false);
  if (preferenceSync && (waitingForLivePreferences || previous || changedAccount)) {
    waitingForLivePreferences = true;
    if (state.sport === "live") loadGames();
  }
  if (previous || changedAccount) applyScoreboardPreferences(guestScoreboardPreferences());
  if (preferenceSync) {
    if (waitingForLivePreferences) refreshLeagueSchedule();
    return syncScoreboardPreferences();
  }
  finishLivePreferencesCheck();
}

function setPreferenceSyncError(visible) {
  const status = $("preferencesStatus");
  if (status) status.hidden = !visible;
}

async function requestScoreboardPreferences(sync, changes, initialize = false) {
  const url = "/api/account/preferences" + (initialize ? "?initialize=true" : "");
  const response = await fetch(url, {
    cache: "no-store",
    signal: globalThis.AbortSignal?.timeout?.(12000),
    headers: {
      "X-SportsSlate-Account": sync.id,
      ...(changes && { "Content-Type": "application/json" }),
    },
    ...(changes && {
      method: "PATCH",
      body: JSON.stringify(changes),
      keepalive: true,
    }),
  });
  if ((response.status === 401 || response.status === 409) && sync === preferenceSync) {
    document.dispatchEvent(new Event("sportsslate:refresh-account"));
  }
  if (!response.ok) throw new Error("Could not sync scoreboard preferences");
  return (await response.json()).preferences;
}

async function syncScoreboardPreferences(refresh = false) {
  const sync = preferenceSync;
  if (!sync || sync.running) return;
  sync.running = true;
  let changes;
  try {
    if (!sync.loaded || (refresh && !Object.keys(sync.pending).length)) {
      let saved = await requestScoreboardPreferences(sync);
      if (sync !== preferenceSync) return;
      if (!sync.loaded && !Object.keys(saved).length) {
        const legacy = guestScoreboardPreferences();
        if (Object.keys(legacy).length) saved = await requestScoreboardPreferences(sync, legacy, true);
        if (sync !== preferenceSync) return;
      }
      sync.loaded = true;
      rememberPreferences(sync.id, saved);
      applyScoreboardPreferences({ ...saved, ...sync.pending });
      finishLivePreferencesCheck();
      schedulePrefetch();
    }
    while (sync === preferenceSync && Object.keys(sync.pending).length) {
      changes = sync.pending;
      sync.pending = {};
      const saved = await requestScoreboardPreferences(sync, changes);
      if (sync !== preferenceSync) return;
      changes = null;
      rememberPreferences(sync.id, saved);
      applyScoreboardPreferences({ ...saved, ...sync.pending });
    }
    setPreferenceSyncError(false);
  } catch {
    if (changes) sync.pending = { ...changes, ...sync.pending };
    if (sync === preferenceSync) {
      if (waitingForLivePreferences) showLivePreferencesError();
      else setPreferenceSyncError(true);
    }
  } finally {
    sync.running = false;
  }
}

function saveScoreboardPreferences(changes) {
  if (preferenceSync) {
    Object.assign(preferenceSync.pending, changes);
    return syncScoreboardPreferences();
  }
  if (restoredAccount) return;
  try {
    if ("visible_sports" in changes) {
      localStorage.setItem(STORAGE_KEY_VISIBLE_SPORTS, JSON.stringify(changes.visible_sports));
    }
    if ("game_card_view" in changes) {
      localStorage.setItem(STORAGE_KEY_GAME_CARD_VIEW, changes.game_card_view);
    }
    if ("live_major_only" in changes) {
      localStorage.setItem(STORAGE_KEY_LIVE_MAJOR_ONLY, String(changes.live_major_only));
    }
  } catch {
    // Storage is optional for guest filters.
  }
}

function renderSportTabs() {
  updateAutomaticEmpty(state.visibleSports);
  for (const [sport, id] of Object.entries({ live: "tabLive", favorites: "tabFavorites", ...SPORT_TABS })) {
    const tab = $(id);
    if (!tab) continue;
    const active = state.sport === sport;
    tab.hidden = sport === "favorites" ? !favoriteState.account
      : sport !== "live" && !active && !state.visibleSports.includes(sport);
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
    if (active && window.matchMedia?.("(max-width: 640px)").matches) {
      tab.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    }
  }
}

const bracketDivisionKey = scoreboardStorageKey("bracketDivision");

function takeBracketDivision() {
  const division = sessionStorage.getItem(bracketDivisionKey);
  sessionStorage.removeItem(bracketDivisionKey);
  return division === "all" || division === "fbs" ? division : null;
}

function setSport(sport, date = "", { allowHidden = false, bracketDivision = null } = {}) {
  if (sport === "favorites" && !favoriteState.account) sport = "live";
  if (sport !== "live" && sport !== "favorites" && !allowHidden && !state.visibleSports.includes(sport)) sport = state.visibleSports[0] ?? "live";
  state.sport = sport;
  if (sport === "nfl" && date) state.nflWeekDate = date;
  const nflWeekNavigation = $("nflWeekNavigation");
  if (nflWeekNavigation) nflWeekNavigation.hidden = sport !== "nfl";
  const dailyNavigation = $("dailyNavigation");
  if (dailyNavigation) dailyNavigation.hidden = sport === "nfl";
  const todayButton = $("todayBtn");
  if (todayButton) todayButton.hidden = sport === "nfl";
  state.pgaDate = sport === "pga" ? date : "";
  if (sport !== "favorites") persistSport(sport);
  document.documentElement.classList.toggle("live-now", sport === "live");
  document.documentElement.classList.toggle("favorites-now", sport === "favorites");
  for (const availableSport of ALL_SPORTS) {
    document.documentElement.classList.toggle(availableSport, availableSport === sport);
  }
  renderSportTabs();
  const heading = $("liveSlateHeading");
  if (heading && sport !== "live") heading.hidden = true;
  const majorFilter = $("liveMajorFilter");
  if (majorFilter) majorFilter.hidden = sport !== "live";
  const favoriteManager = $("favoriteManager");
  if (favoriteManager) favoriteManager.hidden = sport !== "favorites";
  if (sport === "favorites" && favoriteState.loadFailed && favoriteManager) favoriteManager.open = true;

  const isCbb = sport === "cbb";
  const isPga = sport === "pga";

  // Show/hide sections
  const pgaSection = $("pgaSection");
  const cardBoard = $("cardBoard");
  const controlsInline = $("controlsInline");
  if (pgaSection) {
    // Mobile PGA layout relies on a flex column so the leaderboard gets a real scroll container.
    const isMobile = typeof window !== "undefined" && window.matchMedia("(max-width: 760px)").matches;
    pgaSection.style.display = isPga ? (isMobile ? "flex" : "block") : "none";
  }
  if (cardBoard && isPga) cardBoard.style.display = "none";
  if (controlsInline) controlsInline.style.display = isPga || sport === "live" || sport === "nfl" || sport === "favorites" ? "none" : "flex";

  // Clear non-PGA status lines when switching to PGA
  if (isPga) {
    const countLine = $("countLine");
    if (countLine) countLine.textContent = "";
    const error = $("error");
    if (error) {
      error.style.display = "none";
      error.textContent = "";
    }
  }

  // Control availability by sport
  syncThrillControl();

  const confFilterEl = $("confFilter");
  if (confFilterEl) confFilterEl.disabled = !(sport === "cbb" || sport === "cfb");

  const cfbDivision = $("cfbDivision");
  if (sport === "cfb") {
    // Restore the selection before the first score request, even while account sync is pending.
    if (bracketDivision) state.filters.cfb.division = bracketDivision;
    else if (!preferenceSync && !restoredAccount) state.filters.cfb.division = "fbs";
  }
  if (cfbDivision) {
    cfbDivision.hidden = sport !== "cfb";
    cfbDivision.value = state.filters.cfb.division;
  }

  const clearFiltersEl = $("clearFilters");
  if (clearFiltersEl) clearFiltersEl.disabled = !(sport === "cbb" || sport === "cfb");

  loadGames(date ? yyyymmddFromDateInput(date) : null);
}

function wireTabs() {
  $("tabLive")?.addEventListener("click", () => setSport("live"));
  $("tabFavorites")?.addEventListener("click", () => setSport("favorites"));
  $("retryFavorites")?.addEventListener("click", loadAccountFavorites);
  wireFavoriteSearch();
  const majorFilter = $("liveMajorOnly");
  if (majorFilter) majorFilter.checked = state.liveMajorOnly;
  majorFilter?.addEventListener("change", () => {
    state.liveMajorOnly = majorFilter.checked;
    saveScoreboardPreferences({ live_major_only: state.liveMajorOnly });
    loadGames();
  });
  for (const [sport, id] of Object.entries(SPORT_TABS)) {
    $(id)?.addEventListener("click", () => {
      if (sport !== state.sport) recordSportVisit(sport);
      setSport(sport);
    });
  }
}

let leagueSchedule = null;
let leagueScheduleRequest = null;

const leagueScheduleKey = scoreboardStorageKey("leagueSchedule");

function restoreLeagueSchedule() {
  const date = todayIsoLocal();
  if (leagueSchedule?.date === date) return;
  try {
    const saved = JSON.parse(localStorage.getItem(leagueScheduleKey));
    if (saved?.date !== date || saved.midnight !== Date.parse(date + "T00:00:00")
        || !Array.isArray(saved.playing) || !saved.playing.every(sport => ALL_SPORTS.includes(sport))) return;
    // Start scores immediately, but always recheck the schedule in the background.
    leagueSchedule = { date, playing: new Set(saved.playing), unavailable: new Set(), checkedAt: 0 };
  } catch {
    // Without storage, use the normal schedule request.
  }
}

function selectedScoreboardLeagues() {
  if (state.leagueSelectionMode !== "automatic") return state.manualLeagues;
  if (leagueSchedule?.date !== todayIsoLocal()) return [];
  return state.automaticLeagues.filter((league) => leagueSchedule.playing.has(league));
}

function updateAutomaticEmpty(leagues) {
  const notice = $("sportAutoEmpty");
  if (!notice) return;
  const known = leagueSchedule?.date === todayIsoLocal()
    && !state.automaticLeagues.some((league) => leagueSchedule.unavailable.has(league));
  notice.hidden = state.sport !== "live" || state.leagueSelectionMode !== "automatic" || !known || leagues.length > 0;
}

function displayScoreboardLeagues(leagues) {
  const changed = state.visibleSports.join(",") !== leagues.join(",");
  state.visibleSports = leagues;
  pausePrefetch(leagues);
  schedulePrefetch();
  updateAutomaticEmpty(leagues);
  if (!changed) return;
  if (SPORT_TABS[state.sport] && !leagues.includes(state.sport)) {
    setSport(leagues[0] ?? "live");
  } else {
    renderSportTabs();
    if (state.sport === "live") loadGames();
  }
}

const easternDate = new Intl.DateTimeFormat("en-CA", {
  timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit",
});

function easternScheduleDate(timestamp) {
  const parts = Object.fromEntries(easternDate.formatToParts(timestamp).map(({ type, value }) => [type, value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}

function hasLeaguePlayOnDay(game, start, end) {
  const timestamps = game.sport === "pga" ? game.round_starts ?? [] : [game.start];
  return timestamps.some((timestamp) => {
    const kickoff = Date.parse(timestamp);
    return kickoff >= +start && kickoff < +end;
  });
}

function refreshLeagueSchedule() {
  const date = todayIsoLocal();
  if (leagueScheduleRequest?.date === date) return leagueScheduleRequest.promise;
  if (leagueSchedule?.date === date && Date.now() - leagueSchedule.checkedAt < 55000) return Promise.resolve();

  const start = new Date(date + "T00:00:00");
  const end = new Date(start);
  end.setDate(end.getDate() + 1);
  const easternDays = new Set([easternScheduleDate(+start), easternScheduleDate(+end - 1)]);
  const promise = Promise.allSettled([...easternDays].map(async (day) => {
    const query = new URLSearchParams({ date: day });
    for (const league of ALL_SPORTS) query.append("sport", league);
    const response = await fetch("/api/scoreboard?" + query, {
      signal: globalThis.AbortSignal?.timeout?.(20000),
    });
    if (!response.ok) throw new Error("Could not check league schedules");
    const data = await response.json();
    if (!Array.isArray(data?.games)) throw new Error("Invalid league schedule");
    return data;
  })).then((results) => {
    if (leagueScheduleRequest?.promise !== promise || date !== todayIsoLocal()) return;
    const previous = leagueSchedule?.date === date ? leagueSchedule.playing : new Set();
    const playing = new Set();
    const unavailable = new Set();
    for (const result of results) {
      if (result.status === "rejected") {
        for (const league of ALL_SPORTS) unavailable.add(league);
        continue;
      }
      for (const league of result.value.unavailable_sports ?? []) unavailable.add(league);
      for (const game of result.value.games ?? []) {
        if (hasLeaguePlayOnDay(game, start, end)) playing.add(game.sport);
      }
    }
    for (const league of unavailable) if (previous.has(league)) playing.add(league);
    leagueSchedule = { date, playing, unavailable, checkedAt: Date.now() };
    if (!unavailable.size) {
      try {
        localStorage.setItem(leagueScheduleKey, JSON.stringify({ date, midnight: +start, playing: [...playing] }));
      } catch {
        // The current tab can still use the in-memory schedule.
      }
    }
    if (state.leagueSelectionMode === "automatic") {
      const leagues = selectedScoreboardLeagues();
      const reloadEmpty = state.sport === "live" && !leagues.length && !state.visibleSports.length;
      displayScoreboardLeagues(leagues);
      if (reloadEmpty) loadGames();
    }
  }).finally(() => {
    if (leagueScheduleRequest?.promise === promise) leagueScheduleRequest = null;
  });
  leagueScheduleRequest = { date, promise };
  return promise;
}

function wireSportPicker() {
  const dialog = $("sportPicker");
  const form = $("sportPickerForm");
  const choices = [...form.querySelectorAll('input[name="sport"]')];
  const mode = form.elements.namedItem("sport-mode");
  const filters = $("sportAutoFilters");
  const include = $("sportIncludeOptions");
  const automaticChoice = form.querySelector('[value="automatic"]');

  for (const choice of choices) {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.name = "automatic-league";
    input.value = choice.value;
    label.append(input, " " + choice.closest("label").textContent.trim());
    include.append(label);
  }
  const includeChoices = [...include.querySelectorAll("input")];
  const checked = (inputs) => inputs.filter((input) => input.checked).map((input) => input.value);

  function render() {
    const automatic = mode.value === "automatic" && Boolean(preferenceSync);
    $("sportManualOptions").hidden = automatic;
    $("sportAutoOptions").hidden = !automatic;
    $("sportModeHint").textContent = automatic ? "Show only leagues with games today." : "Choose which leagues to always show.";
    const leagues = checked(includeChoices);
    $("sportIncludeCount").textContent = leagues.length === ALL_SPORTS.length ? "All leagues" : leagues.length + " selected";
    const schedule = leagueSchedule?.date === todayIsoLocal() ? leagueSchedule : null;
    const today = leagues.filter((league) => schedule?.playing.has(league)).map((league) => SPORT_LABELS[league]);
    $("sportAutoToday").textContent = today.length ? "Today’s tabs · " + today.join(", ")
      : !schedule ? "Loading leagues…"
      : leagues.some((league) => schedule.unavailable.has(league)) ? "Some league schedules are temporarily unavailable."
      : "No games today in your selected leagues.";
    const valid = (automatic ? leagues : checked(choices)).length > 0;
    $("saveSportPicker").disabled = !valid;
    $("sportPickerError").hidden = valid;
  }

  function updateDraft() {
    render();
    if (mode.value === "automatic" && preferenceSync) refreshLeagueSchedule().then(() => {
      if (dialog.open) render();
    });
  }

  $("chooseSports").addEventListener("click", () => {
    const signedIn = Boolean(preferenceSync);
    mode.value = signedIn ? state.leagueSelectionMode : "manual";
    automaticChoice.disabled = !signedIn;
    $("sportAutoSignIn").hidden = signedIn || $("accountBar")?.hidden;
    filters.open = false;
    for (const choice of choices) choice.checked = state.manualLeagues.includes(choice.value);
    for (const choice of includeChoices) choice.checked = state.automaticLeagues.includes(choice.value);
    form.elements.namedItem("game-card-view").value = state.gameCardView;
    dialog.showModal();
    updateDraft();
  });
  $("sportAutoSignIn").addEventListener("click", () => {
    dialog.close();
    $("accountAction").click();
  });
  $("editAutomaticLeagues").addEventListener("click", () => {
    $("chooseSports").click();
    filters.open = true;
    filters.querySelector("summary").focus();
  });
  $("cancelSportPicker").addEventListener("click", () => dialog.close());
  form.addEventListener("change", updateDraft);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const leagueMode = preferenceSync && mode.value === "automatic" ? "automatic" : "manual";
    const manual = checked(choices);
    const automatic = checked(includeChoices);
    if (!(leagueMode === "automatic" ? automatic : manual).length) return;

    const changes = {};
    const view = form.elements.namedItem("game-card-view").value;
    if (view !== state.gameCardView) {
      setGameCardView(view);
      changes.game_card_view = view;
    }
    if (manual.length && manual.join(",") !== state.manualLeagues.join(",")) {
      state.manualLeagues = manual;
      changes.visible_sports = manual;
    }
    if (preferenceSync && automatic.length && automatic.join(",") !== state.automaticLeagues.join(",")) {
      state.automaticLeagues = automatic;
      changes.automatic_leagues = automatic;
    }
    if (preferenceSync && leagueMode !== state.leagueSelectionMode) changes.league_selection_mode = leagueMode;
    state.leagueSelectionMode = leagueMode;
    dialog.close();
    displayScoreboardLeagues(selectedScoreboardLeagues());
    if (leagueMode === "automatic") refreshLeagueSchedule();
    if (Object.keys(changes).length) saveScoreboardPreferences(changes);
  });
}

// =====================================================
// Conference tiers (Hi-major / Mid-major)
// =====================================================
// IMPORTANT: backend returns g.away_conf / g.home_conf as objects: {id, name, short}

const HI_MAJOR_SHORTS = new Set(["ACC", "Big 12", "Big East", "Big Ten", "SEC"]);
const CFB_POWER4_CONF_IDS = new Set(["1", "4", "5", "8"]); // ACC, Big 12, Big Ten, SEC
const CFB_CONF_FILTER_ID = {
  acc: "1",
  big12: "4",
  bigten: "5",
  sec: "8",
};

function confShort(g, side) {
  const c = side === "home" ? g.home_conf : g.away_conf;
  return (c && typeof c === "object" ? (c.short || c.name || "") : "") || "";
}

function confId(g, side) {
  const c = side === "home" ? g.home_conf : g.away_conf;
  return (c && typeof c === "object" ? (c.id || "") : "") || "";
}

function isHighMajorConf(confObj) {
  if (!confObj || typeof confObj !== "object") return false;
  const s = (confObj.short || confObj.name || "").trim();
  if (!s) return false;
  return HI_MAJOR_SHORTS.has(s);
}

function gameIsHighMajor(g) {
  return isHighMajorConf(g.home_conf) || isHighMajorConf(g.away_conf);
}

function gameIsMidMajor(g) {
  // Treat unknowns as mid (keeps them visible instead of disappearing)
  const hasAny = !!(confShort(g, "home") || confShort(g, "away") || confId(g, "home") || confId(g, "away"));
  if (!hasAny) return true;
  return !gameIsHighMajor(g);
}

function gameInConferenceId(g, confIdWanted) {
  const hid = confId(g, "home");
  const aid = confId(g, "away");
  return (hid && hid === confIdWanted) || (aid && aid === confIdWanted);
}

function gameIsCfbPower4OrNotreDame(g) {
  const homeConfId = confId(g, "home");
  const awayConfId = confId(g, "away");
  if (CFB_POWER4_CONF_IDS.has(homeConfId) || CFB_POWER4_CONF_IDS.has(awayConfId)) {
    return true;
  }

  const homeName = String(g.home || "").toLowerCase();
  const awayName = String(g.away || "").toLowerCase();
  return homeName.includes("notre dame") || awayName.includes("notre dame");
}

function gameIsCfbConference(g, confIdWanted) {
  const homeConfId = confId(g, "home");
  const awayConfId = confId(g, "away");
  return homeConfId === confIdWanted || awayConfId === confIdWanted;
}

// =====================================================
// UI helpers (error/table)
// =====================================================
function clearError() {
  const el = $("error");
  if (!el) return;
  el.style.display = "none";
  el.textContent = "";
}

function formatErrorMessage(error) {
  const errStr = String(error ?? "").toLowerCase();
  
  // Network/connectivity errors
  if (errStr.includes("load failed") || errStr.includes("network") || errStr.includes("offline")) {
    return "Unable to load games — check your internet connection and try again.";
  }
  if (errStr.includes("failed to fetch") || errStr.includes("typeerror") || errStr.includes("fetch")) {
    return "Unable to connect to the server — please check your connection.";
  }
  if (errStr.includes("timeout")) {
    return "Request timed out — please try again.";
  }
  
  return String(error ?? "An error occurred. Please try again.");
}

function showError(text) {
  const el = $("error");
  if (!el) return;
  el.style.display = "block";
  el.textContent = formatErrorMessage(text);
}

function setScoreStatus(message = "", loading = false) {
  const el = $("scoreStatus");
  if (!el) return;
  if (el.textContent !== message) el.textContent = message;
  el.classList.toggle("is-loading", loading);
  el.hidden = !message;
}

function clearTableForFullLoad() {
  lastLiveSlate = null;
  const tbl = $("tbl");
  const tbody = $("tbody");
  const board = $("cardBoard");
  const count = $("countLine");
  if (tbl) tbl.style.display = "none";
  if (tbody) tbody.innerHTML = "";
  if (board) {
    board.innerHTML = "";
    board.style.display = "none";
  }
  if (count) count.textContent = "";
}

// =====================================================
// Refresh visible views at a cadence suited to the sport.
// =====================================================
function setPollingMode(mode) {
  if (state.timers.mode !== mode) {
    state.timers.mode = mode;
    state.timers.nextBoardAt = 0;
  }
  syncPollingTimer();
}

function syncPollingTimer() {
  const delay = Math.min(POLL_DELAYS[state.timers.mode] ?? Infinity, gameDetailsRefreshDelay());
  if (state.timers.tickDelay === delay) return;
  clearInterval(state.timers.poll);
  state.timers.tickDelay = delay;
  state.timers.poll = Number.isFinite(delay) ? setInterval(refreshVisibleView, delay) : null;
}

function refreshVisibleView(event) {
  if (document.hidden) return;
  const visibleAgain = event?.type === "visibilitychange";
  const requests = [refreshGameDetails(visibleAgain && Number.isFinite(gameDetailsRefreshDelay()))];
  const interval = POLL_DELAYS[state.timers.mode];
  if (!state.loading && interval && (visibleAgain || Date.now() + 50 >= state.timers.nextBoardAt)) {
    state.timers.nextBoardAt = Date.now() + interval;
    requests.push(loadGames(null, true));
  }
  return Promise.allSettled(requests);
}

// =====================================================
// Formatting + date helpers
// =====================================================
function fmtNum(v, digits = 0) {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  return Number.isFinite(n) ? n.toFixed(digits) : "—";
}

function fmtPct(v, digits = 0) {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  return Number.isFinite(n) ? `${n.toFixed(digits)}%` : "—";
}

function todayParts() {
  const d = new Date();
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return { yyyy, mm, dd };
}

function todayIsoLocal() {
  const { yyyy, mm, dd } = todayParts();
  return `${yyyy}-${mm}-${dd}`;
}

function yyyymmddFromDateInput(value) {
  return (value || "").replaceAll("-", "");
}

function addDaysToYYYYMMDD(yyyymmdd, deltaDays) {
  const yyyy = Number(yyyymmdd.slice(0, 4));
  const mm = Number(yyyymmdd.slice(4, 6));
  const dd = Number(yyyymmdd.slice(6, 8));
  const d = new Date(yyyy, mm - 1, dd);
  d.setDate(d.getDate() + deltaDays);

  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}${m}${day}`;
}

function isoFromYYYYMMDD(yyyymmdd) {
  return `${yyyymmdd.slice(0, 4)}-${yyyymmdd.slice(4, 6)}-${yyyymmdd.slice(6, 8)}`;
}

function formatLocalTime(utcIso) {
  if (!utcIso) return "";
  const d = new Date(utcIso);
  return new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" }).format(d);
}

function isFutureMode() {
  return document.documentElement.classList.contains("future");
}

// =====================================================
// Prediction display logic
// =====================================================
function winnerWP(g) {
  if (g.kp_home_wp == null) return null;
  const home = Number(g.kp_home_wp);
  if (!Number.isFinite(home)) return null;
  const away = 100 - home;
  return Math.max(home, away);
}

function fmtPred(g) {
  const st = String(g.status_state || "").toLowerCase();

  // Live or Final: use ESPN scores
  if (st === "in" || st === "post") {
    const a = (g.away_score === null || g.away_score === undefined) ? "—" : String(g.away_score);
    const h = (g.home_score === null || g.home_score === undefined) ? "—" : String(g.home_score);
    const detail = String(g.status_detail || "").trim();
    return detail ? `${a}-${h} (${detail})` : `${a}-${h}`;
  }

  // Pregame: use the Torvik projection if present
  if (g.kp_home_pred == null || g.kp_away_pred == null || g.kp_home_wp == null) return "—";

  const homeWP = Number(g.kp_home_wp);
  const awayWP = 100 - homeWP;

  if (homeWP >= 50) {
    return `${String(g.home)} ${String(g.kp_home_pred)}-${String(g.kp_away_pred)} (${fmtPct(homeWP, 0)})`;
  }
  return `${String(g.away)} ${String(g.kp_away_pred)}-${String(g.kp_home_pred)} (${fmtPct(awayWP, 0)})`;
}

function roundedThrill(game) {
  return Number.isFinite(game.kp_thrill) ? Math.round(game.kp_thrill) : NaN;
}

function thrillTier(thrill) {
  return thrill >= 70 ? "high" : thrill >= 50 ? "mid" : "low";
}

function buildThrillLabel(game) {
  const label = document.createElement("span");
  const thrill = roundedThrill(game);
  const available = Number.isFinite(thrill);
  const tier = thrillTier(thrill);
  label.className = "thrill " + tier;
  label.textContent = available ? `Thrill ${thrill}` : "Thrill —";
  return label;
}

function buildFootballTeamWithLogo(teamName, logoUrl) {
  const wrap = document.createElement("span");
  wrap.className = "cfb-team-with-logo";

  const logo = String(logoUrl || "").trim();
  if (logo) {
    const img = document.createElement("img");
    img.className = "cfb-team-logo";
    img.src = logo;
    img.alt = "";
    img.loading = "lazy";
    img.decoding = "async";
    wrap.appendChild(img);
  }

  const txt = document.createElement("span");
  txt.className = "cfb-team-label";
  txt.textContent = teamName || "—";
  wrap.appendChild(txt);

  return wrap;
}

function buildCfbMatchupBlock(g) {
  const container = document.createElement("div");
  container.className = "cfb-matchup-block";

  const awayRow = document.createElement("div");
  awayRow.className = "cfb-matchup-row";
  awayRow.appendChild(buildFootballTeamWithLogo(rankedTeamName(g, "away"), g.away_logo));

  const homeRow = document.createElement("div");
  homeRow.className = "cfb-matchup-row";
  homeRow.appendChild(buildFootballTeamWithLogo(rankedTeamName(g, "home"), g.home_logo));

  container.appendChild(awayRow);
  container.appendChild(homeRow);
  return container;
}

function keepFootballSituation(game, previous) {
  const situation = game.football_live;
  const last = previous?.football_live;
  if (!last || game.status_state !== "in" || previous.status_state !== "in" ||
      /halftime/i.test(game.status_name || "") || /halftime/i.test(game.status_detail || "") ||
      game.period !== previous.period || game.away_score !== previous.away_score || game.home_score !== previous.home_score ||
      situation?.next_action || Number.isFinite(situation?.field_percent) ||
      situation?.possession && last.possession && situation.possession !== last.possession) return game;
  const newPlay = situation?.last_play && situation.last_play !== last.last_play;
  const stoppage = /time.?out|end of (?:the )?(?:quarter|period)|two.minute/i;
  if (newPlay && ![situation.last_play, game.status_detail, game.status_name].some(text => stoppage.test(text || ""))) return game;
  return {
    ...game,
    football_live: {
      ...last, ...situation,
      ball_position: last.ball_position,
      field_percent: last.field_percent,
      down_distance: situation?.down_distance || last.down_distance,
      possession: situation?.possession || last.possession,
    },
  };
}

function footballClockText(game) {
  return [game.status_detail, game.football_live?.down_distance].filter(Boolean).join(" · ");
}

function buildFootballSituation(live, teamNames = [live.away_abbr || "Away", live.home_abbr || "Home"]) {
  const situation = document.createElement("div");
  situation.className = "football-situation";

  if (live.next_action || live.ball_position) {
    const details = document.createElement("div");
    details.className = "football-situation-details";
    if (live.next_action) {
      const next = document.createElement("strong");
      const team = teamNames[live.next_team === "away" ? 0 : 1];
      next.textContent = team + (live.next_action === "receive" ? " to receive" : " to attempt the conversion");
      details.appendChild(next);
    } else {
      const spot = document.createElement("span");
      spot.textContent = "Ball at " + live.ball_position;
      details.appendChild(spot);
    }
    situation.appendChild(details);
  }

  if (live.ball_position && Number.isFinite(live.field_percent)) {
    const field = document.createElement("div");
    field.className = "football-field";
    field.setAttribute("aria-hidden", "true");

    const ball = document.createElement("span");
    ball.className = "football-field-ball";
    ball.style.setProperty("--ball-position", live.field_percent + "%");
    field.appendChild(ball);

    const labels = document.createElement("div");
    labels.className = "football-field-labels";
    labels.setAttribute("aria-hidden", "true");
    for (const name of [teamNames[0], "50", teamNames[1]]) {
      const label = document.createElement("span");
      label.textContent = name;
      labels.appendChild(label);
    }
    situation.append(field, labels);
  }

  if (live.last_play) {
    const lastPlay = document.createElement("p");
    lastPlay.className = "football-last-play";
    const label = document.createElement("strong");
    label.textContent = "Last play ";
    lastPlay.append(label, live.last_play);
    situation.appendChild(lastPlay);
  }

  return situation;
}

function renderFootballLiveCard(card, game) {
  card.classList.add("football-live-card");
  const live = game.football_live || {};

  const header = document.createElement("div");
  header.className = "football-live-header";
  const badge = document.createElement("span");
  badge.className = "football-live-badge";
  badge.textContent = "Live";
  header.appendChild(badge);
  if (footballClockText(game)) {
    const clock = document.createElement("span");
    clock.className = "football-live-clock";
    clock.textContent = footballClockText(game);
    header.appendChild(clock);
  }

  card.append(header, buildMatchupScoreboard(game));

  if (live.next_action || live.ball_position || live.last_play) {
    card.appendChild(buildFootballSituation(live, [game.away, game.home]));
  }
  if (game.network) {
    const footer = document.createElement("div");
    footer.className = "footer";
    footer.textContent = game.network;
    card.appendChild(footer);
  }
}

function buildMatchupScoreboard(game, scores = [game.away_score, game.home_score]) {
  const board = document.createElement("span");
  board.className = "matchup-scoreboard";

  for (const [index, side] of ["away", "home"].entries()) {
    const row = document.createElement("span");
    row.className = "matchup-score-row";
    const team = document.createElement("span");
    team.className = "matchup-score-team";
    const abbreviation = game[side + "_abbr"];
    const shortName = rankedTeamName(game, side, abbreviation || game[side]) || gameTeamName(game, side);
    const fullName = gameTeamName(game, side);
    const logo = game[side + "_logo"];
    const identity = buildFootballTeamWithLogo(shortName, logo);
    const shortLabel = identity.lastElementChild;
    if (abbreviation) shortLabel.classList.add("matchup-abbreviation");
    if (shortName !== fullName) {
      identity.title = fullName;
      shortLabel.classList.add("matchup-compact-name");
      const fullLabel = document.createElement("span");
      fullLabel.className = "cfb-team-label matchup-full-name";
      fullLabel.textContent = fullName;
      identity.appendChild(fullLabel);
    }
    team.appendChild(identity);
    if (game.football_live?.possession === side) {
      const possession = document.createElement("span");
      possession.className = "football-possession";
      possession.textContent = "Possession";
      team.appendChild(possession);
    }
    if (game.status_state === "in" && game.power_play?.side === side) {
      const powerPlay = document.createElement("span");
      powerPlay.className = "matchup-power-play";
      powerPlay.textContent = "PP";
      powerPlay.setAttribute("aria-label", "Power play");
      team.appendChild(powerPlay);
    }
    row.appendChild(team);
    if (scores) {
      const score = document.createElement("strong");
      score.className = "matchup-score-value";
      score.textContent = String(scores[index] ?? "—");
      row.appendChild(score);
    }
    board.appendChild(row);
  }
  return board;
}

function appendExpandedGameFacts(card, game, sport) {
  const facts = [];
  if (game.venue) facts.push(game.venue);
  if (isGamePregame(game)) {
    if (game.kp_found && Number.isFinite(game.kp_home_wp)) {
      const favored = gameTeamName(game, game.kp_home_wp >= 50 ? "home" : "away");
      facts.push(favored + " · " + fmtPct(winnerWP(game)) + " to win");
    }
    if (Number.isFinite(game.pregame_odds?.total)) facts.push("O/U " + game.pregame_odds.total);
  }
  if (game.match_round && !["cfb", "mch", "wvb"].includes(sport)) facts.push(game.match_round);
  if (!facts.length) return;

  const details = document.createElement("span");
  details.className = "expanded-game-facts";
  for (const fact of facts) {
    const line = document.createElement("span");
    line.textContent = fact;
    details.appendChild(line);
  }
  card.appendChild(details);
}

function appendCollegeBasketballMatchup(card, game, started) {
  if (started) {
    card.appendChild(buildMatchupScoreboard(game));
    return;
  }

  const projected = isGamePregame(game) && game.kp_found &&
    game.kp_away_pred != null && game.kp_home_pred != null;
  const scores = projected ? [game.kp_away_pred, game.kp_home_pred] : null;
  const board = buildMatchupScoreboard(game, scores);
  if (projected) {
    board.classList.add("matchup-scoreboard-projected");
    const label = document.createElement("span");
    label.className = "matchup-projection-label";
    label.textContent = "Projected score";
    board.prepend(label);
  }
  card.appendChild(board);
}

// =====================================================
// Live-first sorting helpers
// =====================================================
function isLiveGame(g) {
  return String(g.status_state || "").toLowerCase() === "in" || g.status === "live";
}

function isMlbLiveGame(g) {
  const stateVal = String(g?.state || "").toLowerCase();
  if (stateVal === "in" || stateVal === "live") return true;

  const statusVal = String(g?.status || "").toLowerCase();
  if (statusVal.includes("top") || statusVal.includes("bottom") || statusVal.includes("mid") || statusVal.includes("live")) {
    return true;
  }

  return !!g?.live?.inning_text;
}

function parseClockToSeconds(clockVal) {
  // Backend currently sends numeric seconds (e.g., 597 for 9:57).
  // ESPN-style strings ("9:57") are also supported.
  if (clockVal === null || clockVal === undefined || clockVal === "") return Number.POSITIVE_INFINITY;

  // Numeric seconds
  if (typeof clockVal === "number") {
    return Number.isFinite(clockVal) ? Math.max(0, Math.floor(clockVal)) : Number.POSITIVE_INFINITY;
  }

  // String "m:ss"
  if (typeof clockVal === "string") {
    const parts = clockVal.trim().split(":").map((x) => parseInt(x, 10));
    if (parts.length !== 2 || parts.some((n) => !Number.isFinite(n))) return Number.POSITIVE_INFINITY;
    const [m, s] = parts;
    return (m * 60) + s;
  }

  return Number.POSITIVE_INFINITY;
}

function liveRemainingSeconds(g) {
  const clockSec = parseClockToSeconds(g.clock);
  if (!Number.isFinite(clockSec)) return Number.POSITIVE_INFINITY;

  const p = Number(g.period || g.status_period || 0);
  if (state.sport === "nfl" || state.sport === "cfb") {
    const quartersRemaining = Math.max(0, 4 - Math.max(1, p));
    return quartersRemaining * 15 * 60 + clockSec;
  }

  const HALF_SEC = 20 * 60;
  if (p <= 1) return HALF_SEC + clockSec;
  if (p === 2) return clockSec;

  const otNumber = Math.max(1, p - 2);
  return clockSec + (otNumber - 1) * 0.001;
}

// =====================================================
// Sorting
// =====================================================
function getSortValue(g, key) {
  if (key === "time") {
    if (!g.start_utc) return null;
    const t = Date.parse(g.start_utc);
    return Number.isFinite(t) ? t : null;
  }
  if (key === "kp") return winnerWP(g);
  if (key === "thrill") {
    const n = g.kp_thrill ?? NaN;
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

function compareNormal(a, b) {
  const { key: sortKey, dir: sortDir } = state.sort;

  if (sortKey === "time") {
    const at = getSortValue(a, "time");
    const bt = getSortValue(b, "time");

    if (at == null && bt == null) return 0;
    if (at == null) return 1;
    if (bt == null) return -1;

    if (at !== bt) return at - bt;

    const av = getSortValue(a, "thrill");
    const bv = getSortValue(b, "thrill");

    if (av == null && bv == null) return 0;
    if (av == null) return 1;
    if (bv == null) return -1;

    return bv - av;
  }

  const dir = sortDir === "asc" ? 1 : -1;

  const av = getSortValue(a, sortKey);
  const bv = getSortValue(b, sortKey);

  if (av == null && bv == null) return 0;
  if (av == null) return 1;
  if (bv == null) return -1;

  if (av < bv) return -1 * dir;
  if (av > bv) return 1 * dir;
  return 0;
}

function compareWithLiveOverride(a, b) {
  const aLive = isLiveGame(a);
  const bLive = isLiveGame(b);

  if (aLive !== bLive) return aLive ? -1 : 1;

  if (aLive && bLive) {
    const ar = liveRemainingSeconds(a);
    const br = liveRemainingSeconds(b);
    if (ar !== br) return ar - br;

    const at = getSortValue(a, "thrill");
    const bt = getSortValue(b, "thrill");
    if (at != null || bt != null) {
      if (at == null) return 1;
      if (bt == null) return -1;
      if (at !== bt) return bt - at;
    }
    return compareNormal(a, b);
  }

  return compareNormal(a, b);
}

function sortGames(games) {
  return [...games].sort(compareWithLiveOverride);
}

function setHeaderLabels() {
  const thTime = document.querySelector('th[data-sort="time"]');
  const thKp = document.querySelector('th[data-sort="kp"]');
  const thThrill = document.querySelector('th[data-sort="thrill"]');

  if (thTime) thTime.textContent = "Start (Local)";
  if (thKp) thKp.textContent = "Projection";
  if (thThrill) thThrill.textContent = "Thrill";

  const arrow = state.sort.dir === "asc" ? " ▲" : " ▼";
  if (state.sort.key === "time" && thTime) thTime.textContent += arrow;
  if (state.sort.key === "kp" && thKp) thKp.textContent += arrow;
  if (state.sort.key === "thrill" && thThrill) thThrill.textContent += arrow;
}

// =====================================================
// Rendering
// =====================================================
function renderTable(games) {
  const tbody = $("tbody");
  if (!tbody) return;

  tbody.innerHTML = "";

  for (const g of games) {
    const tr = document.createElement("tr");

    const start = document.createElement("td");
    start.className = "nowrap";
    start.textContent = formatLocalTime(g.start_utc);
    tr.appendChild(start);

    const matchup = document.createElement("td");
    matchup.className = "matchup";

    const href = g.url || "";
    const hasTeamLogos = !!(g.away_logo || g.home_logo);

    if (state.sport === "cfb" && hasTeamLogos) {
      const matchupBlock = buildCfbMatchupBlock(g);
      if (href) {
        const a = document.createElement("a");
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.appendChild(matchupBlock);
        matchup.appendChild(a);
      } else {
        matchup.appendChild(matchupBlock);
      }
    } else {
      if (href) {
        const a = document.createElement("a");
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = `${rankedTeamName(g, "away")} @ ${rankedTeamName(g, "home")}`;
        matchup.appendChild(a);
      } else {
        matchup.textContent = `${rankedTeamName(g, "away")} @ ${rankedTeamName(g, "home")}`;
      }
    }
    tr.appendChild(matchup);

    const network = document.createElement("td");
    network.className = "network";
    network.textContent = g.network || "";
    tr.appendChild(network);

    const kp = document.createElement("td");
    kp.className = "kp";
    kp.textContent = fmtPred(g);
    tr.appendChild(kp);

    const thrill = document.createElement("td");
    const score = roundedThrill(g);
    thrill.className = "thrill " + thrillTier(score);
    thrill.textContent = Number.isFinite(score) ? String(score) : "—";
    tr.appendChild(thrill);

    tbody.appendChild(tr);
  }

  const tbl = $("tbl");
  if (tbl) tbl.style.display = "table";
}

function renderCards(games) {
  const board = $("cardBoard");
  if (!board) return;

  const focusKey = focusedGameDetailsKey(board);
  const date = $("datePicker")?.value || todayIsoLocal();
  const futureMode = isFutureMode();
  const isFootball = state.sport === "nfl" || state.sport === "cfb";
  const isCollegeBasketball = state.sport === "cbb";
  const isVolleyball = state.sport === "wvb";
  const showsLiveScoreboard = state.sport === "nba" || HOCKEY_SPORTS.has(state.sport) || isVolleyball;

  if (!games.length) {
    const sportLabel = SPORT_LABELS[state.sport];
    board.innerHTML = `<div class="muted">No ${sportLabel} games for this date.</div>`;
    board.style.display = "block";
    const tbl = $("tbl");
    if (tbl) tbl.style.display = "none";
    restoreGameDetailsFocus(focusKey);
    return;
  }

  const nflDayFormat = state.sport === "nfl"
    ? new Intl.DateTimeFormat(undefined, { weekday: "long", month: "short", day: "numeric" })
    : null;
  let previousDay = null;
  const content = document.createDocumentFragment();
  for (const g of games) {
    if (nflDayFormat && g.game_date !== previousDay) {
      const heading = document.createElement("h2");
      heading.className = "nfl-week-day";
      heading.dataset.scoreboardHeading = g.game_date || "tbd";
      heading.textContent = g.game_date ? nflDayFormat.format(new Date(g.game_date + "T12:00:00")) : "Date TBD";
      content.appendChild(heading);
      previousDay = g.game_date;
    }
    const card = document.createElement("article");
    card.className = "game-card";
    if (g.event_id) card.dataset.scoreboardGame = state.sport + ":" + g.event_id;
    addGameDetailsTrigger(card, state.sport, g.game_date || date, g);

    // Default game state classes (used by your existing CSS)
    let stateCls = "upcoming";
    let statusText = formatLocalTime(g.start_utc);
    if (nflDayFormat && (!g.start_utc || /^(?:TBA|TBD)$/i.test(g.status_detail || ""))) statusText = "Time TBD";

    if (g.status === "final") {
      stateCls = "final";
      statusText = "Final";
    } else if (g.status === "live") {
      stateCls = "live";
      statusText = "LIVE";
    } else if (String(g.status_state || "").toLowerCase() === "post") {
      stateCls = "final";
      statusText = "Final";
    } else if (String(g.status_state || "").toLowerCase() === "in") {
      stateCls = "live";
      statusText = "LIVE";
    }

    if (isCollegeBasketball && stateCls === "live" && g.status_detail?.trim()) {
      statusText = /^live$/i.test(g.status_detail.trim()) ? "Live" : "Live · " + g.status_detail.trim();
    } else if ((isCollegeBasketball || showsLiveScoreboard) && stateCls !== "upcoming") {
      statusText = g.status_detail || statusText;
    }
    card.classList.add(stateCls);

    if (isFootball && !futureMode && stateCls === "live") {
      renderFootballLiveCard(card, g);
      appendExpandedGameFacts(card, g, state.sport);
      content.appendChild(card);
      continue;
    }

    // Future games use compact schedule tiles.
    if (futureMode) {
      const statusDetail = String(g.status_detail || "").toLowerCase();
      const kickoffText = (statusDetail.includes("tba") || !g.start_utc)
        ? "TBA"
        : (formatLocalTime(g.start_utc) || "TBA");

      if (isCollegeBasketball) {
        card.classList.add("future-cbb-card");

        const head = document.createElement("div");
        head.className = "future-cbb-head";

        const badge = document.createElement("span");
        badge.className = "badge";
        badge.innerHTML = '<span class="dot"></span>Upcoming';

        const timeChip = document.createElement("span");
        timeChip.className = "future-cbb-time";
        timeChip.textContent = kickoffText;

        head.appendChild(badge);
        head.appendChild(timeChip);

        const meta = document.createElement("div");
        meta.className = "meta-row";

        const network = document.createElement("span");
        network.className = "network";
        network.textContent = g.network || "No TV listed";
        meta.append(buildThrillLabel(g), network);

        card.appendChild(head);
        appendCollegeBasketballMatchup(card, g, stateCls !== "upcoming");
        appendPregameSpread(card, state.sport, g);
        appendExpandedGameFacts(card, g, state.sport);
        card.appendChild(meta);

        content.appendChild(card);
        continue;
      }

      // Non-CBB sports keep the compact schedule tile format.
      const badge = document.createElement("div");
      badge.className = "badge";
      badge.innerHTML = '<span class="dot"></span>Upcoming';

      const meta = document.createElement("div");
      meta.className = "meta-row";

      const time = document.createElement("span");
      time.className = "time";
      time.textContent = kickoffText;

      const network = document.createElement("span");
      network.className = "network";
      network.textContent = g.network || "";

      meta.appendChild(time);
      meta.appendChild(network);

      card.appendChild(badge);
      card.appendChild(buildMatchupScoreboard(g, null));
      appendPregameSpread(card, state.sport, g);
      if (isVolleyball || state.sport === "cfb" || state.sport === "mch") appendGameContext(card, g, state.sport);
      appendExpandedGameFacts(card, g, state.sport);
      card.appendChild(meta);

      content.appendChild(card);
      continue;
    }

    // NORMAL MODE: your existing content
    const status = document.createElement("div");
    status.className = "status";
    status.textContent = statusText;

    const footer = document.createElement("div");
    footer.className = "footer";

    if (isCollegeBasketball) {
      footer.classList.add("cbb-card-footer");
      footer.appendChild(buildThrillLabel(g));
    }

    const network = document.createElement("span");
    network.textContent = g.network || "";
    footer.appendChild(network);

    card.appendChild(status);
    if (isCollegeBasketball) {
      appendCollegeBasketballMatchup(card, g, stateCls !== "upcoming");
    } else {
      card.appendChild(buildMatchupScoreboard(g, stateCls === "upcoming" ? null : undefined));
    }
    if (isVolleyball || state.sport === "cfb" || state.sport === "mch") appendGameContext(card, g, state.sport);

    // Show probable starting pitchers for upcoming games when available
    const probDiv = document.createElement("div");
    probDiv.className = "sub mlb-probables";
    const awayProb = g.away?.probable?.name || g.away_probable?.name || g.away?.probable || "";
    const homeProb = g.home?.probable?.name || g.home_probable?.name || g.home?.probable || "";
    if ((awayProb || homeProb) && g.state !== "in" && g.state !== "post") {
      const awayLabel = awayProb || "TBA";
      const homeLabel = homeProb || "TBA";
      probDiv.textContent = `Probables: ${awayLabel} vs ${homeLabel}`;
      card.appendChild(probDiv);
    }
    appendPregameSpread(card, state.sport, g);
    appendExpandedGameFacts(card, g, state.sport);
    card.appendChild(footer);

    content.appendChild(card);
  }

  updateScoreboardCards(board, content);
  board.style.display = "grid";
  restoreGameDetailsFocus(focusKey);

  const tbl = $("tbl");
  if (tbl) tbl.style.display = "none";
}

function mlbHrefFromGame(game) {
  const direct = String(game?.url || "").trim();
  if (direct) return direct;

  const eventId = String(game?.id || "").trim();
  return eventId ? `https://www.espn.com/mlb/game/_/gameId/${eventId}` : "";
}

function channelTextFromGame(game) {
  const channels = Array.isArray(game?.channels)
    ? game.channels
        .filter(Boolean)
        .filter((c) => {
          const raw = String(c).trim().toLowerCase();
          const compact = raw.replace(/[^a-z0-9]/g, "");
          if (compact === "mlbtv") return false;
          if (compact.includes("espnunlimited") || compact.includes("espnunlmtd")) return false;
          return true;
        })
    : [];
  return channels.join(", ");
}

function buildBasesGraphic(live) {
  const wrap = document.createElement("div");
  wrap.className = "bases";

  const diamond = document.createElement("div");
  diamond.className = "diamond";

  const first = document.createElement("span");
  first.className = `base first${live?.on_first ? " on" : ""}`;
  first.setAttribute("aria-label", `1st base ${live?.on_first ? "occupied" : "empty"}`);

  const second = document.createElement("span");
  second.className = `base second${live?.on_second ? " on" : ""}`;
  second.setAttribute("aria-label", `2nd base ${live?.on_second ? "occupied" : "empty"}`);

  const third = document.createElement("span");
  third.className = `base third${live?.on_third ? " on" : ""}`;
  third.setAttribute("aria-label", `3rd base ${live?.on_third ? "occupied" : "empty"}`);

  const plate = document.createElement("span");
  plate.className = "base plate";

  diamond.appendChild(first);
  diamond.appendChild(second);
  diamond.appendChild(third);
  diamond.appendChild(plate);
  wrap.appendChild(diamond);
  return wrap;
}

function demoLiveMlbGame() {
  return {
    id: "demo-live",
    url: "",
    startTime: new Date().toISOString(),
    state: "in",
    status: "Top 7th",
    channels: ["ESPN"],
    away: { abbr: "NYY", name: "Yankees", score: 4 },
    home: { abbr: "BOS", name: "Red Sox", score: 3 },
    live: {
      inning: 7,
      inning_half: "Top",
      inning_text: "Top 7",
      outs: 1,
      balls: 2,
      strikes: 1,
      on_first: true,
      on_second: false,
      on_third: true,
      batter: { id: "demo-batter", name: "Aaron Judge" },
      pitcher: { id: "demo-pitcher", name: "Kenley Jansen" },
    },
  };
}

function shouldShowDemoLiveCard() {
  try {
    const q = new URLSearchParams(window.location.search);
    return q.get("demoLiveCard") === "1";
  } catch {
    return false;
  }
}

function enrichMlbLiveContext(prevGames, nextGames) {
  const prevById = new Map((prevGames || []).map((g) => [String(g?.id || ""), g]));

  return (nextGames || []).map((g) => {
    if (String(g?.state || "").toLowerCase() !== "in") return g;

    const live = { ...(g.live || {}) };
    const prevLive = prevById.get(String(g?.id || ""))?.live || {};
    const isBetween = isBetweenInningsStatus(g?.status);

    const dueUp = Array.isArray(live.due_up) ? live.due_up.filter((p) => p && p.name) : [];
    const prevDueUp = Array.isArray(prevLive.due_up) ? prevLive.due_up.filter((p) => p && p.name) : [];

    if (isBetween && !dueUp.length && prevDueUp.length) {
      live.due_up = prevDueUp;
    }

    if ((!live.batter || !live.batter.name) && dueUp.length) {
      live.batter = dueUp[0];
    }

    if (isBetween && (!live.batter || !live.batter.name)) {
      const currentDue = Array.isArray(live.due_up) ? live.due_up.filter((p) => p && p.name) : [];
      if (currentDue.length) {
        live.batter = currentDue[0];
      } else if (prevLive?.batter?.name) {
        live.batter = prevLive.batter;
      }
    }

    // During inning breaks ESPN can omit pitcher; keep last known live pitcher.
    if ((!live.pitcher || !live.pitcher.name) && prevLive?.pitcher?.name) {
      live.pitcher = prevLive.pitcher;
    }

    return { ...g, live };
  });
}

function isBetweenInningsStatus(status) {
  const s = String(status || "").toLowerCase();
  return s.includes("middle") || s.includes("end");
}

function lastNameFromFullName(name) {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "";

  const last = parts[parts.length - 1].replace(/\./g, "").toUpperCase();
  const suffixes = new Set(["JR", "SR", "II", "III", "IV", "V"]);

  if (parts.length >= 2 && suffixes.has(last)) {
    return `${parts[parts.length - 2]} ${parts[parts.length - 1]}`;
  }

  return parts[parts.length - 1];
}

function formatMlbStatusLabel(rawStatus) {
  const txt = String(rawStatus || "").trim();
  if (!txt) return "";

  const m = txt.match(/^(top|bottom)\s+(.+)$/i);
  if (!m) return txt;

  const arrow = m[1].toLowerCase() === "top" ? "↑" : "↓";
  return `${arrow} ${m[2]}`;
}

function buildMlbLiveStatusMeta(game, live) {
  const wrap = document.createElement("div");
  wrap.className = "mlb-live-status-meta";

  if (isMlbLateCloseGame(game)) {
    const closeChip = document.createElement("span");
    closeChip.className = "mlb-live-chip close-game";
    closeChip.textContent = "Close Game";
    wrap.appendChild(closeChip);
  }

  if (isMlbRispGame(game)) {
    const rispChip = document.createElement("span");
    rispChip.className = "mlb-live-chip risp";
    rispChip.textContent = "RISP";
    wrap.appendChild(rispChip);
  }

  const inningChip = document.createElement("span");
  inningChip.className = "mlb-live-chip inning";
  inningChip.textContent = formatMlbStatusLabel(live?.inning_text || game?.status || "LIVE");
  wrap.appendChild(inningChip);

  if (!isBetweenInningsStatus(game?.status)) {
    const balls = Number.isFinite(Number(live?.balls)) ? Number(live.balls) : "-";
    const strikes = Number.isFinite(Number(live?.strikes)) ? Number(live.strikes) : "-";
    const outs = Number.isFinite(Number(live?.outs)) ? Number(live.outs) : "-";

    const countChip = document.createElement("span");
    countChip.className = "mlb-live-chip";
    countChip.textContent = `Count ${balls}-${strikes}`;

    const outsChip = document.createElement("span");
    outsChip.className = "mlb-live-chip outs";
    outsChip.textContent = `Outs ${outs}`;

    wrap.appendChild(countChip);
    wrap.appendChild(outsChip);
  }

  return wrap;
}

function mlbStateSortRank(state) {
  const s = String(state || "").toLowerCase();
  if (s === "in") return 0;
  if (s === "post") return 1;
  if (s === "pre") return 2;
  return 3;
}

function isMlbCompletedFinal(game) {
  if (String(game?.state || "").toLowerCase() !== "post") return false;

  // ESPN marks postponed/canceled games as state=post but completed=false.
  if (game?.completed === false) return false;

  const statusText = String(game?.status || "").toLowerCase();
  if (statusText.includes("postponed") || statusText.includes("canceled") || statusText.includes("cancelled")) {
    return false;
  }

  return true;
}

function isMlbPostponedGame(game) {
  return String(game?.state || "").toLowerCase() === "post" && !isMlbCompletedFinal(game);
}

function mlbLiveHalfRank(game) {
  const half = String(game?.live?.inning_half || "").toLowerCase();
  if (half === "bottom") return 3;
  if (half === "middle") return 2;
  if (half === "top") return 1;
  if (half === "end") return 0;
  return 0;
}

function mlbLiveProgressScore(game) {
  const inning = mlbInningNumber(game);
  const safeInning = Number.isFinite(inning) ? inning : 0;
  return (safeInning * 10) + mlbLiveHalfRank(game);
}

function mlbInningNumber(game) {
  const direct = Number(game?.live?.inning);
  if (Number.isFinite(direct) && direct > 0) return direct;

  const text = String(game?.live?.inning_text || game?.status || "");
  const m = text.match(/(\d{1,2})(?:st|nd|rd|th)?/i);
  if (!m) return 0;
  const n = Number(m[1]);
  return Number.isFinite(n) ? n : 0;
}

function isMlbLateCloseGame(game) {
  if (String(game?.state || "").toLowerCase() !== "in") return false;
  const inning = mlbInningNumber(game);
  if (inning < 7) return false;

  const awayScore = Number(game?.away?.score);
  const homeScore = Number(game?.home?.score);
  if (!Number.isFinite(awayScore) || !Number.isFinite(homeScore)) return false;

  return Math.abs(awayScore - homeScore) < 3;
}

function isMlbRispGame(game) {
  if (String(game?.state || "").toLowerCase() !== "in") return false;
  return !!(game?.live?.on_second || game?.live?.on_third);
}

function teamAbbrForDecision(game, decision) {
  const teamId = String(decision?.team_id || "");
  if (!teamId) return "";
  if (String(game?.away?.id || "") === teamId) return game?.away?.abbr || game?.away?.name || "";
  if (String(game?.home?.id || "") === teamId) return game?.home?.abbr || game?.home?.name || "";
  return "";
}

function formatDecisionLine(game, label, decision) {
  if (!decision || !decision.name) return "";
  const teamAbbr = teamAbbrForDecision(game, decision);
  const rec = decision.record ? ` (${decision.record})` : "";
  const teamPrefix = teamAbbr ? `${teamAbbr} ` : "";
  return `${label}: ${teamPrefix}${decision.name}${rec}`;
}

// MLB cards (reuses .game-card styling)
function renderMlbCards(games) {
  const board = $("cardBoard");
  if (!board) return;

  const focusKey = focusedGameDetailsKey(board);
  const date = $("datePicker")?.value || todayIsoLocal();
  const sorted = [...(games || [])].sort((a, b) => {
    const rankA = isMlbPostponedGame(a)
      ? 3
      : (isMlbCompletedFinal(a) ? 1 : mlbStateSortRank(a?.state));
    const rankB = isMlbPostponedGame(b)
      ? 3
      : (isMlbCompletedFinal(b) ? 1 : mlbStateSortRank(b?.state));
    const rankDiff = rankA - rankB;
    if (rankDiff !== 0) return rankDiff;

    if (String(a?.state || "").toLowerCase() === "in" && String(b?.state || "").toLowerCase() === "in") {
      const aLateClose = isMlbLateCloseGame(a);
      const bLateClose = isMlbLateCloseGame(b);
      if (aLateClose !== bLateClose) return aLateClose ? -1 : 1;

      const aRisp = isMlbRispGame(a);
      const bRisp = isMlbRispGame(b);
      if (aRisp !== bRisp) return aRisp ? -1 : 1;

      const progressDiff = mlbLiveProgressScore(b) - mlbLiveProgressScore(a);
      if (progressDiff !== 0) return progressDiff;
    }

    return String(a?.startTime || "").localeCompare(String(b?.startTime || ""));
  });
  if (shouldShowDemoLiveCard() && !sorted.some((g) => g.state === "in")) {
    sorted.unshift(demoLiveMlbGame());
  }

  if (!sorted.length) {
    board.innerHTML = `<div class="muted">No MLB games for this date.</div>`;
    board.style.display = "block";
    const tbl = $("tbl");
    if (tbl) tbl.style.display = "none";
    restoreGameDetailsFocus(focusKey);
    return;
  }

  const content = document.createDocumentFragment();
  for (const g of sorted) {
    const card = document.createElement("div");
    card.className = "game-card";
    if (g.id) card.dataset.scoreboardGame = "mlb:" + g.id;

    const isFinal = isMlbCompletedFinal(g);
    const isPostponed = isMlbPostponedGame(g);

    let cls = "upcoming";
    if (isFinal) cls = "final";
    else if (g.state === "in") cls = "live";
    card.classList.add(cls);
    if (isPostponed) card.classList.add("postponed");

    const away = g.away?.abbr || g.away?.name || "—";
    const home = g.home?.abbr || g.home?.name || "—";

    const href = mlbHrefFromGame(g);
    const channelText = channelTextFromGame(g);
    const detailsGame = {
      event_id: g.id, url: href, away, home,
      away_full_name: g.away?.name, home_full_name: g.home?.name,
      away_abbr: g.away?.abbr, home_abbr: g.home?.abbr, venue: g.venue,
      away_score: g.away?.score, home_score: g.home?.score,
      away_logo: g.away?.logo, home_logo: g.home?.logo,
      status_state: g.state, status_name: g.status_name, status_detail: g.status,
      start_utc: g.startTime, network: channelText, pregame_odds: g.pregame_odds,
    };
    const opensDetails = !isPostponed && addGameDetailsTrigger(card, "mlb", date, detailsGame);
    const status = document.createElement("div");
    status.className = "status";
    if (g.state === "in") {
      status.classList.add("mlb-live-status");
      status.replaceChildren(buildMlbLiveStatusMeta(g, g.live || {}));
    } else if (isFinal) {
      status.textContent = "Final";
    } else {
      status.textContent = String(g.state || "").toLowerCase() === "post"
        ? (g.status || "Postponed")
        : (formatLocalTime(g.startTime) || "");
      if (isPostponed) status.classList.add("mlb-postponed-status");
    }

    const matchup = buildMatchupScoreboard(detailsGame, isFinal || g.state === "in" ? undefined : null);
    card.appendChild(status);
    if (href && !opensDetails) {
      const link = document.createElement("a");
      link.href = href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.className = "matchup-scoreboard-link";
      link.appendChild(matchup);
      card.appendChild(link);
    } else {
      card.appendChild(matchup);
    }
    if (!isPostponed) appendPregameSpread(card, "mlb", detailsGame);
    appendExpandedGameFacts(card, detailsGame, "mlb");

    // Live details block
    if (g.state === "in") {
      const live = g.live || {};
      const liveMeta = document.createElement("div");
      liveMeta.className = "mlb-live-meta";

      const people = document.createElement("div");
      people.className = "mlb-live-people";
      const batterName = live?.batter?.name || "TBA";
      const pitcherName = live?.pitcher?.name || "TBA";
      const dueUpNames = (Array.isArray(live?.due_up) ? live.due_up : [])
        .map((p) => p?.name)
        .filter(Boolean)
        .slice(0, 3);
      const dueUpLastNames = dueUpNames.map(lastNameFromFullName).filter(Boolean);

      if (isBetweenInningsStatus(g.status)) {
        const betweenInningsDue = dueUpLastNames.length
          ? dueUpLastNames.join(", ")
          : (batterName !== "TBA" ? lastNameFromFullName(batterName) : "TBA");
        const dueLine = document.createElement("div");
        dueLine.className = "sub mlb-person-line";
        dueLine.textContent = `Due up: ${betweenInningsDue}`;
        people.appendChild(dueLine);
      } else if (dueUpNames.length) {
        const dueLine = document.createElement("div");
        dueLine.className = "sub mlb-person-line";
        dueLine.textContent = `Due up: ${dueUpLastNames.join(", ")}`;
        people.appendChild(dueLine);

        const batterLine = document.createElement("div");
        batterLine.className = "sub mlb-person-line";
        batterLine.textContent = `Batter: ${batterName}`;
        people.appendChild(batterLine);

        const pitcherLine = document.createElement("div");
        pitcherLine.className = "sub mlb-person-line";
        pitcherLine.textContent = `Pitcher: ${pitcherName}`;
        people.appendChild(pitcherLine);
      } else {
        const batterLine = document.createElement("div");
        batterLine.className = "sub mlb-person-line";
        batterLine.textContent = `Batter: ${batterName}`;
        people.appendChild(batterLine);

        const pitcherLine = document.createElement("div");
        pitcherLine.className = "sub mlb-person-line";
        pitcherLine.textContent = `Pitcher: ${pitcherName}`;
        people.appendChild(pitcherLine);
      }

      liveMeta.appendChild(buildBasesGraphic(live));
      liveMeta.appendChild(people);
      card.appendChild(liveMeta);
    }

    // Show probable starting pitchers for upcoming MLB games when available
    const probDiv = document.createElement("div");
    probDiv.className = "sub mlb-probables";
    const awayProb = g.away_probable?.name || g.away?.probable?.name || g.away?.probable || "";
    const homeProb = g.home_probable?.name || g.home?.probable?.name || g.home?.probable || "";
    if ((awayProb || homeProb) && g.state !== "in" && g.state !== "post") {
      const awayLabel = awayProb || "TBA";
      const homeLabel = homeProb || "TBA";

      const title = document.createElement("div");
      title.className = "mlb-probables-title";
      title.textContent = "Probables";

      const awayLine = document.createElement("div");
      awayLine.className = "mlb-probable-line";
      const awayTeam = document.createElement("span");
      awayTeam.className = "mlb-probable-team";
      awayTeam.textContent = away;
      const awayPitcher = document.createElement("span");
      awayPitcher.className = "mlb-probable-pitcher";
      awayPitcher.textContent = awayLabel;
      awayLine.appendChild(awayTeam);
      awayLine.appendChild(awayPitcher);

      const homeLine = document.createElement("div");
      homeLine.className = "mlb-probable-line";
      const homeTeam = document.createElement("span");
      homeTeam.className = "mlb-probable-team";
      homeTeam.textContent = home;
      const homePitcher = document.createElement("span");
      homePitcher.className = "mlb-probable-pitcher";
      homePitcher.textContent = homeLabel;
      homeLine.appendChild(homeTeam);
      homeLine.appendChild(homePitcher);

      probDiv.appendChild(title);
      probDiv.appendChild(awayLine);
      probDiv.appendChild(homeLine);
      card.appendChild(probDiv);
    }

    // Show winning/losing/save pitcher info for final games when available
    if (isFinal && g.decisions) {
      const decDiv = document.createElement("div");
      decDiv.className = "sub mlb-decisions";

      const wLine = formatDecisionLine(g, "W", g.decisions.winning);
      const lLine = formatDecisionLine(g, "L", g.decisions.losing);
      const sLine = formatDecisionLine(g, "S", g.decisions.save);

      if (wLine) {
        const row = document.createElement("div");
        row.className = "mlb-decision-line";
        row.textContent = wLine;
        decDiv.appendChild(row);
      }
      if (lLine) {
        const row = document.createElement("div");
        row.className = "mlb-decision-line";
        row.textContent = lLine;
        decDiv.appendChild(row);
      }
      if (sLine) {
        const row = document.createElement("div");
        row.className = "mlb-decision-line";
        row.textContent = sLine;
        decDiv.appendChild(row);
      }

      if (decDiv.childElementCount > 0) {
        card.appendChild(decDiv);
      }
    }

    const footer = document.createElement("div");
    footer.className = "footer";
    const channel = document.createElement("span");
    channel.className = "mlb-channel";
    channel.textContent = channelText || "";
    const stateText = document.createElement("span");
    stateText.className = "mlb-state-text";
    stateText.textContent = g.state === "in" ? "LIVE" : "";
    footer.appendChild(channel);
    footer.appendChild(stateText);
    card.appendChild(footer);

    content.appendChild(card);
  }

  updateScoreboardCards(board, content);
  board.style.display = "grid";
  restoreGameDetailsFocus(focusKey);

  const tbl = $("tbl");
  if (tbl) tbl.style.display = "none";
}

// =====================================================
// Conference dropdown (Hi/Mid + conferences present that day)
// Requires: <select id="confFilter"></select> in HTML (safe no-op if missing)
// =====================================================
function buildConferenceOptions() {
  const sel = $("confFilter");
  if (!sel) return;

  const filters = state.filters[state.sport];
  const prev = filters.confChoice;
  const previousLabel = sel.selectedOptions[0]?.value === prev
    ? sel.selectedOptions[0].textContent : "";

  if (state.sport === "cfb") {
    sel.innerHTML = "";
    sel.appendChild(new Option("All games", ""));
    sel.appendChild(new Option("Power 4", "p4"));
    sel.appendChild(new Option("ACC", "p4:acc"));
    sel.appendChild(new Option("Big Ten", "p4:bigten"));
    sel.appendChild(new Option("Big 12", "p4:big12"));
    sel.appendChild(new Option("SEC", "p4:sec"));
    sel.appendChild(new Option("Non Power 4", "nonp4"));

    const allowedValues = new Set(Array.from(sel.options).map((o) => o.value));
    if (prev && allowedValues.has(prev)) {
      sel.value = prev;
    } else {
      sel.value = "";
      filters.confChoice = "";
    }
    return;
  }

  // Collect conferences that appear today
  const idToLabel = new Map(); // id -> label (short preferred)
  for (const g of state.games) {
    for (const side of ["away", "home"]) {
      const c = side === "home" ? g.home_conf : g.away_conf;
      if (!c || typeof c !== "object") continue;

      const id = String(c.id || "").trim();
      if (!id) continue;

      const label = (c.short || c.name || "").trim() || id;
      if (!idToLabel.has(id)) idToLabel.set(id, label);
    }
  }

  // Sort conferences alphabetically by label
  const confs = Array.from(idToLabel.entries())
    .map(([id, label]) => ({ id, label }))
    .sort((a, b) => a.label.localeCompare(b.label));

  const choices = [["Top 25", "top25"], ["All games", ""]];
  if (state.games.some(gameIsHighMajor)) choices.push(["High Major", "hi"]);
  if (state.games.some(gameIsMidMajor)) choices.push(["Mid Major", "mid"]);
  if (confs.length) {
    choices.push(["──────────", "__sep__"]);
    for (const c of confs) choices.push([c.label, `conf:${c.id}`]);
  }

  // Keep a saved filter selectable when that conference has no games on this date.
  if (prev && !choices.some(([, value]) => value === prev)) {
    if (preferenceSync) {
      const label = previousLabel || { hi: "High Major", mid: "Mid Major" }[prev] || "Saved conference";
      choices.push([label, prev]);
    } else {
      filters.confChoice = "";
    }
  }

  // Replacing options or reassigning the value resets the open iOS picker.
  const unchanged = sel.options.length === choices.length && choices.every(([label, value], i) => {
    const option = sel.options[i];
    return option.value === value && option.text === label;
  });
  if (!unchanged) {
    sel.innerHTML = "";
    for (const [label, value] of choices) {
      const option = new Option(label, value);
      option.disabled = value === "__sep__";
      sel.appendChild(option);
    }
  }
  if (sel.value !== filters.confChoice) sel.value = filters.confChoice;
}

// =====================================================
// Filtering
// =====================================================
function thrillFilterEnabled() {
  return state.sport === "cbb" && state.predictionsAvailable && state.filters.cbb.confChoice !== "top25";
}

function syncThrillControl() {
  const control = $("minThrill");
  if (!control) return;
  const enabled = thrillFilterEnabled();
  const { confChoice, minThrill } = state.filters.cbb;
  const group = $("thrillGroup");
  const hidden = state.sport === "cbb" && confChoice === "top25";
  if (group && group.hidden !== hidden) group.hidden = hidden;
  const value = String(minThrill);
  if (control.value !== value) control.value = value;
  if (control.disabled !== !enabled) control.disabled = !enabled;
}

function applyFilters(games) {
  const filters = state.filters[state.sport];
  if (!filters) return games;
  const minT = thrillFilterEnabled() ? (filters.minThrill || 0) : 0;
  const confChoice = filters.confChoice;
  if (confChoice === "top25") {
    return games.filter(g => isTop25Rank(g.home_rank) || isTop25Rank(g.away_rank));
  }

  return games.filter((g) => {
    if (minT > 0) {
      const t = roundedThrill(g);
      if (!Number.isFinite(t) || t < minT) return false;
    }

    // Conf filter
    if (confChoice) {
      if (confChoice === "p4") {
        if (!gameIsCfbPower4OrNotreDame(g)) return false;
      } else if (confChoice === "nonp4") {
        if (gameIsCfbPower4OrNotreDame(g)) return false;
      } else if (confChoice.startsWith("p4:")) {
        const leagueKey = confChoice.slice(3);
        const confIdWanted = CFB_CONF_FILTER_ID[leagueKey];
        if (!confIdWanted || !gameIsCfbConference(g, confIdWanted)) return false;
      } else if (confChoice === "hi") {
        if (!gameIsHighMajor(g)) return false;
      } else if (confChoice === "mid") {
        if (!gameIsMidMajor(g)) return false;
      } else if (confChoice.startsWith("conf:")) {
        const idWanted = confChoice.slice(5);
        if (!gameInConferenceId(g, idWanted)) return false;
      }
    }

    return true;
  });
}

function updateCountLine(shown, total) {
  const el = $("countLine");
  if (!el) return;
  const message = `Showing ${shown} of ${total} games`;
  if (el.textContent !== message) el.textContent = message;
}

function nflWeekStatusOrder(game) {
  if (isLiveGame(game)) return 0;
  if (String(game.status_state || "").toLowerCase() === "post" || game.status === "final") return 2;
  return 1;
}

function sortNflWeekGames(games, currentWeek) {
  return [...games].sort((a, b) =>
    (currentWeek ? nflWeekStatusOrder(a) - nflWeekStatusOrder(b) : 0) ||
    (a.game_date || "9999").localeCompare(b.game_date || "9999") ||
    (a.start_utc || "9999").localeCompare(b.start_utc || "9999")
  );
}

function applySortAndRender() {
  syncThrillControl();
  setHeaderLabels();
  const filtered = applyFilters(state.games);
  updateCountLine(filtered.length, state.games.length);
  if (state.sport === "nfl") {
    renderCards(sortNflWeekGames(filtered, state.nflWeekCurrent));
  } else {
    renderCards(sortGames(filtered));
  }
}

// =====================================================
// Wiring (events)
// =====================================================
function wireSorting() {
  const headers = document.querySelectorAll("th[data-sort]");
  headers.forEach((th) => {
    th.style.cursor = "pointer";
    th.title = "Click to sort";

    th.addEventListener("click", () => {
      const key = th.getAttribute("data-sort");

      if (state.sort.key === key) {
        state.sort.dir = state.sort.dir === "asc" ? "desc" : "asc";
      } else {
        state.sort.key = key;
        state.sort.dir = key === "time" ? "asc" : "desc";
      }

      applySortAndRender();
    });
  });
}

function wireFilters() {
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) sessionStorage.removeItem(bracketDivisionKey);
  });
  $("cfpLink")?.addEventListener("click", () => {
    sessionStorage.setItem(bracketDivisionKey, state.filters.cfb.division);
  });
  $("cfbDivision")?.addEventListener("change", (event) => {
    state.filters.cfb.division = event.target.value;
    saveScoreboardPreferences({ cfb_division: state.filters.cfb.division });
    loadGames();
  });

  $("minThrill")?.addEventListener("change", (e) => {
    state.filters.cbb.minThrill = Number(e.target.value) || 0;
    saveScoreboardPreferences({ cbb_min_thrill: state.filters.cbb.minThrill });
    applySortAndRender();
  });

  $("confFilter")?.addEventListener("change", (e) => {
    const v = e.target.value || "";
    if (v === "__sep__") return;
    const filters = state.filters[state.sport];
    if (!filters) return;
    filters.confChoice = v;
    saveScoreboardPreferences({ [state.sport + "_conference"]: v });
    applySortAndRender();
  });

  $("clearFilters")?.addEventListener("click", () => {
    const filters = state.filters[state.sport];
    if (!filters) return;
    const changes = { [state.sport + "_conference"]: "" };
    if (state.sport === "cbb") {
      filters.minThrill = 0;
      changes.cbb_min_thrill = 0;
      if ($("minThrill")) $("minThrill").value = "0";
    }
    filters.confChoice = "";

    if ($("confFilter")) $("confFilter").value = "";

    if (state.sport === "cfb" && filters.division !== "fbs") {
      filters.division = "fbs";
      changes.cfb_division = "fbs";
      if ($("cfbDivision")) $("cfbDivision").value = "fbs";
      saveScoreboardPreferences(changes);
      loadGames();
      return;
    }

    saveScoreboardPreferences(changes);
    applySortAndRender();
  });

  $("datePicker")?.addEventListener("change", (e) => {
    loadGames(yyyymmddFromDateInput(e.target.value));
    checkAndHandleVersionUpdate();
  });

  $("prevDayBtn")?.addEventListener("click", () => {
    const cur = yyyymmddFromDateInput($("datePicker")?.value || "");
    const nextDate = addDaysToYYYYMMDD(cur, -1);
    persistDate(isoFromYYYYMMDD(nextDate));
    loadGames(nextDate);
  });

  $("nextDayBtn")?.addEventListener("click", () => {
    const cur = yyyymmddFromDateInput($("datePicker")?.value || "");
    const nextDate = addDaysToYYYYMMDD(cur, 1);
    persistDate(isoFromYYYYMMDD(nextDate));
    loadGames(nextDate);
  });

  $("todayBtn")?.addEventListener("click", () => {
    const { yyyy, mm, dd } = todayParts();
    const today = `${yyyy}${mm}${dd}`;
    if ($("datePicker")) {
      $("datePicker").value = `${yyyy}-${mm}-${dd}`;
    }
    persistDate(`${yyyy}-${mm}-${dd}`);
    loadGames(today);
  });
}

function syncNflWeekControls(picker) {
  $("prevNflWeek").disabled = picker.selectedIndex <= 0;
  $("nextNflWeek").disabled = picker.selectedIndex < 0 || picker.selectedIndex >= picker.options.length - 1;
  const strip = $("nflWeekStrip");
  for (const button of strip.children) {
    button.setAttribute("aria-pressed", String(button.dataset.week === picker.value));
  }
  centerNflWeek(strip);
}

function centerNflWeek(strip) {
  const selected = strip.querySelector('[aria-pressed="true"]');
  if (selected) strip.scrollLeft = selected.offsetLeft - (strip.clientWidth - selected.offsetWidth) / 2;
}

function renderNflWeek(data) {
  const picker = $("nflWeekPicker");
  if (!picker) return;
  const key = JSON.stringify([data.season, data.weeks]);
  if (picker.dataset.calendar !== key) {
    picker.dataset.calendar = key;
    const groups = new Map();
    const tabs = [];
    const monthDay = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
    for (const week of data.weeks) {
      if (!groups.has(week.phase)) {
        const group = document.createElement("optgroup");
        group.label = week.phase;
        groups.set(week.phase, group);
      }
      const option = document.createElement("option");
      option.value = week.start;
      option.textContent = week.label;
      groups.get(week.phase).appendChild(option);

      const button = document.createElement("button");
      button.type = "button";
      button.className = "nfl-week-button";
      button.dataset.week = week.start;
      const label = document.createElement("span");
      label.textContent = week.label;
      const dates = document.createElement("span");
      dates.className = "nfl-week-range";
      const start = monthDay.format(new Date(week.start + "T12:00:00"));
      const end = week.start.slice(0, 7) === week.end.slice(0, 7)
        ? String(Number(week.end.slice(-2))) : monthDay.format(new Date(week.end + "T12:00:00"));
      dates.textContent = week.start === week.end ? start : start + "–" + end;
      button.append(label, dates);
      tabs.push(button);
    }
    picker.replaceChildren(...groups.values());
    $("nflWeekStrip").replaceChildren(...tabs);
  }
  picker.disabled = !data.weeks.length;
  if (picker.value !== data.week.start || !$("nflWeekStrip").querySelector('[aria-pressed="true"]')) {
    picker.value = data.week.start;
    syncNflWeekControls(picker);
  }
}

function wireNflWeekNavigation() {
  const picker = $("nflWeekPicker");
  if (!picker) return;
  const calendar = $("nflWeekCalendar");
  function selectWeek(date) {
    if (calendar.open) {
      calendar.open = false;
      calendar.querySelector("summary").focus({ preventScroll: true });
    }
    state.nflWeekDate = date;
    if (date) {
      picker.value = date;
      syncNflWeekControls(picker);
    }
    loadGames();
  }
  const strip = $("nflWeekStrip");
  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => centerNflWeek(strip)).observe(strip);
  }
  strip.addEventListener("click", (event) => {
    const button = event.target.closest("[data-week]");
    if (button && button.dataset.week !== picker.value) selectWeek(button.dataset.week);
  });
  picker.addEventListener("change", () => selectWeek(picker.value));
  $("prevNflWeek").addEventListener("click", () => {
    const entry = picker.options[picker.selectedIndex - 1];
    if (entry) selectWeek(entry.value);
  });
  $("nextNflWeek").addEventListener("click", () => {
    const entry = picker.options[picker.selectedIndex + 1];
    if (entry) selectWeek(entry.value);
  });
  $("currentNflWeek").addEventListener("click", () => selectWeek(""));
}

// =====================================================
// Fetch helpers
// =====================================================
async function fetchScoreData(url, timeoutMs = 15000, options = {}, controller = new AbortController()) {
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { ...options, signal: controller.signal, cache: "no-store" });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      throw new Error(typeof data?.detail === "string" ? data.detail : "Scores are temporarily unavailable.");
    }
    return data;
  } finally {
    clearTimeout(timeout);
  }
}

function appendGameContext(card, game, sport) {
  const set = sport === "wvb" && game.status_state === "in" && game.period_scores?.find((entry) => entry.period === game.period);
  const info = [set && set.away != null && set.home != null ? "Set " + set.period + " points · " + set.away + "–" + set.home : "",
    game.match_round].filter(Boolean);
  for (const label of info) {
    const line = document.createElement("span");
    line.className = "live-now-network";
    line.textContent = label;
    card.appendChild(line);
  }
}

function buildLivePgaLeaders(leaders) {
  const list = document.createElement("span");
  list.className = "live-now-pga-leaders";
  for (const leader of leaders) {
    const row = document.createElement("span");
    const position = document.createElement("span");
    position.textContent = (leader.tied ? "T" : "") + leader.position;
    if (leader.tied) position.setAttribute("aria-label", "Tied for position " + leader.position);
    const name = document.createElement("span");
    name.textContent = leader.name;
    const hole = document.createElement("span");
    if (leader.holes_completed > 0) hole.textContent = "Thru " + leader.holes_completed;
    const score = document.createElement("strong");
    score.textContent = leader.score;
    row.append(position, name, hole, score);
    list.appendChild(row);
  }
  return list;
}

let previousFootballSlate = new Map();
let lastLiveSlate = null;

// Scores refresh every few seconds, but Live Now reorders its games at most once a minute so
// the list doesn't keep shuffling. A game that reaches overtime or a close finish (the server
// marks it urgent) reorders the list right away so it can move up.
const LIVE_REORDER_MS = 60000;
let liveSlateReorder = { at: 0, urgent: new Set() };

function urgentLiveGames(data) {
  return new Set((data.live || []).filter(game => game.urgent).map(game => game.sport + ":" + game.id));
}

function heldLiveSlateOrder(data, scrollOrder) {
  const urgent = urgentLiveGames(data);
  const newlyUrgent = [...urgent].some(key => !liveSlateReorder.urgent.has(key));
  liveSlateReorder.urgent = urgent;
  // While the reader is scrolled down, keep the order they're reading in.
  if (scrollOrder) return scrollOrder;
  if (newlyUrgent || Date.now() - liveSlateReorder.at >= LIVE_REORDER_MS) {
    liveSlateReorder.at = Date.now();
    return null;
  }
  const order = new Map();
  for (const card of $("cardBoard")?.querySelectorAll("[data-live-game]") || []) {
    if (!order.has(card.dataset.liveGame)) order.set(card.dataset.liveGame, order.size);
  }
  return order;
}

const SCOREBOARD_CARD_ANCHORS = "[data-live-game], [data-scoreboard-game]";
const scoreboardCardKey = (card) => card.dataset.liveGame || card.dataset.scoreboardGame;

// Keep the visible games anchored if a score update changes card heights or game order.
function captureScoreboardScroll() {
  const board = $("cardBoard");
  if (!board || !window.scrollY || board.getBoundingClientRect().top > 0) return null;
  const anchors = new Map();
  const order = new Map();
  for (const [index, card] of [...board.querySelectorAll(SCOREBOARD_CARD_ANCHORS)].entries()) {
    const key = scoreboardCardKey(card);
    if (!order.has(key)) order.set(key, index);
    const rect = card.getBoundingClientRect();
    if (!anchors.has(key) && rect.bottom > 0 && rect.top < window.innerHeight) anchors.set(key, rect.top);
  }
  return { y: window.scrollY, anchors, order };
}

function restoreScoreboardScroll(position) {
  if (!position) return;
  const cards = new Map([...$("cardBoard").querySelectorAll(SCOREBOARD_CARD_ANCHORS)].reverse()
    .map(card => [scoreboardCardKey(card), card]));
  let y = position.y;
  for (const [key, top] of position.anchors) {
    const card = cards.get(key);
    if (!card) continue;
    const anchoredY = window.scrollY + card.getBoundingClientRect().top - top;
    if (Math.abs(anchoredY - position.y) > window.innerHeight / 2) continue;
    y = anchoredY;
    break;
  }
  if (Math.abs(y - window.scrollY) >= 1) window.scrollTo(0, y);
}

function refreshLiveSlateFavorites() {
  if (state.sport !== "live" || !lastLiveSlate?.live?.length) return;
  const scrollPosition = captureScoreboardScroll();
  renderLiveSlate(lastLiveSlate, scrollPosition?.order);
  restoreScoreboardScroll(scrollPosition);
}

function orderLiveSlateCards(cards, order, prioritizeFavorites) {
  const favorites = new Set(prioritizeFavorites ? cards.filter(isFavoriteLiveGame) : []);
  const rank = game => order?.get(game.sport + ":" + game.id) ?? order?.size ?? 0;
  // Personal favorites come first. Keep the existing order within each group during refreshes.
  cards.sort((a, b) => Number(favorites.has(b)) - Number(favorites.has(a)) || rank(a) - rank(b));
}

function renderLiveSlate(data, order = null) {
  const board = $("cardBoard");
  if (!board) return;
  const focusKey = focusedGameDetailsKey(board);
  const content = document.createDocumentFragment();
  const isFavorites = state.sport === "favorites";
  const visible = (game) => isFavorites || state.visibleSports.includes(game.sport);
  const live = (data.live || []).filter(visible);
  const upcoming = (data.upcoming || []).filter(visible);
  const groups = isFavorites ? [
    ["Live", live], ["Upcoming", upcoming], ["Results", data.results || []],
  ] : [];
  const groupHeadings = new Map(groups.filter(([, games]) => games.length).map(([label, games]) => [games[0], label]));
  const cards = isFavorites ? groups.flatMap(([, games]) => games) : live.length ? live : upcoming;
  const prioritizeFavorites = !isFavorites && live.length > 0;
  if (order || prioritizeFavorites) orderLiveSlateCards(cards, order, prioritizeFavorites);

  const heading = $("liveSlateHeading");
  if (heading) {
    heading.hidden = isFavorites || (state.leagueSelectionMode === "automatic" && !state.visibleSports.length);
    heading.textContent = live.length ? "In progress" : "Coming up";
  }
  if (cards.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted";
    if (isFavorites) {
      empty.textContent = favoriteState.loadFailed && !favoriteState.items ? "Use Manage favorites to retry."
        : !favoriteState.items ? "Loading favorites…"
        : !favoriteState.items.size ? "Search for teams and leagues in Manage favorites."
        : data.unavailable_sports?.length ? "No favorites found in the scoreboards currently available."
        : "No recent results or games scheduled for your favorites in the next " + data.lookahead_days + " days.";
    } else if (state.leagueSelectionMode === "automatic" && !state.visibleSports.length) {
      const current = leagueSchedule?.date === todayIsoLocal() ? leagueSchedule : null;
      empty.hidden = Boolean(current && !state.automaticLeagues.some((league) => current.unavailable.has(league)));
      empty.textContent = current ? "Some league schedules are temporarily unavailable." : "Loading leagues…";
    } else {
      empty.textContent = data.unavailable_sports?.length ? "No games found in the scoreboards currently available."
        : "No games scheduled for your sports in the next " + data.lookahead_days + " days.";
    }
    content.appendChild(empty);
  }

  const kickoffFormat = new Intl.DateTimeFormat(undefined, {
    weekday: "short", hour: "numeric", minute: "2-digit",
  });
  const favoriteKickoffFormat = new Intl.DateTimeFormat(undefined, {
    weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  const resultDateFormat = new Intl.DateTimeFormat(undefined, {
    weekday: "short", month: "short", day: "numeric",
  });
  const footballSlate = new Map();
  let previousUpcomingDate;
  for (const game of cards) {
    if (groupHeadings.has(game)) {
      const section = document.createElement("h2");
      section.className = "favorites-slate-heading";
      section.textContent = groupHeadings.get(game);
      section.dataset.favoritesHeading = "section:" + section.textContent;
      content.appendChild(section);
    }
    if (isFavorites && game.state === "pre" && game.date !== previousUpcomingDate) {
      const dateHeading = document.createElement("h3");
      dateHeading.className = "favorites-slate-date";
      dateHeading.dataset.favoritesHeading = "date:" + game.date;
      dateHeading.textContent = resultDateFormat.format(new Date(game.date + "T12:00:00"));
      content.appendChild(dateHeading);
      previousUpcomingDate = game.date;
    }
    const inProgress = game.state === "in";
    const finished = game.state === "post";
    // Like the sport tabs, the card is a plain block with a full-card button laid over it.
    // With the whole card as a <button>, iOS Safari jumped to the top on every refresh.
    const card = document.createElement("article");
    card.className = "game-card live-now-card " + (inProgress ? "live" : finished ? "final" : "upcoming");
    card.dataset.liveGame = game.sport + ":" + game.id;
    const isFootball = game.sport === "nfl" || game.sport === "cfb";
    const compactFootball = !isFavorites && isFootball && inProgress;
    if (compactFootball) card.classList.add("live-now-football");
    let detailsGame = {
      ...game, event_id: game.id, status_state: game.state, status_detail: game.detail, start_utc: game.start,
    };
    if (isFootball && inProgress) {
      const key = game.sport + ":" + game.id;
      detailsGame = keepFootballSituation(detailsGame, previousFootballSlate.get(key));
      footballSlate.set(key, detailsGame);
    }
    if (!addGameDetailsTrigger(card, game.sport, game.date, detailsGame)) {
      const open = document.createElement("button");
      open.type = "button";
      open.className = "game-card-details-trigger";
      open.setAttribute("aria-label", "Open " + SPORT_LABELS[game.sport] + " scoreboard for " + gameDetailsTitle(detailsGame));
      open.addEventListener("click", () => {
        setSport(game.sport, game.sport === "pga" && inProgress ? "" : game.date, { allowHidden: isFavorites });
      });
      card.classList.add("has-game-details");
      card.appendChild(open);
    }

    const header = document.createElement("span");
    header.className = "live-now-card-header";
    const league = document.createElement("span");
    league.className = "live-now-league";
    league.textContent = SPORT_LABELS[game.sport];
    const context = document.createElement("span");
    context.textContent = inProgress || finished ? ((isFootball ? footballClockText(detailsGame) : game.detail) || (finished ? "Final" : "Live"))
      : game.start ? (isFavorites ? favoriteKickoffFormat : kickoffFormat).format(new Date(game.start)) : "Time TBD";
    if (isFavorites && finished && game.date) context.textContent += " · " + resultDateFormat.format(new Date(game.date + "T12:00:00"));
    header.append(league, context);

    const isCollegeBasketball = game.sport === "cbb";
    card.appendChild(header);
    if (isCollegeBasketball) {
      appendCollegeBasketballMatchup(card, detailsGame, inProgress || finished);
    } else if (game.away && game.home) {
      const scores = (inProgress || finished) && (game.away_score != null || game.home_score != null)
        ? [game.away_score, game.home_score] : null;
      const matchup = buildMatchupScoreboard(detailsGame, scores);
      if (scores && game.sport === "wvb") {
        matchup.setAttribute("role", "group");
        matchup.setAttribute("aria-label", "Sets won");
      }
      card.appendChild(matchup);
    } else {
      const title = document.createElement("strong");
      title.className = "live-now-matchup";
      title.textContent = game.title;
      card.appendChild(title);
    }
    const situation = detailsGame.football_live;
    if (inProgress && (situation?.ball_position || situation?.next_action)) {
      card.appendChild(buildFootballSituation({ ...situation, last_play: "" }, [game.away, game.home]));
    }
    if (game.pga_leaders?.length) card.appendChild(buildLivePgaLeaders(game.pga_leaders));
    if (["wvb", "cfb", "mch"].includes(game.sport)) appendGameContext(card, detailsGame, game.sport);
    appendPregameSpread(card, game.sport, detailsGame);
    appendExpandedGameFacts(card, detailsGame, game.sport);
    const ballPosition = compactFootball && !situation?.next_action ? situation?.ball_position : "";
    if (game.network || ballPosition) {
      const footer = document.createElement("span");
      footer.className = "live-now-card-footer";
      // A class instead of a CSS :has() rule: iOS Safari re-evaluates :has() whenever the
      // cards are replaced, and that rule arrived with the Live Now jump-to-top bug.
      if (!game.network) footer.classList.add("live-now-card-footer-spot-only");
      if (game.network) {
        const network = document.createElement("span");
        network.className = "live-now-network";
        network.textContent = game.network;
        footer.appendChild(network);
      }
      if (ballPosition) {
        const spot = document.createElement("span");
        spot.className = "live-now-ball-position";
        spot.textContent = ballPosition;
        spot.title = "Ball at " + ballPosition;
        footer.appendChild(spot);
      }
      card.appendChild(footer);
    }
    content.appendChild(card);
  }
  previousFootballSlate = footballSlate;
  updateScoreboardCards(board, content);
  board.style.display = cards.length ? "grid" : "block";
  restoreGameDetailsFocus(focusKey);
}

// Keep existing cards mounted while updating their scores and clocks. Clearing the board
// during a refresh can collapse the scrollable area and make iOS Safari jump to the top.
function updateScoreboardCards(board, content) {
  const key = node => {
    if (!node.dataset) return undefined;
    const game = scoreboardCardKey(node);
    if (game) return "game:" + game;
    const heading = node.dataset.favoritesHeading || node.dataset.scoreboardHeading;
    return heading ? "heading:" + heading : undefined;
  };
  const current = new Map([...board.children].filter(node => key(node)).map(node => [key(node), node]));
  const next = [...content.childNodes].map(node => {
    const nodeKey = key(node);
    const previous = current.get(nodeKey);
    if (!previous) return node;
    current.delete(nodeKey);
    return morphElement(previous, node);
  });
  for (const child of [...board.childNodes]) {
    if (!next.includes(child)) child.remove();
  }
  next.forEach((node, index) => {
    if (board.childNodes[index] !== node) board.insertBefore(node, board.childNodes[index] || null);
  });
}

// Make `from` match `to`, keeping elements that are the same kind. The card's tap button
// is always swapped so its click handler carries the latest game.
function morphElement(from, to) {
  if (from.nodeType !== to.nodeType || from.nodeName !== to.nodeName
      || from.classList?.contains("game-card-details-trigger")) {
    from.replaceWith(to);
    return to;
  }
  if (from.nodeType !== Node.ELEMENT_NODE) {
    if (from.nodeValue !== to.nodeValue) from.nodeValue = to.nodeValue;
    return from;
  }
  for (const { name } of [...from.attributes]) {
    if (!to.hasAttribute(name)) from.removeAttribute(name);
  }
  for (const { name, value } of [...to.attributes]) {
    if (from.getAttribute(name) !== value) from.setAttribute(name, value);
  }
  const fromChildren = [...from.childNodes];
  const toChildren = [...to.childNodes];
  toChildren.forEach((child, index) => {
    if (index < fromChildren.length) morphElement(fromChildren[index], child);
    else from.appendChild(child);
  });
  for (const extra of fromChildren.slice(toChildren.length)) extra.remove();
  return from;
}

function slateStatus(data) {
  const messages = [];
  if (data.stale_sports?.length) {
    messages.push("Showing last available scores for " + data.stale_sports.map((sport) => SPORT_LABELS[sport]).join(", ") + ".");
  }
  if (data.unavailable_sports?.length) {
    messages.push("Some games from " + data.unavailable_sports.map((sport) => SPORT_LABELS[sport]).join(", ") + " are unavailable.");
  }
  return messages.join(" ");
}

const lastScoreboardSlates = new Map();
const boardWrites = new Map();
const boardMaxAge = 30 * 60 * 1000;
const liveBoardMaxAge = 5 * 60 * 1000;

function boardStorageKey(sport) {
  return scoreboardStorageKey("board_v1_" + sport);
}

function completeBoard(sport, data) {
  if (!data || data.snapshot?.stale || data.stale_sports?.length || data.unavailable_sports?.length) return false;
  if (sport === "live") return Array.isArray(data.live) && Array.isArray(data.upcoming);
  if (sport === "pga") return Array.isArray(data.leaderboard);
  return Array.isArray(data.games) && (sport !== "nfl" || Array.isArray(data.weeks));
}

function restoredScoreboard(sport, key, maxAge = boardMaxAge) {
  const current = lastScoreboardSlates.get(key);
  if (current) return current;
  try {
    const saved = JSON.parse(localStorage.getItem(boardStorageKey(sport)));
    if (saved?.key !== key || !Number.isFinite(saved.at) || !completeBoard(sport, saved.data)) return null;
    const age = Date.now() - saved.at;
    const data = saved.data;
    const live = sport === "live" || data.event?.status?.state === "in"
      || data.games?.some(game => game.status_state === "in" || game.state === "in" || game.status === "live");
    if (age >= 0 && age < (live ? Math.min(liveBoardMaxAge, maxAge) : maxAge)) return data;
  } catch { /* An unreadable snapshot falls back to the network. */ }
  return null;
}

function cacheScoreboard(sport, key, data) {
  lastScoreboardSlates.delete(key);
  lastScoreboardSlates.set(key, data);
  if (lastScoreboardSlates.size > 24) lastScoreboardSlates.delete(lastScoreboardSlates.keys().next().value);

  // Limit synchronous storage writes while live scores poll every three seconds.
  const previous = boardWrites.get(sport);
  const at = Date.now();
  if (previous?.key === key && at - previous.at < 30000) return;
  if (!completeBoard(sport, data)) return;
  boardWrites.set(sport, { key, at });
  try {
    localStorage.setItem(boardStorageKey(sport), JSON.stringify({ key, at, data }));
  } catch { /* Keep the in-memory board if storage is full or disabled. */ }
}

// Use identical URLs for background and foreground requests, including date and division.
function scheduleUrl(sport, date) {
  if (sport === "nfl") return date ? "/api/nfl/scoreboard?date=" + encodeURIComponent(date) : "/api/nfl/scoreboard";
  if (sport === "pga") return "/pga/leaderboard?limit=0" + (date ? "&date=" + yyyymmddFromDateInput(date) : "");
  const espnDate = yyyymmddFromDateInput(date);
  const query = new URLSearchParams(sport === "mlb"
    ? { date: espnDate }
    : { date_espn: espnDate, date_kp: date, sport });
  if (sport === "cfb" && state.filters.cfb.division === "fbs") query.set("fbs_only", "true");
  return (sport === "mlb" ? "/mlb/games?" : "/games?") + query.toString();
}

const visitKey = scoreboardStorageKey("sportVisits");
const visits = Object.create(null);
try {
  const saved = JSON.parse(localStorage.getItem(visitKey));
  for (const sport of ALL_SPORTS) {
    if (Number.isSafeInteger(saved?.[sport]) && saved[sport] > 0) visits[sport] = saved[sport];
  }
} catch { /* Private browsing can disable storage. */ }

function recordSportVisit(sport) {
  visits[sport] = (visits[sport] || 0) + 1;
  try { localStorage.setItem(visitKey, JSON.stringify(visits)); } catch { /* Session only. */ }
}

// One pass per page. Only explicit tab selections contribute to the device ranking.
const warmedSports = new Set();
let prefetchReady = false;
let prefetchTimer = null;
const warming = new Map();
const prefetchLimit = 3;

function nextSport() {
  return state.visibleSports.filter(sport => ALL_SPORTS.includes(sport)
    && sport !== state.sport && !warmedSports.has(sport))
    .sort((a, b) => (visits[b] || 0) - (visits[a] || 0))[0];
}

function canPrefetch() {
  return prefetchReady && state.hasData && !state.loading && !waitingForLivePreferences
    && (!preferenceSync || preferenceSync.loaded) && !document.hidden
    && globalThis.navigator?.onLine !== false && !globalThis.navigator?.connection?.saveData;
}

function schedulePrefetch() {
  if (warming.size >= prefetchLimit || prefetchTimer !== null || !canPrefetch() || !nextSport()) return;
  // Yield to the current render, then fill each free slot independently.
  prefetchTimer = setTimeout(() => {
    prefetchTimer = null;
    while (canPrefetch() && warming.size < prefetchLimit) {
      const sport = nextSport();
      if (!sport) break;
      warmedSports.add(sport);
      prefetchSport(sport);
    }
  }, 0);
}

async function prefetchSport(sport) {
  const today = todayIsoLocal();
  const date = sport === "nfl" ? state.nflWeekDate : sport === "pga" ? ""
    : $("datePicker")?.value || getPersistedDate() || today;
  const url = scheduleUrl(sport, date);
  const key = url + "|" + today + "|";
  if (restoredScoreboard(sport, key, 30000)) return;
  const controller = new AbortController();
  const task = { sport, key, controller, claimed: false };
  warming.set(key, task);
  try {
    task.promise = fetchScoreData(url, 15000, { priority: "low" }, controller);
    const data = await task.promise;
    if (!task.claimed && !controller.signal.aborted && state.visibleSports.includes(sport)
        && !data.snapshot?.stale && !data.unavailable_sports?.length) {
      cacheScoreboard(sport, key, data);
    }
  } catch {
    // A speculative failure must never replace the active scoreboard with an error.
  } finally {
    warming.delete(key);
    if (controller.signal.aborted && !task.claimed) warmedSports.delete(sport);
    schedulePrefetch();
  }
}

function pausePrefetch(keep = []) {
  if (!keep.length && prefetchTimer !== null) {
    clearTimeout(prefetchTimer);
    prefetchTimer = null;
  }
  for (const task of warming.values()) {
    if (!task.claimed && !keep.includes(task.sport)) task.controller.abort();
  }
}

const savedSlateKey = scoreboardStorageKey("favoritesSlate");
const favoritesMaxAge = liveBoardMaxAge;
let favoritesSlate = null;
let favoritesSlateRequest = null;

function favoritesScoreboardBody() {
  return JSON.stringify([...(favoriteState.items?.values() || [])]
    .sort((a, b) => favoriteKey(a).localeCompare(favoriteKey(b)))
    .map(({ sport, team_id, event_id, date }) => event_id ? { sport, event_id, date } : { sport, team_id }));
}

function favoritesSlateKey(body) {
  return easternScheduleDate(Date.now()) + body;
}

function cachedFavoritesSlate(account, key) {
  if (!account?.id) return null;
  if (favoritesSlate?.account === account && favoritesSlate.key === key
      && Date.now() - favoritesSlate.at < favoritesMaxAge) return favoritesSlate.data;
  try {
    const saved = JSON.parse(localStorage.getItem(savedSlateKey));
    if (saved?.id === account.id && saved.key === key && Number.isFinite(saved.at) && saved.at <= Date.now()
        && Date.now() - saved.at < favoritesMaxAge
        && Array.isArray(saved.data?.live) && Array.isArray(saved.data.upcoming) && Array.isArray(saved.data.results)) {
      favoritesSlate = { account, key, at: saved.at, storedAt: saved.at, data: saved.data };
      return saved.data;
    }
  } catch { /* Storage is optional. */ }
  return null;
}

function clearFavoritesSlate() {
  favoritesSlate = favoritesSlateRequest = null;
  try { localStorage.removeItem(savedSlateKey); } catch { /* Storage is optional. */ }
}

function warmFavorites() {
  const account = favoriteState.account;
  if (!account?.id || !favoriteState.items?.size || state.sport === "favorites"
      || document.hidden || globalThis.navigator?.onLine === false || globalThis.navigator?.connection?.saveData) return;
  const body = favoritesScoreboardBody();
  const key = favoritesSlateKey(body);
  if (cachedFavoritesSlate(account, key) && Date.now() - favoritesSlate.at < 30000) return;
  // Opening Favorites joins this request. Failures are retried on the next tap.
  fetchFavoritesSlate(account, key, body).catch(() => {});
}

function fetchFavoritesSlate(account, key, body) {
  if (favoritesSlateRequest?.account === account && favoritesSlateRequest.key === key) {
    return favoritesSlateRequest.promise;
  }
  const request = { account, key };
  request.promise = fetchScoreData("/api/favorites/scoreboard", 30000, {
    method: "POST", headers: { "Content-Type": "application/json" }, body,
  }).then((data) => {
    if (data.unavailable_sports?.length) throw new Error("Some favorites scores are temporarily unavailable.");
    if (favoritesSlateRequest === request && favoriteState.account === account
        && favoritesSlateKey(favoritesScoreboardBody()) === key) {
      const at = Date.now();
      const previous = favoritesSlate;
      favoritesSlate = { account, key, at, data };
      // Keep one complete slate across page navigation, without writing every live poll.
      if (account?.id && (previous?.key !== key || at - (previous.storedAt ?? 0) >= 30000)) {
        try {
          localStorage.setItem(savedSlateKey, JSON.stringify({ id: account.id, key, at, data }));
          favoritesSlate.storedAt = at;
        } catch { /* Keep using the in-memory copy if the device is full. */ }
      } else {
        favoritesSlate.storedAt = previous?.storedAt;
      }
    }
    return data;
  }).finally(() => {
    if (favoritesSlateRequest === request) favoritesSlateRequest = null;
  });
  favoritesSlateRequest = request;
  return request.promise;
}

async function loadGames(yyyymmdd = null, silent = false) {
  const sport = state.sport;
  if (sport === "live" && waitingForLivePreferences) {
    if (state.viewKey) {
      state.latestRequest++;
      state.loading = state.hasData = false;
      state.viewKey = "";
      setPollingMode("off");
      clearError();
      clearTableForFullLoad();
    }
    if ($("liveSlateHeading")) $("liveSlateHeading").hidden = true;
    const canLoadPreferences = $("preferencesStatus")?.hidden !== false;
    setScoreStatus(canLoadPreferences ? "Loading your sports…" : "", canLoadPreferences);
    return;
  }
  const today = todayIsoLocal();
  const picker = $("datePicker");
  const isFavorites = sport === "favorites";
  const isSportSchedule = sport !== "live" && sport !== "pga" && !isFavorites;
  let date = today;
  let url;
  let timeout;
  let idleMode = "idle";
  const favoritesAccount = isFavorites ? favoriteState.account : null;
  const favoritesBody = isFavorites ? favoritesScoreboardBody() : "";
  const favoritesKey = isFavorites ? favoritesSlateKey(favoritesBody) : "";
  const hasFavorites = isFavorites && favoritesBody !== "[]";

  if (sport === "live") {
    const query = new URLSearchParams({ date: today });
    if (state.liveMajorOnly) query.set("major_only", "true");
    for (const selected of state.visibleSports) query.append("sport", selected);
    url = "/api/live?" + query.toString();
    timeout = 20000;
  } else if (sport === "pga") {
    date = state.pgaDate || today;
    url = scheduleUrl(sport, state.pgaDate);
    if (date !== today) idleMode = "off";
  } else if (isFavorites) {
    url = "/api/favorites/scoreboard";
  } else if (sport === "nfl") {
    const anchor = yyyymmdd ? isoFromYYYYMMDD(yyyymmdd) : state.nflWeekDate;
    url = scheduleUrl(sport, anchor);
    timeout = 20000;
  } else {
    date = yyyymmdd ? isoFromYYYYMMDD(yyyymmdd) : (picker?.value || getPersistedDate() || today);
    if (!silent) {
      if (picker) picker.value = date;
      persistDate(date);
    }
    url = scheduleUrl(sport, date);
    if (date !== today) idleMode = "off";
  }

  const viewKey = url + "|" + today + "|" + favoritesKey;
  if (state.viewKey !== viewKey) {
    state.viewKey = viewKey;
    state.hasData = false;
    state.predictionsAvailable = false;
    setPollingMode("off");
    clearTableForFullLoad();
    if (sport === "live" && $("liveSlateHeading")) $("liveSlateHeading").hidden = true;
    if (sport === "pga") resetPgaLeaderboard();
    if (sport === "mlb") state.mlbGames = [];
    if (isSportSchedule && sport !== "mlb") {
      state.games = [];
      if ($("minThrill")) $("minThrill").disabled = true;
    }
  }

  const cached = isFavorites ? cachedFavoritesSlate(favoritesAccount, favoritesKey)
    : state.hasData ? null : restoredScoreboard(sport, viewKey);
  let restored = false;
  if (!state.hasData && cached) {
    try {
      clearError();
      renderSlate(cached, null, false);
      restored = true;
    } catch {
      // Incompatible stored data must never prevent a fresh request.
      if (isFavorites) clearFavoritesSlate();
      else {
        lastScoreboardSlates.delete(viewKey);
        try { localStorage.removeItem(boardStorageKey(sport)); } catch { /* Storage is optional. */ }
      }
      state.hasData = false;
      clearTableForFullLoad();
    }
  }
  if (!state.hasData) {
    clearError();
    setScoreStatus(sport === "pga" ? "Loading leaderboard…" : "Loading scores…", true);
  }
  const task = warming.get(viewKey);
  const pending = task?.controller.signal.aborted ? null : task;
  if (pending) pending.claimed = true;
  else if (!silent) pausePrefetch();
  const request = ++state.latestRequest;
  state.loading = true;
  try {
    const noLeagues = sport === "live" && state.leagueSelectionMode === "automatic" && !state.visibleSports.length;
    const data = noLeagues || (isFavorites && !hasFavorites) ? {}
      : isFavorites ? await fetchFavoritesSlate(favoritesAccount, favoritesKey, favoritesBody)
      : pending ? await pending.promise : await fetchScoreData(url, timeout);
    if (request !== state.latestRequest) return;
    if (data.unavailable_sports?.length) throw new Error("Some scores are temporarily unavailable.");
    const background = silent || restored;
    const scrollPosition = background && sport !== "pga" && state.hasData ? captureScoreboardScroll() : null;
    clearError();

    if (data.snapshot?.stale && state.hasData) {
      setScoreStatus("Scores may be out of date. Showing the last available scores.");
      restoreScoreboardScroll(scrollPosition);
      return;
    }

    renderSlate(data, scrollPosition, background);
    if (!isFavorites && !noLeagues) {
      cacheScoreboard(sport, viewKey, data);
    }
  } catch (error) {
    if (request !== state.latestRequest) return;
    if (state.hasData) {
      setScoreStatus("Scores may be out of date. Showing the last available scores.");
      if (isFavorites && state.timers.mode === "off") setPollingMode(idleMode);
    }
    else {
      setScoreStatus("");
      showError(error?.message || error);
      setPollingMode(idleMode);
    }
  } finally {
    if (request === state.latestRequest) {
      state.loading = false;
      schedulePrefetch();
    }
  }

  function renderSlate(data, scrollPosition, background) {
    document.documentElement.classList.toggle("future", isSportSchedule && sport !== "mlb" && data.mode === "future");
    let pollMode = idleMode;
    if (sport === "live") {
      lastLiveSlate = data;
      renderLiveSlate(data, background && state.hasData ? heldLiveSlateOrder(data, scrollPosition?.order) : null);
      if (!background || !state.hasData) liveSlateReorder = { at: Date.now(), urgent: urgentLiveGames(data) };
      if (data.live?.some((event) => event.sport !== "pga")) pollMode = "live";
      else if (data.live?.length) pollMode = "golf";
    } else if (isFavorites) {
      renderLiveSlate(data);
      if (!hasFavorites) pollMode = "off";
      else if (data.live?.some((game) => game.sport !== "pga")) pollMode = "live";
      else if (data.live?.length) pollMode = "golf";
    } else if (sport === "pga") {
      renderPgaLeaderboard(data);
      if (idleMode !== "off" && data.event?.status?.state === "in") pollMode = "golf";
    } else if (sport === "mlb") {
      state.mlbGames = enrichMlbLiveContext(state.mlbGames, data.games || []);
      updateCountLine(state.mlbGames.length, state.mlbGames.length);
      renderMlbCards(state.mlbGames);
      if (idleMode !== "off" && state.mlbGames.some(isMlbLiveGame)) pollMode = "live";
    } else {
      const games = data.games || [];
      if (sport === "nfl") {
        state.nflWeekCurrent = data.current === true;
        renderNflWeek(data);
        pollMode = state.nflWeekCurrent ? "idle" : "off";
      }
      if (sport === "cfb" || sport === "nfl") {
        const previous = new Map(state.games.map(game => [game.event_id, game]));
        state.games = games.map(game => keepFootballSituation(game, previous.get(game.event_id)));
      } else {
        state.games = games;
      }
      state.predictionsAvailable = sport === "cbb" && data.predictions_available !== false;
      if (sport === "cbb" || sport === "cfb") buildConferenceOptions();
      applySortAndRender();
      if (data.mode === "future") pollMode = "off";
      else if (pollMode !== "off" && state.games.some(isLiveGame)) pollMode = "live";
    }

    const status = [];
    if (data.snapshot?.stale) status.push("Scores may be out of date. Showing the last available scores.");
    if (sport === "live" || isFavorites) status.push(slateStatus(data));
    if (sport === "cbb" && data.warning) status.push(data.warning);
    setScoreStatus(status.filter(Boolean).join(" "));
    restoreScoreboardScroll(scrollPosition);
    state.hasData = true;
    setPollingMode(pollMode);
  }
}

// =====================================================
// Version Detection & Cache Busting
// =====================================================
function getLocalAppVersion() {
  // Get version from meta tag (injected by backend)
  const metaTag = document.querySelector('meta[name="app-version"]');
  return metaTag?.getAttribute('content') || 'unknown';
}

async function checkAndHandleVersionUpdate() {
  const localVersion = getLocalAppVersion();
  const cacheKey = scoreboardStorageKey("checked_version");
  
  // Check if we already verified the version in this session
  const lastCheckedVersion = sessionStorage.getItem(cacheKey);
  
  try {
    const response = await fetch('/api/version', { 
      cache: 'no-store',
      timeout: 5000 
    });
    
    if (!response.ok) {
      // If endpoint fails, gracefully degrade - don't block app
      return;
    }
    
    const data = await response.json();
    const remoteVersion = data.version;
    
    // Store this version check in session
    sessionStorage.setItem(cacheKey, remoteVersion);
    
    // If version changed, force a hard reload with cache busting
    if (localVersion !== remoteVersion && lastCheckedVersion !== remoteVersion) {
      // Trigger hard reload with new version in query string
      const reloadUrl = new URL(window.location.href);
      reloadUrl.searchParams.set("v", remoteVersion);
      reloadUrl.searchParams.set("t", String(Date.now()));
      window.location.href = reloadUrl.href;
    }
  } catch (err) {
    // Silent fail - don't block app if version check fails
    console.debug('Version check failed (non-blocking):', err);
  }
}

// =====================================================
// Boot
// =====================================================
function boot() {
  // Start version check in background (non-blocking)
  checkAndHandleVersionUpdate();
  
  const accountBar = $("accountBar");
  prefetchReady = !accountBar || accountBar.hidden;
  document.addEventListener("visibilitychange", () => document.hidden ? pausePrefetch() : schedulePrefetch());
  window.addEventListener("online", schedulePrefetch);
  window.addEventListener("offline", () => pausePrefetch());
  const initial = initialPreferences(Boolean(accountBar && !accountBar.hidden));
  // A slow account service must not block public scores indefinitely.
  if (waitingForLivePreferences) setTimeout(finishLivePreferencesCheck, 2500);
  // Older display snapshots omitted the selection mode. Overlap their first
  // schedule check with account sync until the upgraded preferences arrive.
  if (restoredAccount && !initial.league_selection_mode) refreshLeagueSchedule();
  applyScoreboardPreferences(initial, true);
  wireTabs();
  wireSportPicker();
  setInterval(() => {
    if (!document.hidden && state.leagueSelectionMode === "automatic") refreshLeagueSchedule();
  }, 60000);
  wireGameDetails();
  document.addEventListener("visibilitychange", refreshVisibleView);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      syncScoreboardPreferences(true);
      if (state.leagueSelectionMode === "automatic") refreshLeagueSchedule();
    }
  });
  window.addEventListener("online", () => syncScoreboardPreferences(true));
  $("retryPreferences")?.addEventListener("click", () => {
    if (!preferenceSync) {
      document.dispatchEvent(new Event("sportsslate:refresh-account"));
    } else {
      syncScoreboardPreferences(true);
    }
  });
  wireSorting();
  wireFilters();
  wireNflWeekNavigation();

  const sessionKey = scoreboardStorageKey("session_init");
  const isExistingTab = sessionStorage.getItem(sessionKey) === "true";
  if (!isExistingTab) {
    sessionStorage.setItem(sessionKey, "true");
  }

  let initialSport = "live";

  if (isExistingTab) {
    initialSport = getPersistedSport() || initialSport;

    const persistedDate = getPersistedDate();
    if (persistedDate && $("datePicker")) {
      $("datePicker").value = persistedDate;
    }
  } else {
    const initialDate = todayIsoLocal();
    if ($("datePicker")) {
      $("datePicker").value = initialDate;
    }
    persistDate(initialDate);
  }

  const params = new URLSearchParams(window.location.search);
  const bracketDivision = takeBracketDivision();
  if (params.get("sport") === "cfb") initialSport = "cfb";
  if (params.get("sport") === "pga" && !params.has("game")) {
    const date = params.get("date") || "";
    setSport("pga", /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : "", { allowHidden: true });
  } else {
    const nflGameDate = initialSport === "nfl" && params.get("sport") === "nfl" ? params.get("date") || "" : "";
    setSport(initialSport, /^\d{4}-\d{2}-\d{2}$/.test(nflGameDate) ? nflGameDate : "", { bracketDivision });
    openScheduleGame(params);
  }
}

boot();
