const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { test } = require("node:test");

const ui = fs.readFileSync("static/js/ui.js", "utf8").replace(/\nboot\(\);\s*$/, "");
const gameDetails = fs.readFileSync("static/js/game_details.js", "utf8");
const account = fs.readFileSync("static/js/account.js", "utf8");
const favorites = fs.readFileSync("static/js/favorites.js", "utf8");

test("Busy Saturday replays state changes in memory and never falls through to a live request", async () => {
  const buttons = new Map();
  const element = {
    addEventListener() {},
    setAttribute() {},
    querySelector(selector) {
      if (!buttons.has(selector)) buttons.set(selector, { addEventListener(type, handler) { this[type] = handler; } });
      return buttons.get(selector);
    },
  };
  let time = 0;
  const context = vm.createContext({
    Date, URL, Response, performance: { now: () => time }, location: { origin: "http://localhost" },
    document: { createElement: () => element, getElementById: () => element,
      querySelector: () => ({ before() {} }), addEventListener() {} },
    fetch: () => assert.fail("Unexpected network request"), loadGames() {}, refreshGameDetails() {},
  });
  vm.runInContext(fs.readFileSync("static/js/busy_saturday.js", "utf8"), context);
  const slate = async () => (await context.fetch("/api/live?sport=nba&sport=nfl&sport=cbb")).json();
  const first = await slate();
  assert.equal(first.live.length, 17);
  const upcoming = first.upcoming.find(game => game.sport === "cbb");
  const pregame = await (await context.fetch("/api/game-details/cbb/" + upcoming.id)).json();
  assert.equal(pregame.game.status_state, "pre");
  assert.equal(pregame.game.pregame_odds.home.spread, -3.5);
  buttons.get("[data-pause]").click();
  time = 12000;
  assert.deepEqual(await slate(), first);
  for (let i = 0; i < 4; i++) buttons.get("[data-step]").click();
  assert.ok((await slate()).live.some(game => game.detail.endsWith("OT")));
  for (let i = 0; i < 8; i++) buttons.get("[data-step]").click();
  const final = await (await context.fetch("/api/game-details/nba/" + first.live.find(game => game.sport === "nba").id)).json();
  assert.equal(final.game.status_state, "post");
  buttons.get("[data-reset]").click();
  assert.deepEqual(await slate(), first);
  assert.equal((await context.fetch("/api/unknown")).status, 404);
  assert.equal((await context.fetch("https://example.com/api/live")).status, 404);
});

test("viewport zoom stays available in browser tabs and is disabled in installed apps", () => {
  const pwa = fs.readFileSync("static/js/pwa.js", "utf8");
  const original = "width=device-width,initial-scale=1,viewport-fit=cover";
  const locked = original + ",maximum-scale=1,user-scalable=no";

  function viewportContent(matches, standalone) {
    const viewport = { content: original };
    vm.runInNewContext(pwa, {
      window: { matchMedia: (query) => ({ matches: query === "(display-mode: standalone)" && matches }) },
      navigator: { standalone },
      document: { querySelector: (selector) => selector === 'meta[name="viewport"]' ? viewport : null },
    });
    return viewport.content;
  }

  assert.equal(viewportContent(false, false), original);
  assert.equal(viewportContent(true, false), locked);
  assert.equal(viewportContent(false, true), locked);
});

test("account requests stay optional and an outage can be retried", async () => {
  const session = { user: { email: "fan@example.com" } };
  let unavailable = true;
  let requested;
  let navigated;

  async function loadAccount(hidden = false) {
    function element(isHidden = false) {
      return {
        hidden: isHidden,
        listeners: {},
        attrs: {},
        addEventListener(name, callback) { this.listeners[name] = callback; },
        setAttribute(name, value) { this.attrs[name] = value; },
        focus() { this.focused = true; },
        showModal() { this.open = true; },
      };
    }
    const elements = {
      accountBar: element(hidden),
      accountToggle: element(),
      accountMenu: element(true),
      accountGlyph: element(),
      accountInitial: element(true),
      accountIdentity: element(true),
      accountAction: element(true),
      accountSignOut: element(true),
      accountProfileAction: element(true),
      accountProfile: element(),
      accountProfileEmail: element(),
      accountStatus: element(),
    };
    await vm.runInNewContext(account, {
      URL,
      document: { getElementById: (id) => elements[id], addEventListener() {} },
      window: { location: { href: "http://localhost:8765/ui", assign: (path) => { navigated = path; } } },
      fetch: async (path, options) => {
        requested = [path, options.method];
        if (options.method === "POST") session.user = null;
        return { ok: !unavailable, json: async () => session };
      },
    });
    return elements;
  }

  const guest = await loadAccount(true);
  assert.equal(requested, undefined);
  assert.equal(guest.accountAction.hidden, true);
  const accountBar = await loadAccount();
  assert.equal(accountBar.accountMenu.hidden, true);
  accountBar.accountToggle.listeners.click();
  assert.equal(accountBar.accountToggle.attrs["aria-expanded"], "true");
  assert.equal(accountBar.accountAction.textContent, "Retry account");
  unavailable = false;
  await accountBar.accountAction.listeners.click();
  assert.equal(accountBar.accountIdentity.textContent, "fan@example.com");
  assert.equal(accountBar.accountInitial.textContent, "F");
  assert.equal(accountBar.accountAction.hidden, true);
  accountBar.accountProfileAction.listeners.click();
  assert.equal(accountBar.accountMenu.hidden, true);
  assert.equal(accountBar.accountProfile.open, true);
  assert.equal(accountBar.accountProfileEmail.textContent, "fan@example.com");
  accountBar.accountToggle.listeners.click();
  await accountBar.accountSignOut.listeners.click();
  assert.deepEqual(requested, ["/api/account/logout", "POST"]);
  assert.equal(accountBar.accountIdentity.hidden, true);
  assert.equal(accountBar.accountMenu.hidden, true);
  assert.equal(accountBar.accountSignOut.hidden, true);
  accountBar.accountToggle.listeners.click();
  await accountBar.accountAction.listeners.click();
  assert.equal(navigated, "/api/account/login");
});

function loadUi() {
  const picker = { value: "2025-11-15" };
  const context = vm.createContext({
    URLSearchParams, AbortController, setTimeout: () => 1, clearTimeout: () => {},
    document: {
      getElementById: (id) => (id === "datePicker" ? picker : null),
      documentElement: { classList: { toggle() {} } },
    },
  });
  vm.runInContext(favorites + "\n" + gameDetails + "\n" + ui, context);
  return context;
}

test("college basketball rows pair each team with its own actual or projected score", () => {
  const context = loadUi();
  const parsed = vm.runInContext(`
    function element() {
      return {
        children: [], classList: { add() {} },
        get lastElementChild() { return this.children.at(-1); },
        appendChild(child) { this.children.push(child); },
        prepend(child) { this.children.unshift(child); },
      };
    }
    document.createElement = element;
    function readCard(game, started) {
      const card = element();
      appendCollegeBasketballMatchup(card, game, started);
      const board = card.children.at(-1);
      return {
        projection: board.children.find(child => child.className === "matchup-projection-label")?.textContent ?? null,
        rows: board.children.filter(child => child.className === "matchup-score-row")
          .map(row => {
            const [team, score] = row.children;
            return [team.children[0].children.map(label => label.textContent), score?.textContent ?? null];
          }),
      };
    }
    const game = {
      away: "Arizona", away_abbr: "ARIZ", away_full_name: "Arizona Wildcats", away_rank: 6,
      home: "St. John's", home_rank: 15,
      status_state: "pre", away_score: 0, home_score: 13,
      kp_found: true, kp_away_pred: 81, kp_home_pred: 86, kp_home_wp: 68,
    };
    JSON.stringify([
      readCard(game, false),
      readCard({ ...game, status_state: "in" }, true),
      readCard({ ...game, kp_found: false, kp_home_wp: null }, false),
    ]);
  `, context);

  assert.deepEqual(JSON.parse(parsed), [
    { projection: "Projected score", rows: [[["#6 ARIZ", "#6 Arizona Wildcats"], "81"], [["#15 St. John's"], "86"]] },
    { projection: null, rows: [[["#6 ARIZ", "#6 Arizona Wildcats"], "0"], [["#15 St. John's"], "13"]] },
    { projection: null, rows: [[["#6 ARIZ", "#6 Arizona Wildcats"], null], [["#15 St. John's"], null]] },
  ]);
});

test("football keeps the field through a timeout and clears it after a score", () => {
  const result = vm.runInContext(`
    const game = {
      status_state: "in", period: 4, home_score: 14, away_score: 10,
      football_live: { down_distance: "3rd & 2", ball_position: "MIA 25", field_percent: 75 },
    };
    const timeout = keepFootballSituation({
      ...game, status_detail: "Timeout", football_live: { last_play: "Miami timeout" },
    }, game);
    const scoring = keepFootballSituation({
      ...game, home_score: 20, football_live: undefined,
    }, timeout);
    JSON.stringify([timeout.football_live.field_percent, footballClockText(timeout), scoring.football_live ?? null]);
  `, loadUi());
  assert.deepEqual(JSON.parse(result), [75, "Timeout · 3rd & 2", null]);
});

test("favorites query saved teams and leagues independently of the date picker and hidden tabs", async () => {
  const context = loadUi();
  const result = await vm.runInContext(`
    (async () => {
      state.sport = "favorites";
      state.visibleSports = ["nba"];
      favoriteState.items = new Map([["cbb:130", {sport:"cbb",team_id:"130"}], ["nhl:", {sport:"nhl",team_id:""}]]);
      const requests = [];
      todayIsoLocal = () => "2025-11-15";
      clearError = clearTableForFullLoad = setScoreStatus = setPollingMode = renderLiveSlate = () => {};
      fetchScoreData = async (url, timeout, options) => {
        requests.push([url, options.method, JSON.parse(options.body)]);
        return { date: "2025-11-15", live: [], upcoming: [], results: [] };
      };
      await loadGames("20251101");
      return JSON.stringify(requests);
    })()
  `, context);
  const body = [{ sport: "cbb", team_id: "130" }, { sport: "nhl", team_id: "" }];
  assert.deepEqual(JSON.parse(result), [["/api/favorites/scoreboard", "POST", body]]);
});

test("Favorites waits for the full schedule before rendering the board", async () => {
  const result = await vm.runInContext(`
    (async () => {
      state.sport = "favorites";
      favoriteState.items = new Map([["nba:", { sport: "nba", team_id: "" }]]);
      const renders = [];
      let finish;
      clearError = clearTableForFullLoad = setScoreStatus = setPollingMode = () => {};
      renderLiveSlate = data => renders.push(data.upcoming.map(game => game.id));
      fetchScoreData = () => new Promise(resolve => { finish = resolve; });

      const loading = loadGames();
      const rendersWhileLoading = renders.length;
      finish({ live: [], upcoming: [{ id: "today" }, { id: "later" }], results: [] });
      await loading;
      return JSON.stringify({ renders, rendersWhileLoading });
    })()
  `, loadUi());
  assert.deepEqual(JSON.parse(result), {
    renders: [["today", "later"]],
    rendersWhileLoading: 0,
  });
});

test("favorites league search matches league names, common abbreviations, and partial words", () => {
  const context = loadUi();
  const checks = vm.runInContext(`
    JSON.stringify([
      favoriteLeagueMatches("nhl", favoriteSearchWords("National Hockey")),
      favoriteLeagueMatches("wvb", favoriteSearchWords("women’s volley")),
      favoriteLeagueMatches("cbb", favoriteSearchWords("CBB")),
      favoriteLeagueMatches("cfb", favoriteSearchWords("basketball")),
    ])
  `, context);
  assert.deepEqual(JSON.parse(checks), [true, true, true, false]);
});

test("Live Now places saved games and favorite teams ahead of urgent games and held order", () => {
  const context = loadUi();
  const result = vm.runInContext(`
    favoriteState.items = new Map(["nba:game:2", "nba:13", "nfl:"].map(key => [key, {}]));
    const games = [
      { sport: "nfl", id: "1", state: "in", urgent: true, away_team_id: "" },
      { sport: "nba", id: "2", state: "in" },
      { sport: "nba", id: "3", state: "in", home_team_id: "13" },
      { sport: "nhl", id: "4", state: "in", away_team_id: "13" },
      { sport: "nba", id: "5", state: "pre", away_team_id: "13" },
      { sport: "nba", id: "6", state: "in", away_team_id: "13" },
    ];
    const heldOrder = new Map(["nfl:1", "nhl:4", "nba:5", "nba:6", "nba:3", "nba:2"]
      .map((key, index) => [key, index]));
    const rankedIds = (order) => {
      const cards = [...games];
      orderLiveSlateCards(cards, order, true);
      return cards.map(game => game.id);
    };
    JSON.stringify([rankedIds(null), rankedIds(heldOrder)]);
  `, context);
  assert.deepEqual(JSON.parse(result), [["2", "3", "6", "1", "4", "5"], ["6", "3", "2", "1", "4", "5"]]);
});

test("reopening college football restores FBS while other views remain unfiltered", async () => {
  const context = loadUi();
  const result = await vm.runInContext(`
    (async () => {
      const urls = [];
      todayIsoLocal = () => "2025-11-15";
      clearError = clearTableForFullLoad = setScoreStatus = setPollingMode = () => {};
      buildConferenceOptions = applySortAndRender = renderLiveSlate = () => {};
      fetchScoreData = async (url) => {
        urls.push(url);
        return { games: [], live: [] };
      };
      setSport("cfb");
      state.filters.cfb.division = "all";
      await loadGames();
      setSport("live");
      setSport("cfb");
      return JSON.stringify(urls.map((url) => new URLSearchParams(url.split("?")[1]).get("fbs_only")));
    })()
  `, context);
  assert.deepEqual(JSON.parse(result), ["true", null, null, "true"]);
});

test("Automatic restores today’s tabs before account sync and refreshes without blocking scores", async () => {
  const saved = new Map();
  const storage = {
    getItem: key => saved.get(key) ?? null,
    setItem: (key, value) => saved.set(key, value),
  };
  const first = loadUi();
  first.localStorage = storage;
  await vm.runInContext(`
    todayIsoLocal = () => "2026-12-14";
    rememberPreferences("fan", { league_selection_mode: "automatic", automatic_leagues: ["nhl", "nba"] });
    globalThis.fetch = async () => ({ ok: true, json: async () => ({ games: [
      {sport: "nhl", start: "2026-12-14T12:00:00"}, {sport: "nfl", start: "2026-12-14T12:00:00"}
    ] }) });
    refreshLeagueSchedule()
  `, first);

  const next = loadUi();
  next.localStorage = storage;
  const run = code => vm.runInContext(code, next);
  run(`
    todayIsoLocal = () => "2026-12-14";
    const requests = [];
    let finish;
    const pending = new Promise(resolve => { finish = resolve; });
    globalThis.fetch = () => pending;
    clearError = clearTableForFullLoad = setScoreStatus = setPollingMode = renderSportTabs = renderLiveSlate = () => {};
    fetchScoreData = async url => { requests.push(url); return {live: []}; };
    applyScoreboardPreferences(initialPreferences(true), true);
  `);
  await run("loadGames()");
  assert.equal(run("requests[0]"), "/api/live?date=2026-12-14&sport=nhl");
  await run(`
    finish({ok:true, json:async () => ({games:[{sport:"nba",start:"2026-12-14T12:00:00"}]})});
    refreshLeagueSchedule()
  `);
  assert.equal(run("requests.at(-1)"), "/api/live?date=2026-12-14&sport=nba");
  assert.equal(run('todayIsoLocal = () => "2026-12-15"; restoreLeagueSchedule(); selectedScoreboardLeagues().length'), 0);
});

test("Automatic uses league-level choices and leaves the Manual settings available on sign-out", async () => {
  const context = loadUi();
  const result = await vm.runInContext(`
    (async () => {
      todayIsoLocal = () => "2026-12-14";
      loadGames = () => {};
      const preferences = {
        visible_sports: ["nfl"], league_selection_mode: "automatic", automatic_leagues: ["cbb", "nhl"],
      };
      globalThis.fetch = async () => ({
        ok: true, json: async () => ({ games: [
          { sport: "cbb", state: "post", start: "2026-12-14T12:30:00" },
          { sport: "nba", state: "in", start: "2026-12-14T12:30:00" },
          { sport: "nhl", state: "pre", start: "2026-12-15T00:00:00" },
        ] }),
      });
      applyScoreboardPreferences(preferences);
      const withoutAccount = state.visibleSports;
      preferenceSync = { id: "fan" };
      applyScoreboardPreferences(preferences);
      await refreshLeagueSchedule();
      const withAccount = state.visibleSports;
      const manual = state.manualLeagues;
      setScoreboardPreferencesAccount(null);
      return JSON.stringify({ withoutAccount, withAccount, manual, mode: state.leagueSelectionMode });
    })()
  `, context);
  assert.deepEqual(JSON.parse(result), {
    withoutAccount: ["nfl"], withAccount: ["cbb"], manual: ["nfl"], mode: "manual",
  });
});

test("Live Now requests only the saved sports after the account check and preferences load", async () => {
  const context = loadUi();
  const result = await vm.runInContext(`
    (async () => {
      state.visibleSports = ["nba", "nhl"];
      waitingForLivePreferences = true;
      todayIsoLocal = () => "2025-11-15";
      clearError = clearTableForFullLoad = setScoreStatus = setPollingMode = renderSportTabs = renderLiveSlate = () => {};
      const requests = [];
      fetchScoreData = async (url) => { requests.push(url); return { live: [] }; };

      await loadGames();
      const beforeAccount = requests.length;
      let finishPreferences;
      globalThis.fetch = () => new Promise(resolve => { finishPreferences = resolve; });
      const signedIn = setScoreboardPreferencesAccount({ id: "demo-account" });
      await loadGames();
      const beforePreferences = requests.length;
      finishPreferences({ ok: true, json: async () => ({ preferences: { visible_sports: ["nhl"] } }) });
      await signedIn;

      return JSON.stringify({ beforeAccount, beforePreferences, requests });
    })()
  `, context);
  assert.deepEqual(JSON.parse(result), {
    beforeAccount: 0,
    beforePreferences: 0,
    requests: ["/api/live?date=2025-11-15&sport=nhl"],
  });
});

test("signed-in preferences import guest choices, retry edits, and restore guest settings on logout", async () => {
  const context = loadUi();
  const result = await vm.runInContext(`
    (async () => {
      const requests = [];
      const local = { sportsSlate_visibleSports: '["cfb","cbb"]', sportsSlate_liveMajorOnly: "true" };
      local.sportsSlate_gameCardView = "expanded";
      const server = {};
      let initialized;
      let fail = true;
      globalThis.localStorage = {
        getItem: (key) => local[key] ?? null,
        setItem: (key, value) => { local[key] = value; },
        removeItem: key => { delete local[key]; },
      };
      globalThis.fetch = async (url, options) => {
        const changes = options.body && JSON.parse(options.body);
        requests.push([url, options.method ?? "GET", changes]);
        if (url.endsWith("initialize=true")) {
          initialized = changes;
          Object.assign(server, changes);
        } else if (changes) {
          if (fail) return { ok: false };
          Object.assign(server, changes);
        }
        return { ok: true, json: async () => ({ preferences: { ...server } }) };
      };
      loadGames = () => {};
      renderSportTabs = () => {};
      applyScoreboardPreferences(guestScoreboardPreferences());
      const signIn = setScoreboardPreferencesAccount({ id: "demo-account" });
      await saveScoreboardPreferences({ cfb_division: "all" });
      await signIn;
      const afterFailure = state.filters.cfb.division;
      fail = false;
      await saveScoreboardPreferences({ cbb_min_thrill: 60, live_major_only: false, game_card_view: "compact" });
      const afterSave = [state.filters.cfb.division, state.filters.cbb.minThrill, state.liveMajorOnly, state.gameCardView];
      setScoreboardPreferencesAccount(null);
      return JSON.stringify({
        initialized, afterFailure, afterSave, local, server,
        guest: [state.visibleSports, state.filters.cfb.division, state.filters.cbb.minThrill, state.liveMajorOnly, state.gameCardView],
        methods: requests.map((request) => request[1]),
      });
    })()
  `, context);
  assert.deepEqual(JSON.parse(result), {
    initialized: { visible_sports: ["cfb", "cbb"], game_card_view: "expanded", live_major_only: true },
    afterFailure: "all",
    afterSave: ["all", 60, false, "compact"],
    local: { sportsSlate_visibleSports: '["cfb","cbb"]', sportsSlate_liveMajorOnly: "true", sportsSlate_gameCardView: "expanded" },
    server: { visible_sports: ["cfb", "cbb"], live_major_only: false, cfb_division: "all", cbb_min_thrill: 60, game_card_view: "compact" },
    guest: [["cfb", "cbb"], "fbs", 0, true, "expanded"],
    methods: ["GET", "PATCH", "PATCH", "PATCH"],
  });
});

test("basketball filters leave football games visible and survive switching sports", () => {
  const context = loadUi();
  const counts = vm.runInContext(String.raw`
    const game = {kp_thrill: null};
    state.filters.cbb.minThrill = 60;
    state.predictionsAvailable = true;
    const results = [];
    for (const sport of ["cbb", "nfl", "cfb", "nba", "cbb"]) {
      state.sport = sport;
      results.push(applyFilters([game]).length);
    }
    state.predictionsAvailable = false;
    results.push(applyFilters([game]).length);
    results.join(",")
  `, context);
  assert.equal(counts, "0,1,1,1,0,1");
});

test("NBA uses four quarters and honors saved sport selections", () => {
  const context = loadUi();
  const result = vm.runInContext(String.raw`
    const defaults = getPersistedVisibleSports();
    localStorage = { getItem: () => '["cbb", "nfl"]' };
    const previous = getPersistedVisibleSports();
    localStorage.getItem = () => '["nba"]';
    const selected = getPersistedVisibleSports();
    JSON.stringify({ defaults, previous, selected, periods: [1, 4, 5, 6].map((period) => gamePeriodLabel("nba", period)) });
  `, context);
  const { defaults, previous, selected, periods } = JSON.parse(result);
  assert.ok(defaults.includes("nba"));
  assert.deepEqual(previous, ["nfl", "cbb"]);
  assert.deepEqual(selected, ["nba"]);
  assert.deepEqual(periods, ["Q1", "Q4", "OT", "2OT"]);
});

test("hockey uses three periods and distinguishes shootouts from playoff overtime", () => {
  const context = loadUi();
  const result = vm.runInContext(`
    JSON.stringify({
      enabled: getPersistedVisibleSports().includes("nhl") && GAME_DETAILS_SPORTS.has("nhl"),
      collegeEnabled: getPersistedVisibleSports().includes("mch") && GAME_DETAILS_SPORTS.has("mch"),
      periods: [1, 2, 3, 4, 5].map((period) => gamePeriodLabel("nhl", period, "Final/2OT")),
      collegePeriods: [1, 2, 3, 4, 5].map((period) => gamePeriodLabel("mch", period, "Final/2OT")),
      shootout: gamePeriodLabel("nhl", 5, "Final/SO"),
    });
  `, context);
  assert.deepEqual(JSON.parse(result), {
    enabled: true,
    collegeEnabled: true,
    periods: ["P1", "P2", "P3", "OT", "2OT"],
    collegePeriods: ["P1", "P2", "P3", "OT", "2OT"],
    shootout: "SO",
  });
});

test("the current NFL week puts live and upcoming games above results", () => {
  const context = loadUi();
  const result = vm.runInContext(`
    const games = [
      { event_id: "thursday", game_date: "2026-12-03", status_state: "post" },
      { event_id: "monday", game_date: "2026-12-07", status_state: "pre" },
      { event_id: "sunday-final", game_date: "2026-12-06", status_state: "post" },
      { event_id: "sunday-live", game_date: "2026-12-06", status_state: "in" },
      { event_id: "sunday-upcoming", game_date: "2026-12-06", status_state: "pre" },
    ];
    JSON.stringify([true, false].map(current => sortNflWeekGames(games, current).map(game => game.event_id)));
  `, context);
  assert.deepEqual(JSON.parse(result), [
    ["sunday-live", "sunday-upcoming", "monday", "thursday", "sunday-final"],
    ["thursday", "sunday-final", "sunday-live", "sunday-upcoming", "monday"],
  ]);
});

test("live updates use one scoreboard request and failures preserve rendered scores", async () => {
  const context = loadUi();
  const result = await vm.runInContext(String.raw`
    (async () => {
      let renders = 0;
      let status = "";
      let loading = false;
      const loadingDuringRequests = [];
      const requests = [];
      state.sport = "nfl";
      todayIsoLocal = () => "2025-11-15";
      setPollingMode = () => {};
      clearTableForFullLoad = () => {};
      setScoreStatus = (message, isLoading = false) => { status = message; loading = isLoading; };
      applySortAndRender = () => { renders++; };
      fetchScoreData = async (url) => {
        requests.push(url);
        loadingDuringRequests.push(loading);
        if (requests.length === 1) return { games: [{ home_score: 7, status_state: "in" }] };
        if (requests.length === 2) throw new Error("Feed unavailable");
        if (requests.length === 3) return { snapshot: { stale: true }, games: [{ home_score: 3 }] };
        return { games: [{ home_score: 10, status_state: "in" }] };
      };
      await loadGames();
      await loadGames(null, true);
      const failure = [state.games[0].home_score, renders, status];
      await loadGames(null, true);
      const stale = [state.games[0].home_score, renders, status];
      await loadGames(null, true);
      return JSON.stringify({ requests, failure, stale, recovered: [state.games[0].home_score, renders, status], loadingDuringRequests });
    })()
  `, context);
  const { requests, failure, stale, recovered, loadingDuringRequests } = JSON.parse(result);
  assert.equal(requests.length, 4);
  assert.ok(requests.every((url) => url === "/api/nfl/scoreboard"));
  assert.deepEqual(failure.slice(0, 2), [7, 1]);
  assert.match(failure[2], /last available scores/);
  assert.deepEqual(stale, failure);
  assert.deepEqual(recovered, [10, 2, ""]);
  assert.deepEqual(loadingDuringRequests, [true, false, false, false]);
});

test("a delayed scoreboard response cannot replace another sport", async () => {
  const context = loadUi();
  const result = await vm.runInContext(String.raw`
    (async () => {
      state.sport = "nfl";
      setPollingMode = () => {};
      buildConferenceOptions = () => {};
      clearTableForFullLoad = () => {};
      applySortAndRender = () => {};
      let finishNfl;
      fetchScoreData = (url) => {
        if (url === "/api/nfl/scoreboard") return new Promise((resolve) => { finishNfl = resolve; });
        return Promise.resolve({ games: [{ home_score: 28 }] });
      };
      const old = loadGames();
      state.sport = "cfb";
      await loadGames();
      finishNfl({ games: [{ home_score: 7 }] });
      await old;
      return state.games[0].home_score;
    })()
  `, context);
  assert.equal(result, 28);
});

test("returning from a player profile opens the requested game's individual stats", () => {
  const context = loadUi();
  const result = vm.runInContext(`
    document.getElementById = () => ({ open: true });
    renderGameDetails = () => {};
    syncPollingTimer = () => {};
    refreshGameDetails = () => {};
    openScheduleGame(new URLSearchParams("sport=nhl&game=123&date=2025-11-15&stats=away"));
    const playerReturn = activeGameDetails;
    openScheduleGame(new URLSearchParams("sport=nhl&game=123&date=2025-11-15&team=456"));
    JSON.stringify([playerReturn, activeGameDetails]);
  `, context);
  const [playerReturn, schedule] = JSON.parse(result);
  assert.equal(playerReturn.eventId, "123");
  assert.equal(playerReturn.date, "2025-11-15");
  assert.equal(playerReturn.section, "stats");
  assert.equal(playerReturn.statsView, "away");
  assert.equal(playerReturn.fromSchedule, false);
  assert.equal(schedule.section, "plays");
  assert.equal(schedule.fromSchedule, true);
});

test("game overlays keep the selected game through a failed refresh and stop after its final", async () => {
  const context = loadUi();
  const result = await vm.runInContext(String.raw`
    (async () => {
      const selection = {
        sport: "cbb", eventId: "123", date: "2025-11-15",
        game: { status_state: "in", home_score: 60 }, receivedDetails: true,
        plays: [], loading: false,
      };
      activeGameDetails = selection;
      const statuses = [];
      renderGameDetails = (_, status) => statuses.push(status);
      syncPollingTimer = () => {};
      fetchScoreData = async () => { throw new Error("Feed temporarily unavailable"); };
      await refreshGameDetails(true);
      const kept = selection.game.home_score;
      const activeDelay = gameDetailsRefreshDelay();
      fetchScoreData = async () => ({
        game: { status_state: "post", home_score: 62 }, plays: [],
      });
      await refreshGameDetails(true);
      return JSON.stringify({
        kept, activeDelay, history: statuses, final: selection.game.home_score,
        finished: gameDetailsRefreshDelay() === Infinity,
        periods: [gamePeriodLabel("cbb", 2), gamePeriodLabel("cbb", 3), gamePeriodLabel("cbb", 4)],
      });
    })()
  `, context);
  const data = JSON.parse(result);
  assert.equal(data.kept, 60);
  assert.equal(data.activeDelay, 3000);
  assert.match(data.history[0], /last available/);
  assert.equal(data.final, 62);
  assert.equal(data.finished, true);
  assert.deepEqual(data.periods, ["H2", "OT", "2OT"]);
});

test("ESPN percentages follow the selected game from pregame through final", async () => {
  const context = loadUi();
  const result = await vm.runInContext(String.raw`
    (async () => {
      const selection = {
        sport: "nfl", eventId: "123", date: "2025-11-15",
        game: { status_state: "pre" }, matchupPredictor: null, winProbability: null,
      };
      const views = [];
      activeGameDetails = selection;
      renderGameDetails = (_, status) => {
        views.push([selection.matchupPredictor?.home ?? null, selection.winProbability?.home ?? null, status]);
      };
      syncPollingTimer = () => {};
      const responses = [
        { game: { status_state: "pre" }, matchup_predictor: { home: 55, away: 45 } },
        { game: { status_state: "in" }, win_probability: { home: 71, away: 29, tie: 0 } },
        { game: { status_state: "in" }, win_probability: { home: 39, away: 61, tie: 0 } },
        { game: { status_state: "in" }, win_probability: null },
        { game: { status_state: "post" }, win_probability: null },
      ];
      fetchScoreData = async () => responses.shift();
      while (responses.length) await refreshGameDetails(true);
      return JSON.stringify(views);
    })()
  `, context);
  const views = JSON.parse(result);
  assert.deepEqual(views.map((view) => view.slice(0, 2)), [
    [55, null], [null, 71], [null, 39], [null, 39], [null, null],
  ]);
  assert.match(views[3][2], /out of date/);
});

test("closing a game ignores its pending details response", async () => {
  const context = loadUi();
  const count = await vm.runInContext(String.raw`
    (async () => {
      activeGameDetails = {
        sport: "nfl", eventId: "1", date: "2025-11-15", game: { status_state: "in" },
      };
      let reply;
      let renders = 0;
      renderGameDetails = () => renders++;
      fetchScoreData = () => new Promise((resolve) => { reply = resolve; });
      const pending = refreshGameDetails(true);
      activeGameDetails = null;
      reply({ game: { status_state: "post" }, plays: [] });
      await pending;
      return renders;
    })()
  `, context);
  assert.equal(count, 0);
});

test("a team return opens the same game directly from a scoreboard link", () => {
  const context = loadUi();
  const result = vm.runInContext(`
    document.getElementById = () => ({ open: true });
    renderGameDetails = () => {};
    syncPollingTimer = () => {};
    refreshGameDetails = () => {};
    openScheduleGame(new URLSearchParams("sport=cbb&date=2026-12-12&game=401909792"));
    JSON.stringify([activeGameDetails.eventId, activeGameDetails.fromSchedule, gameReturnParams(activeGameDetails).toString()]);
  `, context);
  assert.deepEqual(JSON.parse(result), ["401909792", false, "sport=cbb&date=2026-12-12&game=401909792"]);
});

test("deleting an account asks first, then signs out everywhere on this page", async () => {
  const session = { user: { email: "fan@icloud.com", id: "abc123", provider: "apple" } };
  const requests = [];
  function element(isHidden = false) {
    return {
      hidden: isHidden,
      listeners: {},
      attrs: {},
      addEventListener(name, callback) { this.listeners[name] = callback; },
      setAttribute(name, value) { this.attrs[name] = value; },
      focus() { this.focused = true; },
      showModal() { this.open = true; },
      close() { this.open = false; },
    };
  }
  const elements = Object.fromEntries([
    "accountBar", "accountToggle", "accountGlyph", "accountProfile", "accountProfileEmail",
    "accountStatus", "accountProfileProvider", "accountDelete", "accountDeleteCancel",
    "accountDeleteConfirmButton", "accountDeleteStatus",
  ].map((id) => [id, element()]));
  for (const id of ["accountMenu", "accountInitial", "accountIdentity", "accountAction", "accountSignOut",
    "accountProfileAction", "accountDeleteConfirm"]) elements[id] = element(true);
  await vm.runInNewContext(account, {
    URL,
    document: {
      getElementById: (id) => elements[id], addEventListener() {},
      documentElement: { dataset: { nativeApp: "ios" } },
    },
    window: { location: { href: "https://sports-slate.test/ui", assign() {} } },
    fetch: async (path, options = {}) => {
      requests.push([path, options.method, options.headers]);
      if (path === "/api/account/delete") session.user = null;
      return { ok: true, json: async () => session };
    },
  });

  assert.equal(elements.accountProfileProvider.textContent, "Apple");
  elements.accountProfileAction.listeners.click();
  assert.equal(elements.accountProfile.open, true);
  elements.accountDelete.listeners.click();
  assert.equal(elements.accountDeleteConfirm.hidden, false);
  assert.equal(elements.accountDelete.hidden, true);
  elements.accountDeleteCancel.listeners.click();
  assert.equal(elements.accountDeleteConfirm.hidden, true);
  assert.equal(requests.some(([path]) => path === "/api/account/delete"), false);

  elements.accountDelete.listeners.click();
  await elements.accountDeleteConfirmButton.listeners.click();
  assert.equal(JSON.stringify(requests.at(-1)),
    JSON.stringify(["/api/account/delete", "POST", { "X-SportsSlate-Account": "abc123" }]));
  assert.equal(elements.accountProfile.open, false);
  assert.equal(elements.accountIdentity.hidden, true);
  assert.equal(elements.accountAction.hidden, false);
  assert.equal(elements.accountAction.textContent, "Sign in");
  assert.equal(elements.accountStatus.textContent, "Your account was deleted.");
});

test("game alerts in the iPhone app ask for notification permission before saving", async () => {
  const session = { user: { email: "fan@example.com", id: "abc123", provider: "google" } };
  const requests = [];
  const documentListeners = {};
  let permission = "denied";
  function element(isHidden = false) {
    return {
      hidden: isHidden,
      listeners: {},
      attrs: {},
      addEventListener(name, callback) { this.listeners[name] = callback; },
      setAttribute(name, value) { this.attrs[name] = value; },
      focus() {},
      showModal() { this.open = true; },
      close() { this.open = false; },
    };
  }
  const boxes = ["start", "close", "final"].map((kind) => ({ ...element(), checked: false, dataset: { alert: kind } }));
  const elements = Object.fromEntries([
    "accountBar", "accountToggle", "accountGlyph", "accountProfile", "accountProfileEmail",
    "accountStatus", "accountProfileProvider", "accountAlertsStatus",
  ].map((id) => [id, element()]));
  for (const id of ["accountMenu", "accountInitial", "accountIdentity", "accountAction", "accountSignOut",
    "accountProfileAction"]) elements[id] = element(true);
  elements.accountAlerts = { ...element(true), querySelectorAll: () => boxes };
  const dataset = { nativeApp: "ios", pushDevice: "ab".repeat(32), pushEnvironment: "production" };
  const document = {
    getElementById: (id) => elements[id],
    addEventListener(name, callback) { (documentListeners[name] ||= []).push(callback); },
    removeEventListener(name, callback) {
      documentListeners[name] = (documentListeners[name] || []).filter((item) => item !== callback);
    },
    documentElement: { dataset },
  };
  const saved = { start: false, close: false, final: false };
  await vm.runInNewContext(account, {
    URL, setTimeout, clearTimeout, document,
    webkit: { messageHandlers: { sportsSlatePush: { postMessage() {
      queueMicrotask(() => {
        for (const listener of [...(documentListeners["sportsslate:push"] || [])]) {
          listener({ detail: { status: permission, token: permission === "granted" ? "cd".repeat(32) : "" } });
        }
      });
    } } } },
    window: { location: { href: "https://sports-slate.test/ui", assign() {} } },
    fetch: async (path, options = {}) => {
      requests.push([path, options.method || "GET", options.body]);
      if (path === "/api/account/alerts" && options.method === "PUT") Object.assign(saved, JSON.parse(options.body));
      const body = path === "/api/account/alerts" ? { ...saved, devices: 1, available: true } : session;
      return { ok: true, json: async () => body };
    },
  });

  // Signing in registers this iPhone's saved token with the account.
  assert.equal(JSON.stringify(requests.find(([path]) => path === "/api/account/push/devices")),
    JSON.stringify(["/api/account/push/devices", "POST", JSON.stringify({ token: "ab".repeat(32), environment: "production" })]));

  elements.accountProfileAction.listeners.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(elements.accountAlerts.hidden, false);

  boxes[0].checked = true;
  await boxes[0].listeners.change();
  assert.equal(boxes[0].checked, false);
  assert.match(elements.accountAlertsStatus.textContent, /iPhone Settings/);
  assert.equal(requests.some(([path, method]) => path === "/api/account/alerts" && method === "PUT"), false);

  permission = "granted";
  boxes[2].checked = true;
  await boxes[2].listeners.change();
  assert.equal(JSON.stringify(saved), JSON.stringify({ start: false, close: false, final: true }));
  assert.equal(boxes[2].checked, true);
  assert.equal(requests.filter(([path]) => path === "/api/account/push/devices").at(-1)[2],
    JSON.stringify({ token: "cd".repeat(32), environment: "production" }));
});

test("Live Now survives failed or slow account checks and late sign-in", async () => {
  for (const release of ["showLivePreferencesError", "finishLivePreferencesCheck"]) {
    const context = loadUi();
    const result = await vm.runInContext(`
      (async () => {
        waitingForLivePreferences = true;
        state.sport = "live";
        state.visibleSports = ["nba"];
        todayIsoLocal = () => "2025-11-15";
        clearError = clearTableForFullLoad = setScoreStatus = setPollingMode = renderSportTabs = renderLiveSlate = () => {};
        const urls = [];
        fetchScoreData = async url => { urls.push(url); return { live: [] }; };
        ${release}();
        finishLivePreferencesCheck();
        globalThis.fetch = async () => ({ ok: true, json: async () => ({ preferences: { visible_sports: ["nhl"] } }) });
        await setScoreboardPreferencesAccount({ id: "late" });
        return JSON.stringify(urls);
      })()
    `, context);
    assert.deepEqual(JSON.parse(result), [
      "/api/live?date=2025-11-15&sport=nba",
      "/api/live?date=2025-11-15&sport=nhl",
    ]);
  }
});

test("verified preferences start live scores immediately and stay separate from guests", async () => {
  const local = new Map();
  const storage = {
    getItem: key => local.get(key) ?? null,
    setItem: (key, value) => local.set(key, value),
    removeItem: key => local.delete(key),
  };
  function launch() {
    const context = loadUi();
    context.localStorage = storage;
    vm.runInContext(`
      todayIsoLocal = () => "2025-11-15";
      clearError = clearTableForFullLoad = setScoreStatus = setPollingMode = renderSportTabs = renderLiveSlate = () => {};
      const urls = [];
      fetchScoreData = async url => { urls.push(url); return { live: [] }; };
      applyScoreboardPreferences(initialPreferences(true), true);
    `, context);
    return code => vm.runInContext(code, context);
  }
  const first = launch();
  assert.equal(first("waitingForLivePreferences"), true);
  await first(`
    globalThis.fetch = async () => ({ ok: true, json: async () => ({
      preferences: { visible_sports: ["nba"], live_major_only: true, secret: "omit" }
    }) });
    setScoreboardPreferencesAccount({id:"first"})
  `);
  assert.equal(local.size, 1);
  assert.ok(!local.get("sportsSlate_lastPreferences").includes("omit"));
  const next = launch();
  await next("loadGames()");
  assert.equal(next("urls[0]"), "/api/live?date=2025-11-15&major_only=true&sport=nba");
  next("showLivePreferencesError()");
  assert.equal(next("state.visibleSports.join()"), "nba");
  await next(`
    globalThis.fetch = async () => ({ok: true, json: async () => ({preferences:{visible_sports:["nhl"]}})});
    setScoreboardPreferencesAccount({id:"first"})
  `);
  assert.equal(next("urls.at(-1)"), "/api/live?date=2025-11-15&sport=nhl");
  assert.equal(local.size, 1);
  const switched = launch();
  await switched("globalThis.fetch = async () => ({ok:false}); setScoreboardPreferencesAccount({id:'second'})");
  assert.equal(local.size, 0);
  assert.equal(switched("state.visibleSports === ALL_SPORTS"), true);
  next("setScoreboardPreferencesAccount(null)");
  assert.equal(local.size, 0);
  local.set("sportsSlate_lastPreferences", "{");
  assert.equal(launch()("waitingForLivePreferences"), true);
});

test("profile cooldown enables retry without automatically requesting another page", () => {
  const html = fs.readFileSync("templates/profile_wait.html", "utf8");
  const script = html.split("<script>")[1].split("</script>")[0].replace("{{ delay }}", "3");
  let now = 0, tick, reloads = 0;
  const retry = {};
  vm.runInNewContext(script, {
    document: { getElementById: id => id === "retry" ? retry : {} },
    history: { length: 1 },
    location: { reload: () => reloads++ },
    Date: { now: () => now },
    setTimeout: fn => { tick = fn; },
  });
  assert.equal(retry.disabled, true);
  assert.equal(retry.textContent, "Try again in 3s");
  now = 3000;
  tick();
  assert.equal(retry.disabled, false);
  assert.equal(reloads, 0);
  retry.onclick();
  assert.equal(reloads, 1);
});

test("Automatic PGA requires a confirmed tee time in the local day", () => {
  const context = loadUi();
  const result = vm.runInContext(`
    const start = new Date("2026-12-14T00:00:00-05:00");
    const end = new Date("2026-12-15T00:00:00-05:00");
    JSON.stringify([
      { sport: "pga", start: "2026-12-10T05:00Z", round_starts: ["2026-12-13T09:32:00-08:00"] },
      { sport: "pga", start: "2026-12-10T05:00Z", round_starts: ["2026-12-14T09:32:00-08:00"] },
      { sport: "pga", start: "2026-12-14T05:00Z" },
      { sport: "nba", start: "2026-12-14T20:00:00-05:00" },
    ].map(game => hasLeaguePlayOnDay(game, start, end)));
  `, context);
  assert.deepEqual(JSON.parse(result), [false, true, false, true]);
});

test("reopening Favorites renders the full saved slate before refreshing and keeps it on partial failure", async () => {
  const context = loadUi();
  const result = await vm.runInContext(`
    (async () => {
      const rendered = [], spinners = [];
      let status = "";
      clearError = clearTableForFullLoad = setPollingMode = restoreScoreboardScroll = () => {};
      setScoreStatus = (message, loading) => { status = message; if (loading) spinners.push(message); };
      renderLiveSlate = (data) => rendered.push([data.live?.length, data.upcoming?.length, data.results?.length]);
      favoriteState.account = { id: "fan" };
      favoriteState.items = new Map([["nba:1", { sport: "nba", team_id: "1" }]]);
      state.sport = "favorites";
      const complete = { live: [{ sport: "nba" }], upcoming: [{}], results: [{}] };
      fetchScoreData = async () => complete;
      await loadGames();
      state.viewKey = "/api/live";
      let finish;
      fetchScoreData = () => new Promise(resolve => { finish = resolve; });
      const reopen = loadGames();
      const beforeRefresh = { status, rendered: rendered.slice(), spinnerCount: spinners.length };
      finish({ live: [], upcoming: [], results: [], unavailable_sports: ["nba"] });
      await reopen;
      return JSON.stringify({ beforeRefresh, rendered, spinnerCount: spinners.length });
    })()
  `, context);
  assert.deepEqual(JSON.parse(result), {
    beforeRefresh: { status: "", rendered: [[1, 1, 1], [1, 1, 1]], spinnerCount: 1 },
    rendered: [[1, 1, 1], [1, 1, 1]], spinnerCount: 1,
  });
});

test("Live Now and league dates reuse complete responses while a refresh is pending", async () => {
  const context = loadUi();
  const result = await vm.runInContext(`
    (async () => {
      const rendered = [], spinners = [];
      clearError = clearTableForFullLoad = setPollingMode = restoreScoreboardScroll = () => {};
      setScoreStatus = (message, loading) => { if (loading) spinners.push(message); };
      captureScoreboardScroll = () => null;
      renderLiveSlate = (data) => rendered.push(data.live[0].id);
      applySortAndRender = () => rendered.push(state.games[0].event_id);
      todayIsoLocal = () => "2026-12-14";
      fetchScoreData = async (url) => url.startsWith("/api/live")
        ? { live: [{ id: "live", sport: "nba" }] }
        : { games: [{ event_id: url.includes("20261213") ? "previous" : "current" }] };
      await loadGames();
      state.sport = "nba";
      await loadGames("20261214");
      await loadGames("20261213");
      const pending = [];
      fetchScoreData = () => new Promise(resolve => pending.push(resolve));
      const reopenDate = loadGames("20261214");
      state.sport = "live";
      const reopenLive = loadGames();
      const beforeRefresh = { rendered: rendered.slice(), spinners: spinners.length };
      pending[0]({ games: [{ event_id: "late-date" }] });
      pending[1]({ live: [], unavailable_sports: ["nba"] });
      await Promise.all([reopenDate, reopenLive]);
      return JSON.stringify({ beforeRefresh, rendered });
    })()
  `, context);
  const rendered = ["live", "current", "previous", "current", "live"];
  assert.deepEqual(JSON.parse(result), { beforeRefresh: { rendered, spinners: 3 }, rendered });
});

test("prefetch prioritizes visible tabs, refills three slots and stops after one pass", async () => {
  const context = loadUi();
  const result = await vm.runInContext(`
    (async () => {
      const timers = [], urls = [];
      setTimeout = (fn, delay) => { timers.push({fn, delay}); return timers.length; };
      state.visibleSports = ["mlb", "nba", "nhl", "cfb", "wvb"];
      state.sport = "mlb";
      recordSportVisit("nfl"); recordSportVisit("nfl"); recordSportVisit("nfl");
      recordSportVisit("nhl"); recordSportVisit("nhl"); recordSportVisit("nba");
      const finishes = [];
      fetchScoreData = url => {
        urls.push(url);
        return new Promise(resolve => finishes.push(() => resolve({games: []})));
      };
      schedulePrefetch();
      prefetchReady = true;
      schedulePrefetch();
      state.hasData = true;
      state.loading = true;
      schedulePrefetch();
      state.loading = false;
      document.hidden = true;
      schedulePrefetch();
      document.hidden = false;
      globalThis.navigator = {connection:{saveData:true}};
      schedulePrefetch();
      const blocked = timers.length;
      navigator.connection.saveData = false;
      schedulePrefetch();
      timers[0].fn();
      const first = urls.length;
      finishes[1]();
      await Promise.resolve();
      timers[1].fn();
      const refill = warming.size;
      finishes.forEach(finish => finish());
      await Promise.resolve();
      schedulePrefetch();
      return JSON.stringify({blocked, first, refill, delays: timers.map(t => t.delay), urls, size:lastScoreboardSlates.size});
    })()
  `, context);
  const data = JSON.parse(result);
  assert.equal(data.blocked, 0);
  assert.equal(data.first, 3);
  assert.equal(data.refill, 3);
  assert.deepEqual(data.delays, [0, 0]);
  assert.deepEqual(data.urls.map(url => new URLSearchParams(url.split("?")[1]).get("sport")), ["nhl","nba","cfb","wvb"]);
  assert.match(data.urls[2], /fbs_only=true/);
  assert.equal(data.size, 4);
});

test("opening a warming tab shares its request, and hidden prefetch is discarded", async () => {
  const context = loadUi();
  const result = await vm.runInContext(`
    (async () => {
      clearError = clearTableForFullLoad = setPollingMode = restoreScoreboardScroll = setScoreStatus = () => {};
      todayIsoLocal = () => "2025-11-15";
      prefetchReady = state.hasData = true;
      state.visibleSports = ["nba", "nhl"];
      let start;
      setTimeout = fn => { start = fn; return 1; };
      const requests = [];
      const renders = [];
      applySortAndRender = () => renders.push(state.games[0].event_id);
      fetchScoreData = (url, timeout, options, controller) => {
        return new Promise(resolve => requests.push({resolve, signal:controller.signal}));
      };
      schedulePrefetch();
      start();
      state.sport = "nba";
      state.hasData = false;
      const opening = loadGames();
      document.hidden = true;
      pausePrefetch();
      requests[0].resolve({games:[{event_id:"nba-game"}]});
      requests[1].resolve({games:[{event_id:"hidden"}]});
      await opening;
      return JSON.stringify({calls:requests.length, renders, aborted:requests.map(r => r.signal.aborted),
        size:lastScoreboardSlates.size});
    })()
  `, context);
  assert.deepEqual(JSON.parse(result), {calls:2, renders:["nba-game"], aborted:[false,true], size:1});
});

test("Favorites warms before the first tap and only restores matching, recent selections", async () => {
  const context = loadUi();
  const storage = new Map();
  context.localStorage = {
    getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value),
    removeItem: key => storage.delete(key),
  };
  const result = await vm.runInContext(`
    (async () => {
      const account = favoriteState.account = {id:"a"};
      favoriteState.items = new Map([["nba:1",{sport:"nba", team_id:"1"}]]);
      const body = favoritesScoreboardBody(), key = favoritesSlateKey(body);
      let finish, calls = 0;
      fetchScoreData = () => { calls++; return new Promise(resolve => { finish = resolve; }); };
      warmFavorites();
      const beforeTap = calls;
      state.sport = "favorites";
      const opening = fetchFavoritesSlate(account, key, body);
      finish({live:[], upcoming:[{id:"later"}], results:[]});
      await opening;
      favoritesSlate = null;
      const wrongUser = cachedFavoritesSlate({id:"b"}, key);
      const changed = cachedFavoritesSlate(account, key + "changed");
      const restored = cachedFavoritesSlate(account, key).upcoming[0].id;
      favoritesSlate = null;
      const old = JSON.parse(localStorage.getItem(savedSlateKey));
      old.at -= 301000;
      localStorage.setItem(savedSlateKey, JSON.stringify(old));
      const expired = cachedFavoritesSlate(account, key);
      clearFavoritesSlate();
      return JSON.stringify({beforeTap,calls,wrongUser,changed,restored,expired});
    })()
  `, context);
  assert.deepEqual(JSON.parse(result), {beforeTap:1,calls:1,wrongUser:null,changed:null,restored:"later",expired:null});
  assert.equal(storage.size, 0);
});

test("a new app session restores matching boards before refresh, with expiry and filter isolation", async () => {
  const saved = new Map();
  function launch() {
    const context = loadUi();
    context.localStorage = {
      getItem: key => saved.get(key) ?? null,
      setItem: (key, value) => saved.set(key, value),
    };
    const run = code => vm.runInContext(code, context);
    run(`
      todayIsoLocal = () => "2026-12-17";
      const rendered = [], spinners = [];
      clearError = clearTableForFullLoad = setPollingMode = restoreScoreboardScroll = () => {};
      captureScoreboardScroll = () => null;
      setScoreStatus = (message, loading) => { if (loading) spinners.push(message); };
      renderLiveSlate = data => rendered.push(data.live[0].id);
      applySortAndRender = () => rendered.push(state.games[0].event_id);
      favoriteState.account = { id: "fan" };
      favoriteState.items = new Map([["nba:1", {sport:"nba",team_id:"1"}]]);
    `);
    return run;
  }
  const first = launch();
  await first(`
    (async () => {
      fetchScoreData = async () => ({
        live: [{id:state.sport, sport:"nba"}], upcoming:[], results:[], games:[{event_id:state.sport}]
      });
      for (const sport of ["live", "cfb", "favorites"]) {
        state.sport = sport;
        await loadGames("20261217");
      }
    })()
  `);
  const next = launch();
  next(`
    fetchScoreData = () => new Promise(() => {});
    for (const sport of ["live", "cfb", "favorites"]) {
      state.sport = sport;
      loadGames("20261217");
    }
  `);
  assert.equal(next("rendered.join()"), "live,cfb,favorites");
  assert.equal(next("spinners.length"), 0);
  next('state.sport = "cfb"; state.filters.cfb.division = "all"; loadGames("20261217")');
  next('state.filters.cfb.division = "fbs"; loadGames("20261218")');
  assert.equal(next("spinners.length"), 2);
  const key = next('boardStorageKey("live")');
  const board = JSON.parse(saved.get(key));
  board.at -= 301000;
  saved.set(key, JSON.stringify(board));
  const expired = launch();
  expired('fetchScoreData = () => new Promise(() => {}); loadGames()');
  assert.equal(expired("spinners.length"), 1);
});

test("volleyball Plays shows set history and live points while finals show sets won", () => {
  const nodes = {};
  const $ = id => nodes[id] ??= {
    dataset: {}, classList: { toggle() {} }, setAttribute() {}, querySelectorAll: () => [],
  };
  const context = vm.createContext({ $, URLSearchParams, rankedTeamName: () => "" });
  vm.runInContext(gameDetails, context);
  const game = { status_state: "in", period: 2, away_score: 0, home_score: 1,
    period_scores: [{ period: 1, away: 21, home: 25 }, { period: 2, away: 20, home: 22 }] };
  const selection = { game, sport: "wvb", plays: [{}], section: "plays" };
  let rendered;
  context.renderGamePeriodScores = item => { rendered = item.game.period_scores; };
  context.renderGameDetailsPanels(selection);
  assert.equal($("gameDetailsScore").hidden, false);
  assert.equal($("gameDetailsStatsPanel").hidden, true);
  assert.equal(rendered, game.period_scores);
  function scores() {
    context.renderGameDetailsTitle(selection);
    return [$("gameDetailsAwayScore").textContent, $("gameDetailsHomeScore").textContent];
  }
  assert.deepEqual(scores(), ["20", "22"]);
  game.period = 3;
  assert.deepEqual(scores(), ["—", "—"]);
  game.status_state = "post";
  game.home_score = 3;
  assert.deepEqual(scores(), ["0", "3"]);
});

test("returning from the playoff bracket preserves both divisions on the first request", () => {
  for (const division of ["all", "fbs"]) {
    const context = loadUi();
    const saved = new Map();
    context.sessionStorage = {
      getItem: key => saved.get(key),
      setItem: (key, value) => saved.set(key, value),
      removeItem: key => saved.delete(key),
    };
    let click;
    const select = { addEventListener() {} };
    const link = { addEventListener: (_, fn) => { click = fn; } };
    context.document.getElementById = id => ({ cfpLink: link, cfbDivision: select })[id];
    context.division = division;
    context.window = { addEventListener() {} };
    const run = code => vm.runInContext(code, context);
    run("wireFilters(); state.filters.cfb.division = division");
    click();
    run(`
      state.filters.cfb.division = division === "all" ? "fbs" : "all";
      buildConferenceOptions = () => {};
      let requested;
      loadGames = () => { requested = state.filters.cfb.division; };
      setSport("cfb", "", { bracketDivision: takeBracketDivision() });
    `);
    assert.equal(select.value, division);
    assert.equal(run("requested"), division);
    assert.equal(run("takeBracketDivision()"), null);
  }
});

test("CBB Top 25 ignores Thrill and restores the threshold when switching back", () => {
  const context = loadUi();
  const thrill = {}, thrillGroup = { hidden: false };
  const menu = { selectedOptions: [], options: [], appendChild(option) { this.options.push(option); } };
  context.document.getElementById = id => ({ minThrill: thrill, thrillGroup, confFilter: menu })[id];
  context.Option = function(text, value) { this.text = text; this.value = value; };
  const run = code => vm.runInContext(code, context);
  run(`
    state.sport = "cbb";
    state.predictionsAvailable = true;
    state.filters.cbb = { minThrill: 70, confChoice: "top25" };
    state.games = [{ home_rank: 25, kp_thrill: 40 }, { away_rank: 1 },
                   { home_rank: 26, away_rank: 0, kp_thrill: 90 }];
    setHeaderLabels = updateCountLine = () => {};
    sortGames = games => games;
    let shown;
    renderCards = games => { shown = games; };
    buildConferenceOptions();
    applySortAndRender();
  `);
  assert.equal(menu.options[0].text, "Top 25");
  assert.equal(menu.value, "top25");
  assert.equal(thrill.disabled, true);
  assert.equal(thrillGroup.hidden, true);
  assert.equal(run("state.filters.cbb.minThrill"), 70);
  assert.equal(run("shown.length === 2 && shown.includes(state.games[0]) && shown.includes(state.games[1])"), true);
  run('state.filters.cbb.confChoice = ""; applySortAndRender()');
  assert.equal(thrillGroup.hidden, false);
  assert.equal(thrill.disabled, false);
  assert.equal(thrill.value, "70");
  assert.equal(run("shown.length === 1 && shown[0].kp_thrill === 90"), true);
});

test("CBB score refresh leaves the open conference picker untouched", () => {
  const context = loadUi();
  let writes = 0, selection = "";
  const menu = {
    options: [], selectedOptions: [],
    set innerHTML(_) { writes++; this.options = []; },
    appendChild(option) { writes++; this.options.push(option); },
    get value() { return selection; },
    set value(value) { writes++; selection = value; },
  };
  context.document.getElementById = id => id === "confFilter" ? menu : null;
  context.Option = function(text, value) { this.text = text; this.value = value; };
  const run = code => vm.runInContext(code, context);
  run(`
    state.sport = "cbb";
    state.filters.cbb.confChoice = "conf:21";
    state.games = [{ home_conf: { id: "21", short: "Pac-12" } }];
    buildConferenceOptions();
  `);
  assert.equal(selection, "conf:21");
  writes = 0;
  run("state.games[0].home_score = 42; buildConferenceOptions(); buildConferenceOptions()");
  assert.equal(writes, 0);
  run('state.games.push({ away_conf: { id: "2", short: "ACC" } }); buildConferenceOptions()');
  assert.ok(menu.options.some(option => option.text === "ACC"));
  assert.equal(selection, "conf:21");
});
