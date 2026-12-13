from pathlib import Path
import re
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Path as PathParam, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from services.profile_limits import admit_profile
from services.explore import (
    FOOTBALL_DIVISIONS, WILD_CARD_FIRST_SEED, ExploreSport, FeedUnavailable, LEAGUES, PlayerSport,
    get_golfer_activity, get_player, get_player_log, get_standings, get_team,
)
from services.directory_search import search_directory
from services.rankings import COLLEGE_POLLS, RANKING_SPORTS, get_college_poll, get_power_rankings


TEMPLATES = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))
ID_PATTERN = r"^[0-9]{1,20}$"
STANDINGS_LEAGUES = {sport: label for sport, label in LEAGUES.items() if sport not in {"wvb", "mch", "pga"}}


def pro_standings_filters(sport: str, groups: list[dict], conference, division, legacy_id: str) -> dict | None:
    conferences = {}
    divisions = {}
    for entry in groups:
        parent = entry.get("conference")
        if not parent:
            continue
        conferences[parent["key"]] = parent
        if entry.get("division_key"):
            item = divisions.setdefault(entry["division_key"], {"label": entry["division_name"], "conferences": []})
            item["conferences"].append(parent["key"])
    if not conferences:
        return None
    if conference is None and division is None and legacy_id:
        parent = next((item for item in conferences.values() if item["id"] == legacy_id), None)
        child = next((entry for entry in groups if entry["id"] == legacy_id and entry.get("division_key")), None)
        if parent:
            conference = parent["key"]
        elif child:
            conference, division = child["conference"]["key"], child["division_key"]
    conference = conference if conference in conferences else ""
    if division not in divisions or (conference and conference not in divisions[division]["conferences"]):
        division = ""
    return {
        "conference": conference, "division": division,
        "conferences": conferences, "divisions": divisions,
        "conference_parameter": "league" if sport == "mlb" else "conference",
        "division_parameter": "mlb_division" if sport == "mlb" else "pro_division",
        "conference_label": "League" if sport == "mlb" else "Conference",
    }


def create_explore_router(version: str, *, accounts_enabled: bool) -> APIRouter:
    router = APIRouter(default_response_class=HTMLResponse)

    def page(request: Request, view: str, *, status: int = 200, **context):
        return TEMPLATES.TemplateResponse(
            request, "explore.html", {
                "view": view, "version": version, "leagues": LEAGUES, "standings_leagues": STANDINGS_LEAGUES,
                "accounts_enabled": accounts_enabled, "ranking_sports": RANKING_SPORTS, **context,
            },
            status_code=status, headers={"Cache-Control": "no-cache"},
        )

    @router.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
    async def robots():
        return "User-agent: *\nDisallow: /players/\nDisallow: /teams/\nDisallow: /api/\nDisallow: /games\nDisallow: /ui?\n"

    @router.get("/explore", include_in_schema=False)
    def explore(request: Request, q: str = Query(default="", max_length=80)):
        query = q.strip()
        results = search_directory(query) if len(query) >= 2 else None
        return page(request, "explore", title="Search", query=query, results=results)

    @router.get("/api/directory/search", response_class=JSONResponse)
    def directory_search(q: str = Query(min_length=2, max_length=80)):
        results = search_directory(q)
        return {
            "teams": [
                {"label": row["label"], "detail": LEAGUES[row["sport"]], "url": f"/teams/{row['sport']}/{row['team_id']}"}
                for row in results["teams"][:5]
            ],
            "players": [
                {"label": row["label"], "detail": row["team"] or LEAGUES[row["sport"]],
                 "url": f"/players/{row['sport']}/{row['player_id']}"}
                for row in results["players"][:5]
            ],
            "unavailable": results["players_unavailable"] or bool(results["unavailable_sports"]),
        }

    @router.get("/standings", include_in_schema=False)
    def standings(
        request: Request, sport: ExploreSport = "nfl", division: Literal["fbs", "fcs", "d2", "d3"] = "fbs",
        group: str = Query(default="", max_length=50),
        league: Literal["", "al", "nl"] | None = None,
        mlb_division: Literal["", "east", "central", "west"] | None = None,
        conference: Literal["", "afc", "nfc", "east", "west"] | None = None,
        pro_division: str | None = Query(default=None, max_length=24),
        view: Literal["division", "wild-card"] = "division",
    ):
        if sport not in STANDINGS_LEAGUES:
            return RedirectResponse("/standings")
        if sport != "cfb":
            division = "fbs"
        group_prefix = f"{sport}/{division}/"
        if sport == "mlb":
            conference, pro_division = league, mlb_division
        supports_wild_card = sport in WILD_CARD_FIRST_SEED
        wild_card = supports_wild_card and view == "wild-card"
        try:
            data = get_standings(sport, division, wild_card=True) if wild_card else get_standings(sport, division)
        except FeedUnavailable:
            return page(request, "standings", status=502, title="Standings", sport=sport, division=division,
                        divisions=FOOTBALL_DIVISIONS, group=group, data=None,
                        error="Standings are temporarily unavailable. Try again in a moment.",
                        supports_wild_card=supports_wild_card, wild_card=wild_card)
        legacy_id = group.removeprefix(group_prefix) if group.startswith(group_prefix) else ""
        hierarchy = pro_standings_filters(sport, data["groups"], conference, pro_division, legacy_id)
        if not any(group == group_prefix + entry["id"] for entry in data["groups"]):
            group = ""
        return page(request, "standings", title="Standings", sport=sport, division=division,
                    divisions=FOOTBALL_DIVISIONS, group=group, group_prefix=group_prefix, data=data, hierarchy=hierarchy,
                    supports_wild_card=supports_wild_card, wild_card=wild_card)

    @router.get("/rankings", include_in_schema=False)
    def rankings(request: Request, sport: ExploreSport = "cbb", poll: str = Query(default="", max_length=30)):
        polls = COLLEGE_POLLS.get(sport, {})
        selected = poll if poll in polls else next(iter(polls), "")
        use_fallback = sport == "cfb" and selected == "cfp" and poll not in polls
        error = ""
        try:
            data = get_college_poll(sport, selected) if polls else get_power_rankings(sport)
            if use_fallback and data is None:
                selected = "ap"
                data = get_college_poll(sport, selected)
        except FeedUnavailable:
            data = None
            error = "Rankings are temporarily unavailable. Try again in a moment."
        return page(request, "rankings", title="Rankings", sport=sport, polls=polls, poll=selected,
                    data=data, error=error)

    @router.get("/teams/{sport}/{team_id}", include_in_schema=False, dependencies=[Depends(admit_profile)])
    def team(
        request: Request, sport: ExploreSport, team_id: str = PathParam(pattern=ID_PATTERN),
        tab: Literal["schedule", "roster", "stats"] = "schedule",
        game: str = "",
        date: str = "",
        team: str = "",
        stats: str = "",
    ):
        game_back = ""
        team_context = ""
        if sport != "pga" and re.fullmatch(ID_PATTERN, game) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            context = {"date": date, "game": game}
            if re.fullmatch(ID_PATTERN, team):
                context["team"] = team
            if stats in {"away", "home"}:
                context["stats"] = stats
            team_context = urlencode(context)
            game_back = "/ui?" + urlencode({"sport": sport, **context})
        try:
            data = get_team(sport, team_id, tab)
        except FeedUnavailable:
            return page(request, "error", status=502, title="Team unavailable", game_back=game_back, team_game_back=bool(game_back),
                        error="This team’s information is temporarily unavailable.")
        if not data:
            return page(request, "error", status=404, title="Team unavailable", game_back=game_back, team_game_back=bool(game_back),
                        error="No information is available for this team.")
        return page(request, "team", title=data["team"]["name"], sport=sport, data=data, tab=tab,
                    game_back=game_back, team_game_back=bool(game_back), team_context=team_context)

    @router.get("/players/{sport}/{player_id}", include_in_schema=False, dependencies=[Depends(admit_profile)])
    def player(
        request: Request, sport: PlayerSport, player_id: str = PathParam(pattern=ID_PATTERN),
        team: str = Query(default="", pattern=r"^(?:[0-9]{1,20})?$"),
        tab: Literal["overview", "games"] = "overview",
        from_roster: bool = False,
        game: str = "",
        date: str = "",
        stats: str = "",
        from_leaderboard: bool = False,
    ):
        context = {"team": team} if team else {}
        game_back = ""
        leaderboard_back = ""
        if sport == "pga" and from_leaderboard:
            context["from_leaderboard"] = "1"
            leaderboard = {"sport": "pga"}
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                context["date"] = leaderboard["date"] = date
            leaderboard_back = "/ui?" + urlencode(leaderboard)
        elif sport != "pga" and re.fullmatch(ID_PATTERN, game) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and stats in {"away", "home"}:
            context.update(game=game, date=date, stats=stats)
            game_back = "/ui?" + urlencode({"sport": sport, **context})
        elif from_roster and team:
            context["from_roster"] = "1"
        try:
            data = get_player(sport, player_id, team)
        except FeedUnavailable:
            return page(request, "error", status=502, title="Player unavailable",
                        game_back=game_back, leaderboard_back=leaderboard_back,
                        error="This player’s information is temporarily unavailable.")
        if not data:
            return page(request, "error", status=404, title="Player unavailable",
                        game_back=game_back, leaderboard_back=leaderboard_back,
                        error="No profile is available for this player.")
        columns, recent, error = [], [], ""
        if sport == "pga":
            try:
                stats_title, summary, recent = get_golfer_activity(player_id)
                data.update(stats_title=stats_title, stats=summary)
            except FeedUnavailable:
                error = "Tournament results are temporarily unavailable."
        elif tab == "games":
            try:
                columns, recent = get_player_log(sport, data)
            except FeedUnavailable:
                error = "The game log is temporarily unavailable."
        return page(request, "player", title=data["name"], sport=sport, data=data, tab=tab,
                    team_id=team, from_roster=from_roster, game_back=game_back,
                    leaderboard_back=leaderboard_back, player_context=urlencode(context),
                    columns=columns, recent=recent, error=error)

    return router
