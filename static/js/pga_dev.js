const pgaRows = document.getElementById("rows");
const pgaName = document.getElementById("eventName");
const pgaDetail = document.getElementById("eventDetail");
const pgaRounds = document.getElementById("roundSelect");
const pgaThruHeading = document.getElementById("pgaThruHeading");
let pgaLeaderboard = [];
let pgaEventId = null;
let pgaActiveRound = 1;
let pgaSelectedRound = null;
let pgaTimezone = "EDT";
let pgaLeaderboardDate = "";
let pgaScorecard;
let pgaScorecardGolfer;
let pgaScorecardRound;
const PGA_SCORECARD_RESULTS = {
  eagle: "Eagle or better",
  birdie: "Birdie",
  bogey: "Bogey",
  double: "Double bogey or worse",
};

function scoreClass(displayScore) {
  const text = String(displayScore || "").toUpperCase();
  if (text === "E") return "score-even";
  if (text.startsWith("+")) return "score-over";
  if (text.startsWith("-")) return "score-under";
  return "";
}

function parseTeeTime(raw, tournamentTz = "EDT") {
  if (!raw || typeof raw !== 'string') return null;

  // ESPN format: Thu Apr 02 16:36:00 PDT 2026
  // Timezone offsets (minutes behind UTC, e.g., EDT is UTC-4 = 240 minutes behind)
  const tzOffsets = {
    PST: 480,   // UTC-8
    PDT: 420,   // UTC-7
    MST: 420,   // UTC-7
    MDT: 360,   // UTC-6
    CST: 360,   // UTC-6
    CDT: 300,   // UTC-5
    EST: 300,   // UTC-5
    EDT: 240,   // UTC-4
    HST: 600,   // UTC-10
    UTC: 0,
    GMT: 0,
  };

  const parts = raw.trim().split(/\s+/);
  if (parts.length >= 6) {
    const monthNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const month = monthNames.indexOf(parts[1]);
    const day = Number(parts[2]);
    const timeParts = parts[3].split(':').map((p) => Number(p));
    const year = Number(parts[5]);
    if (month >= 0 && !Number.isNaN(day) && timeParts.length === 3 && !Number.isNaN(year)) {
      // Use tournament timezone (passed from backend) instead of ESPN's label
      // Convert tournament's local time to UTC, then browser displays in user's local TZ
      const offsetMins = tzOffsets[tournamentTz] ?? 0;
      const utcMs = Date.UTC(year, month, day, timeParts[0], timeParts[1], timeParts[2]);
      const correctedMs = utcMs + offsetMins * 60000; // Add offset to convert from tournament TZ to UTC
      return new Date(correctedMs);
    }
  }

  return null;
}


function pgaTeeTime(raw) {
  const parsed = parseTeeTime(raw, pgaTimezone);
  if (parsed && !Number.isNaN(parsed.valueOf())) {
    return parsed.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }
  const match = raw?.match(/(\d{1,2}):(\d{2})\s*(AM|PM)?/i);
  if (!match) return "—";
  if (match[3]) return match[1] + ":" + match[2] + " " + match[3].toUpperCase();
  const hour = Number(match[1]);
  return (hour % 12 || 12) + ":" + match[2] + (hour >= 12 ? " PM" : " AM");
}

function pgaCell(label, content, className = "") {
  const cell = document.createElement("td");
  cell.dataset.label = label;
  if (className) cell.className = className;
  cell.append(content);
  return cell;
}

function pgaPlayerCell(golfer, round) {
  const player = golfer.player || {};
  const content = document.createElement("button");
  content.type = "button";
  content.className = "player-cell";
  content.setAttribute("aria-label", "Scorecard for " + (player.name || "Unknown golfer"));
  content.setAttribute("aria-haspopup", "dialog");
  content.addEventListener("click", () => openPgaScorecard(golfer, round));

  const country = document.createElement("span");
  country.className = "player-country";
  country.textContent = player.country || "";
  country.hidden = !country.textContent;
  content.appendChild(country);

  if (player.country_flag) {
    try {
      const url = new URL(player.country_flag);
      if (url.protocol === "https:") {
        country.hidden = true;
        const flag = document.createElement("img");
        flag.className = "player-flag";
        flag.alt = player.country || "";
        flag.decoding = "async";
        flag.addEventListener("error", () => {
          flag.remove();
          country.hidden = !country.textContent;
        }, { once: true });
        flag.src = url.href;
        content.appendChild(flag);
      }
    } catch {
      // The name is still shown when there is no valid flag URL.
    }
  }
  const name = document.createElement("span");
  name.className = "player-name";
  name.textContent = player.name || "Unknown";
  content.appendChild(name);
  return pgaCell("Player", content);
}

function openPgaScorecard(golfer, round) {
  if (!pgaScorecard) {
    pgaScorecard = document.createElement("dialog");
    pgaScorecard.className = "pga-scorecard";
    pgaScorecard.setAttribute("aria-labelledby", "pgaScorecardTitle");
    pgaScorecard.innerHTML = `
      <header class="pga-scorecard-header">
        <div><span>Scorecard</span><h2 id="pgaScorecardTitle"></h2>
          <a class="pga-scorecard-profile" hidden>Golfer profile</a>
        </div>
        <button type="button" class="pga-scorecard-close" autofocus>Back to leaderboard</button>
      </header>
      <dl class="pga-scorecard-summary">
        <div><dt>Position</dt><dd data-position></dd></div>
        <div><dt>To par</dt><dd data-to-par></dd></div>
        <div><dt>Country</dt><dd data-country></dd></div>
      </dl>
      <div class="pga-scorecard-rounds" role="group" aria-label="Scorecard round"></div>
      <div class="pga-scorecard-body" aria-live="polite"></div>`;
    pgaScorecard.querySelector(".pga-scorecard-close").addEventListener("click", () => pgaScorecard.close());
    pgaScorecard.addEventListener("close", () => {
      const golfer = pgaScorecardGolfer;
      pgaScorecardGolfer = null;
      if (golfer) pgaScorecardTrigger(pgaGolferKey(golfer))?.focus({ preventScroll: true });
    });
    document.body.appendChild(pgaScorecard);
  }
  pgaScorecardGolfer = golfer;
  const scoredRounds = Object.keys(golfer.scorecard || {}).map(Number);
  const hasSelectedRound = golfer.scorecard?.[round] || (!golfer.player_status && golfer.round_tee_times?.[round]);
  pgaScorecardRound = round <= pgaActiveRound && !hasSelectedRound && scoredRounds.length
    ? Math.max(...scoredRounds) : round;
  renderPgaScorecard();
  pgaScorecard.showModal();
}

function pgaGolferKey(golfer) {
  return String(golfer.player?.id || golfer.player?.name);
}

function pgaScorecardTrigger(key) {
  return Array.from(pgaRows.querySelectorAll(".player-cell")).find(
    button => button.closest("tr").dataset.golfer === key,
  );
}

function pgaScorecardNine(holes, firstHole, lastHole, title, subtotal) {
  const table = document.createElement("table");
  table.className = "pga-scorecard-nine";
  const caption = table.createCaption();
  caption.textContent = title;
  const heading = table.createTHead().insertRow();
  const body = table.createTBody();
  const parRow = body.insertRow();
  const scoreRow = body.insertRow();
  const addHeading = (row, text, scope) => {
    const cell = document.createElement("th");
    cell.scope = scope;
    cell.textContent = text;
    row.appendChild(cell);
  };
  addHeading(heading, "Hole", "col");
  addHeading(parRow, "Par", "row");
  addHeading(scoreRow, "Strokes", "row");
  let strokesTotal = 0;
  let parTotal = 0;
  let knownPars = 0;
  for (let number = firstHole; number <= lastHole; number++) {
    addHeading(heading, number, "col");
    const [strokes, par] = holes[number] || [];
    parRow.insertCell().textContent = par ?? "—";
    const cell = scoreRow.insertCell();
    cell.textContent = strokes ?? "—";
    strokesTotal += strokes || 0;
    if (par == null) continue;
    knownPars++;
    parTotal += par;
    const delta = strokes - par;
    const result = delta <= -2 ? "eagle" : delta === -1 ? "birdie" :
      delta === 1 ? "bogey" : delta >= 2 ? "double" : "";
    if (result) {
      const label = PGA_SCORECARD_RESULTS[result];
      cell.replaceChildren(pgaScorecardMark(result, strokes));
      cell.setAttribute("aria-label", strokes + " strokes, " + label);
      cell.title = label;
    }
  }
  addHeading(heading, subtotal, "col");
  parRow.insertCell().textContent = knownPars === lastHole - firstHole + 1 ? parTotal : "—";
  scoreRow.insertCell().textContent = strokesTotal || "—";
  return table;
}

function pgaScorecardMark(result, strokes = "") {
  const mark = document.createElement("span");
  mark.className = "pga-scorecard-mark";
  mark.dataset.result = result;
  mark.textContent = strokes;
  mark.setAttribute("aria-hidden", "true");
  return mark;
}

function renderPgaScorecard() {
  const golfer = pgaScorecardGolfer;
  const rounds = pgaScorecard.querySelector(".pga-scorecard-rounds");
  const body = pgaScorecard.querySelector(".pga-scorecard-body");
  const round = pgaScorecardRound;
  pgaScorecard.querySelector("h2").textContent = golfer.player?.name || "Unknown golfer";
  const profile = pgaScorecard.querySelector(".pga-scorecard-profile");
  const playerId = String(golfer.player?.id || "");
  profile.hidden = !/^[0-9]{1,20}$/.test(playerId);
  if (!profile.hidden) {
    const params = new URLSearchParams({ from_leaderboard: "1" });
    if (pgaLeaderboardDate) params.set("date", pgaLeaderboardDate);
    profile.href = "/players/pga/" + playerId + "?" + params;
  }
  pgaScorecard.querySelector("[data-position]").textContent = golfer.position ?? golfer.player_status ?? "—";
  pgaScorecard.querySelector("[data-to-par]").textContent = golfer.waiting_to_start ? "—" : golfer.score?.display || "—";
  pgaScorecard.querySelector("[data-country]").textContent = golfer.player?.country || "—";
  const available = new Set([round, ...Object.keys(golfer.scorecard || {}).map(Number)]);
  for (const number of Object.keys(golfer.round_tee_times || {}).map(Number)) {
    if (number <= pgaActiveRound || !golfer.player_status) available.add(number);
  }
  const focusedRound = rounds.contains(document.activeElement) ? document.activeElement.value : null;
  rounds.replaceChildren();
  for (const number of [...available].sort((a, b) => a - b)) {
    const button = document.createElement("button");
    button.type = "button";
    button.value = String(number);
    button.textContent = number > 4 ? "Playoff" : "Round " + number;
    button.setAttribute("aria-pressed", String(round === number));
    button.addEventListener("click", () => {
      pgaScorecardRound = number;
      renderPgaScorecard();
    });
    rounds.appendChild(button);
    if (button.value === focusedRound) button.focus({ preventScroll: true });
  }
  body.replaceChildren();
  const holes = golfer.scorecard?.[round];
  if (!holes || !Object.keys(holes).length) {
    const message = document.createElement("p");
    const tee = golfer.round_tee_times?.[round] || (round === pgaActiveRound ? golfer.tee_time : null);
    message.textContent = tee && !golfer.player_status && round >= pgaActiveRound
      ? "Tee time · " + pgaTeeTime(tee) : "Hole-by-hole scores are unavailable for this round.";
    body.appendChild(message);
    return;
  }
  if (round > 4) {
    const lastHole = Math.max(...Object.keys(holes).map(Number));
    body.appendChild(pgaScorecardNine(holes, 1, lastHole, "Playoff holes", "Total"));
  } else {
    body.append(pgaScorecardNine(holes, 1, 9, "Front nine", "Out"), pgaScorecardNine(holes, 10, 18, "Back nine", "In"));
  }
  const total = document.createElement("p");
  total.className = "pga-scorecard-total";
  const strokes = Object.values(holes).reduce((sum, [value]) => sum + value, 0);
  total.textContent = strokes + " strokes · " + Object.keys(holes).length + (round > 4 ? " playoff" : " of 18") + " holes";
  const legend = document.createElement("p");
  legend.className = "pga-scorecard-legend";
  for (const [result, label] of Object.entries(PGA_SCORECARD_RESULTS)) {
    const item = document.createElement("span");
    item.append(pgaScorecardMark(result), label);
    legend.appendChild(item);
  }
  body.append(total, legend);
}

function renderPgaRows() {
  if (!pgaRows) return;
  const selected = pgaSelectedRound || pgaActiveRound;
  const futureRound = selected > pgaActiveRound;
  const thruLabel = futureRound ? "Tee time" : "Thru";
  if (pgaThruHeading) pgaThruHeading.textContent = thruLabel;
  const rows = document.createDocumentFragment();
  for (const golfer of pgaLeaderboard) {
    const activeRound = selected === pgaActiveRound;
    const holes = golfer.round_holes?.[selected] ?? (activeRound ? golfer.holes_completed : null);
    const score = golfer.waiting_to_start ? "—" : (golfer.score?.display || "—");
    const roundScore = futureRound ? "—" : (golfer.round_to_par?.[selected] ?? "—");
    const thru = (activeRound || futureRound) && golfer.player_status ? golfer.player_status
      : futureRound ? pgaTeeTime(golfer.round_tee_times?.[selected])
      : activeRound && golfer.not_started && golfer.tee_time ? pgaTeeTime(golfer.tee_time) : (holes ?? "—");
    const row = document.createElement("tr");
    row.dataset.golfer = pgaGolferKey(golfer);
    row.classList.toggle("not-started", Boolean(golfer.waiting_to_start));
    row.addEventListener("click", event => {
      if (!event.target.closest("button")) openPgaScorecard(golfer, selected);
    });
    row.append(
      pgaCell("Pos", String(golfer.position ?? "—")),
      pgaPlayerCell(golfer, selected),
      pgaCell("To Par", score, scoreClass(score)),
      pgaCell(thruLabel, String(thru)),
      pgaCell("Round", String(roundScore), scoreClass(roundScore)),
    );
    rows.appendChild(row);
  }

  if (!pgaLeaderboard.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.textContent = "No leaderboard available.";
    row.appendChild(cell);
    rows.appendChild(row);
  }
  const focusedGolfer = pgaRows.contains(document.activeElement)
    ? document.activeElement.closest("tr")?.dataset.golfer : null;
  pgaRows.replaceChildren(rows);
  if (focusedGolfer) pgaScorecardTrigger(focusedGolfer)?.focus({ preventScroll: true });
}

function resetPgaLeaderboard() {
  if (pgaScorecard?.open) pgaScorecard.close();
  pgaEventId = null;
  pgaSelectedRound = null;
  if (pgaName) pgaName.textContent = "Loading leaderboard…";
  if (pgaDetail) pgaDetail.textContent = "";
  if (pgaRows) pgaRows.replaceChildren();
  if (pgaRounds) {
    pgaRounds.replaceChildren();
    pgaRounds.disabled = true;
  }
}

function renderPgaLeaderboard(data) {
  const event = data.event;
  const previousRound = pgaActiveRound;
  if (pgaEventId !== (event?.id ?? null) && pgaScorecard?.open) pgaScorecard.close();
  if (pgaEventId !== (event?.id ?? null)) pgaSelectedRound = null;
  pgaEventId = event?.id ?? null;
  pgaActiveRound = Number(event?.active_round) || 1;
  pgaLeaderboardDate = (data.date || "").replace(/^(\d{4})(\d{2})(\d{2})$/, "$1-$2-$3");
  pgaTimezone = event?.tournament_timezone || "EDT";
  pgaLeaderboard = data.leaderboard || [];
  if (pgaName) pgaName.textContent = event?.name || "No tournament found";
  if (pgaDetail) pgaDetail.textContent = event ? "Field: " + (data.total_count ?? pgaLeaderboard.length) + " players" : "";

  if (pgaRounds) {
    const state = event?.status?.state;
    const nextRound = pgaActiveRound + 1;
    const hasNextTeeTimes = state !== "post" && pgaLeaderboard.some(
      golfer => !golfer.player_status && golfer.round_tee_times?.[nextRound],
    );
    const lastSelectableRound = hasNextTeeTimes ? nextRound : pgaActiveRound;
    if (pgaSelectedRound > lastSelectableRound) pgaSelectedRound = null;
    pgaRounds.replaceChildren();
    for (let round = 1; event && round <= Math.max(4, lastSelectableRound); round++) {
      const label = round > 4 ? "Playoff" : "Round " + round;
      const option = new Option(label, String(round));
      option.disabled = round > lastSelectableRound;
      pgaRounds.appendChild(option);
    }
    pgaRounds.value = String(pgaSelectedRound || pgaActiveRound);
    pgaRounds.disabled = !event || (state === "pre" && !hasNextTeeTimes);
  }
  renderPgaRows();
  if (pgaScorecard?.open) {
    const updated = pgaLeaderboard.find(golfer => pgaGolferKey(golfer) === pgaGolferKey(pgaScorecardGolfer));
    if (updated && (pgaActiveRound !== previousRound || JSON.stringify(updated) !== JSON.stringify(pgaScorecardGolfer))) {
      pgaScorecardGolfer = updated;
      renderPgaScorecard();
    }
  }
}

pgaRounds?.addEventListener("change", () => {
  pgaSelectedRound = Number(pgaRounds.value) || null;
  renderPgaRows();
});

if (pgaRows && !document.getElementById("cardBoard")) {
  resetPgaLeaderboard();
  fetch("/pga/leaderboard?limit=0", { cache: "no-store" })
    .then((response) => {
      if (!response.ok) throw new Error("Unable to load the leaderboard.");
      return response.json();
    })
    .then(renderPgaLeaderboard)
    .catch(() => {
      if (pgaName) pgaName.textContent = "Leaderboard temporarily unavailable.";
    });
}
