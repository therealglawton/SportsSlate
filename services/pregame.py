from math import isfinite


def is_pregame(status: dict) -> bool:
    return status.get("state") == "pre" and status.get("name") in (None, "", "STATUS_SCHEDULED")


def _number(value: object) -> float | None:
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def _price(value: object) -> int | None:
    if isinstance(value, str) and value.strip().upper() in ("EVEN", "EV"):
        return 100
    number = _number(value)
    return int(number) if number is not None and abs(number) >= 100 and number.is_integer() else None


def _record(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _quote(book: dict, market: str, side: str) -> dict:
    options = _record(_record(book.get(market)).get(side))
    # ESPN usually puts the latest offered line in "close", even before the game.
    return _record(options.get("current")) or _record(options.get("close"))


def _spread_line(value: object) -> float | None:
    if isinstance(value, str) and value.strip().upper() in ("PK", "PICK", "PICK'EM"):
        return 0.0
    return _number(value)


def read_pregame_odds(books: object, competitors: list[dict]) -> dict | None:
    if not isinstance(books, list):
        return None
    teams = {}
    for competitor in competitors:
        team = competitor.get("team") or {}
        teams[competitor.get("homeAway")] = team.get("abbreviation") or team.get("shortDisplayName")

    for book in books:
        if not isinstance(book, dict):
            continue
        odds = {}
        for side in ("away", "home"):
            spread = _quote(book, "pointSpread", side)
            legacy = _record(book.get(f"{side}TeamOdds"))
            odds[side] = {
                "moneyline": _price(_quote(book, "moneyline", side).get("odds")) or _price(legacy.get("moneyLine")),
                "spread": _spread_line(spread.get("line")),
                "spread_price": _price(spread.get("odds")) or _price(legacy.get("spreadOdds")),
            }

        away, home = odds["away"], odds["home"]
        if home["spread"] is None:
            home["spread"] = -away["spread"] if away["spread"] is not None else _spread_line(book.get("spread"))
        if away["spread"] is None and home["spread"] is not None:
            away["spread"] = -home["spread"]

        favorite = next(
            (side for side in ("away", "home") if odds[side]["spread"] is not None and odds[side]["spread"] < 0),
            None,
        )
        spread_label = None
        if favorite and teams.get(favorite):
            spread_label = f"{teams[favorite]} {odds[favorite]['spread']:g}"
        elif home["spread"] == 0 and away["spread"] == 0:
            spread_label = "Pick’em"

        over, under = (_quote(book, "total", side) for side in ("over", "under"))
        total = _number(book.get("overUnder")) or _number(str(over.get("line", "")).lower().removeprefix("o"))
        if total is None:
            total = _number(str(under.get("line", "")).lower().removeprefix("u"))
        if not any(
            (total is not None, away["spread"] is not None, home["spread"] is not None, away["moneyline"], home["moneyline"])
        ):
            continue

        provider = _record(book.get("provider"))
        return {
            **odds,
            "spread_label": spread_label,
            "total": total,
            "over_price": _price(over.get("odds")) or _price(book.get("overOdds")),
            "under_price": _price(under.get("odds")) or _price(book.get("underOdds")),
            "provider": provider.get("displayName") or provider.get("name"),
        }
    return None
