from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Path as PathParam, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from services.explore import (
    FOOTBALL_DIVISIONS, ExploreSport, FeedUnavailable, LEAGUES, get_player, get_player_log, get_standings, get_team,
)
from services.directory_search import search_directory


TEMPLATES = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))
ID_PATTERN = r"^[0-9]{1,20}$"


def create_explore_router(version: str) -> APIRouter:
    router = APIRouter(default_response_class=HTMLResponse)

    def page(request: Request, view: str, *, status: int = 200, **context):
        return TEMPLATES.TemplateResponse(
            request, "explore.html", {"view": view, "version": version, "leagues": LEAGUES, **context},
            status_code=status, headers={"Cache-Control": "no-cache"},
        )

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
    ):
        try:
            data = get_standings(sport, division)
        except FeedUnavailable:
            return page(request, "standings", status=502, title="Standings", sport=sport, division=division,
                        divisions=FOOTBALL_DIVISIONS, group=group, data=None,
                        error="Standings are temporarily unavailable. Try again in a moment.")
        group_prefix = f"{sport}/{division}/"
        selected = next((entry for entry in data["groups"] if group_prefix + entry["id"] == group), None)
        visible = [selected] if selected else data["groups"]
        return page(request, "standings", title="Standings", sport=sport, division=division,
                    divisions=FOOTBALL_DIVISIONS, group=group, group_prefix=group_prefix, data=data, visible=visible)

    @router.get("/teams/{sport}/{team_id}", include_in_schema=False)
    def team(
        request: Request, sport: ExploreSport, team_id: str = PathParam(pattern=ID_PATTERN),
        tab: Literal["schedule", "roster"] = "schedule",
    ):
        try:
            data = get_team(sport, team_id, tab)
        except FeedUnavailable:
            return page(request, "error", status=502, title="Team unavailable",
                        error="This team’s information is temporarily unavailable.")
        if not data:
            return page(request, "error", status=404, title="Team unavailable",
                        error="ESPN didn’t return information for this team.")
        return page(request, "team", title=data["team"]["name"], sport=sport, data=data, tab=tab)

    @router.get("/players/{sport}/{player_id}", include_in_schema=False)
    def player(
        request: Request, sport: ExploreSport, player_id: str = PathParam(pattern=ID_PATTERN),
        team: str = Query(default="", pattern=r"^(?:[0-9]{1,20})?$"),
        tab: Literal["overview", "games"] = "overview",
    ):
        try:
            data = get_player(sport, player_id, team)
        except FeedUnavailable:
            return page(request, "error", status=502, title="Player unavailable",
                        error="This player’s information is temporarily unavailable.")
        if not data:
            return page(request, "error", status=404, title="Player unavailable",
                        error="ESPN didn’t return a profile for this player.")
        columns, recent, error = [], [], ""
        if tab == "games":
            try:
                columns, recent = get_player_log(sport, data)
            except FeedUnavailable:
                error = "The game log is temporarily unavailable."
        return page(request, "player", title=data["name"], sport=sport, data=data, tab=tab,
                    team_id=team, columns=columns, recent=recent, error=error)

    return router
