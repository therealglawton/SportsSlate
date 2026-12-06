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

function pgaPlayerCell(player = {}) {
  const content = document.createElement("span");
  content.className = "player-cell";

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
    row.classList.toggle("not-started", Boolean(golfer.waiting_to_start));
    row.append(
      pgaCell("Pos", String(golfer.position ?? "—")),
      pgaPlayerCell(golfer.player),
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
  pgaRows.replaceChildren(rows);
}

function resetPgaLeaderboard() {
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
  if (pgaEventId !== (event?.id ?? null)) pgaSelectedRound = null;
  pgaEventId = event?.id ?? null;
  pgaActiveRound = Number(event?.active_round) || 1;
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
