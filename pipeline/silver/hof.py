"""Silver cleaning for the Pro Football Hall of Fame pages (see pipeline/bronze/hof.py)."""

from __future__ import annotations

import re

import polars as pl

# Prefix on a finalist's name -> the category he was a finalist in.
FINALIST_CATEGORIES = {
    "": "modern",            # Modern-Era
    "*": "senior",           # Old-timer (to 2003) / Senior
    "#": "contributor",      # 2015 on
    "~": "coach",            # 2020 on
    "^": "coach_contributor",  # 2023: one combined Coach/Contributor finalist
}

_COUNT = re.compile(r"\(\s*(\d+)\s*\)")
_PREFIX = re.compile(r"^[*#~^]+")


def smart_case(name: str) -> str:
    """'ADAM VINATIERI' -> 'Adam Vinatieri', 'DeMARCUS WARE' -> 'DeMarcus Ware',
    "O'DONNELL" -> "O'Donnell". For names written (mostly) in capitals.
    All-caps 'MC'/'MAC' names come out as 'Mcdonald'; elected names are later
    replaced by the enshrinee record's spelling, so this is only a fallback."""
    def word(w: str) -> str:
        if w.isupper() or not any(c.isalpha() for c in w):
            # Capitalize after start, apostrophe, hyphen, period and quote.
            return re.sub(r"(^|['\-.\"])([a-z])", lambda m: m.group(1) + m.group(2).upper(), w.lower())
        # Mixed: 'DeMARCUS', 'McMICHAEL', 'LeROY' -> keep through the letter after the last lowercase.
        last_lower = max(i for i, c in enumerate(w) if c.islower())
        return w[: last_lower + 2] + w[last_lower + 2:].lower()

    return " ".join(word(w) for w in name.split(" "))


def parse_finalist_cell(text: str) -> dict:
    """'*ROGER CRAIG (3)' -> name, category, finalist_number, marked elected."""
    m = _COUNT.search(text)
    number = int(m.group(1)) if m else 1
    text = _COUNT.sub("", text).strip()
    p = _PREFIX.match(text)
    prefix = p.group(0) if p else ""
    name = text[len(prefix):].strip().rstrip(",").strip()
    name = re.sub(r'([A-Za-z])"([A-Za-z])', r'\1" \2', name)  # 'TRAIN"LANE' -> 'TRAIN" LANE'
    name = re.sub(r"\s+", " ", name)
    letters = [c for c in name if c.isalpha()]
    all_caps = len(letters) > 3 and sum(c.isupper() for c in letters) / len(letters) > 0.8
    return {
        "name": smart_case(name) if all_caps else name,
        "category": FINALIST_CATEGORIES.get(prefix[:1], "modern"),
        "finalist_number": number,
        # The page marks electees in bold caps; a few are only one or the other.
        "marked_elected": all_caps,
    }


def clean_hof_finalists(df: pl.DataFrame) -> pl.DataFrame:
    rows = []
    for r in df.iter_rows(named=True):
        parsed = parse_finalist_cell(r["cell_text"])
        parsed["marked_elected"] = parsed["marked_elected"] or bool(r.get("is_bold"))
        rows.append({"class_year": int(r["class_year"]), **parsed, "cell_text": r["cell_text"]})
    return pl.DataFrame(rows, schema={
        "class_year": pl.Int16, "name": pl.Utf8, "category": pl.Utf8, "finalist_number": pl.Int16,
        "marked_elected": pl.Boolean, "cell_text": pl.Utf8,
    })


def _split(v: str | None) -> list[str]:
    return [s.strip() for s in (v or "").split("|") if s.strip()]


def _positions(v: str | None) -> tuple[list[tuple[str, str, bool]], str | None, str | None]:
    """'Cornerback;CB;1|Defensive Backs;DB;0' -> entries, primary abbr, primary name.
    The flagged entry is primary; with none flagged, the first one is."""
    entries = []
    for part in _split(v):
        bits = part.split(";")
        name, abbr = bits[0].strip(), (bits[1].strip() if len(bits) > 1 else "")
        entries.append((name, abbr, len(bits) > 2 and bits[2].strip() == "1"))
    real = [e for e in entries if e[1] or e[0] not in ("", "New page")]
    primary = next((e for e in real if e[2]), real[0] if real else None)
    return real, (primary[1] or None) if primary else None, (primary[0] or None) if primary else None


def enshrinee_category(positions: str | None) -> str:
    """'coach' or 'contributor' when the primary role is one, else 'player'.
    Players who also coached (Halas is listed as a coach, Conzelman as a QB)
    follow the role the Hall lists first."""
    _, abbr, name = _positions(positions)
    key = f"{abbr or ''} {name or ''}".lower()
    if "contributor" in key or "cont." in key:
        return "contributor"
    if abbr in ("HC", "Coach") or (name or "").lower().startswith("coach"):
        return "coach"
    return "player"


def _int(v) -> int | None:
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return None
    return n or None


def clean_hof_enshrinees(df: pl.DataFrame) -> pl.DataFrame:
    rows = []
    for r in df.iter_rows(named=True):
        get = lambda k: r.get(k) or None  # noqa: E731  (base_clean may have dropped empty columns)
        cls = _int(get("playerClass"))
        _, pos, pos_name = _positions(get("positions"))
        colleges = _split(get("colleges"))
        rows.append({
            "hof_slug": get("slug"),
            "hof_id": _int(get("playerId")),
            "full_name": get("fullName"),
            "first_name": get("firstName"),
            "last_name": get("lastName"),
            "class_year": cls,
            "category": enshrinee_category(get("positions")),
            "position": pos,
            "position_name": pos_name,
            "teams": _split(get("teams")),
            "primary_team": get("primaryTeam"),
            "jersey_numbers": _split(get("jerseyNumbers")) or None,
            "colleges": colleges,
            "height": _int(get("height")),
            "weight": _int(get("weight")),
            "birth_city": get("birthCity"),
            "birth_state": get("birthState"),
            "deceased": (get("deceased") or "").lower() == "true",
            # A few draft years are mistyped ('200', '1'); keep only possible ones.
            "draft_year": d if (d := _int(get("draftYear"))) and 1936 <= d <= (cls or 9999) else None,
            "draft_round": _int(get("draftRound")),
            "draft_pick": _int(get("draftPick")),
            "draft_team": get("draftTeam"),
            "url": get("url"),
        })
    # birthDate is left out: half the Hall's dates are a day late (a time-zone
    # slip in its CMS) and a few have the wrong year.
    return pl.DataFrame(rows, schema={
        "hof_slug": pl.Utf8, "hof_id": pl.Int32, "full_name": pl.Utf8, "first_name": pl.Utf8,
        "last_name": pl.Utf8, "class_year": pl.Int16, "category": pl.Utf8, "position": pl.Utf8,
        "position_name": pl.Utf8, "teams": pl.List(pl.Utf8), "primary_team": pl.Utf8,
        "jersey_numbers": pl.List(pl.Utf8), "colleges": pl.List(pl.Utf8), "height": pl.Int16,
        "weight": pl.Int16, "birth_city": pl.Utf8, "birth_state": pl.Utf8,
        "deceased": pl.Boolean, "draft_year": pl.Int16, "draft_round": pl.Int16, "draft_pick": pl.Int16,
        "draft_team": pl.Utf8, "url": pl.Utf8,
    })
