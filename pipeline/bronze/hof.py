"""Pro Football Hall of Fame data from profootballhof.com into the bronze layer.

Two pages, each fetched as plain HTML (no browser needed):

  hof_enshrinees  every Hall of Famer, from the structured records the site's
                  /hall-of-famers/ page embeds in its Next.js payload (class
                  year, positions, teams, draft, college, birth details).
  hof_finalists   every year's finalists since 1971, from one HTML table per
                  class year on the yearly-finalists page. Each cell is a name,
                  bold when elected, with a category prefix and a "(n)" count
                  that silver parses.

The site changes once a year (each class is announced in February), so pages
are re-fetched at most every HOF_REFRESH_DAYS. The bronze parquet is
committed: if a fetch fails or the page no longer parses into a sensible
number of rows, the previous files are kept and the pipeline carries on.
"""

from __future__ import annotations

import html
import json
import re
import time

import httpx
import polars as pl
from rich.console import Console

from pipeline.config import (
    BRONZE_DIR,
    HOF_ENSHRINEES_URL,
    HOF_FINALISTS_URL,
    HOF_REFRESH_DAYS,
)

console = Console()

# The site serves a bot-check page to clients without a browser user agent.
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; nfl-data pipeline)"}

# Sanity floors: fewer rows than this means the page layout changed.
_MIN_ENSHRINEES = 350
_MIN_FINALIST_YEARS = 50

ENSHRINEE_FIELDS = [
    "playerId", "fullName", "firstName", "lastName", "playerClass", "positions",
    "primaryPosition", "teams", "primaryTeam", "jerseyNumbers", "primaryJersey",
    "colleges", "highschools", "height", "weight", "birthDate", "birthCity",
    "birthState", "deceased", "draftYear", "draftRound", "draftPick", "draftTeam",
    "honors", "records",
]
ENSHRINEE_COLUMNS = ["slug", "url", *ENSHRINEE_FIELDS]
FINALIST_COLUMNS = ["class_year", "cell_order", "cell_text", "is_bold"]

_NEXT_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
_YEAR_TABLE = re.compile(r">(\d{4})</span><div[^>]*>(?:<!--.*?-->)?(<table.*?</table>)", re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_TAG = re.compile(r"<[^>]+>")


def parse_enshrinees(page: str) -> pl.DataFrame:
    """The Hall of Famer records embedded in the /hall-of-famers/ page."""
    stream = "".join(json.loads(f'"{s}"') for s in _NEXT_CHUNK.findall(page))
    m = re.search(r'"initialSearchResultItems"\s*:\s*', stream)
    if not m:
        return pl.DataFrame(schema={c: pl.Utf8 for c in ENSHRINEE_COLUMNS})
    items, _ = json.JSONDecoder().raw_decode(stream, m.end())
    rows = []
    for item in items:
        fields = item.get("fields") or {}
        row = {"slug": item.get("slug"), "url": item.get("url")}
        for f in ENSHRINEE_FIELDS:
            v = fields.get(f)
            row[f] = None if v is None else str(v)
        rows.append(row)
    return pl.DataFrame(rows, schema={c: pl.Utf8 for c in ENSHRINEE_COLUMNS})


def parse_finalists(page: str) -> pl.DataFrame:
    """One row per non-empty cell of each year's finalists table."""
    rows = []
    for year, table in _YEAR_TABLE.findall(page):
        order = 0
        for cell in _CELL.findall(table):
            text = _TAG.sub("", html.unescape(cell)).replace("\xa0", " ")
            text = re.sub(r"\s+", " ", text).strip()
            if not text:
                continue
            order += 1
            rows.append({"class_year": year, "cell_order": order, "cell_text": text,
                         "is_bold": "<strong" in cell or "<b>" in cell})
    return pl.DataFrame(rows, schema={"class_year": pl.Utf8, "cell_order": pl.Int16,
                                      "cell_text": pl.Utf8, "is_bold": pl.Boolean})


def _fresh(path) -> bool:
    return path.exists() and time.time() - path.stat().st_mtime < HOF_REFRESH_DAYS * 86400


def _fetch(url: str) -> str:
    resp = httpx.get(url, headers=_HEADERS, follow_redirects=True, timeout=60)
    resp.raise_for_status()
    return resp.text


def _import(tag: str, url: str, parse, ok, force: bool) -> int:
    dst = BRONZE_DIR / tag / f"{tag}.parquet"
    if not force and _fresh(dst):
        return 0
    try:
        df = parse(_fetch(url))
    except (httpx.HTTPError, ValueError) as e:
        console.print(f"  [yellow]{tag}: fetch failed ({e}); keeping the existing file[/yellow]")
        return 0
    if not ok(df):
        console.print(f"  [yellow]{tag}: page didn't parse as expected ({len(df)} rows); "
                      "keeping the existing file[/yellow]")
        return 0
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and pl.read_parquet(dst).equals(df):
        dst.touch()  # unchanged: keep the committed file's bytes, mark it fresh
        return 0
    df.write_parquet(dst, compression="zstd")
    console.print(f"  [green]✓[/green] {tag}: {len(df):,} rows imported")
    return 1


def import_hof(force: bool = False) -> dict[str, int]:
    return {
        "hof_enshrinees": _import("hof_enshrinees", HOF_ENSHRINEES_URL, parse_enshrinees,
                                  lambda df: len(df) >= _MIN_ENSHRINEES, force),
        "hof_finalists": _import("hof_finalists", HOF_FINALISTS_URL, parse_finalists,
                                 lambda df: df["class_year"].n_unique() >= _MIN_FINALIST_YEARS, force),
    }
