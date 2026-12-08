"""Live basketball context from ESPN's play feed."""

CBB_SHORT_TIMEOUT = "shorttimeout"
CBB_LONG_TIMEOUTS = {"fulltimeout", "longtimeout"}
NBA_TEAM_FOUL_TYPES = {"shootingfoul", "looseballfoul", "flagrantfoul", "flagrantfoultype1",
                       "flagrantfoultype2", "awayfromplayfoul", "inboundfoul"}


def basketball_situation(payload: dict, sport: str, period: int, side_by_id: dict) -> dict:
    plays = payload.get("plays") or []
    if not plays or period < 1 or set(side_by_id.values()) != {"away", "home"}:
        return {}
    # Partial logs cannot establish the count at the start of the period or game.
    opening_clock = "20:00" if sport == "cbb" else "12:00"
    if not any((play.get("period") or {}).get("number") == 1
               and (play.get("clock") or {}).get("displayValue") == opening_clock for play in plays):
        return {}

    counts = {side: {"fouls": 0, "late_fouls": 0, "short_first": 0, "short_later": 0, "full": 0}
              for side in ("away", "home")}
    first_foul_period = 2 if sport == "cbb" and period > 2 else period
    seen = set()
    for play in plays:
        play_period = (play.get("period") or {}).get("number")
        side = side_by_id.get(str((play.get("team") or {}).get("id")))
        if not side or not isinstance(play_period, int) or not 1 <= play_period <= period:
            continue
        clock = (play.get("clock") or {}).get("displayValue") or ""
        kind = "".join(((play.get("type") or {}).get("text") or "").lower().split())
        key = play.get("id") or (side, play_period, clock, kind, play.get("text"))
        if key in seen:
            continue
        seen.add(key)
        team = counts[side]
        if kind == CBB_SHORT_TIMEOUT:
            team["short_first" if play_period == 1 else "short_later"] += 1
        elif kind in CBB_LONG_TIMEOUTS:
            team["full"] += 1
        elif play_period >= first_foul_period and (
            kind == "personalfoul" or (sport == "nba" and kind in NBA_TEAM_FOUL_TYPES)
        ):
            team["fouls"] += 1
            if sport == "nba":
                minutes, separator, _ = clock.partition(":")
                if (separator and (minutes in {"0", "1", "00", "01"} or clock == "2:00")
                        or not separator and "." in clock and clock.replace(".", "", 1).isdigit()):
                    team["late_fouls"] += 1

    result = {"period": period}
    for side, team in counts.items():
        opponent = counts["home" if side == "away" else "away"]
        result[side] = {"fouls": team["fouls"]}
        if sport == "cbb":
            # One 30-second timeout expires at halftime if unused. Each OT adds one.
            short_used = max(team["short_first"], int(period > 1)) + team["short_later"]
            result[side]["timeouts"] = max(0, 3 + max(0, period - 2) - short_used) + max(0, 1 - team["full"])
            if opponent["fouls"] >= 7:
                result[side]["bonus"] = "Double bonus" if opponent["fouls"] >= 10 else "Bonus"
        elif opponent["fouls"] >= (4 if period > 4 else 5) or opponent["late_fouls"] >= 2:
            result[side]["bonus"] = "Bonus"
    return result
