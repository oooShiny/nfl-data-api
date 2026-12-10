"""Gold tables for the Pro Football Hall of Fame: ref_hof_enshrinees and ref_hof_finalists.

Finalists are linked to the enshrinee they became (hof_slug) by name: a
finalist row links to a Hall of Famer with the same name whose class is that
year or later, and is `elected` when the class is that year. Name forms differ
between the two pages ('RED BADGRO' / "Morris 'Red' Badgro", 'BUCK BUCHANAN'
/ "Junious 'Buck' Buchanan"), so names are compared through several keys:
the name without its quoted nickname, first + last, and nickname + last. The
one electee those keys miss ('Jim Covert' / 'Jimbo Covert', 2020) is matched
by fuzzy score among that year's class.

gsis_ids come later, from name resolution (see name_resolver._resolve_hof and
loader.apply_name_resolution); coaches and contributors are left without one.
"""

from __future__ import annotations

import re

import duckdb
import polars as pl
from rapidfuzz import fuzz
from rich.console import Console

from pipeline.config import SILVER_DIR
from pipeline.silver.name_normalizer import normalize_for_comparison

console = Console()

# Finalist categories whose people are players (and so may have a gsis_id).
PLAYER_FINALIST_CATEGORIES = ("modern", "senior")
_COACH_FINALIST_CATEGORIES = ("coach", "coach_contributor")
_FALLBACK_MIN_SCORE = 85

_QUOTED = re.compile(r"""["“‘']([A-Za-z][^"”’']*)["”’']""")


def name_keys(name: str, first: str | None = None, last: str | None = None) -> set[str]:
    """Comparison keys for a name: "Morris 'Red' Badgro" -> {'morris badgro', 'red badgro'}."""
    nicknames = _QUOTED.findall(name)
    plain = re.sub(r"\s+", " ", _QUOTED.sub(" ", name)).strip()
    tokens = plain.split()
    keys = {plain}
    if len(tokens) > 2:
        keys.add(f"{tokens[0]} {tokens[-1]}")
    if tokens:
        keys.update(f"{n} {tokens[-1]}" for n in nicknames)
    if first and last:
        keys.add(f"{first} {last}")
    return {k for k in (normalize_for_comparison(k) for k in keys) if k}


def link_finalists(finalists: pl.DataFrame, enshrinees: pl.DataFrame) -> list[str | None]:
    """The hof_slug each finalist row became, or None."""
    people = enshrinees.select("hof_slug", "full_name", "first_name", "last_name", "class_year", "category").to_dicts()
    index: dict[str, list[dict]] = {}
    for p in people:
        for k in name_keys(p["full_name"] or "", p["first_name"], p["last_name"]):
            index.setdefault(k, []).append(p)

    slugs = []
    for f in finalists.select("class_year", "name", "category", "marked_elected").to_dicts():
        found = {p["hof_slug"]: p for k in name_keys(f["name"]) for p in index.get(k, [])}
        cands = [p for p in found.values() if p["class_year"] >= f["class_year"]]
        if len(cands) > 1:
            # Same name, different people: Jimmy Johnson the 49ers corner (1994)
            # and Jimmy Johnson the coach (2020).
            coach = f["category"] in _COACH_FINALIST_CATEGORIES
            cands = [p for p in cands if (p["category"] == "coach") == coach] or cands
            cands.sort(key=lambda p: p["class_year"])
        if not cands and f["marked_elected"]:
            key = normalize_for_comparison(f["name"])
            scored = [(fuzz.token_sort_ratio(key, normalize_for_comparison(p["full_name"] or "")), p)
                      for p in people if p["class_year"] == f["class_year"]]
            score, best = max(scored, key=lambda s: s[0], default=(0, None))
            if score >= _FALLBACK_MIN_SCORE:
                cands = [best]
        slugs.append(cands[0]["hof_slug"] if cands else None)
    return slugs


def load_ref_hof(con: duckdb.DuckDBPyConnection) -> None:
    ens_path = SILVER_DIR / "hof_enshrinees" / "hof_enshrinees.parquet"
    fin_path = SILVER_DIR / "hof_finalists" / "hof_finalists.parquet"
    if not ens_path.exists() or not fin_path.exists():
        console.print("  [yellow]ref_hof: no silver files[/yellow]")
        return
    enshrinees = pl.read_parquet(ens_path)
    finalists = pl.read_parquet(fin_path)
    finalists = finalists.with_columns(pl.Series("hof_slug", link_finalists(finalists, enshrinees), pl.Utf8))
    con.register("_hof_enshrinees", enshrinees)
    con.register("_hof_finalists", finalists)
    try:
        con.execute("BEGIN")
        con.execute("DELETE FROM ref_hof_finalists")
        con.execute("DELETE FROM ref_hof_enshrinees")
        con.execute("""
            INSERT INTO ref_hof_enshrinees
            SELECT e.hof_slug, e.hof_id, e.full_name, e.first_name, e.last_name, e.class_year, e.category,
                   e.position, e.position_name, e.teams, e.primary_team, e.jersey_numbers, e.colleges,
                   e.height, e.weight, e.birth_city, e.birth_state, e.deceased,
                   e.draft_year, e.draft_round, e.draft_pick, e.draft_team,
                   count(f.hof_slug)::SMALLINT, min(f.class_year)::SMALLINT, e.url, NULL
            FROM _hof_enshrinees e LEFT JOIN _hof_finalists f USING (hof_slug)
            GROUP BY ALL
        """)
        # An electee's name as the Hall spells it on his profile, not in the
        # finalists table's capitals; an unelected finalist keeps his own name.
        con.execute("""
            INSERT INTO ref_hof_finalists
            SELECT f.class_year,
                   CASE WHEN e.class_year = f.class_year THEN e.full_name ELSE f.name END,
                   f.category, f.finalist_number, coalesce(e.class_year = f.class_year, false),
                   f.hof_slug, NULL
            FROM _hof_finalists f LEFT JOIN _hof_enshrinees e USING (hof_slug)
        """)
        con.execute("COMMIT")
    finally:
        con.unregister("_hof_enshrinees")
        con.unregister("_hof_finalists")

    n_e = con.execute("SELECT count(*) FROM ref_hof_enshrinees").fetchone()[0]
    n_f, elected = con.execute("SELECT count(*), count(*) FILTER (elected) FROM ref_hof_finalists").fetchone()
    console.print(f"  [green]✓[/green] ref_hof_enshrinees: {n_e:,} rows  |  ref_hof_finalists: {n_f:,} rows ({elected:,} elected)")
    marked = finalists.filter(pl.col("marked_elected")).height
    if marked != elected:
        console.print(f"  [yellow]ref_hof_finalists: the page marks {marked:,} electees but {elected:,} "
                      "link to an enshrinee of that class[/yellow]")
