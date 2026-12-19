from dotenv import load_dotenv
load_dotenv()

import asyncio
from contextlib import asynccontextmanager
from datetime import date as Date, datetime
from fastapi import FastAPI, HTTPException, Path as PathParam, Query
from fastapi.responses import RedirectResponse, HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pathlib import Path
import os
import re
import requests
from fastapi.exception_handlers import http_exception_handler
from fastapi import Request
from services.cfp import current_bracket
from services.profile_limits import ProfileRateLimited
from routers.accounts import configure_accounts
from routers.explore import TEMPLATES, create_explore_router
from utils.dates import TZ, today_yyyymmdd_eastern
from services.espn import urls_by_event_id
from services.build import build_games_for_date
from services.game_details import GameSport, get_game_details
from services.mlb_espn import get_mlb_games, get_mlb_scoreboard_snapshot
from services.nfl_weeks import get_nfl_week
from services.pga_espn import get_pga_leaderboard
from services.slate import SPORTS, FavoritesWindow, Sport, get_day_slate, get_favorites_slate, get_live_slate
from services.team_search import search_teams
from services.torvik import get_team_comparison

def refresh_playoff_visibility():
    try:
        app.state.playoff_active = bool(current_bracket())
    except (requests.RequestException, ValueError, KeyError, TypeError):
        # Keep the last successful result during a temporary feed outage.
        pass


async def watch_playoff_visibility():
    while True:
        await asyncio.sleep(300)
        await asyncio.to_thread(refresh_playoff_visibility)


@asynccontextmanager
async def lifespan(application):
    # Warm once before serving traffic. Scoreboard requests never wait for ESPN.
    await asyncio.to_thread(refresh_playoff_visibility)
    watcher = asyncio.create_task(watch_playoff_visibility())
    try:
        yield
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


app = FastAPI(lifespan=lifespan)
app.state.playoff_active = False
ACCOUNTS_ENABLED = configure_accounts(app)

# Version management (read once at startup)
VERSION_PATH = Path(__file__).with_name("version.txt")
APP_VERSION = VERSION_PATH.read_text(encoding="utf-8").strip() if VERSION_PATH.exists() else "unknown"
app.include_router(create_explore_router(APP_VERSION, accounts_enabled=ACCOUNTS_ENABLED))

@app.exception_handler(ProfileRateLimited)
async def profile_wait(request: Request, exc: ProfileRateLimited):
    if "text/html" not in request.headers.get("accept", "").lower():
        return await http_exception_handler(request, exc)
    # Installed WKWebView builds cancel every main-frame HTTP error before
    # rendering its body. Only change presentation, never profile admission.
    agent = request.headers.get("user-agent", "")
    webview = "AppleWebKit/" in agent and "Mobile/" in agent and "Safari/" not in agent
    return TEMPLATES.TemplateResponse(
        request=request, name="profile_wait.html", context={"delay": exc.delay},
        status_code=200 if webview else 429,
        headers={**exc.headers, "X-Robots-Tag": "noindex", "Vary": "Accept, User-Agent"},
    )


# static
STATIC_DIR = Path(__file__).with_name("static")
class StaticFilesWithCache(StaticFiles):
    def file_response(self, full_path, stat_result, req_headers=None):
        response = super().file_response(full_path, stat_result, req_headers)
        # Cache static files for 1 day, but allow validation with ETag
        response.headers["Cache-Control"] = "public, max-age=86400, must-revalidate"
        return response

app.mount("/static", StaticFilesWithCache(directory=str(STATIC_DIR)), name="static")

@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(STATIC_DIR / "favicon.ico")


@app.get("/manifest.webmanifest", include_in_schema=False)
def web_app_manifest():
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/service-worker.js", include_in_schema=False)
def service_worker():
    return FileResponse(
        STATIC_DIR / "js" / "service-worker.js",
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/ui")


@app.get("/privacy", response_class=FileResponse, include_in_schema=False)
def privacy_policy():
    return FileResponse(Path(__file__).with_name("privacy.html"), media_type="text/html")


@app.get("/terms", response_class=FileResponse, include_in_schema=False)
def terms_of_service():
    return FileResponse(Path(__file__).with_name("terms.html"), media_type="text/html")


# UI file
UI_PATH = Path(__file__).with_name("ui.html")
UI_PGA_DEV_PATH = Path(__file__).with_name("ui_pga_dev.html")


def version_icon_links(html: str) -> str:
    return re.sub(
        r'href="(/static/(?:favicon-(?:16|32)\.png|icons/apple-touch-icon\.png))"',
        lambda match: f'href="{match[1]}?v={APP_VERSION}"',
        html,
    )


@app.get("/ui", response_class=HTMLResponse)
def ui():
    return render_scoreboard()


@app.get("/dev/busy-saturday", response_class=HTMLResponse, include_in_schema=False)
def busy_saturday():
    return render_scoreboard(demo=True)


def render_scoreboard(*, demo: bool = False) -> HTMLResponse:
    html_content = UI_PATH.read_text(encoding="utf-8")
    if app.state.playoff_active:
        html_content = html_content.replace('id="cfpLink" hidden', 'id="cfpLink"')
    # Inject version into asset URLs and meta tag for cache busting
    # Use regex to handle existing version numbers in script tags
    # Replace CSS href
    html_content = re.sub(
        r'href="/static/css/(ui|directory_search)\.css(\?v=[^"]*)?',
        lambda match: f'href="/static/css/{match[1]}.css?v={APP_VERSION}',
        html_content
    )
    
    # Replace JS src (handles existing ?v=XX)
    html_content = re.sub(
        r'src="/static/js/(ui|game_details|account|favorites|favorites_api|pwa|directory_search)\.js(\?v=[^"]*)?',
        lambda match: f'src="/static/js/{match[1]}.js?v={APP_VERSION}',
        html_content
    )

    # Replace PGA asset URLs as well so mobile clients don't keep stale leaderboard code
    html_content = re.sub(
        r'href="/static/css/pga_dev\.css(\?v=[^"]*)?',
        f'href="/static/css/pga_dev.css?v={APP_VERSION}',
        html_content,
    )
    html_content = re.sub(
        r'src="/static/js/pga_dev\.js(\?v=[^"]*)?',
        f'src="/static/js/pga_dev.js?v={APP_VERSION}',
        html_content,
    )
    
    # Replace meta tag version attribute
    html_content = html_content.replace(
        'content=""',
        f'content="{APP_VERSION}"'
    )

    if demo:
        html_content = html_content.replace(
            '<!-- Scoreboard development script -->',
            f'<script src="/static/js/busy_saturday.js?v={APP_VERSION}"></script>',
        )

    if ACCOUNTS_ENABLED or demo:
        html_content = html_content.replace(
            '<div id="accountBar" class="account-bar" hidden>',
            '<div id="accountBar" class="account-bar">',
        )
    
    return HTMLResponse(
        content=version_icon_links(html_content),
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Referrer-Policy": "no-referrer",
            **({"X-Robots-Tag": "noindex"} if demo else {}),
        },
    )


@app.get("/ui/pga-dev", response_class=HTMLResponse)
def ui_pga_dev():
    html_content = UI_PGA_DEV_PATH.read_text(encoding="utf-8")

    html_content = re.sub(
        r'href="/static/css/pga_dev\.css(\?v=[^"]*)?',
        f'href="/static/css/pga_dev.css?v={APP_VERSION}',
        html_content,
    )
    html_content = re.sub(
        r'src="/static/js/pga_dev\.js(\?v=[^"]*)?',
        f'src="/static/js/pga_dev.js?v={APP_VERSION}',
        html_content,
    )
    html_content = html_content.replace('content=""', f'content="{APP_VERSION}"')

    return HTMLResponse(
        content=version_icon_links(html_content),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )

# Version endpoint (lightweight, for cache invalidation)
@app.get("/api/version")
def get_version():
    return {
        "version": APP_VERSION
    }

# ---- UI contract endpoints ----

@app.get("/urls/espn")
def urls_espn(date_espn: str | None = Query(default=None), sport: str | None = Query(default="cbb")):
    date_espn = date_espn or today_yyyymmdd_eastern()
    sport = (sport or "cbb").lower()
    m = urls_by_event_id(date_espn, sport)
    # Keep extra fields if you want; UI ignores them.
    return {"date_espn": date_espn, "sport": sport, "count": len(m), "urls_by_event_id": m}

@app.get("/games")
def games(
    date_espn: str | None = Query(default=None),
    date_kp: str | None = Query(default=None),
    sport: str | None = Query(default="cbb"),
    fbs_only: bool = False,
):
    date_espn = date_espn or today_yyyymmdd_eastern()
    date_kp = date_kp or date_espn
    return build_games_for_date(date_espn, date_kp, sport.lower() if sport else "cbb", fbs_only=fbs_only)


@app.get("/api/live")
def live_slate(date: Date | None = None, sport: list[Sport] | None = Query(default=None), major_only: bool = False):
    return get_live_slate(sport or list(SPORTS), date or datetime.now(TZ).date(), major_only=major_only)


@app.get("/api/scoreboard")
def day_slate(date: Date, sport: list[Sport] = Query(min_length=1, max_length=len(SPORTS))):
    return get_day_slate(sport, date)


class FavoriteScoreboardSelection(BaseModel):
    sport: Sport
    team_id: str = Field(default="", pattern=r"^(?:[0-9]{1,20})?$")
    event_id: str | None = Field(default=None, pattern=r"^[0-9]{1,20}$")
    date: Date | None = None


@app.post("/api/favorites/scoreboard")
def favorites_scoreboard(favorites: list[FavoriteScoreboardSelection], window: FavoritesWindow = "all"):
    teams = [(item.sport, item.team_id) for item in favorites if item.event_id is None]
    games = [(item.sport, item.event_id, item.date) for item in favorites if item.event_id and item.date]
    return get_favorites_slate(teams, saved_games=games, window=window)


@app.get("/api/nfl/scoreboard")
def nfl_scoreboard(date: Date | None = None):
    return get_nfl_week(date)


@app.get("/api/teams/search")
def team_search(q: str = Query(min_length=2, max_length=80)):
    return search_teams(q)

@app.get("/api/game-details/{sport}/{event_id}")
def game_details(
    sport: GameSport, date: Date, event_id: str = PathParam(pattern=r"^[0-9]{1,20}$"),
    team: str = Query(default="", pattern=r"^(?:[0-9]{1,20})?$"),
):
    return get_game_details(sport, event_id, date, team_id=team)


@app.get("/api/torvik/comparison")
def torvik_comparison(date: Date, away: str = Query(min_length=1, max_length=120), home: str = Query(min_length=1, max_length=120)):
    try:
        return get_team_comparison(date, away, home)
    except (requests.RequestException, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Torvik ratings are temporarily unavailable.") from exc


# Optional: mount debug routes only when DEBUG=1
if os.getenv("DEBUG", "0") == "1":
    from routers.debug import router as debug_router
    app.include_router(debug_router)

@app.get("/mlb/games")
def mlb_games(date: str):
    scoreboard = get_mlb_scoreboard_snapshot(date)
    return {
        "date": date,
        "games": get_mlb_games(date, use_summary_fallback=not scoreboard.stale, scoreboard=scoreboard.data),
        "snapshot": scoreboard.metadata(),
    }


@app.get("/pga/leaderboard")
def pga_leaderboard(date: str | None = Query(default=None), limit: int = Query(default=0, ge=0, le=500)):
    # limit=0 means no limit (display full field)
    return get_pga_leaderboard(date_yyyymmdd=date, limit=limit)


@app.get("/cfb/bracket")
def playoff_bracket(request: Request, availability: bool = False):
    try:
        bracket = current_bracket()
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(503, "Playoff schedule temporarily unavailable") from exc
    if availability:
        return {"active": bool(bracket)}
    if not bracket:
        return RedirectResponse("/ui?sport=cfb")
    return TEMPLATES.TemplateResponse(request=request, name="cfp.html", context={"bracket": bracket, "version": APP_VERSION})
