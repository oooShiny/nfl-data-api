"""Import local historical-data CSV sources (Pro-Football-Reference scrapes) into the bronze layer.

These are static, one-off datasets (1970+) that aren't part of the nflverse
releases and live on an external volume. Import is a no-op if the source
paths aren't mounted, so `nfl run` still works on machines without them.
"""

import json
import re
from pathlib import Path

import httpx
import polars as pl
from rich.console import Console

from pipeline.bronze.hof import import_hof

from pipeline.config import (
    BRONZE_DIR,
    EXTERNAL_GAMELOGS_DIR,
    EXTERNAL_SCORING_DIR,
    NFL_ELO_URL,
    SCORING_MAX_SEASON,
    SCRAPED_BOXSCORE_DIR,
    SCRAPED_PBP_DIR,
)

console = Console()

_SCORING_FILENAME_RE = re.compile(r"^(\d{4})-\d+_scoring_.*\.csv$")


def _read_csv(path: Path) -> pl.DataFrame:
    df = pl.read_csv(path)
    if df.columns[0] == "":
        df = df.drop(df.columns[0])
    return df


def import_gamelogs(force: bool = False) -> int:
    """Convert gamelogs_<season>.csv files to bronze parquet, one per season."""
    if not EXTERNAL_GAMELOGS_DIR.exists():
        console.print("  [dim]historical_gamelogs: source not mounted, skipping[/dim]")
        return 0

    dst_dir = BRONZE_DIR / "historical_gamelogs"
    dst_dir.mkdir(parents=True, exist_ok=True)

    written = 0
    for src in sorted(EXTERNAL_GAMELOGS_DIR.glob("gamelogs_*.csv")):
        if src.name.startswith("._"):
            continue
        season = src.stem.removeprefix("gamelogs_")
        dst = dst_dir / f"{season}.parquet"
        if not force and dst.exists():
            continue
        df = _read_csv(src)
        df.write_parquet(dst, compression="zstd")
        written += 1

    if written:
        console.print(f"  [green]✓[/green] historical_gamelogs: {written} season files imported")
    return written


def import_scoring(force: bool = False) -> int:
    """Concatenate per-game scoring CSVs into bronze parquet, one per season."""
    if not EXTERNAL_SCORING_DIR.exists():
        console.print("  [dim]historical_scoring: source not mounted, skipping[/dim]")
        return 0

    dst_dir = BRONZE_DIR / "historical_scoring"
    dst_dir.mkdir(parents=True, exist_ok=True)

    by_season: dict[str, list[Path]] = {}
    for src in EXTERNAL_SCORING_DIR.glob("*_scoring_*.csv"):
        if src.name.startswith("._"):
            continue
        m = _SCORING_FILENAME_RE.match(src.name)
        if not m or int(m.group(1)) > SCORING_MAX_SEASON:
            continue
        by_season.setdefault(m.group(1), []).append(src)

    written = 0
    for season, files in sorted(by_season.items()):
        dst = dst_dir / f"{season}.parquet"
        if not force and dst.exists():
            continue
        # Some source files are empty (a header of "" and no rows), e.g. the
        # 2007 scrape stopped partway through week 13. Skip them.
        frames = [df for df in (_read_csv(f) for f in sorted(files)) if df.width > 1]
        df = pl.concat(frames, how="vertical_relaxed")
        df.write_parquet(dst, compression="zstd")
        written += 1

    if written:
        console.print(f"  [green]✓[/green] historical_scoring: {written} season files imported")
    return written


def import_historical_pbp(force: bool = False) -> int:
    """Combine scraped per-game PFR play-by-play CSVs into bronze parquet, one per season.

    A season is imported only once every game in its gamelog has been scraped
    (a <game_id>.csv, or a .none marker for games PFR has no play-by-play for),
    and re-imported when any of its CSVs is newer than the parquet.
    """
    if not SCRAPED_PBP_DIR.exists():
        console.print("  [dim]historical_pbp: no scraped play-by-play, skipping[/dim]")
        return 0

    dst_dir = BRONZE_DIR / "historical_pbp"
    dst_dir.mkdir(parents=True, exist_ok=True)

    written = 0
    for season_dir in sorted(p for p in SCRAPED_PBP_DIR.iterdir() if p.is_dir() and p.name.isdigit()):
        season = season_dir.name
        gamelog = BRONZE_DIR / "historical_gamelogs" / f"{season}.parquet"
        if not gamelog.exists():
            continue
        csvs = sorted(season_dir.glob("*.csv"))
        scraped = len(csvs) + len(list(season_dir.glob("*.none")))
        expected = pl.scan_parquet(gamelog).select(pl.len()).collect().item()
        if scraped < expected:
            console.print(f"  [dim]historical_pbp: {season} incomplete ({scraped}/{expected} games), skipping[/dim]")
            continue
        if not csvs:
            continue
        dst = dst_dir / f"{season}.parquet"
        newest = max(p.stat().st_mtime for p in csvs)
        if not force and dst.exists() and dst.stat().st_mtime >= newest:
            continue
        # All-string read keeps the schema identical across seasons; silver casts.
        df = pl.concat([pl.read_csv(p, infer_schema_length=0) for p in csvs], how="vertical_relaxed")
        df.write_parquet(dst, compression="zstd")
        written += 1

    if written:
        console.print(f"  [green]✓[/green] historical_pbp: {written} season files imported")
    return written


# game_info labels on PFR boxscore pages -> bronze column names.
_GAME_INFO_KEYS = {
    "Roof": "roof", "Surface": "surface", "Weather": "weather", "Vegas Line": "vegas_line",
    "Over/Under": "over_under", "Won Toss": "won_toss", "Super Bowl MVP": "super_bowl_mvp",
}
GAME_INFO_COLUMNS = [
    "game_id", "season", *_GAME_INFO_KEYS.values(), "scorebox_meta",
    "team1_href", "team1_coach", "team2_href", "team2_coach",
]


def _game_info_row(game_id: str, season: str, tables: dict) -> dict:
    row = {c: None for c in GAME_INFO_COLUMNS}
    row["game_id"], row["season"] = game_id, season
    for r in tables.get("game_info") or []:
        key = _GAME_INFO_KEYS.get((r.get("info") or "").rstrip("*"))
        if key:
            row[key] = r.get("stat")
    box = (tables.get("_scorebox") or [None])[0]
    if box:
        row["scorebox_meta"] = "\n".join(box.get("meta") or []) or None
        for i, team in enumerate((box.get("teams") or [])[:2], start=1):
            row[f"team{i}_href"] = team.get("team_href") or None
            row[f"team{i}_coach"] = team.get("coach") or None
    return row


def import_historical_game_info(force: bool = False) -> int:
    """Combine the game-info and scorebox parts of scraped PFR boxscore pages
    (data/scraped/pfr_boxscore/<season>/<game_id>.json) into bronze parquet,
    one per season: Vegas line, over/under, roof, surface, weather, and (pages
    scraped since Nov 2026) stadium, attendance, start time and coaches.

    Not every game has a page saved (the scraper only started keeping them
    partway through 1988), so a season is written with whatever games it has,
    and re-written when any page is newer than the parquet.
    """
    if not SCRAPED_BOXSCORE_DIR.exists():
        console.print("  [dim]historical_game_info: no scraped boxscores, skipping[/dim]")
        return 0

    dst_dir = BRONZE_DIR / "historical_game_info"
    dst_dir.mkdir(parents=True, exist_ok=True)

    written = 0
    for season_dir in sorted(p for p in SCRAPED_BOXSCORE_DIR.iterdir() if p.is_dir() and p.name.isdigit()):
        pages = sorted(season_dir.glob("*.json"))
        if not pages:
            continue
        dst = dst_dir / f"{season_dir.name}.parquet"
        if not force and dst.exists() and dst.stat().st_mtime >= max(p.stat().st_mtime for p in pages):
            continue
        rows = [_game_info_row(p.stem, season_dir.name, json.loads(p.read_text())) for p in pages]
        pl.DataFrame(rows, schema={c: pl.Utf8 for c in GAME_INFO_COLUMNS}).write_parquet(dst, compression="zstd")
        written += 1

    if written:
        console.print(f"  [green]✓[/green] historical_game_info: {written} season files imported")
    return written


def import_elo(force: bool = False) -> int:
    """Download FiveThirtyEight's game-by-game Elo ratings (1920-2022) into bronze."""
    dst_dir = BRONZE_DIR / "nfl_elo"
    dst = dst_dir / "nfl_elo.parquet"
    if not force and dst.exists():
        return 0

    dst_dir.mkdir(parents=True, exist_ok=True)
    resp = httpx.get(NFL_ELO_URL, follow_redirects=True, timeout=60)
    resp.raise_for_status()
    df = pl.read_csv(resp.content)
    df.write_parquet(dst, compression="zstd")
    console.print(f"  [green]✓[/green] nfl_elo: {len(df):,} rows imported")
    return 1


def import_local_sources(force: bool = False) -> dict[str, int]:
    console.print("[bold]Importing local historical sources[/bold]")
    results = {
        "historical_gamelogs": import_gamelogs(force=force),
        "historical_scoring": import_scoring(force=force),
        "historical_pbp": import_historical_pbp(force=force),
        "historical_game_info": import_historical_game_info(force=force),
        "nfl_elo": import_elo(force=force),
        **import_hof(force=force),
    }
    total = sum(results.values())
    if total:
        console.print(f"\n[bold green]Done.[/bold green] {total} season files imported.")
    else:
        console.print("  [dim]nothing to import[/dim]")
    return results
