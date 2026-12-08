import re


FOOTBALL_SPORTS = {"nfl", "cfb"}
SNAP_CLOCK_PREFIX = re.compile(r"^\((\d{1,2}:\d{2})\)\s+")
DOWN_LABELS = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th"}


def _football_play_context(play: dict, text: str) -> dict:
    start = play.get("start") or {}
    down_distance = start.get("shortDownDistanceText")
    down = DOWN_LABELS.get(start.get("down"))
    distance = start.get("distance")
    if not down_distance:
        full = start.get("downDistanceText") or ""
        down_distance = full.split(" at ", 1)[0]
    if not down_distance and down and isinstance(distance, int) and distance > 0:
        down_distance = f"{down} & {distance}"
    prefix = SNAP_CLOCK_PREFIX.match(text)
    snap_clock = (start.get("clock") or {}).get("displayValue") or (prefix[1] if prefix else "")
    return {
        "text": text[prefix.end():] if prefix else text,
        "snap_clock": snap_clock,
        "down_distance": down_distance,
        "play_type": (play.get("type") or {}).get("text"),
    }


def play_log(payload: dict, sport: str) -> tuple[list[dict], dict]:
    football = sport in FOOTBALL_SPORTS
    play_drives = {}
    if football:
        drives = payload.get("drives") or {}
        current_drive = drives.get("current") or {}
        all_drives = [*(drives.get("previous") or []), current_drive]
        entries = []
        for index, drive in enumerate(all_drives):
            if not drive.get("plays"):
                continue
            drive_id = str(drive.get("id") or f"drive-{index}")
            team = drive.get("team") or {}
            play_drives[drive_id] = {
                "team": team.get("shortDisplayName") or team.get("displayName") or team.get("name"),
                "result": drive.get("displayResult"),
                "plays": drive.get("offensivePlays"),
                "possession": (drive.get("timeElapsed") or {}).get("displayValue"),
            }
            if drive is current_drive:
                play_drives[drive_id]["current"] = True
            entries.extend((play, drive_id) for play in drive["plays"])
        if not entries:
            entries = [(play, None) for play in payload.get("plays") or []]
    else:
        entries = [(play, None) for play in payload.get("plays") or []]

    plays = []
    seen = set()
    scoring_plays = {str(play["id"]): play for play in payload.get("scoringPlays") or [] if play.get("id")}
    for play, drive_id in reversed(entries):
        text = str(play.get("text") or play.get("shortText") or "").strip()
        lower = text.lower()
        if not text or lower.startswith(("start of", "end of")) or lower in ("start game", "end game", "game start", "game end", "halftime"):
            continue
        if sport == "mlb" and (play.get("type") or {}).get("type") in {"start-inning", "end-inning"}:
            continue
        period = play.get("period") or {}
        clock = (play.get("clock") or {}).get("displayValue") or ""
        play_id = str(play.get("id") or "")
        key = play_id or (drive_id, period.get("number"), clock, text)
        if key in seen:
            continue
        seen.add(key)
        scoring_play = scoring_plays.get(play_id, {})
        item = {"text": text, "period": period.get("number"), "clock": clock,
                "scoring": bool(play.get("scoringPlay") or scoring_play)}
        # A shootout attempt can score without changing the game score.
        if item["scoring"] and period.get("displayValue") not in {"SO", "Shootout"}:
            score = {}
            for side in ("away", "home"):
                field = side + "Score"
                for value in (play.get(field), scoring_play.get(field)):
                    if re.fullmatch(r"[0-9]+", str(value)):
                        score[side] = int(value)
                        break
            if len(score) == 2:
                item["score_after"] = score
        if football:
            item.update(_football_play_context(play, text), drive_id=drive_id)
        if sport == "mlb":
            half = period.get("type")
            if half in {"Top", "Bottom"}:
                item["inning_half"] = half
        plays.append(item)
    return plays, play_drives
