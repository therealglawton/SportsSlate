def _probability(value: object, maximum: float) -> float | None:
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if 0 <= number <= maximum else None


def matchup_predictor(payload: dict) -> dict | None:
    predictor = payload.get("predictor")
    if not isinstance(predictor, dict):
        return None

    chances = {}
    for side in ("away", "home"):
        team = predictor.get(f"{side}Team")
        chance = _probability(team.get("gameProjection"), 100) if isinstance(team, dict) else None
        if chance is None:
            return None
        chances[side] = chance
    return chances


def latest_win_probability(payload: dict) -> dict | None:
    series = payload.get("winprobability")
    if not isinstance(series, list):
        return None

    for point in reversed(series):
        if not isinstance(point, dict):
            continue
        home = _probability(point.get("homeWinPercentage"), 1)
        tie = _probability(point.get("tiePercentage", 0), 1)
        if home is None or tie is None or home + tie > 1 + 1e-9:
            continue
        return {"home": round(home * 100, 4), "away": round(max(0, 1 - home - tie) * 100, 4), "tie": round(tie * 100, 4)}
    return None
