# SportsSlate notes for coding agents

SportsSlate is a FastAPI app (`app.py`, `services/`, `routers/`) that serves a scoreboard page
(`ui.html`, `static/js/ui.js`, `static/css/ui.css`). Most people use it as an installed app (PWA)
on iPhone, so check changes against iOS Safari behavior, not only desktop Chrome.

## Before you push

- Run both test suites, as CI does (`.github/workflows/checks.yml`):
  - `python -m unittest discover -s tests -v`
  - `node --test tests/ui.test.cjs`
- Bump `version.txt` with every change people will see. The page compares it with the server's
  version and reloads, which is how installed apps pick up new code.

## Busy Saturday

Run `SPORTSSLATE_ENABLE_BUSY_SATURDAY=1 python -m uvicorn app:app --port 8799`, then open
`http://localhost:8799/dev/busy-saturday`. The route is disabled unless the flag is set.
It loads the regular scoreboard and supplies simulated responses in the browser, including a
demo account with seeded favorites. Pause, advance one update, or reset the clock to reproduce
UI issues. Keep fixtures in `static/js/busy_saturday.js` in sync with API response shape changes.
The simulator exercises UI behavior. It does not test production feed ingestion or server ranking.

## Live Now rules

These fix bugs that only showed up on iPhone: the page jumped to the top of Live Now every
3 seconds while scores refreshed. Desktop Chrome hides the problem, so don't undo them.

- **Update cards in place.** Live Now refreshes every 3 seconds. `renderLiveSlate` builds the new
  cards off-screen and `updateLiveSlateCards` / `morphElement` copy only what changed onto the
  cards already on screen. Don't go back to replacing the whole board (`replaceChildren`,
  `innerHTML = ""`) on refresh: in compact view every scoreboard is a CSS size container, and
  rebuilding them made iOS Safari jump to the top.
- **Cards are plain blocks with an overlay button.** A Live Now card is an `<article>` with a
  full-card `.game-card-details-trigger` button, like the sport tab cards. Don't make the whole
  card a `<button>`. The trigger is the one element `morphElement` always replaces, so its click
  handler carries the latest game. Put any new click handlers on that trigger, not inside the card.
- **No `:has()` rules on cards that refresh.** Use a class set in JavaScript instead, as
  `.live-now-card-footer-spot-only` does.
- **Scroll position is saved and restored around refreshes** (`captureScoreboardScroll`,
  `restoreScoreboardScroll`), for the sport tabs as well as Live Now. Don't add a timer that
  keeps scrolling the reader back after a refresh: iPhone's tap-the-status-bar scroll to the top
  sends no touch events, so it can't tell that apart from a jump and undoes the reader's tap.

## Live Now game order

The order should stay calm while scores change every 3 seconds.

- `services/slate.py` `_sort_live` ranks by game stage first (overtime, close finish in the last
  2 minutes, late game, the rest), then puts games with a win probability ahead of those without,
  then groups them as toss-up, competitive or lopsided (`TOSS_UP_PROBABILITY_GAP`,
  `COMPETITIVE_PROBABILITY_GAP`, or the score margin when there's no probability). Start time
  breaks ties. Don't sort by the exact probability: it moves on almost every play.
- If a win probability refresh fails, the last value keeps ranking the game for up to
  `PROBABILITY_MAX_AGE_SECONDS`, so it doesn't drop down the list and jump back.
- `_sort_live` marks overtime and close finishes `urgent`. In the browser, `heldLiveSlateOrder`
  changes the order on screen at most once every `LIVE_REORDER_MS` (one minute), or right away
  when a game becomes urgent. While the reader is scrolled down, the order holds.
