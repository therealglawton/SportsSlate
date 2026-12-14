// Loaded only by the opt-in development page. All responses stay in this tab.
(() => {
  globalThis.busySaturday = true;

  const leagues = {
    cfb: [6, 4, 900, 7, 3], cbb: [8, 2, 1200, 64, 2], nba: [5, 4, 720, 82, 2],
    nfl: [4, 4, 900, 17, 3], nhl: [5, 3, 1200, 2, 1], mch: [4, 3, 1200, 2, 1],
    mlb: [4, 9, 0, 3, 1], wvb: [4, 5, 0, 1, 1],
  };
  const cities = ["Harbor City", "Ridgeview", "Lakeshore", "Granite Falls", "Summit", "Westbrook", "Maple Hill", "Silver Lake"];
  const mascots = ["Hawks", "Rockets", "Lynx", "Bears", "Coyotes", "Pilots", "Thunder", "Orcas"];
  const players = ["Casey Wells", "Riley Brooks", "Jordan Reed"];
  const pgaLeaders = ["−8", "−6", "−5"];
  const date = new Date();
  const dateAt = days => {
    const day = new Date(date);
    day.setDate(day.getDate() + days);
    return [day.getFullYear(), day.getMonth() + 1, day.getDate()].map(value => String(value).padStart(2, "0")).join("-");
  };
  const today = dateAt(0);
  const startAt = (hour, day = today) => new Date(day + `T${String(hour).padStart(2, "0")}:00:00`).toISOString();
  const fixtureDay = (value) => (value || today).replace(/^(\d{4})(\d{2})(\d{2})$/, "$1-$2-$3");
  const gameKey = ({ sport, event_id, team_id }) => `${sport}:${event_id ? `game:${event_id}` : team_id}`;
  const team = (seed, league) => {
    const city = cities[seed % cities.length];
    const mascot = mascots[(Math.floor(seed / cities.length) + league) % mascots.length];
    const abbr = city.replace(/[^A-Z]/g, "").padEnd(2, city[1].toUpperCase()) + mascot[0];
    const color = ["#1e40af", "#166534", "#991b1b", "#581c87"][seed % 4];
    const logo = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><circle cx="20" cy="20" r="19" fill="${color}"/><text x="20" y="26" text-anchor="middle" font-size="15" font-family="sans-serif" font-weight="bold" fill="white">${abbr[0]}</text></svg>`;
    return { name: `${city} ${mascot}`, abbr, id: String(920000 + league * 20 + seed), logo: `data:image/svg+xml,${encodeURIComponent(logo)}` };
  };
  const entries = Object.entries(leagues).flatMap(([sport, [count]], league) =>
    Array.from({ length: count + 2 }, (_, index) => ({
      sport, count, league, index, id: String(910000 + league * 20 + index),
      away: team(index * 2, league), home: team(index * 2 + 1, league),
    })),
  );
  const favorites = new Map();
  const favoriteTeam = entries.find(game => game.sport === "nba").away;
  const savedGame = entries.find(game => game.sport === "nhl");
  for (const item of [
    { sport: "nba", team_id: favoriteTeam.id, label: favoriteTeam.name },
    { sport: "nhl", event_id: savedGame.id, date: today, label: `${savedGame.away.name} at ${savedGame.home.name}` },
  ]) favorites.set(gameKey(item), item);
  let account = { id: "busy-saturday", email: "demo@sportsslate.test" };
  let preferences = {};
  let elapsed = 0;
  let runningSince = performance.now();
  const elapsedTime = () => elapsed + (runningSince === null ? 0 : performance.now() - runningSince);
  const currentTick = () => Math.floor(elapsedTime() / 3000) % 120;

  function makeGame({ sport, count, league, index, id, away, home }, tick, day = today) {
    const [, periods, periodSeconds, baseline, increment] = leagues[sport];
    const upcoming = index >= count && tick < (index === count ? 8 : 30);
    const swingGame = index === 1 && ["cbb", "nba", "nfl", "nhl"].includes(sport);
    const finished = (index === 0 && tick >= 12) || (swingGame && tick >= 16);
    const overtime = swingGame && tick >= 4 && !finished;
    const late = index < 2;
    const period = overtime ? periods + 1 : late || finished ? periods : 1 + Math.floor((tick + index * 5) / 28) % periods;
    const clock = finished ? 0 : late ? Math.max(2, (overtime ? 300 : 105) - tick * 7)
      : Math.max(5, periodSeconds - ((tick * 17 + index * 81) % (periodSeconds || 1)));
    const tied = swingGame && !finished;
    const direction = index % 2 ? -1 : 1;
    const scoringTick = finished ? (index === 0 ? 12 : 16) : tick;
    const awayScore = sport === "wvb" ? 1 + index % 2 : baseline + Math.floor(scoringTick / (6 + league)) * increment;
    const homeScore = sport === "wvb" ? (finished ? 3 : Math.min(2, period - 1))
      : tied ? awayScore : Math.max(0, awayScore + direction * (index < 2 ? 1 : 3) * increment);
    const clockText = `${Math.floor(clock / 60)}:${String(clock % 60).padStart(2, "0")}`;
    const periodLabel = overtime ? "OT" : sport === "cbb" ? ["1st", "2nd"][period - 1]
      : sport === "nhl" || sport === "mch" ? ["1st", "2nd", "3rd"][period - 1] : `Q${period}`;
    const detail = upcoming ? "Scheduled" : finished ? "Final" : sport === "mlb" ? `Top ${period}`
      : sport === "wvb" ? `Set ${period}` : `${clockText} - ${periodLabel}`;
    const state = upcoming ? "pre" : finished ? "post" : "in";
    const major = index % 3 !== 2;
    const conference = major ? { id: "8", name: "Big Ten" } : { id: "99", name: "Demo Conference" };

    return {
      id, sport, date: day, title: `${away.name} at ${home.name}`, start: startAt(upcoming ? 19 : 12, day),
      away: away.name, home: home.name, away_full_name: away.name, home_full_name: home.name,
      away_abbr: away.abbr, home_abbr: home.abbr, away_logo: away.logo, home_logo: home.logo,
      away_team_id: away.id, home_team_id: home.id, away_conf: conference, home_conf: conference,
      away_conference_id: conference.id, home_conference_id: conference.id,
      away_rank: sport === "cbb" && index < 3 ? index + 8 : null,
      state, detail, period, clock, away_score: upcoming ? null : awayScore, home_score: upcoming ? null : homeScore,
      status_name: { pre: "STATUS_SCHEDULED", in: "STATUS_IN_PROGRESS", post: "STATUS_FINAL" }[state],
      urgent: !upcoming && !finished && late, network: ["ESPN", "FOX", "CBS", ""][index % 4],
      major, fbs: sport !== "cfb" || index !== 2,
      ...(sport === "nfl" || sport === "cfb" ? { football_live: state === "in" ? {
        possession: tick % 2 ? "home" : "away", ball_position: `${home.abbr} ${20 + tick % 30}`,
        down_distance: `${1 + tick % 4} & ${1 + tick % 10}`, last_play: "Simulated rushing play",
      } : null } : {}),
      ...(sport === "cbb" ? { kp_found: true, kp_away_pred: 71, kp_home_pred: 76, kp_home_wp: 62, thrill: 76 } : {}),
      ...(upcoming ? { pregame_odds: {
        provider: "Demo", spread_label: `${home.abbr} −3.5`, total: 147.5, over_price: -110, under_price: -110,
        away: { spread: 3.5, spread_price: -110, moneyline: 145 },
        home: { spread: -3.5, spread_price: -110, moneyline: -165 },
      } } : {}),
    };
  }

  const tomorrow = dateAt(1);
  const futureGames = entries.filter(entry => entry.index === 0).map(entry => makeGame({
    ...entry, id: String(Number(entry.id) + 1000), index: entry.count,
  }, 0, tomorrow));

  const scoreGame = game => ({
    ...game, event_id: game.id, start_utc: game.start, game_date: game.date, status_state: game.state, status_detail: game.detail,
    status: { in: "live", post: "final", pre: "scheduled" }[game.state],
  });
  const leaderRows = tick => players.map((name, index) => ({
    id: String(index + 1), name, position: index + 1, holes_completed: Math.min(18, 8 + index + Math.floor(tick / 4)),
    score: pgaLeaders[index], to_par: pgaLeaders[index],
  }));
  const golfCard = tick => ({ id: "919000", sport: "pga", title: "Harbor City Invitational", date: today,
    state: "in", detail: "Round 3", pga_leaders: leaderRows(tick), start: startAt(10) });

  function details(game) {
    const active = game.state === "in";
    const stat = game.sport === "nba" || game.sport === "cbb" ? "Points" : "Scoring plays";
    const playerGroups = [{ name: "Starters", columns: [{ label: stat }], rows: [{ name: players[0], values: [12] }] }];
    const periodScores = Array.from({ length: game.period }, (_, index) => ({
      period: index + 1, away: Math.floor(game.away_score / game.period) + (index < game.away_score % game.period ? 1 : 0),
      home: Math.floor(game.home_score / game.period) + (index < game.home_score % game.period ? 1 : 0),
    }));
    return {
      game: { ...scoreGame(game), period_scores: game.state === "pre" ? [] : periodScores },
      matchup_predictor: game.state === "pre" ? { away: 42, home: 58 } : null,
      win_probability: active ? { away: 47, home: 53 } : null,
      plays: game.state === "pre" ? [] : [{ id: "demo-play", period: game.period, clock: game.detail.split(" - ")[0],
        text: "Simulated scoring play", scoring: true, score_after: { away: game.away_score, home: game.home_score } }],
      box_score: game.state === "pre" ? null : { team: [{ label: stat, away: game.away_score, home: game.home_score }],
        players: { away: playerGroups, home: playerGroups } },
    };
  }

  const json = (value, status = 200) => new Response(JSON.stringify(value), {
    status, headers: { "Content-Type": "application/json" },
  });

  // Keep existing polling, filters, account UI, and overlays on their normal code paths.
  // Requests with no fixture fail here instead of falling through to a production API.
  globalThis.fetch = async (resource, options = {}) => {
    if (options.signal?.aborted) throw options.signal.reason;
    const url = new URL(typeof resource === "string" ? resource : resource.url, location.origin);
    const { pathname, searchParams: params } = url;
    const method = options.method ?? "GET";
    if (url.origin !== location.origin) return json({ detail: "No fixture for this origin" }, 404);
    if (pathname === "/api/version") return json({ version: getLocalAppVersion() });
    if (pathname === "/api/account/session") return json({ user: account });
    if (pathname === "/api/account/logout") {
      account = null;
      return json({ user: account });
    }
    if (pathname === "/api/account/preferences") {
      if (method === "PATCH") preferences = { ...preferences, ...JSON.parse(options.body) };
      return json({ preferences });
    }
    if (pathname === "/api/account/favorites") {
      if (method !== "PUT") return json({ favorites: [...favorites.values()] });
      const { saved, ...item } = JSON.parse(options.body);
      if (saved) favorites.set(gameKey(item), item);
      else favorites.delete(gameKey(item));
      return json({ ...item, saved });
    }
    if (pathname === "/api/torvik/comparison") return json({
      away: { rank: 21, adj_offense_rank: 16, adj_defense_rank: 33, adj_tempo_rank: 48 },
      home: { rank: 13, adj_offense_rank: 26, adj_defense_rank: 9, adj_tempo_rank: 31 },
    });

    const tick = currentTick();
    const games = entries.map(entry => makeGame(entry, tick));
    if (pathname === "/api/scoreboard") {
      const sports = params.getAll("sport");
      const dayGames = params.get("date") === today ? games.filter(game => sports.includes(game.sport)) : [];
      if (params.get("date") === today && sports.includes("pga")) dayGames.push({ ...golfCard(tick), round_starts: [startAt(10)] });
      return json({ games: dayGames, unavailable_sports: [] });
    }
    if (pathname === "/api/live") {
      const sports = params.getAll("sport");
      const allowed = games.filter(game => sports.includes(game.sport) && (
        params.get("major_only") !== "true" || !["cfb", "cbb", "wvb"].includes(game.sport) || game.major
      ));
      if (sports.includes("pga")) allowed.push(golfCard(tick));
      return json({ live: allowed.filter(game => game.state === "in").sort((a, b) => Number(!!b.urgent) - Number(!!a.urgent)),
        upcoming: allowed.filter(game => game.state === "pre"), lookahead_days: 7 });
    }
    if (pathname === "/api/favorites/scoreboard") {
      const wanted = JSON.parse(options.body);
      const window = params.get("window");
      const candidates = window === "recent" ? games : window === "later" ? futureGames : [...games, ...futureGames];
      const matches = candidates.filter(game => wanted.some(item => item.sport === game.sport && (
        item.event_id ? item.event_id === game.id && item.date === game.date
          : !item.team_id || [game.home_team_id, game.away_team_id].includes(item.team_id)
      )));
      return json({ date: today, live: matches.filter(game => game.state === "in"), upcoming: matches.filter(game => game.state === "pre"),
        results: matches.filter(game => game.state === "post"), lookahead_days: 7 });
    }
    if (pathname.startsWith("/api/game-details/")) {
      const game = [...games, ...futureGames].find(game => pathname === `/api/game-details/${game.sport}/${game.id}`);
      return game ? json(details(game)) : json({ detail: "Demo game not found" }, 404);
    }
    if (pathname === "/api/teams/search" || pathname === "/api/directory/search") {
      const terms = (params.get("q") || "").toLowerCase().split(/\s+/).filter(Boolean);
      const teams = games.flatMap(game => ["away", "home"].map(side => ({ sport: game.sport,
        team_id: game[side + "_team_id"], label: game[side], detail: game.sport.toUpperCase(),
        url: `/teams/${game.sport}/${game[side + "_team_id"]}`,
      }))).filter(team => terms.every(term => (team.label + " " + team.detail).toLowerCase().includes(term)));
      return json({ teams: teams.slice(0, 12), players: [] });
    }
    if (pathname === "/games") {
      const sport = params.get("sport");
      const onDate = fixtureDay(params.get("date_espn"));
      const filtered = games.filter(game => game.sport === sport && onDate === today && (params.get("fbs_only") !== "true" || game.fbs));
      return json({ games: filtered.map(scoreGame), mode: onDate > today ? "future" : "today", predictions_available: sport === "cbb" });
    }
    if (pathname === "/api/nfl/scoreboard") {
      const weeks = [-7, 0, 7].map((offset, index) => ({ start: dateAt(offset), end: dateAt(offset + 6),
        label: `Week ${12 + index}`, phase: "Regular Season" }));
      const week = [...weeks].reverse().find(week => week.start <= (params.get("date") || today)) || weeks[0];
      const current = week === weeks[1];
      return json({ season: date.getFullYear(), current, weeks, week,
        games: current ? games.filter(game => game.sport === "nfl").map(scoreGame) : [] });
    }
    if (pathname === "/mlb/games") {
      const mlbTeam = (game, side) => ({ name: game[side], abbr: game[side + "_abbr"],
        score: game[side + "_score"], logo: game[side + "_logo"] });
      return json({ games: games.filter(game => game.sport === "mlb" && fixtureDay(params.get("date")) === today)
        .map(game => ({ ...game, status: game.detail, startTime: game.start, home: mlbTeam(game, "home"),
          away: mlbTeam(game, "away"), live: game.state === "in" ? { inning_text: game.detail, outs: tick % 3 } : null })) });
    }
    if (pathname === "/pga/leaderboard") {
      const event = fixtureDay(params.get("date") || today) === today
        ? { id: "919000", name: "Harbor City Invitational", active_round: 3, status: { state: "in" } } : null;
      const leaderboard = event ? leaderRows(tick).map(player => ({ ...player, score: { display: player.score } })) : [];
      return json({ date: params.get("date") || today, event, leaderboard });
    }
    return json({ detail: "This view has no Busy Saturday fixture" }, 404);
  };

  const controls = document.createElement("section");
  controls.className = "row";
  controls.setAttribute("aria-label", "Simulation controls");
  controls.innerHTML = `<strong>Busy Saturday · simulated games</strong>
    <button type="button" class="secondary" data-pause>Pause</button>
    <button type="button" class="secondary" data-step>Next update</button>
    <button type="button" class="secondary" data-reset>Reset clock</button>
    <small class="muted" role="status" data-message></small>`;
  document.querySelector(".sports-nav").before(controls);
  const pause = controls.querySelector("[data-pause]");
  pause.addEventListener("click", () => {
    const paused = runningSince === null;
    elapsed = elapsedTime();
    runningSince = paused ? performance.now() : null;
    pause.textContent = paused ? "Pause" : "Resume";
  });
  const refresh = () => {
    loadGames(null, true);
    refreshGameDetails(true);
  };
  controls.querySelector("[data-step]").addEventListener("click", () => {
    elapsed = elapsedTime() + 3000;
    runningSince = null;
    pause.textContent = "Resume";
    refresh();
  });
  controls.querySelector("[data-reset]").addEventListener("click", () => {
    elapsed = 0;
    if (runningSince !== null) runningSince = performance.now();
    refresh();
  });

  const reportUnavailable = () => {
    controls.querySelector("[data-message]").textContent = "This destination is outside the simulated scoreboard.";
  };
  document.addEventListener("click", event => {
    if (event.target.closest("#accountAction") && !account) {
      event.stopImmediatePropagation();
      account = { id: "busy-saturday", email: "demo@sportsslate.test" };
      document.dispatchEvent(new Event("sportsslate:refresh-account"));
      return;
    }
    const link = event.target.closest("a[href]");
    if (!link || !/^\/(?:explore|teams|players|rankings|standings)(?:[/?]|$)/.test(link.getAttribute("href"))) return;
    event.preventDefault();
    reportUnavailable();
  }, true);
  document.getElementById("directorySearch").addEventListener("submit", event => {
    event.preventDefault();
    event.stopImmediatePropagation();
    reportUnavailable();
  }, true);
})();
